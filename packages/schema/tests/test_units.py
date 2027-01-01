import copy
import itertools
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR
from webmcp_forge_schema.units import action_key, bundle_route_matches, build_units, form_key, is_recorded_submit


def _site_map():
    return {
        "pages": [{"id": "p1"}, {"id": "p2"}, {"id": "p3"}],
        "forms": [],
        "actions": [],
        "requests": [],
        "bundle_endpoints": [],
    }


def _request(rid, method, path, triggered_by="page_load:p1"):
    return {"id": rid, "method": method, "path_template": path, "triggered_by": triggered_by}


def _form(fid, page, fields=("email",), action="/subscribe"):
    return {"id": fid, "page_id": page, "kind_hint": "unknown", "method": "post", "native": True,
            "risk": "mutating", "action": action, "css_selector": f"#{fid}",
            "fields": [{"name": n, "type": "text"} for n in fields]}


def _action(aid, page, text, role="button", risk="mutating", css="#x", result=None):
    return {"id": aid, "page_id": page, "selector": f"text={text}", "css_selector": css, "role": role,
            "text": text, "risk": risk, "clicked": True,
            "result": result or {"navigated_to": None, "request_ids": [], "dom_changed": True}}


def test_repeated_requests_are_one_unit():
    sm = _site_map()
    sm["requests"] = [_request("r1", "POST", "/api/cart/items"), _request("r2", "POST", "/api/cart/items"),
                      _request("r3", "GET", "/api/cart/items")]
    units = build_units(sm)
    assert [(u.kind, u.label, u.request_ids) for u in units] == [
        ("request", "POST /api/cart/items", ["r1", "r2"]),
        ("request", "GET /api/cart/items", ["r3"]),
    ]
    assert [u.id for u in units] == ["u1", "u2"]


def test_a_form_on_many_pages_is_one_unit():
    sm = _site_map()
    sm["forms"] = [_form("f1", "p1"), _form("f2", "p2"), _form("f3", "p3")]
    [unit] = build_units(sm)
    assert unit.kind == "form" and unit.form_ids == ["f1", "f2", "f3"]
    assert unit.page_ids == ["p1", "p2", "p3"]


def _collection_form(fid, handle, fields):
    url = f"https://shop.example/collections/{handle}"
    return {"id": fid, "page_id": f"p-{handle}", "page_url": url, "kind_hint": "unknown", "method": None, "own_method": "GET",
            "native": True, "risk": "mutating", "action": url, "own_action": url, "css_selector": "#Facets",
            "fields": [{"name": n, "type": "checkbox" if n == "brand" else "text"} for n in fields]}


def _shop_map(*forms):
    sm = _site_map()
    sm["pages"] = [{"id": f["page_id"], "url": f.pop("page_url")} for f in forms]
    sm["forms"] = list(forms)
    return sm


def test_one_filter_form_on_sister_pages_is_one_unit():
    # A shop's filter form on each collection page sends to its own page, with other brands and some
    # extra filters on each: one unit, so one model call writes one tool for all of them (#240)
    sm = _shop_map(_collection_form("f1", "sofas", ("price", "brand", "brand")),
                   _collection_form("f2", "beds", ("price", "brand", "bed_size")),
                   _collection_form("f3", "tables", ("price", "brand", "brand", "brand")))
    [unit] = build_units(sm)
    assert unit.kind == "form" and unit.form_ids == ["f1", "f2", "f3"]
    assert unit.page_ids == ["p-sofas", "p-beds", "p-tables"]


def test_forms_that_send_elsewhere_or_differ_stay_apart():
    other = _collection_form("f2", "beds", ("price",))
    other["css_selector"] = "#Other"
    elsewhere = _collection_form("f3", "tables", ("price",))
    elsewhere["own_action"] = elsewhere["action"] = "https://shop.example/search"  # the page stays /collections/tables
    own_elsewhere = _collection_form("f5", "lamps", ("price",))
    own_elsewhere["own_action"] = "https://shop.example/search"  # its script sends it elsewhere
    top = _collection_form("f4", "x", ("size",))  # other fields, so only the sister rule could join it
    top["page_url"] = top["action"] = top["own_action"] = "https://shop.example/sofas"  # a first segment: no named parent
    sm = _shop_map(_collection_form("f1", "sofas", ("price",)), other, elsewhere, top, own_elsewhere)
    assert [u.form_ids for u in build_units(sm)] == [["f1"], ["f2"], ["f3"], ["f4"], ["f5"]]


def _own_page_form(fid, path, **changes):
    url = f"https://shop.example{path}"
    form = {**_form(fid, f"p-{fid}", ("phone",), action=url), "css_selector": "form.callback", "heading": "Call me back"}
    return {**form, "page_url": url, **changes}


def test_one_form_that_posts_to_its_own_page_is_one_unit_on_any_page():
    # A callback form in the site's frame: the scanner writes each page's own URL as its action (#17)
    sm = _shop_map(_own_page_form("f1", "/"), _own_page_form("f2", "/sales/"), _own_page_form("f3", "/models/road/x?color=2"))
    [unit] = build_units(sm)
    assert unit.kind == "form" and unit.form_ids == ["f1", "f2", "f3"]
    assert unit.page_ids == ["p-f1", "p-f2", "p-f3"]


