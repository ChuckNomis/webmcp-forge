"""The ten tools the explorer agent has besides the browser (DevTools MCP).

Example: the agent calls start_flow("buy a ticket"), clicks around, calls end_flow(why, outcome) and
gets the recorded steps back as text, then propose_tool(...) and gets "accepted" or a list of
problems. Every tool returns a plain string. Labels and values in recordings are only data.

`ToolContext.state` is a plain dict (a copy of the graph state). The tools change its lists in place
(`tasks`, `flows`, `notes`); the explore node reads them back after the task.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlparse

from langchain_core.tools import BaseTool, tool
from webmcp_forge_schema.templating import path_template

from webmcp_forge_explorer import state as task_state
from webmcp_forge_explorer.checks import check_tool_design, find_duplicate, footprint
from webmcp_forge_explorer.recorder import FlowRecording

OUTCOMES = ("completed", "stopped_at_payment", "stopped_before_send", "failed", "unfinished")
BEFORE_SEND = "stopped_before_send"
_FIELD_KINDS = ("fill", "select")
_INPUT_KINDS = (*_FIELD_KINDS, "check")   # steps that give a tool an input
MAX_AGENT_TASKS = 30   # tasks the agent may add with add_task in one run (like MAX_CHECK_TASKS)


@dataclass
class ToolContext:
    state: dict
    recorder: object
    clear_site_data: Callable[[], None]
    task_id: str
    open_name: str | None = None            # the flow started and not ended yet
    last_rec: FlowRecording | None = None   # the most recently ended flow of this task
    last_flow: dict | None = None           # its dict in state["flows"]
    ended: list[tuple[FlowRecording, dict]] = field(default_factory=list)   # every ended flow of this task, in order
    same_site: Callable[[str], bool] | None = None   # add_task: start URLs must be on the site
    no_new_tasks: bool = False   # --rescan (#375): only the agent's experiments run


def _fp_to_json(fp: frozenset) -> list:
    def conv(x):
        return [conv(i) for i in x] if isinstance(x, (tuple, list)) else x
    return sorted((conv(i) for i in fp), key=lambda i: json.dumps(i))


def _fp_from_json(items: list) -> frozenset:
    def conv(x):
        return tuple(conv(i) for i in x) if isinstance(x, list) else x
    return frozenset(conv(i) for i in items)


def _start_template(ctx: ToolContext, flow: dict) -> list[str]:
    pid = flow.get("start_page")
    for p in ctx.recorder.pages():
        if p["id"] == pid:
            return [path_template(p["url"])]
    return []


def _end(ctx: ToolContext, why: str, outcome: str, rec: FlowRecording | None = None) -> str:
    rec = rec if rec is not None else ctx.recorder.mark_flow_end()
    stop = rec.stopped_by   # per flow; recorder.stop_reason() is sticky for the whole run
    if stop:
        outcome = "failed" if stop.startswith("card field") else "stopped_at_payment"
    flows = ctx.state.setdefault("flows", [])
    flow = {
        "id": f"fl{len(flows) + 1}",
        "name": (ctx.open_name or "").strip() or (rec.name or "").strip() or "flow", "why": why,
        "task": ctx.task_id,
        "start_page": rec.steps[0].get("page_id") if rec.steps else None,
        "steps": [s["id"] for s in rec.steps],
        "request_ids": [r["id"] for r in rec.requests],
        "outcome": outcome, "stopped_by": rec.stopped_by, "tool": None,
        "footprint": _fp_to_json(footprint(rec)),
    }
    flows.append(flow)
    ctx.open_name = None
    ctx.last_rec, ctx.last_flow = rec, flow
    ctx.ended.append((rec, flow))
    return rec.summary_text()


def _before_send_refusal(rec: FlowRecording) -> str | None:
    """Why the open flow cannot end stopped_before_send, or None. A stop in the flow (a payment
    page, a card field) wins: _end then sets that outcome, so nothing is refused here. Otherwise the
    flow must have filled or chosen something and sent no write (a write means something was sent)."""
    if rec.stopped_by:
        return None
    sent = [f"{r['method']} {r['path_template']}" for r in rec.requests if r.get("role") == "write"]
    sent += [f"{w['method']} {urlparse(w['url']).path or '/'}" for w in rec.sent_writes]
    if sent:
        sent = ", ".join(dict.fromkeys(sent))
        return (f"Refused: the flow sent {sent}, so something was sent; end it as completed or "
                "unfinished. The flow is still open.")
    if not any(s.get("kind") in _FIELD_KINDS for s in rec.steps):
        return ("Refused: the flow filled nothing; stopped_before_send is for a form you filled and did "
                "not send. The flow is still open.")
    return None


def _read_selectors(ctx: ToolContext, name: str) -> list[str]:
    """The selectors the read tool `name`'s own flow read, in order (from its footprint)."""
    flow = next((f for f in ctx.state.get("flows", []) if (f.get("tool") or {}).get("name") == name), None)
    parts = [p for p in (flow or {}).get("footprint") or [] if isinstance(p, list) and p and p[0] == "steps"]
    return [pair[1] for p in parts for pair in p[1] if isinstance(pair, list) and len(pair) == 2]


