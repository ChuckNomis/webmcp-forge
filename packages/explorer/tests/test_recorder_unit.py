"""Recorder event handlers with fake pages (no browser)."""
from __future__ import annotations

from webmcp_forge_explorer.guard import Guard
from webmcp_forge_explorer.recorder import FlowRecording, Recorder


class _Frame:
    def __init__(self, url):
        self.url = url


class _Page:
    def __init__(self, url):
        self.main_frame = _Frame(url)
        self.url = url


class _Rec:
    def __init__(self):
        self.triggers = []

    def set_trigger(self, t):
        self.triggers.append(t)


def _recorder(tmp_path):
    rec = Recorder("http://127.0.0.1:1", Guard("http://127.0.0.1:2", extra_payment_hosts=("pay.test",)),
                   tmp_path / "log.jsonl")
    return rec


def test_landing_on_a_payment_url_gets_no_page_id(tmp_path):
    """A 302 can land the main frame on the payment host for a moment; it is not a site page."""
    rec = _recorder(tmp_path)
    page = _Page("http://pay.test/checkout?card=1")
    rec._recs[page] = _Rec()
    rec._on_navigated(page, page.main_frame)
    assert rec._page_ids == {}


def test_a_site_page_gets_a_page_id(tmp_path):
    rec = _recorder(tmp_path)
    page = _Page("http://127.0.0.1:2/shop")
    rec._recs[page] = _Rec()
    rec._on_navigated(page, page.main_frame)
    assert list(rec._page_ids) == ["http://127.0.0.1:2/shop"]
    assert rec._recs[page].triggers == ["page_load:p1"]


# -- helpers for the redaction tests ----------------------------------------------------------
import json  # noqa: E402

from webmcp_forge_explorer.identity import make_identity  # noqa: E402


def _item(i, trig, body=None, url="http://127.0.0.1:2/api/save", query=None, response=None):
    return {"id": i, "method": "POST", "url": url, "path_template": "/api/save", "query": query or {},
            "request_headers": {}, "content_type": "application/json", "request_body_sample": body,
            "status": 200, "response_sample": response,
            "inferred_schema": {"request": None, "response": None},
            "triggered_by": trig, "auth_required": False}


def _fill(rec, value, selector="input.x", blanked=None):
    """blanked: a password/card field. The step script blanks its value in the step and sends the
    real text only to the __webmcp_forge_typed_secret binding."""
    if blanked is not None:
        rec._on_typed_secret({"page": None}, {"value": blanked})
    rec._on_step({"page": None}, {"kind": "fill", "css_selector": selector, "label": "", "value": value})


def _id_recorder(tmp_path):
    rec = Recorder("http://127.0.0.1:1", Guard("http://127.0.0.1:2", extra_payment_hosts=("pay.test",)),
                   tmp_path / "log.jsonl", identity=make_identity("t1"))
    rec._log = (tmp_path / "log.jsonl").open("a", encoding="utf-8")
    return rec


def _log(rec, tmp_path):
    rec._close_log()
    return (tmp_path / "log.jsonl").read_text(encoding="utf-8")


# -- finding 2: typed values never reach request samples --------------------------------------
def test_typed_values_are_scrubbed_from_request_samples(tmp_path):
    rec = _id_recorder(tmp_path)
    _fill(rec, "REAL_NICKNAME")
    _fill(rec, "real.person@example.net")
    _fill(rec, "scan+t1@example.com")                     # the fake identity: kept
    _fill(rec, "", selector="input[type=password]", blanked="hunter2pass")
    _fill(rec, "", selector="input.card", blanked="4111 1111 1111 1111")
    body = json.dumps({"nickname": "REAL_NICKNAME", "mail": "real.person@example.net",
                       "contact": "scan+t1@example.com", "word": "hunter2pass",
                       "num": "4111 1111 1111 1111", "note": "hi REAL_NICKNAME!"})
    rec._add_request(_item("r1", "step:s5", body=body,
                           url="http://127.0.0.1:2/api/save?q=REAL_NICKNAME&who=real.person%40example.net",
                           query={"q": ["REAL_NICKNAME"], "who": ["real.person@example.net"]},
                           response='{"echo": "REAL_NICKNAME"}'))
    rec._add_request(_item("r2", "step:s5",
                           body="nickname=REAL_NICKNAME&email=real.person%40example.net&w=hunter2pass"))
    out = rec._export_requests(rec._requests)
    text = json.dumps(out) + _log(rec, tmp_path)
    for secret in ("REAL_NICKNAME", "real.person", "hunter2pass", "4111"):
        assert secret not in text, secret
    assert "scan+t1@example.com" in out[0]["request_body_sample"]
    assert "<typed>" in out[0]["request_body_sample"] and "<typed>" in out[1]["request_body_sample"]
    assert out[0]["query"]["q"] == ["<typed>"] and "<typed>" in out[0]["url"]


def test_a_typed_value_with_letters_and_a_quote_is_scrubbed_from_a_json_sample(tmp_path):
    """Codex review: a sample keeps Hebrew letters as letters, so there the value is letters plus an escaped quote."""
    rec = _id_recorder(tmp_path)
    secret = '\u05e1\u05d5\u05d3 "\u05e9\u05dc\u05d9"'
    _fill(rec, secret)
    rec._add_request(_item("r1", "step:s1", body=json.dumps({"nick": secret}, ensure_ascii=False),
                           response=json.dumps({"echo": secret})))
    text = json.dumps(rec._export_requests(rec._requests), ensure_ascii=False) + _log(rec, tmp_path)
    assert "\u05e9\u05dc\u05d9" not in text and "u05e9" not in text and "<typed>" in text


def test_a_value_learned_after_the_request_is_scrubbed_on_export(tmp_path):
    rec = _id_recorder(tmp_path)
    rec._add_request(_item("r1", "page_load:p1", body='{"nick": "LATE_NICKNAME"}'))
    _fill(rec, "LATE_NICKNAME")
    assert "LATE_NICKNAME" not in json.dumps(rec._export_requests(rec._requests))


