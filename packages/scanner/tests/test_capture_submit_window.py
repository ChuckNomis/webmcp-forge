"""NetworkRecorder's submit window with a fake page (no browser): which recorded API calls count as
a form's submit (`submit_request_ids`)."""
from __future__ import annotations

from webmcp_forge_scanner.capture import NetworkRecorder
from webmcp_forge_scanner.extract import IdAllocator


class _Page:
    main_frame = object()

    def on(self, event, handler):
        pass


class _Req:
    resource_type, method = "fetch", "GET"

    def __init__(self, url, navigation=False, frame=None, start=0):
        self.url, self._navigation, self.frame = url, navigation, frame
        self.timing = {"startTime": start}  # wall-clock ms, as Playwright gives it (0: not known)

    def is_navigation_request(self):
        return self._navigation


def _recorder(monkeypatch):
    page = _Page()
    rec = NetworkRecorder(page, IdAllocator())
    # Record every finished request as one item, without a real response.
    monkeypatch.setattr(rec, "_handle", lambda request, trigger, window=None: rec._keep(
        request, {"id": rec._ids.next("r"), "url": request.url, "triggered_by": trigger}))
    return rec, page


def _ids(rec, *urls):
    return {i["id"] for i in rec._items if i["url"] in urls}


def test_only_calls_that_start_inside_the_window_count(monkeypatch):
    rec, _ = _recorder(monkeypatch)
    rec.set_trigger("form:f1")
    typed = _Req("/api/suggest")
    rec._on_start(typed)                    # set off by the fill, still running at the click
    window = rec.open_submit_window()
    sent = _Req("/api/contact")
    rec._on_start(sent)
    rec._on_finished(typed)
    rec._on_finished(sent)
    assert rec.close_submit_window(window) == _ids(rec, "/api/contact")
    assert {i["triggered_by"] for i in rec._items} == {"form:f1"}  # the trigger is not changed


def test_the_window_closes_when_the_page_loads_another_document(monkeypatch):
    rec, page = _recorder(monkeypatch)
    window = rec.open_submit_window()
    before = _Req("/api/contact")
    rec._on_start(before)
    rec._on_start(_Req("/thanks", navigation=True, frame=object()))   # a frame's load: still open
    framed = _Req("/api/frame-read")
    rec._on_start(framed)
    rec._on_start(_Req("/thanks", navigation=True, frame=page.main_frame))
    after = _Req("/api/products")              # the next page's own read
    rec._on_start(after)
    for r in (before, framed, after):
        rec._on_finished(r)
    assert rec.close_submit_window(window) == _ids(rec, "/api/contact", "/api/frame-read")


def test_a_call_that_finishes_after_the_window_closed_is_not_counted(monkeypatch):
    rec, _ = _recorder(monkeypatch)
    window = rec.open_submit_window()
    slow = _Req("/api/slow")
    rec._on_start(slow)
    assert rec.close_submit_window(window) == set()
    rec._on_finished(slow)
    later = rec.open_submit_window()
    assert rec.close_submit_window(later) == set()


def test_a_late_call_is_kept_with_its_window(monkeypatch):
    """#670: a call of the window that finishes after the window closed is in `late`, so the form's
    list can get it; one that started before the real click (`since`) is not."""
    rec, _ = _recorder(monkeypatch)
    window = rec.open_submit_window()
    autosave, slow = _Req("/api/autosave", start=1000.0), _Req("/api/slow", start=1500.0)
    rec._on_start(autosave)
    rec._on_start(slow)
    assert rec.close_submit_window(window, since=1500.0) == set()
    after = _Req("/api/after", start=1600.0)     # started when the window was closed
    rec._on_start(after)
    for r in (autosave, slow, after):
        rec._on_finished(r)
    [slow_id] = _ids(rec, "/api/slow")
    assert rec.late == {slow_id: window}


