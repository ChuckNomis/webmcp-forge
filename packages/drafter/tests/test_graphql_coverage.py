"""On one GraphQL path every operation is a unit of its own (#523), and the coverage check reads the
operation: an api_call on POST /graphql with operationName Search covers the search, not the cart write,
and a skip that names only "/graphql" skips neither."""

import copy

from webmcp_forge_drafter.validate import coverage_errors
from webmcp_forge_schema.units import build_units


def _graphql(site_map):
    site_map = copy.deepcopy(site_map)
    base = site_map["requests"][0]
    for rid, name, kind in (("r50", "Search", "query"), ("r51", "cartLinesAdd", "mutation")):
        site_map["requests"].append({**copy.deepcopy(base), "id": rid, "method": "POST", "url": "http://localhost:3003/graphql",
                                     "path_template": "/graphql", "query": {},
                                     "graphql": [{"operation_name": name, "operation_type": kind}]})
    units = [u for u in build_units(site_map) if u.label.startswith("POST /graphql")]
    assert [u.label for u in units] == ["POST /graphql (query Search)", "POST /graphql (mutation cartLinesAdd)"]
    return site_map, units


def _search_tool(body):
    return {"name": "search", "action": {"type": "api_call", "request": {"method": "POST", "path": "/graphql", "body": body}}}


def _uncovered(site_map, units, tools=(), skipped=()):
    draft = {"manifest": {"tools": list(tools)}, "evidence": {}, "skipped": list(skipped)}
    errors = coverage_errors(draft, site_map, units)
    return [u.label for u in units if any(f"({u.id}, request)" in e for e in errors)]


def test_an_api_call_covers_only_the_operation_it_names(site_map):
    site_map, units = _graphql(site_map)
    named = _search_tool({"operationName": "Search", "query": "query Search($q: String) { a }", "variables": {}})
    assert _uncovered(site_map, units, [named]) == ["POST /graphql (mutation cartLinesAdd)"]
    batch = _search_tool([{"operationName": "Search"}, {"operationName": "cartLinesAdd"}])
    assert len(_uncovered(site_map, units, [batch])) == 2   # a batch of both is neither one call
    assert len(_uncovered(site_map, units, [_search_tool({"query": "query Search { a }"})])) == 2   # no name: cite the request


def test_a_skip_must_name_the_operation_not_the_path(site_map):
    site_map, units = _graphql(site_map)
    assert len(_uncovered(site_map, units, skipped=[{"target": "POST /graphql", "reason": "not a tool"}])) == 2
    skip = {"target": "cartLinesAdd", "reason": "writes the cart"}
    assert _uncovered(site_map, units, skipped=[skip]) == ["POST /graphql (query Search)"]
    assert _uncovered(site_map, units, skipped=[{"target": "r50", "reason": "x"}]) == ["POST /graphql (mutation cartLinesAdd)"]


def test_a_form_whose_submit_is_one_operation_is_not_sent_by_another(site_map):
    from webmcp_forge_drafter.validate.coverage import _api_call_submits
    site_map, _ = _graphql(site_map)
    requests = {r["id"]: r for r in site_map["requests"]}
    form = {"id": "f9", "method": None, "action": None, "submit_request_ids": ["r51"]}
    def sends(name):
        return _api_call_submits({"method": "POST", "path": "/graphql", "body": {"operationName": name}},
                                 form, "http://localhost:3003/cart", requests)
    assert sends("cartLinesAdd") and not sends("Search")


def test_a_batch_with_an_unnamed_call_covers_nothing_by_path(site_map):
    site_map, units = _graphql(site_map)
    batch = _search_tool([{"operationName": "Search"}, {"query": "mutation { deleteEverything }"}])
    assert len(_uncovered(site_map, units, [batch])) == 2


def test_a_citation_does_not_cover_an_operation_the_body_does_not_name(site_map):
    site_map, units = _graphql(site_map)
    tool = _search_tool({"operationName": "Search"})
    draft = {"manifest": {"tools": [tool]}, "evidence": {"search": {"request_ids": ["r50", "r51"]}}, "skipped": []}
    errors = coverage_errors(draft, site_map, units)
    assert [u.label for u in units if any(f"({u.id}, request)" in e for e in errors)] == ["POST /graphql (mutation cartLinesAdd)"]
    nameless = _search_tool({"query": "query Search { a }"})   # names nothing: its citation counts, as for any tool
    draft["manifest"]["tools"] = [nameless]
    assert coverage_errors(draft, site_map, units) == []


def test_a_form_shared_by_two_operations_names_neither_in_a_skip(site_map):
    site_map, units = _graphql(site_map)
    for u in units:
        u.form_ids = ["f9"]
    assert len(_uncovered(site_map, units, skipped=[{"target": "f9", "reason": "x"}])) == 2


def test_an_older_site_map_without_graphql_matches_a_listed_submit_as_before(site_map):
    from webmcp_forge_drafter.validate.coverage import _api_call_submits
    site_map, _ = _graphql(site_map)
    requests = {r["id"]: {k: v for k, v in r.items() if k != "graphql"} for r in site_map["requests"]}
    form = {"id": "f9", "method": None, "action": None, "submit_request_ids": ["r51"]}
    assert _api_call_submits({"method": "POST", "path": "/graphql", "body": {"operationName": "cartLinesAdd"}},
                             form, "http://localhost:3003/cart", requests)


def test_a_form_that_sends_both_operations_does_not_let_one_cover_the_other(site_map):
    """Codex round 2: a form listing both submits sits in both units; a Search api_call that cites both
    requests sends the form's Search, never its cartLinesAdd."""
    site_map, _ = _graphql(site_map)
    site_map["forms"].append({**copy.deepcopy(site_map["forms"][0]), "id": "f9", "method": None, "action": None,
                              "submit_request_ids": ["r50", "r51"]})
    for r in site_map["requests"]:
        if r["id"] in ("r50", "r51"):
            r["triggered_by"] = "form:f9"
    units = [u for u in build_units(site_map) if u.label.startswith("POST /graphql")]
    assert all("f9" in u.form_ids for u in units)
    tool = _search_tool({"operationName": "Search"})
    draft = {"manifest": {"tools": [tool]}, "evidence": {"search": {"request_ids": ["r50", "r51"]}}, "skipped": []}
    errors = coverage_errors(draft, site_map, units)
    assert [u.label for u in units if any(f"({u.id}, request)" in e for e in errors)] == ["POST /graphql (mutation cartLinesAdd)"]
