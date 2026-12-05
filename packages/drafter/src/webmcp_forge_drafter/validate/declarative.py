"""Rules for a `declarative_form` tool (4): a native form of the site map, every field mapped both ways."""
from __future__ import annotations

from typing import Any

from webmcp_forge_schema.selectors import is_pure_css

from .common import _is_card_field
from .context import Draft
from .files import _declarative_file_errors
from .forms import (_ambiguous_form_errors, _checkbox_boolean_errors, _field_input_errors, _field_selectors,
                    _fields_reversed, _form_for, _unmapped_required_fields)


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
            mapped = set(action["fields"].values())
            # B9: an input that fills nothing is ignored; a required field left empty blocks the submit.
            for prop in props:
                if prop not in action["fields"]:
                    errors.append(f"{name}: input {prop} is not mapped to a form field")
            for fld in _unmapped_required_fields(form, mapped):
                errors.append(f"{name}: required form field {fld['name']} is not mapped")
            for fld in form["fields"]:
                if fld.get("css_selector") in mapped and _is_card_field(fld):
                    errors.append(f"{name}: raw card field {fld['name']} not allowed; take a payment_method_id")
            by_selector = {fld.get("css_selector"): fld for fld in form["fields"] if fld.get("css_selector")}
            for prop, selector in action["fields"].items():
                fld = by_selector.get(selector)
                errors += _field_input_errors(name, prop, fld, props, limits_by_field.get(id(fld), ()))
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
