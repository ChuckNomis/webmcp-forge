"""The explorer's designs: the floor of a flow, a check step, a stop before Send, a read design."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.templating import path_template
from ..site_index import is_fixed_check, is_tool_design, link_field, payment_stop, stops_before_send

from .common import _loose, _norm, _origin, _routes_overlap
from .css import _SelectorIndex
from .duplicates import _is_write
from .files import _same_form


def _route_key(url: str) -> str:
    """A URL or path as a route to compare: templated the scanner's way, placeholders as {}."""
    return _norm(path_template(urlsplit(url).path or "/"))


@dataclass
class _Floor:
    """A flow whose design sets a floor for every tool that uses it (see _floor_flows)."""
    flow_id: str
    payment: bool  # stopped at payment
    consequential: bool  # the design says consequential: true
    commit: _SelectorIndex  # commit step selectors -> step id
    endpoints: set[tuple[str, str]]  # (method, normalised path) of the flow's writes
    payment_steps: _SelectorIndex  # the payment step and every step after it -> step id
    payment_routes: dict[str, str]  # a route the payment step (or a later one) went to -> step id
    payment_requests: dict[tuple[str, str], str]  # (method, normalised path) one of them sent -> step id


def _floor_flows(site_map: dict[str, Any], steps: dict[str, dict[str, Any]],
                 requests: dict[str, dict[str, Any]], origin: str) -> list[_Floor]:
    """The flows whose design a tool may never go below: a design with consequential: true, and
    every flow that stopped at payment. A tool uses such a flow when it cites it in `flow_ids`, or
    by its footprint, so not citing the flow (or skipping it) cannot hide it: a dom_simulation step
    on one of the flow's commit selectors (the selector of a step that sent a write or a request the
    guard blocked as payment or irreversible, and of its last click or check), or an api_call with the
    method and path of one of the flow's writes (not a background request). Shared steps such as a
    cookie-banner click earlier in the flow do not count. For a payment stop also: a navigate (or
    navigate_to) to a same-origin route the payment step or a later one went to, or an api_call with
    the method and path of a request one of them sent (not a background one). A route the flow was on
    before the stop, or a request it already sent before, does not count. Selectors are compared by
    selector_key (`#book` is `button#book`)."""
    pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
    floors = []
    for flow in site_map.get("flows") or []:
        tool = flow.get("tool") or {}
        payment = flow["outcome"] == "stopped_at_payment"
        if not (tool.get("consequential") or payment):
            continue
        flow_steps = [steps[s] for s in flow["steps"] if s in steps]
        commit = _SelectorIndex()
        for s in flow_steps:
            if any(_is_write(requests[r]) for r in s["request_ids"] if r in requests):
                commit.add_step(s, s["id"])
        clicks = [s for s in flow_steps if s["kind"] in ("click", "check")]
        if clicks:
            commit.add_step(clicks[-1], clicks[-1]["id"])
        writes = [requests[r] for r in flow["request_ids"] if r in requests]
        endpoints = {(r["method"], _norm(r["path_template"])) for r in writes
                     if r["method"] not in ("GET", "HEAD") and r.get("role") != "background"}
        stop = payment_stop(flow, steps, requests)
        cut = len([s for s in flow["steps"][:stop] if s in steps]) if stop is not None else len(flow_steps)
        pay_steps = _SelectorIndex()
        for s in flow_steps[cut:]:
            pay_steps.add_step(s, s["id"])
        pay_routes, pay_requests = _went_and_sent(flow, flow_steps, cut, pages, requests, origin)
        floors.append(_Floor(flow["id"], payment, bool(tool.get("consequential")), commit, endpoints,
                             pay_steps, pay_routes, pay_requests))
    return floors


