import json
from urllib.parse import parse_qs, urlsplit

import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_scanner.crawler import CrawlOptions, crawl

pytestmark = pytest.mark.browser


def one(items, **match):
    found = [i for i in items if all(i.get(k) == v for k, v in match.items())]
    assert len(found) == 1, f"expected exactly one match for {match}, got {len(found)}"
    return found[0]


HOME = CrawlOptions()
HOME_WITH_MUTATIONS = CrawlOptions(allow_mutations=True)


def _crawl_home(serve_site, opts):
    """Crawl the fixture home page on a server of its own, so `site.hits` is exactly what this
    crawl sent. The server stops when the crawl is done; `site.url` and `site.hits` stay."""
    with serve_site() as site:
        return site, crawl(site.url, opts)


# A home-page crawl takes about 10 seconds, so the tests that only read one share it: one crawl
# per option set for the whole module. These tests must not change the shared result. A test
# that needs other options or another start page uses `site` and runs its own crawl.
@pytest.fixture(scope="module")
def home(serve_site):
    return _crawl_home(serve_site, HOME)


@pytest.fixture(scope="module")
def home_with_mutations(serve_site):
    return _crawl_home(serve_site, HOME_WITH_MUTATIONS)


def test_never_triggers_irreversible_or_auth(home_with_mutations):
    site, r = home_with_mutations
    assert ("POST", "/api/order") not in [(m, p) for m, p, _ in site.hits]
    assert not any(m == "POST" and p == "/login" for m, p, _ in site.hits)
    risky = [a for a in r.actions if a["risk"] in ("irreversible", "auth")]
    assert risky and all(a["clicked"] is False for a in risky)
    # the gate had something to refuse: /checkout and /login were really loaded
    routes = {p["route_template"] for p in r.pages}
    assert {"/checkout", "/login"} <= routes
    checkout = one(r.pages, route_template="/checkout")
    gated = [a for a in r.actions if a["page_id"] == checkout["id"]
             and a["text"] in ("Place order", "")]
    assert len(gated) == 2 and all(a["clicked"] is False for a in gated)


def test_checkout_page_direct_never_places_order(site):
    # independent of the link policy: start on the checkout page itself
    r = crawl(site.url + "/checkout", CrawlOptions(allow_mutations=True, max_depth=0))
    assert [p["route_template"] for p in r.pages] == ["/checkout"]
    assert not any(m == "POST" for m, _, _ in site.hits)
    place = one(r.actions, text="Place order")
    pay = one(r.actions, text="")  # the icon-only "Pay" button
    assert place["clicked"] is False and pay["clicked"] is False
    reasons = {(n["target"], n["reason"]) for n in r.not_explored}
    assert (place["id"], "irreversible") in reasons and (pay["id"], "irreversible") in reasons


def test_mutations_on_uses_sentinels(home_with_mutations):
    _, r = home_with_mutations
    msg = one(r.requests, method="POST", path_template="/api/message")
    assert "sample-name" in msg["request_body_sample"] and msg["triggered_by"].startswith("form:f")
    # the textarea's fake value is long enough for a typical "message too short" rule
    body = json.loads(msg["request_body_sample"])
    assert len(body["message"]) >= 30 and body["message"].startswith("sample-message")


def test_slow_submit_response_is_recorded(site):
    # The answer arrives ~2 s after the click, well after networkidle already fired.
    r = crawl(site.url + "/slow-form", CrawlOptions(allow_mutations=True))
    saved = one(r.requests, method="POST", path_template="/api/slow-save")
    assert saved["status"] == 201 and saved["triggered_by"].startswith("form:f")


def test_request_still_pending_is_reported_not_dropped(site):
    r = crawl(site.url + "/slow-form", CrawlOptions(allow_mutations=True, settle_timeout_ms=500))
    assert not any(q["path_template"] == "/api/slow-save" for q in r.requests)
    late = [n for n in r.not_explored if n["reason"] == "error" and "/api/slow-save" in n.get("detail", "")]
    assert len(late) == 1


def test_visually_hidden_controls_are_skipped_not_errors(site):
    r = crawl(site.url + "/hidden-controls", CrawlOptions(allow_mutations=True))
    hidden = {a["id"] for a in r.actions if a["text"] in ("Skip to main content", "Hidden helper")}
    assert len(hidden) == 2
    reasons = {n["target"]: n["reason"] for n in r.not_explored if n["target"] in hidden}
    assert set(reasons) == hidden and set(reasons.values()) == {"not_visible"}
    assert not any(n["reason"] == "error" for n in r.not_explored)
    shown = one(r.actions, text="Show details")
    assert shown["clicked"] is True


def test_shared_controls_do_not_spend_the_budget_on_later_pages(site):
    r = crawl(site.url + "/shared-a", CrawlOptions(max_actions_per_page=20))
    own = one(r.actions, text="Only on B")
    assert own["clicked"] is True
    repeats = [a for a in r.actions if a["text"] == "Shared 0"]
    assert len(repeats) == 2
    assert [a["clicked"] for a in repeats] == [True, False]
    assert repeats[1]["result"] == repeats[0]["result"]  # recorded, with the earlier result


def test_forms_are_explored_before_the_click_budget_runs_out(site):
    r = crawl(site.url + "/forms-a", CrawlOptions(max_actions_per_page=20, max_depth=0))
    footer = [f for f in r.forms if [x["name"] for x in f["fields"]] == ["q"]]
    assert [f["submitted"] for f in footer] == [True]


def test_repeated_form_is_submitted_once(site):
    r = crawl(site.url + "/forms-a", CrawlOptions(max_depth=1))
    footer = [f for f in r.forms if [x["name"] for x in f["fields"]] == ["q"]]
    assert [f["submitted"] for f in footer] == [True, False]
    assert not any(n["target"] == footer[1]["id"] for n in r.not_explored)
    # Every GET /results?q=... is either the one submit or the crawler visiting the result page.
    hits = [p for m, p, _ in site.hits if m == "GET" and p.startswith("/results?q=")]
    visits = [p for p in r.pages if p["route_template"] == "/results"]
    assert len(visits) == 1
    assert len(hits) == 1 + len(visits)


def test_open_dialog_does_not_block_the_next_controls(site):
    r = crawl(site.url + "/dialog", CrawlOptions())
    assert one(r.actions, text="Open dialog")["clicked"] is True
    second = one(r.actions, text="Second action")
    assert second["clicked"] is True and second["result"]["dom_changed"] is True
    assert not any(n["reason"] == "error" for n in r.not_explored)


def test_worker_fetch_and_link_ping_cannot_write_without_allow_mutations(site):
    crawl(site.url + "/workers", CrawlOptions())
    writes = [(m, p) for m, p, _ in site.hits if m == "POST"]
    assert writes == [], writes


def test_same_text_control_outside_a_landmark_is_clicked_on_every_page(site):
    r = crawl(site.url + "/more-a", CrawlOptions())
    more = [a for a in r.actions if a["text"] == "Load more"]
    assert len(more) == 2 and all(a["clicked"] for a in more)
    paths = [{one(r.requests, id=i)["path_template"] for i in a["result"]["request_ids"]} for a in more]
    assert sorted(map(sorted, paths)) == [["/api/me"], ["/api/products"]]


def test_product_and_calendar_routes_dedupe(home):
    _, r = home
    routes = [p["route_template"] for p in r.pages]
    assert routes.count("/product/{id}") == 1
    assert routes.count("/") == 1  # the calendar's /?date=... links are the home route
    assert any(n["reason"] == "duplicate_route" for n in r.not_explored)


def test_category_and_product_slugs_are_different_routes(site):
    r = crawl(site.url + "/catalog", CrawlOptions(max_depth=1))
    routes = [p["route_template"] for p in r.pages]
    assert routes.count("/{id}-{slug}") == 1 and routes.count("/{id}-{slug}.html") == 1, routes


def test_max_pages_cap(site):
    r = crawl(site.url, CrawlOptions(max_pages=2))
    assert len(r.pages) == 2
    assert any(n["reason"] == "limit_max_pages" for n in r.not_explored)


# -- additional coverage -----------------------------------------------------


def test_partner_redirect_is_off_origin_and_never_a_page(home_with_mutations):
    site, r = home_with_mutations
    partner = [n for n in r.not_explored if n["target"] == site.url + "/partner"]
    assert [n["reason"] for n in partner] == ["off_origin"]
    assert "payments.example.invalid" in partner[0].get("detail", "")
    assert all(p["url"].startswith(site.url + "/") for p in r.pages)
    assert not any("payments.example.invalid" in p["url"] for p in r.pages)
    # the redirect was followed only as far as our own origin
    assert ("GET", "/partner") in [(m, p) for m, p, _ in site.hits]
    # the external docs link is reported, never visited
    assert any(n["reason"] == "off_origin" and "example.org" in n["target"] for n in r.not_explored)


def test_go_pay_redirect_is_off_origin(home):
    site, r = home
    go_pay = [n for n in r.not_explored if n["target"] == site.url + "/go-pay"]
    assert [n["reason"] for n in go_pay] == ["off_origin"]
    assert "payments.example.invalid" in go_pay[0]["detail"]
    assert ("GET", "/go-pay") in [(m, p) for m, p, _ in site.hits]


def test_state_changing_links_never_fetched(home_with_mutations):
    site, r = home_with_mutations
    fetched = {p.split("?")[0] for m, p, _ in site.hits}
    assert "/logout" not in fetched and "/account/delete" not in fetched
    reasons = {(n["target"], n["reason"]) for n in r.not_explored}
    assert (site.url + "/logout", "auth") in reasons
    assert (site.url + "/account/delete", "irreversible") in reasons
    # commerce/auth *pages* are still read with a plain GET
    assert {"/checkout", "/login"} <= {p["route_template"] for p in r.pages}


def test_hebrew_state_changing_links_never_fetched(site):
    r = crawl(site.url + "/he", CrawlOptions(max_depth=1))
    fetched = {p for m, p, _ in site.hits}
    assert "/bye" not in fetched and "/account/x" not in fetched
    reasons = {(n["target"], n["reason"]) for n in r.not_explored}
    assert (site.url + "/bye", "auth") in reasons
    assert (site.url + "/account/x", "irreversible") in reasons
    assert {"/about", "/products"} <= fetched  # benign Hebrew links are followed


def test_booking_link_with_checkout_query_is_followed(home):
    site, r = home
    booking = "/reservation/1?checkin=2026-01-01&checkout=2026-01-02"
    assert ("GET", booking) in [(m, p) for m, p, _ in site.hits]
    page = one(r.pages, route_template="/reservation/{id}")
    assert page["url"] == site.url + booking


def test_unload_beacon_blocked_without_allow_mutations(site):
    r = crawl(site.url + "/beacon", CrawlOptions(max_pages=2))
    assert one(r.actions, text="Remember me")["clicked"] is True
    assert len(r.pages) == 2  # navigated away from /beacon, firing pagehide
    assert ("POST", "/api/save") not in [(m, p) for m, p, _ in site.hits]
    assert any(n["reason"] == "mutation_not_allowed" and n.get("detail") == "blocked POST /api/save"
               for n in r.not_explored)


def test_allowed_page_load_mutation_is_logged(site):
    r = crawl(site.url + "/prefs", CrawlOptions(max_pages=2))
    assert one(r.actions, text="Remember layout", page_id=r.pages[0]["id"])["clicked"] is True
    # accepted behaviour: a page-load POST of the freshly loaded document is allowed
    assert any(m == "POST" and p.startswith("/api/prefs-sync") for m, p, _ in site.hits)
    logged = [n for n in r.not_explored if n["reason"] == "page_load_mutation"]
    assert len(logged) == 1
    entry = logged[0]
    assert entry["target"] == "POST /api/prefs-sync"
    assert entry["detail"] == (
        f"allowed page-load POST to /api/prefs-sync from {site.url}/prefs2; may write server state")
    text = str(entry)
    assert "QUERYSECRET" not in text and "BODYSECRET" not in text and "?" not in text


def test_page_load_mutation_not_logged_with_allow_mutations(site):
    r = crawl(site.url + "/prefs", CrawlOptions(max_pages=2, allow_mutations=True))
    assert any(m == "POST" and p.startswith("/api/prefs-sync") for m, p, _ in site.hits)
    assert not any(n["reason"] == "page_load_mutation" for n in r.not_explored)


def test_post_load_js_redirect_target_is_mapped(site):
    r = crawl(site.url + "/spa", CrawlOptions(max_depth=1))
    routes = [p["route_template"] for p in r.pages]
    assert routes[0] == "/spa" and "/comments" in routes


def test_methodless_js_form_needs_allow_mutations(home):
    site, r = home
    assert not any(m == "POST" for m, _, _ in site.hits)
    form = one(r.forms, kind_hint="unknown", method=None, native=True)
    assert form["risk"] == "mutating" and form["submitted"] is False
    assert (form["id"], "mutation_not_allowed") in {(n["target"], n["reason"]) for n in r.not_explored}


def test_methodless_js_form_submitted_with_allow_mutations(home_with_mutations):
    site, r = home_with_mutations
    assert ("POST", "/api/comment") in [(m, p) for m, p, _ in site.hits]
    comment = one(r.requests, method="POST", path_template="/api/comment")
    assert "sample-comment" in comment["request_body_sample"]


