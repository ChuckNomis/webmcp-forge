"""The report: the JSON a machine reads, the text a person reads, and the exit code. No browser."""
from __future__ import annotations

import json

from webmcp_forge_drift.report import BROKEN, NOT_CHECKED, OK, Check, Report, ToolResult


def a_report(*tools: ToolResult, **more) -> Report:
    return Report(site_id="golden-fork-local", site="http://localhost:8090", checked_at="2026-11-03T02:00:12Z",
                  manifest_source="https://cdn.example/manifests/golden-fork-local.json", manifest_sha256="ab" * 32,
                  tools=list(tools), **more).finish()


GOOD = ToolResult("get_faq", "api_call", OK, "called; GET /api/faq answered 200", page="/", how="called",
                  checks=[Check("registered", OK, "registered by the loader on /"), Check("call", OK, "answered 200")])
BAD = ToolResult("search_menu", "declarative_form", BROKEN, "form: the selector matches 0 elements, it should match exactly 1 element",
                 page="/menu", how="selectors", checks=[Check("selector", BROKEN, "form: ...", "#search", 0)])
SKIPPED = ToolResult("join_waitlist", "api_call", NOT_CHECKED, "writes (POST /api/waitlist): never called", page="/")


def test_no_broken_tool_means_ok_and_exit_0():
    report = a_report(GOOD, SKIPPED)

    assert report.result == "ok" and report.exit_code == 0
    assert report.counts == {"ok": 1, "broken": 0, "not_checked": 1}


def test_one_broken_tool_means_drift_and_exit_1():
    report = a_report(GOOD, BAD, SKIPPED)

    assert report.result == "drift" and report.exit_code == 1
    assert report.counts == {"ok": 1, "broken": 1, "not_checked": 1}


def test_a_run_that_verified_nothing_is_an_error_and_not_a_quiet_ok():
    """A site behind a login, or a manifest of only writers: every tool is not_checked. That is not "all is well"."""
    report = a_report(SKIPPED, ToolResult("other", "api_call", NOT_CHECKED, "needs a login"))

    assert (report.result, report.exit_code) == ("error", 3)
    assert "nothing could be verified" in report.reason and "every tool is not_checked" in report.reason
    assert "ERROR" in report.to_text().splitlines()[0]


def test_a_manifest_with_no_tools_at_all_is_fine():
    """What a tools file turned off (`"tools": []`) leaves: nothing to check, nothing wrong."""
    assert a_report().result == "ok"


def test_a_run_that_ran_out_of_time_is_an_error_unless_something_is_broken():
    out_of_time = "the time limit for this site (10 minutes) ran out before it was looked at"

    unfinished = a_report(GOOD, SKIPPED, incomplete=out_of_time)
    assert (unfinished.result, unfinished.exit_code) == ("error", 3) and out_of_time in unfinished.reason

    found = a_report(GOOD, BAD, incomplete=out_of_time)
    assert (found.result, found.exit_code) == ("drift", 1)                    # what was found is still reported


def test_a_refused_or_failed_report_keeps_its_result_and_its_exit_code():
    refused = Report("a", "http://x", "2026-11-03T02:00:00Z", result="refused", reason="no permission").finish()
    failed = Report("a", "http://x", "2026-11-03T02:00:00Z", result="error", reason="browser did not start").finish()

    assert (refused.result, refused.exit_code) == ("refused", 2)
    assert (failed.result, failed.exit_code) == ("error", 3)


def test_the_json_is_small_and_has_a_version():
    data = a_report(GOOD, BAD, SKIPPED, blocked_requests=["POST shop.example/track"]).to_dict()

    assert json.loads(json.dumps(data)) == data                                # plain JSON all the way down
    assert data["report_version"] == 1 and data["result"] == "drift"
    assert set(data) == {"report_version", "site_id", "site", "checked_at", "result", "counts", "manifest", "loader", "tools", "notes", "blocked_requests"}
    assert data["manifest"] == {"source": "https://cdn.example/manifests/golden-fork-local.json", "sha256": "ab" * 32, "tools": 3}
    assert [t["name"] for t in data["tools"]] == ["get_faq", "search_menu", "join_waitlist"]
    assert data["tools"][1]["checks"][0] == {"kind": "selector", "status": "broken", "detail": "form: ...", "selector": "#search", "matches": 0}
    assert data["tools"][0]["how"] == "called" and data["tools"][2]["how"] is None


def test_a_report_with_a_reason_says_why():
    data = Report("a", "http://x", "2026-11-03T02:00:00Z", result="refused", reason="not checked: no permission").to_dict()

    assert data["reason"] == "not checked: no permission" and data["tools"] == []


def test_the_text_lists_broken_first_and_names_the_page_and_the_reason():
    text = a_report(GOOD, BAD, SKIPPED, notes=["a sample is not used"]).to_text()

    assert text.splitlines()[0] == "Drift check for golden-fork-local (http://localhost:8090) at 2026-11-03T02:00:12Z: DRIFT"
    assert "3 tools: 1 ok, 1 broken, 1 not checked" in text
    assert text.index("BROKEN (1)") < text.index("NOT CHECKED (1)") < text.index("OK (1)")
    assert "  search_menu (declarative_form) [/menu]: form: the selector matches 0 elements" in text
    assert "Note: a sample is not used" in text


def test_the_text_of_a_clean_run_has_no_broken_part():
    text = a_report(GOOD).to_text()

    assert ": OK" in text.splitlines()[0] and "BROKEN" not in text


def test_the_text_says_which_writes_the_browser_refused():
    text = a_report(GOOD, blocked_requests=[f"POST shop.example/t{n}" for n in range(8)]).to_text()

    assert "Writes the browser refused to send (8)" in text and "POST shop.example/t0" in text and text.rstrip().endswith("...")
