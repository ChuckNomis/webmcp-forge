"""#327: NetworkRecorder keeps one copy of a GET that the same step (trigger and submit window)
sent again with the same answer. A looping loading animation asked for one JSON file 499 times."""
from __future__ import annotations

from webmcp_forge_scanner.capture import NetworkRecorder
from webmcp_forge_scanner.extract import IdAllocator


class _Page:
    main_frame = object()

    def on(self, event, handler):
        pass


class _Resp:
    def __init__(self, body, status, headers):
        self._body, self.status = body, status
        self.headers = {"content-type": "application/json", **headers}

    def text(self):
        return self._body


class _Req:
    resource_type, frame, headers, post_data = "fetch", None, {}, None

    def __init__(self, url, body='{"frame": 1}', method="GET", status=200, answer_headers=None, sent=None,
                 start=0):
        self.url, self.method, self._resp = url, method, _Resp(body, status, answer_headers or {})
        self._sent, self.timing = sent or {}, {"startTime": start}

    def is_navigation_request(self):
        return False

    def response(self):
        return self._resp

    def all_headers(self):
        return self._sent


def _send(rec, request):
    rec._on_start(request)
    rec._on_finished(request)


def _kept(rec):
    return [(i["method"], i["url"], i["triggered_by"]) for i in rec.drain()]


URL = "http://127.0.0.1:1/assets/loader.json"


def test_the_same_get_with_the_same_answer_is_kept_once():
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    for _ in range(5):
        _send(rec, _Req(URL))
    assert _kept(rec) == [("GET", URL, "page_load:p1")]


def test_without_merge_repeats_every_copy_is_kept():
    # The explorer's recorder: it records every call and lists a repeat once in its step itself.
    rec = NetworkRecorder(_Page(), IdAllocator())
    _send(rec, _Req(URL))
    _send(rec, _Req(URL))
    assert len(_kept(rec)) == 2


def test_a_get_is_kept_again_after_the_traffic_was_drained():
    # The crawler drains and throws away a load it does again under the same trigger (a 429 page).
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    _send(rec, _Req(URL))
    rec.drain()
    _send(rec, _Req(URL))
    assert _kept(rec) == [("GET", URL, "page_load:p1")]


def test_a_get_with_another_answer_or_status_is_kept():
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    _send(rec, _Req(URL))
    _send(rec, _Req(URL, body='{"frame": 2}'))
    _send(rec, _Req(URL, status=304))
    assert len(_kept(rec)) == 3


def test_a_write_is_never_merged():
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    _send(rec, _Req("http://127.0.0.1:1/api/like", method="POST"))
    _send(rec, _Req("http://127.0.0.1:1/api/like", method="POST"))
    assert len(_kept(rec)) == 2


def test_another_step_keeps_its_own_copy():
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    _send(rec, _Req(URL))
    rec.set_trigger("action:a1")
    _send(rec, _Req(URL))  # the click asked for it too: its request_ids must show it
    assert [t for _, _, t in _kept(rec)] == ["page_load:p1", "action:a1"]


def test_a_submit_window_keeps_every_copy():
    # The window opens before Playwright clicks: a copy that started before the click (1000) does
    # not count, the submit's own copy (2000) must still be there to count.
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    window = rec.open_submit_window()
    _send(rec, _Req(URL, start=1000))
    _send(rec, _Req(URL, start=2000))
    assert len(rec.close_submit_window(window, since=1500)) == 1


def test_a_skipped_copy_still_gives_its_answer_to_the_auth_tracker():
    # Same body, but each answer hands out a new pass in a header; a later write sends the new one.
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    session = "http://127.0.0.1:1/api/session"
    _send(rec, _Req(session, answer_headers={"x-auth-token": "first-pass-123456"}))
    _send(rec, _Req(session, answer_headers={"x-auth-token": "second-pass-654321"}))
    _send(rec, _Req("http://127.0.0.1:1/api/save", method="POST", sent={"x-auth-token": "second-pass-654321"}))
    kept = {i["id"] for i in rec.drain()}
    assert len(kept) == 2  # the session read once, and the write
    fact = next(f for f in rec.auth.facts(kept) if f["header"] == "x-auth-token")
    assert [s["read"] for s in fact["sources"]] == [{"header": "x-auth-token"}]


def test_the_submit_keeps_its_own_copy_of_a_read_made_while_typing():
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    rec.set_trigger("form:f1")
    search = "http://127.0.0.1:1/api/search?q=lamp"
    _send(rec, _Req(search))               # search as you type, before the click
    window = rec.open_submit_window()
    _send(rec, _Req(search))               # the submit sends the same read
    assert len(rec.close_submit_window(window)) == 1


class _SlowReq(_Req):
    """Waits on Playwright for its headers; `during` is what runs in that wait (#694)."""
    def __init__(self, url, during, **kw):
        super().__init__(url, **kw)
        self._during = during

    def all_headers(self):
        self._during()
        return super().all_headers()


def test_two_equal_gets_that_overlap_are_kept_once():
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    second = _Req(URL)
    first = _SlowReq(URL, lambda: rec._on_finished(second))
    rec._on_start(first)
    rec._on_start(second)
    rec._on_finished(first)
    assert _kept(rec) == [("GET", URL, "page_load:p1")]


def test_both_passes_of_two_equal_gets_that_overlap_are_traced():
    # Each pass alone: the header of the GET that was not recorded again is found too.
    for token in ("first-pass-123456", "second-pass-654321"):
        rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
        second = _Req(URL, answer_headers={"x-auth-token": "second-pass-654321"})
        first = _SlowReq(URL, lambda: rec._on_finished(second),
                         answer_headers={"x-auth-token": "first-pass-123456"})
        rec._on_start(first)
        rec._on_start(second)
        rec._on_finished(first)
        _send(rec, _Req("http://127.0.0.1:1/api/save", method="POST", sent={"x-auth-token": token}))
        get, post = rec.drain()
        [fact] = rec.auth.facts({get["id"], post["id"]})
        assert [s["request_id"] for s in fact["sources"]] == [get["id"]]


def test_a_failed_recording_does_not_lose_the_equal_get_that_overlaps():
    rec = NetworkRecorder(_Page(), IdAllocator(), merge_repeats=True)
    broken = _Req(URL, sent="not a dict of headers")  # recording it raises
    first = _SlowReq(URL, lambda: rec._on_finished(broken))
    rec._on_start(first)
    rec._on_start(broken)
    rec._on_finished(first)
    assert _kept(rec) == [("GET", URL, "page_load:p1")]
    assert [f[2] for f in rec.take_failures()] == ["AttributeError"]
