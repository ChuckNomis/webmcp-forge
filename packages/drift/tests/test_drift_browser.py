"""The drift check against a tiny local site, in a real Chromium, with the real loader.

The story of the main test: a site has a newsletter form, a small code checker and two read endpoints. The check
passes. Then the "redesign": the form's id changes. The check runs again and reports that tool as broken, by name,
with the selector and how many elements it matched. The whole time, the site never receives a POST.
"""
from __future__ import annotations

import json
import subprocess
import sys

import pytest
from drift_support import (SITE_ID, Site, bridge_tool, dom_tool, form_tool, get_tool, make_input, manifest_of, post_tool)
from webmcp_forge_drift.browser import PageView
from webmcp_forge_drift.check import run_check
from webmcp_forge_drift.report import BROKEN, NOT_CHECKED, OK, Report
from webmcp_forge_drift.sources import Loaded

pytestmark = pytest.mark.browser

HOME = """<!doctype html><html><head><title>Dish Bar</title></head><body>
<h1>Dish Bar</h1>
<form id="newsletter" action="/api/newsletter" method="post"><input name="email" id="email"><button>Join</button></form>
<input id="code"><button id="check" type="button">Check</button><div id="result"></div>
</body></html>"""

MENU = """<!doctype html><html><body><ul class="dishes"><li>Pizza</li><li>Soup</li></ul></body></html>"""

TOOLS = [
    get_tool("get_faq", "/api/faq"),
    get_tool("get_dish", "/api/dish", query={"id": "{{id}}"}, required=["id"], properties={"id": {"type": "integer"}}),
    post_tool("join_waitlist", "/api/waitlist"),
    form_tool("subscribe", "#newsletter", {"email": "#email"}),
    dom_tool("check_code", [{"op": "fill", "selector": "#code", "value": "{{code}}"}, {"op": "click", "selector": "#check"},
                            {"op": "extract", "selector": "#result"}], properties={"code": {"type": "string"}}),
    get_tool("list_dishes", "/api/dishes", available_on=["/menu"]),
    dom_tool("read_dishes", [{"op": "extract", "selector": ".dishes li"}], available_on=["/menu"]),
]


@pytest.fixture
def dish_bar(site: Site) -> Site:
    site.pages["/"] = HOME
    site.pages["/menu"] = MENU
    site.api["/api/faq"] = (200, "application/json", '{"faq": []}')
    site.api["/api/dish"] = (200, "application/json", '{"id": 1}')
    site.api["/api/dishes"] = (200, "application/json", '["pizza", "soup"]')
    return site


def by_name(report: Report) -> dict:
    return {tool.name: tool for tool in report.tools}


def run(drift_browser, site: Site, tools=TOOLS, **kw) -> Report:
    return run_check(make_input(site, tools, **kw), browser=drift_browser)


def test_a_healthy_site_passes_and_the_site_never_sees_a_write(drift_browser, dish_bar):
    report = run(drift_browser, dish_bar, samples={"get_dish": {"id": 1}})
    tools = by_name(report)

    assert report.result == "ok" and report.exit_code == 0, report.to_text()
    assert tools["get_faq"].status == OK and tools["get_faq"].how == "called"
    assert tools["get_dish"].status == OK and "saved sample" in tools["get_dish"].reason
    assert tools["subscribe"].status == OK and tools["subscribe"].how == "selectors"
    assert tools["check_code"].status == OK and "not looked at" in tools["check_code"].reason   # the extract comes after a click
    assert tools["list_dishes"].status == OK and tools["read_dishes"].status == OK
    assert tools["join_waitlist"].status == NOT_CHECKED and "never called" in tools["join_waitlist"].reason
    assert dish_bar.gets("/api/faq") == 1 and dish_bar.gets("/api/dish") == 1       # each read tool was called exactly once
    assert dish_bar.writes() == []
    assert not any("/api/waitlist" in path or "/api/newsletter" in path for _, path in dish_bar.hits)


