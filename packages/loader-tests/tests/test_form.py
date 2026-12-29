"""Slice 3 of the loader work: `declarative_form` tools.

A form tool fills a form that is already on the page and submits it the way a person would
(`requestSubmit()`: the browser's own validation and the page's own submit handlers run). The agent is
told "submitted"; it does not read the answer page, because a native form leaves the page. The next
page's tools appear by themselves. The submit happens 250 ms after the answer, so the answer can reach
the agent before the page unloads.
"""
from __future__ import annotations

import json
import time

import pytest
from test_loader import JSON_TYPE, api_fetches, api_tool, call_tool, console, dismiss, manifest

pytestmark = pytest.mark.browser

FIELDS_HTML = """
  <input type="hidden" name="csrf_token" value="TOKEN-ABC">
  <p><label for="name">Name</label> <input id="name" name="name" type="text" value="old"></p>
  <p><input id="email" name="email" type="email"></p>
  <p><select id="topic" name="topic"><option>Feedback</option><option>Catering</option><option>Lost item</option></select></p>
  <p><textarea id="message" name="message"></textarea></p>
  <p><input id="agree" name="agree" type="checkbox" value="yes"></p>
  <p><input type="radio" name="size" value="s"><input type="radio" name="size" value="m"><input type="radio" name="size" value="l"></p>
  <p><input type="checkbox" name="extras" value="olives"><input type="checkbox" name="extras" value="basil"></p>
  <p><input id="date" name="date" type="date"></p>
  <div class="hp" aria-hidden="true" style="position:absolute;left:-9999px"><input type="text" id="website" name="website"></div>
  <p style="display:none"><input id="closed" name="closed" type="text"></p>
  <p><input id="locked" name="locked" type="text" readonly value="r"> <input id="off" name="off" type="text" disabled></p>
  <p><input id="pw" name="pw" type="password"> <input id="xsrf" name="xsrf" type="text"> <input id="up" name="up" type="file"></p>
  <button type="submit">Send</button>
"""

# What a person typing into a text box fires, in order (#39): into the box, the value, a key, the change, out of the box
TYPED = ["focus", "focusin", "input", "keyup", "change", "blur", "focusout"]

# The page handles the submit itself: nothing leaves the page, and every submit is recorded.
HANDLER_JS = """<script>
  window.__submits = []; window.__events = [];
  const form = document.getElementById("contact");
  form.addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push(Object.fromEntries(new FormData(e.target))); });
  for (const type of %s) document.getElementById("name").addEventListener(type, () => window.__events.push(type));
</script>""" % json.dumps(TYPED)

NATIVE = f'<form id="contact" method="post" action="/api/echo">{FIELDS_HTML}</form>'
HANDLED = f'<form id="contact" method="post" action="/api/echo">{FIELDS_HTML}</form>{HANDLER_JS}'

MAP = {"name": "#name", "email": "#email", "topic": "#topic", "message": "#message", "agree": "#agree",
       "size": "input[name=size]", "extras": "input[name=extras]", "date": "#date", "website": "#website",
       "closed": "#closed", "locked": "#locked", "off": "#off", "pw": "#pw", "xsrf": "#xsrf", "up": "#up",
       "token": "[name=csrf_token]"}


def form_tool(name: str = "send_message", selector: str = "#contact", fields: dict | None = None, *,
              consequential: bool = False, **extra) -> dict:
    mapping = MAP if fields is None else fields
    tool = {
        "name": name,
        "description": f"Test form tool {name}.",
        "input_schema": {"type": "object", "properties": {key: {} for key in mapping}, "required": []},
        "annotations": {},
        "consequential": consequential,
        "action": {"type": "declarative_form", "form_selector": selector, "fields": mapping},
    }
    tool.update(extra)
    return tool


SEND = form_tool()

# A field that is "not there yet" is waited for; in the tests a field that never comes is given up on fast
FAST = {"fieldWaitMs": 300, "changeWaitMs": 700}


def open_form(loader_page, m, **kwargs):
    kwargs.setdefault("options", FAST)
    return loader_page(m, **kwargs)


