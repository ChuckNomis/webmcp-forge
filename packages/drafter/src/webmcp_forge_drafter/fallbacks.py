"""#497: fallback selectors. Code, never the model, copies the site map's `fallback_css_selectors` into a read
tool's `action.fallback_selectors` (selector -> other selectors of the same element); the loader tries them when
that selector finds nothing. A tool that needs approval never gets them: a fallback could reach a different
element after a big site change, and a write must not land on the wrong one."""
from __future__ import annotations

from typing import Any

from webmcp_forge_schema.selectors import is_pure_css

FALLBACK_TYPES = ("declarative_form", "dom_simulation")


def needs_approval(tool: dict[str, Any]) -> bool:
    """The loader's rule (needsApproval in webmcp-forge-loader.js)."""
    return tool.get("consequential") is True or tool.get("requires_end_user_approval") is True


def site_fallbacks(site_map: dict[str, Any]) -> dict[str, list[str]]:
    """Each css selector of the site map -> the fallbacks that every record with that selector gives, in order.
    A record of the same selector with other fallbacks (or none) leaves only those both give."""
    seen: dict[str, list[str]] = {}

    def add(css: str | None, fallbacks: list[str] | None) -> None:
        if css:
            given = [f for f in fallbacks or [] if isinstance(f, str) and is_pure_css(f)]   # never a position path
            seen[css] = [f for f in seen[css] if f in given] if css in seen else given

    for form in site_map.get("forms") or []:
        add(form.get("css_selector"), form.get("fallback_css_selectors"))
        add(form.get("submit_css_selector"), form.get("submit_fallback_css_selectors"))
        for field in form.get("fields") or []:
            add(field.get("css_selector"), field.get("fallback_css_selectors"))
    for action in site_map.get("actions") or []:
        add(action.get("css_selector"), action.get("fallback_css_selectors"))
    return {css: found for css, found in seen.items() if found}


def tool_selectors(action: dict[str, Any]) -> list[str]:
    """The selectors a form or DOM tool runs, each once, in order."""
    if action.get("type") == "declarative_form":
        found = [action.get("form_selector"), *(action.get("fields") or {}).values()]
    elif action.get("type") == "dom_simulation":
        found = [step.get("selector") for step in action.get("steps") or []]
    else:
        found = []
    return list(dict.fromkeys(s for s in found if isinstance(s, str) and s))


def fill_fallback_selectors(doc: dict[str, Any], site_map: dict[str, Any]) -> None:
    """Write (or remove) `fallback_selectors` on every form and DOM tool of a draft, in place."""
    site = site_fallbacks(site_map)
    for tool in doc["manifest"]["tools"]:
        action = tool.get("action") or {}
        if action.get("type") not in FALLBACK_TYPES:
            continue
        wanted = {} if needs_approval(tool) else {s: site[s] for s in tool_selectors(action) if s in site}
        if wanted:
            action["fallback_selectors"] = wanted
        else:
            action.pop("fallback_selectors", None)


def fallback_errors(tool: dict[str, Any], site: dict[str, list[str]]) -> list[str]:
    """What is wrong with a tool's fallback_selectors (`site` is `site_fallbacks(site_map)`)."""
    given = (tool.get("action") or {}).get("fallback_selectors")
    if not given:
        return []
    name = tool["name"]
    if needs_approval(tool):
        return [f"{name}: fallback_selectors are only for a tool that needs no approval "
                "(the loader never uses a fallback on a write)"]
    used = set(tool_selectors(tool["action"]))
    errors = []
    for selector, fallbacks in given.items():
        if selector not in used:
            errors.append(f"{name}: fallback_selectors names {selector!r}, a selector the tool does not use")
            continue
        for fallback in fallbacks:
            if fallback not in site.get(selector, []):
                errors.append(f"{name}: fallback_selectors gives {fallback!r} for {selector!r}, which the site map does "
                              "not list for it (code writes fallback_selectors from the site map; do not write it)")
    return errors
