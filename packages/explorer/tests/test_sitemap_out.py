"""build_site_map: recorder output (shaped like Recorder.steps()/requests()/pages()) into a site map."""
import copy
import json

import pytest
from webmcp_forge_schema import EXAMPLES_DIR, validate_doc

from webmcp_forge_explorer.sitemap_out import build_site_map

META = {"site_id": "shop", "target_url": "http://127.0.0.1:9/", "model": "m1",
        "limits": {"max_writes": 30}, "permission": None, "stop_reason": "done",
        "pages": [{"id": "p1", "url": "http://127.0.0.1:9/shop.html"},
                  {"id": "p2", "url": "http://127.0.0.1:9/thanks.html"}]}
BOOKER = "http://localhost:3003/"   # the restful-booker example's site: a seed must be on the run's site


def _req(i, method, path, trig, role, **extra):
    return {"id": i, "method": method, "url": "http://127.0.0.1:9" + path, "path_template": path,
            "query": {}, "request_headers": {}, "content_type": None, "request_body_sample": None,
            "status": 200, "response_sample": None, "inferred_schema": {"request": None, "response": None},
            "triggered_by": trig, "auth_required": False, "role": role, **extra}


def recorded():
    steps = [
        {"id": "s1", "page_id": "p1", "kind": "select", "css_selector": "select#q", "label": "",
         "value": "2", "request_ids": ["r1"], "navigated_to": None},
        {"id": "s2", "page_id": "p1", "kind": "click", "css_selector": "button.send", "label": "Send",
         "value": "", "request_ids": ["r2", "r3"], "navigated_to": "http://127.0.0.1:9/thanks.html"},
    ]
    requests = [
        _req("r1", "GET", "/api/price", "step:s1", "read"),
        _req("r2", "POST", "/api/order", "step:s2", "write"),
        _req("r3", "POST", "/charge", "step:s2", "blocked", not_sent=True,
             blocked_reason="payment host", blocked_how="request", status=0),
        _req("r4", "GET", "/api/status", "page_load:p1", "background"),
    ]
    flows = [{"id": "fl1", "name": "order", "why": "Orders", "task": "t1", "start_page": "p1",
              "steps": ["s1", "s2"], "request_ids": ["r1", "r2", "r3"], "outcome": "stopped_at_payment",
              "stopped_by": "blocked pay.example", "tool": {
                  "name": "order", "type": "api_call", "consequential": True, "description": "d",
                  "inputs": {"quantity": "s1"}, "fixed": ["s2"], "available_on": ["/shop.html"]}}]
    return steps, flows, requests


def test_new_site_map_validates():
    steps, flows, requests = recorded()
    doc = build_site_map(None, steps, flows, requests, META)
    assert validate_doc("site-map", doc) == []
    assert doc["scan"]["site_id"] == "shop" and doc["scan"]["explorer"]["model"] == "m1"
    assert [p["url"] for p in doc["pages"]] == [p["url"] for p in META["pages"]]
    assert [r["id"] for r in doc["requests"]] == ["r1", "r2", "r3", "r4"]
    assert doc["requests"][2]["role"] == "blocked"


def test_new_site_map_needs_site_id_and_target_url():
    with pytest.raises(ValueError):
        build_site_map(None, [], [], [], {"site_id": "x"})