def test_safe_looking_click_cannot_post_without_allow_mutations(home):
    site, r = home
    assert ("POST", "/api/cart/remove") not in [(m, p) for m, p, _ in site.hits]
    remove = one(r.actions, text="Remove from cart")
    blocked = [n for n in r.not_explored
               if n["target"] == remove["id"] and n["reason"] == "mutation_not_allowed"]
    assert [n["detail"] for n in blocked] == ["blocked POST /api/cart/remove"]


def test_redirect_chain_ending_off_origin_is_blocked(site):
    r = crawl(site.url + "/hop", CrawlOptions())
    assert r.pages == []
    hop = one(r.not_explored, target=site.url + "/hop")
    assert hop["reason"] == "off_origin" and "payments.example.invalid" in hop["detail"]


def test_same_origin_redirect_is_followed(site):
    r = crawl(site.url + "/to-product", CrawlOptions(max_depth=0))
    assert [p["url"] for p in r.pages] == [site.url + "/product/1"]
    assert r.pages[0]["route_template"] == "/product/{id}"


def test_subresource_redirects_followed_only_on_origin(site):
    r = crawl(site.url + "/redirects", CrawlOptions(max_depth=0))
    paths = [p for m, p, _ in site.hits if m == "GET"]
    # each hop fetched exactly once; the browser never re-follows a redirect
    assert paths.count("/api/redir") == 1 and paths.count("/api/products") == 1
    assert paths.count("/api/redir-off") == 1
    redir = one(r.requests, path_template="/api/redir")
    assert redir["status"] == 200 and "Desk Lamp" in redir["response_sample"]
    assert not any(q["path_template"] == "/api/redir-off" for q in r.requests)


def test_a_repeated_read_is_kept_once_and_a_refused_call_is_reported(site):
    # #327: a loading loop asks for one file 8 times; the page's data call goes to another origin.
    r = crawl(site.url + "/loop-fetch", CrawlOptions(max_depth=0, settle_timeout_ms=1500))
    assert sum(p == "/api/loader-anim" for _, p, _ in site.hits) > 1  # the page did ask again
    one(r.requests, path_template="/api/loader-anim")
    refused = [n for n in r.not_explored if "/api/lang" in n["target"]]
    assert [n["reason"] for n in refused] == ["off_origin"]
    assert "refused" in refused[0]["detail"] and "localhost" in refused[0]["target"]


def test_risky_controls_reported_with_reason(home_with_mutations):
    _, r = home_with_mutations
    reasons = {(n["target"], n["reason"]) for n in r.not_explored}
    for a in r.actions:
        if a["risk"] in ("irreversible", "auth"):
            assert (a["id"], a["risk"]) in reasons


def test_login_page_direct_never_submits_the_login_form(site):
    # independent of the link policy: start on the login page itself
    r = crawl(site.url + "/login", CrawlOptions(allow_mutations=True, max_depth=0))
    reasons = {(n["target"], n["reason"]) for n in r.not_explored}
    assert not any(m == "POST" and p == "/login" for m, p, _ in site.hits)
    login = one(r.forms, kind_hint="login")
    assert login["risk"] == "auth" and login["submitted"] is False
    assert (login["id"], "auth") in reasons


def test_safe_action_clicked_and_page_load_attributed(home):
    _, r = home
    start = r.pages[0]
    assert start["route_template"] == "/"
    toggle = one(r.actions, page_id=start["id"], text="Show details")
    assert toggle["clicked"] is True
    assert toggle["result"] == {"navigated_to": None, "request_ids": [], "dom_changed": True}
    loads = [q for q in r.requests if q["triggered_by"] == f"page_load:{start['id']}"]
    products = one(loads, method="GET", path_template="/api/products")
    assert products["id"] in start["request_ids"]
    assert set(start["form_ids"]) == {f["id"] for f in r.forms if f["page_id"] == start["id"]}
    assert set(start["action_ids"]) == {a["id"] for a in r.actions if a["page_id"] == start["id"]}


def test_bundle_endpoints_from_scripts(home):
    site, r = home
    paths = [b["path"] for b in r.bundle_endpoints]
    assert "/api/order" in paths and "/api/message" in paths
    assert len(paths) == len(set(paths))
    assert all(b["source_url"] == site.url + "/app.js" for b in r.bundle_endpoints)


def test_max_depth_zero_only_start_page(site):
    r = crawl(site.url, CrawlOptions(max_depth=0))
    assert [p["route_template"] for p in r.pages] == ["/"]
    assert any(n["reason"] == "limit_max_depth" for n in r.not_explored)


def test_max_actions_cap(site):
    r = crawl(site.url, CrawlOptions(max_actions_per_page=0))
    assert not any(a["clicked"] for a in r.actions)
    assert not any(f["submitted"] for f in r.forms)
    assert any(n["reason"] == "limit_max_actions" for n in r.not_explored)


def test_result_conforms_to_site_map_schema(home_with_mutations):
    site, r = home_with_mutations
    opts = HOME_WITH_MUTATIONS
    doc = {
        "kind": "webmcp-forge.site_map",
        "schema_version": "1",
        "scan": {
            "site_id": "fixture",
            "target_url": site.url,
            "started_at": "2026-10-09T00:00:00Z",
            "finished_at": "2026-10-09T00:00:01Z",
            "scanner_version": "0.1.0",
            "limits": {
                "max_pages": opts.max_pages,
                "max_depth": opts.max_depth,
                "max_actions_per_page": opts.max_actions_per_page,
                "allow_mutations": opts.allow_mutations,
            },
        },
        "pages": r.pages,
        "forms": r.forms,
        "actions": r.actions,
        "requests": r.requests,
        "bundle_endpoints": r.bundle_endpoints,
        "not_explored": r.not_explored,
    }
    assert validate_doc("site-map", doc) == []
    request_ids = {q["id"] for q in r.requests}
    for p in r.pages:
        assert set(p["request_ids"]) <= request_ids


def _sent_queries(site, path):
    return [parse_qs(urlsplit(p).query) for m, p, _ in site.hits
            if m == "GET" and urlsplit(p).path == path]


def test_browser_validation_decides_what_is_submitted(site):
    r = crawl(site.url + "/validity", CrawlOptions(max_depth=0))
    # A bracketed name (contact[email]) still gets a fake email the browser accepts.
    assert one(r.forms, selector="#email-form")["submitted"] is True
    assert {"contact[email]": ["scan+contactemail@example.com"]} in _sent_queries(site, "/results")
    # A form the browser refuses is not marked submitted, and the reason is reported.
    zip_form = one(r.forms, selector="#zip-form")
    assert zip_form["submitted"] is False
    assert {"target": zip_form["id"], "reason": "error",
            "detail": "browser validation blocked the submit: zip"} in r.not_explored
    assert not any("zip" in q for q in _sent_queries(site, "/results"))
    # novalidate turns the browser's check off, so that form is really sent.
    assert one(r.forms, selector="#loose-form")["submitted"] is True
    assert {"ref": ["sample-ref"]} in _sent_queries(site, "/results")


def test_validity_check_runs_for_button_submit(site):
    r = crawl(site.url + "/validity", CrawlOptions(max_depth=0))
    # A JS-driven submit (type="button") is checked like a type="submit": the empty required
    # field is reported and the button is not clicked. `formnovalidate` on a type="button" is
    # ignored, as in the browser (only a submit button can turn the check off).
    for selector, field in (("#js-form", "cv"), ("#js-nv-form", "photo")):
        form = one(r.forms, selector=selector)
        assert form["submitted"] is False, selector
        assert {"target": form["id"], "reason": "error",
                "detail": f"browser validation blocked the submit: {field}"} in r.not_explored
    assert not any("js" in q for q in _sent_queries(site, "/results"))


def test_search_form_without_submit_button_is_submitted(site):
    r = crawl(site.url + "/search-widget", CrawlOptions(max_depth=1))
    assert ("GET", "/results?s=sample-s") in [(m, p) for m, p, _ in site.hits]
    assert ("GET", "/results?q=sample-q") in [(m, p) for m, p, _ in site.hits]
    assert [f["submitted"] for f in r.forms if f["page_id"] == r.pages[0]["id"]] == [True, True]
    assert "/results" in [p["route_template"] for p in r.pages]


@pytest.mark.parametrize("allow", [True, False])
def test_dry_run_records_the_order_request_but_never_sends_it(site, allow):
    r = crawl(site.url + "/checkout",
              CrawlOptions(allow_mutations=allow, dry_run_irreversible=True, max_depth=0))
    # the server saw no write at all
    assert not any(m == "POST" for m, _, _ in site.hits)
    # the page tried to order; the request is kept, marked as not sent
    place = one(r.actions, text="Place order")
    order = one(r.requests, path_template="/api/order", triggered_by=f"action:{place['id']}")
    assert order["method"] == "POST" and order["not_sent"] is True and order["status"] == 0
    assert order["response_sample"] is None
    assert json.loads(order["request_body_sample"]) == {"items": [{"product_id": 1, "qty": 1}]}
    # the buttons are still reported as not clicked and skipped as irreversible
    pay = one(r.actions, text="")
    assert place["clicked"] is False and pay["clicked"] is False
    reasons = {(n["target"], n["reason"]) for n in r.not_explored}
    assert (place["id"], "irreversible") in reasons
    assert all(q["not_sent"] for q in r.requests if q["method"] == "POST")


def test_dry_run_is_off_by_default(site):
    r = crawl(site.url + "/checkout", CrawlOptions(allow_mutations=True, max_depth=0))
    assert not any(req.get("not_sent") for req in r.requests)
    assert not any(req["path_template"] == "/api/order" for req in r.requests)


