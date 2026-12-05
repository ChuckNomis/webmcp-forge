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
    '{"randId": "b302", "token": "REDACTED"}',                    # stagehall GET /api/clients/{id}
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
