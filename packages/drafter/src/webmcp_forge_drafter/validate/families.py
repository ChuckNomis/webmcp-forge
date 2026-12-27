"""Family routes (#240, #262): forms on sibling pages agree, and a DOM tool's steps hold on every page."""
from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit

from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.templating import path_template
from webmcp_forge_schema.units import same_origin
from ..site_index import checkbox_groups

from .common import _is_family_route, _routes_overlap, literal_path, sorted_query
from .coverage import _is_submit_control
from .css import selector_key
from .designs import _route_key, _sent_method
from .duplicates import _STEP_CLASS


def _family_forms(selector: str, tool: dict[str, Any], site_map: dict[str, Any],
                  known_exact_routes: set[str]) -> list[dict[str, Any]]:
    """For a declarative_form offered on a family route (/jobs/{slug}/): every form with this
    css_selector on an observed page that available_on covers. The loader submits whatever form the
    selector finds on the page, so each of these is a form the tool may send. Empty when no route
    is a family."""
    routes = tool.get("available_on") or []
    if not any(_is_family_route(r, known_exact_routes) for r in routes):
        return []
    covered = {p["id"] for p in site_map["pages"]
               if any(_routes_overlap(r, p["route_template"]) or _routes_overlap(r, path_template(p["url"]))
                      for r in routes)}
    return [f for f in site_map["forms"] if f.get("css_selector") == selector and f["page_id"] in covered]


def _family_missing_form_errors(name: str, selector: str, tool: dict[str, Any], site_map: dict[str, Any],
                                known_exact_routes: set[str]) -> list[str]:
    """A declarative_form on a family route (/jobs/{slug}/) runs on every page of the family, so each
    observed page the family covers needs a native form with this css_selector: on /jobs/c/ with no
    such form the loader stops with "form not found", and a form that is not native is not one the
    loader submits. One error per such page."""
    family = [r for r in tool.get("available_on") or [] if _is_family_route(r, known_exact_routes)]
    errors: list[str] = []
    for p in site_map["pages"]:
        route = next((r for r in family if _routes_overlap(r, p["route_template"])
                      or _routes_overlap(r, path_template(p["url"]))), None)
        if route is None or any(f["page_id"] == p["id"] and f.get("css_selector") == selector and f.get("native")
                                for f in site_map["forms"]):
            continue
        errors.append(f"{name}: form_selector {selector} finds no native form on {p['route_template']} ({p['id']}), "
                      f"a page {route} covers; the loader would not find the form there: list the pages' own routes")
    return errors


def _form_shape(form: dict[str, Any], pages_by_id: dict[str, dict[str, Any]]
                ) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """What a form sends, as words, and its field names: (("POST to its own page",), ("email", ...)).
    An action that is the form's own page (any #fragment, `/jobs/a/#wpcf7-f139-...`) is "its own
    page", so job pages that each post to themselves have one shape. The action's query stays, its
    keys in any order (`?operation=send` and `?operation=delete` are two forms; `?a=1&b=2` and
    `?b=2&a=1` one), but the values of a repeated key in their own order
    (`?operation=send&operation=delete` and `?operation=delete&operation=send` are two). Both
    the recorded method and action and the form's own (the loader sends that one, see _form_sends)
    count."""
    page_url = (pages_by_id.get(form["page_id"]) or {}).get("url") or "/"
    page = urlsplit(page_url)

    def target(url: str | None) -> str:
        u = urlsplit(url or page_url)
        same_host = not u.netloc or u.netloc == page.netloc
        # Keys sorted, but a repeated key keeps the order of its values (a stable sort by key):
        # a server may read the first `operation` or the last one.
        query = urlencode(sorted(parse_qsl(u.query, keep_blank_values=True), key=lambda kv: kv[0]))
        query = f"?{query}" if query else ""
        if same_host and unquote(u.path or "/").rstrip("/") == unquote(page.path or "/").rstrip("/"):
            return "to its own page" + query
        return ("" if same_host else u.netloc) + _route_key(url or page_url) + query

    sends = [f"{(form.get('method') or 'get').upper()} {target(form.get('action'))}"]
    if "own_method" in form or "own_action" in form:
        sends.append(f"{_sent_method(form.get('own_method'))} {target(form.get('own_action'))}")
    return tuple(dict.fromkeys(sends)), tuple(sorted(fld["name"] for fld in form["fields"]))


