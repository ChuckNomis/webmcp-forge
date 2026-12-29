"""How often tools may run (#125): an agent stuck in a loop cannot flood the site.

Short story: an agent calls `search_rooms` with a wrong date, gets a 400, and tries again 30 times a
second. Four rules stop it, all checked before anything is asked or sent:

1. A window per tool and one for all tools: at most 10 calls per tool and 30 in all in 10 seconds
   (`rate_limited` with `retry_after_ms`).
2. A tool the person must approve runs once at a time (`already running`).
3. A tool that failed 5 times in a row pauses for 30 seconds (`tool paused after repeated failures`).
4. After 500 calls on one page load every tool refuses until a reload.

The numbers come from `window.__webmcpForgeLoaderOptions.rateLimit`; these tests set small ones.
`window.__webmcpForgeLoader.stats` shows the counts.
"""
from __future__ import annotations

import time

import pytest
from test_bridge import bridge_tool, open_with_bridge
from test_form import HANDLED, form_tool, open_form
from test_loader import CSRF_META, JSON_TYPE, api_fetches, api_tool, call_tool, console, dismiss, manifest, on, push, set_meta

# The test site's path that holds a request open (conftest.py). Not imported from conftest: in a
# run of several parts that name means another part's conftest (test_no_conftest_imports.py).
NEVER_ANSWERS = "/api/never-answers"

# Runs a tool with a client whose "Allow?" (requestUserInteraction) takes `waitMs` before the box opens, without
# waiting for the call: the browser's own question does not block the page the way confirm() does. The test says yes.
START_WITH_SLOW_YES = """([name, waitMs]) => {
  const client = { requestUserInteraction: (ask) => new Promise((r) => setTimeout(() => r(ask()), waitMs)) };
  window.__first = window.__tools[name].execute({}, client).then((out) => JSON.parse(out.content[0].text));
}"""

pytestmark = pytest.mark.browser

OK = (200, JSON_TYPE, '{"rooms": []}')
BAD = (400, JSON_TYPE, '{"error": "bad date"}')
SEARCH = api_tool("search_rooms", "GET", "/api/room")
OTHER = api_tool("get_offices", "GET", "/api/offices")
BROKEN = api_tool("broken", "GET", "/api/broken")


def limits(**rate_limit) -> dict:
    return {"rateLimit": rate_limit}


def result(page, name: str, args: dict | None = None) -> dict:
    out = call_tool(page, name, args or {})
    assert "result" in out, out
    return out["result"]


def stats(page) -> dict:
    return page.evaluate("window.__webmcpForgeLoader.stats")


# ---- 1. calls per window ----

def test_the_default_lets_ten_calls_of_one_tool_through_and_refuses_the_eleventh(loader_page):
    page = loader_page(manifest(SEARCH), {"/api/room": OK})

    outs = [result(page, "search_rooms") for _ in range(11)]

    assert all(out["ok"] for out in outs[:10])
    assert outs[10]["ok"] is False and outs[10]["error"] == "rate_limited"
    assert 0 < outs[10]["retry_after_ms"] <= 10_000
    assert len(api_fetches(page)) == 10      # the refused call sent nothing


def test_a_tool_runs_again_once_its_window_has_room(loader_page):
    page = loader_page(manifest(SEARCH), {"/api/room": OK}, options=limits(perTool=[2, 600]))

    first = [result(page, "search_rooms") for _ in range(3)]
    time.sleep(first[2]["retry_after_ms"] / 1000 + 0.05)
    later = result(page, "search_rooms")

    assert [out["ok"] for out in first] == [True, True, False] and first[2]["retry_after_ms"] <= 600
    assert later["ok"] is True


def test_the_total_window_counts_every_tool(loader_page):
    page = loader_page(manifest(SEARCH, OTHER), {"/api/room": OK, "/api/offices": OK},
                       options=limits(total=[3, 10_000]))

    outs = [result(page, name) for name in ("search_rooms", "get_offices", "search_rooms", "get_offices")]

    assert [out["ok"] for out in outs] == [True, True, True, False]
    assert outs[3]["error"] == "rate_limited"


