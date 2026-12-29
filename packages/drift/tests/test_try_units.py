"""`webmcp-forge-try`, the parts that need no browser: the plan file, the write guard, the change summary, the report, the command line."""
from __future__ import annotations

import json
import re
from datetime import datetime

import pytest
from drift_support import SITE_ID, dom_tool, get_tool, manifest_of, post_tool
from webmcp_forge_drift import try_changes, try_cli
from webmcp_forge_drift.permission import InputError
from webmcp_forge_drift.try_guard import WritePolicy
from webmcp_forge_drift.try_plan import parse_plan, plan_origin, run_order
from webmcp_forge_drift.try_report import build_run, render_html, text_summary
from webmcp_forge_drift.try_run import VIEWPORT, Card, Live, click_selectors, moved_text, reads_only, session_options, short_answer

SITE = "http://localhost:8090"


# ---- the plan ----


def plan(*items) -> str:
    return json.dumps(list(items))


def test_a_plan_is_read_in_file_order_with_defaults():
    entries = parse_plan(plan({"tool": "a", "page": "/menu", "args": {"q": 1}, "note": "n"}, {"tool": "b"}), site_url=SITE)

    assert [e.tool for e in entries] == ["a", "b"]
    assert entries[0].page == "/menu" and entries[0].args == {"q": 1} and entries[0].note == "n"
    assert entries[1].page is None and entries[1].args == {} and not entries[1].cleanup and not entries[1].reload


def test_cleanup_entries_run_last_in_file_order_even_if_written_first():
    entries = parse_plan(plan({"tool": "c1", "page": "/", "cleanup": True}, {"tool": "a", "page": "/"}, {"tool": "c2", "cleanup": True},
                              {"tool": "b"}))

    assert [e.tool for e in run_order(entries)] == ["a", "b", "c1", "c2"]


def test_a_full_address_becomes_a_path_and_must_be_on_the_site():
    entries = parse_plan(plan({"tool": "a", "page": "http://localhost:8090/menu?x=1"}), site_url=SITE)
    assert entries[0].page == "/menu?x=1"
    with pytest.raises(InputError, match="not on the site"):
        parse_plan(plan({"tool": "a", "page": "https://evil.example/menu"}), site_url=SITE)


def test_the_site_can_come_from_the_first_full_address():
    assert plan_origin(plan({"tool": "a", "page": "/x"}, {"tool": "b", "page": "https://www.shop.example/p/1"})) == "https://www.shop.example"
    assert plan_origin(plan({"tool": "a", "page": "/x"})) is None


@pytest.mark.parametrize("text, message", [
    ("not json", "not valid JSON"),
    ("{}", "must be a JSON list"),
    ("[]", "must be a JSON list"),
    (plan("x"), "must be an object"),
    (plan({"page": "/"}), "exactly one of"),
    (plan({"tool": "a", "request": {"path": "/x"}, "page": "/"}), "exactly one of"),
    (plan({"tool": "a", "page": "/", "tpyo": 1}), "unknown keys"),
    (plan({"tool": "a b", "page": "/"}), "must be a tool name"),
    (plan({"tool": "a", "page": "menu"}), "must be a path"),
    (plan({"tool": "a", "page": "//evil.example/x"}), "must be a path"),
    (plan({"tool": "a", "page": "/", "args": []}), "`args` must be an object"),
    (plan({"tool": "a", "page": "/", "cleanup": "yes"}), "must be true or false"),
    (plan({"request": {"method": "TRACE", "path": "/x"}, "page": "/"}), "request method"),
    (plan({"request": {"path": "http://other.example/x"}, "page": "/"}), "not a full address"),
])
def test_a_bad_plan_says_what_is_wrong(text, message):
    with pytest.raises(InputError, match=message):
        parse_plan(text, site_url=SITE)


def test_a_request_entry_has_a_method_and_a_path():
    entry = parse_plan(plan({"request": {"method": "post", "path": "/cart/clear.js"}, "page": "/", "cleanup": True}))[0]

    assert entry.request == {"method": "POST", "path": "/cart/clear.js"} and entry.title == "POST /cart/clear.js" and entry.tool is None


# ---- the guard ----


def policy(site=SITE, **kw) -> WritePolicy:
    return WritePolicy(site_url=site, **kw)


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "get"])
def test_reads_always_pass_even_to_a_checkout_page(method):
    assert policy().refusal(method, "http://localhost:8090/checkout") is None
    assert policy().refusal(method, "https://tracker.example/pixel") is None


def test_a_write_is_refused_unless_writes_are_allowed():
    assert "writes are off" in policy().refusal("POST", "http://localhost:8090/api/waitlist")
    assert policy(allow_writes=True).refusal("POST", "http://localhost:8090/api/waitlist") is None