@pytest.mark.parametrize("changes", [
    {"action": "https://shop.example/api/callback"},     # another route
    {"own_action": "https://shop.example/api/callback"},  # its script's route is not the form's
    {"action": "https://shop.example/sales/?step=2"},    # its own page, but another handler
    {"page_url": "https://shop.example/sales/?step=2"},  # its action drops the page's query
    {"css_selector": "form.newsletter"},
    {"fields": [{"name": "phone", "type": "text"}, {"name": "email", "type": "text"}]},
    {"risk": "safe"},
    {"method": "get"},
    {"heading": "Reset your password"},
])
def test_an_own_page_form_that_differs_is_its_own_unit(changes):
    sm = _shop_map(_own_page_form("f1", "/"), _own_page_form("f2", "/sales/", **changes))
    assert [u.form_ids for u in build_units(sm)] == [["f1"], ["f2"]]


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
def test_the_order_of_the_scan_does_not_split_the_copies(order):
    # f3 is a copy of f1 (the same form on any page) and of f2 (other fields on a sister page)
    other = [{"name": "brand", "type": "text"}]
    forms = [_own_page_form("f1", "/"), _own_page_form("f2", "/collections/sofas", fields=other),
             _own_page_form("f3", "/collections/beds")]
    [unit] = build_units(_shop_map(*(forms[i] for i in order)))
    assert sorted(unit.form_ids) == ["f1", "f2", "f3"] and sorted(unit.page_ids) == ["p-f1", "p-f2", "p-f3"]


def test_a_copy_that_is_second_on_its_page_still_joins():
    # form_key puts f1 and f2 (one page, two selectors) together; f3 is a copy of f2 only
    first = _own_page_form("f1", "/", css_selector="form.main")
    sm = _shop_map(first, _own_page_form("f2", "/"), _own_page_form("f3", "/sales/"))
    assert [u.form_ids for u in build_units(sm)] == [["f1", "f2", "f3"]]


def test_two_forms_with_different_routes_stay_two_units():
    sm = _shop_map(_own_page_form("f1", "/", action="https://shop.example/api/callback"),
                   _own_page_form("f2", "/", action="https://shop.example/api/quote"))
    assert [u.form_ids for u in build_units(sm)] == [["f1"], ["f2"]]


def test_a_form_and_the_request_it_sent_are_one_unit():
    sm = _site_map()
    sm["forms"] = [_form("f1", "p1", ("name", "phone"), action="http://x/api/waitlist"),
                   _form("f2", "p2", ("name", "phone"), action="http://x/api/waitlist")]
    sm["requests"] = [_request("r1", "POST", "/api/waitlist", triggered_by="form:f2")]
    [unit] = build_units(sm)
    assert unit.kind == "request" and unit.label == "POST /api/waitlist"
    assert unit.request_ids == ["r1"] and unit.form_ids == ["f1", "f2"]


def _pages_with_urls(sm, *paths):
    sm["pages"] = [{"id": f"p{i}", "url": f"http://x{p}"} for i, p in enumerate(paths, start=1)]
    return sm


def test_a_helper_request_a_form_sets_off_does_not_take_the_form():
    """Silver /contact-sales: picking a region calls GET /api/sales/offices (r3, triggered by the
    form f8), but f8 itself posts to /contact-sales. r3 is not f8's submit, so f8 is its own unit."""
    sm = _pages_with_urls(_site_map(), "/contact-sales")
    sm["forms"] = [_form("f8", "p1", ("name", "region", "office"), action="http://x/contact-sales")]
    sm["requests"] = [_request("r3", "GET", "/api/sales/offices", triggered_by="form:f8")]
    units = build_units(sm)
    assert [(u.kind, u.label, u.request_ids, u.form_ids, u.page_ids) for u in units] == [
        ("request", "GET /api/sales/offices", ["r3"], [], ["p1"]),
        ("form", "form f8 (name, region, office)", [], ["f8"], ["p1"]),
    ]


def test_only_the_request_with_the_forms_method_and_path_takes_it():
    """Golden reviews: the form posts to /api/reviews; the GET /api/reviews it also sets off (the
    list reloaded) is not its submit."""
    sm = _pages_with_urls(_site_map(), "/menu/1-margherita")
    sm["forms"] = [_form("f48", "p1", ("rating", "text"), action="http://x/api/reviews")]
    sm["requests"] = [_request("r38", "GET", "/api/reviews", triggered_by="form:f48"),
                      _request("r39", "POST", "/api/reviews", triggered_by="form:f48")]
    units = build_units(sm)
    assert [(u.label, u.form_ids, u.page_ids) for u in units] == [
        ("GET /api/reviews", [], ["p1"]),
        ("POST /api/reviews", ["f48"], ["p1"]),
    ]


def test_the_form_method_is_matched_in_any_case_and_the_path_as_a_template():
    sm = _pages_with_urls(_site_map(), "/orders/12")
    form = _form("f1", "p1", ("note",), action="http://x/api/orders/12/notes?x=1")
    form["method"] = "Post"
    sm["forms"] = [form]
    sm["requests"] = [_request("r1", "POST", "/api/orders/{id}/notes", triggered_by="form:f1")]
    [unit] = build_units(sm)
    assert unit.kind == "request" and unit.form_ids == ["f1"]


