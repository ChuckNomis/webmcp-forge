"""Auth facts: which requests carried a pass, and where the page got it. Names only, never values.

Example: golden's order page calls `POST /api/session`, gets `{"token": "eyJ..."}` and then sends
`Authorization: Bearer eyJ...` to the menu API. The site-map gets:

    {"header": "authorization", "role": "pass", "prefix": "Bearer ",
     "sources": [{"from": "request", "method": "POST", "path": "/api/session",
                  "read": {"json": "token"}, "request_id": "r3"}], ...}

How: while the scan runs, an `AuthTracker` keeps two things **in memory only**:

- a value book: each value of 8 characters or more seen in an API answer (a JSON string, a
  non-standard answer header), a cookie, a meta tag or a storage key, with where it was seen;
- the values of the sensitive headers each request sent (held, never written).

At the end `facts()` looks each held value up in the book, returns only names, paths, ids,
statuses and origins, and then forgets every value.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator

MIN_LEN = 8          # shorter values ("1", "true") would match by chance
MAX_LEN = 16_384     # a pass is never this long; skips big blobs
MAX_SOURCES = 5      # per fact
MAX_BOOK = 50_000    # values kept in the book, so a huge site cannot eat memory
MAX_DEPTH = 64       # JSON nesting walked

_PREFIX_RE = re.compile(r"^(bearer|token|basic|jwt)\s+(\S.*)$", re.IGNORECASE | re.DOTALL)

# Answer headers that never carry a pass the page could copy.
_STANDARD_ANSWER_HEADERS = frozenset({
    "accept-ranges", "access-control-allow-credentials", "access-control-allow-headers",
    "access-control-allow-methods", "access-control-allow-origin", "access-control-expose-headers",
    "access-control-max-age", "age", "cache-control", "connection", "content-disposition",
    "content-encoding", "content-language", "content-length", "content-security-policy",
    "content-type", "cross-origin-opener-policy", "cross-origin-resource-policy", "date", "etag",
    "expires", "keep-alive", "last-modified", "link", "location", "permissions-policy", "pragma",
    "referrer-policy", "server", "set-cookie", "strict-transport-security", "transfer-encoding",
    "vary", "via", "x-content-type-options", "x-frame-options", "x-powered-by", "x-xss-protection",
})

# The shapes site-map.schema.json accepts. A source or header outside them is dropped, so an odd
# name can never make the site-map invalid (that would abort the whole scan).
_HEADER_NAME_RE = re.compile(r"^[a-z0-9!#$&'*+.^_`|~-]{1,128}$")
MAX_NAME = 256

_PASS_WORDS = ("auth", "token", "bearer", "session", "jwt", "api-key", "apikey", "api_key")


def split_prefix(value: str) -> tuple[str | None, str]:
    """`Bearer abc` -> (`Bearer `, `abc`). The scheme keeps its case and gets one space."""
    m = _PREFIX_RE.match(value)
    if not m:
        return None, value
    return f"{m.group(1)} ", m.group(2)


def guess_role(header: str) -> str:
    """csrf, signature, pass or other, from the header name alone."""
    n = header.lower()
    if "csrf" in n or "xsrf" in n:
        return "csrf"
    if "signature" in n:
        return "signature"
    if n in ("authorization", "proxy-authorization") or any(w in n for w in _PASS_WORDS):
        return "pass"
    return "other"


def json_leaves(value, path: str = "", depth: int = 0) -> Iterator[tuple[str, str]]:
    """(dotted path, string) for every string inside a parsed JSON value. Arrays use the index.

    A key that is empty or has a dot is not walked: a dotted path could not say where it is
    (the loader would read `a.b` as `a` then `b`)."""
    if depth > MAX_DEPTH:
        return
    if isinstance(value, dict):
        for k, v in value.items():
            k = str(k)
            if not k or "." in k:
                continue
            yield from json_leaves(v, f"{path}.{k}" if path else k, depth + 1)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from json_leaves(v, f"{path}.{i}" if path else str(i), depth + 1)
    elif isinstance(value, str) and path:
        yield path, value


def _parse_json(text: str | None):
    if not text:
        return None
    text = text.strip()
    if text[:1] not in ("{", "["):
        return None
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _valid_source(source: dict) -> bool:
    """The source fits the site-map schema (names 1-256 characters, a legal header name)."""
    name = source.get("name")
    if name is not None and not (isinstance(name, str) and 1 <= len(name) <= MAX_NAME):
        return False
    header = source.get("read", {}).get("header")
    return header is None or bool(_HEADER_NAME_RE.match(header))


def _mentions(source: dict, values: set[str]) -> bool:
    """A name or path of the source holds one of the secret values (a JSON key that is the token)."""
    text = json.dumps(source, ensure_ascii=False)
    return any(v in text for v in values)


def _key(source: dict) -> str:
    """A source without its request id: two sightings of one place are one source."""
    return json.dumps({k: v for k, v in source.items() if k != "request_id"}, sort_keys=True)


class AuthTracker:
    def __init__(self) -> None:
        # value -> (sources, their keys). At most MAX_SOURCES + 1 sources per value: enough to
        # know the output was cut, and a value repeated 5000 times stays cheap.
        self._book: dict[str, tuple[list[dict], set[str]]] = {}
        self._held: list[tuple[str, str, str, int, str]] = []  # (request id, header, value, status, origin)

    # -- filling the book ---------------------------------------------------
    def _add(self, value: str, source: dict) -> None:
        if not isinstance(value, str) or not MIN_LEN <= len(value) <= MAX_LEN:
            return
        entry = self._book.get(value)
        if entry is None:
            if len(self._book) >= MAX_BOOK:
                return
            entry = self._book[value] = ([], set())
        sources, keys = entry
        if len(sources) > MAX_SOURCES or not _valid_source(source):
            return
        key = _key(source)
        if key not in keys:
            keys.add(key)
            sources.append(source)

    def _add_stored(self, kind: str, name: str, value: str) -> None:
        self._add(value, {"from": kind, "name": name})
        for path, leaf in json_leaves(_parse_json(value) if isinstance(value, str) else None):
            self._add(leaf, {"from": kind, "name": name, "json": path})

    def add_answer(self, request_id: str, method: str, path: str, body: str | None,
                   content_type: str | None, headers: dict) -> None:
        """An API answer: its JSON strings and its non-standard headers."""
        base = {"from": "request", "method": method, "path": path}
        for leaf_path, leaf in json_leaves(_parse_json(body)):
            self._add(leaf, {**base, "read": {"json": leaf_path}, "request_id": request_id})
        for name, value in (headers or {}).items():
            lname = name.lower()
            if lname in _STANDARD_ANSWER_HEADERS:
                continue
            self._add(value, {**base, "read": {"header": lname}, "request_id": request_id})

    def add_page_state(self, cookies: Iterable[tuple[str, str]], metas: Iterable[tuple[str, str]],
                       local: Iterable[tuple[str, str]], session: Iterable[tuple[str, str]]) -> None:
        """What the page holds now: cookies, meta contents, localStorage and sessionStorage."""
        for name, value in cookies:
            self._add_stored("cookie", name, value)
        for name, value in metas:
            self._add(value, {"from": "meta", "name": name})
        for name, value in local:
            self._add_stored("local_storage", name, value)
        for name, value in session:
            self._add_stored("session_storage", name, value)

    # -- requests -------------------------------------------------------------
    def hold(self, request_id: str, header: str, value: str, status: int, origin: str) -> None:
        """A sensitive header a request sent. The value is kept only until `facts()`."""
        header = header.lower()
        if isinstance(value, str) and _HEADER_NAME_RE.match(header):
            self._held.append((request_id, header, value, status, origin))

    # -- the result -----------------------------------------------------------
    def _sources(self, raw: str, bare: str) -> list[dict]:
        found: list[dict] = []
        for value in dict.fromkeys((bare, raw)):
            found.extend(self._book.get(value, ([], set()))[0])
        secrets = {v for v in (raw, bare) if len(v) >= MIN_LEN}
        out, seen = [], set()
        for s in found:
            key = _key(s)
            if key not in seen and not _mentions(s, secrets):
                seen.add(key)
                out.append(s)
        return out

    def facts(self, kept: set[str] | None = None) -> list[dict]:
        """One fact per header name, in order of first sighting. Then every value is forgotten.

        `kept`: the request ids written to the site-map. A held header of another request is
        ignored, and a source's `request_id` is dropped when it points to a request not kept.
        """
        try:
            by_header: dict[str, dict] = {}
            for request_id, header, raw, status, origin in self._held:
                if kept is not None and request_id not in kept:
                    continue
                prefix, bare = split_prefix(raw)
                entry = by_header.setdefault(header, {
                    "prefixes": Counter(), "sources": [], "keys": set(),
                    "request_ids": [], "statuses": set(), "sent_to": set()})
                entry["prefixes"][prefix] += 1
                for s in self._sources(raw, bare):
                    key = _key(s)
                    if key not in entry["keys"]:
                        entry["keys"].add(key)
                        entry["sources"].append(s)
                if request_id not in entry["request_ids"]:
                    entry["request_ids"].append(request_id)
                entry["statuses"].add(status)
                entry["sent_to"].add(origin)
            return [self._fact(header, e, kept) for header, e in by_header.items()]
        finally:
            self._book.clear()
            self._held.clear()

    @staticmethod
    def _fact(header: str, e: dict, kept: set[str] | None) -> dict:
        fact: dict = {"header": header, "role": guess_role(header)}
        prefix = e["prefixes"].most_common(1)[0][0]
        if prefix:
            fact["prefix"] = prefix
        sources = []
        for s in e["sources"][:MAX_SOURCES]:
            s = dict(s)
            if kept is not None and s.get("request_id") not in kept:
                s.pop("request_id", None)
            sources.append(s)
        fact["sources"] = sources
        if len(e["sources"]) > MAX_SOURCES:
            fact["sources_truncated"] = True
        fact["request_ids"] = e["request_ids"]
        fact["statuses"] = sorted(e["statuses"])
        fact["sent_to"] = sorted(e["sent_to"])
        return fact
