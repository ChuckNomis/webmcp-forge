"""One filter tool for every collection page of a shop (#240).

A Shopify shop has the same filter form on each collection page (/collections/sofas,
/collections/beds, ...): price from and to, a group of brand checkboxes, stock, sort, inside a closed
drawer. The brands differ per page and the scanner records each box by its own id. So:

- `<form selector> [name="<name>"]` means a whole group of checkboxes with one name (site_index's
  checkbox_groups), and a DOM `select` step sets the group from a list.
- A DOM tool listed on two such pages gets the family route /collections/{slug} when the scan saw
  the same form, with every selector the tool uses, on every page the family covers (no explorer
  recording needed).
"""

import copy

import pytest

from webmcp_forge_drafter.family_routes import _one_tool_draft, fix_family_routes
from webmcp_forge_drafter.site_index import SiteIndex, checkbox_groups
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema import validate_doc

FORM = "#Facets"
OPENER = "details:has(#Facets) > summary"
BRANDS = f'{FORM} [name="filter.brand"]'
BRANDS_BY_PAGE = {"a": ["Oakline", "Cedarly"], "b": ["Radius", "Oakline"], "c": ["Mapleton", "Willowy"]}


def _field(name, ftype, selector, options=()):
    return {"name": name, "label": name, "type": ftype, "required": False,
            "constraints": {"minlength": None, "maxlength": None, "min": None, "max": None,
                            "pattern": None, "step": None},
            "options": list(options), "placeholder": "", "selector": selector, "css_selector": selector}


def _form(fid, page_id, url, brands):
    fields = [_field("filter.v.price.gte", "number", '[name="filter.v.price.gte"]'),
              _field("filter.v.price.lte", "number", '[name="filter.v.price.lte"]')]
    fields += [_field("filter.brand", "checkbox", f"#Filter-brand-{i + 1}", [b]) for i, b in enumerate(brands)]
    fields.append(_field("sort_by", "select", "#SortBy", ["manual", "price-ascending", "price-descending"]))
    return {"id": fid, "page_id": page_id, "selector": FORM, "css_selector": FORM, "native": True,
            "method": None, "action": url, "own_method": "GET", "own_action": url,
            "submit_selector": None, "submit_css_selector": None, "kind_hint": "unknown", "risk": "mutating",
            "submitted": False, "opener_selector": OPENER, "opener_css_selector": OPENER, "fields": fields}


@pytest.fixture
def shop_map(site_map):
    doc = copy.deepcopy(site_map)
    for i, handle in enumerate(BRANDS_BY_PAGE):
        path = f"/collections/{handle}"
        url = f"http://localhost:3003{path}"
        page = copy.deepcopy(site_map["pages"][0])
        page.update({"id": f"p5{i}", "url": url, "route_template": path, "title": handle,
                     "request_ids": [], "links": []})
        doc["pages"].append(page)
        doc["forms"].append(_form(f"f5{i}", f"p5{i}", url, BRANDS_BY_PAGE[handle]))
    assert validate_doc("site-map", doc) == []
    return doc


def _doc(routes=("/collections/a", "/collections/b"), steps=None):
    steps = steps or [{"op": "open", "selector": OPENER},
                      {"op": "fill", "selector": '[name="filter.v.price.gte"]', "value": "{{min_price}}"},
                      {"op": "fill", "selector": '[name="filter.v.price.lte"]', "value": "{{max_price}}"},
                      {"op": "select", "selector": BRANDS, "value": "{{brands}}"},
                      {"op": "select", "selector": "#SortBy", "value": "{{sort_by}}"}]
    tool = {"name": "filter_collection", "description": "Filter and sort the products of this collection.",
            "input_schema": {"type": "object", "properties": {
                "min_price": {"type": "number"}, "max_price": {"type": "number"},
                "brands": {"type": "array", "items": {"type": "string"}},
                "sort_by": {"type": "string", "enum": ["manual", "price-ascending", "price-descending"]}},
                "required": [], "additionalProperties": False},
            "annotations": {"readOnlyHint": False}, "consequential": False,
            "action": {"type": "dom_simulation", "steps": steps}, "available_on": list(routes)}
    ev = {"page_ids": ["p50", "p51"], "form_ids": ["f50", "f51"], "action_ids": [], "request_ids": [],
          "tier_reason": "The filter form sits in a drawer.", "confidence": 0.8}
    return {"manifest": {"tools": [tool]}, "evidence": {"filter_collection": ev}, "review_notes": []}