@pytest.mark.parametrize("url", [
    "https://shop.example/checkout", "https://shop.example/checkouts/abc", "https://shop.example/cart/checkout",
    "https://shop.example/contact", "https://shop.example/pages/contact-us", "https://shop.example/account/login",
    "https://shop.example/account", "https://shop.example/api/sign-up", "https://shop.example/signup", "https://shop.example/newsletter",
    "https://shop.example/api/subscribe", "https://shop.example/payment", "https://shop.example/%63heckout",
    "https://shop.example/Checkout", "https://shop.example/chat/send", "https://widget.intercom.io/messages",
    "https://tawk.to/v1/chat",
])
def test_the_never_list_is_refused_even_with_allow_writes(url):
    assert policy(site="https://shop.example", allow_writes=True).refusal("POST", url) is not None


@pytest.mark.parametrize("url", ["http://localhost:8090/cart/add.js", "http://localhost:8090/api/accounting", "http://localhost:8090/api/contactless/x"])
def test_ordinary_paths_are_not_caught_by_the_never_list(url):
    assert policy(allow_writes=True).refusal("POST", url) is None


def test_never_touch_of_the_site_record_is_refused_with_allow_writes():
    p = policy(allow_writes=True, never_touch=("/admin",))
    assert "never_touch" in p.refusal("POST", "http://localhost:8090/Admin/users")
    assert p.refusal("POST", "http://localhost:8090/api/x") is None


def test_an_order_write_is_refused_on_a_real_site_but_not_on_localhost():
    assert policy(allow_writes=True).refusal("POST", "http://localhost:8090/api/orders/quick") is None
    assert "order" in policy(site="https://shop.example", allow_writes=True).refusal("POST", "https://shop.example/api/orders")


def test_with_allow_writes_a_third_party_still_gets_nothing():
    p = policy(site="https://shop.example", allow_writes=True)
    assert "own host" in p.refusal("POST", "https://analytics.example/collect")
    assert p.refusal("POST", "https://shop.example/cart/add.js") is None


def test_allow_write_path_limits_writes_to_matching_paths():
    p = policy(allow_writes=True, allow_paths=(re.compile(r"^/cart/"),))
    assert p.refusal("POST", "http://localhost:8090/cart/add.js") is None
    assert "--allow-write-path" in p.refusal("POST", "http://localhost:8090/api/other")


CITY = "https://www.lakeside.example.com"
SEARCH = "/api/EventBoard/he/search"


@pytest.mark.parametrize("url", [f"https://api2.lakeside.example.com{SEARCH}", f"{CITY}{SEARCH}?page=2"])
def test_a_read_post_of_the_site_record_goes_without_allow_writes(url):
    """#386: a POST the site record lists in read_posts is a read, also on a sister host."""
    assert policy(site=CITY, read_posts=(SEARCH,)).refusal("POST", url) is None


@pytest.mark.parametrize("method, url", [
    ("POST", f"{CITY}/api/EventBoard/he/other"),        # a path not on the list
    ("POST", f"{CITY}{SEARCH}/"),                       # another spelling is another path
    ("PUT", f"{CITY}{SEARCH}"),                         # only a POST
    ("POST", f"https://evil.example{SEARCH}"),           # another site
])
def test_every_other_write_is_still_refused_with_read_posts(method, url):
    assert "writes are off" in policy(site=CITY, read_posts=(SEARCH,)).refusal(method, url)


def test_the_never_list_and_never_touch_win_over_read_posts():
    p = policy(site=CITY, read_posts=("/api/contact", "/admin/search"), never_touch=("/admin",))
    assert "contact" in p.refusal("POST", f"{CITY}/api/contact")
    assert "never_touch" in p.refusal("POST", f"{CITY}/admin/search")


def test_check_writes_down_what_it_refused():
    p = policy()
    assert p.check("POST", "http://localhost:8090/api/x?y=1") is True and p.check("GET", "http://localhost:8090/api/x") is False
    assert p.refused == ["POST localhost/api/x -> writes are off: pass --allow-writes to let a tool write"]


# ---- the change summary ----


def test_a_text_that_was_replaced_reads_old_to_new():
    raw = {"elements": [{"label": "span.cart-count", "added": ["1"], "removed": ["0"], "attrs": []}], "fields": []}
    assert try_changes.summarize(raw) == ['span.cart-count: "0" -> "1"']


def test_new_text_gone_text_attributes_and_fields():
    raw = {"elements": [{"label": "div.toast", "added": ["Added to cart"], "removed": [], "attrs": []},
                        {"label": "p.status", "added": [], "removed": ["Loading"], "attrs": []},
                        {"label": "details", "added": [], "removed": [], "attrs": ["open: (none) -> "]}],
           "fields": [{"label": "#Quantity-1", "before": "1", "after": "2"}]}

    assert try_changes.summarize(raw) == ['#Quantity-1: 1 -> 2', 'new text: "Added to cart" (in div.toast)',
                                          'text gone: "Loading" (in p.status)', "details: open: (none) -> "]


def test_text_that_left_and_came_back_is_not_a_change():
    raw = {"elements": [{"label": "p", "added": ["same", "new"], "removed": ["same"], "attrs": []}], "fields": []}
    assert try_changes.summarize(raw) == ['new text: "new" (in p)']
    assert try_changes.summarize({"elements": [{"label": "p", "added": ["x"], "removed": ["x"], "attrs": []}], "fields": []}) == []


