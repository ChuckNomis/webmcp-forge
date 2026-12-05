"""#553: an api_call that downloads a file (Springfield run 12: get_media_pdf, GET .../media/{{mediaid}}/{{id}}.pdf) is
not a tool. The loader reads the answer as text, so a PDF comes back as broken bytes; the link is what an agent needs."""
import pytest

from webmcp_forge_drafter.validate import validate_scan_result


def _file_errors(example_result, site_map, path):
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "get_room")
    tool["action"]["request"]["path"] = path
    return [e for e in validate_scan_result(example_result, site_map) if e.startswith("get_room") and "downloads a file" in e]


@pytest.mark.parametrize("path, ending", [("/media/{{roomid}}/{{id}}.pdf", "pdf"), ("/api/room/{{roomid}}.PDF", "pdf"),
                                          ("/files/{{roomid}}.docx", "docx"), ("/export/rooms.zip", "zip"),
                                          ("/media/report%2Epdf", "pdf"), ("/media/report.p%64f", "pdf")])
def test_an_api_call_to_a_file_is_refused(example_result, site_map, path, ending):
    assert _file_errors(example_result, site_map, path) == [
        f"get_room: GET {path} downloads a file ({ending}), not data: the loader reads the answer "
        "as text, so an agent gets broken bytes; drop the tool and add a skipped entry with the reason \"file download\" "
        "(a tool that lists the files already gives their links)"]


@pytest.mark.parametrize("path", ["/api/room/{{roomid}}", "/products/{{roomid}}.js", "/api/rooms.json", "/pdf/{{roomid}}"])
def test_an_api_call_for_data_is_not_a_file(example_result, site_map, path):
    assert _file_errors(example_result, site_map, path) == []


def test_a_whole_name_placeholder_does_not_hide_the_recorded_file(example_result, site_map):
    """Codex review: the tool's path /api/room/{{roomid}} names no file, but the recorded request was a PDF."""
    for r in site_map["requests"]:
        if r["path_template"] == "/api/room/{id}" and r["method"] == "GET":
            r["url"] = r["url"].rsplit("/", 1)[0] + "/1-report.pdf"
    assert _file_errors(example_result, site_map, "/api/room/{{roomid}}")
