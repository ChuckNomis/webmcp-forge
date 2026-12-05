"""Fetch and read robots.txt and sitemaps (#370), and the robots.txt page rules (#387). The crawler
puts every page address through its usual link rules (`enqueue`)."""
from __future__ import annotations

import html
import re
import string
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlsplit

FETCH_TIMEOUT_S = 10  # for the whole file, not each read
SITEMAP_MAX_BYTES = 5_000_000  # the most a fetched robots.txt or sitemap may have
_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # never follow: any 3xx surfaces as HTTPError


def fetch_text(url: str, max_bytes: int) -> str:
    """The text of a public file: GET with no cookies, no redirect, and no compression asked for.
    "" when it is not a 200, does not load, is bigger than `max_bytes` (the read stops there) or
    takes longer than FETCH_TIMEOUT_S (checked between reads; one read waits 5 s at most)."""
    deadline = time.monotonic() + FETCH_TIMEOUT_S
    try:
        with urllib.request.build_opener(_NoRedirect).open(urllib.request.Request(url), timeout=5) as resp:
            if resp.status != 200:
                return ""
            body = b""
            while len(body) <= max_bytes and time.monotonic() < deadline:
                chunk = resp.read1(65536)  # not read(): it waits to fill the buffer from a slow server
                if not chunk:
                    return body.decode("utf-8", "replace")
                body += chunk
    except Exception:  # HTTPError (also a 3xx), URLError, a bad address, a timeout
        return ""
    return ""  # too big or too slow


def fetch_robots(url: str, max_bytes: int) -> str | None:
    """A robots.txt as RFC 9309 (2.3.1) asks: its text on a 200 (cut at `max_bytes`, as the RFC
    allows); "" when there is none (a 4xx, or a redirect: it is not followed, as `fetch_text`); None
    when it cannot be read (a 5xx, no answer, too slow): then every page counts as refused."""
    deadline = time.monotonic() + FETCH_TIMEOUT_S
    try:
        with urllib.request.build_opener(_NoRedirect).open(urllib.request.Request(url), timeout=5) as resp:
            body = b""
            while len(body) < max_bytes:
                if time.monotonic() > deadline:
                    return None
                chunk = resp.read1(65536)
                if not chunk:
                    if resp.length:   # the answer said more would come: rules may be missing (Codex round 2)
                        return None
                    break
                body += chunk
            if time.monotonic() > deadline:   # the last read may end late too
                return None
            return body[:max_bytes].decode("utf-8", "replace") if resp.status == 200 else ""
    except urllib.error.HTTPError as exc:
        return "" if exc.code < 500 else None   # a 3xx (not followed) or a 4xx: no rules
    except Exception:   # URLError, a timeout, a bad address
        return None


def robots_sitemaps(text: str) -> list[str]:
    """The addresses on the `Sitemap:` lines of a robots.txt."""
    found = []
    for line in (text or "").splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip().lower() == "sitemap" and value.split():
            found.append(value.split()[0])
    return found


def robots_rules(text: str) -> list[tuple[bool, str]]:
    """(allow, path pattern) of every `User-agent: *` group of a robots.txt (RFC 9309; the scanner
    has no name of its own). A group is one or more User-agent lines and the rules after them. An
    empty Disallow allows everything, so it adds no rule. Comments (`#`) are cut off."""
    rules: list[tuple[bool, str]] = []
    ours = in_agents = False
    for line in (text or "").removeprefix("﻿").splitlines():   # a UTF-8 BOM would hide the first key
        key, sep, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if not sep:
            continue
        if key == "user-agent":
            ours = (ours and in_agents) or value == "*"   # a new group starts after its rules
            in_agents = True
        elif key in ("allow", "disallow"):
            in_agents = False
            if ours and value:
                rules.append((key == "allow", value))
    return rules


def robots_allows(rules: list[tuple[bool, str]], path: str) -> bool:
    """May the scanner visit `path` (the path and query, as the URL spells it)? The longest matching
    rule wins and Allow wins a tie; `*` is any text and a `$` at the end ends the pattern. No match:
    allowed. Example: `Allow: /` and `Disallow: */search-results` refuse `/he/search-results?q=x`.
    Both sides are compared %-encoded the same way (`_encoded`): `Disallow: /search` refuses `/%73earch`."""
    best: tuple[int, bool] | None = None
    path = _encoded(path)
    for allow, pattern in rules:
        pattern = _encoded(pattern)
        if _matches(pattern, path) and (best is None or (len(pattern), allow) > best):
            best = (len(pattern), allow)   # a tuple: a longer pattern first, then True (allow) on a tie
    return best is None or best[1]


def robots_path(url: str) -> str:
    """What a robots.txt rule is matched against: `/a/b?x=1`."""
    u = urlsplit(url)
    return (u.path or "/") + (f"?{u.query}" if u.query else "")


def _encoded(text: str) -> str:
    """`text` %-encoded as RFC 9309 2.2.2 compares it (#409): `%73` -> `s` (a letter, a digit or
    `-._~`), any other `%xx` in upper case (`%2f` -> `%2F`: a reserved character stays encoded, so
    `%2A` is no wildcard), and a letter outside ASCII as UTF-8 (`é` -> `%C3%A9`, as Chromium sends it)."""
    def one(m: re.Match) -> str:
        char = chr(int(m[1], 16))
        return char if char in _UNRESERVED else m[0].upper()
    return re.sub(r"[^\x00-\x7f]+", lambda m: quote(m[0], errors="surrogatepass"), re.sub(r"%([0-9A-Fa-f]{2})", one, text))


def _matches(pattern: str, path: str) -> bool:
    """`*` is any text, a final `$` ends the pattern. No regex (a crafted `/*a*a*a...b$` would make
    one backtrack for hours): the first part must start the path, each later part is found as early
    as it can be (enough for `*`), and with `$` the last part must end it."""
    end = pattern.endswith("$")
    parts = (pattern[:-1] if end else pattern).split("*")
    if not path.startswith(parts[0]):
        return False
    pos = len(parts[0])
    if len(parts) == 1:
        return not end or pos == len(path)
    for part in parts[1:-1]:
        pos = path.find(part, pos)
        if pos < 0:
            return False
        pos += len(part)
    last = parts[-1]
    if end:
        return len(path) - len(last) >= pos and path.endswith(last)
    return path.find(last, pos) >= 0


def parse_sitemap(text: str) -> tuple[list[str], list[str]]:
    """(page addresses, sitemap addresses) of a sitemap: a `<sitemapindex>` names other sitemaps,
    a `<urlset>` names pages. Anything else gives nothing. Not an XML parser (the file is untrusted
    and only `<loc>` is needed): one pass over the text. Tags with a namespace prefix are not read."""
    text = text or ""
    locs = []
    for part in text.split("<loc>")[1:]:
        loc, sep, _ = part.partition("</loc>")
        loc = loc.strip()
        if loc.startswith("<![CDATA[") and loc.endswith("]]>"):
            loc = loc[9:-3].strip()
        if sep and loc:
            locs.append(html.unescape(loc))
    if "<sitemapindex" in text:
        return [], locs
    if "<urlset" in text:
        return locs, []
    return [], []
