"""Whole-draft rules: every unit, flow and owner job has a tool or a skip; card-page preparation tools."""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.sites import split_target
from webmcp_forge_schema.templating import path_template
from webmcp_forge_schema.units import (Unit, body_action, build_units, fills_a_list, form_key, form_submit_target, graphql_ops, is_form_submit,
                                 method_fits, request_families, same_origin, submit_list, unit_route, url_origin)
from ..prompts import main_jobs
from ..site_index import is_fixed_check, is_tool_design, payment_stop

from .common import (_ACTION_QUERY_KEYS, _is_card_field, _norm_route, _route_pattern, _routes_overlap, _same_element,
                     _same_route, _skip_texts)
from .css import _SelectorIndex
from .forms import _CHOICE_TYPES, _declarative_fits, _named_choices, _scoped_fields, _typed_fields
from .steps import _walk_recorded


def _is_preparation_form(form: dict[str, Any]) -> bool:
    """A form whose fields a person fills before paying (amount, recipient). Not a search, login
    or sign-in form, not the card form itself, and not a lone email or search box (a newsletter
    signup in the footer): those sit on many pages and say nothing about a purchase."""
    if form.get("kind_hint") in ("search", "login") or form.get("risk") == "auth":
        return False
    if any(fld.get("sensitive") for fld in form["fields"]):
        return False
    typed = _typed_fields(form)
    return not (len(typed) == 1 and typed[0].get("type") in ("email", "search"))


def _names_a_field(text: str, fields: list[dict[str, Any]]) -> bool:
    """True when the text names one of the fields by its name (`recipient_email`, also written
    `recipient email`) or its label, as a whole word, any case."""
    for fld in fields:
        for word in (fld.get("name"), (fld.get("name") or "").replace("_", " "), fld.get("label")):
            word = (word or "").strip()
            if word and re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.I):
                return True
    return False


