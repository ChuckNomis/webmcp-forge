"""#486: the agent repairs the tools that `webmcp-forge-replay` failed, and only those.

Example: the replay says `add_to_cart` failed ("page load 1: step 2 (click button[name="add"])
matches 9 elements"). `repair_draft(draft, site_map, {"add_to_cart": that reason}, llm, round_no=1)`
sends the tool, its evidence and the reason to the model, with the same read-only site-map tools as
the first run (never a browser). The model answers with the fixed tool, or removes it with a reason.
Code puts the answer into the draft, and the validator checks the whole draft: an error the draft did
not have before goes back to the model once. A fix that still has a new error is not kept (the tool
stays as it was). Each changed tool gets a review note that says what changed (an input removed, the
tool no longer consequential, the tool removed), so a "fix" that makes a tool weaker is visible.
The caller (`webmcp-forge-replay --repair`) replays the draft again: a repaired tool passes only on a new replay.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from pydantic import Field

from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_aws.middleware import BedrockPromptCachingMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage

from webmcp_forge_schema.sites import endpoint_allowlist_for

from .agent import RECURSION_LIMIT, ValidateDraft, _token_usage, run_to_answer
from .fallbacks import fill_fallback_selectors
from .id_sources import fill_id_sources
from .output_schemas import fill_output_schemas
from .position_paths import position_path_notes
from .repeated_reads import join_repeated_reads
from .models import Evidence, Skipped, TokenUsage, Tool, _Model
from .prompts import system_prompt
from .schema_gen import fill_array_items
from .site_index import SiteIndex
from .tools import make_tools
from .validate import CODE_NOTE, validate_scan_result


class Removed(_Model):
    name: str
    reason: str = Field(pattern=r"\S")  # why no fix works


class RepairAnswer(_Model):
    """What the model writes: the fixed tools (same names) and their evidence, the tools it removes, and
    the skips that a removed tool leaves behind (the requests or forms it covered)."""

    tools: list[Tool]
    evidence: dict[str, Evidence]
    removed: list[Removed] = []
    skipped: list[Skipped] = []


HINTS = """How the replay works: it opens the tool's page in a new tab (a laptop-size window), loads the real
loader, and calls the tool once with a sample input; it does that twice, each time on a new page load.
What the reasons usually mean:
- "matches N elements": the selector is not unique on the page. Use a selector of that one element from the
  site map (a recorded step selector, or a scanner selector of the element) that matches only it.
- "is hidden from people": the selector finds a hidden copy (a mobile menu, a spam trap). Use the visible one,
  or start the tool with the click that shows it.
- an API answer such as 404 or 400, or two calls that got the same answer: the path, the method or an input
  does not reach the site the way the scan saw it. Build the request again from get_request.
- "has no field": the site's answer does not have a field that the tool's output picks. Correct its path in
  output, or remove that field.
