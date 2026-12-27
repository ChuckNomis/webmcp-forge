from __future__ import annotations

import json
import re
from collections.abc import Mapping
from urllib.parse import parse_qsl, unquote_plus, urlsplit, urlunsplit

from genson import SchemaBuilder
from webmcp_forge_schema.bodies import multipart_pairs

SENSITIVE_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "proxy-authorization",
        "x-api-key",
        "x-csrf-token",
        "x-xsrf-token",
    }
)
REDACTED_QUERY_KEYS = frozenset(
    {
        "token",
        "access_token",
        "id_token",
        "api_key",
        "apikey",
        "key",
        "password",
        "secret",
        "session",
        "sig",
        "signature",
        "code",
        "pw",
        "pass",
        "otp",
        "pin",
        "cookie",
    }
)


def _media_type(content_type: str | None) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def infer_schema(body: str | None, content_type: str | None) -> dict | None:
    """Infer a JSON schema from a body. Keys are kept, values never are."""
    if not body or not body.strip():
        return None
    media = _media_type(content_type)
    if media == "application/json" or media.endswith("+json"):
        try:
            data = json.loads(body)
        except ValueError:
            return None
        builder = SchemaBuilder()
        builder.add_object(data)
        schema = builder.to_schema()
        schema.pop("$schema", None)
        return schema
    if media == "application/x-www-form-urlencoded":
        keys = [k for k, _ in parse_qsl(body, keep_blank_values=True)]
        if not keys:
            return None
        return {"type": "object", "properties": {k: {"type": "string"} for k in keys}}
    if media == "multipart/form-data":
        # the text parts' names, as for a form body (a FormData POST, admin-ajax.php's action and ids); a file part
        # (value None) is left out: its file is never a tool input
        names = [k for k, v in multipart_pairs(body, content_type) or [] if v is not None]
        return {"type": "object", "properties": {k: {"type": "string"} for k in dict.fromkeys(names)}} if names else None
    return None


# #369: a response schema is cut to these limits (one translations file gave a 40 KB schema). The
# agent shortens a big schema again when it reads it (`summarize_schema`, same `more_properties` name).
SCHEMA_MAX_DEPTH = 6
SCHEMA_MAX_KEYS = 40


def cap_schema(schema: dict | None, depth: int = 0) -> dict | None:
    """`schema` with at most SCHEMA_MAX_KEYS properties in each object (`more_properties` says how
    many were left out) and nothing nested below SCHEMA_MAX_DEPTH (a cut node keeps only its type and
    `summarized: true`)."""
    if not isinstance(schema, dict):
        return schema
    if depth >= SCHEMA_MAX_DEPTH and any(k in schema for k in ("properties", "items", "anyOf", "oneOf")):
        return {**({"type": schema["type"]} if "type" in schema else {}), "summarized": True}
    out = dict(schema)
    props = schema.get("properties")
    if isinstance(props, dict):
        keys = list(props)[:SCHEMA_MAX_KEYS]
        out["properties"] = {k: cap_schema(props[k], depth + 1) for k in keys}
        if len(props) > len(keys):
            out["more_properties"] = len(props) - len(keys)
            if isinstance(schema.get("required"), list):
                out["required"] = [k for k in schema["required"] if k in out["properties"]]
    items = schema.get("items")
    if isinstance(items, dict):
        out["items"] = cap_schema(items, depth + 1)
    elif isinstance(items, list):
        out["items"] = [cap_schema(i, depth + 1) for i in items]
    for k in ("anyOf", "oneOf"):
        if isinstance(schema.get(k), list):
            out[k] = [cap_schema(b, depth) for b in schema[k]]
    return out


# Header names that carry a secret, by rule: X-CSRFToken, X-Auth-Token, X-Session-Id, Api-Key...
# A superset of the schema's request_headers.propertyNames rule, so the schema never rejects
# a header the scanner kept.
_SECRET_HEADER_RE = re.compile(
    r"(?i)^(authorization|cookie|set-cookie|proxy-authorization)$"
    r"|token|secret|csrf|xsrf|auth|session|key|signature|password"
)


def is_sensitive_header(name: str) -> bool:
    lowered = name.lower()
    return (lowered in SENSITIVE_HEADERS or is_sensitive_key(lowered)
            or bool(_SECRET_HEADER_RE.search(lowered)))


def sanitize_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {name.lower(): value for name, value in headers.items() if not is_sensitive_header(name)}


_KEYS_ALT = "|".join(sorted(REDACTED_QUERY_KEYS, key=len, reverse=True))
_FALLBACK_RE = re.compile(rf"(?i)([?&;#](?:{_KEYS_ALT})=)[^&;#]*")
# A URL password (`//alice:secret@`) in a URL too broken for urlsplit (#289).
_FALLBACK_USERINFO_RE = re.compile(r"(//[^/?#@:\s]*:)[^/?#@\s]*@")


# Keys are normalised (lowercase, no "_" / "-") before matching.
_SENSITIVE_SUBSTR = (
    "token", "secret", "password", "passwd", "pwd", "apikey", "authorization", "bearer",
    "jwt", "csrf", "cvv", "cardnumber", "sessionid", "signature",
)
_SENSITIVE_EXACT = frozenset(k.replace("_", "").replace("-", "") for k in REDACTED_QUERY_KEYS)


def is_sensitive_key(key: str) -> bool:
    """True for a name that holds a secret: an exact key, or one containing a secret word."""
    norm = key.lower().replace("_", "").replace("-", "")
    return norm in _SENSITIVE_EXACT or any(sub in norm for sub in _SENSITIVE_SUBSTR)


def _redact_pairs(text: str) -> str:
    pieces = re.split(r"([&;])", text)
    for n, piece in enumerate(pieces):
        key, sep, _ = piece.partition("=")
        if sep and is_sensitive_key(unquote_plus(key)):
            pieces[n] = f"{key}=REDACTED"
    return "".join(pieces)


def redact_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        query = _redact_pairs(parts.query) if parts.query else parts.query
        fragment = parts.fragment
        if "=" in fragment:
            route, mark, fragment_query = fragment.partition("?")  # hash router: #/route?token=x
            fragment = route + mark + _redact_pairs(fragment_query) if mark else _redact_pairs(fragment)
        netloc = parts.netloc
        if parts.password is not None:  # #289: a password in the URL (alice:pass@host) is never kept
            netloc = f"{parts.username or ''}:REDACTED@{netloc.rpartition('@')[2]}"
        result = urlunsplit(parts._replace(netloc=netloc, query=query, fragment=fragment))
    except ValueError:
        return _FALLBACK_USERINFO_RE.sub(r"\1REDACTED@", _FALLBACK_RE.sub(lambda m: m.group(1) + "REDACTED", url))
    return result


SAMPLE_LIMIT = 2000   # the schema's maxLength for request_body_sample and response_sample


def truncate(text: str | None, limit: int = SAMPLE_LIMIT) -> str | None:
    if text is None:
        return None
    return text[:limit]


_JWT_LIKE = re.compile(r"\beyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_BEARER_LIKE = re.compile(r"(?i)\bbearer\s+\S+")
_TOKEN_RUN = re.compile(r"[A-Za-z0-9_-]{24,}")


def looks_secret(value: str) -> bool:
    """True for text that looks like a credential (JWT, bearer token, long random run).

    Used to keep such values out of selectors, which are written to site-map.json.
    """
    return bool(_JWT_LIKE.search(value) or _BEARER_LIKE.search(value) or _TOKEN_RUN.search(value))
