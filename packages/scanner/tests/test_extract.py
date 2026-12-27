from pathlib import Path
import pytest

from webmcp_forge_schema import validate_doc
from webmcp_forge_scanner.extract import IdAllocator, extract_page


def one(items, **kw):
    matches = [i for i in items if all(i.get(k) == v for k, v in kw.items())]
    assert len(matches) == 1, (kw, items)
    return matches[0]


def _is_positional(selector):
    return ">> nth=" in selector or selector.startswith("html > ")


def assert_identity(page, item):
    """A positional selector is unique by construction; check it hits the right element."""
    if not _is_positional(item["selector"]):
        return
    got = page.locator(item["selector"]).evaluate(
        r"e => (e.localName === 'input' ? e.value : e.innerText).replace(/\s+/g, ' ').trim()"
    )
    assert got == item["text"], (got, item)


def _site_map(extracts):
    return {
        "kind": "webmcp-forge.site_map",
        "schema_version": "1",
        "scan": {
            "site_id": "fixture",
            "target_url": "http://127.0.0.1/",
            "started_at": "2026-10-09T00:00:00Z",
            "finished_at": "2026-10-09T00:00:01Z",
            "scanner_version": "0.1.0",
            "limits": {"max_pages": 10, "max_depth": 2, "max_actions_per_page": 50, "allow_mutations": False},
        },
        "pages": [ex.page for ex in extracts],
        "forms": [f for ex in extracts for f in ex.forms],
        "actions": [a for ex in extracts for a in ex.actions],
        "requests": [],
        "bundle_endpoints": [],
        "not_explored": [],
    }


def test_id_allocator_counts_per_prefix():
    ids = IdAllocator()
    assert [ids.next("p"), ids.next("f"), ids.next("p"), ids.next("a"), ids.next("r"), ids.next("f")] == [
        "p1", "f1", "p2", "a1", "r1", "f2",
    ]
    with pytest.raises(ValueError):
        ids.next("x")


@pytest.mark.browser
def test_extracts_forms_and_actions(site, page):
    page.goto(site.url); ex = extract_page(page, IdAllocator())
    search = one(ex.forms, kind_hint="search"); contact = one(ex.forms, kind_hint="contact")
    assert search["native"] is True and search["method"] == "get" and search["risk"] == "safe"
    assert contact["native"] is False and contact["risk"] == "mutating"
    name = one(contact["fields"], name="name")
    assert name["required"] is True and name["constraints"]["minlength"] == 2 and name["label"]
    assert ex.page["route_template"] == "/"


@pytest.mark.browser
def test_every_selector_is_unique(site, page):
    for path in ["/", "/checkout", "/login"]:
        page.goto(site.url + path); ex = extract_page(page, IdAllocator())
        for item in ex.actions + ex.forms:
            assert page.locator(item["selector"]).count() == 1, item
        for item in ex.actions:
            assert_identity(page, item)


@pytest.mark.browser
def test_icon_only_pay_and_place_order_are_recorded_unclicked(site, page):
    page.goto(site.url + "/checkout"); ex = extract_page(page, IdAllocator())
    pay = one(ex.actions, selector='[aria-label="Pay"]')
    assert pay["text"] == "" and pay["risk"] == "irreversible" and pay["role"] == "button"
    place = one(ex.actions, text="Place order")
    # the generated id :r2: is never used as a selector
    assert place["risk"] == "irreversible" and place["selector"] == 'button:has-text("Place order")'
    for action in (pay, place):
        assert action["clicked"] is False and action["result"] is None
        assert ex.action_handles[action["id"]] == action["selector"]


@pytest.mark.browser
def test_field_details_and_selectors(site, page):
    page.goto(site.url); ex = extract_page(page, IdAllocator())
    contact = one(ex.forms, kind_hint="contact")
    assert [f["name"] for f in contact["fields"]] == ["name", "email", "message"]
    assert one(contact["fields"], name="name")["label"] == "Your name"
    assert one(contact["fields"], name="email")["label"] == "Email"
    message = one(contact["fields"], name="message")
    assert message["type"] == "textarea" and message["label"] == "Your message"
    assert message["placeholder"] == "Your message"
    assert contact["method"] is None and contact["action"] is None
    assert contact["submit_selector"] == 'button:has-text("Send")'
    for f in contact["fields"]:
        assert page.locator(f["selector"]).count() == 1, f
    search = one(ex.forms, kind_hint="search")
    q = one(search["fields"], name="q")
    assert q["type"] == "search" and q["label"] == "Search products" and q["selector"] == '[name="q"]'
    assert search["action"] == site.url + "/"
    assert page.locator(search["submit_selector"]).count() == 1


@pytest.mark.browser
def test_index_actions_risk_and_selectors(site, page):
    page.goto(site.url); ex = extract_page(page, IdAllocator())
    assert one(ex.actions, text="Pay now")["risk"] == "irreversible"  # /go-pay
    assert one(ex.actions, text="Checkout")["risk"] == "irreversible"
    assert one(ex.actions, text="Login")["risk"] == "auth"
    assert one(ex.actions, text="Product 1")["risk"] == "safe"
    toggle = one(ex.actions, text="Show details")
    assert toggle["risk"] == "safe" and toggle["selector"] == 'button:has-text("Show details")'
    generated = one(ex.actions, text="Load reviews")
    assert generated["selector"] == 'button:has-text("Load reviews")' and generated["risk"] == "mutating"
    # form submit buttons are represented by the form, not duplicated as actions
    assert not [a for a in ex.actions if a["text"] in ("Send", "Search")]
    for a in ex.actions:
        assert "css-" not in a["selector"] and "._" not in a["selector"], a