def _went_and_sent(flow: dict[str, Any], flow_steps: list[dict[str, Any]], cut: int, pages: dict[str, str],
                   requests: dict[str, dict[str, Any]], origin: str
                   ) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    """Where the steps from flow_steps[cut] on went, and what they sent: (same-origin route -> step
    id, (method, normalised path) -> step id). Background requests do not count. A route the flow
    was already on before the cut (its start page, the page of each step up to and with the cut
    step, where an earlier step went), or a request an earlier step already sent, does not count:
    the tool may go there or send it for the steps before the cut."""
    before, after = flow_steps[:cut], flow_steps[cut:]
    been = {_route_key(pages.get(flow["start_page"], "/"))}
    been |= {_route_key(pages[s["page_id"]]) for s in flow_steps[:cut + 1] if s.get("page_id") in pages}
    been |= {_route_key(s["navigated_to"]) for s in before if s.get("navigated_to")}
    sent_before = {(requests[r]["method"], _norm(requests[r]["path_template"]))
                   for s in before for r in s["request_ids"] if r in requests}
    routes: dict[str, str] = {}
    sent: dict[tuple[str, str], str] = {}
    for s in after:
        nav = s.get("navigated_to")
        if nav and (not urlsplit(nav).netloc or _origin(nav) == origin) and _route_key(nav) not in been:
            routes.setdefault(_route_key(nav), s["id"])
        for r in s["request_ids"]:
            req = requests.get(r)
            if req is None or req.get("role") == "background":
                continue
            key = (req["method"], _norm(req["path_template"]))
            if key not in sent_before:
                sent.setdefault(key, s["id"])
    return routes, sent


def _reaches(path: str, key: str) -> bool:
    """A normalised path whose `{}` parts can take any value reaches the normalised key: the same
    segments, a `{}` part standing for any text and the rest kept (`/api/room/{}` reaches
    `/api/room/voucher`, `/api/room/{}.json` does not; #372)."""
    ps, ks = path.split("/"), key.split("/")
    return len(ps) == len(ks) and all(
        p == k or ("{}" in p and re.fullmatch(".+".join(map(re.escape, p.split("{}"))), k)) for p, k in zip(ps, ks))


@dataclass
class _Footprint:
    """What a tool touches, for the floors, the payment stop and the check cutoff (see _footprint)."""
    selectors: list[tuple[str, str]]  # (what it is: "step", "submit" or "field", selector)
    navigates: list[tuple[str, str]]  # ("navigate" or "navigate_to", url)
    # The requests it may send: (method, or None for any method; normalised path; in words, such as
    # "request POST /api/message" or "form #f (POST /api/message)").
    sends: list[tuple[str | None, str, str]]
    form_ids: set[str] = field(default_factory=set)  # the forms a declarative_form may submit

    def sent(self, keys: Any) -> tuple[str, Any] | None:
        """The first request it may send that is one of `keys` ((method, normalised path), a set or a
        dict): (its words, the matching key)."""
        for method, path, words in self.sends:
            for key in keys:
                if ((key[1] == path or _loose(key[1]) == _loose(path) or _reaches(path, key[1])
                     or _reaches(key[1], path))  # a recorded template reaches a literal path (read_post_paths.py)
                        and (method is None or key[0] == method)):
                    return words, key
        return None


def _sent_method(raw: str | None) -> str:
    """The method a native form submit really uses for a form method attribute: POST, DIALOG or, for
    anything else (none, empty, "put", "delete", ...), GET. Any case, as the browser matches it."""
    value = (raw or "").strip().lower()
    return "POST" if value == "post" else "DIALOG" if value == "dialog" else "GET"


def _form_sends(selector: str, form: dict[str, Any], pages_by_id: dict[str, dict[str, Any]]
                ) -> list[tuple[str | None, str, str]]:
    """The requests a native submit of `form` may send. The recorded `method` and `action` are the
    picked submit button's (its formmethod and formaction win); the loader calls requestSubmit() with
    no submitter, so the browser sends the form's own `own_method` and `own_action` (the page when it
    has none). Both count. The own method is read as the browser does (_sent_method): POST, DIALOG
    (closes its <dialog>, sends nothing, so it adds no request) or GET for anything else, so an older
    site map's raw "put" counts as GET. The recorded pair is kept as it is. A site map from before
    own_method and own_action has only the recorded pair, which may be a button's override, so the
    form's own one is not known: then the recorded path and the page's path (the form's action when
    it has none) count with any method. Stricter, never looser."""
    page_url = (pages_by_id.get(form["page_id"]) or {}).get("url") or "/"
    method = (form.get("method") or "get").upper()
    url = form.get("action") or page_url
    out = [(method, _route_key(url), f"form {selector} ({method} {urlsplit(url).path or '/'})")]
    if "own_method" in form or "own_action" in form:
        own_method = _sent_method(form.get("own_method"))
        own_url = form.get("own_action") or page_url
        if own_method != "DIALOG" and (own_method, _route_key(own_url)) != out[0][:2]:
            out.append((own_method, _route_key(own_url),
                        f"form {selector} ({own_method} {urlsplit(own_url).path or '/'}, the form's own method "
                        "and action, which the loader sends)"))
    else:
        for u in dict.fromkeys((url, page_url)):
            out.append((None, _route_key(u), f"form {selector} (any method to {urlsplit(u).path or '/'}: the "
                                             "site map has no own method and action for the form)"))
    return out