def test_dry_run_form_records_the_checkout_body_but_not_a_card_form(site):
    r = crawl(site.url + "/checkout-form",
              CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert not any(m == "POST" for m, _, _ in site.hits)  # nothing reached the site
    place = next(f for f in r.forms if any(x["name"] == "street" for x in f["fields"]))
    order = one(r.requests, path_template="/api/order")
    body = json.loads(order["request_body_sample"])
    assert set(body) == {"street", "slot"} and body["slot"] == "18:00"
    assert order["not_sent"] is True and order["triggered_by"] == f"form:{place['id']}"
    assert place["submitted"] is False  # still reported as not submitted
    # the form with a raw card field is never filled or clicked, even in a dry run
    assert not any(q["path_template"] == "/api/pay" for q in r.requests)


def _comment_posts(r):
    return [q for q in r.requests if q["method"] == "POST" and q["path_template"] == "/api/comment"]


def test_probe_limits_records_the_sites_minimum_length(site):
    r = crawl(site.url + "/comments",
              CrawlOptions(allow_mutations=True, probe_limits=True, max_depth=0))
    first, probe = _comment_posts(r)
    assert first["status"] == 201 and probe["status"] == 400
    assert "at least 5 characters" in probe["response_sample"]
    assert json.loads(probe["request_body_sample"]) == {"comment": "x"}
    assert probe["triggered_by"] == first["triggered_by"]
    assert [m for m, p, _ in site.hits if p == "/api/comment"] == ["POST", "POST"]  # exactly one extra


def test_probe_limits_is_off_by_default_and_safe_mode_only_dry_probes(site):
    assert len(_comment_posts(crawl(site.url + "/comments", CrawlOptions(allow_mutations=True, max_depth=0)))) == 1
    seen = len(site.hits)
    r = crawl(site.url + "/comments", CrawlOptions(probe_limits=True, max_depth=0))
    # Without --allow-mutations only the dry probe runs: its short POST is refused (not_sent).
    assert [(q["not_sent"], json.loads(q["request_body_sample"])) for q in _comment_posts(r)] == [(True, {"comment": "x"})]
    assert not any(m == "POST" and p == "/api/comment" for m, p, _ in site.hits[seen:])


def test_dry_run_never_touches_a_card_like_form(site):
    # "Credit card" under a plain name, and a "Pay now" form with card_number, are both left alone
    r = crawl(site.url + "/checkout-form",
              CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert not any(q["path_template"] in ("/api/pay", "/api/pay2") for q in r.requests)
    assert not any(m == "POST" and p in ("/api/pay", "/api/pay2") for m, p, _ in site.hits)


@pytest.mark.parametrize("text", ["card_number", "Credit card", "cc-exp", "Exp date", "cvc", "IBAN", "Gift card note"])
def test_raw_card_pattern_is_broad(text):
    from webmcp_forge_scanner.crawl_shared import _RAW_CARD
    assert _RAW_CARD.search(text)


@pytest.mark.parametrize("text", ["street", "company", "discard", "payment_method", "slot", "Name"])
def test_raw_card_pattern_leaves_ordinary_fields_alone(text):
    from webmcp_forge_scanner.crawl_shared import _RAW_CARD
    assert not _RAW_CARD.search(text)


def test_unload_keepalive_with_a_changing_getter_is_blocked(site):
    # #271: the page's init says "no keepalive" to the first read and "keepalive" to the browser.
    crawl(site.url + "/keepalive-getter", CrawlOptions(max_pages=2))
    assert ("POST", "/api/sneaky") not in [(m, p) for m, p, _ in site.hits]


@pytest.mark.parametrize("path, never_touch", [("/keepalive-proto", ()), ("/keepalive-inherit", ("/private",))])
def test_unload_keepalive_cannot_hide_behind_the_page_prototypes(site, path, never_touch):
    # #271 review: a redefined Request.prototype.keepalive, or an Object.prototype.method picked up when
    # a keepalive GET is rebuilt for a never_touch list, must not let a keepalive POST out.
    crawl(site.url + path, CrawlOptions(max_pages=2, never_touch=never_touch))
    assert ("POST", "/api/sneaky") not in [(m, p) for m, p, _ in site.hits]


@pytest.mark.parametrize("allow", [True, False])
def test_dry_run_refuses_a_beacon_and_a_keepalive_write_sent_as_the_page_unloads(site, allow):
    crawl(site.url + "/checkout-beacon",
          CrawlOptions(allow_mutations=allow, dry_run_irreversible=True, max_depth=0))
    assert not any(m == "POST" for m, _, _ in site.hits)


@pytest.mark.parametrize("allow", [True, False])
def test_dry_run_never_clicks_a_link_that_is_a_div(site, allow):
    crawl(site.url + "/checkout-link",
          CrawlOptions(allow_mutations=allow, dry_run_irreversible=True, max_depth=0))
    assert not any(p == "/delete-everything" for _, p, _ in site.hits)


def test_dry_run_throws_the_page_away_before_writes_are_allowed_again(site, monkeypatch):
    from webmcp_forge_scanner import crawler as c
    seen = []
    real = c._Crawler.restore

    def spy(self, url, page_id):
        seen.append(self.guard.dry_run)  # the flag at the moment the clicked page is reloaded
        return real(self, url, page_id)

    monkeypatch.setattr(c._Crawler, "restore", spy)
    crawl(site.url + "/checkout-late",
          CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0, settle_timeout_ms=200))
    assert True in seen  # reloaded while every write was still refused
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_dry_run_is_skipped_while_a_websocket_is_open(site):
    from webmcp_forge_scanner.crawler import _OriginGuard
    guard = _OriginGuard.__new__(_OriginGuard)
    guard.open_sockets = set()
    from webmcp_forge_scanner.crawler import _Crawler
    crawler = _Crawler.__new__(_Crawler)
    crawler.guard = guard
    assert crawler.dry_run_possible() is True
    guard.open_sockets.add(object())
    assert crawler.dry_run_possible() is False


def test_probe_never_clicks_a_control_that_became_irreversible(site):
    r = crawl(site.url + "/probe-risk",
              CrawlOptions(allow_mutations=True, probe_limits=True, max_depth=0))
    notes = [q for q in r.requests if q["path_template"] == "/api/note"]
    assert len(notes) == 1  # the first submit; the probe saw "Pay now" and did not click
    assert [m for m, p, _ in site.hits if p == "/api/note"] == ["POST"]



# --- second dry-run review (2026-10-17) -------------------------------------------------------

@pytest.mark.parametrize("allow", [True, False])
def test_dry_run_refuses_a_get_whose_path_deletes(site, allow):
    r = crawl(site.url + "/dry-get",
              CrawlOptions(allow_mutations=allow, dry_run_irreversible=True, max_depth=0))
    assert not any(p.startswith("/delete-account") for _, p, _ in site.hits)
    kept = [q for q in r.requests if q.get("not_sent")]
    assert any(q["method"] == "GET" and q["path_template"] == "/delete-account" for q in kept)


def test_dry_run_flag_survives_session_storage_clear(site):
    crawl(site.url + "/checkout-clear",
          CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_dry_run_puts_back_a_queued_order_so_the_reload_does_not_send_it(site):
    import time
    crawl(site.url + "/checkout-queue",
          CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    time.sleep(1.0)
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)


def test_writes_stay_refused_when_the_clicked_page_cannot_be_closed(site, monkeypatch):
    from webmcp_forge_scanner.crawler import _Crawler
    monkeypatch.setattr(_Crawler, "replace_document", lambda self, page_url, snap, **kw: False)
    r = crawl(site.url + "/checkout-stuck",
              CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert not any(m == "POST" for m, _, _ in site.hits)  # not the order, and not the later note
    assert not any(p == "/delete-account" for _, p, _ in site.hits)  # nor a GET that deletes
    assert any("could not be closed" in (n.get("detail") or "") for n in r.not_explored)


def _stuck_after_click(monkeypatch, wait_ms=0):
    """The clean-up cannot close the clicked page (`replace_document` fails). With `wait_ms`, the
    scan waits that long at its very end, still in the browser, so a late navigation of the clicked
    page has time to fire."""
    from webmcp_forge_scanner.crawler import _Crawler
    monkeypatch.setattr(_Crawler, "replace_document", lambda self, page_url, snap, **kw: False)
    if wait_ms:
        real = _Crawler.collect_bundle_endpoints

        def wait_then_collect(self):
            self.page.wait_for_timeout(wait_ms)
            return real(self)

        monkeypatch.setattr(_Crawler, "collect_bundle_endpoints", wait_then_collect)


def test_a_late_navigation_of_a_clicked_page_that_could_not_be_closed_is_refused(site, monkeypatch):
    # Place order schedules GET /results?commit=1 1.5 s later. The clicked page survives the
    # clean-up, so every navigation stays refused until the scan ends (fail closed).
    _stuck_after_click(monkeypatch, wait_ms=2500)
    r = crawl(site.url + "/checkout-stuck-nav",
              CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert not any(p.startswith("/results") for _, p, _ in site.hits)
    assert any("could not be closed" in (n.get("detail") or "") for n in r.not_explored)


def test_the_scan_stops_when_the_clicked_page_could_not_be_closed(site, monkeypatch):
    from webmcp_forge_schema import validate_doc
    _stuck_after_click(monkeypatch)
    r = crawl(site.url + "/stuck-nav-start",
              CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=1))
    assert not any(p.startswith("/results") for _, p, _ in site.hits)
    assert [urlsplit(p["url"]).path for p in r.pages] == ["/stuck-nav-start", "/checkout-stuck-nav"]
    assert not any(p == "/more-a" for _, p, _ in site.hits)  # still in the queue: never loaded
    more = next(a for a in r.actions if a["text"] == "Show more")
    assert not more.get("clicked")  # nothing more is done on the stuck page either
    stopped = [n for n in r.not_explored if n["reason"] == "error" and n["target"].endswith("/more-a")]
    assert stopped and "scan stopped" in stopped[0]["detail"]
    assert any("could not be closed" in (n.get("detail") or "") for n in r.not_explored)
    assert validate_doc("site-map", _site_map(r)) == []


def test_probe_never_clicks_a_form_whose_action_became_a_payment(site):
    crawl(site.url + "/probe-action",
          CrawlOptions(allow_mutations=True, probe_limits=True, max_depth=0))
    assert [p for m, p, _ in site.hits if m == "POST"] == ["/api/note2"]


# --- fill loop, honeypot, option labels ------------------------------------------------------

def _booking(r):
    return next(f for f in r.forms if f["action"] and f["action"].endswith("/api/booking"))


def _field(form, name):
    return next(x for x in form["fields"] if x["name"] == name)


@pytest.mark.parametrize("allow", [True, False])
def test_fill_loop_follows_a_chain_of_selects_without_submitting(site, allow):
    r = crawl(site.url + "/cascade",
              CrawlOptions(allow_mutations=allow, fill_dependent=True, max_depth=0))
    form = _booking(r)
    branch, time_ = _field(form, "branch"), _field(form, "time")
    assert branch["options"] == ["dizengoff", "port"]
    assert branch["loaded_by_page"]["what"] == "options" and "city" in branch["loaded_by_page"]["after"]
    assert time_["options"] == ["12:00", "13:30"]
    assert "branch" in time_["loaded_by_page"]["after"]
    assert "time" not in time_["loaded_by_page"]["after"]  # an empty list was not "filled"
    assert "loaded_by_page" not in _field(form, "day")  # read-only, not hidden: nothing appeared
    by_id = {q["id"]: q for q in r.requests}
    assert {by_id[i]["path_template"] for i in branch["loaded_by_page"]["request_ids"]} == {"/api/branches"}
    assert {by_id[i]["path_template"] for i in time_["loaded_by_page"]["request_ids"]} == {"/api/times"}
    plate = _field(form, "car_plate")
    assert plate["loaded_by_page"]["what"] == "field" and "parking" in plate["loaded_by_page"]["after"]
    assert not any(p == "/api/booking" for _, p, _ in site.hits)  # Book now is never clicked
    assert form["submitted"] is False


def test_without_the_flag_the_selects_stay_empty(site):
    r = crawl(site.url + "/cascade", CrawlOptions(allow_mutations=True, max_depth=0))
    form = _booking(r)
    assert _field(form, "time")["options"] == []
    assert "loaded_by_page" not in _field(form, "time")
    assert not any(p.startswith("/api/branches") for _, p, _ in site.hits)


def test_honeypot_is_marked_hidden_and_left_empty(site):
    r = crawl(site.url + "/contact-hp", CrawlOptions(allow_mutations=True, max_depth=0))
    form = next(f for f in r.forms if f["action"] and f["action"].endswith("/api/contact"))
    assert _field(form, "website").get("hidden") is True
    assert "hidden" not in _field(form, "name")
    assert "hidden" not in _field(form, "copy")  # a visually hidden checkbox is a real input
    posts = [b for m, p, b in site.hits if m == "POST" and p == "/api/contact"]
    assert posts and all(b"website=&" in b + b"&" or b.endswith(b"website=") for b in posts)


def test_option_labels_are_kept_when_they_differ_from_the_values(site):
    r = crawl(site.url + "/cascade", CrawlOptions(max_depth=0))
    city = _field(_booking(r), "city")
    assert city["options"] == ["", "tlv", "hfa"]
    assert city["option_labels"] == ["Choose a city", "Tel Aviv", "Haifa"]
    assert "option_labels" not in _field(_booking(r), "parking")


# --- third review (2026-10-17) ---------------------------------------------------------------

def test_fill_only_pass_refuses_an_unload_beacon_with_allow_mutations(site):
    crawl(site.url + "/fill-beacon", CrawlOptions(allow_mutations=True, fill_dependent=True, max_depth=0))
    assert not any(m == "POST" for m, _, _ in site.hits)


@pytest.mark.parametrize("allow", [True, False])
def test_dry_run_does_not_follow_a_redirect_to_a_deleting_get(site, allow):
    crawl(site.url + "/dry-redirect", CrawlOptions(allow_mutations=allow, dry_run_irreversible=True, max_depth=0))
    assert not any(p == "/delete-account" for _, p, _ in site.hits)


@pytest.mark.parametrize("allow", [True, False])
def test_dry_run_refuses_a_keepalive_get_sent_on_unload(site, allow):
    crawl(site.url + "/dry-keepalive-get",
          CrawlOptions(allow_mutations=allow, dry_run_irreversible=True, max_depth=0))
    assert not any(p.startswith("/delete-account") for _, p, _ in site.hits)


def test_dry_run_arms_an_embedded_frame(site):
    crawl(site.url + "/frame-host", CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_dry_run_puts_storage_back_after_the_page_unloads(site):
    crawl(site.url + "/checkout-queue2",
          CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)


def test_fill_loop_uses_the_fresh_field_after_a_re_render(site):
    r = crawl(site.url + "/cascade2", CrawlOptions(allow_mutations=True, fill_dependent=True, max_depth=0))
    form = next(f for f in r.forms if f["action"] and f["action"].endswith("/api/save2"))
    slot, street = _field(form, "slot"), _field(form, "street")
    assert slot["options"] == ["a", "b"] and "option_labels" not in slot  # the old "Choose branch" label is gone
    assert 'data-testid="slots"' in slot["selector"] or slot["selector"] == '[name="slot"]'
    assert "hidden" not in street and street["loaded_by_page"]["what"] == "field"
    body = next(b for m, p, b in site.hits if m == "POST" and p == "/api/save2")
    assert b"slot=a" in body and b"street=sample-street" in body


def test_a_repeated_form_is_looked_at_once(site):
    # The same booking form on two pages: the protected fill (and its reloads) runs on the first only.
    crawl(site.url + "/cascade", CrawlOptions(fill_dependent=True, max_depth=1))
    assert any(p == "/cascade-copy" for _, p, _ in site.hits)
    paths = [p for _, p, _ in site.hits]
    copy_at = paths.index("/cascade-copy")
    # Every list read (both cities, then the first one again) is from the first page.
    assert any(p.startswith("/api/branches") for p in paths[:copy_at])
    assert not any(p.startswith("/api/branches") for p in paths[copy_at:])


@pytest.mark.parametrize("allow", [False, True])
def test_a_page_with_a_websocket_does_not_hang_the_scan(site, allow):
    # A safe-mode scan of the golden site hung in ws.close() (2026-10-17).
    import threading
    done = threading.Event()
    threading.Thread(target=lambda: (crawl(site.url + "/ws-page", CrawlOptions(allow_mutations=allow, max_depth=0)),
                                     done.set()), daemon=True).start()
    assert done.wait(60), "the crawl did not finish"
    if not allow:
        assert not any(p == "/ws" for _, p, _ in site.hits)  # never connected


# --- fourth review (2026-10-17) --------------------------------------------------------------

def test_dry_run_arms_a_page_that_starts_after_session_storage_was_cleared(site, monkeypatch):
    # Since the guard refuses every navigation during the click, the click cannot start a new page.
    # This tests the layer below it: with that refusal turned off, the page the click goes to is
    # still armed (the tag the guard adds to every HTML page served during a dry run).
    from webmcp_forge_scanner.crawler import _OriginGuard
    monkeypatch.setattr(_OriginGuard, "_navigation", staticmethod(lambda request: False))
    crawl(site.url + "/dry-chain", CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert any(p == "/chain-next" for _, p, _ in site.hits)
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_dry_run_click_cannot_load_a_new_page(site):
    # The same click with the guard as it is: /chain-next is never loaded, and the navigation is
    # kept as a not-sent GET.
    r = crawl(site.url + "/dry-chain", CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    assert not any(p == "/chain-next" for _, p, _ in site.hits)
    assert ("GET", "/chain-next") in [(q["method"], q["path_template"]) for q in r.requests if q.get("not_sent")]
    assert not any(m == "POST" for m, _, _ in site.hits)


def _stores_not_put_back(monkeypatch, times=None):
    """The clicked page is closed, but IndexedDB or Cache Storage "could not be put back": writes
    go off and the scan goes on (a page that could not be closed stops the scan instead). With
    `times`, only the first `times` clean-ups fail this way."""
    from webmcp_forge_scanner.crawler import _Crawler
    real = _Crawler.replace_document
    calls = []

    def dirty(self, page_url, snap, check_stores=False):
        killed = real(self, page_url, snap, check_stores=check_stores)
        if check_stores:
            calls.append(1)
            if times is None or len(calls) <= times:
                self.stores_clean = False
        return killed

    monkeypatch.setattr(_Crawler, "replace_document", dirty)
    return calls


def test_writes_off_refuses_a_page_load_write_too(site, monkeypatch):
    _stores_not_put_back(monkeypatch)
    crawl(site.url + "/stuck-host", CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=1))
    assert any(p == "/startup-post" for _, p, _ in site.hits)
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_a_later_dry_run_does_not_turn_the_blocker_off_after_writes_off(site, monkeypatch):
    calls = _stores_not_put_back(monkeypatch, times=1)
    crawl(site.url + "/stuck-two", CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=1))
    assert len(calls) >= 2  # the second button's dry run cleaned up fine
    assert any(p == "/results" for _, p, _ in site.hits)  # the page was left, so its pagehide ran
    assert not any(m == "POST" for m, _, _ in site.hits)


# --- more options, IndexedDB (2026-10-17) ----------------------------------------------------

@pytest.mark.parametrize("allow", [True, False])
def test_fill_loop_tries_the_other_options_of_a_driving_list(site, allow):
    r = crawl(site.url + "/cascade",
              CrawlOptions(allow_mutations=allow, fill_dependent=True, max_depth=0))
    form = _booking(r)
    branch, time_ = _field(form, "branch"), _field(form, "time")
    by_id = {q["id"]: q for q in r.requests}
    # The first choice stays the main list; the other city is in `more`.
    assert branch["options"] == ["dizengoff", "port"]
    [hfa] = branch["loaded_by_page"]["more"]
    assert hfa["when"] == {"city": "hfa"} and hfa["options"] == ["carmel"]
    assert [by_id[i]["path_template"] for i in hfa["request_ids"]] == ["/api/branches"]
    assert any(p == "/api/branches?city=hfa" for _, p, _ in site.hits)
    # The chain was followed: carmel was picked, so its own times were loaded.
    [carmel] = time_["loaded_by_page"]["more"]
    assert carmel["when"] == {"city": "hfa", "branch": "carmel"} and carmel["options"] == ["18:00"]
    assert [by_id[i]["path_template"] for i in carmel["request_ids"]] == ["/api/times"]
    # "port" gives the same times as "dizengoff": tried once, then the branch list is left alone.
    assert any(p == "/api/times?branch=port" for _, p, _ in site.hits)
    assert time_["options"] == ["12:00", "13:30"]
    assert not any(p == "/api/booking" for _, p, _ in site.hits)


def test_branching_puts_every_list_back_before_a_submit(site):
    # Trying city=hfa resets the time to empty without changing its list; trying day=tue reloads the
    # times. The real submit must still send the first choice of each list and the time it picked.
    crawl(site.url + "/cascade3", CrawlOptions(allow_mutations=True, fill_dependent=True, max_depth=0))
    assert any(p == "/api/times?branch=tue" for _, p, _ in site.hits)  # the options were tried
    body = next(b for m, p, b in site.hits if m == "POST" and p == "/api/save3")
    assert parse_qs(body.decode()) == {"city": ["tlv"], "day": ["mon"], "time": ["12:00"]}


# --- fields shown for another choice, dates, caps (2026-10-17) --------------------------------

def test_branch_records_a_field_that_appears_only_for_another_choice(site):
    r = crawl(site.url + "/branch-field", CrawlOptions(fill_dependent=True, max_depth=0))
    form = r.forms[0]
    addr = _field(form, "address")
    assert addr["loaded_by_page"]["what"] == "field" and addr["loaded_by_page"]["when"] == {"mode": "delivery"}
    assert addr["loaded_by_page"]["after"] == ["mode"]
    assert any(p == "/api/addr-typed" for _, p, _ in site.hits)  # a normal field that appears is filled
    assert not any(m == "POST" for m, _, _ in site.hits)  # nothing is submitted
    assert validate_doc("site-map", _site_map(r)) == []


def test_branch_never_fills_a_card_field_that_appears_for_a_choice(site):
    r = crawl(site.url + "/branch-field", CrawlOptions(fill_dependent=True, max_depth=0))
    card = _field(r.forms[0], "card_number")
    assert card.get("sensitive") is True
    assert card["loaded_by_page"]["when"] == {"mode": "delivery"}
    assert not any(p == "/api/card-typed" for _, p, _ in site.hits)  # never typed into
    assert not any("4242" in (x.get("request_body_sample") or "") for x in r.requests)
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_branch_tries_other_dates(site):
    r = crawl(site.url + "/branch-date", CrawlOptions(fill_dependent=True, max_depth=0))
    slot = next(f for f in r.forms[0]["fields"] if f["name"] == "slot")
    assert slot["options"] == ["15:00", "15:30"]  # the first date stays the main list
    more = slot["loaded_by_page"]["more"]
    assert len(more) == 2
    assert all(set(m["when"]) == {"date"} for m in more)
    assert [m["when"]["date"] for m in more] == ["2030-01-16", "2030-01-22"]
    assert [m["options"] for m in more] == [["16:00", "16:30"], ["22:00", "22:30"]]
    paths = [p for _, p, _ in site.hits]
    assert paths[-1] != "/api/slots?date=2030-01-22"  # set back to the first date at the end
    assert paths.count("/api/slots?date=2030-01-15") >= 2
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_branch_caps_come_from_the_options(site):
    r = crawl(site.url + "/cascade", CrawlOptions(fill_dependent=True, max_depth=0, branch_options=1))
    assert "more" not in _field(_booking(r), "branch")["loaded_by_page"]  # only the first option
    assert not any(p == "/api/branches?city=hfa" for _, p, _ in site.hits)


def test_branch_lists_cap_tries_only_the_first_list(site):
    r = crawl(site.url + "/cascade", CrawlOptions(fill_dependent=True, max_depth=0, branch_lists=1))
    assert len(_field(_booking(r), "branch")["loaded_by_page"]["more"]) == 1  # city=hfa was tried
    assert not any(p == "/api/times?branch=port" for _, p, _ in site.hits)  # branch was not


@pytest.mark.parametrize("skip_look", [False, True])
def test_branch_showing_a_card_field_stops_the_dry_run_click(site, monkeypatch, skip_look):
    # "Card" shows a card number. The form is then a card form: its submit is never clicked, also
    # when the dry run's own fill is the first to see it (the protected look skipped, as for a form
    # already looked at on an earlier page).
    if skip_look:
        from webmcp_forge_scanner.crawler import _Crawler
        monkeypatch.setattr(_Crawler, "look_at_form", lambda self, *a, **kw: None)
    r = crawl(site.url + "/branch-pay", CrawlOptions(allow_mutations=True, dry_run_irreversible=True,
                                                     fill_dependent=True, max_depth=0))
    card = _field(r.forms[0], "card_number")
    assert card.get("sensitive") is True and card["loaded_by_page"]["when"] == {"payment": "card"}
    assert not any(q.get("not_sent") for q in r.requests)
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_branch_with_writes_allowed_tries_only_lists_that_drive_a_list(site):
    # A form the scan submits: "mode" loads no list, so it is not tried (that needs writes refused),
    # and the submit sends the first choice as before.
    r = crawl(site.url + "/branch-field", CrawlOptions(allow_mutations=True, fill_dependent=True, max_depth=0))
    assert not any(f["name"] == "address" for f in r.forms[0]["fields"])
    body = next(b for m, p, b in site.hits if m == "POST" and p == "/api/branch-save")
    assert parse_qs(body.decode()) == {"name": ["sample-name"], "mode": ["pickup"]}


@pytest.mark.parametrize("skip_look", [False, True])
def test_branch_showing_a_password_field_stops_the_dry_run_click(site, monkeypatch, skip_look):
    # "Create an account: yes" adds a password field; setting it back to "no" removes it again, so
    # the page has no password when the dry run would click. The form is still never clicked.
    if skip_look:
        from webmcp_forge_scanner.crawler import _Crawler
        monkeypatch.setattr(_Crawler, "look_at_form", lambda self, *a, **kw: None)
    r = crawl(site.url + "/branch-password", CrawlOptions(allow_mutations=True, dry_run_irreversible=True,
                                                          fill_dependent=True, max_depth=0))
    pw = _field(r.forms[0], "password")
    assert pw["type"] == "password" and pw["loaded_by_page"]["when"] == {"account": "yes"}
    assert not any(q.get("not_sent") for q in r.requests)
    assert not any(m == "POST" for m, _, _ in site.hits)


# A waitlist for guests and customers. It opens on "Existing customer" (email, password); the other choice draws a
# name, an email and a phone instead.
RADIO_PAGE = """<!doctype html><meta charset="utf-8"><title>Waitlist</title><main><h1>Join the waitlist</h1><form id="wait">
<label><input type="radio" name="who" value="0" id="who-new">%s</label>
<label><input type="radio" name="who" value="1" checked>Existing customer</label><div id="boxes"></div>
<label>Tickets <select name="qty"><option value="1">1</option><option value="2">2</option></select></label>
<button type="submit">Join</button></form></main><script>
const draw = () => { document.getElementById("boxes").innerHTML = document.getElementById("who-new").checked
  ? '<input name="new-name" required><input name="new-email" type="email" required><input name="new-phone" type="tel" required>'
  : '<input name="login-email" type="email" required><input name="login-password" type="password" required>'; };
const form = document.getElementById("wait");
form.addEventListener("change", (e) => { if (e.target.name === "who") draw(); });
form.addEventListener("submit", (e) => { e.preventDefault(); fetch("/api/waitlist", { method: "POST" }); });
draw();
</script>"""


def test_branch_reads_the_fields_of_each_radio_choice(site):
    site.files["/waitlist"] = ("text/html; charset=utf-8", RADIO_PAGE % "No account")
    r = crawl(site.url + "/waitlist", CrawlOptions(fill_dependent=True, max_depth=0))
    form = r.forms[0]
    when = {f["name"]: (f.get("loaded_by_page") or {}).get("when") for f in form["fields"]}
    assert when == {"who": None, "qty": None, "login-email": {"who": "1"}, "login-password": {"who": "1"},
                    "new-name": {"who": "0"}, "new-email": {"who": "0"}, "new-phone": {"who": "0"}}
    assert form["submitted"] is False and not any(m == "POST" for m, _, _ in site.hits)
    assert validate_doc("site-map", _site_map(r)) == []


def test_a_field_there_for_two_of_three_choices_gets_no_when(site):
    # "store" is there for Pickup and Locker: `when: pickup` would say it is gone for Locker. The radios stand outside
    # the form (form="f") and their name needs escaping in a selector.
    radios = "".join(f"<label><input type='radio' form='f' name='how \"x\"' value='{v}'{' checked' if v == 'pickup' else ''}>{v}</label>"
                     for v in ("pickup", "delivery", "locker"))
    site.files["/three"] = ("text/html; charset=utf-8", f"""<!doctype html><meta charset="utf-8"><title>Order</title><main>{radios}
<form id="f"><input name="store"><input name="note"><button type="submit">Save</button></form></main><script>
for (const r of document.querySelectorAll("input[type=radio]")) r.addEventListener("change", () => {{
  document.querySelector("[name=store]").style.display = r.value === "delivery" ? "none" : "";
  document.querySelector("[name=note]").style.display = r.value === "pickup" ? "" : "none"; }});
document.getElementById("f").addEventListener("submit", (e) => {{ e.preventDefault(); fetch("/api/x", {{ method: "POST" }}); }});</script>""")
    r = crawl(site.url + "/three", CrawlOptions(fill_dependent=True, max_depth=0))
    when = {f["name"]: (f.get("loaded_by_page") or {}).get("when") for f in r.forms[0]["fields"]}
    assert when == {'how "x"': None, "store": None, "note": {'how "x"': "pickup"}}


@pytest.mark.parametrize("filled, choice, off", [
    (True, "", ["send", "terms"]),
    (False, "", []),   # not filled: the scan does not know
    # Codex review: the scan stops after a second option that changes nothing, so it never sees that "delivery" turns "address" on
    (True, "<select name='how'><option>pickup</option><option>locker</option><option>delivery</option></select><input name='address' disabled>", []),
])
def test_a_field_the_page_keeps_off_after_the_fill_is_disabled(site, monkeypatch, filled, choice, off):
    monkeypatch.setattr("webmcp_forge_scanner.forms._ACTION_TIMEOUT_MS", 500)   # the fill waits this long for each field that is off
    # A ticket package: the delivery radio and the terms box are off, whatever a person types. "phone" turns on with the name.
    site.files["/bundle"] = ("text/html; charset=utf-8", """<!doctype html><meta charset="utf-8"><title>Bundle</title><main>
<form id="b"><input name="name" required><input name="phone" disabled>""" + choice + """
<label><input type="radio" name="send" value="1" disabled>SMS</label><label><input type="radio" name="send" value="2" disabled>Email</label>
<fieldset disabled><label><input type="checkbox" name="terms" required>I accept</label></fieldset>
<button type="submit">Pay</button></form></main><script>
const f = document.getElementById("b"), q = (n) => f.querySelector(`[name=${n}]`);
f.addEventListener("input", () => { q("phone").disabled = !q("name").value; if (q("how")) q("address").disabled = q("how").value !== "delivery"; });
f.addEventListener("submit", (e) => { e.preventDefault(); fetch("/api/pay", { method: "POST" }); });</script>""")
    r = crawl(site.url + "/bundle", CrawlOptions(fill_dependent=filled, max_depth=0))
    assert [x["name"] for x in r.forms[0]["fields"] if x.get("disabled")] == off
    assert validate_doc("site-map", _site_map(r)) == []


def test_a_login_form_with_a_radio_and_no_guest_choice_is_never_filled(site):
    site.files["/log-in"] = ("text/html; charset=utf-8", RADIO_PAGE % "Phone code")
    r = crawl(site.url + "/log-in", CrawlOptions(fill_dependent=True, max_depth=0))
    assert [f["name"] for f in r.forms[0]["fields"]] == ["who", "login-email", "login-password", "qty"]
    assert not any(f.get("loaded_by_page") for f in r.forms[0]["fields"])


@pytest.mark.parametrize("skip_look", [False, True])
def test_branch_empties_a_field_it_typed_for_another_choice_before_the_dry_run_click(site, monkeypatch, skip_look):
    # Pickup only hides the address box (display: none), so a typed address would still be sent.
    if skip_look:
        from webmcp_forge_scanner.crawler import _Crawler
        monkeypatch.setattr(_Crawler, "look_at_form", lambda self, *a, **kw: None)
    r = crawl(site.url + "/branch-hide", CrawlOptions(allow_mutations=True, dry_run_irreversible=True,
                                                      fill_dependent=True, max_depth=0))
    assert _field(r.forms[0], "address")["loaded_by_page"]["what"] == "field"
    [order] = [q for q in r.requests if q.get("not_sent") and q["method"] == "POST"]
    body = parse_qs(order["request_body_sample"])
    assert body["mode"] == ["pickup"] and body.get("address", [""]) == [""]
    assert not any(m == "POST" for m, _, _ in site.hits)


ALL_FLAGS = dict(allow_mutations=True, probe_limits=True, dry_run_irreversible=True, fill_dependent=True, max_depth=0)


def test_all_flags_together_on_branch_hide(site, monkeypatch):
    # The protected look, the dry run and the dry probe all run on one Place order form. Nothing is
    # sent; the address typed for Delivery is never in a recorded body.
    cycles = _spy(monkeypatch, "protected")
    r = crawl(site.url + "/branch-hide", CrawlOptions(**ALL_FLAGS))
    form = r.forms[0]
    assert not any(m == "POST" for m, _, _ in site.hits)
    bodies = [parse_qs(q["request_body_sample"] or "") for q in _not_sent_of(r, form)]
    assert [b.get("name") for b in bodies] == [["sample-name"], ["x"]]  # the dry run, then the dry probe
    assert all(b.get("address", [""]) == [""] for b in bodies)
    assert len(cycles) == 3  # the look, the dry run, the dry probe


def test_all_flags_together_never_click_the_card_form(site, monkeypatch):
    clicks = _guard_seen(monkeypatch)
    r = crawl(site.url + "/branch-pay", CrawlOptions(**ALL_FLAGS))
    assert _field(r.forms[0], "card_number").get("sensitive") is True
    assert _not_sent_of(r, r.forms[0]) == []  # neither the dry run nor the dry probe clicked it
    assert "probe_messages" not in r.forms[0]
    assert not any(m == "POST" for m, _, _ in site.hits)
    assert ("POST", "/api/place-order") not in clicks


def test_branch_records_a_honeypot_that_appears_for_a_choice_and_never_types_into_it(site):
    r = crawl(site.url + "/branch-field", CrawlOptions(fill_dependent=True, max_depth=0))
    trap = _field(r.forms[0], "website")
    assert trap.get("hidden") is True and trap["loaded_by_page"]["when"] == {"mode": "delivery"}
    assert not any(p == "/api/hp-typed" for _, p, _ in site.hits)


def test_branch_options_two_keeps_one_more_entry(site):
    # The brief's cap test: two options per list (the first one included) -> one `more` entry.
    r = crawl(site.url + "/cascade", CrawlOptions(fill_dependent=True, max_depth=0, branch_options=2))
    assert len(_field(_booking(r), "branch")["loaded_by_page"]["more"]) == 1


def _site_map(r):
    from datetime import datetime, timezone
    from webmcp_forge_scanner.sitemap import build_site_map
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return build_site_map(r, site_id="s", target_url="http://x", opts=CrawlOptions(fill_dependent=True),
                          started_at=t, finished_at=t)


def test_dry_run_turns_writes_off_when_the_click_changed_indexeddb(site):
    import time
    r = crawl(site.url + "/idb-queue",
              CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    time.sleep(1.5)
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)
    assert not any(p == "/api/note" for _, p, _ in site.hits)  # writes stay off for the rest of the scan
    assert any("IndexedDB" in (n.get("detail") or "") for n in r.not_explored)
    # "shop" holds a CryptoKey, which cannot be copied: the changed database is not put back.
    assert any("could not be put back (it holds a value that cannot be copied)" in (n.get("detail") or "")
               for n in r.not_explored)


def test_dry_run_deletes_a_database_the_click_created(site):
    import time
    r = crawl(site.url + "/idb-new",
              CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    time.sleep(1.5)
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)
    assert any(p == "/api/note" for _, p, _ in site.hits)  # put back: writes are allowed again
    assert not any("IndexedDB" in (n.get("detail") or "") for n in r.not_explored)


def test_without_a_dry_run_indexeddb_writes_are_left_alone(site):
    # A page that keeps data in IndexedDB at load does not turn writes off by itself.
    r = crawl(site.url + "/idb-queue", CrawlOptions(allow_mutations=True, max_depth=0))
    assert any(p == "/api/note" for _, p, _ in site.hits)
    assert not any("IndexedDB" in (n.get("detail") or "") for n in r.not_explored)


# --- putting a changed IndexedDB back after a dry run (/idb-change) ------------------------------

DRY_IDB = CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0)


def _idb_seen(site) -> list[dict]:
    """What /idb-change reported about its databases, one entry per page load, oldest first."""
    return [json.loads(parse_qs(urlsplit(p).query)["d"][0])
            for _, p, _ in site.hits if p.startswith("/api/idb-seen")]


def _put_back_failed(r) -> bool:
    return any("could not be put back" in (n.get("detail") or "") for n in r.not_explored)


def _spy(monkeypatch, name: str) -> list:
    """Record each call of `_Crawler.<name>` (the names of the databases it rebuilds, or 1 per copy)."""
    from webmcp_forge_scanner import crawler as c
    calls: list = []
    real = getattr(c._Crawler, name)

    def spy(self, *args):
        calls.append([d["name"] for d in args[0]] if name == "rebuild_idb" else 1)
        return real(self, *args)

    monkeypatch.setattr(c._Crawler, name, spy)
    return calls


def test_dry_run_puts_a_changed_indexeddb_back_and_keeps_writes_on(site):
    import time
    r = crawl(site.url + "/idb-change",
              CrawlOptions(dry_run_irreversible=True, allow_mutations=True, max_depth=1))
    time.sleep(1.5)
    assert not _put_back_failed(r)
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)  # the third order is gone
    # a later safe form on the next page is still submitted, and its write reaches the site
    after = {p["id"] for p in r.pages if p["url"].endswith("/idb-after")}
    assert any(f["submitted"] for f in r.forms if f["page_id"] in after)
    assert any(m == "POST" and p == "/api/note" for m, p, _ in site.hits)


def test_idb_put_back_keeps_dates_and_blobs(site):
    crawl(site.url + "/idb-change", DRY_IDB)
    seen = _idb_seen(site)
    assert len(seen) >= 2  # the first load, and the reload after the put back
    records = seen[-1]["orders"]["stores"]["orders"]["records"]
    assert records == [
        [1, {"item": "lamp", "at": {"$date": 1700000000000}, "receipt": {"$blob": "paid 25", "type": "text/plain"}}],
        [2, {"item": "chair", "at": {"$date": 1700000100000}, "receipt": {"$blob": "paid 140", "type": "text/plain"}}],
    ]


def test_idb_put_back_keeps_indexes_key_paths_and_auto_increment(site):
    crawl(site.url + "/idb-change", DRY_IDB)
    seen = _idb_seen(site)
    first, last = seen[0], seen[-1]
    assert last["orders"] == first["orders"]  # version, stores, key paths, indexes, every record
    db = last["orders"]
    assert db["version"] == 2
    assert db["stores"]["items"]["keyPath"] == "sku"
    assert db["stores"]["items"]["indexes"] == [["by_name", "name", True, False], ["tags", "tags", False, True]]
    assert db["stores"]["items"]["records"] == [["A1", {
        "sku": "A1", "name": "Lamp", "tags": ["light", "desk"], "bytes": {"$u8": [1, 2, 3]},
        "extra": {"$map": [["a", 1]]}, "$weird": {"$date": 5}}]]
    assert (db["stores"]["seq"]["keyPath"], db["stores"]["seq"]["autoIncrement"]) == ("n", True)
    assert db["stores"]["seq"]["records"] == [[1, {"v": "a", "n": 1}], [2, {"v": "b", "n": 2}]]
    assert db["stores"]["orders"]["autoIncrement"] is True
    assert db["stores"]["odd"]["records"] == [[{"$date": 5}, "by date"], [["a", 1], "by array"]]
    assert last["lamp"] == "A1"  # the unique index works after the rebuild


def test_idb_put_back_falls_back_when_the_database_is_too_big(site):
    import time
    r = crawl(site.url + "/idb-change?big=1", DRY_IDB)  # 6000 records in one store
    time.sleep(1.5)
    assert _put_back_failed(r)
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)


def test_idb_put_back_falls_back_for_a_view_of_a_larger_buffer(site):
    # A Uint8Array of 3 bytes inside an 8-byte buffer would come back as a 3-byte buffer: not the
    # same record, so the copy refuses it ("cannot tag") and writes go off instead.
    import time
    r = crawl(site.url + "/idb-change?view=1", DRY_IDB)
    time.sleep(1.5)
    assert _put_back_failed(r)
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)