def test_a_js_form_takes_any_request_it_sends():
    """No method attribute or no action (a JS form): its script may send anything, so the request
    it set off is taken as its submit, as before (golden gift cards: POST /graphql)."""
    sm = _pages_with_urls(_site_map(), "/gift-cards", "/locations")
    methodless = _form("f11", "p1", ("amount",), action="http://x/gift-cards")
    methodless["method"] = None
    loose = _form("f20", "p2", ("city",), action=None)
    loose.update(method=None, native=False)
    sm["forms"] = [methodless, loose]
    sm["requests"] = [_request("r29", "POST", "/graphql", triggered_by="form:f11"),
                      _request("r34", "GET", "/api/locations", triggered_by="form:f20")]
    assert [(u.kind, u.form_ids) for u in build_units(sm)] == [("request", ["f11"]), ("request", ["f20"])]


def test_a_form_that_posts_to_its_own_page_takes_a_request_of_its_method():
    """An empty or missing action is the page itself, so its script may send the form elsewhere
    (onsubmit -> fetch POST /api/contact): a request with the form's method is its submit, one with
    another method (a GET that fills a list) is not."""
    sm = _pages_with_urls(_site_map(), "/contact")
    sm["forms"] = [_form("f1", "p1", ("name",), action="http://x/contact")]
    sm["requests"] = [_request("r1", "GET", "/api/offices", triggered_by="form:f1"),
                      _request("r2", "POST", "/api/contact", triggered_by="form:f1")]
    assert [(u.label, u.form_ids) for u in build_units(sm)] == [("GET /api/offices", []),
                                                               ("POST /api/contact", ["f1"])]


def test_a_cross_origin_action_never_takes_a_local_request():
    sm = _pages_with_urls(_site_map(), "/reserve")
    sm["forms"] = [_form("f1", "p1", ("name",), action="https://other.example/api/waitlist")]
    sm["requests"] = [_request("r1", "POST", "/api/waitlist", triggered_by="form:f1")
                      | {"url": "http://x/api/waitlist"}]
    assert [(u.kind, u.form_ids) for u in build_units(sm)] == [("request", []), ("form", ["f1"])]


def test_a_form_posting_to_a_sibling_page_is_not_posting_to_its_own_page():
    """/jobs/12 and /jobs/13 have one route template, but the form does not post to its own page."""
    sm = _pages_with_urls(_site_map(), "/jobs/12")
    sm["forms"] = [_form("f1", "p1", ("cv",), action="http://x/jobs/13")]
    sm["requests"] = [_request("r1", "POST", "/api/apply", triggered_by="form:f1"),
                      _request("r2", "POST", "/jobs/{id}", triggered_by="form:f1")]
    assert [(u.label, u.form_ids) for u in build_units(sm)] == [("POST /api/apply", []),
                                                               ("POST /jobs/{id}", ["f1"])]


def test_a_relative_action_is_read_against_its_page():
    sm = _pages_with_urls(_site_map(), "/reserve/table")
    sm["forms"] = [_form("f1", "p1", ("name",), action="../api/waitlist")]
    sm["requests"] = [_request("r1", "POST", "/api/waitlist", triggered_by="form:f1")]
    [unit] = build_units(sm)
    assert unit.kind == "request" and unit.form_ids == ["f1"]


def test_a_query_only_action_is_the_forms_own_page():
    sm = _pages_with_urls(_site_map(), "/contact")
    sm["forms"] = [_form("f1", "p1", ("name",), action="?step=2")]
    sm["requests"] = [_request("r1", "GET", "/api/offices", triggered_by="form:f1"),
                      _request("r2", "POST", "/api/contact", triggered_by="form:f1")]
    assert [(u.label, u.form_ids) for u in build_units(sm)] == [("GET /api/offices", []),
                                                               ("POST /api/contact", ["f1"])]


def test_a_button_and_the_request_it_sent_are_one_unit():
    sm = _site_map()
    sm["actions"] = [_action("a1", "p1", "Add"), _action("a2", "p1", "Add")]
    sm["requests"] = [_request("r1", "POST", "/api/cart/items", triggered_by="action:a1"),
                      _request("r2", "POST", "/api/cart/items", triggered_by="action:a2")]
    for a, r in zip(sm["actions"], ("r1", "r2")):
        a["result"]["request_ids"] = [r]
    [unit] = build_units(sm)
    assert unit.kind == "request" and unit.action_ids == ["a1", "a2"]


def test_numbered_copies_of_one_button_are_one_unit():
    """/lab/big-table: Details 1 ... Details 300 is one button, not 300."""
    sm = _site_map()
    sm["actions"] = [_action(f"a{i}", "p1", f"Details {i}", css=f"#d{i}") for i in range(1, 301)]
    [unit] = build_units(sm)
    assert unit.kind == "action" and len(unit.action_ids) == 300


def test_per_item_buttons_with_different_selectors_are_one_unit():
    sm = _site_map()
    sm["actions"] = [_action(f"a{i}", "p1", "Remove", css=f'[data-id="{i}"] button') for i in range(20)]
    assert len(build_units(sm)) == 1


def test_buttons_with_a_different_effect_or_risk_stay_apart():
    sm = _site_map()
    moved = _action("a2", "p1", "Details", result={"navigated_to": "http://x/item/1", "request_ids": [],
                                                   "dom_changed": True})
    sm["actions"] = [_action("a1", "p1", "Details"), moved, _action("a3", "p1", "Details", risk="irreversible")]
    assert len(build_units(sm)) == 3