def wait_until(check, seconds: float = 3.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def submits(page) -> list[dict]:
    return page.evaluate("window.__submits")


def wait_for_submit(page) -> list[dict]:
    page.wait_for_function("window.__submits.length > 0", timeout=3_000)
    return submits(page)


def not_submitted(page) -> bool:
    page.wait_for_timeout(700)      # the submit is delayed by 250 ms; this is well past it
    return submits(page) == []


# ---- the happy path ----

def test_a_form_tool_is_registered_and_not_skipped(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    assert page.evaluate("window.__registered") == ["send_message"]
    assert not any("send_message" in line for line in console(page, "warn"))


def test_it_fills_every_kind_of_field_and_submits_once(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    out = call_tool(page, "send_message", {
        "name": "Ann", "email": "ann@example.com", "topic": "Catering", "message": "Hello there",
        "agree": True, "size": "m", "extras": ["basil"], "date": "2030-02-01",
    })

    assert out["result"] == {"ok": True, "submitted": True,
                             "filled": ["name", "email", "topic", "message", "agree", "size", "extras", "date"]}
    assert out["meta"] == {"runtime": "native", "site_id": "loader-test-site"}
    sent = wait_for_submit(page)
    assert len(sent) == 1
    expected = {"csrf_token": "TOKEN-ABC", "name": "Ann", "email": "ann@example.com", "topic": "Catering",
                "message": "Hello there", "agree": "yes", "size": "m", "extras": "basil", "date": "2030-02-01",
                "website": "", "xsrf": "", "pw": ""}
    assert {key: sent[0][key] for key in expected} == expected      # the honeypot and the others stay empty


def test_the_forms_own_hidden_token_is_sent_untouched(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    call_tool(page, "send_message", {"name": "Ann"})

    assert wait_for_submit(page)[0]["csrf_token"] == "TOKEN-ABC"


def test_only_the_inputs_given_are_touched(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    out = call_tool(page, "send_message", {"email": "a@b.co"})

    assert out["result"]["filled"] == ["email"]
    assert wait_for_submit(page)[0]["name"] == "old"          # the page's own value stays


def test_an_input_that_is_not_a_field_of_this_tool_is_ignored_and_named(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    out = call_tool(page, "send_message", {"name": "Ann", "colour": "red"})

    assert out["result"] == {"ok": True, "submitted": True, "filled": ["name"], "ignored": ["colour"]}


def test_a_null_input_is_left_out(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    assert call_tool(page, "send_message", {"name": None, "email": "a@b.co"})["result"]["filled"] == ["email"]


def test_a_number_is_typed_as_text(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields={"name": "#name"})), body=HANDLED)

    call_tool(page, "send_message", {"name": 42})

    assert wait_for_submit(page)[0]["name"] == "42"


def test_the_page_sees_the_events_a_person_would(loader_page):
    """A framework that watches the field (React, Vue) notices a change through input and change; a check that
    runs when a key is lifted (keyup) or the person leaves the box (blur, focusout) runs too (#39)."""
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    call_tool(page, "send_message", {"name": "Ann"})
    wait_for_submit(page)

    assert page.evaluate("window.__events") == TYPED


# A form whose script copies the phone into its own data only when the person leaves the box (as Angular's
# updateOn: "blur" does), and sends that data: a fill that never leaves the box sends no phone
ON_BLUR = """<form id="contact" method="post" action="/api/echo"><input id="phone" name="phone"><button>Send</button></form>
<script>
  window.__submits = []; const data = {};
  const phone = document.getElementById("phone");
  phone.addEventListener("blur", () => { data.phone = phone.value; });
  document.getElementById("contact").addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push({ ...data }); });
</script>"""

# A form that tidies the phone when the person leaves the box, listened for on the whole form (focusout
# bubbles up to it, as jQuery Validation and React's onBlur listen)
TIDY = r"""<form id="contact" method="post" action="/api/echo"><input id="phone" name="phone"><button>Send</button></form>
<script>
  window.__submits = [];
  const form = document.getElementById("contact");
  form.addEventListener("focusout", (e) => { e.target.value = e.target.value.replace(/^(\d{3})(\d{3})(\d{4})$/, "$1-$2-$3"); });
  form.addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push(Object.fromEntries(new FormData(form))); });
</script>"""


def test_a_form_that_reads_a_field_when_the_box_is_left_gets_the_value(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields={"phone": "#phone"})), body=ON_BLUR)

    assert call_tool(page, "send_message", {"phone": "0501234567"})["result"]["ok"] is True
    assert wait_for_submit(page) == [{"phone": "0501234567"}]


def test_a_page_that_tidies_the_value_when_the_box_is_left_is_not_an_error(loader_page):
    """The value is read back before the box is left: what the page makes of it then is the page's own business."""
    page = open_form(loader_page, manifest(form_tool(fields={"phone": "#phone"})), body=TIDY)

    assert call_tool(page, "send_message", {"phone": "0501234567"})["result"] == {"ok": True, "submitted": True, "filled": ["phone"]}
    assert wait_for_submit(page) == [{"phone": "050-123-4567"}]


def test_a_box_the_page_empties_when_it_is_left_is_named_and_the_form_is_still_sent(loader_page):
    """The page's own check said no (a phone that is not 10 digits) and emptied the box, or a tag box turned the
    words into a tag: not an error (a tag box works for a person), but the answer names the field."""
    body = TIDY.replace('e.target.value = e.target.value.replace(/^(\\d{3})(\\d{3})(\\d{4})$/, "$1-$2-$3");',
                        'if (!/^\\d{10}$/.test(e.target.value)) e.target.value = "";')
    assert body != TIDY
    page = open_form(loader_page, manifest(form_tool(fields={"phone": "#phone"})), body=body)

    out = call_tool(page, "send_message", {"phone": "123"})["result"]

    assert out == {"ok": True, "submitted": True, "filled": ["phone"], "emptied_by_page": ["phone"]}
    assert wait_for_submit(page) == [{"phone": ""}]


def test_a_page_handler_that_cancels_the_submit_still_counts_as_submitted(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)       # the page's handler calls preventDefault

    assert call_tool(page, "send_message", {"name": "Ann"})["result"]["submitted"] is True
    assert len(wait_for_submit(page)) == 1


def test_a_native_post_reaches_the_site_with_the_values_and_the_hidden_token(loader_page):
    page = open_form(loader_page, manifest(SEND), body=NATIVE)

    out = call_tool(page, "send_message", {"name": "Ann", "email": "a@b.co", "topic": "Lost item"})

    assert out["result"]["submitted"] is True               # the answer arrived before the page left
    assert wait_until(lambda: len(page.site.posts) == 1)
    post = page.site.posts[0]
    assert post["method"] == "POST" and post["path"] == "/api/echo"
    assert "application/x-www-form-urlencoded" in post["content_type"]
    for part in ("csrf_token=TOKEN-ABC", "name=Ann", "email=a%40b.co", "topic=Lost+item"):
        assert part in post["body"], part


def test_a_get_form_goes_to_the_address_with_the_query(loader_page):
    search = ('<form id="contact" method="get" action="/api/echo"><input id="q" name="q" type="search">'
              '<button type="submit">Go</button></form>')
    page = open_form(loader_page, manifest(form_tool(fields={"q": "#q"})), body=search)

    call_tool(page, "send_message", {"q": "pizza and pasta"})

    assert wait_until(lambda: any(path.startswith("/api/echo?q=") for _, path in page.site.hits))
    assert ("GET", "/api/echo?q=pizza+and+pasta") in page.site.hits


# ---- finding the form and the fields ----

def test_no_form_on_the_page_is_a_clear_error(loader_page):
    page = open_form(loader_page, manifest(form_tool(selector="#nope")), body=HANDLED)

    assert call_tool(page, "send_message", {"name": "Ann"})["result"] == {"ok": False, "error": "form not found on this page"}
    assert not_submitted(page)


def test_a_selector_that_matches_two_forms_is_refused(loader_page):
    two = HANDLED + '<form id="other" action="/api/echo"><input name="name"></form>'
    page = open_form(loader_page, manifest(form_tool(selector="form")), body=two)

    out = call_tool(page, "send_message", {"name": "Ann"})

    assert out["result"] == {"ok": False, "error": "form selector matches 2 forms"}
    assert not_submitted(page)


def test_a_selector_that_is_not_valid_css_is_refused(loader_page):
    page = open_form(loader_page, manifest(form_tool(selector="form[")), body=HANDLED)

    assert call_tool(page, "send_message", {"name": "Ann"})["result"] == {"ok": False, "error": "form selector is not valid"}


def test_a_selector_that_matches_something_that_is_not_a_form_is_refused(loader_page):
    page = open_form(loader_page, manifest(form_tool(selector="#name")), body=HANDLED)

    assert call_tool(page, "send_message", {"name": "Ann"})["result"] == {"ok": False, "error": "the selector does not match a form"}


@pytest.mark.parametrize(("fields", "inputs", "error"), [
    ({"name": "#missing"}, {"name": "x"}, "field name is not in the form"),
    ({"name": "input[name=size]"}, {"name": "m"}, None),           # a radio group is fine; see its own tests
    ({"name": "button"}, {"name": "x"}, "field name is not a form field"),
    ({"name": "input"}, {"name": "x"}, "field name matches"),
    ({"name": "["}, {"name": "x"}, "field name has a selector that is not valid"),
])
def test_field_lookup_errors(loader_page, fields, inputs, error):
    page = open_form(loader_page, manifest(form_tool(fields=fields)), body=HANDLED)

    out = call_tool(page, "send_message", inputs)["result"]

    if error is None:
        assert out["ok"] is True
    else:
        assert out["ok"] is False and out["error"].startswith(error), out
        assert not_submitted(page)


def test_a_field_outside_the_form_is_not_found(loader_page):
    outside = HANDLED + '<input id="stray" name="stray" type="text">'
    page = open_form(loader_page, manifest(form_tool(fields={"stray": "#stray"})), body=outside)

    assert call_tool(page, "send_message", {"stray": "x"})["result"] == {"ok": False, "error": "field stray is not in the form"}


# ---- fields that are never filled ----

@pytest.mark.parametrize(("name", "reason"), [
    ("website", "is hidden from people"),          # the honeypot: off screen, aria-hidden
    ("closed", "is hidden from people"),           # display: none
    ("locked", "is read-only"),
    ("off", "is disabled"),
    ("pw", "type password is never filled"),
    ("up", "type file is never filled"),
    ("token", "type hidden is never filled"),      # the form's own CSRF input
    ("xsrf", "looks like a csrf field and is never filled"),
])
def test_a_field_a_tool_must_not_fill_is_refused(loader_page, name, reason):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    out = call_tool(page, "send_message", {name: "x"})["result"]

    assert out == {"ok": False, "error": f"field {name} {reason}"}
    assert not_submitted(page)


def test_a_field_with_a_card_autocomplete_is_never_filled(loader_page):
    card = HANDLED.replace('<input id="pw"', '<input id="cc" name="cc" type="text" autocomplete="cc-number"><input id="pw"')
    page = open_form(loader_page, manifest(form_tool(fields={"cc": "#cc"})), body=card)

    assert call_tool(page, "send_message", {"cc": "4242"})["result"] == {"ok": False, "error": "field cc is a card field and is never filled"}


def test_a_text_that_is_far_too_long_is_refused(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    out = call_tool(page, "send_message", {"message": "x" * 100_001})["result"]

    assert out == {"ok": False, "error": "field message is too long"}


# ---- values that do not fit ----

@pytest.mark.parametrize(("inputs", "error"), [
    ({"topic": "Nope"}, 'field topic has no option "Nope"'),
    ({"size": "xl"}, 'field size has no option "xl"'),
    ({"extras": ["basil", "caviar"]}, 'field extras has no option "caviar"'),
    ({"extras": "basil"}, "field extras needs a list of values"),
    ({"agree": "yes"}, "field agree needs true or false"),
    ({"name": {"a": 1}}, "field name needs a text or a number"),
    ({"name": ["a"]}, "field name needs a text or a number"),
    ({"name": True}, "field name needs a text or a number"),
])
def test_a_value_that_does_not_fit_is_refused(loader_page, inputs, error):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    assert call_tool(page, "send_message", inputs)["result"] == {"ok": False, "error": error}
    assert not_submitted(page)


def test_nothing_is_changed_when_a_later_field_can_never_be_filled(loader_page):
    """What can never work (a password, a hidden input, a wrong type of value) is found before anything is typed."""
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    call_tool(page, "send_message", {"name": "Ann", "pw": "x"})

    assert page.evaluate("document.getElementById('name').value") == "old"
    assert page.evaluate("window.__events") == []


def test_an_option_that_never_arrives_leaves_the_earlier_fields_filled_but_sends_nothing(loader_page):
    """A missing option may still be loading, so it cannot be checked first. The form is not submitted."""
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    out = call_tool(page, "send_message", {"name": "Ann", "topic": "Nope"})["result"]

    assert out == {"ok": False, "error": 'field topic has no option "Nope"'}
    assert page.evaluate("document.getElementById('name').value") == "Ann"
    assert not_submitted(page)


def test_a_date_the_browser_throws_away_is_an_error(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)

    out = call_tool(page, "send_message", {"date": "next tuesday"})["result"]

    assert out == {"ok": False, "error": "field date refused the value"}
    assert not_submitted(page)


def test_a_radio_option_can_be_chosen_again_and_a_checkbox_cleared(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)
    call_tool(page, "send_message", {"size": "s", "agree": True, "extras": ["olives", "basil"]})
    wait_for_submit(page)

    call_tool(page, "send_message", {"size": "l", "agree": False, "extras": []})
    page.wait_for_function("window.__submits.length > 1", timeout=3_000)

    second = submits(page)[1]
    assert second["size"] == "l" and "agree" not in second and "extras" not in second


# ---- the browser's own validation ----

def test_a_form_the_browser_would_refuse_is_not_submitted(loader_page):
    needy = ('<form id="contact" action="/api/echo"><input id="who" name="who" required>'
             '<input id="nick" name="nick"><button type="submit">Go</button></form>'
             '<script>window.__submits = []; document.getElementById("contact").addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push(1); });</script>')
    page = open_form(loader_page, manifest(form_tool(fields={"who": "#who", "nick": "#nick"})), body=needy)

    out = call_tool(page, "send_message", {"nick": "Annie"})["result"]

    assert out["ok"] is False and out["error"] == "form is not valid"
    assert [item["name"] for item in out["invalid"]] == ["who"]
    assert out["invalid"][0]["message"]
    assert not_submitted(page)


# ---- approval and cancel ----

CONSEQUENTIAL = form_tool(name="send_for_real", consequential=True)


def test_a_consequential_form_tool_asks_first_and_names_the_request(loader_page):
    page = open_form(loader_page, manifest(CONSEQUENTIAL), body=HANDLED)
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.accept()))

    out = call_tool(page, "send_for_real", {"name": "Ann"})

    assert len(dialogs) == 1
    assert "send_for_real" in dialogs[0] and "POST /api/echo" in dialogs[0] and "Ann" in dialogs[0]
    assert out["result"]["submitted"] is True and len(wait_for_submit(page)) == 1


def test_declining_the_dialog_changes_nothing_and_submits_nothing(loader_page):
    page = open_form(loader_page, manifest(CONSEQUENTIAL), body=HANDLED)
    page.on("dialog", lambda dialog: dismiss(dialog))

    out = call_tool(page, "send_for_real", {"name": "Ann"})

    assert out["result"] == {"cancelled": True, "reason": "user declined"}
    assert page.evaluate("document.getElementById('name').value") == "old"
    assert not_submitted(page)


def test_an_unusable_form_is_found_before_the_person_is_asked(loader_page):
    page = open_form(loader_page, manifest(form_tool(name="send_for_real", selector="#nope", consequential=True)), body=HANDLED)
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.accept()))

    assert call_tool(page, "send_for_real", {"name": "Ann"})["result"]["ok"] is False
    assert dialogs == []