def test_many_changes_are_cut_short_and_long_lines_are_cut():
    raw = {"elements": [{"label": f"li{i}", "added": ["x" * 400], "removed": [], "attrs": []} for i in range(50)], "fields": []}
    lines = try_changes.summarize(raw)

    assert len(lines) == try_changes.MAX_LINES + 1 and lines[-1] == "... and 20 more changes"
    assert all(len(line) <= try_changes.MAX_LINE for line in lines[:-1])
    assert try_changes.summarize(None) == [] and try_changes.summarize({}) == []


def test_boxes_keep_the_visible_rectangles_and_count_the_ones_off_screen():
    rect = {"x": 1, "y": 2, "w": 30, "h": 10}
    raw = {"elements": [{"label": "a", "added": ["t"], "removed": [], "attrs": [], "rects": [rect]},
                        {"label": "b", "added": ["t"], "removed": [], "attrs": [], "rects": [{"off": True}]},
                        {"label": "flicker", "added": ["t"], "removed": ["t"], "attrs": [], "rects": [rect]}],
           "fields": [{"label": "#q", "before": "1", "after": "2", "rect": rect}]}

    boxes, off = try_changes.boxes(raw)

    assert [b["label"] for b in boxes] == ["#q", "a"] and off == 1


def test_touches_are_listed_as_what_and_text():
    raw = {"touches": [{"what": "input#qty", "text": "fill: 2", "kind": "fill"}, {"what": "button.add", "text": "click", "kind": "click"}]}
    assert try_changes.touches(raw) == ["input#qty: fill: 2", "button.add: click"]


# ---- the answer ----


def test_short_answers():
    assert short_answer({"ok": True, "status": 200, "data": {"a": 1}}) == (True, 'ok (HTTP 200): {"a":1}')
    assert short_answer({"ok": True}) == (True, "ok")
    assert short_answer({"ok": False, "error": "form not found on this page"}) == (False, "error: form not found on this page")
    assert short_answer({"ok": False, "login_required": True, "error": "login"})[1] == "error: login (a login is needed)"
    assert short_answer("odd")[0] is False
    # #33: webmcp-forge-try answers the loader's "Allow?" no at once; the card says so plainly, not "bring the tab forward"
    unshown = {"ok": False, "approval_unavailable": True, "error": "the Allow? box could not be shown ..."}
    ok, text = short_answer(unshown)
    assert not ok and text.startswith("not run: the loader asked") and "no person answered" in text
    assert text.endswith("so nothing was sent")
    ok, text = short_answer({"cancelled": True, "reason": "user declined"})
    assert not ok and "webmcp-forge-try said no" in text and text.endswith("so nothing was sent")
    # a DOM tool asked during its run: the steps before the question ran, so "nothing was sent" would be wrong
    ok, text = short_answer({**unshown, "completed": 2})
    assert "the 2 steps before the question ran" in text and "nothing was sent" not in text
    assert "the 1 step before" in short_answer({"cancelled": True, "reason": "user declined", "completed": 1})[1]
    ok, text = short_answer({"ok": True, "data": "y" * 500})
    assert ok and len(text) < 200 and text.endswith("...")


def test_a_read_tool_that_answers_with_a_web_page_failed():
    """#688: since #581 the loader marks a whole web page where data was expected (`web_page`), and `ok` stays what the
    site said: a login page, or the site's own page for an address it no longer knows. For a read that is a failure."""
    login = {"ok": True, "status": 200, "web_page": True, "redirected_to": "/…", "data": "Log in to your account"}
    assert short_answer(login, read=True) == (
        False, "error: a read tool answered with a web page, not data, after a redirect to /… (HTTP 200): Log in to your account")
    assert short_answer({"ok": True, "status": 200, "web_page": True, "data": ""}, read=True) == (
        False, "error: a read tool answered with a web page, not data (HTTP 200)")
    # a write keeps its ok: a form POST that ends on a thank-you page did work
    assert short_answer({**login, "data": "Thank you!"}) == (True, "ok (HTTP 200): Thank you!")


def test_which_tools_only_read():
    """#688: a GET api_call, or a POST that went as a read during its call (the guard let it go for read_posts, #386);
    never a form, DOM or other POST."""
    assert reads_only(get_tool("get_menu", "/api/menu"), posted_read=False)
    assert reads_only(post_tool("search", "/api/search"), posted_read=True)
    assert not reads_only(post_tool("book", "/api/book"), posted_read=False)
    assert not reads_only(dom_tool("open_menu", [{"op": "click", "selector": "#menu"}]), posted_read=True)
    assert not reads_only(None, posted_read=True)


