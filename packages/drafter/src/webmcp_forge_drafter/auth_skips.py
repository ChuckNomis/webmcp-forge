"""Login and logout links go in `skipped` by code, not only when the model remembers.

Silver trap AG-03: the scan did not follow GET /logout (`not_explored`, reason `auth`) and found a
"Log out" link on every page (risk `auth`). Such a link is in no unit (build_units), so no coverage
rule asks for it; only the prompt does ("put every logout or sign-out link in skipped"), and in
one live run of two the model forgot. So after the model's answer, code adds one `skipped` entry
per distinct auth link the draft does not name yet:

- the links: every same-origin `not_explored` entry with reason `auth` whose target is a URL. One
  entry per path (`http://site/logout` and `http://site/logout?next=/` are one, `/logout`). The
  query stays in the target only where the path alone does not say which link it is: on the site
  root (`/?action=logout`), and on a path a login form submits to (`/session?action=logout` when
  the login form posts to `/session`). It keeps the query pairs that say logout (a key, or the
  value of an action-like key, the validator's own GET rule), else every pair, sorted (repeated
  keys kept), so `?action=logout&mode=logout` and `?mode=logout&action=logout` are one link, and
  writes them URL-encoded (`?action=logout%26next%3Dprivate` stays one pair). An entry whose
  target is a form or an action id has no URL; an off-site URL, the bare root, and the login
  form's own submission target (same origin and path, nothing in the URL says logout) add nothing:
  that form is a unit already, and coverage asks the model to decide it.
- the ids: an action has no link target in the site map, so an auth link (role `link`, risk `auth`)
  is joined to a link by its text, squeezed to letters and digits ("Log out" -> `logout`): the
  path's last segment squeezed the same way (`/logout`, `/log-out`, `/logout.php`) or a query pair
  kept in the target. Only when exactly one link matches; with `/logout` and `/admin/logout` both
  found, a "Log out" link could be either, so both are listed by path only.
- the entry: `{"target": "/logout [a18, a31, a50]", "reason": "code: ..."}`. None when a skip
  already names it: its path (validate._route_pattern, with one optional final slash, never a
  child path: `GET /logout/` names `/logout`, `GET /logout/all` does not) and, right after it, a
  query that holds every pair it keeps, compared decoded and whole (`?action=sign+out` names
  `?action=sign%20out`; `?logout=1.5` does not name `?logout=1`; a literal `#fragment` is dropped;
  a sentence-ending full stop is tried only after the exact query), or one of its ids. So there is
  never a duplicate, and running it again adds nothing.

The reason starts with `code: ` (validate.CODE_NOTE): code wrote it, nobody decided anything, so the
validator never counts it as the skip a unit or a flow needs (validate._skip_texts). The rule that
refuses a tool for GET /logout is not touched.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, TypeVar
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit

from pydantic import BaseModel

from .validate import _ACTION_QUERY_KEYS, CODE_NOTE, _get_verb, _route_pattern

Answer = TypeVar("Answer", bound=BaseModel)

REASON = (CODE_NOTE + "a login, logout or session link (risk auth in the scan, never followed); "
          "signing in or out is never a tool")


@dataclass
class _Link:
    path: str
    # Decoded and sorted; only where the path alone does not say which link it is.
    query: tuple[tuple[str, str], ...]
    ids: list[str] = field(default_factory=list)

    @property
    def target(self) -> str:
        return self.path + ("?" + urlencode(self.query, quote_via=quote) if self.query else "")

    def words(self) -> set[str]:
        """What a link's text may be, squeezed: the last path segment, the kept query pairs."""
        last = self.path.rsplit("/", 1)[-1].split(".", 1)[0]
        return {w for w in (_squeeze(x) for x in (last, *(p for pair in self.query for p in pair))) if w}

    def named_in(self, text: str) -> bool:
        """A skip text names this link: its path (one optional final slash) and, for a link with a
        kept query, a query right after that path holding every kept pair, decoded and whole."""
        paths = [self.path] if self.path == "/" else [self.path, self.path + "/"]
        if not self.query:
            return any(_route_pattern(p).search(text) for p in paths)
        wanted = Counter(self.query)
        for p in paths:
            with_query = re.compile(_route_pattern(p).pattern + _QUERY_AFTER, re.IGNORECASE)
            for match in with_query.finditer(text):
                # A literal #fragment is not part of the query (an encoded %23 stays in its value).
                query = match.group(1).split("#", 1)[0]
                # The exact query first; a full stop that may end the sentence only as a fallback,
                # so a value that ends in "." (`?logout=1.`) still names itself.
                tries = [query, query[:-1]] if query.endswith(".") else [query]
                if any(wanted <= Counter(parse_qsl(q, keep_blank_values=True)) for q in tries):
                    return True
        return False


