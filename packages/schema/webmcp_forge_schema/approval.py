"""Whether a tool needs the visitor's approval, from its own action (#214).

`loader_asks_why` is the loader's `riskOfRequest` / `riskOfTool` in Python, kept the same by
loader-tests/fixtures/risk-cases.json. `approval_level` builds on it: `person` (the loader asks:
DELETE, a risk or money word), `agent` (any other write), `none` (a read, a GraphQL query, a POST the owner
lists in `read_posts`: `read_post_call`). Today
`agent` and `person` both mean consequential + requires_end_user_approval; #173 will tell them apart.
A form or a DOM click is judged on the page, so it is `none` here.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Sequence
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit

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


def says_risky(text: str) -> bool:
    """The loader's word test on a control's words (a click's label): an order, pay or delete word."""
    return _risky(text)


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


_INPUT = re.compile(r"\{\{(\w+)\}\}")   # an input placeholder, as the loader fills it
FORM_TYPE = "application/x-www-form-urlencoded;charset=UTF-8"   # what the loader's form body is sent as


def _as_text(value) -> str:
    """A value as the loader (JavaScript) writes it into a URL or compares it: true, null, 2 (not 2.0)."""
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return value if isinstance(value, str) else json.dumps(value, separators=(",", ":")) if isinstance(value, (dict, list)) else str(value)


def _form_value(value, probe: str) -> str:
    """A fixed form value as the loader writes it (String(v)), or the probe for an input. A number JavaScript may
    write another way (1e-7, past 2**53) is the probe too: it never matches (#749 review)."""
    if isinstance(value, str):
        return probe if _INPUT.search(value) else value
    if isinstance(value, bool) or (isinstance(value, (int, float)) and abs(value) < 2**53 and float(value).is_integer()):
        return _as_text(value)
    return probe


def read_post_call(request: dict[str, Any], read_posts: Sequence[str | dict], site_url: str | None) -> bool:
    """An api_call POST the owner lists in `read_posts` of the site record (#484, `is_read_post`: the exact path,
    on the site or a sister host), whatever the agent gives as input. Moved here from the explorer's
    `replay.plain_read`, so the replay, the drafter's validator and the publisher read it the same way. A path
    with a placeholder, a `#` (the loader would send a query after it) or a body that is not flat: no. A body entry
    (#712) reads the form body the loader sends (null left out, as formBody and buildUrl do): an input is a probe
    longer than every entry value, so a field an input can fill never matches; the query and a csrf field go in too
    (a server may read either as the field). Fail closed."""
    from webmcp_forge_schema.permission import PATH_AS_SENT, is_read_post   # permission imports this package
    from webmcp_forge_schema.sites import split_target

    if not read_posts or not site_url or str(request.get("method") or "").upper() != "POST":
        return False
    origin, path = split_target(str(request.get("path") or ""))
    if "{" in path or "#" in path:
        return False
    site = urlsplit(site_url)
    sent = quote(path.split("?", 1)[0], safe=PATH_AS_SENT)    # as the browser sends it, spelled as the list is (a Hebrew path %-encoded)
    url = (origin or f"{site.scheme}://{site.netloc}") + sent
    if request.get("encoding") != "form" or not isinstance(request.get("body"), dict):
        return is_read_post(tuple(read_posts), "POST", url, site_url)
    if any(isinstance(v, (dict, list)) for v in request["body"].values()):
        return False   # the loader refuses a form body that is not flat
    probe = "0" * (max((len(v) for e in read_posts if isinstance(e, dict) for v in e["body"].values()), default=0) + 1)
    csrf = _dict(request.get("csrf"))
    extra = [(csrf["key"], probe)] if csrf.get("send_as") == "field" and csrf.get("key") else []
    body = [(k, _form_value(v, probe)) for k, v in request["body"].items() if v is not None] + extra
    query = parse_qsl(urlsplit(path).query, keep_blank_values=True) + [
        (k, _form_value(v, probe)) for k, v in _dict(request.get("query")).items() if v is not None and v != ""]
    return is_read_post(tuple(read_posts), "POST", url + ("?" + urlencode(query) if query else ""), site_url,
                        urlencode(body), FORM_TYPE)


def site_read_posts(site_map: dict[str, Any] | None) -> tuple[tuple[str | dict, ...], str | None]:
    """`(read_posts, site_url)` of a site map: the drafter's --permission copy (scan.read_posts, in memory only:
    the site-map schema has no such field, so a file never carries it) when there is one, also an empty one, so a
    newer record can take a grant back; else the explorer's copy of the site record (scan.explorer.permission).
    No site map: `((), None)`."""
    scan = _dict(_dict(site_map).get("scan"))
    record = _dict(_dict(scan.get("explorer")).get("permission"))
    posts = tuple(scan["read_posts"] if "read_posts" in scan else record.get("read_posts") or ())
    return posts, scan.get("target_url") if isinstance(scan.get("target_url"), str) else None


def approval_level(action: dict[str, Any], origins: Sequence[str] | None = None,
                   read_posts: Sequence[str | dict] = (), site_url: str | None = None) -> tuple[str, str]:
    """`(level, why)`: `person`, `agent` or `none`, and why in plain words ("" for `none`). `read_posts` and
    `site_url` come from the site record: such a POST is a read (`read_post_call`), unless the loader asks."""
    why = loader_asks_why(action, origins)
    if why is not None:
        return "person", why
    request = _dict(action.get("request"))
    method = str(request.get("method", "")).upper()
    if (action.get("type") == "api_call" and method not in ("GET", "HEAD") and not graphql_read(request)
            and not read_post_call(request, read_posts, site_url)):
        return "agent", f"it is a {method} request"
    return "none", ""