def _family_form_errors(name: str, selector: str, tool: dict[str, Any], forms: list[dict[str, Any]],
                        pages_by_id: dict[str, dict[str, Any]], known_exact_routes: set[str]) -> list[str]:
    """The forms a declarative_form on a family route may submit (the one it checks first, then
    _family_forms) must agree on what they send and on their fields: /jobs/apply-now/ may reuse
    #contact-form for a payment. A page published later is not seen here (planned: a runtime check
    in the loader)."""
    shapes: dict[tuple[tuple[str, ...], tuple[str, ...]], dict[str, Any]] = {}
    for f in forms:
        shapes.setdefault(_form_shape(f, pages_by_id), f)
    if len(shapes) < 2:
        return []
    family = ", ".join(r for r in tool.get("available_on") or [] if _is_family_route(r, known_exact_routes))

    def words(shape: tuple[tuple[str, ...], tuple[str, ...]], f: dict[str, Any]) -> str:
        route = (pages_by_id.get(f["page_id"]) or {}).get("route_template", "?")
        return f"{f['id']} on {route} sends {' or '.join(shape[0])} with fields {', '.join(shape[1])}"

    (sa, fa), (sb, fb) = list(shapes.items())[:2]
    return [f"{name}: form_selector {selector} is not the same form on every page {family} covers: "
            f"{words(sa, fa)}; {words(sb, fb)}; a page published later may differ too: list the pages' own routes"]


# The proof that a dom_simulation's steps hold on every page of a family route (#240, #262).

def _literal_target(form: dict[str, Any], pages_by_id: dict[str, dict[str, Any]]) -> tuple[Any, ...]:
    """What a form sends, literally, and the control that submits it: each method with its resolved
    action (path as written, validate's literal_path; query keys sorted, validate's sorted_query; only
    the #fragment is dropped), the recorded one and the form's own, then submit_css_selector and
    submit_selector. An action whose path is exactly the path of the form's own page is "its own
    page", so job pages that each post to themselves agree. Exactly: /jobs/c/ posting to /jobs/c
    (no slash) or to /jobs/%63/ is not its own page. Unlike _form_shape no id is templated:
    POST /api/actions/101 and /api/actions/202 are two handlers."""
    page_url = (pages_by_id.get(form["page_id"]) or {}).get("url") or "/"
    page = urlsplit(page_url)

    def target(url: str | None) -> str:
        u = urlsplit(urljoin(page_url, url or page_url))
        same_origin = (u.scheme, u.netloc) == (page.scheme, page.netloc)
        query = sorted_query(u.query)
        query = f"?{query}" if query else ""
        if same_origin and literal_path(u.path) == literal_path(page.path):
            return "its own page" + query
        return ("" if same_origin else f"{u.scheme}://{u.netloc}") + literal_path(u.path) + query

    sends = [f"{(form.get('method') or 'get').upper()} {target(form.get('action'))}"]
    if "own_method" in form or "own_action" in form:
        sends.append(f"{_sent_method(form.get('own_method'))} {target(form.get('own_action'))}")
    return (*dict.fromkeys(sends), form.get("submit_css_selector"), form.get("submit_selector"))


