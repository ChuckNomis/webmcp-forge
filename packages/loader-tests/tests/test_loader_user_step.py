"""Steps only the person may do: the site's `data-poppy-user-step` marks (#418, Poppy 1.0).

A site marks an element (or a wrapper around it) with one of two values:

- `interaction`: an agent may read it, never change it. No fill, select, click or open on it or inside it.
- `submission`: an agent may fill the form, never send it. Fields inside may be filled and ticked; a
  click that sends the form, or any other click inside the mark (a "Place order" button run by a page
  script), is refused, and a form tool on such a form is refused before anything is filled.

A mark with any other value (or none) counts as `interaction`, the stricter one. The loader refuses
whatever the manifest says, and asks nobody: the person can still do the step themselves.
"""
from __future__ import annotations

import pytest
from test_dom import dom_tool, step
from test_form import form_tool, not_submitted, wait_for_submit
from test_loader import call_tool, dismiss, manifest

pytestmark = pytest.mark.browser

PAGE = """
<main>
  <div data-poppy-user-step="interaction">
    <input id="card" type="text" value="">
    <select id="plan"><option value="a">A</option><option value="b">B</option></select>
    <button id="locked-btn" type="button">Choose</button>
  </div>
  <div data-poppy-user-step="something-new"><input id="odd" type="text"></div>
  <input id="free" type="text">
  <button id="free-btn" type="button">Look</button>
  <details><summary id="more">More</summary><p>text</p></details>
  <div data-poppy-user-step="interaction"><input id="lockbox" type="checkbox"></div>
  <label id="lockbox-label" for="lockbox">Lock</label>
  <label id="pay-label" for="pay-now">Pay</label>

  <form id="pay" action="/api/echo" method="post" data-poppy-user-step="submission">
    <input id="name" name="name" type="text">
    <label><input id="gift" name="gift" type="checkbox" value="1"> <span id="gift-text">Gift wrap</span></label>
    <button id="pay-now" type="submit">Pay now</button>
    <button id="pay-later" type="submit" disabled>Pay later</button>
  </form>
  <div data-poppy-user-step="submission"><button id="place" type="button">Place order</button></div>

  <form id="order" action="/api/echo" method="post">
    <input id="note" name="note" type="text">
    <button id="send" type="submit" data-poppy-user-step="submission">Send order</button>
  </form>

  <form id="plain" action="/api/echo" method="post">
    <div data-poppy-user-step="interaction"><input id="secret" name="secret" type="text"></div>
    <input id="q" name="q" type="text">
    <button type="submit">Go</button>
    <button id="clear" type="reset">Clear</button>
  </form>
  <form id="frozen" action="/api/echo" method="post" data-poppy-user-step="interaction">
    <input id="f" name="f" type="text">
    <button type="submit">Go</button>
  </form>
  <form id="late" action="/api/echo" method="post">
    <input id="x" name="x" type="text">
    <button type="submit">Go</button>
  </form>
  <form id="checkout" action="/api/echo" method="post">
    <input id="who" name="who" type="text">
    <fieldset data-poppy-user-step="submission"><input id="cardname" name="cardname" type="text"></fieldset>
    <button id="checkout-pay" type="submit">Pay</button>
    <button id="checkout-clear" type="reset">Clear</button>
  </form>
  <div data-poppy-user-step="submission"><details><summary>Order <a id="confirm-link" href="#confirm">Confirm</a></summary></details></div>
  <pay-box><button id="slotted" type="button">Pay</button></pay-box>
</main>
<script>
  document.querySelector("pay-box").attachShadow({ mode: "open" }).innerHTML = '<div data-poppy-user-step="interaction"><slot></slot></div>';
  window.__clicks = []; window.__submits = [];
  for (const id of ["locked-btn", "free-btn", "place", "gift", "lockbox", "slotted", "confirm-link"]) {
    document.getElementById(id).addEventListener("click", () => window.__clicks.push(id));
  }
  for (const form of document.forms) {
    form.addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push(form.id); });
  }
  // the page marks the form as soon as a field of it is typed in
  document.getElementById("x").addEventListener("input", () => document.getElementById("late").setAttribute("data-poppy-user-step", "submission"));
</script>"""

FAST = {"fieldWaitMs": 300, "waitForMs": 600}
ONLY_PERSON = "only the person may"


def open_page(loader_page, *tools):
    return loader_page(manifest(*tools), body=PAGE, options=FAST)


