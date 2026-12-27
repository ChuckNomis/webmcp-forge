"""The owner's main jobs (site record) must each have a tool or a named skip in job_coverage."""
import json

from webmcp_forge_drafter.cli import main as cli_main
from webmcp_forge_drafter.prompts import system_prompt
from webmcp_forge_drafter.validate import validate_scan_result
from fakes import ScriptedChatModel, final


def with_jobs(site_map, *jobs):
    site_map["scan"]["main_jobs"] = list(jobs)
    return site_map


def test_a_job_with_a_tool_is_covered(example_result, site_map):
    example_result["job_coverage"] = [{"job": "book a room", "tool": "create_booking"}]
    assert validate_scan_result(example_result, with_jobs(site_map, "book a room")) == []


def test_a_job_with_a_named_skip_is_covered(example_result, site_map):
    example_result["job_coverage"] = [{"job": "pay online", "skip": "payment is on another site"}]
    assert validate_scan_result(example_result, with_jobs(site_map, "pay online")) == []


def test_a_job_with_neither_is_an_error(example_result, site_map):
    example_result["job_coverage"] = [{"job": "book a room", "tool": "create_booking"}]
    errors = validate_scan_result(example_result, with_jobs(site_map, "book a room", "pay online", "order food"))
    assert errors == [
        "scan-result: main job 'pay online' has no tool and no named skip in job_coverage",
        "scan-result: main job 'order food' has no tool and no named skip in job_coverage"]
    example_result["job_coverage"] = [{"job": "pay online"}]  # an entry with neither fails the schema
    assert validate_scan_result(example_result, site_map)


def test_a_job_naming_a_tool_that_is_not_in_the_draft_is_an_error(example_result, site_map):
    example_result["job_coverage"] = [{"job": "book a room", "tool": "nope"}]
    errors = validate_scan_result(example_result, with_jobs(site_map, "book a room"))
    assert any("names tool nope" in e for e in errors)


def test_no_main_jobs_means_no_check(example_result, site_map):
    assert validate_scan_result(example_result, site_map) == []
    assert "main jobs" not in system_prompt(site_map)


def test_the_explorers_copy_of_the_record_counts_and_the_prompt_lists_the_jobs(site_map):
    site_map["scan"]["explorer"] = {"permission": {"main_jobs": ["order tickets"]}}
    assert "order tickets" in system_prompt(site_map)


def test_the_cli_reads_main_jobs_from_permission(tmp_path, site_map, example_result):
    sm = tmp_path / "site-map.json"
    sm.write_text(json.dumps(site_map), "utf-8")
    rec = tmp_path / "record.json"
    rec.write_text(json.dumps({"site": site_map["scan"]["target_url"], "approved_by": "Dana", "date": "2026-10-22",
                               "main_jobs": ["order tickets"]}), "utf-8")
    example_result["job_coverage"] = [{"job": "order tickets", "tool": "nope"}]  # not a tool of the draft
    code = cli_main([str(sm), "--model", "m", "--flow", "single", "--permission", str(rec), "--out", str(tmp_path / "o")],
                    llm_factory=lambda *a, **k: ScriptedChatModel(responses=[final(example_result)] * 2))
    assert code == 3
    assert cli_main([str(sm), "--model", "m", "--permission", str(tmp_path / "missing.json")]) == 2


def test_blank_or_both_or_duplicate_coverage_is_an_error(example_result, site_map):
    site = with_jobs(site_map, "book a room")
    for bad in ([{"job": "book a room", "skip": "   "}],
                [{"job": "book a room", "tool": "create_booking", "skip": "x"}]):
        example_result["job_coverage"] = bad
        assert validate_scan_result(example_result, site)
    example_result["job_coverage"] = [{"job": "book a room", "tool": "nope"},
                                      {"job": "book a room", "tool": "create_booking"}]
    assert any("twice" in e for e in validate_scan_result(example_result, site))


def test_the_jobs_are_saved_in_the_draft_and_checked_without_the_record(example_result, site_map):
    from webmcp_forge_drafter.agent import _with_scan
    from webmcp_forge_drafter.models import DraftResult, TokenUsage
    draft = DraftResult.model_validate({k: v for k, v in example_result.items() if k != "scan"})
    doc = _with_scan(draft, with_jobs(site_map, "pay online"), "m", TokenUsage(input_tokens=0, output_tokens=0))
    assert doc["scan"]["main_jobs"] == ["pay online"]
    site_map["scan"].pop("main_jobs")  # publish later has only the scanner's map
    assert any("pay online" in e for e in validate_scan_result(doc, site_map))


def test_a_skipped_job_becomes_one_explore_experiment_from_the_start_page(example_result, site_map):
    """After an explore the prompt asks for no experiment, so code asks for one for the skipped main jobs."""
    from webmcp_forge_drafter.agent import job_experiments
    from webmcp_forge_schema.rescan import rescan_errors
    example_result["job_coverage"] = [{"job": "book a room", "tool": "create_booking"},
                                      {"job": "find rooms by size", "skip": "no filter was used"},
                                      {"job": "find rooms by price", "skip": "no sort was used"}]
    asks = job_experiments(example_result, site_map)
    assert len(asks) == 1 and asks[0]["kind"] == "explore" and asks[0]["target"] == {"url": site_map["scan"]["target_url"]}
    assert asks[0]["reason"].endswith("find rooms by size; find rooms by price") and "book a room" not in asks[0]["reason"]
    example_result["rescan_requests"] = [{"id": "r1", **asks[0]}]
    assert rescan_errors(example_result, site_map, check_hash=False) == []
    example_result["job_coverage"] = [{"job": "book a room", "tool": "create_booking"}]
    assert job_experiments(example_result, site_map) == []


def test_the_job_experiment_joins_a_model_experiment_at_the_same_page(example_result, site_map):
    """Codex review: one request per target is kept, so the jobs go into the model's own request at that page."""
    from webmcp_forge_drafter.agent import _with_scan
    from webmcp_forge_drafter.models import DraftResult, TokenUsage
    start = site_map["scan"]["target_url"]
    doc = {k: v for k, v in example_result.items() if k in DraftResult.model_fields}
    doc["job_coverage"] = [{"job": "find rooms by size", "skip": "no filter was used"}]
    doc["rescan_requests"] = [{"kind": "explore", "target": {"url": start}, "evidence": [{"page": "/"}],
                               "reason": "Open the room list."}]
    out = _with_scan(DraftResult.model_validate(doc), site_map, "m", TokenUsage(input_tokens=0, output_tokens=0))
    assert len(out["rescan_requests"]) == 1
    assert out["rescan_requests"][0]["reason"].startswith("Open the room list. Also: Do these jobs")