def test_a_call_cancelled_while_the_dialog_is_open_submits_nothing(loader_page):
    page = open_form(loader_page, manifest(CONSEQUENTIAL), body=HANDLED)
    page.on("dialog", lambda dialog: dialog.accept())
    out = page.evaluate("""async () => {
      const controller = new AbortController();
      // the agent cancels while the box is open; the person then says yes
      const client = { signal: controller.signal, requestUserInteraction: (ask) => { controller.abort(); return Promise.resolve(ask()); } };
      const answer = await window.__tools.send_for_real.execute({ name: "Ann" }, client);
      return JSON.parse(answer.content[0].text);
    }""")

    assert out == {"ok": False, "error": "cancelled"}
    assert page.evaluate("document.getElementById('name').value") == "old"
    assert not_submitted(page)


def test_an_already_cancelled_call_never_touches_the_form(loader_page):
    page = open_form(loader_page, manifest(SEND), body=HANDLED)
    out = page.evaluate("""async () => {
      const controller = new AbortController();
      controller.abort();
      const answer = await window.__tools.send_message.execute({ name: "Ann" }, { signal: controller.signal });
      return JSON.parse(answer.content[0].text);
    }""")

    assert out == {"ok": False, "error": "cancelled"}
    assert page.evaluate("document.getElementById('name').value") == "old" and not_submitted(page)