def test_a_redesign_that_changes_a_selector_is_reported_by_name(drift_browser, dish_bar):
    assert run(drift_browser, dish_bar).result == "ok"

    dish_bar.pages["/"] = HOME.replace('id="newsletter"', 'id="signup"').replace('id="check"', 'id="go"')
    report = run(drift_browser, dish_bar)
    tools = by_name(report)

    assert report.result == "drift" and report.exit_code == 1
    assert tools["subscribe"].status == BROKEN
    assert "matches 0 elements" in tools["subscribe"].reason
    selector_check = next(c for c in tools["subscribe"].checks if c.kind == "selector" and c.status == BROKEN)
    assert selector_check.selector == "#newsletter" and selector_check.matches == 0
    assert tools["check_code"].status == BROKEN and "step 2 (click)" in tools["check_code"].reason
    assert tools["get_faq"].status == OK                           # what did not change is still fine
    assert dish_bar.writes() == []
    text = report.to_text()
    assert "BROKEN (2)" in text and "subscribe" in text and "check_code" in text


def test_a_selector_that_matches_two_elements_is_broken(drift_browser, dish_bar):
    dish_bar.pages["/"] = HOME.replace("<h1>", '<form id="newsletter"></form><h1>')
    tools = by_name(run(drift_browser, dish_bar))

    assert tools["subscribe"].status == BROKEN and "matches 2 elements" in tools["subscribe"].reason


def test_a_form_selector_that_matches_something_that_is_not_a_form_is_broken(drift_browser, dish_bar):
    dish_bar.pages["/"] = HOME.replace('<form id="newsletter"', '<div id="newsletter"').replace("</form>", "</div>")
    tools = by_name(run(drift_browser, dish_bar))

    assert tools["subscribe"].status == BROKEN and "not a form" in tools["subscribe"].reason
    assert not any(c.kind == "selector" and c.status == BROKEN and c.selector == "#email" for c in tools["subscribe"].checks)   # one cause, one finding


def test_a_read_endpoint_that_stopped_answering_is_broken(drift_browser, dish_bar):
    del dish_bar.api["/api/faq"]
    tools = by_name(run(drift_browser, dish_bar))

    assert tools["get_faq"].status == BROKEN and "HTTP 404" in tools["get_faq"].reason


def test_a_tool_that_needs_input_and_has_no_sample_is_not_called(drift_browser, dish_bar):
    tools = by_name(run(drift_browser, dish_bar))     # no sample for get_dish

    assert tools["get_dish"].status == NOT_CHECKED
    assert tools["get_dish"].reason.startswith("not called (no sample)")
    assert dish_bar.gets("/api/dish") == 0


def test_a_sample_the_tool_no_longer_accepts_is_broken(drift_browser, dish_bar):
    tools = by_name(run(drift_browser, dish_bar, samples={"get_dish": {"id": "one"}}))

    assert tools["get_dish"].status == BROKEN and "sample" in tools["get_dish"].reason
    assert dish_bar.gets("/api/dish") == 0


