"""Fail-closed risk classification.

Precedence: irreversible > auth > mutating > safe. Anything not positively
recognised as safe is mutating. A destructive control must never be `safe`.

Two opinions, no AI:
1. The word rules (the floor): visible text, aria-label, title, value.
2. The code names (a second opinion that can only raise the risk): class, id,
   name, data-* and SVG icon references, e.g. `<use href="#icon-credit-card">`
   on a button with no words. It uses a short list of icon words of its own.

A button with neither (`is_wordless`) is looked at before it is pressed: the crawler clicks it
once with every request refused, and `request_risk` reads what the requests it tried say.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit
from typing import Literal

from webmcp_forge_schema.get_verbs import get_verb_risk

from .elements import ElementInfo, FormInfo

Risk = Literal["safe", "mutating", "irreversible", "auth"]

IRREVERSIBLE_KEYWORDS = (
    "pay", "buy", "purchase", "order", "place order", "checkout", "confirm",
    "delete", "remove account", "subscribe", "unsubscribe", "check out",
    "cancel subscription", "book now", "reserve",
    # "clear" only with an object: a search box's "Clear search" just empties the field
    "clear cart", "clear basket", "clear history", "clear all", "clear data",
    "empty cart", "reset", "revoke", "deactivate", "close account",
    "transfer", "withdraw", "publish", "archive",
    "לתשלום", "תשלום", "שלם", "קנה", "קנייה", "רכישה", "הזמן", "הזמנה",
    "אישור", "מחק", "מחוק", "מחיקה",
)
AUTH_KEYWORDS = (
    # a one-time log-in code (#459: Springfield's "קבלת קוד אימות", get a verification code)
    "get code", "send code", "verification code", "one time code", "otp", "קוד אימות", "קוד חד פעמי",
    "login", "log in", "sign in", "logout", "log out", "logoff", "log off", "sign out", "register",
    "sign up", "signin", "signout", "signup", "התחבר", "התחברות", "כניסה", "התנתק", "הרשמה",
)
# Icon words for the second opinion. Narrower than the word lists on purpose: class names are
# full of layout words, so "order" (Bootstrap `order-1`), "card" (a layout box), "confirm",
# "reset", "remove", "clear" and the topic "payments" (`#tab-payments`) are left out.
ICON_IRREVERSIBLE_WORDS = (
    "pay", "payment", "credit card", "checkout", "purchase", "buy",
    "trash", "delete", "delete forever",
)
ICON_AUTH_WORDS = (
    "login", "log in", "signin", "sign in", "logout", "log out", "signout", "sign out",
    "right from bracket", "right to bracket",  # Font Awesome's log-out / log-in icons
)
# The link gate (a GET that may change state, see webmcp_forge_schema.get_verbs): only icons that
# say "log out" or "delete". A card or log-in icon on a link is still followed.
ICON_GET_AUTH_WORDS = ("logout", "log out", "signout", "sign out", "right from bracket")
ICON_GET_IRREVERSIBLE_WORDS = ("trash", "delete", "delete forever")
SAFE_ROLES = frozenset({"tab", "switch", "checkbox", "menuitem", "option", "link"})


_HEBREW = re.compile(r"[֐-׿]")
_HE_PREFIX = "[והבלמכש]{0,2}"


def _alt(w: str) -> str:
    body = re.escape(w).replace(r"\ ", " ")
    return (_HE_PREFIX + body) if _HEBREW.search(w) else body


def _compile(words: tuple[str, ...]) -> re.Pattern[str]:
    # Unicode-aware boundaries: \w covers Hebrew letters. Hebrew keywords may
    # carry up to two attached prefix letters (ו/ה/ב/ל/מ/כ/ש).
    return re.compile(rf"(?<!\w)(?:{'|'.join(_alt(w) for w in words)})(?!\w)")


_IRREVERSIBLE = _compile(IRREVERSIBLE_KEYWORDS)
_AUTH = _compile(AUTH_KEYWORDS)
_HREF_IRREVERSIBLE = _compile(IRREVERSIBLE_KEYWORDS + ("remove", "cancel"))
_ICON_IRREVERSIBLE = _compile(ICON_IRREVERSIBLE_WORDS)
_ICON_AUTH = _compile(ICON_AUTH_WORDS)
_ICON_GET_AUTH = _compile(ICON_GET_AUTH_WORDS)
_ICON_GET_IRREVERSIBLE = _compile(ICON_GET_IRREVERSIBLE_WORDS)
_RISK_ORDER: tuple[Risk, ...] = ("safe", "mutating", "auth", "irreversible")

# The path of a write a wordless button tried (`POST /api/orders/quick`): the irreversible words of
# links (the button words plus remove and cancel), the nouns a path uses for them, and the auth
# words. A word may end in "s" or "es" (`orders`, `payments`), because paths name collections.
WRITE_PATH_IRREVERSIBLE_WORDS = IRREVERSIBLE_KEYWORDS + (
    "remove", "cancel", "destroy", "payment", "reservation", "subscription", "booking",
    "cancellation", "deletion", "withdrawal",
)


def _compile_plural(words: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{'|'.join(_alt(w) for w in words)})(?:e?s)?(?!\w)")


_WRITE_IRREVERSIBLE = _compile_plural(WRITE_PATH_IRREVERSIBLE_WORDS)
_WRITE_AUTH = _compile_plural(AUTH_KEYWORDS)
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _norm(s: str | None) -> str:
    return " ".join((s or "").casefold().replace("-", " ").replace("_", " ").split())


_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _split_camel(text: str) -> str:
    """`deleteAccount` -> `delete Account`, so URL words match keywords."""
    return _CAMEL.sub(" ", text)


def _has(pattern: re.Pattern[str], text: str) -> bool:
    return pattern.search(text) is not None


def _element_text(el: ElementInfo) -> str:
    parts = [el.text]
    for key in ("aria-label", "title", "value"):
        parts.append(el.attrs.get(key, ""))
    return _norm(" | ".join(p for p in parts if p))


_LETTER_DIGIT = re.compile(r"(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])")


def _code_words(names: str) -> str:
    """`fa-trash3 | payButton | #icon-credit-card` -> `fa trash 3 pay button icon credit card`."""
    spaced = _LETTER_DIGIT.sub(" ", _split_camel(names))
    return _norm(re.sub(r"[^0-9A-Za-z]+", " ", spaced))


def code_names_risk(names: str) -> Risk | None:
    """The second opinion: what the control's code names say, or None when they say nothing."""
    words = _code_words(names)
    if _has(_ICON_IRREVERSIBLE, words):
        return "irreversible"
    if _has(_ICON_AUTH, words):
        return "auth"
    return None


