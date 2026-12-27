"""`webmcp-forge-try` on a tiny local site, in a real Chromium, with the real loader.

The story: a shop page has a quantity field, an "Add" button and a cart badge that says 0. The tool `add_to_cart` fills the
field and clicks the button; the badge changes to 2. The report must say so, with the requests, and two pictures. A tool
that writes is refused unless `--allow-writes`, and a write to /contact is refused even then.
"""
from __future__ import annotations

import contextlib
import json
import re
import struct

import pytest
from drift_support import SITE_ID, Site, dom_tool, get_tool, manifest_of, post_tool
from webmcp_forge_drift import try_cli
from webmcp_forge_drift.sources import Loaded, load_loader
from webmcp_forge_drift.try_guard import WritePolicy
from webmcp_forge_drift.try_plan import parse_plan
from webmcp_forge_drift.try_run import Live, Runner, start_session

pytestmark = pytest.mark.browser

SHOP = """<!doctype html><html><head><title>Shop</title>
<style>div, button, span, input { outline: 1px dotted gray } div { display: block !important }</style></head><body>
<h1>Shop</h1>
<input id="qty" value="1"><button id="add" type="button">Add</button>
<a id="go" href="/other">go</a><button id="push" type="button" onclick="history.pushState({}, '', '/#pushed')">push</button>
<span id="badge" class="cart-badge">0</span><span id="toast"></span>
<script>
document.modelContext.registerTool({ name: "get_cart", description: "the page's own tool", inputSchema: {type: "object"},
  execute: async () => ({ content: [{ type: "text", text: "Cart is empty. Plain words, not JSON." }] }) });
document.getElementById("add").addEventListener("click", async () => {
  await fetch("/api/cart?qty=" + document.getElementById("qty").value);
  document.getElementById("badge").textContent = document.getElementById("qty").value;
  document.getElementById("toast").textContent = "Added to cart";
});
</script></body></html>"""

TOOLS = [
    dom_tool("add_to_cart", [{"op": "fill", "selector": "#qty", "value": "{{qty}}"}, {"op": "click", "selector": "#add"}],
             properties={"qty": {"type": "string"}}),
    get_tool("get_cart", "/api/cart"),
    get_tool("get_items", "/api/cart"),
    dom_tool("follow_link", [{"op": "click", "selector": "#go"}]),
    dom_tool("push_state", [{"op": "click", "selector": "#push"}]),
    post_tool("save_note", "/api/note"),
    post_tool("send_message", "/contact"),
    get_tool("get_missing", "/api/missing"),
]


@pytest.fixture
def shop(site: Site) -> Site:
    site.pages["/"] = SHOP
    site.pages["/other"] = "<html><body>other page</body></html>"
    site.api["/api/cart"] = (200, "application/json", '{"items": 0}')
    site.api["/api/note"] = (200, "application/json", '{"saved": true}')
    site.api["/contact"] = (200, "application/json", '{"sent": true}')
    return site


def run_plan(browser, site: Site, entries_json, tmp_path, *, allow_writes=False, live=None, tools=TOOLS, steps=None, read_posts=(), **policy):
    data = json.dumps(manifest_of(site.url, tools)).encode("utf-8")
    policy = WritePolicy(site_url=site.url, allow_writes=allow_writes, read_posts=read_posts, **policy)
    live = live or Live()
    session = start_session(browser, site_id=SITE_ID, site_url=site.url, manifest=Loaded("m", data), loader=load_loader(None),
                            policy=policy, live=live, video_dir=tmp_path / "video")
    try:
        return Runner(session, parse_plan(json.dumps(entries_json), site_url=site.url), tmp_path, live=live, settle_ms=100, after_ms=300, steps=steps, manifest=manifest_of(site.url, tools)).run()
    finally:
        session.close()


