"""Read-only LangChain tools over a SiteIndex. Output is JSON text, capped in size."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import create_model

from .site_index import SiteIndex

MAX_TOOL_OUTPUT = 8000


def cap_json(value: Any, limit: int = MAX_TOOL_OUTPUT, *, offset: int = 0) -> str:
    """JSON text of `value`, at most `limit` chars and always valid JSON.

    A list that does not fit becomes {"truncated": true, "items": [...], "next_offset": N}, where
    N is the offset to pass to the same tool to get the rest. Any other value that does not fit
    becomes {"truncated": true, "partial_text": "<first part of its JSON text>"}.
    """
    text = json.dumps(value, ensure_ascii=False)
    if len(text) <= limit:
        return text

    def encode_items(count: int) -> str:
        return json.dumps({"truncated": True, "items": value[:count], "next_offset": offset + count},
                          ensure_ascii=False)

    if isinstance(value, list):
        lo, hi = 0, len(value)  # largest count whose encoding fits
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if len(encode_items(mid)) <= limit:
                lo = mid
            else:
                hi = mid - 1
        return encode_items(lo)

    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(json.dumps({"truncated": True, "partial_text": text[:mid]}, ensure_ascii=False)) <= limit:
            lo = mid
        else:
            hi = mid - 1
    return json.dumps({"truncated": True, "partial_text": text[:lo]}, ensure_ascii=False)


def make_tools(index: SiteIndex) -> list[BaseTool]:
    def tool(fn, name: str, description: str) -> BaseTool:
        def run(offset: int = 0, **kwargs: Any) -> str:
            value = fn(**kwargs)
            if isinstance(value, list):
                value = value[max(offset, 0):]
            return cap_json(value, offset=max(offset, 0))

        return StructuredTool.from_function(func=run, name=name, description=description,
                                            args_schema=_ARGS[name])

    tools = [
        tool(lambda: index.overview(), "get_site_overview",
             "Site title, nav links, entity counts, counts of forms/actions per kind and risk, and "
             "csrf_sources (where the site keeps its CSRF token: from cookie|meta|input, name, page_ids)."),
        tool(lambda: index.list_pages(), "list_pages", "List scanned pages: id, url, route_template, title."),
        tool(lambda id: index.get_page(id), "get_page", "Full detail of one page by id (e.g. p1)."),
        tool(lambda page_id=None: index.list_forms(page_id), "list_forms",
             "List forms (optionally of one page): selector, css_selector (use this one in drafts), heading (what the form is for; headings when the forms of a row have different ones), native, method, kind_hint, risk, field names; "
             "sensitive_fields (card fields, never inputs) and has_probe_messages (see get_form) when present."),
        tool(lambda id: index.get_form(id), "get_form", "Full detail of one form by id (e.g. f1), with fields."),
        tool(lambda page_id=None, risk=None, include_quiet=False: index.list_actions(page_id, risk, include_quiet),
             "list_actions",
             "List clickable actions (optionally by page_id and/or risk safe|mutating|irreversible|auth); "
             "css_selector is the one to use in drafts (null means the control cannot be used). "
             "navigated_to is the route template the click led to, or null. Plain links with no recorded "
             "effect are hidden by default (get_site_overview says how many); pass include_quiet=true to "
             "see them."),
        tool(lambda page_id=None: index.list_requests(page_id), "list_requests",
             "List observed network requests (summaries only, optionally of one page)."),
        tool(lambda id: index.get_request(id), "get_request",
             "Full detail of one request by id (e.g. r2): base_input_schema and request_template first. "
             "A big inferred schema is shortened to its keys and types (summarized: true)."),
        tool(lambda: index.list_not_explored(), "list_not_explored",
             "What the scan skipped and why (index, target, reason, detail). The index is what a "
             "rescan request's evidence {\"not_explored\": <index>} names."),
        tool(lambda text: index.search_site(text), "search_site",
             "Case-insensitive text search across pages, forms, actions and requests"
             + (", and the explorer's flows and steps." if index.has_flows else ".")),
    ]
    if not index.has_flows:  # a scanner's site map: the same tools as always
        return tools
    return tools + [
        tool(lambda: index.list_flows(), "list_flows",
             "List the explorer's recorded flows (tasks it did in a real browser): id, name, why, outcome, "
             "steps (ids), start_route, and its tool design in short (name, type, consequential). "
             "use: design (outcome completed and a tool: turn it into a tool) or evidence. "
             "same_as: fl1 means the same task on another item (another product): no new tool, it is "
             "fl1's tool, recorded on a second page."),
        tool(lambda id: index.get_flow(id), "get_flow",
             "One flow in full by id (e.g. fl1): its tool design (inputs: input name -> step id; fixed: "
             "step ids), suggested_steps (the recorded steps as dom_simulation steps, selectors exactly as "
             "recorded), step_details and the requests it caused."),
        tool(lambda id: index.get_step(id), "get_step",
             "One recorded step by id (e.g. s3): kind, css_selector, label, value, request_ids, "
             "navigated_to, route, and the flows it belongs to."),
    ]


def _model(name: str, **fields: Any):
    return create_model(name, **fields)


_ARGS = {
    "get_site_overview": _model("GetSiteOverviewArgs"),
    "list_pages": _model("ListPagesArgs", offset=(int, 0)),
    "get_page": _model("GetPageArgs", id=(str, ...)),
    "list_forms": _model("ListFormsArgs", page_id=(str | None, None), offset=(int, 0)),
    "get_form": _model("GetFormArgs", id=(str, ...)),
    "list_actions": _model("ListActionsArgs", page_id=(str | None, None), risk=(str | None, None),
                           include_quiet=(bool, False), offset=(int, 0)),
    "list_requests": _model("ListRequestsArgs", page_id=(str | None, None), offset=(int, 0)),
    "get_request": _model("GetRequestArgs", id=(str, ...)),
    "list_not_explored": _model("ListNotExploredArgs", offset=(int, 0)),
    "search_site": _model("SearchSiteArgs", text=(str, ...), offset=(int, 0)),
    "list_flows": _model("ListFlowsArgs", offset=(int, 0)),
    "get_flow": _model("GetFlowArgs", id=(str, ...)),
    "get_step": _model("GetStepArgs", id=(str, ...)),
}