def _step_kinds(ctx: ToolContext, name: str) -> list[str]:
    """The step kinds of the tool `name`'s own flow, in order (its footprint: ("steps", [(kind, selector), ...]))."""
    flow = next((f for f in ctx.state.get("flows", []) if (f.get("tool") or {}).get("name") == name), None)
    parts = [p for p in (flow or {}).get("footprint") or [] if isinstance(p, list) and p and p[0] == "steps"]
    return [pair[0] for p in parts for pair in p[1] if isinstance(pair, list) and pair]


def _only_reads(ctx: ToolContext, name: str) -> bool:
    """The tool `name` is a read tool: a non-consequential dom_simulation whose own flow's steps are all reads."""
    flow = next((f for f in ctx.state.get("flows", []) if (f.get("tool") or {}).get("name") == name), None)
    tool = (flow or {}).get("tool") or {}
    if tool.get("type") != "dom_simulation" or tool.get("consequential"):
        return False
    kinds = _step_kinds(ctx, name)
    return bool(kinds) and all(k == "extract" for k in kinds)


def close_open_flow(ctx: ToolContext) -> None:
    """End a flow the agent left open, as unfinished."""
    if ctx.open_name is not None:
        _end(ctx, "task ended with the flow open", "unfinished")


# Our own tools that act on the page: nodes.py puts them behind the browser tools' gate and pause.
ACTING_TOOLS = ("choose",)