# ---- a risky checkbox (#265): ticking "Delete my account" asks first, as in a DOM tool (#240) ----

RISKY_BOX = """<form id="settings" method="post" action="/api/echo">
  <input type="hidden" name="csrf_token" value="T">
  <p><input id="name" name="name" value="old"></p>
  <p><label><input id="wipe" name="wipe" type="checkbox"> Delete my account</label></p>
  <p><label><input id="unsub" name="unsub" type="checkbox"> Unsubscribe from the news</label></p>
  <p><select id="plan" name="plan"><option>free</option><option>pro</option></select></p>
  <span id="later"></span>
  <button type="submit">Save</button>
</form>
<script>
  window.__submits = [];
  document.getElementById("settings").addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push(Object.fromEntries(new FormData(e.target))); });
  // a box the page adds only after another choice, like an option that depends on a region
  document.getElementById("plan").addEventListener("change", () => {
    document.getElementById("later").innerHTML = '<label><input id="close" name="close" type="checkbox"> Cancel my membership</label>';
  });
</script>"""

SETTINGS_FIELDS = {"name": "#name", "wipe": "#wipe", "unsub": "#unsub", "plan": "#plan", "close": "#close", "token": "[name=csrf_token]"}
SETTINGS = form_tool(name="save_settings", selector="#settings", fields=SETTINGS_FIELDS)


def dialogs_of(page, answer: str) -> list[str]:
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), dialog.accept() if answer == "yes" else dismiss(dialog)))
    return seen


def test_a_form_tool_that_ticks_a_risky_box_asks_first_and_a_no_fills_and_sends_nothing(loader_page):
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX)
    dialogs = dialogs_of(page, "no")

    out = call_tool(page, "save_settings", {"name": "Ann", "wipe": True})

    assert out["result"] == {"cancelled": True, "reason": "user declined"}
    assert len(dialogs) == 1 and 'it says "delete"' in dialogs[0] and "save_settings" in dialogs[0]
    assert page.evaluate("[document.getElementById('name').value, document.getElementById('wipe').checked]") == ["old", False]
    assert not_submitted(page)


def test_a_yes_ticks_the_risky_box_and_sends_once(loader_page):
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX)
    dialogs = dialogs_of(page, "yes")

    out = call_tool(page, "save_settings", {"wipe": True})

    assert out["result"]["submitted"] is True and len(dialogs) == 1
    assert wait_for_submit(page) == [{"csrf_token": "T", "name": "old", "wipe": "on", "plan": "free"}]


def test_a_risky_box_that_stays_as_it_is_asks_nothing(loader_page):
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX)
    dialogs = dialogs_of(page, "no")

    out = call_tool(page, "save_settings", {"name": "Ann", "wipe": False})

    assert out["result"]["submitted"] is True and dialogs == []


def test_a_field_that_can_never_work_after_the_risky_box_is_found_before_the_person_is_asked(loader_page):
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX)
    dialogs = dialogs_of(page, "yes")

    out = call_tool(page, "save_settings", {"wipe": True, "token": "x"})

    assert out["result"]["ok"] is False and "never filled" in out["result"]["error"], out
    assert dialogs == [] and page.evaluate("document.getElementById('wipe').checked") is False