def _preparation_errors(result: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """A page with card fields and other plain fields (amount, recipient) needs a preparation tool:
    a dom_simulation that cites the page, fills at least one of those plain fields and never a card
    field, or a `skipped` entry that names the page AND at least one plain field (by name or
    label: "/gift-cards amount, recipient_email"). A skip that only names the page ("/gift-cards
    card entry") says nothing about the preparation fields, so it does not count. Narrow on purpose:
    only fields the scanner marked `sensitive` count as card fields, and a page with nothing else to
    fill needs nothing."""
    errors = []
    tools = result["manifest"]["tools"]
    evidence = result["evidence"]
    for page in site_map["pages"]:
        forms = [f for f in site_map["forms"] if f["page_id"] == page["id"]]
        fields = [fld for f in forms for fld in f["fields"]]
        plain = [fld for f in forms if _is_preparation_form(f) for fld in _typed_fields(f)]
        if not any(fld.get("sensitive") for fld in fields) or not plain:
            continue
        paths = {p for p in (urlsplit(page["url"]).path, page["route_template"]) if p and p != "/"}
        if not paths:
            continue
        plain_ids = {id(fld) for fld in plain}

        def prepares(t: dict[str, Any]) -> bool:
            ev = evidence.get(t["name"]) or {}
            if t["action"]["type"] != "dom_simulation" or page["id"] not in ev.get("page_ids", []):
                return False
            steps = [st for st in t["action"]["steps"] if st.get("selector")]
            filled = [x for st in steps if st["op"] in ("fill", "select")
                      for x in _scoped_fields(st["selector"], t, site_map, ev)]
            # A radio or checkbox (an amount choice) is set by clicking it.
            clicked = [x for st in steps if st["op"] == "click"
                       for x in _scoped_fields(st["selector"], t, site_map, ev) + _named_choices(st["selector"], plain)]
            chosen = [x for x in clicked if x.get("type") in _CHOICE_TYPES]
            touched = filled + chosen
            return (any(id(x) in plain_ids for x in touched)
                    and not any(_is_card_field(x) for x in filled + clicked))

        if any(prepares(t) for t in tools):
            continue
        if any(path in text and _names_a_field(text, plain) for text in _skip_texts(result) for path in paths):
            continue
        path = sorted(paths)[0]
        names = ", ".join(dict.fromkeys(fld["name"] for fld in plain))
        errors.append(f"{path}: card page with safe preparation fields ({names}) has no preparation tool; "
                      "make a dom_simulation that fills them and stops before the card fields, or put "
                      "them in skipped, naming the page and the fields")
    return errors


def _skip_names(unit: Unit, actions: dict[str, Any], forms: dict[str, Any],
                requests: dict[str, Any] | None = None) -> list[re.Pattern[str]]:
    """What a `skipped` entry may write to name a unit: its unit id or any of its ids, its path (one
    optional final slash), a script path,
    its form's action path, or a control's text (3 characters or more). A GraphQL unit (#523) is
    named by its operation names instead of a path: "/graphql" is every operation, reads and writes."""
    ops = _unit_ops(unit, requests or {})
    action = _unit_action(unit, requests or {})
    # A form or control may send several operations (one per unit), so it names none of them.
    ids = unit.request_ids if ops or action else unit.request_ids + unit.form_ids + unit.action_ids
    patterns = [re.compile(rf"(?<![\w-]){re.escape(i)}(?![\w-])") for i in ids]
    # the unit id too: the coverage error names it ("/api/ (u105, js_only)"); never a path segment (/profile/u5)
    patterns += [re.compile(rf"(?<![\w/-]){re.escape(unit.id)}(?![\w/-])")] if unit.id else []
    if ops:
        return patterns + [re.compile(rf"(?<!\w){re.escape(n)}(?!\w)") for n, _ in ops if n]
    if action:  # the path is every action (admin-ajax.php): a skip names this one
        # a dot is part of an action name (compare.secret is not compare), a sentence's full stop is not
        return patterns + [re.compile(rf"(?<![\w.-]){re.escape(action)}(?![\w-]|\.[\w-])")]
    routes = [unit_route(unit)] if unit.kind == "request" else []
    routes += [p for p in (urlsplit(b).path for b in unit.bundle_paths) if p not in ("", "/")]
    routes += [forms[f]["action"] for f in unit.form_ids[:1] if f in forms and forms[f].get("action")
               and urlsplit(forms[f]["action"]).path not in ("", "/")]
    stems = dict.fromkeys(urlsplit(r).path.rstrip("/") or r for r in routes)
    # one optional final slash, as auth_skips: "/api/" names the script path /api/, never a child path
    patterns += [_route_pattern(p) for s in stems for p in ([s] if s == "/" else [s, s + "/"])]
    texts = {(actions[a].get("text") or "").strip() for a in unit.action_ids[:1] if a in actions}
    # As whole words: an "Add" button is not named by "address form".
    patterns += [re.compile(rf"(?<!\w){re.escape(t)}(?!\w)", re.IGNORECASE) for t in texts if len(t) >= 3]
    return patterns


def _unit_ops(unit: Unit, requests: dict[str, Any]) -> tuple:
    """The GraphQL operations of a request unit (build_units keys them, so every request has the same)."""
    first = requests.get(unit.request_ids[0]) if unit.kind == "request" and unit.request_ids else None
    return graphql_ops(first) if first else ()


def _unit_action(unit: Unit, requests: dict[str, Any]) -> str | None:
    """The form body `action` of a request unit (build_units keys it, so every request has the same)."""
    first = requests.get(unit.request_ids[0]) if unit.kind == "request" and unit.request_ids else None
    return body_action(first) if first else None


def _api_sends_action(req: dict[str, Any], action: str | None) -> bool:
    """An api_call on the path of a unit with a body `action` sends it: the same literal value."""
    body = req.get("body")
    return action is None or (isinstance(body, dict) and any(
        k == "action" and v == action for k, v in body.items()))


def _names(ops: tuple) -> tuple:
    return tuple(n for n, _ in ops)


def _api_op_names(req: dict[str, Any]) -> tuple:
    """The `operationName` of each call an api_call sends (its JSON body, one call or a batch list, or a
    GET's query), None for a call that names none, () when no call names one: the operation picks the
    endpoint on a GraphQL path (#523)."""
    body = req.get("body")
    calls = (body if isinstance(body, list) else [body] if isinstance(body, dict)
             else [req.get("query") or {}] if req.get("method") == "GET" else [])
    names = tuple(c.get("operationName") if isinstance(c, dict) and isinstance(c.get("operationName"), str)
                  and c["operationName"] else None for c in calls)
    return names if any(names) else ()


def _api_sends_ops(req: dict[str, Any], ops: tuple) -> bool:
    """An api_call on the path of a request with these GraphQL operations sends them: any, when it is not
    GraphQL; else the same operation names, all known (an anonymous one is covered by a citation only)."""
    return not ops or (all(_names(ops)) and _api_op_names(req) == _names(ops))


_SUBMIT_HINT = "a tool that submits it (declarative_form, dom_simulation, or an api_call with its method and action)"


@dataclass
class _SubmitContext:
    """What _submits_form reads from the site map, built once per coverage check."""
    site_map: dict[str, Any]
    page_urls: dict[str, str]
    page_routes: dict[str, str]
    requests: dict[str, dict[str, Any]]
    steps_index: "_SelectorIndex"
    known_exact_routes: set[str]  # pages' templates only (validate_scan_result's page_exact_routes, #307)
    families: dict[str, str]  # request id -> its endpoint family's route (#372)

    @classmethod
    def of(cls, site_map: dict[str, Any]) -> "_SubmitContext":
        steps_index = _SelectorIndex()
        for st in site_map.get("steps") or []:
            steps_index.add_step(st)
        routes = [p.get("route_template") or path_template(p.get("url") or "/") for p in site_map["pages"]]
        routes += [path_template(p["url"]) for p in site_map["pages"] if p.get("url")]
        return cls(site_map, {p["id"]: p.get("url") or "" for p in site_map["pages"]},
                   {p["id"]: p.get("route_template") or path_template(p.get("url") or "/") for p in site_map["pages"]},
                   {r["id"]: r for r in site_map["requests"]}, steps_index, {_norm_route(r) for r in routes},
                   {rid: family for rid, (family, _) in request_families(site_map).items()})


def _is_submit_control(selector: str | None, form: dict[str, Any]) -> bool:
    """`selector` means the form's submit control (submit_css_selector, or a CSS-only submit_selector),
    the same element either way round (_same_element)."""
    if not selector:
        return False
    return any(own and is_pure_css(own) and (_same_element(selector, own) or _same_element(own, selector))
               for own in (form.get("submit_css_selector"), form.get("submit_selector")))


def _listed_submits(form: dict[str, Any], requests: dict[str, dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The requests of the form's `submit_request_ids`, or None when the list is not known: absent,
    or naming a request the map does not have (units.submit_list: then the guess decides)."""
    listed = submit_list(form, set(requests))
    return None if listed is None else [requests[i] for i in listed]


def _operation(pairs: list[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """The operation a query picks: the pairs of its action-like keys (_ACTION_QUERY_KEYS, any case),
    sorted by key, the values of a repeated key in their own order (as sorted_query). Other keys are
    data (`?ref=7`, `?q=pizza`) and do not make another endpoint."""
    return tuple(sorted(((k.casefold(), v) for k, v in pairs if k.casefold() in _ACTION_QUERY_KEYS),
                        key=lambda kv: kv[0]))


def _url_operation(url: str) -> tuple[tuple[str, str], ...]:
    return _operation(parse_qsl(urlsplit(url or "").query, keep_blank_values=True))


_SAFE_INT = 2 ** 53


def _js_string(value: Any) -> str | None:
    """JavaScript's String(value) for JSON values: ["a", "b"] -> "a,b", null -> "null", true -> "true",
    1.0 -> "1"; null inside an array is empty, as in JavaScript. None when Python cannot be sure to
    write it the same way: an object (the loader's fill may throw, or its own toString decides), an
    integer past 2**53, or a float JavaScript would print in another notation (1e21 is "1e+21" there,
    0.00001 is "0.00001")."""
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value) if abs(value) <= _SAFE_INT else None
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value)) if abs(value) <= _SAFE_INT else None
        return repr(value) if 1e-4 <= abs(value) < 1e16 else None
    if isinstance(value, list):
        parts = ["" if x is None else _js_string(x) for x in value]
        return None if any(p is None for p in parts) else ",".join(parts)
    return None


def _api_query_operation(query: dict[str, Any] | None) -> tuple[tuple[str, str], ...] | None:
    """_operation of an api_call's `query`, read as the loader sends it (webmcp-forge-loader.js buildUrl:
    `url.searchParams.set(k, v)` once per key, "" left out): a list is one value, "preview,commit",
    never the key repeated. A {{placeholder}} stays as written, so it never equals a pinned value
    (the operation is picked at call time). None when an action-like key holds a value we cannot
    write as JavaScript would (_js_string): then it matches nothing."""
    items = [(str(k), v) for k, v in (query or {}).items() if v != ""]
    if any(k.casefold() in _ACTION_QUERY_KEYS and _js_string(v) is None for k, v in items):
        return None
    return _operation([(k, _js_string(v) or "") for k, v in items])


def _sends_a_listed(form: dict[str, Any], listed: list[dict[str, Any]], method: str, path: str,
                    url: str, page_url: str, operation: tuple[tuple[str, str], ...] | None,
                    op_names: tuple = ()) -> bool:
    """A request (`method`, `path`, sent to `url`'s origin, picking `operation`) is the same endpoint
    as one the form's submit sent: its method (also the form's declared one, method_fits), its route
    (_norm), its origin, and the same operation in the query (_operation: POST
    /api/leads?operation=preview is not POST /api/leads?operation=commit), and the same GraphQL
    operation names (`op_names`, #523: POST /graphql Search is not POST /graphql cartLinesAdd; checked
    only when the listed request has `graphql`, so an older site map matches as before). Never
    for an empty list (the submit was a page load)."""
    return operation is not None and method_fits(form, method) and any(
        method.upper() == r["method"].upper() and _same_route(r["path_template"], path)
        and same_origin(url_origin(url) or url_origin(page_url), url_origin(r.get("url") or ""))
        and operation == _url_operation(r.get("url") or "") and (not r.get("graphql") or op_names == _names(graphql_ops(r)))
        for r in listed)


def _is_anothers_request(req: dict[str, Any], form: dict[str, Any], goes_to: str,
                         requests: dict[str, dict[str, Any]]) -> bool:
    """The scan shows that an api_call is not the submit of `form`, a form that posts to its own page (its
    script may send it anywhere): the map holds that request, a page load or a control sent each record of
    it, and the call names no field of the form. POST /api/cart/items {product_id} is not the callback
    form. A call that names a field may be right, and so may a path the scan did not record, or a request
    that an explorer step or any form sent (that form can be a copy of this one)."""
    sent = json.dumps([req.get("body"), req.get("query")], ensure_ascii=False)
    if any(x["name"] and re.search(rf"(?<!\w){re.escape(x['name'])}(?!\w)", sent) for x in form["fields"]):
        return False
    same = [r for r in requests.values() if r["method"].upper() == req["method"].upper()
            and _same_route(r["path_template"], req["path"])
            and same_origin(url_origin(goes_to), url_origin(r.get("url") or ""))
            and _api_query_operation(req.get("query")) == _url_operation(r.get("url") or "")
            and _api_sends_ops(req, graphql_ops(r)) and _api_sends_action(req, body_action(r))]
    return bool(same) and all((r.get("triggered_by") or "").startswith(("page_load:", "action:")) for r in same)


def _api_call_submits(req: dict[str, Any], form: dict[str, Any], page_url: str,
                      requests: dict[str, dict[str, Any]], families: dict[str, str] | None = None) -> bool:
    """An api_call request is a submit of `form`.

    When the scanner recorded the form's `submit_request_ids` (`requests` maps request ids to the
    site map's requests), they decide: the api_call has the method and the route (_norm of the
    path_template) of one of them, and goes to its origin (the api_call goes to the site, the form
    page's origin). A form that declares a `method` is submitted only by an api_call of that method
    (method_fits): golden's review form posts, and its list also holds the GET that reloads the
    reviews after the POST. An empty list (the submit was a page load) means no api_call submits
    it; only a declarative_form or dom_simulation can.

    Without the list, the units guess (form_submit_target): the form's method and origin and its
    action route, or any path when the form posts to its own page (but not a request the scan shows
    something else sends, _is_anothers_request); anything for a JS form with no method or action."""
    listed = _listed_submits(form, requests)
    goes_to = req["path"] if split_target(req["path"])[0] else page_url   # a full URL names its own host (#329)
    if listed is not None:
        # a listed request of an endpoint family (#372) is also sent by an api_call on the family's route
        listed += [{**r, "path_template": (families or {})[r["id"]]} for r in listed if r["id"] in (families or {})]
        return _sends_a_listed(form, listed, req["method"], req["path"], goes_to, page_url,
                               _api_query_operation(req.get("query")), _api_op_names(req))
    body = req.get("body")
    alike = [r for r in requests.values() if isinstance(body, dict) and r["method"] == req["method"].upper()
             and _same_route(r["path_template"], req["path"]) and same_origin(url_origin(goes_to), url_origin(r.get("url") or ""))
             and set(body) == {k for k, _ in parse_qsl(r.get("request_body_sample") or "", keep_blank_values=True)}]
    if alike and all(fills_a_list(form, r, page_url) for r in alike):
        return False  # it gets the branches for a subject, it does not send the message
    target = form_submit_target(form, page_url)
    if target is None:
        return True
    method, origin, route = target
    if route is None and _is_anothers_request(req, form, goes_to, requests):
        return False
    return (req["method"].upper() == method and same_origin(url_origin(goes_to), origin)
            and (route is None or _same_route(route, req["path"])))


def _submits_form(tool: dict[str, Any], ev: dict[str, Any], group: list[dict[str, Any]],
                  ctx: _SubmitContext) -> bool:
    """`tool` can send a form of `group` (the copies of one form, form_key):

    - a declarative_form whose form_selector finds one of them on a page the tool runs on (_runs_on)
      and whose fields fit it (_declarative_fits); a login tool's #login is not the contact form, and
      the contact selector offered only on /signup finds no contact form;
    - a dom_simulation with a click on the form's submit control on a route where that form was
      recorded (_walk_recorded: available_on, then each navigate and click): the scanner's submit
      selector (_is_submit_control), or a recorded explorer step on the form's page with that selector
      whose own selector is the submit, or that sent the form's submit request (is_form_submit; not
      for a JS form, where any request would do). Navigate-only and fill-only tools do not count,
      but for a form whose submit no tool should or could press (_must_not_press: Place order, or
      the gift card recipient step whose Next button has no CSS selector) a dom_simulation that
      fills one of its fields on the form's page (_fills_form) is the safe tool, and counts;
    - an api_call that is the form's submit (_api_call_submits).
    A bridge_call does not count: nothing says which site function sends the form."""
    action = tool["action"]
    if action["type"] == "declarative_form":
        # The loader submits the form the selector finds on the page it runs on: every form with this
        # css_selector on a page the tool runs on (_runs_on; a family route such as /jobs/{slug}/
        # covers each job page; no available_on is every page) that passes the declarative_form
        # checks (_declarative_fits: a required field left empty blocks that submit). Citing one copy
        # does not narrow it: citing is only what makes the tool a candidate in coverage_errors.
        selector = action.get("form_selector") or ""
        return any(f.get("css_selector") == selector and _runs_on(tool, f["page_id"], ctx)
                   and _declarative_fits(action, f) for f in group)
    if action["type"] == "api_call":
        return any(_api_call_submits(action["request"], f, ctx.page_urls.get(f["page_id"], ""), ctx.requests,
                                     ctx.families) for f in group)
    if action["type"] != "dom_simulation":
        return False
    if _must_not_press(group) and _fills_form(tool, ev, group, ctx):
        return True
    for st, routes, recorded, _here in _walk_recorded(tool, ctx.steps_index, ctx.page_routes, ctx.known_exact_routes):
        if st["op"] != "click" or not st.get("selector"):
            continue
        for f in group:
            if routes is not None and not any(_routes_overlap(r, ctx.page_routes.get(f["page_id"], ""))
                                              for r in routes):
                continue
            if _is_submit_control(st["selector"], f):
                return True
            page_url = ctx.page_urls.get(f["page_id"], "")
            js_form = form_submit_target(f, page_url) is None
            listed = _listed_submits(f, ctx.requests)
            for s in recorded:
                if s.get("page_id") != f["page_id"]:
                    continue
                if _is_submit_control(s.get("css_selector"), f):
                    return True
                sent = [ctx.requests[r] for r in s.get("request_ids") or [] if r in ctx.requests]
                if listed is not None:  # the scanner's list decides: the step sent one of its endpoints
                    if any(_sends_a_listed(f, listed, r["method"], r["path_template"], r.get("url") or "", page_url,
                                           _url_operation(r.get("url") or ""), _names(graphql_ops(r)))
                           for r in sent):
                        return True
                elif not js_form and any(is_form_submit(f, r["method"], r["path_template"], page_url, r.get("url"))
                                         for r in sent):
                    return True
    return False


def _runs_on(tool: dict[str, Any], page_id: str, ctx: _SubmitContext) -> bool:
    """The tool runs on this recorded page: no available_on (every page), or a route of it that may
    match the page (_routes_overlap with its route template or its URL's, as _family_forms reads a
    family route such as /jobs/{slug}/)."""
    routes = tool.get("available_on") or []
    page = (ctx.page_routes.get(page_id, ""), path_template(ctx.page_urls.get(page_id) or "/"))
    return not routes or any(_routes_overlap(r, x) for r in routes for x in page if x)


def _has_css_submit(form: dict[str, Any]) -> bool:
    return bool(form.get("submit_css_selector")) or bool(
        form.get("submit_selector") and is_pure_css(form["submit_selector"]))


def _must_not_press(group: list[dict[str, Any]]) -> bool:
    """A form whose submit no tool should or could press, so a tool that fills it is the most a
    tool does: its submit is `irreversible` (Place order, Pay), or it has no CSS submit control
    (golden's gift card recipient step: its Next button is found only by its text)."""
    return any(f.get("risk") == "irreversible" or not _has_css_submit(f) for f in group)


def _fills_form(tool: dict[str, Any], ev: dict[str, Any], group: list[dict[str, Any]], ctx: _SubmitContext) -> bool:
    """A fill or select step means a field of one of the forms (_scoped_fields), on a route where that
    form was recorded at that step (_walk_recorded: available_on, then each navigate and click)."""
    form_of = {id(x): f for f in group for x in f["fields"]}
    for st, routes, _recorded, _here in _walk_recorded(tool, ctx.steps_index, ctx.page_routes, ctx.known_exact_routes):
        if st["op"] not in ("fill", "select") or not st.get("selector"):
            continue
        # Scoped to this group's forms, not the cited ones: a sister copy (#240) need not be cited.
        for x in _scoped_fields(st["selector"], tool, ctx.site_map, {"form_ids": [f["id"] for f in group]}):
            f = form_of.get(id(x))
            if f is not None and (routes is None or any(_routes_overlap(r, ctx.page_routes.get(f["page_id"], ""))
                                                        for r in routes)):
                return True
    return False


def _form_groups(unit: Unit, forms: dict[str, dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The unit's forms, one list per distinct form (form_key), in the unit's order."""
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for fid in unit.form_ids:
        if fid in forms:
            groups.setdefault(form_key(forms[fid]), []).append(forms[fid])
    return list(groups.values())


def _form_label(group: list[dict[str, Any]]) -> str:
    first = group[0]
    return f"form {first['id']} ({', '.join(x['name'] for x in first['fields'])})"


def _cited_by(why: list[str], what: str) -> str:
    return f" (cited by {', '.join(why)}, which {'does' if len(why) == 1 else 'do'} not submit {what})" if why else ""


def coverage_errors(result: dict[str, Any], site_map: dict[str, Any], units: list[Unit] | None = None) -> list[str]:
    """Every unit (webmcp_forge_schema.units) has a tool or a `skipped` entry, so nothing the scan found
    can be left out silently (golden INJ-04: GET /api/reviews/summary was captured and dropped).

    A unit is covered by a tool whose evidence cites one of its requests or controls, or an api_call
    on its path (a script-only path too), or by a skip whose target or reason names it (see
    _skip_names). A form is checked on its own, wherever build_units put it (a `form` unit, or a
    request unit when the request is its submit): it needs a tool that can send it (_submits_form)
    and that cites the form or the unit's request (an api_call on the unit's path counts too), or
    the unit's skip. Citing a form is not enough: silver's GET /api/sales/offices fills the contact
    form's office list and cites the form, but does not send it. So a citation of the form alone
    covers neither a form unit nor the request unit of its submit. When the unit itself is not
    covered, one error names it; when it is (its request is cited) but a form in it has no tool that
    sends it, the error names the form and the unit, so the unit flow sends it to that unit.
    `units` limits the check (the unit flow checks one unit's answer); default: every unit."""
    tools = result["manifest"]["tools"]
    by_name = {t["name"]: t for t in tools}
    evidence = result["evidence"]
    cited_by: dict[str, list[str]] = {}
    for name, ev in evidence.items():
        for key in ("request_ids", "form_ids", "action_ids"):
            for i in ev.get(key, []):
                cited_by.setdefault(i, []).append(name)
    called = [t["action"]["request"] for t in tools if t["action"]["type"] == "api_call"]
    skip_texts = _skip_texts(result)
    form_skip_texts = _skip_texts(result, code_forms=True)
    actions = {a["id"]: a for a in site_map["actions"]}
    forms = {f["id"]: f for f in site_map["forms"]}
    ctx = _SubmitContext.of(site_map)

    def citing(ids: list[str]) -> list[str]:
        return list(dict.fromkeys(n for i in ids for n in cited_by.get(i, [])))

    def names_other_ops(name: str, ops: tuple, body_action: str | None = None) -> bool:
        """An api_call whose body names other GraphQL operations than the unit's, or does not send the unit's
        form body action (_api_sends_action), does not send it, whatever it cites."""
        action = (by_name.get(name) or {}).get("action") or {}
        if action.get("type") != "api_call":
            return False
        return ((bool(ops) and _api_op_names(action["request"]) not in ((), _names(ops)))
                or not _api_sends_action(action["request"], body_action))

    errors = []
    for unit in build_units(site_map) if units is None else units:
        groups = _form_groups(unit, forms)
        # A form unit with several shapes holds copies of one form on sister pages (build_units, #240):
        # a skip that names one copy (f51) skips that copy only; one that names the unit skips them all.
        sister = unit.kind == "form" and len(groups) > 1
        names = ([re.compile(rf"(?<![\w-]){re.escape(unit.id)}(?![\w-])")] if sister
                 else _skip_names(unit, actions, forms, ctx.requests))
        texts = form_skip_texts if unit.kind == "form" else skip_texts   # #242: a code form skip covers forms only
        if any(p.search(text) for p in names for text in texts):
            continue
        paths = [unit_route(unit)] if unit.kind == "request" else []
        ops = _unit_ops(unit, ctx.requests)
        action = _unit_action(unit, ctx.requests)
        paths += [urlsplit(b).path for b in unit.bundle_paths] if unit.kind == "js_only" else []
        on_path = [t["name"] for t in tools if t["action"]["type"] == "api_call" and _api_sends_ops(t["action"]["request"], ops)
                   and _api_sends_action(t["action"]["request"], action)
                   and any(_same_route(p, t["action"]["request"]["path"]) for p in paths)]
        # Per form: who may send it (citing it or the unit's request, or an api_call on the unit's
        # path), and the tools that cite the form or the request but cannot send it.
        form_checks = []
        # A form unit with several shapes holds copies of one form on sister pages (build_units: a
        # shop's filter form with other brands on each collection, #240): citing one copy makes a
        # tool a candidate for all; it must still send or fill each one.
        sister_citers = citing(unit.form_ids) if unit.kind == "form" else []
        for group in groups:
            if sister and any(p.search(text) for p in _skip_names(Unit(id=unit.id, kind="form", label=unit.label,
                                                                       form_ids=[f["id"] for f in group]), actions, forms)
                              for text in form_skip_texts):
                form_checks.append((group, True, [], []))
                continue
            form_citers = citing([f["id"] for f in group])
            candidates = list(dict.fromkeys(form_citers + sister_citers + citing(unit.request_ids) + on_path))
            sends = [n for n in candidates if n in by_name and not names_other_ops(n, ops, action)
                     and _submits_form(by_name[n], evidence.get(n) or {}, group, ctx)]
            not_sending = [n for n in candidates if n not in sends and n not in on_path]
            form_checks.append((group, bool(sends), form_citers, not_sending))
        unit_covered = (any(not names_other_ops(n, ops, action) for n in citing(unit.request_ids + unit.action_ids))
                        or any(_same_route(p, c["path"]) and _api_sends_ops(c, ops) and _api_sends_action(c, action)
                               for p in paths for c in called)
                        or any(ok for _, ok, _, _ in form_checks))
        ids = (unit.request_ids + unit.form_ids + unit.action_ids)[:3]
        if not unit_covered:
            cite = f"a tool citing {', '.join(ids)}" if ids else "an api_call on it"
            # Only forms are cited here (a cited request or control would cover the unit).
            why_forms = [(group, form_citers) for group, _, form_citers, _ in form_checks if form_citers]
            why = ""
            if why_forms:
                tools_named = list(dict.fromkeys(n for _, ns in why_forms for n in ns))
                what = "it" if unit.kind == "form" else ", ".join(f"form {g[0]['id']}" for g, _ in why_forms)
                why = _cited_by(tools_named, what)
                cite = f"{_SUBMIT_HINT} citing {', '.join(ids)}"
            errors.append(f"scan-result: {unit.label} ({unit.id}, {unit.kind}) has no tool and no skipped entry{why}; "
                          f"make {cite}, or add a skipped entry that names it")
            continue
        for group, ok, _, not_sending in form_checks:
            if ok:
                continue
            gids = [f["id"] for f in group][:3]
            errors.append(f"scan-result: {_form_label(group)} of {unit.label} ({unit.id}, {unit.kind}) has no tool "
                          f"that submits it and no skipped entry{_cited_by(not_sending, 'it')}; make {_SUBMIT_HINT} "
                          f"citing {', '.join(gids)}, or add a skipped entry that names it")
    return errors


def flow_coverage_errors(result: dict[str, Any], site_map: dict[str, Any],
                         flow_ids: list[str] | None = None) -> list[str]:
    """Every explorer flow with a checked tool design (`is_tool_design`: outcome completed or
    stopped_at_payment, and a `tool`) has a tool whose evidence cites it in `flow_ids`, or a
    `skipped` entry that names its id (fl1). A design with a fixed `check` step (is_fixed_check;
    before any payment stop) also needs a skipped entry that names it: no manifest step sets a fixed
    checkbox safely. A check step that is a design input is a select step and needs no skip. Other
    flows are evidence only. `flow_ids` limits the check (the unit flow checks one flow unit's answer)."""
    cited = {i for ev in result["evidence"].values() for i in ev.get("flow_ids") or []}
    skip_texts = _skip_texts(result)
    steps = {s["id"]: s for s in site_map.get("steps") or []}
    requests = {r["id"]: r for r in site_map["requests"]}
    errors = []
    for flow in site_map.get("flows") or []:
        if not is_tool_design(flow) or (flow_ids is not None and flow["id"] not in flow_ids):
            continue
        named = re.compile(rf"(?<![\w-]){re.escape(flow['id'])}(?![\w-])")
        skipped = any(named.search(text) for text in skip_texts)
        stop = payment_stop(flow, steps, requests)
        checks = [sid for i, sid in enumerate(flow["steps"])
                  if is_fixed_check(flow, steps.get(sid) or {}) and (stop is None or i < stop)]
        if checks and not skipped:
            errors.append(f"scan-result: flow {flow['id']} ({flow['name']}) has a fixed check step ({', '.join(checks)}): "
                          "no manifest step sets a fixed checkbox safely (a click toggles it, a select step needs "
                          f"a true/false input), so add a skipped entry that names {flow['id']} and the box (a tool "
                          "may still do the steps before it)")
        if flow["id"] in cited:
            errors += _flow_read_page_errors(result, site_map, flow, steps, skip_texts, named)
            continue
        if skipped:
            continue
        errors.append(f"scan-result: flow {flow['id']} ({flow['name']}) has a tool design ({flow['tool']['name']}) "
                      f"and no tool and no skipped entry; make a tool whose evidence cites {flow['id']} in "
                      f"flow_ids, or add a skipped entry that names {flow['id']}")
    return errors


def _flow_read_page_errors(result: dict[str, Any], site_map: dict[str, Any], flow: dict[str, Any],
                           steps: dict[str, Any], skip_texts: list[str], named: re.Pattern[str]) -> list[str]:
    """A cited flow that read (extract steps) on a page: each such page has a tool offered there (the page
    in its evidence page_ids, one of its reads in step_ids, the page's route in available_on, or no available_on) that cites the flow or
    extracts a selector the flow read there, or a skip names the flow and the page (or one of its reads).
    Else a list page the explorer read is lost when the tool keeps only the detail page (chain-store run b40).
    A read code moved to another tool (choice_reads.drop_shadowed_reads) keeps its selectors, so it counts."""
    evidence = result["evidence"]
    routes = {p["id"]: p.get("route_template") for p in site_map.get("pages") or []}
    reads: dict[str, list[str]] = {}
    for sid in flow["steps"]:
        st = steps.get(sid) or {}
        if st.get("kind") == "extract" and st.get("page_id"):
            reads.setdefault(st["page_id"], []).append(sid)

    def covers(tool: dict[str, Any], page: str, sids: list[str]) -> bool:
        ev = evidence.get(tool["name"]) or {}
        offered = (page in (ev.get("page_ids") or []) or set(sids) & set(ev.get("step_ids") or [])
                   or not tool.get("available_on")
                   or routes.get(page) in tool["available_on"])
        read = {steps[s].get("css_selector") for s in sids}
        return offered and (flow["id"] in (ev.get("flow_ids") or []) or any(
            st.get("op") == "extract" and st.get("selector") in read
            for st in (tool.get("action") or {}).get("steps") or []))

    errors = []
    for page, sids in reads.items():
        if any(covers(t, page, sids) for t in result["manifest"]["tools"]):
            continue
        page_named = re.compile(rf"(?<![\w-])({'|'.join(map(re.escape, [page, *sids]))})(?![\w-])")
        if any(named.search(t) and page_named.search(t) for t in skip_texts):
            continue
        errors.append(f"scan-result: flow {flow['id']} ({flow['name']}) reads on page {page} ({', '.join(sids)}) "
                      f"and no tool offered on {page} cites {flow['id']} or makes that read; make a read tool for "
                      f"that page (evidence page_ids {page}, step_ids {', '.join(sids)}), or add a skipped entry "
                      f"that names {flow['id']} and {page}")
    return errors


def job_errors(result: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """Each main job (the site record's, or the list saved in the draft's scan) needs exactly one entry in
    `job_coverage`: a tool of the draft, or a skip. The schema has already checked blank and both-fields."""
    tools = {t["name"] for t in result["manifest"]["tools"]}
    entries = result.get("job_coverage") or []
    errors = [f"scan-result: main job {j!r} is in job_coverage twice; give one entry"
              for j, n in Counter(c["job"] for c in entries).items() if n > 1]
    cover = {c["job"]: c for c in entries}
    for job in dict.fromkeys([*main_jobs(site_map), *result["scan"].get("main_jobs", [])]):
        c = cover.get(job)
        if c is None:
            errors.append(f"scan-result: main job {job!r} has no tool and no named skip in job_coverage")
        elif "tool" in c and c["tool"] not in tools:
            errors.append(f"scan-result: main job {job!r} names tool {c['tool']}, which is not in the draft")
    return errors