# The query written right after a path in a skip: up to a space, a bracket or a quote.
_QUERY_AFTER = r"\?([^\s)\]>,;\"']*)"


def _squeeze(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _place(url: str) -> tuple[str, str, str]:
    """(scheme, host, path): the path without a final slash ("/" for the root)."""
    parts = urlsplit(url)
    return parts.scheme, parts.netloc.lower(), parts.path.rstrip("/") or "/"


def _login_targets(site_map: dict[str, Any]) -> set[tuple[str, str, str]]:
    """Where each login form submits (its action, or its own page when it has none), with origin."""
    pages = {p["id"]: p.get("url") or "" for p in site_map.get("pages", [])}
    targets = set()
    for form in site_map.get("forms", []):
        if form.get("kind_hint") != "login" and form.get("risk") != "auth":
            continue
        page_url = pages.get(form.get("page_id"), "")
        url = urljoin(page_url, form["action"]) if form.get("action") else page_url
        if url:
            targets.add(_place(url))
    return targets


def _logout_pairs(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The query pairs that say logout: a key, or the value of an action-like key (validate B7)."""
    return [(k, v) for k, v in pairs if _get_verb(k) == "auth"
            or (k.casefold() in _ACTION_QUERY_KEYS and _get_verb(v) == "auth")]


def _links(site_map: dict[str, Any]) -> list[_Link]:
    scheme, host, _ = _place(site_map["scan"]["target_url"])
    login = _login_targets(site_map)
    links: dict[tuple, _Link] = {}
    for entry in site_map.get("not_explored") or []:
        url = entry.get("target") or ""
        place = _place(url)
        if entry.get("reason") != "auth" or place[0] not in ("http", "https") or place[:2] != (scheme, host):
            continue
        path = place[2]
        pairs = parse_qsl(urlsplit(url).query, keep_blank_values=True)
        path_logout, query_logout = _get_verb(path) == "auth", _logout_pairs(pairs)
        on_login_form = place in login
        if on_login_form and not (path_logout or query_logout):
            continue  # the login form's own submission target: a form unit
        query: tuple[tuple[str, str], ...] = ()
        if not path_logout and (path == "/" or on_login_form):
            query = tuple(sorted(query_logout or pairs))
            if not query:
                continue  # the bare site root
        links.setdefault((path, query), _Link(path, query))
    found = list(links.values())
    for action in site_map.get("actions", []):
        text = _squeeze(action.get("text") or "")
        if action.get("risk") != "auth" or action.get("role") != "link" or not text:
            continue
        matching = [link for link in found if text in link.words()]
        if len(matching) == 1 and action["id"] not in matching[0].ids:
            matching[0].ids.append(action["id"])
    return found


def auth_link_skips(skipped: list[dict[str, Any]], site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """The `skipped` entries code adds (see the module doc); [] when the draft names them all."""
    texts = [f"{s['target']} {s['reason']}" for s in skipped]
    added = []
    for link in _links(site_map):
        ids = [re.compile(rf"(?<![\w-]){re.escape(i)}(?![\w-])") for i in link.ids]
        if any(link.named_in(text) or any(p.search(text) for p in ids) for text in texts):
            continue
        added.append({"target": f"{link.target} [{', '.join(link.ids)}]" if link.ids else link.target,
                      "reason": REASON})
    return added


def fix_answer_auth_skips(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """auth_link_skips on the model's whole draft (DraftResult): a new answer when code added one."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    added = auth_link_skips(doc["skipped"], site_map)
    if not added:
        return answer
    doc["skipped"] += added
    return type(answer).model_validate(doc)
