"""Rules for auth and page tokens: the manifest's auth block, its evidence, CSRF tokens."""
from __future__ import annotations

import json
import re
from typing import Any

from webmcp_forge_schema.csrf import CSRF_NAME

from .common import _PLACEHOLDER, _property_names, _strings


# An HTTP header name is a token (RFC 9110): no space, colon, CR or LF. The same rule as the
# loader's HEADER_NAME.
_HEADER_TOKEN = re.compile(r"[A-Za-z0-9!#$&'*+.^_`|~-]+")
# Headers the browser sets itself or forbids (the token would be dropped or break the request) or
# that carry the request's own meaning (`X-HTTP-Method-Override` changes the method on some
# servers); a CSRF token never goes in one. Same lists as the loader's.
_RESERVED_HEADERS = frozenset({
    "host", "cookie", "cookie2", "accept-charset", "content-type", "content-length", "origin", "referer", "user-agent", "accept",
    "accept-encoding", "connection", "authorization", "transfer-encoding", "set-cookie",
    "access-control-request-method", "access-control-request-headers", "dnt", "via", "upgrade",
    "expect", "keep-alive", "te", "trailer", "date", "x-http-method", "x-http-method-override",
    "x-method-override",
})
_RESERVED_HEADER_PREFIXES = ("sec-", "proxy-", "access-control-request-")


def _is_usable_header(key: str) -> bool:
    lower = key.lower()
    return (_HEADER_TOKEN.fullmatch(key) is not None and lower not in _RESERVED_HEADERS
            and not lower.startswith(_RESERVED_HEADER_PREFIXES))


def _csrf_block_errors(name: str, req: dict[str, Any], observed: set[tuple[str, str]]) -> list[str]:
    """C3: `request.csrf` names a source the scanner saw, on a method that changes state.

    A header key is a plain header name that is not one the browser or the request itself owns; a
    field key is one top-level name (no `.`, `[` or `]`, which some servers read as nesting).
    """
    csrf = req.get("csrf")
    if csrf is None:
        return []
    errors: list[str] = []
    if (csrf["from"], csrf["name"]) not in observed:
        errors.append(f"{name}: csrf source {csrf['from']}:{csrf['name']} not observed")
    if req["method"] == "GET":
        errors.append(f"{name}: csrf needs a non-GET method")
    key = csrf["key"]
    if csrf["send_as"] == "header":
        if not _is_usable_header(key):
            errors.append(f"{name}: csrf key {key} is not a usable header name")
    else:
        if not key or any(c in key for c in ".[]"):
            errors.append(f"{name}: csrf key {key} is not a usable field name")
        body = req.get("body")
        if not isinstance(body, dict):
            errors.append(f"{name}: csrf send_as field needs an object body")
        elif key in body:
            errors.append(f"{name}: csrf key {key} collides with a body field")
    return errors


