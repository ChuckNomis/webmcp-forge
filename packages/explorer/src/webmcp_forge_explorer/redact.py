"""Hiding secrets in what the explorer writes: URLs, typed text and card numbers.

Example:
    redact_url("https://alice:pw@shop.test/reset/a8Fk2LmQ9xZ7pW3nB6vR1tY?token=abc")
    # -> "https://shop.test/reset/{token}?token=REDACTED"

    typed = TypedValues()
    typed.add("my real nickname")
    typed.scrub('{"nick": "my real nickname", "cc": "4111 1111 1111 1111"}')
    # -> '{"nick": "<typed>", "cc": "<card>"}'
"""
from __future__ import annotations

import json
import threading
import re
from urllib.parse import quote, quote_plus, urlsplit, urlunsplit

from webmcp_forge_scanner.capture import redact_full_url
from webmcp_forge_scanner.payloads import SAMPLE_LIMIT, truncate

TYPED = "<typed>"
CARD = "<card>"
MIN_TYPED = 3            # shorter typed values ("2", "ab") are too common to replace safely

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_HEX = re.compile(r"[0-9a-fA-F]{16,}")
_TOKEN_CHARS = re.compile(r"[A-Za-z0-9_-]{20,}")
_CARD_RUN = re.compile(r"(?<![\d])\d(?:[ -]?\d){12,18}(?![\d])")
_URL_HEAD = re.compile(r"((?:[A-Za-z][A-Za-z0-9+.-]*:)?(?://[^/?#]*)?[^?#]*)(.*)", re.S)   # address and path, rest


def _is_token_segment(seg: str) -> bool:
    """A path piece that looks like a secret: a UUID, a hex run of 16+ with letters and digits, or
    20+ characters of [A-Za-z0-9_-] where one part (between - and _) of 8+ mixes letters and digits.
    "summer-sale-2024-tickets" and "12345678901234567890" are kept."""
    if _UUID.fullmatch(seg):
        return True
    has_both = lambda t: any(c.isdigit() for c in t) and any(c.isalpha() for c in t)
    if _HEX.fullmatch(seg) and has_both(seg):
        return True
    if _TOKEN_CHARS.fullmatch(seg):
        return any(len(part) >= 8 and has_both(part) for part in re.split(r"[-_]", seg))
    return False


def _redact_path(path: str) -> str:
    return "/".join("{token}" if _is_token_segment(s) else s for s in path.split("/"))


def redact_url(url: str) -> str:
    """Strip user:password@, replace token-like path segments with {token} (also in a #/route),
    then the scanner's query and fragment redaction (named secret pairs)."""
    try:
        parts = urlsplit(url)
        netloc = parts.netloc.rpartition("@")[2]
        fragment = parts.fragment
        if fragment.startswith("/"):
            route, mark, rest = fragment.partition("?")
            fragment = _redact_path(route) + mark + rest
        url = urlunsplit(parts._replace(netloc=netloc, path=_redact_path(parts.path), fragment=fragment))
    except ValueError:
        pass
    return redact_full_url(url)


