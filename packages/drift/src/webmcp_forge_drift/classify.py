"""What the check may do with each tool. Pure rules, no browser.

A short story. A manifest has `get_dish` (GET /api/dish) and `join_waitlist` (POST /api/waitlist) and a form
tool `subscribe_newsletter`. The check calls `get_dish` once. It never calls `join_waitlist`, and it never submits
the form: it only looks at the page and counts how many elements the form's selectors match.

Two functions carry the safety rule:

- `call_blocker(tool)`: the reason a tool must NOT be called, or `None` when it is a plain read. Only a plain
  read is ever called: a GET `api_call` that the manifest does not mark as consequential, that needs no approval
  and no login pass, and whose address and name do not say delete, cancel or log out. Everything else (every
  other method, forms, DOM tools, bridge tools) is never called.
- `selector_checks(tool)`: what to look for on the page, for the tools that have selectors.

The rule for "plain read" is the loader's own `onlyReads` plus the manifest's approval flags (see
`loader/webmcp-forge-loader.js`), narrowed to GET `api_call` only, plus one rule of our own: the
loader trusts a GET, but the check does not call a GET that says `/delete` (a draft can be wrong). A DOM tool that
only reads is checked by its selectors, not called.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any

from webmcp_forge_schema.get_verbs import get_verb_risk

# How a selector must match (see `SelectorCheck.rule`).
ONE_FORM = "one_form"          # exactly one element, and it is a <form>
ONE = "one"                    # exactly one element
ONE_OR_GROUP = "one_or_group"  # exactly one element, or a group of radios / checkboxes with one name (the loader fills those)
SOME = "some"                  # at least one element (a list the tool reads, or something it waits for)


@dataclass(frozen=True)
class SelectorCheck:
    """One selector of a tool and how it has to match on the tool's page."""

    label: str                    # "form", "field email", "step 2 (click)": what the report says
    selector: str
    rule: str
    within: str | None = None     # a field is looked for inside this form selector
    skipped: str | None = None    # why it is not looked at (the page changes before this step)
    fallbacks: tuple[str, ...] = ()   # #497: tried in order when the selector finds nothing (a read tool only)


def needs_approval(tool: dict[str, Any]) -> bool:
    """The manifest says a person must be asked first (the loader asks too, and the check never says yes)."""
    return bool(tool.get("consequential")) or bool(tool.get("requires_end_user_approval"))


def call_blocker(tool: dict[str, Any]) -> str | None:
    """Why this tool must never be called, in plain words; `None` when it is a plain read and may be called once.

    The one gate in front of every tool call. A test keeps it honest: nothing but a GET `api_call` passes.
    """
    action = tool.get("action") or {}
    kind = action.get("type")
    if kind == "dom_simulation":
        return "DOM tool: never called, its selectors are checked"
    if kind == "declarative_form":
        return "form tool: never submitted, its selectors are checked"
    if kind == "bridge_call":
        return "bridge tool: never called (it runs the site's own code, which could change things)"
    if kind != "api_call":
        return f"tool type {kind!r} is not one the check knows, so it is never called"
    request = action.get("request") or {}
    method = str(request.get("method", "")).upper()
    path = str(request.get("path", ""))
    if method != "GET":
        return f"writes ({method} {path}): never called"
    if needs_approval(tool):
        return f"the manifest marks it consequential or as needing approval (GET {path}): never called"
    if action.get("navigate_to"):
        return f"moves the visitor to another page after the call (navigate_to, GET {path}): not called, the check stays on its page"
    risk = changes_things_by_name(tool)
    if risk:
        return f"a GET whose {risk} says it may delete, cancel or log out (GET {path}): not called, in case the draft is wrong"
    if request.get("auth") is True:
        return f"needs a logged-in visitor (GET {path}) and the check has no login yet: not called"
    return None


_PLACEHOLDER = re.compile(r"\{\{\w+\}\}")


def changes_things_by_name(tool: dict[str, Any]) -> str | None:
    """`"address"` or `"name"` when a GET tool's fixed words say it may change something, else `None`.

    The loader asks the person about such words for every method except GET (it trusts a GET), and the agent's
    validator is meant to catch a GET that changes things. The check does not rely on either: a GET called
    `/cart/delete?id=3` or `log_out` is not called. The word lists are the shared ones (`webmcp_forge_schema.get_verbs`).
    Only the manifest's fixed text counts, not the sample the check would send.
    """
    request = (tool.get("action") or {}).get("request") or {}
    address = [str(request.get("path", ""))]
    for key, value in (request.get("query") or {}).items():
        address += [str(key), str(value)]
    if any(get_verb_risk(_PLACEHOLDER.sub(" ", text)) for text in address):
        return "address"
    if get_verb_risk(str(tool.get("name", ""))):
        return "name"
    return None


def has_required_inputs(tool: dict[str, Any]) -> bool:
    schema = tool.get("input_schema") or {}
    required = schema.get("required") if isinstance(schema, dict) else None
    return bool(required)


def selector_checks(tool: dict[str, Any]) -> list[SelectorCheck]:
    """The selectors of a form or DOM tool, in the order the tool uses them. Empty for every other tool."""
    action = tool.get("action") or {}
    if action.get("type") == "declarative_form":
        checks = _form_checks(action)
    elif action.get("type") == "dom_simulation":
        checks = _dom_checks(action)
    else:
        return []
    given = action.get("fallback_selectors")
    if not isinstance(given, dict) or needs_approval(tool):   # the loader's rule: never a fallback on a write
        return checks
    return [replace(c, fallbacks=tuple(f for f in given.get(c.selector) or () if isinstance(f, str) and f)[:3])
            for c in checks]


def _form_checks(action: dict[str, Any]) -> list[SelectorCheck]:
    form = str(action.get("form_selector", ""))
    checks = [SelectorCheck("form", form, ONE_FORM)]
    fields = action.get("fields") or {}
    for name, selector in fields.items():
        checks.append(SelectorCheck(f"field {name}", str(selector), ONE_OR_GROUP, within=form))
    return checks


def _dom_checks(action: dict[str, Any]) -> list[SelectorCheck]:
    """Every step with a selector. After the first `click` the page may redraw (a wizard shows its next step), so the
    selectors after it cannot be judged from the page as it is now: they are listed as skipped, not looked at."""
    checks: list[SelectorCheck] = []
    clicked = False
    for number, step in enumerate(action.get("steps") or [], start=1):
        op = step.get("op")
        selector = step.get("selector")
        if not isinstance(selector, str):          # navigate: no selector
            continue
        label = f"step {number} ({op})"
        chooses = op == "click" and step.get("value") is not None   # #3: the selector finds the whole group
        rule = SOME if op in ("wait_for", "extract") or chooses else ONE_OR_GROUP if op in ("fill", "select") else ONE
        skipped = "comes after a click, so the page may change before it" if clicked else None
        checks.append(SelectorCheck(label, selector, rule, skipped=skipped))
        if op == "click":
            clicked = True
    return checks