def test_a_tool_the_person_must_approve_runs_once_at_a_time(loader_page):
    slow = api_tool("book", "POST", NEVER_ANSWERS, consequential=True, body={"a": "b"})
    page = loader_page(manifest(slow), options={"fetchTimeoutMs": 800})
    page.on("dialog", lambda dialog: dialog.accept())

    page.evaluate("() => { window.__first = window.__tools.book.execute({}); }")   # not awaited
    page.wait_for_function("window.__fetches.some((f) => f.url.includes('never-answers'))")
    second = result(page, "book")
    first = page.evaluate("window.__first.then((out) => JSON.parse(out.content[0].text))")
    third = page.evaluate("window.__tools.book.execute({}).then((out) => JSON.parse(out.content[0].text))")

    assert second == {"ok": False, "error": "already running"}
    assert first == {"ok": False, "error": "timeout"} and third == {"ok": False, "error": "timeout"}  # it ran again


def test_a_tool_without_approval_may_run_twice_at_once(loader_page):
    slow = api_tool("slow_read", "GET", NEVER_ANSWERS)
    page = loader_page(manifest(slow), options={"fetchTimeoutMs": 800})

    both = page.evaluate("""Promise.all([window.__tools.slow_read.execute({}), window.__tools.slow_read.execute({})])
      .then((outs) => outs.map((out) => JSON.parse(out.content[0].text)))""")

    assert both == [{"ok": False, "error": "timeout"}] * 2


def test_a_tool_the_loader_finds_risky_runs_once_at_a_time_too(loader_page):
    drop = api_tool("drop_note", "DELETE", "/api/note")                  # not consequential, but a DELETE
    page = loader_page(manifest(drop), {"/api/note": OK})
    page.on("dialog", lambda dialog: dialog.accept())

    page.evaluate(START_WITH_SLOW_YES, ["drop_note", 500])
    second = result(page, "drop_note")                                   # while "Allow?" is still open
    first = page.evaluate("window.__first")

    assert second == {"ok": False, "error": "already running"}
    assert first["ok"] is True and len(api_fetches(page)) == 1


def test_a_bridge_call_that_runs_on_after_its_timeout_keeps_the_tool_busy(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("pay_invoice", "slowPay"), options={"fetchTimeoutMs": 300})
    page.on("dialog", lambda dialog: dialog.accept())
    page.evaluate("""() => { window.__toolBridge.slowPay = () => new Promise((r) => setTimeout(() => r({ paid: true }), 1200)); }""")

    first = result(page, "pay_invoice")
    second = result(page, "pay_invoice")                                 # the page is still paying
    time.sleep(1.2)
    third = result(page, "pay_invoice")

    assert first == {"ok": False, "error": "timeout"}
    assert second == {"ok": False, "error": "already running"}
    assert third == {"ok": False, "error": "timeout"}                    # it ran again once the first ended


def test_a_form_stays_busy_until_it_is_submitted(loader_page):
    page = open_form(loader_page, manifest(form_tool("send_message", consequential=True)), body=HANDLED)
    page.on("dialog", lambda dialog: dialog.accept())

    outs = page.evaluate("""async () => {
      const run = () => window.__tools.send_message.execute({ name: "Ann" }).then((o) => JSON.parse(o.content[0].text));
      const running = run();
      const second = await run();                                        // the page's own code has the form, and the tool looks at the page
      const first = await running;
      const third = await run();
      return [first, second, third];
    }""")

    assert outs[0]["ok"] is True and outs[2]["ok"] is True
    assert outs[1] == {"ok": False, "error": "already running"}


# ---- 2. pause after repeated failures ----

