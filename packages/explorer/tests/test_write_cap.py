"""Fast tests: the write cap counts every write except a proven passive ping (an analytics host,
or the same method + host + exact path 3 times with no step running; never a navigation); GET
forms the seed tagged irreversible go to the briefing as "look first". Browser version:
test_write_cap_browser.py."""
from test_briefing import _state
from test_recorder_unit import _fill, _id_recorder, _item
from webmcp_forge_explorer.briefing import build_briefing
from webmcp_forge_explorer.guard import Guard, _site_key
from webmcp_forge_explorer.irreversible import irreversible_lookups


def test_without_a_counter_every_write_counts():
    guard = Guard("http://x.test", max_writes=1)
    assert guard.decide("POST", "http://x.test/a", False) == "allow"
    assert guard.decide("POST", "http://x.test/b", False) == "block_writes"


def test_uncounted_writes_pass_and_do_not_use_the_cap():
    guard = Guard("http://x.test", max_writes=1)
    guard.write_counts = lambda method, url, navigation, *_: not url.endswith("/api/track")
    for _ in range(5):
        assert guard.decide("POST", "http://x.test/api/track", False) == "allow"
    assert guard.writes_seen == 0
    assert guard.decide("POST", "http://x.test/api/favorites", False) == "allow"
    assert guard.decide("DELETE", "http://x.test/api/cart/items/1", False) == "block_writes"


def test_irreversible_is_blocked_even_when_not_counted():
    guard = Guard("http://x.test", irreversible_forms=(("POST", "/reserve"),))
    guard.write_counts = lambda method, url, navigation, *_: False
    assert guard.decide("POST", "http://x.test/reserve", True) == "block_irreversible"


def test_a_write_to_another_origin_is_refused_a_read_is_not():
    guard = Guard("http://x.test", max_writes=5)
    assert guard.decide("POST", "https://other.test/collect", False) == "block_origin"
    assert guard.decide("PUT", "http://x.test:8080/a", False) == "block_origin"
    assert guard.decide("GET", "https://other.test/lib.js", False) == "allow"
    assert guard.writes_seen == 0


def test_read_scope_refuses_a_passive_post_but_not_the_login():
    guard = Guard("http://x.test", max_writes=0)
    guard.write_counts = lambda method, url, navigation, *_: False
    assert guard.decide("POST", "http://x.test/api/track", False) == "block_writes"
    guard.logging_in = True
    assert guard.decide("POST", "http://x.test/login", True) == "allow"


SITE = "http://127.0.0.2"


def _on_site(rec):
    rec.guard._site = _site_key(SITE)   # the test recorder's guard watches another host
    return rec


def _ping(rec, n, url=SITE + "/api/track", rtype="fetch", body=None):
    """n idle requests (no step running), as the page sends them by itself."""
    class Req:
        resource_type, method, headers = rtype, "POST", {"content-type": "application/json"}
    Req.url, Req.post_data = url, body
    for _ in range(n):
        rec._on_request(Req())


def test_an_unknown_write_counts_with_or_without_a_step(tmp_path):
    rec = _id_recorder(tmp_path)
    assert rec.guard.write_counts("POST", SITE + "/api/save", False)        # no step running
    rec._trigger = "step:s1"
    assert rec.guard.write_counts("POST", SITE + "/api/favorites", False)


def test_a_ping_seen_three_times_with_no_step_is_passive(tmp_path):
    rec = _id_recorder(tmp_path)
    _ping(rec, 2)
    assert rec.guard.write_counts("POST", SITE + "/api/track", False)
    _ping(rec, 1)
    assert not rec.guard.write_counts("POST", SITE + "/api/track", False)
    rec._trigger = "step:s1"                                               # also during a step
    assert not rec.guard.write_counts("POST", SITE + "/api/track?page=2", False)