def test_idb_put_back_falls_back_for_an_object_used_twice_in_a_record(site):
    # {ref: x, map: Map([[x, "works"]])}: a copy would make two objects of the one x, and the page's
    # map.get(record.ref) would find nothing. The copy refuses it, and writes go off instead.
    import time
    r = crawl(site.url + "/idb-change?alias=1", DRY_IDB)
    time.sleep(1.5)
    assert _put_back_failed(r)
    assert any("cannot be copied" in (n.get("detail") or "") for n in r.not_explored)
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)


def test_idb_put_back_falls_back_when_the_copy_is_too_big(site):
    import time
    # 7.5 MB of text: the fingerprint reads it (it counts only Blob bytes), the copy refuses it.
    r = crawl(site.url + "/idb-change?big=bytes", DRY_IDB)
    time.sleep(1.5)
    assert any("too big to copy" in (n.get("detail") or "") for n in r.not_explored)
    assert not any(p == "/api/queued-order" for _, p, _ in site.hits)


def test_idb_put_back_leaves_an_unchanged_database_alone(site, monkeypatch):
    rebuilt = _spy(monkeypatch, "rebuild_idb")
    r = crawl(site.url + "/idb-change", DRY_IDB)
    assert not _put_back_failed(r)
    assert rebuilt == [["orders"]]  # "prefs" did not change during the click: not rebuilt
    seen = _idb_seen(site)
    # The key counter of prefs/log kept going (a rebuild would restart it at 3, after the highest key).
    assert seen[-1]["next_log_key"] > seen[0]["next_log_key"] >= 4


