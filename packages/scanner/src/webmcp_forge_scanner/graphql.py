"""The GraphQL operations of one request (#496): each call's operation name and whether it is a query,
a mutation or a subscription. On a GraphQL site every call goes to one path (`POST /graphql`), so this is
what tells a search from an add-to-cart. Read from the whole body, before the 2000-character sample cut.
Never keeps the query text or the variables.
"""

from __future__ import annotations

import json
import re
from urllib.parse import parse_qs, urlsplit

from .payloads import looks_secret

_NAME = re.compile(r"[_A-Za-z][_0-9A-Za-z]*")
# GraphQL's ignored tokens: white space, line ends, commas, the BOM and comments (to a CR or an LF)
_IGNORED = r"(?:[\s,\ufeff]++|#[^\r\n]*+)*+"   # possessive: no backtracking, so it stays linear
_NAME_AFTER = re.compile(_IGNORED + r"([_A-Za-z][_0-9A-Za-z]*)")
_SELECTION_START = re.compile(_IGNORED + r"(?:[_A-Za-z]|\.\.\.)")   # a selection set starts with a field or `...`
_COMMENT = re.compile(r"#[^\r\n]*")
_STRING = re.compile(r'"(?:[^"\\\r\n]|\\.)*+"')
_KINDS = ("query", "mutation", "subscription", "fragment")
_MAX_NAME = 128
_MAX_CALLS = 20


def _name(value) -> str | None:
    """A GraphQL name (letters, digits, `_`), at most 128 characters, that does not look like a secret; else None.
    Only a name with a digit can look like a secret: `looks_secret` alone would also drop long camelCase names
    such as getProductRecommendationsForCart."""
    if not (isinstance(value, str) and len(value) <= _MAX_NAME and _NAME.fullmatch(value)):
        return None
    return None if any(ch.isdigit() for ch in value) and looks_secret(value) else value


def _block_end(text: str, i: int) -> int:
    """Where a block string that opens at `i` ends: three quote marks after a backslash are text, not its end."""
    j = i + 3
    while (j := text.find('"""', j)) >= 0 and text[j - 1] == "\\":
        j += 3
    return len(text) if j < 0 else j + 3


def _operations(text: str) -> list[tuple[str, str | None]] | None:
    """The (type, name) of each operation defined at the top level of a GraphQL document, in order; None when
    the text is not a GraphQL document (`red shoes { size: 42 }`, a JSON object). Strings, block strings and
    comments are skipped; a word inside `{...}` or `(...)` is never an operation."""
    ops: list[tuple[str, str | None]] = []
    pending: tuple[str, str | None] | None = None   # a keyword seen at the top level, waiting for its `{`
    depth, i, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        top = depth == 0 and pending is None         # between two definitions: only a keyword or `{` may come
        if c == "#":
            i = _COMMENT.match(text, i).end()
        elif c == '"':   # at the top level: a description of the next definition (GraphQL, September 2025)
            if text.startswith('"""', i):
                i = _block_end(text, i)
            else:
                m = _STRING.match(text, i)
                i = m.end() if m else n
        elif c in "{(":
            if c == "{" and depth == 0:
                if not _SELECTION_START.match(text, i + 1):
                    return None
                if pending is None:
                    ops.append(("query", None))            # the shorthand `{ ... }` is a query
                elif pending[0] != "fragment":
                    ops.append(pending)
                pending = None
            elif top:
                return None
            depth += 1
            i += 1
        elif c in "})":
            depth = max(0, depth - 1)
            i += 1
        elif m := _NAME.match(text, i):
            word, i = m.group(), m.end()
            if top:
                if word not in _KINDS:
                    return None
                after = _NAME_AFTER.match(text, i)
                pending = (word, _name(after.group(1)) if after else None)
                if after:
                    i = after.end()
        elif top and not (c.isspace() or c in ",\ufeff"):
            return None
        else:
            i += 1
    return ops


def _persisted(entry: dict) -> bool:
    """The body names a persisted query (`extensions.persistedQuery`, Apollo's form; a GET sends it as JSON text)."""
    ext = entry.get("extensions")
    if isinstance(ext, str):
        try:
            ext = json.loads(ext)
        except (ValueError, RecursionError):
            return False
    return isinstance(ext, dict) and isinstance(ext.get("persistedQuery"), dict)


def _call(entry) -> dict | None:
    """One call of the body (a dict with `query`, `operationName`, `extensions`), or None when it is not GraphQL."""
    if not isinstance(entry, dict):
        return None
    query, given = entry.get("query"), entry.get("operationName")
    ops = _operations(query) if isinstance(query, str) else []
    if ops is None or (not ops and not _persisted(entry)):
        return None   # a REST body with a `query` key, or a name with no GraphQL in sight
    if isinstance(given, str):
        name = _name(given)
        kind = next((k for k, n in ops if n == name), None) if name else None
        return {"operation_name": name, "operation_type": kind}
    if len(ops) == 1:
        return {"operation_name": ops[0][1], "operation_type": ops[0][0]}
    if not ops:
        return {"operation_name": None, "operation_type": None}   # a persisted query sent by its hash only
    return None   # several operations and no name to pick one: the server refuses it too


def graphql_operations(method: str, url: str, body: str | None, content_type: str | None) -> list[dict]:
    """The GraphQL calls of one request: [{"operation_name", "operation_type"}], [] when it is not GraphQL.
    A GET reads `query`, `operationName` and `extensions` from the URL; a POST reads a JSON body (one call or a
    batch list) or an `application/graphql` body (the query text itself)."""
    if method.upper() == "GET":
        params = parse_qs(urlsplit(url).query)
        entries = [{k: params[k][0] for k in ("query", "operationName", "extensions") if k in params}]
    elif body is None:
        return []
    elif (content_type or "").split(";", 1)[0].strip().lower() == "application/graphql":
        entries = [{"query": body}]
    else:
        try:
            parsed = json.loads(body)
        except (ValueError, RecursionError):
            return []
        entries = parsed if isinstance(parsed, list) else [parsed]
    return [c for c in map(_call, entries[:_MAX_CALLS]) if c is not None]
