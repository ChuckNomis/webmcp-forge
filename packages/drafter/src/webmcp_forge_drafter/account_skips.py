"""Account, session and never_touch tools go in `skipped` by code, not only when the model remembers (#352).

Lakeside run 3: the agent made `get_session` (GET https://api2.lakeside.example.com/api/Session)
and `check_authentication_status` (GET .../api/user/authenticated). Both read who is signed in, and
the validator said "ready to publish". Now code moves such a tool out of the draft before the check:

- what a tool reaches (`_reached`): an api_call's request path and its navigate_to, each `navigate`
  step of a dom_simulation, and both actions (`action`, and `own_action`, which the loader's
  requestSubmit() sends) of each form a form or DOM tool cites, plus every form a declarative_form's
  selector may mean, on any page. A relative action is read against its page; no action (or none
  known) is the page itself.
- refused (`refusal`): a path with an account or session segment (`is_account_path`: PersonalArea,
  personal-area, me, profile, session, or users/authenticated; compared by segment, lower case,
  letters and digits only, `..` resolved, a {{placeholder}} never counts, so /meetings is not /me),
  or a path that is or may be under a `never_touch` path of the permission file (`never_touch`: the
  CLI's --permission puts it in scan.never_touch, the explorer keeps it in scan.explorer.permission;
  matched by webmcp_forge_schema.permission.may_reach_never_touch, the publisher's rule on the path without
  its host and query: path prefix by segment, and a {{template}} read as its fixed start).
  Also refused: a log-in or sign-up tool (`_login_refusal`, #607), and an account existence check
  (`_exists_refusal`, #611: every input an email or phone, and an `exist` or `registered` word in a
  path it reaches or a key of its request's recorded answer).
- moved (`fix_answer_account_skips`, in agent.fix_draft, so on every unit's answer and on a whole
  draft): the tool and its evidence leave the draft, and so does a review note that names only
  tools that left; one `skipped` entry names what it reached, its evidence ids (flows too) and the
  tool (`GET /api/Session [r12] (tool get_session)`); a job_coverage entry that named the
  tool names that skip. The reason starts with `code: ` (validate.CODE_NOTE) and ends with
  validate.CODE_RULE_SKIP: code refuses such a tool always, so the skip covers the unit
  (validate._skip_texts reads its target), and the run goes on with no repair round.

The validator refuses the same tools too (validate_scan_result calls `refusal`), so a tool that
reaches the draft another way still can not be published.
"""

from __future__ import annotations

import re
from typing import Any, TypeVar
from urllib.parse import unquote, urljoin, urlsplit

from pydantic import BaseModel
from webmcp_forge_schema.paths import resolved, segments
from webmcp_forge_schema.permission import may_reach_never_touch
from webmcp_forge_schema.sites import split_target

from .validate import CODE_NOTE, CODE_RULE_SKIP
from .validate.common import _loose, _norm
from .validate.files import _same_form

Answer = TypeVar("Answer", bound=BaseModel)

ACCOUNT_SEGMENTS = frozenset({"personalarea", "me", "profile", "session"})
ACCOUNT_KINDS = "an account or session endpoint (personal area, login state, profile, session)"


# Path words, as the scanner's AUTH_KEYWORDS: whole English words (/signing, /registry are not), Hebrew stems.
_LOGIN = re.compile(r"(?<![a-z])(log ?in|log ?on|sign ?in)(?![a-z])|התחבר", re.IGNORECASE)
_SIGNUP = re.compile(r"(?<![a-z])(sign ?up|register|registration)(?![a-z])|הרשמ", re.IGNORECASE)
# A control that sends a one-time code, on any page: the scanner's AUTH_KEYWORDS for one.
_CODE = re.compile(r"(?<![a-z])(get code|send code|verification code|one[ -]time code|otp)(?![a-z])|קוד אימות|קוד חד פעמי", re.IGNORECASE)