def test_nothing_that_writes_is_ever_called_even_when_the_drift_file_has_a_sample_for_it(drift_browser, dish_bar, monkeypatch):
    """A POST tool, a GET the manifest marks consequential, a GET that needs approval, a form, a bridge tool: none runs."""
    called: list[str] = []
    real_call = PageView.call
    monkeypatch.setattr(PageView, "call", lambda self, name, *rest, **more: (called.append(name), real_call(self, name, *rest, **more))[1])
    tools = [
        post_tool("join_waitlist", "/api/waitlist"),
        get_tool("close_account", "/api/account/close", consequential=True),
        get_tool("clear_cart", "/api/cart/clear", requires_end_user_approval=True),
        form_tool("subscribe", "#newsletter", {"email": "#email"}),
        bridge_tool("pay", "pay"),
        get_tool("get_faq", "/api/faq"),
    ]
    samples = {"join_waitlist": {}, "close_account": {}, "clear_cart": {}, "subscribe": {"email": "a@b.co"}, "pay": {}}
    report = run(drift_browser, dish_bar, tools, samples=samples)
    by = by_name(report)

    assert called == ["get_faq"]                                  # the page was asked to run exactly one tool
    assert [name for name, tool in by.items() if tool.how == "called"] == ["get_faq"]
    assert all(by[name].status in (NOT_CHECKED, OK) for name in samples)
    assert dish_bar.writes() == []
    seen = {path for _, path in dish_bar.hits}
    assert seen.isdisjoint({"/api/waitlist", "/api/account/close", "/api/cart/clear", "/api/newsletter"})
    assert any("sample for join_waitlist is not used" in note for note in report.notes)


def test_a_get_whose_address_says_delete_is_not_called(drift_browser, dish_bar):
    """The manifest calls it a plain read and the loader trusts a GET, but the address says delete: the check does not."""
    dish_bar.api["/api/cart/delete-all"] = (200, "application/json", "{}")
    dish_bar.api["/api/logout"] = (200, "application/json", "{}")
    report = run(drift_browser, dish_bar, [get_tool("empty_cart", "/api/cart/delete-all"), get_tool("leave", "/api/logout")])

    for name in ("empty_cart", "leave"):
        assert by_name(report)[name].status == NOT_CHECKED
        assert "may delete, cancel or log out" in by_name(report)[name].reason
    assert dish_bar.gets("/api/cart/delete-all") == 0 and dish_bar.gets("/api/logout") == 0


def test_the_browser_refuses_to_send_a_write_even_if_the_page_tries(drift_browser, dish_bar):
    """The page's own script posts when it loads (an analytics call, say). The site must not receive it."""
    dish_bar.pages["/"] = HOME.replace("</body>", "<script>fetch('/api/track', {method: 'POST', body: 'x'}); "
                                       "navigator.sendBeacon('/api/beacon', 'x');</script></body>")
    report = run(drift_browser, dish_bar, [get_tool("get_faq", "/api/faq")])

    assert dish_bar.writes() == []
    assert any(item.startswith("POST") and item.endswith("/api/track") for item in report.blocked_requests)
    assert any(item.endswith("/api/beacon") for item in report.blocked_requests)
    assert by_name(report)["get_faq"].status == OK                 # a blocked analytics call is not a broken tool


def test_a_write_the_page_sends_while_it_is_closed_never_reaches_the_site(drift_browser, dish_bar):
    """Analytics often send on `pagehide`, when Playwright's network guard cannot see the request any more."""
    leave = ("<script>addEventListener('pagehide', () => { navigator.sendBeacon('/collect', 'x'); "
             "fetch('/api/leave', {method: 'POST', body: 'x', keepalive: true}); });</script></body>")
    dish_bar.pages["/"] = HOME.replace("</body>", leave)
    dish_bar.pages["/menu"] = MENU.replace("</body>", leave)
    report = run(drift_browser, dish_bar, [get_tool("get_faq", "/api/faq"), get_tool("list_dishes", "/api/dishes", available_on=["/menu"])])

    assert [tool.status for tool in report.tools] == [OK, OK]
    assert dish_bar.writes() == [], dish_bar.writes()
    assert any("/collect" in item for item in report.blocked_requests), report.blocked_requests