def test_passive_is_the_exact_path_and_host_never_a_navigation(tmp_path):
    rec = _id_recorder(tmp_path)
    _ping(rec, 3, url=SITE + "/api/items/123")
    assert rec.guard.write_counts("POST", SITE + "/api/items/999", False)   # same template, other path
    assert rec.guard.write_counts("POST", "http://other.test/api/items/123", False)
    assert rec.guard.write_counts("POST", SITE + "/api/items/123", True)    # a form post / navigation


def test_steps_do_not_reset_the_passive_count(tmp_path):
    rec = _id_recorder(tmp_path)
    for _ in range(3):
        _ping(rec, 1)
        rec._on_step({"page": None}, {"kind": "click", "css_selector": "a", "label": "x", "value": ""})
        rec._trigger = None
    assert not rec.guard.write_counts("POST", SITE + "/api/track", False)


def test_only_analytics_hosts_are_exempt_not_the_scanner_read_rules(tmp_path):
    rec = _id_recorder(tmp_path)
    assert not rec.guard.write_counts("POST", "https://www.google-analytics.com/g/collect", False)
    assert rec.guard.write_counts("POST", SITE + "/api/save?_rsc=1", False)
    assert rec.guard.write_counts("POST", SITE + "/_next/data/x.json", False)


def test_a_chat_or_script_host_is_not_an_analytics_host(tmp_path):
    """#313: the scanner drops these as noise, but they are no beacon (a chat message, user feedback)."""
    rec = _id_recorder(tmp_path)
    for url in ("https://api-iam.intercom.io/messenger/web/conversations", "https://js.intercomcdn.com/x",
                "https://connect.facebook.net/signals/config",
                "https://sentry.io/api/0/projects/acme/shop/user-feedback/",   # Codex review: a real write
                "https://api.datadoghq.com/api/v1/dashboard",
                "https://o1.ingest.sentry.io/api/1/envelope/"):   # round 2: also user feedback
        assert rec.guard.write_counts("POST", url, False), url
        rec._add_request(_item("r1", "step:s1", url=url))
        assert "passive_ping" not in rec._requests[-1]
    for url in ("https://www.google-analytics.com/g/collect", "https://www.facebook.com/tr/", "https://api.segment.io/v1/t"):
        assert not rec.guard.write_counts("POST", url, False), url


def test_the_dynatrace_beacon_is_analytics_but_dynatrace_itself_counts(tmp_path):
    """#368: Springfield's accordion click sets off POST /bf to Dynatrace."""
    rec = _id_recorder(tmp_path)
    beacon = "https://bf12345abc.bf.dynatrace.com/bf?type=js3"
    assert not rec.guard.write_counts("POST", beacon, False)
    rec._add_request(_item("r1", "step:s1", url=beacon))
    assert rec._requests[-1].get("passive_ping") is True
    assert rec.guard.write_counts("POST", "https://abc123.live.dynatrace.com/api/v2/settings", False)


def test_google_beacons_are_analytics_but_other_google_writes_count(tmp_path):
    """#315: GA4, Ads and Merchant Center pings on www.google.com and friends."""
    rec = _id_recorder(tmp_path)
    for url in ("https://analytics.google.com/g/collect", "https://www.google.com/ccm/collect",
                "https://www.google.com/pagead/1p-conversion/1/", "https://www.merchant-center-analytics.goog/mc/collect"):
        assert not rec.guard.write_counts("POST", url, False), url
        rec._add_request(_item("r1", "step:s1", url=url))
        assert rec._requests[-1].get("passive_ping") is True, url
    url = "https://www.google.com/recaptcha/api2/reload"
    assert rec.guard.write_counts("POST", url, False)
    rec._add_request(_item("r2", "step:s1", url=url))
    assert "passive_ping" not in rec._requests[-1]



# -- #311: the site map says which writes were passive pings (passive_ping) -----------------------
def _flags(rec, *items):
    for item in items:
        rec._add_request(item)
    return {i["id"]: i.get("passive_ping") for i in rec._export_requests(rec._requests)}


