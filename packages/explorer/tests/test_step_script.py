"""step_script.js on tests/pages/order.html with stub bindings.

Playwright's sync callbacks only run while Python is inside a Playwright call, so the tests wait
with page.wait_for_timeout. The shared session fixture holds the main thread's Playwright."""
from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from webmcp_forge_explorer import step_script_path

pytestmark = pytest.mark.browser
PAGES = Path(__file__).parent / "pages"


@pytest.fixture(scope="module")
def site():
    """order.html over http (an init script only runs on a real navigation, not set_content)."""
    handler = partial(SimpleHTTPRequestHandler, directory=str(PAGES))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def rec(explorer_browser, site):
    steps, cards = [], []
    context = explorer_browser.new_context()
    context.expose_binding("__webmcp_forge_step", lambda src, p: steps.append(p))
    context.expose_binding("__webmcp_forge_card_field", lambda src, p: cards.append(p))
    context.add_init_script(path=str(step_script_path()))
    page = context.new_page()
    page.goto(site + "/order.html")
    yield page, steps, cards
    context.close()


def _same(page, sel_a, sel_b):
    """True when both selectors find exactly one element and it is the same element."""
    if len(page.query_selector_all(sel_a)) != 1:
        return False
    return page.eval_on_selector(sel_a, "(a, sel) => a === document.querySelector(sel)", sel_b)


def _settle(page):
    page.wait_for_timeout(600)


def test_select_logs_step_and_selector_resolves(rec):
    page, steps, _ = rec
    page.select_option("select", "2")
    _settle(page)
    step = [s for s in steps if s["kind"] == "select"][-1]
    assert step["value"] == "2"
    assert step["css_selector"] == "form select.ticket-quantity"
    assert _same(page, step["css_selector"], "select")


def test_button_click_logs_label(rec):
    page, steps, _ = rec
    page.select_option("select", "2")
    page.click("button.go")
    _settle(page)
    click = [s for s in steps if s["kind"] == "click"][-1]
    assert click["label"] == "Continue"
    assert _same(page, click["css_selector"], "button.go")


def test_fill_without_id_or_name_resolves(rec):
    page, steps, _ = rec
    page.select_option("select", "2")
    page.click("button.go")
    page.fill("input[placeholder='Your nickname']", "hello")
    _settle(page)
    fills = [s for s in steps if s["kind"] == "fill"]
    assert len(fills) == 1 and fills[0]["value"] == "hello"
    assert "placeholder" in fills[0]["css_selector"]
    assert _same(page, fills[0]["css_selector"], "input[placeholder='Your nickname']")


def test_typing_logs_one_fill_with_final_value(rec):
    page, steps, _ = rec
    page.select_option("select", "2")
    page.click("button.go")
    page.click("input[placeholder='Your nickname']")
    page.keyboard.type("abc", delay=30)
    _settle(page)
    fills = [s for s in steps if s["kind"] == "fill"]
    assert [f["value"] for f in fills] == ["abc"]


def test_password_value_blank(rec):
    page, steps, _ = rec
    page.select_option("select", "2")
    page.click("button.go")
    page.fill("input[type=password]", "hunter2")
    _settle(page)
    pw = [s for s in steps if s["kind"] == "fill" and "Secret word" in s["css_selector"]]
    assert pw and all(s["value"] == "" for s in pw)
    assert "hunter2" not in str(steps)


def test_card_field_focus_by_script(rec):
    page, steps, cards = rec
    page.select_option("select", "2")
    page.click("button.go")
    page.evaluate("document.querySelector(\"input[placeholder='Card number']\").focus()")
    _settle(page)
    assert len(cards) == 1
    assert _same(page, cards[0]["selector"], "input[placeholder='Card number']")
    page.fill("input[placeholder='Card number']", "4111111111111111")
    _settle(page)
    assert "4111" not in str(steps)


def test_checkbox_logs_check(rec):
    page, steps, _ = rec
    page.select_option("select", "2")
    page.click("button.go")
    page.check("input[type=checkbox]")
    _settle(page)
    chk = [s for s in steps if s["kind"] == "check"][-1]
    assert chk["value"] == "true"
    assert chk["css_selector"] == 'input[data-test="agree"]'
    assert _same(page, chk["css_selector"], "input[type=checkbox]")


def test_radio_logs_click_not_check(rec):
    # A click on a radio only selects it (it never clears it), so a replayed click is safe; a check
    # step would become a true/false select step, which a radio does not take (#264).
    page, steps, _ = rec
    page.select_option("select", "2")
    page.click("button.go")
    page.check("input[type=radio]")
    _settle(page)
    assert not any(s["kind"] == "check" for s in steps)
    radio = [s for s in steps if s["kind"] == "click"][-1]
    assert _same(page, radio["css_selector"], "input[type=radio]")


