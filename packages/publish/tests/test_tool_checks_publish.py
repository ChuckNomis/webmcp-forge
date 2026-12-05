"""#374: the draft's `checks` (written by webmcp-forge-replay): publish refuses a tool that failed, the review page shows each."""
import json

from test_check import draft, site_map  # noqa: F401 (fixtures)
from test_publish import SITE, publish, work  # noqa: F401 (a fixture)
from test_review import page_for, tool

from webmcp_forge_schema.rescan import site_map_sha256

from webmcp_forge_publish.check import check_draft

def with_checks(draft, checks):
    """The checks as webmcp-forge-replay writes them: with the hash of the manifest it checked (#485)."""
    draft["checks"] = checks
    draft["checks_manifest_sha256"] = site_map_sha256(draft["manifest"])
    return draft


FAILED = {"status": "failed", "reason": "passed on page load 1, failed on page load 2: selector matches 0 elements"}


def test_a_failed_check_is_refused_and_the_others_are_not(draft, site_map):
    with_checks(draft, {"get_room": FAILED, "search_rooms": {"status": "passed", "reason": "two different 200 answers"},
                        "create_booking": {"status": "not checked", "reason": "it sends a POST"},
                        "a_tool_that_is_gone": FAILED})
    assert check_draft(draft, site_map).errors == [
        "get_room: its check failed (passed on page load 1, failed on page load 2: selector matches 0 elements); "
        "fix or remove the tool, then run webmcp-forge-replay again"]
    draft["checks"]["get_room"] = {"status": "passed", "reason": "passed on two new page loads"}
    assert check_draft(draft, site_map).errors == []


def test_a_tool_name_that_is_not_text_is_a_schema_error_not_a_crash(draft, site_map):
    draft["manifest"]["tools"][0]["name"] = {"bad": 1}
    draft["checks"] = {"get_room": FAILED}
    assert check_draft(draft, site_map).errors   # refused by the schema, and check_failed_errors does not raise
    for broken in (123, True, "tools"):
        draft["manifest"]["tools"] = broken
        assert check_draft(draft, site_map).errors


def test_publish_exits_3_and_writes_nothing(work, capsys):
    with_checks(work["draft"], {"get_room": FAILED})
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")
    assert publish(work, "--approve") == 3
    assert list(work["manifests"].iterdir()) == []
    assert "get_room: its check failed" in capsys.readouterr().err


def test_the_review_page_shows_each_check(tmp_path, draft):
    with_checks(draft, {"get_room": FAILED, "search_rooms": {"status": "passed", "reason": "two different 200 answers"},
                        "create_booking": {"status": "not checked", "reason": "it sends a POST"}})
    review, page = page_for(tmp_path, draft)
    assert "problem" in tool(review, "get_room").flags   # refused, so a problem on its card
    assert "checked" in tool(review, "search_rooms").flags
    assert "unchecked" in tool(review, "create_booking").flags
    assert "<b>Check (webmcp-forge-replay):</b> passed: two different 200 answers" in page
    assert "No automatic check ran on this draft" not in page


def test_a_draft_with_no_checks_says_so(tmp_path, draft):
    draft.pop("checks", None)
    review, page = page_for(tmp_path, draft)
    assert any(i.startswith("No automatic check ran on this draft") for i in review.site_info)
    assert not any(f in t.flags for t in review.tools for f in ("checked", "unchecked"))


OLD = ("the checks are old: the manifest changed after webmcp-forge-replay checked it (or the draft does not say which "
       "manifest it checked); run webmcp-forge-replay again")


def test_checks_of_another_manifest_are_old_and_refused(draft, site_map):   # #485
    with_checks(draft, {"get_room": {"status": "passed", "reason": "two different 200 answers"}})
    assert check_draft(draft, site_map).errors == []
    draft["manifest"]["tools"][0]["description"] += " (edited by hand)"
    assert check_draft(draft, site_map).errors == [OLD]
    del draft["checks_manifest_sha256"]                                     # an older webmcp-forge-replay wrote no hash
    assert check_draft(draft, site_map).errors == [OLD]


def test_a_renamed_failed_tool_is_still_refused(draft, site_map):   # #485: its failed check no longer names it
    with_checks(draft, {"get_room": FAILED})
    draft["manifest"]["tools"][0]["name"] = "get_a_room"
    draft["evidence"]["get_a_room"] = draft["evidence"].pop("get_room")
    assert OLD in check_draft(draft, site_map).errors


def test_the_review_page_shows_an_old_check_on_each_tool(tmp_path, draft):   # #485
    with_checks(draft, {"get_room": {"status": "passed", "reason": "two different 200 answers"}})
    draft["manifest"]["tools"][1]["description"] += " (edited by hand)"
    review, page = page_for(tmp_path, draft)
    assert all("old_check" in t.flags and "checked" not in t.flags for t in review.tools)
    assert "Old check: run webmcp-forge-replay again" in page
    assert any(OLD in e for e in review.errors)


def test_a_lone_surrogate_in_the_manifest_does_not_break_the_old_check(tmp_path, draft, site_map):   # #485
    draft["manifest"]["tools"][0]["description"] = "Find rooms \ud800"       # json.loads accepts this
    with_checks(draft, {"get_room": {"status": "passed", "reason": "two different 200 answers"}})
    assert OLD not in check_draft(draft, site_map).errors
    draft["manifest"]["tools"][0]["description"] += " (edited by hand)"
    assert OLD in check_draft(draft, site_map).errors
    review, _ = page_for(tmp_path, draft)
    assert review.tools and all("old_check" in t.flags for t in review.tools)
