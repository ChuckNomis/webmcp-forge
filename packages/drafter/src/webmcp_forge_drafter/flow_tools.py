"""Code builds a flow's tool from the explorer's recording; the model only names it.

Example: on the job board the explorer picked a field, picked a region and pressed Find (flow fl1,
design `search_jobs`). `base_flow_tool(fl1, site_map)` gives the whole tool: the recorded steps with
their selectors exactly as recorded, the inputs with the form's option values as their `enum` (the
encoded region slugs, copied, never retyped), `available_on` from the design, and `consequential`
from the design and what the steps sent. It also lists the steps the model may leave out (a click
that only closes a cookie banner, a click that opens one example result) and, when code cannot build
a tool, says why in a skip reason.

Plan: docs/plans/2026-10-30-code-built-flow-tools.md. Built so far: step 1, for
`dom_simulation` designs. Nothing calls it yet (planned: the model's small answer, then the single
and unit flows).
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .family_routes import _one_tool_draft
from .limits import form_limits
from .site_index import (BEFORE_SEND, control_selectors, inputs_by_name, is_file_field, is_fixed_check, is_tool_design,
                         link_field, payment_stop, suggested_steps)
from .validate import CODE_NOTE, _floor_errors, _floor_flows, _footprint, _SelectorIndex, validate_scan_result

# A click on a cookie or consent banner that closes it: its selector or label names the banner
# (cookie, consent, GDPR, עוגי, קוקי) and a closing answer (accept, reject, close, OK, אישור, ...),
# and nothing in either says it opens more of the banner (settings, preferences, manage, more, ...):
# `button#cookie-consent-acf-accept` with the label "אישור" is one, `button#cookie-settings` is not.
# Any case. Keep the lists small: a match only lets the model leave the click out, never drops it.
_COOKIE = re.compile(r"cookie|consent|gdpr|עוגי|קוקי", re.IGNORECASE)
_CLOSES = re.compile(r"accept|agree|allow|reject|decline|deny|dismiss|close|ok|got it|"
                     r"אישור|אשר|מסכים|מאשר|דחה|דחייה|סגור|סגירה", re.IGNORECASE)
_OPENS_MORE = re.compile(r"setting|preference|manage|customi[sz]|option|more|choice|"
                         r"הגדר|העדפ|ניהול|עוד", re.IGNORECASE)
_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
CONFIDENCE = 0.8


@dataclass(frozen=True)
class OptionalStep:
    """A step the model may leave out (plan decision: only steps from this list)."""
    step: str  # the step id, s3
    why: str
    with_later: bool  # leaving it out also leaves out every step after it (the tool ends before it)


@dataclass
class FlowBase:
    """What code built for one flow design: a tool and its evidence, or a skip reason."""
    flow_id: str
    tool: dict[str, Any] | None
    evidence: dict[str, Any] | None
    optional: list[OptionalStep] = field(default_factory=list)
    skip: str | None = None  # code cannot build a tool: the reason (starts with "code: ")
    also_skip: str | None = None  # a tool was built, and the flow needs a skip too (a fixed check step)


def _skipped(flow: dict[str, Any], reason: str) -> FlowBase:
    return FlowBase(flow["id"], None, None, skip=CODE_NOTE + reason)


def _tool_name(name: str) -> str:
    """The design's name as a manifest tool name (lower case, letters, digits and `_`, 64 at most)."""
    if _NAME.match(name) and len(name) <= 64:
        return name
    clean = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_")
    clean = re.sub(r"^[^a-z]+", "", clean)
    return (clean or "flow_tool")[:64]


def _input_schema(field_: dict[str, Any] | None, step: dict[str, Any], forms: list[dict[str, Any]],
                  link: dict[str, Any] | None) -> dict[str, Any]:
    """One input: a string, the field's options as an enum (a select with a fixed list), its limits.
    A check step's input is a boolean: the loader sets one box from true or false (#240)."""
    out: dict[str, Any] = {"type": "boolean" if step["kind"] == "check" else "string"}
    label = ((field_ or {}).get("label") or step.get("label") or "").strip()
    if label:
        out["description"] = label
    if field_ is None or step["kind"] == "check":
        return out
    loaded = (field_.get("loaded_by_page") or {}).get("what") == "options"
    if step["kind"] == "select" and field_.get("type") == "select" and field_.get("options") and not loaded:
        out["enum"] = list(field_["options"])
        return out
    limits = {k: v for k, v in (field_.get("constraints") or {}).items() if v is not None}
    if isinstance(limits.get("minlength"), int):
        out["minLength"] = limits["minlength"]
    if isinstance(limits.get("maxlength"), int):
        out["maxLength"] = limits["maxlength"]
    if isinstance(limits.get("pattern"), str) and limits["pattern"]:
        out["pattern"] = limits["pattern"]
    for limit in form_limits(link["form"]) if link else []:  # what the page's own messages said
        if limit.field != field_["name"]:
            continue
        have = out.get(limit.keyword)
        if have is None or (limit.value > have if limit.keyword == "minLength" else limit.value < have):
            out[limit.keyword] = limit.value
    return out