def test_links_buttons_without_effect_and_unusable_controls_are_not_units():
    sm = _site_map()
    sm["actions"] = [
        _action("a1", "p1", "Menu", role="link", risk="safe",
                result={"navigated_to": "http://x/menu", "request_ids": [], "dom_changed": False}),
        _action("a2", "p1", "Nothing", result={"navigated_to": None, "request_ids": [], "dom_changed": False}),
        _action("a3", "p1", "No selector", css=None),
    ]
    assert build_units(sm) == []


def test_an_unclicked_button_is_a_unit():
    """An irreversible control the scanner did not press (Pay) still needs a tool or a skip."""
    sm = _site_map()
    pay = _action("a1", "p1", "Pay", risk="irreversible",
                  result={"navigated_to": None, "request_ids": [], "dom_changed": False})
    pay["clicked"] = False
    [unit] = build_units(sm | {"actions": [pay]})
    assert unit.kind == "action"
    date_box = {**pay, "id": "a2", "text": "Check-in", "risk": "safe"}
    assert build_units(sm | {"actions": [date_box]}) == []  # a safe control not pressed is no unit


def test_a_js_only_path_is_a_unit_and_a_recorded_one_is_not():
    sm = _site_map()
    sm["requests"] = [_request("r1", "GET", "/api/reviews"), _request("r2", "GET", "/api/v2/menu/{id}"),
                      _request("r3", "GET", "/api/v1/menu")]
    sm["bundle_endpoints"] = [{"path": p, "source_url": "http://x/site.js"} for p in
                              ("/api/reviews/", "/api/v2/menu/", "/api/v1/menu?featured=1", "/api/orders",
                               "/api/orders")]
    units = build_units(sm)
    js = [u for u in units if u.kind == "js_only"]
    assert [(u.label, u.bundle_paths) for u in js] == [("/api/orders", ["/api/orders"])]
    reviews = next(u for u in units if u.label == "GET /api/reviews")
    assert reviews.bundle_paths == ["/api/reviews/"]
    menu = next(u for u in units if u.label == "GET /api/v2/menu/{id}")
    assert menu.bundle_paths == ["/api/v2/menu/"]


def test_bundle_route_matching():
    assert bundle_route_matches("/api/reviews/", "/api/reviews")
    assert bundle_route_matches("/api/v2/menu/", "/api/v2/menu/{id}")
    assert bundle_route_matches("/api/slots?location=", "/api/slots")
    assert bundle_route_matches("/api/room/12", "/api/room/{id}")
    assert bundle_route_matches("/api/reviews/", "/api/reviews/")  # a route recorded with its `/`
    assert bundle_route_matches("/", "/")
    assert not bundle_route_matches("/api/v2/menu/", "/api/v2/menu/{id}/items")
    assert not bundle_route_matches("/api/orders", "/api/orders/{id}")
    assert not bundle_route_matches("/api/reviews/summary", "/api/reviews")


def test_keys_ignore_numbers_and_selectors():
    a = _action("a1", "p1", "Details 1", css="#d1")
    b = _action("a2", "p2", "  details 22 ", css="#d22")
    assert action_key(a) == action_key(b)
    f = _form("f1", "p1")
    assert form_key(f) == form_key(_form("f9", "p3"))
    assert form_key(f) != form_key(_form("f2", "p1", ("email", "zip")))


def test_units_on_the_booking_example():
    sm = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    before = copy.deepcopy(sm)
    units = build_units(sm)
    assert sm == before  # the site-map is never changed
    covered = [i for u in units for i in u.request_ids]
    assert sorted(covered) == sorted(r["id"] for r in sm["requests"])  # every request is in a unit
    assert all(u.to_dict()["id"] == u.id for u in units)


# -- submit_request_ids: the scanner recorded which requests the submit itself sent -------------

def test_a_recorded_submit_list_decides_which_request_takes_the_form():
    """f1 posts to its own page, so the guess would give it both POSTs. The scanner saw only r2
    after the submit click (r1 was an autosave while typing): only r2 takes the form."""
    sm = _pages_with_urls(_site_map(), "/contact")
    form = _form("f1", "p1", ("name",), action="http://x/contact")
    form["submit_request_ids"] = ["r2"]
    sm["forms"] = [form]
    sm["requests"] = [_request("r1", "POST", "/api/draft", triggered_by="form:f1"),
                      _request("r2", "POST", "/api/contact", triggered_by="form:f1")]
    assert [(u.label, u.form_ids) for u in build_units(sm)] == [("POST /api/draft", []),
                                                               ("POST /api/contact", ["f1"])]


def test_a_recorded_submit_list_beats_the_guess_for_a_js_form():
    """A JS form (no method, no action): the guess gives it every request it set off. With the
    scanner's list, the autocomplete GET it fired while typing stays apart."""
    sm = _pages_with_urls(_site_map(), "/locations")
    form = _form("f20", "p1", ("city",), action=None)
    form.update(method=None, native=False, submit_request_ids=["r35"])
    sm["forms"] = [form]
    sm["requests"] = [_request("r34", "GET", "/api/cities", triggered_by="form:f20"),
                      _request("r35", "GET", "/api/locations", triggered_by="form:f20")]
    assert [(u.label, u.form_ids) for u in build_units(sm)] == [("GET /api/cities", []),
                                                               ("GET /api/locations", ["f20"])]