def _words(route: str) -> str:
    return re.sub(r"[\W_]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", unquote(route)))


def on_login_page(item: dict[str, Any], site_map: dict[str, Any]) -> bool:
    """The page of a form or an action has a route that says log in or sign up. A sign-up word must end its part of
    the route, and the route has no {id}: /event/register-interest and /events/{id}/register are about an event."""
    page = next((p for p in site_map["pages"] if p["id"] == item["page_id"]), {})
    route = page.get("route_template") or urlsplit(page.get("url") or "").path
    return bool(_LOGIN.search(_words(route)) or "{" not in route and any(
        re.search(rf"(?:{_SIGNUP.pattern})\w*$", _words(part).strip(), re.IGNORECASE) for part in route.split("/")))


def _form_id(form: dict[str, Any]) -> tuple[Any, ...]:
    return form.get("action"), [(x.get("name"), x.get("type")) for x in form["fields"]]


def login_forms(site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """The log-in and sign-up forms: `kind_hint: "login"`, or an auth form that asks for a one-time code or is on a
    log-in or sign-up page (a "send me a code" form has no such hint). A --dry-auth scan presses every form there, so a
    contact or search form, and one that is also on another page (the footer's newsletter), does not count. Nor does a
    form with a password and another hint: the scanner saw its choice for people with no account (#608)."""
    forms = site_map.get("forms") or []
    others = [f for f in forms if not on_login_page(f, site_map)]
    code_buttons = {(a["page_id"], s) for a in site_map.get("actions") or [] if a.get("risk") == "auth" and _CODE.search(a.get("text") or "")
                    for s in _selectors(a, "selector", "css_selector")}
    def asks_code(f: dict[str, Any]) -> bool:
        return bool(_CODE.search(f"{f.get('submit_selector')} {f.get('heading')}")
                    or any((f["page_id"], s) in code_buttons for s in _selectors(f, "submit_selector", "submit_css_selector")))
    return [f for f in forms if f.get("kind_hint") == "login" or (
        (f.get("dry_auth") or f.get("risk") == "auth") and f.get("kind_hint") not in ("contact", "search")
        and not any(x.get("type") == "password" for x in f["fields"])
        and (asks_code(f) or on_login_page(f, site_map)
             and not any(_same_form(f, g) and _form_id(f) == _form_id(g) for g in others)))]


def _selectors(item: dict[str, Any], *keys: str) -> set[str]:
    return {item[k] for k in keys if item.get(k)}


def login_buttons(site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """The auth controls, pressed by the scan or not: each one of a log-in or sign-up page (log in, sign up), and one
    that asks for a one-time code on any page. Not the button of a form that is no log-in form (a newsletter's "Sign up")."""
    logins = login_forms(site_map)
    other = {(f["page_id"], s) for f in site_map.get("forms") or [] if f not in logins
             for s in _selectors(f, "submit_selector", "submit_css_selector")}
    return [a for a in site_map.get("actions") or [] if a.get("risk") == "auth"
            and (on_login_page(a, site_map) or _CODE.search(a.get("text") or ""))
            and not any((a["page_id"], s) in other for s in _selectors(a, "selector", "css_selector"))]


def is_account_path(path: str) -> bool:
    """A path (or full URL) with an account or session segment; see the module doc."""
    try:
        segs = resolved(segments(urlsplit(path).path))
    except ValueError:
        return False  # never_touch refuses an unreadable path; this rule names words only
    segs = ["" if "{" in s else re.sub(r"[^a-z0-9]", "", s.split(".", 1)[0]) for s in segs]
    return any(s in ACCOUNT_SEGMENTS or (s == "authenticated" and i and segs[i - 1] in ("user", "users"))
               for i, s in enumerate(segs))


def never_touch(site_map: dict[str, Any]) -> tuple[str, ...]:
    """The permission file's never_touch paths: the CLI's copy and the explorer's, both."""
    scan = site_map["scan"]
    record = (scan.get("explorer") or {}).get("permission") or {}
    return (*(scan.get("never_touch") or ()), *(record.get("never_touch") or ()))


def _reached(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any]) -> list[tuple[str, str]]:
    """(label, path) of each place the tool reaches; see the module doc."""
    action = tool["action"]
    if action["type"] == "api_call":
        req = action["request"]
        out = [(f"{req['method']} {split_target(req['path'])[1]}", req["path"])]
        if action.get("navigate_to"):
            out.append((f"navigate {action['navigate_to']}", action["navigate_to"]))
        return out
    out = [(f"navigate {s['url']}", s["url"]) for s in action.get("steps") or [] if s["op"] == "navigate"]
    if action["type"] in ("declarative_form", "dom_simulation"):
        # Every form the selector may mean, on any page: the loader submits the one on the page it runs on.
        selector = action.get("form_selector")
        forms = [f for f in site_map["forms"] if f["id"] in (ev.get("form_ids") or [])
                 or (selector and f.get("css_selector") == selector)]
        pages = {p["id"]: p.get("url") or "" for p in site_map["pages"]}
        for form in forms:
            page = pages.get(form["page_id"], "")
            # No action (or none known) submits to the page itself, as validate.designs._form_sends reads it.
            for url in dict.fromkeys((form.get("action") or page, form.get("own_action") or page)):
                out.append((f"form {form['id']} action {url}", urljoin(page, url)))
    return out


def _bare_path(url: str) -> str:
    return urlsplit(url).path.rstrip("/") or "/"


def _same_endpoint(a: str, b: str) -> bool:
    """Two `_loose` keys may be one endpoint: segment by segment, a template segment ({}) matches any
    (a safety check: when unsure, the same endpoint; /api/access/{} is /api/access/1)."""
    x, y = a.rstrip("/").split("/"), b.rstrip("/").split("/")
    return len(x) == len(y) and all(p == q or "{}" in (p, q) for p, q in zip(x, y))


def _login_targets(form: dict[str, Any], page: str, site_map: dict[str, Any]) -> set[str]:
    """Where a log-in form sends, as `_loose` endpoint keys: its action and own_action, the requests its
    submit sent, and (a native form with no action) its own page. A script widget has no page fallback."""
    urls = [urljoin(page, form[k]) for k in ("action", "own_action") if form.get(k)]
    if form.get("native") and not urls:
        urls = [page]
    sent = set(form.get("submit_request_ids") or [])
    urls += [r["path_template"] for r in site_map["requests"]
             if r["id"] in sent or r.get("triggered_by") == f"form:{form['id']}"]
    return {_loose(_norm(urlsplit(u).path)) for u in urls}


def _login_refusal(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any]) -> tuple[str, str] | None:
    """#607: a tool that fills, clicks or sends a log-in or sign-up form (login_forms) or presses a
    button of login_buttons, or that fills a password field of any form, or an api_call GET of a
    log-in form's page (it gets only HTML). The person logs in on the page; a tool may take them there
    with one navigate step. A form with risk auth and another job (ticketshop's waitlist: email only, or
    email and password for a customer, #608) may have a consequential tool that leaves the password empty."""
    pages = {p["id"]: p for p in site_map["pages"]}
    def url(page_id: str) -> str:
        return (pages.get(page_id) or {}).get("url") or ""
    logins = login_forms(site_map)
    action = tool["action"]
    go_there = "a tool never logs in or signs up for a person; it may take them to the page, with one navigate step"
    if action["type"] == "api_call" and action["request"]["method"] == "GET":
        path = _bare_path(action["request"]["path"])
        for f in logins:
            if _bare_path(url(f["page_id"])) == path:
                return f"GET {path}", (f"GET {path} is the page of log-in form {f['id']}: an api_call reads only "
                                       f"its HTML; {go_there}")
    # Only the forms on the pages where the tool runs (its evidence pages, the pages of the forms it
    # cites, its available_on routes): `[name="name"]` on /checkout is not the register form's field.
    cited = ev.get("form_ids") or []
    routes = set(tool.get("available_on") or [])
    # A navigate step runs the rest of the tool on that page.
    went = {_bare_path(s["url"]) for s in action.get("steps") or [] if s["op"] == "navigate" and s.get("url")}
    on = (set(ev.get("page_ids") or []) | {f["page_id"] for f in site_map["forms"] if f["id"] in cited}
          | {pid for pid, p in pages.items() if p.get("route_template") in routes
             or (p.get("route_template") and _bare_path(p["route_template"]) in went)
             or _bare_path(p.get("url") or "") in went})
    filled = set((action.get("fields") or {}).values()) | {
        s["selector"] for s in action.get("steps") or [] if s["op"] != "navigate" and s.get("selector")}
    endpoint = (_loose(_norm(split_target(action["request"]["path"])[1]))
                if action["type"] == "api_call" else None)
    # An endpoint is checked on every page: a wrong evidence page cannot hide it.
    for f in (f for f in site_map["forms"] if endpoint is not None or not on or f["page_id"] in on):
        hit = False
        if f in logins:
            if endpoint is not None:
                hit = any(_same_endpoint(endpoint, t) for t in _login_targets(f, url(f["page_id"]), site_map))
            else:
                form_sels = {f.get("css_selector"), f.get("selector")} - {None}
                own = {s for x in f["fields"] for s in (x.get("css_selector"), x.get("selector")) if s}
                own |= {f.get("submit_selector"), f.get("submit_css_selector")} - {None}
                hit = (action.get("form_selector") in form_sels
                       or (action["type"] == "declarative_form" and f["id"] in cited)
                       or any(s in own or any(s.startswith(fs + " ") for fs in form_sels) for s in filled))
        if hit:
            return f"form {f['id']}", f"form {f['id']} is a log-in or sign-up form: {go_there}"
    # A button is checked on every page too, unless the tool's own pages have another control with its selector.
    buttons = login_buttons(site_map)
    here = {s for x in [*(a for a in site_map.get("actions") or [] if a not in buttons), *site_map["forms"]] if x["page_id"] in on
            for s in _selectors(x, "selector", "css_selector", "submit_selector", "submit_css_selector")}
    for a in buttons:
        tried = {_loose(_norm(r["path_template"])) for r in site_map["requests"] if r.get("triggered_by") == f"action:{a['id']}"}
        sels = _selectors(a, "selector", "css_selector")
        if (any(_same_endpoint(endpoint, t) for t in tried) if endpoint is not None
                else filled & (sels if a["page_id"] in on else sels - here)):
            return f"action {a['id']}", f"action {a['id']} is a log-in, sign-up or one-time code button: {go_there}"
    # A password field is one on any page: its check is not scoped (a wrong evidence page cannot hide it).
    for f in site_map["forms"]:
        passwords = {s for x in f["fields"] if x.get("type") == "password"
                     for s in (x.get("css_selector"), x.get("selector")) if s}
        if passwords & filled:
            return f"form {f['id']}", f"the tool types a password into form {f['id']}: {go_there}"
    return None