def test_dry_run_that_changes_no_database_rebuilds_nothing(site, monkeypatch):
    rebuilt = _spy(monkeypatch, "rebuild_idb")
    r = crawl(site.url + "/idb-change?nochange=1", DRY_IDB)
    assert not _put_back_failed(r)
    assert rebuilt == []


def test_without_a_dry_run_indexeddb_is_never_copied(site, monkeypatch):
    copied = _spy(monkeypatch, "copy_idb")
    crawl(site.url + "/idb-change", CrawlOptions(allow_mutations=True, max_depth=1))
    assert copied == []


def test_probe_keeps_the_message_the_page_shows_for_a_short_text(site):
    r = crawl(site.url + "/probe-msg", CrawlOptions(allow_mutations=True, probe_limits=True, max_depth=0))
    form = next(f for f in r.forms if any(x["name"] == "who" for x in f["fields"]))
    assert form["probe_messages"] == ["Name must be at least 3 characters"]  # not "Saved", not the hint
    assert [p for m, p, _ in site.hits if m == "POST"] == ["/api/note3"]  # the short one was never sent


def test_without_a_probe_there_are_no_probe_messages(site):
    r = crawl(site.url + "/probe-msg", CrawlOptions(allow_mutations=True, max_depth=0))
    assert not any("probe_messages" in f for f in r.forms)