@pytest.mark.browser
def test_page_record(site, page):
    page.goto(site.url + "/product/2"); ids = IdAllocator(); ids.next("p")
    ex = extract_page(page, ids)
    assert ex.page["id"] == "p2" and ex.page["route_template"] == "/product/{id}"
    assert ex.page["url"] == site.url + "/product/2"
    assert ex.page["form_ids"] == [f["id"] for f in ex.forms]
    assert ex.page["action_ids"] == [a["id"] for a in ex.actions] and ex.page["request_ids"] == []
    assert site.url + "/checkout" in ex.page["links"]
    assert all(a["page_id"] == "p2" for a in ex.actions)
    page.goto(site.url); home = extract_page(page, IdAllocator())
    assert home.page["title"] == "Fixture Shop"
    assert "Fixture Shop" in home.page["headings"] and "Contact us" in home.page["headings"]
    assert "Fixture Shop" in home.page["text_excerpt"] and len(home.page["text_excerpt"]) <= 2000
    assert "https://example.org/docs" in home.page["links"] and site.url + "/go-pay" in home.page["links"]
    assert len(home.page["links"]) == len(set(home.page["links"]))


@pytest.mark.browser
def test_login_form_is_auth_and_skips_hidden_inputs(site, page):
    page.goto(site.url + "/login"); ex = extract_page(page, IdAllocator())
    login = one(ex.forms, kind_hint="login")
    assert login["native"] is True and login["method"] == "post" and login["risk"] == "auth"
    assert [f["name"] for f in login["fields"]] == ["username", "password"]
    assert one(login["fields"], name="password")["type"] == "password"
    assert login["submitted"] is False
    assert page.locator(login["submit_selector"]).count() == 1


@pytest.mark.browser
def test_extraction_is_read_only_and_schema_valid(site, page):
    extracts, ids = [], IdAllocator()
    for path in ["/", "/product/1", "/checkout", "/login"]:
        page.goto(site.url + path)
        page.wait_for_load_state("networkidle")
        before = len(site.hits)
        extracts.append(extract_page(page, ids))
        page.wait_for_timeout(100)
        assert site.hits[before:] == [], site.hits[before:]
    assert not [h for h in site.hits if h[0] != "GET"]
    assert validate_doc("site-map", _site_map(extracts)) == []
    all_ids = [x["id"] for ex in extracts for x in [ex.page, *ex.forms, *ex.actions]]
    assert len(all_ids) == len(set(all_ids))


EDGE_HTML = """
<main>
  <ul>
    <li>Old invoice <button class="css-a1b2c3">Delete</button></li>
    <li>New invoice <button class="css-a1b2c3">Delete</button></li>
  </ul>
  <button class="_icon_9f8e7"><img src="data:," alt="Delete account"></button>
  <button class="css-x"><span style="display:none">Buy now</span><svg width="8" height="8"></svg></button>
  <button class="css-y"><svg width="8" height="8"></svg></button>
  <div class="css-login">
    <input name="user"> <input type="password" name="pass">
    <button type="button" class="css-z">Continue</button>
  </div>
  <button hidden>Invisible</button>
</main>
"""


@pytest.mark.browser
def test_fallback_selectors_and_hidden_name_hints(page):
    page.set_content(EDGE_HTML); ex = extract_page(page, IdAllocator())
    for item in ex.actions + ex.forms:
        assert page.locator(item["selector"]).count() == 1, item
        assert "css-" not in item["selector"] and "._" not in item["selector"], item
    positional = [a for a in ex.actions if _is_positional(a["selector"])]
    assert len(positional) >= 3
    for item in ex.actions:
        assert_identity(page, item)
    deletes = [a for a in ex.actions if a["text"] == "Delete"]
    assert [a["selector"] for a in deletes] == [
        'button:has-text("Delete") >> nth=0', 'button:has-text("Delete") >> nth=1',
    ]
    alt = [a for a in ex.actions if a["selector"] == 'button:has([alt="Delete account"])']
    assert len(alt) == 1 and alt[0]["risk"] == "irreversible"
    texts = {a["text"] for a in ex.actions}
    assert "Invisible" not in texts
    # empty visible text: names come from alt / hidden text / nothing at all
    empty = [a["risk"] for a in ex.actions if a["text"] == ""]
    assert empty == ["irreversible", "irreversible", "mutating"]
    assert {a["risk"] for a in deletes} == {"irreversible"}
    login = one(ex.forms, native=False)
    assert login["kind_hint"] == "login" and login["risk"] == "auth"
    assert login["submit_selector"] == 'button:has-text("Continue")'


FORM_RISK_HTML = """
<form action="/account/delete" method="get"><button><svg width="8" height="8"></svg></button></form>
<form action="/go-pay" method="get"><input name="ref"><button>Continue</button></form>
<form action="/results" method="get"><input name="term"><button formmethod="post">Go</button></form>
<form action="/lookup" method="get"><input name="sku"><button formaction="/orders/cancel">Look up</button></form>
<form action="/find" method="get" role="search"><input type="search" name="q"><button>Search</button></form>
"""


@pytest.mark.browser
def test_form_risk_uses_action_url_and_submit_overrides(page):
    page.set_content(FORM_RISK_HTML); ex = extract_page(page, IdAllocator())
    delete, go_pay, post_override, formaction, search = ex.forms
    assert delete["risk"] == "irreversible" and delete["method"] == "get"
    assert go_pay["risk"] == "irreversible"
    assert post_override["method"] == "post" and post_override["risk"] != "safe"
    assert formaction["risk"] == "irreversible" and formaction["action"].endswith("/orders/cancel")
    assert search["risk"] == "safe" and search["kind_hint"] == "search"
    # The form's own method and action stay too: requestSubmit() with no submitter sends them.
    assert post_override["own_method"] == "GET" and post_override["own_action"].endswith("/results")
    assert formaction["own_method"] == "GET" and formaction["own_action"].endswith("/lookup")


