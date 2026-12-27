"""#523: the explorer keys a GraphQL call by its operations too, so a cart poll on POST /graphql never makes a
click's cartLinesAdd a background call, and two mutations on one path are two tools, not duplicates."""
import json

from webmcp_forge_explorer.checks import footprint
from webmcp_forge_explorer.recorder import FlowRecording, _key, _live_key


class _Request:   # the two fields of a Playwright request _live_key reads
    def __init__(self, body):
        self.post_data, self.headers = json.dumps(body), {"content-type": "application/json"}


def _item(name, kind):
    return {"method": "POST", "path_template": "/graphql", "role": "write",
            "graphql": [{"operation_name": name, "operation_type": kind}]}


def test_a_sent_call_and_its_record_have_one_key_per_operation():
    url = "https://shop.example/api/2024-01/graphql.json"
    poll = _live_key(_Request({"operationName": "cart", "query": "query cart { cart { id } }"}), "POST", url)
    add = _live_key(_Request({"query": "mutation cartLinesAdd($l: [L!]!) { cartLinesAdd(lines: $l) { cart { id } } }"}),
                    "POST", url)
    assert poll != add
    assert add == _key({**_item("cartLinesAdd", "mutation"), "path_template": poll[1]})
    assert _live_key(_Request({"q": "pizza"}), "POST", "https://x/api/search") == ("POST", "/api/search", ())


def test_two_mutations_on_one_path_are_not_duplicates():
    def rec(name):
        return FlowRecording(name=name, steps=[], requests=[_item(name, "mutation")])
    assert footprint(rec("cartLinesAdd")) != footprint(rec("cartLinesRemove"))
    assert footprint(rec("cartLinesAdd")) == footprint(rec("cartLinesAdd"))
    rest = FlowRecording(name="order", steps=[], requests=[{"method": "POST", "path_template": "/api/order", "role": "write"}])
    assert footprint(rest) == frozenset({("POST", "/api/order")})   # a REST write keeps its saved footprint
