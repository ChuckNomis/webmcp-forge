"""Read-only, queryable view of a site-map. Everything here is plain data lookup."""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from functools import cached_property
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from webmcp_forge_schema.sites import same_site
from webmcp_forge_schema.templating import path_template
from webmcp_forge_schema.units import action_key, body_action, body_action_label, form_key, graphql_ops, request_families

from .route_text import readable
from .schema_gen import base_tool


MAX_IDS_PER_ROW = 5


def _group(items: list[dict[str, Any]], key_fn, row_fn, members_fn=None) -> list[dict[str, Any]]:
    """Collapse items with the same key into one row (first item's fields) plus count, ids and page_ids.

    `members_fn(members)`, when given, adds fields that depend on the whole group.
    The site-map itself is never changed; this only shapes what the model reads. Every id stays valid.
    """
    groups: dict[Any, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(key_fn(item), []).append(item)
    rows = []
    for members in groups.values():
        ids = [m["id"] for m in members]
        row = row_fn(members[0])
        if members_fn:
            row.update(members_fn(members))
        row["count"] = len(members)
        row["ids"] = ids[:MAX_IDS_PER_ROW]
        if len(ids) > MAX_IDS_PER_ROW:
            row["more_ids"] = len(ids) - MAX_IDS_PER_ROW
        pages = list(dict.fromkeys(m["page_id"] for m in members if m.get("page_id")))
        if pages:
            row["page_ids"] = pages
        rows.append(row)
    return rows


def _filled_lists(requests: list[dict[str, Any]]) -> dict[str, Any]:
    """`fill_source` of a list_requests row (#693): the requests whose answer filled a list of a form, once per
    form, field and lists."""
    found: dict[tuple, dict[str, Any]] = {}
    for r in requests:
        source = r.get("fill_source") or {}
        if source.get("filled"):
            found.setdefault((r["triggered_by"], source["field"], *source["filled"]),
                             {"id": r["id"], "triggered_by": r["triggered_by"], **source})
    out: dict[str, Any] = {"fill_source": list(found.values())[:MAX_IDS_PER_ROW]} if found else {}
    if len(found) > MAX_IDS_PER_ROW:
        out["more_fill_sources"] = len(found) - MAX_IDS_PER_ROW
    return out


def is_quiet_link(action: dict[str, Any]) -> bool:
    """A plain `safe` link with no recorded effect: no request, no navigation, no page change.

    Such links are how the crawler found other pages; the pages themselves are in list_pages and
    their forms/requests are where tools come from. Buttons and anything riskier than `safe` are
    never quiet, so nothing that could matter is hidden by default.
    """
    if action["role"] != "link" or action["risk"] != "safe":
        return False
    result = action.get("result") or {}
    return not (result.get("request_ids") or result.get("navigated_to") or result.get("dom_changed"))


def is_rejected(request: dict[str, Any]) -> bool:
    """The site answered with a validation-style error (400-499, not 401/403).

    The scanner fills forms with fake values, so a 400/422 often carries the site's real rules
    ("Message must be between 20 and 2000 characters"). The agent should read them.
    """
    return 400 <= request["status"] <= 499 and request["status"] not in (401, 403)


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def _summarize_object(schema: dict[str, Any], max_chars: int) -> dict[str, Any]:
    out: dict[str, Any] = {"type": schema.get("type"), "properties": {}, "summarized": True}
    props = schema.get("properties") or {}
    for key, sub in props.items():
        out["properties"][key] = {"type": sub.get("type")} if isinstance(sub, dict) else {}
        if _size(out) > max_chars - 30:  # leave room for "more_properties"
            del out["properties"][key]
            out["more_properties"] = len(props) - len(out["properties"])
            break
    return out


def _branch_key(schema: dict[str, Any]) -> str | None:
    """`anyOf` or `oneOf` when the schema is a list of alternatives (and has no properties)."""
    if schema.get("properties"):
        return None
    return next((k for k in ("anyOf", "oneOf") if isinstance(schema.get(k), list)), None)


def _summarize_branches(schema: dict[str, Any], key: str, max_chars: int) -> dict[str, Any]:
    """The first alternatives that fit (each one summarized itself if big), and how many are left."""
    branches = schema[key]
    out: dict[str, Any] = {"type": schema["type"]} if "type" in schema else {}
    out.update({key: [], "summarized": True})
    for branch in branches:
        room = max_chars - _size(out) - 30  # leave room for "more_branches"
        out[key].append(summarize_schema(branch, room) if isinstance(branch, dict) else branch)
        if _size(out) > max_chars - 30:
            out[key].pop()
            break
    if len(out[key]) < len(branches):
        out["more_branches"] = len(branches) - len(out[key])
    return out


def _summarize(schema: dict[str, Any], max_chars: int) -> dict[str, Any]:
    key = _branch_key(schema)
    return _summarize_branches(schema, key, max_chars) if key else _summarize_object(schema, max_chars)


def summarize_schema(schema: dict[str, Any] | None, max_chars: int = 2000) -> dict[str, Any] | None:
    """The schema itself when its JSON fits in max_chars; otherwise only its keys and their types.

    A big response schema (a shop's product JSON) would otherwise push get_request past the output
    cap and cut off base_input_schema and request_template, the parts the model must start from.
    The summary keeps as many keys as fit and says how many more there are (more_properties).
    A schema made of alternatives (`anyOf` / `oneOf`) keeps its first branches the same way and
    says how many more there are (more_branches).
    """
    if schema is None or _size(schema) <= max_chars:
        return schema
    if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        items = _summarize(schema["items"], max_chars - _size({"type": "array", "items": {},
                                                               "summarized": True}))
        return {"type": "array", "items": items, "summarized": True}
    return _summarize(schema, max_chars)


def _unknown(item_id: str) -> dict[str, str]:
    return {"error": f"unknown id {item_id}"}


def is_file_field(fld: dict[str, Any]) -> bool:
    """An `<input type=file>`. The loader never sets one (planField: "type file is never filled"), so a
    tool cannot attach a file."""
    return fld.get("type") == "file"


# Words with which a page says a file box may stay empty: "Requirements (optional)", "קורות חיים
# (לא חובה)". Whole words only, any case. Keep this list small: a match lets a tool leave the file
# out (with a review note), so a wrong match sends a form without a file the site may need.
OPTIONAL_FILE_WORDS = ("optional", "אופציונלי", "אופציונאלי", "לא חובה", "רשות")
# A whole word: no letter, digit or underscore just before or after (`not_optional`, `optional2` do
# not count).
_OPTIONAL_WORD = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, OPTIONAL_FILE_WORDS)) + r")(?!\w)",
                            re.IGNORECASE)


