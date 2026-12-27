"""The person said no, or the "Allow?" box could not be shown (#33).

Short story. An agent calls `book_table` in a tab the person is not looking at. Chrome shows no box
for a background tab (nor after the person ticked "prevent this page from creating more dialogs", nor
in some frames), and `confirm()` then answers "no" at once. Before #33 the agent heard "user declined",
believed the person said no, and gave up: every tool that asks first stopped working without a word.

Now the loader opens no box in a hidden tab, and counts a "no" that comes back in under 50 ms as a box
nobody saw (no person reads it and clicks that fast). The agent gets `approval_unavailable` and is told
to ask the person to bring the tab to the front, then to call again. Nothing is sent either way, and
such an answer is not a failure of the tool (it does not count towards the pause after 5 failures).

How the tests answer the box. The loader keeps its own `window.confirm` (#128), so a page script cannot
answer for it: a box Chrome does not show is a hidden tab (`HIDE_TAB`), or a frame sandboxed without
`allow-modals`, where Chrome itself answers "no" at once with no box (the 50 ms rule); a person's "no" is
the `dismiss` of `test_loader.py`, which waits first, and a yes is Playwright's `accept`.
"""
from __future__ import annotations

import pytest
from test_bridge import CONSEQUENTIAL as BRIDGE_CONSEQUENTIAL
from test_bridge import calls, open_with_bridge
from test_dom import FAST as DOM_FAST
from test_dom import clicks, dom_tool, open_dom, step, value
from test_form import CONSEQUENTIAL as FORM_CONSEQUENTIAL
from test_form import HANDLED, RISKY_BOX, SETTINGS_FIELDS, form_tool, not_submitted, open_form
from test_loader import CREATE_BOOKING, HIDE_TAB, JSON_TYPE, api_fetches, call_tool, dismiss, manifest
from test_loader_frames import LOADER_DONE
from test_loader_risk import LATE_BUTTON

pytestmark = pytest.mark.browser

BOOKED = {"/api/booking": (201, JSON_TYPE, '{"bookingid": 7}')}
GUY = {"roomid": 3, "firstname": "Guy"}

HIDDEN = HIDE_TAB
# A frame of the shop sandboxed without allow-modals: Chrome answers confirm() "no" at once there, and shows nothing
SANDBOXED_FRAMER = {"/framer": (200, "text/html", '<!doctype html><iframe sandbox="allow-scripts allow-same-origin" src="/"></iframe>')}


def unavailable(out: dict) -> bool:
    return (out.get("ok") is False and out.get("approval_unavailable") is True
            and "could not be shown" in out.get("error", "") and "bring this tab to the front" in out["error"])


def dialogs_of(page, answer=dismiss) -> list[str]:
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), answer(dialog)))
    return seen


def test_a_no_the_browser_gives_at_once_was_not_shown_and_nothing_is_sent(loader_page):
    page = loader_page(manifest(CREATE_BOOKING), {**BOOKED, **SANDBOXED_FRAMER})
    seen = dialogs_of(page, lambda dialog: dialog.accept())
    page.goto(page.site.url + "/framer", wait_until="networkidle")
    frame = page.query_selector("iframe").content_frame()
    frame.wait_for_function(LOADER_DONE, timeout=10_000)

    out = call_tool(frame, "create_booking", GUY)["result"]

    assert unavailable(out), out
    assert seen == []                                    # Chrome opened no box
    assert api_fetches(frame) == []


def test_a_persons_no_is_still_a_no(loader_page):
    page = loader_page(manifest(CREATE_BOOKING), BOOKED)
    seen = dialogs_of(page)

    out = call_tool(page, "create_booking", GUY)["result"]

    assert out == {"cancelled": True, "reason": "user declined"}
    assert len(seen) == 1 and api_fetches(page) == []


def test_a_hidden_tab_opens_no_box_and_the_call_works_once_the_tab_is_in_front(loader_page):
    page = loader_page(manifest(CREATE_BOOKING), BOOKED)
    page.evaluate(HIDDEN)
    seen = dialogs_of(page, lambda dialog: dialog.accept())

    hidden = call_tool(page, "create_booking", GUY)["result"]
    page.evaluate("window.__visibility = 'visible'")   # the person brings the tab to the front
    again = call_tool(page, "create_booking", GUY)["result"]

    assert unavailable(hidden), hidden
    assert len(seen) == 1                               # only the second call opened the box
    assert again["ok"] is True and again["data"] == {"bookingid": 7}
    assert len(api_fetches(page)) == 1


def test_a_quick_yes_is_still_a_yes(loader_page):
    page = loader_page(manifest(CREATE_BOOKING), BOOKED)
    page.on("dialog", lambda dialog: dialog.accept())   # Playwright says yes at once

    out = call_tool(page, "create_booking", GUY)["result"]

    assert out["ok"] is True and len(api_fetches(page)) == 1