LABELS = ["Card number", "cvv", "IBAN", "Gift card code", "Discard notes", "Credit", "Expiry date",
          "cc-number", "Your name", "Email", "Phone", "Quantity", "PAN", "exp", "Expedition",
          "Accept terms", "Debit account", "Full name", "cc_num"]


def test_js_card_regex_agrees_with_scanner(rec):
    from webmcp_forge_scanner.extract import RAW_CARD
    page, _, _ = rec
    src = step_script_path().read_text(encoding="utf-8")
    assert RAW_CARD.pattern in src
    js = page.evaluate("labels => labels.map(l => window.__webmcpForgeIsCard(l))", LABELS)
    assert js == [bool(RAW_CARD.search(l)) for l in LABELS]


# -- finding 3: selectors and labels never carry typed text or tokens -------------------------
@pytest.fixture
def secrets_page(explorer_browser, site):
    steps, secrets = [], []
    context = explorer_browser.new_context()
    context.expose_binding("__webmcp_forge_step", lambda src, p: steps.append(p))
    context.expose_binding("__webmcp_forge_card_field", lambda src, p: None)
    context.expose_binding("__webmcp_forge_typed_secret", lambda src, p: secrets.append(p))
    context.add_init_script(path=str(step_script_path()))
    page = context.new_page()
    page.goto(site + "/secrets.html")
    yield page, steps, secrets
    context.close()


def test_data_attribute_mirroring_the_typed_value_is_not_used(secrets_page):
    page, steps, _ = secrets_page
    page.fill("input.mirror", "TYPED_SECRET_TEXT")
    _settle(page)
    fill = [s for s in steps if s["kind"] == "fill"][-1]
    assert "TYPED_SECRET_TEXT" not in fill["css_selector"]
    assert _same(page, fill["css_selector"], "input.mirror")


def test_token_like_data_attributes_are_not_used(secrets_page):
    page, steps, _ = secrets_page
    page.click("button[data-action=save]")
    page.click("button.send")
    _settle(page)
    save, send = [s for s in steps if s["kind"] == "click"][-2:]
    assert save["css_selector"] == 'button[data-action="save"]'
    assert "a8Fk2" not in save["css_selector"] and "Zq81" not in send["css_selector"]
    assert _same(page, send["css_selector"], "button.send")


def test_label_equal_to_the_typed_value_is_blank(secrets_page):
    page, steps, _ = secrets_page
    page.fill("input.echo", "ECHOED_TEXT")
    _settle(page)
    fill = [s for s in steps if s["kind"] == "fill"][-1]
    assert fill["label"] == "" and fill["value"] == "ECHOED_TEXT"


def test_password_value_goes_only_to_the_secret_binding(secrets_page):
    page, steps, secrets = secrets_page
    page.fill("input.pw", "hunter2pass")
    _settle(page)
    assert "hunter2pass" not in str(steps)
    assert secrets == [{"value": "hunter2pass"}]


def test_password_text_goes_to_the_secret_binding_on_every_keystroke(secrets_page):
    page, steps, secrets = secrets_page
    page.click("input.pw")
    page.keyboard.type("abcd", delay=30)
    page.wait_for_timeout(100)        # before the 300 ms debounce: no step yet
    assert [s["value"] for s in secrets] == ["a", "ab", "abc", "abcd"]
    _settle(page)
    assert "abcd" not in str(steps)


# -- #161: only real typing is a fill, and a selector is checked again ---------------------------
@pytest.fixture
def cart_page(explorer_browser, site):
    steps = []
    context = explorer_browser.new_context()
    context.expose_binding("__webmcp_forge_step", lambda src, p: steps.append(p))
    context.expose_binding("__webmcp_forge_card_field", lambda src, p: None)
    context.add_init_script(path=str(step_script_path()))
    page = context.new_page()
    page.goto(site + "/cart.html")
    yield page, steps
    context.close()


def test_a_value_the_page_sets_itself_is_not_a_fill(cart_page):
    """demostore run 4: "+" changed the box by script; the recorded empty fill then cleared it."""
    page, steps = cart_page
    page.click("button[name=plus]")
    _settle(page)
    assert page.input_value("#Quantity-1") == "2"
    assert [s["kind"] for s in steps] == ["click"]


def test_typing_after_the_page_set_a_value_is_still_a_fill(cart_page):
    page, steps = cart_page
    page.click("button[name=plus]")
    page.fill("#Quantity-1", "5")
    _settle(page)
    page.click("button[name=plus]")     # the script's change after the typing is not a second fill
    _settle(page)
    assert [(s["kind"], s["value"]) for s in steps if s["kind"] == "fill"] == [("fill", "5")]