def test_the_guard_writes_down_each_post_that_went_as_a_read():
    """#688, Codex review: the read is judged by the address the browser really sent (the loader's own rules for its
    inputs: String(7.0) is "7", {{item-id}} is no placeholder, Hebrew is %-encoded), as the guard sees it."""
    policy = WritePolicy(site_url="https://www.lakeside.example.com",
                         read_posts=("/api/אירועים/search", "/api/7/search", "/api/EventBoard/he/search"))
    sent = ["https://www.lakeside.example.com/api/%D7%90%D7%99%D7%A8%D7%95%D7%A2%D7%99%D7%9D/search",
            "https://www.lakeside.example.com/api/7/search",
            "https://api2.lakeside.example.com/api/EventBoard/he/search"]
    for url in sent:
        assert policy.check("POST", url) is False
    assert policy.check("POST", "https://www.lakeside.example.com/api/7.0/search") is True   # not listed: a write, refused
    assert policy.check("GET", "https://www.lakeside.example.com/api/7/search") is False      # a GET is not a read POST
    assert policy.reads_sent == sent


def test_a_web_page_with_a_status_that_is_not_ok_is_a_web_page_too():
    """#688, Codex review: a final HTTP 300 page has ok false (the loader keeps the site's ok) and web_page true."""
    assert short_answer({"ok": False, "status": 300, "web_page": True, "data": "Choose a language"}, read=True) == (
        False, "error: a read tool answered with a web page, not data (HTTP 300): Choose a language")


# ---- a click that moved the page (#337) ----

LINK_THEN_FILTERS = dom_tool("browse_events_list", [
    {"op": "click", "selector": "section > app-ui-button > a"}, {"op": "click", "selector": "#filters"},
    {"op": "select", "selector": "#interest", "value": "music"}, {"op": "click", "selector": "#apply"},
    {"op": "click", "selector": ".next"}, {"op": "extract", "selector": ".event"}])


def test_the_page_watcher_gets_the_click_steps_of_a_dom_tool_only():
    assert click_selectors(LINK_THEN_FILTERS) == [[0, "section > app-ui-button > a"], [1, "#filters"], [3, "#apply"], [4, ".next"]]
    assert click_selectors(get_tool("g", "/api/x")) == [] and click_selectors(None) == []


def test_a_click_that_moved_the_page_names_the_step_the_page_and_the_steps_that_did_not_run():
    assert moved_text(LINK_THEN_FILTERS, 0, "/event-board", answered=False) == (
        'a click moved the page to /event-board during step 1 (click "section > app-ui-button > a"), '
        "so the 5 later steps did not run")
    assert moved_text(LINK_THEN_FILTERS, 3, "/x", answered=False).startswith('a click moved the page to /x during step 4 (click "#apply"), so the 2 later')


def test_one_later_step_and_no_later_step_read_right():
    tool = dom_tool("t", [{"op": "fill", "selector": "#q", "value": "1"}, {"op": "click", "selector": "#go"},
                          {"op": "fill", "selector": "#r", "value": "2"}])
    assert moved_text(tool, 1, "/other", answered=False).endswith("so the 1 later step did not run")
    last = dom_tool("t", [{"op": "fill", "selector": "#q", "value": "1"}, {"op": "click", "selector": "#go"}])
    assert moved_text(last, 1, "/other", answered=False) == (
        'a click moved the page to /other during step 2 (click "#go"), the last step, before the tool could answer')


def test_when_no_click_step_was_seen_it_says_only_that_the_page_moved():
    # no click on a click step's element (an api_call tool, the page's own script): say what is known, guess nothing
    assert moved_text(LINK_THEN_FILTERS, None, "/event-board", answered=False) == "the page moved to /event-board before the tool answered"
    assert moved_text(None, None, "/x", answered=False) == "the page moved to /x before the tool answered"
    assert moved_text(LINK_THEN_FILTERS, 99, "/x", answered=False) == "the page moved to /x before the tool answered"


def test_a_tool_that_answered_after_the_page_moved_says_the_later_steps_ran_on_the_page_being_left():
    assert moved_text(LINK_THEN_FILTERS, 0, "/event-board", answered=True) == (
        'a click moved the page to /event-board during step 1 (click "section > app-ui-button > a"): '
        "the 5 later steps were run on the page being left, so what they did or read is from that page, not from /event-board")
    assert moved_text(LINK_THEN_FILTERS, None, "/event-board", answered=True) is None
    assert moved_text(LINK_THEN_FILTERS, 5, "/event-board", answered=True) is None      # step 6 is an extract, not a click: index 5 is the last step


def test_an_error_answer_after_the_page_moved_gives_no_count_of_steps_that_ran():
    # the loader stopped at some step on the page being left; how many ran is not known here
    assert moved_text(LINK_THEN_FILTERS, 0, "/event-board", answered=True, ok=False) == (
        'a click moved the page to /event-board during step 1 (click "section > app-ui-button > a"): '
        "the loader's answer is about the page being left, not about /event-board")
    last = dom_tool("t", [{"op": "click", "selector": "#send"}])
    assert moved_text(last, 0, "/done", answered=True, ok=False).endswith("the loader's answer is about the page being left, not about /done")


# ---- the report ----


