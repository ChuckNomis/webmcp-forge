"""Approval and risk rules: what a tool touches, chat places, proven reads, passive GETs."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import SplitResult, parse_qs, parse_qsl, unquote, urlsplit

from webmcp_forge_schema.approval import approval_level, read_post_call, says_risky, site_read_posts
from webmcp_forge_schema.sites import same_site, split_target
from webmcp_forge_schema.telemetry import analytics_host
from webmcp_forge_schema.units import url_origin

from .common import (_ACTION_QUERY_KEYS, _PLACEHOLDER, _READ_OPS, _get_verb, _loose, _names, _norm, _origin,
                     _query_texts, _query_verbs, _same_element, _same_route)
from .context import Draft
from .css import _SelectorIndex
from .designs import (_before_send_errors, _check_design_errors, _floor_errors, _footprint, _merge_footprints,
                      _reached_routes)
from .families import _family_form_errors, _family_forms, _family_missing_form_errors
from .common import _routes_overlap
from .forms import _form_for, _named_choices, _scoped_fields


_CHAT_LABEL = re.compile(r"chat|(?<![a-z])bots?(?![a-z])")


def _listed_read(req: dict[str, Any], site_map: dict[str, Any]) -> bool:
    """A recorded POST the explorer marked role read (#712: its capture matched read_posts on the whole body), while
    every grant the explorer had is still in the current site record: a request a grant matched then still matches.
    Never from the sample (cut at 2000 characters, typed values scrubbed): a narrowed grant is no read at all."""
    posts, _ = site_read_posts(site_map)
    scan = site_map.get("scan") if isinstance(site_map.get("scan"), dict) else {}
    explorer = scan.get("explorer") if isinstance(scan.get("explorer"), dict) else {}
    record = explorer.get("permission") if isinstance(explorer.get("permission"), dict) else {}
    then = record.get("read_posts") if isinstance(record.get("read_posts"), list) else []
    key = lambda e: json.dumps(e, sort_keys=True, ensure_ascii=False)  # noqa: E731
    return req["method"] not in ("GET", "HEAD") and bool(then) and {key(e) for e in then} <= {key(e) for e in posts}


def _choice_risks(step: dict[str, Any], tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any],
                  requests: dict[str, Any]) -> list[str]:
    """A `select` step on a choice of radios with no form and no submit (the scanner's loose choice form, a region
    filter) clicks the radio it chooses (the loader's planField): the form's risk counts as a click's. Not when each
    value the step can choose (its fixed value, or every value of its input's enum; no enum, no proof) is proven:
    the explorer clicked an input on that page whose label is that option's value or label, and every request of
    every such click only read (a GET, the page's own ping, or a POST the owner lists in read_posts). A request the
    guard stopped is no proof: a stopped POST to another site may be a write.
    shortcut: the clicked input is known by its tag and label, not by its group's name; record the radio's name in the
    explorer's step when a page has two choices with the same labels."""
    value = step.get("value")
    slot = re.fullmatch(r"\{\{(\w+)\}\}", value) if isinstance(value, str) else None
    if slot:
        prop = ((tool.get("input_schema") or {}).get("properties") or {}).get(slot[1]) or {}
        wanted = [str(v) for v in prop.get("enum") or []]
    else:
        wanted = [str(value)] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else []
    ids = {id(x) for x in _scoped_fields(step["selector"], tool, site_map, ev)}
    risks = []

    def reads(rid: str) -> bool:
        req = requests.get(rid)
        if req is None or req.get("blocked_reason") not in (None, "block_origin"):
            return False  # the guard stopped it for what it does (a logout, a payment): only "another host" is kept
        return (req["method"] in ("GET", "HEAD") or req.get("passive_ping") is True
                or (req.get("role") == "read" and _listed_read(req, site_map)))
    for form in site_map["forms"]:
        for field in form["fields"]:
            if (id(field) not in ids or field["type"] != "radio" or form["native"] or form.get("submit_selector")
                    or form["risk"] == "safe"):
                continue
            options = [str(o) for o in field.get("options") or []]
            labels = [str(o) for o in field.get("option_labels") or options]

            def proven(v: str) -> bool:
                names = {n.strip() for i, o in enumerate(options) if o == v
                         for n in (o, labels[i] if i < len(labels) else o) if n.strip()}
                clicks = [st for st in site_map.get("steps") or [] if st["kind"] == "click"
                          and st["page_id"] == form["page_id"] and str(st.get("css_selector") or "").startswith("input")
                          and st.get("label", "").strip() in names]
                return bool(clicks) and all(reads(r) for st in clicks for r in st["request_ids"])
            if not (wanted and all(proven(v) for v in wanted)):
                risks.append(form["risk"])
    return risks


def _proven_choice_forms(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any],
                         requests: dict[str, Any]) -> set[int]:
    """The loose choice forms (radios, no form, no submit) a tool only chooses in, each value proven a read: such a
    form cited in the evidence is that proven choice, not a write (chain-store site b27, the region filter). Only for a
    `dom_simulation` of selects, wait_for steps and extracts; each select is judged on every form its selector can mean on the
    tool's pages and the cited ones (not the cited ones only), each must be a loose "mutating" choice (irreversible
    stays), proven by _choice_risks, and every field of those forms must be a radio the tool chooses in."""
    action = tool["action"]
    steps = action.get("steps") or [] if action["type"] == "dom_simulation" else []
    selects = [st for st in steps if st["op"] == "select"]
    if not selects or steps[-1]["op"] != "extract" or any(
            st["op"] not in ("select", "extract", "wait_for") or (st["op"] == "select" and not st.get("selector")) for st in steps):
        return set()
    props = (tool.get("input_schema") or {}).get("properties") or {}
    for st in selects:  # string values only: the loader turns a value into text the JavaScript way (true, 1)
        slot = re.fullmatch(r"\{\{(\w+)\}\}", st.get("value")) if isinstance(st.get("value"), str) else None
        enum = (props.get(slot[1]) or {}).get("enum") if slot else [st.get("value")]
        if not enum or not all(isinstance(v, str) for v in enum):
            return set()
    routes = tool.get("available_on")
    pages = {p["id"]: p.get("route_template") or "" for p in site_map["pages"]}
    cited = set(ev.get("form_ids") or [])
    chosen: set[int] = set()
    out: set[int] = set()
    for st in selects:
        hits = [(f, fld) for f in site_map["forms"] for fld in f["fields"]
                if (st["selector"] in (fld.get("css_selector"), fld.get("selector")) or _named_choices(st["selector"], [fld]))
                and (f["id"] in cited or not routes or any(_routes_overlap(r, pages.get(f["page_id"], "")) for r in routes))]
        if not hits or any(f["native"] or f.get("submit_selector") or f["risk"] != "mutating" or fld["type"] != "radio"
                           for f, fld in hits):
            return set()
        if _choice_risks(st, tool, {**ev, "form_ids": list(dict.fromkeys(f["id"] for f, _ in hits))}, site_map, requests):
            return set()
        chosen |= {id(fld) for _, fld in hits}
        out |= {id(f) for f, _ in hits}
    if any(id(fld) not in chosen for f in site_map["forms"] if id(f) in out for fld in f["fields"]):
        return set()  # another field of the form: one proven radio does not clear the whole form
    return out


def _chat_host(url: str, page_origin: str) -> bool:
    """#347: `url` is on a chat or bot host of the site (bot.lakeside.example.com): a call there sends a
    message to a person or a bot. Only the host's own labels count, not the shared site name
    (api.chateau.example is fine); a host of another site is judged elsewhere (#160, #329)."""
    host, page = urlsplit(url).hostname, urlsplit(page_origin).hostname
    if not host or not page or not same_site(url, page_origin):
        return False
    own, page_labels = host.split("."), page.split(".")
    while own and page_labels and own[-1] == page_labels[-1]:
        own, page_labels = own[:-1], page_labels[:-1]
    return any(_CHAT_LABEL.search(label) for label in own)


def _chat_error(name: str, origin: str) -> str:
    return (f"{name}: {origin} is a chat or bot host; drop the tool and add a skipped entry that names "
            f"the request id and its bare path (r29 POST /chat/history) with the reason \"chat\"")


def _chat_reach_errors(name: str, ev: dict[str, Any], sels: list[str], site_map: dict[str, Any],
                       steps_index: Any, page_origin: str) -> list[str]:
    """#347: any tool whose evidence, recorded steps or touched forms lead to a request on a chat host."""
    wanted = set(sels)
    triggers = {f"form:{f['id']}" for f in site_map["forms"]
                if ({f["selector"], f.get("css_selector"), f.get("submit_selector"), f.get("submit_css_selector")}
                    | {fld.get(k) for fld in f["fields"] for k in ("selector", "css_selector")}) & wanted}
    triggers |= {f"action:{a['id']}" for a in site_map["actions"]
                 if a["id"] in (ev.get("action_ids") or []) or {a.get("selector"), a.get("css_selector")} & wanted}
    rids = set(ev.get("request_ids") or []) | {r for sel in sels for s in steps_index.maybe(sel) for r in s["request_ids"]}
    origins = {_origin(r["url"]) for r in site_map["requests"]
               if (r["id"] in rids or r.get("triggered_by") in triggers)
               and r.get("url") and _chat_host(r["url"], page_origin)}
    return [_chat_error(name, o) for o in sorted(origins)]
_ONLY_READS = ("only reads (every step is on a GET form the scanner rates safe, or opens a <summary> or "
               "accordion section, or sends only an owner-listed read POST)")


def _section_step(sel: str, tags: str = "summary|mat-expansion-panel-header") -> bool:
    """The selector's last element is a <summary> (`summary#x`, `details > summary`) or an Angular
    accordion header (`mat-expansion-panel-header#x`, #363), one selector, not a list. A click on it only
    opens or closes its section (#305): the HTML rule (the component's for the header), not a guess. Fails
    closed on what this small parser does not read: quotes, escapes, comments (`/*`), other whitespace,
    a list, or unbalanced brackets (`summary[data-x=(] > button`)."""
    if any(ch in sel for ch in ",'\"\\/\t\n\r\f"):
        return False
    depth, last = 0, 0
    for i, ch in enumerate(sel):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0 and ch in " >+~":
            last = i + 1
        if depth < 0:
            return False
    # the tag ends where the compound goes on (`.x`, `#x`, `[x]`, `:x`) or the selector ends: CSS names take
    # non-ASCII, and no strip(): it removes U+00A0, a name character in CSS (ASCII spaces already moved `last`)
    return depth == 0 and re.match(rf"(?:{tags})(?=[.#\[:]|$)", sel[last:]) is not None


def _get_form(form: dict[str, Any]) -> bool:
    """The scanner rates it safe and both ways of sending it are a GET: the picked submit's (`method`, a
    button's formmethod) and the form's own (`own_method`, what the loader's requestSubmit() sends). A
    `formmethod="get"` Preview button in a POST form is rated safe, but the form still posts. A site map
    from before `own_method` was written proves nothing."""
    return (form["risk"] == "safe" and form.get("own_method") == "GET"
            and str(form.get("method") or "get").lower() == "get")


def _sends_listed_read(sel: str, tool: dict[str, Any], site_map: dict[str, Any]) -> bool:
    """Every recorded click on `sel` (any spelling) sent an owner-listed read POST (_listed_read) and otherwise only
    the page's own pings, and each route of the tool has such a click: a region filter that fetches its branch list.
    A click that sent nothing, or names a request the map does not hold, proves nothing; nor a field of an unsafe form."""
    if not sel or any(sel in (fld.get("selector"), fld.get("css_selector")) or _same_element(sel, fld.get("css_selector") or "")
                      for f in site_map["forms"] if not _get_form(f) for fld in f["fields"]):
        return False
    steps = [s for s in site_map.get("steps") or [] if s.get("css_selector")
             and (s["css_selector"] == sel or _same_element(sel, s["css_selector"]))]
    requests = {r["id"]: r for r in site_map.get("requests") or []}
    routes = {p["id"]: p.get("route_template") for p in site_map.get("pages") or []}

    def ok(s: dict[str, Any]) -> bool:
        ids = s.get("request_ids") or []
        if s.get("kind") != "click" or any(r not in requests for r in ids):
            return False
        reqs = [requests[r] for r in ids]
        reads = [r for r in reqs if r.get("role") == "read" and _listed_read(r, site_map)]
        return bool(reads) and all(r in reads or r.get("passive_ping") for r in reqs)
    seen = {routes.get(s.get("page_id")) for s in steps}
    return bool(steps) and all(ok(s) for s in steps) and set(tool.get("available_on") or []) <= seen


def _proven_read(tool: dict[str, Any], site_map: dict[str, Any]) -> bool:
    """Code can tell the tool only reads (#243): a declarative_form of a GET form (_get_form), or a
    dom_simulation with a step on such a form whose every step that is not a read touches one (a field,
    the form, its submit or its opener). Every form with that selector counts, on any page, whatever the
    tool cites: a shared field selector may be an auto-saving field of another form. Any other step
    proves nothing: a recorded GET may be a job application (GET /apply), and a recorded click that sent
    nothing may have failed (an empty form). The one exception is a click or open on a <summary> or an
    accordion header (_section_step, #305, #363): it only opens its section, like a branch's address and hours."""
    action = tool["action"]

    def risky_control(sel: str) -> bool:
        """Any spelling of a scanner action that is not safe, or of a form submit (`#b5` for `summary#b5`)."""
        def same(o: str | None) -> bool:
            return bool(o) and (o == sel or _same_element(sel, o))
        return (any(a["risk"] != "safe" and (same(a.get("selector")) or same(a.get("css_selector")))
                    for a in site_map["actions"])
                or any(same(f.get("submit_selector")) or same(f.get("submit_css_selector")) for f in site_map["forms"]))

    def forms_of(sel: str, own: bool) -> list[dict[str, Any]]:
        return [f for f in site_map["forms"]
                if sel in (f["selector"], f.get("css_selector"))
                or (not own and (sel in (f.get("submit_selector"), f.get("submit_css_selector"),
                                         f.get("opener_selector"), f.get("opener_css_selector"))
                                 or any(sel in (fld.get("selector"), fld.get("css_selector")) for fld in f["fields"])))]

    if action["type"] == "declarative_form":
        forms = forms_of(action["form_selector"], True)
        return bool(forms) and all(_get_form(f) for f in forms)
    if action["type"] != "dom_simulation":
        return False
    touched = on_form = False
    for st in action["steps"]:
        if st["op"] in _READ_OPS:
            continue
        if st["op"] in ("click", "open") and _section_step(st.get("selector") or ""):
            if risky_control(st["selector"]):
                return False
            touched = True
            continue
        if st["op"] == "click" and _sends_listed_read(st.get("selector") or "", tool, site_map):
            if risky_control(st["selector"]):
                return False
            on_form = touched = True
            continue
        on_form = True
        forms = forms_of(st["selector"], False) if st.get("selector") else []
        if not forms or not all(_get_form(f) for f in forms):
            return False
        touched = True
    # summaries alone only open sections: they prove a read when the tool also reads something
    return touched and (on_form or any(st["op"] == "extract" for st in action["steps"]))


def _dynamic_action_errors(name: str, tool: dict[str, Any], props: dict[str, Any],
                           query: dict[str, Any]) -> list[str]:
    """B7 for a GET whose action-like query key (`?action={{what}}`) is filled from an input: the
    agent then picks the operation at call time. Fine when the value is exactly one `{{x}}` and the
    input is an enum (or const) with no destructive or logout word in it; otherwise the tool needs
    consequential and approval. A value that mixes text with a placeholder (`de{{what}}` with enum
    `["lete"]` is "delete") is judged as a free string: the enum says nothing about what is sent."""
    if tool["consequential"] and tool.get("requires_end_user_approval") is True:
        return []
    errors: list[str] = []
    for key, value in query.items():
        if str(key).casefold() not in _ACTION_QUERY_KEYS:
            continue
        for text, ph in [(text, ph) for text in _query_texts(value) for ph in _PLACEHOLDER.findall(text)]:
            schema = props.get(ph) or {}
            if not _PLACEHOLDER.fullmatch(text):
                values = None
            elif isinstance(schema.get("enum"), list):
                values = schema["enum"]
            elif "const" in schema:
                values = [schema["const"]]
            else:
                values = None
            if values is None or any(_get_verb(v if isinstance(v, str) else json.dumps(v)) for v in values):
                errors.append(f"{name}: query {key} picks the operation at call time; needs "
                              "requires_end_user_approval or an enum without destructive values")
                break
    return errors


def _sent_passively(request: dict[str, Any], all_requests: list[dict[str, Any]], actions: dict[str, Any],
                    exact: bool = False) -> bool:
    """The api_call's GET was recorded from a page load, from a control marked safe, or (not `exact`)
    from a form field, with an answer that filled a list (#670): the same path and the same query keys
    (?page=1 does not vouch for ?add=1). A {{placeholder}} in the path must fill one whole segment and
    the path needs 2 fixed segments (#615): /api/events/price/{{id}} matches /api/events/price/4100, but
    /api/{{id}} may join endpoints that behave differently."""
    target, path = split_target(request["path"])
    segments = path.split("/")
    if _PLACEHOLDER.search(path):
        fixed = [s for s in segments if s and not _PLACEHOLDER.fullmatch(s)]
        if exact or len(fixed) < 2 or any(_PLACEHOLDER.search(s) for s in fixed):
            return False
    query = request.get("query") or {}
    keys = {str(k) for k in query}
    # exact: the delete-word rule needs the very same operation, so the values must match and an
    # input value (a placeholder) never vouches for itself.
    if exact and any(_PLACEHOLDER.search(json.dumps(v)) for v in query.values()):
        return False
    for r in all_requests:
        seen_segments = urlsplit(r.get("url") or "").path.split("/")
        if r["method"].upper() != "GET" or len(seen_segments) != len(segments) or not all(
                s == t or (_PLACEHOLDER.fullmatch(t) and s) for s, t in zip(seen_segments, segments)):
            continue
        if target and url_origin(r.get("url") or "") != target:  # a full URL: the very host named (#329)
            continue
        if r.get("not_sent") or r.get("status") == 0 or r.get("role") == "blocked":  # nothing was seen to come back
            continue
        seen = parse_qsl(urlsplit(r.get("url") or "").query, keep_blank_values=True)
        if {k for k, _ in seen} != keys or (exact and len(seen) != len(keys)):  # exact: no repeated key
            continue
        if exact and {k: v for k, v in seen} != {str(k): str(v) for k, v in query.items()}:
            continue
        source, _, source_id = (r.get("triggered_by") or "").partition(":")
        if source == "page_load" or (source == "action" and (actions.get(source_id) or {}).get("risk") == "safe"):
            return True
        # #670: a GET a form's field set off (`form:<id>`) vouches when the scan saw that its answer filled
        # another list of the form; without the proof an autosave or a slow submit looks the same (#660).
        if not exact and source == "form" and (r.get("fill_source") or {}).get("filled"):
            return True
    return False


def _write_elsewhere(item: dict[str, Any], kind: str, all_requests: list[dict[str, Any]],
                     requests: dict[str, dict[str, Any]]) -> bool:
    """A cited form's or control's risk is "mutating" because of a write the scan recorded: a non-GET
    request it set off (its result, its submit list, or `triggered_by` it), or a form's declared
    non-GET method (a native post is a page load, not in `requests`). Then a GET api_call citing it
    does not send that write."""
    if item.get("risk") != "mutating":
        return False
    sent = list((item.get("result") or {}).get("request_ids") or []) + list(item.get("request_ids") or [])
    sent += list(item.get("submit_request_ids") or [])
    sent += [r["id"] for r in all_requests if r.get("triggered_by") == f"{kind}:{item['id']}"]
    if any(requests[i]["method"].upper() not in ("GET", "HEAD") for i in sent if i in requests):
        return True
    if kind == "action" and (item.get("result") or {}).get("dry_press"):
        # #615: a --dry-press keeps each same-origin write the control tried as not_sent; one with only
        # sent reads was marked "mutating" by its look, so it does not make a GET that is sent on its own a write.
        return all(i in requests and not requests[i].get("not_sent") and not requests[i].get("blocked_reason")
                   and requests[i].get("role") != "blocked" for i in sent)
    return kind == "form" and (item.get("method") or "").upper() not in ("", "GET", "HEAD")


def _dry_auth_evidence(tool: dict[str, Any], ev: dict[str, Any], c: Draft) -> bool:
    """#459: the tool is built on a --dry-auth step: it cites a pressed form or control
    (`dry_auth`), or a not_sent request one of them tried, or its api_call sends such a request
    (same method and path), cited or not. Nobody saw what such a step does. A tool that only
    opens a page (go_to_login) does not."""
    steps = tool["action"].get("steps")
    if steps and all(s["op"] == "navigate" for s in steps):
        return False
    items = ({f"form:{i}" for i, f in c.forms.items() if f.get("dry_auth")}
             | {f"action:{i}" for i, a in c.actions.items() if (a.get("result") or {}).get("dry_auth")})
    if not items:
        return False
    if any(f"form:{i}" in items for i in ev["form_ids"]) or any(f"action:{i}" in items for i in ev["action_ids"]):
        return True
    tried = [r for r in c.requests.values() if r.get("not_sent") and r.get("triggered_by") in items]
    if any(r["id"] in (ev.get("request_ids") or []) for r in tried):
        return True
    action = tool["action"]
    if action["type"] != "api_call":
        return False
    method, path = action["request"]["method"], action["request"]["path"]
    # a safety check: when unsure, the same endpoint (`_loose`, as the other safety checks)
    return any(r["method"] == method and (_same_route(r["path_template"], path)
                                          or _loose(_norm(r["path_template"])) == _loose(_norm(split_target(path)[1])))
               for r in tried)


def approval_errors(c: Draft, tool: dict[str, Any], ev: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """8. Approval and risk: what the tool touches decides consequential, approval and readOnlyHint."""
    from ..account_skips import refusal as account_refusal  # here, not at the top: it imports this module
    name = tool["name"]
    action = c.steps_index.with_options(tool["action"])
    site_map = c.site_map
    forms = c.forms
    actions = c.actions
    requests = c.requests
    pages_by_id = c.pages_by_id
    steps_index = c.steps_index
    floors = c.floors
    check_designs = c.check_designs
    before_send = c.before_send
    page_exact_routes = c.page_exact_routes
    form_selector_risk = c.form_selector_risk
    form_submit_risk = c.form_submit_risk
    action_selector_risk = c.action_selector_risk
    review_notes = c.review_notes
    expected_origin = c.expected_origin
    errors: list[str] = []
    # 8. approval rules
    # A GET api_call is judged by its own request (golden AG-01): a cited form or control whose
    # "mutating" comes from a write the scan recorded (another request than this GET) does not
    # make the read a write. Irreversible, and a "mutating" nothing in the scan explains, count.
    # Affirmative evidence that the GET only reads: the same GET (path template) was also sent on
    # its own, on a page load or by a safe control, or a form field sent it and its answer filled a
    # list (#670). The scanner marks a control "mutating" by what it looks like, so a POST next to the GET alone does not prove it (GET /api/cart/increment).
    get_call = (action["type"] == "api_call" and action["request"]["method"] == "GET"
                and _sent_passively(action["request"], site_map["requests"], actions))
    # A POST the owner lists in read_posts is a read by the owner's word, and the tool sends only that call: the
    # scanner's "mutating" guess from a cited control's words (an "add to compare" button) does not make it a write.
    # An irreversible one still counts.
    listed_call = action["type"] == "api_call" and read_post_call(action["request"], *site_read_posts(site_map))
    proven_choices = _proven_choice_forms(tool, ev, site_map, requests)
    cited = [(f"form {i}", forms[i]["risk"]) for i in ev["form_ids"] if i in forms
             and not (get_call and _write_elsewhere(forms[i], "form", site_map["requests"], requests))
             and id(forms[i]) not in proven_choices] + \
            [(f"control {i}", actions[i]["risk"]) for i in ev["action_ids"] if i in actions
             and not (get_call and _write_elsewhere(actions[i], "action", site_map["requests"], requests))
             and not (listed_call and actions[i]["risk"] == "mutating")]
    risky = [r for _, r in cited]
    # Also use what the tool really touches, so leaving an id out of the evidence cannot hide
    # an irreversible click. Actions are scoped to the evidenced pages when there are any.
    form_sels: list[str] = []
    click_sels: list[str] = []
    if action["type"] == "declarative_form":
        form_sels.append(action["form_selector"])
    elif action["type"] == "dom_simulation":
        # a wait_for only waits, as an extract only reads (the loader's READING_OPS): what the explorer's clicks on
        # that element sent (a map's own POSTs) is not this tool's
        form_sels += [st["selector"] for st in action["steps"] if st.get("selector") and st["op"] not in ("extract", "wait_for")]
        click_sels += [st["selector"] for st in action["steps"] if st["op"] in ("click", "open") and st.get("selector")]
    for sel in form_sels:
        risky += form_selector_risk.get(sel, [])
    errors += _chat_reach_errors(name, ev, list(dict.fromkeys(form_sels + click_sels)), site_map, steps_index,
                                 expected_origin)
    click_risks: list[str] = []
    for sel in click_sels:
        click_risks += [r for page_id, r in form_submit_risk.get(sel, [])  # a form's submit button
                        if not ev["page_ids"] or page_id in ev["page_ids"]]
        click_risks += [r for page_id, r in action_selector_risk.get(sel, [])
                        if not ev["page_ids"] or page_id in ev["page_ids"]]
    if action["type"] == "dom_simulation":
        for st in action["steps"]:
            if st["op"] == "select" and st.get("selector"):
                click_risks += _choice_risks(st, tool, ev, c.site_map, requests)
    risky += click_risks
    # A recorded step selector carries what that step caused on the live page: a request the
    # guard stopped as irreversible or payment is irreversible; any other non-GET is a write.
    step_writes: list[tuple[str, str]] = []
    header_not_pings = False  # #363: a header step that sent anything but passive pings proves no read
    if action["type"] == "dom_simulation":
        for sel in dict.fromkeys(form_sels):
            rids = list(dict.fromkeys(r for s in steps_index.maybe(sel) for r in s["request_ids"]))
            # #363: an accordion header's ping is excused only when every request its steps sent is one
            pings_only = all(requests.get(r, {}).get("passive_ping") for r in rids)
            header_not_pings |= not pings_only and _section_step(sel, "mat-expansion-panel-header")
            for rid in rids:
                req = requests.get(rid)
                if req is None:
                    continue
                if req.get("blocked_reason") in ("block_irreversible", "block_payment"):
                    risky.append("irreversible")
                elif req.get("passive_ping") and (_section_step(sel, "summary") or (pings_only and _section_step(sel))
                                                  or (analytics_host(req.get("url") or "")  # #552, not a mutation
                                                      and not any(g.get("operation_type") == "mutation"
                                                                  for g in req.get("graphql") or []))):
                    continue  # #305, #311, #363, #552: the page's own ping (the explorer recorder's verdict)
                elif req.get("role") == "read" and _listed_read(req, site_map):
                    continue  # the explorer judged it a listed read POST from its whole body; the record still lists it
                elif req["method"] not in ("GET", "HEAD"):
                    risky.append("mutating")
                    step_writes.append((sel, f"{req['method']} {req['path_template']}"))
    if step_writes and not tool["consequential"] and not any(_names(name, note) for note in review_notes):
        for sel, write in dict(step_writes).items():
            errors.append(f"{name}: step {sel} sent a write ({write}); mark the tool consequential "
                          "or add a review note naming it")
    # B7: some sites delete or log out on a plain GET; the scanner's link rules catch the verbs.
    # The query keys count too (`GET /cart?delete=1`), and the value of an action-like key
    # (`?action=logout`); a plain value is data (`?q=delete`), a placeholder is never judged.
    if action["type"] == "api_call" and action["request"]["method"] == "GET":
        get_path = split_target(action["request"]["path"])[1]
        query = action["request"].get("query") or {}
        path_verb = _get_verb(get_path.split("?", 1)[0])
        verbs = [path_verb] + _query_verbs(query)
        if "auth" in verbs:  # logout wins, as in get_verb_risk itself
            if path_verb != "auth":  # name the query that says it
                get_path += "?" + "&".join(f"{k}={v}" for k, v in query.items())
            errors.append(f"{name}: GET {get_path} looks like a login/logout step; put it in skipped")
        elif "irreversible" in verbs and not (get_call and _sent_passively(
                action["request"], site_map["requests"], actions, exact=True)):  # the scan saw this very GET read
            errors.append(f"{name}: GET {get_path} has a delete/cancel word and the scan never saw it "
                          "change nothing; put it in skipped or use the real write request")
        errors += _dynamic_action_errors(name, tool, props, query)
    # The same words in the address of a page the tool opens: that is a GET too. A page the scan itself opened, with
    # this very query, only reads ("how to cancel an order"), but a log-out page is never opened.
    def address(parts: SplitResult) -> tuple[str, str]:
        return unquote(parts.path).rstrip("/"), parts.query
    opened = {address(urlsplit(p["url"])) for p in site_map["pages"]}
    for url in (s["url"] for s in action.get("steps") or [] if s["op"] == "navigate" and s.get("url")):
        parts = urlsplit(url)
        query = parse_qs(parts.query, keep_blank_values=True)
        path_verb = _get_verb(parts.path)
        if path_verb == "irreversible" and address(parts) in opened:
            path_verb = None
        errors += _dynamic_action_errors(name, tool, props, query)
        if path_verb or any(_query_verbs(query)):
            errors.append(f"{name}: navigate {url} has a log-out, delete or cancel word, and opening that page may do it; "
                          "put it in skipped")
    # #352: code moves such a tool to skipped (account_skips.py); this catches one that comes another way.
    if why := account_refusal(tool, ev, site_map):
        errors.append(f"{name}: {why}; put it in skipped")
    approved = tool.get("requires_end_user_approval") is True
    if "irreversible" in risky and not (tool["consequential"] and approved):
        errors.append(f"{name}: irreversible evidence needs consequential and requires_end_user_approval")
    if _dry_auth_evidence(tool, ev, c) and not (tool["consequential"] and approved):  # #459, a GET too
        # Not "a log-in step": the model then took the "continue" click out of a ticket order (the log-in rule is #607's).
        errors.append(f"{name}: its form or button was pressed by the --dry-auth scan with every request refused, so nobody "
                      "saw what it does; keep its steps, and set consequential and requires_end_user_approval to true")
    # The explorer's design is a floor: an editor may make a tool stricter, never looser. Also
    # for a tool that does not cite the flow but uses its commit steps or its write request.
    # A declarative_form's footprint is its form's submit control, fields and request (_footprint).
    fp_form = (_form_for(action["form_selector"], tool, site_map, list(ev.get("form_ids") or []))
               if action["type"] == "declarative_form" else None)
    fp_forms = [fp_form]
    if fp_form is not None:
        # On a family route the tool also runs on the sibling pages: each needs a native form with
        # this selector (_family_missing_form_errors), their forms must agree with this one, and
        # what they touch counts too (_family_forms, _family_form_errors).
        missing = _family_missing_form_errors(name, action["form_selector"], tool, site_map, page_exact_routes)
        errors += missing
        siblings = [f for f in _family_forms(action["form_selector"], tool, site_map, page_exact_routes)
                    if f is not fp_form]
        if siblings:
            if not missing:
                errors += _family_form_errors(name, action["form_selector"], tool, [fp_form, *siblings],
                                              pages_by_id, page_exact_routes)
            fp_forms += siblings
    footprint = _merge_footprints([_footprint(action, f, pages_by_id) for f in fp_forms])
    owner_read = action["type"] == "api_call" and read_post_call(action["request"], *site_read_posts(c.site_map))
    errors += _floor_errors(name, tool, ev, footprint, floors, owner_read)
    # A design that stopped before Send: the tool asks first and never presses that form's Send.
    reached = _reached_routes(tool, footprint, steps_index, site_map["actions"])
    errors += _before_send_errors(name, tool, ev, footprint, before_send, reached)
    # A tool that cites a design with a check step ends before the check, whatever its action type.
    errors += _check_design_errors(name, ev, footprint, check_designs)
    if tool["consequential"] and not approved:
        errors.append(f"{name}: consequential tool needs requires_end_user_approval")
    # The loader asks before a click whose words say order, pay or delete (riskOfStep, on the page),
    # whatever the tool says: a tool that does not ask could then never run (a chain-store site's offers read
    # clicked "more about the models on sale in 10 payments"). The words are the scan's and the
    # explorer's for that element (any spelling a step or action may mean), on the tool's pages. Such
    # a tool asks, so the proven-read rule below leaves it alone (a <summary> with pay words too).
    on = lambda page_id: not ev["page_ids"] or page_id in ev["page_ids"]
    acts_index = _SelectorIndex()
    for a in site_map["actions"]:
        acts_index.add(a.get("css_selector") or a.get("selector"), a)
        if a.get("selector") and a.get("selector") != a.get("css_selector"):
            acts_index.add(a["selector"], a)
    asked: tuple[str, str] | None = None
    for sel in dict.fromkeys(click_sels):
        said = [st.get("label") for st in steps_index.maybe(sel) if st.get("kind") in ("click", "open") and on(st.get("page_id"))]
        said += [a.get("text") for a in acts_index.maybe(sel) if on(a.get("page_id"))]
        words = next((t for t in said if isinstance(t, str) and says_risky(t)), None)
        if words is not None:
            asked = (sel, words)
            break
    if asked is not None and not (tool["consequential"] and approved):
        errors.append(f"{name}: the loader asks the visitor before the click on {asked[0]} (its words "
                      f"{' '.join(asked[1].split())[:80]!r} say order, pay or delete), so this tool would never "
                      "run without asking; drop that step when the tool only reads, or set consequential "
                      "true and requires_end_user_approval true")
    # A non-GET call, or a click on a control that is not safe, always asks the person (#214).
    # A call is judged by its own request (approval_level, the loader's rule): only a GraphQL
    # `query` is a POST read, and a POST the owner lists in `read_posts` with a fixed path and field.
    # Which control sent it never frees it: the scanner judges labels.
    if not (tool["consequential"] and approved) and (
            (action["type"] == "api_call" and action["request"]["method"] not in ("GET", "HEAD")
             and approval_level(action, None, *site_read_posts(c.site_map))[0] != "none")
            or any(r != "safe" for r in click_risks)):
        errors.append(f"{name}: non-GET call or click on a risky control needs consequential and "
                      "requires_end_user_approval")
    # #607/#608: a form with risk auth that is not a log-in form (ticketshop's waitlist: no account, or an
    # existing customer's password) may have a tool; it sends a person's data, so it asks first.
    if action["type"] == "declarative_form" and "auth" in risky and not (tool["consequential"] and approved):
        errors.append(f"{name}: a form with risk auth (a password field) needs consequential and "
                      "requires_end_user_approval")
    # B6: the loader reads only `consequential`, so approval alone would ask nobody.
    if approved and not tool["consequential"]:
        errors.append(f"{name}: requires_end_user_approval without consequential; "
                      "the loader only asks for consequential tools")
    # B3: a visiting agent may run a read-only tool without asking. Same risk list as above.
    changes_state = (tool["consequential"] or any(r != "safe" for r in risky)
                     or (action["type"] == "api_call" and action["request"]["method"] != "GET" and not owner_read))
    if tool["annotations"].get("readOnlyHint") is True and changes_state:
        why = ", ".join(f"{item} ({r})" for item, r in cited if r != "safe")  # #660: say which cited id
        get_advice = (": a read that only sends its own GET cites that request, not the form or control around it"
                      if action["type"] == "api_call" and action["request"]["method"] == "GET" else "")
        errors.append(f"{name}: readOnlyHint true on a tool that changes state"
                      + (f"; it cites {why}{get_advice}" if why else ""))
    # On a GET api_call a missing readOnlyHint hides whether the call only reads (golden AG-01).
    # The loader turns a true hint false on a declarative_form or a non-GET api_call and never
    # fills a missing one. The model decides; code never fills it in.
    if (action["type"] == "api_call" and action["request"]["method"] == "GET"
            and not isinstance(tool["annotations"].get("readOnlyHint"), bool)):
        errors.append(f"{name}: annotations.readOnlyHint missing; a GET api_call says true (it only reads) or false")
    # #243: a tool code can prove only reads does not ask the visitor, and says so. Never when an
    # explorer design holds it stricter (its floor or its stop before Send), or a step is risky.
    loose = {k: v for k, v in tool.items() if k != "requires_end_user_approval"} | {"consequential": False}
    if (not any(r != "safe" for r in risky) and not step_writes and asked is None
            and not header_not_pings and _proven_read(tool, site_map)
            and not _floor_errors(name, loose, ev, footprint, floors)
            and not _before_send_errors(name, loose, ev, footprint, before_send, reached)):
        if tool["consequential"] or tool.get("requires_end_user_approval") is True:
            errors.append(f"{name}: {_ONLY_READS}; set consequential false, leave requires_end_user_approval "
                          "out and set annotations.readOnlyHint true")
        elif tool["annotations"].get("readOnlyHint") is not True:
            errors.append(f"{name}: {_ONLY_READS}; set annotations.readOnlyHint true")
    return errors
