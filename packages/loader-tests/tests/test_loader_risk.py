"""The loader decides what is risky from what a tool does, not from what its manifest says (#123).

A manifest can be wrong: a DOM tool called `check_order` that clicks "Cancel order", marked read-only
and not consequential. Two rules hold whatever the manifest says:

1. `readOnlyHint: true` stays only on a tool that can only read: a GET `api_call`, or a DOM tool whose
   steps only wait, read and stay on this page. Every other tool gets `false`.
2. The loader asks the person before a call that looks hard to undo: a DELETE, or a risk word
   (delete, cancel, pay, ...) in the address a call sends to, in a request template, on the button a
   click or a form submit presses (read on the page when the tool runs), or in a bridge function's name.
"""
from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

import pytest
from test_bridge import bridge_tool, calls, open_with_bridge
from test_dom import FAST as DOM_FAST
from test_dom import PAGE, clicks, dom_tool, open_dom, step, value
from test_loader import JSON_TYPE, api_fetches, api_tool, call_tool, dismiss, manifest

pytestmark = pytest.mark.browser

OK = (200, JSON_TYPE, "{}")


def dialogs_of(page, accept: bool) -> list[str]:
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), dialog.accept() if accept else dismiss(dialog)))
    return seen


def annotations(page) -> dict:
    return page.evaluate("Object.fromEntries(Object.entries(window.__tools).map(([n, t]) => [n, t.annotations]))")


def lying(tool: dict) -> dict:
    """The manifest says read-only."""
    return {**tool, "annotations": {"readOnlyHint": True}}


# ---- 1. readOnlyHint is decided from the action ----

def test_only_a_tool_that_can_only_read_keeps_read_only(loader_page):
    page = loader_page(manifest(
        lying(dom_tool([step("click", "#search")], "dom_click")),
        lying(dom_tool([step("fill", "#checkin", "x")], "dom_fill")),
        lying(dom_tool([step("wait_for", "#results"), step("extract", ".room-card")], "dom_read")),
        lying(bridge_tool("bridge_read", "lookup")),
        lying(api_tool("api_read", "GET", "/api/room")),
    ))

    hints = annotations(page)

    assert hints["dom_click"]["readOnlyHint"] is False
    assert hints["dom_fill"]["readOnlyHint"] is False
    assert hints["bridge_read"]["readOnlyHint"] is False         # the site's own code may change anything
    assert hints["dom_read"] == {"readOnlyHint": True, "untrustedContentHint": True}      # it extracts page text (#127)
    assert hints["api_read"] == {"readOnlyHint": True, "untrustedContentHint": True}


def test_a_tool_that_looks_hard_to_undo_tells_the_browser_so(loader_page):
    page = loader_page(manifest(
        api_tool("drop_note", "DELETE", "/api/note/{{id}}"),
        api_tool("stop_order", "POST", "/api/order/{{id}}/cancel"),
        api_tool("do_it", "POST", "/api/do", body={"action": "delete"}),
        bridge_tool("close_it", "deleteAccount"),
        api_tool("add_note", "POST", "/api/note", body={"text": "{{text}}"}),
    ))

    hints = annotations(page)

    for name in ("drop_note", "stop_order", "do_it", "close_it"):
        assert hints[name].get("consequentialHint") is True, name
    assert "consequentialHint" not in hints["add_note"]


# ---- 2. api_call ----

def test_a_delete_asks_even_when_the_manifest_says_not_to(loader_page):
    page = loader_page(manifest(api_tool("drop_note", "DELETE", "/api/note/3")), {"/api/note/3": OK})
    seen = dialogs_of(page, accept=False)

    out = call_tool(page, "drop_note", {})

    assert out["result"] == {"cancelled": True, "reason": "user declined"}
    assert api_fetches(page) == []
    assert len(seen) == 1 and "DELETE" in seen[0] and seen[0].endswith("Allow?")


def test_a_risk_word_in_the_address_asks(loader_page):
    tool = api_tool("stop_order", "POST", "/api/order/{{id}}/cancel",
                    properties={"id": {"type": "integer"}}, required=["id"])
    page = loader_page(manifest(tool), {"/api/order/7/cancel": OK})
    seen = dialogs_of(page, accept=True)

    out = call_tool(page, "stop_order", {"id": 7})

    assert out["result"]["ok"] is True
    assert len(seen) == 1 and '"cancel"' in seen[0]


