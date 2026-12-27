"""A DOM tool gets a family route (/jobs/{slug}/) when the explorer recorded its steps on two sibling
pages (spec: docs/specs/2026-10-31-stop-before-send-design.md, part 5)."""

import copy

import pytest

from webmcp_forge_drafter.family_routes import _one_tool_draft, fix_family_routes
from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema import validate_doc

SEL = ["button.open-cv", "input#your-name", "input#your-email"]
KINDS = ["click", "fill", "fill"]


def _page(site_map, pid, path):
    page = copy.deepcopy(site_map["pages"][0])
    page.update({"id": pid, "url": f"http://localhost:3003{path}", "route_template": path,
                 "title": "Job", "request_ids": [], "links": []})
    return page


def _steps(first, page_id, selectors=SEL):
    return [{"id": f"s{first + i}", "page_id": page_id, "kind": k, "css_selector": sel, "label": sel,
             "value": "" if k == "click" else "Sample Name", "request_ids": [], "navigated_to": None}
            for i, (k, sel) in enumerate(zip(KINDS, selectors))]


def _flow(fid, page_id, step_ids, tool=None):
    flow = {"id": fid, "name": "Fill the form", "why": "Filled it.", "task": "t1", "start_page": page_id,
            "steps": step_ids, "request_ids": [], "outcome": "completed", "stopped_by": None}
    if tool:
        flow["tool"] = tool
    return flow


DESIGN = {"name": "fill_application", "type": "dom_simulation", "consequential": False,
          "description": "Fill the form.", "inputs": {"name": "s31", "email": "s32"}, "fixed": ["s30"],
          "available_on": ["/jobs/a/", "/jobs/b/"]}


@pytest.fixture
def jobs_map(site_map):
    doc = copy.deepcopy(site_map)
    doc["pages"] += [_page(site_map, "p30", "/jobs/a/"), _page(site_map, "p31", "/jobs/b/"),
                     _page(site_map, "p32", "/jobs/c/")]
    doc["steps"] = _steps(30, "p30") + _steps(40, "p31")
    doc["flows"] = [_flow("fl30", "p30", ["s30", "s31", "s32"], copy.deepcopy(DESIGN)),
                    _flow("fl31", "p31", ["s40", "s41", "s42"])]
    assert validate_doc("site-map", doc) == []
    return doc


def _doc(routes=("/jobs/a/", "/jobs/b/"), selectors=SEL):
    steps = [{"op": "click", "selector": selectors[0]},
             {"op": "fill", "selector": selectors[1], "value": "{{name}}"},
             {"op": "fill", "selector": selectors[2], "value": "{{email}}"}]
    tool = {"name": "fill_application", "description": "Fill the job application form.",
            "input_schema": {"type": "object", "properties": {"name": {"type": "string"},
                                                              "email": {"type": "string"}},
                             "required": ["name", "email"], "additionalProperties": False},
            "annotations": {"readOnlyHint": False}, "consequential": False,
            "action": {"type": "dom_simulation", "steps": steps}, "available_on": list(routes)}
    ev = {"page_ids": ["p30", "p31"], "form_ids": [], "action_ids": [], "request_ids": [],
          "flow_ids": ["fl30", "fl31"], "step_ids": ["s30", "s31", "s32"], "tier_reason": "From fl30.",
          "confidence": 0.8}
    return {"manifest": {"tools": [tool]}, "evidence": {"fill_application": ev}, "review_notes": []}


def _routes(doc):
    return doc["manifest"]["tools"][0]["available_on"]


def test_two_recordings_make_a_dom_family(jobs_map):
    doc = _doc()
    notes = fix_family_routes(doc, jobs_map)
    assert _routes(doc) == ["/jobs/{slug}/"]
    assert notes and notes[0].startswith("code: fill_application: available_on")
    assert notes[0] in doc["review_notes"]


def test_one_recording_keeps_the_literal_route(jobs_map):
    jobs_map["flows"] = jobs_map["flows"][:1]
    jobs_map["steps"] = jobs_map["steps"][:3]
    doc = _doc()
    assert fix_family_routes(doc, jobs_map) == []
    assert _routes(doc) == ["/jobs/a/", "/jobs/b/"]