def _routes(doc):
    return doc["manifest"]["tools"][0]["available_on"]


def _errors(doc, shop_map):
    t = doc["manifest"]["tools"][0]
    draft = _one_tool_draft(t, doc["evidence"], [], shop_map, SiteIndex(shop_map).origin, None)
    return [e for e in validate_scan_result(draft, shop_map, whole_draft=False) if e.startswith(t["name"])]


def test_a_group_of_checkboxes_with_one_name_has_a_selector(shop_map):
    shop_map["forms"][0]["fields"].append(_field("lonely", "text", "#lonely"))
    groups = checkbox_groups(shop_map)
    assert [f["id"] for f, _ in groups[BRANDS]] == ["f50", "f51", "f52"]
    assert [b["options"] for b in groups[BRANDS][1][1]] == [["Radius"], ["Oakline"]]
    assert BRANDS in SiteIndex(shop_map).all_css_selectors()
    assert f'{FORM} [name="sort_by"]' not in groups  # a select, not a box
    assert f'{FORM} [name="lonely"]' not in groups


def test_a_group_of_one_box_still_takes_a_list(shop_map):
    # demostore: a collection with only one brand has one brand box
    shop_map["forms"][-1]["fields"] = [f for f in shop_map["forms"][-1]["fields"] if f["css_selector"] != "#Filter-brand-2"]
    assert [len(boxes) for _, boxes in checkbox_groups(shop_map)[BRANDS]] == [2, 2, 1]
    doc = _doc(routes=("/collections/c",))
    assert _errors(doc, shop_map) == []
    doc["manifest"]["tools"][0]["input_schema"]["properties"]["brands"] = {"type": "boolean"}
    assert any("so it must be an array" in e for e in _errors(doc, shop_map))
    fix_family_routes(_doc(), shop_map)


def test_the_filter_tool_passes_the_validator(shop_map):
    assert _errors(_doc(), shop_map) == []


def test_the_brands_input_must_be_a_list(shop_map):
    doc = _doc()
    doc["manifest"]["tools"][0]["input_schema"]["properties"]["brands"] = {"type": "string"}
    assert any("input brands fills the group of checkboxes filter.brand, so it must be an array" in e
               for e in _errors(doc, shop_map))


def test_the_filter_tool_gets_the_family_route_from_the_scan(shop_map):
    doc = _doc()
    notes = fix_family_routes(doc, shop_map)
    assert _routes(doc) == ["/collections/{slug}"]
    assert notes and notes[0].startswith("code: filter_collection: available_on /collections/a, /collections/b")
    assert _errors(doc, shop_map) == []


def test_a_covered_error_page_with_none_of_the_selectors_does_not_block_the_family(shop_map):
    # demostore: 5 of 49 collection pages were "Something went wrong" with no form at all. The tool
    # stops at its first step there (no drawer to open) and changes nothing.
    shop_map["forms"] = [f for f in shop_map["forms"] if f["id"] != "f52"]
    doc = _doc()
    fix_family_routes(doc, shop_map)
    assert _routes(doc) == ["/collections/{slug}"]


def test_no_family_when_a_covered_page_has_a_selector_outside_the_form(shop_map):
    form = next(f for f in shop_map["forms"] if f["id"] == "f52")
    form.update(css_selector="#OtherForm", selector="#OtherForm")  # #SortBy is in another form there
    doc = _doc()
    assert fix_family_routes(doc, shop_map) == []
    assert _routes(doc) == ["/collections/a", "/collections/b"]