def test_five_failures_in_a_row_pause_the_tool(loader_page):
    page = loader_page(manifest(BROKEN, SEARCH), {"/api/broken": BAD, "/api/room": OK},
                       options=limits(pauseMs=3000))

    fails = [result(page, "broken") for _ in range(5)]
    paused = result(page, "broken")
    other = result(page, "search_rooms")

    assert all(out["ok"] is False and out["status"] == 400 for out in fails)
    assert paused["ok"] is False and paused["error"] == "tool paused after repeated failures"
    assert 0 < paused["retry_after_ms"] <= 3000
    assert other["ok"] is True                              # only the failing tool is paused
    assert sum("/api/broken" in f["url"] for f in api_fetches(page)) == 5
    assert stats(page)["paused"] == ["broken"]

    time.sleep(paused["retry_after_ms"] / 1000 + 0.05)
    assert result(page, "broken")["status"] == 400           # after the pause it is sent again
    assert stats(page)["paused"] == []


def test_one_success_starts_the_count_again(loader_page):
    answers = iter([BAD] * 4 + [OK] + [BAD] * 4)
    page = loader_page(manifest(BROKEN), {"/api/broken": lambda req: next(answers)})

    outs = [result(page, "broken") for _ in range(9)]

    assert all("status" in out for out in outs)              # nine sent, none paused


def test_bad_input_counts_as_a_failure(loader_page):
    room = api_tool("get_room", "GET", "/api/room/{{roomid}}", properties={"roomid": {"type": "integer"}},
                    required=["roomid"])
    page = loader_page(manifest(room), options=limits(failures=3))

    outs = [result(page, "get_room", {"roomid": "three"}) for _ in range(4)]

    assert all("input is not valid" in out["error"] for out in outs[:3])
    assert outs[3]["error"] == "tool paused after repeated failures"


def test_a_no_or_a_cancel_is_not_a_failure(loader_page):
    tool = api_tool("book", "POST", "/api/book", consequential=True, body={"a": "b"})
    page = loader_page(manifest(tool), {"/api/book": OK}, options=limits(failures=2))
    page.on("dialog", lambda dialog: dismiss(dialog))

    outs = [result(page, "book") for _ in range(4)]

    assert outs == [{"cancelled": True, "reason": "user declined"}] * 4


def test_an_agent_cancel_is_not_a_failure(loader_page):
    slow = api_tool("slow_read", "GET", NEVER_ANSWERS)
    page = loader_page(manifest(slow), options=limits(failures=2))

    outs = page.evaluate("""async () => {
      const outs = [];
      for (let i = 0; i < 3; i++) {
        const ctl = new AbortController();
        setTimeout(() => ctl.abort(), 100);
        outs.push(JSON.parse((await window.__tools.slow_read.execute({}, { signal: ctl.signal })).content[0].text));
      }
      return outs;
    }""")

    assert outs == [{"ok": False, "error": "cancelled"}] * 3
    assert stats(page)["paused"] == []


def test_a_call_that_was_sent_but_redirected_is_not_a_failure(loader_page):
    tool = api_tool("send", "POST", "/api/send", body={"a": "b"}, csrf=CSRF_META)
    routes = {"/api/send": lambda req: (303, "text/plain", "", {"Location": "/api/thanks"})}
    page = loader_page(manifest(tool), routes, options=limits(failures=2))
    set_meta(page, "csrf-token", "csrf-0000-1111")

    outs = [result(page, "send") for _ in range(3)]

    assert all(out.get("sent") is True for out in outs)
    assert stats(page)["paused"] == []


def test_two_tools_with_one_name_on_two_pages_are_counted_apart(loader_page):
    page = loader_page(manifest(on(api_tool("look", "GET", "/api/broken"), "/a"), on(api_tool("look", "GET", "/api/room"), "/b")),
                       {"/api/broken": BAD, "/api/room": OK}, path="/a", options=limits(failures=2))

    fails = [result(page, "look") for _ in range(3)]
    push(page, "/b")
    page.wait_for_function("window.__webmcpForgeLoader.tools.includes('look') && window.__registered.length === 2")
    other = result(page, "look")

    assert fails[2]["error"] == "tool paused after repeated failures"
    assert other["ok"] is True


