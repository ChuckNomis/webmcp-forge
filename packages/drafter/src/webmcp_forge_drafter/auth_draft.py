"""The manifest's `auth` block and its `auth_evidence`, built by code from the site-map's `auth_facts`.

Example (golden): the scanner saw `authorization` (Bearer) read from `POST /api/session` -> `token`
and `x-gf-signature` read from the `GET /api/v2/menu` answer header. The draft then gets
`auth: {token: <that request>, send: {header: authorization, prefix: "Bearer "}, extra_headers:
[x-gf-signature on the write methods]}`, `request.auth: true` on every api_call tool that calls a
request which sent the pass, and one `auth_evidence` item per header. The model never writes any of
it, so it cannot copy a wrong request id or header name.

When the facts do not say one clear answer there is no block, and (if there was something to decide)
a `code: ` review note says why. The check is `validate._auth_evidence_errors`.
"""
from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .models import Auth, Csrf
from .validate import CODE_NOTE

ALL = ["GET", "POST", "PUT", "PATCH", "DELETE"]
WRITES = ALL[1:]


def _segments(path: str) -> list[str | None]:
    """A path as segments; a placeholder segment (`{id}` or `{{roomid}}`) is None."""
    return [None if "{" in s else s for s in path.split("?")[0].strip("/").split("/")]


def _same_route(tool_path: str, template: str) -> bool:
    a, b = _segments(tool_path), _segments(template)
    return len(a) == len(b) and all(x is None or y is None or x == y for x, y in zip(a, b))


def _source(fact: dict[str, Any]) -> dict[str, Any] | None:
    """Where the loader reads the value (the fact's source, still with its request_id); None when the facts do not say one place.

    Several sources are alternative places for the same value (golden: the `/api/session` answer and
    the sessionStorage key the page copies it to). Preference: a request the loader can replay (GET or
    POST, a concrete path) over a cookie, meta tag or storage key; if that leaves more than one, or none,
    it is unclear and None comes back. A path with a `{id}` is a route template, not a URL: not usable.
    """
    if fact.get("sources_truncated"):
        return None
    usable = [s for s in fact["sources"]
              if s["from"] != "request" or (s["method"] in ("GET", "POST") and "{" not in s["path"])]
    requests = [s for s in usable if s["from"] == "request"]
    pool = requests or usable
    return pool[0] if len(pool) == 1 else None


def _clean(source: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in source.items() if k != "request_id"}