def test_a_risk_word_in_the_body_template_asks(loader_page):
    page = loader_page(manifest(api_tool("do_it", "POST", "/api/do", body={"action": "delete"})), {"/api/do": OK})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "do_it", {})["result"] == {"cancelled": True, "reason": "user declined"}
    assert len(seen) == 1 and api_fetches(page) == []


def test_a_risk_word_the_agent_typed_into_a_body_does_not_ask(loader_page):
    """Searching for the word "cancel" is not cancelling anything."""
    tool = api_tool("search", "POST", "/api/search", properties={"q": {"type": "string"}}, body={"q": "{{q}}"})
    page = loader_page(manifest(tool), {"/api/search": OK})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "search", {"q": "cancel my order"})["result"]["ok"] is True
    assert seen == []


def test_a_get_with_a_risk_word_does_not_ask(loader_page):
    """A GET that changes state is the validator's job (it needs approval there); the loader leaves reads alone."""
    page = loader_page(manifest(api_tool("reasons", "GET", "/api/cancel-reasons")), {"/api/cancel-reasons": OK})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "reasons", {})["result"]["ok"] is True
    assert seen == []


def test_a_consequential_tool_with_a_risk_word_asks_once(loader_page):
    tool = api_tool("drop_note", "DELETE", "/api/note/3", consequential=True)
    page = loader_page(manifest(tool), {"/api/note/3": OK})
    seen = dialogs_of(page, accept=True)

    assert call_tool(page, "drop_note", {})["result"]["ok"] is True
    assert len(seen) == 1


# ---- 3. dom_simulation: the real button is read when the tool runs ----

def test_a_click_on_a_risky_button_asks_and_declining_touches_nothing(loader_page):
    steps = [step("fill", "#checkin", "x"), step("click", "#danger")]      # #danger says "Delete everything"
    page = open_dom(loader_page, dom_tool(steps, "check_order"))
    seen = dialogs_of(page, accept=False)

    out = call_tool(page, "check_order", {})["result"]

    assert out == {"cancelled": True, "reason": "user declined"}
    assert value(page, "#checkin") == "" and clicks(page) == []
    assert len(seen) == 1 and '"delete"' in seen[0]


def test_a_click_on_a_risky_button_runs_after_a_yes(loader_page):
    page = open_dom(loader_page, dom_tool([step("click", "#danger")], "check_order"))
    seen = dialogs_of(page, accept=True)

    assert call_tool(page, "check_order", {})["result"] == {"ok": True, "steps": 1}
    assert clicks(page) == ["danger"] and len(seen) == 1


def test_a_click_on_a_harmless_button_asks_nothing(loader_page):
    page = open_dom(loader_page, dom_tool([step("click", "#search")]))
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "check_availability_ui", {})["result"]["ok"] is True
    assert seen == []


LATE_BUTTON = PAGE + """<script>
  window.__addLateButton = () => setTimeout(() => {
    const b = document.createElement("button");
    b.id = "late"; b.type = "button"; b.textContent = "Cancel order";
    b.addEventListener("click", () => window.__clicks.push("late"));
    document.body.appendChild(b);
  }, 150);
</script>"""


def test_a_risky_button_that_appears_later_is_asked_about_before_its_click(loader_page):
    steps = [step("fill", "#checkin", "x"), step("click", "#late")]
    page = open_dom(loader_page, dom_tool(steps, "check_order"), body=LATE_BUTTON,
                    options={**DOM_FAST, "fieldWaitMs": 2000})
    page.evaluate("window.__addLateButton()")       # not there when the call starts, there 150 ms later
    seen = dialogs_of(page, accept=False)

    out = call_tool(page, "check_order", {})["result"]

    assert out == {"cancelled": True, "reason": "user declined", "completed": 1}
    assert clicks(page) == [] and len(seen) == 1 and '"cancel"' in seen[0]


