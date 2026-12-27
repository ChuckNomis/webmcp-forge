"""#610: a tool whose recorded answer holds a login token, a session id or a secret is refused."""
import pytest

from webmcp_forge_drafter.validate import validate_scan_result


def _errors(site_map, example_result, sample):
    req = next(t for t in example_result["manifest"]["tools"] if t["name"] == "search_rooms")["action"]["request"]
    for r in site_map["requests"]:
        if r["path_template"] == req["path"] and r["method"] == req["method"]:
            r["response_sample"] = sample
    return [e for e in validate_scan_result(example_result, site_map) if "never get a" in e]


@pytest.mark.parametrize("sample", [
    '{"session": "b302", "token": "REDACTED"}',                    # ticketshop GET /api/customers/{id}
    '{"data": {"accessToken": "abc"}}',
    '{"session_id": "s1"}',
    '{"session": "s1"}',
    '{"client_secret": "x"}',
    '{"user": {"apiKey": "k"}}',
    '{"jwt": "x"}',
    '{"value": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig"}',      # a JWT under a plain key
    '{"value": "REDACTED"}',                                      # the scanner hid a secret here
    '{"rooms": [], "token": "abc", "more": "cut off',             # cut off, does not parse
    '{"X-Session": "opaque-1", "pad": "' + "x" * 50 + '", "b": "cut',  # cut: a key keeps its text value
    '{"pad": "' + "x" * 50 + '", "session": "opaque-login-ses',      # cut inside the session text
    '{"next_session": "opaque-1"}',                               # a paging word does not hide a secret
    '{"JWTToken": "x"}',
    '{"value": "eyJhbGciOiJIUzI1NiJ9.abcdefgh"}',                 # a JWT whose payload is not JSON
    'REDACTED',                                                   # an answer that is not JSON
    'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig',
])
def test_a_secret_in_the_answer_is_refused(example_result, site_map, sample):
    errors = _errors(site_map, example_result, sample)
    assert errors and errors[0].startswith("search_rooms: its recorded answer")


@pytest.mark.parametrize("sample", [
    '{"rooms": [], "nextPageToken": "abc"}',                      # a page token is for paging
    '{"page_token": "p2", "cursor": "c"}',
    '{"rooms": [], "nextPageToken": "REDACTED"}',                 # the scanner hides a page token too
    '{"nextPageToken": "REDACTED", "rooms": [{"a": "cut',
    '{"session": {"time": "20:00"}, "more": "cut',
    '{"pad": "x", "session": [{"time": "20:0',                    # cut inside a list of show times
    '{"sessions": [{"time": "20:00"}]}',                          # show times, not a login
    '{"session": {"time": "20:00", "hall": 2}}',
    '{"tokens_left": 3}',
    '{"checkout_url": "/order/checkout?cart_token=REDACTED"}',    # golden: a hidden part of the cart link
    '{"text": "the token is \\"x\\""}',                           # the word is inside a value
])
def test_other_answers_are_not_refused(example_result, site_map, sample):
    assert not _errors(site_map, example_result, sample)



def test_a_hidden_value_under_a_key_the_owner_calls_public_is_not_refused(example_result, site_map):
    # a chain-store site's compare rows: the scanner hides {"key": "screen"}; the owner lists "key" in public_answer_keys
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "search_rooms")
    req = tool["action"]["request"]
    tool["consequential"] = tool["requires_end_user_approval"] = False
    req.update(method="POST", encoding="form", body={"action": "shop_compare"}, query={})
    req["path"] = req["path"].split("?")[0]
    sample = '{"rows": [{"key": "REDACTED", "label": "Screen"}]}'
    for r in site_map["requests"]:
        if r["path_template"] == req["path"]:
            r.update(method="POST", response_sample=sample, request_body_sample="action=shop_compare",
                     request_content_type="application/x-www-form-urlencoded")
    entry = {"path": req["path"], "body": {"action": "shop_compare"}}
    site_map["scan"]["read_posts"] = [entry]
    secret = lambda: [e for e in validate_scan_result(example_result, site_map)  # noqa: E731
                      if "never get a" in e and e.startswith("search_rooms")]
    assert secret()   # read_posts alone says the POST reads, not that its hidden fields are public
    entry["public_answer_keys"] = ["key"]
    assert not secret()
    for bad in ("key", [{}]):   # a malformed list in an old site map grants nothing and never crashes
        entry["public_answer_keys"] = bad
        assert secret()
    entry["public_answer_keys"] = ["key"]
    entry["body"] = {"action": "other"}   # another entry's public keys never count
    assert secret()


def test_the_request_the_model_reads_names_the_public_answer_keys(site_map):
    """The model skipped the compare request for its REDACTED `key`; get_request now says the owner made it public."""
    from webmcp_forge_drafter.site_index import SiteIndex
    req = site_map["requests"][0]
    req.update(method="POST", request_body_sample="action=shop_compare&ids=7",
               content_type="application/x-www-form-urlencoded", url="http://localhost:3003" + req["path_template"])
    entry = {"path": req["path_template"], "body": {"action": "shop_compare"}}
    site_map["scan"]["read_posts"] = [entry]
    assert "public_answer_note" not in SiteIndex(site_map).get_request(req["id"])
    entry["public_answer_keys"] = ["key"]
    assert "keys key are public" in SiteIndex(site_map).get_request(req["id"])["public_answer_note"]
    for bad in ({"request_body_sample": "action=other"}, {"request_body_sample": "action=x&action=shop_compare"},
                {"request_body_sample": "action=shop_compare&pad=" + "x" * 2000}, {"content_type": "text/plain"}):
        saved = {k: req[k] for k in bad}
        req.update(bad)
        assert "public_answer_note" not in SiteIndex(site_map).get_request(req["id"]), bad
        req.update(saved)
