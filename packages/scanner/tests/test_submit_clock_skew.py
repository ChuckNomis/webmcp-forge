"""The submit clock (#507): the click time is checked against the page's own clock, never Python's.

On Windows the page's Date.now() and Python's clock differ by a few ms (any amount elsewhere), so a real click time
1 ms "ahead" of Python was thrown away by chance. Now the page reports its own time at arming, and a click counts
between that and "that plus the time Python measured since" (a few ms of rounding allowed)."""
import time
from types import SimpleNamespace

from webmcp_forge_scanner.capture import NetworkRecorder
from webmcp_forge_scanner.forms import _CLOCK_SLACK_MS, _Forms


def armed(page_at: float, elapsed_ms: float = 200, token: str = "t") -> SimpleNamespace:
    """Armed `elapsed_ms` ago, when the page's clock said `page_at`."""
    return SimpleNamespace(_clock_token=token, _submit_at=None, _armed_at=page_at, _armed_mono=time.monotonic() - elapsed_ms / 1000)


def report(state: SimpleNamespace, at: float, token: str = "t") -> float | None:
    _Forms._on_submit_clock(state, token, at)
    return state._submit_at


def test_any_clock_difference_from_python_does_not_matter():
    python_now = time.time() * 1000
    for page_offset in (-900, -1, 0, 1, 900):                       # the page's clock behind or ahead of Python's
        page_at = python_now + page_offset
        assert report(armed(page_at), page_at + 100) == page_at + 100, page_offset


def test_the_bounds_are_in_page_time_with_a_few_ms_of_rounding():
    page_at = 1_000_000.0
    assert report(armed(page_at, elapsed_ms=200), page_at - _CLOCK_SLACK_MS) is not None             # just before arming
    assert report(armed(page_at, elapsed_ms=200), page_at - _CLOCK_SLACK_MS - 5) is None
    assert report(armed(page_at, elapsed_ms=200), page_at + 200 + _CLOCK_SLACK_MS - 1) is not None   # just about now
    assert report(armed(page_at, elapsed_ms=200), page_at + 200 + 50) is None                        # a time to come


def test_a_forged_time_far_ahead_the_wrong_token_and_a_second_report_are_refused():
    page_at = 1_000_000.0
    assert report(armed(page_at), page_at + 900) is None
    assert report(armed(page_at), page_at + 10, token="other") is None
    state = armed(page_at)
    assert report(state, page_at + 10) == page_at + 10 and report(state, page_at + 20) == page_at + 10
    assert report(SimpleNamespace(_clock_token="t", _submit_at=None, _armed_at=None, _armed_mono=time.monotonic()), 5) is None


def test_arming_keeps_the_page_time_the_script_returns():
    page = SimpleNamespace(expose_function=lambda *a: None)
    page_time = time.time() * 1000 + 2
    control = SimpleNamespace(evaluate=lambda *a, **k: page_time)
    state = SimpleNamespace(page=page, _clock_exposed=False, _clock_name="__webmcp_forge_x", _on_submit_clock=None)
    _Forms.arm_submit_clock(state, control)
    assert state._armed_at == page_time and state._clock_token and state._submit_at is None and state._armed_mono is not None
    old_script = SimpleNamespace(evaluate=lambda *a, **k: True)          # no page time: the window alone decides
    _Forms.arm_submit_clock(state, old_script)
    assert state._armed_at is None


def test_a_page_time_far_from_pythons_clock_is_not_used():
    # a page that changed Date.now() (an hour ahead, Infinity) must not move the submit window; a few ms is fine
    python_now = time.time() * 1000
    for page_time, used in ((python_now + 3, True), (python_now - 3, True), (python_now + 3_600_000, False),
                            (float("inf"), False), (float("nan"), False)):
        page = SimpleNamespace(expose_function=lambda *a: None)
        state = SimpleNamespace(page=page, _clock_exposed=True, _clock_name="__webmcp_forge_x", _on_submit_clock=None)
        _Forms.arm_submit_clock(state, SimpleNamespace(evaluate=lambda *a, t=page_time, **k: t))
        assert (state._armed_at is not None) is used, page_time


def test_a_call_sent_in_the_same_moment_as_the_click_still_counts():
    # the network start time can be a ms behind the page's Date.now(): within the slack it counts, a real early call does not
    recorder = SimpleNamespace(_window=1, _closed={}, _window_ids={1: [("r1", 999.0), ("r2", 1000.5), ("r3", 900.0), ("r4", 0)]})
    assert NetworkRecorder.close_submit_window(recorder, 1, since=1000.0) == {"r1", "r2", "r4"}