def test_a_risky_button_that_appears_later_asks_even_after_a_plain_allow(loader_page):
    # #502: a consequential tool's first "Allow?" names no risk, so the late "Cancel" button is still asked about
    steps = [step("fill", "#checkin", "x"), step("click", "#late")]
    page = open_dom(loader_page, dom_tool(steps, "check_order", consequential=True), body=LATE_BUTTON,
                    options={**DOM_FAST, "fieldWaitMs": 2000})
    page.evaluate("window.__addLateButton()")
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), dialog.accept() if len(seen) == 1 else dismiss(dialog)))

    out = call_tool(page, "check_order", {})["result"]

    assert out == {"cancelled": True, "reason": "user declined", "completed": 1}
    assert clicks(page) == [] and len(seen) == 2 and "looks hard to undo" not in seen[0] and '"cancel"' in seen[1], seen


def test_two_risky_clicks_are_both_named_in_the_one_question(loader_page):
    body = PAGE + '<button id="pay" type="button">Pay now</button>'
    page = open_dom(loader_page, dom_tool([step("click", "#danger"), step("click", "#pay")]), body=body)
    seen = dialogs_of(page, accept=False)

    call_tool(page, "check_availability_ui", {})

    assert len(seen) == 1 and '"delete"' in seen[0] and '"pay"' in seen[0], seen
    assert clicks(page) == []


def test_a_risk_word_in_hebrew_asks(loader_page):
    body = PAGE + '<button id="he" type="button">מחק הכל</button>'
    page = open_dom(loader_page, dom_tool([step("click", "#he")]), body=body)
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "check_availability_ui", {})["result"]["cancelled"] is True
    assert len(seen) == 1


def test_a_link_to_a_risky_address_asks(loader_page):
    body = PAGE + '<a id="rm" href="#/cart/remove-item">x</a>'
    page = open_dom(loader_page, dom_tool([step("click", "#rm")]), body=body)
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "check_availability_ui", {})["result"]["cancelled"] is True
    assert len(seen) == 1


# ---- 4. declarative_form ----

def form_page(button: str, action: str = "/api/echo") -> str:
    return f"""<form id="f" method="post" action="{action}"><input id="n" name="n" type="text">{button}</form>
<script>window.__submits = []; document.getElementById("f").addEventListener("submit", (e) => {{
  e.preventDefault(); window.__submits.push(1); }});</script>"""


def form_tool(name: str = "send") -> dict:
    return {"name": name, "description": "Test form tool.", "annotations": {}, "consequential": False,
            "input_schema": {"type": "object", "properties": {"n": {}}, "required": []},
            "action": {"type": "declarative_form", "form_selector": "#f", "fields": {"n": "#n"}}}


@pytest.mark.parametrize("button, action, asks", [
    ('<button type="submit">Cancel my booking</button>', "/api/echo", True),
    ('<input type="submit" value="Pay now">', "/api/echo", True),
    ('<button type="submit">Send</button>', "/api/booking/delete", True),
    ('<button type="submit">Send</button>', "/api/echo", False),
    ('<button type="submit">לתשלום</button>', "/api/echo", True),
    ('<button type="submit">שלום</button>', "/api/echo", False),
])
def test_a_form_asks_when_its_button_or_address_looks_hard_to_undo(loader_page, button, action, asks):
    page = loader_page(manifest(form_tool()), body=form_page(button, action), options={"fieldWaitMs": 300})
    seen = dialogs_of(page, accept=False)

    out = call_tool(page, "send", {"n": "x"})["result"]

    if asks:
        assert out == {"cancelled": True, "reason": "user declined"} and len(seen) == 1
        assert page.evaluate("document.getElementById('n').value") == ""
    else:
        assert out["ok"] is True and seen == []


# ---- 5. bridge_call ----

def test_a_bridge_function_with_a_risk_word_asks(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("pay_it", "pay"))
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "pay_it", {})["result"] == {"cancelled": True, "reason": "user declined"}
    assert calls(page) == [] and len(seen) == 1 and '"pay"' in seen[0]


def test_a_bridge_function_without_a_risk_word_asks_nothing(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("say_nothing", "nothing"))
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "say_nothing", {})["result"] == {"ok": True}
    assert seen == []


