"""approval_level: an api_call's approval comes from its own request (#214)."""
import json
from pathlib import Path

import pytest

from webmcp_forge_schema.approval import approval_level, graphql_read, loader_asks_why

CASES = Path(__file__).parents[2] / "loader-tests" / "fixtures" / "risk-cases.json"


def call(method, path="/api/x", **request):
    return {"type": "api_call", "request": {"method": method, "path": path, **request}}


@pytest.mark.parametrize("action, level", [
    (call("GET", "/api/rooms"), "none"),
    (call("HEAD", "/api/rooms"), "none"),
    (call("DELETE", "/api/room/{{id}}"), "person"),
    (call("POST", "/api/order/{{id}}/cancel"), "person"),
    (call("POST", "/api/checkout"), "person"),
    (call("POST", "/api/cart/increment"), "agent"),
    (call("PUT", "/api/profile", body={"name": "{{name}}"}), "agent"),
    (call("POST", "/api/search", body={"q": "{{q}}"}), "agent"),  # no label or scan makes a POST free
    (call("POST", "/graphql", body={"query": "query GiftCardBalance($code: String!) { giftCard(code: $code) { balance } }"}), "none"),
    (call("POST", "/graphql", body={"query": "mutation AddNote($t: String!) { addNote(text: $t) { id } }"}), "agent"),
    ({"type": "bridge_call", "method": "deleteAccount"}, "person"),
    ({"type": "bridge_call", "method": "getMenu"}, "none"),
    ({"type": "declarative_form", "form_selector": "#f"}, "none"),
    ({"type": "dom_simulation", "steps": []}, "none"),
])
def test_levels(action, level):
    assert approval_level(action)[0] == level


def test_the_reason_is_given():
    assert approval_level(call("DELETE"))[1] == "it is a DELETE request"
    assert approval_level(call("POST", "/api/cart/increment"))[1] == "it is a POST request"
    assert approval_level(call("GET"))[1] == ""


@pytest.mark.parametrize("query, read", [
    ("query Q { a }", True),
    ("{ a }", True),
    ("  # a comment\n query Q { a }", True),
    ("query{a}", True),
    ("mutation M { a }", False),
    ("subscription S { a }", False),
    ("query Q { a } mutation M { b }", False),  # operationName may pick the mutation
    ('query Q { a(x: "#") } mutation M { b }', False),  # a "#" in a string is not a comment
    ("{{doc}}", False),  # the agent's text is never trusted to be a read
    ("query {{fields}}", False),
    ("", False),
    ("fragment F on X { a }", False),
])
def test_graphql_read(query, read):
    assert graphql_read({"method": "POST", "path": "/graphql", "body": {"query": query}}) is read


def test_graphql_read_needs_a_query_string_in_a_body_object():
    assert not graphql_read({"method": "POST", "path": "/graphql", "body": {"operationName": "Q"}})
    assert not graphql_read({"method": "POST", "path": "/graphql", "body": ["query Q { a }"]})
    assert not graphql_read({"method": "POST", "path": "/graphql", "body": {"query": 1}})


READ = "query Balance($c: String!) { giftCard(code: $c) { balance } }"


@pytest.mark.parametrize("request_, read", [
    ({"method": "POST", "body": {"query": READ, "operationName": "Balance", "variables": {"c": "{{c}}"}}}, True),
    ({"method": "PUT", "body": {"query": READ}}, False),        # Codex r1: only a POST is a GraphQL call
    ({"method": "PATCH", "body": {"query": READ}}, False),
    # Codex r1: some servers run what operationName says and ignore the text (the golden /graphql)
    ({"method": "POST", "body": {"query": READ, "operationName": "{{op}}"}}, False),
    ({"method": "POST", "body": {"query": READ, "operationName": "SetPrice"}}, False),
    ({"method": "POST", "body": {"query": READ, "operationName": 1}}, False),
    ({"method": "POST", "body": {"query": READ, "action": "send"}}, False),  # a key GraphQL does not use
    ({"method": "POST", "body": {"query": READ}, "query": {"query": "mutation M { a }"}}, False),  # URL query too
    # Codex r2: the name must be the document's one query, not a word in a comment, string or field
    ({"method": "POST", "body": {"query": "query Balance { a } # query SetPrice", "operationName": "SetPrice"}}, False),
    ({"method": "POST", "body": {"query": 'query Balance { a(x: "query SetPrice") }', "operationName": "SetPrice"}}, False),
    ({"method": "POST", "body": {"query": "query Balance { query SetPrice }", "operationName": "SetPrice"}}, False),
    ({"method": "POST", "body": {"query": "query A { a } query B { b }", "operationName": "B"}}, False),
    ({"method": "POST", "body": {"query": "# note\nquery Balance { a }", "operationName": "Balance"}}, True),
    ({"method": "POST", "path": "/graphql?query=mutation%20M%7Ba%7D", "body": {"query": READ}}, False),
])
def test_graphql_read_shape(request_, read):
    assert graphql_read({"path": "/graphql"} | request_) is read


def test_a_lone_surrogate_does_not_crash_the_check():
    """Codex r1: JSON allows "\\ud800"; the length is counted like JavaScript's, not by raising."""
    action = call("POST", "/api/x", body={"note": "\ud800"})
    assert approval_level(action)[0] == "agent"


def test_a_graphql_read_with_a_risk_word_is_still_person():
    """The loader asks whatever the document is, so the level agrees with it."""
    action = call("POST", "/graphql", body={"query": "query DeleteLog { log { id } }"})
    assert approval_level(action)[0] == "person"


