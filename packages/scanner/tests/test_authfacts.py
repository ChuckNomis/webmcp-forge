"""Auth facts: where a pass came from, by name only (fast tests, no browser)."""
import json

from webmcp_forge_scanner.authfacts import AuthTracker, guess_role, json_leaves, split_prefix

TOKEN = "SECRETVALUE-TOKEN-0001"
SIG = "SECRETVALUE-SIG-0002"
ORIGIN = "http://127.0.0.1:8000"


def test_split_prefix():
    assert split_prefix(f"Bearer {TOKEN}") == ("Bearer ", TOKEN)
    assert split_prefix(f"bearer   {TOKEN}") == ("bearer ", TOKEN)
    assert split_prefix(f"Basic {TOKEN}") == ("Basic ", TOKEN)
    assert split_prefix(f"JWT {TOKEN}") == ("JWT ", TOKEN)
    assert split_prefix(TOKEN) == (None, TOKEN)
    assert split_prefix("Bearer") == (None, "Bearer")  # a prefix with nothing after it is not split


def test_guess_role():
    assert guess_role("x-csrf-token") == "csrf"
    assert guess_role("X-XSRF-TOKEN") == "csrf"
    assert guess_role("x-gf-signature") == "signature"
    assert guess_role("authorization") == "pass"
    assert guess_role("x-auth-token") == "pass"
    assert guess_role("x-api-key") == "pass"
    assert guess_role("x-session-id") == "pass"
    assert guess_role("x-secret") == "other"


def test_json_leaves_paths():
    doc = {"data": {"token": TOKEN, "n": 3}, "items": [{"key": SIG}], "ok": "short"}
    assert sorted(json_leaves(doc)) == sorted([
        ("data.token", TOKEN), ("items.0.key", SIG), ("ok", "short"),
    ])


def _facts(t: AuthTracker, kept=None):
    return {f["header"]: f for f in t.facts(kept)}


def test_bearer_from_a_json_answer():
    t = AuthTracker()
    t.add_answer("r1", "POST", "/api/session", json.dumps({"data": {"token": TOKEN}}),
                 "application/json", {})
    t.hold("r2", "Authorization", f"Bearer {TOKEN}", 200, ORIGIN)
    t.hold("r3", "Authorization", f"Bearer {TOKEN}", 401, ORIGIN)
    fact = _facts(t)["authorization"]
    assert fact == {
        "header": "authorization", "role": "pass", "prefix": "Bearer ",
        "sources": [{"from": "request", "method": "POST", "path": "/api/session",
                     "read": {"json": "data.token"}, "request_id": "r1"}],
        "request_ids": ["r2", "r3"], "statuses": [200, 401], "sent_to": [ORIGIN],
    }


def test_signature_from_an_answer_header():
    t = AuthTracker()
    t.add_answer("r1", "GET", "/api/menu", None, None,
                 {"X-GF-Signature": SIG, "content-type": "application/json", "date": "Mon, 19 Oct 2026"})
    t.hold("r2", "x-gf-signature", SIG, 201, ORIGIN)
    fact = _facts(t)["x-gf-signature"]
    assert fact["role"] == "signature"
    assert "prefix" not in fact
    assert fact["sources"] == [{"from": "request", "method": "GET", "path": "/api/menu",
                                "read": {"header": "x-gf-signature"}, "request_id": "r1"}]


def test_page_state_sources():
    t = AuthTracker()
    t.add_page_state(cookies=[("gf_csrf", "SECRETVALUE-CSRF-03")],
                     metas=[("csrf-token", "SECRETVALUE-META-04")],
                     local=[("auth", json.dumps({"key": "SECRETVALUE-LS-0005"}))],
                     session=[("sess", "SECRETVALUE-SS-0006")])
    t.hold("r1", "X-CSRF-Token", "SECRETVALUE-CSRF-03", 200, ORIGIN)
    t.hold("r1", "x-meta-token", "SECRETVALUE-META-04", 200, ORIGIN)
    t.hold("r1", "x-api-key", "SECRETVALUE-LS-0005", 200, ORIGIN)
    t.hold("r1", "x-session-id", "SECRETVALUE-SS-0006", 200, ORIGIN)
    f = _facts(t)
    assert f["x-csrf-token"]["sources"] == [{"from": "cookie", "name": "gf_csrf"}]
    assert f["x-meta-token"]["sources"] == [{"from": "meta", "name": "csrf-token"}]
    assert f["x-api-key"]["sources"] == [{"from": "local_storage", "name": "auth", "json": "key"}]
    assert f["x-session-id"]["sources"] == [{"from": "session_storage", "name": "sess"}]


def test_unknown_source_is_an_empty_list():
    t = AuthTracker()
    t.hold("r1", "authorization", f"Bearer {TOKEN}", 200, ORIGIN)
    assert _facts(t)["authorization"]["sources"] == []


def test_short_values_never_match():
    t = AuthTracker()
    t.add_page_state(cookies=[("c", "abc1234")], metas=[], local=[], session=[])
    t.hold("r1", "x-auth-token", "abc1234", 200, ORIGIN)
    assert _facts(t)["x-auth-token"]["sources"] == []