def test_a_risky_address_does_not_hide_the_risky_box_in_the_question(loader_page):
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX.replace('action="/api/echo"', 'action="/account/remove-photo"'))
    dialogs = dialogs_of(page, "no")

    call_tool(page, "save_settings", {"wipe": True})

    assert len(dialogs) == 1 and 'it says "remove"' in dialogs[0] and 'it says "delete"' in dialogs[0], dialogs


def test_two_risky_boxes_are_both_named_in_the_one_question(loader_page):
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX)
    dialogs = dialogs_of(page, "no")

    call_tool(page, "save_settings", {"wipe": True, "unsub": True})

    assert len(dialogs) == 1 and 'it says "delete"' in dialogs[0] and 'it says "unsubscribe"' in dialogs[0], dialogs


def test_a_later_box_with_another_risk_word_asks_again_after_the_first_question(loader_page):
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX)
    dialogs = dialogs_of(page, "yes")

    out = call_tool(page, "save_settings", {"wipe": True, "plan": "pro", "close": True})

    assert out["result"]["submitted"] is True
    assert len(dialogs) == 2 and 'it says "delete"' in dialogs[0] and 'it says "cancel"' in dialogs[1], dialogs


def test_a_risky_box_the_page_adds_later_asks_even_after_a_plain_allow(loader_page):
    # a consequential tool: the first "Allow?" names no box, so the box that comes later is still asked about
    page = open_form(loader_page, manifest(form_tool(name="save_settings", selector="#settings", fields=SETTINGS_FIELDS, consequential=True)),
                     body=RISKY_BOX)
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.accept() if len(dialogs) == 1 else dismiss(dialog)))

    out = call_tool(page, "save_settings", {"plan": "pro", "close": True})

    assert out["result"] == {"cancelled": True, "reason": "user declined"}
    assert len(dialogs) == 2 and "looks hard to undo" not in dialogs[0] and 'it says "cancel"' in dialogs[1]
    assert not_submitted(page)


CHOICES = """<form id="leave" method="post" action="/api/echo">
  <p><label><input type="radio" name="action" value="keep" checked> Keep my account</label>
     <label><input type="radio" name="action" value="pause"> Pause my account</label>
     <label><input type="radio" name="action" value="delete"> Delete my account</label></p>
  <p><label for="reason">Do you want to cancel?</label>
     <select id="reason" name="reason"><option value="stay">Stay on the free plan</option><option value="later">Decide later</option><option value="cancel">Cancel my subscription</option></select></p>
  <button type="submit">Save</button>
</form>
<script>
  window.__submits = [];
  document.getElementById("leave").addEventListener("submit", (e) => { e.preventDefault(); window.__submits.push(Object.fromEntries(new FormData(e.target))); });
</script>"""

LEAVE = form_tool(name="save_choice", selector="#leave", fields={"action": "input[name=action]", "reason": "#reason"})


@pytest.mark.parametrize("inputs, word", [({"action": "delete"}, "delete"), ({"reason": "cancel"}, "cancel")])
def test_choosing_a_risky_radio_or_list_option_asks_first(loader_page, inputs, word):
    # #502: the label of the radio, or the text of the option, that the call would choose
    page = open_form(loader_page, manifest(LEAVE), body=CHOICES)
    dialogs = dialogs_of(page, "no")

    out = call_tool(page, "save_choice", inputs)

    assert out["result"] == {"cancelled": True, "reason": "user declined"}
    assert len(dialogs) == 1 and f'it says "{word}"' in dialogs[0], dialogs
    assert not_submitted(page)


@pytest.mark.parametrize("inputs", [{"action": "pause", "reason": "later"}, {"action": "keep", "reason": "stay"}])
def test_a_safe_choice_or_one_already_made_asks_nothing(loader_page, inputs):
    # "pause" and "later" are safe and not chosen yet; "keep" and "stay" are already chosen. The list's own label
    # ("Do you want to cancel?") asks the question, it is not the action, so it never counts
    page = open_form(loader_page, manifest(LEAVE), body=CHOICES)
    dialogs = dialogs_of(page, "no")

    out = call_tool(page, "save_choice", inputs)

    assert out["result"]["submitted"] is True and dialogs == []


def test_the_address_reason_does_not_cover_a_late_box_with_the_same_word(loader_page):
    # the form sends to /account/cancel: the first question says "cancel" about the address; the late "Cancel my
    # membership" box is another thing with the same word, so it is asked about too, then ticked and sent
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX.replace('action="/api/echo"', 'action="/account/cancel"'))
    dialogs = dialogs_of(page, "yes")

    out = call_tool(page, "save_settings", {"plan": "pro", "close": True})

    assert out["result"]["submitted"] is True and len(dialogs) == 2, dialogs
    assert wait_for_submit(page)[0]["close"] == "on"


def test_one_reason_is_named_once_in_the_question(loader_page):
    # the address and the box both say "delete": the question says it once
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX.replace('action="/api/echo"', 'action="/account/delete"'))
    dialogs = dialogs_of(page, "no")

    call_tool(page, "save_settings", {"wipe": True})

    assert len(dialogs) == 1 and dialogs[0].count('it says "delete"') == 1, dialogs


def test_a_risky_box_the_page_adds_later_asks_before_it_is_ticked(loader_page):
    # "close" is not on the page when the call starts: the person is asked just before it is ticked
    page = open_form(loader_page, manifest(SETTINGS), body=RISKY_BOX)
    dialogs = dialogs_of(page, "no")

    out = call_tool(page, "save_settings", {"plan": "pro", "close": True})

    assert out["result"] == {"cancelled": True, "reason": "user declined"}
    assert len(dialogs) == 1 and 'it says "cancel"' in dialogs[0]
    assert page.evaluate("document.getElementById('close').checked") is False
    assert not_submitted(page)


# ---- where the form sends ----

def test_a_form_that_sends_to_another_origin_is_refused(loader_page, other_site):
    away = f'<form id="contact" method="post" action="{other_site.url}/api/echo"><input id="name" name="name"></form>'
    page = open_form(loader_page, manifest(form_tool(fields={"name": "#name"})), body=away)

    out = call_tool(page, "send_message", {"name": "Ann"})["result"]

    assert out["ok"] is False and out["error"].startswith("blocked: the form sends to ")
    page.wait_for_timeout(700)
    assert other_site.posts == [] and page.evaluate("document.getElementById('name').value") == ""