def _footprint(action: dict[str, Any], form: dict[str, Any] | None,
               pages_by_id: dict[str, dict[str, Any]]) -> _Footprint:
    """What a tool touches: a dom_simulation's step selectors (not its extract steps: a read
    touches nothing) and navigate steps; an api_call's
    navigate_to and its (method, normalised path); and for a declarative_form, the form it submits
    (`form`, found by _form_for, the same form the declarative_form checks use): the form's submit
    control (submit_css_selector and a CSS-only submit_selector), its field selectors, and the requests
    a native submit may send (_form_sends: the recorded method and action, and the form's own). A
    declarative_form whose form is not in the site map has no form part; the declarative_form checks
    refuse it already ("form_selector is not a native form")."""
    kind = action["type"]
    dom_steps = action["steps"] if kind == "dom_simulation" else []
    # An extract only reads text: it presses, fills and sends nothing, so it touches nothing here.
    selectors = [("step", st["selector"]) for st in dom_steps if st.get("selector") and st["op"] != "extract"]
    navigates = [("navigate", st["url"]) for st in dom_steps if st["op"] == "navigate" and st.get("url")]
    sends: list[tuple[str | None, str, str]] = []
    if kind == "api_call":
        req = action["request"]
        if action.get("navigate_to"):
            navigates.append(("navigate_to", action["navigate_to"]))
        sends.append((req["method"], _norm(req["path"]), f"request {req['method']} {req['path']}"))
    elif kind == "declarative_form" and form is not None:
        submits = [s for s in (form.get("submit_css_selector"), form.get("submit_selector")) if s and is_pure_css(s)]
        fields = [*action["fields"].values(), *(f.get("css_selector") for f in form["fields"])]
        selectors += [("submit", s) for s in dict.fromkeys(submits)]
        selectors += [("field", s) for s in dict.fromkeys(fields) if s]
        sends = _form_sends(action["form_selector"], form, pages_by_id)
    return _Footprint(selectors, navigates, sends, {form["id"]} if kind == "declarative_form" and form is not None else set())


@dataclass
class _CheckDesign:
    """A tool design with a fixed check step before any payment stop (see _check_designs)."""
    flow_id: str
    check_id: str  # the first fixed check step
    after: _SelectorIndex  # selectors of the check step and every later step -> step id
    routes: dict[str, str]  # a route the check step (or a later one) went to -> step id
    requests: dict[tuple[str, str], str]  # (method, normalised path) one of them sent -> step id


def _check_designs(site_map: dict[str, Any], steps: dict[str, dict[str, Any]],
                   requests: dict[str, dict[str, Any]], origin: str) -> list[_CheckDesign]:
    """The designs with a fixed check step (is_fixed_check; a check step that is a design input is a
    select step): a tool that cites one may use only the steps before its first fixed check. A
    selector the flow also used before the check stays allowed. Where the check step or a
    later one went, and what they sent, are kept too (see _went_and_sent, as for a payment stop)."""
    pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
    found = []
    for flow in site_map.get("flows") or []:
        if not is_tool_design(flow):
            continue
        stop = payment_stop(flow, steps, requests)
        ids = [sid for sid in flow["steps"] if sid in steps]
        limit = len([sid for sid in flow["steps"][:stop] if sid in steps]) if stop is not None else len(ids)
        first = next((i for i, sid in enumerate(ids[:limit]) if is_fixed_check(flow, steps[sid])), None)
        if first is None:
            continue
        earlier = _SelectorIndex()
        for sid in ids[:first]:
            if steps[sid]["kind"] != "extract":  # a read of a button before the check frees no later click on it
                earlier.add(steps[sid]["css_selector"], sid)
        after = _SelectorIndex()
        for sid in ids[first:]:
            if not earlier.same(steps[sid]["css_selector"]):
                after.add(steps[sid]["css_selector"], sid)
        routes, sent = _went_and_sent(flow, [steps[sid] for sid in ids], first, pages, requests, origin)
        found.append(_CheckDesign(flow["id"], ids[first], after, routes, sent))
    return found