def test_a_learned_ping_is_marked_passive_in_the_site_map(tmp_path):
    rec = _id_recorder(tmp_path)
    _ping(rec, 3)
    ping = _item("r1", "page_load:p1", url=SITE + "/api/track")
    get = _item("r3", "page_load:p1", url=SITE + "/api/track") | {"method": "GET"}
    assert _flags(rec, ping, _item("r2", "page_load:p1", url=SITE + "/api/save"), get) == {
        "r1": True, "r2": None, "r3": None}   # absent, never false; a read is never a ping


def test_a_steps_ping_is_judged_when_the_step_started(tmp_path):
    rec = _id_recorder(tmp_path)
    _ping(rec, 3)
    rec._on_step({"page": None}, {"kind": "click", "css_selector": "a", "label": "x", "value": ""})
    rec._trigger = None
    _ping(rec, 3, url=SITE + "/api/later")   # passive only after s1 started
    rec._on_step({"page": None}, {"kind": "click", "css_selector": "b", "label": "y", "value": ""})
    assert _flags(rec, _item("r1", "step:s1", url=SITE + "/api/track"),
                  _item("r2", "step:s1", url=SITE + "/api/later"),
                  _item("r3", "step:s2", url=SITE + "/api/later")) == {"r1": True, "r2": None, "r3": True}


def test_a_ping_on_a_redacted_path_is_still_marked(tmp_path):
    """Codex review: _passive holds the raw path, the item a redacted one ({token}, typed text)."""
    rec = _id_recorder(tmp_path)
    token, typed = SITE + "/api/track/a8Fk2LmQ9xZ7pW3nB6vR1tY", SITE + "/api/track/REAL_NICKNAME"
    _fill(rec, "REAL_NICKNAME")
    rec._trigger = None
    _ping(rec, 3, url=token)
    _ping(rec, 3, url=typed)
    flags = _flags(rec, _item("r1", "page_load:p1", url=token), _item("r2", "page_load:p1", url=typed))
    assert "a8Fk2LmQ9xZ7pW3nB6vR1tY" not in rec._requests[0]["url"]   # the item is redacted
    assert flags == {"r1": True, "r2": True}


def test_a_graphql_mutation_is_not_passive_because_a_query_on_its_path_is(tmp_path):
    """#525: a Shopify page polls `query cart` on POST /graphql; a click's `mutation cartLinesAdd` there is a write."""
    import json
    rec = _on_site(_id_recorder(tmp_path))
    url, json_type = SITE + "/graphql", {"content-type": "application/json"}
    query = json.dumps({"query": "query cart { cart { id } }"})
    mutation = json.dumps({"query": "mutation cartLinesAdd { cartLinesAdd { cart { id } } }"})
    _ping(rec, 3, url=url, body=query)
    rec._on_step({"page": None}, {"kind": "click", "css_selector": "a", "label": "Add", "value": ""})
    assert rec.guard.decide("POST", url, False, headers=json_type, body=query) == "allow"
    assert rec.guard.writes_seen == 0                                  # the poll stays passive
    assert rec.guard.decide("POST", url, False, headers=json_type, body=mutation) == "allow"
    assert rec.guard.writes_seen == 1                                  # the mutation counts
    gql = lambda name, kind: {"graphql": [{"operation_name": name, "operation_type": kind}]}  # noqa: E731
    assert _flags(rec, _item("r1", "step:s1", url=url) | gql("cart", "query"),
                  _item("r2", "step:s1", url=url) | gql("cartLinesAdd", "mutation")) == {"r1": True, "r2": None}