def test_a_page_that_redirects_to_a_login_is_not_checked_and_one_that_moved_is_broken(drift_browser, dish_bar):
    dish_bar.pages["/login"] = "<h1>Sign in</h1>"
    dish_bar.pages["/new-menu"] = MENU
    dish_bar.redirects["/account"] = "/login"
    dish_bar.redirects["/menu"] = "/new-menu"
    tools = [get_tool("list_orders", "/api/orders", available_on=["/account"]),
             get_tool("list_dishes", "/api/dishes", available_on=["/menu"]),
             get_tool("get_gone", "/api/gone", available_on=["/gone"])]
    by = by_name(run(drift_browser, dish_bar, tools))

    assert by["list_orders"].status == NOT_CHECKED and "needs a login" in by["list_orders"].reason
    assert by["list_dishes"].status == BROKEN and "/new-menu" in by["list_dishes"].reason
    assert by["get_gone"].status == BROKEN and "HTTP 404" in by["get_gone"].reason


def test_a_form_tool_whose_page_moved_is_broken_though_the_loader_offers_it_on_the_new_page(drift_browser, dish_bar):
    """#467: the loader offers a form tool with a fixed page on every page (to open its page), so being registered on the
    page the visitor lands on is not enough: it must be one of the tool's own pages."""
    dish_bar.pages["/book"] = '<form id="booking"><input id="guest"></form>'
    dish_bar.redirects["/reserve"] = "/book"
    tools = [form_tool("reserve", "#booking", {"guest": "#guest"}, available_on=["/reserve"])]

    result = by_name(run(drift_browser, dish_bar, tools))["reserve"]

    assert result.status == BROKEN and "not on its own page: /book is not one of ['/reserve']" in result.reason


def test_a_site_in_preview_is_checked_with_its_tools(drift_browser, dish_bar):
    """#319: a manifest with "preview": true gives a plain visitor no tools; the check is a visitor who asked for them."""
    inp = make_input(dish_bar, [get_tool("get_faq", "/api/faq")])
    inp.manifest = {**inp.manifest, "preview": True}
    inp.manifest_loaded = Loaded("test manifest", json.dumps(inp.manifest).encode("utf-8"))

    report = run_check(inp, browser=drift_browser)

    assert by_name(report)["get_faq"].status == OK
    assert any(note.startswith("the manifest is in preview (#319)") for note in report.notes)     # a visitor does not get them


def test_a_page_the_site_record_says_never_to_touch_is_not_opened(drift_browser, dish_bar):
    dish_bar.pages["/admin/stats"] = "<h1>admin</h1>"
    dish_bar.api["/api/admin/stats"] = (200, "application/json", "{}")
    inp = make_input(dish_bar, [get_tool("admin_stats", "/api/stats", available_on=["/Admin/stats"]), get_tool("get_faq", "/api/faq")])
    inp.never_touch = ("/admin",)
    by = by_name(run_check(inp, browser=drift_browser))

    assert by["admin_stats"].status == NOT_CHECKED and "never to touch /Admin/stats (never_touch)" in by["admin_stats"].reason
    assert by["get_faq"].status == OK
    assert not any("admin" in path.lower() for _, path in dish_bar.hits)          # not even a request for it


def test_a_harmless_redirect_is_not_drift_and_a_harmful_one_says_where_the_visitor_lands(drift_browser, dish_bar):
    """`/` moving to `/en/` changes nothing for a tool that is on every page; `/menu` moving to `/en/menu` does for a tool that lives on `/menu`."""
    dish_bar.redirects["/"] = "/en/"
    dish_bar.pages["/en/"] = HOME
    dish_bar.redirects["/menu"] = "/en/menu"
    dish_bar.pages["/en/menu"] = MENU
    tools = [get_tool("get_faq", "/api/faq"), get_tool("list_dishes", "/api/dishes", available_on=["/menu"])]
    by = by_name(run(drift_browser, dish_bar, tools))

    assert by["get_faq"].status == OK
    assert by["list_dishes"].status == BROKEN and "the page now sends the visitor to /en/menu" in by["list_dishes"].reason