def _read_designs(site_map: dict[str, Any], steps: dict[str, dict[str, Any]]) -> set[str]:
    """The ids of the tool designs whose recorded steps are all reads (extract): a job page's title,
    details and description (the explorer's read_text)."""
    out = set()
    for flow in site_map.get("flows") or []:
        kinds = [steps[sid]["kind"] for sid in flow["steps"] if sid in steps]
        if is_tool_design(flow) and kinds and all(k == "extract" for k in kinds):
            out.add(flow["id"])
    return out


def _read_design_errors(name: str, tool: dict[str, Any], ev: dict[str, Any], read_designs: set[str]) -> list[str]:
    """A tool that cites a design of reads only reads: a dom_simulation (any other action type is
    refused), every step an extract, and annotations.readOnlyHint true."""
    cited = sorted(set(ev.get("flow_ids") or []) & read_designs)
    if not cited:
        return []
    if tool["action"]["type"] != "dom_simulation":
        return [f"{name}: cites flow {cited[0]}, which only reads, so the tool is a dom_simulation of extract "
                f"steps, not a {tool['action']['type']}"]
    errors = [f"{name}: cites flow {cited[0]}, which only reads, so the tool only reads: step "
              f"{st.get('selector') or st.get('url')} is a {st['op']}, use extract"
              for st in tool["action"]["steps"] if st["op"] != "extract"]
    if tool["annotations"].get("readOnlyHint") is not True:
        errors.append(f"{name}: cites flow {cited[0]}, which only reads: set annotations.readOnlyHint true")
    return errors


def _check_design_errors(name: str, ev: dict[str, Any], fp: _Footprint,
                         designs: list[_CheckDesign]) -> list[str]:
    """A tool that cites a design with a check step ends before the check: no manifest step sets a
    box, so the steps after it (the submit) would run with the box in the wrong state. That holds
    for any action type: a step (or a declarative_form's submit control or field) on a selector used
    at or after the check, a navigate (or an api_call's navigate_to) to where those steps went, or an
    api_call or a native form submit that sends what they sent."""
    cited = set(ev.get("flow_ids") or [])
    end = "a tool from that design ends before the check (no manifest step sets the box)"
    errors: list[str] = []
    for d in designs:
        if d.flow_id not in cited:
            continue
        for what, sel in fp.selectors:
            hit = d.after.maybe(sel)
            if hit:
                errors.append(f"{name}: {what} {sel} ({hit[0]}) is at or after the check step {d.check_id} "
                              f"of flow {d.flow_id}; {end}")
        for where, url in fp.navigates:
            sid = d.routes.get(_route_key(url))
            if sid:
                errors.append(f"{name}: {where} {url} goes where flow {d.flow_id} went at or after the check step "
                              f"{d.check_id} ({sid}); {end}")
        sent = fp.sent(d.requests)
        if sent:
            errors.append(f"{name}: {sent[0]} is what flow {d.flow_id} sent at or after "
                          f"the check step {d.check_id} ({d.requests[sent[1]]}); {end}")
    return list(dict.fromkeys(errors))