def _evidence(fact: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    ids = [source["request_id"]] if source.get("request_id") else []
    # Not made up: a known source request is firmer than an unknown one.
    return {"header": fact["header"], "source_request_ids": ids, "protected_request_ids": fact["request_ids"],
            "confidence": 0.9 if ids else 0.6}


def _note(doc: dict[str, Any], text: str) -> None:
    doc["review_notes"].append(CODE_NOTE + text + "; no auth block was drafted, add one by hand")


def _tools_on(manifest: dict[str, Any], site_map: dict[str, Any], request_ids: list[str]) -> list[dict[str, Any]]:
    """The api_call tools whose method and path match one of these site-map requests."""
    routes = {(r["method"], r["path_template"]) for r in site_map["requests"] if r["id"] in request_ids}
    return [t for t in manifest["tools"] if t["action"]["type"] == "api_call"
            and any(t["action"]["request"]["method"] == m and _same_route(t["action"]["request"]["path"], p) for m, p in routes)]


def add_csrf(doc: dict[str, Any], site_map: dict[str, Any]) -> None:
    """In place: give a write tool that has no `request.csrf` one, when the scanner recorded both the
    CSRF header a request sent (an `auth_facts` item with role csrf) and exactly one cookie or meta tag
    it keeps the token in (`csrf_sources`). Anything less clear is left alone with a `code: ` note;
    a token is never guessed. A `csrf` the model wrote on such a tool is replaced by the derived one (when none can be derived the model's stays). A `csrf` the model already wrote stays."""
    csrf_facts = [f for f in site_map.get("auth_facts") or [] if f["role"] == "csrf"]
    sources = [s for s in site_map.get("csrf_sources") or [] if s["from"] in ("cookie", "meta")]
    for fact in csrf_facts:
        tools = [t for t in _tools_on(doc["manifest"], site_map, fact["request_ids"])
                 if t["action"]["request"]["method"] != "GET"]
        if not tools:
            continue
        try:
            if len(csrf_facts) != 1 or len(sources) != 1:
                raise ValueError
            known = fact["sources"]  # the scanner may name the cookie or meta tag it saw; a JSON leaf of it cannot be sent whole
            if known and not any(k.get("from") == sources[0]["from"] and k.get("name") == sources[0]["name"] and not k.get("json")
                                 for k in known):
                raise ValueError
            csrf = Csrf(**{"from": sources[0]["from"]}, name=sources[0]["name"], send_as="header", key=fact["header"])
        except (ValueError, ValidationError):
            names = ", ".join(t["name"] for t in tools)
            doc["review_notes"].append(CODE_NOTE + f"the scan saw the {fact['header']} CSRF header on {names} but not one cookie or meta tag "
                                       "it comes from; add request.csrf by hand")
            continue
        for t in tools:
            t["action"]["request"]["csrf"] = csrf.model_dump(by_alias=True)


def add_auth(doc: dict[str, Any], site_map: dict[str, Any]) -> None:
    """In place: replace whatever `auth`, `auth_evidence` and `request.auth` the model wrote with the
    ones derived from the scanner's facts (the model never writes them)."""
    manifest = doc["manifest"]
    manifest.pop("auth", None)
    doc.pop("auth_evidence", None)
    for tool in manifest["tools"]:
        if tool["action"]["type"] == "api_call":
            tool["action"]["request"].pop("auth", None)
    facts = site_map.get("auth_facts") or []
    passes = [f for f in facts if f["role"] == "pass"]
    if len(passes) != 1:
        if passes:
            _note(doc, f"the scan saw several login-pass headers ({', '.join(f['header'] for f in passes)})")
        return
    fact = passes[0]
    token = _source(fact)
    if token is None or not fact["request_ids"]:
        _note(doc, f"the scan saw the {fact['header']} header but not one place the page gets it from")
        return
    needs = _tools_on(manifest, site_map, fact["request_ids"])
    if not needs:
        return
    auth: dict[str, Any] = {"token": _clean(token), "send": {"header": fact["header"]}}
    if fact.get("prefix"):
        auth["send"]["prefix"] = fact["prefix"]
    evidence = [_evidence(fact, token)]
    methods = {r["id"]: r["method"] for r in site_map["requests"]}
    for extra in (f for f in facts if f["role"] == "signature"):
        value = _source(extra)
        if value is None or not extra["request_ids"]:  # a missing signature would answer 403, so say it
            _note(doc, f"the scan saw the {extra['header']} header but not one place the page gets it from")
            return
        seen = {methods.get(i) for i in extra["request_ids"]}
        auth.setdefault("extra_headers", []).append({
            "name": extra["header"], "value": _clean(value), "on_methods": WRITES if seen and seen <= set(WRITES) else [m for m in ALL if m in seen]})
        evidence.append(_evidence(extra, value))
    try:
        Auth.model_validate(auth)
    except ValidationError:  # an odd name or path in the facts: no block rather than a broken draft
        _note(doc, "the facts do not fit an auth block")
        return
    if fact.get("prefix") and token["from"] == "request":
        # shortcut: the scanner does not say if the answer held the bare token or the full header value; fix it there
        doc["review_notes"].append(CODE_NOTE + f"check that the {fact['header']} prefix is not doubled: the pass is read from "
                                   f"{token['path']} and sent with the prefix {fact['prefix']!r}, which is wrong if that answer already holds it")
    manifest["auth"] = auth
    doc["auth_evidence"] = evidence
    for tool in needs:
        tool["action"]["request"]["auth"] = True
