"""#496: the GraphQL operations the scanner's recorder writes on a request reach the explorer's site map."""
from webmcp_forge_schema import validate_doc

from webmcp_forge_explorer.redact import TypedValues
from webmcp_forge_explorer.sitemap_out import build_site_map

OPS = [{"operation_name": "cartLinesAdd", "operation_type": "mutation"}]


def test_graphql_operations_reach_the_explorer_site_map():
    typed = TypedValues()
    typed.add("pizza")
    item = {"id": "r1", "method": "POST", "url": "http://127.0.0.1:9/api/graphql", "path_template": "/api/graphql",
            "query": {}, "request_headers": {}, "content_type": "application/json",
            "request_body_sample": '{"query": "mutation cartLinesAdd { a }"}', "status": 200,
            "response_sample": "{}", "inferred_schema": {"request": None, "response": None},
            "triggered_by": "page_load:p1", "auth_required": False, "graphql": OPS}
    req = {**typed.scrub_item(item), "role": "write"}
    meta = {"site_id": "shop", "target_url": "http://127.0.0.1:9/", "model": "m", "limits": {},
            "permission": None, "stop_reason": "done", "pages": [{"id": "p1", "url": "http://127.0.0.1:9/"}]}
    doc = build_site_map(None, [], [], [req], meta)
    assert doc["requests"][0]["graphql"] == OPS
    assert validate_doc("site-map", doc) == []


def test_an_operation_name_that_holds_a_typed_value_is_dropped():
    # review #496: the explorer scrubs what it typed from every sample; a name that holds it goes too
    typed = TypedValues()
    typed.add("Searcher")
    item = {"id": "r1", "graphql": [{"operation_name": "Searcher", "operation_type": "query"},
                                    {"operation_name": "Menu", "operation_type": "query"}]}
    assert typed.scrub_item(item)["graphql"] == [{"operation_name": None, "operation_type": "query"},
                                                 {"operation_name": "Menu", "operation_type": "query"}]