def test_a_request_on_the_list_takes_the_form_even_if_the_guess_says_no():
    """The form's action says /contact-sales/send, but its script really sent POST /api/leads
    after the click: the scanner saw it, so it is the submit."""
    sm = _pages_with_urls(_site_map(), "/contact-sales")
    form = _form("f8", "p1", ("name",), action="http://x/contact-sales/send")
    form["submit_request_ids"] = ["r4"]
    sm["forms"] = [form]
    sm["requests"] = [_request("r4", "POST", "/api/leads", triggered_by="form:f8")]
    assert [(u.kind, u.form_ids) for u in build_units(sm)] == [("request", ["f8"])]


def test_an_empty_submit_list_takes_no_request():
    """Silver f8: a native post (a page load, no request recorded). The region GET is not its
    submit, though the guess gives an own-page GET form every GET it sets off."""
    sm = _pages_with_urls(_site_map(), "/contact-sales")
    form = _form("f8", "p1", ("name", "region"), action="http://x/contact-sales")
    form["method"] = "get"
    form["submit_request_ids"] = []
    sm["forms"] = [form]
    sm["requests"] = [_request("r3", "GET", "/api/sales/offices", triggered_by="form:f8")]
    assert [(u.kind, u.label, u.form_ids) for u in build_units(sm)] == [
        ("request", "GET /api/sales/offices", []),
        ("form", "form f8 (name, region)", ["f8"]),
    ]


def test_a_listed_request_of_another_method_does_not_take_a_form_that_declares_one():
    """Golden f48 posts to /api/reviews; after the POST the page reloads the list with GET
    /api/reviews before it settles, so both are on the list. The form declares POST: only the
    POST takes it."""
    sm = _pages_with_urls(_site_map(), "/menu/1-margherita")
    form = _form("f48", "p1", ("rating", "text"), action="http://x/api/reviews")
    form["submit_request_ids"] = ["r40", "r41"]
    sm["forms"] = [form]
    sm["requests"] = [_request("r39", "GET", "/api/reviews", triggered_by="form:f48"),
                      _request("r40", "POST", "/api/reviews", triggered_by="form:f48"),
                      _request("r41", "GET", "/api/reviews", triggered_by="form:f48")]
    assert [(u.label, u.request_ids, u.form_ids) for u in build_units(sm)] == [
        ("GET /api/reviews", ["r39", "r41"], []),
        ("POST /api/reviews", ["r40"], ["f48"]),
    ]


def test_a_form_without_a_method_takes_every_listed_request():
    sm = _pages_with_urls(_site_map(), "/menu/1-margherita")
    form = _form("f48", "p1", ("rating", "text"), action="http://x/api/reviews")
    form.update(method=None, submit_request_ids=["r40", "r41"])
    sm["forms"] = [form]
    sm["requests"] = [_request("r40", "POST", "/api/reviews", triggered_by="form:f48"),
                      _request("r41", "GET", "/api/reviews", triggered_by="form:f48")]
    assert [(u.label, u.form_ids) for u in build_units(sm)] == [("POST /api/reviews", ["f48"]),
                                                               ("GET /api/reviews", ["f48"])]


def test_a_list_naming_an_unknown_request_is_read_as_absent():
    """r99 is not in the map: the list is not trusted (not filtered either), so the guess decides
    as for a map without the field (an own-page GET form takes its GET)."""
    sm = _pages_with_urls(_site_map(), "/contact-sales")
    form = _form("f8", "p1", ("name", "region"), action="http://x/contact-sales")
    form.update(method="get", submit_request_ids=["r99"])
    sm["forms"] = [form]
    sm["requests"] = [_request("r3", "GET", "/api/sales/offices", triggered_by="form:f8")]
    assert [(u.kind, u.form_ids) for u in build_units(sm)] == [("request", ["f8"])]
    form["submit_request_ids"] = ["r3", "r99"]  # one known id does not make the list trusted
    form["method"] = "post"  # the guess: an own-page POST form does not take a GET
    assert [(u.kind, u.form_ids) for u in build_units(sm)] == [("request", []), ("form", ["f8"])]


def test_without_the_list_the_guess_is_unchanged():
    """The same own-page GET form with no list (an old map): its GET is taken, as before."""
    sm = _pages_with_urls(_site_map(), "/contact-sales")
    form = _form("f8", "p1", ("name", "region"), action="http://x/contact-sales")
    form["method"] = "get"
    sm["forms"] = [form]
    sm["requests"] = [_request("r3", "GET", "/api/sales/offices", triggered_by="form:f8")]
    assert [(u.kind, u.form_ids) for u in build_units(sm)] == [("request", ["f8"])]


# ---- endpoint families (#372) ----

API = "https://api2.city.example"


def _api(rid, path, keys=("content", "metaInfo"), host=API, method="GET"):
    """A request on the sister host whose answer is an object with `keys` at the top."""
    from webmcp_forge_schema.templating import path_template
    response = {"type": "object", "properties": {k: {"type": "string"} for k in keys}} if keys else None
    return {**_request(rid, method, path_template(path)), "url": host + path,
            "inferred_schema": {"request": None, "response": response}}


def test_three_paths_that_differ_in_one_word_are_one_family_unit():
    # Lakeside run 5: one tool per org unit (museum, gallery, ...) instead of one with an input
    sm = _site_map()
    sm["requests"] = [_api("r1", "/api/orgUnit/museum/he"), _api("r2", "/api/orgUnit/gallery/he"),
                      _api("r3", "/api/orgUnit/abc12345xyz/he"), _api("r4", "/api/orgUnit/museum/he"),
                      _api("r5", "/api/common/he")]
    units = build_units(sm)
    assert [(u.label, u.request_ids, u.path_values) for u in units] == [
        ("GET /api/orgUnit/{id}/he", ["r1", "r2", "r3", "r4"], ["museum", "gallery", "abc12345xyz"]),
        ("GET /api/common/he", ["r5"], []),
    ]