def png_size(path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


def test_a_tool_that_fills_and_clicks_shows_the_change_the_requests_and_two_pictures(drift_browser, shop, tmp_path):
    cards = run_plan(drift_browser, shop, [{"tool": "add_to_cart", "page": "/", "args": {"qty": "2"}, "note": "two of them"}], tmp_path)
    card = cards[0]

    assert card.status == "ok", card.answer
    assert '#badge: "0" -> "2"' in card.changes
    assert "#qty: 1 -> 2" in card.changes
    assert 'new text: "Added to cart" (in #toast)' in card.changes
    # the page's own script sent it after the loader clicked: the site's reaction, not the tool's request
    assert [(r["path"], r["status"], r["group"]) for r in card.requests] == [("/api/cart?qty=2", 200, "reaction")]
    assert any(t.endswith("fill: 2") for t in card.touched) and any(t.endswith("click") for t in card.touched)
    before, after = tmp_path / card.before, tmp_path / card.after
    assert png_size(before) == png_size(after) == (1366, 900) and before.read_bytes() != after.read_bytes()
    assert shop.writes() == []


def test_a_field_that_a_choice_brings_is_reported_when_the_tool_fills_it(drift_browser, shop, tmp_path):
    """A waitlist: "No account" puts the email box on the page. A new box the tool did not fill is not a change;
    one that the page puts back as a new element after the fill (React does) still is."""
    shop.pages["/"] = """<!doctype html><html><body><input type="radio" id="guest"><div id="more"></div><script>
      document.getElementById("guest").addEventListener("click", () => {
        document.getElementById("more").innerHTML = '<input id="email"><input id="city" value="Haifa"><input id="phone">';
        document.getElementById("phone").addEventListener("change", (e) => e.target.replaceWith(e.target.cloneNode(true))); });
      </script></body></html>"""
    join = dom_tool("join", [{"op": "click", "selector": "#guest"}, {"op": "fill", "selector": "#email", "value": "{{email}}"},
                             {"op": "fill", "selector": "#phone", "value": "0500000000"}], properties={"email": {"type": "string"}})
    card = run_plan(drift_browser, shop, [{"tool": "join", "page": "/", "args": {"email": "a@example.com"}}], tmp_path, tools=[join])[0]

    assert card.status == "ok", card.answer
    assert "#guest: false -> true" in card.changes and "#email: (none) -> a@example.com" in card.changes
    assert "#phone: (none) -> 0500000000" in card.changes and not any("city" in line for line in card.changes)


def test_a_write_is_refused_and_shown_as_refused_and_the_site_never_sees_it(drift_browser, shop, tmp_path):
    cards = run_plan(drift_browser, shop, [{"tool": "save_note", "page": "/", "args": {}}, {"tool": "get_items"}], tmp_path)

    assert cards[0].status == "error" and cards[0].refused and "writes are off" in cards[0].refused[0]
    assert any(r["status"] is None for r in cards[0].requests)
    assert cards[1].status == "ok"          # a read right after still works
    assert shop.writes() == []


def test_with_allow_writes_a_write_goes_but_a_contact_write_never_does(drift_browser, shop, tmp_path):
    cards = run_plan(drift_browser, shop, [{"tool": "save_note", "page": "/"}, {"tool": "send_message"}], tmp_path, allow_writes=True)

    assert cards[0].status == "ok" and cards[0].refused == []
    assert cards[1].status == "error" and "contact" in cards[1].refused[0]
    assert [path for _method, path in shop.writes()] == ["/api/note"]


LEAD = post_tool("send_lead", "/api/lead", consequential=True, properties={"name": {"type": "string"}},
                 approval={"summary": "Send a lead for {{name}}."})


def test_the_allow_box_in_plain_words_gets_yes_and_the_send_to_a_closed_path_is_still_refused(drift_browser, shop, tmp_path):
    """#726 made the box start "An AI agent wants to: Send a lead ..."; try must still say yes to it (a dry form job)."""
    shop.api["/api/lead"] = (200, "application/json", '{"sent": true}')
    entry = [{"tool": "send_lead", "page": "/", "args": {"name": "Test"}}]
    card = run_plan(drift_browser, shop, entry, tmp_path, allow_writes=True, tools=[LEAD],
                    allow_paths=(re.compile("^/api/note$"),))[0]

    assert "not run" not in card.answer
    assert card.refused and "not in --allow-write-path" in card.refused[0]
    assert shop.writes() == []


def test_with_no_approval_the_box_gets_no_even_with_allow_writes(drift_browser, shop, tmp_path):
    shop.api["/api/lead"] = (200, "application/json", '{"sent": true}')
    entry = [{"tool": "send_lead", "page": "/", "args": {"name": "Test"}}]
    card = run_plan(drift_browser, shop, entry, tmp_path, allow_writes=True, tools=[LEAD], approve=False)[0]

    assert card.status == "error" and "not run" in card.answer and card.requests == []
    assert shop.writes() == []


def test_a_read_post_goes_without_allow_writes_and_every_other_write_is_still_refused(drift_browser, shop, tmp_path):
    """#386: a POST the site record lists in read_posts (a search sent as POST) is a read."""
    shop.api["/api/search"] = (200, "application/json", '{"found": 3}')
    cards = run_plan(drift_browser, shop, [{"tool": "save_note", "page": "/"}, {"tool": "search"}], tmp_path,
                     tools=[*TOOLS, post_tool("search", "/api/search")], read_posts=("/api/search",))

    assert cards[0].status == "error" and "writes are off" in cards[0].refused[0]
    assert cards[1].status == "ok" and cards[1].refused == []
    assert shop.writes() == [("POST", "/api/search")]


@pytest.mark.parametrize("allow_writes", [False, True])
def test_a_redirect_hop_of_a_write_is_asked_the_same_rules(drift_browser, shop, tmp_path, allow_writes):
    """#386: Playwright's route never sees a redirect hop. A listed POST answered 307 must not reach a path that is refused
    (here /contact, refused even with --allow-writes)."""
    shop.redirect_status, shop.redirects["/api/search"] = 307, "/contact"
    cards = run_plan(drift_browser, shop, [{"tool": "search", "page": "/"}], tmp_path, allow_writes=allow_writes,
                     tools=[*TOOLS, post_tool("search", "/api/search")], read_posts=("/api/search",))

    assert cards[0].status == "error" and any("/contact" in line for line in cards[0].refused)
    assert shop.writes() == [("POST", "/api/search")]


def test_a_read_that_answers_with_a_web_page_is_an_error_and_a_write_keeps_its_ok(drift_browser, shop, tmp_path):
    """#688: since #581 the real loader marks a whole web page where data was expected (`web_page`) and keeps the site's
    ok. A read (a GET, a POST listed in read_posts) that gets one failed; a write that ends on a thank-you page worked."""
    login = "<!doctype html><html><body><h1>Log in to your account</h1></body></html>"
    shop.api["/api/orders"] = (200, "text/html", login)
    shop.api["/api/search"] = (200, "text/html", login)
    shop.api["/api/note"] = (200, "text/html", "<!doctype html><html><body><p>Thank you!</p></body></html>")
    shop.api["/api/7/search"] = (200, "text/html", login)
    by_id = post_tool("by_id", "/api/{{id}}/search", properties={"id": {"type": "number"}}, required=["id"])
    cards = run_plan(drift_browser, shop, [{"tool": "get_orders", "page": "/"}, {"tool": "search"}, {"tool": "save_note"},
                                           {"tool": "by_id", "args": {"id": 7.0}}],
                     tmp_path, allow_writes=True, read_posts=("/api/search", "/api/7/search"),
                     tools=[*TOOLS, get_tool("get_orders", "/api/orders"), post_tool("search", "/api/search"), by_id])

    assert [c.status for c in cards] == ["error", "error", "ok", "error"], [c.answer for c in cards]
    assert cards[0].answer == "error: a read tool answered with a web page, not data (HTTP 200): Log in to your account"
    assert cards[1].answer == cards[0].answer
    assert cards[2].answer == "ok (HTTP 200): Thank you!"
    # Codex review: the loader sends 7.0 as "7" (JavaScript's String), so the read is judged by the address it sent
    assert cards[3].answer == cards[0].answer and ("POST", "/api/7/search") in shop.writes()


def test_a_tool_that_is_not_on_the_page_and_a_failing_read_are_errors_not_crashes(drift_browser, shop, tmp_path):
    cards = run_plan(drift_browser, shop, [{"tool": "get_missing", "page": "/"}], tmp_path)

    assert cards[0].status == "error" and cards[0].answer.startswith("error:")


def test_clean_up_entries_run_at_the_end_even_after_a_failure(drift_browser, shop, tmp_path):
    cards = run_plan(drift_browser, shop, [{"request": {"method": "GET", "path": "/api/cart"}, "cleanup": True, "page": "/"},
                                           {"tool": "get_missing", "page": "/"}, {"tool": "get_items"}], tmp_path)

    assert [c.title for c in cards] == ["get_missing", "get_items", "GET /api/cart"]
    assert [c.status for c in cards] == ["error", "ok", "ok"] and cards[2].cleanup and "HTTP 200" in cards[2].answer


def test_a_write_request_entry_goes_through_the_same_guard(drift_browser, shop, tmp_path):
    entries = [{"request": {"method": "POST", "path": "/api/note", "body": {"a": 1}}, "page": "/"}]

    refused = run_plan(drift_browser, shop, entries, tmp_path / "a")[0]
    sent = run_plan(drift_browser, shop, entries, tmp_path / "b", allow_writes=True)[0]

    assert refused.status == "error" and refused.refused and sent.status == "ok" and "HTTP 200" in sent.answer
    assert [p for _m, p in shop.writes()] == ["/api/note"]


def test_the_panel_never_matches_a_selector_and_never_takes_a_click(drift_browser, shop, tmp_path):
    data = json.dumps(manifest_of(shop.url, TOOLS)).encode("utf-8")
    live = Live(watch=True, step=True)
    session = start_session(drift_browser, site_id=SITE_ID, site_url=shop.url, manifest=Loaded("m", data), loader=load_loader(None),
                            policy=WritePolicy(site_url=shop.url), live=live, video_dir=tmp_path / "video")
    try:
        view = session.open("/")
        page = view.page
        count = "() => ({ all: document.querySelectorAll('div, span, button, b, code, style, input, *').length, body: document.body.children.length," \
                " buttons: document.querySelectorAll('button').length, divs: document.querySelectorAll('div').length })"
        without = page.evaluate(count)
        page.evaluate("(s) => window.__try.setPanel(s)", {"index": 3, "total": 12, "name": "add_to_cart", "args": "{}", "status": "running",
                                                         "detail": "", "waiting": True})
        page.evaluate("() => window.__try.drawBoxes([{x: 10, y: 10, w: 50, h: 20, label: 'click'}])")
        with_panel = page.evaluate(count)

        # the panel's one element is outside <body>, so a selector on the body or on any tag sees nothing new
        assert with_panel["body"] == without["body"] and with_panel["buttons"] == without["buttons"] and with_panel["divs"] == without["divs"]
        # the one host element sits in <html> next to <body> from the start; showing the panel and the boxes adds nothing to the page
        assert with_panel["all"] == without["all"]
        assert page.evaluate("() => document.querySelectorAll('body *, body').length === document.body.querySelectorAll('*').length + 1")
        # a click on the spot where the panel sits goes to the page, not the panel
        top_right = page.evaluate("() => document.elementFromPoint(innerWidth - 20, 20).tagName")
        assert top_right.lower() != "webmcp-forge-try-panel"
        # the loader and the tools still find exactly one add button
        assert page.evaluate("() => document.querySelectorAll('#add').length") == 1
        assert "add_to_cart" in view.registered()
        # the page's `* { }` rules cannot reach inside: the closed shadow root is not readable from the page either
        assert page.evaluate("() => document.querySelector('webmcp-forge-try-panel').shadowRoot") is None
    finally:
        session.close()


def test_live_mode_boxes_what_a_tool_touches(drift_browser, shop, tmp_path):
    cards = run_plan(drift_browser, shop, [{"tool": "add_to_cart", "page": "/", "args": {"qty": "3"}}], tmp_path,
                     live=Live(watch=True, slow_ms=50))

    assert cards[0].status == "ok" and any(t.endswith("fill: 3") for t in cards[0].touched)


def test_the_whole_command_writes_the_report_the_data_the_trace_and_a_video(drift_browser, shop, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(try_cli, "launched_browser", lambda **kw: contextlib.nullcontext(drift_browser))
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps(manifest_of(shop.url, TOOLS)), encoding="utf-8")
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps([{"tool": "add_to_cart", "page": "/", "args": {"qty": "2"}}, {"tool": "save_note", "page": "/"}]), encoding="utf-8")
    out = tmp_path / "run"

    code = try_cli.main([SITE_ID, "--manifest", str(manifest), "--plan", str(plan_file), "--site", shop.url, "--out", str(out), "--settle-ms", "100"])

    assert code == 1           # save_note was refused: a tool failed
    report = (out / "report.html").read_text(encoding="utf-8")
    data = json.loads((out / "try.json").read_text(encoding="utf-8"))
    assert report.count('<section class="card') == 2 and "shots/01-before.png" in report and "playwright show-trace" in report
    assert data["exit_code"] == 1 and data["counts"] == {"planned": 2, "ok": 1, "failed": 1, "skipped": 0}
    assert (out / "trace.zip").stat().st_size > 1000
    assert list((out / "video").glob("*.webm")) and data["videos"]
    assert "Report:" in capsys.readouterr().out
    assert shop.writes() == []