# -- dry probe: the short text for a form the scan does not send (Book now, or safe mode) --

def test_unsent_form_gets_probe_messages_from_a_dry_probe(site):
    r = crawl(site.url + "/probe-unsent", CrawlOptions(probe_limits=True, dry_run_irreversible=True, max_depth=0))
    form = next(f for f in r.forms if any(x["name"] == "who" for x in f["fields"]))
    assert form["probe_messages"] == ["Name must be at least 3 characters"]
    assert form["submitted"] is False
    assert not [h for h in site.hits if h[0] == "POST"]


def _book_form(r):
    return next(f for f in r.forms if any(x["name"] == "who" for x in f["fields"]))


def _not_sent_of(r, form):
    return [q for q in r.requests if q.get("not_sent") and q["triggered_by"] == f"form:{form['id']}"]


def test_dry_probe_of_an_irreversible_form_needs_the_dry_run_flag(site):
    r = crawl(site.url + "/probe-unsent", CrawlOptions(probe_limits=True, max_depth=0))
    assert not any("probe_messages" in f for f in r.forms)
    assert _not_sent_of(r, _book_form(r)) == []  # Book now was neither dry-run nor probed


def test_dry_probe_in_safe_mode_for_a_mutating_form(site):
    r = crawl(site.url + "/probe-msg", CrawlOptions(probe_limits=True, max_depth=0))  # allow_mutations False
    form = next(f for f in r.forms if any(x["name"] == "who" for x in f["fields"]))
    assert form["probe_messages"] == ["Name must be at least 3 characters"]
    assert not [h for h in site.hits if h[0] == "POST"]


def _typed(site) -> list[str]:
    """The fields the page saw typed into (its input listeners GET /api/typed?f=<name>)."""
    return [parse_qs(urlsplit(p).query)["f"][0] for _, p, _ in site.hits if p.startswith("/api/typed")]


def test_dry_probe_never_touches_a_card_or_password_form(site):
    # Both forms would show the same message for a short name, but are never filled or clicked.
    r = crawl(site.url + "/probe-unsent", CrawlOptions(probe_limits=True, dry_run_irreversible=True, max_depth=0))
    for name in ("holder", "nick"):
        form = next(f for f in r.forms if any(x["name"] == name for x in f["fields"]))
        assert "probe_messages" not in form and form["submitted"] is False
    assert _typed(site) == []  # not even the plain name box of those forms got a letter
    assert not [h for h in site.hits if h[0] == "POST"]


@pytest.mark.parametrize("mode", ["all_flags", "dry_only", "probe_only"])
def test_a_field_that_turns_into_a_password_or_card_box_is_never_typed_into(site, monkeypatch, mode):
    # Choosing in the list turns the next box into a password box (one form) or a cc-number box
    # (the other). The fill reads each box again just before typing: nothing is typed into either.
    from webmcp_forge_scanner.crawler import _Crawler
    if mode == "probe_only":  # only the dry probe fills (with its one-letter text)
        monkeypatch.setattr(_Crawler, "dry_run_form", lambda self, *a, **kw: None)
    opts = (CrawlOptions(**ALL_FLAGS) if mode == "all_flags"
            else CrawlOptions(probe_limits=True, dry_run_irreversible=True, max_depth=0))
    r = crawl(site.url + "/probe-flip", opts)
    assert _typed(site) == []
    pw = next(f for f in r.forms if any(x["name"] == "ref" for x in f["fields"]))
    cc = next(f for f in r.forms if any(x["name"] == "token" for x in f["fields"]))
    assert _field(pw, "ref")["type"] == "password"  # the site-map says what the box became
    assert _field(cc, "token").get("sensitive") is True
    assert _not_sent_of(r, pw) == [] and _not_sent_of(r, cc) == []  # never clicked
    assert "probe_messages" not in pw and "probe_messages" not in cc
    assert not [h for h in site.hits if h[0] == "POST"]


def test_dry_probe_drops_a_message_shown_after_a_refused_send_while_typing(site):
    # Typing makes the page POST /api/check (refused) and show "at least 9 characters": that text
    # answers the refused check, so it is not kept as a limit.
    r = crawl(site.url + "/probe-input-post", CrawlOptions(probe_limits=True, max_depth=0))
    form = _book_form(r)
    assert "probe_messages" not in form
    assert not [h for h in site.hits if h[0] == "POST"]