def card(**kw) -> Card:
    base = dict(index=1, total=2, title="add_to_cart", kind="tool", page="/p/1", args={"qty": 2}, note="adds <two>", status="ok",
                answer="ok (HTTP 200)", seconds=0.4, requests=[{"method": "POST", "path": "/cart/add.js", "status": 200}],
                refused=["POST localhost/checkout -> never"], changes=['span.badge: "0" -> "1"'], before="shots/01-before.png",
                after="shots/01-after.png", off_screen=1, notes=["a note"])
    base.update(kw)
    return Card(**base)


def make_run(*cards: Card) -> dict:
    now = datetime(2026, 11, 4, 12, 0, 0)
    return build_run(site_id="s", site_url=SITE, manifest_source="m.json", manifest_sha256="a" * 64, loader_source="l.js",
                     loader_sha256="b" * 64, cards=list(cards), options={"allow_writes": True}, started=now, finished=now,
                     trace="out/try/s/1/trace.zip", videos=["video/x.webm"])


def test_the_report_has_one_card_per_tool_with_every_part():
    page = render_html(make_run(card(), card(index=2, title="get_cart", status="error", answer="error: boom", cleanup=True)))

    assert page.count('<section class="card') == 2
    for part in ("add_to_cart", "ok (HTTP 200)", "/cart/add.js", "POST localhost/checkout -&gt; never", 'span.badge: &quot;0&quot; -&gt; &quot;1&quot;',
                 'src="shots/01-before.png"', 'src="shots/01-after.png"', "1 more are off screen", "clean-up", "error: boom",
                 "uv run playwright show-trace out/try/s/1/trace.zip", "video/x.webm"):
        assert part in page, part


def test_every_card_has_a_stable_anchor_that_webmcp_forge_run_links_to():
    page = render_html(make_run(card(), card(index=2, title="get_cart")))

    assert 'id="tool-1"' in page and 'id="tool-2"' in page and 'href="#tool-2"' in page


def test_the_report_escapes_what_the_site_and_the_plan_say():
    page = render_html(make_run(card(answer="<script>alert(1)</script>", title="<b>x</b>")))

    assert "<script>alert" not in page and "&lt;script&gt;alert(1)" in page and "adds &lt;two&gt;" in page and "<b>x</b>" not in page


def test_the_run_data_counts_failures_and_sets_the_exit_code():
    run = make_run(card(), card(index=2, status="error"))

    assert run["exit_code"] == 1 and run["counts"] == {"planned": 2, "ok": 1, "failed": 1, "skipped": 0} and run["tools"][0]["title"] == "add_to_cart"
    assert make_run(card())["exit_code"] == 0
    assert "1 of 2 answered ok" in text_summary(run)
    json.dumps(run)       # try.json can be written


# ---- the command line ----


@pytest.fixture
def files(tmp_path):
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps(manifest_of(SITE, [get_tool("get_menu", "/api/menu"), post_tool("join", "/api/join")])), encoding="utf-8")
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps([{"tool": "get_menu", "page": "/menu"}, {"tool": "join", "args": {"email": "a@b.c"}},
                                     {"request": {"method": "POST", "path": "/api/reset"}, "cleanup": True}]), encoding="utf-8")
    return tmp_path, manifest, plan_file


def args(files, *more):
    tmp, manifest, plan_file = files
    return [SITE_ID, "--manifest", str(manifest), "--plan", str(plan_file), "--site", SITE, "--out", str(tmp / "out"), *more]


@pytest.mark.parametrize("more, approve", [([], True), (["--no-approval"], False)])
def test_no_approval_reaches_the_policy(files, more, approve):
    """--no-approval: the "Allow?" box gets no, also with --allow-writes (a job check of a case that is not dry)."""
    parsed = try_cli._parser().parse_args(args(files, "--allow-writes", *more))
    assert try_cli._policy(parsed, SITE)[0].approve is approve


def test_dry_run_prints_the_plan_and_opens_nothing(files, capsys, monkeypatch):
    monkeypatch.setattr(try_cli, "launched_browser", lambda **kw: pytest.fail("a dry run must not start a browser"))

    assert try_cli.main(args(files, "--dry-run", "--allow-writes")) == 0

    out = capsys.readouterr().out
    assert "Dry run: 3 entries" in out and "get_menu" in out and "request POST /api/reset (clean-up)" in out and "writes allowed" in out
    assert not (files[0] / "out").exists()


def test_a_tool_that_is_not_in_the_manifest_is_a_plan_error_and_is_not_run(files, capsys):
    files[2].write_text(json.dumps([{"tool": "not_there", "page": "/"}]), encoding="utf-8")

    assert try_cli.main(args(files, "--dry-run")) == 1
    out = capsys.readouterr().out
    assert "NOT RUN: unknown tool" in out and "Plan check: 1 problem" in out


def test_a_write_request_needs_allow_writes(files, capsys):
    assert try_cli.main(args(files, "--dry-run")) == 2
    assert "a POST request is a write: pass --allow-writes" in capsys.readouterr().err


def test_a_request_to_a_read_post_of_the_permission_file_needs_no_allow_writes(files, capsys, tmp_path):
    record = tmp_path / "permission.json"
    record.write_text(json.dumps({"site": SITE, "approved_by": "Dana", "date": "2026-11-13", "read_posts": ["/api/reset"]}), encoding="utf-8")

    assert try_cli.main(args(files, "--dry-run", "--permission", str(record))) == 0