def test_selectors_the_drift_file_leaves_out_are_not_judged(drift_browser, dish_bar):
    """A field the page adds only after another choice cannot be seen without clicking: the drift file can say so."""
    tools = [form_tool("subscribe", "#newsletter", {"email": "#email", "city": "#city"})]

    plain = by_name(run(drift_browser, dish_bar, tools))["subscribe"]
    inp = make_input(dish_bar, tools)
    inp.ignore_selectors = {"subscribe": ["field city"]}
    left_out = by_name(run_check(inp, browser=drift_browser))["subscribe"]

    assert plain.status == BROKEN and "field city" in plain.reason
    assert left_out.status == OK and "2 selectors still match; 1 not looked at" in left_out.reason
    assert any(c.status == NOT_CHECKED and "the drift file says to leave it out" in c.detail for c in left_out.checks)


def test_the_report_says_when_a_page_has_no_loader_tag_of_its_own(drift_browser, dish_bar):
    """The check adds its own tag, so it cannot tell by itself that visitors would get no tools."""
    dish_bar.pages["/"] = HOME.replace("<h1>", f'<script data-site-id="{SITE_ID}" src="https://cdn.example/loader/webmcp-forge-loader.js"></script><h1>')
    tools = [get_tool("get_faq", "/api/faq"), get_tool("list_dishes", "/api/dishes", available_on=["/menu"])]

    report = run(drift_browser, dish_bar, tools)

    assert [tool.status for tool in report.tools] == [OK, OK]
    assert len(report.notes) == 1 and "1 of 2 pages have no <script data-site-id=" in report.notes[0] and "/menu" in report.notes[0]


def test_a_page_with_a_hebrew_address_is_not_taken_for_a_redirect(drift_browser, dish_bar):
    """Chromium shows /תפריט as /%D7%AA...: the address in the manifest and the one in the browser are the same page."""
    dish_bar.pages["/%D7%AA%D7%A4%D7%A8%D7%99%D7%98"] = MENU          # what the browser really asks for
    tools = [get_tool("list_dishes", "/api/dishes", available_on=["/{slug}"])]
    by = by_name(run(drift_browser, dish_bar, tools, pages={"/{slug}": "/תפריט"}))

    assert by["list_dishes"].status == OK, by["list_dishes"].reason
    assert by["list_dishes"].page == "/תפריט"


def test_a_page_that_changes_under_one_tool_does_not_lose_the_other_results(drift_browser, dish_bar, monkeypatch):
    """A Playwright error while one tool is looked at (a script redirected the page) is that tool's `not_checked`."""
    from playwright.sync_api import Error as PlaywrightError
    from webmcp_forge_drift import check as check_module

    real = check_module._check_tool

    def flaky(view, tool, inp):
        if tool["name"] == "subscribe":
            raise PlaywrightError("Execution context was destroyed, most likely because of a navigation")
        return real(view, tool, inp)

    monkeypatch.setattr(check_module, "_check_tool", flaky)
    report = run(drift_browser, dish_bar)
    by = by_name(report)

    assert by["subscribe"].status == NOT_CHECKED and "the page changed while the tool was being looked at" in by["subscribe"].reason
    assert by["get_faq"].status == OK and by["list_dishes"].status == OK         # everything else is still judged
    assert report.result in ("ok", "drift")


def test_when_the_time_for_a_site_runs_out_the_rest_is_not_checked_and_the_report_is_an_error(drift_browser, dish_bar):
    inp = make_input(dish_bar, TOOLS, samples={"get_dish": {"id": 1}})
    inp.site_seconds = 0
    report = run_check(inp, browser=drift_browser)

    assert report.result == "error" and report.exit_code == 3 and "the check did not finish" in report.reason
    assert {tool.status for tool in report.tools} == {NOT_CHECKED}
    assert all("time limit for this site" in tool.reason for tool in report.tools if tool.page)
    assert dish_bar.hits == []                                                    # the site was not even opened