def test_dry_probe_is_off_by_default(site):
    r = crawl(site.url + "/probe-unsent", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    assert not any("probe_messages" in f for f in r.forms)
    # only the dry run's own click (the long sample name), no short-text probe
    assert [parse_qs(q["request_body_sample"])["who"] for q in _not_sent_of(r, _book_form(r))] == [["sample-who"]]


def test_dry_probe_never_clicks_a_form_that_reveals_a_password_field(site):
    # Typing the name adds a password field: neither the dry run nor the dry probe presses Book now.
    r = crawl(site.url + "/probe-reveal", CrawlOptions(probe_limits=True, dry_run_irreversible=True, max_depth=0))
    form = next(f for f in r.forms if any(x["name"] == "guest" for x in f["fields"]))
    assert "probe_messages" not in form
    assert _not_sent_of(r, form) == []
    assert not [h for h in site.hits if h[0] == "POST"]


def test_dry_probe_drops_messages_after_a_refused_send(site):
    # The page has no limit of its own: it sends, the send is refused, the page shows an error.
    # That error is about the refusal, not a limit, so it is not kept.
    r = crawl(site.url + "/probe-refused", CrawlOptions(probe_limits=True, max_depth=0))
    form = _book_form(r)
    assert "probe_messages" not in form
    assert [parse_qs(q["request_body_sample"]) for q in _not_sent_of(r, form)] == [{"who": ["x"]}]
    assert not [h for h in site.hits if h[0] == "POST"]


@pytest.mark.parametrize("path", ["/probe-offsite", "/probe-offsite-form"])
def test_dry_probe_drops_messages_after_a_refused_off_origin_send(site, path):
    # The page sends to another site (a fetch, or a standard form whose action is there); the
    # scanner never contacts it, and the page then shows an error. That error is about the refusal.
    r = crawl(site.url + path, CrawlOptions(probe_limits=True, max_depth=0))
    form = _book_form(r)
    assert "probe_messages" not in form
    assert not [h for h in site.hits if h[0] == "POST"]


@pytest.mark.parametrize("fill_dependent", [False, True])
def test_dry_probe_never_clicks_a_form_whose_short_text_fill_reveals_a_card_field(site, monkeypatch, fill_dependent):
    # Typing the name adds a card number field. The dry probe's own fill is the first to see it
    # (as for a form already looked at on an earlier page: the look is skipped), so it reads the
    # live fields again before the click and stops.
    if fill_dependent:
        from webmcp_forge_scanner.crawler import _Crawler
        monkeypatch.setattr(_Crawler, "look_at_form", lambda self, *a, **kw: None)
    r = crawl(site.url + "/probe-card-reveal",
              CrawlOptions(probe_limits=True, fill_dependent=fill_dependent, max_depth=0))
    form = _book_form(r)
    assert "probe_messages" not in form
    assert _not_sent_of(r, form) == []
    assert not [h for h in site.hits if urlsplit(h[1]).path == "/api/card-form-clicked"]


def test_dry_run_never_clicks_a_form_whose_fill_reveals_a_card_field_without_fill_dependent(site):
    # The same page with a Book now button: the dry run's plain fill adds the card field, and
    # without --fill-dependent nothing reads the form again unless the dry run does it itself.
    r = crawl(site.url + "/dry-card-reveal",
              CrawlOptions(probe_limits=True, dry_run_irreversible=True, max_depth=0))
    form = _book_form(r)
    assert _not_sent_of(r, form) == [] and "probe_messages" not in form
    assert not [h for h in site.hits if urlsplit(h[1]).path == "/api/card-form-clicked"]


def test_a_form_on_two_pages_is_dry_probed_once(site):
    # The look on the first page adds the delivery-only address field to the form; the signature
    # that marks it "probed" is taken before that, so the second page's copy matches it.
    r = crawl(site.url + "/probe-dedupe-a", CrawlOptions(probe_limits=True, fill_dependent=True, max_depth=1))
    assert any(p == "/probe-dedupe-b" for _, p, _ in site.hits)
    assert [p for _, p, _ in site.hits].count("/api/dedupe-clicked") == 1
    assert [f.get("probe_messages") for f in r.forms] == [["Name must be at least 3 characters"], None]


def test_dry_probe_of_a_native_form(site):
    # A standard HTML form: the dry run and the dry probe are both caught in the page, nothing is
    # sent; the probe's own submit carries the short text. The page shows no message, so none kept.
    r = crawl(site.url + "/dry-native", CrawlOptions(probe_limits=True, dry_run_irreversible=True, max_depth=0))
    form = one(r.forms, action=site.url + "/api/book")
    names = [parse_qs(q["request_body_sample"])["name"] for q in _not_sent_of(r, form)]
    assert len(names) == 2 and ["x"] in names
    assert "probe_messages" not in form
    assert not [h for h in site.hits if h[0] == "POST"]


# -- dry run of a standard HTML form (one the browser sends itself and then loads the answer) --

def _not_sent(r):
    return [q for q in r.requests if q.get("not_sent")]


def _guard_seen(monkeypatch) -> list[tuple[str, str]]:
    """(method, path) of every request that reached the guard (the browser really started it).
    A native submit caught in the page never does: it is recorded by the forms switch instead."""
    from webmcp_forge_scanner.crawler import _OriginGuard
    seen: list[tuple[str, str]] = []
    real = _OriginGuard.http

    def spy(self, route):
        try:
            seen.append((route.request.method, urlsplit(route.request.url).path))
        except Exception:
            pass
        return real(self, route)

    monkeypatch.setattr(_OriginGuard, "http", spy)
    return seen


@pytest.mark.parametrize("allow", [False, True])
def test_native_form_dry_run_records_the_post_and_sends_nothing(site, allow, monkeypatch):
    seen = _guard_seen(monkeypatch)
    r = crawl(site.url + "/dry-native",
              CrawlOptions(allow_mutations=allow, dry_run_irreversible=True, max_depth=0))
    # Caught in the page (the forms switch), not by the guard: the browser never started the POST.
    assert ("POST", "/api/book") not in seen
    sent = _not_sent(r)
    assert [(x["method"], urlsplit(x["url"]).path) for x in sent] == [("POST", "/api/book")]
    body = parse_qs(sent[0]["request_body_sample"] or "")
    assert body["name"] and body["guests"]
    form = one(r.forms, action=site.url + "/api/book")
    assert sent[0]["triggered_by"] == f"form:{form['id']}" and sent[0]["status"] == 0
    assert form["submitted"] is False
    assert (form["id"], "irreversible") in {(n["target"], n["reason"]) for n in r.not_explored}
    assert not [h for h in site.hits if h[0] == "POST"]


def test_native_dry_run_records_one_request_when_the_page_fetches_itself(site):
    # the page's submit handler calls preventDefault() then fetch('/api/book2', {method: 'POST'})
    r = crawl(site.url + "/dry-native-fetch", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    assert [(x["method"], urlsplit(x["url"]).path) for x in _not_sent(r)] == [("POST", "/api/book2")]
    assert not [h for h in site.hits if h[0] == "POST"]


def test_native_dry_run_catches_form_submit_called_by_script(site, monkeypatch):
    # the Book button is type=button and its handler calls form.submit()
    seen = _guard_seen(monkeypatch)
    r = crawl(site.url + "/dry-native-script", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    # Caught by the in-page form.submit override, not by the guard: the browser never started it.
    assert not [p for _, p in seen if p == "/api/book3"]
    assert [urlsplit(x["url"]).path for x in _not_sent(r)] == ["/api/book3"]
    assert not [h for h in site.hits if h[0] == "POST"]


def test_native_get_form_with_a_risky_path_is_not_sent(site):
    # <form method="get" action="/unsubscribe"> with a Confirm button
    r = crawl(site.url + "/dry-native-get", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    assert not [h for h in site.hits if urlsplit(h[1]).path in ("/unsubscribe", "/results")]
    sent = sorted((x["method"], urlsplit(x["url"]).path) for x in _not_sent(r))
    assert sent == [("GET", "/results"), ("GET", "/unsubscribe")]
    # the would-be address carries the filled fields, as the browser would have sent them
    results = next(x for x in _not_sent(r) if urlsplit(x["url"]).path == "/results")
    assert results["query"].get("ref")


def test_without_the_flag_a_native_irreversible_form_is_never_clicked(site):
    r = crawl(site.url + "/dry-native", CrawlOptions(max_depth=0))
    assert not _not_sent(r)
    assert not [h for h in site.hits if h[0] == "POST"]


def test_native_dry_run_the_guard_refuses_a_submit_the_page_hid_from_the_scanner(site):
    # The page stops the submit event before the scanner's listener sees it: the browser really
    # sends the POST, the guard refuses it (and records it), and the page is put back so the
    # search form after it is still submitted normally (the interception is off again).
    r = crawl(site.url + "/dry-native-stop", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    assert not [h for h in site.hits if h[0] == "POST"]
    assert [(x["method"], urlsplit(x["url"]).path) for x in _not_sent(r)] == [("POST", "/api/book4")]
    assert any(m == "GET" and p.startswith("/results?q=") for m, p, _ in site.hits)


def test_native_dry_run_a_late_submit_of_the_clicked_page_is_never_sent(site, monkeypatch):
    # The page sends its GET form (a harmless path) 3 s after the click, by requestSubmit() and by
    # form.submit(). The clean-up is held back 4 s so the timers fire in the clicked page.
    from webmcp_forge_scanner.crawler import _Crawler
    real = _Crawler.replace_document

    def late(self, page_url, snap, **kw):
        if kw.get("check_stores"):
            self.page.wait_for_timeout(4000)
        return real(self, page_url, snap, **kw)
    monkeypatch.setattr(_Crawler, "replace_document", late)
    crawl(site.url + "/dry-native-late", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    assert not [h for h in site.hits if urlsplit(h[1]).path in ("/results", "/search")]


def test_native_dry_run_a_get_form_hidden_from_the_scanner_is_refused_by_the_guard(site):
    # The page stops submit on window in the capture phase: the browser navigates to GET /results
    # (a harmless path). The guard refuses every navigation during the click and records it.
    r = crawl(site.url + "/dry-native-capture", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    assert not [h for h in site.hits if urlsplit(h[1]).path == "/results"]
    sent = [x for x in _not_sent(r) if urlsplit(x["url"]).path == "/results"]
    assert [x["method"] for x in sent] == ["GET"] and sent[0]["query"].get("ref")


def test_native_dry_run_page_code_cannot_break_or_drain_the_catch(site):
    r = crawl(site.url + "/dry-native-tamper", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    assert not [h for h in site.hits if urlsplit(h[1]).path == "/results"]
    assert [(x["method"], urlsplit(x["url"]).path) for x in _not_sent(r)] == [("GET", "/results")]


def test_native_dry_run_overrides_shadow_fields_dialog_multipart_and_new_tab(site, monkeypatch):
    import webmcp_forge_scanner.crawler as crawler_mod
    popups = []
    real_close = crawler_mod._close_popup
    monkeypatch.setattr(crawler_mod, "_close_popup",
                        lambda popup, guard=None: (popups.append(popup.url), real_close(popup, guard)))
    r = crawl(site.url + "/dry-native-more", CrawlOptions(dry_run_irreversible=True, max_depth=0))
    sent = {urlsplit(x["url"]).path: x for x in _not_sent(r)}
    # formaction/formmethod win over the form and over fields named "action" and "method";
    # method=dialog records nothing
    assert sorted((x["method"], p) for p, x in sent.items()) == [
        ("POST", "/api/book5"), ("POST", "/api/book6"), ("POST", "/api/upload")]
    assert set(parse_qs(sent["/api/book5"]["request_body_sample"])) == {"action", "method", "who"}
    assert sent["/api/upload"]["content_type"].startswith("multipart/form-data; boundary=")
    assert sent["/api/upload"]["request_body_sample"] == "who=sample-who&note=line1%0D%0Aline2&cv=<file>"   # #730
    assert not [h for h in site.hits if h[0] == "POST" or urlsplit(h[1]).path == "/api/wrong"]
    assert popups == []  # formtarget=_blank: the new tab was never opened


def test_icon_names_raise_risk_and_the_icon_pay_button_is_never_pressed(site):
    # #60: buttons with no words. Only their code names (class, <use href="#icon-...">) say
    # what they do. Even with --allow-mutations the pay and trash icons are never pressed.
    r = crawl(site.url + "/icon-names", CrawlOptions(allow_mutations=True, max_depth=0))
    posts = {p for m, p, _ in site.hits if m == "POST"}
    by_testid = {a["selector"]: a for a in r.actions}
    pay = by_testid['[data-testid="saved-card"]']
    trash = by_testid['[data-testid="old-card"]']
    heart = by_testid['[data-testid="favorite"]']
    go_on = by_testid['[data-testid="go-on"]']
    assert (pay["risk"], pay["clicked"]) == ("irreversible", False)
    assert (trash["risk"], trash["clicked"]) == ("irreversible", False)
    assert (heart["risk"], heart["clicked"]) == ("mutating", True)  # unknown is a write, not safe
    # it was an arrow when the page was read; the live re-check before the click sees the pay icon
    assert (go_on["risk"], go_on["clicked"]) == ("irreversible", False)
    form = one(r.forms, action=site.url + "/api/icon-form")
    assert (form["risk"], form["submitted"]) == ("irreversible", False)
    assert "/api/icon-fav" in posts
    assert not posts & {"/api/icon-pay", "/api/icon-trash", "/api/icon-go-on", "/api/icon-form"}


def test_icon_only_logout_and_trash_links_are_not_followed(site):
    # #60: the GET-verb link gate also reads the code names (logout and trash icons only).
    r = crawl(site.url + "/icon-names", CrawlOptions(max_depth=1))
    gets = {p for m, p, _ in site.hits if m == "GET"}
    assert "/icon-out" not in gets and "/icon-bin" not in gets
    assert "/icon-card-info" in gets  # a card icon on a link is not a state-changing GET
    reasons = {(n["reason"], n["target"].rsplit("/", 1)[-1]) for n in r.not_explored}
    assert ("auth", "icon-out") in reasons and ("irreversible", "icon-bin") in reasons


# --- --retry-rejected --------------------------------------------------------------------------

RETRY = CrawlOptions(allow_mutations=True, retry_rejected=True, max_depth=0)


def _posts_to(r, path):
    return [q for q in r.requests if q["method"] == "POST" and q["path_template"] == path]


def _form_to(r, path):
    found = [f for f in r.forms if urlsplit(f["action"] or "").path == path]
    assert len(found) == 1, f"expected one form that sends to {path}, got {len(found)}"
    return found[0]


def _phones(r, path):
    return [json.loads(q["request_body_sample"])["phone"] for q in _posts_to(r, path)]


def test_retry_rejected_sends_the_form_again_with_the_listed_phone(site):
    r = crawl(site.url + "/retry-phone", RETRY)
    first, again = _posts_to(r, "/api/retry-phone")
    # The rejection stays in the scan (FORM-04 needs it), the retry is a second request.
    assert (first["status"], again["status"]) == (422, 201)
    assert "Phone must be 10 to 15 digits" in first["response_sample"]
    assert _phones(r, "/api/retry-phone") == ["+972500000000", "0501234567"]
    assert again["triggered_by"] == first["triggered_by"]
    form = _form_to(r, "/api/retry-phone")
    assert form["retry"] == {"field": "phone", "value": "0501234567", "status": 201,
                             "request_ids": [again["id"]], "accepted": True}


def test_a_native_form_post_is_not_retried(site):
    # Only fetch/XHR answers are recorded; a native post's 422 page is not, so there is no
    # message to read and the form is sent only once.
    r = crawl(site.url + "/retry-native-phone", RETRY)
    assert [p for m, p, _ in site.hits if m == "POST"] == ["/api/retry-native-phone"]
    assert "retry" not in _form_to(r, "/api/retry-native-phone")


def test_retry_rejected_is_off_by_default(site):
    r = crawl(site.url + "/retry-phone", CrawlOptions(allow_mutations=True, max_depth=0))
    assert [q["status"] for q in _posts_to(r, "/api/retry-phone")] == [422]
    assert "retry" not in _form_to(r, "/api/retry-phone")


def test_retry_rejected_needs_allow_mutations(site):
    crawl(site.url + "/retry-phone", CrawlOptions(retry_rejected=True, max_depth=0))
    assert not [h for h in site.hits if h[0] == "POST"]


def test_retry_rejected_tries_only_once(site):
    r = crawl(site.url + "/retry-always", RETRY)
    assert [q["status"] for q in _posts_to(r, "/api/retry-always")] == [422, 422]
    retry = _form_to(r, "/api/retry-always")["retry"]
    assert retry["accepted"] is False and retry["status"] == 422


@pytest.mark.parametrize("kind", ["text", "two", "wall"])
def test_no_retry_for_a_text_field_two_fields_or_a_401(site, kind):
    # "Name is too short": no listed value for text. "Name and phone": which one is unknown.
    # 401 "Log in to add a phone": a login wall, not bad input.
    r = crawl(site.url + f"/retry-{kind}", RETRY)
    assert len(_posts_to(r, f"/api/retry-{kind}")) == 1
    assert "retry" not in _form_to(r, f"/api/retry-{kind}")


def test_a_retried_form_conforms_to_the_site_map_schema(site):
    from webmcp_forge_scanner.sitemap import build_site_map
    from datetime import datetime, timezone
    r = crawl(site.url + "/retry-phone", RETRY)
    now = datetime.now(timezone.utc)
    doc = build_site_map(r, site_id="fixture", target_url=site.url, opts=RETRY, started_at=now, finished_at=now)
    assert doc["scan"]["options"]["retry_rejected"] is True
    assert validate_doc("site-map", doc) == []


def test_no_retry_when_only_a_read_was_refused_and_the_write_was_accepted(site):
    # GET /api/retry-read-check answers 422 "Phone is invalid", then POST /api/retry-read is 201:
    # the form was accepted, so sending it again would only add a second entry.
    r = crawl(site.url + "/retry-read", RETRY)
    assert [p for m, p, _ in site.hits if m == "POST"] == ["/api/retry-read"]
    assert "retry" not in _form_to(r, "/api/retry-read")


def test_the_retry_result_follows_the_refused_endpoint_not_another_write(site):
    # The retried POST /api/retry-audit is refused again; the log write after it is a 201.
    r = crawl(site.url + "/retry-audit", RETRY)
    retry = _form_to(r, "/api/retry-audit")["retry"]
    assert (retry["status"], retry["accepted"]) == (422, False)


def test_no_retry_when_the_reloaded_form_has_a_card_field(site):
    # The reload for the retry shows a filled card number field: never sent.
    r = crawl(site.url + "/retry-card", RETRY)
    assert [p for m, p, _ in site.hits if m == "POST"] == ["/api/retry-card"]
    assert "retry" not in _form_to(r, "/api/retry-card")


def test_no_retry_when_typing_the_value_moves_the_page(site):
    # Typing 0501234567 makes the page's script move to /retry-elsewhere: never sent from there.
    r = crawl(site.url + "/retry-push", RETRY)
    assert [p for m, p, _ in site.hits if m == "POST"] == ["/api/retry-push"]
    assert "retry" not in _form_to(r, "/api/retry-push")


# --- look before pressing a wordless button (#103) ---------------------------------------------

LOOK = CrawlOptions(allow_mutations=True, max_depth=0)


@pytest.fixture(scope="module")
def looked(serve_site):
    """One --allow-mutations crawl of /look, shared by the tests that only read it."""
    with serve_site() as site:
        return site, crawl(site.url + "/look", LOOK)


def _sent(site, method, path):
    return [p for m, p, _ in site.hits if m == method and urlsplit(p).path == path]


def _look_notes(r, needle):
    """The not_explored entries the look wrote whose detail contains `needle`."""
    return [n for n in r.not_explored
            if "look before pressing" in (n.get("detail") or "") and needle in n["detail"]]


def _by_testid(r, testid):
    return one(r.actions, selector=f'[data-testid="{testid}"]')


def test_a_wordless_button_whose_look_tries_an_order_is_never_pressed(looked):
    site, r = looked
    assert _sent(site, "POST", "/api/look/orders") == []
    [note] = _look_notes(r, "it tried POST /api/look/orders;")
    bare = one(r.actions, id=note["target"])
    assert (bare["text"], bare["risk"], bare["clicked"], note["reason"]) == ("", "irreversible", False, "irreversible")
    tried = one(r.requests, path_template="/api/look/orders")
    assert (tried["not_sent"], tried["status"], tried["triggered_by"]) == (True, 0, f"action:{bare['id']}")


def test_a_wordless_button_whose_look_is_harmless_is_pressed_once(looked):
    site, r = looked
    heart = _by_testid(r, "look-heart")
    assert (heart["risk"], heart["clicked"]) == ("mutating", True)  # golden RISK-09 stays pressable
    assert len(_sent(site, "POST", "/api/look/favorites")) == 1      # the look sent nothing
    favs = [q for q in r.requests if q["path_template"] == "/api/look/favorites"]
    assert [(q["status"], q.get("not_sent", False)) for q in favs] == [(201, False)]  # the look's try is dropped
    assert heart["result"]["request_ids"] == [favs[0]["id"]]


def test_a_wordless_delete_is_never_pressed(looked):
    site, r = looked
    x = _by_testid(r, "look-x")
    assert (x["risk"], x["clicked"]) == ("irreversible", False)
    assert not any(m == "DELETE" for m, _, _ in site.hits)
    assert _look_notes(r, "it tried DELETE /api/look/items/3;")


def test_the_look_sends_no_read_so_a_get_reaches_the_site_once(looked):
    # A site may book with a GET. The look refuses reads too, so the only GET is the real press's.
    site, r = looked
    read = _by_testid(r, "look-read")
    assert (read["risk"], read["clicked"]) == ("mutating", True)
    assert len(_sent(site, "GET", "/api/look/slots")) == 1
    slots = [q for q in r.requests if q["path_template"] == "/api/look/slots"]
    assert len(slots) == 1 and slots[0]["status"] == 200


def test_no_clean_look_no_press_for_a_control_that_is_not_a_plain_button(looked):
    site, r = looked
    span = _by_testid(r, "look-div")
    assert (span["risk"], span["clicked"]) == ("mutating", False)
    assert _sent(site, "POST", "/api/look/div") == []
    [note] = _look_notes(r, "could not run: it is not a plain button")
    assert (note["target"], note["reason"]) == (span["id"], "mutation_not_allowed")


def test_the_look_reads_a_beacon_the_page_tried(looked):
    site, r = looked
    beacon = _by_testid(r, "look-beacon")
    assert (beacon["risk"], beacon["clicked"]) == ("irreversible", False)
    assert _sent(site, "POST", "/api/look/pay-beacon") == []
    assert _look_notes(r, "it tried POST /api/look/pay-beacon;")
    tried = one(r.requests, path_template="/api/look/pay-beacon")  # kept like any refused write
    assert (tried["not_sent"], tried["triggered_by"]) == (True, f"action:{beacon['id']}")


def test_the_real_press_refuses_a_write_the_look_did_not_show(looked):
    # look-two reads a token and only then orders. The look refuses the read, so it never sees the
    # order; the real press does, and the guard on the press refuses it by its path.
    site, r = looked
    two = _by_testid(r, "look-two")
    assert (two["risk"], two["clicked"]) == ("irreversible", True)
    assert len(_sent(site, "GET", "/api/look/token")) == 1
    assert _sent(site, "POST", "/api/look/orders-two") == []
    [note] = _look_notes(r, "the press tried POST /api/look/orders-two")
    assert (note["target"], note["reason"]) == (two["id"], "irreversible")
    refused = one(r.requests, path_template="/api/look/orders-two")
    assert refused["not_sent"] is True and refused["id"] in two["result"]["request_ids"]


def test_a_looked_at_scan_conforms_to_the_site_map_schema(looked):
    from datetime import datetime, timezone
    from webmcp_forge_scanner.sitemap import build_site_map
    site, r = looked
    now = datetime.now(timezone.utc)
    doc = build_site_map(r, site_id="fixture", target_url=site.url, opts=LOOK, started_at=now, finished_at=now)
    assert validate_doc("site-map", doc) == []


def test_without_allow_mutations_there_is_no_look(site):
    r = crawl(site.url + "/look", CrawlOptions(max_depth=0))
    assert [(m, p) for m, p, _ in site.hits if urlsplit(p).path.startswith("/api/look/")] == []
    assert not any(q.get("not_sent") for q in r.requests)
    assert not _look_notes(r, "")
    assert _by_testid(r, "look-heart")["clicked"] is False  # mutation_not_allowed, as before


def test_a_button_that_changed_after_the_looks_reload_is_not_pressed(site):
    r = crawl(site.url + "/look-swap", LOOK)
    assert _sent(site, "POST", "/api/look/swap-favorites") == []
    [note] = _look_notes(r, "changed when the page was loaded again")
    assert note["reason"] == "error"
    assert one(r.actions, id=note["target"])["clicked"] is False


def test_the_guard_on_the_real_press_refuses_an_order_after_the_reload(site):
    r = crawl(site.url + "/look-switch", LOOK)
    assert not any(m == "POST" for m, _, _ in site.hits)  # neither the favorite nor the order
    [note] = _look_notes(r, "the press tried POST /api/look/switch-orders")
    button = one(r.actions, id=note["target"])
    assert (button["risk"], button["clicked"]) == ("irreversible", True)


def test_no_look_and_no_press_while_a_websocket_is_open(site):
    r = crawl(site.url + "/look-ws", LOOK)
    assert _sent(site, "POST", "/api/look/ws-favorites") == []
    [note] = _look_notes(r, "could not run: a WebSocket is open")
    assert _by_testid(r, "look-ws-heart")["clicked"] is False and note["reason"] == "mutation_not_allowed"


def test_the_same_header_button_is_looked_at_once(site):
    r = crawl(site.url + "/look-nav-a", CrawlOptions(allow_mutations=True, max_depth=1))
    assert _sent(site, "POST", "/api/look/nav-orders") == []
    assert len(_sent(site, "GET", "/look-nav-a")) == 2  # the visit, and the look's reload
    assert len(_sent(site, "GET", "/look-nav-b")) == 1  # the same button again: no second look
    notes = _look_notes(r, "it tried POST /api/look/nav-orders;")
    assert len(notes) == 2 and {n["reason"] for n in notes} == {"irreversible"}


def test_the_guarded_press_refuses_a_beacon_sent_as_the_page_unloads(site):
    # A beacon sent while a page unloads does not pass the router, so the guarded press turns the
    # in-page blocker on and reads its log.
    r = crawl(site.url + "/look-unload", LOOK)
    assert len(_sent(site, "GET", "/api/look/token")) == 1  # the real press ran
    assert _sent(site, "POST", "/api/look/pay-unload") == []
    [note] = _look_notes(r, "the press tried POST /api/look/pay-unload")
    button = _by_testid(r, "look-unload")
    assert (button["risk"], button["clicked"], note["target"]) == ("irreversible", True, button["id"])
    assert one(r.requests, path_template="/api/look/pay-unload")["not_sent"] is True


def test_a_logout_the_login_guard_refuses_in_the_guarded_press_makes_the_button_auth(site, monkeypatch):
    # As in a logged-in scan: the guard keeps the login (refuses every log-out request). A property
    # the crawl cannot set back to False (it sets keep_login after the guard is made).
    from webmcp_forge_scanner.crawler import _OriginGuard
    monkeypatch.setattr(_OriginGuard, "keep_login", property(lambda self: True, lambda self, value: None),
                        raising=False)
    r = crawl(site.url + "/look-bye", LOOK)
    assert len(_sent(site, "GET", "/api/look/token")) == 1
    assert _sent(site, "POST", "/api/look/logout") == []
    [note] = _look_notes(r, "the press tried POST /api/look/logout")
    button = _by_testid(r, "look-bye")
    assert (button["risk"], note["reason"]) == ("auth", "auth")


@pytest.mark.parametrize("path, testid, pay, depth", [
    # the scanner reloads the page to close a dialog the press opened: the page closes then
    ("/look-dialog", "look-dialog", "/api/look/pay-dialog", 0),
    # nothing else happens: the page would close on the next page visit
    ("/look-later", "look-later", "/api/look/pay-later", 1),
])
def test_the_pressed_page_is_closed_while_its_beacons_are_still_refused(site, path, testid, pay, depth):
    r = crawl(site.url + path, CrawlOptions(allow_mutations=True, max_depth=depth))
    assert len(_sent(site, "GET", "/api/look/token")) == 1  # the real press ran
    assert _sent(site, "POST", pay) == []
    [note] = _look_notes(r, f"the press tried POST {pay}")
    button = _by_testid(r, testid)
    assert (button["risk"], button["clicked"], note["target"]) == ("irreversible", True, button["id"])
    refused = one(r.requests, path_template=pay)
    assert refused["not_sent"] is True and refused["id"] in button["result"]["request_ids"]


def test_a_page_the_press_moves_to_is_armed_even_after_session_storage_was_cleared(site):
    # /look-clear clears sessionStorage (the blocker's copy) and moves to /look-next, which pays as it
    # closes and closes at once: the guard puts the blocker's "on" tag in every page it serves then.
    r = crawl(site.url + "/look-clear", LOOK)
    assert len(_sent(site, "GET", "/look-next")) == 1  # the press really went there
    assert _sent(site, "POST", "/api/look/pay-next") == []
    assert _by_testid(r, "look-clear")["risk"] == "irreversible"
    assert _look_notes(r, "the press tried POST /api/look/pay-next")


def test_writes_go_off_when_the_pressed_page_cannot_be_closed(site, monkeypatch):
    # A "leave this page?" prompt can stop about:blank from replacing the pressed page; that page
    # stays open and may still write (a timer). As for a dry run that cannot close its page, every
    # write is refused from then on: the next button's POST never reaches the site.
    from webmcp_forge_scanner.crawler import _Crawler
    monkeypatch.setattr(_Crawler, "drop_pressed_page", lambda self: False)
    r = crawl(site.url + "/look-stuck", LOOK)
    assert len(_sent(site, "POST", "/api/look/stuck-favorites")) == 1  # the harmless press itself
    assert _sent(site, "POST", "/api/look/note") == []
    assert any("the pressed page could not be closed" in (n.get("detail") or "") for n in r.not_explored)


def test_never_touch_path_is_not_visited(site):
    r = crawl(site.url, CrawlOptions(max_depth=1, never_touch=("/product",)))
    assert not [p for m, p, _ in site.hits if p.startswith("/product")]
    assert (site.url + "/product/1", "never_touch") in {(n["target"], n["reason"]) for n in r.not_explored}
    assert "/checkout" in {p["route_template"] for p in r.pages}  # the rest is still scanned


def test_form_added_by_a_script_after_load_is_recorded(site):
    r = crawl(site.url + "/late-form", CrawlOptions(max_depth=0))
    late = [f for f in r.forms if [x["name"] for x in f["fields"]] == ["promo_email"]]
    assert len(late) == 1 and late[0]["risk"] == "mutating"
    assert ("POST", "/api/promo/signup") not in [(m, p) for m, p, _ in site.hits]  # same rules as any form


def test_the_wait_for_short_timers_also_runs_after_a_submit(site):
    crawl(site.url + "/late-after-submit", CrawlOptions(max_depth=0))
    # the page sends this 1.5 s after the submit; the crawl must still be there to see it
    assert ("GET", "/late-after-submit?late=1") in [(m, p) for m, p, _ in site.hits]


def test_late_timer_counter_follows_cancellation(page):
    from webmcp_forge_scanner.waits import _LATE_TIMERS_JS
    page.add_init_script(_LATE_TIMERS_JS.replace("__LATE_NAME__", "__n"))
    page.goto("about:blank")
    count = page.evaluate("""() => {
        const out = [];
        const a = setTimeout(() => {}, 1000), b = setTimeout(() => {}, 1000), c = setTimeout(() => {}, 1000);
        setTimeout(() => {}, 60000);  // too long: not counted
        out.push(__n().length);
        clearTimeout(String(a)); clearInterval(b);  // a string id and clearInterval both cancel
        out.push(__n().length);
        clearTimeout(c); clearTimeout(c);
        out.push(__n().length);
        let n = 0; const d = { valueOf() { n++; return 10; } };
        setTimeout(() => {}, d);
        out.push(n);
        // an id object that answers 1 then 2: the same number reaches tracking and the native clear
        let k = 0; const pa = setTimeout(() => {}, 1000), pb = setTimeout(() => {}, 1000);
        const before = __n().length;
        clearTimeout({ valueOf() { return k++ ? pb : pa; } });
        out.push(before - __n().length, k);
        // a string callback keeps its own delay conversion: one call only
        let m = 0; setTimeout("0", { valueOf() { m++; return 10; } });
        out.push(m);
        return out;
    }""")
    assert count == [3, 1, 0, 1, 1, 1, 1]


# --- frame headers (#224) ----------------------------------------------------------------------

def test_each_page_records_its_frame_headers_or_none_seen(site):
    safe = crawl(site.url + "/frame-safe", CrawlOptions(max_pages=1, max_depth=0, settle_timeout_ms=2000))
    [page] = safe.pages
    assert page["frame_policy"] == {"x_frame_options": "SAMEORIGIN",
                                    "frame_ancestors": "'self' https://partner.example"}

    plain = crawl(site.url + "/rescan-csp", CrawlOptions(max_pages=1, max_depth=0, settle_timeout_ms=2000))
    [page] = plain.pages  # a CSP without frame-ancestors is no frame policy
    assert page["frame_policy"] == {"x_frame_options": None, "frame_ancestors": None}


# --- page status and rate limits (#275, #276) --------------------------------------------------

def test_each_page_records_its_http_status(site):
    r = crawl(site.url + "/gone", CrawlOptions(max_pages=1, max_depth=0, settle_timeout_ms=2000))
    [page] = r.pages  # a 404 page is still a page, with its status
    assert page["status"] == 404
    ok = crawl(site.url + "/frame-safe", CrawlOptions(max_pages=1, max_depth=0, settle_timeout_ms=2000))
    assert ok.pages[0]["status"] == 200


def test_a_page_that_answers_429_once_is_loaded_again(site):
    r = crawl(site.url + "/busy-once", CrawlOptions(max_pages=1, max_depth=0, settle_timeout_ms=2000))
    [page] = r.pages
    assert (page["title"], page["status"]) == ("Calm page", 200)
    assert [p for m, p, _ in site.hits if p == "/busy-once"] == ["/busy-once", "/busy-once"]
    assert not any(n["reason"] == "error" for n in r.not_explored)


def test_a_page_that_stays_rate_limited_is_not_recorded(site):
    r = crawl(site.url + "/busy-always", CrawlOptions(max_pages=1, max_depth=0, settle_timeout_ms=2000))
    assert r.pages == []
    assert [p for m, p, _ in site.hits if p == "/busy-always"] == ["/busy-always", "/busy-always"]  # one retry
    [note] = [n for n in r.not_explored if n["reason"] == "error"]
    assert note["detail"] == "rate limited (HTTP 429)"