def test_the_browsers_own_question_is_timed_the_same_way(loader_page):
    # requestUserInteraction runs the loader's question; the box inside it is the sandboxed frame's "no" at once
    page = loader_page(manifest(CREATE_BOOKING), {**BOOKED, **SANDBOXED_FRAMER})
    page.goto(page.site.url + "/framer", wait_until="networkidle")
    frame = page.query_selector("iframe").content_frame()
    frame.wait_for_function(LOADER_DONE, timeout=10_000)

    out = frame.evaluate("""async (input) => {
      const client = { requestUserInteraction: (ask) => Promise.resolve(ask()) };
      const answer = await window.__tools.create_booking.execute(input, client);
      return JSON.parse(answer.content[0].text);
    }""", GUY)

    assert unavailable(out), out
    assert api_fetches(frame) == []


@pytest.mark.parametrize("comes_to_front, expected", [(True, "runs"), (False, "not shown")])
def test_a_hidden_tab_is_looked_at_when_the_browsers_own_question_opens_the_box(loader_page, comes_to_front, expected):
    # Chrome's requestUserInteraction may bring the tab to the front before the loader's box opens
    page = loader_page(manifest(CREATE_BOOKING), BOOKED)
    page.evaluate(HIDDEN)
    page.on("dialog", lambda dialog: dialog.accept())

    out = page.evaluate("""async ([input, front]) => {
      const client = { requestUserInteraction: (ask) => { if (front) window.__visibility = "visible"; return Promise.resolve(ask()); } };
      const answer = await window.__tools.create_booking.execute(input, client);
      return JSON.parse(answer.content[0].text);
    }""", [GUY, comes_to_front])

    if expected == "runs":
        assert out["ok"] is True and len(api_fetches(page)) == 1
    else:
        assert unavailable(out), out
        assert api_fetches(page) == []


def test_a_form_tool_whose_box_was_not_shown_fills_and_sends_nothing(loader_page):
    page = open_form(loader_page, manifest(FORM_CONSEQUENTIAL), body=HANDLED)
    page.evaluate(HIDDEN)

    out = call_tool(page, "send_for_real", {"name": "Ann"})["result"]

    assert unavailable(out), out
    assert page.evaluate("document.getElementById('name').value") == "old"
    assert not_submitted(page)


def test_a_late_risky_box_whose_question_was_not_shown_sends_nothing(loader_page):
    # the first "Allow?" is answered yes; the question about the box the page adds later is not shown
    tool = form_tool(name="save_settings", selector="#settings", fields=SETTINGS_FIELDS, consequential=True)
    page = open_form(loader_page, manifest(tool), body=RISKY_BOX)
    seen = dialogs_of(page, lambda dialog: dialog.accept())
    # the tab is in front for the first question, and in the background by the second
    page.evaluate("""() => {
      window.__looks = 0;
      Object.defineProperty(document, "visibilityState", { get: () => (++window.__looks > 1 ? "hidden" : "visible"), configurable: true });
    }""")

    out = call_tool(page, "save_settings", {"plan": "pro", "close": True})["result"]

    assert unavailable(out), out
    assert len(seen) == 1 and page.evaluate("window.__looks") == 2
    assert not_submitted(page)


def test_a_dom_tool_whose_box_was_not_shown_touches_nothing(loader_page):
    danger = [step("fill", "#checkin", "x"), step("click", "#danger")]
    page = open_dom(loader_page, dom_tool(danger, consequential=True))
    page.evaluate(HIDDEN)

    out = call_tool(page, "check_availability_ui", {})["result"]

    assert unavailable(out), out
    assert value(page, "#checkin") == "" and clicks(page) == []


def test_a_late_risky_button_whose_question_was_not_shown_is_not_pressed(loader_page):
    steps = [step("fill", "#checkin", "x"), step("click", "#late")]
    page = open_dom(loader_page, dom_tool(steps, "check_order"), body=LATE_BUTTON,
                    options={**DOM_FAST, "fieldWaitMs": 2000})
    page.evaluate("window.__addLateButton()")       # not there when the call starts, there 150 ms later
    page.evaluate(HIDDEN)

    out = call_tool(page, "check_order", {})["result"]

    assert unavailable(out), out
    assert out["completed"] == 1                     # the fill before the button ran, as with a "no"
    assert "the 1 step before it already ran" in out["error"] and "nothing was sent" not in out["error"]
    assert clicks(page) == []


def test_a_bridge_tool_whose_box_was_not_shown_is_never_called(loader_page):
    page = open_with_bridge(loader_page, BRIDGE_CONSEQUENTIAL)
    page.evaluate(HIDDEN)

    out = call_tool(page, "pay_for_real", {"invoice_id": "INV-1"})["result"]

    assert unavailable(out), out
    assert calls(page) == []


def test_a_box_that_was_not_shown_is_not_a_failure_of_the_tool(loader_page):
    # five failures in a row pause a tool (#125); a box nobody saw says nothing about the tool
    page = loader_page(manifest(CREATE_BOOKING), BOOKED, options={"rateLimit": {"failures": 2}})
    page.evaluate(HIDDEN)

    outs = [call_tool(page, "create_booking", GUY)["result"] for _ in range(4)]

    assert all(unavailable(out) for out in outs), outs
