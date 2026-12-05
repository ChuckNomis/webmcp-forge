"""#56: rescan.py without a browser: the kind-to-options map, the scope skip, and the in-place merge."""

import copy
import json
from datetime import datetime, timezone

import pytest
from webmcp_forge_schema import EXAMPLES_DIR, validate_doc

from webmcp_forge_scanner.crawler import CrawlResult
from webmcp_forge_scanner.rescan import merge, plan, run_rescans


@pytest.fixture
def site_map():
    return json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))


def _item(kind, **target):
    return {"id": "r1", "kind": kind, "target": target or {"form_id": "f1"}, "reason": "gap",
            "evidence": [{"form_id": "f1"}]}


def test_each_kind_maps_to_fixed_options(site_map):
    page = plan(_item("page", url="/rooms"), site_map, allow_mutations=False, write_scope=False)
    assert page.url == "http://localhost:3003/rooms" and page.opts.inspect_only and not page.opts.allow_mutations
    assert (page.opts.max_pages, page.opts.max_depth, page.opts.only_form) == (1, 0, None)
    form = plan(_item("form"), site_map, allow_mutations=False, write_scope=False)
    assert form.url == "http://localhost:3003/" and form.page_id == "p1"
    assert form.opts.inspect_only and form.opts.fill_dependent and form.opts.only_form == "#contact-form"
    probe = plan(_item("probe_limits"), site_map, allow_mutations=True, write_scope=True)
    assert probe.opts.probe_limits and probe.opts.allow_mutations and not probe.opts.inspect_only
    retry = plan(_item("retry_rejected"), site_map, allow_mutations=True, write_scope=True)
    assert retry.opts.retry_rejected and retry.opts.only_form == "#contact-form" and retry.skip is None


@pytest.mark.parametrize("allow, scope", [(False, True), (True, False), (False, False)])
def test_a_write_kind_without_the_flag_and_write_scope_is_skipped(site_map, allow, scope):
    p = plan(_item("retry_rejected"), site_map, allow_mutations=allow, write_scope=scope)
    assert p.skip and p.skip[0] == "scope"
    assert plan(_item("form"), site_map, allow_mutations=allow, write_scope=scope).skip is None


def test_a_never_touch_target_is_skipped(site_map):
    p = plan(_item("page", url="/admin/users"), site_map, allow_mutations=False, write_scope=False,
             never_touch=("/admin",))
    assert p.skip == ("never_touch", "/admin/users is under a never_touch path of the site record")


def _form_result(site_map, options):
    """What a form rescan of f1 on p1 saw, numbered from 1 like any crawl: the page again, f1 with
    `options` on its first field, another form, and one request the fill made."""
    page = copy.deepcopy(site_map["pages"][0])
    page.update(id="p1", form_ids=["f1", "f2"], action_ids=["a1"], request_ids=["r1"])
    asked = copy.deepcopy(site_map["forms"][0])
    asked["fields"][0]["options"] = options
    asked["fields"][0]["loaded_by_page"] = {"what": "options", "after": ["email"], "request_ids": ["r1"]}
    other = {**copy.deepcopy(site_map["forms"][0]), "id": "f2", "selector": "#other"}
    request = {**copy.deepcopy(site_map["requests"][0]), "id": "r1", "triggered_by": "form:f1"}
    return CrawlResult(pages=[page], forms=[asked, other], requests=[request])


def test_a_form_rescan_replaces_the_form_in_place_and_keeps_its_id(site_map):
    p = plan(_item("form"), site_map, allow_mutations=False, write_scope=False)
    before = len(site_map["forms"])
    detail = merge(site_map, _form_result(site_map, ["a", "b"]), p)
    assert detail == "1 new requests, options 0 -> 2"
    f1 = next(f for f in site_map["forms"] if f["id"] == "f1")
    assert f1["fields"][0]["options"] == ["a", "b"]
    assert f1["fields"][0]["loaded_by_page"]["request_ids"] == ["r6"]  # renumbered after r5
    assert len(site_map["forms"]) == before  # the other form on the page is not added
    added = site_map["requests"][-1]
    assert added["id"] == "r6" and added["triggered_by"] == "form:f1"
    p1 = site_map["pages"][0]
    assert p1["request_ids"][-1] == "r6" and p1["form_ids"] == ["f1"]
    assert validate_doc("site-map", site_map) == []