def test_a_tool_name_the_page_registered_first_is_reported_as_not_the_loaders_answer(drift_browser, shop, tmp_path):
    cards = run_plan(drift_browser, shop, [{"tool": "get_cart", "page": "/"}], tmp_path)

    assert cards[0].status == "error" and "not the loader's" in cards[0].answer and "Cart is empty" in cards[0].answer
    assert any("already taken" in note for note in cards[0].notes)


def test_a_tool_that_loads_the_page_again_says_so_but_a_same_page_url_change_does_not(drift_browser, shop, tmp_path):
    loads = run_plan(drift_browser, shop, [{"tool": "follow_link", "page": "/"}], tmp_path / "a")[0]
    pushes = run_plan(drift_browser, shop, [{"tool": "push_state", "page": "/"}], tmp_path / "b")[0]

    assert any("loaded again" in note for note in loads.notes)
    assert not any("loaded again" in note for note in pushes.notes)


def test_a_click_that_moves_the_page_halfway_names_the_step_and_the_page_not_a_playwright_error(drift_browser, shop, tmp_path):
    # #337, the Lakeside shape: step 1 clicks a link to /other, step 2 needs an element that only /other has
    shop.pages["/other"] = "<html><body><input id='only-there'></body></html>"
    tools = TOOLS + [dom_tool("link_then_fill", [{"op": "click", "selector": "#go"}, {"op": "fill", "selector": "#only-there", "value": "3"}])]

    card = run_plan(drift_browser, shop, [{"tool": "link_then_fill", "page": "/"}], tmp_path, tools=tools)[0]

    assert card.status == "error"
    assert card.answer == 'error: a click moved the page to /other during step 1 (click "#go"), so the 1 later step did not run'


