"""Code checks on a tool design the agent proposes. Pure functions: no I/O, no browser, no model.

Step labels and values are data only; nothing here reads them as instructions.
"""
import re

from webmcp_forge_explorer.recorder import FlowRecording
from webmcp_forge_schema.units import graphql_ops

_NAME_RE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")
_TYPED = ("fill", "select", "check")
_TYPES = ("api_call", "dom_simulation")
_SEARCH_RE = re.compile(r"(search|find|filter|look_?up)(_|$)")   # the drafter refuses such a tool too (its _search_read_errors)


def _writes(rec: FlowRecording) -> list[dict]:
    return [r for r in rec.requests if r.get("role") == "write"]


def _body_fields(req: dict) -> set[str]:
    """Field names of a request body, from the scanner's inferred_schema.request.properties."""
    schema = (req.get("inferred_schema") or {}).get("request") or {}
    props = schema.get("properties") or {}
    return {str(k).lower() for k in props}


def check_tool_design(design: dict, rec: FlowRecording, existing: list[dict],
                      outcome: str = "completed") -> list[str]:
    """Return one plain sentence per problem; an empty list means the design is accepted. `outcome`
    is the flow's: a flow that stopped before Send always asks the person (consequential)."""
    msgs: list[str] = []
    steps = {s["id"]: s for s in rec.steps}
    inputs = design.get("inputs") or {}
    fixed = list(design.get("fixed") or [])
    kind = design.get("type")
    name = design.get("name") or ""

    if not _NAME_RE.match(name):
        msgs.append(f"name '{name}' must be snake_case (lowercase words joined by _).")
    elif any(t.get("name") == name for t in existing):
        msgs.append(f"name '{name}' is already used by another tool; pick a different name.")

    if kind not in _TYPES:
        msgs.append(f"type '{kind}' must be api_call or dom_simulation.")

    for iname, sid in inputs.items():
        if not isinstance(sid, str):
            msgs.append(f"input '{iname}' must point at one step id (a string).")
    for item in fixed:
        if not isinstance(item, str):
            msgs.append("fixed must be a list of step ids (strings).")
            break
    inputs = {k: v for k, v in inputs.items() if isinstance(v, str)}
    fixed = [f for f in fixed if isinstance(f, str)]
    covered = set(inputs.values()) | set(fixed)
    for sid in steps:
        if sid not in covered:
            msgs.append(f"step {sid} is not in inputs or fixed.")
    for sid in covered:
        if sid not in steps:
            msgs.append(f"step {sid} is not in the recording.")
    for iname, sid in inputs.items():
        s = steps.get(sid)
        if s is not None and s["kind"] not in _TYPED and not s.get("choices"):
            msgs.append(f"input '{iname}' points at {sid}, which is a {s['kind']}, "
                        f"not something typed or chosen: put {sid} in fixed. No new flow is needed.")

    if steps and all(s["kind"] == "extract" for s in steps.values()):
        if design.get("consequential"):
            msgs.append("the flow only reads, so consequential must be false.")
        if kind != "dom_simulation":
            msgs.append("the flow only reads, so the type must be dom_simulation (extract steps).")

    typed = [i for i, s in enumerate(rec.steps) if s["kind"] in _TYPED]
    if (kind == "dom_simulation" and typed and _SEARCH_RE.match(name)
            and not any(s["kind"] in ("extract", "click") or s.get("navigated_to") for s in rec.steps[typed[-1]:])):
        msgs.append("the flow types or chooses, but it reads no results after that, so the tool gives the agent nothing: "
                    "start a new flow, do the same steps, read the results with read_text (a list: every=true), "
                    "then end it and propose the tool.")

    writes = _writes(rec)
    if writes and not design.get("consequential"):
        msgs.append("the flow sends a write request, so consequential must be true.")
    if outcome == "stopped_before_send" and not design.get("consequential"):
        msgs.append("the flow stops before Send, so consequential must be true (the person is asked first).")

    if kind == "api_call":
        if len(writes) >= 2:
            msgs.append(f"an api_call can name only one write but the flow has {len(writes)} "
                        "(" + ", ".join(f"{w['method']} {w['path_template']}" for w in writes)
                        + "); use dom_simulation.")
        elif not writes:
            msgs.append("an api_call needs a recorded write request and this flow has none.")
        else:
            fields = _body_fields(writes[0])
            for iname in inputs:
                if iname.lower() not in fields:
                    msgs.append(f"input '{iname}' is not a field of the body of the write "
                                f"{writes[0]['method']} {writes[0]['path_template']}.")
            # Every body field must come from the visitor (an input). A field the page made up
            # (a token, a computed price) cannot be sent by an api_call; fixed steps do not count.
            unexplained = sorted(fields - {i.lower() for i in inputs})
            if unexplained:
                msgs.append(f"the body of {writes[0]['method']} {writes[0]['path_template']} has "
                            f"fields the visitor did not type ({', '.join(unexplained)}); "
                            "use dom_simulation.")
    return msgs


def footprint(rec: FlowRecording) -> frozenset:
    """The write (method, path_template) pairs (plus the GraphQL operations of a GraphQL write); with no write, the ordered (kind, selector) pairs,
    so a read and a click of the same element differ."""
    writes = _writes(rec)
    if writes:
        # #523: two mutations on POST /graphql are two tools; a REST write keeps its old (method, path) footprint
        return frozenset((w["method"], w["path_template"]) + ((graphql_ops(w),) if graphql_ops(w) else ()) for w in writes)
    return frozenset({("steps", tuple((s["kind"], s["css_selector"]) for s in rec.steps))})


def find_duplicate(rec: FlowRecording, tools: list[dict]) -> str | None:
    """Name of the tool (a dict with "name" and "footprint") that has the same footprint."""
    fp = footprint(rec)
    for t in tools:
        if frozenset(t.get("footprint") or ()) == fp:
            return t.get("name")
    return None