def test_a_graphql_call_it_cannot_tell_apart_always_counts(tmp_path):
    """#525 Codex review: a hash-only persisted call has no name nor type, and the parser reads 20 entries of a
    batch (dropping some, such as two operations with no name), so a mutation would key like the poll."""
    import json
    rec = _id_recorder(tmp_path)
    url, ctype = SITE + "/graphql", "application/json"
    hashed = lambda h: json.dumps({"extensions": {"persistedQuery": {"version": 1, "sha256Hash": h}}})  # noqa: E731
    _ping(rec, 3, url=url, body=hashed("aaa"))
    assert rec.guard.write_counts("POST", url, False, hashed("aaa"), ctype)
    assert rec.guard.write_counts("POST", url, False, hashed("bbb"), ctype)
    assert not rec._passive
    batch = [{"query": "query a { x } query b { y }"}] + [{"query": "query cart { cart { id } }"}] * 19   # 19 calls read
    _ping(rec, 3, url=url, body=json.dumps(batch))
    assert not rec.guard.write_counts("POST", url, False, json.dumps(batch), ctype)   # 20 entries: all read, passive
    cut = json.dumps(batch + [{"query": "mutation cartLinesAdd { x }"}])               # entry 21: never read
    _ping(rec, 3, url=url, body=cut)
    assert rec.guard.write_counts("POST", url, False, cut, ctype)


def test_cdp_gives_the_body_and_content_type_to_the_write_cap():
    """#525 Codex review: the browser-wide session (_on_paused) sends the CDP headers (any case) and postData."""
    from test_guard import _FakeSession, _paused
    seen = []
    g = Guard("http://x.test", max_writes=5)
    g.write_counts = lambda *a: seen.append(a) or True
    ev = _paused("1", "POST", "http://x.test/graphql", hop=False, rtype="Fetch")
    ev["request"] |= {"headers": {"Content-Type": "application/json"}, "postData": '{"query": "mutation m { x }"}'}
    g._on_paused(_FakeSession(), ev)
    assert seen == [("POST", "http://x.test/graphql", False, '{"query": "mutation m { x }"}', "application/json")]


def test_a_typed_graphql_name_keeps_its_passive_ping(tmp_path):
    """#525 Codex review: the item's operation name is scrubbed (typed text); the verdict reads it before that."""
    import json
    rec = _id_recorder(tmp_path)
    _fill(rec, "Searcher")
    rec._trigger = None
    url = SITE + "/graphql"
    _ping(rec, 3, url=url, body=json.dumps({"query": "query Searcher { s }"}))
    item = _item("r1", "page_load:p1", url=url) | {
        "graphql": [{"operation_name": "Searcher", "operation_type": "query"}]}
    assert _flags(rec, item) == {"r1": True}
    assert rec._requests[0]["graphql"][0]["operation_name"] is None   # the item is still scrubbed


def test_an_analytics_write_is_a_ping_a_blocked_navigation_never(tmp_path):
    rec = _id_recorder(tmp_path)
    _ping(rec, 3)
    rec._add_blocked({"method": "POST", "url": "https://www.google-analytics.com/g/collect",
                      "reason": "block_origin", "trigger": "page_load:p1", "navigation": False})
    rec._add_blocked({"method": "POST", "url": SITE + "/api/track", "reason": "block_writes",
                      "trigger": "page_load:p1", "navigation": True})   # a form post to the ping's path
    out = rec._export_requests(rec._requests)
    assert [r.get("passive_ping") for r in out] == [True, None]


# -- the guard lists every write it let through, and the recorder logs them ----------------------
def test_the_guard_lists_every_write_it_let_through():
    guard = Guard("http://x.test", max_writes=1)
    guard.write_counts = lambda method, url, navigation, *_: not url.endswith("/api/track")
    guard.trigger_provider = lambda: "step:s4"
    guard.decide("POST", "http://x.test/api/track", False)
    guard.decide("GET", "http://x.test/menu", False)                 # a read: not listed
    guard.decide("POST", "http://x.test/api/favorites", False)
    guard.decide("DELETE", "http://x.test/api/cart/1", False)          # over the cap: in blocked
    assert [(w["method"], w["url"], w["counted"], w["n"], w["trigger"]) for w in guard.writes] == [
        ("POST", "http://x.test/api/track", False, 0, "step:s4"),
        ("POST", "http://x.test/api/favorites", True, 1, "step:s4")]
    assert [b["reason"] for b in guard.blocked] == ["block_writes"]


