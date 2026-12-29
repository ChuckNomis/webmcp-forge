"""Deterministic anti-hallucination checks: every claim in a scan-result must trace to the site-map."""
from __future__ import annotations

from typing import Any

from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.rescan import rescan_errors
from webmcp_forge_schema.sites import endpoint_allowlist_for
from ..fallbacks import fallback_errors, site_fallbacks
from ..site_index import owner_tool, site_tool_names

from .api import _api_limit_errors, _api_version_errors, _ending_errors, api_call_errors, bridge_call_errors, input_name_errors
from .approval import _sent_passively, approval_errors
from .auth import _auth_errors, _auth_evidence_errors
from .common import (_routes_overlap, CODE_FORM_SKIP, CODE_NOTE, CODE_RULE_SKIP, _ACTION_QUERY_KEYS, _get_verb, _norm, _norm_route,
                     _off_site, _route_pattern, _same_route, _skip_texts)
from .context import draft_context
from .coverage import (_api_call_submits, _preparation_errors, _sends_a_listed, coverage_errors,
                       flow_coverage_errors, job_errors)
from .css import _SelectorIndex, selector_key
from .declarative import declarative_form_errors
from .designs import (_Footprint, _check_design_errors, _check_designs, _floor_errors, _floor_flows, _footprint,
                      _merge_footprints, _read_design_errors)
from .dom import dom_simulation_errors
from .duplicates import (_action_signature, _allowed_choices, _covered_errors, _option_tool_errors, covered_tools,
                         duplicate_action_errors, same_request_errors)
from .families import (_click_is_a_covered_send, _family_form_errors, _family_forms, _family_missing_form_errors,
                       _literal_target, _recorded_on_siblings, _scanned_on_family)
from .forms import _WHOLE_PLACEHOLDER, _form_for
from .routes import route_errors
from .steps import _OPS_FOR_KIND, _walk_recorded
from webmcp_forge_schema.approval_text import approval_text_errors
from webmcp_forge_schema.extract_attributes import secret_attribute_errors

from .text import _name_tool_errors, _schema_texts, input_and_text_errors, placeholder_errors


