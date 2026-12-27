"""#496: the GraphQL operation of a request (its name, and query, mutation or subscription), never the query text."""

import json

from webmcp_forge_scanner.graphql import graphql_operations

URL = "https://shop.test/api/2024-01/graphql.json"


def _post(body, content_type="application/json"):
    text = body if isinstance(body, str) else json.dumps(body)
    return graphql_operations("POST", URL, text, content_type)


def test_a_named_query_and_a_named_mutation():
    assert _post({"query": "query ProductSearch($q: String!) { search(query: $q) { id } }"}) == [
        {"operation_name": "ProductSearch", "operation_type": "query"}]
    assert _post({"query": "mutation cartLinesAdd { cartLinesAdd(lines: []) { cart { id } } }"}) == [
        {"operation_name": "cartLinesAdd", "operation_type": "mutation"}]


def test_operation_name_picks_one_of_several_operations():
    doc = "query A { a } mutation B { b } fragment F on T { x }"
    assert _post({"query": doc, "operationName": "B"}) == [{"operation_name": "B", "operation_type": "mutation"}]


def test_a_shorthand_and_an_anonymous_query_have_no_name():
    assert _post({"query": "{ shop { name } }"}) == [{"operation_name": None, "operation_type": "query"}]
    assert _post({"query": "query { shop { name } }"}) == [{"operation_name": None, "operation_type": "query"}]


def test_words_in_strings_comments_and_arguments_are_not_operations():
    doc = '# mutation Evil { x }\nquery Find { search(text: "mutation Drop { y }", by: {query: 1}) { id } }'
    assert _post({"query": doc}) == [{"operation_name": "Find", "operation_type": "query"}]
    block = 'query Q { a(t: """ } mutation M { """) }'
    assert _post({"query": block}) == [{"operation_name": "Q", "operation_type": "query"}]


def test_a_persisted_query_has_a_name_but_no_type():
    body = {"operationName": "Cart", "variables": {}, "extensions": {"persistedQuery": {"sha256Hash": "ab"}}}
    assert _post(body) == [{"operation_name": "Cart", "operation_type": None}]


def test_a_batch_gives_one_entry_per_call():
    body = [{"query": "query A { a }"}, {"query": "mutation B { b }"}]
    assert _post(body) == [{"operation_name": "A", "operation_type": "query"},
                           {"operation_name": "B", "operation_type": "mutation"}]


def test_a_get_reads_the_url_query():
    url = URL + "?query=query%20Menu%20%7B%20items%20%7D&operationName=Menu"
    assert graphql_operations("GET", url, None, None) == [{"operation_name": "Menu", "operation_type": "query"}]


def test_an_application_graphql_body_is_the_query_text():
    assert _post("mutation Pay { pay }", "application/graphql") == [
        {"operation_name": "Pay", "operation_type": "mutation"}]


def test_a_long_query_still_gives_its_name():
    doc = "query Big { " + "field " * 2000 + "}"
    assert _post({"query": doc}) == [{"operation_name": "Big", "operation_type": "query"}]


def test_requests_that_are_not_graphql_give_nothing():
    assert _post({"query": "red shoes"}) == []                      # a REST search body
    assert _post({"query": {"match": {"name": "x"}}}) == []           # an Elasticsearch body
    assert _post("name=a&query=b", "application/x-www-form-urlencoded") == []
    assert _post("{not json") == []
    assert graphql_operations("GET", "https://shop.test/search?query=shoes", None, None) == []
    assert graphql_operations("POST", URL, None, "application/json") == []


def test_a_name_that_is_not_a_graphql_name_is_dropped():
    assert _post({"query": "query A { a }", "operationName": "x y<script>"}) == [
        {"operation_name": None, "operation_type": None}]
    assert _post({"query": "query A { a }", "operationName": "N" * 200}) == [
        {"operation_name": None, "operation_type": None}]


def test_an_escaped_triple_quote_does_not_end_a_block_string():
    # review #496: `\"""` inside a block string is text; the real mutation after it must stay a mutation
    doc = 'fragment F on T { a(t: """ \\""" ) } query Pay { x } #\n""") } mutation Pay { pay { ...F } }'
    assert _post({"query": doc, "operationName": "Pay"}) == [{"operation_name": "Pay", "operation_type": "mutation"}]


def test_comments_carriage_returns_and_a_bom_are_blanks():
    assert _post({"query": "mutation #note\nAdd { a }", "operationName": "Add"}) == [
        {"operation_name": "Add", "operation_type": "mutation"}]
    assert _post({"query": "#note\rmutation Add { a }"}) == [{"operation_name": "Add", "operation_type": "mutation"}]
    assert _post({"query": "mutation\ufeffAdd { a }"}) == [{"operation_name": "Add", "operation_type": "mutation"}]


def test_text_with_braces_that_is_not_a_graphql_document_gives_nothing():
    assert _post({"query": "red shoes { size: 42 }"}) == []
    assert _post({"query": '{"color": "red"}'}) == []
    assert _post({"query": "red shoes", "operationName": "Search"}) == []    # a name, but no GraphQL in sight


def test_a_hash_only_persisted_query_is_graphql_with_no_name_or_type():
    body = {"variables": {}, "extensions": {"persistedQuery": {"version": 1, "sha256Hash": "ab"}}}
    assert _post(body) == [{"operation_name": None, "operation_type": None}]


def test_a_name_that_looks_like_a_secret_is_dropped():
    assert _post({"query": "query sk_live_AbCdEf1234567890abcd { a }"}) == [
        {"operation_name": None, "operation_type": "query"}]


def test_long_blank_runs_stay_fast_and_a_comment_is_never_a_name():
    # review round 2 #496: the blank rule must not backtrack (it took seconds on a long run of spaces)
    import time
    start = time.monotonic()
    assert _post({"query": "query" + " " * 2_000_000 + "{ x }"}) == [{"operation_name": None, "operation_type": "query"}]
    assert _post({"query": "query # note" + " " * 30 + "\n{ x }"}) == [{"operation_name": None, "operation_type": "query"}]
    assert time.monotonic() - start < 2
    assert _post({"query": "query #note\r{ a }"}) == [{"operation_name": None, "operation_type": "query"}]


def test_strings_with_letters_and_escapes_are_skipped():
    doc = 'query Search($q: String = "red \\"rose\\"\\n") { search(q: $q) }'
    assert _post({"query": doc}) == [{"operation_name": "Search", "operation_type": "query"}]
    doc = 'fragment F on T { a(t: "red") } mutation Pay { pay { ...F } }'
    assert _post({"query": doc, "operationName": "Pay"}) == [{"operation_name": "Pay", "operation_type": "mutation"}]


def test_a_description_before_a_definition_is_allowed():
    assert _post({"query": '"Find rooms" query Q { a }'}) == [{"operation_name": "Q", "operation_type": "query"}]
    doc = '"""A fragment""" fragment F on T { a } """Pay""" mutation Pay { pay { ...F } }'
    assert _post({"query": doc}) == [{"operation_name": "Pay", "operation_type": "mutation"}]


def test_a_long_camel_case_name_is_kept():
    assert _post({"query": "query getProductRecommendationsForCart { a }"}) == [
        {"operation_name": "getProductRecommendationsForCart", "operation_type": "query"}]