def test_no_family_when_a_sibling_recording_differs(jobs_map):
    jobs_map["steps"][4]["css_selector"] = 'input[name="your-name"]'  # the form changed on job b
    doc = _doc()
    assert fix_family_routes(doc, jobs_map) == []
    assert _routes(doc) == ["/jobs/a/", "/jobs/b/"]


def test_no_family_for_a_positional_selector(jobs_map):
    positional = ["button.open-cv", "div:nth-of-type(2) > input", "input#your-email"]
    for i, step in enumerate(jobs_map["steps"]):
        step["css_selector"] = positional[i % 3]
    doc = _doc(selectors=positional)
    assert fix_family_routes(doc, jobs_map) == []
    assert _routes(doc) == ["/jobs/a/", "/jobs/b/"]


def test_no_family_for_a_language_parent(jobs_map):
    for page, path in zip(jobs_map["pages"][-3:], ("/en/a/", "/en/b/", "/en/c/")):
        page["url"], page["route_template"] = f"http://localhost:3003{path}", path
    jobs_map["flows"][0]["tool"]["available_on"] = ["/en/a/", "/en/b/"]
    doc = _doc(routes=("/en/a/", "/en/b/"))
    assert fix_family_routes(doc, jobs_map) == []
    assert _routes(doc) == ["/en/a/", "/en/b/"]


def test_a_dom_tool_with_a_navigate_step_keeps_its_routes(jobs_map):
    doc = _doc()
    doc["manifest"]["tools"][0]["action"]["steps"].insert(0, {"op": "navigate", "url": "/jobs/a/"})
    assert fix_family_routes(doc, jobs_map) == []
    assert _routes(doc) == ["/jobs/a/", "/jobs/b/"]


def test_no_family_when_a_click_is_another_pages_send(jobs_map):
    # On /jobs/c/ (no recording there) the scanner saw a form whose Send is button.open-cv.
    jobs_map["forms"].append({
        "id": "f32", "page_id": "p32", "selector": "form#other", "css_selector": "form#other", "native": True,
        "method": "post", "action": "http://localhost:3003/api/f32", "submit_selector": "button.open-cv",
        "submit_css_selector": "button.open-cv", "kind_hint": "unknown", "risk": "mutating",
        "submitted": False, "fields": []})
    doc = _doc()
    assert fix_family_routes(doc, jobs_map) == []
    assert _routes(doc) == ["/jobs/a/", "/jobs/b/"]


def _family_errors(doc, site_map):
    """#262: the validator's family-route proof on a DOM tool whose family route the model wrote."""
    t = doc["manifest"]["tools"][0]
    draft = _one_tool_draft(t, doc["evidence"], [], site_map, SiteIndex(site_map).origin, None)
    return [e for e in validate_scan_result(draft, site_map, whole_draft=False) if "is a family route" in e]


def test_a_family_route_the_model_wrote_passes_with_two_recordings(jobs_map):
    assert _family_errors(_doc(routes=("/jobs/{slug}/",)), jobs_map) == []


def test_a_family_route_the_model_wrote_needs_two_recordings(jobs_map):
    jobs_map["flows"] = jobs_map["flows"][:1]
    jobs_map["steps"] = jobs_map["steps"][:3]
    errors = _family_errors(_doc(routes=("/jobs/{slug}/",)), jobs_map)
    assert [e.split(" but")[0] for e in errors] == ["fill_application: available_on /jobs/{slug}/ is a family route,"]
    assert _family_errors(_doc(), jobs_map) == []  # the literal routes are not a family


def test_a_family_route_the_model_wrote_must_not_send_a_covered_form(jobs_map):
    jobs_map["forms"].append({
        "id": "f32", "page_id": "p32", "selector": "form#other", "css_selector": "form#other", "native": True,
        "method": "post", "action": "http://localhost:3003/api/f32", "submit_selector": "button.open-cv",
        "submit_css_selector": "button.open-cv", "kind_hint": "unknown", "risk": "mutating",
        "submitted": False, "fields": []})
    errors = _family_errors(_doc(routes=("/jobs/{slug}/",)), jobs_map)
    assert len(errors) == 1 and "a form's Send" in errors[0]