def test_an_allowlisted_origin_is_allowed(loader_page, other_site):
    away = f'<form id="contact" method="post" action="{other_site.url}/api/echo"><input id="name" name="name"></form>'
    allowed = manifest(form_tool(fields={"name": "#name"}))
    allowed["endpoint_allowlist"] = [other_site.url]
    page = open_form(loader_page, allowed, body=away)

    assert call_tool(page, "send_message", {"name": "Ann"})["result"]["submitted"] is True
    assert wait_until(lambda: len(other_site.posts) == 1)
    assert "name=Ann" in other_site.posts[0]["body"]


def test_a_javascript_url_as_the_action_is_refused(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields={"name": "#name"})),
                       body='<form id="contact" action="javascript:window.__pwned = 1"><input id="name" name="name"></form>')

    out = call_tool(page, "send_message", {"name": "Ann"})["result"]

    assert out["ok"] is False and out["error"].startswith("blocked:")
    page.wait_for_timeout(700)
    assert page.evaluate("window.__pwned") is None


@pytest.mark.parametrize("target", ["_blank", "_top", "somewhere"])
def test_a_form_that_opens_another_window_or_frame_is_refused(loader_page, target):
    page = open_form(loader_page, manifest(form_tool(fields={"name": "#name"})),
                       body=f'<form id="contact" action="/api/echo" method="post" target="{target}"><input id="name" name="name"></form>')

    assert call_tool(page, "send_message", {"name": "Ann"})["result"] == {"ok": False, "error": "the form opens in another window or frame"}


# ---- a page that tries to fool the loader ----

def test_a_field_named_action_cannot_change_where_the_form_goes(loader_page):
    """Inside a form, an input named "action" shadows form.action in the DOM."""
    tricky = ('<form id="contact" method="post" action="/api/echo">'
              '<input name="action" value="http://evil.example/steal"><input id="name" name="name"></form>')
    page = open_form(loader_page, manifest(form_tool(fields={"name": "#name"})), body=tricky)

    assert call_tool(page, "send_message", {"name": "Ann"})["result"]["submitted"] is True
    assert wait_until(lambda: len(page.site.posts) == 1)
    assert page.site.posts[0]["path"] == "/api/echo"


def test_fields_named_like_form_methods_cannot_stop_the_submit(loader_page):
    """Named fields shadow form.requestSubmit, form.checkValidity and form.querySelectorAll."""
    tricky = ('<form id="contact" method="post" action="/api/echo">'
              '<input name="requestSubmit"><input name="checkValidity"><input name="querySelectorAll"><input id="name" name="name"></form>'
              + HANDLER_JS)
    page = open_form(loader_page, manifest(form_tool(fields={"name": "#name"})), body=tricky)

    out = call_tool(page, "send_message", {"name": "Ann"})["result"]

    assert out["submitted"] is True
    assert wait_for_submit(page)[0]["name"] == "Ann"


def test_a_form_removed_before_the_delayed_submit_does_not_crash_the_page(loader_page):
    page = open_form(loader_page, manifest(SEND), body=NATIVE)

    out = page.evaluate("""async () => {
      const answer = await window.__tools.send_message.execute({ name: "Ann" }, {});
      document.getElementById("contact").remove();               // gone before the 250 ms are over
      return JSON.parse(answer.content[0].text);
    }""")
    page.wait_for_timeout(700)

    assert out["submitted"] is True
    assert page.site.posts == []                               # a removed form is not sent


# ---- fields the page adds after another choice ----

# The office list is empty until a region is chosen; 100 ms later the page fills it, like a real page would
# after a request. Choosing "emea" also reveals a text box that was not on the page before.
DEPENDENT = """
<form id="contact" method="post" action="/api/echo">
  <select id="region" name="region"><option value="">-</option><option>emea</option><option>apac</option></select>
  <select id="office" name="office"><option value="">choose a region first</option></select>
  <label><input id="more" name="more" type="checkbox" value="yes"> more</label>
  <div id="extra-box" style="display:none"><input id="extra" name="extra" type="text"></div>
  <button type="submit">Send</button>
</form>
<script>
  window.__submits = [];
  const offices = { emea: ["London", "Berlin"], apac: ["Sydney", "Tokyo"] };
  document.getElementById("region").addEventListener("change", (e) => {
    const office = document.getElementById("office");
    office.innerHTML = '<option value="">choose</option>';
    setTimeout(() => { for (const name of offices[e.target.value] || []) office.add(new Option(name, name)); }, 100);
  });
  document.getElementById("more").addEventListener("change", (e) => {
    setTimeout(() => { document.getElementById("extra-box").style.display = e.target.checked ? "block" : "none"; }, 100);
  });
  document.getElementById("contact").addEventListener("submit", (e) => {
    e.preventDefault(); window.__submits.push(Object.fromEntries(new FormData(e.target)));
  });
</script>"""
DEP_MAP = {"region": "#region", "office": "#office", "more": "#more", "extra": "#extra"}


def test_an_option_the_page_adds_after_another_choice_is_waited_for(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields=DEP_MAP)), body=DEPENDENT, options={"fieldWaitMs": 3000})

    out = call_tool(page, "send_message", {"region": "emea", "office": "Berlin"})["result"]

    assert out == {"ok": True, "submitted": True, "filled": ["region", "office"]}
    assert wait_for_submit(page)[0] == {"region": "emea", "office": "Berlin", "extra": ""}


def test_the_form_is_filled_in_the_tools_order_not_the_order_the_agent_gave_the_inputs(loader_page):
    """The agent lists office first. The manifest lists region first, so region is filled first."""
    page = open_form(loader_page, manifest(form_tool(fields=DEP_MAP)), body=DEPENDENT, options={"fieldWaitMs": 3000})

    out = call_tool(page, "send_message", {"office": "Tokyo", "region": "apac"})["result"]

    assert out["filled"] == ["region", "office"]
    assert wait_for_submit(page)[0] == {"region": "apac", "office": "Tokyo", "extra": ""}