def test_no_family_when_a_covered_page_has_other_forms_but_not_this_one(shop_map):
    # Only a page with no form at all counts as an error page (#240 review): the scan may have
    # recorded the page's forms under other selectors
    form = next(f for f in shop_map["forms"] if f["id"] == "f52")
    form.update(css_selector="#Other", selector="#Other",
                fields=[_field("q", "text", "#q")], opener_selector=None, opener_css_selector=None)
    doc = _doc()
    assert fix_family_routes(doc, shop_map) == []


@pytest.mark.parametrize("change", [
    lambda f: f["fields"][0].update(sensitive=True),      # the price box is a card field there
    lambda f: f["fields"][0].update(hidden=True),         # a spam trap there
    lambda f: f.update(risk="irreversible"),              # the form places an order there
    lambda f: f.update(own_action="https://pay.example/x", action="https://pay.example/x"),
    lambda f: f["fields"][2].update(hidden=True),         # a brand box in the group is a trap there
    lambda f: f["fields"][3].update(sensitive=True),      # a brand box in the group is sensitive there
])
def test_no_family_when_a_covered_copy_is_less_safe(shop_map, change):
    change(next(f for f in shop_map["forms"] if f["id"] == "f52"))
    doc = _doc()
    assert fix_family_routes(doc, shop_map) == []
    assert _routes(doc) == ["/collections/a", "/collections/b"]


FAMILY_ERROR = "filter_collection: available_on /collections/{handle} is a family route, but"


def test_a_family_route_the_model_wrote_passes_when_the_scan_proves_it(shop_map):
    # #262: the same proof as code's collapse, also when the model wrote the family itself
    assert _errors(_doc(routes=("/collections/{handle}",)), shop_map) == []


@pytest.mark.parametrize("change", [
    lambda m: next(f for f in m["forms"] if f["id"] == "f52").update(risk="irreversible"),
    lambda m: next(f for f in m["forms"] if f["id"] == "f52")["fields"].pop(),  # no #SortBy on /collections/c
])
def test_a_family_route_the_model_wrote_needs_the_proof(shop_map, change):
    change(shop_map)
    errors = _errors(_doc(routes=("/collections/{handle}",)), shop_map)
    assert any(e.startswith(FAMILY_ERROR) for e in errors), errors
    # the literal routes the tool was seen on stay fine
    assert not any("is a family route" in e for e in _errors(_doc(), shop_map))


def test_no_family_when_a_page_without_forms_has_a_control_with_a_tool_selector(shop_map):
    # No form there, but the scan saw a control with the drawer's selector: not an error page (round 2)
    shop_map["forms"] = [f for f in shop_map["forms"] if f["id"] != "f52"]
    action = copy.deepcopy(shop_map["actions"][0])
    action.update(id="a52", page_id="p52", css_selector=OPENER)
    shop_map["actions"].append(action)
    doc = _doc()
    assert fix_family_routes(doc, shop_map) == []


def test_no_family_from_one_page_with_the_form(shop_map):
    shop_map["forms"] = [f for f in shop_map["forms"] if f["id"] not in ("f51", "f52")]
    doc = _doc()
    assert fix_family_routes(doc, shop_map) == []


def test_no_family_when_a_selector_is_missing_on_a_covered_page(shop_map):
    shop_map["forms"][-1]["fields"] = [f for f in shop_map["forms"][-1]["fields"] if f["name"] != "sort_by"]
    doc = _doc()
    assert fix_family_routes(doc, shop_map) == []


def test_no_family_for_one_box_by_its_id(shop_map):
    # #Filter-brand-1 is Oakline on /collections/a and Radius on /collections/b: not the same box
    steps = [{"op": "open", "selector": OPENER}, {"op": "select", "selector": "#Filter-brand-1", "value": "{{oakline}}"}]
    doc = _doc(steps=steps)
    doc["manifest"]["tools"][0]["input_schema"]["properties"] = {"oakline": {"type": "boolean"}}
    assert fix_family_routes(doc, shop_map) == []
    assert _routes(doc) == ["/collections/a", "/collections/b"]