def test_a_page_rescan_of_a_new_page_adds_it_with_new_ids(site_map):
    page = {**copy.deepcopy(site_map["pages"][0]), "id": "p1", "url": "http://localhost:3003/rooms",
            "route_template": "/rooms", "form_ids": ["f1"], "action_ids": [], "request_ids": []}
    form = {**copy.deepcopy(site_map["forms"][0]), "id": "f1", "page_id": "p1", "selector": "#rooms"}
    p = plan(_item("page", url="/rooms"), site_map, allow_mutations=False, write_scope=False)
    assert merge(site_map, CrawlResult(pages=[page], forms=[form]), p) == "0 new requests, 1 new pages, 1 new forms"
    assert (site_map["pages"][-1]["id"], site_map["pages"][-1]["form_ids"]) == ("p4", ["f4"])
    assert site_map["forms"][-1]["page_id"] == "p4"
    assert validate_doc("site-map", site_map) == []


def test_run_rescans_logs_done_and_skipped_and_the_map_still_validates(site_map):
    items = [_item("form"), {**_item("retry_rejected"), "id": "r2"}]
    seen = []

    def fake_crawl(url, opts):
        seen.append((url, opts.only_form))
        return _form_result(site_map, ["x"])

    at = datetime(2026, 11, 6, 10, 0, tzinfo=timezone.utc)
    log = run_rescans(site_map, items, allow_mutations=False, record=None, run=fake_crawl, now=lambda: at)
    assert seen == [("http://localhost:3003/", "#contact-form")]  # the write kind never ran
    assert [(e["rescan_id"], e["status"]) for e in log] == [("r1", "done"), ("r2", "skipped")]
    assert log[0]["at"] == "2026-11-06T10:00:00Z" and site_map["rescans"] == log
    assert site_map["not_explored"][-1]["reason"] == "scope"
    assert validate_doc("site-map", site_map) == []


def test_a_host_other_than_localhost_needs_write_scope_in_the_record(site_map):
    site_map["scan"]["target_url"] = "https://shop.example/"
    for f in site_map["pages"]:
        f["url"] = f["url"].replace("http://localhost:3003", "https://shop.example")
    calls = []
    run_rescans(site_map, [_item("retry_rejected")], allow_mutations=True, record={"scope": "read"},
                run=lambda u, o: calls.append(u))
    assert calls == [] and site_map["rescans"][0]["status"] == "skipped"


# -- review round 1 (Codex) ----------------------------------------------------------------------

def test_the_sites_own_data_is_never_renumbered(site_map):
    """Only the contract's id fields change: a query like ?room_ids=r1 is what the site sent."""
    result = _form_result(site_map, ["a"])
    result.requests[0]["query"] = {"room_ids": ["r1"], "id": ["f1"]}
    merge(site_map, result, plan(_item("form"), site_map, allow_mutations=False, write_scope=False))
    assert site_map["requests"][-1]["query"] == {"room_ids": ["r1"], "id": ["f1"]}
    assert site_map["requests"][-1]["id"] == "r6"


def test_a_form_rescan_keeps_what_it_did_not_look_at_again(site_map):
    site_map["forms"][0]["probe_messages"] = [{"field": "name", "text": "too short"}]
    site_map["forms"][0]["submitted"] = True
    merge(site_map, _form_result(site_map, ["a"]), plan(_item("form"), site_map, allow_mutations=False,
                                                         write_scope=False))
    f1 = site_map["forms"][0]
    assert f1["probe_messages"] == [{"field": "name", "text": "too short"}] and f1["submitted"] is True
    assert f1["fields"][0]["options"] == ["a"]


def test_a_page_rescan_keeps_the_forms_and_actions_already_learned(site_map):
    before_form = copy.deepcopy(site_map["forms"][0])
    before_action = copy.deepcopy(site_map["actions"][0])
    result = _form_result(site_map, [])  # the look saw f1 again, without the options a fill found
    result.forms[0]["fields"][0]["options"] = []
    result.pages[0]["title"] = "New title"
    result.actions = [{**copy.deepcopy(before_action), "id": "a1", "page_id": "p1", "clicked": False}]
    p = plan(_item("page", url="/"), site_map, allow_mutations=False, write_scope=False)
    assert merge(site_map, result, p) == "1 new requests, 1 new forms"  # only the #other form is new
    assert site_map["forms"][0] == before_form and site_map["actions"][0] == before_action
    assert site_map["pages"][0]["title"] == "New title"
    assert validate_doc("site-map", site_map) == []


