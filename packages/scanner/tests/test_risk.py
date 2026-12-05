import pytest

from webmcp_forge_scanner.elements import ElementInfo, FormInfo
from webmcp_forge_scanner.risk import (classify_action, classify_form, code_names_get_risk, is_wordless, kind_hint,
                                  request_risk)


def btn(text, attrs=None, **kw):
    return ElementInfo("button", text, attrs or {}, **kw)


def link(text, href, **kw):
    return ElementInfo("a", text, {"href": href}, href=href, **kw)


@pytest.mark.parametrize("el, expected", [
    (btn("Place order"), "irreversible"),
    (btn("", attrs={"aria-label": "Buy now"}), "irreversible"),
    (ElementInfo("input", "", {"type": "submit", "value": "Pay"}), "irreversible"),
    (btn("לתשלום"), "irreversible"),
    (btn("Delete"), "irreversible"),
    (btn("Log in"), "auth"),
    (btn("Continue", form_has_password=True), "auth"),
    (btn("Confirm", form_has_password=True), "irreversible"),
    (link("About us", href="/about"), "safe"),
    (link("Borderless frames", href="/frames"), "safe"),
    (btn("Send", form_method="post"), "mutating"),
    (btn("Search", form_method="get"), "safe"),
    (ElementInfo("div", "", {}, role="button"), "mutating"),
    (ElementInfo("button", "", {}), "mutating"),
    (ElementInfo("button", "Next", {"role": "tab"}, role="tab"), "safe"),
    # extra edge cases
    (btn("PLACE   ORDER"), "irreversible"),
    (btn("  Place\n\torder  "), "irreversible"),
    (btn("", attrs={"title": "Delete item"}), "irreversible"),
    (btn("", attrs={"aria-label": "Checkout"}), "irreversible"),
    (ElementInfo("input", "", {"type": "submit", "value": "Log in"}), "auth"),
    (btn("Sign Up"), "auth"),
    (btn("Subscribe"), "irreversible"),
    (btn("Remove account"), "irreversible"),
    (btn("Remove"), "mutating"),
    (btn("Pay now!"), "irreversible"),
    (btn("Payment history", form_method="get"), "safe"),
    (btn("Reorder"), "mutating"),
    (btn("Border"), "mutating"),
    (btn("מחק"), "irreversible"),
    (btn("מחיקה"), "irreversible"),
    (btn("אישור"), "irreversible"),
    (btn("הזמנה"), "irreversible"),
    (btn("התחבר"), "auth"),
    (btn("הרשמה"), "auth"),
    (btn("כניסה"), "auth"),
    (btn("שלום"), "mutating"),
    (btn("Add to cart", form_method="post"), "mutating"),
    (link("Delete account", href="/delete"), "irreversible"),
    (link("Log out", href="/logout"), "auth"),
    (link("Log off", href="/u/logoff"), "auth"),
    (link("Bye", href="/u/logOff"), "auth"),
    (link("Settings", href="/deleteAccount"), "irreversible"),
    (link("Home", href="javascript:void(0)"), "mutating"),
    (ElementInfo("a", "Home", {}), "mutating"),
    (btn("Menu", attrs={"aria-expanded": "false"}), "safe"),
    (ElementInfo("div", "Opt", {}, role="checkbox"), "safe"),
    (ElementInfo("div", "Sw", {}, role="switch"), "safe"),
    (ElementInfo("div", "Go", {}, role="menuitem"), "safe"),
    (ElementInfo("div", "Opt", {}, role="option"), "safe"),
    (btn("Tab", attrs={"role": "tab"}, form_method="post"), "mutating"),
    (btn("Menu", attrs={"aria-expanded": "true"}, form_method="post"), "mutating"),
    (btn("Delete", form_method="get"), "irreversible"),
    # fix round 1
    (link("והזמנה", href="/x"), "irreversible"),
    (link("למחוק", href="/x"), "irreversible"),
    (link("ולתשלום", href="/x"), "irreversible"),
    (link("להתחבר", href="/x"), "auth"),
    (link("pay_now", href="/x"), "irreversible"),
    (link("place-order", href="/x"), "irreversible"),
    (link("Sign-in", href="/x"), "auth"),
    (link("log-out", href="/x"), "auth"),
    (link("Exit", href="/account/delete?id=3"), "irreversible"),
    (link("Exit", href="/account/remove"), "irreversible"),
    (link("Leave", href="/logout"), "auth"),
    (link("Leave", href="/user/sign-out"), "auth"),
    (link("Go", href="/cart/checkout"), "irreversible"),
    (link("Go", href="/plan?action=cancel"), "irreversible"),
    (link("Go", href="/unsubscribe"), "irreversible"),
    (link("Go", href="/signout"), "auth"),
    (link("Check out", href="/x"), "irreversible"),
    (link("Unsubscribe", href="/x"), "irreversible"),
    (link("Cancel subscription", href="/x"), "irreversible"),
    (link("Frames", href="/frames#order"), "safe"),
    (link("Borderless frames", href="/borderless-frames"), "safe"),
])
def test_classify_action(el, expected):
    assert classify_action(el) == expected