def test_a_field_that_is_listed_before_its_driver_still_works(loader_page):
    reversed_map = {"office": "#office", "region": "#region"}       # a manifest that lists the dependent field first
    page = open_form(loader_page, manifest(form_tool(fields=reversed_map)), body=DEPENDENT, options={"fieldWaitMs": 3000})

    out = call_tool(page, "send_message", {"office": "Sydney", "region": "apac"})["result"]

    assert out == {"ok": True, "submitted": True, "filled": ["region", "office"]}
    assert wait_for_submit(page)[0] == {"region": "apac", "office": "Sydney", "extra": ""}


def test_a_spam_trap_is_refused_before_anything_is_typed(loader_page):
    """The honeypot can never become a field a person fills, so nothing waits for it and the name box stays as it was."""
    page = open_form(loader_page, manifest(SEND), body=HANDLED, options={"fieldWaitMs": 20_000})

    started = time.time()
    out = call_tool(page, "send_message", {"name": "Bot", "website": "http://spam.example"})["result"]

    assert out == {"ok": False, "error": "field website is hidden from people"}
    assert time.time() - started < 5
    assert page.evaluate("document.getElementById('name').value") == "old"


def test_a_field_the_page_shows_after_a_checkbox_is_waited_for(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields=DEP_MAP)), body=DEPENDENT, options={"fieldWaitMs": 3000})

    out = call_tool(page, "send_message", {"more": True, "extra": "yes please"})["result"]

    assert out == {"ok": True, "submitted": True, "filled": ["more", "extra"]}
    assert wait_for_submit(page)[0]["extra"] == "yes please"


def test_an_option_that_never_comes_is_an_error_after_the_wait(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields=DEP_MAP)), body=DEPENDENT)       # waits 300 ms

    started = time.time()
    out = call_tool(page, "send_message", {"region": "emea", "office": "Mars"})["result"]

    assert out == {"ok": False, "error": 'field office has no option "Mars"'}
    assert time.time() - started < 3
    assert not_submitted(page)


def test_a_problem_that_waiting_cannot_fix_is_reported_at_once(loader_page):
    """A password field will never be fillable, so nothing waits and nothing is typed first."""
    page = open_form(loader_page, manifest(SEND), body=HANDLED, options={"fieldWaitMs": 20_000})

    started = time.time()
    out = call_tool(page, "send_message", {"name": "Ann", "pw": "x"})["result"]

    assert out == {"ok": False, "error": "field pw type password is never filled"}
    assert time.time() - started < 5
    assert page.evaluate("document.getElementById('name').value") == "old"


def test_a_call_cancelled_while_a_field_is_awaited_stops(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields=DEP_MAP)), body=DEPENDENT, options={"fieldWaitMs": 20_000})
    out = page.evaluate("""async () => {
      const controller = new AbortController();
      const started = window.__tools.send_message.execute({ region: "emea", office: "Mars" }, { signal: controller.signal });
      setTimeout(() => controller.abort(), 400);
      return JSON.parse((await started).content[0].text);
    }""")

    assert out == {"ok": False, "error": "cancelled"} and not_submitted(page)


def test_a_wait_of_zero_gives_up_at_once(loader_page):
    """fieldWaitMs: 0. The page adds the office 100 ms after the region; with no wait it is too late."""
    page = open_form(loader_page, manifest(form_tool(fields=DEP_MAP)), body=DEPENDENT, options={"fieldWaitMs": 0})

    out = call_tool(page, "send_message", {"region": "emea", "office": "Berlin"})["result"]

    assert out == {"ok": False, "error": 'field office has no option "Berlin"'}


@pytest.mark.parametrize("option", [-5, "slow", None])
def test_a_bad_wait_setting_keeps_the_default_of_two_seconds(loader_page, option):
    """Like fetchTimeoutMs: read once, a number of 0 or more, anything else keeps the default (2000)."""
    options = {} if option is None else {"fieldWaitMs": option}
    page = open_form(loader_page, manifest(form_tool(fields=DEP_MAP)), body=DEPENDENT, options=options)

    out = call_tool(page, "send_message", {"region": "emea", "office": "Berlin"})["result"]

    assert out == {"ok": True, "submitted": True, "filled": ["region", "office"]}


# ---- hidden twins of a field (#463) ----

TWIN_FORM = """<form id="contact" method="post" action="/api/echo">
  <div style="display:none"><input class="ph" name="phone" type="text"><input class="mail" name="email_mobile" type="text"></div>
  <input class="ph" name="phone" type="text"><input class="mail" name="email" type="text">
  <button type="submit">Send</button>
</form>""" + HANDLER_JS.replace('document.getElementById("name")', 'document.querySelector(".mail")')


def test_a_field_with_a_hidden_twin_of_another_name_fills_the_shown_one(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields={"email": ".mail"})), body=TWIN_FORM)

    out = call_tool(page, "send_message", {"email": "a@b.example"})["result"]

    assert out == {"ok": True, "submitted": True, "filled": ["email"]}
    sent = wait_for_submit(page)[0]
    assert sent["email"] == "a@b.example" and sent["email_mobile"] == ""


def test_a_field_with_a_hidden_twin_of_the_same_name_is_refused(loader_page):
    page = open_form(loader_page, manifest(form_tool(fields={"phone": ".ph"})), body=TWIN_FORM)

    out = call_tool(page, "send_message", {"phone": "0500000000"})["result"]

    assert out["ok"] is False and "a hidden one of the same name would be sent too" in out["error"]
    assert not_submitted(page)


def test_a_disabled_twin_of_the_same_name_does_not_block_the_field(loader_page):
    body = TWIN_FORM.replace('<input class="ph" name="phone" type="text"><input class="mail" name="email_mobile"',
                             '<input class="ph" name="phone" type="text" disabled><input class="mail" name="email_mobile"')
    page = open_form(loader_page, manifest(form_tool(fields={"phone": ".ph"})), body=body)

    out = call_tool(page, "send_message", {"phone": "0500000000"})["result"]

    assert out == {"ok": True, "submitted": True, "filled": ["phone"]}
    assert wait_for_submit(page)[0]["phone"] == "0500000000"


# ---- #467: a form tool can be called from any page: it opens its own page, and the agent calls it again there ----