def _floor_errors(name: str, tool: dict[str, Any], ev: dict[str, Any], fp: _Footprint,
                  floors: list[_Floor], owner_read: bool = False) -> list[str]:
    """The explorer's design is a floor: an editor may make a tool stricter, never looser. `fp` is
    what the tool touches (_footprint), for every action type. `owner_read`: the tool's call is a POST the
    owner lists in `read_posts`; the owner's word is above the explorer's guess that it is consequential
    (a payment stop still holds)."""
    approved = tool["consequential"] and tool.get("requires_end_user_approval") is True
    cited = set(ev.get("flow_ids") or [])
    errors: list[str] = []
    for fl in floors:
        used = any(fl.commit.maybe(sel) for _, sel in fp.selectors) or fp.sent(fl.endpoints) is not None
        pay_errors: list[str] = []
        if fl.payment:
            for what, sel in dict.fromkeys(fp.selectors):
                hit = fl.payment_steps.maybe(sel)
                if hit:
                    pay_errors.append(f"{name}: {what} {sel} is where flow {fl.flow_id} hit the payment page "
                                      f"({hit[0]}); end the action before it, the person pays on the site")
            for where, url in dict.fromkeys(fp.navigates):
                sid = fl.payment_routes.get(_route_key(url))
                if sid:
                    pay_errors.append(f"{name}: {where} {url} goes where flow {fl.flow_id} hit the payment page "
                                      f"({sid}); end the action before it, the person pays on the site")
            sent = fp.sent(fl.payment_requests)
            if sent:
                pay_errors.append(f"{name}: {sent[0]} is what flow {fl.flow_id} sent at "
                                  f"the payment page ({fl.payment_requests[sent[1]]}); a tool never sends it, the "
                                  "person pays on the site")
        if fl.flow_id not in cited and not used and not pay_errors:
            continue
        if fl.payment:
            if not approved:
                errors.append(f"{name}: flow {fl.flow_id} stopped at payment; a tool from it needs consequential: "
                              "true and requires_end_user_approval: true")
            errors += pay_errors
        elif fl.consequential and not approved and not owner_read:
            if fl.flow_id in cited:
                errors.append(f"{name}: flow {fl.flow_id}'s tool design is consequential; keep consequential: true "
                              "and requires_end_user_approval: true")
            else:
                errors.append(f"{name}: uses the steps of flow {fl.flow_id} (its selectors or its write request), "
                              "whose tool design is consequential; keep consequential: true and "
                              "requires_end_user_approval: true")
    return errors


@dataclass
class _BeforeSend:
    """A design that stopped before Send (see _before_send_designs)."""
    flow_id: str
    fields: _SelectorIndex  # the design's fill and select step selectors, and the linked fields' -> step id
    routes: set[str] | None  # the routes of the pages where those steps were recorded; None: a page is unknown
    last_field: str  # the id of its last fill or select step
    inner_clicks: _SelectorIndex  # the clicks the explorer made between its first and last field
    boxes: _SelectorIndex  # the check boxes and radio buttons of every filled form -> form id
    submits: _SelectorIndex  # the Send control of every filled form -> form id
    sends: dict[tuple[str, str], str]  # (method, route key) a filled form's submit sends -> form id
    posts_to: dict[str, str]  # route key a filled form's submit sends to (not its own page) -> form id
    forms: set[str]  # the filled forms, without a safe one (a search)


