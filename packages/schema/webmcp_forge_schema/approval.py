"""Whether a tool needs the visitor's approval, from its own action (#214).

`loader_asks_why` is the loader's `riskOfRequest` / `riskOfTool` in Python, kept the same by
loader-tests/fixtures/risk-cases.json. `approval_level` builds on it: `person` (the loader asks:
DELETE, a risk or money word), `agent` (any other write), `none` (a read, a GraphQL query). Today
`agent` and `person` both mean consequential + requires_end_user_approval; #173 will tell them apart.
A form or a DOM click is judged on the page, so it is `none` here.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Any
from urllib.parse import urljoin, urlsplit

from webmcp_forge_schema.get_verbs import IRREVERSIBLE_STEMS, IRREVERSIBLE_VERBS


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


# The loader's RISKY pattern (webmcp-forge-loader.js): the shared verbs and stems plus its own money words.
_MONEY = ("pay", "buy", "purchase", "checkout", "check out", "refund", "transfer", "withdraw",
          "שלם", "שלמו", "קנה", "קנו", "ושלם", "ושלמו", "וקנה", "וקנו")
_MONEY_STEMS = ("תשלו(?:ם|מ)", "רכיש", "רכש", "לרכוש", "לשלם", "לקנות", "קנייה", "קניה", "קניית")
_L = r"[^\W_]"  # a letter or a digit
_RISKY = re.compile(
    rf"(?<!{_L})(?:(?:{'|'.join(re.escape(w).replace(chr(92) + ' ', ' ?') for w in (*IRREVERSIBLE_VERBS, *_MONEY))})(?!{_L})"
    rf"|[והבלמכש]{{0,2}}(?:{'|'.join((*IRREVERSIBLE_STEMS, *_MONEY_STEMS))}))")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _readable(text: str) -> str:
    """The loader's `readable`: each run of %XX is decoded on its own; a run that is not UTF-8 stays as it is."""
    def run(m: re.Match[str]) -> str:
        try:
            return bytes.fromhex(m[0].replace("%", "")).decode("utf-8")
        except UnicodeDecodeError:
            return m[0]
    return re.sub(r"(?:%[0-9A-Fa-f]{2})+", run, text)


def _risky(text: str, path: bool = False) -> bool:
    """The loader's word test: camelCase split, anything but letters and digits is a space. Only a
    request path is %-decoded (the loader reads query and body as they are)."""
    text = "".join(c for c in (_readable(text) if path else text) if unicodedata.category(c)[0] != "M")   # vowel marks
    words = re.sub(r"[\W_]+", " ", _CAMEL.sub(" ", text)).lower()
    return _RISKY.search(words) is not None


# The loader's limits on how much request text it reads (MAX_RISK_TEXT, MAX_RISK_TEXTS, MAX_RISK_DEPTH)
_MAX_TEXT, _MAX_TEXTS, _MAX_DEPTH = 10000, 2000, 32
TOO_MUCH_TO_CHECK = "it has more text than the loader reads to check it"


def _texts(value: Any, out: list[str] | None = None, depth: int = 0) -> list[str]:
    """Every key and string in a request part, with {{placeholders}} taken out (that part is the agent's).
    `out.append(None)` marks a part too deep or too long to read, as the loader's `out.cut`."""
    out = [] if out is None else out
    if None in out:
        return out
    if depth > _MAX_DEPTH or len(out) > _MAX_TEXTS:
        out.append(None)
    elif isinstance(value, str):
        out.append(re.sub(r"\{\{[a-zA-Z0-9_]+\}\}", " ", value))
    elif isinstance(value, list):
        for v in value:
            _texts(v, out, depth + 1)
    elif isinstance(value, dict):
        for k, v in value.items():
            out.append(str(k))
            _texts(v, out, depth + 1)
    return out


PASS_LEAVES = "it takes your login pass to another site"


def _origin(url: str) -> str:
    # shortcut: no default-port folding (https://a:443 is not https://a), so such a call only asks more; fine while origins are plain
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def _browser_url(path: str) -> str:
    """How an http(s) page reads a path: control characters and spaces at the ends and every tab, CR and LF
    are dropped, a backslash is a slash, and any run of 2 or more slashes after the scheme (or at the
    start) opens the host (`///other.example/x`, `https:////other.example/x`)."""
    path = re.sub(r"[\t\n\r]", "", path.strip("".join(map(chr, range(0x21))))).replace("\\", "/")
    m = re.match(r"([a-zA-Z][a-zA-Z0-9+.-]*:)?/{2,}", path)
    return f"{m[1] or ''}//{path[m.end():]}" if m else path


