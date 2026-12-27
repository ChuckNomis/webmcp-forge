"""Shared helpers of the validator: path and route normalising, route limits, placeholders, notes, skips, verbs."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from webmcp_forge_schema.get_verbs import get_verb_risk
from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.sites import split_target
from webmcp_forge_schema.templating import FILE_ENDING, path_template
from webmcp_forge_schema.units import site_host

from .css import _selector_keys, selector_key


# Names every JavaScript object inherits; a bridge method must never resolve to one of these.
INHERITED_NAMES = frozenset({
    "constructor", "__proto__", "__defineGetter__", "__defineSetter__", "__lookupGetter__",
    "__lookupSetter__", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toString",
    "toLocaleString", "valueOf",
})

_CARD_TOKENS = ("cardnumber", "cardnum", "cardno", "creditcard", "ccnum", "cvv", "cvc", "csc",
                "securitycode", "expiry", "expiration", "expdate", "expmonth", "expyear")
_CARD_EXACT = ("pan", "ccexp")
# Same rule as the loader's PLACEHOLDER (`/\{\{(\w+)\}\}/g`): anything else inside {{ }} is never filled in.
_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
_ANY_BRACES = re.compile(r"\{\{[^}]*\}\}")
# A route template's single-brace token ({id}, {slug}). The loader never fills it in.
_ROUTE_TOKEN = re.compile(r"\{[A-Za-z_]\w*\}")
_SAFE_RELATIVE = re.compile(r"^/(?![/\\])[^\s\\]*$")
_NAME_CHARS = r"A-Za-z0-9_"


# The start of every review note that code wrote (select_options.py), not the model. Such a note
# says what code changed; it never stands for a decision a reviewer must see, so no rule counts it.
CODE_NOTE = "code: "


def _names(name: str, note: str) -> bool:
    """True when `note` mentions `name` as a whole word (get_room does not match get_rooms).

    A `VALIDATION: ...` note (the validator's own error, as older drafts stored it) and a note code
    wrote (it starts with CODE_NOTE) never count: every rule that a review note naming the tool
    satisfies asks for a note the model wrote, so a person reads a decision someone made.
    """
    if note.startswith(("VALIDATION:", CODE_NOTE)):
        return False
    return re.search(rf"(?<![{_NAME_CHARS}]){re.escape(name)}(?![{_NAME_CHARS}])", note) is not None


CODE_FORM_SKIP = "(added by code, #242)"   # the end of the reason of a skip leftovers.py adds for a form unit
CODE_RULE_SKIP = "(a code rule, #352)"     # the end of a skip reason account_skips.py and page_furniture.py add


def _skip_texts(result: dict[str, Any], code_forms: bool = False) -> list[str]:
    """Each `skipped` entry as one text (target and reason), for the rules a skip can satisfy. An
    entry code added (its reason starts with CODE_NOTE: auth_skips.py) is left out, as code notes
    are in _names: nobody decided it, so it never stands for the skip a unit, a flow or a page needs,
    even when its words happen to name one. A form skip leftovers.py added after the last repair round
    (its reason ends with CODE_FORM_SKIP, #242) counts only with `code_forms` (a form unit's coverage),
    and only its target, the form ids it was made for. A skip account_skips.py added for a tool code
    refuses (its reason ends with CODE_RULE_SKIP, #352) always counts, by its target only: code's rule
    is the decision."""
    return [s["target"] if s["reason"].endswith((CODE_FORM_SKIP, CODE_RULE_SKIP)) else f"{s['target']} {s['reason']}"
            for s in result["skipped"]
            if (not s["reason"].startswith(CODE_NOTE) or s["reason"].endswith(CODE_RULE_SKIP))
            and (code_forms or not s["reason"].endswith(CODE_FORM_SKIP))]


_NORMALISE = re.compile(r"\{\{[^}]*\}\}|\{[A-Za-z_]\w*\}")
# A recorded route segment that is one id plus a file ending ({id}.js, from path_template).
_ID_ENDING = re.compile(r"^\{id\d*\}(" + FILE_ENDING + ")$")
_ID_ONLY = re.compile(r"^\{id\d*\}$")
# A tool's path segment that is one input plus a file ending ({{productsid}}.js).
_INPUT_ENDING = re.compile(r"^(\{\{\w+\}\})(" + FILE_ENDING + ")$")


def _norm_path(path: str, keep_ending: bool = True) -> str:
    """A path segment that holds any placeholder or template token becomes one {}.

    So the route /p/{id}-{slug}.html and the path base_tool writes for it, /p/{{p_slug}} (one
    input holds the whole segment), compare equal. A segment that is one id (or one input) plus a
    file ending keeps its ending ({}.js, #164): /products/{id}.js is JSON and /products/{id} is the
    HTML page. `keep_ending=False` drops it, for the api_call path check that names the misfit
    itself (_ending_errors). A full URL (a tool on a sister host, #329) is read as its path.
    """
    path = split_target(path)[1]

    def seg_norm(seg: str) -> str:
        m = _ID_ENDING.match(seg) or _INPUT_ENDING.match(seg)
        if m and keep_ending:
            return "{}" + m.group(m.lastindex)
        return "{}" if _NORMALISE.search(seg) else seg
    return "/".join(seg_norm(seg) for seg in path.split("/"))


def _has_slug_segment(template: str) -> bool:
    """A recorded route with a segment like {id}-{slug}.html: its tool path has no fixed ending."""
    return any(_NORMALISE.search(seg) and not (_ID_ONLY.match(seg) or _ID_ENDING.match(seg))
               for seg in template.split("/"))


def _loose(key: str) -> str:
    """An already normalised key without the ending of an id segment ({}.js -> {}). Safety checks
    compare with it too (#164): a slug route /p/{id}-{slug}.html is {} and the tool path
    /p/{{x}}.html is {}.html, so when unsure they count as the same endpoint."""
    return re.sub(r"\{\}(?:" + FILE_ENDING + r")(?=/|$)", "{}", key)


def _norm(path: str, keep_ending: bool = True) -> str:
    """Normalise placeholders and {id}-style template segments to {}."""
    return _norm_path(path.split("?", 1)[0], keep_ending)


def _same_route(template: str, path: str) -> bool:
    """A recorded route and a tool path name one endpoint (#207). Equal under `_norm`, or a segment
    where the recorded route has a slug ({id}-{slug}.html) and the tool path has any input
    (/p/{{p_slug}}.html, a {{input}}; two recorded routes never match this way): `_norm` writes them as `{}` and `{}.html`. Used where a false match would
    hide a missing tool (coverage, form-request match); the safety checks use `_loose` instead."""
    if _norm(template) == _norm(path):
        return True
    t, p = template.split("?", 1)[0].split("/"), split_target(path)[1].split("?", 1)[0].split("/")
    return len(t) == len(p) and all(_norm_path(a) == _norm_path(b) or (_has_slug_segment(a) and bool(_PLACEHOLDER.search(b)))
                                    for a, b in zip(t, p))


def _norm_route(route: str) -> str:
    """For available_on: each {name} or {{name}} becomes {}; the fixed text around it stays.

    So /p/{id}-{slug}.html and /p/{{pid}}-{{slug}}.html are equal, but /p/{id}-x.json is not.
    A trailing slash is ignored; case is not.
    """
    return _NORMALISE.sub("{}", route).rstrip("/") or "/"


def _template_literal_ids(nav: str) -> str:
    """`/product/12?x=1` -> `/product/{id}?x=1`: only the path is templated (path_template).

    Each segment is templated on its own, so nothing is read as a host and a `#...` stays put.
    """
    path, mark, rest = nav.partition("?")
    segs = [path_template("/" + seg)[1:] if seg and "#" not in seg else seg for seg in path.split("/")]
    return "/".join(segs) + mark + rest


def _norm_with_query(text: str) -> str:
    path, mark, query = text.partition("?")
    return _norm_path(path) + mark + _NORMALISE.sub("{}", query)


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _property_names(schema: Any):
    """Every property name anywhere in a JSON schema (oneOf, items, $defs, ... all included)."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                yield from (str(n) for n in value)
            yield from _property_names(value)
    elif isinstance(schema, list):
        for item in schema:
            yield from _property_names(item)


def _get_verb(text: str) -> str | None:
    """The shared state-changing-GET rule (`get_verb_risk`) on one path or query part, with its
    {{placeholders}} blanked out and URL-decoded."""
    return get_verb_risk(unquote(_ANY_BRACES.sub(" ", text)))


def _query_texts(value: Any) -> list[str]:
    """The text of one query value: every string inside it, or a number or boolean as written."""
    if isinstance(value, (dict, list, str)):
        return list(_strings(value))
    return [] if value is None else [json.dumps(value)]


# Query keys whose VALUE says what a GET does (`?action=delete`). Any other value is data
# (`?q=delete` searches for the word), so only its key is judged.
_ACTION_QUERY_KEYS = frozenset({"action", "act", "op", "operation", "cmd", "command", "do", "method",
                                "task", "mode", "verb", "step"})


def _query_verbs(query: dict[str, Any]) -> list[str | None]:
    """The state-changing-GET verbs a query says: every key, and the value of an action-like key."""
    verbs: list[str | None] = []
    for key, value in query.items():
        verbs.append(_get_verb(str(key)))
        if str(key).casefold() in _ACTION_QUERY_KEYS:
            verbs += [_get_verb(text) for text in _query_texts(value)]
    return verbs


def _is_card_name(name: str) -> bool:
    key = name.lower().replace("_", "").replace("-", "").replace(" ", "")
    return key in _CARD_EXACT or any(tok in key for tok in _CARD_TOKENS)


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _off_site(url: str, site: str) -> bool:
    """`url` went to another server than the site (`site` = site_host of the site's origin). A URL
    with no host (a path) is on the site. The loader sends an api_call to the site's own origin, so
    a request recorded only on another server cannot become a tool (#160)."""
    host = site_host(url)
    return bool(host) and host != site


def _routes_overlap(a: str, b: str) -> bool:
    """True when some URL could match both routes: same number of segments, and each pair of
    segments is equal or has a {placeholder} on either side (so /profile/{id} overlaps /profile/privacy)."""
    sa, sb = _norm_route(a).split("/"), _norm_route(b).split("/")
    return len(sa) == len(sb) and all(x == y or "{" in x or "{" in y for x, y in zip(sa, sb))


def _same_element(selector: str, other: str | None) -> bool:
    """True when `selector` can only mean the element `other` (a CSS selector of the site map) means:
    the same selector_key, or `other` with a tag name added (`input[name=x]` for `[name=x]`)."""
    if not other or not is_pure_css(other):
        return False
    key, loose = _selector_keys(selector)
    return selector_key(other) in (key, loose)


_PERCENT = re.compile(r"%[0-9A-Fa-f]{2}")


def literal_path(path: str) -> str:
    """A URL path as written: every escape stays (`%2F` is not `/`, `/jobs/c` is not `/jobs/c/`); only
    the hex digits of each `%XX` are made upper case, so `%d7%91` and `%D7%91` are one spelling."""
    return _PERCENT.sub(lambda m: m.group().upper(), path or "/")


def sorted_query(query: str) -> str:
    """A query with its keys in any order (`a=1&b=2` is `b=2&a=1`), but the values of a repeated key
    in their own order (`op=a&op=b` is not `op=b&op=a`: a server may read the first or the last)."""
    return urlencode(sorted(parse_qsl(query, keep_blank_values=True), key=lambda kv: kv[0]))


def _is_card_field(fld: dict[str, Any]) -> bool:
    """A field where a person types card data: the scanner marked it `sensitive` (by name, label,
    placeholder or a `cc-` autocomplete), or its name or label says so."""
    return bool(fld.get("sensitive")) or _is_card_name(fld["name"]) or _is_card_name(fld.get("label") or "")


def _route_pattern(route: str) -> re.Pattern[str]:
    """A route as it may be written in a skip: `/api/reviews/{id}/report` also matches
    `/api/reviews/{{id}}/report` or `/api/reviews/7/report`, but not a longer path around it
    (`/legacy/api/...`, `/api/reviews/7/report/x`, `/api/reviews/7.json/report`). A full stop that
    ends the sentence is fine."""
    parts = [re.escape(p) for p in re.split(r"\{[^}]*\}", route)]
    return re.compile(r"(?<![\w/.{}-])" + r"[^\s/.]+".join(parts) + r"(?![\w/{}-])(?!\.\S)", re.IGNORECASE)


_READ_OPS = ("extract", "wait_for", "navigate")


# The loader's route matcher limits (routeMatches): beyond them a route never matches.
_ROUTE_PLACEHOLDER = re.compile(r"\{\{[^{}/]+\}\}|\{[^{}/]+\}")
_MAX_ROUTE_CHARS = 2048
_MAX_ROUTE_SEGMENTS = 32
_MAX_SEGMENT_PLACEHOLDERS = 4


def _route_too_complex(route: str) -> bool:
    segs = route.split("/")
    if len(segs) > 2 and segs[-1] == "":  # one trailing slash is ignored, as in the loader
        segs.pop()
    # the loader counts a JavaScript string's length: UTF-16 code units, so an emoji is 2
    return (len(route.encode("utf-16-le", "surrogatepass")) // 2 > _MAX_ROUTE_CHARS or len(segs) - 1 > _MAX_ROUTE_SEGMENTS
            or any(len(_ROUTE_PLACEHOLDER.findall(seg)) > _MAX_SEGMENT_PLACEHOLDERS for seg in segs))


def _is_family_route(route: str, known_exact_routes: set[str]) -> bool:
    """A route with a {placeholder} that is not a template the scan made itself (/jobs/{slug}/ over
    the literal job pages): it also covers pages nobody saw."""
    return "{" in route and _norm_route(route) not in known_exact_routes


def _raw_route_error(name: str, route: str) -> str | None:
    """An available_on route as the loader reads it (segments, placeholderAt), before any
    normalising: only one trailing slash is ignored, so /jobs/{slug}// or /jobs//{slug} matches no
    page, and an empty placeholder ({} or {{}}) is plain text. This holds for every route, also one
    whose normalised form is a template the scan made (/reservation/{id}// is /reservation/{id}
    normalised, yet the loader matches no reservation page with it). None when it is clean."""
    raw = route.split("/")
    if len(raw) > 2 and raw[-1] == "":
        raw.pop()
    if raw != ["", ""] and "" in raw[1:]:  # ["", ""] is "/", the home page
        return (f"{name}: available_on {route} has an empty segment or more than one trailing slash, so the loader "
                "would match no page with it; write it like /jobs/{slug}/")
    if re.search(r"\{\{\}\}|\{\}", route):
        return (f"{name}: available_on {route} has an empty placeholder, which the loader reads as plain text; "
                "give it a name: /jobs/{slug}/")
    return None


def _family_route_error(name: str, route: str, page_routes: list[str]) -> str | None:
    """An available_on route not observed as written may still name a family of item pages:
    /jobs/{slug}/ over /jobs/<slug-a>/ and /jobs/<slug-b>/. None when it does; else the error.

    Exactly one segment varies and it is one whole {placeholder}; every other segment must match a
    page's route as written. At least 2 observed pages (a page's route_template or its URL
    templated today; a navigated_to does not count, nobody looked at that page) must differ in that
    segment, counted decoded so %D7%91 and %d7%91 are one page. Not the first segment: /{slug}
    would match almost every page of the site. The route as written is checked first
    (_raw_route_error)."""
    segs = _norm_route(route).split("/")
    varying = [i for i, s in enumerate(segs) if "{" in s]
    if len(varying) != 1 or segs[varying[0]] != "{}":
        return f"{name}: available_on {route} not observed"
    at = varying[0]
    if at == 1:
        return (f"{name}: available_on {route} has a placeholder in its first segment, so it would match almost "
                "every page; name the pages' own routes, or a family under a fixed first segment (/jobs/{slug})")
    covered: dict[str, str] = {}  # the varying segment, decoded -> the page route that has it
    for r in page_routes:
        rs = _norm_route(r).split("/")
        if (len(rs) == len(segs) and rs[at] and "{" not in rs[at]
                and all(a == b for i, (a, b) in enumerate(zip(rs, segs)) if i != at)):
            covered.setdefault(unquote(rs[at]), r)
    if not covered:
        return f"{name}: available_on {route} not observed"
    if len(covered) < 2:
        return (f"{name}: available_on {route} covers only 1 observed page ({next(iter(covered.values()))}); a "
                "{placeholder} route needs 2 or more observed pages that differ only in that segment: name the "
                "page's own route")
    return None


# #610: key words that name a login token or a secret; "session" only on a text value, so a list
# of show times (`"sessions": [...]`, `"session": {"time": ...}`) is not one.
_SECRET_WORDS = {"token", "secret", "jwt", "password", "passwd", "apikey", "sid"}
_PAGING_WORDS = {"page", "next", "prev", "previous", "cursor", "continuation", "pagination"}


def _key_words(key: str) -> list[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", key)  # JWTToken -> JWT Token
    words = re.split(r"[^a-z0-9]+", spaced.lower())
    return words + ["apikey"] * any(a == "api" and b == "key" for a, b in zip(words, words[1:]))