def display_url(url: str) -> str:
    """The URL as the explorer may save or print it: redact_url, then every query value replaced
    by REDACTED (the keys stay). "http://alice:pw@h/?token=t&q=jazz" -> "http://h/?token=REDACTED&q=REDACTED".
    A URL that cannot be parsed becomes "<unreadable url>"."""
    try:
        parts = urlsplit(redact_url(url))
        query = "&".join(pair.partition("=")[0] + ("=REDACTED" if "=" in pair else "")
                         for pair in parts.query.split("&")) if parts.query else ""
        return urlunsplit(parts._replace(query=query))
    except ValueError:
        return "<unreadable url>"


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def redact_cards(text: str) -> str:
    """Replace runs of 13-19 digits (single spaces or dashes allowed) that pass the Luhn check."""
    def sub(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return CARD if 13 <= len(digits) <= 19 and _luhn(digits) else m.group(0)
    return _CARD_RUN.sub(sub, text)


SAMPLE_CHARS = 80
_EMAIL_IN_TEXT = re.compile(r"[^@\s<>()\[\],;:\"']+@[^@\s<>()\[\],;:\"']+\.[A-Za-z]{2,}")
# 7 digits or more, with spaces, dashes, dots and brackets between them and an optional + first.
_PHONE_IN_TEXT = re.compile(r"(?<![\d+])\+?\(?\d(?:[\d\s().-]*\d)?")


def redact_sample(text: str) -> str:
    """A short sample of page text the explorer read (read_text): card numbers, emails and phone
    numbers hidden, then cut to SAMPLE_CHARS. "call 050-1234567" -> "call <phone>"."""
    text = redact_cards(text or "")
    text = _EMAIL_IN_TEXT.sub("<email>", text)

    def phone(m: re.Match) -> str:
        found = m.group(0)
        return "<phone>" if len(re.sub(r"\D", "", found)) >= 7 else found
    text = _PHONE_IN_TEXT.sub(phone, text)
    return text[:SAMPLE_CHARS]


def typed_forms(value: str) -> set[str]:
    """The ways a typed value can show up again: as typed, JSON-escaped (letters as codes or as letters), plus-encoded and
    percent-encoded (and a long digit run without its spaces or dashes, and the value with its
    runs of spaces made one, as read_text shows page text). Forms shorter than
    MIN_TYPED are left out. Example: "secret&word" -> {"secret&word", "secret%26word", ...}."""
    v = (value or "").strip()
    if len(v) < MIN_TYPED:
        return set()
    forms = {v, json.dumps(v)[1:-1], json.dumps(v, ensure_ascii=False)[1:-1], quote_plus(v), quote(v, safe=""), quote(v)}
    tidied = " ".join(v.split())
    if tidied != v:
        forms.add(tidied)     # read_text tidies the page's spaces as the loader does
    compact = re.sub(r"[\s-]", "", v)
    if compact.isdigit() and len(compact) >= 12:
        forms.add(compact)    # a card number typed with spaces, sent without
    return {f for f in forms if len(f) >= MIN_TYPED}


class TypedValues:
    """Text typed in this run that must not be written anywhere. Kept only in memory. Safe to use
    from two threads (the recorder adds, the model's thread may scrub)."""

    def __init__(self) -> None:
        self._forms: dict[str, bool] = {}   # form -> replaced only as a whole word
        self._secrets: set[str] = set()     # forms of a password or a card: short_numbers never keeps them
        self._lock = threading.Lock()

    def add(self, value: str, *, secret: bool = True) -> None:
        """Remember a typed value. A value that is not a secret and has only letters and spaces
        ("room") stays inside a longer word of a path (scrub(path=True)): the site's own "/api/rooms"
        is not "/api/<typed>s". Any other value, and any other text, is replaced wherever it is."""
        whole = not secret and all(c.isalpha() or c.isspace() for c in value)
        forms = typed_forms(value)
        with self._lock:
            for form in forms:
                self._forms[form] = self._forms.get(form, True) and whole
            if secret:
                self._secrets |= forms

    def scrub(self, text, *, path: bool = False, short_numbers: bool = True):
        """Typed values -> <typed>, card-shaped numbers -> <card>. Non-strings pass through. path=True
        (a URL's address and path, a path template): a typed plain word is replaced only as a whole word.
        short_numbers=False (a selector, the text of an option): a typed number under 7 digits stays, unless it is a secret. The explorer typed
        "100" as an amount, and the option "9+2 - 1,100" is no personal text."""
        if not isinstance(text, str) or not text:
            return text
        with self._lock:
            forms = sorted(self._forms.items(), key=lambda item: len(item[0]), reverse=True)   # longest first
            secrets = set(self._secrets)
        for form, whole in forms:
            if form in text and (short_numbers or form in secrets or not (form.isdecimal() and len(form) < 7)):
                text = (re.sub(rf"(?<!\w){re.escape(form)}(?!\w)", TYPED, text) if whole and path
                        else text.replace(form, TYPED))
        return redact_cards(text)

    def scrub_item(self, item: dict) -> dict:
        """A copy of a requests[] item with its URL redacted and typed values scrubbed from the
        URL, the query values, both samples, the path template and the header values. The two samples are then cut to
        SAMPLE_LIMIT characters (the schema's limit), after scrubbing, because scrubbing can lengthen."""
        out = dict(item)
        if isinstance(out.get("url"), str):
            out["url"] = self.url(out["url"])
        if isinstance(out.get("query"), dict):
            out["query"] = {k: [self.scrub(v) for v in vs] if isinstance(vs, list) else self.scrub(vs)
                            for k, vs in out["query"].items()}
        for key in ("request_body_sample", "response_sample"):
            if key in out:
                out[key] = self.scrub(out[key])
        if "path_template" in out:
            out["path_template"] = self.scrub(out["path_template"], path=True)
        for key in ("request_body_sample", "response_sample"):
            if isinstance(out.get(key), str):
                out[key] = truncate(out[key], SAMPLE_LIMIT)   # after scrub: "pizza" -> "<typed>" is longer
        if isinstance(out.get("request_headers"), dict):
            out["request_headers"] = {k: self.scrub(v) for k, v in out["request_headers"].items()}
        if isinstance(out.get("graphql"), list):   # #496: a GraphQL name that holds a typed value goes
            out["graphql"] = [{**g, "operation_name": None} if isinstance(g.get("operation_name"), str)
                              and self.scrub(g["operation_name"]) != g["operation_name"] else g for g in out["graphql"]]
        return out

    def url(self, url: str | None) -> str | None:
        """redact_url, then typed values out: the address and path with scrub(path=True), the query and
        fragment with the strict scrub (a GET form puts the typed text in the query)."""
        if not isinstance(url, str):
            return url
        head, rest = _URL_HEAD.fullmatch(redact_url(url)).groups()
        return self.scrub(head, path=True) + self.scrub(rest)
