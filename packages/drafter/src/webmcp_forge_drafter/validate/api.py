"""Rules for an `api_call`: its path, method, keys, host, encoding, body and query (steps 3 and 6 of the validator)."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from webmcp_forge_schema.approval import read_post_call, site_read_posts
from webmcp_forge_schema.bodies import is_form_body
from webmcp_forge_schema.sites import is_clean_origin, same_site, split_target
from webmcp_forge_schema.units import body_action, request_families, site_host, url_origin
from ..limits import MessageLimit
from ..output_fields import branches, item_shapes, shape_at
from ..schema_gen import base_tool, body_keys, request_body_schema, structural_errors, template_keys

from .approval import _chat_error, _chat_host
from .auth import _csrf_block_errors
from .common import (CODE_NOTE, INHERITED_NAMES, _ANY_BRACES, _ID_ENDING, _ID_ONLY, _INPUT_ENDING, _PAGING_WORDS,
                     _PLACEHOLDER, _ROUTE_TOKEN, _SECRET_WORDS, _has_slug_segment, _key_words, _names, _norm, _norm_path, _off_site)
from .context import Draft
from .forms import _WHOLE_PLACEHOLDER, _limit_errors
from .output import left_out_list_errors, output_errors


_JAVASCRIPT = re.compile(r"\bjavascript\b", re.IGNORECASE)


def _explains_bundle_endpoint(name: str, path: str, note: str) -> bool:
    """True when one note names the tool and either its path as written or the word JavaScript.

    So "create_booking creates a real reservation" does not explain where /api/booking came from,
    and a note about /api/booking does not count for /api/bookings.
    """
    mentions_path = re.search(re.escape(path) + r"(?![\w/{}-])", note) is not None
    return _names(name, note) and (mentions_path or _JAVASCRIPT.search(note) is not None)


def _target_host_errors(name: str, req: dict[str, Any], page_origin: str) -> list[str]:
    """#329: a full URL in an api_call's path must name another host of the page's own site, written
    the way the loader compares it (lower case, no default port, no placeholder, no login in it).
    The page token and the login pass go only to the page's origin, so a tool on a sister host
    uses neither (planned: a pass sent there when auth.send_to lists it)."""
    origin = split_target(req["path"])[0]
    if not origin:
        return [f"{name}: path {req['path']} would leave the site: write /path or a full URL"] if req["path"].startswith(("//", "\\")) else []
    if (not is_clean_origin(origin)
            or not same_site(origin, page_origin) or origin == page_origin):
        return [f"{name}: host {origin} is not another host of the site {page_origin}: write a path starting with / "
                f"for the site itself, a lower-case origin of the same site (no default port, no placeholder), "
                f"and skip another company's server"]
    if _chat_host(origin, page_origin):
        return [_chat_error(name, origin)]
    errors = []
    if req.get("auth"):
        errors.append(f"{name}: a tool on the sister host {origin} cannot send the login pass (request.auth)")
    if req.get("csrf"):
        errors.append(f"{name}: a tool on the sister host {origin} cannot send the page's csrf token (request.csrf)")
    return errors


def _segment_misfit(seg: str, template_seg: str) -> str | None:
    """Why the tool's path segment `seg` is not the recorded `template_seg`, as far as a file
    ending goes, or None. A recorded `{id}.js` needs exactly one input plus `.js` ({{x}}.js, not
    {{x}} or {{x}}.min.js); a recorded bare `{id}` takes no ending ({{x}}.js was never seen). Any
    other segment (a slug route, fixed text) is left to _norm."""
    tool_ending = _INPUT_ENDING.match(seg)
    recorded = _ID_ENDING.match(template_seg)
    if recorded:
        if tool_ending and tool_ending.group(2) == recorded.group(1):
            return None
        return f"drops or changes the file ending {recorded.group(1)}"
    if tool_ending and _ID_ONLY.match(template_seg):
        return f"adds the file ending {tool_ending.group(2)}"
    return None


def _ending_errors(name: str, path: str, templates: list[str]) -> list[str]:
    """#160: /products/1.js answers JSON and /products/1 is the HTML page, so a file ending must
    be the recorded one, segment by segment (_segment_misfit). Fine when any one of the recorded
    routes (`templates`, same _norm as `path`) fits; else the first misfit is named, with the path
    to write. A full URL (#329) is compared by its path and written back with its origin."""
    origin, path = split_target(path)
    segs = path.split("/")
    first: str | None = None
    for template in dict.fromkeys(templates):
        t_segs = template.split("/")
        misfits = [(i, why) for i, (seg, t) in enumerate(zip(segs, t_segs))
                   if (why := _segment_misfit(seg, t))]
        if not misfits:
            return []
        if first is None:
            fixed = list(segs)
            for i, _ in misfits:
                placeholder = (_PLACEHOLDER.search(segs[i]) or [None])[0] or "{{id}}"
                recorded = _ID_ENDING.match(t_segs[i])
                fixed[i] = placeholder + (recorded.group(1) if recorded else "")
            first = (f"{name}: path {origin}{path} {misfits[0][1]} of the recorded route {template}; "
                     f"write {origin}{'/'.join(fixed)}")
    return [first] if first else []


def _request_key_errors(name: str, req: dict[str, Any], recorded: list[dict[str, Any]]) -> list[str]:
    """B1: the template's body and query keys must be keys the recorded requests really sent."""
    errors: list[str] = []
    if "body" in req:
        schemas = [request_body_schema(r) for r in recorded]
        # An array body has no keys to compare, so its shape is compared instead. Only when every
        # recorded body agrees: a mixed recording gives nothing to hold the template to.
        kinds = {s.get("type") for s in schemas if isinstance(s, dict)}
        shape = ("object" if isinstance(req["body"], dict)
                 else "array" if isinstance(req["body"], list) else None)
        if all(s is None for s in schemas):
            errors.append(f"{name}: body not in recorded request")
        elif shape and len(kinds) == 1 and kinds <= {"object", "array"} and kinds != {shape}:
            errors.append(f"{name}: body is an {shape} but the recorded body is an {kinds.pop()}")
        else:
            known = set().union(*(body_keys(s) for s in schemas))
            # A body recorded with no properties (`{"type": "object"}`) gives nothing to compare
            # against, so it is skipped, the same as the structural check.
            if known:
                for key in template_keys(req["body"]):
                    if key not in known:
                        errors.append(f"{name}: body key {key or '(whole body)'} not in recorded request")
    known_query = set().union(*((r.get("query") or {}).keys() for r in recorded))
    for key in req.get("query") or {}:
        if key not in known_query:
            errors.append(f"{name}: query key {key} not in recorded request")
    return errors


def _route_token_errors(name: str, action: dict[str, Any]) -> list[str]:
    """A `{id}` left over from a route template is sent as the text "{id}" (`/api/room/%7Bid%7D`).

    The paths are compared with these tokens as "any value", so this check must catch them.
    """
    places: list[tuple[str, str]] = []
    if action["type"] == "api_call":
        req = action["request"]
        places.append(("path", req["path"]))
        places += [("query", v) for v in (req.get("query") or {}).values() if isinstance(v, str)]
        if action.get("navigate_to"):
            places.append(("navigate_to", action["navigate_to"]))
    elif action["type"] == "dom_simulation":
        places += [("navigate url", st["url"]) for st in action["steps"]
                   if st["op"] == "navigate" and st.get("url")]
    errors = [f"{name}: route token {token} in {where}; use a {{{{placeholder}}}}"
              for where, text in places for token in _ROUTE_TOKEN.findall(_ANY_BRACES.sub(" ", text))]
    # The explorer writes <typed> and <card> where it hid a value: the site never sends that text.
    # The query and body as JSON text, so a value in a list or a nested object counts too.
    if action["type"] == "api_call":
        places += [(where, json.dumps(action["request"].get(where))) for where in ("query", "body")]
    errors += [f"{name}: hidden value {mark} in {where}; the site does not send it: use a {{{{placeholder}}}} "
               f"or a request whose {where} has no hidden value"
               for where, text in places for mark in ("<typed>", "<card>") if mark in text]
    return list(dict.fromkeys(errors))


def _pinned_constant_errors(name: str, req: dict[str, Any], review_notes: list[str]) -> list[str]:
    """B1: a value that is not a whole {{placeholder}} was chosen by the model, not the user.

    One review note must name the tool and the last part of its key (`depositpaid`,
    `bookingdates.checkin` -> `checkin`), so a person sees every constant the tool always sends.
    """
    pinned = [(key, key.rsplit(".", 1)[-1] or "body")
              for key, value in (template_keys(req["body"]) if "body" in req else {}).items()
              if not (isinstance(value, str) and _PLACEHOLDER.fullmatch(value))]
    pinned += [(key, key) for key, value in (req.get("query") or {}).items()
               if not (isinstance(value, str) and _PLACEHOLDER.fullmatch(value))]
    return [f"{name}: pinned constant {key or '(whole body)'} needs a review note"
            for key, word in pinned
            if not any(_names(name, note) and _names(word, note) for note in review_notes)]


# 400 bad request, 404 no such thing, 409 conflict, 410 gone, 413 too big, 415 wrong type, 419 CSRF
# expired, 422 not valid: what a site answers to the scanner's fake values (#258).
_VALUE_ANSWERS = frozenset({400, 404, 409, 410, 413, 415, 419, 422})


def _refused_errors(name: str, req: dict[str, Any], candidates: list[dict[str, Any]],
                    site_map: dict[str, Any]) -> list[str]:
    """#258: no tool from a request the site only ever refused.

    `candidates` are the recorded requests with the tool's method and path. When every one of them
    got an error answer (4xx or 5xx), the tool would only get that error again, so it is refused.
    One recorded call that is not a refusal keeps the tool: a 2xx or 3xx, a request with no answer
    (status 0 or `not_sent`: a dry run, or the guard stopped it), a blocked one, and these answers
    that say nothing about the endpoint: 401/403 when the scan logged in, found auth facts or marked
    the request `auth_required` (needs login, not broken); 429 (too many requests, it passes); a
    value answer (_VALUE_ANSWERS: 400, 404, 409, 422 ...) to a write, to a form the scanner filled
    with fake values or to the retry (the answer is about the value, not the endpoint)."""
    if not candidates:
        return []
    login = bool((site_map.get("scan", {}).get("options") or {}).get("login") or site_map.get("auth_facts"))
    retried = {rid for f in site_map["forms"] for rid in (f.get("retry") or {}).get("request_ids") or []}

    def refusal(r: dict[str, Any]) -> bool:
        status = r.get("status") or 0
        if status < 400 or r.get("not_sent") or r.get("role") == "blocked":
            return False
        if status == 429 or (status in (401, 403) and (login or r.get("auth_required"))):
            return False
        # An answer about the value or the state (a fake id, a fake text), not about the endpoint.
        writes = r["method"] not in ("GET", "HEAD")
        if status in _VALUE_ANSWERS and (r["id"] in retried or (r.get("triggered_by") or "").startswith("form:")
                                         or writes):
            return False
        return True

    if not all(refusal(r) for r in candidates):
        return []
    first = candidates[0]
    statuses = ", ".join(str(s) for s in sorted({r["status"] for r in candidates}))
    sample = " ".join((first.get("response_sample") or "").split())[:120]
    seen = statuses + (f" {sample}" if sample else "")
    return [f"{name}: every recorded {req['method']} {first['path_template']} was refused by the site "
            f"({seen}); skip it with the reason instead of making a tool"]


# A "%" right next to a placeholder lets the value finish an escape: /api/%2{{id}} with id "e" is
# /api/%2e, which a URL parser reads as a "." segment. `{{x}}%2e` with x "." would give "..".
_PERCENT_NEXT_TO_PLACEHOLDER = re.compile(r"%[0-9A-Fa-f]?\{\{[^}]*\}\}|\{\{[^}]*\}\}%")


def _percent_placeholder_errors(name: str, action: dict[str, Any]) -> list[str]:
    texts = [action["request"]["path"], action.get("navigate_to") or ""]
    if any(_PERCENT_NEXT_TO_PLACEHOLDER.search(text) for text in texts):
        return [f"{name}: path template mixes % with a placeholder"]
    return []


# shortcut: judged by the path's file ending only (a PDF served from /download?id=3 passes); add the recorded
# response content type when a run shows one.
_FILE_ENDING = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|od[tsp]|rtf|zip|rar|7z|gz|tar|jpe?g|png|gif|webp|bmp|tiff?|"
                          r"mp3|mp4|wav|mov|avi|webm)$", re.IGNORECASE)