def test_card_shaped_digit_runs_are_redacted(tmp_path):
    rec = _id_recorder(tmp_path)
    body = '{"a": "5555555555554444", "b": "5555-5555-5555-4444", "ts": 1729584000001, "qty": 2}'
    rec._add_request(_item("r1", "page_load:p1", body=body))
    sample = rec._export_requests(rec._requests)[0]["request_body_sample"]
    assert "5555" not in sample and sample.count("<card>") == 2
    assert "1729584000001" in sample and '"qty": 2' in sample      # not Luhn: kept


def test_short_typed_values_do_not_mangle_samples(tmp_path):
    rec = _id_recorder(tmp_path)
    _fill(rec, "2")
    rec._add_request(_item("r1", "step:s1", body='{"qty": 2, "id": "12"}'))
    assert rec._export_requests(rec._requests)[0]["request_body_sample"] == '{"qty": 2, "id": "12"}'


def test_a_typed_word_inside_a_longer_word_of_the_site_stays(tmp_path):
    """The run typed "room" in a search box: the site's own path /api/rooms stays. Everywhere else
    (query, samples, selectors) typed text is hidden wherever it is, also inside a longer word."""
    rec = _id_recorder(tmp_path)
    _fill(rec, "room")
    item = _item("r1", "step:s1", url="http://127.0.0.1:2/api/rooms?q=sea%20room", query={"q": ["sea room"]},
                 response='{"rooms": ["Sea room"]}')
    item["path_template"] = "/api/rooms"
    rec._add_request(item)
    out = rec._export_requests(rec._requests)[0]
    assert out["path_template"] == "/api/rooms" and out["url"].endswith("/api/rooms?q=sea%20<typed>")
    assert out["query"]["q"] == ["sea <typed>"] and out["response_sample"] == '{"<typed>s": ["Sea <typed>"]}'
    assert rec._typed.url("http://127.0.0.1:2/rooms/room#room") == "http://127.0.0.1:2/rooms/<typed>#<typed>"
    assert not rec._selector_safe("button[data-user=id_room]")


def test_step_label_equal_to_the_typed_value_is_blanked(tmp_path):
    rec = _id_recorder(tmp_path)
    rec._on_step({"page": None}, {"kind": "fill", "css_selector": "input.n", "label": "REAL_NICKNAME",
                                  "value": "REAL_NICKNAME"})
    assert rec._steps[0]["label"] == "" and "REAL_NICKNAME" not in _log(rec, tmp_path)


# -- finding 4: URLs the recorder exposes ------------------------------------------------------
def test_redact_url_strips_credentials_and_path_tokens():
    from webmcp_forge_explorer.recorder import redact_url
    assert redact_url("https://alice:SECRET_PASSWORD@shop.test/a") == "https://shop.test/a"
    assert redact_url("https://shop.test/reset/a8Fk2LmQ9xZ7pW3nB6vR1tY/done") == \
        "https://shop.test/reset/{token}/done"
    assert redact_url("https://shop.test/o/123e4567-e89b-12d3-a456-426614174000") == "https://shop.test/o/{token}"
    assert redact_url("https://shop.test/k/0123456789abcdef0123") == "https://shop.test/k/{token}"
    assert "abc123" not in redact_url("https://shop.test/x?token=abc123")
    # ordinary paths stay readable
    for keep in ("https://shop.test/products/summer-sale-2024-tickets",
                 "https://shop.test/orders/12345678901234567890",
                 "https://shop.test/3-clothes/1-1-hummingbird-printed-t-shirt.html",
                 "http://127.0.0.1:8090/menu"):
        assert redact_url(keep) == keep
    assert redact_url(redact_url("https://u:p@shop.test/r/a8Fk2LmQ9xZ7pW3nB6vR1tY")) == \
        "https://shop.test/r/{token}"


def test_request_and_navigation_urls_are_redacted(tmp_path):
    rec = _id_recorder(tmp_path)
    rec._add_request(_item("r1", "page_load:p1",
                           url="https://alice:SECRET_PASSWORD@127.0.0.1:2/reset/a8Fk2LmQ9xZ7pW3nB6vR1tY"))
    page = _Page("http://127.0.0.1:2/shop")
    rec._recs[page] = _Rec()
    rec._on_navigated(page, page.main_frame)
    rec._on_step({"page": page}, {"kind": "click", "css_selector": "a", "label": "go", "value": ""})
    page.main_frame.url = page.url = "http://bob:SECRET2@127.0.0.1:2/reset/Zq81LmQ9xZ7pW3nB6vR1tYk"
    rec._on_navigated(page, page.main_frame)
    text = json.dumps(rec._requests) + json.dumps(rec._steps) + _log(rec, tmp_path)
    for secret in ("SECRET_PASSWORD", "a8Fk2LmQ9xZ7pW3nB6vR1tY", "SECRET2", "Zq81LmQ9xZ7pW3nB6vR1tYk"):
        assert secret not in text, secret
    assert rec._steps[0]["navigated_to"] == "http://127.0.0.1:2/reset/{token}"


def test_navigation_to_another_site_gets_no_page_id(tmp_path):
    rec = _recorder(tmp_path)
    page = _Page("https://evil.example/landing")
    rec._recs[page] = _Rec()
    rec._on_navigated(page, page.main_frame)
    assert rec._page_ids == {}


# -- finding 8: a block keeps the trigger it happened under ------------------------------------
def test_block_keeps_the_step_it_happened_in(tmp_path):
    rec = _id_recorder(tmp_path)
    rec._on_step({"page": None}, {"kind": "click", "css_selector": "button.a", "label": "a", "value": ""})
    rec.guard.decide("GET", "http://pay.test/pay", True)       # what the route handler does
    rec._on_step({"page": None}, {"kind": "click", "css_selector": "button.b", "label": "b", "value": ""})
    rec._tick()
    blocked = [r for r in rec._requests if "blocked_reason" in r]
    assert blocked and blocked[0]["triggered_by"] == "step:s1"
    assert blocked[0]["id"] in rec._raw_ids["s1"]