def _serve_one_page(page, html, url="http://127.0.0.1/shop/cart"):
    """Open `html` at `url` (a real address, so document.URL is not about:blank) and keep, in the
    list returned, the method and URL of each later request the page sends (a form submit)."""
    sent, served = [], []

    def handle(route):
        if not served and route.request.url == url:
            served.append(True)
            route.fulfill(content_type="text/html", body=html)
        else:
            sent.append((route.request.method, route.request.url))
            route.fulfill(content_type="text/html", body="ok")

    page.route("http://127.0.0.1/**", handle)
    page.goto(url)
    return sent


def _submit_with_no_button(page, sent, index=0):
    """Submit form `index` as the loader does: requestSubmit() with no submitter."""
    page.evaluate("(i) => document.forms[i].requestSubmit()", index)
    page.wait_for_load_state()
    page.wait_for_timeout(100)
    return sent[-1] if sent else None


@pytest.mark.browser
def test_a_form_with_no_method_or_action_records_get_and_the_page(page):
    _serve_one_page(page, '<base href="http://127.0.0.1/preview"><form><input name="t">'
                          '<button formmethod="post" formaction="/x">Go</button></form>'
                          '<div><input name="q"><button>Find</button></div>')
    ex = extract_page(page, IdAllocator())
    native, loose = ex.forms
    assert native["method"] == "post" and native["action"] == "http://127.0.0.1/x"
    # No method: the browser sends GET. No action: the page's own URL, not the <base> one.
    assert native["own_method"] == "GET" and native["own_action"] == "http://127.0.0.1/shop/cart"
    assert loose["own_method"] is None and loose["own_action"] is None


@pytest.mark.browser
def test_a_post_form_without_action_sends_to_the_page_not_the_base(page):
    # The HTML rule: a missing or empty action is the document's URL; <base> does not count.
    sent = _serve_one_page(page, '<base href="http://127.0.0.1/preview">'
                                 '<form method="post"><input name="t"><button>Pay</button></form>'
                                 '<form method="post" action=""><input name="u"><button>Pay</button></form>')
    ex = extract_page(page, IdAllocator())
    missing, empty = ex.forms
    for form in (missing, empty):
        assert form["own_method"] == "POST" and form["own_action"] == "http://127.0.0.1/shop/cart"
        assert form["action"] == "http://127.0.0.1/shop/cart"
    assert _submit_with_no_button(page, sent) == ("POST", "http://127.0.0.1/shop/cart")


@pytest.mark.browser
def test_own_method_is_the_method_the_browser_really_uses(page):
    # Valid methods are get, post and dialog (any case); anything else is sent as GET.
    sent = _serve_one_page(page, '<form method="put" action="/pay"><input name="a"><button>Pay</button></form>'
                                 '<form method="PoSt" action="/pay"><input name="b"><button>Pay</button></form>'
                                 '<form method="DiaLog"><input name="c"><button>Close</button></form>'
                                 '<form method=" post " action="/pay"><input name="d"><button>Pay</button></form>')
    ex = extract_page(page, IdAllocator())
    put, post, dialog, padded = ex.forms
    assert padded["own_method"] == "GET"  # spaces are not trimmed: " post " is not a method
    assert put["method"] == "put"  # the raw value stays in `method` (risk)
    assert put["own_method"] == "GET" and put["own_action"] == "http://127.0.0.1/pay"
    assert post["own_method"] == "POST"
    assert dialog["own_method"] == "DIALOG"  # closes its <dialog>, sends no request
    assert _submit_with_no_button(page, sent, 0) == ("GET", "http://127.0.0.1/pay?a=")


@pytest.mark.browser
def test_a_form_without_action_under_a_base_is_not_seen_as_changed(page):
    # The crawler's live re-check reads the action the same way as extraction (the page, not <base>).
    from webmcp_forge_scanner.crawler import _Crawler
    _serve_one_page(page, '<base href="http://127.0.0.1/preview">'
                          '<form method="post"><input name="t"><button>Pay</button></form>')
    form = extract_page(page, IdAllocator()).forms[0]
    assert not _Crawler.action_changed(form, page.locator("form"), page.locator("button"))


@pytest.mark.browser
def test_a_blank_action_sends_to_the_page_as_chromium_does(page):
    # The HTML spec reads action=" " as a URL against <base> (/pay). Chromium does not: it trims
    # the spaces first, so a blank action is empty and the form goes to the page. We follow
    # Chromium, the browser the scanner and the loader run in.
    sent = _serve_one_page(page, '<base href="http://127.0.0.1/pay">'
                                 '<form method="post" action=" "><input name="t"><button>Pay</button></form>')
    form = extract_page(page, IdAllocator()).forms[0]
    assert form["own_action"] == "http://127.0.0.1/shop/cart"
    assert form["action"] == "http://127.0.0.1/shop/cart"
    assert _submit_with_no_button(page, sent) == ("POST", "http://127.0.0.1/shop/cart")


@pytest.mark.browser
@pytest.mark.parametrize("formaction", ["", " "])
def test_an_empty_formaction_sends_to_the_page_not_the_forms_action(page, formaction):
    # A button's formaction, once present, replaces the form's action, even when it is empty (or
    # blank, in Chromium): the click then sends to the page, not to the form's /own.
    sent = _serve_one_page(page, '<base href="http://127.0.0.1/pay">'
                                 '<form method="post" action="/own"><input name="t">'
                                 f'<button formaction="{formaction}">Pay</button></form>')
    form = extract_page(page, IdAllocator()).forms[0]
    assert form["action"] == "http://127.0.0.1/shop/cart"
    assert form["own_action"] == "http://127.0.0.1/own"  # requestSubmit() with no button
    assert form["risk"] != "safe"  # a POST form stays mutating
    page.click("button")
    page.wait_for_load_state()
    page.wait_for_timeout(100)
    assert sent[-1] == ("POST", "http://127.0.0.1/shop/cart")