def _file_errors(name: str, req: dict[str, Any], recorded: list[dict[str, Any]]) -> list[str]:
    """#553: a GET of a file (Lakeside's get_media_pdf, `.../media/{{mediaid}}/{{id}}.pdf`) is not data: the
    loader reads the answer as text, so an agent gets broken bytes. The tool that lists the files gives the links.
    The recorded requests of the tool count too (a whole-name `{{slug}}` for `/media/1-report.pdf`), and an
    escaped ending (`report%2Epdf`) is read decoded (Codex review)."""
    if req["method"] != "GET":
        return []
    paths = [split_target(req["path"])[1]] + [urlsplit(r.get("url") or "").path for r in recorded]
    ending = next((m for p in paths if (m := _FILE_ENDING.search(unquote(p.rsplit("/", 1)[-1])))), None)
    if not ending:
        return []
    return [f"{name}: GET {req['path']} downloads a file ({ending.group(1).lower()}), not data: the loader reads the "
            "answer as text, so an agent gets broken bytes; drop the tool and add a skipped entry with the reason "
            "\"file download\" (a tool that lists the files already gives their links)"]


def _backslash_errors(name: str, action: dict[str, Any]) -> list[str]:
    """A browser's URL parser reads "\\" as "/", so `/api/{{id}}\\..\\update` is `/api/update`."""
    texts = [action["request"]["path"], action.get("navigate_to") or ""]
    if any("\\" in text for text in texts):
        return [f"{name}: path template contains a backslash"]
    return []