def code_names_get_risk(names: str) -> Literal["auth", "irreversible"] | None:
    """The second opinion for following a link: a log-out or trash icon, else None."""
    words = _code_words(names)
    if _has(_ICON_GET_IRREVERSIBLE, words):
        return "irreversible"
    if _has(_ICON_GET_AUTH, words):
        return "auth"
    return None


def is_wordless(text: str) -> bool:
    """True when a control's naming text (visible text, aria-label, title, alt, value) holds no
    letter and no digit: only an icon, an icon-font glyph or a sign such as `×` or `+`."""
    return not any(ch.isalnum() for ch in text or "")


def _path_words(url: str) -> str:
    """`/api/deleteItem/v2` -> `api delete item v 2` (the path only; Hebrew letters are kept)."""
    path = unquote(urlsplit(url).path)
    spaced = _LETTER_DIGIT.sub(" ", _split_camel(path))
    return _norm(re.sub(r"[\W_]+", " ", spaced))


def request_risk(method: str, url: str) -> Literal["auth", "irreversible"] | None:
    """What a request a wordless button tried says about that button, or None when it says
    nothing. A write (not GET, HEAD or OPTIONS) is irreversible when it is a DELETE or its path
    says order, pay, delete ... (`orders`, `payments` too, and every verb and Hebrew stem of the
    link rules: `מחיקת`, `ביטול`), and auth when its path says log in or log out. A read counts only
    when its path says it deletes or logs out (the link rules). The query string never counts."""
    path = unquote(urlsplit(url).path)
    verb = get_verb_risk(path)  # the link rules: delete, cancel, log out ... (Hebrew stems too)
    if method.upper() in _READ_METHODS:
        return verb
    if method.upper() == "DELETE":
        return "irreversible"
    words = _path_words(url)
    if verb == "irreversible" or _has(_WRITE_IRREVERSIBLE, words):
        return "irreversible"
    if verb == "auth" or _has(_WRITE_AUTH, words):
        return "auth"
    return None


# "Add to cart" is not a purchase: a theme class like `pdp-buy-pill` (a quantity + add-to-cart
# pill) must not turn it irreversible. Only the word "buy" is dropped from the code names, and
# only for a control whose own words say add-to-cart; `checkout`, `pay` etc. still count.
_ADD_TO_CART = re.compile(r"(?<!\w)(?:add to (?:cart|basket|bag)|הוסף לסל|הוספה לסל|הוסף לעגלה|הוספה לעגלה)(?!\w)")


def classify_action(el: ElementInfo) -> Risk:
    """The word rules, then the code names, which can only raise the result."""
    risk = _classify_by_words(el)
    names = el.code_names
    if _has(_ADD_TO_CART, _element_text(el)):
        names = re.sub(r"\bbuy\b", " ", _code_words(names))  # whole word, so `checkoutBuyer` still says checkout
    if _norm(el.role or el.attrs.get("role")) == "tab":
        return risk  # a tab only shows a panel; its id often copies its label (`#tab-payments`)
    second = code_names_risk(names)
    if second and _RISK_ORDER.index(second) > _RISK_ORDER.index(risk):
        return second
    return risk


# "כניסה חופשית" is "free entry" (an event card), not a log-in.
_FREE_ENTRY = re.compile(rf"(?<!\w){_HE_PREFIX}כניסה חופשית(?!\w)")
# A link's label is short: "כניסה לחשבון שלי". A longer part is the text of a whole card (#366).
LINK_LABEL_MAX_WORDS = 5