# #366: the text of a whole event card (Springfield run 5) holds "הרשמה מראש" (register in advance).
_EVENT_CARD = ("היום אזלו הכרטיסים מרכז קהילתי רמת שקמה הרשמה מראש שבוע יפן בקומה: "
               "לחבר מחדש - סדנת הכנת קינצוגי יפני")


@pytest.mark.parametrize("el, expected", [
    (link(_EVENT_CARD, href="/events/rg-events/web-site-event-4546/"), "safe"),
    (link(f"{_EVENT_CARD} | {_EVENT_CARD}", href="/events/x/"), "safe"),  # the crawler's hint parts
    (link("הרשמה לספריה", href="/library/join"), "auth"),
    (link("התחברות / חיפוש בקטלוג הספרייה", href="/library"), "auth"),
    (link(f"{_EVENT_CARD} | התחברות", href="/x/"), "auth"),  # a short part still counts
    (ElementInfo("a", _EVENT_CARD, {"href": "/x/", "aria-label": "כניסה לחשבון שלי"}, href="/x/"), "auth"),
    (link(_EVENT_CARD, href="/register"), "auth"),  # the path still counts
    (link("Delete this old message from your inbox now", href="/m/7"), "irreversible"),  # only auth is relaxed
    (ElementInfo("a", _EVENT_CARD, {}), "auth"),  # no href: not a page link, the full text counts
    (btn(_EVENT_CARD), "auth"),
    (btn("", attrs={"aria-label": "כניסה לחשבון שלי"}), "auth"),
    (link("כניסה חופשית", href="/events/x/"), "safe"),  # free entry
    (btn("כניסה חופשית"), "mutating"),
    (link("כניסה", href="/x"), "auth"),
    (link("sign in to your account", href="/u/7"), "auth"),  # 5 words: a label
    (link("sign in to our members area", href="/u/7"), "safe"),  # 6 words: the known limit
    (link("sign in to our members area", href="/login"), "auth"),  # the address still counts
    (ElementInfo("a", _EVENT_CARD, {"href": "/x/", "title": "Sign up"}, href="/x/"), "auth"),
    # clicked as a button by the crawler (Codex review): the full text still counts
    (link("Sign in with your Google account now", href="#login"), "auth"),
    (link(_EVENT_CARD, href="/events/x/#top"), "auth"),
    (ElementInfo("a", _EVENT_CARD, {"href": "/x/", "role": "button"}, href="/x/", role="button"), "auth"),
    (link(_EVENT_CARD, href="java\nscript:void(0)"), "auth"),
    (link(_EVENT_CARD, href=" data:text/html,x"), "auth"),
])
def test_link_auth_from_a_short_label(el, expected):
    assert classify_action(el) == expected


def test_a_link_the_crawler_clicks_keeps_its_full_text_auth():
    """Codex review round 2: a link to the page it is on is clicked, not opened by GET, so the live
    check before the click (`_risk_of`) reads the full text, as for a button."""
    from webmcp_forge_scanner.crawl_shared import _risk_of
    live = {"tag": "a", "hint": "sign in to our members area", "attrs": {"href": "/u/7"},
            "role": None, "href": "/u/7", "method": None, "pw": False}
    assert _risk_of(live) == "auth"
    assert _risk_of({**live, "hint": _EVENT_CARD}) == "auth"
    assert _risk_of({**live, "hint": "Events"}) == "safe"
    assert _risk_of({**live, "hint": "כניסה חופשית"}) == "safe"
    assert _risk_of({**live, "hint": "מחק הכל עכשיו מהרשימה שלי היום"}) == "irreversible"


def test_form_rules():
    assert classify_form(FormInfo("get", True, ("search",), ("q",), "Search", "search")) == "safe"
    assert classify_form(FormInfo("post", True, ("text", "email"), ("name", "email"), "Send", "contact")) == "mutating"
    assert classify_form(FormInfo(None, False, ("text",), ("x",), "", "unknown")) == "mutating"
    assert classify_form(FormInfo("post", True, ("email", "password"), ("u", "p"), "Go", "login")) == "auth"
    assert classify_form(FormInfo("post", False, ("text",), ("card",), "Complete purchase", "checkout")) == "irreversible"