def test_redirect_block_is_not_marked_not_sent(tmp_path):
    rec = _id_recorder(tmp_path)
    rec.guard.blocked.append({"reason": "block_payment", "method": "GET", "url": "http://pay.test/sdk.js",
                              "how": "redirect", "navigation": False, "trigger": None})
    rec._tick()
    row = rec._requests[-1]
    assert row["blocked_how"] == "redirect" and "not_sent" not in row


# -- round 1: typed text in page URLs, path templates and headers ------------------------------
def test_typed_text_is_scrubbed_from_page_urls_and_navigated_to(tmp_path):
    rec = _id_recorder(tmp_path)
    page = _Page("http://127.0.0.1:2/shop")
    rec._recs[page] = _Rec()
    rec._on_navigated(page, page.main_frame)
    rec._on_step({"page": page}, {"kind": "fill", "css_selector": "input.q", "label": "", "value": "REAL_NICKNAME"})
    rec._on_step({"page": page}, {"kind": "click", "css_selector": "button", "label": "go", "value": ""})
    page.main_frame.url = page.url = "http://127.0.0.1:2/search?q=REAL_NICKNAME&pass=hunter2pass"
    rec._on_typed_secret({"page": page}, {"value": "hunter2pass"})
    rec._on_navigated(page, page.main_frame)
    pages = rec._export_pages()
    steps = rec._export_steps(rec._steps)
    text = json.dumps(pages) + json.dumps(steps) + _log(rec, tmp_path)
    assert "REAL_NICKNAME" not in text and "hunter2pass" not in text
    assert any("<typed>" in p["url"] for p in pages)


def test_typed_text_is_scrubbed_from_path_template_and_headers(tmp_path):
    rec = _id_recorder(tmp_path)
    _fill(rec, "realusername")
    item = _item("r1", "step:s1", url="http://127.0.0.1:2/api/available/realusername")
    item["path_template"] = "/api/available/realusername"
    item["request_headers"] = {"x-user": "realusername", "accept": "application/json"}
    rec._add_request(item)
    out = rec._export_requests(rec._requests)[0]
    assert "realusername" not in json.dumps(out) + _log(rec, tmp_path)
    assert out["path_template"] == "/api/available/<typed>"
    assert out["request_headers"]["accept"] == "application/json"


def test_every_prefix_of_a_secret_is_scrubbed(tmp_path):
    """The step script sends a password field's value on every input event, so each prefix is known."""
    rec = _id_recorder(tmp_path)
    word = "hunter2pass"
    for n in range(1, len(word) + 1):
        rec._on_typed_secret({"page": None}, {"value": word[:n]})
        rec._add_request(_item(f"r{n}", "page_load:p1", body=json.dumps({"pw": word[:n]})))
    text = json.dumps(rec._export_requests(rec._requests)) + _log(rec, tmp_path)
    for n in range(3, len(word) + 1):
        assert word[:n] not in text, word[:n]


# -- a card field ends the run ------------------------------------------------------------------
def test_card_field_sets_stop_reason(tmp_path):
    rec = _recorder(tmp_path)
    assert rec.stop_reason() is None
    rec._on_card_field({"page": _Page("http://127.0.0.1:2/pay?token=abc123&x=1")}, {"selector": "input"})
    reason = rec.stop_reason()
    assert reason.startswith("card field on http://127.0.0.1:2/pay")
    assert "abc123" not in reason   # the page URL is redacted like other URLs


def test_guard_stop_wins_when_first(tmp_path):
    rec = _recorder(tmp_path)
    rec.guard.stopped_by = "blocked pay.test"
    rec._on_card_field({"page": _Page("http://127.0.0.1:2/p")}, {})
    assert rec.stop_reason() == "blocked pay.test"


def test_card_stop_wins_when_first(tmp_path):
    rec = _recorder(tmp_path)
    rec._on_card_field({"page": _Page("http://127.0.0.1:2/p")}, {})
    rec.guard.stopped_by = "blocked pay.test"
    assert rec.stop_reason().startswith("card field on ")


def test_flow_stopped_by_card_field(tmp_path):
    rec = _recorder(tmp_path)
    rec._flow_start("a")
    rec._on_card_field({"page": _Page("http://127.0.0.1:2/p")}, {})
    flow = _end(rec)
    assert flow.stopped_by.startswith("card field on ")
    rec._flow_start("b")   # a card field from an earlier flow is not this flow's stop
    assert _end(rec).stopped_by is None


def _end(rec):
    """_flow_end without Chrome: there are no pages to wait for."""
    return rec._flow_end()


def test_a_card_stop_wins_over_a_payment_stop_in_one_flow(tmp_path):
    rec = _recorder(tmp_path)
    rec._flow_start("pay")
    assert rec.guard.decide("GET", "http://pay.test/checkout", True) == "block_payment"
    rec._on_card_field({"page": _Page("http://127.0.0.1:2/p")}, {})
    assert _end(rec).stopped_by.startswith("card field on ")


def test_a_redirect_hop_chrome_dropped_is_not_sent_but_a_payment_hop_may_have_been(tmp_path):
    rec = _id_recorder(tmp_path)
    base = {"method": "POST", "how": "redirect", "navigation": False, "trigger": None}
    rec._add_blocked({**base, "reason": "block_irreversible", "url": "http://127.0.0.2/reserve",
                      "not_sent": True})
    rec._add_blocked({**base, "reason": "block_payment", "url": "http://pay.test/charge"})
    dropped, payment = rec._requests[-2:]
    assert dropped["not_sent"] is True and dropped["blocked_how"] == "redirect"
    assert "not_sent" not in payment       # a DNS-blocked hop: whether it left is not known


# -- a slow page load keeps its step's window open ---------------------------------------------
class _Doc:
    """A main-frame document request (a form GET to the same path)."""
    resource_type, method = "document", "GET"

    def __init__(self, page, url):
        self.url, self.frame = url, page.main_frame

    def is_navigation_request(self):
        return True


class _DrainRec(_Rec):
    def drain(self):
        return []

    def take_failures(self):
        return []