def _auth_source_errors(where: str, source: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if source["from"] == "request":
        if "{{" in json.dumps(source.get("body")):
            errors.append(f"{where}: a pass request takes no input, so its body has no placeholder")
        if "\\" in source["path"] or "?" in source["path"] or "#" in source["path"]:
            errors.append(f"{where}: path must be a plain path (no query, fragment or backslash)")
        csrf = source.get("csrf")
        if csrf is not None and csrf["send_as"] != "header":
            errors.append(f"{where}: csrf of a pass request must go in a header")
        elif csrf is not None and not _is_usable_header(csrf["key"]):
            errors.append(f"{where}: csrf key {csrf['key']} is not a usable header name")
        body = source.get("body")
        if source.get("encoding") == "form" and "body" in source and not (
                isinstance(body, dict) and all(v is None or isinstance(v, (str, int, float, bool)) for v in body.values())):
            errors.append(f"{where}: a form body must be flat")
        header = source["read"].get("header")
        if header is not None and not _HEADER_TOKEN.fullmatch(header):
            errors.append(f"{where}: read header {header} is not a header name")
    return errors


def _auth_errors(manifest: dict[str, Any]) -> list[str]:
    """Slice 5: the `auth` block has real header names, no input in a pass request, and only
    origins the manifest already allows; `request.auth` only in a manifest that has the block.

    `_auth_evidence_errors` checks the block against the scanner's auth_facts.
    """
    errors: list[str] = []
    auth = manifest.get("auth")
    if auth is None:
        errors += [f"{t['name']}: request.auth needs the manifest's auth block" for t in manifest["tools"]
                   if t["action"]["type"] == "api_call" and t["action"]["request"].get("auth")]
        return errors
    header = auth["send"]["header"]
    if header.lower() != "authorization" and not _is_usable_header(header):
        errors.append(f"auth: send.header {header} is not a usable header name")
    errors += _auth_source_errors("auth.token", auth["token"])
    allowed = set(manifest["origins"]) | set(manifest["endpoint_allowlist"])
    for origin in auth.get("send_to") or []:
        if origin not in allowed:
            errors.append(f"auth: send_to {origin} is not in origins or endpoint_allowlist")
    names = {header.lower()}
    for extra in auth.get("extra_headers") or []:
        if not _is_usable_header(extra["name"]):
            errors.append(f"auth: extra header {extra['name']} is not a usable header name")
        if extra["name"].lower() in names:
            errors.append(f"auth: header {extra['name']} is named twice")
        names.add(extra["name"].lower())
        errors += _auth_source_errors(f"auth.extra_headers[{extra['name']}]", extra["value"])
    if not any(t["action"]["type"] == "api_call" and t["action"]["request"].get("auth") for t in manifest["tools"]):
        errors.append("auth: no tool has request.auth, so the block does nothing")
    return errors


def _same_source(manifest_src: dict[str, Any], fact_src: dict[str, Any]) -> bool:
    """The manifest's source is the place the scanner saw (the fact's request_id is not compared)."""
    keys = ("from", "method", "path", "read") if manifest_src["from"] == "request" else ("from", "name", "json")

    def norm(src: dict[str, Any], k: str) -> Any:
        v = src.get(k)  # the scanner writes header names in lower case
        return {"header": v["header"].lower()} if k == "read" and v and "header" in v else v
    return all(norm(manifest_src, k) == norm(fact_src, k) for k in keys)


def _auth_evidence_errors(result: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """A draft `auth` block must cite the scanner's auth_facts: one `auth_evidence` item per header
    it sends, whose header, source and requests the site-map really holds."""
    auth = result["manifest"].get("auth")
    items = result.get("auth_evidence") or []
    if auth is None:
        return ["auth_evidence: the manifest has no auth block"] if items else []
    facts = {f["header"]: f for f in site_map.get("auth_facts") or []}
    request_ids = {r["id"] for r in site_map["requests"]}
    sent = {auth["send"]["header"].lower(): auth["token"]}
    sent.update({e["name"].lower(): e["value"] for e in auth.get("extra_headers") or []})
    cited = [i["header"] for i in items]
    errors = [f"auth_evidence: header {h} is cited twice" for h in dict.fromkeys(cited) if cited.count(h) > 1]
    errors += [f"auth_evidence: no item for auth header {h}" for h in sent if h not in cited]
    errors += [f"auth_evidence: header {h} is not sent by the auth block" for h in dict.fromkeys(cited) if h not in sent]
    for item in items:
        h = item["header"]
        fact = facts.get(h)
        if h not in sent:
            continue
        if fact is None:
            errors.append(f"auth_evidence: header {h} is not in the site-map's auth_facts")
            continue
        for key in ("source_request_ids", "protected_request_ids"):
            errors += [f"auth_evidence: {h}: {r} in {key} is not a request in the site-map"
                       for r in item[key] if r not in request_ids]
        errors += [f"auth_evidence: {h}: {r} did not send this header" for r in item["protected_request_ids"]
                   if r in request_ids and r not in fact["request_ids"]]
        matching = [s for s in fact["sources"] if _same_source(sent[h], s)]
        if not matching:
            errors.append(f"auth_evidence: {h}: the auth block reads the pass from a place the scanner did not see")
            continue
        # Only the matching sources count; the scanner may have dropped a request id (then [] is fine).
        source_ids = {s["request_id"] for s in matching if s.get("request_id") in request_ids}
        errors += [f"auth_evidence: {h}: {r} is not a source of the pass the auth block reads"
                   for r in item["source_request_ids"] if r in request_ids and r not in source_ids]
        if source_ids and not source_ids & set(item["source_request_ids"]):
            errors.append(f"auth_evidence: {h}: source_request_ids must cite {sorted(source_ids)[0]} or another request the pass is read from")
    return errors


def _all_keys(value: Any):
    """Every object key anywhere inside a body (inside lists too), so every key on the way to a
    leaf: `{"csrf": {"value": "{{name}}"}}` gives `csrf` and `value`."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _all_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _all_keys(item)


def _csrf_input_errors(name: str, tool: dict[str, Any]) -> list[str]:
    """C3: a CSRF token is read by the loader at call time, never supplied by the calling agent.

    Checked on every input_schema property, and on an api_call's body keys (every key on a leaf's
    path, not only the last one), body placeholders (`_token` snake-cases to the input `token`,
    which the name rule alone would miss), and every query key whose value holds a placeholder
    (`?csrf_token={{name}}` smuggles the token in through a legit input).
    """
    names = list(_property_names(tool["input_schema"]))
    action = tool["action"]
    if action["type"] == "api_call":
        request = action["request"]
        if "body" in request:
            names += _all_keys(request["body"])
            names += [ph for text in _strings(request["body"]) for ph in _PLACEHOLDER.findall(text)]
        for key, value in (request.get("query") or {}).items():
            placeholders = [ph for text in _strings(value) for ph in _PLACEHOLDER.findall(text)]
            if placeholders:
                names += [str(key), *placeholders]
    return [f"{name}: csrf field {n} must not be a tool input"
            for n in dict.fromkeys(names) if n and CSRF_NAME.search(n)]