def test_a_call_whose_recording_failed_is_not_counted(monkeypatch):
    rec, _ = _recorder(monkeypatch)

    def boom(request, trigger, window=None):
        raise ValueError("odd")

    monkeypatch.setattr(rec, "_handle", boom)
    window = rec.open_submit_window()
    odd = _Req("http://127.0.0.1:1/api/odd")
    rec._on_start(odd)
    rec._on_finished(odd)
    assert rec.close_submit_window(window) == set()
    assert rec.take_failures() == [("GET", "http://127.0.0.1:1/api/odd", "ValueError")]


def test_a_call_that_finishes_while_another_is_being_recorded_keeps_its_own_window(monkeypatch):
    """Codex repro: recording the submit's call yields to Playwright (response(), text()), and a
    suggestion that started before the click finishes in between. Only the submit's call counts."""
    rec, _ = _recorder(monkeypatch)
    suggest = _Req("/api/suggest")
    rec._on_start(suggest)                  # before the click
    window = rec.open_submit_window()
    submit = _Req("/api/submit")
    rec._on_start(submit)

    def handle(request, trigger, window=None):
        if request is submit:
            rec._on_finished(suggest)       # another event runs while this one waits on Playwright
        rec._keep(request, {"id": rec._ids.next("r"), "url": request.url, "triggered_by": trigger})

    monkeypatch.setattr(rec, "_handle", handle)
    rec._on_finished(submit)
    assert len(rec._items) == 2  # both were recorded
    assert rec.close_submit_window(window) == _ids(rec, "/api/submit") != set()


def test_only_calls_started_at_or_after_the_real_click_count(monkeypatch):
    """The window opens before Playwright's click waits for the button (enabled, visible); the
    page says when the click really happened, and a call that started before it does not count."""
    rec, _ = _recorder(monkeypatch)
    window = rec.open_submit_window()
    autosave = _Req("/api/autosave", start=1000.0)   # while the click waited for the button
    sent = _Req("/api/save", start=1500.5)
    unknown = _Req("/api/odd", start=0)              # no start time known: the window decides
    for r in (autosave, sent, unknown):
        rec._on_start(r)
        rec._on_finished(r)
    assert rec.close_submit_window(window, since=1500.0) == _ids(rec, "/api/save", "/api/odd")


class _Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now


class _TimedPage(_Page):
    """wait_for_timeout moves the fake clock; `fire` maps a time to a request started then."""
    def __init__(self, clock, rec_box, fire):
        self.clock, self.rec_box, self.fire, self.waited = clock, rec_box, dict(fire), 0

    def wait_for_timeout(self, ms):
        self.clock.now += ms / 1000
        self.waited += ms
        for at, req in list(self.fire.items()):
            if self.clock.now >= at:
                del self.fire[at]
                self.rec_box[0]._on_start(req)
                self.rec_box[0]._on_finished(req)


def _quiet_recorder(monkeypatch, fire):
    import webmcp_forge_scanner.capture as capture_mod
    clock = _Clock()
    monkeypatch.setattr(capture_mod, "time", clock, raising=False)
    box = []
    page = _TimedPage(clock, box, fire)
    rec = NetworkRecorder(page, IdAllocator())
    box.append(rec)
    monkeypatch.setattr(rec, "_handle", lambda request, trigger, window=None: None)
    return rec, page


def test_wait_quiet_outlasts_a_debounce_longer_than_the_settle_grace(monkeypatch):
    """A suggestion 450 ms after typing: the quiet wait sees it start and then waits 600 ms more."""
    rec, page = _quiet_recorder(monkeypatch, {100.45: _Req("/api/suggest")})
    rec.wait_quiet(600, 3000)
    assert 1050 <= page.waited <= 1150


def test_wait_quiet_is_capped(monkeypatch):
    """A page that polls every 400 ms is never quiet for 600 ms: the wait ends at its cap."""
    fire = {100.0 + 0.4 * n: _Req(f"/api/poll{n}") for n in range(1, 20)}
    rec, page = _quiet_recorder(monkeypatch, fire)
    rec.wait_quiet(600, 3000)
    assert 3000 <= page.waited <= 3100