def _recorded_on_siblings(tool: dict[str, Any], members: list[str], site_map: dict[str, Any]) -> bool:
    """A dom_simulation tool's steps were recorded by the explorer on a page of every member route:
    some flow has, on that page and in order, a step of the same class (fill, select or check / click) on
    the same selector (selector_key) for each tool step. Only pure CSS selectors, and no navigate
    step (a literal URL would point every sibling at one page). Two recordings prove the selectors
    on two pages; the family then also covers pages nobody opened, as for a declarative_form."""
    tool_steps = (tool.get("action") or {}).get("steps") or []
    wanted = []
    for st in tool_steps:
        sel, cls = st.get("selector"), _STEP_CLASS.get(st.get("op"))
        if cls is None or not isinstance(sel, str) or not is_pure_css(sel):
            return False
        wanted.append((cls, selector_key(sel)))
    if not wanted:
        return False
    steps = {s["id"]: s for s in site_map.get("steps") or []}
    page_route = {p["id"]: {p["route_template"], path_template(p["url"])} for p in site_map["pages"]}
    for member in members:
        found = False
        for flow in site_map.get("flows") or []:
            # a recorded check proves a select step on the box (#264), never a click
            recorded = [(_STEP_CLASS.get("select" if s["kind"] == "check" else s["kind"]), selector_key(s["css_selector"]))
                        for s in (steps.get(sid) for sid in flow["steps"])
                        if s is not None and member in page_route.get(s.get("page_id") or "", set())]
            it = iter(recorded)
            if all(w in it for w in wanted):  # in order, gaps allowed (a left-out cookie click)
                found = True
                break
        if not found:
            return False
    return True


def _form_parts(form: dict[str, Any], groups: list[tuple[str, list[dict[str, Any]]]]) -> dict[str, tuple[str, Any]]:
    """What each selector of a form is: ("field", what it holds) for a field or a checkbox group (None
    when a selector holds 2 fields: unclear), ("control", None) for its opener or Send. A checkbox or
    radio holds its options too: #Filter-brand-1 is Oakline on one page and Radius on another; a field
    also holds whether it is hidden (a trap) or sensitive (a card field)."""
    parts: dict[str, tuple[str, Any]] = {}
    for fld in form["fields"]:
        sel = fld.get("css_selector")
        if sel:
            choice = tuple(fld.get("options") or ()) if fld.get("type") in ("checkbox", "radio") else ()
            what = (fld.get("name"), fld.get("type"), choice, bool(fld.get("hidden")), bool(fld.get("sensitive")))
            parts[sel] = ("field", None if sel in parts else what)
    for sel, boxes in groups:  # the boxes' values may differ per page, a trap or a card field may not
        parts[sel] = ("field", ("group", sel, tuple(sorted({(bool(b.get("hidden")), bool(b.get("sensitive"))) for b in boxes}))))
    for sel in (form.get("opener_css_selector"), form.get("submit_css_selector"), *(form.get("outer_opener_selectors") or ())):
        if sel:
            parts[sel] = ("control", None)
    return parts


def _scanned_on_family(tool: dict[str, Any], family: str, site_map: dict[str, Any]) -> bool:
    """A dom_simulation tool whose steps all work on one native form that the scan saw on every
    observed page the family covers (#240: a shop's filter drawer on each collection page): the same
    form css_selector on each page, each fill/select step on a field (or a checkbox group, site_index's
    checkbox_groups) that holds the same thing on each page, and each open/click step on the form's
    opener or Send, and each copy has the same risk, kind and literal target (_literal_target). Pure
    CSS only. A covered page where the scan recorded no form at all, and no control on one of the
    tool's selectors (an error page), is let through:
    the tool stops at its first step there and changes nothing; 2 or more pages must have the form. Like a declarative_form family, it then also covers pages published later,
    which nobody saw."""
    steps = (tool.get("action") or {}).get("steps") or []
    wanted = []
    for st in steps:
        sel, op = st.get("selector"), st.get("op")
        if op not in ("open", "click", "fill", "select") or not isinstance(sel, str) or not is_pure_css(sel):
            return False
        wanted.append((sel, "control" if op in ("open", "click") else "field"))
    covered = [p["id"] for p in site_map["pages"]
               if any(_routes_overlap(family, r) for r in (p["route_template"], path_template(p["url"])))]
    if not wanted or len(covered) < 2:
        return False
    groups: dict[int, list[tuple[str, list[dict[str, Any]]]]] = {}
    for sel, members in checkbox_groups(site_map).items():
        for form, boxes in members:
            groups.setdefault(id(form), []).append((sel, boxes))
    native = [f for f in site_map["forms"] if f.get("native") and f.get("css_selector")]
    with_forms = {f["page_id"] for f in site_map["forms"]}
    # a page with a recorded control on a tool selector is not an error page either
    with_forms |= {a.get("page_id") for a in site_map["actions"] if a.get("css_selector") in {sel for sel, _ in wanted}}
    pages_by_id = {p["id"]: p for p in site_map["pages"]}
    for css in {f["css_selector"] for f in native if f["page_id"] in covered}:
        seen, holding = None, 0
        for page_id in covered:
            here = [f for f in native if f["page_id"] == page_id and f["css_selector"] == css]
            if not here and page_id not in with_forms:
                continue  # a page with no form at all (an error page): the tool stops at its first step
            if len(here) != 1:
                break
            parts = _form_parts(here[0], groups.get(id(here[0]), []))
            # the same risk, kind and literal target on every page: no copy places an order or sends elsewhere
            # (not the submit control: its positional path moves with the layout; a click on it is a step above)
            got = [(here[0].get("risk"), here[0].get("kind_hint"), _literal_target(here[0], pages_by_id)[:-2]),
                   *(parts.get(sel) for sel, _ in wanted)]
            if any(g is None or g[0] != kind or (kind == "field" and g[1] is None)
                   for g, (_, kind) in zip(got[1:], wanted)) or (seen is not None and got != seen):
                break
            seen, holding = got, holding + 1
        else:
            if holding >= 2:
                return True
    return False