def _search_step(tmp_path):
    rec = _recorder(tmp_path)
    page = _Page("http://127.0.0.1:2/")
    rec._recs[page] = _DrainRec()
    rec._on_navigated(page, page.main_frame)
    rec._on_step({"page": page}, {"kind": "click", "css_selector": "input[type=submit]",
                                  "label": "Find jobs", "value": ""})
    doc = _Doc(page, "http://127.0.0.1:2/?s=admin&job_region=dan")
    rec._on_request(doc, page)
    rec._last_activity -= 10   # far past IDLE_SECONDS with no other request
    rec._tick()
    return rec, page, doc


def test_a_slow_same_path_page_load_still_sets_navigated_to(tmp_path):
    rec, page, doc = _search_step(tmp_path)
    assert rec._trigger == "step:s1"   # still open: the step's own page load has no answer yet
    page.main_frame.url = page.url = doc.url
    rec._on_navigated(page, page.main_frame)
    assert rec._steps[0]["navigated_to"] == "http://127.0.0.1:2/?s=admin&job_region=dan"
    assert rec._nav_pending == {}


def test_a_page_load_that_never_commits_lets_the_window_close(tmp_path):
    rec, page, doc = _search_step(tmp_path)
    rec._on_document_done(doc)          # e.g. a 204, a download or a blocked request
    rec._last_activity -= 10
    rec._tick()
    assert rec._trigger is None and rec._steps[0]["navigated_to"] is None


import pytest  # noqa: E402


@pytest.mark.parametrize("same_document", ["http://127.0.0.1:2/#results",       # a hash change
                                           "http://127.0.0.1:2/?tab=filters"])  # history.pushState
def test_a_same_document_navigation_does_not_end_the_page_load_wait(tmp_path, same_document):
    """framenavigated also fires for a hash change or pushState in the old page. Only the commit
    of the step's own page load ends its wait; that commit is the step's navigated_to."""
    rec, page, doc = _search_step(tmp_path)
    page.main_frame.url = page.url = same_document
    rec._on_navigated(page, page.main_frame)
    rec._last_activity -= 10
    rec._tick()
    assert rec._trigger == "step:s1" and doc in rec._nav_pending   # still waiting for the answer
    page.main_frame.url = page.url = doc.url + "#top"                # the real commit
    rec._on_navigated(page, page.main_frame)
    assert rec._steps[0]["navigated_to"] == doc.url + "#top"
    assert rec._nav_pending == {}


def test_the_first_real_navigation_stays_navigated_to(tmp_path):
    """A second page load in the same step window (a script redirect after the results page) does
    not replace the first commit."""
    rec, page, doc = _search_step(tmp_path)
    page.main_frame.url = page.url = doc.url
    rec._on_navigated(page, page.main_frame)
    later = _Doc(page, "http://127.0.0.1:2/jobs")
    rec._on_request(later, page)
    page.main_frame.url = page.url = later.url
    rec._on_navigated(page, page.main_frame)
    assert rec._steps[0]["navigated_to"] == doc.url


class _Clock:
    def __init__(self, now):
        self.now = now

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.now += s


def test_a_redirect_chain_shares_one_page_load_deadline(tmp_path, monkeypatch):
    """NAV_WAIT_SECONDS is one deadline for the whole chain: a redirect hop does not restart it."""
    import webmcp_forge_explorer.recorder as recorder_mod
    clock = _Clock(1000.0)
    monkeypatch.setattr(recorder_mod, "time", clock)
    rec = _recorder(tmp_path)
    page = _Page("http://127.0.0.1:2/")
    rec._recs[page] = _DrainRec()
    rec._on_navigated(page, page.main_frame)
    rec._on_step({"page": page}, {"kind": "click", "css_selector": "button", "label": "Go", "value": ""})
    first = _Doc(page, "http://127.0.0.1:2/search?q=1")
    rec._on_request(first, page)
    clock.now = 1020.0                          # the first answer is a 302, 20 s later
    rec._on_document_done(first)                # Playwright: requestfinished for the redirected hop ...
    hop = _Doc(page, "http://127.0.0.1:2/results?q=1")
    hop.redirected_from = first
    rec._on_request(hop, page)                  # ... then a request for the next hop
    clock.now = 1025.0
    rec._tick()
    assert rec._trigger == "step:s1"            # 25 s since the chain began: still waiting
    clock.now = 1031.0
    rec._tick()
    assert rec._trigger is None                 # 31 s since the chain began: the wait is over


def test_a_page_load_back_to_the_start_url_clears_a_pushstate_navigated_to(tmp_path):
    """Submit /?s=admin, the old page does pushState /?tab=filters while the answer is on its way,
    then the server redirects back to /. The real commit replaces the pushState URL; it lands on
    the step's starting URL, so the step did not go anywhere new."""
    rec, page, doc = _search_step(tmp_path)
    page.main_frame.url = page.url = "http://127.0.0.1:2/?tab=filters"   # pushState in the old page
    rec._on_navigated(page, page.main_frame)
    assert rec._steps[0]["navigated_to"] == "http://127.0.0.1:2/?tab=filters"
    rec._on_document_done(doc)                       # the 302 ...
    hop = _Doc(page, "http://127.0.0.1:2/")
    hop.redirected_from = doc
    rec._on_request(hop, page)                       # ... back to the start page
    page.main_frame.url = page.url = hop.url         # the real commit
    rec._on_navigated(page, page.main_frame)
    assert rec._nav_pending == {}
    assert rec._steps[0]["navigated_to"] is None


def test_a_page_load_elsewhere_replaces_a_pushstate_navigated_to_after_a_redirect(tmp_path):
    rec, page, doc = _search_step(tmp_path)
    page.main_frame.url = page.url = "http://127.0.0.1:2/?tab=filters"
    rec._on_navigated(page, page.main_frame)
    rec._on_document_done(doc)
    hop = _Doc(page, "http://127.0.0.1:2/results?s=admin")
    hop.redirected_from = doc
    rec._on_request(hop, page)
    page.main_frame.url = page.url = hop.url
    rec._on_navigated(page, page.main_frame)
    assert rec._steps[0]["navigated_to"] == "http://127.0.0.1:2/results?s=admin"


