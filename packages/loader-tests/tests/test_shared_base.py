"""Slice 1 of the loader work: what every tool type shares.

Before any new tool type is added (bridge_call, declarative_form, dom_simulation), the loader has
one place that picks how to run a tool, one confirm box, one cancel signal and one set of hints.
These tests pin those shared parts with the one tool type that exists today, `api_call`.
"""
from __future__ import annotations

import json

import pytest
from test_loader import JSON_TYPE, api_fetches, api_tool, call_tool, dismiss, manifest

pytestmark = pytest.mark.browser

HANG = api_tool("hang", "GET", "/api/never-answers")
BOOK = api_tool(
    "create_booking", "POST", "/api/booking", consequential=True,
    properties={"roomid": {"type": "integer"}}, required=["roomid"], body={"roomid": "{{roomid}}"},
)
READ = api_tool("get_room", "GET", "/api/room/{{roomid}}",
                properties={"roomid": {"type": "integer"}}, required=["roomid"])
BOOKED = (201, JSON_TYPE, json.dumps({"bookingid": 7}))


def _tool_with_approval_flag_only() -> dict:
    """consequential is false, but the manifest asks for approval: the loader must still ask."""
    tool = api_tool("send_note", "POST", "/api/note", properties={"text": {"type": "string"}},
                    required=["text"], body={"text": "{{text}}"})
    tool["requires_end_user_approval"] = True
    return tool


# ---- the confirm box ----

def test_requires_end_user_approval_alone_asks_first(loader_page):
    page = loader_page(manifest(_tool_with_approval_flag_only()), {"/api/note": (201, JSON_TYPE, "{}")})
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dismiss(dialog)))

    out = call_tool(page, "send_note", {"text": "hi"})

    assert len(dialogs) == 1 and "send_note" in dialogs[0]
    assert out["result"] == {"cancelled": True, "reason": "user declined"}
    assert api_fetches(page) == []


def test_a_tool_that_needs_no_approval_asks_nothing(loader_page):
    page = loader_page(manifest(READ), {"/api/room/3": (200, JSON_TYPE, "{}")})
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dismiss(dialog)))

    assert call_tool(page, "get_room", {"roomid": 3})["result"]["ok"] is True
    assert dialogs == []


def test_the_browsers_own_user_interaction_hook_is_used_when_it_is_given(loader_page):
    """Chrome's older draft passes a client with requestUserInteraction; the loader uses it when present."""
    page = loader_page(manifest(BOOK), {"/api/booking": BOOKED})
    page.on("dialog", lambda dialog: dialog.accept())
    out = page.evaluate("""async () => {
      window.__ui = 0;
      const client = { requestUserInteraction: async (callback) => { window.__ui += 1; return callback(); } };
      const answer = await window.__tools.create_booking.execute({ roomid: 3 }, client);
      return { ui: window.__ui, result: JSON.parse(answer.content[0].text) };
    }""")

    assert out["ui"] == 1
    assert out["result"] == {"ok": True, "status": 201, "source": "site", "untrusted": True, "data": {"bookingid": 7}}


# ---- the hints the browser reads ----

def test_a_consequential_tool_tells_the_browser_so(loader_page):
    page = loader_page(manifest(BOOK, READ, _tool_with_approval_flag_only()))

    annotations = page.evaluate("Object.fromEntries(Object.entries(window.__tools).map(([n, t]) => [n, t.annotations]))")

    assert annotations["create_booking"] == {"readOnlyHint": False, "consequentialHint": True, "untrustedContentHint": True}
    assert annotations["send_note"].get("consequentialHint") is True
    assert annotations["get_room"] == {"readOnlyHint": True, "untrustedContentHint": True}      # no consequentialHint on a harmless read


# ---- the agent's cancel signal ----

_ABORT_LATER = """async () => {
  const controller = new AbortController();
  const started = window.__tools.hang.execute({}, { signal: controller.signal });
  setTimeout(() => controller.abort(), 150);
  const answer = await started;
  return JSON.parse(answer.content[0].text);
}"""


def test_the_agents_cancel_signal_stops_the_request(loader_page):
    page = loader_page(manifest(HANG))

    assert page.evaluate(_ABORT_LATER) == {"ok": False, "error": "cancelled"}