def test_merge_keeps_seed_and_renumbers_without_collisions():
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    before = copy.deepcopy(seed)
    steps, flows, requests = recorded()
    meta = {**META, "target_url": BOOKER, "pages": [{"id": "p1", "url": "http://localhost:3003/new"},
                              {"id": "p2", "url": "http://localhost:3003/"}]}  # p2 = a seed page
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert seed == before                                   # the input is not changed
    assert validate_doc("site-map", doc) == []
    n = len(seed["requests"])
    assert doc["requests"][:n] == seed["requests"]
    # Seed pages: every field except request_ids is untouched (a re-used page gets the explorer's
    # requests appended), and the seed's own request ids stay first.
    no_ids = lambda p: {k: v for k, v in p.items() if k != "request_ids"}
    for old, merged in zip(seed["pages"], doc["pages"]):
        assert no_ids(merged) == no_ids(old)
        assert merged["request_ids"][:len(old["request_ids"])] == old["request_ids"]
    ids = [r["id"] for r in doc["requests"]]
    assert len(ids) == len(set(ids)) == n + 4
    new = {r["path_template"]: r for r in doc["requests"][n:]}
    # step -> request links and request -> step triggers agree after renumbering
    order_step = next(s for s in doc["steps"] if s["css_selector"] == "button.send")
    assert order_step["request_ids"] == [new["/api/order"]["id"], new["/charge"]["id"]]
    assert new["/api/order"]["triggered_by"] == "step:" + order_step["id"]
    assert doc["flows"][0]["request_ids"] == [new["/api/price"]["id"], new["/api/order"]["id"], new["/charge"]["id"]]
    assert doc["flows"][0]["steps"] == [s["id"] for s in doc["steps"]]
    assert doc["flows"][0]["tool"]["inputs"] == {"quantity": doc["steps"][0]["id"]}
    assert doc["flows"][0]["tool"]["fixed"] == [order_step["id"]]
    # pages: p1 is new (after the seed's max), p2 re-uses the seed page with the same url
    seed_p1 = next(p for p in seed["pages"] if p["url"] == "http://localhost:3003/")
    assert new["/api/status"]["triggered_by"] == "page_load:" + doc["steps"][0]["page_id"]
    assert doc["steps"][0]["page_id"] not in {p["id"] for p in seed["pages"]}
    assert order_step["navigated_to"] == "http://127.0.0.1:9/thanks.html"
    assert seed_p1["id"] in {p["id"] for p in doc["pages"]}
    assert doc["scan"]["explorer"]["stop_reason"] == "done"