@pytest.mark.browser
def test_a_blank_action_or_empty_formaction_is_not_seen_as_changed(page):
    # The crawler's live re-check reads both the same way as extraction: the page's own URL.
    from webmcp_forge_scanner.crawler import _Crawler
    from webmcp_forge_scanner.forms import _ACTION_ATTR_JS
    _serve_one_page(page, '<base href="http://127.0.0.1/pay">'
                          '<form method="post" action=" "><input name="t"><button>Pay</button></form>'
                          '<form method="post" action="/own"><input name="u">'
                          '<button formaction="">Pay</button></form>'
                          '<form method="post" action="/own"><input name="v"><button>Pay</button></form>')
    blank, empty_formaction, plain = extract_page(page, IdAllocator()).forms
    forms, buttons = page.locator("form"), page.locator("button")
    assert buttons.nth(1).evaluate(_ACTION_ATTR_JS, "formaction") == "http://127.0.0.1/shop/cart"
    assert buttons.nth(2).evaluate(_ACTION_ATTR_JS, "formaction") is None  # none: the form's action
    for i, form in enumerate((blank, empty_formaction, plain)):
        assert not _Crawler.action_changed(form, forms.nth(i), buttons.nth(i)), form["action"]


@pytest.mark.browser
def test_href_with_secret_never_lands_in_selector(page):
    page.set_content('<a href="/x?token=abc">Open</a> <a href="/x?token=def">Open</a>')
    ex = extract_page(page, IdAllocator())
    assert len(ex.actions) == 2
    for a in ex.actions:
        assert "token" not in a["selector"] and "abc" not in a["selector"], a
        assert page.locator(a["selector"]).count() == 1
        assert_identity(page, a)


@pytest.mark.browser
def test_control_with_only_secret_rungs_gets_null_css_selector(page):
    secret, hex32 = "sk_live_AbCdEf1234567890abcd", "9f86d081884c7d659a2feaa0c55ad015"
    page.set_content(
        f'<button aria-label="{secret}" data-testid="{hex32}"><img alt="{secret}">{hex32}</button>'
        '<a href="https://user:pw@example.com/x">Go</a> <a href="https://user:pw@example.com/x">Go</a>'
    )
    ex = extract_page(page, IdAllocator())
    for a in ex.actions:
        assert secret not in a["selector"] and hex32 not in a["selector"], a
        assert "pw@" not in a["selector"] and "pw@" not in (a["css_selector"] or ""), a
        assert page.locator(a["selector"]).count() == 1
        assert_identity(page, a)
    button = next(a for a in ex.actions if a["selector"].startswith(("html", "button")))
    assert button["css_selector"] is None


@pytest.mark.browser
def test_methodless_form_is_not_get(page):
    page.set_content(
        '<form><input name="comment"><button>Save</button><button type="button">Preview</button></form>'
        '<form method=""><input name="q2"><button>Find</button></form>'
        '<form><input name="t"><button formmethod="get">Look</button></form>'
    )
    ex = extract_page(page, IdAllocator())
    js_form, empty, override = ex.forms
    assert js_form["method"] is None and js_form["risk"] == "mutating"
    assert empty["method"] is None and empty["risk"] == "mutating"
    assert override["method"] == "get"
    assert one(ex.actions, text="Preview")["risk"] == "mutating"


@pytest.mark.browser
def test_filter_form_that_sends_to_its_own_page_is_safe(page):
    # #281: a Shopify collection's filter and sort forms have no method and send to the page itself.
    _serve_one_page(page,
        '<form action="/shop/cart"><input type="checkbox" name="filter.v.size" value="1"><select name="sort_by">'
        '<option>a</option></select></form>'
        '<form action="/shop/cart"><input name="note"><button>Save</button></form>'
        '<form action="/shop/cart"><input type="password" name="pw"></form>'
        '<form action="/shop/cart"><input name="q"><button>Delete everything</button></form>'
        '<form action="/shop/cart/add"><input name="id"><button>Go</button></form>'      # another path
        '<form action=""><input name="c"><button>Go</button></form>'                      # blank: a JS form
        '<form action="/shop/cart"><input name="t"><button formmethod="post">Go</button></form>'
        '<form action="/shop/cart" onsubmit="return false"><input name="s"><button>Go</button></form>')
    ex = extract_page(page, IdAllocator())
    risks = [f["risk"] for f in ex.forms]
    assert risks == ["safe", "safe", "auth", "irreversible", "mutating", "mutating", "mutating", "mutating"]
    assert ex.forms[0]["method"] is None   # the recorded method stays what the page says


def test_selector_rungs_never_carry_secret_looking_values():
    from webmcp_forge_scanner.extract import _extra_rungs
    raw = {"tag": "input", "attrs": {
        "type": "submit", "value": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig-part",
        "title": "Bearer abcdef0123456789abcdef",
        "placeholder": "Search products", "alt": "0123456789abcdef0123456789abcdef",
    }}
    rungs = _extra_rungs(raw)
    assert rungs == ['input[placeholder="Search products"]']


@pytest.mark.browser
def test_clear_button_is_never_a_forms_submit(site, page):
    page.goto(site.url + "/search-widget"); ex = extract_page(page, IdAllocator())
    a = next(f for f in ex.forms if [x["name"] for x in f["fields"]] == ["s"])
    b = next(f for f in ex.forms if [x["name"] for x in f["fields"]] == ["q"])
    # widget A has only a "Clear search" button: no submit, so it is submitted with Enter/requestSubmit
    assert a["submit_selector"] is None
    assert (a["kind_hint"], a["risk"]) == ("search", "safe")
    # widget B: the clear button comes first, the real submit is "Search"
    assert page.locator(b["submit_selector"]).inner_text() == "Search"
    assert (b["kind_hint"], b["risk"]) == ("search", "safe")