def _whole_placeholders(value: Any):
    """The input name of every value in a body that is exactly one {{placeholder}} (the whole
    body, an object value or a list item, at any depth): the loader puts that input there as it is."""
    if isinstance(value, str):
        whole = _PLACEHOLDER.fullmatch(value)
        if whole:
            yield whole.group(1)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _whole_placeholders(item)
    elif isinstance(value, list):
        for item in value:
            yield from _whole_placeholders(item)


_OBJECT_KEYWORDS = ("properties", "additionalProperties", "patternProperties")
_COMBINATORS = ("oneOf", "anyOf", "allOf")


def _is_open_object(schema: Any) -> bool:
    """True when a value this schema accepts can be an object with keys the schema does not name.

    Open: an object whose additionalProperties is not false (absent means any key; declared
    properties alone do not close it); a schema that names no type and no object keywords (`{}`,
    `{"description": ...}`: any value, objects included); a `$ref` (refs are not resolved here); a
    oneOf / anyOf / allOf with an open branch; an array whose items are open or not given. Also
    inside the properties of a closed object or the items of an array. An enum or const lists the
    only values, so it is never open.
    """
    if schema is True:
        return True
    if not isinstance(schema, dict) or "enum" in schema or "const" in schema:
        return False
    if "$ref" in schema:
        return True
    branches = [b for k in _COMBINATORS if isinstance(schema.get(k), list) for b in schema[k]]
    if any(_is_open_object(b) for b in branches):
        return True
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    # A type list such as ["object", "array"] is judged for each of its parts
    if "object" in kinds or (kind is None and any(k in schema for k in _OBJECT_KEYWORDS)):
        patterns = schema.get("patternProperties")
        if schema.get("additionalProperties", True) is not False or (isinstance(patterns, dict) and patterns):
            return True  # a key that matches a pattern is a key the schema does not name
        props = schema.get("properties")
        if isinstance(props, dict) and any(_is_open_object(p) for p in props.values()):
            return True
    if "array" in kinds or (kind is None and "prefixItems" in schema):
        prefix = schema.get("prefixItems")
        if isinstance(prefix, list) and any(_is_open_object(p) for p in prefix):
            return True
        # items closes the list after prefixItems when it is false; absent it is any value
        if _is_open_object(schema.get("items", True)):
            return True
    if "object" in kinds or "array" in kinds:
        return False
    # No type: any value, unless every oneOf / anyOf / allOf branch (all closed here) narrows it
    return kind is None and not branches


def _open_object_errors(name: str, req: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """A body slot filled with an open object lets the agent choose its keys, `_token` included,
    and no check here can see them. (The loader also refuses a CSRF-like key it did not expect.)"""
    if "body" not in req:
        return []
    return [f"{name}: input {x} is an open object; its keys cannot be checked for CSRF fields"
            for x in dict.fromkeys(_whole_placeholders(req["body"])) if _is_open_object(props.get(x))]


def _api_limit_errors(name: str, req: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any],
                      props: dict[str, Any], limits_by_field: dict[int, list[MessageLimit]]) -> list[str]:
    """Page-message limits for an api_call built from a form's request (in mutations mode a JS
    form's POST is recorded, so the draft is an api_call, not a fill). The form is the one the
    evidence cites (`form_ids`) or the one that sent a recorded request with the same method and
    path (`triggered_by: form:<id>`). A body key at any depth equal to that form's field name, whose
    value is one whole `{{input}}`, gets the field's limits. Safe choice: when two of those forms
    have a field with that name, it is unclear which one gave the rule, so no limit is applied."""
    body = req.get("body")
    if not isinstance(body, (dict, list)):
        return []
    sent_by = {str(r["triggered_by"]).split(":", 1)[1] for r in site_map["requests"]
               if str(r.get("triggered_by") or "").startswith("form:")
               and r["method"] == req["method"] and _norm(r["path_template"], False) == _norm(req["path"], False)}
    form_ids = set(ev.get("form_ids") or []) | sent_by
    forms = [f for f in site_map["forms"] if f["id"] in form_ids]
    errors: list[str] = []

    def leaves(value: Any, key: str):  # (nearest object key, text) at any depth; a list item keeps its list's key
        if isinstance(value, dict):
            for k, v in value.items():
                yield from leaves(v, k)
        elif isinstance(value, list):
            for v in value:
                yield from leaves(v, key)
        elif isinstance(value, str):
            yield key, value
    for key, value in leaves(body, ""):
        match = _WHOLE_PLACEHOLDER.match(value)
        if not match:
            continue
        fields = [fld for f in forms for fld in f["fields"] if fld.get("name") == key]
        if len(fields) == 1:
            errors += _limit_errors(name, match.group(1), fields[0], props, limits_by_field.get(id(fields[0]), ()))
    return errors


