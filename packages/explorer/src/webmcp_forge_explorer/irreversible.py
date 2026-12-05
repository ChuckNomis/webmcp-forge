"""What the seed's scanner marked irreversible (it books, orders, pays or deletes for real).

Example:
    irreversible_forms(seed)     # (("POST", "/reserve"),): the guard never sends these
    irreversible_buttons(seed)   # ("Order now", "Reserve"): the briefing tells the agent

Forms have a method and a path, so code can block them. Buttons (`actions`) have only their text:
the scanner never pressed them, so nobody knows the request they send. GET forms are not blocked
(a lookup such as GET /reserve/availability); the prompt rule covers them.
"""
from __future__ import annotations

from urllib.parse import quote, urljoin, urlsplit

from webmcp_forge_schema.templating import path_template

from webmcp_forge_explorer.paths import resolved, segments, url_segments

_READ_METHODS = ("GET", "HEAD", "OPTIONS")
MAX_BUTTONS = 40
MAX_BUTTON_CHARS = 60
MAX_PATH_CHARS = 100


def _template(url: str) -> str:
    """path_template without a trailing slash: /reserve and /reserve/ are the same form."""
    t = path_template(url)
    return t.rstrip("/") or "/"


def _match_template(segs: list[str]) -> str:
    """The path template of path segments read by paths.segments (each one %-encoded again, so a
    decoded "/" or "?" stays inside its segment)."""
    return _template("/" + "/".join(quote(seg, safe="") for seg in segs))


def _form_template(url: str) -> str:
    """A tagged form's action as the guard reads a path (paths.py: %-encoding, case, //, ;params,
    .. ignored), then templated: /Orders/123;v=1/cancel/ -> /orders/{id}/cancel."""
    return _match_template(resolved(segments(urlsplit(url).path)))


def irreversible_forms(site_map: dict | None) -> tuple[tuple[str, str], ...]:
    """(METHOD, path template) of every non-GET form tagged irreversible, sorted, once each.
    A relative action ("reserve") is resolved against the URL of the form's page. The path is read
    the way the guard reads a request's path (_form_template), so matches() finds another spelling."""
    pages = {p.get("id"): str(p.get("url") or "") for p in (site_map or {}).get("pages") or []}
    found = set()
    for form in (site_map or {}).get("forms") or []:
        method, action = str(form.get("method") or "").upper(), form.get("action")
        if form.get("risk") == "irreversible" and method and method not in _READ_METHODS and action:
            url = urljoin(pages.get(form.get("page_id"), ""), str(action))
            # Both readings: as written (an id with an encoded "/" or ";" stays one id) and as the
            # guard reads a path (another spelling of the same path)
            found.add((method, _template(url)))
            try:
                found.add((method, _form_template(url)))
            except ValueError:
                pass   # still %-encoded after every decode: the written reading is kept
    return tuple(sorted(found))


def irreversible_lookups(site_map: dict | None) -> tuple[str, ...]:
    """Path templates of the GET forms tagged irreversible, sorted, once each, at most MAX_BUTTONS
    of at most MAX_PATH_CHARS characters. They are not blocked
    (golden tags a lookup, GET /reserve/availability, this way); the briefing says to look first."""
    pages = {p.get("id"): str(p.get("url") or "") for p in (site_map or {}).get("pages") or []}
    found = set()
    for form in (site_map or {}).get("forms") or []:
        method, action = str(form.get("method") or "").upper(), form.get("action")
        if form.get("risk") == "irreversible" and method in _READ_METHODS and action:
            found.add(_template(urljoin(pages.get(form.get("page_id"), ""), str(action)))[:MAX_PATH_CHARS])
    return tuple(sorted(found))[:MAX_BUTTONS]


def irreversible_buttons(site_map: dict | None, limit: int = MAX_BUTTONS) -> tuple[str, ...]:
    """Texts of the buttons tagged irreversible, in seed order, once each (case and spaces
    ignored), at most `limit`."""
    seen, out = set(), []
    for action in (site_map or {}).get("actions") or []:
        text = " ".join(str(action.get("text") or "").split())[:MAX_BUTTON_CHARS]
        if action.get("risk") != "irreversible" or not text or text.lower() in seen:
            continue
        seen.add(text.lower())
        out.append(text)
        if len(out) >= limit:
            break
    return tuple(out)


def matches(forms: tuple[tuple[str, str], ...], method: str, url: str) -> bool:
    """Is this request one of the tagged forms? Its path is read as written (path_template) and
    both ways paths.url_segments gives (.. resolved and kept); any one matching counts. An unreadable URL matches when any
    form is tagged (refused rather than sent)."""
    if not forms:
        return False
    both = url_segments(url)
    if both is None:
        return True
    method = method.upper()
    return (method, _template(url)) in forms or any(
        (method, _match_template(segs)) in forms for segs in both)