def _says_exists(text: str) -> bool:
    """A word of the text (camelCase, an acronym, `-` and `_` split) starts with `exist` or is `registered`."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text))
    words = re.findall(r"[a-z]+", text.lower())
    return any(w.startswith("exist") or w == "registered" for w in words)


def _exists_refusal(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any],
                    reached: list[tuple[str, str]]) -> tuple[str, str] | None:
    """#611: every input is an email or phone number, and a path the tool reaches, or a key of the
    recorded answer of a request it cites, says exists or registered (ticketshop's POST
    /api/giftcard/check-account-exists): anyone could learn who has an account."""
    props = (tool.get("input_schema") or {}).get("properties") or {}
    if not isinstance(props, dict) or not props or not all(isinstance(s, dict) and (s.get("format") == "email" or any(
            k in n.lower() for k in ("mail", "phone", "mobile"))) for n, s in props.items()):
        return None
    never = "a tool never tells if a person has an account on the site (anyone could list its users)"
    for label, path in reached:
        # The path only: a {{placeholder}}, the query or the host name is not what the endpoint does.
        if _says_exists(re.sub(r"\{\{[^}]*\}\}", " ", urlsplit(split_target(path)[1]).path)):
            return label, f"{label} is an account existence check: {never}"
    cited = set(ev.get("request_ids") or [])
    for r in (r for r in site_map["requests"] if r["id"] in cited):
        sample = r.get("response_sample") or ""
        # shortcut: JSON keys, or a short plain answer ("User exists"); a long text body is not read
        keys = re.findall(r'"([^"]+)"\s*:', sample) or ([sample] if len(sample) <= 100 else [])
        if any(_says_exists(k) for k in keys):
            label = reached[0][0] if reached else f"request {r['id']}"
            return label, f"{label} answers if an email or phone number has an account: {never}"
    return None


def _refused(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any]) -> tuple[str, str] | None:
    touch = never_touch(site_map)
    reached = _reached(tool, ev, site_map)
    for label, path in reached:
        bare = split_target(path)[1].split("?", 1)[0].split("#", 1)[0]
        for p in touch:
            if may_reach_never_touch((p,), bare):
                return label, f"{label} is under never_touch path {p} of the permission file"
        if is_account_path(path):
            return label, f"{label} is {ACCOUNT_KINDS}"
    return _exists_refusal(tool, ev, site_map, reached) or _login_refusal(tool, ev, site_map)


def refusal(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any]) -> str | None:
    """Why code refuses the tool (the first place it reaches that is refused), or None."""
    refused = _refused(tool, ev, site_map)
    return refused and refused[1]


def _names_tool(note: str, name: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", note) is not None


def fix_answer_account_skips(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """A draft (`manifest.tools`) or a unit's answer (`tools`) without its refused tools, each one moved to
    `skipped`; the same answer when none is refused."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    tools = doc["manifest"]["tools"] if "manifest" in doc else doc.get("tools") or []
    evidence = doc.get("evidence") or {}
    gone: dict[str, str] = {}  # tool name -> its skip target
    for tool in tools:
        ev = evidence.get(tool["name"]) or {}
        refused = _refused(tool, ev, site_map)
        if refused is None:
            continue
        ids = [*ev.get("request_ids", []), *ev.get("form_ids", []), *ev.get("action_ids", []),
               *ev.get("flow_ids", [])]
        id_text = f" [{', '.join(ids)}]" if ids else ""
        target = f"{refused[0]}{id_text} (tool {tool['name']})"
        gone[tool["name"]] = target
        own_why = (_login_refusal(tool, ev, site_map), _exists_refusal(tool, ev, site_map, _reached(tool, ev, site_map)))
        why = (refused[1] if refused in own_why  # #607 and #611 say their own why
               else f"{refused[1]}: a tool never reads or changes a visitor's account or session, "
                    "nor a path the owner said never to touch")
        doc["skipped"].append({"target": target, "reason": f"{CODE_NOTE}{why} {CODE_RULE_SKIP}"})
    if not gone:
        return answer
    tools[:] = [t for t in tools if t["name"] not in gone]
    for name in gone:
        evidence.pop(name, None)
    # A note about a tool that left could stand for a note another tool of that name needs later.
    kept = [t["name"] for t in tools]
    doc["review_notes"] = [n for n in doc.get("review_notes", [])
                           if not any(_names_tool(n, g) for g in gone) or any(_names_tool(n, k) for k in kept)]
    for cover in doc.get("job_coverage") or []:
        if cover.get("tool") in gone:
            cover["skip"] = gone[cover.pop("tool")]
    return type(answer).model_validate(doc)