def test_a_tool_that_answers_ok_after_its_click_moved_the_page_gets_a_note_that_the_later_step_was_lost(drift_browser, shop, tmp_path):
    # step 2's field is still on the page being left for a moment, so the loader fills it there and answers ok
    tools = TOOLS + [dom_tool("link_then_fill", [{"op": "click", "selector": "#go"}, {"op": "fill", "selector": "#qty", "value": "3"}])]

    card = run_plan(drift_browser, shop, [{"tool": "link_then_fill", "page": "/"}], tmp_path, tools=tools)[0]

    assert card.status == "ok"
    assert ('a click moved the page to /other during step 1 (click "#go"): the 1 later step was run on the page being left, '
            'so what it did or read is from that page, not from /other') in card.notes


def test_the_step_is_found_by_its_element_not_by_counting_clicks_and_a_silenced_console_does_not_hide_it(drift_browser, shop, tmp_path):
    # a click on a label makes two click events (the label, then its box); the page switched console.debug off before the tool ran
    shop.pages["/agree"] = """<!doctype html><html><body><script>console.debug = () => {};</script>
<label><input id="agree" type="checkbox"> I agree</label><a id="go" href="/other">go</a></body></html>"""
    shop.pages["/other"] = "<html><body><input id='only-there'></body></html>"
    tools = TOOLS + [dom_tool("agree_then_go", [{"op": "click", "selector": "label"}, {"op": "click", "selector": "#go"},
                                                {"op": "fill", "selector": "#only-there", "value": "3"}])]

    card = run_plan(drift_browser, shop, [{"tool": "agree_then_go", "page": "/agree"}], tmp_path, tools=tools)[0]

    assert card.answer == 'error: a click moved the page to /other during step 2 (click "#go"), so the 1 later step did not run'