def test_a_route_with_a_placeholder_needs_a_real_page(drift_browser, dish_bar):
    dish_bar.pages["/dish/7"] = "<h1>Dish 7</h1>"
    dish_bar.api["/api/dish/7"] = (200, "application/json", '{"id": 7}')
    tools = [get_tool("get_this_dish", "/api/dish/7", available_on=["/dish/{id}"])]

    without = by_name(run(drift_browser, dish_bar, tools))["get_this_dish"]
    with_page = by_name(run(drift_browser, dish_bar, tools, pages={"/dish/{id}": "/dish/7"}))["get_this_dish"]

    assert without.status == NOT_CHECKED and "pages" in without.reason
    assert with_page.status == OK and with_page.page == "/dish/7"


def test_a_tool_the_loader_does_not_register_there_is_broken_and_the_loaders_words_are_shown(drift_browser, dish_bar):
    """The manifest no longer lists the site's address as an origin: the loader refuses it, so no tool is there."""
    inp = make_input(dish_bar, [get_tool("get_faq", "/api/faq")])
    inp.manifest["origins"] = ["https://some-other-site.example"]
    inp.manifest_loaded = type(inp.manifest_loaded)("test manifest", json.dumps(inp.manifest).encode())
    tools = by_name(run_check(inp, browser=drift_browser))

    assert tools["get_faq"].status == BROKEN
    assert "not an allowed origin" in tools["get_faq"].reason


def test_a_form_field_that_is_gone_is_broken_but_a_radio_group_is_one_field(drift_browser, dish_bar):
    dish_bar.pages["/"] = ('<form id="book"><input name="size" type="radio" value="1" id="s1"><input name="size" type="radio" value="2" id="s2">'
                           '<input name="name" id="name"></form>')
    tools = [form_tool("book", "#book", {"size": '[name="size"]', "name": "#name"}),
             form_tool("book_v2", "#book", {"phone": "#phone"})]
    by = by_name(run(drift_browser, dish_bar, tools))

    assert by["book"].status == OK
    assert by["book_v2"].status == BROKEN and "field phone" in by["book_v2"].reason


def test_a_selector_that_is_not_css_is_reported_not_crashed(drift_browser, dish_bar):
    by = by_name(run(drift_browser, dish_bar, [dom_tool("broken_one", [{"op": "click", "selector": "button:has-text('Go')"}])]))

    assert by["broken_one"].status == BROKEN and "not valid CSS" in by["broken_one"].reason


def test_the_command_exits_1_for_drift_and_writes_both_reports(dish_bar, tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(manifest_of(dish_bar.url, TOOLS)), encoding="utf-8")
    drift = tmp_path / "drift.json"
    drift.write_text(json.dumps({"site_id": SITE_ID, "site": dish_bar.url, "samples": {"get_dish": {"id": 1}}}), encoding="utf-8")
    out = tmp_path / "out"
    command = [sys.executable, "-m", "webmcp_forge_drift", "check", SITE_ID, "--manifest", str(manifest), "--drift-file", str(drift),
               "--out", str(out), "--wait-ms", "300", "--delay-ms", "0"]

    healthy = subprocess.run(command, capture_output=True, text=True, timeout=180)
    assert healthy.returncode == 0, healthy.stdout + healthy.stderr
    assert json.loads((out / SITE_ID / "drift-report.json").read_text("utf-8"))["result"] == "ok"

    dish_bar.pages["/"] = HOME.replace('id="newsletter"', 'id="signup"')
    broken = subprocess.run(command, capture_output=True, text=True, timeout=180)
    report = json.loads((out / SITE_ID / "drift-report.json").read_text("utf-8"))
    assert broken.returncode == 1, broken.stdout + broken.stderr
    assert report["result"] == "drift" and report["counts"]["broken"] >= 1
    assert "subscribe" in (out / SITE_ID / "drift-report.txt").read_text("utf-8")
    assert dish_bar.writes() == []