def test_limits_last_across_a_reload(loader_page):
    page = loader_page(manifest(SEARCH, BROKEN), {"/api/room": OK, "/api/broken": BAD},
                       options=limits(perTool=[2, 10_000], failures=2))

    before = [result(page, "search_rooms") for _ in range(2)] + [result(page, "broken") for _ in range(2)]
    page.reload(wait_until="networkidle")
    page.wait_for_function("window.__webmcpForgeLoader !== undefined")
    after = [result(page, "search_rooms"), result(page, "broken")]

    assert [out["ok"] for out in before] == [True, True, False, False]
    assert after[0]["error"] == "rate_limited"                           # the window was kept
    assert after[1]["error"] == "tool paused after repeated failures"   # and the pause
    assert stats(page)["calls"] == 0                                     # the page count starts again


SAVED = "webmcp-forge:limits:loader-test-site"
KEY = '["search_rooms",null]'


def reload_with(page, saved: object) -> None:
    page.evaluate("([key, value]) => sessionStorage.setItem(key, JSON.stringify(value))", [SAVED, saved])
    page.reload(wait_until="networkidle")
    page.wait_for_function("window.__webmcpForgeLoader !== undefined")


def test_saved_starts_from_the_future_and_odd_values_are_dropped(loader_page):
    page = loader_page(manifest(SEARCH), {"/api/room": OK})
    future = [1e15] * 40
    reload_with(page, {"total": future + ["x"], "tools": {KEY: {"starts": future, "failures": "a", "pausedUntil": "b"},
                                                         "search_rooms|*": {"pausedUntil": 1e15}}})

    out = result(page, "search_rooms")

    assert out["ok"] is True          # no full window, no pause, and the old-style key is ignored


def test_a_saved_pause_from_another_clock_is_cut_to_one_pause(loader_page):
    page = loader_page(manifest(SEARCH), {"/api/room": OK})
    reload_with(page, {"total": [], "tools": {KEY: {"starts": [], "failures": 0, "pausedUntil": 1e15}}})

    out = result(page, "search_rooms")

    assert out["error"] == "tool paused after repeated failures" and out["retry_after_ms"] <= 30_000


def test_any_form_runs_once_at_a_time(loader_page):
    page = open_form(loader_page, manifest(form_tool("send_message")), body=HANDLED)     # not consequential

    outs = page.evaluate("""async () => {
      const run = () => window.__tools.send_message.execute({ name: "Ann" }).then((o) => JSON.parse(o.content[0].text));
      return Promise.all([run(), run()]);
    }""")

    assert outs[0]["ok"] is True and outs[1] == {"ok": False, "error": "already running"}


# ---- 3. calls per page load ----

def test_after_the_page_limit_every_tool_refuses_and_says_so_once(loader_page):
    page = loader_page(manifest(SEARCH, OTHER), {"/api/room": OK, "/api/offices": OK}, options=limits(perPage=3))

    outs = [result(page, name) for name in ("search_rooms", "get_offices", "search_rooms", "get_offices", "search_rooms")]

    assert [out["ok"] for out in outs] == [True, True, True, False, False]
    assert outs[3] == {"ok": False, "error": "too many calls on this page; reload to continue"}
    assert len([line for line in console(page, "warn") if "reloaded" in line]) == 1


# ---- 4. stats and options ----

def test_stats_count_calls_and_refusals(loader_page):
    page = loader_page(manifest(SEARCH), {"/api/room": OK}, options=limits(perTool=[2, 10_000]))

    for _ in range(4):
        result(page, "search_rooms")

    assert stats(page) == {"calls": 2, "refused": 2, "paused": []}
    page.evaluate("window.__webmcpForgeLoader.stats.calls = 99")   # a copy: changing it changes nothing
    assert stats(page)["calls"] == 2


@pytest.mark.parametrize("bad", [{"perTool": "x"}, {"perTool": [0, 1000]}, {"perTool": [2.5, 1000]}, "fast"])
def test_an_option_that_is_not_valid_keeps_the_default(loader_page, bad):
    page = loader_page(manifest(SEARCH), {"/api/room": OK}, options={"rateLimit": bad})

    outs = [result(page, "search_rooms") for _ in range(11)]

    assert [out["ok"] for out in outs] == [True] * 10 + [False]