def test_a_later_click_on_the_page_being_left_is_not_named_as_the_click_that_moved_it(drift_browser, shop, tmp_path):
    # step 1 starts the page load; the loader clicks step 2 (#push, still on the old page) before the load commits
    shop.pages["/other"] = "<html><body><input id='only-there'></body></html>"
    tools = TOOLS + [dom_tool("go_then_push", [{"op": "click", "selector": "#go"}, {"op": "click", "selector": "#push"},
                                               {"op": "fill", "selector": "#only-there", "value": "3"}])]

    card = run_plan(drift_browser, shop, [{"tool": "go_then_push", "page": "/"}], tmp_path, tools=tools)[0]

    assert card.answer == 'error: a click moved the page to /other during step 1 (click "#go"), so the 2 later steps did not run'


def test_a_submit_button_that_sends_the_form_is_named_too(drift_browser, shop, tmp_path):
    shop.pages["/f"] = "<html><body><form action='/other' method='get'><input name='q'><button id='send'>Send</button></form></body></html>"
    shop.pages["/other"] = "<html><body><input id='only-there'></body></html>"
    tools = TOOLS + [dom_tool("send_then_fill", [{"op": "click", "selector": "#send"}, {"op": "fill", "selector": "#only-there", "value": "3"}])]

    card = run_plan(drift_browser, shop, [{"tool": "send_then_fill", "page": "/f"}], tmp_path, tools=tools)[0]

    assert card.answer == 'error: a click moved the page to /other?q= during step 1 (click "#send"), so the 1 later step did not run'