SHADOW_WIDGET = ('<promo-widget></promo-widget><script>customElements.define("promo-widget", class extends HTMLElement {'
                 ' constructor() { super(); this.attachShadow({ mode: "open" }).innerHTML ='
                 ' \'<form><input name="coupon"><button type="submit">Apply</button></form>\'; } });</script>')


def test_a_selector_that_goes_into_an_open_shadow_root_is_looked_at_as_the_loader_does(drift_browser, dish_bar):
    """#560: each `>>>` goes into the open shadow root of what the part before it found (a web component's form)."""
    dish_bar.pages["/"] = HOME.replace("<h1>", SHADOW_WIDGET + "<h1>")
    by = by_name(run(drift_browser, dish_bar, [
        form_tool("apply_coupon", "promo-widget >>> form", {"coupon": "input[name=coupon]"}),
        dom_tool("type_coupon", [{"op": "fill", "selector": "promo-widget >>> input[name=coupon]", "value": "x"}]),
        dom_tool("type_voucher", [{"op": "fill", "selector": "promo-widget >>> input[name=voucher]", "value": "x"}])]))

    assert by["apply_coupon"].status == OK, by["apply_coupon"].reason
    assert by["type_coupon"].status == OK, by["type_coupon"].reason
    assert by["type_voucher"].status == BROKEN and "matches 0 elements" in by["type_voucher"].reason, by["type_voucher"].reason


def test_the_drift_probe_reads_shadow_roots_and_hidden_hosts_as_the_loader_does(drift_browser, dish_bar):
    """#560, Codex review: the root is read through the prototype (an own `shadowRoot: null` on the host does not hide
    it, as for the loader), a match in a hidden host is not a shown one (two widgets, one under aria-hidden: one shown
    match, as the loader picks it), and `>>>` inside a CSS comment is text."""
    own_null = "<script>Object.defineProperty(document.querySelector('promo-widget'), 'shadowRoot', { value: null });</script>"
    dish_bar.pages["/"] = HOME.replace("<h1>", SHADOW_WIDGET + own_null + "<h1>")
    dish_bar.pages["/twins"] = HOME.replace("<h1>", SHADOW_WIDGET + '<promo-widget aria-hidden="true"></promo-widget><h1>')
    by = by_name(run(drift_browser, dish_bar, [
        dom_tool("type_coupon", [{"op": "fill", "selector": "promo-widget >>> input[name=coupon]", "value": "x"}]),
        dom_tool("read_title", [{"op": "extract", "selector": "h1/* >>> */"}]),
        dom_tool("type_twin", [{"op": "fill", "selector": "promo-widget >>> input[name=coupon]", "value": "x"}],
                 available_on=["/twins"])]))

    assert by["type_coupon"].status == OK, by["type_coupon"].reason
    assert by["read_title"].status == OK, by["read_title"].reason
    assert by["type_twin"].status == OK, by["type_twin"].reason


def test_a_click_selector_with_a_hidden_twin_is_ok_and_two_shown_are_broken(drift_browser, dish_bar):
    # like Lakeside's /search (#463): the loader uses the one shown match, so the check agrees
    dish_bar.pages["/"] = HOME.replace("<h1>", '<div style="display:none"><button class="open">Open</button></div>'
                                       '<button class="open">Open</button><button class="two">a</button><button class="two">b</button><h1>')
    by = by_name(run(drift_browser, dish_bar, [dom_tool("twin", [{"op": "click", "selector": ".open"}]),
                                                dom_tool("two", [{"op": "click", "selector": ".two"}])]))

    assert by["twin"].status == OK
    assert by["two"].status == BROKEN and "matches 2 elements" in by["two"].reason