def _plain_words(text: str) -> str:
    """The text as a reader sees it: invisible format marks (Unicode category Cf: the bidi marks
    U+200E, U+200F, U+202A-U+202E, U+2066-U+2069, U+061C, and the zero-width ones) are dropped, so
    `ה` + U+200F + `רשות` is the one word `הרשות`, and any run of spaces is one space, so `לא` +
    two spaces + `חובה` is `לא חובה`."""
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Cf").split())


def says_optional(fld: dict[str, Any]) -> bool:
    """True when the field's label or placeholder (what the site map records of the page's words; the
    scanner's label also takes aria-label) has one of OPTIONAL_FILE_WORDS as a whole word, after
    _plain_words."""
    return any(_OPTIONAL_WORD.search(_plain_words(fld.get(key) or "")) for key in ("label", "placeholder"))


def _form_hints(form: dict[str, Any]) -> dict[str, Any]:
    """Short hints for list_forms, only when present: the card fields (`sensitive`), the file upload
    fields (`file_fields`) and whether the page showed a message after the scanner's short-text probe
    (get_form has the text)."""
    hints: dict[str, Any] = {}
    sensitive = [x["name"] for x in form["fields"] if x.get("sensitive")]
    if sensitive:
        hints["sensitive_fields"] = sensitive
    files = [x["name"] for x in form["fields"] if is_file_field(x)]
    if files:
        hints["file_fields"] = files
    if form.get("probe_messages"):
        hints["has_probe_messages"] = True
    return hints


BEFORE_SEND = "stopped_before_send"
DESIGN_OUTCOMES = ("completed", "stopped_at_payment", BEFORE_SEND)


def is_tool_design(flow: dict[str, Any]) -> bool:
    """A flow whose tool design the agent edits into a tool: outcome `completed`,
    `stopped_at_payment` or `stopped_before_send`, and a `tool`. A design that stopped at payment
    becomes a tool that ends before the payment step, one that stopped before Send a tool that fills
    the form and stops after its last field; both are always consequential with approval (the
    validator checks it). Every other flow (no tool, failed, unfinished) is evidence only."""
    return flow["outcome"] in DESIGN_OUTCOMES and bool(flow.get("tool"))


def payment_stop(flow: dict[str, Any], steps: dict[str, dict[str, Any]],
                 requests: dict[str, dict[str, Any]]) -> int | None:
    """For a flow that ended `stopped_at_payment`: the index (in `flow["steps"]`) of the step that hit
    the payment page, the first one with a request the guard blocked as `block_payment`. The last
    step when no step says so (safe choice: the tool may not end on it), but not a text box or select it only filled when
    the guard stopped nothing (`stopped_by`): the explorer stopped before the payment button, so None, as for any
    other flow (see stops_before_send)."""
    if flow["outcome"] != "stopped_at_payment" or not flow["steps"]:
        return None
    for i, sid in enumerate(flow["steps"]):
        step = steps.get(sid) or {}
        if any((requests.get(r) or {}).get("blocked_reason") == "block_payment" for r in step.get("request_ids") or []):
            return i
    last = steps.get(flow["steps"][-1]) or {}
    if (last.get("kind") in ("fill", "select") and not flow.get("stopped_by")
            and not last.get("request_ids") and not last.get("navigated_to")):
        return None
    return len(flow["steps"]) - 1


def stops_before_send(flow: dict[str, Any], steps: dict[str, dict[str, Any]],
                      requests: dict[str, dict[str, Any]]) -> bool:
    """The explorer filled a form and did not press its button: outcome `stopped_before_send`, or
    `stopped_at_payment` with no step at the payment page (it stopped before "Pay")."""
    return flow["outcome"] == BEFORE_SEND or (flow["outcome"] == "stopped_at_payment"
                                              and payment_stop(flow, steps, requests) is None)


_POSITIONAL_PART = re.compile(r":nth-[a-z-]+\([^)]*\)")
_LONG_NUMBER_IN_SELECTOR = re.compile(r"\d{4,}")
_LONG_NUMBER_IN_LABEL = re.compile(r"\d{5,}")


def _number_shape(selector: str) -> str:
    return re.sub(r"\d+", "#", _POSITIONAL_PART.sub("", selector))


def instance_specific(selector: str, labels: list[str], others: set[str]) -> str | None:
    """Why a click looks like it opens one example result (one job, one product), or None.

    A number of 4 or more digits in the selector (not inside `:nth-of-type(...)`), or of 5 or more
    digits in its label: `a#collapse_heading_1000001`. Or the selector differs from another
    control's selector (`others`) only by a number: `a#job-12` next to `a#job-13`.
    """
    bare = _POSITIONAL_PART.sub("", selector)
    found = _LONG_NUMBER_IN_SELECTOR.search(bare)
    if found:
        return f"a long number in its selector: {found.group(0)}"
    for label in labels:
        found = _LONG_NUMBER_IN_LABEL.search(label or "")
        if found:
            return f"a long number in its label: {found.group(0)}"
    if re.search(r"\d", bare):
        shape = _number_shape(selector)
        if any(o != selector and _number_shape(o) == shape for o in others):
            return "it differs from another control only by a number"
    return None


def control_selectors(site_map: dict[str, Any]) -> set[str]:
    """Every CSS selector of a control in the site map (actions, form fields, recorded steps)."""
    found = {a["css_selector"] for a in site_map["actions"] if a.get("css_selector")}
    found |= {fld["css_selector"] for f in site_map["forms"] for fld in f["fields"] if fld.get("css_selector")}
    found |= {s["css_selector"] for s in site_map.get("steps") or [] if s.get("css_selector")}
    return found


_NAME_ATTR = re.compile(r"""\[\s*name\s*=\s*(['"]?)([^'"\]]+)\1\s*\]""")
_FIELD_SIGNATURE = ("name", "type", "options", "option_labels", "constraints", "loaded_by_page",
                    "opener_selector", "outer_opener_selectors")  # an opener (#231) is part of what a field is


def _strip_tag(selector: str) -> str:
    """`input#email` -> `#email`: a tag name in front of an id or an attribute is dropped."""
    return re.sub(r"^[a-z][a-z0-9-]*(?=[#\[])", "", selector.strip(), flags=re.IGNORECASE)


