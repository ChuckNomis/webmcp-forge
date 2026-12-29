"""Rules for forms and fields: the form a selector means, openers, hidden submits, field inputs, limits."""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Sequence
from typing import Any
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

from webmcp_forge_schema.patterns import risky_patterns

from ..limits import MessageLimit, RetryRule
from ..site_index import checkbox_groups, says_optional

from .common import _READ_OPS, _names, _routes_overlap, _same_element


_NAME_SELECTOR = re.compile(r'^form:has\(\[name="([^"]+)"\]\)$')


def _form_for(selector: str, tool: dict[str, Any], site_map: dict[str, Any],
              evidence_form_ids: list[str]) -> dict[str, Any] | None:
    """The form a declarative_form's selector means. A generic selector (`form:has([name="name"])`)
    can be the css_selector of forms on several pages (contact, careers, register): prefer one the
    tool cites as evidence, then one on a page the tool is offered on, then the first."""
    found = [f for f in site_map["forms"] if f.get("css_selector") == selector]
    if len(found) <= 1:
        return found[0] if found else None
    cited = [f for f in found if f["id"] in evidence_form_ids]
    if cited:
        return cited[0]
    routes = tool.get("available_on")
    if routes:
        pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
        offered = [f for f in found if any(_routes_overlap(r, pages.get(f["page_id"], "")) for r in routes)]
        if offered:
            return offered[0]
    return found[0]


def _unproved_group_forms(selector: str, tool: dict[str, Any], site_map: dict[str, Any],
                          ev: dict[str, Any]) -> list[dict[str, Any]]:
    """The tool's forms where `selector` would be a checkbox group (`<form css_selector> [name="x"]`)
    but the scan checked the form's groups (`checkbox_groups`, #261) and did not prove this one (#287).
    The tool's forms: the ones it cites and the ones on its available_on pages (the loader runs the
    tool there, whatever the evidence says), else all. A form without the key (an older site map, the
    explorer), or where the selector is one of its own fields' selectors, is not judged here."""
    found = [f for f in site_map["forms"] if f.get("css_selector")
             and any(f'{f["css_selector"]} [name="{fld.get("name")}"]' == selector for fld in f["fields"])]
    pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
    mine = [f for f in found if f["id"] in (ev.get("form_ids") or [])
            or any(_routes_overlap(r, pages.get(f["page_id"], "")) for r in tool.get("available_on") or ())]
    return [f for f in (mine or found) if "checkbox_groups" in f
            and selector not in {g.get("css_selector") for g in f["checkbox_groups"]}
            and not any(selector in (fld.get("css_selector"), fld.get("selector")) for fld in f["fields"])]