def run_dom(loader_page, steps, inputs=None):
    page = open_page(loader_page, dom_tool(steps))
    return page, call_tool(page, "check_availability_ui", inputs or {})["result"]


def value(page, selector):
    return page.evaluate("(s) => document.querySelector(s).value", selector)


def clicks(page):
    return page.evaluate("window.__clicks")


def submits(page):
    return page.evaluate("window.__submits")


def dialogs_seen(page):
    seen = []
    page.on("dialog", lambda d: (seen.append(d.message), dismiss(d)))
    return seen


# ---- interaction: never changed ----

def test_a_fill_inside_an_interaction_mark_is_refused(loader_page):
    page, out = run_dom(loader_page, [step("fill", "#card", "4111")])

    assert out["ok"] is False and out["step"] == 1
    assert 'data-poppy-user-step="interaction"' in out["error"] and ONLY_PERSON in out["error"]
    assert value(page, "#card") == ""


def test_a_select_inside_an_interaction_mark_is_refused(loader_page):
    page, out = run_dom(loader_page, [step("select", "#plan", "b")])

    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert value(page, "#plan") == "a"


def test_a_click_inside_an_interaction_mark_is_refused(loader_page):
    page, out = run_dom(loader_page, [step("click", "#locked-btn")])

    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert clicks(page) == []


def test_a_mark_with_an_unknown_value_counts_as_interaction(loader_page):
    page, out = run_dom(loader_page, [step("fill", "#odd", "x")])

    assert out["ok"] is False and 'data-poppy-user-step="interaction"' in out["error"]
    assert value(page, "#odd") == ""


def test_a_marked_step_is_refused_before_any_step_runs(loader_page):
    page, out = run_dom(loader_page, [step("fill", "#free", "hello"), step("click", "#locked-btn")])

    assert out["ok"] is False and out["step"] == 2
    assert value(page, "#free") == ""          # the first step never ran


def test_steps_without_a_mark_still_run(loader_page):
    page, out = run_dom(loader_page, [step("fill", "#free", "hello"), step("click", "#free-btn"), step("open", "#more")])

    assert out == {"ok": True, "steps": 3, "source": "site", "untrusted": True, "data": {"page_changes": ["text"]}}
    assert value(page, "#free") == "hello" and clicks(page) == ["free-btn"]


# ---- submission: filled, never sent ----

def test_fields_inside_a_submission_mark_may_be_filled_and_ticked(loader_page):
    page, out = run_dom(loader_page, [step("fill", "#name", "Ann"), step("click", "#gift")])

    assert out == {"ok": True, "steps": 2}
    assert value(page, "#name") == "Ann" and clicks(page) == ["gift"]
    assert submits(page) == []


def test_a_click_that_sends_a_submission_form_is_refused(loader_page):
    page, out = run_dom(loader_page, [step("fill", "#name", "Ann"), step("click", "#pay-now")])

    assert out["ok"] is False and out["step"] == 2 and ONLY_PERSON in out["error"]
    assert value(page, "#name") == ""          # refused before anything ran
    assert not_submitted(page)


def test_a_marked_submit_button_is_refused(loader_page):
    page, out = run_dom(loader_page, [step("click", "#send")])

    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert not_submitted(page)


def test_a_button_inside_a_submission_mark_is_refused_even_if_it_is_no_submit_button(loader_page):
    page, out = run_dom(loader_page, [step("click", "#place")])

    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert clicks(page) == []


def test_a_click_on_a_span_inside_the_label_of_a_box_is_filling(loader_page):
    page, out = run_dom(loader_page, [step("click", "#gift-text")])

    assert out == {"ok": True, "steps": 1}
    assert page.evaluate("document.querySelector('#gift').checked") is True and submits(page) == []


def test_a_label_outside_a_mark_does_not_reach_the_marked_field_or_button(loader_page):
    page, out = run_dom(loader_page, [step("click", "#lockbox-label")])
    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert clicks(page) == []

    page, out = run_dom(loader_page, [step("click", "#pay-label")])
    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert not_submitted(page)


def test_a_marked_button_that_is_disabled_for_now_is_refused_before_any_step_runs(loader_page):
    page, out = run_dom(loader_page, [step("fill", "#name", "Ann"), step("click", "#pay-later")])

    assert out["ok"] is False and out["step"] == 2 and ONLY_PERSON in out["error"]
    assert value(page, "#name") == ""