def test_a_family_keeps_a_common_file_ending_and_reads_values_decoded():
    sm = _site_map()
    sm["requests"] = [_api("r1", "/media/docs/a.json"), _api("r2", "/media/docs/b.json"),
                      _api("r3", "/media/docs/%D7%90.json")]
    [unit] = build_units(sm)
    # the values are what the {id} part takes, the ending stays in the route (Codex review)
    assert (unit.label, unit.path_values) == ("GET /media/docs/{id}.json", ["a", "b", "א"])


def test_paths_that_are_not_one_family_stay_apart():
    two = [_api("r1", "/api/orgUnit/museum/he"), _api("r2", "/api/orgUnit/gallery/he")]
    cases = {
        "two only": two,
        "other answer keys": two + [_api("r3", "/api/orgUnit/sports/he", keys=("items",))],
        "answer not known": two + [_api("r3", "/api/orgUnit/sports/he", keys=())],
        "other host": two + [_api("r3", "/api/orgUnit/sports/he", host="https://other.example")],
        "other method": two + [_api("r3", "/api/orgUnit/sports/he", method="POST")],
        # /api/{x} is every controller of the API (Session, Minutes): not one endpoint
        "one name before": [_api(f"r{i}", f"/api/{x}") for i, x in enumerate(("Session", "Minutes", "Start"))],
        "only a language code": [_api(f"r{i}", f"/api/he/{x}") for i, x in enumerate(("a", "b", "c"))],
        "no url": [{k: v for k, v in r.items() if k != "url"} for r in
                   two + [_api("r3", "/api/orgUnit/sports/he")]],
    }
    for why, requests in cases.items():
        sm = _site_map()
        sm["requests"] = requests
        assert all(not u.path_values for u in build_units(sm)), why
        assert len(build_units(sm)) == len({(r["method"], r["path_template"]) for r in requests}), why


def test_two_paths_named_by_the_pages_that_loaded_them_are_one_family():
    # #460, Lakeside run 9: only two profiles were seen; /profiles/dana loaded /api/People/he/dana
    sm = _pages_with_urls(_site_map(), "/profiles/Anna-Green", "/profiles/noam", "/about")
    sm["requests"] = [_api("r1", "/api/People/he/anna-green"), {**_api("r2", "/api/People/he/noam"),
                                                                     "triggered_by": "page_load:p2"}]
    [unit] = build_units(sm)
    assert (unit.label, unit.request_ids, unit.path_values) == (
        "GET /api/People/he/{id}", ["r1", "r2"], ["anna-green", "noam"])


def test_two_paths_without_that_page_proof_stay_apart():
    sm = _pages_with_urls(_site_map(), "/profiles/anna-green", "/profiles/noam", "/about")
    for second in ("page_load:p3", "action:a1"):  # its page does not name it, or no page loaded it
        sm["requests"] = [_api("r1", "/api/People/he/anna-green"),
                          {**_api("r2", "/api/People/he/noam"), "triggered_by": second}]
        assert [u.path_values for u in build_units(sm)] == [[], []], second


def test_an_encoded_slash_is_not_a_page_segment():
    # Codex review of #460: /api/People/he/dana%2Fprivate holds dana/private, which /profiles/dana does not name
    sm = _pages_with_urls(_site_map(), "/profiles/dana", "/profiles/noam")
    sm["requests"] = [_api("r1", "/api/People/he/dana%2Fprivate"),
                      {**_api("r2", "/api/People/he/noam%2Fpublic"), "triggered_by": "page_load:p2"}]
    assert [u.path_values for u in build_units(sm)] == [[], []]
    # the page side too: /profiles/dana%2Fprivate does not name dana
    sm = _pages_with_urls(_site_map(), "/profiles/dana%2Fprivate", "/profiles/noam%2Fpublic")
    sm["requests"] = [_api("r1", "/api/People/he/dana"), {**_api("r2", "/api/People/he/noam"), "triggered_by": "page_load:p2"}]
    assert [u.path_values for u in build_units(sm)] == [[], []]


def test_a_route_whose_answer_was_not_recorded_joins_the_family():
    # #542, Lakeside run 11 (100 pages): 27 event routes answered with one set of keys, and the answer of one more was
    # not recorded (status 200, no sample). One unknown answer is no other answer: the family keeps every route.
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/Show/shows/{x}") for i, x in enumerate(("book-club", "seniors", "makers"))]
    sm["requests"].append(_api("r9", "/api/Show/shows/craft-center", keys=()))
    [unit] = build_units(sm)
    assert (unit.label, unit.path_values) == (
        "GET /api/Show/shows/{id}", ["book-club", "seniors", "makers", "craft-center"])