def test_recheck_rebuilds_a_selector_that_now_matches_more(cart_page):
    """demostore run 4: button[name="add"] was unique until 8 recommendation cards loaded."""
    page, steps = cart_page
    page.click("button[name=add]")
    _settle(page)
    assert steps[-1]["css_selector"] == 'button[name="add"]'
    assert page.evaluate("window.__webmcpForgeRecheck().changed") == []   # still unique: nothing to do
    page.evaluate("window.addRecommendations(8)")
    answer = page.evaluate("window.__webmcpForgeRecheck()")
    assert answer["doc"] == steps[-1]["doc"]
    changed = answer["changed"]
    assert changed == [{"old": 'button[name="add"]', "new": "form button.buy__submit"}]
    assert _same(page, "form button.buy__submit", "product-form.buy button[name=add]")
    assert page.evaluate("window.__webmcpForgeRecheck().changed") == []   # the new one is remembered


def test_a_value_set_by_script_outside_a_click_is_a_fill(cart_page):
    """Review of #161: DevTools MCP (Puppeteer) sets a date, a time or a long text by script and
    fires untrusted input and change. That is the agent's own fill, not the page's."""
    page, steps = cart_page
    page.evaluate("""() => { const b = document.getElementById('Quantity-1'); b.value = '7';
        b.dispatchEvent(new Event('input', {bubbles: true}));
        b.dispatchEvent(new Event('change', {bubbles: true})); }""")
    _settle(page)
    assert [(s["kind"], s["value"]) for s in steps] == [("fill", "7")]


def test_a_selector_given_twice_is_checked_both_times(cart_page):
    """Review round 2: the same button clicked before and after the cards loaded."""
    page, steps = cart_page
    page.click("button[name=add]")
    page.evaluate("window.addRecommendations(2)")
    page.click("product-form.buy button[name=add]")
    _settle(page)
    assert [s["css_selector"] for s in steps] == ['button[name="add"]', "form button.buy__submit"]
    changed = page.evaluate("window.__webmcpForgeRecheck().changed")
    assert changed == [{"old": 'button[name="add"]', "new": "form button.buy__submit"}]


def test_a_value_set_in_a_nested_click_is_the_pages(cart_page):
    page, steps = cart_page
    page.evaluate("""() => { const box = document.getElementById('Quantity-1');
        document.querySelector('button[name=minus]').addEventListener('click', () => {
          document.querySelector('button[name=plus]').click();      // a nested click first
          box.value = '9'; box.dispatchEvent(new Event('input', {bubbles: true})); }); }""")
    page.click("button[name=minus]")
    _settle(page)
    assert "fill" not in [s["kind"] for s in steps]


def test_a_password_set_by_script_with_change_only_reaches_the_secret_binding(secrets_page):
    """Review round 2: a 'generate password' button that fires only change."""
    page, steps, secrets = secrets_page
    page.evaluate("""() => { const pw = document.querySelector('input.pw'); pw.value = 'GenPass99x';
        pw.dispatchEvent(new Event('change', {bubbles: true})); }""")
    _settle(page)
    assert {"value": "GenPass99x"} in secrets and "GenPass99x" not in str(steps)


# -- #364: generated ids and state classes are never a step selector ---------------------------
@pytest.fixture
def generated_page(explorer_browser, site):
    steps = []
    context = explorer_browser.new_context()
    context.expose_binding("__webmcp_forge_step", lambda src, p: steps.append(p))
    context.expose_binding("__webmcp_forge_card_field", lambda src, p: None)
    context.add_init_script(path=str(step_script_path()))
    page = context.new_page()
    page.goto(site + "/generated.html")
    yield page, steps
    context.close()


def _last_click(page, steps):
    _settle(page)
    return [s for s in steps if s["kind"] == "click"][-1]["css_selector"]


def test_a_generated_material_id_is_not_a_step_selector(generated_page):
    page, steps = generated_page
    page.click("#mat-expansion-panel-header-1")
    sel = _last_click(page, steps)
    assert "mat-expansion-panel-header-1" not in sel
    assert "mat-expanded" not in sel and "cdk-focused" not in sel
    assert _same(page, sel, "#mat-expansion-panel-header-1")


def test_a_state_class_is_not_a_step_selector(generated_page):
    page, steps = generated_page
    page.click("text=All")
    sel = _last_click(page, steps)
    assert "is-active" not in sel
    assert _same(page, sel, "button.filter:first-of-type")


def test_a_plain_id_is_still_a_step_selector(generated_page):
    page, steps = generated_page
    page.click("text=Apply")
    assert _last_click(page, steps) == "button#apply-filters"


