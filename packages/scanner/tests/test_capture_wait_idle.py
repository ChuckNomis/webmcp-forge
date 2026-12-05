"""NetworkRecorder.wait_idle with a fake page and a fake clock (no browser)."""
from __future__ import annotations

import webmcp_forge_scanner.capture as capture_mod
from webmcp_forge_scanner.capture import NetworkRecorder
from webmcp_forge_scanner.extract import IdAllocator


class _Clock:
    def __init__(self, now):
        self.now = now

    def monotonic(self):
        return self.now


class _SlowPage:
    """Each wait_for_timeout(ms) takes 300 ms of wall-clock time, whatever it was asked for
    (slow event delivery)."""
    def __init__(self, clock):
        self.clock, self.sleeps = clock, []

    def on(self, event, handler):
        pass

    def wait_for_timeout(self, ms):
        self.sleeps.append(ms)
        self.clock.now += 0.3


class _Req:
    resource_type, method = "fetch", "GET"

    def __init__(self, url):
        self.url = url


def _pending_recorder(monkeypatch):
    clock = _Clock(1000.0)
    monkeypatch.setattr(capture_mod, "time", clock, raising=False)
    page = _SlowPage(clock)
    rec = NetworkRecorder(page, IdAllocator())
    rec._on_start(_Req("http://127.0.0.1:2/api/slow"))   # never finishes
    return rec, page, clock


def test_wait_idle_without_a_deadline_counts_requested_sleeps(monkeypatch):
    """The old bound: the sum of the 50 ms sleeps asked for, not the time they took."""
    rec, page, clock = _pending_recorder(monkeypatch)
    late = rec.wait_idle(2000)
    assert len(page.sleeps) == 40
    assert late == ["GET http://127.0.0.1:2/api/slow"]


def test_wait_idle_stops_at_its_wall_clock_deadline(monkeypatch):
    rec, page, clock = _pending_recorder(monkeypatch)
    deadline = clock.now + 1.0
    late = rec.wait_idle(2000, deadline=deadline)
    assert deadline <= clock.now <= deadline + 0.3   # at most one sleep past the deadline
    assert late == ["GET http://127.0.0.1:2/api/slow"]
    assert rec.has_abandoned()


def test_wait_idle_with_a_deadline_already_over_does_not_sleep(monkeypatch):
    rec, page, clock = _pending_recorder(monkeypatch)
    late = rec.wait_idle(2000, deadline=clock.now)
    assert page.sleeps == []
    assert late == ["GET http://127.0.0.1:2/api/slow"]