def test_a_link_to_an_item_page_does_not_free_a_family_route_from_the_proof(jobs_map):
    # Codex review: a followed link /jobs/123/ templates to /jobs/{id}/, the same route normalised;
    # only a page the scan opened makes a template its own, not a link
    jobs_map["flows"] = jobs_map["flows"][:1]
    jobs_map["steps"] = jobs_map["steps"][:3]
    link = copy.deepcopy(jobs_map["actions"][0])
    link.update(id="a90", result={**(link.get("result") or {}), "navigated_to": "http://localhost:3003/jobs/123/"})
    jobs_map["actions"].append(link)
    assert len(_family_errors(_doc(routes=("/jobs/{slug}/",)), jobs_map)) == 1


def test_recordings_count_per_page_also_with_an_old_shared_template(jobs_map):
    # Codex review: a map from before a templating change gave the job pages one old template
    for page in jobs_map["pages"][-3:]:
        page["route_template"] = "/{id}/{id2}/"
    assert _family_errors(_doc(routes=("/jobs/{slug}/",)), jobs_map) == []


def test_a_click_on_a_covered_send_spelled_otherwise_is_refused(jobs_map):
    # Codex review: the form on /jobs/c/ records its Send as .open-cv, the tool clicks button.open-cv
    jobs_map["forms"].append({
        "id": "f32", "page_id": "p32", "selector": "form#other", "css_selector": "form#other", "native": True,
        "method": "post", "action": "http://localhost:3003/api/f32", "submit_selector": ".open-cv",
        "submit_css_selector": ".open-cv", "kind_hint": "unknown", "risk": "mutating",
        "submitted": False, "fields": []})
    assert any("a form's Send" in e for e in _family_errors(_doc(routes=("/jobs/{slug}/",)), jobs_map))
    doc = _doc()
    assert fix_family_routes(doc, jobs_map) == [] and _routes(doc) == ["/jobs/a/", "/jobs/b/"]


def test_one_page_recorded_under_two_spellings_counts_once(jobs_map):
    # Codex review round 2: /jobs/%61/ is /jobs/a/, so the steps are recorded on one page only
    jobs_map["pages"][-2].update(url="http://localhost:3003/jobs/%61/", route_template="/jobs/%61/")
    assert len(_family_errors(_doc(routes=("/jobs/{slug}/",)), jobs_map)) == 1


def _read(routes, steps=({"op": "extract", "selector": "div.price_list"},), consequential=False):
    return {"name": "read_price", "consequential": consequential, "available_on": list(routes),
            "action": {"type": "dom_simulation", "steps": [dict(s) for s in steps]}}


MODEL_PAGES = {"/models/laptop/road/x/", "/models/tablet/big/y/", "/models/laptop/{id}/", "/models/", "/sales/",
               "/branch/a/b/", "/models/tablet/big/{id}/"}


def test_an_item_read_is_offered_on_every_page_of_its_kind():
    """Model pages under different parents have no family route: a read gets every scanned page of its depth."""
    from webmcp_forge_drafter.family_routes import _item_read_routes
    assert _item_read_routes(_read(["/models/laptop/road/x/"]), ["/models/laptop/road/x/"], MODEL_PAGES) == [
        "/models/tablet/big/y/", "/models/tablet/big/{id}/"]


@pytest.mark.parametrize("tool", [
    _read(["/models/laptop/road/x/"], consequential=True),
    _read(["/models/laptop/road/x/"], steps=({"op": "click", "selector": "button.more"},)),
    _read(["/models/laptop/road/x/"], steps=({"op": "extract", "selector": "div > p:nth-of-type(2)"},)),
    _read(["/sales/"]),                       # a top page is no item page
    _read(["/models/laptop/road/z/"]),          # a route the scan never saw
])
def test_no_wider_routes_for_a_write_a_click_a_position_or_a_top_page(tool):
    from webmcp_forge_drafter.family_routes import _item_read_routes
    assert _item_read_routes(tool, tool["available_on"], MODEL_PAGES) == []