def test_a_submit_the_page_cancelled_is_not_blamed_for_a_later_move_to_the_same_path(drift_browser, shop, tmp_path):
    # the page cancels every submit from its own window listener (it would post with fetch), then a select moves the page
    shop.pages["/f2"] = """<!doctype html><html><body><script>window.addEventListener("submit", (e) => e.preventDefault());</script>
<form action="/other"><button id="send">Send</button></form>
<select id="sort" onchange="location.href = '/other?sort=' + this.value"><option>a</option><option>b</option></select></body></html>"""
    shop.pages["/other"] = "<html><body><input id='only-there'></body></html>"
    tools = TOOLS + [dom_tool("send_then_sort", [{"op": "click", "selector": "#send"}, {"op": "select", "selector": "#sort", "value": "b"},
                                                 {"op": "fill", "selector": "#only-there", "value": "3"}])]

    card = run_plan(drift_browser, shop, [{"tool": "send_then_sort", "page": "/f2"}], tmp_path, tools=tools)[0]

    assert card.answer == "error: the page moved to /other?sort=b before the tool answered"


def test_a_page_that_leaves_on_a_select_after_a_harmless_click_names_no_click(drift_browser, shop, tmp_path):
    shop.pages["/sort"] = """<!doctype html><html><body><button id="menu" type="button">menu</button>
<select id="sort" onchange="location.href = '/other?sort=' + this.value"><option>a</option><option>b</option></select></body></html>"""
    shop.pages["/other"] = "<html><body><input id='only-there'></body></html>"
    tools = TOOLS + [dom_tool("sort_list", [{"op": "click", "selector": "#menu"}, {"op": "select", "selector": "#sort", "value": "b"},
                                            {"op": "fill", "selector": "#only-there", "value": "3"}])]

    card = run_plan(drift_browser, shop, [{"tool": "sort_list", "page": "/sort"}], tmp_path, tools=tools)[0]

    assert card.answer == "error: the page moved to /other?sort=b before the tool answered"


def test_an_entry_without_a_page_runs_on_the_page_of_the_entry_before_even_after_a_failure(drift_browser, shop, tmp_path):
    cards = run_plan(drift_browser, shop, [{"tool": "get_missing", "page": "/nope-404"}, {"tool": "get_items"}], tmp_path)

    assert cards[1].page == "/nope-404"


