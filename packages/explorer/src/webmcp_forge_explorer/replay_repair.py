"""`webmcp-forge-replay --repair N` (#486): replay, then the agent repairs what failed, then replay again (N at most 2).

Example: round 0 replays 12 tools; `add_to_cart` fails ("matches 9 elements") and `search` fails ("step 1
(fill input.q) is not on the page"). `sort_failures` sends `add_to_cart` to the agent (a wrong selector,
input or path: the site map has what a fix needs) and `search` to an explore experiment (an element that
is not on the page, or a selector that changes between page loads: the scan never recorded what makes it
appear, so the agent could only guess). The agent fixes `add_to_cart` (`webmcp_forge_drafter.repair`),
`search` becomes a rescan request of kind `explore` for `webmcp-forge-explore --rescan`, and round 1 replays the
whole draft again: a repaired tool passes only on that new replay, never on an earlier round's result.
The agent never gets a browser: it reads the site map with its read-only tools, as in its first run.
"""
from __future__ import annotations

import copy
import time
from collections.abc import Callable
from typing import Any

from webmcp_forge_schema.rescan import rescan_errors

from .replay import FAILED, PASSED, concrete_route, drop_replay_notes

MAX_ROUNDS = 2
MAX_RESCANS, MAX_EXPLORE = 10, 5   # the agent's caps (agent.number_rescans)
_EXPLORE = ("is not on the page", "failed on page load 2")


def sort_failures(draft: dict) -> tuple[dict[str, str], dict[str, str]]:
    """The failed `checks`, sorted: (to the agent, to an explore experiment); tool name -> reason. Only a
    DOM tool goes to explore: an API reason quotes the inputs, which may hold any words."""
    agent, explore = {}, {}
    tools = {t["name"]: t for t in draft["manifest"]["tools"]}
    for name, check in (draft.get("checks") or {}).items():
        if check["status"] != FAILED or name not in tools:
            continue
        dom = tools[name]["action"]["type"] == "dom_simulation"
        (explore if dom and any(x in check["reason"] for x in _EXPLORE) else agent)[name] = check["reason"]
    return agent, explore


def add_explore_requests(draft: dict, failures: dict[str, str], site_map: dict,
                         site_map_hash: str) -> tuple[dict, dict[str, str]]:
    """The draft with one rescan request of kind explore per failed tool (its page, its job, the reason),
    and the failures that got none, with why (no page, the caps, a list made for another site map). Those
    never go to the agent (it could only guess): each gets a review note to fix it by hand. A tool that
    already has its experiment gets no second one."""
    out = copy.deepcopy(draft)
    left: dict[str, str] = {}
    stale = bool(out.get("rescan_requests")) and out.get("rescan_site_map_sha256") != site_map_hash
    asks = out.setdefault("rescan_requests", [])
    pages = tuple(p["url"] for p in site_map["pages"])
    tools = {t["name"]: t for t in out["manifest"]["tools"]}
    for name, reason in failures.items():
        route = concrete_route(tools[name], pages)
        mark = f"(tool {name})"
        if not stale and any(a["kind"] == "explore" and mark in a["reason"] for a in asks):
            continue   # a stale list's request cannot run, so it falls to the note below
        n = max((int(a["id"][1:]) for a in asks), default=0) + 1
        ask = {"id": f"r{n}", "kind": "explore", "target": {"url": route or ""},
               "reason": f"Do this job on the page and record every click it needs {mark}: "
                         f"{tools[name]['description']} The replay failed: {reason}",
               "evidence": [{"page": (route or "").split("?")[0]}]}
        trial = {**out, "rescan_requests": asks + [ask], "rescan_site_map_sha256": site_map_hash}
        why = ("the draft's rescan requests were made for another site map" if stale else
               "no concrete page for its route" if route is None else
               f"the draft has {MAX_RESCANS} rescan requests" if len(asks) >= MAX_RESCANS else
               f"the draft has {MAX_EXPLORE} explore requests" if sum(a["kind"] == "explore" for a in asks) >= MAX_EXPLORE
               else "; ".join(rescan_errors(trial, site_map)))
        if why:
            left[name] = why
            out["review_notes"].append(f"code: {name}: the replay failed ({reason}); it needs an explore experiment, "
                                       f"but no rescan request could be added ({why}); fix it by hand")
            continue
        asks.append(ask)
        out["rescan_site_map_sha256"] = site_map_hash
    if not asks:
        del out["rescan_requests"]
    return out, left


def _count(draft: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for check in (draft.get("checks") or {}).values():
        out[check["status"]] = out.get(check["status"], 0) + 1
    return out


def replay_rounds(draft: dict, rounds: int, replay: Callable[[dict], dict], repair: Callable[..., Any],
                  site_map: dict, site_map_hash: str, *, log: Callable[[str], None] = print,
                  save: Callable[[dict], None] = lambda d: None) -> dict:
    """Replay, then up to `rounds` times: sort the failures, add explore requests, let `repair(draft,
    failures, round_no)` fix the rest (it returns the draft, the token usage and the errors that kept the
    old tools), and replay again. A tool sent to the agent that is still in the draft must pass that new
    replay: any other result (also "not checked", for a tool the fix made consequential) is a failed check.
    After the last replay the failures are sorted once more, for their explore requests. Stops early when
    nothing failed for the agent. `save` gets the draft after every step. Prints one line per replay and
    per repair, with the tokens and the time."""
    out = replay(draft)
    save(out)
    log(f"replay round 0: {_count(out)}")
    rounds = min(rounds, MAX_ROUNDS)
    for round_no in range(1, rounds + 2):
        to_agent, to_explore = sort_failures(out)
        out, left = add_explore_requests(out, to_explore, site_map, site_map_hash)
        if to_explore:
            log(f"repair {round_no}: to explore (rescan requests): {', '.join(sorted(set(to_explore) - set(left))) or 'none'}"
                + (f"; no request for {', '.join(left)} (a review note says why)" if left else ""))
        if round_no > rounds or not to_agent:
            save(out)
            log(f"repair {round_no}: nothing for the agent; done" if not to_agent else
                f"done after {rounds} rounds; still failed: {', '.join(to_agent)}")
            break
        start = time.monotonic()
        out, usage, errors = repair(out, to_agent, round_no)
        removed = set(to_agent) - {t["name"] for t in out["manifest"]["tools"]}
        out["review_notes"] = drop_replay_notes(out["review_notes"], removed)   # their old results say nothing now
        log(f"repair {round_no}: to the agent: {', '.join(to_agent)}; "
            f"{'not kept, the validator found ' + str(len(errors)) + ' new errors' if errors else 'kept'}; "
            f"{usage.input_tokens + usage.output_tokens} tokens, {time.monotonic() - start:.0f} s")
        out = replay(out)
        for name in set(to_agent) - removed:   # only a new pass proves a repair
            check = out["checks"].get(name) or {"status": FAILED, "reason": "no check"}
            if check["status"] != PASSED:
                out["checks"][name] = {"status": FAILED, "reason": f"repaired after replay round {round_no}, but the "
                                                                   f"new replay did not pass it: {check['reason']}"}
        save(out)
        log(f"replay round {round_no}: {_count(out)}")
    return out
