"""The decisions inside the check that need no browser: which page a tool is on, and what each answer of a call means."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from drift_support import get_tool
from webmcp_forge_drift.check import _call_read, page_for
from webmcp_forge_drift.report import BROKEN, NOT_CHECKED, OK, ToolResult


# ---- which page ----


def test_a_tool_without_available_on_is_checked_on_the_home_page():
    assert page_for(get_tool("a", "/x"), {}) == ("/", None)


def test_a_plain_route_is_its_own_page():
    assert page_for(get_tool("a", "/x", available_on=["/menu", "/Menu/"]), {}) == ("/menu", None)


def test_a_route_with_a_placeholder_needs_the_page_the_drift_file_names():
    tool = get_tool("a", "/x", available_on=["/menu/{id}-{slug}"])

    assert page_for(tool, {"/menu/{id}-{slug}": "/menu/1-margherita"}) == ("/menu/1-margherita", None)
    path, why = page_for(tool, {})
    assert path is None and "add it to `pages`" in why and "/menu/{id}-{slug}" in why


def test_a_plain_route_is_used_when_the_first_one_has_a_placeholder_and_no_page():
    assert page_for(get_tool("a", "/x", available_on=["/p/{id}", "/p/all"]), {}) == ("/p/all", None)


def test_the_drift_file_may_choose_the_page_even_for_a_plain_route():
    assert page_for(get_tool("a", "/x", available_on=["/menu"]), {"/menu": "/menu?lang=en"}) == ("/menu?lang=en", None)


# ---- what an answer means ----


class FakeView:
    """A page that answers each call with the next of `answers` (the last one again and again)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[tuple[str, dict]] = []

    def call(self, name, tool_input, timeout_ms=0):
        self.calls.append((name, tool_input))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def called(*answers, tool=None, samples=None, never_touch=()):
    """Run `_call_read` on a fake page that gives `answers`; returns (ToolResult, the fake view)."""
    tool = tool or get_tool("get_menu", "/api/menu")
    inp = SimpleNamespace(samples=samples or {}, delay_ms=0, never_touch=never_touch, site_url="http://localhost:8090")
    view = FakeView(*answers)
    result = ToolResult(tool["name"], "api_call", NOT_CHECKED, "")
    _call_read(view, tool, inp, result)
    return result, view


def test_an_answer_with_ok_true_is_ok_and_says_the_status():
    result, view = called({"result": {"ok": True, "status": 200, "data": {}}})

    assert (result.status, result.how) == (OK, "called") and "answered 200" in result.reason and "no input" in result.reason
    assert view.calls == [("get_menu", {})]


def test_the_saved_sample_is_what_is_sent():
    tool = get_tool("get_dish", "/api/dish", required=["id"])
    result, view = called({"result": {"ok": True, "status": 200}}, tool=tool, samples={"get_dish": {"id": 7}})

    assert view.calls == [("get_dish", {"id": 7})] and "saved sample" in result.reason


def test_a_tool_that_needs_input_without_a_sample_is_not_called():
    tool = get_tool("get_dish", "/api/dish", required=["id", "lang"])
    result, view = called({"result": {"ok": True}}, tool=tool)

    assert view.calls == [] and result.status == NOT_CHECKED
    assert result.reason == "not called (no sample): it needs id, lang and the drift file has none for it"


@pytest.mark.parametrize("answer, status, words", [
    ({"result": {"ok": False, "status": 404, "data": "nope"}}, BROKEN, "failed: HTTP 404"),
    ({"result": {"ok": False, "error": "timeout"}}, BROKEN, "failed: timeout"),
    ({"result": {"ok": False, "error": "input is not valid: id must be a whole number"}}, BROKEN, "saved sample no longer fits"),
    ({"result": {"cancelled": True, "reason": "user declined"}}, NOT_CHECKED, "asks the visitor first"),
    ({"result": {"ok": False, "approval_unavailable": True, "error": "the Allow? box could not be shown"}}, NOT_CHECKED,
     "asks the visitor first"),
    ({"result": {"ok": False, "login_required": True, "error": "x"}}, NOT_CHECKED, "needs a logged-in visitor"),
    ({"threw": "TypeError: x"}, BROKEN, "calling it failed: TypeError: x"),
    ({"missing": True}, BROKEN, "disappeared from the page"),
    ({"result": "just text"}, BROKEN, "not what a tool call returns"),
    # #688: since #581 the loader marks a whole web page where data was expected; ok stays what the site said
    ({"result": {"ok": True, "status": 200, "web_page": True, "data": ""}}, BROKEN,
     "GET /api/menu answered with a web page, not data (a login page, or a path the site no longer knows?)"),
    ({"result": {"ok": True, "status": 200, "web_page": True, "redirected_to": "/…", "data": "Log in"}}, BROKEN,
     "GET /api/menu answered with a web page, not data, after a redirect to /… (a login page"),
])
def test_what_each_kind_of_answer_means(answer, status, words):
    result, _ = called(answer)

    assert result.status == status and words in result.reason