def test_merge_keeps_a_seed_forms_submit_request_ids_pointing_at_the_same_requests():
    """The scanner's `submit_request_ids` name seed requests. The merge never renumbers a seed
    request (the explorer's own come after the highest), so the ids still name the same ones."""
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    form = seed["forms"][0]
    sent = seed["requests"][-1]
    form["submit_request_ids"] = [sent["id"]]
    seed["forms"][1]["submit_request_ids"] = []
    assert validate_doc("site-map", seed) == []
    steps, flows, requests = recorded()
    meta = {**META, "target_url": BOOKER, "pages": [{"id": "p1", "url": "http://localhost:3003/new"}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    by_id = {r["id"]: r for r in doc["requests"]}
    [merged] = doc["forms"][0]["submit_request_ids"]
    assert by_id[merged] == sent
    assert doc["forms"][1]["submit_request_ids"] == []
    assert sum(r["id"] == merged for r in doc["requests"]) == 1


def test_merge_keeps_the_openers_of_a_seed_forms_fields():
    """#231: a scanner field in a closed section keeps its opener keys through the merge."""
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    seed["forms"][0]["fields"][0].update(opener_selector="summary.price", opener_css_selector="summary.price",
                                         outer_opener_selectors=["summary.more"])
    assert validate_doc("site-map", seed) == []
    steps, flows, requests = recorded()
    meta = {**META, "target_url": BOOKER, "pages": [{"id": "p1", "url": "http://localhost:3003/new"}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    assert doc["forms"][0]["fields"][0]["outer_opener_selectors"] == ["summary.more"]
    assert doc["forms"][0]["fields"][0]["opener_css_selector"] == "summary.price"


def test_merge_twice_keeps_ids_unique():
    steps, flows, requests = recorded()
    once = build_site_map(None, steps, flows, requests, META)
    twice = build_site_map(once, steps, flows, requests, META)
    assert validate_doc("site-map", twice) == []
    for key in ("requests", "steps", "flows", "pages"):
        ids = [i["id"] for i in twice[key]]
        assert len(ids) == len(set(ids)), key
    assert len(twice["flows"]) == 2 and twice["flows"][1]["id"] == "fl2"


def test_meta_without_optional_parts_still_validates():
    doc = build_site_map(None, [], [], [], {"site_id": "x", "target_url": "http://localhost/"})
    assert validate_doc("site-map", doc) == []
    assert "steps" not in doc and "flows" not in doc


# -- finding 7: every explorer request is indexed on the page it happened on ------------------
def test_requests_are_indexed_to_the_page_they_happened_on():
    steps, flows, requests = recorded()
    doc = build_site_map(None, steps, flows, requests, META)
    p1 = next(p for p in doc["pages"] if p["id"] == "p1")
    assert p1["request_ids"] == ["r1", "r2", "r3", "r4"]       # step requests and page_load alike


def test_reused_seed_page_gets_the_explorer_requests_appended():
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    seed_page = next(p for p in seed["pages"] if p["url"] == "http://localhost:3003/")
    steps, flows, requests = recorded()
    meta = {**META, "target_url": BOOKER,
            "pages": [{"id": "p1", "url": "http://localhost:3003/"}]}   # p1 = a seed page
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    page = next(p for p in doc["pages"] if p["id"] == seed_page["id"])
    n = len(seed["requests"])
    new_ids = [r["id"] for r in doc["requests"][n:]]
    assert page["request_ids"] == seed_page["request_ids"] + new_ids
    # every other field of the seed page is untouched
    assert {k: v for k, v in page.items() if k != "request_ids"} == \
        {k: v for k, v in seed_page.items() if k != "request_ids"}


# -- finding 5: caller-supplied URLs are redacted ---------------------------------------------
def test_caller_supplied_urls_are_redacted():
    secret_url = "https://alice:SECRET_PASSWORD@shop.test/reset/a8Fk2LmQ9xZ7pW3nB6vR1tY?token=abc123"
    meta = {**META, "target_url": secret_url,
            "permission": {"site": secret_url, "approved_by": "Dana", "date": "2026-10-22"},
            "pages": [{"id": "p1", "url": secret_url}]}
    steps, flows, requests = recorded()
    steps[1]["navigated_to"] = secret_url
    requests[0]["url"] = secret_url
    doc = build_site_map(None, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    text = json.dumps(doc)
    for secret in ("SECRET_PASSWORD", "alice", "a8Fk2LmQ9xZ7pW3nB6vR1tY", "abc123"):
        assert secret not in text, secret
    assert doc["scan"]["target_url"].startswith("https://shop.test/reset/{token}")
    assert doc["scan"]["explorer"]["permission"]["approved_by"] == "Dana"


def test_a_redirect_block_row_validates():
    """blocked_how "redirect": a redirect hop to a payment host (Chrome's resolver rules stop it)."""
    steps, flows, requests = recorded()
    requests[2] = {**requests[2], "blocked_how": "redirect"}
    requests[2].pop("not_sent")
    doc = build_site_map(None, steps, flows, requests, META)
    assert validate_doc("site-map", doc) == []


def test_seeded_map_gets_the_explorers_times_not_the_seeds():
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    seed["scan"]["started_at"], seed["scan"]["finished_at"] = "2026-10-23T12:46:52Z", "2026-10-23T12:50:00Z"
    steps, flows, requests = recorded()
    meta = {**META, "target_url": BOOKER, "started_at": "2026-10-23T14:04:00Z",
            "finished_at": "2026-10-23T14:30:00Z"}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert doc["scan"]["started_at"] == "2026-10-23T14:04:00Z"
    assert doc["scan"]["finished_at"] == "2026-10-23T14:30:00Z"
    assert doc["scan"]["limits"] == seed["scan"]["limits"]      # other seed scan fields stay
    assert validate_doc("site-map", doc) == []


def test_seeded_map_gets_the_explorers_site_id_and_target_url():
    """webmcp-forge-explore --site-id board-explore --seed out/board-dry/site-map.json: the merged map is
    the explorer's (the agent then writes its draft under board-explore), not the seed's."""
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    seed["scan"]["site_id"], seed["scan"]["target_url"] = "board-dry", "http://localhost:3003/"
    steps, flows, requests = recorded()
    meta = {**META, "site_id": "board-explore",
            "target_url": "http://localhost:3003/start?token=abc123"}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    assert doc["scan"]["site_id"] == "board-explore"
    assert doc["scan"]["target_url"].startswith("http://localhost:3003/start")
    assert "abc123" not in doc["scan"]["target_url"]                  # redacted like any URL
    assert doc["scan"]["limits"] == seed["scan"]["limits"]          # the seed's crawl limits stay
    assert doc["scan"]["scanner_version"] == seed["scan"]["scanner_version"]
    assert seed["scan"]["site_id"] == "board-dry"                      # the input is not changed


@pytest.mark.parametrize("target", ["http://127.0.0.1:9/", "https://localhost:3003/",
                                    "http://localhost:3004/", "http://evil.test/"])
def test_a_seed_from_another_site_is_refused(target):
    """The merged map takes the run's target_url: a seed from another origin would have its pages,
    forms and requests silently rebound to that site."""
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    steps, flows, requests = recorded()
    with pytest.raises(ValueError, match="seed"):
        build_site_map(seed, steps, flows, requests, {**META, "target_url": target})


@pytest.mark.parametrize("target", ["http://localhost:3003/start?x=1", "http://LOCALHOST:3003",
                                    "http://www.localhost:3003/"])
def test_a_seed_from_the_same_site_is_merged(target):
    """Same scheme, host (www. ignored, like the guard) and effective port."""
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    steps, flows, requests = recorded()
    doc = build_site_map(seed, steps, flows, requests, {**META, "target_url": target})
    assert validate_doc("site-map", doc) == []


def test_seeded_map_without_site_id_in_meta_keeps_the_seeds():
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    doc = build_site_map(seed, [], [], [], {"pages": []})
    assert doc["scan"]["site_id"] == seed["scan"]["site_id"]
    assert doc["scan"]["target_url"] == seed["scan"]["target_url"]


def test_seeded_map_without_times_in_meta_uses_now_not_the_seeds():
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    steps, flows, requests = recorded()
    doc = build_site_map(seed, steps, flows, requests, {**META, "target_url": BOOKER})
    assert doc["scan"]["started_at"] != seed["scan"]["started_at"]
    assert doc["scan"]["finished_at"] != seed["scan"]["finished_at"]
    assert validate_doc("site-map", doc) == []


def test_unseeded_map_keeps_its_times():
    steps, flows, requests = recorded()
    meta = {**META, "started_at": "2026-10-23T14:04:00Z", "finished_at": "2026-10-23T14:30:00Z"}
    doc = build_site_map(None, steps, flows, requests, meta)
    assert (doc["scan"]["started_at"], doc["scan"]["finished_at"]) == ("2026-10-23T14:04:00Z", "2026-10-23T14:30:00Z")


# -- one page per route: a URL with a new query or a new {id}-{slug} re-uses the route's page --
def _seed_with(*urls):
    return build_site_map(None, [], [], [], {**META, "pages": [
        {"id": f"p{n}", "url": u} for n, u in enumerate(urls, 1)]})


def test_a_page_with_a_seed_route_reuses_that_seed_page():
    seed = _seed_with("http://127.0.0.1:9/login", "http://127.0.0.1:9/thanks.html")
    steps, flows, requests = recorded()
    meta = {**META, "pages": [{"id": "p1", "url": "http://127.0.0.1:9/login?next=%2Fapp%2Fbilling"},
                              {"id": "p2", "url": "http://127.0.0.1:9/thanks.html"}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    assert [p["id"] for p in doc["pages"]] == ["p1", "p2"]       # no new page
    login = doc["pages"][0]
    assert login["url"] == "http://127.0.0.1:9/login"            # the seed page is kept as it was
    assert {s["page_id"] for s in doc["steps"]} == {"p1"}
    assert doc["flows"][0]["start_page"] == "p1"
    assert login["request_ids"] == ["r1", "r2", "r3", "r4"]


def test_a_same_path_search_joins_the_page_but_the_step_keeps_its_query():
    """A GET form to the same path (/ -> /?s=admin&job_region=dan) is one page by route; the
    query lives on in the submit step's navigated_to (what a later agent turns into a tool)."""
    seed = _seed_with("http://127.0.0.1:9/")
    steps, flows, requests = recorded()
    steps[1]["navigated_to"] = "http://127.0.0.1:9/?s=admin&job_region=dan"
    meta = {**META, "pages": [{"id": "p1", "url": "http://127.0.0.1:9/"},
                              {"id": "p2", "url": "http://127.0.0.1:9/?s=admin&job_region=dan"}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    assert [p["url"] for p in doc["pages"]] == ["http://127.0.0.1:9/"]
    assert doc["steps"][1]["navigated_to"] == "http://127.0.0.1:9/?s=admin&job_region=dan"


def test_two_hebrew_pages_are_two_pages():
    """jobs.example.com: /מעט-עלינו/ (about) and /הרשמה-לרשימת-דיוור/ (register), percent-encoded.
    A Hebrew slug is a word, not an {id}, so they are not one route."""
    about = "https://jobs.example.com/%d7%9e%d7%a2%d7%98-%d7%a2%d7%9c%d7%99%d7%a0%d7%95/"
    register = ("https://jobs.example.com/%d7%94%d7%a8%d7%a9%d7%9e%d7%94-%d7%9c%d7%a8%d7%a9%d7%99%d7%9e%d7%aa"
                "-%d7%93%d7%99%d7%95%d7%95%d7%a8/")
    seed = build_site_map(None, [], [], [], {**META, "target_url": "https://jobs.example.com/",
                                             "pages": [{"id": "p1", "url": "https://jobs.example.com/"},
                                                       {"id": "p2", "url": about}]})
    seed["pages"][1]["route_template"] = "/{id}/"   # as an older scanner wrote it: still no merge
    steps, flows, requests = recorded()
    meta = {**META, "target_url": "https://jobs.example.com/",
            "pages": [{"id": "p1", "url": register}, {"id": "p2", "url": about}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    assert [p["url"] for p in doc["pages"]] == ["https://jobs.example.com/", about, register]
    assert doc["steps"][0]["page_id"] == "p3" and doc["flows"][0]["start_page"] == "p3"


def test_the_explorers_own_pages_with_one_route_are_one_page():
    steps, flows, requests = recorded()
    requests.append(_req("r5", "GET", "/api/doc", "page_load:p2", "read"))
    meta = {**META, "pages": [{"id": "p1", "url": "http://127.0.0.1:9/docs/1-getting-started"},
                              {"id": "p2", "url": "http://127.0.0.1:9/docs/7-api-keys"}]}
    doc = build_site_map(None, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    assert [(p["id"], p["route_template"]) for p in doc["pages"]] == [("p1", "/docs/{id}-{slug}")]
    assert doc["pages"][0]["url"] == "http://127.0.0.1:9/docs/1-getting-started"   # the first URL
    r5 = next(r for r in doc["requests"] if r["path_template"] == "/api/doc")
    assert r5["triggered_by"] == "page_load:p1"
    assert r5["id"] in doc["pages"][0]["request_ids"]


def test_an_exact_url_wins_over_a_route_and_another_site_is_another_page():
    # An older merged map can hold two pages with one route; the exact URL picks between them.
    seed = _seed_with("http://127.0.0.1:9/login", "http://127.0.0.1:9/thanks.html")
    seed["pages"].append({**seed["pages"][0], "id": "p3", "url": "http://127.0.0.1:9/login?next=x"})
    steps, flows, requests = recorded()
    meta = {**META, "pages": [{"id": "p1", "url": "http://127.0.0.1:9/login?next=x"},
                              {"id": "p2", "url": "http://127.0.0.2:9/login"}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    assert doc["steps"][0]["page_id"] == "p3"
    assert [(p["id"], p["url"]) for p in doc["pages"][3:]] == [("p4", "http://127.0.0.2:9/login")]


def test_a_hidden_token_in_the_path_still_finds_the_scanners_route():
    # The scanner templates the raw URL (/docs/<uuid> -> /docs/{id}); the recorder hands in a
    # redacted URL (/docs/{token}). Same page.
    uuid = "550e8400-e29b-41d4-a716-446655440000"
    seed = _seed_with("http://127.0.0.1:9/docs/" + uuid, "http://127.0.0.1:9/thanks.html")
    seed["pages"][0]["url"] = "http://127.0.0.1:9/docs/" + uuid     # as the scanner wrote it
    seed["pages"][0]["route_template"] = "/docs/{id}"
    steps, flows, requests = recorded()
    meta = {**META, "pages": [{"id": "p1", "url": "http://127.0.0.1:9/docs/{token}?tab=2"},
                              {"id": "p2", "url": "http://127.0.0.1:9/thanks.html"}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert [p["id"] for p in doc["pages"]] == ["p1", "p2"]


@pytest.mark.parametrize("other, same", [("https://shop.test:443/login?x=1", True),
                                         ("https://shop.test:8443/login", False),
                                         ("http://shop.test/login", False),
                                         ("https://SHOP.test/login?y", True)])
def test_the_site_is_scheme_host_and_effective_port(other, same):
    seed = _seed_with("https://shop.test/login")
    steps, flows, requests = recorded()
    meta = {**META, "pages": [{"id": "p1", "url": other}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert (len(doc["pages"]) == 1) is same


def test_permission_projection_drops_contact():
    from webmcp_forge_explorer.sitemap_out import KEPT_PERMISSION
    assert "contact" not in KEPT_PERMISSION and "never_touch" in KEPT_PERMISSION
    assert "read_posts" in KEPT_PERMISSION   # the drafter's validator reads it (site_read_posts)


def test_a_new_page_keeps_the_frame_headers_the_explorer_saw():
    # #278: an explorer-only run gets frame_policy too; a seed page keeps what the scanner wrote
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    steps, flows, requests = recorded()
    policy = {"x_frame_options": "DENY", "frame_ancestors": None}
    meta = {**META, "target_url": BOOKER, "pages": [
        {"id": "p1", "url": "http://localhost:3003/new", "frame_policy": policy},
        {"id": "p2", "url": "http://localhost:3003/", "frame_policy": policy}]}
    doc = build_site_map(seed, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    pages = {p["url"]: p for p in doc["pages"]}
    assert pages["http://localhost:3003/new"]["frame_policy"] == policy
    old = next(p for p in seed["pages"] if p["url"] == "http://localhost:3003/")
    assert pages["http://localhost:3003/"].get("frame_policy") == old.get("frame_policy")


def test_a_folded_explorer_page_keeps_the_checked_answer_and_its_status():
    # #278: /cart?tab=a (seen only by pushState, no answer) and /cart?tab=b (a real 429 answer) fold
    # into one page; it keeps the checked answer, and its status lets the review leave it out
    steps, flows, requests = recorded()
    seen = {"x_frame_options": None, "frame_ancestors": None}
    meta = {**META, "pages": [{"id": "p1", "url": "http://127.0.0.1:9/cart?tab=a"},
                              {"id": "p2", "url": "http://127.0.0.1:9/cart?tab=b", "frame_policy": seen, "status": 429}]}
    doc = build_site_map(None, steps, flows, requests, meta)
    assert validate_doc("site-map", doc) == []
    [cart] = [p for p in doc["pages"] if "/cart" in p["url"]]
    assert (cart["frame_policy"], cart["status"]) == (seen, 429)