def wait_loader(page) -> None:
    page.wait_for_function("() => window.__webmcpForgeLoader !== undefined || window.__console.some((m) => m.level === 'error')",
                           timeout=10_000)


def on_home(loader_page, *tools, **kwargs):
    """The test site serves the page at / and at /reserve; the tool belongs on /reserve, the page is opened at /."""
    kwargs.setdefault("options", FAST)
    kwargs.setdefault("body", HANDLED)
    page = loader_page(manifest(*tools), path="/reserve", **kwargs)
    page.goto(page.site.url + "/", wait_until="networkidle")
    wait_loader(page)
    return page


RESERVE = form_tool(fields={"name": "#name"}, available_on=["/reserve"])
OPENED = {"ok": False, "opened": "/reserve",
          "error": "send_message works on /reserve: the loader is opening that page, call send_message again there"}


def test_a_form_tool_called_away_from_its_page_opens_it_and_the_next_call_there_sends_it(loader_page):
    """The agent need not find the page first (#467). Nothing is filled or sent across the page load: the second call is
    a normal call on the form's own page. The "pause after 1 failure" limit shows the first answer is not a failure."""
    page = on_home(loader_page, RESERVE, options={**FAST, "rateLimit": {"failures": 1}})
    assert page.evaluate("window.__registered") == ["send_message"]            # offered on / too

    assert call_tool(page, "send_message", {"name": "Ann"})["result"] == OPENED
    assert page.input_value("#name") == "old" and page.evaluate("window.__submits") == []   # nothing filled here

    page.wait_for_url(page.site.url + "/reserve")
    wait_loader(page)
    assert call_tool(page, "send_message", {"name": "Ann"})["result"] == {"ok": True, "submitted": True, "filled": ["name"]}
    assert wait_for_submit(page)[0]["name"] == "Ann"


def test_an_input_that_cannot_be_valid_is_refused_before_the_page_is_left(loader_page):
    tool = {**RESERVE, "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}
    page = on_home(loader_page, tool)

    out = call_tool(page, "send_message", {})["result"]

    assert out["ok"] is False and out["error"] == "input is not valid: name is required"
    page.wait_for_timeout(600)                                              # the page would have left after 250 ms
    assert page.url == page.site.url + "/"


def test_a_form_whose_page_has_a_placeholder_is_offered_only_there(loader_page):
    """/product/{id}: the loader cannot know which product, so it cannot open the page."""
    page = on_home(loader_page, form_tool(fields={"name": "#name"}, available_on=["/product/{id}"]))

    assert page.evaluate("window.__registered") == []


def test_the_first_fixed_page_is_opened(loader_page):
    page = on_home(loader_page, form_tool(fields={"name": "#name"}, available_on=["/product/{id}", "/reserve", "/book"]))

    assert call_tool(page, "send_message", {"name": "Ann"})["result"]["opened"] == "/reserve"


def test_a_tool_of_the_same_name_that_belongs_on_this_page_wins_over_one_offered_from_its_page(loader_page):
    form = form_tool("find", fields={"name": "#name"}, available_on=["/reserve"])
    here = api_tool("find", "GET", "/api/x")
    here["available_on"] = ["/"]
    page = on_home(loader_page, form, here, routes={"/api/x": (200, JSON_TYPE, "{}")})

    assert page.evaluate("window.__registered") == ["find"]
    assert call_tool(page, "find", {})["result"]["ok"] is True                # the api tool, not "opened"
    assert len([f for f in api_fetches(page) if f["url"].endswith("/api/x")]) == 1



@pytest.mark.parametrize("route", ["/reserve?step=1", "/reserve#form", "/reserve/../logout", "/réserve"])
def test_a_route_the_opened_page_would_never_match_is_not_offered_elsewhere(loader_page, route):
    """Review of #467: the opened page would not count as the tool's page either, so it would open itself for ever."""
    page = on_home(loader_page, form_tool(fields={"name": "#name"}, available_on=[route]))

    assert page.evaluate("window.__registered") == []


def test_a_page_that_sends_the_visitor_elsewhere_is_not_opened_again_and_again(loader_page):
    """/reserve redirects (to a login, say): the tool says so instead of opening it again from where the visitor landed."""
    page = loader_page(manifest(RESERVE), {"/reserve": (302, "text/html", "", {"Location": "/elsewhere"})},
                       path="/elsewhere", options=FAST, body=HANDLED)
    page.goto(page.site.url + "/", wait_until="networkidle")
    wait_loader(page)
    assert call_tool(page, "send_message", {"name": "Ann"})["result"] == OPENED

    page.wait_for_url(page.site.url + "/elsewhere")
    wait_loader(page)
    out = call_tool(page, "send_message", {"name": "Ann"})["result"]

    assert out == {"ok": False, "error": "send_message works on /reserve, but opening it a moment ago led to /elsewhere "
                                         "instead (a redirect?), so it is not opened again"}
    page.wait_for_timeout(600)
    assert page.url == page.site.url + "/elsewhere"


def test_a_consequential_form_tool_asks_the_person_only_on_its_own_page(loader_page):
    """Opening the page sends nothing, so nobody is asked then; the call that sends asks, as always."""
    tool = form_tool(fields={"name": "#name"}, available_on=["/reserve"], consequential=True)
    page = on_home(loader_page, tool)
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))

    assert call_tool(page, "send_message", {"name": "Ann"})["result"] == OPENED
    assert dialogs == []

    page.wait_for_url(page.site.url + "/reserve")
    wait_loader(page)
    assert call_tool(page, "send_message", {"name": "Ann"})["result"]["submitted"] is True
    assert len(dialogs) == 1 and "send_message" in dialogs[0]


def test_a_rich_text_box_in_a_form_is_not_a_field_a_form_tool_fills(loader_page):
    """#561: a form never sends a contenteditable box (the page copies it into a hidden field), so a form tool refuses it."""
    body = '<form id="contact" method="post" action="/api/echo"><div id="msg" contenteditable="true"></div><button>Send</button></form>'
    page = open_form(loader_page, manifest(form_tool(fields={"message": "#msg"})), body=body)

    out = call_tool(page, "send_message", {"message": "hello"})["result"]

    assert out == {"ok": False, "error": "field message is not a form field"}