def test_a_non_ascii_read_post_in_the_plan_is_read_as_the_browser_sends_it(files, tmp_path):
    """Codex review: the plan check must compare the path the browser sends (%-encoded), as the guard does."""
    files[2].write_text(json.dumps([{"request": {"method": "POST", "path": "/api/א/search"}, "page": "/"}]), encoding="utf-8")
    record = tmp_path / "permission.json"
    record.write_text(json.dumps({"site": SITE, "approved_by": "Dana", "date": "2026-11-13", "read_posts": ["/api/א/search"]}), encoding="utf-8")

    assert try_cli.main(args(files, "--dry-run", "--permission", str(record))) == 0


@pytest.mark.parametrize(("encoding", "action", "code"), [
    ("form", "read", 0),       # the body holds the named field: a read
    ("form", "write", 2),      # the other action to the same path: a write
    ("json", "read", 2),       # a JSON body never matches a body entry
    ("form", "read?ACTION=write", 2),   # the query holds the field too (#748 review)
])
def test_a_plan_request_to_a_body_entry_path_is_checked_with_its_body(files, capsys, tmp_path, encoding, action, code):
    """#748: the up-front plan check gives the request's body to the read_posts rule (#712)."""
    action, _, query = action.partition("?")
    files[2].write_text(json.dumps([{"request": {"method": "POST", "path": "/api/do" + (f"?{query}" if query else ""),
                                                 "encoding": encoding, "body": {"action": action, "ids": 7}}, "page": "/"}]),
                        encoding="utf-8")
    record = tmp_path / "permission.json"
    record.write_text(json.dumps({"site": SITE, "approved_by": "Dana", "date": "2026-11-13",
                                  "read_posts": [{"path": "/api/do", "body": {"action": "read"}}]}), encoding="utf-8")

    assert try_cli.main(args(files, "--dry-run", "--permission", str(record))) == code
    assert ("pass --allow-writes" in capsys.readouterr().err) == bool(code)


@pytest.mark.parametrize("req", [
    {"method": "POST", "path": "/a", "encoding": "xml", "body": {}},
    {"method": "POST", "path": "/a", "encoding": "form", "body": {"a": {"b": 1}}},
    {"method": "POST", "path": "/a", "encoding": "form", "body": [1]},
])
def test_a_form_request_needs_a_flat_object_body(req):
    with pytest.raises(InputError, match="encoding"):
        parse_plan(json.dumps([{"request": req, "page": "/"}]).encode())


def test_a_site_that_is_not_localhost_needs_the_site_record_and_its_never_touch_is_kept(files, capsys, tmp_path):
    manifest = tmp_path / "shop.json"
    manifest.write_text(json.dumps(manifest_of("https://shop.example", [get_tool("get_menu", "/api/menu")])), encoding="utf-8")
    plan_file = tmp_path / "shop-plan.json"
    plan_file.write_text(json.dumps([{"tool": "get_menu", "page": "https://shop.example/admin/x"}]), encoding="utf-8")
    base = [SITE_ID, "--manifest", str(manifest), "--plan", str(plan_file), "--dry-run"]

    assert try_cli.main(base) == 2 and "needs the owner's permission record" in capsys.readouterr().err

    record = tmp_path / "permission.json"
    record.write_text(json.dumps({"site": "https://shop.example", "approved_by": "Dana", "date": "2026-11-01", "never_touch": ["/admin"]}), encoding="utf-8")
    assert try_cli.main([*base, "--permission", str(record)]) == 2
    assert "never_touch" in capsys.readouterr().err


@pytest.mark.parametrize("more, message", [
    (["--slow-ms", "-1"], "--slow-ms must be 0 or more"),
    (["--allow-write-path", "^/cart/"], "only makes sense with --allow-writes"),
    (["--allow-writes", "--allow-write-path", "("], "not a valid pattern"),
])
def test_bad_options_exit_2(files, capsys, more, message):
    assert try_cli.main(args(files, "--dry-run", *more)) == 2
    assert message in capsys.readouterr().err


def test_the_viewport_matches_the_explorers_window():
    from pathlib import Path

    assert (VIEWPORT["width"], VIEWPORT["height"]) == (1366, 900)
    assert session_options(Live(), Path("v"), None)["record_video_size"] == VIEWPORT


# ---- the plan check ----

from webmcp_forge_drift.try_check import check_plan, fits  # noqa: E402
from webmcp_forge_drift.try_tool import describe_tool, group_requests  # noqa: E402

CHECK_MANIFEST = manifest_of(SITE, [
    get_tool("anywhere", "/api/a"),
    get_tool("product_only", "/api/p/{{id}}", available_on=["/products/{id}"], required=["id"], properties={"id": {"type": "integer"}}),
    get_tool("menu_only", "/api/m", available_on=["/menu", "/menu/{id}-{slug}"]),
])


def checked(*items, pages=None):
    return check_plan(parse_plan(json.dumps(list(items)), site_url=SITE), CHECK_MANIFEST, pages)