def test_no_family_for_a_click_on_a_field(shop_map):
    steps = [{"op": "open", "selector": OPENER}, {"op": "click", "selector": '[name="filter.v.price.gte"]'}]
    doc = _doc(steps=steps)
    doc["manifest"]["tools"][0]["input_schema"]["properties"] = {}
    assert fix_family_routes(doc, shop_map) == []


def test_the_family_tool_covers_every_copy_of_the_form_citing_one(shop_map):
    # build_units puts the copies on sister pages in one unit; citing one copy is enough
    from webmcp_forge_drafter.validate import coverage_errors
    from webmcp_forge_schema.units import build_units
    [unit] = [u for u in build_units(shop_map) if "f50" in u.form_ids]
    assert unit.form_ids == ["f50", "f51", "f52"]
    doc = _doc()
    doc["evidence"]["filter_collection"]["form_ids"] = ["f50"]
    fix_family_routes(doc, shop_map)
    t = doc["manifest"]["tools"][0]
    draft = _one_tool_draft(t, doc["evidence"], [], shop_map, SiteIndex(shop_map).origin, None)
    assert coverage_errors(draft, shop_map, [unit]) == []
    t["available_on"] = ["/collections/a"]  # one page only: the other copies have no tool
    errors = coverage_errors(draft, shop_map, [unit])
    assert len(errors) == 2 and "citing f51" in errors[0] and "citing f52" in errors[1]
    # A skip that names one copy covers that copy only, not the other shapes (#240 review)
    draft["skipped"] = [{"target": "f51", "reason": "the beds filter is out of scope"}]
    errors = coverage_errors(draft, shop_map, [unit])
    assert len(errors) == 1 and "citing f52" in errors[0]
    draft["skipped"] = [{"target": unit.id, "reason": "filters are out of scope"}]
    assert coverage_errors(draft, shop_map, [unit]) == []
    # The merge step's skip of a dropped tool names the unit too, also when it holds 3+ copies
    from webmcp_forge_drafter.unit_flow import _skip_target
    draft["skipped"] = [{"target": _skip_target(unit, "filter_collection"), "reason": "merged"}]
    assert unit.id in draft["skipped"][0]["target"]
    assert coverage_errors(draft, shop_map, [unit]) == []


@pytest.mark.parametrize("action", [None, {"type": "declarative_form", "form_selector": FORM, "fields": {
    "min_price": '[name="filter.v.price.gte"]', "max_price": '[name="filter.v.price.lte"]'}}])
def test_one_tool_covers_an_own_page_form_only_where_it_runs(shop_map, action):
    # The same form on unrelated pages is one unit (#17), and each copy is still checked
    from webmcp_forge_drafter.validate import coverage_errors
    from webmcp_forge_schema.units import build_units
    forms = [f for f in shop_map["forms"] if f["id"] in ("f50", "f51", "f52")]
    for form, path in zip(forms, ("/", "/sales/", "/branch/north/")):
        url = f"http://localhost:3003{path}"
        form.update(fields=copy.deepcopy(forms[0]["fields"]), action=url, own_action=url)
        next(p for p in shop_map["pages"] if p["id"] == form["page_id"]).update(url=url, route_template=path)
    [unit] = [u for u in build_units(shop_map) if "f50" in u.form_ids]
    assert unit.form_ids == ["f50", "f51", "f52"]
    doc = _doc()
    doc["evidence"]["filter_collection"]["form_ids"] = ["f50"]
    t = doc["manifest"]["tools"][0]
    draft = _one_tool_draft(t, doc["evidence"], [], shop_map, SiteIndex(shop_map).origin, None)
    t = draft["manifest"]["tools"][0]
    t["action"] = action or t["action"]  # the DOM tool, then a form tool
    t.pop("available_on", None)  # offered on every page
    assert coverage_errors(draft, shop_map, [unit]) == []
    t["available_on"] = ["/sales/"]
    errors = coverage_errors(draft, shop_map, [unit])
    assert len(errors) == 2 and "citing f50" in errors[0] and "citing f52" in errors[1]