@pytest.mark.parametrize("case", json.loads(CASES.read_text(encoding="utf-8")), ids=lambda c: c["name"])
def test_the_shared_loader_cases(case):
    """Each request the loader asks about is `person`; the rest are not."""
    action = {"type": "api_call", "request": case["request"]}
    assert (loader_asks_why(action, ["https://shop.example"]) is not None) is case["asks"]
    assert (approval_level(action, ["https://shop.example"])[0] == "person") is case["asks"]


def test_a_login_pass_call_judged_against_the_site_origin():
    """#230: the loader asks before a call that takes the login pass off the page's origin."""
    away = call("GET", "https://api.other.example/me", auth=True)
    home = call("GET", "https://shop.example/api/me", auth=True)
    assert loader_asks_why(away, ["https://shop.example"]) == "it takes your login pass to another site"
    assert loader_asks_why(home, ["https://shop.example"]) is None
    assert loader_asks_why(call("GET", "https://api.other.example/me"), ["https://shop.example"]) is None  # no pass
    assert loader_asks_why(home, []) is not None    # no site origin known: an absolute call may leave it
    assert loader_asks_why(call("GET", "/api/me", auth=True), []) is None
    assert loader_asks_why(away) is None            # no origins given: the rule is left out (publish check, validator)


@pytest.mark.parametrize("path", ["///other.example/api/me", r"/\other.example/api/me", "https:////other.example/api/me",
                                  "https://other.example:{{port}}/api/me", "https://{{host}}.example/api/me",
                                  "https://{{host}}/api/me", " ///other.example/api/me", "/\t//other.example/api/me"])
def test_a_login_pass_url_the_browser_reads_as_another_host_asks(path):
    """Review round 1 (#230): the browser reads extra slashes and backslashes as the host, and a placeholder
    in the host or port can take the pass anywhere, so these ask as in the loader."""
    assert loader_asks_why(call("GET", path, auth=True), ["https://shop.example"]) == "it takes your login pass to another site"


def test_a_login_pass_url_that_does_not_parse_does_not_crash():
    assert loader_asks_why(call("GET", "https://[bad/api/me", auth=True), ["https://shop.example"]) is None


SITE = "https://shop.example/"
SEARCH = {"path": "/theme/api/", "body": {"action": "search"}}
READS = ("/api/events/search", SEARCH)


def form(path, body, **request):
    return call("POST", path, body=body, encoding="form", **request)


@pytest.mark.parametrize("action, level", [
    (call("POST", "/api/events/search", body={"q": "{{q}}"}), "none"),             # a plain path entry, any body
    (form("/theme/api/", {"action": "search", "keywords": "{{keywords}}"}), "none"),  # the body entry, fixed field
    (form("/theme/api/", {"action": "submit", "name": "{{name}}"}), "agent"),     # the same path, the lead
    (form("/theme/api/", {"action": "{{action}}"}), "agent"),                     # the agent picks the action
    (form("/{{theme}}/api/", {"action": "search"}), "agent"),                     # the agent picks the path
    (form("/theme/api/", {"action": "search"}, query={"action": "submit"}), "agent"),  # a server may read the query
    (call("POST", "/theme/api/", body={"action": "search"}, encoding="json"), "agent"),  # a body entry reads a form only
    (form("/theme/api/", {"action": "search", "x": {"a": 1}}), "agent"),          # not flat
    (form("/theme/api/", {"action": "search"}, csrf={"send_as": "field", "key": "action", "from": "meta"}), "agent"),
    (form("/theme/api/", {"action": "search"}, csrf={"send_as": "field", "key": "_t", "from": "meta"}), "none"),
    (call("PUT", "/api/events/search"), "agent"),                                  # never another method
    (call("POST", "https://other.example/api/events/search"), "agent"),            # another site
    (call("POST", "/api/events/search/cancel"), "person"),                         # other path; a risk word asks
])
def test_a_post_the_owner_lists_in_read_posts_is_a_read(action, level):
    assert approval_level(action, read_posts=READS, site_url=SITE)[0] == level


def test_read_posts_need_the_site_url():
    """No site record (a manifest alone): the POST still asks."""
    assert approval_level(call("POST", "/api/events/search"), read_posts=READS)[0] == "agent"
    assert approval_level(call("POST", "/api/events/search"), site_url=SITE)[0] == "agent"


@pytest.mark.parametrize("action, entry", [
    (form("/theme/api/", {"action": "{{action}}"}), {"path": "/theme/api/", "body": {"action": "x"}}),   # a probe, never "x"
    (form("/theme/api/", {"action": True}), {"path": "/theme/api/", "body": {"action": "True"}}),        # the loader sends "true"
    (form("/theme/api/", {"action": 1.0}), {"path": "/theme/api/", "body": {"action": "1.0"}}),          # the loader sends "1"
    (form("/theme/api/", {"q": "a"}, csrf={"send_as": "field", "key": "action", "from": "meta"}),
     {"path": "/theme/api/", "body": {"action": "x"}}),                                                   # the token is not known
    (form("/theme/api/#f", {"action": "search"}, query={"action": "submit"}), SEARCH),                    # the loader sends ?action=submit
])
def test_an_input_or_the_loader_can_never_make_the_listed_field(action, entry):
    """Codex review: each of these got `none` in the first version."""
    assert approval_level(action, read_posts=(entry,), site_url=SITE)[0] == "agent"


def test_the_drafters_permission_replaces_the_explorers_copy():
    """A newer --permission record (scan.read_posts, also an empty one) takes back a grant of the explorer's copy."""
    from webmcp_forge_schema.approval import site_read_posts
    site_map = {"scan": {"target_url": SITE, "explorer": {"permission": {"read_posts": ["/api/message"]}}}}
    assert site_read_posts(site_map) == (("/api/message",), SITE)
    site_map["scan"]["read_posts"] = []
    assert site_read_posts(site_map) == ((), SITE)