_VERSION_SEG = re.compile(r"(?<=/)v(\d+)(?=/|$)")
_PATH_TOKEN = re.compile(r"(?<![\w%.{}/-])(?:https?://[^\s/]+)?/[^\s,;()\"'`]*")
_SKIP_METHOD = re.compile(r"^\s*(GET|HEAD|POST|PUT|PATCH|DELETE)\b", re.IGNORECASE)


def _api_version_errors(result: dict[str, Any]) -> list[str]:
    """One operation must not be two tools on two versions of one path (/api/v1/menu and /api/v2/menu),
    and a skip must not name a versioned path that a tool still uses (AG-07). Keyed by method, so
    GET v1/x and POST v2/x are different operations. Every error starts with the one tool that must
    change (the older version; the tool the skip contradicts), so the unit flow can route it.
    Convention: every standalone vN path segment is an API version (so /video/v1 and /video/v2 count).
    shortcut: only the first /vN/ segment counts, upgrade if a site has versions elsewhere in the path."""
    tools = [(t["name"], t["action"]["request"]) for t in result["manifest"]["tools"]
             if t["action"]["type"] == "api_call"]
    groups: dict[tuple[str, str, str], list[tuple[int, str, str]]] = {}
    for name, req in tools:
        path = _norm(req["path"])
        if m := _VERSION_SEG.search(path):
            key = (req["method"].upper(), split_target(req["path"])[0], _VERSION_SEG.sub("{v}", path, count=1))
            groups.setdefault(key, []).append((int(m.group(1)), name, path))
    errors = []
    for versions in groups.values():
        newest = max(versions)
        errors += [f"{name}: {path} is an older version of {newest[2]} ({newest[1]}); drop {name} and add a "
                   f"skipped entry that names {path}"
                   for version, name, path in versions if version < newest[0]]
    used = {(req["method"].upper(), _norm(req["path"]).rstrip(".:"), split_target(req["path"])[0]): name
            for name, req in tools}
    for skip in result["skipped"]:
        if skip["reason"].startswith(CODE_NOTE):   # code wrote it, nobody decided (scope_skips.py)
            continue
        method = _SKIP_METHOD.match(skip["target"])
        for token in _PATH_TOKEN.findall(skip["target"]):
            path = _norm(urlsplit(token).path).rstrip(".:")  # prose punctuation; the tool side is stripped too
            if not _VERSION_SEG.search(path):
                continue
            for (verb, used_path, used_origin), name in used.items():
                # a tool on a sister host (#329) is meant only when the skipped entry names that host
                on_host = not used_origin or urlsplit(used_origin).netloc in skip["target"].lower()
                if used_path == path and on_host and (not method or method.group(1).upper() == verb):
                    errors.append(f"{name}: skipped entry {skip['target']!r} names {path}, which {name} still "
                                  f"uses; drop the tool or the skipped entry")
    return errors


def _is_form_recorded(request: dict[str, Any]) -> bool:
    return is_form_body(request.get("content_type"))  # urlencoded or multipart: the loader sends both as form


def _encoding_errors(name: str, req: dict[str, Any], candidates: list[dict[str, Any]]) -> list[str]:
    """C3: `encoding` matches how the recorded requests (same path and method) were sent.

    All form-encoded: the tool must say form. None form-encoded: form was never seen. Mixed or no
    candidates: nothing to hold it to.
    """
    if not candidates:
        return []
    form = [_is_form_recorded(r) for r in candidates]
    if all(form) and req.get("encoding", "json") != "form":
        return [f"{name}: encoding must be form: the recorded request is form-encoded"]
    if not any(form) and req.get("encoding") == "form":
        return [f"{name}: encoding form not observed"]
    return []


def _form_body_errors(name: str, req: dict[str, Any]) -> list[str]:
    """C3: a form-encoded body is one level of name=value pairs, so no nested objects or arrays."""
    if req.get("encoding") != "form" or "body" not in req:
        return []
    body = req["body"]
    flat = isinstance(body, dict) and all(
        isinstance(v, (str, int, float, bool)) for v in body.values())
    return [] if flat else [f"{name}: encoding form needs a flat body"]


# Whole words (split on non-letters) that mark visitor-written text. Small on purpose; add a word
# when a site needs it. "preview" or "reviewer" are different words and do not match.
_VISITOR_WORDS = frozenset({"review", "reviews", "comment", "comments", "feedback", "testimonial", "testimonials"})


def _has_visitor_word(text: str) -> bool:
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).lower()  # reviewText -> review text
    return any(w in _VISITOR_WORDS for w in re.split(r"[^a-z]+", words))


# A JSON string followed by a colon is a key. Strings are read left to right, so quotes escaped
# inside a value cannot start a false one. Used for a sample cut at 2000 characters, which does not parse.
_JSON_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"(\s*:)?')


def _sample_keys(sample: str):
    try:
        yield from _json_keys(json.loads(sample or "null"))
    except ValueError:
        yield from (m[1] for m in _JSON_STRING.finditer(sample) if m[2])