def test_a_trailing_slash_does_not_hide_a_sibling():
    """Codex review: /models/laptop/road/z is one segment from /models/laptop/road/x/: the family rules decide."""
    from webmcp_forge_drafter.family_routes import _item_read_routes
    assert _item_read_routes(_read(["/models/laptop/road/x/"]), ["/models/laptop/road/x/"],
                             {"/models/laptop/road/x/", "/models/laptop/road/z"}) == []


def test_a_read_on_a_short_item_route_is_offered_on_leaf_item_pages_at_other_depths():
    """Chain-store site b21: the explorer read a model only on /models/750-slate/ (route /models/{id}-{slug}/); the
    other model pages are deeper. Leaf pages of the same first segment count; a list page (/models/laptop/) does not."""
    from webmcp_forge_drafter.family_routes import _item_read_routes
    pages = {"/models/{id}-{slug}/", "/models/laptop/", "/models/laptop/road/x/", "/models/tablet/big/{id}/", "/sales/"}
    assert _item_read_routes(_read(["/models/{id}-{slug}/"]), ["/models/{id}-{slug}/"], pages) == [
        "/models/laptop/road/x/", "/models/tablet/big/{id}/"]



def test_a_category_with_a_child_in_other_hex_case_is_no_leaf():
    """Codex review: %d7%91 and %D7%91 are one path, so /models/laptop/%d7%91/ has the child /models/laptop/%D7%91/x/."""
    from webmcp_forge_drafter.family_routes import _item_read_routes
    pages = {"/models/{id}-{slug}/", "/models/laptop/%d7%91/", "/models/laptop/%D7%91/x/"}
    assert _item_read_routes(_read(["/models/{id}-{slug}/"]), ["/models/{id}-{slug}/"], pages) == ["/models/laptop/%D7%91/x/"]


def test_a_leaf_page_that_links_to_the_items_is_their_list(site_map):
    """Chain-store run b42: /models/all-models/ is a leaf two segments deep, like a short model route, but it links to
    every model page; an item read there found nothing. A model page links to one other model only. Links match
    pages by path: a query, a #part and the end slash do not count."""
    items = ["/models/laptop/road/a/", "/models/laptop/road/b/", "/models/tablet/big/c/", "/models/tablet/big/d/"]
    doc_map = copy.deepcopy(site_map)
    pages = [_page(site_map, f"p{50 + i}", path) for i, path in enumerate(["/models/all-models/", *items])]
    pages[0]["links"] = ["http://localhost:3003/models/laptop/road/a/?from=all", "http://localhost:3003/models/laptop/road/b",
                         "http://localhost:3003/models/tablet/big/c/#price", "http://localhost:3003/models/tablet/big/d/"]
    pages[1]["links"] = ["http://localhost:3003/models/laptop/road/b/"]
    doc_map["pages"] += pages
    doc_map["steps"] = [{"id": "s50", "page_id": "p51", "kind": "extract", "css_selector": "div.price_list",
                         "label": "Price", "value": "49,900", "request_ids": [], "navigated_to": None}]
    assert validate_doc("site-map", doc_map) == []

    def run(listed):
        tool = {"name": "read_price", "description": "Read the price of the model on this page.",
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                "annotations": {"readOnlyHint": True}, "consequential": False, "available_on": list(listed),
                "action": {"type": "dom_simulation", "steps": [{"op": "extract", "selector": "div.price_list"}]}}
        ev = {"page_ids": ["p51"], "form_ids": [], "action_ids": [], "request_ids": [], "step_ids": ["s50"], "tier_reason": "x",
              "confidence": 0.8}
        doc = {"manifest": {"tools": [tool]}, "evidence": {"read_price": ev}, "review_notes": []}
        fix_family_routes(doc, doc_map)
        return _routes(doc)
    assert run([items[0]]) == [items[0], items[2], items[3]]
    pages[0]["links"] = pages[0]["links"][:2]  # two links are no list: as many as a model page with two related models
    assert "/models/all-models/" in run([items[0]])