def link_field(step: dict[str, Any], forms: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The scanner's form field a recorded fill or select step filled, or None.

    Only fields of forms on the step's page, and of the right kind (a select step: a select field;
    a fill step: any other field). The rules go from the most precise to the least; the first that
    finds a field wins: `selector` (the step's selector is the field's, also `input#email` for
    `#email`), `name` (the step's selector says `[name="x"]`), `label` (the step's label is the
    field's label or placeholder, any case), `value` (select only: the recorded value is one of the
    field's options). When a rule finds fields that differ (other options or limits) there is no
    link. The same field in several copies of one form (a search box in the header and in the page)
    is one link; `same_in` lists the other forms.
    """
    return _link(step, forms)[0]


def link_is_ambiguous(step: dict[str, Any], forms: list[dict[str, Any]]) -> bool:
    """True when link_field found fields for the step but they differ, so it gave no link."""
    return _link(step, forms)[1]


def _link(step: dict[str, Any], forms: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, bool]:
    kind = step.get("kind")
    if kind not in ("fill", "select"):
        return None, False
    pairs = [(f, fld) for f in forms if step.get("page_id") in (None, f["page_id"]) for fld in f["fields"]
             if (fld.get("type") == "select") == (kind == "select")]
    sel = (step.get("css_selector") or "").strip()
    name = _NAME_ATTR.search(sel)
    label = (step.get("label") or "").strip().casefold()
    value = step.get("value") or ""
    rules = [
        ("selector", lambda fld: sel != "" and (sel in (fld.get("css_selector"), fld.get("selector"))
                                               or _strip_tag(sel) == _strip_tag(fld.get("css_selector") or "-"))),
        ("name", lambda fld: name is not None and fld.get("name") == name.group(2)),
        ("label", lambda fld: label != "" and label in {(fld.get("label") or "").strip().casefold(),
                                                       (fld.get("placeholder") or "").strip().casefold()}),
        ("value", lambda fld: kind == "select" and value != "" and value in (fld.get("options") or [])),
    ]
    for how, test in rules:
        found = [(f, fld) for f, fld in pairs if test(fld)]
        if not found:
            continue
        signatures = {json.dumps([fld.get(k) for k in _FIELD_SIGNATURE], sort_keys=True) for _, fld in found}
        if len(signatures) > 1:
            return None, True
        form, fld = found[0]
        return {"form": form, "field": fld, "linked_by": how,
                "same_in": list(dict.fromkeys(f["id"] for f, _ in found[1:] if f["id"] != form["id"]))}, False
    return None, False


MAX_OPTIONS_SHOWN = 60


def _field_summary(sid: str, link: dict[str, Any]) -> dict[str, Any]:
    """What an input needs from its form field: the options (values and labels), limits, required."""
    fld = link["field"]
    out: dict[str, Any] = {"step": sid, "form_id": link["form"]["id"], "field": fld["name"],
                           "type": fld.get("type"), "label": fld.get("label"), "required": fld.get("required")}
    options = fld.get("options") or []
    if options:
        out["options"] = options[:MAX_OPTIONS_SHOWN]
        if fld.get("option_labels"):
            out["option_labels"] = fld["option_labels"][:MAX_OPTIONS_SHOWN]
        if len(options) > MAX_OPTIONS_SHOWN:
            out["more_options"] = len(options) - MAX_OPTIONS_SHOWN
    limits = {k: v for k, v in (fld.get("constraints") or {}).items() if v is not None}
    if limits:
        out["constraints"] = limits
    if fld.get("loaded_by_page"):
        out["loaded_by_page"] = fld["loaded_by_page"]
    if is_file_field(fld):
        out["file_upload"] = True
    out["linked_by"] = link["linked_by"]
    if link["same_in"]:
        out["same_in"] = link["same_in"]
    return out


def is_fixed_check(flow: dict[str, Any], step: dict[str, Any]) -> bool:
    """A check step that is no input of the flow's design: no manifest step sets it safely (a click
    toggles the box, and a select step sets a box only from a true/false input, #240)."""
    return step.get("kind") == "check" and step.get("id") not in (flow["tool"].get("inputs") or {}).values()


def opening_clicks(flow: dict[str, Any], steps: dict[str, dict[str, Any]],
                   flows: list[dict[str, Any]]) -> list[str]:
    """#490: the clicks the explorer made just before the flow, in no flow, on its start page, with no
    request and no page change: they open what the flow uses (the real search box behind a fake one,
    a drawer). `steps` is in recorded order. Ids in order; [] when there is none, and for a flow that
    only reads (its extract steps keep their own rules, validate/designs.py)."""
    first = next((sid for sid in flow["steps"] if sid in steps), None)
    if first is None or all(steps[sid]["kind"] == "extract" for sid in flow["steps"] if sid in steps):
        return []
    in_flows = {sid for f in flows for sid in f["steps"]}
    order = list(steps)
    out: list[str] = []
    for sid in reversed(order[:order.index(first)]):
        st = steps[sid]
        if (sid in in_flows or st["kind"] != "click" or st["page_id"] != flow["start_page"]
                or st["request_ids"] or st.get("navigated_to")):
            break
        out.insert(0, sid)
    return out


def suggested_steps(flow: dict[str, Any], steps: dict[str, dict[str, Any]],
                    requests: dict[str, dict[str, Any]] | None = None, *,
                    forms: list[dict[str, Any]] | None = None, controls: set[str] | None = None,
                    origin: str | None = None, flows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The flow's recorded steps as manifest dom_simulation steps, selectors exactly as recorded.
    With `flows` (all the site map's flows), the opening clicks just before the flow come first
    (opening_clicks, #490).

    fill/select: the design's input as `{{name}}`, else the recorded value; a check step that is a
    design input: a select step with `{{name}}` (the loader sets the box from true or false, #240);
    click: click; extract (text the explorer read with read_text): extract;
    navigate: the same-origin path and query it opened (the `#fragment` is dropped). Left out and
    named in `left_out`: in a flow that stopped before Send, every step after the last fill or
    select; a fixed check step (is_fixed_check) and every step after it (the tool ends before it), a
    navigate to another site, a kind with no manifest op
    (press_key), and in a flow that stopped at payment the step that hit the payment page and every
    step after it (the tool ends before it).

    `instance_specific`: a fixed click after the inputs' submit (after the first click that follows
    the last input step; every click when the design has no inputs) that looks like it opens one
    example result (see instance_specific). It stays in suggested_steps (never dropped silently);
    the editor ends the tool at the submit and makes the detail its own tool, or a skip.
    `choices` (#3): each click on one of several options, with their texts and the step that takes one as an input.
    `input_fields` (when `forms` is given): each design input's form field (see link_field), with its
    options, option labels and limits.
    """
    inputs = {sid: name for name, sid in (flow["tool"].get("inputs") or {}).items()}
    stop = payment_stop(flow, steps, requests or {})
    out: list[dict[str, Any]] = []
    came_from: list[str] = []
    left_out: list[str] = []
    check: str | None = None  # the first fixed check step: the tool ends before it
    for i, sid in enumerate(flow["steps"]):
        step = steps.get(sid)
        if step is None:
            continue
        kind, selector = step["kind"], step["css_selector"]
        if stop is not None and i >= stop:
            left_out.append(f"{sid} ({kind}): the flow hit the payment page here ({flow.get('stopped_by') or 'payment'}); "
                            "the tool ends before it, the person pays on the site" if i == stop
                            else f"{sid} ({kind}): after the payment stop")
            continue
        if check is not None:
            left_out.append(f"{sid} ({kind}): after the check step {check}")
            continue
        if kind in ("fill", "select"):
            value = "{{" + inputs[sid] + "}}" if sid in inputs else step["value"]
            entry = {"op": kind, "selector": selector, "value": value}
        elif kind == "check" and sid in inputs:  # a select step sets the box from true or false
            entry = {"op": "select", "selector": selector, "value": "{{" + inputs[sid] + "}}"}
        elif kind == "click" and sid in inputs and step.get("choices"):
            entry = {"op": "click", "selector": step["choices"]["selector"], "value": "{{" + inputs[sid] + "}}"}
        elif kind == "click":
            entry = {"op": "click", "selector": selector}
        elif kind == "extract":
            entry = {"op": "extract", "selector": selector}  # text the explorer read (read_text)
        elif kind == "check":
            left_out.append(f"{sid} (check): a fixed box, no safe manifest step: a click toggles it and can "
                            f"turn a wanted value off, and a select step sets a box only from a true/false "
                            f"input; the tool ends before it, and the flow needs a skip that names {flow['id']}")
            check = sid
            continue
        elif kind == "navigate" and step.get("navigated_to"):
            parts = urlsplit(step["navigated_to"])
            where = f"{parts.scheme}://{parts.netloc}"
            if origin is not None and parts.netloc and where != origin:
                left_out.append(f"{sid} (navigate): went to another site ({where}); no manifest step for it")
                continue
            entry = {"op": "navigate", "url": (parts.path or "/") + (f"?{parts.query}" if parts.query else "")}
        else:
            left_out.append(f"{sid} ({kind}): no manifest step for it")
            continue
        out.append(entry)
        came_from.append(sid)
    openers: list[str] = []
    if out and flows is not None:
        openers = opening_clicks(flow, steps, flows)
        out = [{"op": "click", "selector": steps[sid]["css_selector"]} for sid in openers] + out
        came_from = openers + came_from
    if flow["outcome"] == BEFORE_SEND:
        # The explorer filled a form the visitor sends themselves: the tool stops after its last
        # field, so whatever came later (a Send the explorer pressed anyway) is left out.
        last = max((i for i, entry in enumerate(out) if entry["op"] in ("fill", "select")), default=None)
        if last is not None:
            for sid in came_from[last + 1:]:
                left_out.append(f"{sid} ({steps[sid]['kind']}): after the last field: the tool stops before Send")
            out, came_from = out[:last + 1], came_from[:last + 1]
    doc: dict[str, Any] = {"suggested_steps": out, "suggested_steps_from": came_from}
    choices = [{"step": sid, "chose": steps[sid]["label"], "options": steps[sid]["choices"]["labels"],
                "as_input": {"op": "click", "selector": steps[sid]["choices"]["selector"], "value": "{{name}}"}}
               for sid in came_from if steps[sid].get("choices")]
    if choices:
        doc["choices"] = choices
    if left_out:
        doc["left_out"] = left_out
    # The clicks after the submit that follows the last input (every click when there is no input).
    last_input = max((i for i, sid in enumerate(came_from) if sid in inputs), default=None)
    clicks = [i for i, entry in enumerate(out) if entry["op"] == "click"]
    if last_input is not None:
        clicks = [i for i in clicks if i > last_input][1:]
    flagged = []
    for i in clicks:
        if came_from[i] in openers:  # a click that opens the box is no example result
            continue
        step = steps[came_from[i]]
        why = instance_specific(step["css_selector"], [step.get("label") or ""], controls or set())
        if why:
            flagged.append({"step": step["id"], "selector": step["css_selector"], "why": why})
    if flagged:
        doc["instance_specific"] = flagged
    if forms is not None:
        links = {name: (sid, link_field(steps[sid], forms)) for name, sid in inputs_by_name(flow).items()
                 if sid in steps}
        doc["input_fields"] = {name: _field_summary(sid, link) for name, (sid, link) in links.items() if link}
    return doc


def _request_summary(req: dict[str, Any]) -> dict[str, Any]:
    """One request of a flow, short: plus why the guard blocked it and whether it was sent, when known."""
    out = {"id": req["id"], "method": req["method"], "path_template": req["path_template"],
           "status": req["status"], "role": req.get("role"), "triggered_by": req["triggered_by"]}
    out.update((k, req[k]) for k in ("blocked_reason", "not_sent") if req.get(k) is not None)
    return out


def _readable_step(step: dict[str, Any], routes: dict[str, str]) -> dict[str, Any]:
    """A recorded step as the model reads it: its route, and where it went, decoded; a copy."""
    out = {**step, "route": routes.get(step["page_id"])}
    if step.get("navigated_to"):
        out["navigated_to"] = readable(step["navigated_to"])
    return out


def inputs_by_name(flow: dict[str, Any]) -> dict[str, str]:
    """The design's inputs: input name -> step id."""
    return dict((flow.get("tool") or {}).get("inputs") or {})


# Shopify registers these WebMCP tools itself on every Liquid store (demostore run 6, #170).
SHOPIFY_TOOLS = ["search_catalog", "browse_store", "get_product", "show_variant", "get_cart", "add_to_cart",
                 "update_cart_lines", "cancel_cart", "proceed_to_checkout", "manage_orders",
                 "search_shop_policies_and_faqs", "get_ucp_profile", "get_checkout", "update_checkout",
                 "complete_checkout", "navigate_to_storefront"]


def checkbox_groups(site_map: dict[str, Any]) -> dict[str, list[tuple[dict[str, Any], list[dict[str, Any]]]]]:
    """`<form css_selector> [name="<name>"]` for each group of checkboxes with one name in a form (and
    no other field with that name): the selector a DOM `select` step sets the whole group with, from a
    list of values (#240). The scanner records each box by its own id (#Filter-brand-1), and a shop's
    brand boxes differ page by page; a collection with one brand has a group of one box, which still
    takes a list. A form with `checkbox_groups` (#261) gives only the groups the scan proved on the
    live page (still all checkboxes: a rescan may have changed a field); a form without it (an older
    site map, the explorer) gets them built by code.
    -> [(form, its boxes)] per selector."""
    groups: dict[str, list[tuple[dict[str, Any], list[dict[str, Any]]]]] = {}
    for form in site_map["forms"]:
        css = form.get("css_selector")
        if not css:
            continue
        by_name: dict[str, list[dict[str, Any]]] = {}
        for fld in form["fields"]:
            by_name.setdefault(fld.get("name") or "", []).append(fld)
        if "checkbox_groups" in form:
            for g in form["checkbox_groups"]:
                if by_name.get(g["name"]) and all(f.get("type") == "checkbox" for f in by_name[g["name"]]):
                    groups.setdefault(g["css_selector"], []).append((form, by_name[g["name"]]))
            continue
        for name, fields in by_name.items():
            if (name and '"' not in name and "\\" not in name
                    and all(f.get("type") == "checkbox" for f in fields)):
                groups.setdefault(f'{css} [name="{name}"]', []).append((form, fields))
    return groups


def owner_tool(form: dict[str, Any]) -> str | None:
    """#495: the tool name the browser registers this <form> as: Chrome needs both toolname and
    tooldescription (one alone registers nothing). None for any other form."""
    return form["toolname"] if form.get("native") and form.get("toolname") and form.get("tooldescription") else None


def form_tools(site_map: dict[str, Any]) -> dict[str, str]:
    """#495: name -> tooldescription of each <form> the browser registers as a tool itself (owner_tool)."""
    out: dict[str, str] = {}
    for f in site_map.get("forms") or []:
        if name := owner_tool(f):
            out.setdefault(name, f["tooldescription"])
    return out


def _registered_names(site_map: dict[str, Any]) -> list[str]:
    if "site_tools" in site_map:
        return [t["name"] for t in site_map["site_tools"]]
    for r in site_map["requests"]:
        parts = urlsplit(r["url"])
        host, path = (parts.hostname or ""), parts.path
        if (host.endswith(".myshopify.com") or host == "cdn.shopify.com" or "/cdn/shopifycloud/" in path
                or path in ("/cart.js", "/cart/add.js", "/cart/change.js", "/cart/update.js")):
            return SHOPIFY_TOOLS
    return []


def site_tool_names(site_map: dict[str, Any]) -> list[str]:
    """Tool names the page registers itself: the scanner's `site_tools` (#320, recorded with a stub
    document.modelContext) when the map has them. An older or explorer-only map has none: then a fixed
    Shopify list when the page's own traffic shows a Shopify store, else nothing. Then the `toolname`
    of each form the owner made a WebMCP tool (#495)."""
    names = _registered_names(site_map)
    return names + [n for n in form_tools(site_map) if n not in names]


def site_tool_descriptions(site_map: dict[str, Any]) -> dict[str, str]:
    """What each of the site's own tools says it does, cut to 150 characters (#320, #495)."""
    out = {t["name"]: t["description"][:150] for t in site_map.get("site_tools") or []}
    return out | {n: d[:150] for n, d in form_tools(site_map).items() if n not in out}


class SiteIndex:
    def __init__(self, site_map: dict[str, Any]):
        self.site_map = site_map
        self._by_id: dict[str, dict[str, Any]] = {}
        for key in ("pages", "forms", "actions", "requests", "steps", "flows"):
            for item in site_map.get(key) or []:
                self._by_id[item["id"]] = item
        parts = urlsplit(site_map["scan"]["target_url"])
        self.origin = f"{parts.scheme}://{parts.netloc}"

    def _host(self, req: dict[str, Any]) -> str:
        """The origin a request went to when it is not the page's own, else "" (#329)."""
        parts = urlsplit(req.get("url") or "")
        origin = f"{parts.scheme}://{parts.netloc}".lower() if parts.netloc else ""
        return "" if origin == self.origin.lower() else origin

    # -- ids and selectors (used by the validator) ---------------------------
    def ids(self) -> set[str]:
        return set(self._by_id)

    def all_css_selectors(self) -> set[str]:
        """Every CSS-only selector the scanner recorded; drafts may only cite these."""
        found: set[str] = set()
        for form in self.site_map["forms"]:
            found.update(s for s in (form.get("css_selector"), form.get("submit_css_selector"),
                                     form.get("opener_css_selector")) if s)
            found.update(f["css_selector"] for f in form["fields"] if f.get("css_selector"))
            for f in form["fields"]:  # a field in its own closed section (#231)
                found.update(s for s in (f.get("opener_css_selector"), *f.get("outer_opener_selectors", ())) if s)
            found.update(form.get("outer_opener_selectors", ()))
        found.update(a["css_selector"] for a in self.site_map["actions"] if a.get("css_selector"))
        found.update(checkbox_groups(self.site_map))
        return found

    def step_css_selectors(self) -> set[str]:
        """Every selector the explorer recorded in `steps`. A dom_simulation step may use one exactly
        as recorded, even a positional `:nth-of-type` path: the step script built it with
        `document.querySelectorAll` and it matched exactly one element on the live page."""
        steps = self.site_map.get("steps") or []
        return ({s["css_selector"] for s in steps if s.get("css_selector")}
                | {s["choices"]["selector"] for s in steps if s.get("choices")})   # #3: with a value (choice_click_errors)

    @property
    def has_flows(self) -> bool:
        """True for an explorer site map (it has `flows` or `steps`); a scanner's has neither."""
        return bool(self.site_map.get("flows") or self.site_map.get("steps"))

    def csrf_sources(self) -> list[dict[str, Any]]:
        """C3: where the site keeps its CSRF token (from, name, page_ids); [] for an older site-map."""
        return list(self.site_map.get("csrf_sources") or [])

    # -- summaries -----------------------------------------------------------
    def overview(self) -> dict[str, Any]:
        sm = self.site_map
        home = next((p for p in sm["pages"] if p["id"] == "p1"), sm["pages"][0] if sm["pages"] else {})
        doc = {
            "site_id": sm["scan"]["site_id"],
            "target_url": readable(sm["scan"]["target_url"]),
            "title": home.get("title"),
            "nav_links": [readable(link) for link in home.get("links", [])[:20]],
            "counts": {k: len(sm[k]) for k in ("pages", "forms", "actions", "requests")},
            "unique_counts": {"forms": len(self.list_forms()), "actions": len(self.list_actions()),
                              "requests": len(self.list_requests())},
            "requests_rejected": sum(is_rejected(r) for r in sm["requests"]),
            "requests_not_sent": sum(bool(r.get("not_sent")) for r in sm["requests"]),
            "quiet_links_hidden": {
                "raw": sum(is_quiet_link(a) for a in sm["actions"]),
                "unique": len(self.list_actions(include_quiet=True)) - len(self.list_actions()),
            },
            "forms_by_kind_hint": dict(Counter(f["kind_hint"] for f in sm["forms"])),
            "forms_by_risk": dict(Counter(f["risk"] for f in sm["forms"])),
            "actions_by_risk": dict(Counter(a["risk"] for a in sm["actions"])),
            "bundle_endpoints": [b["path"] for b in sm["bundle_endpoints"]],
            **({"bundle_routes": [r["pattern"] for r in sm["bundle_routes"]]} if sm.get("bundle_routes") else {}),
            **({"bundle_templates": len(sm["bundle_templates"])} if sm.get("bundle_templates") else {}),
            "not_explored": len(sm["not_explored"]),
            "csrf_sources": self.csrf_sources(),
        }
        if names := site_tool_names(sm):  # only a map that shows them: other overviews stay as they were
            doc["site_registered_tools"] = names
            if described := site_tool_descriptions(sm):  # so a job one of them covers is skipped (#320)
                doc["site_tool_descriptions"] = described
        if self.has_flows:  # only an explorer map: a scanner's overview stays exactly as it was
            flows = sm.get("flows") or []
            doc["steps"] = len(sm.get("steps") or [])
            doc["flows"] = {"total": len(flows), "tool_designs": sum(is_tool_design(f) for f in flows),
                            "by_outcome": dict(Counter(f["outcome"] for f in flows))}
        return doc

    def list_not_explored(self) -> list[dict[str, Any]]:
        """#56: what the scan skipped, with the index a rescan request's evidence names."""
        return [{"index": i, **item} for i, item in enumerate(self.site_map["not_explored"])]

    def list_pages(self) -> list[dict[str, Any]]:
        """Paths are shown decoded (route_text.readable): /תוצאות-חיפוש/, not /%d7%aa%d7%95...; code
        spells what the model writes back the site map's way (route_text.fix_routes)."""
        return [{"id": p["id"], "url": readable(p["url"]), "route_template": readable(p["route_template"]),
                 "title": p["title"]}
                for p in self.site_map["pages"]]

    def get_page(self, page_id: str) -> dict[str, Any]:
        page = self._get("pages", page_id)
        if "error" in page:
            return page
        return {**page, "url": readable(page["url"]), "route_template": readable(page["route_template"]),
                "links": [readable(link) for link in page.get("links") or []]}

    def list_forms(self, page_id: str | None = None) -> list[dict[str, Any]]:
        """Forms of the same shape (kind, method, fields, risk) on many pages are one row with a count
        (`webmcp_forge_schema.units.form_key`, the same rule the units use). A form the scanner wrote once
        for every product card (`repeated`, #246) adds `copies_on_page`: the most copies on one page.
        `heading` is the first heading in the group; when the forms have different headings
        (#627: "Join waitlist" and "Contact support"), `headings` lists them (at most 5, then
        `more_headings`), so no form's purpose is hidden behind another."""
        forms = [f for f in self.site_map["forms"] if page_id in (None, f["page_id"])]

        def group_fields(members: list[dict[str, Any]]) -> dict[str, Any]:
            counts = [m["repeated"]["count"] for m in members if m.get("repeated")]
            out: dict[str, Any] = {"copies_on_page": max(counts)} if counts else {}
            found = list(dict.fromkeys(m["heading"] for m in members if m.get("heading")))
            if found:
                out["heading"] = found[0]   # #608: what it is for, in words
            if len(found) > 1:
                out["headings"] = found[:MAX_IDS_PER_ROW]
                if len(found) > MAX_IDS_PER_ROW:
                    out["more_headings"] = len(found) - MAX_IDS_PER_ROW
            return out

        return _group(
            forms,
            # a hidden-submit copy (#292) and a form the site registers itself (#495) get their own row
            lambda f: (form_key(f), f.get("submit_shown") is False, owner_tool(f)),
            lambda f: {"id": f["id"], "page_id": f["page_id"], "selector": f["selector"],
                       "css_selector": f.get("css_selector"),
                       "submit_css_selector": f.get("submit_css_selector"),
                       **({"submit_shown": False} if f.get("submit_shown") is False else {}),
                       **({"toolname": f["toolname"]} if owner_tool(f) else {}),   # #495: the site's own tool
                       "native": f["native"], "method": f["method"], "kind_hint": f["kind_hint"],
                       "risk": f["risk"], "submitted": f["submitted"],
                       "fields": [x["name"] for x in f["fields"]], **_form_hints(f),
                       **({"fields_in_closed_sections": [x["name"] for x in f["fields"] if x.get("opener_selector")]}
                          if any(x.get("opener_selector") for x in f["fields"]) else {}),
                       **{k: f[k] for k in ("opener_selector", "opener_css_selector", "outer_opener_selectors") if f.get(k)},
                       **({"checkbox_groups": [g["css_selector"] for g in f["checkbox_groups"]]}
                          if "checkbox_groups" in f else {})},
            group_fields,
        )

    def get_form(self, form_id: str) -> dict[str, Any]:
        """One form in full. A file field gets `file_upload: true`, and a list that a read filled while the scanner
        filled this form gets `filled_by` (#693), in a copy: the site map is not changed."""
        form = self._get("forms", form_id)
        if "error" in form:
            return form
        form = {**form, **{k: readable(form[k]) for k in ("action", "own_action") if form.get(k)}}
        filled_by: dict[str, dict[tuple, dict[str, Any]]] = {}
        for r in self.site_map["requests"]:
            source = r.get("fill_source") or {}
            if r["triggered_by"] == f"form:{form_id}":
                for name in source.get("filled", []):
                    filled_by.setdefault(name, {}).setdefault((self._request_key(r), source["field"]), {
                        "id": r["id"], "request": f"{r['method']} {r['path_template']}", "field": source["field"]})

        def facts(f: dict[str, Any]) -> dict[str, Any]:
            found = list(filled_by.get(f["name"], {}).values())
            return {**({"file_upload": True} if is_file_field(f) else {}),
                    **({"filled_by": found[:MAX_IDS_PER_ROW]} if found else {}),
                    **({"more_filled_by": len(found) - MAX_IDS_PER_ROW} if len(found) > MAX_IDS_PER_ROW else {})}

        return {**form, "fields": [{**f, **facts(f)} for f in form["fields"]]}

    def list_actions(self, page_id: str | None = None, risk: str | None = None,
                     include_quiet: bool = False) -> list[dict[str, Any]]:
        """The same control on many pages, or per item ("Add" on 20 dishes, "Details 1..300"), is one
        row with a count: same role, text (numbers ignored), risk, destination and endpoints called
        (`webmcp_forge_schema.units.action_key`, the same rule the units use). `css_selector` is the first
        usable one in the group; when the group has several different ones (an Edit button for
        shipping and one for billing), `css_selectors` lists them (at most 5, then
        `more_css_selectors`), so a control the agent needs is never hidden behind another.

        Quiet links (see is_quiet_link) are left out unless include_quiet is true.
        """
        def destination(a: dict[str, Any]) -> str | None:
            nav = (a.get("result") or {}).get("navigated_to")
            return readable(path_template(nav)) if nav else None

        def selectors(members: list[dict[str, Any]]) -> dict[str, Any]:
            found = list(dict.fromkeys(m["css_selector"] for m in members if m.get("css_selector")))
            out: dict[str, Any] = {"css_selector": found[0] if found else None}
            if len(found) > 1:
                out["css_selectors"] = found[:MAX_IDS_PER_ROW]
                if len(found) > MAX_IDS_PER_ROW:
                    out["more_css_selectors"] = len(found) - MAX_IDS_PER_ROW
            return out

        endpoints = {r["id"]: f"{r['method']} {r['path_template']}{body_action_label(body_action(r))}"
                     for r in self.site_map["requests"]}
        chosen = [a for a in self.site_map["actions"]
                  if page_id in (None, a["page_id"]) and risk in (None, a["risk"])
                  and (include_quiet or not is_quiet_link(a))]
        return _group(
            chosen,
            lambda a: action_key(a, endpoints),
            lambda a: {"id": a["id"], "page_id": a["page_id"], "selector": a["selector"],
                       "css_selector": a.get("css_selector"), "role": a["role"],
                       "text": a["text"], "risk": a["risk"], "clicked": a["clicked"],
                       "navigated_to": destination(a),
                       "request_ids": (a.get("result") or {}).get("request_ids", []),
                       **({"dry_auth": True} if (a.get("result") or {}).get("dry_auth") else {})},  # #459
            selectors,
        )

    def _request_key(self, r: dict[str, Any]) -> tuple:
        """Requests with the same key are one row of list_requests."""
        return (r["method"], r["path_template"], r["status"], r["auth_required"],
                tuple(sorted(r.get("query") or {})), self._host(r),
                graphql_ops(r),   # #496: one GraphQL path, many operations: one row each
                body_action(r))   # one form path, many actions (admin-ajax.php): one row each

    def list_requests(self, page_id: str | None = None) -> list[dict[str, Any]]:
        """Repeated calls to the same endpoint (method, path, status) are one row with a count."""
        wanted: set[str] = set()
        if page_id is not None:
            page = next((p for p in self.site_map["pages"] if p["id"] == page_id), None)
            wanted = set(page["request_ids"]) if page else set()
        chosen = [r for r in self.site_map["requests"] if page_id is None or r["id"] in wanted]
        return _group(
            chosen,
            self._request_key,
            lambda r: {"id": r["id"], "method": r["method"], "path_template": r["path_template"],
                       "status": r["status"], "triggered_by": r["triggered_by"],
                       "auth_required": r["auth_required"], "rejected_by_site": is_rejected(r),
                       "not_sent": r.get("not_sent", False),
                       **({"host": self._host(r)} if self._host(r) else {}),
                       **({"graphql": r["graphql"]} if r.get("graphql") else {}),
                       **({"body_action": a} if (a := body_action(r)) else {})},
            _filled_lists,
        )

    @cached_property
    def _families(self) -> dict[str, tuple[str, str]]:
        return request_families(self.site_map)

    def _public_answer_note(self, req: dict[str, Any]) -> str | None:
        """The answer keys the owner's read_posts entry calls public (`public_answer_keys`), for a recorded form POST
        whose whole body matches it. Fail closed: a sample that may be cut, a field sent twice, a body that is not a
        form, all give no note; the validator (`_secret_leaf`) still decides."""
        from .validate.api import _public_answer_keys  # here: validate imports this module
        sample = req.get("request_body_sample")
        kind = str(req.get("content_type") or "").split(";")[0].strip().lower()
        if (req["method"] != "POST" or not isinstance(sample, str) or len(sample) >= 2000
                or kind not in ("application/x-www-form-urlencoded", "multipart/form-data")):
            return None
        pairs = parse_qsl(sample, keep_blank_values=True)
        if len({k for k, _ in pairs}) != len(pairs):
            return None
        path = urlsplit(req["url"]).path  # the literal path, not the template's {{id}}
        keys = _public_answer_keys({"method": "POST", "path": path, "encoding": "form", "body": dict(pairs)},
                                   self.site_map)
        if not keys:
            return None
        return (f"the site owner says the answer keys {', '.join(sorted(keys))} are public: a REDACTED value under "
                "them is no reason to skip this request (a key with a secret word, or a visible JWT, is still refused)")

    def get_request(self, request_id: str) -> dict[str, Any]:
        req = self._get("requests", request_id)
        if "error" in req:
            return req
        input_schema, template = base_tool(req)
        # The base first: if the answer is still cut at the output cap, the cut hits the samples.
        doc = {"id": req["id"], "method": req["method"], "url": req["url"],
               "path_template": req["path_template"], "status": req["status"],
               "rejected_by_site": is_rejected(req), "base_input_schema": input_schema,
               "request_template": template}
        # #460: a member of an endpoint family; the validator reads a family tool's inputs from this template
        family = self._families.get(req["id"])
        if family:
            doc["family_input_schema"], doc["family_request_template"] = base_tool({**req, "path_template": family[0]})
            props = doc["family_input_schema"]["properties"]
            for other in self.site_map["requests"]:  # a word among the values makes an input a string, as the validator reads it
                if self._families.get(other["id"], ("",))[0] == family[0] and other["method"] == req["method"]:
                    for key, prop in base_tool({**other, "path_template": family[0]})[0]["properties"].items():
                        if key in props and prop.get("type") == "string":
                            props[key] = prop
            doc["family_note"] = (f"one of the endpoint family {req['method']} {family[0]}: make one tool for the family "
                                  "with this template and these input names")
        doc.update((k, v) for k, v in req.items() if k not in doc)
        host = self._host(req)
        if host and same_site(host, self.origin):  # a host of the site: the tool's path is the full URL (#329)
            template["path"] = host + template["path"]
            if family:
                doc["family_request_template"]["path"] = host + doc["family_request_template"]["path"]
            doc["host_note"] = f"another host of this site: the tool's request.path is the full URL {template['path']}"
        inferred = req.get("inferred_schema") or {}
        doc["inferred_schema"] = {k: summarize_schema(v) for k, v in inferred.items()}
        note = self._public_answer_note(req)
        if note:
            doc["public_answer_note"] = note
        if req.get("sample_of"):  # #369: the scanner keeps 3 full copies of a page-load read
            doc["sample_note"] = f"a short repeat of {req['sample_of']}: read that request for the headers, samples and schema"
        return doc

    def search_site(self, text: str) -> list[dict[str, Any]]:
        needle = text.casefold().strip()
        if not needle:
            return []
        hits: list[dict[str, Any]] = []

        def add(kind: str, item_id: str, label: str, *haystack: Any) -> None:
            if any(needle in str(h).casefold() for h in haystack if h):
                hits.append({"type": kind, "id": item_id, "label": label})

        for p in self.site_map["pages"]:
            add("page", p["id"], readable(p["route_template"]), p["route_template"], readable(p["route_template"]),
                p["title"], *p["headings"], p["text_excerpt"])
        for f in self.site_map["forms"]:
            add("form", f["id"], f["selector"], f["kind_hint"],
                *[x["name"] for x in f["fields"]], *[x["label"] for x in f["fields"]])
        for a in self.site_map["actions"]:
            add("action", a["id"], a["text"] or a["selector"], a["text"], a["selector"])
        for r in self.site_map["requests"]:
            add("request", r["id"], f"{r['method']} {r['path_template']}", r["path_template"])
        for fl in self.site_map.get("flows") or []:
            add("flow", fl["id"], fl["name"], fl["name"], fl["why"], (fl.get("tool") or {}).get("name"))
        for st in self.site_map.get("steps") or []:
            add("step", st["id"], st["label"] or st["css_selector"], st["label"], st["css_selector"])
        return hits

    # -- the explorer's flows and steps ----------------------------------------
    def _routes(self) -> dict[str, str]:
        """Page id -> route, decoded as the model reads it (list_flows, get_flow, get_step only)."""
        return {p["id"]: readable(p["route_template"]) for p in self.site_map["pages"]}

    def list_flows(self) -> list[dict[str, Any]]:
        """One row per flow: what the explorer did, how it ended, and its tool design in short.
        `use` is `design` for a flow with a tool that completed or stopped at payment (turn it into a
        tool, see is_tool_design), else `evidence`. `same_as` (when set) is the id of the flow whose
        tool this flow repeats on another item (another product): one tool, not a new one."""
        routes = self._routes()
        rows = []
        for fl in self.site_map.get("flows") or []:
            row = {"id": fl["id"], "name": fl["name"], "why": fl["why"], "outcome": fl["outcome"],
                   "stopped_by": fl["stopped_by"], "start_page": fl["start_page"],
                   "start_route": routes.get(fl["start_page"]), "steps": fl["steps"],
                   "request_ids": fl["request_ids"][:MAX_IDS_PER_ROW],
                   "use": "design" if is_tool_design(fl) else "evidence"}
            if fl.get("same_as"):  # the same task on another item: the tool is on that flow
                row["same_as"] = fl["same_as"]
            if len(fl["request_ids"]) > MAX_IDS_PER_ROW:
                row["more_request_ids"] = len(fl["request_ids"]) - MAX_IDS_PER_ROW
            if fl.get("tool"):
                tool = fl["tool"]
                row["tool"] = {"name": tool["name"], "type": tool["type"], "consequential": tool["consequential"]}
            rows.append(row)
        return rows

    def get_flow(self, flow_id: str) -> dict[str, Any]:
        """One flow in full: its steps in order (selectors as recorded), the requests it caused
        (short), its tool design and, for a dom_simulation design, `suggested_steps`: the recorded
        steps as manifest steps with the inputs as {{placeholders}} (`suggested_steps_from` says
        which step each one came from)."""
        flow = next((f for f in self.site_map.get("flows") or [] if f["id"] == flow_id), None)
        if flow is None:
            return _unknown(flow_id)
        routes = self._routes()
        steps = {s["id"]: s for s in self.site_map.get("steps") or []}
        requests = {r["id"]: r for r in self.site_map["requests"]}
        doc: dict[str, Any] = {k: flow[k] for k in ("id", "name", "why", "task", "outcome", "stopped_by",
                                                     "start_page")}
        doc["start_route"] = routes.get(flow["start_page"])
        if flow.get("same_as"):
            doc["same_as"] = flow["same_as"]
        doc["use"] = "design" if is_tool_design(flow) else "evidence"
        if flow.get("tool"):  # the design first: if the answer is cut at the output cap, the cut hits the requests
            doc["tool"] = {**flow["tool"], "available_on": [readable(r) for r in flow["tool"].get("available_on") or []]}
            if flow["tool"]["type"] == "dom_simulation":
                doc.update(suggested_steps(flow, steps, requests, forms=self.site_map["forms"],
                                           controls=control_selectors(self.site_map), origin=self.origin,
                                           flows=self.site_map["flows"]))
                for entry in doc["suggested_steps"]:  # fresh dicts: the site map is not changed
                    if entry["op"] == "navigate":
                        entry["url"] = readable(entry["url"])
        doc["step_details"] = [_readable_step(steps[sid], routes) for sid in flow["steps"] if sid in steps]
        doc["requests"] = [_request_summary(r) for r in (requests.get(rid) for rid in flow["request_ids"]) if r]
        return doc

    def get_step(self, step_id: str) -> dict[str, Any]:
        step = next((s for s in self.site_map.get("steps") or [] if s["id"] == step_id), None)
        if step is None:
            return _unknown(step_id)
        return {**_readable_step(step, self._routes()),
                "flows": [f["id"] for f in self.site_map.get("flows") or [] if step_id in f["steps"]]}

    # -- helpers -------------------------------------------------------------
    def _get(self, collection: str, item_id: str) -> dict[str, Any]:
        for item in self.site_map[collection]:
            if item["id"] == item_id:
                return item
        return _unknown(item_id)