def test_the_unit_prompt_says_how_to_skip_every_copy():
    from webmcp_forge_drafter.prompts import UNIT_PROMPT
    assert "name the unit id (u7)" in UNIT_PROMPT


def test_the_prompt_asks_for_one_filter_tool_and_list_inputs_for_checkboxes():
    from webmcp_forge_drafter.prompts import SYSTEM_PROMPT
    assert "Never one tool per collection or category" in SYSTEM_PROMPT
    assert "Never make one tool per box, per brand or per option" in SYSTEM_PROMPT
    assert '<form css_selector> [name="<field name>"]' in SYSTEM_PROMPT


def test_a_form_with_recorded_groups_gives_only_those(shop_map):
    # #261: the scanner proved the brand group on f50; f51 had none it could prove; f52 is an older form
    forms = {f["id"]: f for f in shop_map["forms"]}
    forms["f50"]["checkbox_groups"] = [{"name": "filter.brand", "css_selector": BRANDS, "values": ["Oakline", "Cedarly"]}]
    forms["f51"]["checkbox_groups"] = []
    assert validate_doc("site-map", shop_map) == []
    groups = checkbox_groups(shop_map)
    assert [f["id"] for f, _ in groups[BRANDS]] == ["f50", "f52"]
    assert [b["options"] for b in groups[BRANDS][0][1]] == [["Oakline"], ["Cedarly"]]
    [row] = SiteIndex(shop_map).list_forms("p50")
    assert row["checkbox_groups"] == [BRANDS]
    [row] = SiteIndex(shop_map).list_forms("p51")
    assert row["checkbox_groups"] == []  # proved none: the model must not build one
    # a recorded group whose boxes a rescan turned into another field type no longer counts
    for fld in forms["f50"]["fields"]:
        if fld["name"] == "filter.brand":
            fld["type"] = "text"
    assert [f["id"] for f, _ in checkbox_groups(shop_map)[BRANDS]] == ["f52"]


def test_a_group_selector_needs_the_proof_on_the_tools_own_forms(shop_map):
    # #287: f50 proved the brand group, f51 did not; a tool on f51's page alone may not use it
    forms = {f["id"]: f for f in shop_map["forms"]}
    forms["f50"]["checkbox_groups"] = [{"name": "filter.brand", "css_selector": BRANDS, "values": ["Oakline", "Cedarly"]}]
    forms["f51"]["checkbox_groups"] = []
    doc = _doc(routes=("/collections/b",))
    doc["evidence"]["filter_collection"]["form_ids"] = ["f51"]
    doc["evidence"]["filter_collection"]["page_ids"] = ["p51"]
    assert any(f"selector {BRANDS} sets a group of checkboxes the scan could not prove on form f51" in e
               for e in _errors(doc, shop_map))
    # citing the proved f50 does not help while the tool is still offered on f51's page
    doc["evidence"]["filter_collection"].update(form_ids=["f50"], page_ids=["p50"])
    assert any("could not prove on form f51" in e for e in _errors(doc, shop_map))
    # a field of another form whose own selector is the group selector does not switch the check off
    shop_map["forms"][0]["fields"].append(_field("q", "text", BRANDS))
    assert any("could not prove on form f51" in e for e in _errors(doc, shop_map))
    shop_map["forms"][0]["fields"].pop()
    # on f50's page it is fine, and so is f52 (an older form: no checkbox_groups, built as before)
    for fid, route in (("f50", "/collections/a"), ("f52", "/collections/c")):
        doc = _doc(routes=(route,))
        doc["evidence"]["filter_collection"].update(form_ids=[fid], page_ids=["p5" + fid[-1]])
        assert _errors(doc, shop_map) == [], fid