# ---- review fixes ----

def test_a_risk_word_the_agent_typed_into_the_path_does_not_ask(loader_page):
    tool = api_tool("save_note", "POST", "/api/notes/{{title}}", properties={"title": {"type": "string"}},
                    required=["title"])
    page = loader_page(manifest(tool), {"/api/notes/remove%20stains": OK})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "save_note", {"title": "remove stains"})["result"]["ok"] is True
    assert seen == [] and "consequentialHint" not in annotations(page)["save_note"]


def test_a_risk_word_in_the_query_of_the_path_template_asks_and_hints(loader_page):
    page = loader_page(manifest(api_tool("stop", "POST", "/api/order/7?op=cancel")), {"/api/order/7": OK})
    seen = dialogs_of(page, accept=False)

    assert annotations(page)["stop"].get("consequentialHint") is True
    assert call_tool(page, "stop", {})["result"]["cancelled"] is True and len(seen) == 1


def test_a_request_too_deep_to_read_whole_asks(loader_page):
    body: dict = {"op": "save"}
    for _ in range(40):                     # over the 32 levels the loader reads (a 9-level body is fine)
        body = {"inner": body}
    page = loader_page(manifest(api_tool("deep", "POST", "/api/do", body=body)), {"/api/do": OK})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "deep", {})["result"]["cancelled"] is True
    assert len(seen) == 1 and "more text than the loader reads" in seen[0]


def test_a_link_with_a_risk_word_in_its_query_asks(loader_page):
    body = PAGE + '<a id="rm" href="/?delete=1&amp;id_product=3">x</a>'
    page = open_dom(loader_page, dom_tool([step("click", "#rm")]), body=body)
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "check_availability_ui", {})["result"]["cancelled"] is True
    assert len(seen) == 1 and '"delete"' in seen[0]


@pytest.mark.parametrize("markup, selector", [
    ('<button id="b" type="button" aria-label="Cancel order"><span class="icon">x</span></button>', "#b .icon"),
    ('<button id="b" type="button"><img alt="Remove" src="data:,"></button>', "#b"),
    ('<form id="g" action="/api/echo"></form><input id="b" form="g" type="image" alt="Delete account" src="data:,">', "#b"),
])
def test_a_click_reads_the_button_around_it_and_image_text(loader_page, markup, selector):
    page = open_dom(loader_page, dom_tool([step("click", selector)]), body=PAGE + markup)
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "check_availability_ui", {})["result"]["cancelled"] is True
    assert len(seen) == 1


def test_a_form_reads_a_submit_button_outside_it(loader_page):
    body = form_page("") + '<button form="f" type="submit">Cancel booking</button>'
    page = loader_page(manifest(form_tool()), body=body, options={"fieldWaitMs": 300})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "send", {"n": "x"})["result"]["cancelled"] is True and len(seen) == 1


def test_a_get_that_needs_approval_is_never_read_only(loader_page):
    tool = lying(api_tool("unsubscribe", "GET", "/api/newsletter/off"))
    tool["requires_end_user_approval"] = True
    page = loader_page(manifest(tool))

    assert annotations(page)["unsubscribe"] == {"readOnlyHint": False, "consequentialHint": True, "untrustedContentHint": True}


def test_time_spent_on_a_question_in_the_middle_of_a_run_is_not_counted(loader_page):
    """The time limit starts after the yes, also for a risky button that appeared during the run."""
    steps = [step("fill", "#checkin", "x"), step("click", "#late")]
    page = open_dom(loader_page, dom_tool(steps, "check_order"), body=LATE_BUTTON,
                    options={**DOM_FAST, "fieldWaitMs": 2000, "fetchTimeoutMs": 600})
    page.evaluate("window.__addLateButton()")
    page.on("dialog", lambda dialog: dialog.accept())
    out = page.evaluate("""async () => {
      const client = { requestUserInteraction: async (ask) => { await new Promise((r) => setTimeout(r, 1000)); return ask(); } };
      const answer = await window.__tools.check_order.execute({}, client);
      return JSON.parse(answer.content[0].text);
    }""")

    assert out["ok"] is True and out["steps"] == 2
    assert clicks(page) == ["late"]