def test_an_angular_generated_class_is_not_a_step_selector(generated_page):
    # #536: Lakeside's button.ng-tns-c1234567890-3 changed between loads
    page, steps = generated_page
    page.click("text=Interest")
    sel = _last_click(page, steps)
    assert "ng-tns" not in sel and "ng-star-inserted" not in sel
    assert _same(page, sel, "button.ng-tns-c1234567890-3")


def test_an_aria_label_is_a_step_selector(generated_page):
    page, steps = generated_page
    page.click("[aria-label='Sort by']")
    assert _last_click(page, steps) == 'button[aria-label="Sort by"]'


def test_a_plain_href_is_a_step_selector(generated_page):
    # #536: Lakeside's section > ul > li:nth-of-type(3) > a had a stable href
    page, steps = generated_page
    page.evaluate("document.addEventListener('click', e => e.preventDefault())")
    page.click("text=Dogs")
    assert _last_click(page, steps) == 'a[href="/dogs/"]'


def test_an_unsafe_href_is_not_a_step_selector(generated_page):
    page, steps = generated_page
    page.evaluate("document.addEventListener('click', e => e.preventDefault())")
    for text, sel in (("Search", "a[href='/search?q=parking']"), ("Top", "a[href='#top']"),
                      ("Profile", "a[href^='https://alice']"), ("Reset", "a[href^='/reset/']"),
                      ("Script", "a[href^='java']")):
        page.click(f"text={text}")
        got = _last_click(page, steps)
        assert "href" not in got and _same(page, got, sel)


def test_a_path_starts_at_the_nearest_parent_with_a_stable_class(generated_page):
    # #536: Lakeside's sort button was div > div:nth-of-type(2) > div > div > div > div:nth-of-type(1) > button
    page, steps = generated_page
    page.click("text=Oldest")
    sel = _last_click(page, steps)
    assert sel.startswith("div.sort-menu > ")
    assert _same(page, sel, "div.sort-menu div:nth-of-type(2) button")


def test_a_step_also_sends_a_plain_selector_without_page_text(generated_page):
    # #536: the recorder keeps it when the first selector holds typed text or a login secret
    page, steps = generated_page
    page.click("[aria-label='Sort by']")
    _settle(page)
    step = [s for s in steps if s["kind"] == "click"][-1]
    assert step["css_selector"] == 'button[aria-label="Sort by"]'
    assert "aria-label" not in step["css_plain"] and _same(page, step["css_plain"], "[aria-label='Sort by']")


def test_the_flow_end_recheck_also_offers_a_new_plain_selector(generated_page):
    # #536: the recorder may have kept the plain selector; when it matches more later, the recheck must offer
    # a new plain one too, not only the preferred one (which the recorder may refuse again)
    page, steps = generated_page
    page.evaluate("document.addEventListener('click', e => e.preventDefault())")
    page.click("text=Dogs")
    _settle(page)
    step = [s for s in steps if s["kind"] == "click"][-1]
    plain = step["css_plain"]
    page.evaluate("p => { const n = document.querySelector(p).closest('ul').cloneNode(true);"
                  " n.querySelectorAll('a').forEach(a => a.removeAttribute('href')); document.body.append(n); }", plain)
    assert len(page.query_selector_all(plain)) > 1
    changed = page.evaluate("window.__webmcpForgeRecheck()")["changed"]
    news = [c["new"] for c in changed if c["old"] == plain]
    assert step["css_selector"] in news
    assert any("href" not in n and _same(page, n, step["css_selector"]) for n in news)


def test_a_click_on_one_of_several_options_sends_them_all(generated_page):
    """#3: two ticket bundles beside each other: the group's selector and every option's text."""
    page, steps = generated_page
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend',
        '<div id="bundles"><button>5+1</button><button>9+2</button></div><div id="twins"><button>Buy</button><button>Buy</button></div>')""")
    page.click("#bundles button:nth-of-type(2)")
    _settle(page)
    step = [s for s in steps if s["kind"] == "click"][-1]
    assert step["choices"]["labels"] == ["5+1", "9+2"]
    assert step["css_selector"] == step["choices"]["selector"] + ":nth-of-type(2)" == step["choices"]["selectors"][1]
    page.click("#twins button:nth-of-type(2)")   # two with one text can not be told apart
    _settle(page)
    assert [s for s in steps if s["kind"] == "click"][-1]["choices"] is None


def test_the_group_never_finds_an_element_from_another_place(generated_page):
    """#3: the one second <b> of the page: a bare "b" would also find the lone one."""
    page, steps = generated_page
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend',
        '<div><b role="button">Show A</b><b role="button">Show B</b></div><p><b role="button">Help</b></p>')""")
    page.click("text=Show B")
    _settle(page)
    choices = [s for s in steps if s["kind"] == "click"][-1]["choices"]
    assert page.eval_on_selector_all(choices["selector"], "els => els.map(e => e.textContent)") == ["Show A", "Show B"]