def test_a_reset_button_of_a_form_with_a_marked_field_is_refused(loader_page):
    page = open_page(loader_page, dom_tool([step("click", "#clear")]))
    page.evaluate("document.querySelector('#secret').value = 'kept'")

    out = call_tool(page, "check_availability_ui", {})["result"]

    assert out["ok"] is False and 'data-poppy-user-step="interaction"' in out["error"]
    assert value(page, "#secret") == "kept"


def test_a_form_with_a_submission_fieldset_inside_is_never_sent(loader_page):
    page = open_page(loader_page, form_tool("checkout", "#checkout", {"who": "#who"}))

    out = call_tool(page, "checkout", {"who": "Ann"})["result"]
    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert value(page, "#who") == "" and not_submitted(page)

    page, out = run_dom(loader_page, [step("click", "#checkout-pay")])
    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert not_submitted(page)


def test_a_reset_of_a_form_with_only_submission_fields_is_allowed(loader_page):
    page = open_page(loader_page, dom_tool([step("click", "#checkout-clear")]))
    page.evaluate("document.querySelector('#who').value = 'Ann'")

    out = call_tool(page, "check_availability_ui", {})["result"]

    assert out == {"ok": True, "steps": 1}
    assert value(page, "#who") == ""


def test_a_link_inside_a_summary_inside_a_submission_mark_is_refused(loader_page):
    page, out = run_dom(loader_page, [step("click", "#confirm-link")])

    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert clicks(page) == []


def test_a_slotted_button_inside_a_marked_shadow_wrapper_is_refused(loader_page):
    page, out = run_dom(loader_page, [step("click", "#slotted")])

    assert out["ok"] is False and 'data-poppy-user-step="interaction"' in out["error"]
    assert clicks(page) == []


def test_preflight_reports_a_marked_step(loader_page):
    page = open_page(loader_page, dom_tool([step("fill", "#free", "x"), step("click", "#pay-now")]))

    out = page.evaluate("window.__webmcpForgeLoader.preflight('check_availability_ui', {})")

    assert out["ok"] is False and out["step"] == 2 and ONLY_PERSON in out["error"]


# ---- form tools ----

def test_a_form_tool_on_a_submission_form_is_refused_before_anything_is_filled(loader_page):
    page = open_page(loader_page, form_tool("pay", "#pay", {"name": "#name"}))
    seen = dialogs_seen(page)

    out = call_tool(page, "pay", {"name": "Ann"})["result"]

    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert value(page, "#name") == "" and seen == []
    assert not_submitted(page)


def test_a_form_tool_on_an_interaction_form_says_interaction(loader_page):
    page = open_page(loader_page, form_tool("frozen", "#frozen", {"f": "#f"}))

    out = call_tool(page, "frozen", {"f": "1"})["result"]

    assert out["ok"] is False and out["error"].startswith('the form is marked data-poppy-user-step="interaction"')
    assert value(page, "#f") == "" and not_submitted(page)


def test_a_form_tool_whose_submit_button_is_marked_is_refused(loader_page):
    page = open_page(loader_page, form_tool("order", "#order", {"note": "#note"}))

    out = call_tool(page, "order", {"note": "hi"})["result"]

    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert not_submitted(page)


def test_a_form_tool_never_fills_a_marked_field(loader_page):
    page = open_page(loader_page, form_tool("plain", "#plain", {"q": "#q", "secret": "#secret"}))

    out = call_tool(page, "plain", {"q": "soup", "secret": "x"})["result"]

    assert out["ok"] is False and "field secret" in out["error"] and ONLY_PERSON in out["error"]
    assert value(page, "#q") == "" and value(page, "#secret") == ""
    assert not_submitted(page)


def test_a_form_with_a_marked_field_is_sent_when_that_field_is_left_alone(loader_page):
    page = open_page(loader_page, form_tool("plain", "#plain", {"q": "#q", "secret": "#secret"}))

    out = call_tool(page, "plain", {"q": "soup"})["result"]

    assert out["ok"] is True and out["submitted"] is True
    assert wait_for_submit(page) == ["plain"]


def test_a_mark_the_page_adds_while_the_form_is_filled_stops_the_send(loader_page):
    page = open_page(loader_page, form_tool("late", "#late", {"x": "#x"}))

    out = call_tool(page, "late", {"x": "1"})["result"]

    assert out["ok"] is False and ONLY_PERSON in out["error"]
    assert not_submitted(page)