def test_a_shortened_repeat_of_a_route_keeps_its_answer_keys():
    # #542: a second GET of /api/EventBoard//event-boards/makers with no answer (here a copy the scanner shortened,
    # #369, `sample_of`; in Lakeside run 11 a body that was not read) made the whole board family fall apart
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/EventBoard//event-boards/{x}") for i, x in enumerate(("makers", "seniors", "kids"))]
    sm["requests"].append({**_api("r9", "/api/EventBoard//event-boards/makers", keys=()), "sample_of": "r0"})
    [unit] = build_units(sm)
    assert (unit.label, unit.request_ids, unit.path_values) == (
        "GET /api/EventBoard//event-boards/{id}", ["r0", "r1", "r2", "r9"], ["makers", "seniors", "kids"])


def test_an_unknown_answer_is_no_proof_of_a_family():
    # two known routes and one unknown are still too few, and an error with no answer is not an unknown 200
    two = [_api("r1", "/api/room/single"), _api("r2", "/api/room/double")]
    three = two + [_api("r3", "/api/room/suite")]
    for why, more in {"too few known": [_api("r3", "/api/room/suite", keys=())],
                      "an error": [_api("r3", "/api/room/suite"), {**_api("r4", "/api/room/gone", keys=()), "status": 404}],
                      # Codex review: an unrecorded logout or cancel never becomes a value of the room family
                      "a logout": three[2:] + [{**_api("r4", "/api/room/logout", keys=()), "status": 200}],
                      "a cancel": three[2:] + [_api("r4", "/api/room/cancel", keys=())],
                      # a recorded HTML answer is an answer, not a missing one
                      "an html answer": three[2:] + [{**_api("r4", "/api/room/login", keys=()),
                                                      "response_sample": "<html>Sign in</html>"}]}.items():
        sm = _site_map()
        sm["requests"] = two + more
        assert all(not u.path_values for u in build_units(sm)), why
    # an unknown member proves no second varying segment: alpha/en is no reason for /api/unit/{id}/{id2}
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/unit/{x}/he") for i, x in enumerate(("alpha", "beta", "gamma"))]
    sm["requests"].append(_api("r9", "/api/unit/alpha/en", keys=()))
    assert [u.label for u in build_units(sm) if u.path_values] == ["GET /api/unit/{id}/he"]


def test_a_sibling_with_another_answer_keeps_the_family_apart():
    # Codex review: GET /api/room/voucher answers otherwise; a family route would reach it too
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/room/{x}") for i, x in enumerate(("single", "double", "suite"))]
    sm["requests"].append(_api("r9", "/api/room/voucher", keys=("payUrl",)))
    assert all(not u.path_values for u in build_units(sm))


def test_a_route_in_a_bigger_family_keeps_a_smaller_one_apart():
    # /api/unit/a/he is in the family of segment 3 (3 routes); the family of segment 4 (a/he, a/en,
    # a/fr) would reach it too, so it is not made
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", p) for i, p in enumerate(
        ("/api/unit/a/he", "/api/unit/b/he", "/api/unit/c/he", "/api/unit/d/he", "/api/unit/a/en", "/api/unit/a/fr"))]
    # since #477 the two-part family (segments 3 and 4, all six routes) is bigger still and wins
    assert [(u.label, u.path_values) for u in build_units(sm)] == [
        ("GET /api/unit/{id}/{id2}", ["a / he", "b / he", "c / he", "d / he", "a / en", "a / fr"])]
    sm["requests"].append(_api("r9", "/api/unit/e/de", keys=("items",)))  # the two-part route reaches it
    assert [(u.label, u.path_values) for u in build_units(sm)][0] == ("GET /api/unit/{id}/he", ["a", "b", "c", "d"])


def test_a_script_path_of_one_member_is_the_family_unit():
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/room/{x}") for i, x in enumerate(("single", "double", "suite"))]
    sm["bundle_endpoints"] = [{"path": "/api/room/single"}]
    [unit] = build_units(sm)
    assert unit.bundle_paths == ["/api/room/single"]


def test_a_sibling_whose_other_ids_are_numbered_otherwise_still_counts():
    # Codex review round 2: /api/room/999/4 is /api/room/{id}/{id2}, the members end in {id}
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/room/{x}/{i}") for i, x in enumerate(("single", "double", "suite"))]
    sm["requests"].append(_api("r9", "/api/room/999/4", keys=("payUrl",)))
    assert all(not u.path_values for u in build_units(sm))


# ---- endpoint families that differ in two segments (#477) ----

def test_three_paths_that_differ_in_two_words_are_one_family_unit():
    # Lakeside run 5: 13 tools for GET /api/TextPage/<dept>/text-pages/<slug>
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/TextPage/{d}/text-pages/{s}") for i, (d, s) in enumerate(
        (("money", "tax"), ("parks", "garden"), ("money", "%D7%90")))]
    sm["requests"].append(_api("r9", "/api/TextPage/parks/articles/fountain"))  # another fixed segment
    assert [(u.label, u.request_ids, u.path_values) for u in build_units(sm)] == [
        ("GET /api/TextPage/{id}/text-pages/{id2}", ["r0", "r1", "r2"],
         ["money / tax", "parks / garden", "money / א"]),
        ("GET /api/TextPage/parks/articles/fountain", ["r9"], []),
    ]


def test_a_two_part_family_takes_in_a_one_part_family_it_reaches():
    # /api/orgUnit/<x>/he/section/parks is a one-part family, but the two-part route reaches it
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/orgUnit/{x}/he/section/{y}") for i, (x, y) in enumerate(
        (("park-a", "parks"), ("park-b", "parks"), ("park-c", "parks"), ("health", "social"), ("support", "corp")))]
    [unit] = build_units(sm)
    assert unit.label == "GET /api/orgUnit/{id}/he/section/{id2}"
    assert unit.path_values[0] == "park-a / parks"