def test_redirect_hops_after_the_chain_deadline_do_not_keep_the_step_open(tmp_path, monkeypatch):
    """A chain whose hops come faster than IDLE_SECONDS: the 30 s are a hard bound. Once they are
    over, later hops of that chain no longer keep the step's window open."""
    import webmcp_forge_explorer.recorder as recorder_mod
    clock = _Clock(1000.0)
    monkeypatch.setattr(recorder_mod, "time", clock)
    rec = _recorder(tmp_path)
    page = _Page("http://127.0.0.1:2/")
    rec._recs[page] = _DrainRec()
    rec._on_navigated(page, page.main_frame)
    rec._on_step({"page": page}, {"kind": "click", "css_selector": "button", "label": "Go", "value": ""})
    prev = _Doc(page, "http://127.0.0.1:2/hop/0")
    rec._on_request(prev, page)
    closed_at = None
    for n in range(1, 38):                           # one hop a second, for 37 s
        for half in (0.5, 1.0):
            clock.now = 1000.0 + n - 1 + half
            rec._tick()
            if closed_at is None and rec._trigger is None:
                closed_at = clock.now - 1000.0
        rec._on_document_done(prev)
        hop = _Doc(page, f"http://127.0.0.1:2/hop/{n}")
        hop.redirected_from = prev
        rec._on_request(hop, page)
        prev = hop
    assert closed_at is not None and 30.0 <= closed_at <= 31.5, closed_at


class _LivePage(_Page):
    """A page whose wait_for_timeout moves the fake clock and runs what is due (a late commit)."""
    def __init__(self, url, clock):
        super().__init__(url)
        self.clock, self.due = clock, []

    def is_closed(self):
        return False

    def wait_for_timeout(self, ms):
        self.clock.now += ms / 1000
        for at, fn in list(self.due):
            if self.clock.now >= at:
                self.due.remove((at, fn))
                fn()


def _flow_with_slow_submit(tmp_path, monkeypatch):
    import webmcp_forge_explorer.recorder as recorder_mod
    clock = _Clock(1000.0)
    monkeypatch.setattr(recorder_mod, "time", clock)
    rec = _recorder(tmp_path)
    page = _LivePage("http://127.0.0.1:2/", clock)
    rec._recs[page] = _DrainRec()
    rec._on_navigated(page, page.main_frame)
    rec._flow_start("search")
    rec._on_step({"page": page}, {"kind": "click", "css_selector": "input[type=submit]",
                                  "label": "Find jobs", "value": ""})
    doc = _Doc(page, "http://127.0.0.1:2/?s=admin")
    rec._on_request(doc, page)
    return rec, page, doc, clock


def test_a_flow_that_ends_during_its_page_load_waits_for_the_commit(tmp_path, monkeypatch):
    rec, page, doc, clock = _flow_with_slow_submit(tmp_path, monkeypatch)

    def commit():
        page.main_frame.url = page.url = doc.url
        rec._on_navigated(page, page.main_frame)

    page.due.append((clock.now + 2.5, commit))       # the answer comes 2.5 s after end_flow
    flow = rec._flow_end()
    assert flow.steps[0]["navigated_to"] == "http://127.0.0.1:2/?s=admin"


def test_the_flow_end_wait_for_a_page_load_is_bounded(tmp_path, monkeypatch):
    """A page load that never answers: mark_flow_end gives up well inside the 30 s its caller
    waits for it (Recorder._call)."""
    import webmcp_forge_explorer.recorder as recorder_mod
    rec, page, doc, clock = _flow_with_slow_submit(tmp_path, monkeypatch)
    start = clock.now
    flow = rec._flow_end()
    assert clock.now - start <= recorder_mod.FLOW_END_WAIT_SECONDS + 0.5 < 30.0
    assert flow.steps[0]["navigated_to"] is None


class _SlowLivePage(_LivePage):
    """A page for a real NetworkRecorder: each wait_for_timeout takes 300 ms of wall-clock
    time, whatever it was asked for (slow event delivery)."""
    def on(self, event, handler):
        pass

    def wait_for_timeout(self, ms):
        self.clock.now += 0.3


class _Fetch:
    resource_type, method = "fetch", "GET"

    def __init__(self, url):
        self.url = url


def test_the_flow_end_wait_for_calls_is_bounded_in_wall_clock_time(tmp_path, monkeypatch):
    """Two tabs, each with a call that never answers. wait_idle counts the 50 ms sleeps it asks
    for, so with slow sleeps each tab alone could take 12 s (24 s in all). The flow end still
    stops inside its budget: the budget's end goes to wait_idle as a wall-clock deadline."""
    import webmcp_forge_explorer.recorder as recorder_mod
    import webmcp_forge_scanner.capture as capture_mod
    from webmcp_forge_scanner.capture import NetworkRecorder
    from webmcp_forge_scanner.extract import IdAllocator
    clock = _Clock(1000.0)
    monkeypatch.setattr(recorder_mod, "time", clock)
    monkeypatch.setattr(capture_mod, "time", clock, raising=False)
    rec = _recorder(tmp_path)
    for n in (1, 2):
        page = _SlowLivePage(f"http://127.0.0.1:2/tab{n}", clock)
        net = NetworkRecorder(page, IdAllocator())
        net._on_start(_Fetch(f"http://127.0.0.1:2/api/poll{n}"))   # never finishes
        rec._recs[page] = net
    rec._flow_start("two tabs")
    start = clock.now
    rec._flow_end()
    assert clock.now - start <= recorder_mod.FLOW_END_WAIT_SECONDS + 0.5


def _filled_flow(tmp_path):
    rec = _recorder(tmp_path)
    rec._flow_start("apply")
    rec._on_step({"page": _Page("http://127.0.0.1:2/jobs/a/")},
                 {"kind": "fill", "css_selector": "input#your-name", "label": "Name", "value": "x"})
    return rec