def _selector_fields(selector: str, site_map: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each (form, field) a selector can mean, also each box of a checkbox group."""
    pairs = [(f, fld) for f in site_map["forms"] for fld in f["fields"]
             if selector in (fld.get("css_selector"), fld.get("selector"))]
    return pairs + [(f, fld) for f, boxes in checkbox_groups(site_map).get(selector, ()) for fld in boxes]


def _scoped_fields(selector: str, tool: dict[str, Any], site_map: dict[str, Any],
                   ev: dict[str, Any]) -> list[dict[str, Any]]:
    """The form fields a DOM step's selector can mean: the same selector can be a real `website`
    field on /profile and a spam trap on /contact. Fields of the forms the tool cites as evidence,
    else of forms on pages in available_on, else all of them."""
    pairs = _selector_fields(selector, site_map)
    cited = [fld for f, fld in pairs if f["id"] in (ev.get("form_ids") or [])]
    if cited:
        return cited
    routes = tool.get("available_on")
    if routes:
        pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
        offered = [fld for f, fld in pairs if any(_routes_overlap(r, pages.get(f["page_id"], "")) for r in routes)]
        if offered:
            return offered
    return [fld for _, fld in pairs]


def _opener_errors(name: str, tool: dict[str, Any], site_map: dict[str, Any], ev: dict[str, Any]) -> list[str]:
    """A fill/select step into a form in a closed <details> drawer needs the drawer opened before it
    (an `open` step, or a click, on `opener_selector`, after one on each of `outer_opener_selectors`):
    the loader refuses a field a person cannot see. Flagged only when every form the step's selector
    can mean still lacks an opener (a missed rule beats a wrong rejection)."""
    opened: list[str] = []
    acted = False  # an earlier click, open, fill or select may show a popup's field (a missed rule beats a wrong rejection)
    errors = []
    for st in tool["action"]["steps"]:
        sel = st.get("selector")
        before = acted
        if st["op"] in ("click", "open", "fill", "select"):
            acted = True
        if st["op"] in ("click", "open") and sel:
            opened.append(sel)
        if not sel or st["op"] not in ("fill", "select"):
            continue
        ids = {id(x) for x in _scoped_fields(sel, tool, site_map, ev)}
        pairs = [(f, x) for f in site_map["forms"] for x in f["fields"] if id(x) in ids]
        if not before and pairs and all(x.get("shown") is False for _, x in pairs):
            # the scanner saw the field off screen (a closed popup): the loader refuses it on a fresh page
            errors.append(f"{name}: field {pairs[0][1]['name']} of form {pairs[0][0]['id']} is not shown when the "
                          f"page loads (a closed popup or section), and no step before {sel} clicks what opens it; "
                          "add the click that opens it first (as the explorer did), or drop the tool")
            continue

        def chain(f: dict[str, Any], x: dict[str, Any]) -> list[tuple[str, str | None, str]]:
            """What a person opens, in order: the form's drawers, then the field's own section(s)
            (#231). Each is (selector, css selector or None, "form" or "field")."""
            out = []
            for kind, o in (("form", f), ("field", x)):
                if o.get("opener_selector"):
                    out += [(s, None, kind) for s in o.get("outer_opener_selectors", ())]
                    out.append((o["opener_selector"], o.get("opener_css_selector"), kind))
            return out

        def missing(f: dict[str, Any], x: dict[str, Any]) -> tuple[str, str] | None:
            # _same_element: the explorer records `summary#x` where the scanner has `#x`.
            at = 0  # in order: outer drawers first, each after the one before it
            for o, css, kind in chain(f, x):
                hit = next((i for i in range(at, len(opened))
                            if opened[i] in (o, css) or _same_element(opened[i], o) or _same_element(opened[i], css)), None)
                if hit is None:
                    return css or o, kind  # a step must be plain CSS: name the CSS opener when there is one (#241)
                at = hit + 1
            return None

        if pairs and all(chain(f, x) for f, x in pairs) and all(missing(f, x) for f, x in pairs):
            f0, x0 = pairs[0]
            what, kind = missing(f0, x0)
            if kind == "form":
                errors.append(f"{name}: form {f0['id']} sits in a closed drawer, so its fields are hidden "
                              f"until it is opened; add an open step on {what} before the step on {sel}")
            else:
                errors.append(f"{name}: field {x0['name']} sits in a closed section of form {f0['id']}, so it is "
                              f"hidden until that section is opened; add an open step on {what} (after the form's "
                              f"own opener, if it has one) before the step on {sel}")
    return list(dict.fromkeys(errors))


def _hidden_submit_errors(name: str, tool: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """#292: the tool's first step that is not a read clicks a submit the page hid when it loaded
    (`submit_shown: false`, a "Remove all" link shown once a filter is set), so the loader refuses it on
    every fresh page. Only the forms and actions on the tool's available_on pages count (all, without
    it), and only when every such form with that submit is hidden and has no drawer opener (the opener
    rule covers those) and no visible action there has that selector: a missed rule beats a wrong
    rejection."""
    first = next((st for st in tool["action"]["steps"] if st["op"] not in _READ_OPS), None)
    if not first or first["op"] != "click" or not first.get("selector"):
        return []
    sel = first["selector"]
    pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
    routes = tool.get("available_on")

    def offered(item: dict[str, Any]) -> bool:
        return not routes or any(_routes_overlap(r, pages.get(item["page_id"], "")) for r in routes)

    forms = [f for f in site_map["forms"] if offered(f) and sel in (f.get("submit_selector"), f.get("submit_css_selector"))]
    if any(offered(a) and sel in (a.get("selector"), a.get("css_selector")) for a in site_map["actions"]):
        return []  # the scanner lists only visible controls as actions
    if not forms or not all(f.get("submit_shown") is False and not f.get("opener_selector") for f in forms):
        return []
    fid = forms[0]["id"]
    return [f"{name}: its first step clicks {sel}, the submit of form {fid}, which the page hides when it loads "
            f"(shown only after something else, such as a set filter), so the tool always fails; drop it and "
            f"skip form {fid}, or first do what shows it"]


_WHOLE_PLACEHOLDER = re.compile(r"^\{\{\s*(\w+)\s*\}\}$")


def _dom_field_errors(name: str, step: dict[str, Any], fields: list[dict[str, Any]],
                      props: dict[str, Any], limits_by_field: dict[int, list[MessageLimit]] | None = None,
                      forms: list[dict[str, Any]] = ()) -> list[str]:
    """`_field_input_errors` for a dom_simulation fill/select step. A trap only when every field
    the selector can mean is hidden; loaded options forbid an enum on the step's input. A checkbox:
    a fill step never sets it (the loader: "needs a text box"); a select step sets it from one
    {{input}}, true or false for one box, a list for a group, judged form by form (`forms`), as the
    loader sees one page."""
    if not fields:
        return []
    errors = []
    if all(f.get("hidden") for f in fields):
        errors.append(f"{name}: field {fields[0]['name']} is hidden on the page (a spam trap); never fill it")
    box = fields[0]
    match = _WHOLE_PLACEHOLDER.match(str(step.get("value") or ""))
    if all(f.get("type") == "checkbox" for f in fields):  # safe choice, as for hidden
        if step.get("op") == "fill":
            errors.append(f"{name}: a fill step cannot set the checkbox {box['name']}; "
                          f"use a select step, a declarative_form boolean input or a click step")
        elif not match:
            errors.append(f"{name}: a select step on the checkbox {box['name']} needs one {{{{input}}}} as its value "
                          f"(true or false for one box, a list for a group), not {step.get('value')}")
        else:
            ids = {id(f) for f in fields}
            group = step.get("selector") in checkbox_groups({"forms": forms})
            for form in forms:
                peers = [f for f in form["fields"] if id(f) in ids]
                if peers:
                    errors += _checkbox_boolean_errors(name, match.group(1), peers[0], peers, props, group)
    loaded = next((f for f in fields if (f.get("loaded_by_page") or {}).get("what") == "options"), None)
    if match and loaded is not None:
        errors += _field_input_errors(name, match.group(1), {**loaded, "hidden": False}, props)
    # Safe choice: when the selector can mean fields of several forms we cannot tell which form the
    # step fills, so no page-message limit is applied (a missed rule beats a wrong rejection).
    if match and len(fields) == 1:
        errors += _limit_errors(name, match.group(1), fields[0], props, (limits_by_field or {}).get(id(fields[0]), ()))
    if match:
        errors += next((e for f in fields if (e := _lost_zeros_errors(name, match.group(1), f, props))), [])
    return errors


def _fields_reversed(fields: dict[str, Any], field_selectors: set, props: dict[str, Any]) -> bool:
    """True when a declarative_form's `fields` is written selector -> input ({"#email": "{{email}}"})."""
    if not fields:
        return False
    keys_are_selectors = all(k in field_selectors and k not in props for k in fields)
    values_are_inputs = all(isinstance(v, str) and v.strip("{} ") in props for v in fields.values())
    return keys_are_selectors and values_are_inputs


def _retry_errors(name: str, prop: str, schema: dict[str, Any], rule: RetryRule) -> list[str]:
    """The input's schema (pattern, lengths, enum, minimum, const, ...) must accept the value the retry got
    through with and reject the one the site refused. No rule at all accepts the refused value."""
    if risky_patterns(schema):  # #564: never run it here; text.py reports the pattern itself
        return []
    rules = {k: v for k, v in schema.items() if k not in ("description", "title", "default", "examples")}

    if "$ref" in json.dumps(rules):  # a $ref needs the whole input schema, which is not here
        return [f"{name}: input {prop} uses $ref, so the scanner's retry cannot be checked; write the rules in the input itself"]

    def verdict(text: str) -> bool | None:  # the scanner keeps every value as text; a number input needs a number
        try:
            if rules.get("type") in ("number", "integer"):
                number = float(text)
                text = int(number) if number.is_integer() else number
            return Draft202012Validator(rules).is_valid(text)
        except Exception:  # not a number, or an invalid pattern (the schema checks report that one)
            return None
    errors = []
    if verdict(rule.accepted) is not True:
        errors.append(("accept", rule.accepted))
    if rule.rejected is not None and verdict(rule.rejected) is True:
        errors.append(("reject", rule.rejected))
    return [f"{name}: input {prop} must {verb} {value!r} (the scanner's retry: the site refused "
            f"{rule.rejected!r} and accepted {rule.accepted!r}); set pattern, minLength, maxLength or enum"
            for verb, value in errors]


def _limit_errors(name: str, prop: str, fld: dict[str, Any], props: dict[str, Any],
                  limits: Sequence[MessageLimit | RetryRule]) -> list[str]:
    """The input must carry the limit a page message gave for its field, or a stricter one, and
    fit the scanner's retried form (see `_retry_errors`)."""
    schema = props.get(prop) if isinstance(props.get(prop), dict) else {}
    errors = []
    for limit in limits:
        if limit.field != fld["name"]:
            continue
        if isinstance(limit, RetryRule):
            errors += _retry_errors(name, prop, schema, limit)
            continue
        have = schema.get(limit.keyword)
        ok = isinstance(have, int) and not isinstance(have, bool) and (
            have >= limit.value if limit.keyword == "minLength" else have <= limit.value)
        if not ok:
            errors.append(f"{name}: input {prop} needs {limit.keyword} {limit.value} "
                          f"(page message: {limit.message!r})")
    return errors


# Read on whole words (see words): "id number" only at the start, so a product or order ID number is not one
ID_FIELD = re.compile(r"^id ?(number|no)\b|\b(identity (number|no|card)|national id|israeli id|teudat)\b"
                      r"|\b(תעודת זהות|מספר זהות|ת[.\"״']?ז)\b")


def words(text: str) -> str:
    """phoneNumber, phone_number, phone-number, nationalIDNumber and phone2 read as separate words: "phone number"."""
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    text = re.sub(r"([a-z])([A-Z])|([A-Za-z])(\d)", lambda m: " ".join(g for g in m.groups() if g), text)
    return text.replace("_", " ").replace("-", " ").lower()


def _takes_number(schema: Any) -> bool:
    if not isinstance(schema, dict):
        return False
    kinds = schema["type"] if isinstance(schema.get("type"), list) else [schema.get("type")]
    return "number" in kinds or "integer" in kinds or any(
        _takes_number(s) for k in ("anyOf", "oneOf") for s in schema.get(k) or [])


def _lost_zeros_errors(name: str, prop: str, fld: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """An ID number or a phone is digits, not a number: as a number, 012345674 is typed as 12345674."""
    phone = fld.get("type") == "tel"
    texts = [fld.get(k) or "" for k in ("name", "label", "placeholder")]
    if not _takes_number(props.get(prop)) or not (phone or any(ID_FIELD.search(words(t)) for t in texts)):
        return []
    return [f"{name}: input {prop} takes a number, but it fills the {'phone' if phone else 'ID number'} field "
            f"{fld.get('label') or fld.get('placeholder') or fld.get('name')}: a number loses the zeros at its start; "
            "make it a string"]


def _field_input_errors(name: str, prop: str, fld: dict[str, Any] | None,
                        props: dict[str, Any], limits: Sequence[MessageLimit] = ()) -> list[str]:
    """A form field the scanner marked `hidden` (a spam trap) is never an input, and the options a
    page loaded for one choice (`loaded_by_page`) are an example, not the fixed set of an enum."""
    if fld is None:
        return []
    errors = []
    if fld.get("hidden"):
        errors.append(f"{name}: field {fld['name']} is hidden on the page (a spam trap); remove input {prop}")
    loaded = fld.get("loaded_by_page") or {}
    schema = props.get(prop) if isinstance(props.get(prop), dict) else {}
    if loaded.get("what") == "options" and "enum" in schema:
        errors.append(f"{name}: input {prop} has an enum, but the page loads the options of {fld['name']} "
                      f"after {', '.join(loaded.get('after') or []) or 'other fields'}; describe them instead")
    errors += _limit_errors(name, prop, fld, props, limits) + _lost_zeros_errors(name, prop, fld, props)
    return errors


def _checkbox_boolean_errors(name: str, prop: str, fld: dict[str, Any], peers: list[dict[str, Any]],
                             props: dict[str, Any], as_list: bool = False) -> list[str]:
    """The loader sets a lone checkbox only from true or false (`needs true or false`). A selector
    that matches a group of checkboxes takes a list of strings, each one the value of a box in the
    group (`needs a list of values`, `has no option`). `peers` are the fields with the selector.
    `as_list`: a group selector (site_index's checkbox_groups) takes a list even for one box."""
    schema = props.get(prop)
    if fld.get("type") != "checkbox" or not isinstance(schema, dict):
        return []
    if len(peers) == 1 and not as_list:
        if schema.get("type") == "boolean":
            return []
        return [f"{name}: input {prop} fills the checkbox {fld.get('name')}, so its type must be boolean "
                f"(the loader needs true or false), not {schema.get('type')}"]
    if any(p.get("type") != "checkbox" for p in peers):  # a mixed group: unclear what the loader sees
        return []
    items = schema.get("items")
    if schema.get("type") != "array" or not isinstance(items, dict) or items.get("type") != "string":
        return [f"{name}: input {prop} fills the group of checkboxes {fld.get('name')}, so it must be an array "
                f"of strings (the loader needs a list of values)"]
    known = {o for p in peers for o in p.get("options") or []}
    # item choices, and whole-array choices (enum / const of lists); anything that is not a known string is unknown
    chosen = list(_choice_values(items) or []) + [v for sel in (_choice_values(schema) or [])
                                                  for v in (sel if isinstance(sel, list) else [sel])]
    unknown = [v for v in chosen if not isinstance(v, str) or v not in known]
    if known and unknown:
        return [f"{name}: input {prop} lists {unknown} but the checkboxes {fld.get('name')} have only "
                f"{sorted(known)} (the loader refuses an unknown value)"]
    return []


_NOT_TYPED = {"hidden", "submit", "button", "image", "reset"}


def _typed_fields(form: dict[str, Any]) -> list[dict[str, Any]]:
    return [fld for fld in form["fields"] if not fld.get("sensitive") and not fld.get("hidden")
            and fld.get("type") not in _NOT_TYPED]


_CHOICE_TYPES = {"radio", "checkbox"}


def _named_choices(selector: str, fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The radios and checkboxes a click selector names by their name attribute: one radio of the
    `amount` group is `input[name="amount"][value="50"]`, while the site-map keeps only the first
    radio's selector."""
    return [fld for fld in fields if fld.get("type") in _CHOICE_TYPES and fld.get("name")
            and re.search(rf"\[\s*name\s*=\s*(['\"]?){re.escape(fld['name'])}\1\s*\]", selector)]


def _field_selectors(form: dict[str, Any]) -> set[str | None]:
    """The css_selectors of a form's fields: what a declarative_form's `fields` may map to."""
    return {f.get("css_selector") for f in form["fields"]}


# One star at the start or the end of a label ("*Full name", "Email *"); two stars are a footnote
_STAR = re.compile(r"^\s*\*(?!\*)|(?<!\*)\*\s*$")


ASKED_HINT = ("the page's own code asks for it: give it an input; only when it has no star and the form is sent without it, "
              "add a review note naming the tool and the field")


def _asked_by_page(name: str, fld: dict[str, Any], copies: Iterable[dict[str, Any]], review_notes: Iterable[str]) -> bool:
    """The page's own code asks for a field whose HTML has no `required`: a star on its label, placeholder or a list's
    first option; the same field is required in a copy of the form on another page (`copies`); or a list that has no
    choice yet, so the page fills it after another choice; or a list of a form that sends something, whose first
    choice is empty ("Choose a showroom"). Only a field a tool can fill (it has a css_selector). Only
    the star is a proof, the others are signs: a review note naming the tool and the field frees the tool."""
    if not fld.get("css_selector") or fld.get("type") == "password" or fld.get("sensitive") or says_optional(fld):
        return False
    options = fld.get("options") or []
    first = (fld.get("option_labels") or options)[:1] if fld.get("type") == "select" else []
    if any(_STAR.search(text or "") for text in (fld.get("label"), fld.get("placeholder"), *first)):
        return True
    if any(_names(name, note) and _names(fld["name"], note) for note in review_notes):
        return False
    return ((fld.get("type") == "select" and bool(options) and not options[0]
             and (not any(options) or any(form.get("risk") == "mutating" for form in copies)))
            or any(f.get("required") and (f["name"], f.get("css_selector")) == (fld["name"], fld["css_selector"])
                   for form in copies for f in form["fields"]))


def _unmapped_required_fields(form: dict[str, Any], mapped: set[str],
                              asked: Callable[[dict[str, Any]], bool] = lambda fld: False) -> list[dict[str, Any]]:
    """B9: required fields a declarative_form leaves empty, so the browser blocks the submit. A hidden
    field is the page's own; the browser does not check a disabled one, and no tool can set it; a required
    file field gets its own message (_file_form_errors). `asked` adds the fields only the page's own code asks for
    (_asked_by_page)."""
    return [fld for fld in form["fields"]
            if (fld.get("required") or asked(fld)) and fld.get("type") not in ("hidden", "file") and not fld.get("hidden") and not fld.get("disabled")
            and fld.get("css_selector") not in mapped]


def _declarative_fits(action: dict[str, Any], form: dict[str, Any]) -> bool:
    """The declarative_form checks of validate_scan_result (step 4) pass for this form: it is native,
    every mapped selector is one of its fields (_field_selectors), and no required field is left
    empty (_unmapped_required_fields)."""
    mapped = set((action.get("fields") or {}).values())
    return (bool(form.get("native")) and all(sel in _field_selectors(form) for sel in mapped)
            and not _unmapped_required_fields(form, mapped))


def _choice_values(schema: dict[str, Any]) -> list[Any] | None:
    """The values an input schema allows when it lists them: `enum`, `const`, or a oneOf / anyOf of
    `const` branches (each with a title, say). None when it does not list them."""
    if isinstance(schema.get("enum"), list):
        return schema["enum"]
    if "const" in schema:
        return [schema["const"]]
    for key in ("oneOf", "anyOf"):
        branches = schema.get(key)
        if isinstance(branches, list) and branches and all(isinstance(b, dict) and "const" in b for b in branches):
            return [b["const"] for b in branches]
    return None


def _ambiguous_form_errors(name: str, form: dict[str, Any], tool: dict[str, Any],
                           site_map: dict[str, Any]) -> list[str]:
    """`form:has([name="email"])` matches EVERY form that has such a field, so on a page with a
    newsletter form and an unsubscribe form the loader may submit the wrong one. The error shows when
    another native form with a different method or action has that field on a page the tool is
    offered on (every page when there is no available_on; a route with a {placeholder} also covers
    the pages it can match)."""
    selector = form.get("css_selector") or ""
    match = _NAME_SELECTOR.match(selector)
    if not match:
        return []
    field = match.group(1)
    routes = tool.get("available_on")
    page_ids = {p["id"] for p in site_map["pages"]
                if routes is None or any(_routes_overlap(r, p["route_template"]) for r in routes)}

    def endpoint(f: dict[str, Any]) -> tuple[Any, Any]:
        return (f.get("method"), f.get("action"))

    in_scope = [f for f in site_map["forms"] if f["page_id"] in page_ids and f.get("native")]
    # The endpoints this selector reaches where the tool is offered; the evidence form if none.
    mine = {endpoint(f) for f in in_scope if f.get("css_selector") == selector} or {endpoint(form)}
    others = [f for f in in_scope
              if endpoint(f) not in mine and any(x["name"] == field for x in f["fields"])]
    if not others:
        return []
    better = sorted({f["css_selector"] for f in in_scope
                     if endpoint(f) in mine and f.get("css_selector")
                     and not _NAME_SELECTOR.match(f["css_selector"])
                     and any(x["name"] == field for x in f["fields"])})
    hint = (f"; use a selector that names this form, such as {better[0]}" if better
            else "; set available_on to the pages where only this form has that field")
    other = others[0]
    sends = f" ({(other.get('method') or '').upper()} {urlsplit(other.get('action') or '').path})".replace("( ", "(")
    return [f"{name}: form_selector {selector} also matches {other['id']}{sends}{hint}"]
