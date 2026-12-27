"""Does a plan page fit a tool's `available_on`? The loader's route rules in Python.

The loader's `routeMatches` and the browser's path rules, in Python. A change of `routeMatches` in
loader/webmcp-forge-loader.js has to be made here too.
"""
from __future__ import annotations

from urllib.parse import urlsplit

# The loader's limits (webmcp-forge-loader.js, MAX_ROUTE_*): past them a route never matches.
MAX_ROUTE_CHARS = 2048
MAX_ROUTE_SEGMENTS = 32
MAX_SEGMENT_PLACEHOLDERS = 4

# Characters Chromium percent-encodes in a path (checked on 2026-10-31 in Chromium 153: the
# location.pathname of a page opened at /a|b is /a%7Cb). Non-ASCII and control characters are
# encoded too; "%" is left as written. The WHATWG path percent-encode set (and Node's URL) is the
# same list without "|": Chromium also encodes "|", and the loader runs in Chromium.
_ENCODED_IN_PATH = frozenset(' "<>^`{|}')
# Characters that are never in location.pathname at all ("?" and "#" start the query and the
# fragment; a backslash becomes "/").
_NEVER_IN_PATH = frozenset("?#\\")
# Dot segments, which the browser resolves away ("%2e" in any case is a dot too).
_SINGLE_DOT = frozenset({".", "%2e"})
_DOUBLE_DOT = frozenset({"..", ".%2e", "%2e.", "%2e%2e"})


def segments(path: str) -> list[str]:
    """`segments`: split on "/"; one trailing slash is ignored ("/cart/" is "/cart", "/" stays)."""
    parts = path.split("/")
    if len(parts) > 2 and parts[-1] == "":
        parts.pop()
    return parts


def _placeholder_at(s: str, i: int) -> int:
    """`placeholderAt`: length of `{name}` or `{{name}}` at s[i] (name: no braces, no "/"), or 0."""
    for open_, close in (("{{", "}}"), ("{", "}")):
        if not s.startswith(open_, i):
            continue
        j = i + len(open_)
        while j < len(s) and s[j] not in "{}/":
            j += 1
        if j > i + len(open_) and s.startswith(close, j):
            return j + len(close) - i
    return 0


def _pieces(segment: str) -> list[tuple[str, bool]]:
    """`segmentParts`, keeping the text: `(text, is_placeholder)` pieces, left to right."""
    pieces: list[tuple[str, bool]] = []
    text = ""
    i = 0
    while i < len(segment):
        n = _placeholder_at(segment, i)
        if n == 0:
            text += segment[i]
            i += 1
            continue
        if text:
            pieces.append((text, False))
        text = ""
        pieces.append((segment[i:i + n], True))
        i += n
    if text:
        pieces.append((text, False))
    return pieces


def _segment_matches(segment: str, actual: str) -> bool:
    """`segmentMatches`: fixed text as written (case kept); a placeholder takes one or more
    characters; the whole segment must be used up."""
    parts = [None if is_placeholder else text for text, is_placeholder in _pieces(segment)]
    failed: set[tuple[int, int]] = set()

    def match(p: int, at: int) -> bool:
        if p == len(parts):
            return at == len(actual)
        if (p, at) in failed:
            return False
        part = parts[p]
        if part is not None:
            ok = actual.startswith(part, at) and match(p + 1, at + len(part))
        else:
            ok = any(match(p + 1, end) for end in range(at + 1, len(actual) + 1))
        if not ok:
            failed.add((p, at))
        return ok

    return match(0, 0)


def _js_length(text: str) -> int:
    """A JavaScript string's `length` (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def _over_limits(template: str, pathname: str) -> bool:
    """`overLimits`."""
    if _js_length(template) > MAX_ROUTE_CHARS or _js_length(pathname) > MAX_ROUTE_CHARS:
        return True
    want = segments(template)
    if len(want) - 1 > MAX_ROUTE_SEGMENTS or len(segments(pathname)) - 1 > MAX_ROUTE_SEGMENTS:
        return True
    return any(sum(1 for _, p in _pieces(s) if p) > MAX_SEGMENT_PLACEHOLDERS for s in want)


def route_matches(template: str, pathname: str) -> bool:
    """`routeMatches(template, pathname)`: segment by segment, a placeholder never spans a "/".

    `/product/{id}` matches `/product/12` and `/product/12/`; `/{id}-{slug}.html` matches
    `/12-blue-chair.html`. Nothing is decoded: `/a%2Fb` is one segment and never matches `/a/b`.
    """
    return not _over_limits(template, pathname) and _segments_fit(template, pathname)


def _segments_fit(template: str, pathname: str) -> bool:
    """The segment test of `routeMatches`, without its limits."""
    want = segments(template)
    have = segments(pathname)
    return len(want) == len(have) and all(_segment_matches(w, h) for w, h in zip(want, have))


def _encode(text: str) -> str:
    out: list[str] = []
    for char in text:
        if char in _ENCODED_IN_PATH or ord(char) <= 0x20 or ord(char) >= 0x7F:
            out.append("".join(f"%{byte:02X}" for byte in char.encode("utf-8")))
        else:
            out.append(char)
    return "".join(out)


def _is_dot(segment: str, dots: frozenset[str]) -> bool:
    return segment.lower() in dots


def _resolve_dots(path: str) -> str:
    """Resolve "." and ".." segments (also written `%2e`, any case) as the URL parser does:
    `/a/./b/../c` is `/a/c`, `/a/..` is `/`, `/a/.` is `/a/`, and `..` never climbs above `/`."""
    out: list[str] = []
    parts = path.split("/")[1:]
    for i, segment in enumerate(parts):
        last = i == len(parts) - 1
        if _is_dot(segment, _DOUBLE_DOT):
            if out:
                out.pop()
            if last:
                out.append("")
        elif _is_dot(segment, _SINGLE_DOT):
            if last:
                out.append("")
        else:
            out.append(segment)
    return "/" + "/".join(out)


def browser_path(url: str) -> str:
    """The path of a recorded page URL as Chromium shows it in `location.pathname`.

    No query or fragment; non-ASCII, spaces and `"<>^`{|}` percent-encoded (UTF-8, upper-case
    hex; Chromium encodes "|" though the WHATWG standard does not); existing `%xx` kept as
    written; a backslash is a "/"; dot segments resolved (`/a/./b/../c` is `/a/c`). `""` when
    there is no URL or a broken one (`https://[bad/x`).
    """
    if not url:
        return ""
    try:
        parts = urlsplit(url.replace("\\", "/"))
    except ValueError:
        return ""
    path = _encode(parts.path)
    if not path:
        return "/" if parts.netloc else ""
    return _resolve_dots(path) if path.startswith("/") else path