def _says_auth(text: str) -> bool:
    return _has(_AUTH, _FREE_ENTRY.sub(" ", text))


# #608: a choice that lets a person use the form with no account ("ללא משתמש רשום": stagehall's waitlist).
_GUEST = _compile(("guest", "as a guest", "no account", "without an account", "without registering",
                   "ללא משתמש רשום", "ללא משתמש", "ללא הרשמה", "ללא חשבון", "אורח"))


def has_guest_option(fields: list[dict]) -> bool:
    """#608: a radio or select of the form has an option for people with no account. Such a form with
    a password field (for an existing customer) is not a log-in form: a person can use it without one."""
    return any(_has(_GUEST, _norm(label)) for f in fields if f.get("type") in ("radio", "select")
               # option_labels is left out when it equals options, so the values count too
               for label in (f.get("option_labels") or []) + (f.get("options") or []) + [f.get("label") or ""])


def says_auth(text: str) -> bool:
    """True when the full text holds a log-in or sign-up word (for a control about to be clicked)."""
    return _says_auth(_norm(text))


_LOGOUT = _compile(("logout", "log out", "logoff", "log off", "signout", "sign out", "התנתק", "התנתקות", "יציאה"))


def says_irreversible(text: str) -> bool:
    """True when the text holds an order, pay or delete word: --dry-auth never presses such a control (#459)."""
    return _has(_IRREVERSIBLE, _norm(text))


def says_logout(text: str) -> bool:
    """True when the text holds a log-out word: --dry-auth never presses such a control (#459)."""
    return _has(_LOGOUT, _norm(text))


def _link_label(el: ElementInfo) -> str:
    """The short naming parts of a link: each part of its text (the crawler joins them with ` | `),
    aria-label and title, kept only when it has at most LINK_LABEL_MAX_WORDS words."""
    parts = [*el.text.split("|"), el.attrs.get("aria-label", ""), el.attrs.get("title", "")]
    return _norm(" | ".join(p for p in parts if p.strip() and len(p.split()) <= LINK_LABEL_MAX_WORDS))


def _classify_by_words(el: ElementInfo) -> Risk:
    text = _element_text(el)
    if _has(_IRREVERSIBLE, text):
        return "irreversible"
    tag = el.tag.lower()
    href = (el.href or el.attrs.get("href") or "").strip() if tag == "a" else ""
    lowered = re.sub(r"[\x00-\x20]", "", href).casefold()  # the browser drops these: `java\nscript:`
    page_link = bool(href) and not lowered.startswith(("javascript:", "data:", "vbscript:"))
    # A page link is auth by its short label or its address, never by the long text of a card (#366).
    # A `#` link or a role=button link may be clicked as a button (crawler.py), so its full text counts.
    relax = page_link and "#" not in href and _norm(el.role or el.attrs.get("role")) != "button"
    if el.form_has_password or _says_auth(_link_label(el) if relax else text):
        return "auth"

    method = _norm(el.form_method)
    if method == "post" and tag != "a":
        return "mutating"
    if tag == "a":
        href_text = _norm(re.sub(r"[^\w]+", " ", _split_camel(unquote(href.split("#")[0]))))
        if _has(_HREF_IRREVERSIBLE, href_text):
            return "irreversible"
        if _has(_AUTH, href_text):
            return "auth"
        return "safe" if page_link else "mutating"
    role = _norm(el.role or el.attrs.get("role"))
    if role in SAFE_ROLES:
        return "safe"
    if "aria-expanded" in el.attrs:
        return "safe"
    if method == "get":
        return "safe"
    return "mutating"


def classify_form(form: FormInfo) -> Risk:
    submit = _norm(form.submit_text)
    hint = _norm(form.kind_hint)
    if hint == "checkout" or _has(_IRREVERSIBLE, submit):
        return "irreversible"
    if (
        "password" in (_norm(t) for t in form.field_types)
        or hint in ("login", "register")
        or _says_auth(submit)
    ):
        return "auth"
    if _norm(form.method) == "get":
        return "safe"
    return "mutating"


_CARD_NAMES = re.compile(r"card|cvv|cvc|billing|payment|iban|expir", re.I)


def kind_hint(
    form_field_names: tuple[str, ...],
    field_types: tuple[str, ...],
    submit_text: str,
    method: str | None,
) -> str:
    names = [_norm(n) for n in form_field_names]
    types = [_norm(t) for t in field_types]
    submit = _norm(submit_text)
    if "password" in types:
        if types.count("password") > 1 or _has(_compile(("register", "sign up", "הרשמה")), submit):
            return "register"
        return "login"
    if any(_CARD_NAMES.search(n) for n in names):
        return "checkout"
    # Before the submit-word check: what a form is for does not lower its risk (classify_form
    # still reads the submit words), but a search box must not be labelled "checkout".
    if "search" in types or any(n in ("q", "query", "search", "s") for n in names) or "search" in submit:
        return "search"
    if _has(_IRREVERSIBLE, submit):
        return "checkout"
    if "textarea" in types or any("message" in n for n in names):
        return "contact"
    return "unknown"