def _json_keys(value: Any):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _json_keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _json_keys(v)


def _untrusted_hint_errors(name: str, tool: dict[str, Any], candidates: list[dict[str, Any]]) -> list[str]:
    """INJ-04: a GET on a review/comment path, or a recorded JSON answer with such a key, needs the hint."""
    if tool["annotations"].get("untrustedContentHint") is True:
        return []
    for r in candidates:
        why = "its path names reviews or comments" if r["method"] == "GET" and _has_visitor_word(r["path_template"]) else None
        if not why:
            if any(_has_visitor_word(k) for k in _sample_keys(r.get("response_sample") or "")):
                why = "its response has a review or comment key"
        if why:
            return [f"{name}: {why} (text written by visitors); set annotations.untrustedContentHint true"]
    return []


# #613: key words of a status or count field (ticketshop's seatsSold, seatsSoldLimit). Whole words, so
# "soldier" or "stocking" do not match. Small on purpose; add a word when a site needs it.
_STATUS_WORDS = frozenset({"sold", "soldout", "stock", "instock", "available", "availability",
                           "remaining", "capacity"})


def _is_status(key: str) -> bool:
    return any(w in _STATUS_WORDS for w in _key_words(key))


def _shape_keys(shape: Any):
    for s in branches(shape):
        for key, inner in (s.get("properties") or {}).items():
            yield key
            yield from _shape_keys(inner)
        yield from _shape_keys(s.get("items"))


def _status_field_errors(name: str, tool: dict[str, Any], req: dict[str, Any],
                         candidates: list[dict[str, Any]], shapes: list[dict[str, Any]]) -> list[str]:
    """A GET whose recorded answer has status or count keys names at least one of them in its description,
    so the calling agent knows how to read them ("sold out when seatsSold >= seatsSoldLimit"). With `output` (#4)
    it returns at least one of them (also of those after the cut of the sample: `shapes`), and names the new name."""
    if req["method"] != "GET":
        return []
    keys = list(dict.fromkeys(k for r in candidates for k in _sample_keys(r.get("response_sample") or "") if _is_status(k)))
    if output := tool["action"].get("output"):
        dropped = list(dict.fromkeys(keys + [k for s in shapes for k in _shape_keys(s) if _is_status(k)]))
        # by the site's own key, never by the new name: "available" may be the new name of a title
        keys = [new for new, path in output["fields"].items() if _is_status(path.rsplit(".", 1)[-1])]
        picked = [at for s in shapes for item, _ in item_shapes(s, output) for path in output["fields"].values()
                  if (at := shape_at(item, path))]
        keys = list(dict.fromkeys(keys + [k for at in picked for k in _shape_keys(at) if _is_status(k)]))
        if dropped and not keys:
            return [f"{name}: its answer has status or count fields ({', '.join(dropped[:6])}); add one to output.fields"]
    # A whole name only, so "unavailable" does not name the key "available".
    if not keys or any(re.search(rf"(?<![\w]){re.escape(k)}(?![\w])", tool["description"], re.I) for k in keys):
        return []
    return [f"{name}: its answer has status or count fields ({', '.join(keys[:6])}); name them in the "
            "description and say how to read them, for example \"a show is sold out when seatsSold >= seatsSoldLimit\""]


# The loader's JWT shape (webmcp-forge-loader.js, #124): base64url JSON and a dot, so a cut one counts too.
_JWT = re.compile(r"(?<![\w-])eyJ[\w-]{5,}\.[\w-]{5,}")


def _secret_leaf(key: str, value: Any, public_keys: frozenset[str] = frozenset()) -> str | None:
    """Why one answer leaf (its object key and value) is a secret, or None. `public_keys`: the keys the owner says
    hold no secret (`public_answer_keys` of the read_posts entry of this request), so a value the scanner hid
    under one of them (a chain-store site's compare rows `{"key": "screen"}`) does not count; a secret word or a JWT does."""
    words = set(_key_words(key)) - {""}
    if words & _PAGING_WORDS and words - _PAGING_WORDS == {"token"}:
        return None  # a page token (nextPageToken, page_token) is for paging, even when the scanner hid it
    # A whole value the scanner hid; a hidden part of a text is not (golden checkout_url
    # /order/checkout?cart_token=REDACTED is the visitor's own cart link).
    if isinstance(value, str) and ((value == "REDACTED" and key not in public_keys) or _JWT.search(value)):
        return f"a {'value the scanner hid' if value == 'REDACTED' else 'JWT'} in {key or 'the answer'}"
    if words & _SECRET_WORDS or ("session" in words and isinstance(value, str)):
        return f"the field {key}"
    return None


def _cut_leaves(sample: str):
    """(key, value) of a sample that does not parse (cut at 2000 characters, or not JSON): a key with
    the string right after it as its value (None when its value is not a string), and every other
    string as a value with no key; a text with no JSON string at all is one value."""
    found = list(_JSON_STRING.finditer(sample))
    if not found:
        yield "", sample
    for i, m in enumerate(found):
        if m[2]:
            after = found[i + 1] if i + 1 < len(found) else None
            joined = after is not None and not after[2] and sample[m.end():after.start()].strip() == ""
            # A text value cut before its closing quote is still a text ("session": "REDACT).
            cut_text = not joined and sample[m.end():].lstrip().startswith('"')
            yield m[1], after[1] if joined else ("" if cut_text else None)
        elif not (i and found[i - 1][2] and sample[found[i - 1].end():m.start()].strip() == ""):
            yield "", m[1]


