"""Code adds the tool that takes a person to the log-in or sign-up page (#626).

#607 (account_skips._login_refusal) refuses every tool that logs in or signs up, and the prompt asks
the model for `go_to_login` (or `go_to_signup`) instead. When the model leaves it out, coverage
still accepts the code skip, so the draft has no way to the page. So, on a whole draft, code adds
one tool for each log-in or sign-up page that no tool of the draft goes to yet:

- the pages: a page with a log-in or sign-up form (`kind_hint: "login"`, the #607 test) whose route
  says log in or sign up (`/login`, `/sign-in`, `/account/register`, `/הרשמה`). One tool per route; a
  route with a {placeholder} needs an input, so it gets none.
- a log-in form in a page header gets no tool: it is on every page already, and its page's route
  (`/`, `/events`) does not say log in. The same is true for a log-in form on a page such as `/admin`.
- no tool for a route that also says log out (`/login/logout`), nor for one the #352 rule refuses (an
  account or session path such as `/session/login`, a `never_touch` path): account_skips.refusal.
- already there: a `navigate` step of a dom_simulation, or an api_call's navigate_to, to that path
  (the query and a final slash do not count).
- the tool: `go_to_signup` when the route says sign up or register, else `go_to_login` (then
  `_2`, `_3` when the draft or the site itself already has the name, site_index.site_tool_names);
  a dom_simulation with one `navigate` step to the route, not
  consequential, no inputs, on every page; its evidence is the page.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote, urlsplit

from .account_skips import refusal
from .models import DraftResult
from .site_index import site_tool_names
from .validate.common import _get_verb

# Path words, as the scanner's AUTH_KEYWORDS: whole English words (/signing, /registry are not), Hebrew stems.
_LOGIN = re.compile(r"(?<![a-z])(log ?in|log ?on|sign ?in)(?![a-z])|התחבר", re.IGNORECASE)
_SIGNUP = re.compile(r"(?<![a-z])(sign ?up|register|registration)(?![a-z])|הרשמ", re.IGNORECASE)


def _path(url: str) -> str:
    return urlsplit(url).path.rstrip("/") or "/"


def _words(route: str) -> str:
    return re.sub(r"[\W_]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", unquote(route)))


def go_to_login_tools(tools: list[dict[str, Any]], site_map: dict[str, Any]) -> list[tuple[dict, dict]]:
    """(tool, evidence) for each log-in or sign-up route no tool goes to; see the module doc."""
    there = {_path(u) for t in tools for u in [
        *(s.get("url") or "" for s in t["action"].get("steps") or [] if s["op"] == "navigate"),
        t["action"].get("navigate_to") or ""] if u}
    taken = {t["name"] for t in tools} | set(site_tool_names(site_map))
    login_pages = {f["page_id"] for f in site_map.get("forms") or [] if f.get("kind_hint") == "login"}
    added: list[tuple[dict, dict]] = []
    for page in site_map.get("pages") or []:
        route = page.get("route_template") or _path(page.get("url") or "")
        words = _words(route)
        signup = bool(_SIGNUP.search(words))
        if (page["id"] not in login_pages or "{" in route or _path(route) in there
                or not (signup or _LOGIN.search(words)) or _get_verb(route) == "auth"):  # /login/logout
            continue
        base, what, verb = ("go_to_signup", "sign-up", "sign up") if signup else ("go_to_login", "log-in", "log in")
        name, number = base, 2
        while name in taken:
            name, number = f"{base}_{number}", number + 1
        tool, evidence = {
            "name": name, "description": f"Take the person to the {what} page ({route}), where they {verb} themselves.",
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"title": f"Go to the {what} page"}, "consequential": False,
            "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": route}]},
        }, {"page_ids": [page["id"]], "form_ids": [], "action_ids": [], "request_ids": [],
            "tier_reason": f"code (#626): the {what} page; the tool only opens it", "confidence": 0.9}
        if refusal(tool, evidence, site_map):
            continue  # an account or session path, or a never_touch path: the validator refuses the tool
        taken.add(name)
        there.add(_path(route))
        added.append((tool, evidence))
    return added


def fix_answer_go_to_login(answer: DraftResult, site_map: dict[str, Any]) -> DraftResult:
    """go_to_login_tools on a whole draft: a new answer when code added a tool."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    added = go_to_login_tools(doc["manifest"]["tools"], site_map)
    if not added:
        return answer
    for tool, evidence in added:
        doc["manifest"]["tools"].append(tool)
        doc["evidence"][tool["name"]] = evidence
    return DraftResult.model_validate(doc)