def test_paths_that_are_not_one_two_part_family_stay_apart():
    three = [("a", "x"), ("b", "y"), ("c", "z")]
    cases = {
        # /api/<controller>/<x>/<y>: one name before the first part would join every controller
        "one name before": [_api(f"r{i}", f"/api/{a}/he/{b}") for i, (a, b) in enumerate(three)],
        "a sibling with another answer": [_api(f"r{i}", f"/api/page/{a}/p/{b}") for i, (a, b) in enumerate(three)]
        + [_api("r9", "/api/page/pay/p/now", keys=("payUrl",))],
        "two only": [_api(f"r{i}", f"/api/page/{a}/p/{b}") for i, (a, b) in enumerate(three[:2])],
    }
    for why, requests in cases.items():
        sm = _site_map()
        sm["requests"] = requests
        assert all(not u.path_values for u in build_units(sm)), why


def test_a_sibling_the_family_route_reaches_through_a_placeholder_keeps_it_apart():
    # Codex review of #477: the members have a hash at segment 4 ({id}), the voucher a word there;
    # /api/room/{id}/{id2}/{id3} would reach /api/room/voucher/fixed/now too
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", f"/api/room/{a}/{h}12345xyz/{b}") for i, (a, h, b) in enumerate(
        (("single", "abc", "sea"), ("double", "def", "park"), ("suite", "ghi", "sea")))]
    sm["requests"].append(_api("r9", "/api/room/voucher/fixed/now", keys=("payUrl",)))
    assert all(not u.path_values for u in build_units(sm))
    # one segment too: /api/room/{id}/{id2} would reach /api/room/voucher/fixed
    sm["requests"] = [_api(f"r{i}", f"/api/room/{a}/{h}12345xyz") for i, (a, h) in enumerate(
        (("single", "abc"), ("double", "def"), ("suite", "ghi")))]
    sm["requests"].append(_api("r9", "/api/room/voucher/fixed", keys=("payUrl",)))
    assert all(not u.path_values for u in build_units(sm))


def test_on_a_tie_one_segment_wins_over_two():
    # Codex review of #477: both families have 3 routes and share /api/room/a/x/common
    sm = _site_map()
    sm["requests"] = [_api(f"r{i}", p) for i, p in enumerate(
        ("/api/room/a/x/common", "/api/room/b/y/common", "/api/room/c/z/common", "/api/room/a/x/d", "/api/room/a/x/e"))]
    assert [u.label for u in build_units(sm) if u.path_values] == ["GET /api/room/a/x/{id}"]


def test_graphql_operations_on_one_path_are_units_of_their_own():
    """#523: a search and an add-to-cart on POST /graphql are two units, so one tool can not cover both;
    and two calls of the same operation stay one unit."""
    sm = _site_map()
    sm["actions"] = []
    sm["requests"] = [_request("r1", "POST", "/graphql") | {"graphql": [{"operation_name": "Search", "operation_type": "query"}]},
                      _request("r2", "POST", "/graphql") | {"graphql": [{"operation_name": "cartLinesAdd", "operation_type": "mutation"}]},
                      _request("r3", "POST", "/graphql") | {"graphql": [{"operation_name": "Search", "operation_type": "query"}]},
                      _request("r4", "POST", "/graphql") | {"graphql": [{"operation_name": None, "operation_type": None}]}]
    assert [(u.label, u.request_ids) for u in build_units(sm)] == [
        ("POST /graphql (query Search)", ["r1", "r3"]),
        ("POST /graphql (mutation cartLinesAdd)", ["r2"]),
        ("POST /graphql (? ?)", ["r4"])]


def test_a_request_that_fills_a_list_is_not_the_send_of_its_form():
    """A contact page asks for the branches when a person picks a subject: `val=27`, no name and no phone."""
    sm = _site_map()
    form = _form("f1", "p1", ("name", "phone")) | {"method": None, "action": None}
    form["fields"].append({"name": "subject", "type": "select", "options": ["", "27", "48"]})
    sm["forms"] = [form]
    sent = _request("r1", "POST", "/branches.php", "form:f1") | {
        "content_type": "application/x-www-form-urlencoded; charset=UTF-8", "request_body_sample": "val=27"}
    sm["requests"] = [sent]
    assert [(u.kind, u.form_ids) for u in build_units(sm)] == [("request", []), ("form", ["f1"])]
    sent["request_body_sample"] = "name=Dana&phone=050&subject=27"  # the Send itself
    assert [(u.kind, u.form_ids) for u in build_units(sm)] == [("request", ["f1"])]


@pytest.mark.parametrize("action, own_send", [("/save", True), (None, False), ("https://example.com/contact", False)])
def test_a_choice_sent_to_the_forms_own_action_is_its_send(action, own_send):
    """POST /save with only `choice=27`: the form's own action says it is the Send (its text box may be empty)."""
    form = _form("f1", "p1", ("note",)) | {"method": "post", "action": action}
    form["fields"].append({"name": "choice", "type": "select", "options": ["", "27"]})
    sent = _request("r1", "POST", "/save", "form:f1") | {
        "content_type": "application/x-www-form-urlencoded", "request_body_sample": "choice=27"}
    assert is_recorded_submit(form, sent, "https://example.com/contact") is own_send