def test_the_log_says_which_writes_counted_and_why_not(tmp_path):
    import json
    rec = _on_site(_id_recorder(tmp_path))
    _ping(rec, 3)                                                      # learned: passive
    rec._trigger = "step:s2"
    for url in (SITE + "/api/track", SITE + "/api/save?token=SECRET123abc"):
        assert rec.guard.decide("POST", url, False) == "allow"
    rec._tick()
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text("utf-8").splitlines()]
    counts = [x for x in lines if x["type"] == "write_count"]
    assert [(c["counted"], c.get("why"), c["n"], c["max"], c["trigger"]) for c in counts] == [
        (False, "passive ping", 0, 30, "step:s2"),
        (True, None, 1, 30, "step:s2")]
    assert "SECRET123abc" not in json.dumps(counts)



def test_logged_writes_leave_the_guard_and_none_is_logged_twice(tmp_path):
    rec = _on_site(_id_recorder(tmp_path))
    for _ in range(3):
        rec.guard.decide("POST", SITE + "/api/save", False)
    rec._tick()
    assert rec.guard.writes == []                      # no history kept in memory
    rec._tick()
    log = (tmp_path / "log.jsonl").read_text("utf-8")
    assert log.count('"write_count"') == 3


def test_writes_are_logged_when_the_recorder_thread_ends_on_an_error(tmp_path):
    import pytest
    from webmcp_forge_explorer.recorder import Recorder
    rec = Recorder("http://127.0.0.1:1", Guard(SITE), tmp_path / "log.jsonl")
    rec.guard.decide("POST", SITE + "/api/save", False)   # decided, not yet logged
    with pytest.raises(RuntimeError):
        rec.start(timeout=60)                             # no Chrome there: the thread fails
    assert '"write_count"' in (tmp_path / "log.jsonl").read_text("utf-8")


SEED = {"forms": [
    {"method": "get", "action": "http://x.test/reserve/availability", "risk": "irreversible"},
    {"method": "get", "action": "http://x.test/newsletter/unsubscribe", "risk": "irreversible"},
    {"method": "get", "action": "http://x.test/search", "risk": "safe"},
    {"method": "post", "action": "http://x.test/reserve", "risk": "irreversible"},
]}


def test_lookups_are_the_get_forms_tagged_irreversible():
    assert irreversible_lookups(SEED) == ("/newsletter/unsubscribe", "/reserve/availability")
    assert irreversible_lookups(None) == ()


def test_briefing_says_look_first_for_get_forms():
    text = build_briefing(_state(), _state()["tasks"][0],
                          look_first=("/newsletter/unsubscribe", "/reserve/availability"))
    assert "look before sending" in text
    assert "- /newsletter/unsubscribe" in text and "- /reserve/availability" in text


def test_lookups_are_capped():
    seed = {"forms": [{"method": "get", "action": f"http://x.test/u{i}", "risk": "irreversible"}
                      for i in range(250)]}
    assert len(irreversible_lookups(seed)) == 40


def test_a_huge_safety_list_does_not_raise():
    text = build_briefing(_state(), _state()["tasks"][0], max_chars=300,
                          do_not_press=tuple(f"Button number {i}" for i in range(40)))
    assert "- Button number 39" in text


def test_look_first_survives_a_small_cap():
    state = _state()
    task = dict(state["tasks"][0], goal="x" * 5000)
    text = build_briefing(state, task, max_chars=900, do_not_press=("Order now",),
                          look_first=("/newsletter/unsubscribe",))
    assert len(text) <= 900 and "- /newsletter/unsubscribe" in text and "- Order now" in text