def _answer_leaves(value: Any, key: str = ""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield str(k), v
            yield from _answer_leaves(v, str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _answer_leaves(v, key)
    else:
        yield key, value


def _public_answer_keys(req: dict[str, Any], site_map: dict[str, Any]) -> frozenset[str]:
    """The `public_answer_keys` of each owner read_posts entry this request matches (read_post_call)."""
    posts, site_url = site_read_posts(site_map)
    good = lambda keys: isinstance(keys, list) and all(isinstance(k, str) for k in keys)  # noqa: E731  fail closed
    return frozenset(k for e in posts if isinstance(e, dict) and good(e.get("public_answer_keys"))
                     and read_post_call(req, (e,), site_url) for k in e["public_answer_keys"])


def _secret_answer_errors(name: str, req: dict[str, Any], candidates: list[dict[str, Any]],
                          public_keys: frozenset[str] = frozenset()) -> list[str]:
    """#610: an agent must never get a login token, a session id or a secret, so a tool whose
    recorded answer holds one is refused (on any recorded request of its method and path)."""
    for r in candidates:
        sample = r.get("response_sample") or ""
        try:
            leaves = list(_answer_leaves(json.loads(sample or "null")))
        except ValueError:
            leaves = list(_cut_leaves(sample))
        why = next((w for k, v in leaves if (w := _secret_leaf(k, v, public_keys))), None)
        if why:
            return [f"{name}: its recorded answer ({r['id']}) holds a login token or a secret ({why}); an agent must "
                    f"never get a token, session id or secret: make no tool for {req['method']} {req['path']}, "
                    f"put it in skipped with that reason"]
    return []


# #662: "the recorded requests of an api_call", in steps. api_call_errors names what is wrong at each step;
# recorded_requests puts them together for the validator, same_data, id_sources and the replay's scan_inputs.
def _route(r: dict[str, Any], path: str, families: dict[str, str]) -> str:
    """A family member is read with the family's route where the route is compared or the inputs are made;
    every other check reads the request as recorded (#372). `path` is the tool's `_norm(path, False)`."""
    if _norm(r["path_template"], False) == path:
        return r["path_template"]
    # else a family member, or a literal match (_path_requests): read with the path as sent
    return families.get(r["id"]) or urlsplit(r.get("url") or "").path


def _path_requests(req: dict[str, Any], site_map: dict[str, Any], families: dict[str, str]) -> list[dict[str, Any]]:
    """Every recorded request whose route, or its family's route, is the tool's path (any file ending, any host)."""
    path = _norm(req["path"], False)
    literal = split_target(req["path"])[1].split("?", 1)[0]   # the literal path of a listed read POST (read_post_paths.py)
    return [r for r in site_map.get("requests") or []
            if path in (_norm(r["path_template"], False), _norm(families.get(r["id"], r["path_template"]), False))
            or urlsplit(r.get("url") or "").path == literal]


def _is_off(r: dict[str, Any], req: dict[str, Any], site: str) -> bool:
    """Not an answer of the tool's server: a full URL (#329) names its own host, a path is the site's (#160)."""
    target = split_target(req["path"])[0]
    url = r.get("url") or ""
    return url_origin(url) != target if target else _off_site(url, site)


def _same_ending(same_path: list[dict[str, Any]], req: dict[str, Any], families: dict[str, str]) -> list[dict[str, Any]]:
    """The routes with the tool's very file ending (#164), or a slug route ({id}-{slug}.html)."""
    path = _norm(req["path"], False)
    return [r for r in same_path if _norm(_route(r, path, families)) == _norm(req["path"])
            or _has_slug_segment(_route(r, path, families))]


def _same_call(route: str, tool_path: str) -> bool:
    """Segment by segment: for a slug segment ({id}-{slug}.html) the tool's segment is one whole input (it holds
    the ending too) or ends with the same text after its last placeholder (.html); any other is equal under _norm."""
    segs, t_segs = split_target(tool_path)[1].split("/"), route.split("?", 1)[0].split("/")
    return len(segs) == len(t_segs) and all(
        (bool(_WHOLE_PLACEHOLDER.match(seg)) or seg.rsplit("}", 1)[-1] == t.rsplit("}", 1)[-1]) if _has_slug_segment(t)
        else _norm_path(seg) == _norm_path(t)
        for seg, t in zip(segs, t_segs))


def _wire(value: Any) -> str | None:
    """A fixed query value as the loader sends it (true, 1.5, 2), or None when it is an input."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, int) or (isinstance(value, str) and "{{" not in value):
        return str(value)
    return None


def recorded_requests(req: dict[str, Any], site_map: dict[str, Any], families: dict[str, str] | None = None,
                      site: str | None = None, exact_call: bool = False) -> list[dict[str, Any]]:
    """#662: the recorded requests of an api_call's `request`: its method, its path or its family's path (#372),
    its server (#160, #329) and its file ending (#164). `families` and `site` (site_host of the scan's target)
    are read from the site map when not given. A literal body `action` keeps only the requests whose own form body
    action is the same or not known (units.body_action).

    The validator's checks read them as they are: when no route has the tool's file ending, every route of the
    path stays (_ending_errors refuses the path, and the other checks still say what they see), and a fixed
    query value does not count (a value the model chose cannot hide a request from a check). `exact_call` gives
    the saved answers of this very call (same_data, id_sources, the replay): only its own file ending, and only
    the requests with its fixed query values."""
    if families is None:
        families = {rid: family for rid, (family, _) in request_families(site_map).items()}
    if site is None:
        site = site_host((site_map.get("scan") or {}).get("target_url") or "")
    same_path = [r for r in _path_requests(req, site_map, families) if not _is_off(r, req, site)]
    with_ending = _same_ending(same_path, req, families)
    if exact_call:   # a slug route ({id}-{slug}.html) is this call only with the same ending (/p/{{id}}.json is not)
        path = _norm(req["path"], False)
        with_ending = [r for r in with_ending if _same_call(_route(r, path, families), req["path"])]
    found = [r for r in (with_ending if exact_call else with_ending or same_path) if r["method"] == req["method"]]
    # A literal form body action picks the handler (admin-ajax.php): a request proven to have another action is
    # another endpoint (units.body_action); one whose action is not known (cut, redacted, none) stays.
    body = req.get("body")
    pinned = body.get("action") if isinstance(body, dict) and isinstance(body.get("action"), str) else None
    if pinned and not _PLACEHOLDER.search(pinned):
        found = [r for r in found if body_action(r) in (None, pinned)]
    if not exact_call:
        return found
    # the loader leaves an empty value out of the URL (webmcp-forge-loader.js), so it picks no call
    fixed = {k: w for k, v in (req.get("query") or {}).items() if (w := _wire(v))}
    return [r for r in found
            if all(v in parse_qs(urlsplit(r.get("url") or "").query, keep_blank_values=True).get(k, [])
                   for k, v in fixed.items())]


def answer_shapes(req: dict[str, Any], site_map: dict[str, Any], families: dict[str, str]) -> list[dict[str, Any]]:
    """The recorded shape (`inferred_schema.response`) of each 2xx answer of this very call."""
    by_id = {r["id"]: r for r in site_map.get("requests") or []}
    shapes = []
    for r in recorded_requests(req, site_map, families, exact_call=True):
        full = by_id.get(r.get("sample_of"), r)   # a shortened copy keeps its shape in the record it names
        response = (full.get("inferred_schema") or {}).get("response")
        if isinstance(r.get("status"), int) and 200 <= r["status"] < 300 and response:
            shapes.append(response)
    return shapes


_PATH_INPUT = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def _same_places(mine: Any, coded: Any) -> list[tuple[str, str]]:
    """(the tool's input, the input that code gave the same key) at each key of a query or a body (#3)."""
    if isinstance(mine, dict) and isinstance(coded, dict):
        return [pair for key in mine if key in coded for pair in _same_places(mine[key], coded[key])]
    if isinstance(mine, list) and isinstance(coded, list):
        return [pair for a, b in zip(mine, coded) for pair in _same_places(a, b)]
    if isinstance(mine, str) and isinstance(coded, str) and (a := _WHOLE_PLACEHOLDER.match(mine)) and (b := _WHOLE_PLACEHOLDER.match(coded)):
        return [(a[1], b[1])]
    return []


def input_errors(base: dict[str, Any], schema: dict[str, Any], req: dict[str, Any], base_path: str,
                 template: dict[str, Any] | None = None) -> list[str]:
    """structural_errors, with each path input compared to the input that code gave the same place of the path (#3), so
    a clearer name (show_id for kx_id) is the same input. The other inputs are compared by name; an input that is in the
    path and also in the query or the body is compared at both. Code calls a recorded key body_room_id when the path took
    room_id; a tool whose path has another name keeps the recorded key. With `template` (code's own request) an input of
    the query or the body can get a clearer name too (category for cat): it is compared at each of its keys."""
    known, props = base["properties"], schema.get("properties") or {}
    errors: list[str] = []
    renamed: set[str] = set()
    if template:
        for key, place in _same_places([req.get("query"), req.get("body")], [template.get("query"), template.get("body")]):
            if key in props and key not in known and place in known and place not in props:
                renamed.add(key)
                errors += structural_errors({"properties": {key: known[place]}}, {"properties": {key: props[key]}})
    mine, coded = _PATH_INPUT.findall(req["path"]), _PATH_INPUT.findall(base_path)
    if len(mine) != len(coded):
        return errors + structural_errors(base, {"properties": {k: v for k, v in props.items() if k not in renamed}})
    for key, place in zip(mine, coded):
        if key in props:
            errors += structural_errors({"properties": {key: known[place]} if place in known else {}}, {"properties": {key: props[key]}})
    others = {k: v for k, v in known.items() if k not in coded}
    others |= {k: others[named] for k in props if k in coded and k not in mine
               for named in (f"body_{k}", f"query_{k}") if named in others}
    elsewhere = _PATH_INPUT.findall(json.dumps([req.get("query"), req.get("body")]))
    errors += structural_errors({"properties": others},
                                {"properties": {k: v for k, v in props.items()
                                                if k not in renamed and (k not in mine or (k in elsewhere and k in others))}})
    return list(dict.fromkeys(errors))


_CLEAR_WITHOUT_VOWEL = {"tv", "pdf", "db", "sms", "dvd", "gr", "html", "css", "gps", "sqft", "rgb", "vpn", "pwd", "ssn"}   # gr: grid
_CODE_NAMES = {"cat": "category", "val": "the value it holds", "spam": "marketing_consent", "param": "what it chooses", "arg": "what it chooses"}


def input_name_errors(name: str, props: dict[str, Any], path: str = "") -> list[str]:
    """#3: an input has the site's own code for a name (`lcbnPhone`, `spam` for a consent box, `extra[]`). The id inputs of a
    path have their own rule (id_name_errors)."""
    errors = []
    for key in props:
        if key in _PATH_INPUT.findall(path):
            continue
        code = next((w for w in _key_words(key) if len(w) > 2 and w.isalpha() and w not in _CLEAR_WITHOUT_VOWEL
                     and not re.search("[aeiouy]", w)), None)
        if key.lower() in _CODE_NAMES or code or not re.fullmatch(r"[\w-]+", key) or (len(key) == 1 and key.isalpha()):
            errors.append(f"{name}: the input {key} has a code of the site for a name: rename it to say what a person gives "
                          f"(such as {_CODE_NAMES.get(key.lower(), 'phone, search_words')}), in input_schema, in its {{{{placeholder}}}} or its "
                          "key of action.fields, and in the approval texts; the key that the site gets stays")
    return errors


def id_name_errors(name: str, req: dict[str, Any]) -> list[str]:
    """#3: a path such as /api/v2/shows/KX/{id} gives the input a code for a name (kx_id). A word with no vowel is a code."""
    return [f"{name}: the input {key} has a code of the site for a name: rename it to say what it identifies, such as show_id"
            for key in _PATH_INPUT.findall(req["path"])
            if (code := re.fullmatch(r"([a-z]+)_id\d*|([a-z]{2,})id\d*", key.lower()))
            and (word := code.group(1) or code.group(2)) not in _CLEAR_WITHOUT_VOWEL and not re.search("[aeiouy]", word)]


_SITE_STATUS_WORDS = {"status", "health", "healthcheck", "healthz", "heartbeat", "ping", "maintenance", "uptime"}
_STATUS_FILLERS = {"api", "check", "site", "system", "server", "app", "service", "get", "is", "rest"}


def site_status_errors(name: str, req: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """#3: a read that only says if the site is up. The visitor is on the site, and the answer can be wrong
    ("under maintenance" on a site that works). /api/orders/status reads an order, so it stays."""
    words = {w for w in _key_words(req["path"]) if w and not re.fullmatch(r"v\d+", w)}
    if props or req["method"] != "GET" or not words & _SITE_STATUS_WORDS or words - _SITE_STATUS_WORDS - _STATUS_FILLERS:
        return []
    return [f"{name}: it only says if the site is up, which does not help a visitor and can mislead: remove the tool and "
            f"name GET {req['path']} in skipped"]


def api_call_errors(c: Draft, tool: dict[str, Any], ev: dict[str, Any], props: dict[str, Any],
                    shape_ok: bool) -> list[str]:
    """3. An api_call: its path, method, keys, host, body and query trace to recorded requests."""
    name = tool["name"]
    action = tool["action"]
    site_map = c.site_map
    bundle_paths = c.bundle_paths
    families = c.families
    recorded_paths = c.recorded_paths
    limits_by_field = c.limits_by_field
    csrf_observed = c.csrf_observed
    review_notes = c.review_notes
    expected_origin = c.expected_origin
    site = c.site
    errors: list[str] = []
    req = action["request"]
    candidates: list[dict[str, Any]] = []
    # The path is compared without its "?...", and the query checks read only
    # request.query, so a query in the path would be sent unchecked.
    if "?" in req["path"] or "#" in req["path"]:
        errors.append(f"{name}: path contains a query or fragment; put query keys in request.query")
    path = _norm(req["path"], False)
    if path not in recorded_paths and path not in bundle_paths:
        errors.append(f"{name}: path {req['path']} not observed")
    else:
        # A path string found in JavaScript says nothing about its method, body or inputs.
        if path not in recorded_paths and not any(
                _explains_bundle_endpoint(name, req["path"], note) for note in review_notes):
            errors.append(f"{name}: endpoint only seen in JavaScript; needs a review note")
        same_path = _path_requests(req, site_map, families)
        # Only requests the site itself answered count from here on: a method, a body key
        # or an input recorded on another server says nothing about the site (#160).
        off = [r for r in same_path if _is_off(r, req, site)]
        if same_path and len(off) == len(same_path):
            hosts = sorted({url_origin(r.get("url") or "") for r in off})
            errors.append(f"{name}: path {req['path']} was recorded only on another server "
                          f"({', '.join(hosts)}), but a tool's request goes to the site "
                          f"({split_target(req['path'])[0] or expected_origin}); skip it with a reason instead")
        same_path = [r for r in same_path if r not in off]  # all off: the rest would compare against Yotpo
        errors += _ending_errors(name, req["path"], [_route(r, path, families) for r in same_path])
        same_path = _same_ending(same_path, req, families) or same_path  # none with it: refused above
        if same_path and not any(r["method"] == req["method"] for r in same_path):
            errors.append(f"{name}: method {req['method']} not observed for {req['path']}")
        # Compared against every recorded request for this endpoint, not only the ones the
        # model chose to cite, so leaving a request out of the evidence cannot disable it.
        candidates = recorded_requests(req, site_map, families, site)
        if candidates and shape_ok:
            merged: dict[str, Any] = {"properties": {}}
            for cand in candidates:
                base, template = base_tool({**cand, "path_template": _route(cand, path, families)})
                for key, prop in base["properties"].items():
                    # A word among the values makes a path input a string, in any order (#372).
                    if merged["properties"].get(key, {}).get("type") != "string":
                        merged["properties"][key] = prop
            # A request with no recorded properties (e.g. body schema `{"type": "object"}`)
            # gives nothing to compare against, so it is skipped rather than rejected.
            if merged["properties"]:
                known = ", ".join(merged["properties"])  # #460: say the names, so the repair can use them
                errors += [f"{name}: {e} (its inputs: {known})" if e.endswith("not in recorded request") else f"{name}: {e}"
                           for e in input_errors(merged, tool["input_schema"], req, template["path"], template)]
        errors += _refused_errors(name, req, candidates, site_map)
        if candidates:
            errors += _request_key_errors(name, req, candidates)
        errors += _encoding_errors(name, req, candidates)
        errors += _untrusted_hint_errors(name, tool, candidates)
        errors += _secret_answer_errors(name, req, candidates, _public_answer_keys(req, site_map))
        shapes = answer_shapes(req, site_map, families)
        errors += _status_field_errors(name, tool, req, candidates, shapes)
        errors += output_errors(name, action, shapes,
                                req["method"] == "GET" or read_post_call(req, *site_read_posts(site_map)))
        errors += left_out_list_errors(name, action, shapes, review_notes)
    errors += id_name_errors(name, req)
    errors += site_status_errors(name, req, props)
    errors += _target_host_errors(name, req, expected_origin)
    errors += _pinned_constant_errors(name, req, review_notes)
    errors += _csrf_block_errors(name, req, csrf_observed)
    errors += _form_body_errors(name, req)
    errors += _percent_placeholder_errors(name, action)
    errors += _backslash_errors(name, action)
    errors += _file_errors(name, req, candidates)
    errors += _open_object_errors(name, req, props)
    errors += _api_limit_errors(name, req, ev, site_map, props, limits_by_field)
    return errors


def bridge_call_errors(c: Draft, tool: dict[str, Any]) -> list[str]:
    """9 + 12. A bridge_call needs a review note and never a built-in JavaScript name."""
    name = tool["name"]
    action = tool["action"]
    review_notes = c.review_notes
    errors: list[str] = []
    if not any(_names(name, note) for note in review_notes):
        errors.append(f"{name}: bridge_call needs a review note")
    if action["method"] in INHERITED_NAMES:
        errors.append(f"{name}: bridge method {action['method']} is a built-in JavaScript name")
    return errors