def test_a_field_with_a_same_name_twin_is_broken_and_a_parked_honeypot_twin_is_not_shown(drift_browser, dish_bar):
    dish_bar.pages["/"] = HOME.replace('<input name="email" id="email">',
                                       '<div style="display:none"><input name="email" class="em"></div><input name="email" id="email" class="em">'
                                       ).replace("<h1>", '<div style="position:absolute;left:-9999px"><button class="go">x</button></div>'
                                                         '<button class="go">Go</button><h1>')
    by = by_name(run(drift_browser, dish_bar, [form_tool("subscribe", "#newsletter", {"email": ".em"}),
                                                dom_tool("go", [{"op": "click", "selector": ".go"}])]))

    assert by["subscribe"].status == BROKEN and "same name would be sent too" in by["subscribe"].reason
    assert by["go"].status == OK


VIP_CLOSED = ('<vip-widget></vip-widget><script>customElements.define("vip-widget", class extends HTMLElement {'
              ' constructor() { super(); this.attachShadow({ mode: "closed" }).innerHTML = \'<input name="vip_code">\'; } });</script>')
REACH_CLOSED = ('<script>{ const roots = new WeakMap(), attach = Element.prototype.attachShadow;'
                ' Element.prototype.attachShadow = function (o) { const r = attach.call(this, o); roots.set(this, r); return r; };'
                ' Object.defineProperty(Element.prototype, "shadowRoot", { configurable: true, get() { return roots.get(this) ?? null; } }); }</script>')


def test_the_drift_probe_reaches_no_root_when_the_page_replaced_the_shadow_root_getter(drift_browser, dish_bar):
    """#560, Codex review round 2: as the loader, the probe goes into no root when `shadowRoot` is not the browser's: a
    page that made it answer with closed roots too gets a broken tool, not an ok one the loader cannot run."""
    dish_bar.pages["/"] = HOME.replace("<h1>", REACH_CLOSED + VIP_CLOSED + "<h1>")
    by = by_name(run(drift_browser, dish_bar, [
        dom_tool("type_vip", [{"op": "fill", "selector": "vip-widget >>> input[name=vip_code]", "value": "x"}])]))

    assert by["type_vip"].status == BROKEN and "matches 0 elements" in by["type_vip"].reason, by["type_vip"].reason


def test_the_drift_probe_walks_up_through_the_prototypes(drift_browser, dish_bar):
    """#560, Codex review round 2: two widgets, the first transparent, and a getRootNode put on its elements: the probe still
    sees that field as not shown (one shown match, as the loader picks it)."""
    faded = SHADOW_WIDGET.replace("<promo-widget>", '<promo-widget style="opacity: 0">', 1)
    # on every element inside the root: the walk up asks the top one (the form) for its root
    trick = ("<script>for (const el of document.querySelector('promo-widget').shadowRoot.querySelectorAll('*')) "
             "el.getRootNode = () => document;</script>")
    dish_bar.pages["/"] = HOME.replace("<h1>", faded + "<promo-widget></promo-widget>" + trick + "<h1>")
    by = by_name(run(drift_browser, dish_bar, [
        dom_tool("type_coupon", [{"op": "fill", "selector": "promo-widget >>> input[name=coupon]", "value": "x"}])]))

    assert by["type_coupon"].status == OK, by["type_coupon"].reason


def test_a_site_that_renames_a_picked_field_is_reported(drift_browser, dish_bar):
    """#4, through the real loader: the same tool is ok before the rename and broken after it."""
    tool = get_tool("list_shows", "/api/shows")
    tool["action"]["output"] = {"from": "shows", "fields": {"show_id": "id", "name": "title"}}
    dish_bar.api["/api/shows"] = (200, "application/json", '{"shows": [{"id": 1, "title": "A"}]}')
    assert by_name(run(drift_browser, dish_bar, [tool]))["list_shows"].status == OK

    dish_bar.api["/api/shows"] = (200, "application/json", '{"shows": [{"id": 1, "heading": "A"}]}')
    result = by_name(run(drift_browser, dish_bar, [tool]))["list_shows"]
    assert result.status == BROKEN and "no field name (shows: title)" in result.reason