def test_end_flow_unless_keeps_a_refused_flow_open(tmp_path):
    rec = _filled_flow(tmp_path)
    seen = []
    flow, why = rec._end_flow_unless(lambda f: seen.append(f) or "Refused: no")
    assert why == "Refused: no" and flow is seen[0] and [s["kind"] for s in flow.steps] == ["fill"]
    assert rec._flow is not None   # still open
    flow, why = rec._end_flow_unless(lambda f: None)
    assert why is None and rec._flow is None   # ended: the same recording the check saw is returned
    assert [s["kind"] for s in flow.steps] == ["fill"]


def test_a_write_the_guard_let_through_is_in_the_flow(tmp_path):
    # A native form POST is a page load: no request row, but the guard saw the write.
    rec = _filled_flow(tmp_path)
    assert rec.guard.decide("POST", "http://127.0.0.1:2/jobs/a/", True) == "allow"
    flow = _end(rec)
    assert [(w["method"], w["navigation"]) for w in flow.sent_writes] == [("POST", True)]
    rec._flow_start("next")   # an earlier flow's write is not this flow's
    assert _end(rec).sent_writes == []


def test_sent_writes_are_redacted_with_a_secret_learned_later(tmp_path):
    rec = _id_recorder(tmp_path)
    rec._flow_start("apply")
    assert rec.guard.decide("POST", "http://127.0.0.1:2/send/LATE_NICKNAME", True) == "allow"
    rec._tick()   # the write is logged before the value is known
    _fill(rec, "LATE_NICKNAME")
    assert "LATE_NICKNAME" not in json.dumps(_end(rec).sent_writes)


def test_a_page_cannot_plant_a_read_or_an_unknown_step(tmp_path):
    # The binding is reachable from the page's own scripts: only the kinds the step script sends count.
    rec = _id_recorder(tmp_path)
    for kind in ("extract", "navigate", "teleport", ""):
        rec._on_step({"page": None}, {"kind": kind, "css_selector": "h3.x", "label": "x", "value": "x"})
    rec._on_step({"page": None}, {"kind": "click", "css_selector": "button.a", "label": "a", "value": ""})
    assert [s["kind"] for s in rec._steps] == ["click"]


class _Tab:
    def __init__(self, url):
        self.url = url

    def is_closed(self):
        return False


def _reading(tmp_path, answers):
    """A recorder with two own-site tabs A (acted on last) and B, whose page reads answer from `answers`."""
    rec = _id_recorder(tmp_path)
    a, b = _Tab("http://127.0.0.1:2/jobs/a/"), _Tab("http://127.0.0.1:2/jobs/b/")
    rec._recs = {a: None, b: None}
    rec._page_of = {a: "p1", b: "p2"}
    rec._last_page = a
    rec._flow = ("read", 0, 0, 0, 0, 0)
    rec._evaluate_read = lambda page, starts, ends, every=False: answers[page.url]
    return rec, a, b


def test_a_read_found_in_another_tab_makes_that_tab_the_one_acted_on(tmp_path):
    rec, a, b = _reading(tmp_path, {"http://127.0.0.1:2/jobs/a/": {"refused": "the words were not found"},
                                    "http://127.0.0.1:2/jobs/b/": {"css_selector": "h3.t", "text": "Title"}})
    step = rec._read_text_now("title", "Title", "")
    assert step["page_id"] == "p2" and rec._last_page is b


@pytest.mark.parametrize("choices,kept", [([["All", "North"]], [["All", "North"]]), ([["One"]], None),
                                           ("North", None), ([["x" * 201, "y"]], None), ([[1, 2]], None),
                                           ([["x" * 60, "y"]], [["x" * 40, "y"]])])
def test_a_reads_choices_pass_only_in_their_shape(tmp_path, choices, kept):
    """The page's loose radio groups go back to the agent only as 1 to 3 lists of 2 to 8 short strings."""
    rec, a, _ = _reading(tmp_path, {"http://127.0.0.1:2/jobs/a/": {"css_selector": "h3.t", "text": "Title",
                                                                   "choices": choices}})
    assert rec._read_text_now("title", "Title", "").get("choices") == kept


def test_a_tab_that_left_the_site_is_not_read(tmp_path):
    rec, a, b = _reading(tmp_path, {"about:blank": {"css_selector": "h3.t", "text": "Title"},
                                    "http://pay.test/checkout": {"css_selector": "h3.t", "text": "Title"}})
    a.url, b.url = "about:blank", "http://pay.test/checkout"   # page ids kept from before
    assert rec._read_text_now("title", "Title", "") == "Refused: no page of the site is open."


def test_a_secret_learned_later_is_scrubbed_from_the_whole_read(tmp_path):
    rec, a, _ = _reading(tmp_path, {"http://127.0.0.1:2/jobs/a/": {"css_selector": "p.t",
                                                                   "text": "x" * 76 + "FutureSecret here"}})
    rec._read_text_now("note", "xxx", "")
    rec._typed.add("FutureSecret")
    exported = rec._export_steps(rec._steps)[0]["value"]
    assert "Futu" not in exported and exported.startswith("x" * 76 + "<typ")



def test_a_read_whose_page_changed_meanwhile_is_refused(tmp_path):
    rec, a, _ = _reading(tmp_path, {})

    def navigates(page, starts, ends, every=False):   # the tab goes to another job while the reader runs
        page.url = "http://127.0.0.1:2/jobs/c/"
        rec._page_of[page] = "p9"
        return {"css_selector": "h3.t", "text": "Title"}
    rec._evaluate_read = navigates
    out = rec._read_text_now("title", "Title", "")
    assert isinstance(out, str) and out.startswith("Refused: ") and "changed" in out
    assert rec._steps == []


def test_a_read_stops_trying_tabs_after_its_time(tmp_path, monkeypatch):
    import webmcp_forge_explorer.recorder as recorder_mod
    rec, a, b = _reading(tmp_path, {"http://127.0.0.1:2/jobs/a/": {"refused": "the words were not found"},
                                    "http://127.0.0.1:2/jobs/b/": {"css_selector": "h3.t", "text": "Title"}})
    monkeypatch.setattr(recorder_mod, "READ_SECONDS", -1.0)
    assert "not found" in rec._read_text_now("title", "Title", "")