def _before_send_designs(site_map: dict[str, Any], steps: dict[str, dict[str, Any]],
                         requests: dict[str, dict[str, Any]]) -> list[_BeforeSend]:
    """The designs whose flow stopped before Send: the explorer filled a form the visitor sends
    themselves (a job application with a CV box) and stopped. The filled forms are the forms the
    design's fill and select steps link to (link_field, with its `same_in` copies), and every copy of
    one of them on another page (_same_form: the job board has one per job page). Their Send is the
    recorded submit control (submit_css_selector, a CSS-only submit_selector), what their submit
    sends (_form_sends, their submit_request_ids; a GET is a page load, not a Send) and where such a
    submit goes when that is not their own page. The linked fields' own selectors (the scanner's
    `[name="your-name"]` for the explorer's `input#your-name`) count as the design's fields too. A flow
    that stopped before the payment button is one too (stops_before_send). A radio the flow clicked in
    this form (or a copy of it) is not one of `boxes`: a click only chooses it."""
    pages_by_id = {p["id"]: p for p in site_map["pages"]}
    forms = site_map["forms"]
    found = []
    for flow in site_map.get("flows") or []:
        if not stops_before_send(flow, steps, requests):
            continue  # with or without its own tool: after same_as the second recording has none
        field_steps = [steps[s] for s in flow["steps"] if s in steps and steps[s]["kind"] in ("fill", "select")]
        if not field_steps:
            continue
        fields = _SelectorIndex()
        for s in field_steps:
            fields.add(s["css_selector"], s["id"])
        routes: set[str] | None = {pages_by_id[s["page_id"]]["route_template"] for s in field_steps
                                   if s.get("page_id") in pages_by_id}
        if any(s.get("page_id") not in pages_by_id for s in field_steps):
            routes = None  # a field step with no known page may be on any page
        ids = [s for s in flow["steps"] if s in steps]
        first, last = ids.index(field_steps[0]["id"]), ids.index(field_steps[-1]["id"])
        inner_clicks = _SelectorIndex()
        for sid in ids[first:last]:
            if steps[sid]["kind"] == "click":
                inner_clicks.add_step(steps[sid], sid)
        linked: dict[str, dict[str, Any]] = {}
        for s in field_steps:
            link = link_field(s, forms)
            if link:
                for own in (link["field"].get("css_selector"), link["field"].get("selector")):
                    if own and is_pure_css(own):
                        fields.add(own, s["id"])
                linked[link["form"]["id"]] = link["form"]
                linked.update((f["id"], f) for f in forms if f["id"] in link["same_in"])
        linked.update((f["id"], f) for f in forms if any(_same_form(f, g) for g in list(linked.values())))
        submits = _SelectorIndex()
        boxes = _SelectorIndex()
        clicked = _SelectorIndex()  # click step selectors -> the page of the click
        for sid in ids:
            if steps[sid]["kind"] == "click":
                clicked.add(steps[sid]["css_selector"], steps[sid].get("page_id"))
        sends: dict[tuple[str, str], str] = {}
        posts_to: dict[str, str] = {}
        for f in linked.values():
            form_pages = {g["page_id"] for g in linked.values() if g is f or _same_form(f, g)}
            for fld in f["fields"]:
                if fld.get("type") in ("checkbox", "radio"):
                    for own in (fld.get("css_selector"), fld.get("selector")):
                        if own and is_pure_css(own) and not (
                                fld["type"] == "radio" and form_pages & set(clicked.same(own))):
                            boxes.add(own, f["id"])
            for sel in (f.get("submit_css_selector"), f.get("submit_selector")):
                if sel and is_pure_css(sel):
                    submits.add(sel, f["id"])
            page_url = (pages_by_id.get(f["page_id"]) or {}).get("url") or "/"
            for method, key, _ in _form_sends(f.get("css_selector") or f["selector"], f, pages_by_id):
                if method in ("GET", "HEAD", "DIALOG"):
                    continue  # a GET submit only loads a page
                sends.setdefault((method or "POST", key), f["id"])  # an unknown own method: strict
                if method is not None and key != _route_key(page_url):
                    posts_to.setdefault(key, f["id"])
            for rid in f.get("submit_request_ids") or []:
                req = requests.get(rid)
                if req is not None and req["method"] not in ("GET", "HEAD"):
                    sends.setdefault((req["method"], _norm(req["path_template"])), f["id"])
        found.append(_BeforeSend(flow["id"], fields, routes, field_steps[-1]["id"], inner_clicks, boxes, submits,
                                 sends, posts_to, {f["id"] for f in linked.values() if f["risk"] != "safe"}))
    return found


def _reached_routes(tool: dict[str, Any], fp: _Footprint, steps_index: _SelectorIndex,
                    actions: list[dict[str, Any]]) -> list[str] | None:
    """Where a tool may run: its available_on, where its navigate steps go, and where a click of it
    went when the explorer (a recorded step) or the scanner (an action's result) made it. None: on
    every page (no available_on)."""
    routes = tool.get("available_on")
    if not isinstance(routes, list):
        return None
    out = [r for r in routes if isinstance(r, str)] + [_route_key(url) for _, url in fp.navigates]
    for st in (tool.get("action") or {}).get("steps") or []:
        sel = st.get("selector")
        if st.get("op") != "click" or not sel:
            continue
        out += [_route_key(s["navigated_to"]) for s in steps_index.maybe(sel) if s.get("navigated_to")]
        out += [_route_key((a.get("result") or {})["navigated_to"]) for a in actions
                if (a.get("result") or {}).get("navigated_to") and sel in (a.get("css_selector"), a.get("selector"))]
    return out