def _risk(tool_steps: list[dict[str, Any]], page_ids: list[str], form_ids: list[str], site_map: dict[str, Any],
          steps_index: _SelectorIndex, requests: dict[str, dict[str, Any]]) -> tuple[bool, bool]:
    """(must be consequential, changes state), judged as the validator's approval rules judge it:
    a cited form, or a form or control a step is on (a control on the evidence's pages, on any page
    when none is known), that is irreversible, or a step whose recorded
    step sent a write (a request the guard stopped as irreversible or payment counts as
    irreversible), must be consequential; any risk other than `safe` changes state."""
    selectors = [st["selector"] for st in tool_steps if st.get("selector") and st["op"] != "extract"]  # a read touches nothing
    clicks = {st["selector"] for st in tool_steps if st["op"] in ("click", "open") and st.get("selector")}
    risky: list[str] = []
    for f in site_map["forms"]:
        if f["id"] in form_ids or any(s in selectors for s in (f["selector"], f.get("submit_selector"), f.get("css_selector"),
                                        f.get("submit_css_selector")) if s):
            risky.append(f["risk"])
    for a in site_map["actions"]:
        if (not page_ids or a["page_id"] in page_ids) and any(s in clicks for s in (a["selector"], a.get("css_selector")) if s):
            risky.append(a["risk"])
    write = False
    for sel in dict.fromkeys(selectors):
        for rid in dict.fromkeys(r for s in steps_index.maybe(sel) for r in s["request_ids"]):
            req = requests.get(rid)
            if req is None:
                continue
            if req.get("blocked_reason") in ("block_irreversible", "block_payment"):
                risky.append("irreversible")
            elif req["method"] not in ("GET", "HEAD"):
                write = True
                risky.append("mutating")
    return "irreversible" in risky or write, any(r != "safe" for r in risky)


def _closes_banner(step: dict[str, Any]) -> bool:
    """A click that closes a cookie or consent banner (see _COOKIE, _CLOSES, _OPENS_MORE)."""
    text = f"{step.get('css_selector') or ''} {step.get('label') or ''}"
    return bool(_COOKIE.search(text) and _CLOSES.search(text) and not _OPENS_MORE.search(text))


def _optional_steps(doc: dict[str, Any], steps: dict[str, dict[str, Any]], inputs: set[str]) -> list[OptionalStep]:
    """The steps the model may leave out: a fixed click that only closes a cookie or consent banner
    (it did not navigate; _closes_banner), and a click that opens one example result (suggested_steps'
    `instance_specific`; the tool then ends before it)."""
    flagged = {f["step"]: f["why"] for f in doc.get("instance_specific") or []}
    out = []
    for sid in doc["suggested_steps_from"]:
        step = steps[sid]
        if sid in flagged:
            out.append(OptionalStep(sid, f"opens one example result ({flagged[sid]})", with_later=True))
        elif step["kind"] == "click" and sid not in inputs and not step.get("navigated_to") and _closes_banner(step):
            out.append(OptionalStep(sid, "a click that only closes a cookie or consent banner", with_later=False))
    return out


