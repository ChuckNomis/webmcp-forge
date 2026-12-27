"""#487: a step whose selector changed on a new load of its page (`unstable: true`) gets no tool."""

from webmcp_forge_drafter.flow_tools import base_flow_tool
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema import validate_doc
from test_flow_editor import S3, flow_map, flow_result  # noqa: F401  (pytest fixtures, used by name)


def _mark(site_map, sid):
    next(s for s in site_map["steps"] if s["id"] == sid)["unstable"] = True
    assert validate_doc("site-map", site_map) == []


def test_code_builds_no_tool_on_an_unstable_step(flow_map):
    _mark(flow_map, "s3")
    base = base_flow_tool(next(f for f in flow_map["flows"] if f["id"] == "fl1"), flow_map)
    assert base.tool is None
    assert "s3" in base.skip and "unstable" in base.skip


def test_the_validator_refuses_a_tool_on_an_unstable_step(flow_result, flow_map):
    assert validate_scan_result(flow_result, flow_map) == []
    _mark(flow_map, "s3")
    errors = validate_scan_result(flow_result, flow_map)
    assert any(f"selector {S3} is the explorer's step s3" in e and "unstable" in e for e in errors), errors


def test_an_unstable_copy_on_another_page_does_not_refuse_a_tool_here(flow_result, flow_map):
    """Review of #487: a selector is one element per page; the ban holds where the step may run."""
    copy3 = {**next(s for s in flow_map["steps"] if s["id"] == "s3"), "id": "s99", "page_id": "p2",
             "unstable": True}
    flow_map["steps"].append(copy3)
    assert validate_doc("site-map", flow_map) == []
    assert not [e for e in validate_scan_result(flow_result, flow_map) if "unstable" in e]


def test_a_tag_dropped_from_an_unstable_selector_is_refused_too(flow_result, flow_map):
    """Review of #487: `.find` may be the unstable `button.find` (the validator's `maybe` lookup)."""
    step = next(s for s in flow_map["steps"] if s["id"] == "s3")
    step["css_selector"], step["unstable"] = "button.find", True
    tool = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    tool["action"]["steps"][1]["selector"] = ".find"
    errors = validate_scan_result(flow_result, flow_map)
    assert any("selector .find is the explorer's step s3" in e for e in errors), errors