def test_step_does_not_hang_when_the_terminal_input_is_closed(drift_browser, shop, tmp_path):
    import queue

    closed = queue.Queue()
    closed.put("")       # what stdin_lines() puts at the end of input
    cards = run_plan(drift_browser, shop, [{"tool": "get_items", "page": "/"}], tmp_path, live=Live(step=True), steps=closed)

    assert cards[0].status == "ok"


def test_a_closed_tab_is_opened_again_for_the_next_entry(drift_browser, shop, tmp_path):
    data = json.dumps(manifest_of(shop.url, TOOLS)).encode("utf-8")
    session = start_session(drift_browser, site_id=SITE_ID, site_url=shop.url, manifest=Loaded("m", data), loader=load_loader(None),
                            policy=WritePolicy(site_url=shop.url), live=Live(), video_dir=tmp_path / "video")
    try:
        runner = Runner(session, parse_plan(json.dumps([{"tool": "get_items", "page": "/"}, {"tool": "get_items", "page": "/"}]), site_url=shop.url),
                        tmp_path, settle_ms=100, after_ms=200)
        runner._run_one(runner.entries[0], runner_card(runner, 0))
        runner.view.page.close()
        card = runner_card(runner, 1)
        runner._run_one(runner.entries[1], card)
        assert card.status == "ok", card.answer
    finally:
        session.close()


def test_a_page_that_loaded_a_new_document_by_itself_is_opened_again_when_its_loader_never_starts(drift_browser, shop, tmp_path):
    """#544, Lakeside run 11: the city's page loaded a new document by itself during entry 24 (no click, no goto). Its
    registry was empty, so entries 25 to 35 on the same page all said "not registered" within 60 ms. Here the page
    reloads and its loader never starts (no registry, no `__webmcpForgeLoader`): the next entry waits, then opens it again."""
    data = json.dumps(manifest_of(shop.url, TOOLS)).encode("utf-8")
    session = start_session(drift_browser, site_id=SITE_ID, site_url=shop.url, manifest=Loaded("m", data), loader=load_loader(None),
                            policy=WritePolicy(site_url=shop.url), live=Live(), video_dir=tmp_path / "video")
    session.loader_wait_ms = 500
    try:
        runner = Runner(session, parse_plan(json.dumps([{"tool": "get_items", "page": "/"}, {"tool": "get_items", "page": "/"}]), site_url=shop.url),
                        tmp_path, settle_ms=100, after_ms=200)
        runner._run_one(runner.entries[0], runner_card(runner, 0))
        page = runner.view.page
        page.reload()
        page.wait_for_function("() => window.__webmcpForgeLoader !== undefined")   # then nothing registers again by itself
        page.evaluate("() => { delete window.__webmcpForgeLoader; window.__drift.lines.length = 0; for (const name of Object.keys(window.__drift.tools)) delete window.__drift.tools[name]; }")
        card = runner_card(runner, 1)
        runner._run_one(runner.entries[1], card)
        assert card.status == "ok", card.answer
        assert any("its loader did not start within the wait, so the page was opened again" in note for note in card.notes), card.notes
    finally:
        session.close()


def test_a_new_document_with_a_ready_loader_is_kept_with_what_is_on_it(drift_browser, shop, tmp_path):
    """Codex review of #544: a step left / for /other; the next entry without a page runs on /other, as before, and is not
    sent back to / (that would lose what the page shows). The note says the try waited for the loader there."""
    cards = run_plan(drift_browser, shop, [{"tool": "follow_link", "page": "/"}, {"tool": "get_items"}], tmp_path)
    assert cards[1].status == "ok", cards[1].answer
    assert any("waited for its loader and runs there" in note for note in cards[1].notes), cards[1].notes   # not opened again


def runner_card(runner, number):
    from webmcp_forge_drift.try_run import Card

    entry = runner.entries[number]
    return Card(index=number + 1, total=2, title=entry.title, kind="tool", page=entry.page or runner.last_page)