def test_a_page_that_fits_the_tools_routes_passes_and_a_query_is_ignored():
    entries, issues = checked({"tool": "product_only", "page": "/products/12?variant=3"}, {"tool": "menu_only", "page": "/menu/1-margherita"},
                              {"tool": "anywhere", "page": "/whatever"})

    assert issues == [] and [e.skip for e in entries] == [None, None, None]


def test_a_wrong_page_is_a_plan_error_and_that_entry_is_not_run():
    entries, issues = checked({"tool": "product_only", "page": "/collections/dryers"}, {"tool": "anywhere", "page": "/"})

    assert len(issues) == 1 and issues[0].number == 1 and "wrong page" in issues[0].text and "/products/{id}" in issues[0].text
    assert entries[0].skip and entries[1].skip is None


def test_an_unknown_tool_is_a_plan_error():
    entries, issues = checked({"tool": "typo_tool", "page": "/"})

    assert "unknown tool" in issues[0].text and entries[0].skip


def test_an_entry_without_a_page_gets_one():
    entries, issues = checked({"tool": "anywhere"}, {"tool": "menu_only"}, {"tool": "product_only"}, {"tool": "anywhere"},
                              pages={"/products/{id}": "/products/9"})

    assert issues == []
    # no routes: the home page; a plain route; the drift file's page for a placeholder route; the page of the entry before
    assert [e.page for e in entries] == ["/", "/menu", "/products/9", "/products/9"]


def test_an_entry_without_a_page_and_no_way_to_find_one_is_a_plan_error():
    entries, issues = checked({"tool": "product_only"})

    assert "no page" in issues[0].text and entries[0].skip


def test_the_page_of_the_entry_before_is_kept_when_the_tool_fits_there():
    entries, _ = checked({"tool": "menu_only", "page": "/menu"}, {"tool": "anywhere"})

    assert entries[1].page == "/menu"


def test_cleanup_entries_are_numbered_by_the_file_but_checked_last():
    entries, issues = checked({"tool": "typo", "page": "/", "cleanup": True}, {"tool": "anywhere", "page": "/"})

    assert issues[0].number == 1 and [e.tool for e in entries] == ["anywhere", "typo"]


# ---- what the tool is, and the three request lists ----


def test_describe_an_api_tool_with_where_each_value_comes_from():
    tool = CHECK_MANIFEST["tools"][1]

    info = describe_tool(tool, {"id": 5})
    assert info["kind"] == "api_call" and info["request"] == "GET /api/p/{{id}}" and info["sources"] == {"id": "the input"}
    assert info["available_on"] == ["/products/{id}"] and info["schema"] == "id: integer (required)"
    assert "not in the input" in describe_tool(tool, {})["sources"]["id"]


def test_describe_a_dom_tool_lists_its_steps():
    tool = dom_tool("t", [{"op": "fill", "selector": "#q", "value": "{{q}}"}, {"op": "click", "selector": "button > div"}], consequential=True)

    info = describe_tool(tool, {})
    assert info["steps"] == ["fill #q = {{q}}", "click button > div"] and info["consequential"] and info["schema"] == "no input"


def test_requests_fall_into_sent_reaction_and_background():
    rows = [{"method": "GET", "path": "/api/x", "type": "fetch", "initiator": "loader"},
            {"method": "GET", "path": "/api/y", "type": "fetch", "initiator": "other"},
            {"method": "POST", "path": "/collect", "type": "fetch", "initiator": "other", "other_host": "px.example", "failed": "net::ERR_BLOCKED_BY_CLIENT"}]

    grouped = group_requests(rows, "dom_simulation")
    assert [g["group"] for g in grouped] == ["sent", "reaction", "background"] and grouped[2]["refused"] is True
    # a site wrapper around fetch, called by the loader, still counts as the tool's for an api tool; not for a dom tool
    wrapped = [{"method": "GET", "path": "/api/z", "type": "fetch", "initiator": "loader-below"}]
    assert group_requests(wrapped, "api_call")[0]["group"] == "sent" and group_requests(wrapped, "dom_simulation")[0]["group"] == "reaction"
    assert group_requests([{"method": "GET", "path": "/cart.js?x=1", "type": "fetch"}], "request", "/cart.js")[0]["group"] == "sent"
    assert group_requests([{"method": "POST", "path": "/go", "type": "document"}], "declarative_form")[0]["group"] == "sent"


def test_only_the_first_matching_request_is_the_tools_for_a_form_and_a_plan_request():
    docs = [{"method": "GET", "path": "/a", "type": "document"}, {"method": "GET", "path": "/pixel", "type": "document"}]
    assert [g["group"] for g in group_requests(docs, "declarative_form")] == ["sent", "reaction"]
    twice = [{"method": "GET", "path": "/cart.js", "type": "fetch"}, {"method": "GET", "path": "/cart.js?t=1", "type": "fetch"}]
    assert [g["group"] for g in group_requests(twice, "request", "/cart.js")] == ["sent", "reaction"]