def _pass_leaves(request: dict[str, Any], origins: Sequence[str]) -> bool:
    """The loader's `passLeaves`: a call with the login pass to another origin than the page's. The page
    may be on any of the site's origins, so a call off any of them counts; with none known, any absolute path.
    A placeholder may be in the host or port, so two sample values are tried, as the loader does."""
    if request.get("auth") is not True:
        return False
    raw = str(request.get("path", ""))
    for value in ("x", "1"):
        path = _browser_url(re.sub(r"\{\{[a-zA-Z0-9_]+\}\}", value, raw))
        try:
            if not origins:
                if urlsplit(path).netloc:
                    return True
            elif any(_origin(urljoin(o + "/", path)) != _origin(o) for o in origins):
                return True
        except ValueError:   # not a URL (https://[bad): the loader cannot build it either
            if "{{" in raw:
                return True
    return False


def loader_asks_why(action: dict[str, Any], origins: Sequence[str] | None = None) -> str | None:
    """Why the loader asks the visitor whatever the draft says (#123, #206), from the draft alone: the loader's
    `riskOfRequest` / `riskOfTool`, kept the same by loader-tests/fixtures/risk-cases.json. A form or a
    DOM click is judged only on the page when it runs, so it is not listed here. `origins` are the site's own
    (manifest.origins): a call that takes the login pass off them always asks (#230). None (the publish check,
    the validator) leaves that rule out: the loader asks anyway, so a draft need not say so."""
    why = _request_asks_why(action)
    if why is None and origins is not None and action.get("type") == "api_call" and _pass_leaves(_dict(action.get("request")), origins):
        return PASS_LEAVES
    return why


def _request_asks_why(action: dict[str, Any]) -> str | None:
    request = _dict(action.get("request"))
    method = str(request.get("method", "")).upper()
    if action.get("type") == "bridge_call":
        words = [(str(action.get("method", "")), False)]
        cut = False
    elif action.get("type") == "api_call" and method == "DELETE":
        return "it is a DELETE request"
    elif action.get("type") == "api_call" and method != "GET":
        # the loader reads path, query, then body, 2000 texts at most
        query, body = _texts(request.get("query") or {}), _texts(request.get("body")) if "body" in request else []
        cut = None in query or None in body
        words = [(w, True) for w in _texts(request.get("path"))]
        words += [(w, False) for w in (*query, *body) if w is not None]
    else:
        return None
    given = [(w, p) for w, p in words if w != ""]
    hit = next((w for w, is_path in given[:_MAX_TEXTS] if _risky(w, is_path)), None)
    if hit:
        return f'it says "{hit.strip()}"'
    return TOO_MUCH_TO_CHECK if cut or len(given) > _MAX_TEXTS or any(len((_readable(w) if p else w).encode("utf-16-le", "surrogatepass")) // 2 > _MAX_TEXT for w, p in given) else None


_GQL_LEAD = re.compile(r"(?:[\s,﻿]+|#[^\n\r]*)*")  # spaces and comments before the first word
_GQL_WRITE = re.compile(r"(?<![\w$])(?:mutation|subscription)(?![\w$])")


def graphql_read(request: dict[str, Any]) -> bool:
    """A GraphQL call that only reads: a POST with no URL query, a body of only `query`, `operationName`
    and `variables`, a fixed `query` document that starts with `query` or `{` and holds no `mutation` or
    `subscription`, and an `operationName` (if any) that names the document's first and only `query`:
    some servers run what operationName says and ignore the text (the golden site's /graphql). Fail closed."""
    body = request.get("body")
    if (str(request.get("method", "")).upper() != "POST" or request.get("query")
            or re.search(r"[?#]", str(request.get("path", "")))
            or not isinstance(body, dict) or not set(body) <= {"query", "operationName", "variables"}):
        return False
    query, name = body.get("query"), body.get("operationName")
    if not isinstance(query, str) or "{{" in query:
        return False
    doc = query[_GQL_LEAD.match(query).end():]
    # The name must open the document, and "query" may appear once in the whole text (a second one in
    # a comment, a string or a field could be read as the operation the name picks).
    if name is not None and not (isinstance(name, str) and re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", name)
                                 and re.match(rf"query\s+{name}(?![\w$])", doc)
                                 and len(re.findall(r"(?<![\w$])query(?![\w$])", query)) == 1):
        return False
    # the whole text, comments and strings too: a word there only makes it ask
    return bool(re.match(r"(?:query(?![\w$])|\{)", doc)) and not _GQL_WRITE.search(query)


def approval_level(action: dict[str, Any], origins: Sequence[str] | None = None) -> tuple[str, str]:
    """`(level, why)`: `person`, `agent` or `none`, and why in plain words ("" for `none`)."""
    why = loader_asks_why(action, origins)
    if why is not None:
        return "person", why
    request = _dict(action.get("request"))
    method = str(request.get("method", "")).upper()
    if action.get("type") == "api_call" and method not in ("GET", "HEAD") and not graphql_read(request):
        return "agent", f"it is a {method} request"
    return "none", ""