def _click_is_a_covered_send(tool: dict[str, Any], family: str, site_map: dict[str, Any]) -> bool:
    """A click of the tool is the recorded Send (submit_css_selector, a CSS-only submit_selector) of
    a form on an observed page the family covers: there the click would send that form. The same
    element either way round (_is_submit_control): `button.open-cv` is the Send `.open-cv`."""
    clicks = [st["selector"] for st in (tool.get("action") or {}).get("steps") or []
              if st.get("op") == "click" and isinstance(st.get("selector"), str)]
    covered = {p["id"] for p in site_map["pages"]
               if any(_routes_overlap(family, r) for r in (p["route_template"], path_template(p["url"])))}
    return any(_is_submit_control(sel, form) for form in site_map["forms"] if form["page_id"] in covered
               for sel in clicks)


def _dom_family_errors(name: str, tool: dict[str, Any], route: str, site_map: dict[str, Any]) -> list[str]:
    """A dom_simulation on a family route (/collections/{slug}) runs on every page the family covers,
    also pages published later, so the scan must prove its steps hold there, whoever wrote the route
    (#262; family_routes.py collapses routes on the same proof): the explorer recorded the steps on 2
    or more of the routes it covers (_recorded_on_siblings), or the scan saw one form with them on
    every covered page (_scanned_on_family). And no click of the tool may be a covered form's Send."""
    # Each page by its URL templated today: a map from before a templating change may give sibling
    # pages one old route_template (/{id}/{id2}/), which would count them as one. A page counts once,
    # decoded and without its trailing slash (as _family_route_error): /jobs/%61/ is /jobs/a/.
    covered = list(dict.fromkeys(path_template(p["url"]) for p in site_map["pages"]
                                 if _routes_overlap(route, p["route_template"])
                                 or _routes_overlap(route, path_template(p["url"]))))
    recorded = len({unquote(r).rstrip("/") for r in covered if _recorded_on_siblings(tool, [r], site_map)})
    errors = []
    if recorded < 2 and not _scanned_on_family(tool, route, site_map):
        errors.append(f"{name}: available_on {route} is a family route, but the scan does not prove the tool's steps "
                      "on its pages: neither recorded by the explorer on 2 of them nor one form with every selector "
                      "seen on each page it covers; list the pages' own routes")
    if _click_is_a_covered_send(tool, route, site_map):
        errors.append(f"{name}: available_on {route} is a family route, but on a page it covers a click of the tool "
                      "is a form's Send; list the pages' own routes")
    return errors
