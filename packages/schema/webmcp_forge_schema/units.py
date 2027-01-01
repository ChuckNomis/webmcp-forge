"""Units: the distinct things on a scanned site that could each become a tool.

The scanner records every occurrence (the newsletter form on 54 pages is 54 forms). A unit folds
the repeats into one, keeping every id, so the agent can look at each thing once and a coverage
check can ask "did every unit get a tool or a skip?". The site-map itself is never changed.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from .bodies import FORM_MEDIA, is_form_body, media_type
from .get_verbs import get_verb_risk
from .templating import FILE_ENDING, path_template

UnitKind = Literal["request", "form", "js_only", "action"]

_NUMBER = re.compile(r"\d+")
_SPACE = re.compile(r"\s+")
_ENDING = re.compile(f"({FILE_ENDING})$")
# A segment that is only a language code (en, he, pt-br): not a name (as family_routes reads it).
_LANGUAGE_CODE = re.compile(r"[a-z]{2}(?:[-_][a-z]{2})?", re.IGNORECASE)
FAMILY_MIN = 3  # paths in a family (#372)
FAMILY_MIN_NAMED = 2  # paths in a family whose pages name each value (#460)
_PLACEHOLDER = re.compile(r"\{[a-z]+\d*\}")  # {id}, {id2}: path_template numbers them by place


@dataclass
class Unit:
    id: str
    kind: UnitKind
    label: str
    request_ids: list[str] = field(default_factory=list)
    form_ids: list[str] = field(default_factory=list)
    action_ids: list[str] = field(default_factory=list)
    page_ids: list[str] = field(default_factory=list)
    bundle_paths: list[str] = field(default_factory=list)
    # an endpoint family's {id} part, as seen (#372); two parts are "a / b" ({id} / {id2}, #477)
    path_values: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def graphql_ops(request: dict[str, Any]) -> tuple[tuple[str | None, str | None], ...]:
    """The (operation_name, operation_type) of each GraphQL call of a request (#496), () when it is not
    GraphQL: one path (POST /graphql), many operations, so they are part of a request's key (#523)."""
    return tuple((g.get("operation_name"), g.get("operation_type")) for g in request.get("graphql") or ())

    """The operations part of a unit's label, " (query Search, mutation cartLinesAdd)"; "" when not GraphQL; ? is unknown."""
def graphql_label(ops: tuple[tuple[str | None, str | None], ...]) -> str:
    """ " (query Search, mutation cartLinesAdd)" for a unit's label, "" when not GraphQL; ? is unknown."""
    return " (" + ", ".join(f"{t or '?'} {n or '?'}" for n, t in ops) + ")" if ops else ""


_BODY_ACTION = re.compile(r"[\w.-]{1,64}")
SAMPLE_MAX = 2000  # the schema's maxLength of request_body_sample (scanner payloads.SAMPLE_LIMIT)


def body_action(request: dict[str, Any]) -> str | None:
    """The `action` of a form body ("action=shop_compare&ids=4455" -> "shop_compare"), None when there is
    none or more than one. One path, many actions (WordPress /wp-admin/admin-ajax.php: a public read
    and an answer with a secret), so it is part of a request's key, as GraphQL operations are (#523)."""
    sample = request.get("request_body_sample")
    # A sample at the cap may be cut (action=branch_ for branch_cords, a second action past the cut): none.
    if (request.get("graphql") or not is_form_body(request.get("content_type")) or not isinstance(sample, str)
            or len(sample) >= SAMPLE_MAX):
        return None
    values = [v for k, v in parse_qsl(sample, keep_blank_values=True) if k == "action"]  # PHP keys are case-sensitive
    return values[0] if len(values) == 1 and _BODY_ACTION.fullmatch(values[0]) and values[0] != "REDACTED" else None


def body_action_label(action: str | None) -> str:
    """ " (action=shop_compare)" for a unit's label, "" when there is no body action."""
    return f" (action={action})" if action else ""


def unit_route(unit: "Unit") -> str:
    """The path template of a request unit's label ("POST /graphql (query Search)" -> "/graphql")."""
    return unit.label.split(" ", 2)[1]


def form_key(form: dict[str, Any]) -> tuple:
    """Forms of the same shape (kind, method, action, fields, risk) are one thing, wherever they are."""
    return (form["kind_hint"], form["method"], form["native"], form["risk"], form["action"],
            tuple((x["name"], x["type"]) for x in form["fields"]))


def url_origin(url: str) -> str:
    """`scheme://host[:port]` in lower case, or "" when `url` has no host (a path)."""
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.netloc else ""


def form_submit_target(form: dict[str, Any], page_url: str | None = None) -> tuple[str, str, str | None] | None:
    """Where a submit of `form` goes, as (METHOD, origin, route), to tell its submit from other
    requests it sets off (a GET that fills a list when a field changes).

    The action is read against the form's page (`page_url`): relative (`../api/x`) and query-only
    (`?step=2`) actions too. `origin` is "" when neither has a host.

    - None: the form has no `method` (the scanner records only an explicit method attribute) or no
      `action` (a form-less JS group). Its script may send anything, so every request it sets off
      counts as its submit. (The scanner writes a native form's empty or missing action as the
      page's URL, so a native form with a method always has an action.)
    - (METHOD, origin, None): the action is the form's own page, the same origin and the same path
      as written (not the same template: /jobs/12 posting to /jobs/13 is another page). Its script
      may send it elsewhere, so any request with the form's method to that origin counts.
    - (METHOD, origin, route): only that method to that origin on that route (`path_template` of
      the action's path, query dropped).
    """
    method = (form.get("method") or "").strip().upper()
    action = form.get("action")
    if not method or not action:
        return None
    url = urljoin(page_url or "", action)
    origin, path = url_origin(url), urlsplit(url).path or "/"
    if page_url and origin == url_origin(page_url) and path == (urlsplit(page_url).path or "/"):
        return method, origin, None
    return method, origin, path_template(path)


def site_host(url: str) -> str:
    """The host a URL goes to, read loosely enough to say "the same site": lower case, `www.`
    dropped, a default port (:80, :443) dropped, the scheme ignored (an http site that redirects
    to https is the same server). "" when `url` has no host (a path)."""
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    if not host:
        return ""
    host = host[4:] if host.startswith("www.") else host
    try:
        port = parts.port
    except ValueError:  # a port that is not a number (x.com:abc): keep it as written, never crash
        return parts.netloc.lower()
    return f"{host}:{port}" if port not in (None, 80, 443) else host


def same_origin(a: str, b: str) -> bool:
    """Two origins (url_origin) are the same; an unknown one ("") is taken to be the same."""
    return not a or not b or a == b


def is_form_submit(form: dict[str, Any], method: str, route: str, page_url: str | None = None,
                   url: str | None = None) -> bool:
    """A request (`method`, `route` = its path template, `url` = where it went, if known) is a submit
    of `form` (form_submit_target): the same method, the same origin (a request with no URL is
    taken to be on the form's page's origin), and, unless the form posts to its own page, the
    same route."""
    target = form_submit_target(form, page_url)
    if target is None:
        return True
    want_method, want_origin, want_route = target
    sent_origin = url_origin(url or "") or url_origin(page_url or "")
    return (method.upper() == want_method and same_origin(sent_origin, want_origin)
            and (want_route is None or route == want_route))


def method_fits(form: dict[str, Any], method: str) -> bool:
    """`method` (a request's or an api_call's) is the form's declared `method`, any case; any
    method fits a form that declares none."""
    declared = (form.get("method") or "").strip().upper()
    return not declared or (method or "").strip().upper() == declared


def submit_list(form: dict[str, Any], known_ids: set[str] | None = None) -> list[str] | None:
    """The form's `submit_request_ids`, or None when it is not known: absent, or (with `known_ids`,
    the ids of the map's requests) naming a request the map does not have. validate_doc checks the
    shape only, so a list with a dangling id (a broken or hand-edited map) is not trusted at all,
    and not filtered either: the form is read as if it had no list."""
    recorded = form.get("submit_request_ids")
    if recorded is None or (known_ids is not None and not set(recorded) <= known_ids):
        return None
    return recorded


_TYPED = ("text", "email", "tel", "textarea")


def fills_a_list(form: dict[str, Any], request: dict[str, Any], page_url: str | None = None) -> bool:
    """The page asked for a list when a person picked a choice: a contact form with a name and a phone sends only
    `val=27`, a choice of its subject list, to get the branches. Its Send would hold the typed fields too. Never for a form whose own action names
    another address: that address says which request is the Send (is_form_submit)."""
    target = form_submit_target(form, page_url)
    if target is not None and target[2] is not None:
        return False
    if form.get("submitted") or media_type(request.get("content_type")) != FORM_MEDIA[0]:
        return False
    pairs = parse_qsl(request.get("request_body_sample") or "", keep_blank_values=True)
    return (len(pairs) == 1 and pairs[0][1] != "" and any(f.get("type") in _TYPED for f in form["fields"])
            and any(f.get("type") in ("select", "radio") and pairs[0][1] in (f.get("options") or []) for f in form["fields"]))


def is_recorded_submit(form: dict[str, Any], request: dict[str, Any], page_url: str | None = None,
                       known_ids: set[str] | None = None) -> bool:
    """`request` (a site-map request the form set off) is the form's submit.

    When the scanner recorded the form's `submit_request_ids` (the requests that started after it
    clicked the form's submit), that list decides: the request is the submit iff its id is on it,
    for every kind of form (an empty list: the submit was a page load, no request is). A form that
    declares a `method` takes only a listed request of that method (any case): golden's review form
    posts, and the GET that reloads the list after the POST is on the list too, but is not the
    submit. Without the list (an older map, or a form never submitted), or with a list naming a
    request not in `known_ids` (submit_list), the guess of is_form_submit decides, but never for a
    request that only fills a list of the form (fills_a_list)."""
    recorded = submit_list(form, known_ids)
    if recorded is not None:
        return request["id"] in recorded and method_fits(form, request["method"])
    return (not fills_a_list(form, request, page_url)
            and is_form_submit(form, request["method"], request["path_template"], page_url, request.get("url")))


def _text(action: dict[str, Any]) -> str:
    """Lower case, numbers made one token, spaces collapsed: "Details 17" -> "details #"."""
    return _SPACE.sub(" ", _NUMBER.sub("#", (action.get("text") or "").lower())).strip()


def _destination(action: dict[str, Any]) -> str | None:
    nav = (action.get("result") or {}).get("navigated_to")
    return path_template(nav) if nav else None


def action_key(action: dict[str, Any], endpoints: dict[str, str] | None = None) -> tuple:
    """Controls that look and act the same are one thing: role, text (numbers ignored), risk, where
    the click led and which endpoints it called. The selector is left out on purpose: per-item
    buttons ("Add" on 20 dishes, "Details 1..300") differ only in their selector.

    `endpoints` maps a request id to "METHOD /path/template", plus its GraphQL operations (graphql_label)
    and its form body's action (body_action_label).
    """
    request_ids = (action.get("result") or {}).get("request_ids") or []
    called = tuple(sorted({(endpoints or {}).get(r, r) for r in request_ids}))
    return (action["role"], _text(action), action["risk"], _destination(action), called)


def _clean_bundle_path(path: str) -> str:
    return urlsplit(path).path or "/"


def bundle_route_matches(bundle_path: str, route: str) -> bool:
    """A path found in a script names this recorded route.

    The query is dropped. A trailing `/` means either the route itself (`/api/reviews/`) or the
    route with one more `{id}` segment, because scripts build URLs as `"/api/v2/menu/" + id`.
    """
    path = _clean_bundle_path(bundle_path)
    if path_template(path) == route:  # also a route recorded with its trailing `/`
        return True
    if path.endswith("/") and path != "/":
        base = path_template(path.rstrip("/"))
        return route == base or (route.startswith(base + "/") and _is_one_id_segment(route[len(base) + 1:]))
    return False


def _is_one_id_segment(rest: str) -> bool:
    return "/" not in rest and rest.startswith("{id") and rest.endswith("}")


def _is_action_unit(members: list[dict[str, Any]]) -> bool:
    """A control that did something with no request behind it, or a risky one that was not
    pressed (Pay, Delete: the scanner never presses those).

    Links only navigate (pages are found through them), a control with no CSS selector cannot be
    used by a tool, and a button that changed nothing has nothing to offer. A `safe` control the
    scanner did not press (a date box) is not a unit either.
    """
    first = members[0]
    if first["role"] == "link" or not any(m.get("css_selector") for m in members):
        return False
    return any((not m.get("clicked", True) and m["risk"] != "safe") or (m.get("result") or {}).get("dom_changed")
               or (m.get("result") or {}).get("navigated_to") for m in members)


def _add(ids: list[str], new: list[str]) -> None:
    ids.extend(i for i in new if i not in ids)


def _copy_keys(form: dict[str, Any], page_url: str | None) -> list[tuple]:
    """Keys that the copies of one form share when each is sent to its own page (the scanner writes the
    page's URL as `action`, so form_key keeps them apart). Copies that share one key are one unit, so one
    model call writes one tool for all of them. [] for a form with no css_selector or another target.

    - On any page (#17): a callback form in the site's frame, the same but for its page: form_key without
      the action, the css_selector and the heading ("Subscribe" is not "Reset your password").
    - On sister pages, whose routes differ only in their last segment, not the first (/collections/sofas,
      /collections/beds, #240): the fields may differ, as a shop's filter form has other brands on each."""
    css = form.get("css_selector")
    if not css or not page_url:
        return []
    page = urlsplit(page_url)

    def own(url: str | None) -> bool:
        u = urlsplit(urljoin(page_url, url or page_url))
        return (u.netloc, u.path) == (page.netloc, page.path)

    if not own(form.get("action")) or ("own_action" in form and not own(form.get("own_action"))):
        return []

    def query(url: str | None) -> str | None:  # None: the page's own; /sales/?step=2 on /sales/ is another handler
        q = urlsplit(urljoin(page_url, url or page_url)).query
        return None if q == page.query else q

    own_method = (form.get("own_method") or "").upper()
    keys = [("any page", css, form_key({**form, "action": None}), own_method, form.get("heading"),
             query(form.get("action")), query(form.get("own_action")))]
    segs = path_template(page_url).split("/")
    last = max((i for i, seg in enumerate(segs) if seg), default=0)
    if last < 2:
        return keys  # /sofas: the first segment, every page would be a sister
    return [*keys, ("sister pages", css, form.get("native"), form.get("risk"), form.get("kind_hint"),
                    (form.get("method") or "").upper(), own_method, tuple(segs[:last]), tuple(segs[last + 1:]))]


def _top_keys(request: dict[str, Any]) -> tuple[str, ...] | None:
    """The top keys of the answer (inferred_schema), or None when the answer is not a known object."""
    response = (request.get("inferred_schema") or {}).get("response") or {}
    if response.get("type") != "object":
        return None
    return tuple(sorted(response.get("properties") or {})) or None


_UNKNOWN = "unknown"  # #542: a route whose every answer went unrecorded (status 2xx, no sample)


def _unrecorded(request: dict[str, Any]) -> bool:
    """An answer the site map does not hold (#542): a 2xx with no `inferred_schema.response` and no `response_sample`
    (the body was not read, or the scanner shortened a repeated read, #369). It is no other answer, and no proof of the
    same one either. Never on a path with a logout or delete verb (`get_verb_risk`: /api/room/logout, /cancel): such a
    route keeps a family apart, so its value is never one of the family's (Codex review). A recorded HTML or text
    answer (a sample, no schema) is an answer that is not an object."""
    return ((request.get("inferred_schema") or {}).get("response") is None and request.get("response_sample") is None
            and 200 <= (request.get("status") if request.get("status") is not None else 200) < 300
            and get_verb_risk(unquote(urlsplit(request.get("url") or "").path)) is None)


def _named_by_pages(requests: list[dict[str, Any]], at: tuple[int, ...], page_segments: dict[str, set[str]]) -> bool:
    """#460: each request was loaded by a page whose URL has its varying values as segments
    (/profiles/dana loads /api/People/he/dana), compared decoded and in lower case."""
    for request in requests:
        source, _, page_id = (request.get("triggered_by") or "").partition(":")
        named = page_segments.get(page_id) if source == "page_load" else None
        segs = [unquote(s) for s in urlsplit(request["url"]).path.split("/")]  # split first: %2F is no segment
        if named is None or any(segs[k].casefold() not in named for k in at):
            return False
    return True


def request_families(site_map: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Endpoint families (#372): request id -> (the family's route, the value its path had there).

    The scanner makes `{id}` only from numbers and hashes, so /api/orgUnit/museum/he and
    /api/orgUnit/gallery/he are two routes, and the agent wrote one tool for each. A family
    is FAMILY_MIN or more routes with the same method and host whose paths differ in one segment,
    or in the same two segments, each taking two or more values (#477), whose answers have the same
    top keys, and with two names before the first such segment (not a placeholder, not only a
    language code: /api/{x} would join every controller of the API). Every recorded
    route of that method and host that fits the family must be in it: a sibling with another answer
    (a voucher, an error), with an answer that is not an object, or in a bigger family keeps it apart, because the
    family's route would reach that sibling too; so does any other route of that method and host the
    family's route reaches, also through a placeholder on either side. Its route has `{id}` there
    (/api/orgUnit/{id}/he; two segments: {id} and {id2}, the value "a / b"), with a file ending
    the values all share kept ({id}.json; the value is then the part before it). Families are tried
    biggest first, one segment before two on a tie. Two routes (FAMILY_MIN_NAMED) are enough when the
    page that loaded each request names its values (_named_by_pages, #460: Lakeside has two profiles,
    and /profiles/dana loads /api/People/he/dana). A 2xx whose answer the site map does not hold (_unrecorded, #542:
    not read, or a repeat the scanner shortened) is no other answer: a route keeps the keys of its recorded answers, and
    a route with none joins the family it fits but does not count toward FAMILY_MIN or FAMILY_MIN_NAMED. The site map
    is never changed."""
    routes: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for request in site_map.get("requests", []):
        routes.setdefault((request["method"], request["path_template"]), []).append(request)
    groups: dict[tuple, list[tuple[tuple[str, str], tuple[str, ...] | None]]] = {}
    by_host: dict[tuple[str, str], list[tuple[tuple[str, str], list[str]]]] = {}
    for route, requests in routes.items():
        shapes = {_top_keys(r) for r in requests if not _unrecorded(r)} or {_UNKNOWN}  # #542
        origins = {url_origin(r.get("url") or "") for r in requests}
        segs = route[1].split("/")
        same = [_PLACEHOLDER.sub("{}", seg) for seg in segs]  # /a/x/{id2} fits /a/{id}/{id} too
        for origin in origins:
            by_host.setdefault((route[0], origin), []).append((route, same))
        # None: this route can not be a member (one answer shape, one host, its URLs read as segs)
        shape = next(iter(shapes)) if len(shapes) == 1 and len(origins) == 1 and "" not in origins and all(
            len(urlsplit(r["url"]).path.split("/")) == len(segs) for r in requests) else None
        for i, seg in enumerate(segs):
            names = [s for s in segs[1:i] if s and "{" not in s and not _LANGUAGE_CODE.fullmatch(s)]
            if seg and len(names) >= 2:
                for at in [(i,)] + [(i, j) for j in range(i + 1, len(segs)) if segs[j]]:
                    rest = tuple("" if k in at else s for k, s in enumerate(same))
                    for origin in origins:
                        groups.setdefault((route[0], origin, at, rest), []).append((route, shape))
    families: dict[str, tuple[str, str]] = {}
    taken: set[tuple[str, str]] = set()
    page_segments = {p["id"]: {unquote(s).casefold() for s in urlsplit(p.get("url") or "").path.split("/") if s}
                     for p in site_map.get("pages", [])}
    for key, members in sorted(groups.items(), key=lambda item: (-len(item[1]), len(item[0][2]), item[0])):
        shapes = {shape for _, shape in members} - {_UNKNOWN}  # an unknown member joins; it is no proof (#542)
        members_known = sum(shape != _UNKNOWN for _, shape in members)
        at = key[2]
        few = members_known < FAMILY_MIN and not (
            members_known >= FAMILY_MIN_NAMED and None not in shapes
            and _named_by_pages([r for m, _ in members for r in routes[m]], at, page_segments))
        if (few or len(shapes) != 1 or None in shapes or any(r in taken for r, _ in members)  # a fixed one: one segment
                or any(len({r[1].split("/")[k] for r, shape in members if shape != _UNKNOWN}) < 2 for k in at)):
            continue
        # The family's route must reach no other route of that method and host, also through a
        # placeholder on either side (/api/room/{id}/{} reaches /api/room/voucher/fixed).
        pattern = ["{}" if k in at else seg for k, seg in enumerate(key[3])]
        inside = {r for r, _ in members}
        if any(r not in inside and len(same) == len(pattern)
               and all(a == b or "{}" in a or "{}" in b for a, b in zip(pattern, same))
               for r, same in by_host[(key[0], key[1])]):
            continue
        taken.update(r for r, _ in members)
        requests = [r for m, _ in members for r in routes[m]]
        segs = urlsplit(requests[0]["url"]).path.split("/")
        parts: list[list[str]] = [[] for _ in requests]
        for k in at:
            values = [unquote(urlsplit(r["url"]).path.split("/")[k]) for r in requests]
            endings = {m.group(1) if (m := _ENDING.search(v)) else "" for v in values}
            ending = endings.pop() if len(endings) == 1 else ""
            segs[k] = "0" + ending  # an id, so path_template numbers it
            for part, v in zip(parts, values):
                part.append(v[:len(v) - len(ending)])
        family = path_template("/".join(segs))
        families.update((r["id"], (family, " / ".join(part))) for r, part in zip(requests, parts))
    _page_families(site_map, routes, by_host, families)
    return families


def _page_families(site_map: dict[str, Any], routes: dict[tuple[str, str], list[dict[str, Any]]],
                   by_host: dict[tuple[str, str], list[tuple[tuple[str, str], list[str]]]],
                   families: dict[str, tuple[str, str]]) -> None:
    """#592: requests a page sends to its own path, on 2 or more sibling pages the scan opened. Demostore's sort
    form sends GET /collections/garden-lamps?section_id=...&sort_by=... on each collection page, and the answer is
    HTML (a section of the page), so the rule above (two names before the segment, object answers) never joins them,
    and the drafter wrote one sort tool for each of 34 collections. Here the pages are the proof: each value is a
    page the scan opened, one word segment different (not the first, under a name that is not only a language
    code), and the request goes to that very page. A bare page read is no request, so /account/orders and
    /account/wishlist are not joined. The family's route must reach no other route of that method and host."""
    pages = {(url_origin(p.get("url") or ""), urlsplit(p.get("url") or "").path) for p in site_map.get("pages", [])}
    groups: dict[tuple, dict[str, list[tuple[str, str]]]] = {}   # key -> {decoded value: routes}
    for route, requests in routes.items():
        if any(r["id"] in families for r in requests):
            continue
        for origin, path in {(url_origin(r.get("url") or ""), urlsplit(r.get("url") or "").path) for r in requests}:
            segs = path.split("/")
            if (origin, path) not in pages or route[1].split("/") != segs:   # a page's own path, with no {id} in it
                continue
            for at in range(2, len(segs)):
                if segs[at] and any(s and not _LANGUAGE_CODE.fullmatch(unquote(s)) for s in segs[1:at]):
                    key = (route[0], origin, tuple(segs[:at]), tuple(segs[at + 1:]))
                    groups.setdefault(key, {}).setdefault(unquote(segs[at]), []).append(route)
    for (method, origin, before, after), values in sorted(groups.items(), key=lambda item: -len(item[1])):
        members = {route for routes_ in values.values() for route in routes_}
        if len(values) < FAMILY_MIN_NAMED or any(r["id"] in families for m in members for r in routes[m]):
            continue
        # /cart/view, /cart/delete: a family would let a tool reach a delete or logout page with no approval.
        if any(get_verb_risk(unquote(m[1])) for m in members):
            continue
        pattern = [*before, "{}", *after]
        if any(r not in members and len(same) == len(pattern)
               and all(a == b or "{}" in a or "{}" in b for a, b in zip(pattern, same))
               for r, same in by_host[(method, origin)]):
            continue
        family = path_template("/".join([*before, "0", *after]))
        for value, routes_ in values.items():
            families.update((r["id"], (family, value)) for m in routes_ for r in routes[m]
                            if url_origin(r.get("url") or "") == origin)   # the same path on another host is not in it


def build_units(site_map: dict[str, Any]) -> list[Unit]:
    """Every distinct request, form, script-only endpoint and action-only control, once each.

    Order: request units (with the forms they are the submit of, is_recorded_submit, and the controls
    that sent them), then forms with no recorded submit, then script-only endpoints, then controls
    with no request. Ids are u1, u2, ... The requests of an endpoint family (request_families) are
    one unit, labelled with the family's route, its `path_values` the values seen. Requests on one
    path with other GraphQL operations, or another form body `action` (body_action), are other units.
    """
    families = request_families(site_map)
    endpoints = {r["id"]: f"{r['method']} {families.get(r['id'], (r['path_template'],))[0]}{graphql_label(graphql_ops(r))}{body_action_label(body_action(r))}"
                 for r in site_map.get("requests", [])}
    known_ids = set(endpoints)
    page_urls = {p["id"]: p.get("url") for p in site_map.get("pages", [])}
    forms = {f["id"]: f for f in site_map.get("forms", [])}

    form_groups: dict[tuple, list[dict[str, Any]]] = {}
    form_group_of: dict[str, tuple] = {}
    for form in site_map.get("forms", []):
        key = form_key(form)
        form_groups.setdefault(key, []).append(form)
        form_group_of[form["id"]] = key

    action_groups: dict[tuple, list[dict[str, Any]]] = {}
    action_group_of: dict[str, tuple] = {}
    for action in site_map.get("actions", []):
        key = action_key(action, endpoints)
        action_groups.setdefault(key, []).append(action)
        action_group_of[action["id"]] = key

    def pages(items: list[dict[str, Any]]) -> list[str]:
        return list(dict.fromkeys(i["page_id"] for i in items if i.get("page_id")))

    units: list[Unit] = []
    by_endpoint: dict[str, Unit] = {}
    member_routes: dict[str, set[str]] = {}
    used_forms: set[tuple] = set()
    used_actions: set[tuple] = set()
    for request in site_map.get("requests", []):
        label = endpoints[request["id"]]
        unit = by_endpoint.get(label)
        if unit is None:
            unit = by_endpoint[label] = Unit(id="", kind="request", label=label)
            units.append(unit)
        _add(unit.request_ids, [request["id"]])
        _add(unit.path_values, [families[request["id"]][1]] if request["id"] in families else [])
        member_routes.setdefault(label, set()).add(request["path_template"])  # a family's literal routes
        source, _, source_id = (request.get("triggered_by") or "").partition(":")
        if source == "form" and source_id in form_group_of:
            members = form_groups[form_group_of[source_id]]
            form = forms[source_id]
            if is_recorded_submit(form, request, page_urls.get(form.get("page_id")), known_ids):
                used_forms.add(form_group_of[source_id])
                _add(unit.form_ids, [f["id"] for f in members])
            # A request the form set off that is not its submit (a GET filling a list) keeps only
            # the form's pages; the form gets its own unit.
            _add(unit.page_ids, pages(members))
        elif source == "action" and source_id in action_group_of:
            members = action_groups[action_group_of[source_id]]
            used_actions.add(action_group_of[source_id])
            _add(unit.action_ids, [a["id"] for a in members])
            _add(unit.page_ids, pages(members))
        elif source == "page_load" and source_id:
            _add(unit.page_ids, [source_id])

    by_copy: dict[tuple, Unit] = {}
    for key, members in form_groups.items():
        if key not in used_forms:
            first = members[0]
            copy_keys = [k for f in members for k in _copy_keys(f, page_urls.get(f.get("page_id")))]
            found = [u for u in units if any(by_copy.get(k) is u for k in copy_keys)]
            if not found:
                label = f"form {first['id']} ({', '.join(x['name'] for x in first['fields'])})"
                found = [Unit(id="", kind="form", label=label)]
                units.append(found[0])
            unit = found[0]
            for other in found[1:]:  # this form is a copy of both, so the scan's order does not decide
                _add(unit.form_ids, other.form_ids)
                _add(unit.page_ids, other.page_ids)
                units = [u for u in units if u is not other]
                by_copy = {k: unit if u is other else u for k, u in by_copy.items()}
            by_copy.update(dict.fromkeys(copy_keys, unit))
            _add(unit.form_ids, [f["id"] for f in members])
            _add(unit.page_ids, pages(members))

    js_only: dict[str, Unit] = {}
    for entry in site_map.get("bundle_endpoints", []):
        path = entry["path"]
        matched = [u for u in by_endpoint.values() if any(bundle_route_matches(path, route) for route in
                                                           {unit_route(u), *member_routes[u.label]})]
        for unit in matched:
            _add(unit.bundle_paths, [path])
        if not matched:
            clean = _clean_bundle_path(path)
            unit = js_only.get(clean)
            if unit is None:
                unit = js_only[clean] = Unit(id="", kind="js_only", label=clean)
                units.append(unit)
            _add(unit.bundle_paths, [path])

    for key, members in action_groups.items():
        if key not in used_actions and _is_action_unit(members):
            first = members[0]
            label = f"{first['role']} {(first.get('text') or '').strip()[:40]!r} {first['risk']}"
            units.append(Unit(id="", kind="action", label=label,
                              action_ids=[a["id"] for a in members], page_ids=pages(members)))

    for number, unit in enumerate(units, start=1):
        unit.id = f"u{number}"
    return units
