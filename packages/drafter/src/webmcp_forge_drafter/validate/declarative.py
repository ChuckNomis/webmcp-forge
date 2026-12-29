"""Rules for a `declarative_form` tool (4): a native form of the site map, every field mapped both ways."""
from __future__ import annotations

from typing import Any

from webmcp_forge_schema.selectors import is_pure_css

from .common import _is_card_field
from .context import Draft
from .files import _declarative_file_errors, _same_form
from .forms import (ASKED_HINT, _ambiguous_form_errors, _asked_by_page, _checkbox_boolean_errors, _field_input_errors, _field_selectors,
                    _fields_reversed, _form_for, _unmapped_required_fields)


def _other_page_field_errors(name: str, form_sel: str, form: dict[str, Any], fields: dict[str, str],
                             tool: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """Each field the tool fills is a field of every form it can send (files._forms_sent: any spelling of the form
    selector, on each page it lists, every page when it lists none). A chain-store site's contact form has a subject list
    on the contact page; the form of the same selector on the branch pages keeps subject hidden, so the loader
    refused the call there ("field subject type hidden is never filled"). A field counts in any spelling."""
    from .common import _same_element  # noqa: PLC0415
    from .files import _forms_sent  # noqa: PLC0415

    pages = {p["id"]: p.get("route_template") or "" for p in site_map["pages"]}
    for f in _forms_sent(form_sel, form, tool, site_map):
        if not f["native"] or f["page_id"] == form["page_id"]:
            continue  # two forms on the cited form's own page: _ambiguous_form_errors
        have = [x for x in _field_selectors(f) if x]
        missing = [prop for prop, sel in fields.items()
                   if not any(sel == x or _same_element(sel, x) or _same_element(x, sel) for x in have)]
        if missing:
            return [f"{name}: form {f['id']} on {pages.get(f['page_id'], '?')} has no field {', '.join(missing)}; "
                    "list only the pages whose form has every field the tool fills, or make one tool for each kind of form"]
    return []


def declarative_form_errors(c: Draft, tool: dict[str, Any], ev: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """4. A declarative_form: a native form of the site map, every field mapped both ways."""
    name = tool["name"]
    action = tool["action"]
    site_map, limits_by_field, review_notes = c.site_map, c.limits_by_field, c.review_notes
    errors: list[str] = []
    form_sel = action["form_selector"]
    form = _form_for(form_sel, tool, site_map, list(ev.get("form_ids") or []))
    if not is_pure_css(form_sel):
        errors.append(f"{name}: selector {form_sel} is not CSS-only")
    elif form is None or not form["native"]:
        errors.append(f"{name}: form_selector is not a native form")
    else:
        errors += _ambiguous_form_errors(name, form, tool, site_map)
        field_selectors = _field_selectors(form)
        if _fields_reversed(action["fields"], field_selectors, props):
            # One clear message instead of one per field, so a repair round can fix it.
            example = next((f"{{\"{f['name']}\": \"{f['css_selector']}\"}}" for f in form["fields"]
                            if f.get("css_selector")), '{"email": "#email"}')
            errors.append(f"{name}: action.fields is the wrong way round: it maps each input name to "
                          f"the field's css_selector, for example {example}")
        else:
            for prop, selector in action["fields"].items():
                if not is_pure_css(selector):
                    errors.append(f"{name}: selector {selector} is not CSS-only")
                elif selector not in field_selectors:
                    errors.append(f"{name}: field selector {selector} not in form {form['id']}")
                if prop not in props:
                    errors.append(f"{name}: field {prop} not in input_schema")
            errors += _other_page_field_errors(name, form_sel, form, action["fields"], tool, site_map)
            mapped = set(action["fields"].values())
            # B9: an input that fills nothing is ignored; a required field left empty blocks the submit.
            for prop in props:
                if prop not in action["fields"]:
                    errors.append(f"{name}: input {prop} is not mapped to a form field")
            copies = [f for f in site_map["forms"] if _same_form(f, form)]
            for fld in _unmapped_required_fields(form, mapped, lambda x: _asked_by_page(name, x, copies, review_notes)):
                errors.append(f"{name}: required form field {fld['name']} is not mapped"
                              + ("" if fld.get("required") else f" ({ASKED_HINT})"))
            for fld in form["fields"]:
                if fld.get("css_selector") in mapped and _is_card_field(fld):
                    errors.append(f"{name}: raw card field {fld['name']} not allowed; take a payment_method_id")
            by_selector = {fld.get("css_selector"): fld for fld in form["fields"] if fld.get("css_selector")}
            for prop, selector in action["fields"].items():
                fld = by_selector.get(selector)
                errors += _field_input_errors(name, prop, fld, props, limits_by_field.get(id(fld), ()))
                if fld and fld.get("disabled"):
                    errors.append(f"{name}: the page keeps field {fld['name']} disabled (also after the scan filled the form), so "
                                  f"the loader refuses it; remove input {prop}, and add a review note that the person sets it on the page")
                if fld:
                    peers = [g for g in form["fields"] if g.get("css_selector") == selector]
                    errors += _checkbox_boolean_errors(name, prop, fld, peers, props)
            errors += _declarative_file_errors(name, action, form, tool, site_map, review_notes)
            if form.get("opener_selector"):
                errors.append(f"{name}: form {form['id']} sits in a closed drawer, so its fields are hidden "
                              f"and the loader refuses them; use a dom_simulation with an open step on each "
                              f"outer_opener_selectors (outermost first) and on {form.get('opener_css_selector') or form['opener_selector']} first")
            closed = [fld["name"] for fld in form["fields"]
                      if fld.get("opener_selector") and fld.get("css_selector") in mapped]
            if closed:  # a field in its own closed section (#231): a declarative form cannot open it either
                errors.append(f"{name}: field {closed[0]} of form {form['id']} sits in a closed section, so it "
                              f"is hidden and the loader refuses it; use a dom_simulation that opens the form's "
                              f"drawer (if any), then the field's opener_css_selector, then fills it")
    return errors