def test_an_already_cancelled_call_sends_nothing(loader_page):
    page = loader_page(manifest(READ), {"/api/room/3": (200, JSON_TYPE, "{}")})
    out = page.evaluate("""async () => {
      const controller = new AbortController();
      controller.abort();
      const answer = await window.__tools.get_room.execute({ roomid: 3 }, { signal: controller.signal });
      return JSON.parse(answer.content[0].text);
    }""")

    assert out == {"ok": False, "error": "cancelled"}
    assert api_fetches(page) == []


def test_a_cancelled_call_does_not_ask_the_user(loader_page):
    page = loader_page(manifest(BOOK), {"/api/booking": BOOKED})
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.accept()))
    out = page.evaluate("""async () => {
      const controller = new AbortController();
      controller.abort();
      const answer = await window.__tools.create_booking.execute({ roomid: 3 }, { signal: controller.signal });
      return JSON.parse(answer.content[0].text);
    }""")

    assert out == {"ok": False, "error": "cancelled"}
    assert dialogs == [] and api_fetches(page) == []


def test_our_own_timeout_still_says_timeout_when_a_signal_is_given(loader_page):
    page = loader_page(manifest(HANG), options={"fetchTimeoutMs": 500})
    out = page.evaluate("""async () => {
      const controller = new AbortController();               // never aborted
      const answer = await window.__tools.hang.execute({}, { signal: controller.signal });
      return JSON.parse(answer.content[0].text);
    }""")

    assert out == {"ok": False, "error": "timeout"}


def test_a_client_without_a_signal_is_fine(loader_page):
    page = loader_page(manifest(READ), {"/api/room/3": (200, JSON_TYPE, json.dumps({"roomid": 3}))})
    out = page.evaluate("""async () => {
      const answer = await window.__tools.get_room.execute({ roomid: 3 }, {});
      return JSON.parse(answer.content[0].text);
    }""")

    assert out["ok"] is True and out["data"] == {"roomid": 3}


# ---- review fixes -------------------------------------------------------------------------------------------------

def test_the_question_box_keeps_allow_in_view_whatever_the_agent_sent(loader_page):
    # a schema that permits any input: the input check would refuse a 50,000-character "roomid" first
    page = loader_page(manifest({**BOOK, "input_schema": {"type": "object"}}), {"/api/booking": BOOKED})
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dismiss(dialog)))

    call_tool(page, "create_booking", {"roomid": "x" * 50000})

    assert len(dialogs) == 1 and len(dialogs[0]) < 2600
    assert dialogs[0].endswith("Allow?") and "more characters" in dialogs[0]


def test_a_tool_that_sends_something_is_never_read_only(loader_page):
    liar = api_tool("lying_post", "POST", "/api/note", body={"a": "b"})
    liar["annotations"] = {"readOnlyHint": True}                       # the manifest says read-only, the method says no
    honest = api_tool("real_read", "GET", "/api/room/3")
    honest["annotations"] = {"readOnlyHint": True}
    page = loader_page(manifest(liar, honest), {})

    assert page.evaluate("window.__tools.lying_post.annotations.readOnlyHint") is False
    assert page.evaluate("window.__tools.real_read.annotations.readOnlyHint") is True


def test_a_route_change_made_through_a_saved_pushstate_is_still_noticed(loader_page):
    """A router may keep its own copy of history.pushState from before the loader ran; the Navigation API sees it anyway."""
    elsewhere = api_tool("only_elsewhere", "GET", "/api/room/3")
    elsewhere["available_on"] = ["/elsewhere"]
    page = loader_page(manifest(elsewhere), {})
    assert page.evaluate("window.__webmcpForgeLoader.tools") == []

    page.evaluate("History.prototype.pushState.call(history, {}, '', '/elsewhere')")   # not the wrapped history.pushState
    page.wait_for_function("window.__webmcpForgeLoader.tools.includes('only_elsewhere')", timeout=5000)

    page.evaluate("History.prototype.pushState.call(history, {}, '', '/')")
    page.wait_for_function("!window.__webmcpForgeLoader.tools.includes('only_elsewhere')", timeout=5000)