# ---- review fixes, round 2 ----

def test_a_form_reads_its_image_submit_button(loader_page):
    body = form_page('<input type="image" alt="Delete account" src="data:,">')
    page = loader_page(manifest(form_tool()), body=body, options={"fieldWaitMs": 300})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "send", {"n": "x"})["result"]["cancelled"] is True and len(seen) == 1


def test_a_stray_percent_in_the_query_does_not_hide_an_encoded_word_in_the_path(loader_page):
    # /מחיקת-חשבון ("delete account" in Hebrew), %-encoded, with a bare "%" in its query
    body = PAGE + '<a id="rm" href="/%D7%9E%D7%97%D7%99%D7%A7%D7%AA-%D7%97%D7%A9%D7%91%D7%95%D7%9F?off=50%">x</a>'
    page = open_dom(loader_page, dom_tool([step("click", "#rm")]), body=body)
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "check_availability_ui", {})["result"]["cancelled"] is True and len(seen) == 1


def test_a_click_inside_a_link_card_does_not_read_every_word_on_the_card(loader_page):
    body = PAGE + ('<a id="card" href="#/p/3"><h3 class="t">Sea view room</h3>'
                   '<p>Free cancellation, pay at the hotel</p></a>')
    page = open_dom(loader_page, dom_tool([step("click", "#card .t")]), body=body)
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "check_availability_ui", {})["result"]["ok"] is True
    assert seen == []


def test_a_flat_body_with_hundreds_of_fields_is_read_whole_and_does_not_ask(loader_page):
    fields = {f"field{i}": f"{{{{f{i}}}}}" for i in range(300)}
    page = loader_page(manifest(api_tool("big_form", "POST", "/api/save", body=fields)), {"/api/save": OK})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "big_form", {})["result"]["ok"] is True
    assert seen == [] and "consequentialHint" not in annotations(page)["big_form"]


# ---- 6. Hebrew money words (#134) ----
# The loader knew the Hebrew delete/cancel stems but only English money words. A "לרכישה" (to buy) or
# "לתשלום" (to payment) button asked nothing when the draft forgot `consequential`.

NO_LIMITS = {"perTool": [10000, 10000], "total": [10000, 10000], "perPage": 10000}


def asking_words(loader_page, words: list[str]) -> dict[str, str]:
    """The words that make the loader ask, each with what the question quoted.

    One page, one DOM tool that clicks one button. Before each call the button's text is set to the
    word, and the question (if there is one) is declined, so nothing is pressed."""
    body = PAGE + '<button id="word" type="button">x</button>'
    page = open_dom(loader_page, dom_tool([step("click", "#word")]),
                    body=body, options={**DOM_FAST, "rateLimit": NO_LIMITS})
    seen = dialogs_of(page, accept=False)
    asked: dict[str, str] = {}
    for word in words:
        seen.clear()
        page.evaluate("(w) => { document.getElementById('word').textContent = w; }", word)
        out = call_tool(page, "check_availability_ui", {})["result"]
        if out.get("cancelled") is True:
            assert len(seen) == 1, word
            quoted = re.search(r'it says "([^"]*)"', seen[0])
            asked[word] = quoted.group(1) if quoted else seen[0]
        else:
            assert out.get("ok") is True and seen == [], (word, out, seen)
    return asked


# The long tables of words (what asks, what stays quiet) run through the loader's own JavaScript in
# test_risk_words.py, in the fast suite. Here is the end to end check that the real loader asks.

def test_a_hebrew_money_word_on_a_button_asks_and_the_question_quotes_it(loader_page):
    asked = asking_words(loader_page, ["לרכישה", "המשך לתשלום", "לרכישת כרטיסים", "קנו עכשיו", "שלם", "לשלם", "ולרכוש",
                                       "תַּשְׁלוּם"])

    assert asked == {"לרכישה": "לרכישה", "המשך לתשלום": "לתשלום", "לרכישת כרטיסים": "לרכישת",
                     "קנו עכשיו": "קנו", "שלם": "שלם", "לשלם": "לשלם", "ולרכוש": "ולרכוש",
                     "תַּשְׁלוּם": "תשלום"}               # vowel marks are left out before reading