- "the loader refused the sample input": the input schema does not fit what the tool sends."""


def _ask(draft: dict[str, Any], failures: dict[str, str]) -> str:
    tools = {t["name"]: t for t in draft["manifest"]["tools"]}
    parts = []
    for name, reason in failures.items():
        parts.append(f"## {name}\nReplay result: failed: {reason}\nTool: {json.dumps(tools[name], ensure_ascii=False)}\n"
                     f"Evidence: {json.dumps(draft['evidence'].get(name), ensure_ascii=False)}")
    return ("webmcp-forge-replay ran the tools of the draft through the real loader on the live site. These tools "
            "failed:\n\n" + "\n\n".join(parts) + "\n\n" + HINTS + "\n\nFix only these tools. Use the site-map "
            "tools to look things up. Answer with RepairAnswer: each fixed tool in full under its own name, with "
            "its evidence, or the tool in `removed` (its name, and why no fix works) with a `skipped` entry for "
            "each request or form only it covered. Never change "
            "another tool, and never make a tool less strict (consequential, requires_end_user_approval) to make "
            "it pass.")


def _merge(draft: dict[str, Any], answer: RepairAnswer) -> dict[str, Any]:
    doc = copy.deepcopy(draft)
    fixed = {t.name: t.model_dump(mode="json", exclude_none=True) for t in answer.tools}
    gone = {r.name for r in answer.removed}
    doc["manifest"]["tools"] = [fixed.get(t["name"], t) for t in doc["manifest"]["tools"] if t["name"] not in gone]
    for name in fixed:
        if name in answer.evidence:
            doc["evidence"][name] = answer.evidence[name].model_dump(mode="json", exclude_none=True)
    for name in gone:
        doc["evidence"].pop(name, None)
    why = {r.name: r.reason for r in answer.removed}
    for cover in doc.get("job_coverage") or []:   # a main job its removed tool did now says why it has none
        if cover.get("tool") in gone:
            cover["skip"] = f"its tool was removed by the repair: {why[cover.pop('tool')]}"
    doc["skipped"] = doc.get("skipped", []) + [s.model_dump(mode="json") for s in answer.skipped]
    join_repeated_reads(doc, only=set(fixed))   # #617: only the repaired tools; before the check sees them
    doc["manifest"]["endpoint_allowlist"] = endpoint_allowlist_for(doc["manifest"]["tools"])  # code's, never the model's
    return doc


def _answer_errors(answer: RepairAnswer, failures: dict[str, str]) -> list[str]:
    named = [t.name for t in answer.tools] + [r.name for r in answer.removed]
    errors = [f"{n}: not a tool to repair (repair only: {', '.join(failures)})" for n in named if n not in failures]
    errors += [f"{n}: answered twice" for n in set(named) if named.count(n) > 1]
    errors += [f"{n}: missing: send it fixed in `tools`, or name it in `removed`" for n in failures if n not in named]
    errors += [f"{t.name}: no evidence entry" for t in answer.tools if t.name not in answer.evidence]
    return errors


def change_notes(before: dict[str, Any], after: dict[str, Any], answer: RepairAnswer, failures: dict[str, str],
                 round_no: int) -> list[str]:
    """One review note per repaired or removed tool: what failed, and what the fix changed."""
    old = {t["name"]: t for t in before["manifest"]["tools"]}
    new = {t["name"]: t for t in after["manifest"]["tools"]}
    notes = []
    for r in answer.removed:
        notes.append(f"{CODE_NOTE}{r.name}: removed by the repair after replay round {round_no} "
                     f"(it failed: {failures[r.name]}): {r.reason}")
    for t in answer.tools:
        # output_schema is code's (#678), written again after every repair: not a change the repair made
        a, b = ({k: v for k, v in tool.items() if k != "output_schema"} for tool in (old[t.name], new[t.name]))
        if a == b:
            notes.append(f"{CODE_NOTE}{t.name}: the repair after replay round {round_no} changed nothing")
            continue
        changed = []
        props_a, props_b = a["input_schema"].get("properties") or {}, b["input_schema"].get("properties") or {}
        if lost := sorted(set(props_a) - set(props_b)):
            changed.append("inputs removed: " + ", ".join(lost))
        if added := sorted(set(props_b) - set(props_a)):
            changed.append("inputs added: " + ", ".join(added))
        for key in sorted(set(props_a) & set(props_b)):
            if props_a[key] != props_b[key]:
                changed.append(f"input {key} changed: {json.dumps(props_a[key], ensure_ascii=False)} -> "
                               f"{json.dumps(props_b[key], ensure_ascii=False)}")
        rest_a = {k: v for k, v in a["input_schema"].items() if k != "properties"}
        rest_b = {k: v for k, v in b["input_schema"].items() if k != "properties"}
        if rest_a != rest_b:
            changed.append(f"input_schema changed: {json.dumps(rest_a, ensure_ascii=False)} -> "
                           f"{json.dumps(rest_b, ensure_ascii=False)}")
        for flag in ("consequential", "requires_end_user_approval"):
            if a.get(flag) and not b.get(flag):
                changed.append(f"no longer {flag}")
        if a["action"] != b["action"]:
            changed.append("action changed")
        if a.get("available_on") != b.get("available_on"):
            changed.append(f"available_on {a.get('available_on')} -> {b.get('available_on')}")
        if not changed:
            changed = [f"{k} changed" for k in ("description", "annotations") if a.get(k) != b.get(k)] or ["changed"]
        notes.append(f"{CODE_NOTE}{t.name}: repaired after replay round {round_no} (it failed: {failures[t.name]}); "
                     + "; ".join(changed))
    return notes


def repair_draft(draft: dict[str, Any], site_map: dict[str, Any], failures: dict[str, str], llm: BaseChatModel, *,
                 round_no: int, model_name: str = "unknown",
                 prompt_caching: bool = False) -> tuple[dict[str, Any], TokenUsage, list[str]]:
    """The draft with the failed tools repaired (or removed) and one note per changed tool; the tokens the
    repair used; and the validator errors that made code keep the old tools ([] when the fix was kept).
    `failures`: tool name -> the replay's reason. The draft passed in is not changed."""
    site_map = copy.deepcopy(site_map)
    fill_array_items(site_map)  # as run_agent does: the site-map tools read the filled map
    before = set(validate_scan_result(draft, site_map))

    def check(answer: Any) -> list[str]:
        if errors := _answer_errors(answer, failures):
            return errors
        return [e for e in validate_scan_result(_merge(draft, answer), site_map) if e not in before]

    agent = create_agent(
        llm, make_tools(SiteIndex(site_map)), system_prompt=system_prompt(site_map),
        response_format=ToolStrategy(RepairAnswer),
        middleware=[*([BedrockPromptCachingMiddleware(ttl="5m", unsupported_model_behavior="ignore")]
                      if prompt_caching else []),
                    ValidateDraft(site_map, model_name, 1, prompt_caching, check=check,
                                  answer_tool=RepairAnswer.__name__, fix=lambda answer: answer)])
    state, messages = run_to_answer(agent, [HumanMessage(_ask(draft, failures))], RECURSION_LIMIT * 2,
                                    answer_tool=RepairAnswer.__name__, what="repair")
    usage = _token_usage(messages, prompt_caching)
    errors = list(state.get("validation_errors") or [])
    if errors:
        out = copy.deepcopy(draft)
        out["review_notes"].append(f"{CODE_NOTE}the repair after replay round {round_no} was not kept (tools "
                                   f"{', '.join(failures)} stay as they were): the validator found: {'; '.join(errors[:3])}")
        return out, usage, errors
    answer = state["structured_response"]
    out = _merge(draft, answer)
    fill_fallback_selectors(out, site_map)   # #497: the repaired tools get the fallbacks of their new selectors
    position_path_notes(out, site_map)   # #530: the notes of the repaired tools' selectors
    fill_id_sources(out, site_map)   # #612: the id inputs of the repaired tools
    fill_output_schemas(out, site_map)   # #678: a repaired tool comes from the model without one
    # the errors of the kept draft, not the old ones: a fixed error must not stay and block publishing
    out.pop("validation_errors", None)
    if left := validate_scan_result(out, site_map):
        out["validation_errors"] = left
    out["review_notes"] += change_notes(draft, out, answer, failures, round_no)
    return out, usage, []