def test_the_loaders_own_request_is_sent_by_the_tool_and_a_page_script_request_is_the_reaction(drift_browser, shop, tmp_path):
    api = run_plan(drift_browser, shop, [{"tool": "get_items", "page": "/"}], tmp_path / "a")[0]
    click = run_plan(drift_browser, shop, [{"tool": "add_to_cart", "page": "/", "args": {"qty": "2"}}], tmp_path / "b")[0]

    assert [(r["path"], r["group"]) for r in api.requests] == [("/api/cart", "sent")]
    assert api.tool_info["request"] == "GET /api/cart" and api.answer_full.startswith("{")
    assert [(r["path"], r["group"]) for r in click.requests] == [("/api/cart?qty=2", "reaction")]      # not "sent"
    assert click.tool_info["kind"] == "dom_simulation" and click.tool_info["steps"] == ["fill #qty = {{qty}}", "click #add"]


def test_the_command_skips_a_wrong_page_entry_and_the_report_says_why(drift_browser, shop, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(try_cli, "launched_browser", lambda **kw: contextlib.nullcontext(drift_browser))
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps(manifest_of(shop.url, [*TOOLS, get_tool("menu_only", "/api/cart", available_on=["/menu"])])), encoding="utf-8")
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps([{"tool": "get_items", "page": "/"}, {"tool": "menu_only", "page": "/"}, {"tool": "nope", "page": "/"}]), encoding="utf-8")
    out = tmp_path / "run"

    code = try_cli.main([SITE_ID, "--manifest", str(manifest), "--plan", str(plan_file), "--site", shop.url, "--out", str(out), "--settle-ms", "100"])

    assert code == 1
    data = json.loads((out / "try.json").read_text(encoding="utf-8"))
    assert [t["status"] for t in data["tools"]] == ["ok", "skipped", "skipped"] and data["counts"]["skipped"] == 2
    assert [p["entry"] for p in data["plan_check"]] == [2, 3]
    report = (out / "report.html").read_text(encoding="utf-8")
    assert "Plan check: 2 entries cannot run" in report and "wrong page" in report and "unknown tool" in report and "The full answer" in report
    assert shop.gets("/api/cart") == 1                  # only get_items ran


def test_a_body_entry_lets_one_action_go_and_not_the_other_on_one_path(drift_browser, shop, tmp_path):
    """#712: one path holds a read (action=shop_compare) and a write (action=shop_lead); the read_posts entry names the body
    field, so only the compare leaves the browser without --allow-writes."""
    shop.api["/api/ajax"] = (200, "application/json", '{"ok": true}')
    compare, lead = ({**post_tool(name, "/api/ajax")} for name in ("compare", "lead"))
    compare["action"] = {"type": "api_call", "request": {"method": "POST", "path": "/api/ajax", "encoding": "form",
                                                          "body": {"action": "shop_compare", "ids": "2101,3202"}}}
    lead["action"] = {"type": "api_call", "request": {"method": "POST", "path": "/api/ajax", "encoding": "form",
                                                       "body": {"action": "shop_lead"}}}
    cards = run_plan(drift_browser, shop, [{"tool": "compare", "page": "/"}, {"tool": "lead", "page": "/"}], tmp_path,
                     tools=[*TOOLS, compare, lead], read_posts=({"path": "/api/ajax", "body": {"action": "shop_compare"}},))

    assert cards[0].status == "ok" and cards[0].refused == [], cards[0].answer
    assert cards[1].status == "error" and "writes are off" in cards[1].refused[0]
    assert shop.writes() == [("POST", "/api/ajax")]   # the compare only


def test_a_form_plan_request_to_a_body_entry_path_goes_without_allow_writes(drift_browser, shop, tmp_path):
    """#748: a plan `request` with "encoding": "form" sends an urlencoded body, so a body entry lets the read go and
    still refuses the other action to the same path."""
    shop.api["/api/ajax"] = (200, "application/json", '{"ok": true}')
    entries = [{"request": {"method": "POST", "path": "/api/ajax", "encoding": "form", "body": {"action": action, "ids": 7}},
                "page": "/"} for action in ("shop_compare", "shop_lead")]
    cards = run_plan(drift_browser, shop, entries, tmp_path, read_posts=({"path": "/api/ajax", "body": {"action": "shop_compare"}},))

    assert cards[0].status == "ok" and cards[0].refused == [], cards[0].answer
    assert cards[1].status == "error" and "writes are off" in cards[1].refused[0]
    assert shop.writes() == [("POST", "/api/ajax")]   # the compare only