def validate_scan_result(result: dict[str, Any], site_map: dict[str, Any], *, whole_draft: bool = True) -> list[str]:
    """Every error, each starting with the tool name or `scan-result:`; [] means clean.

    `whole_draft=False` checks part of a draft (the tools of one unit, in the unit flow): the rules
    that look at the whole site (coverage, card-page preparation tools) are left out.
    """
    # 1. JSON-schema errors; later checks need a well-formed document. An error inside a tool starts
    # with the tool's name (`select_checkout_slot: $.manifest.tools[31]: ...`), so the unit flow can
    # send it back to the unit that wrote the tool.
    errors = _name_tool_errors(validate_doc("scan-result", result), result)
    if errors:
        return errors

    c = draft_context(result, site_map)
    tools, evidence = c.tools, c.evidence

    # 7. Origins and site id.
    for origin in result["manifest"]["origins"]:
        if origin != c.expected_origin:
            errors.append(f"scan-result: origin {origin} not same-origin")
    # B5: the loader refuses to run on a page whose origin is not listed.
    if result["manifest"]["origins"] != [c.expected_origin]:
        errors.append(f"scan-result: origins must be exactly [{c.expected_origin}]")
    # #329: code fills it with the hosts of the site that the tools call; nothing else is allowed.
    wanted = endpoint_allowlist_for(tools)
    if result["manifest"]["endpoint_allowlist"] != wanted:
        errors.append(f"scan-result: endpoint_allowlist must be exactly the other hosts of the site the tools call "
                      f"({wanted}); found {result['manifest']['endpoint_allowlist']}")
    if result["manifest"]["site_id"] != result["scan"]["site_id"]:
        errors.append("scan-result: manifest.site_id does not equal scan.site_id")

    errors += _auth_errors(result["manifest"])
    errors += _auth_evidence_errors(result, site_map)

    # 2. Names and evidence ids.
    fallbacks = site_fallbacks(site_map)   # #497
    seen: set[str] = set()
    for tool in tools:
        if tool["name"] in seen:
            errors.append(f"scan-result: duplicate tool name {tool['name']}")
        seen.add(tool["name"])

    for tool in tools:
        name = tool["name"]
        action = tool["action"]
        props = tool["input_schema"].get("properties", {})
        shape_ok = isinstance(props, dict) and all(isinstance(v, dict) for v in props.values())
        if not shape_ok:
            errors.append(f"{name}: input_schema.properties must be an object of schemas")
            props = {}
        ev = evidence.get(name)
        if ev is None:
            errors.append(f"{name}: no evidence entry")
            ev = {"page_ids": [], "form_ids": [], "action_ids": [], "request_ids": []}
        kinds = {"page_ids": ("page", c.pages_by_id), "form_ids": ("form", c.forms),
                 "action_ids": ("action", c.actions), "request_ids": ("request", c.requests),
                 "flow_ids": ("flow", c.flows_by_id), "step_ids": ("step", c.steps_by_id)}
        for key, (kind, table) in kinds.items():
            for item_id in ev.get(key) or []:  # flow_ids and step_ids are optional
                if item_id not in c.all_ids:
                    errors.append(f"{name}: evidence id {item_id} not in site-map")
                elif item_id not in table:
                    errors.append(f"{name}: evidence id {item_id} in {key} is not a {kind}")

        # 3, 4, 5, 9 + 12: the rules of the action's type
        if action["type"] == "api_call":
            errors += api_call_errors(c, tool, ev, props, shape_ok)
        elif action["type"] == "declarative_form":
            errors += declarative_form_errors(c, tool, ev, props)
        elif action["type"] == "dom_simulation":
            errors += dom_simulation_errors(c, tool, ev, props)
        elif action["type"] == "bridge_call":
            errors += bridge_call_errors(c, tool)
        if c.editor:
            errors += _read_design_errors(name, tool, ev, c.read_designs)
        errors += input_name_errors(name, props, (action.get("request") or {}).get("path") or "")
        errors += placeholder_errors(tool, props)
        errors += approval_text_errors(tool)          # #105: the plain words of the Allow? box
        errors += secret_attribute_errors(tool)       # #735: an extract never reads a secret-like attribute
        errors += approval_errors(c, tool, ev, props)
        errors += route_errors(c, tool)
        errors += input_and_text_errors(tool, props)
        errors += fallback_errors(tool, fallbacks)

    errors += duplicate_action_errors(tools)
    errors += same_request_errors(tools, site_map, c.expected_origin)
    errors += _option_tool_errors(tools, site_map)
    for name in evidence:
        if name not in seen:
            errors.append(f"scan-result: evidence for unknown tool {name}")
    if whole_draft:
        errors += _preparation_errors(result, site_map)
        errors += coverage_errors(result, site_map)
        errors += flow_coverage_errors(result, site_map)
        errors += _covered_errors(result, site_map)
        errors += job_errors(result, site_map)
        errors += _api_version_errors(result)
    # #56: the shared check; the hash is the CLI's, made from the file (the run may fill the map in memory).
    errors += rescan_errors(result, site_map, check_hash=False)
    taken = set(site_tool_names(site_map))
    errors += [f"{t['name']}: the site already registers a tool named {t['name']}; pick another name, or skip "
               "the job when the site's own tool does it" for t in result["manifest"]["tools"] if t["name"] in taken]
    # #495: the browser registers a form with a toolname itself; a tool of ours on it is a second copy
    owned = {f["id"]: name for f in site_map["forms"] if (name := owner_tool(f))}
    routes_by_page = {pg["id"]: pg["route_template"] for pg in site_map["pages"]}
    for t in result["manifest"]["tools"]:
        ev_forms = list((evidence.get(t["name"]) or {}).get("form_ids") or [])
        if t["action"]["type"] == "declarative_form":  # every form its selector reaches where it is offered, cited or not
            routes = t.get("available_on")
            ev_forms += [f["id"] for f in site_map["forms"] if f["id"] in owned
                         and f.get("css_selector") == t["action"]["form_selector"]
                         and (not routes or any(_routes_overlap(r, routes_by_page.get(f["page_id"], "")) for r in routes))]
        errors += [f"{t['name']}: form {fid} is the site's own WebMCP tool {owned[fid]} (its toolname); make no tool "
                   "for it, put the job in skipped" for fid in dict.fromkeys(ev_forms) if fid in owned]
    return errors