def test_the_log_keeps_no_sample_of_a_read(tmp_path):
    import json
    rec, a, _ = _reading(tmp_path, {"http://127.0.0.1:2/jobs/a/": {"css_selector": "p.t", "text": "Some page text"}})
    rec._log = (tmp_path / "log.jsonl").open("a", encoding="utf-8")
    rec._read_text_now("note", "Some", "")
    rec._close_log()
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    read = [x for x in lines if x["type"] == "step"][0]
    assert read["kind"] == "extract" and read["value"] == ""
    assert rec._steps[0]["value"] == "Some page text"


class _DocResponse:
    """A document answer as Playwright gives it (only what _on_response reads)."""
    def __init__(self, url, status=200, headers=None, rtype="document", page=None, child=False):
        self.url, self.status, self._headers = url, status, headers or {}
        self.request = type("Req", (), {"resource_type": rtype})()
        self.frame = type("Frame", (), {"page": page, "parent_frame": object() if child else None})()

    def all_headers(self):
        return self._headers


def test_a_document_answer_keeps_its_frame_headers_and_status(tmp_path):
    # #278: the tab's own document only; a redirect, a frame inside the page and the login tab are skipped
    rec = _recorder(tmp_path)
    login = _Page("http://127.0.0.1:2/login")
    rec._login_pages.add(login)
    rec._on_response(_DocResponse("http://127.0.0.1:2/login", page=login))
    url = "http://127.0.0.1:2/cart"
    rec._on_response(_DocResponse(url, 429))
    assert rec._documents[url] == {"frame_policy": {"x_frame_options": None, "frame_ancestors": None}, "status": 429}
    rec._on_response(_DocResponse(url, 200, {"x-frame-options": "DENY"}))
    assert rec._documents[url]["status"] == 200  # the last answer wins
    rec._on_response(_DocResponse(url, 302, {"x-frame-options": "SAMEORIGIN"}))   # a redirect away
    rec._on_response(_DocResponse(url, 204))   # no content: the page shown does not change
    rec._on_response(_DocResponse(url, 200, {"x-frame-options": "ALLOWALL"}, child=True))  # an iframe
    rec._on_response(_DocResponse(url + ".js", 200, rtype="script"))
    assert rec._documents[url] == {"frame_policy": {"x_frame_options": "DENY", "frame_ancestors": None}, "status": 200}
    assert list(rec._documents) == [url]


def test_a_refused_request_keeps_its_body_and_headers_with_secrets_redacted(tmp_path):
    """#334: r226 had no body and no headers; now the page's own send is kept, like other samples."""
    from webmcp_forge_scanner.capture import NetworkRecorder
    rec = _id_recorder(tmp_path)
    class _P:
        def on(self, *a):
            pass
    rec._recs[_P()] = NetworkRecorder(_P(), rec._ids)
    _fill(rec, "REAL_NICKNAME")
    rec.guard.max_writes = 0
    rec.guard.decide("POST", "http://127.0.0.1:2/api/search", False,
                     headers={"content-type": "application/json", "authorization": "Bearer SECRETTOKEN123"},
                     body=json.dumps({"q": "REAL_NICKNAME", "page": 2}))
    rec._tick()
    (item,) = [r for r in rec._export_requests(rec._requests) if r.get("blocked_reason")]
    assert item["not_sent"] is True and item["blocked_reason"] == "block_writes"
    assert '"page": 2' in item["request_body_sample"] and item["content_type"] == "application/json"
    text = json.dumps(item) + _log(rec, tmp_path)
    assert "REAL_NICKNAME" not in text and "SECRETTOKEN123" not in text


def test_a_token_in_the_referer_of_a_refused_request_is_redacted(tmp_path):
    from webmcp_forge_scanner.capture import NetworkRecorder

    class _P:
        def on(self, *a):
            pass
    rec = _id_recorder(tmp_path)
    rec._recs[_P()] = NetworkRecorder(_P(), rec._ids)
    rec.guard.max_writes = 0
    rec.guard.decide("POST", "http://127.0.0.1:2/api/x", False,
                     headers={"referer": "http://127.0.0.1:2/p?token=aB3dE5gH7jK9mN1pQ3sT5v", "origin": "http://127.0.0.1:2"},
                     body="{}")
    rec._tick()
    assert "aB3dE5gH7jK9mN1pQ3sT5v" not in json.dumps(rec._export_requests(rec._requests)) + _log(rec, tmp_path)


# -- #536: a step selector that would write typed text, a login secret or an unsafe href ----------------
from webmcp_forge_explorer.redact import TYPED  # noqa: E402


def _click(rec, selector, plain=None):
    payload = {"kind": "click", "css_selector": selector, "label": "", "value": ""}
    if plain is not None:
        payload["css_plain"] = plain
    rec._on_step({"page": None}, payload)
    return rec._steps[-1]["css_selector"]


def test_a_selector_with_typed_text_gets_the_plain_one(tmp_path):
    # a search for "privatewords", then a click on the result link that has it in its href
    rec = _recorder(tmp_path)
    _fill(rec, "privatewords", selector="input.q")
    assert _click(rec, 'a[href="/search/privatewords"]', plain="ul > li:nth-of-type(2) > a") == "ul > li:nth-of-type(2) > a"


def test_a_login_secret_in_an_aria_label_gets_the_plain_one(tmp_path):
    rec = _recorder(tmp_path)
    rec._login_secrets.add("ada@example.test")
    assert _click(rec, 'button[aria-label="Account ada@example.test"]', plain="button.account") == "button.account"


@pytest.mark.parametrize("href", ["https://alice:secretpass@example.test/profile", "/reset/a8Fk2LmQ9xZ7pW3nB6vR1tY%2D",
                                  "/reset/0f1e2d3c4b5a69788796a5b4c3d2e1f0"])