def test_form_extra():
    # password in a GET form is still auth
    assert classify_form(FormInfo("get", True, ("password",), ("p",), "Go", "unknown")) == "auth"
    # irreversible beats auth
    assert classify_form(FormInfo("post", True, ("password",), ("p",), "Confirm", "login")) == "irreversible"
    # checkout hint with neutral submit text
    assert classify_form(FormInfo("get", True, ("text",), ("card",), "Go", "checkout")) == "irreversible"
    # GET form with destructive submit text
    assert classify_form(FormInfo("get", True, ("text",), ("q",), "Delete", "unknown")) == "irreversible"
    # unknown method fails closed
    assert classify_form(FormInfo("", True, ("text",), ("q",), "Search", "search")) == "mutating"
    assert classify_form(FormInfo("GET", True, ("search",), ("q",), "  SEARCH ", "search")) == "safe"
    assert classify_form(FormInfo("post", True, ("text",), ("q",), "שלם", "unknown")) == "irreversible"


def test_kind_hint():
    assert kind_hint(("q",), ("search",), "Search", "get") == "search"
    assert kind_hint(("u", "p"), ("email", "password"), "Go", "post") == "login"
    assert kind_hint(("u", "p", "p2"), ("email", "password", "password"), "Go", "post") == "register"
    assert kind_hint(("card", "cvv"), ("text", "text"), "Complete purchase", "post") == "checkout"
    assert kind_hint(("name", "email", "message"), ("text", "email", "textarea"), "Send", "post") == "contact"
    assert kind_hint(("x",), ("text",), "", None) == "unknown"


@pytest.mark.parametrize("text", ["Clear cart", "Empty cart", "Reset", "Revoke access",
                                  "Deactivate", "Close account", "Transfer", "Withdraw",
                                  "Publish", "Archive"])
def test_more_destructive_words_are_irreversible(text):
    assert classify_action(btn(text, form_method="post")) == "irreversible"


@pytest.mark.parametrize("text", ["Clear basket", "Clear history", "Clear all", "Clear data"])
def test_clear_with_an_object_is_irreversible(text):
    assert classify_action(btn(text)) == "irreversible"


@pytest.mark.parametrize("text", ["Clear search", "Clear filters", "Clear"])
def test_clear_alone_or_for_a_search_is_not_irreversible(text):
    # a search box's clear button only empties the field; it must not make the form irreversible
    assert classify_action(btn(text)) == "mutating"


def test_search_form_is_search_even_with_an_order_word_in_its_submit():
    assert kind_hint(("s",), ("text",), "Order now", "get") == "search"


# --- Second opinion: code names (#60). Raise only, never lower. ---

def named(text="", names="", **kw):
    return ElementInfo("button", text, {}, code_names=names, **kw)


@pytest.mark.parametrize("names, expected", [
    ("icon-btn | #icon-credit-card", "irreversible"),   # SVG-only Pay: <use href="#icon-credit-card">
    ("btn btn-pay", "irreversible"),
    ("payButton", "irreversible"),                       # camelCase is split
    ("fa fa-trash", "irreversible"),
    ("bi bi-trash3", "irreversible"),                    # digits are split off
    ("material-symbols | delete_forever", "irreversible"),
    ("js-checkout", "irreversible"),
    ("fa-solid fa-right-from-bracket", "auth"),          # Font Awesome's log-out icon
    ("fa fa-sign-out-alt", "auth"),
    ("btnLogout", "auth"),
    ("icon-login", "auth"),
])
def test_code_names_raise_the_risk(names, expected):
    assert classify_action(named(names=names)) == expected


@pytest.mark.parametrize("names", [
    "favorite",                     # golden RISK-09: the heart stays mutating
    "order-1 d-flex",               # Bootstrap layout class, not an order
    "card card-body",               # "card" alone is a layout box
    "display payload repayment",    # whole words only
    "confirm-dialog reset-btn",     # words left out of the narrow list on purpose
    "",
])
def test_ordinary_code_names_change_nothing(names):
    assert classify_action(named(names=names)) == "mutating"


def test_code_names_never_lower_a_risk():
    assert classify_action(named("Pay", names="favorite")) == "irreversible"
    assert classify_action(named("Log in", names="btn-primary")) == "auth"
    assert classify_action(named("Search", names="btn-primary", form_method="get")) == "safe"


def test_code_names_raise_auth_to_irreversible_and_safe_links():
    assert classify_action(named("Log in", names="icon-trash")) == "irreversible"
    plain = ElementInfo("a", "About", {"href": "/about"}, href="/about", code_names="nav-link")
    pay = ElementInfo("a", "", {"href": "/about"}, href="/about", code_names="icon-pay")
    assert classify_action(plain) == "safe"
    assert classify_action(pay) == "irreversible"


