"""#690: the scanner's other page scripts read a form or a control inside an open shadow root from that root.

The live re-check of a control's words before a click (`_LIVE_JS`), the submit clock (`_ARM_SUBMIT_CLOCK_JS`), the
lists of a form (`_LISTS_JS`) and the probe's messages (`_MESSAGES_JS`): each one looked only in the document.
"""
import pytest

from webmcp_forge_scanner.crawl_shared import _IS_PLAIN_BUTTON_JS, _LIVE_JS
from webmcp_forge_scanner.forms import _ARM_SUBMIT_CLOCK_JS, _LISTS_JS
from webmcp_forge_scanner.probes import _MESSAGES_JS

pytestmark = pytest.mark.browser

WIDGET = """<x-form></x-form><script>
customElements.define("x-form", class extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" }).innerHTML =
      '<form><select name="office"><option value="tlv">Tel Aviv</option></select>'
      + '<input name="code" aria-describedby="hint"> <button type="submit">Send</button></form>'
      + '<span id="hint">At least 3 letters</span><p role="alert">That code is not valid</p>';
    this.shadowRoot.querySelector("form").addEventListener("submit", (event) => event.preventDefault());
  }
});
</script>"""


@pytest.fixture
def shadow_page(site, page):
    page.goto(site.url + "/shadow")
    page.wait_for_function("document.querySelector('tool-bar').shadowRoot !== null")
    return page


def test_the_live_check_before_a_click_reads_a_label_in_the_same_root(shadow_page):
    live = shadow_page.locator('tool-bar >> button[aria-labelledby="lbl"]').evaluate(_LIVE_JS)
    assert "Delete account" in live["hint"]


@pytest.mark.parametrize("how", ["click", "requestSubmit"])
def test_the_submit_clock_hears_a_submit_in_a_root(shadow_page, how):
    page = shadow_page
    heard = []
    page.expose_function("__clock", lambda token, at: heard.append(token))
    # a click: a plain button with no form (a form's submit button also sends a submit event, heard at the root)
    control = page.locator("search-bar >> button" if how == "click" else "promo-widget >> form")
    assert control.evaluate(_ARM_SUBMIT_CLOCK_JS, ["__clock", "tok"])

    if how == "click":
        control.click()
    else:
        control.evaluate("(f) => f.requestSubmit()")
    page.wait_for_function("() => true")   # a round trip: the exposed call is answered before this one
    page.wait_for_timeout(100)

    assert heard == ["tok"]


def test_the_lists_of_a_form_in_a_root_are_read_there(page):
    page.set_content(WIDGET)
    out = page.locator("x-form >> form").evaluate(_LISTS_JS)
    assert out["lists"] == {"office": [["tlv", "Tel Aviv"]]}


def test_the_probe_reads_the_messages_of_a_form_in_a_root(page):
    page.set_content(WIDGET)
    out = page.locator("x-form >> form").evaluate(_MESSAGES_JS)
    assert {"At least 3 letters", "That code is not valid"} <= set(out)


ICON_BAR = """<x-bar></x-bar><a href="/delete-account"><x-go></x-go></a><script>
const define = (tag, html) => customElements.define(tag, class extends HTMLElement {
  constructor() { super(); this.attachShadow({ mode: "open" }).innerHTML = html; } });
define("x-icon", '<span style="display: inline-block; width: 40px; height: 20px">*</span>');
define("x-bar", '<div><input name="q"> <button type="button"><x-icon></x-icon></button></div>');
define("x-go", '<button type="button">Go</button>');
</script>"""


def test_the_submit_clock_hears_a_click_on_an_icon_inside_a_button_in_a_root(page):
    """Codex review: the click lands on a span in the icon's own root; neither the window's target (x-bar) nor the
    first target (the span) is inside the button, but the button is on the event's path."""
    page.set_content(ICON_BAR)
    heard = []
    page.expose_function("__clock", lambda token, at: heard.append(token))
    button = page.locator("x-bar >> button")
    assert button.evaluate(_ARM_SUBMIT_CLOCK_JS, ["__clock", "tok"])

    button.click()
    page.wait_for_timeout(100)

    assert heard == ["tok"]


def test_a_button_in_a_root_inside_a_link_is_not_a_plain_button(page):
    """A dry run clicks only a plain button, never one that follows a link: also when the link is around the
    component the button is in."""
    page.set_content(ICON_BAR)
    assert page.locator("x-go >> button").evaluate(_IS_PLAIN_BUTTON_JS) is False
    assert page.locator("x-bar >> button").evaluate(_IS_PLAIN_BUTTON_JS) is True