def test_an_unsafe_href_gets_the_plain_one(tmp_path, href):
    rec = _recorder(tmp_path)
    assert _click(rec, f'a[href="{href}"]', plain="a.reset") == "a.reset"


def test_an_unsafe_href_with_no_plain_one_is_not_written(tmp_path):
    # only a page's own call to the binding sends one without css_plain
    rec = _recorder(tmp_path)
    assert _click(rec, 'a[href="https://alice:secretpass@example.test/profile"]') == TYPED


def test_a_safe_selector_stays_as_it_is(tmp_path):
    rec = _recorder(tmp_path)
    assert _click(rec, 'a[href="/bus-map/"]', plain="li > a") == 'a[href="/bus-map/"]'
    assert _click(rec, 'button[aria-label="Sort by"]', plain="div.sort > button") == 'button[aria-label="Sort by"]'


def test_a_css_escaped_login_secret_gets_the_plain_one(tmp_path):
    rec = _recorder(tmp_path)
    rec._login_secrets.add("ada@example.test")
    assert _click(rec, r"div#ada\@example\.test > button", plain="div.account > button") == "div.account > button"


def test_an_href_the_check_can_not_read_is_not_written(tmp_path):
    # a page's own call with another quote style: fail closed
    rec = _recorder(tmp_path)
    assert _click(rec, "a[href='https://alice:secretpass@example.test/profile']") == TYPED


def test_the_log_takes_half_an_emoji(tmp_path):
    """A page text cut inside 💰 keeps "\\udcb0" alone; the log writes "?" and the run goes on."""
    rec = _recorder(tmp_path)
    rec._log = rec.log_path.open("a", encoding="utf-8", errors="replace")   # as start() opens it
    rec._write({"text": "sale \udcb0 now"})
    rec._close_log()
    assert rec.log_path.read_text(encoding="utf-8") == '{"text": "sale ? now"}\n'


def test_choices_are_scrubbed_like_a_read(tmp_path):
    """Codex review: a typed value, a long secret and an email in a radio label never reach the agent."""
    rec, a, _ = _reading(tmp_path, {"http://127.0.0.1:2/jobs/a/": {
        "css_selector": "h3.t", "text": "Title", "choices": [["TypedSecret99", "a@b.example", "North"]]}})
    rec._typed.add("TypedSecret99")
    got = rec._read_text_now("title", "Title", "")["choices"][0]
    assert "TypedSecret99" not in got[0] and "a@b.example" not in got[1] and got[2] == "North"


# -- #3: a click on one of several options keeps the options ------------------------------------
def _choose(rec, labels, group="div.bundles > button", selector=None):
    selectors = [f"{group}:nth-of-type({i + 1})" for i in range(len(labels))]
    rec._on_step({"page": None}, {"kind": "click", "css_selector": selector or f"{group}:nth-of-type(1)",
                                  "label": "5+1", "value": "",
                                  "choices": {"selector": group, "labels": labels, "selectors": selectors}})
    return rec._export_steps(rec._steps)[-1]


def test_a_click_keeps_the_options_beside_it(tmp_path):
    rec = _id_recorder(tmp_path)
    assert _choose(rec, ["5+1", "9+2"])["choices"] == {
        "selector": "div.bundles > button", "labels": ["5+1", "9+2"],
        "selectors": ["div.bundles > button:nth-of-type(1)", "div.bundles > button:nth-of-type(2)"]}


@pytest.mark.parametrize("labels, selector", [
    (["5+1"], None), (["5+1", 7], None), (["x" * 81, "9+2"], None), ("5+1", None), (["5+1", "9+2"], "button#other"),
    (["5+1", "alice@private.example"], None), (["5+1", "5 + 1"], None)])
def test_options_a_page_script_made_up_are_dropped(tmp_path, labels, selector):
    assert "choices" not in _choose(_id_recorder(tmp_path), labels, selector=selector)


def test_options_with_a_text_typed_later_are_dropped_on_export(tmp_path):
    rec = _id_recorder(tmp_path)
    assert "choices" in _choose(rec, ["Quillfeather", "9+2"])
    _fill(rec, "Quillfeather")
    assert "choices" not in rec._export_steps(rec._steps)[0]
    assert "Quillfeather" not in _log(rec, tmp_path)


def test_a_short_number_typed_later_keeps_the_options_and_a_field_selector(tmp_path):
    """"100" typed as a gift card amount is no personal text in "9+2 - 1,100", nor in the field's own placeholder."""
    rec = _id_recorder(tmp_path)
    _choose(rec, ["5+1 - 600", "9+2 - 1,100"])
    _fill(rec, "100", selector='input[placeholder="Amount (100 - 5000)"]')
    first, amount = rec._export_steps(rec._steps)
    assert first["choices"]["labels"] == ["5+1 - 600", "9+2 - 1,100"]
    assert amount["css_selector"] == 'input[placeholder="Amount (100 - 5000)"]'


def test_a_short_numeric_password_never_stays_in_a_selector(tmp_path):
    rec = _id_recorder(tmp_path)
    rec._on_typed_secret(None, {"value": "734291"})
    rec._typed.add("734291", secret=False)   # typed again in a plain field: still a secret
    _fill(rec, "", selector='button[aria-label="Code 734291"]')
    assert "734291" not in str(rec._export_steps(rec._steps))


def test_options_with_a_phone_number_are_dropped(tmp_path):
    rec = _id_recorder(tmp_path)
    _choose(rec, ["Call 5551234", "9+2"])
    assert "choices" not in rec._export_steps(rec._steps)[0]


def test_the_agent_sees_the_options():
    step = {"id": "s1", "kind": "click", "css_selector": "b:nth-of-type(1)", "label": "5+1", "value": "",
            "request_ids": [], "choices": {"selector": "b", "labels": ["5+1", "9+2"]}}
    text = FlowRecording(name="n", steps=[step], requests=[], stopped_by=None).summary_text()
    assert text == 's1 click b:nth-of-type(1) "5+1" one of: 5+1 | 9+2'