def test_code_names_do_not_raise_a_tab_or_a_payments_topic():
    # golden /faq: <button role="tab" id="tab-payments">Payments</button> only shows a panel
    tab = ElementInfo("button", "Payments", {"role": "tab", "id": "tab-payments"}, role="tab",
                      code_names="tab-payments")
    assert classify_action(tab) == "safe"
    assert classify_action(named(names="nav-payments")) == "mutating"
    assert classify_action(named(names="material-icons | payment")) == "irreversible"


@pytest.mark.parametrize("names, expected", [
    ("fa fa-sign-out-alt", "auth"),
    ("fa-solid fa-right-from-bracket", "auth"),
    ("icon-link | #icon-trash", "irreversible"),
    ("btnDelete", "irreversible"),
    ("fa fa-credit-card", None),     # a GET that shows card info is fine to follow
    ("icon-login", None),            # following a login link does not end a session
    ("btn-cancel nav-link", None),
    ("", None),
])
def test_code_names_for_the_get_link_gate(names, expected):
    assert code_names_get_risk(names) == expected


# --- look before pressing a wordless button (#103) ---------------------------------------------

@pytest.mark.parametrize("method, url, expected", [
    ("POST", "http://shop.test/api/orders/quick?src=bare", "irreversible"),  # plural: orders
    ("POST", "/api/payments", "irreversible"),
    ("PUT", "/api/v2/checkout", "irreversible"),
    ("POST", "/api/cart/remove", "irreversible"),
    ("POST", "/api/reservations", "irreversible"),
    ("POST", "/api/bookings", "irreversible"),
    ("POST", "/api/subscriptions", "irreversible"),
    ("PATCH", "/api/deleteItem", "irreversible"),                       # camelCase is split
    ("POST", "/api/%D7%9E%D7%97%D7%A7", "irreversible"),               # Hebrew "delete", URL-encoded
    ("POST", "/api/מחיקת-פריט", "irreversible"),                        # the GET stems count too
    ("POST", "/api/ביטול", "irreversible"),                             # Hebrew "cancel"
    ("POST", "/api/users/destroyAll", "irreversible"),
    ("POST", "/api/sign-off", "auth"),
    ("DELETE", "/api/items/3", "irreversible"),                         # the method says delete
    ("delete", "/api/cart/items/3", "irreversible"),
    ("POST", "/api/logout", "auth"),
    ("POST", "/api/sign-in", "auth"),
    ("POST", "/api/favorites", None),                                   # golden RISK-09: the heart
    ("POST", "/api/cart/items", None),
    ("POST", "/api/x7", None),                                          # a meaningless name says nothing
    ("POST", "/api/x?action=delete", None),                             # only the path counts
    ("POST", "/api/display-payload", None),                             # whole words only
    ("GET", "/api/orders", None),                                       # a read of orders is a read
    ("GET", "/api/cart/delete?id=3", "irreversible"),                   # a GET that deletes (link rules)
    ("GET", "/account/logout", "auth"),
    ("HEAD", "/api/payments", None),
])
def test_request_risk_reads_what_a_tried_request_says(method, url, expected):
    assert request_risk(method, url) == expected


@pytest.mark.parametrize("text, expected", [
    ("", True),
    ("  |  ", True),
    ("\ue872", True),           # an icon-font glyph (Material Icons' private-use character)
    ("×", True),
    ("+", True),
    ("♥", True),
    ("Pay", False),
    ("3", False),
    ("מחק", False),
    ("| Favorite |", False),
])
def test_is_wordless_means_no_letter_and_no_digit(text, expected):
    assert is_wordless(text) is expected


def test_add_to_cart_text_ignores_only_the_buy_class_word():
    add = dict(text="Add to cart")
    assert classify_action(ElementInfo("button", add["text"], {}, code_names="pdp-buy-pill", form_method="post")) == "mutating"
    assert classify_action(ElementInfo("button", add["text"], {}, code_names="buy-pill checkout", form_method="post")) == "irreversible"
    assert classify_action(ElementInfo("button", "Go", {}, code_names="pdp-buy-pill", form_method="post")) == "irreversible"


@pytest.mark.parametrize("text,names", [("Add to cart", "checkoutBuyerButton"), ("Add to cart", "payBuyer"),
                                        ("Add to cartridge", "buyNow"), ("Add to baggage", "buyNow")])
def test_add_to_cart_exception_is_narrow(text, names):
    assert classify_action(ElementInfo("button", text, {}, code_names=names, form_method="post")) == "irreversible"