def base_flow_tool(flow: dict[str, Any], site_map: dict[str, Any]) -> FlowBase:
    """The tool code builds from one flow design (`is_tool_design`), or a skip with code's reason.

    The site map is never changed: the tool is made of copies.
    """
    if not is_tool_design(flow):
        raise ValueError(f"{flow['id']} is not a tool design")
    design = flow["tool"]
    if design["type"] != "dom_simulation":
        return _skipped(flow, f"flow {flow['id']}'s design is an {design['type']}; code builds only "
                              "dom_simulation designs so far")
    steps = {s["id"]: s for s in site_map.get("steps") or []}
    requests = {r["id"]: r for r in site_map["requests"]}
    parts = urlsplit(site_map["scan"]["target_url"])
    origin = f"{parts.scheme}://{parts.netloc}"
    forms = site_map["forms"]
    doc = copy.deepcopy(suggested_steps(flow, steps, requests, forms=forms,
                                        controls=control_selectors(site_map), origin=origin,
                                        flows=site_map["flows"]))
    kept = doc["suggested_steps_from"]
    if not doc["suggested_steps"]:
        return _skipped(flow, f"flow {flow['id']} has no step a tool can do: " + "; ".join(doc.get("left_out") or []))
    shaky = next((sid for sid in kept if steps[sid].get("unstable")), None)
    if shaky:
        return _skipped(flow, f"flow {flow['id']}'s step {shaky} has a selector that changed on a new load "
                              "of its page (unstable); a tool built on it would not find its element")

    # Inputs: each design input still used by a kept step, in step order.
    used = {name: sid for name, sid in inputs_by_name(flow).items()
            if sid in kept and any(st.get("value") == "{{" + name + "}}" for st in doc["suggested_steps"])}
    props: dict[str, Any] = {}
    form_ids: list[str] = []
    for name, sid in sorted(used.items(), key=lambda kv: kept.index(kv[1])):
        step = steps[sid]
        link = link_field(step, forms)
        fld = link["field"] if link else None
        if fld is not None and is_file_field(fld):
            return _skipped(flow, f"flow {flow['id']}'s input {name} fills the file box {fld['name']}; the loader "
                                  "cannot attach a file")
        if fld is not None and fld.get("hidden"):
            return _skipped(flow, f"flow {flow['id']}'s input {name} fills the hidden field {fld['name']} "
                                  "(a spam trap)")
        props[name] = _input_schema(fld, step, forms, link)
        if link:
            form_ids += [link["form"]["id"], *link["same_in"]]

    pages = {p["id"]: p for p in site_map["pages"]}
    page_ids = list(dict.fromkeys([flow["start_page"], *(steps[sid]["page_id"] for sid in kept)]))
    page_ids = [p for p in page_ids if p in pages]
    request_ids = list(dict.fromkeys(r for sid in kept for r in steps[sid]["request_ids"] if r in requests))

    steps_index = _SelectorIndex()
    for st in site_map.get("steps") or []:
        steps_index.add(st["css_selector"], st)
    form_ids = list(dict.fromkeys(form_ids))
    must, changes = _risk(doc["suggested_steps"], page_ids, form_ids, site_map, steps_index, requests)
    # The floors exactly as the validator holds them (_floor_errors): a tool that cites or uses a
    # consequential design, or touches where a flow hit the payment page (a step, a navigate, a
    # request), must ask. Asked with an unapproved tool, any floor that holds gives an error.
    action = {"type": "dom_simulation", "steps": doc["suggested_steps"]}
    floor = bool(_floor_errors(design["name"], {"consequential": False}, {"flow_ids": [flow["id"]]},
                               _footprint(action, None, pages), _floor_flows(site_map, steps, requests, origin)))
    consequential = (bool(design["consequential"]) or flow["outcome"] in ("stopped_at_payment", BEFORE_SEND)
                     or must or floor)

    routes = list(dict.fromkeys(design.get("available_on") or []))
    if not routes and flow["start_page"] in pages:
        routes = [pages[flow["start_page"]]["route_template"]]
    tool: dict[str, Any] = {
        "name": _tool_name(design["name"]),
        "description": ((design.get("description") or "").strip() or flow["name"])[:499],
        "input_schema": {"type": "object", "properties": props, "additionalProperties": False},
        "annotations": {"readOnlyHint": not (consequential or changes)},
        "consequential": consequential,
        "action": action,
    }
    if props:
        tool["input_schema"]["required"] = list(props)
    if consequential:
        tool["requires_end_user_approval"] = True
    if routes:
        tool["available_on"] = routes
    evidence = {"page_ids": page_ids, "form_ids": form_ids, "action_ids": [],
                "request_ids": request_ids, "flow_ids": [flow["id"]], "step_ids": list(kept),
                "tier_reason": f"{CODE_NOTE}built from the explorer's flow {flow['id']} ({flow['name']}).",
                "confidence": CONFIDENCE}
    stop = payment_stop(flow, steps, requests)  # the same fixed checks flow_coverage_errors asks a skip for
    check = next((sid for i, sid in enumerate(flow["steps"])
                  if is_fixed_check(flow, steps.get(sid) or {}) and (stop is None or i < stop)), None)
    also_skip = (f"{CODE_NOTE}flow {flow['id']} has a fixed check step ({check}): no manifest step sets a fixed "
                 "checkbox safely, so the tool does only the steps before it") if check else None
    return FlowBase(flow["id"], tool, evidence, _optional_steps(doc, steps, set(used.values())), None, also_skip)


def base_errors(base: FlowBase, site_map: dict[str, Any]) -> list[str]:
    """What the validator still says about the tool code built, alone in a draft (`whole_draft=False`:
    the rules that look at the whole site, such as coverage, are left out). [] for a skip. Every error
    counts, also one outside the tool (its evidence): the draft holds nothing else.

    Code copies the recording, so most rules pass by construction. What is left needs the model's
    choice (leave out a click on one example result) or a rule about another part of the site (the
    same button is where another flow hit the payment page, a form with a file box).
    """
    if base.tool is None:
        return []
    origin = "{0.scheme}://{0.netloc}".format(urlsplit(site_map["scan"]["target_url"]))
    draft = _one_tool_draft(copy.deepcopy(base.tool), {base.tool["name"]: copy.deepcopy(base.evidence)}, [],
                            site_map, origin, None)
    return validate_scan_result(draft, site_map, whole_draft=False)