def test_several_sources_are_all_listed_and_deduplicated():
    t = AuthTracker()
    t.add_answer("r1", "POST", "/api/session", json.dumps({"token": TOKEN}), "application/json", {})
    t.add_answer("r5", "POST", "/api/session", json.dumps({"token": TOKEN}), "application/json", {})
    t.add_page_state(cookies=[], metas=[], local=[("tok", TOKEN)], session=[])
    t.add_page_state(cookies=[], metas=[], local=[("tok", TOKEN)], session=[])
    t.hold("r2", "authorization", f"Bearer {TOKEN}", 200, ORIGIN)
    assert _facts(t)["authorization"]["sources"] == [
        {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "token"},
         "request_id": "r1"},
        {"from": "local_storage", "name": "tok"},
    ]


def test_sources_are_capped_at_five():
    t = AuthTracker()
    for n in range(7):
        t.add_page_state(cookies=[], metas=[], local=[(f"k{n}", TOKEN)], session=[])
    t.hold("r1", "authorization", TOKEN, 200, ORIGIN)
    fact = _facts(t)["authorization"]
    assert len(fact["sources"]) == 5
    assert fact["sources_truncated"] is True


def test_most_common_prefix_wins():
    t = AuthTracker()
    t.hold("r1", "authorization", f"Bearer {TOKEN}", 200, ORIGIN)
    t.hold("r2", "authorization", f"Bearer {TOKEN}", 200, ORIGIN)
    t.hold("r3", "authorization", TOKEN, 200, ORIGIN)
    assert _facts(t)["authorization"]["prefix"] == "Bearer "


def test_only_kept_requests_count():
    t = AuthTracker()
    t.add_answer("r1", "POST", "/api/session", json.dumps({"token": TOKEN}), "application/json", {})
    t.hold("r2", "authorization", f"Bearer {TOKEN}", 200, ORIGIN)
    t.hold("r3", "x-only-dropped-token", TOKEN, 200, ORIGIN)
    facts = _facts(t, kept={"r2"})
    assert set(facts) == {"authorization"}
    # r1 was dropped from the site-map, so the source keeps its facts but not the dangling id
    assert facts["authorization"]["sources"] == [
        {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "token"}}]


def test_facts_clear_every_value():
    t = AuthTracker()
    t.add_answer("r1", "POST", "/api/session", json.dumps({"token": TOKEN}), "application/json", {})
    t.hold("r2", "authorization", f"Bearer {TOKEN}", 200, ORIGIN)
    out = json.dumps(t.facts())
    assert "SECRETVALUE" not in out
    assert t.facts() == []  # the book and the held values are gone


def test_odd_answers_do_not_raise():
    t = AuthTracker()
    t.add_answer("r1", "GET", "/x", "{not json", "application/json", {})
    t.add_answer("r2", "GET", "/x", "[" * 5000 + "]" * 5000, "application/json", {})
    t.add_answer("r3", "GET", "/x", "plain text", "text/plain", {})
    assert t.facts() == []


# -- found by the Codex review ----------------------------------------------------------

def test_a_source_whose_name_or_path_holds_the_value_is_dropped():
    t = AuthTracker()
    t.add_page_state(cookies=[], metas=[], local=[("auth", json.dumps({TOKEN: TOKEN})), (TOKEN, TOKEN)],
                     session=[])
    t.hold("r1", "authorization", f"Bearer {TOKEN}", 200, ORIGIN)
    out = t.facts()
    assert "SECRETVALUE" not in json.dumps(out)
    assert out[0]["sources"] == []


def test_names_the_schema_would_refuse_are_never_sources():
    t = AuthTracker()
    t.add_page_state(cookies=[("x" * 257, TOKEN)], metas=[("", TOKEN)], local=[], session=[])
    t.add_answer("r1", "GET", "/a", None, None, {"x-auth%token": TOKEN, "x" * 129: TOKEN})
    t.hold("r2", "authorization", TOKEN, 200, ORIGIN)
    assert t.facts()[0]["sources"] == []


def test_odd_held_header_names_are_ignored():
    t = AuthTracker()
    t.hold("r1", "x auth token", TOKEN, 200, ORIGIN)
    t.hold("r1", "x" * 129, TOKEN, 200, ORIGIN)
    assert t.facts() == []


def test_keys_with_a_dot_or_empty_are_not_walked():
    doc = {"a.b": TOKEN, "": {"c": TOKEN}, "ok": {"d": TOKEN}}
    assert list(json_leaves(doc)) == [("ok.d", TOKEN)]


def test_many_repeats_of_one_value_stay_fast():
    import time
    t = AuthTracker()
    body = json.dumps({"items": [{"key": TOKEN} for _ in range(5000)]})
    start = time.perf_counter()
    t.add_answer("r1", "GET", "/a", body, "application/json", {})
    assert time.perf_counter() - start < 1.0
    t.hold("r2", "authorization", TOKEN, 200, ORIGIN)
    fact = t.facts()[0]
    assert len(fact["sources"]) == 5 and fact["sources_truncated"] is True


def test_cookie_names_skip_a_piece_without_a_name():
    from webmcp_forge_scanner.capture import _cookie_names
    assert _cookie_names("SECRETVALUE-NONAME-01; a=1; b=2; =3") == ["a", "b"]