def _before_send_errors(name: str, tool: dict[str, Any], ev: dict[str, Any], fp: _Footprint,
                        designs: list[_BeforeSend], reached: list[str] | None = None) -> list[str]:
    """A tool that cites a design that stopped before Send, touches its filled form's Send (a step on
    its submit control, its request, a navigate to where it posts), or uses its fields where they
    were recorded, always asks the person and never sends the form: no step on a filled form's
    Send, no request a filled form sends, no navigate to where it posts, and, for a dom_simulation,
    no click after its last fill or select on one of the design's fields (a Send the scanner never
    recorded is still never pressed). A field selector alone holds a tool only when the tool may run
    on a route of the design's field steps (any route when it has no available_on, or a navigate
    there): the same positional selector on another page is another element."""
    approved = tool["consequential"] and tool.get("requires_end_user_approval") is True
    cited = set(ev.get("flow_ids") or [])
    action = tool["action"]
    errors: list[str] = []
    for d in designs:
        left = f"which flow {d.flow_id} filled and left for the person to send"
        sends: list[str] = []
        for what, sel in dict.fromkeys(fp.selectors):
            hit = d.submits.maybe(sel)
            if hit:
                sends.append(f"{name}: {what} {sel} is the Send of form {hit[0]}, {left}; end the action before it")
        for method, path, words in fp.sends:
            for (m, key), fid in d.sends.items():
                if (method is None or method == m) and (key in (path, _route_key(path)) or _loose(key) == _loose(path)):
                    sends.append(f"{name}: {words} sends what form {fid} sends, {left}; a tool from it never sends it")
                    break
        if (submitted := sorted(fp.form_ids & d.forms)) and not sends:   # a script may send it whatever its method says (a GET, or none)
            sends.append(f"{name}: a declarative_form submits form {submitted[0]}, {left}; use a dom_simulation that only "
                         "fills its fields")
        for where, url in dict.fromkeys(fp.navigates):
            fid = d.posts_to.get(_route_key(url))
            if fid:
                sends.append(f"{name}: {where} {url} goes where form {fid} posts, {left}; end the action before it")
        runs_there = (reached is None or d.routes is None
                      or any(_routes_overlap(r, dr) for r in reached for dr in d.routes))
        uses = runs_there and any(d.fields.maybe(sel) for _, sel in fp.selectors)
        if d.flow_id not in cited and not sends and not uses:
            continue
        if not approved:
            errors.append(f"{name}: flow {d.flow_id} stopped before Send; a tool from it needs consequential: true "
                          "and requires_end_user_approval: true")
        errors += sends
        if action["type"] == "dom_simulation":
            dom_steps = action["steps"]
            for st in dom_steps:
                hit = d.boxes.maybe(st.get("selector")) if st["op"] == "click" else []
                if hit:
                    errors.append(f"{name}: step {st['selector']} is a check box of form {hit[0]}, {left}; a tool "
                                  "from it never sets a box")
            # Only a fill or select is a field: a click, wait_for or extract on one moves nothing.
            at = [i for i, st in enumerate(dom_steps) if st["op"] in ("fill", "select") and st.get("selector")
                  and d.fields.maybe(st["selector"])]
            if at:
                for i, st in enumerate(dom_steps):
                    if st["op"] != "click" or i < at[0]:
                        continue
                    if i > at[-1]:
                        errors.append(f"{name}: step {st.get('selector')} comes after the last field of flow "
                                      f"{d.flow_id} ({d.last_field}); a tool from it stops before Send")
                    elif not d.inner_clicks.same(st.get("selector")):
                        # A click between two fields that the explorer did not make there (a Send).
                        errors.append(f"{name}: step {st.get('selector')} comes between the fields of flow "
                                      f"{d.flow_id}, where the explorer did not click; a tool from it stops before Send")
    return list(dict.fromkeys(errors))


def _merge_footprints(footprints: list[_Footprint]) -> _Footprint:
    """One footprint for all of them: what any of them touches."""
    return _Footprint(list(dict.fromkeys(s for fp in footprints for s in fp.selectors)),
                      list(dict.fromkeys(n for fp in footprints for n in fp.navigates)),
                      list(dict.fromkeys(s for fp in footprints for s in fp.sends)),
                      set().union(*(fp.form_ids for fp in footprints)))