def test_a_form_that_is_gone_is_logged_as_skipped_not_done(site_map):
    def no_form(url, opts):
        result = _form_result(site_map, ["a"])
        result.forms = [f for f in result.forms if f["selector"] != "#contact-form"]
        return result

    log = run_rescans(site_map, [_item("form")], allow_mutations=False, record=None, run=no_form)
    assert (log[0]["status"], log[0]["detail"]) == ("skipped", "form #contact-form was not found on its page")


def test_each_log_entry_names_its_list(site_map):
    log = run_rescans(site_map, [_item("form")], allow_mutations=False, record=None, list_sha256="c" * 64,
                      run=lambda u, o: _form_result(site_map, ["a"]))
    assert log[0]["list_sha256"] == "c" * 64
    assert validate_doc("site-map", site_map) == []


@pytest.mark.parametrize("kind", ["page", "form"])
def test_a_rescan_takes_the_frame_headers_the_page_sends_now(site_map, kind):
    # #224: the page was loaded again, so its frame headers are the new ones (also an older map's unchecked page)
    site_map["pages"][0]["frame_policy"] = {"x_frame_options": "SAMEORIGIN", "frame_ancestors": None}
    site_map["pages"][0]["status"] = 404  # #276: the status is the new one too
    result = _form_result(site_map, ["a"])
    result.pages[0]["frame_policy"] = {"x_frame_options": None, "frame_ancestors": None}
    result.pages[0]["status"] = 200
    item = _item("page", url="/") if kind == "page" else _item("form")
    merge(site_map, result, plan(item, site_map, allow_mutations=False, write_scope=False))
    assert site_map["pages"][0]["frame_policy"] == {"x_frame_options": None, "frame_ancestors": None}
    assert site_map["pages"][0]["status"] == 200
    assert validate_doc("site-map", site_map) == []


def test_a_rescan_whose_page_did_not_load_says_why(site_map):
    # #289: the crawler's own reason for the page, not only "did not load"
    busy = CrawlResult(not_explored=[{"target": "http://localhost:3003/", "reason": "error",
                                      "detail": "rate limited (HTTP 429)"}])
    log = run_rescans(site_map, [_item("form")], allow_mutations=False, record=None, run=lambda u, o: busy)
    assert log[0]["status"] == "skipped"
    assert log[0]["detail"] == "the page did not load: rate limited (HTTP 429)"


def test_a_rescan_keeps_the_new_script_hints(site_map):
    """#371 (Codex review): a rescan that loads a lazy chunk adds its hints, once each."""
    old = site_map["bundle_endpoints"][0] if site_map["bundle_endpoints"] else None
    p = plan(_item("page", url="/rooms"), site_map, allow_mutations=False, write_scope=False)
    result = CrawlResult(
        bundle_endpoints=[*([old] if old else []), {"path": "/api/new", "source_url": "http://localhost:3003/c.js"}],
        bundle_templates=[{"path": "/api/thing/{id}", "source_url": "http://localhost:3003/c.js"}],
        bundle_routes=[{"pattern": "rooms/:id", "source_url": "http://localhost:3003/c.js"}])
    before = len(site_map["bundle_endpoints"])
    merge(site_map, result, p)
    assert len(site_map["bundle_endpoints"]) == before + 1
    assert site_map["bundle_templates"][0]["path"] == "/api/thing/{id}"
    assert site_map["bundle_routes"][0]["pattern"] == "rooms/:id"
    assert validate_doc("site-map", site_map) == []


def test_a_form_rescan_drops_a_toolname_the_form_no_longer_has(site_map):
    """#495: the WebMCP attributes are what the form has now; an old toolname is not kept."""
    result = _form_result(site_map, ["a", "b"])  # what the form has now: no WebMCP attributes
    next(f for f in site_map["forms"] if f["id"] == "f1").update(toolname="old_tool", tooldescription="Old", toolautosubmit=True)
    p = plan(_item("form"), site_map, allow_mutations=False, write_scope=False)
    merge(site_map, result, p)
    f1 = next(f for f in site_map["forms"] if f["id"] == "f1")
    assert not {"toolname", "tooldescription", "toolautosubmit"} & f1.keys()