@pytest.mark.browser
def test_icon_glyph_does_not_stop_a_clear_button_being_a_dismiss_button(page):
    # The real PrestaShop header search: a type=button "Clear search" whose icon is a
    # Material Icons private-use glyph. The glyph is not a word, so it must not count as a label.
    page.set_content(
        '<form method="get" action="/search" role="search"><input type="hidden" name="controller" '
        'value="search"><input type="text" name="s"><button type="button" aria-label="Clear search">'
        '<i class="material-icons" aria-hidden="true">&#xE14C;</i></button></form>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["submit_selector"] is None
    assert (form["kind_hint"], form["risk"]) == ("search", "safe")


@pytest.mark.browser
@pytest.mark.parametrize("button", ['<button type="submit">Reset</button>',
                                    '<input type="submit" value="Reset">',
                                    '<button type="submit">Clear all filters</button>'])
def test_explicit_submit_labelled_reset_still_decides_the_form(page, button):
    # Clicking it really submits the form (for example "reset all my settings"): it is the
    # submit, and its word makes the form irreversible, as before the dismiss rule.
    page.set_content(f'<form method="post" action="/settings"><input name="note">{button}</form>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["submit_selector"] is not None and form["risk"] == "irreversible"


@pytest.mark.browser
@pytest.mark.parametrize("button", ["<button>Reset</button>", "<button>Clear all filters</button>"])
def test_typeless_reset_button_still_decides_a_post_forms_risk(page, button):
    # A <button> with no type submits the form. It is not picked as the submit (the scanner would
    # use requestSubmit), but submitting sends the same POST, so its words still set the risk.
    page.set_content(f'<form method="post" action="/settings"><input name="note">{button}</form>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["risk"] == "irreversible"


@pytest.mark.browser
@pytest.mark.parametrize("label", ["Close account", "Cancel subscription", "Clear cart"])
def test_destructive_close_cancel_clear_buttons_still_decide_the_form(page, label):
    page.set_content(f'<form method="post" action="/me"><input name="note"><button>{label}</button></form>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["submit_selector"] is not None and form["risk"] == "irreversible"


@pytest.mark.browser
def test_css_selector_is_recorded_and_unique(site, page):
    page.goto(site.url); ex = extract_page(page, IdAllocator())
    items = list(ex.actions) + list(ex.forms) + [f for form in ex.forms for f in form["fields"]]
    assert all("css_selector" in i for i in items)
    assert any(a["css_selector"] for a in ex.actions)
    assert any(f["css_selector"] for form in ex.forms for f in form["fields"])
    for item in items:
        css = item["css_selector"]
        if css is None:
            continue
        assert ">>" not in css and ":has-text(" not in css and ":nth-" not in css, item
        assert page.evaluate("s => document.querySelectorAll(s).length", css) == 1, item
    for form in ex.forms:
        sub = form["submit_css_selector"]
        if sub is not None:
            assert page.evaluate("s => document.querySelectorAll(s).length", sub) == 1, form


@pytest.mark.browser
def test_text_only_button_has_null_css_selector(page):
    page.set_content("<main><button>Go</button><p>x</p></main>")
    ex = extract_page(page, IdAllocator())
    go = one(ex.actions, text="Go")
    assert go["css_selector"] is None
    assert go["selector"] == 'button:has-text("Go")'


@pytest.mark.browser
def test_csrf_sources_are_found(site, page):
    page.goto(site.url + "/csrf"); ex = extract_page(page, IdAllocator())
    assert sorted((c["from"], c["name"]) for c in ex.csrf) == [
        ("cookie", "XSRF-TOKEN"), ("input", "_token"), ("meta", "csrf-token"),
    ]
    # names only: no token value is kept anywhere in the extract
    dump = repr(ex)
    for secret in ("SECRETVALUE1234", "SECRETVALUE5678", "SECRETVALUE9999"):
        assert secret not in dump


@pytest.mark.browser
def test_non_csrf_meta_inputs_and_cookies_are_ignored(page):
    page.context.add_cookies([
        {"name": "session_count", "value": "3", "url": "http://127.0.0.1/"},
        # HttpOnly: page script (document.cookie) cannot read it, so a tool cannot use it
        {"name": "csrftoken", "value": "x", "url": "http://127.0.0.1/", "httpOnly": True},
    ])
    page.route("http://127.0.0.1/x", lambda r: r.fulfill(content_type="text/html", body=(
        '<meta name="description" content="d"><meta name="viewport" content="v">'
        '<input type="hidden" name="token_count" value="1"><input type="text" name="csrf_visible">'
        '<meta content="no name">')))
    page.goto("http://127.0.0.1/x")
    assert extract_page(page, IdAllocator()).csrf == []


@pytest.mark.browser
def test_text_only_submit_in_a_form_gets_a_scoped_css_selector(page):
    # Like the checkout address step: not a <form>, no ids, the button is known only by its text.
    page.set_content(
        '<fieldset><input name="street"><input name="city"><button>Save address</button></fieldset>'
        '<fieldset><input name="note"><button>Add note</button></fieldset>')
    ex = extract_page(page, IdAllocator())
    form = one(ex.forms, css_selector='fieldset:has([name="street"])')
    assert form["submit_selector"] == 'button:has-text("Save address")'
    assert form["submit_css_selector"] == 'fieldset:has([name="street"]) button'
    sel = form["submit_css_selector"]
    assert ":nth-" not in sel and ":has-text(" not in sel and ">>" not in sel
    assert page.locator(sel).inner_text() == "Save address"


@pytest.mark.browser
def test_scoped_submit_selector_is_not_used_when_it_is_ambiguous(page):
    page.set_content(
        '<fieldset><input name="street"><button>Save</button><button>Reset all</button></fieldset>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["submit_css_selector"] is None


@pytest.mark.browser
def test_length_limits_written_as_data_attributes_are_read(page):
    page.set_content(
        '<form><textarea name="body" data-minlength="20" data-max-length="500"></textarea>'
        '<input name="a" minlength="3" data-minlength="9"><input name="b"><button>Send</button></form>')
    fields = {f["name"]: f["constraints"] for f in extract_page(page, IdAllocator()).forms[0]["fields"]}
    assert (fields["body"]["minlength"], fields["body"]["maxlength"]) == (20, 500)
    assert fields["a"]["minlength"] == 3  # the real attribute wins
    assert (fields["b"]["minlength"], fields["b"]["maxlength"]) == (None, None)


@pytest.mark.browser
def test_card_fields_are_marked_sensitive(page):
    page.set_content(
        '<form><input name="recipient_email" type="email">'
        '<input name="num" autocomplete="cc-number"><input name="card_cvv">'
        '<label>Expiry <input name="x1"></label><input name="note" placeholder="Your message">'
        '<label>Gift card code <input name="code"></label><input name="exp2" placeholder="MM/YY">'
        '<label>Gift card note <input name="gift_note"></label><label>Discard notes <input name="dn"></label>'
        '<input name="cardNumber"><input name="export_name">'
        '<button>Pay</button></form>')
    fields = {f["name"]: f for f in extract_page(page, IdAllocator()).forms[0]["fields"]}
    assert fields["num"].get("sensitive") is True  # by autocomplete only
    assert fields["card_cvv"].get("sensitive") is True  # by name
    assert fields["x1"].get("sensitive") is True  # by label
    assert fields["exp2"].get("sensitive") is True  # by placeholder
    assert "sensitive" not in fields["recipient_email"] and "sensitive" not in fields["note"]
    assert "sensitive" not in fields["code"]  # a gift card CODE is not card data (balance lookup)
    assert fields["cardNumber"].get("sensitive") is True  # camelCase
    assert not any("sensitive" in fields[n] for n in ("gift_note", "dn", "export_name"))


@pytest.mark.browser
def test_form_in_closed_details_records_its_opener(page):
    page.set_content(
        '<details><summary id="open-filter">Filter</summary>'
        '<form id="f1"><input name="price"><button>Go</button></form></details>'
        '<details open><summary>Open already</summary><form id="f2"><input name="q"><button>Go</button></form></details>'
        '<form id="f3"><input name="z"><button>Go</button></form>')
    forms = {f["fields"][0]["name"]: f for f in extract_page(page, IdAllocator()).forms}
    assert forms["price"]["opener_selector"] == "#open-filter"
    assert forms["price"]["opener_css_selector"] == "#open-filter"
    assert "opener_selector" not in forms["q"] and "opener_selector" not in forms["z"]
    ex = extract_page(page, IdAllocator())
    assert validate_doc("site-map", _site_map([ex])) == []


@pytest.mark.browser
def test_closed_drawer_opener_css_for_a_text_only_summary_and_outside_fields(page):
    page.set_content(
        '<details><summary>Filter</summary><form id="f1"><input name="price"><button>Go</button></form></details>'
        '<details><summary>More</summary><form id="f2"><input name="a"><button>Go</button></form></details>'
        '<input name="b" form="f2">')
    forms = {f["fields"][0]["name"]: f for f in extract_page(page, IdAllocator()).forms}
    assert forms["price"]["opener_css_selector"] == "details:has(#f1) > summary"
    assert "opener_selector" not in forms["a"]  # field b is outside the drawer, so it is visible


@pytest.mark.browser
def test_opener_css_when_neither_summary_nor_form_has_an_id(page):
    page.set_content('<details><summary>Filter</summary><form><input name="price"><button>Go</button></form></details>')
    form = extract_page(page, IdAllocator()).forms[0]
    assert form["opener_css_selector"] == 'details:has([name="price"]) > summary'


SHOPIFY_BUY = ('<div class="shopify-payment-button"><button class="shopify-payment-button__button">'
               'Buy now</button></div>')


@pytest.mark.browser
@pytest.mark.parametrize("add", ['<button type="button" name="add">הוסף לסל 1</button>',
                                 '<button name="add">הוסף לסל 1</button>'])
def test_shopify_buy_now_widget_does_not_make_the_product_form_irreversible(page, add):
    page.set_content('<form method="post" action="/cart/add"><input name="quantity" value="1">'
                     + add + SHOPIFY_BUY + '</form>')
    ex = extract_page(page, IdAllocator())
    form, = ex.forms
    assert form["risk"] == "mutating" and form["submit_selector"] == '[name="add"]'
    # Buy now is still recorded, as its own irreversible action.
    assert any(a["risk"] == "irreversible" and "Buy now" in a["text"] for a in ex.actions)


@pytest.mark.browser
@pytest.mark.parametrize("order", ['<button type="submit">Place order</button>', "<button>Place order</button>"])
def test_add_to_cart_button_does_not_hide_a_place_order_submit(page, order):
    page.set_content('<form method="post" action="/complete"><input name="quantity" value="1">'
                     '<button type="button" name="add">Add to cart</button>' + order + '</form>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["risk"] == "irreversible"


@pytest.mark.browser
def test_a_form_with_only_the_shopify_widget_button_stays_irreversible(page):
    page.set_content('<form method="post" action="/complete"><input name="quantity" value="1">'
                     + SHOPIFY_BUY + '</form>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["risk"] == "irreversible" and form["submit_selector"] is not None


@pytest.mark.browser
def test_nested_closed_drawers_record_the_outer_openers_outermost_first(page):
    page.set_content('<details><summary id="a">More</summary><details><summary id="b">Filter</summary>'
                     '<form><input name="price"><button>Go</button></form></details></details>')
    form = extract_page(page, IdAllocator()).forms[0]
    assert form["opener_selector"] == "#b" and form["outer_opener_selectors"] == ["#a"]
    page.set_content('<details><summary>More</summary><details><summary>Filter</summary>'
                     '<form><input name="price"><button>Go</button></form></details></details>')
    [outer] = extract_page(page, IdAllocator()).forms[0]["outer_opener_selectors"]
    assert page.locator(outer).count() == 1 and page.locator(outer).inner_text() == "More"
    assert validate_doc("site-map", _site_map([extract_page(page, IdAllocator())])) == []


@pytest.mark.browser
def test_a_field_in_a_closed_section_records_its_own_opener(page):
    # #231: a filter form whose price box sits in a closed <details> section inside the form
    page.set_content(
        '<form id="f1"><input name="q">'
        '<details><summary id="price-open">Price</summary><input name="price_gte"><input name="price_lte"></details>'
        '<details open><summary>Open</summary><input name="open_field"></details>'
        '<button>Go</button></form>')
    form = extract_page(page, IdAllocator()).forms[0]
    fields = {f["name"]: f for f in form["fields"]}
    assert fields["price_gte"]["opener_selector"] == "#price-open"
    assert fields["price_lte"]["opener_css_selector"] == "#price-open"
    assert "outer_opener_selectors" not in fields["price_gte"]
    for n in ("q", "open_field"):
        assert "opener_selector" not in fields[n]
    assert "opener_selector" not in form  # the form itself is not in a drawer
    assert validate_doc("site-map", _site_map([extract_page(page, IdAllocator())])) == []


@pytest.mark.browser
def test_nested_closed_sections_give_the_field_outer_openers_outermost_first(page):
    page.set_content(
        '<form><details><summary id="a">More</summary><details><summary>Price</summary>'
        '<input name="price"></details></details><button>Go</button></form>')
    price, = extract_page(page, IdAllocator()).forms[0]["fields"]
    assert price["outer_opener_selectors"] == ["#a"]
    assert page.locator(price["opener_css_selector"]).count() == 1
    assert page.locator(price["opener_css_selector"]).text_content() == "Price"


@pytest.mark.browser
def test_form_in_a_drawer_and_field_in_a_section_get_both_openers(page):
    page.set_content(
        '<details><summary id="filter">Filter</summary><form id="f1">'
        '<details id="sec-price"><summary>Price</summary><input name="price"></details>'
        '<input type="radio" name="stock" value="in"><button>Go</button></form></details>')
    form = extract_page(page, IdAllocator()).forms[0]
    price = next(f for f in form["fields"] if f["name"] == "price")
    assert form["opener_selector"] == "#filter" and "outer_opener_selectors" not in form
    assert page.locator(price["opener_css_selector"]).text_content() == "Price"
    assert "outer_opener_selectors" not in price  # the form's own drawer is not the field's outer
    assert "opener_selector" not in next(f for f in form["fields"] if f["name"] == "stock")


@pytest.mark.browser
def test_radio_group_in_one_section_has_the_opener(page):
    page.set_content('<form><details><summary id="s">Stock</summary>'
                     '<input type="radio" name="stock" value="in"><input type="radio" name="stock" value="out">'
                     '</details><button>Go</button></form>')
    stock, = extract_page(page, IdAllocator()).forms[0]["fields"]
    assert stock["opener_selector"] == "#s" and stock["options"] == ["in", "out"]


@pytest.mark.browser
def test_a_field_tied_to_the_form_from_outside_gets_no_opener(page):
    page.set_content('<details><summary>x</summary><input name="b" form="f"></details>'
                     '<form id="f"><input name="a"><button>Go</button></form>')
    form = extract_page(page, IdAllocator()).forms[0]
    assert all("opener_selector" not in f for f in form["fields"])


@pytest.mark.browser
def test_formless_group_skips_the_shopify_widget_only_when_another_button_remains(page):
    page.set_content('<div><input name="quantity"><button type="button" name="add">Add to cart</button>'
                     + SHOPIFY_BUY + '</div>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["risk"] != "irreversible" and form["submit_selector"] == '[name="add"]'
    page.set_content('<div><input name="quantity">' + SHOPIFY_BUY + '</div>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["risk"] == "irreversible"


BUY_BOX_FORM = Path(__file__).parent / "fixtures" / "buy-box-add-to-cart-form.html"


@pytest.mark.browser
def test_buy_box_class_does_not_make_the_add_to_cart_form_irreversible(page):
    # A hand-written store product form (#169): the theme class `item-buy-box__submit` has "buy".
    page.set_content(BUY_BOX_FORM.read_text(encoding="utf-8"))
    form, = extract_page(page, IdAllocator()).forms
    assert form["risk"] == "mutating" and form["submit_selector"] == '[name="add"]'


@pytest.mark.browser
@pytest.mark.parametrize("html", [
    '<button name="add" class="item-buy-box__submit checkout-btn">הוסף לסל</button>',
    '<button name="add" class="item-buy-box__submit">Place order</button>',
    '<button name="add" class="item-buy-box__submit">Add to cart and pay</button>',
])
def test_buy_box_class_with_a_real_purchase_stays_irreversible(page, html):
    page.set_content('<form method="post" action="/cart/add"><input name="quantity">' + html + '</form>')
    form, = extract_page(page, IdAllocator()).forms
    assert form["risk"] == "irreversible"


@pytest.mark.browser
def test_a_checkbox_group_is_recorded_only_when_its_selector_matches_its_boxes(site, page):
    # #261: the agent sets a group with '<form> [name="x"]'; the scan proves that selector first
    page.goto(site.url + "/checkbox-groups"); ex = extract_page(page, IdAllocator())
    facets = one(ex.forms, css_selector="#Facets")
    assert facets["checkbox_groups"] == [
        {"name": "filter.brand", "css_selector": '#Facets [name="filter.brand"]', "values": ["Oakline", "Radius"]}]
    # stock has no name attribute; color has a box of the other form inside #Facets: neither proven
    other = one(ex.forms, css_selector="#Other")
    assert other["checkbox_groups"] == []  # its color box is not inside #Other
    # every form with a plain-CSS selector has the key, so the agent never builds a group for it
    assert all("checkbox_groups" in f for f in ex.forms if f["css_selector"])
    assert validate_doc("site-map", _site_map([ex])) == []


@pytest.mark.browser
def test_a_submit_hidden_on_page_load_is_recorded(page):
    # #292: a "Remove all" link that only shows once a filter is set; a tool that clicks it fails.
    _serve_one_page(page, '<form id="pills"><a role="button" href="/c" style="display:none">Remove all</a></form>'
                          '<form id="shown"><input name="q"><button>Search</button></form>')
    hidden, shown = extract_page(page, IdAllocator()).forms
    assert hidden["submit_shown"] is False
    assert "submit_shown" not in shown  # written only when hidden


@pytest.mark.browser
def test_a_field_in_a_closed_popup_is_not_shown(page):
    """A contact popup (display:none until a button opens it): its text box and list are `shown: false`, its
    styled checkbox is not judged; a visible form's fields have no `shown` key."""
    _serve_one_page(page, '<div style="display:none"><form id="popup"><input name="fullname"><select name="branch">'
                          '<option>A</option></select><input type="checkbox" name="spam"><button>Send</button></form></div>'
                          '<form id="open"><input name="q"><button>Search</button></form>')
    popup, shown = extract_page(page, IdAllocator()).forms
    by_name = {f["name"]: f for f in popup["fields"]}
    assert by_name["fullname"]["shown"] is False and by_name["branch"]["shown"] is False
    assert "shown" not in by_name["spam"]
    assert all("shown" not in f for f in shown["fields"])
    assert validate_doc("site-map", _site_map([extract_page(page, IdAllocator())])) == []


@pytest.mark.browser
def test_the_sites_own_webmcp_attributes_are_recorded(page):
    """#495: a form the owner made a WebMCP tool keeps its toolname, tooldescription and toolautosubmit,
    and its fields keep toolparamtitle and toolparamdescription; a plain form gets none of them."""
    page.set_content(
        '<form toolname="book_table" tooldescription="Book a table" toolautosubmit>'
        '<input name="guests" toolparamtitle="Guests" toolparamdescription="How many people"><button>Book</button></form>'
        '<form><input name="q"><button>Search</button></form>')
    ex = extract_page(page, IdAllocator())
    owned, plain = ex.forms
    assert (owned["toolname"], owned["tooldescription"], owned["toolautosubmit"]) == ("book_table", "Book a table", True)
    assert (owned["fields"][0]["toolparamtitle"], owned["fields"][0]["toolparamdescription"]) == ("Guests", "How many people")
    assert not {"toolname", "tooldescription", "toolautosubmit"} & plain.keys()
    assert "toolparamtitle" not in plain["fields"][0]
    assert validate_doc("site-map", _site_map([ex])) == []


@pytest.mark.browser
def test_a_radio_in_no_form_and_no_group_is_an_action(page):
    """A region filter (radios outside a form, no button near them) is kept, so a tool can click it; a radio
    of a form or of a loose group with its button stays a field there."""
    _serve_one_page(page, '<div id="regions"><input type="radio" name="region" data-cat="31" value="North" aria-label="North">'
                          '<input type="radio" name="region" data-cat="32" value="South" aria-label="South"></div>'
                          '<form><input type="radio" name="size" value="s"><button>Go</button></form>'
                          '<div><input type="checkbox" name="news"><button>Join</button></div>')
    ex = extract_page(page, IdAllocator())
    css = [a.get("css_selector") or "" for a in ex.actions]
    assert not any("region" in c or "data-cat" in c or "North" in c or "South" in c for c in css), css
    assert not any("size" in c or "news" in c for c in css), css
    # a chain-store site, run b8 (2026-12-23): the region radios are one choice, a loose form with no submit, so a tool
    # chooses a region by value; the scan had them as two "mutating" buttons with no value
    region = next(f for f in ex.forms if any(x["name"] == "region" for x in f["fields"]))
    assert region["native"] is False and region["submit_selector"] is None and region["method"] is None
    field = next(x for x in region["fields"] if x["name"] == "region")
    assert field["type"] == "radio" and field["options"] == ["North", "South"], field
    assert region["risk"] == "mutating"   # a script form's risk: a change handler may post, the scan can not tell
    assert field["css_selector"] == '[name="region"]'   # the whole group: the loader chooses among the radios it finds


@pytest.mark.browser
def test_a_lone_radio_or_box_in_no_form_is_an_action(page):
    _serve_one_page(page, '<div><input type="radio" name="only" aria-label="Only one"></div>'
                          '<div><input type="checkbox" name="a" aria-label="Box a"><input type="checkbox" name="a" aria-label="Box b"></div>')
    ex = extract_page(page, IdAllocator())
    css = [a.get("css_selector") or "" for a in ex.actions]
    assert sum("Only one" in c or "only" in c for c in css) == 1, css
    assert sum("Box" in c or '"a"' in c for c in css) == 2, css   # checkboxes stay actions
    assert not ex.forms


@pytest.mark.browser
def test_radios_with_no_value_stay_actions(page):
    # Codex review: radios told apart only by data-cat all have the value "on"; one group could choose only the first
    _serve_one_page(page, '<div id="regions"><input type="radio" name="region" data-cat="31" aria-label="North">'
                          '<input type="radio" name="region" data-cat="32" aria-label="South"></div>')
    ex = extract_page(page, IdAllocator())
    css = [a.get("css_selector") or "" for a in ex.actions]
    assert sum("North" in c or "South" in c for c in css) == 2, css
    assert not ex.forms