def test_a_read_under_a_path_the_site_record_forbids_is_not_called():
    """`never_touch` of the site record: read like the scanner reads it (case, %-encoding and .. ignored, placeholders are text)."""
    tool = get_tool("get_admin_stats", "/Admin/stats/{{id}}", required=["id"])
    result, view = called({"result": {"ok": True, "status": 200}}, tool=tool, samples={"get_admin_stats": {"id": 1}}, never_touch=("/admin",))

    assert view.calls == [] and result.status == NOT_CHECKED
    assert "the site record says never to touch /Admin/stats/{{id}} (never_touch)" in result.reason


def test_a_read_on_a_sister_host_is_judged_by_its_own_path():
    """#329: the path is a full URL; never_touch reads its path, not "site_url + https://..."."""
    api = "https://api2.localhost.test"
    blocked, view = called({"result": {"ok": True}}, tool=get_tool("s", api + "/admin/x"), never_touch=("/admin",))
    assert view.calls == [] and blocked.status == NOT_CHECKED
    allowed, view = called({"result": {"ok": True, "status": 200}}, tool=get_tool("s", api + "/api/x"), never_touch=("/admin",))
    assert len(view.calls) == 1 and allowed.status == OK


def test_a_read_outside_the_forbidden_paths_is_called_as_usual():
    result, view = called({"result": {"ok": True, "status": 200}}, never_touch=("/admin",))

    assert len(view.calls) == 1 and result.status == OK


def test_a_call_the_loader_slowed_down_is_asked_again_once_after_the_wait_it_names():
    slow = {"result": {"ok": False, "error": "rate_limited", "retry_after_ms": 1}}
    result, view = called(slow, {"result": {"ok": True, "status": 200}})

    assert result.status == OK and len(view.calls) == 2


def test_a_call_that_is_still_slowed_down_the_second_time_is_not_asked_a_third_time_and_is_not_judged():
    slow = {"result": {"ok": False, "error": "rate_limited", "retry_after_ms": 1}}
    result, view = called(slow)

    assert len(view.calls) == 2
    assert result.status == NOT_CHECKED and "the loader refused the call to keep its own limits (rate_limited)" in result.reason


@pytest.mark.parametrize("error", ["tool paused after repeated failures", "too many calls on this page; reload to continue", "already running"])
def test_the_loaders_other_limits_are_not_the_sites_answer_either(error):
    result, view = called({"result": {"ok": False, "error": error}})

    assert len(view.calls) == 1 and result.status == NOT_CHECKED and "not judged" in result.reason


# ---- output fields (#4) ----


def picking(**output):
    tool = get_tool("get_menu", "/api/menu")
    tool["action"]["output"] = output
    return tool


def test_a_picked_field_that_the_site_renamed_is_drift():
    tool = picking(**{"from": "data.shows", "fields": {"show_id": "id", "date": "schedule.date"}})
    result, _ = called({"result": {"ok": True, "status": 200, "missing_fields": ["date"], "data": [{"show_id": 1}]}}, tool=tool)

    assert result.status == BROKEN
    assert result.reason == ("GET /api/menu answered, but it has no field date (data.shows: schedule.date): "
                             "did the site rename it?")


def test_an_answer_without_any_picked_field_names_them():
    """The loader then says ok: false."""
    tool = picking(fields={"show_id": "id"})
    result, _ = called({"result": {"ok": False, "status": 200, "error": "x", "missing_fields": ["show_id"]}}, tool=tool)

    assert result.status == BROKEN and "it has no field show_id (id)" in result.reason


def test_a_cut_answer_is_drift_only_for_a_tool_that_picks_fields():
    cut = {"result": {"ok": True, "status": 200, "truncated": True, "data": '{"a'}}

    result, _ = called(cut, tool=picking(fields={"a": "a"}))
    assert result.status == BROKEN and "is too large to pick fields from" in result.reason
    result, _ = called(cut)
    assert result.status == OK