def make_tools(ctx: ToolContext) -> list[BaseTool]:
    @tool
    def start_flow(name: str) -> str:
        """Start recording a flow (one thing a visitor does, such as buying a ticket). One at a time."""
        if ctx.open_name is not None:
            return f"A flow is already open ('{ctx.open_name}'). Call end_flow first."
        if not name.strip():
            return "Refused: give the flow a name (for example 'buy a ticket')."
        ctx.recorder.mark_flow_start(name)
        ctx.open_name = name
        return f"Flow '{name}' started."

    @tool
    def end_flow(why: str, outcome: str) -> str:
        """End the open flow. outcome is one of completed, stopped_at_payment, stopped_before_send
        (you filled a form the visitor sends themselves and did not press Send), failed, unfinished.
        Answers with the recorded steps and requests."""
        if ctx.open_name is None:
            return "There is no flow open. Call start_flow first."
        if outcome not in OUTCOMES:
            return f"outcome must be one of {', '.join(OUTCOMES)}; the flow is still open."
        if outcome == BEFORE_SEND:
            rec, refused = ctx.recorder.end_flow_unless(_before_send_refusal)
            if refused:
                return refused
            return _end(ctx, why, outcome, rec)
        return _end(ctx, why, outcome)

    @tool
    def read_text(label: str, starts_with: str, ends_with: str = "", every: bool = False) -> str:
        """Record that a visitor reads this text on the page (a job's title, its description).
        label names it ("job title"); starts_with is its first words as the page shows them; for a
        long block also give ends_with, its last words. every=true reads a list: mark one whole item
        (its first and last words) and every item like it is read (all the offers, all the rows of a
        price list). Answers the recorded step or Refused."""
        if ctx.open_name is None:
            return "Refused: there is no flow open; call start_flow first."
        if not label.strip():
            return "Refused: give the text a name (label), for example 'job title'."
        if len(" ".join(starts_with.split())) < 3:
            return "Refused: starts_with needs 3 characters or more, as the page shows them."
        answer = ctx.recorder.read_text(label.strip(), starts_with, ends_with, every)
        if isinstance(answer, str):
            return answer
        alike = answer.get("alike")
        note = (f" This block is 1 of {alike} alike blocks; to read them all (a list), call read_text "
                "again with every=true." if alike else "")
        for group in answer.get("choices") or []:
            note += (f" This page has a filter with no Send button ({', '.join(group)}): for a tool that "
                     "filters, choose each option once and read the list again after each.")
        return f'Recorded {answer["id"]}: extract {answer["css_selector"]} "{answer["value"]}"' + note

    @tool
    def choose(label: str) -> str:
        """Click a radio button or checkbox by its name as the page shows it (its label), for example
        "North". Use it when a click on a radio or checkbox did not change it: a styled choice can lie
        under another element. Answers what it did, or Refused."""
        if ctx.open_name is None:
            return "Refused: there is no flow open; call start_flow first."
        if not label.strip():
            return "Refused: give the name the page shows for the choice."
        return ctx.recorder.choose(label.strip())

    @tool
    def propose_tool(name: str, type: str, consequential: bool, description: str,
                     inputs: dict[str, str], fixed: list[str], differs_because: str = "") -> str:
        """Propose a tool for the flow you just ended. type is api_call or dom_simulation; inputs maps
        an input name to a step id; fixed lists the other step ids. If the answer says the design
        looks like another tool but it truly differs, propose again with differs_because filled in;
        another item of the same kind (another job, another product) does not differ: call same_as.
        Answers accepted or the problems."""
        if ctx.open_name is not None:
            return "End the open flow first."
        if ctx.last_rec is None or ctx.last_flow is None:
            return "There is no ended flow to propose a tool for."
        flow = ctx.last_flow
        if flow["start_page"] is None:
            return "This flow has no steps, so there is nothing to make a tool from."
        flows = ctx.state["flows"]
        others = [f for f in flows if f.get("tool") and f is not flow]
        design = {"name": name, "type": type, "consequential": consequential,
                  "description": description, "inputs": inputs, "fixed": fixed}
        problems = check_tool_design(design, ctx.last_rec, [f["tool"] for f in others], outcome=flow["outcome"])
        if problems:
            return "\n".join(problems)
        known = [{"name": f["tool"]["name"], "footprint": _fp_from_json(f["footprint"])}
                 for f in others]
        reason = differs_because.strip()
        dup = None if reason else find_duplicate(ctx.last_rec, known)
        if dup:
            where = next((f["tool"]["available_on"] for f in others
                          if f["tool"]["name"] == dup), [])
            return (f"This design looks like '{dup}' (starts at {', '.join(where) or 'unknown'}). "
                    "Call same_as to reuse it, or propose again with differs_because filled in "
                    "if it truly is a different tool.")
        flow["tool"] = {**design, "available_on": _start_template(ctx, flow)}
        if reason:
            flow["tool"]["differs_because"] = reason
        return "accepted"

    @tool
    def same_as(name: str) -> str:
        """Say the flow you just ended is the same tool as an existing one; adds this start page to it."""
        if ctx.open_name is not None:
            return "End the open flow first."
        if ctx.last_flow is None:
            return "There is no ended flow."
        if ctx.last_flow.get("tool"):
            return f"This flow already has its own tool '{ctx.last_flow['tool']['name']}'."
        target = next((f["tool"] for f in ctx.state["flows"]
                       if f.get("tool") and f["tool"]["name"] == name), None)
        if target is None:
            return f"There is no tool called '{name}'."
        reads = bool(ctx.last_rec and ctx.last_rec.steps
                     and all(s.get("kind") == "extract" for s in ctx.last_rec.steps))
        if reads and not _only_reads(ctx, name):
            return (f"Refused: this flow only reads, and '{name}' does more than read (it fills, clicks or "
                    "sends); propose a read tool for this flow instead.")
        if reads:
            mine = [s["css_selector"] for s in ctx.last_rec.steps]
            theirs = _read_selectors(ctx, name)
            if mine != theirs:
                # A family route needs the same reads on both pages (the agent's _recorded_on_siblings).
                ctx.last_flow["refused_same_as"] = name   # an accepted retry replaces this flow
                return (f"Refused: '{name}' reads {', '.join(theirs)}, and this flow read {', '.join(mine)}. "
                        "Start a new flow on this page and read the same blocks, "
                        "in the same order, with the same kind of words (a block by its first and last "
                        "words, or a paragraph by its first words, as on the first page), then call same_as.")
        typed = [k for k in _step_kinds(ctx, name) if k in _INPUT_KINDS]
        if typed and not any(s.get("kind") in _INPUT_KINDS for s in (ctx.last_rec.steps if ctx.last_rec else [])):
            # Lakeside run 4 (#361): a page read with two panel clicks was linked to the search tool.
            return (f"Refused: '{name}' fills in fields ({', '.join(dict.fromkeys(typed))}), and this flow "
                    "filled in nothing; propose a tool for this flow instead.")
        if ctx.last_flow["outcome"] == BEFORE_SEND and not target.get("consequential"):
            return (f"Refused: this flow stopped before Send, so its tool must ask the person first, and "
                    f"'{name}' is not consequential; propose a tool for this flow instead.")
        for t in _start_template(ctx, ctx.last_flow):
            if t not in target["available_on"]:
                target["available_on"].append(t)
        ctx.last_flow["same_as"] = name
        ctx.last_flow.pop("refused_same_as", None)
        for f in ctx.state["flows"]:   # the refused tries of this task: finish leaves them out
            if (f is not ctx.last_flow and f.get("task") == ctx.task_id and not f.get("same_as")
                    and f.get("refused_same_as") == name and not f.get("tool")):
                f["replaced_by"] = ctx.last_flow["id"]
        return f"Noted: this flow is '{name}'; it is available on {', '.join(target['available_on'])}."

    @tool
    def add_task(goal: str, start_url: str) -> str:
        """Add a new thing to explore later (a goal and the URL to start from)."""
        try:
            parts = urlparse(start_url)
            web = parts.scheme in ("http", "https") and bool(parts.hostname)
        except ValueError:   # "http://[bad"
            web = False
        if ctx.no_new_tasks:
            return "Refused: this run does only the experiments it was given; save what you saw with note."
        if not goal.strip() or not web:
            return "Refused: give a goal and a full http or https start_url."
        if ctx.same_site is not None and not ctx.same_site(start_url):
            return "Refused: start_url must be a page of this site."
        if sum(t.get("source") == "agent" for t in ctx.state.get("tasks", [])) >= MAX_AGENT_TASKS:
            return f"Refused: the agent already added {MAX_AGENT_TASKS} tasks in this run."
        return task_state.add_task(ctx.state, goal, start_url, "agent")

    @tool
    def give_up(reason: str) -> str:
        """Give up the current task and say why."""
        for t in ctx.state.get("tasks", []):
            if t["id"] == ctx.task_id:
                t["outcome"], t["result"] = "gave_up", reason   # check makes it the status
        return "Task given up."

    @tool
    def clear_site_data() -> str:
        """Clear cookies and storage of the site (a fresh visitor)."""
        ctx.clear_site_data()
        return "cleared"

    @tool
    def note(text: str) -> str:
        """Save a short note for later tasks (kept to 300 characters)."""
        ctx.state.setdefault("notes", []).append(text[:300])
        return "noted"

    return [start_flow, end_flow, read_text, choose, propose_tool, same_as, add_task, give_up, clear_site_data, note]
