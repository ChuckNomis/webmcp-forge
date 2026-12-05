"""Rules for routes (10, 10b): `navigate_to` and `available_on` name only routes the scan saw, or a proven family."""
from __future__ import annotations

from typing import Any

from .common import (_family_route_error, _norm, _norm_route, _norm_with_query, _raw_route_error, _route_too_complex,
                     _template_literal_ids)
from .context import Draft
from .families import _dom_family_errors


def route_errors(c: Draft, tool: dict[str, Any]) -> list[str]:
    """10. navigate_to and available_on: only routes the scan saw, or a proven family route."""
    name = tool["name"]
    action = tool["action"]
    site_map = c.site_map
    known_routes = c.known_routes
    known_exact_routes = c.known_exact_routes
    page_route_list = c.page_route_list
    page_exact_routes = c.page_exact_routes
    observed_with_query = c.observed_with_query
    errors: list[str] = []
    # 10. navigate_to
    # A literal id is templated the scanner's way first, like a DOM navigate url, so
    # /product/12 compares as /product/{id}.
    nav_to = action.get("navigate_to") if action["type"] == "api_call" else None
    nav_templated = _template_literal_ids(nav_to) if nav_to is not None else None
    if nav_to is not None and (
            _norm(nav_templated) not in known_routes
            or ("?" in nav_to and _norm_with_query(nav_templated) not in observed_with_query)):
        errors.append(f"{name}: navigate_to {nav_to} not observed")

    # 10b. available_on (C1): only routes the scanner saw. Only the tokens are "any value"; the
    # fixed text in a segment must match (_norm_route). The loader matches location.pathname, so
    # a route with a query or fragment could never match. An empty list is rejected by the
    # schema (and the model: "<tool>: available_on must not be empty"). A route over the
    # loader's matcher limits never matches there, so it is an error here too.
    # A {placeholder} route the scan did not make is a family of item pages (_family_route_error).
    # The route as written is checked first, also when it normalises to a known template
    # (_raw_route_error: /reservation/{id}// is /reservation/{id} normalised).
    for route in tool.get("available_on") or []:
        raw_error = _raw_route_error(name, route)
        if "?" in route or "#" in route:
            errors.append(f"{name}: available_on {route} not observed")
        elif raw_error:
            errors.append(raw_error)
        else:
            family_error = (_family_route_error(name, route, page_route_list)
                            if _norm_route(route) not in known_exact_routes else None)
            if family_error:
                errors.append(family_error)
            # A DOM family, whoever wrote it (#262). Only a page's own template frees a route from
            # the proof: a followed link to /jobs/123/ does not make /jobs/{slug}/ the scan's.
            elif (action["type"] == "dom_simulation" and "{" in route
                  and _norm_route(route) not in page_exact_routes):
                errors += _dom_family_errors(name, tool, route, site_map)
        if _route_too_complex(route):
            errors.append(f"{name}: available_on {route} is too complex")
    return errors