def test_ordinary_hebrew_words_on_a_button_ask_nothing(loader_page):
    asked = asking_words(loader_page, ["שלום", "מושלם", "סל קניות", "המשך קניות", "קניון", "רכוש", "תפריט"])

    assert asked == {}


def test_the_english_money_words_still_ask_and_payment_is_still_not_pay(loader_page):
    asked = asking_words(loader_page, ["Pay now", "Buy tickets", "Checkout", "Payment methods", "Buyer guide"])

    assert asked == {"Pay now": "pay", "Buy tickets": "buy", "Checkout": "checkout"}


@pytest.mark.parametrize("path, request_parts", [
    ("/api/" + quote("תשלום"), {}),
    ("/api/order/7/" + quote("רכישה"), {}),
    ("/api/do", {"body": {"action": "לרכישה"}}),
    ("/api/do", {"query": {"step": "לתשלום"}}),
])
def test_a_hebrew_money_word_in_a_request_asks(loader_page, path, request_parts):
    page = loader_page(manifest(api_tool("do_it", "POST", path, **request_parts)), {urlsplit(path).path: OK})
    seen = dialogs_of(page, accept=False)

    assert annotations(page)["do_it"].get("consequentialHint") is True
    assert call_tool(page, "do_it", {})["result"] == {"cancelled": True, "reason": "user declined"}
    assert len(seen) == 1 and api_fetches(page) == []


def test_a_hebrew_word_that_is_not_about_money_in_a_request_does_not_ask(loader_page):
    page = loader_page(manifest(api_tool("greet", "POST", "/api/" + quote("שלום"), body={"text": "מושלם"})),
                       {"/api/" + quote("שלום"): OK})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "greet", {})["result"]["ok"] is True
    assert seen == [] and "consequentialHint" not in annotations(page)["greet"]


def test_a_hebrew_money_word_the_agent_typed_does_not_ask(loader_page):
    tool = api_tool("search", "POST", "/api/search", properties={"q": {"type": "string"}}, body={"q": "{{q}}"})
    page = loader_page(manifest(tool), {"/api/search": OK})
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "search", {"q": "לרכישה ולתשלום"})["result"]["ok"] is True
    assert seen == []


def test_a_link_to_a_hebrew_money_address_asks(loader_page):
    body = PAGE + f'<a id="pay" href="/{quote("לתשלום")}">x</a><a id="shop" href="/{quote("קניות")}">y</a>'
    page = open_dom(loader_page, dom_tool([step("click", "#pay")], "go_pay"),
                    dom_tool([step("click", "#shop")], "go_shop"), body=body)
    seen = dialogs_of(page, accept=False)

    assert call_tool(page, "go_pay", {})["result"]["cancelled"] is True and len(seen) == 1
    seen.clear()
    assert call_tool(page, "go_shop", {})["result"]["ok"] is True and seen == []


# ---- 3. the cases the publisher's "Loader asks" badge and owner page also run (#206) ----

def test_the_shared_risk_cases_ask_as_the_publisher_says(loader_page):
    import json
    from pathlib import Path
    cases = json.loads((Path(__file__).parents[1] / "fixtures" / "risk-cases.json").read_text("utf-8"))
    assert cases
    tools = []
    for i, case in enumerate(cases):
        request = dict(case["request"])
        tools.append(api_tool(f"case_{i}", request.pop("method"), request.pop("path"), **request))
    doc = manifest(*tools)
    # the login-pass cases (#230): a pass the loader can fetch, and another origin it may go to
    doc["auth"] = {"token": {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "token"}},
                   "send": {"header": "Authorization", "prefix": "Bearer "}, "send_to": ["https://other.example"]}
    doc["endpoint_allowlist"] = ["https://other.example"]
    page = loader_page(doc)
    hints = page.evaluate("Object.fromEntries(Object.entries(window.__tools).map(([n, t]) => [n, t.annotations.consequentialHint === true]))")
    assert {c["name"]: hints[f"case_{i}"] for i, c in enumerate(cases)} == {c["name"]: c["asks"] for c in cases}