def test_a_hop_guard_that_cannot_start_stops_the_session_and_leaves_nothing_open():
    """#386: a run that may write never runs without the redirect-hop guard; a failed start closes what it opened."""
    from playwright.sync_api import Error as PlaywrightError

    from webmcp_forge_drift.try_run import TrySession

    closed = []

    class Context:
        def __getattr__(self, name):
            return lambda *a, **k: closed.append("context") if name == "close" else None

    class Cdp:
        def on(self, *a):
            pass

        def send(self, *a):
            raise PlaywrightError("Fetch.enable failed")

        def detach(self):
            closed.append("cdp")

    class Browser:
        def new_context(self, **k):
            return Context()

        def new_browser_cdp_session(self):
            return Cdp()

    with pytest.raises(RuntimeError, match="redirect-hop guard could not start"):
        TrySession(Browser(), policy=policy(read_posts=("/api/search",)), site_url=SITE, site_id=SITE_ID,
                   manifest_bytes=b"{}", loader_bytes=b"")
    assert sorted(closed) == ["cdp", "context"]



def test_a_body_entry_reads_the_body_and_a_hop_without_one_is_refused():
    """#712: the laptop shop's admin-ajax.php holds the compare (a read) and the cart (a write)."""
    p = policy(site="https://www.laptops.example.com",
               read_posts=({"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}},))
    url, form = "https://www.laptops.example.com/wp-admin/admin-ajax.php", "application/x-www-form-urlencoded"
    assert p.check("POST", url, "action=shop_compare&ids=1", form) is False
    assert p.reads_sent == [url]
    assert p.check("POST", url, "action=add_item_to_cart", form) is True
    assert p.check("POST", url) is True   # a redirect hop: no body
    assert all("writes are off" in line for line in p.refused) and len(p.refused) == 2


PLAIN_BOX = 'An AI agent wants to: Send a lead for "Dana".\n  name: "Dana"\n\nTechnical: send_lead (POST /api/lead)\n  name: "Dana"\n\nAllow?'
OLD_BOX = "An AI agent wants to run send_lead (POST /api/lead):\n\n  name: Dana\n\nAllow?"
HARD_BOX = PLAIN_BOX.replace("\n\nTechnical", "\n\nThis looks hard to undo: pay.\n\nTechnical")


@pytest.mark.parametrize("kind, message, site, more, yes", [
    ("confirm", PLAIN_BOX, "http://localhost:8090", {}, True),                    # #726: with an approval sentence
    ("confirm", OLD_BOX, "http://localhost:8090", {}, True),                      # without one
    ("confirm", PLAIN_BOX, "http://localhost:8090", {"approve": False}, False),   # --no-approval
    ("confirm", PLAIN_BOX, "http://localhost:8090", {"allow_writes": False}, False),
    ("confirm", HARD_BOX, "https://shop.example", {}, False),                     # a real site: never "hard to undo"
    ("confirm", PLAIN_BOX, "https://shop.example", {}, True),
    ("alert", PLAIN_BOX, "http://localhost:8090", {}, False),                     # the site's own boxes
    ("prompt", PLAIN_BOX, "http://localhost:8090", {}, False),
    ("confirm", "An AI agent wants to: reset your saved data?", "http://localhost:8090", {}, False),
    ("confirm", "An AI agent wants toaster settings.\n\nAllow?", "http://localhost:8090", {}, False),
])
def test_only_the_loaders_allow_box_gets_yes(kind, message, site, more, yes):
    from webmcp_forge_drift.try_run import says_yes

    assert says_yes(policy(site=site, **{"allow_writes": True, **more}), kind, message) is yes


@pytest.mark.parametrize("body, marked", [("action=search&q=x", True), ("action=submit&q=x", False)])
def test_a_listed_read_post_is_marked_in_the_report(body, marked):
    """The bench does not count a POST the site record lists as a read as a lead (read_post on the request)."""
    from types import SimpleNamespace

    from webmcp_forge_drift.try_run import TrySession
    site = "https://laptops.example/"
    me = SimpleNamespace(site_url=site, initiators={},
                         policy=policy(site, read_posts=({"path": "/api/", "body": {"action": "search"}},)))
    request = SimpleNamespace(url=site + "api/", method="POST", resource_type="fetch", post_data=body,
                              post_data_buffer=body.encode(), headers={"content-type": "application/x-www-form-urlencoded"})
    assert TrySession._entry(me, request).get("read_post", False) is marked


def test_an_answer_without_a_picked_field_failed():
    """#4: the loader names the picked fields that the answer does not have."""
    answer = {"ok": True, "status": 200, "missing_fields": ["date", "name"], "data": []}
    assert short_answer(answer) == (False, "error: the answer has no field date, name (HTTP 200)")


def test_a_page_error_is_shown_first():
    """#3: the steps ran, so the tool is ok, but the person must see what the page said."""
    out = {"ok": True, "steps": 2, "data": {"page_changes": ["Total: 290"], "page_errors": ["The phone number is not valid"]}}
    assert short_answer(out) == (True, "ok, but the page shows an error: The phone number is not valid")
