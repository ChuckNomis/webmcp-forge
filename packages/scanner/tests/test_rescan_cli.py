"""#56: `webmcp-forge-scan --rescan`: the refusals before any network access, and a whole rescan of a form."""

import json

import pytest
from webmcp_forge_schema import EXAMPLES_DIR, validate_doc
from webmcp_forge_schema.rescan import site_map_sha256

from webmcp_forge_scanner.cli import main

ASK = {"id": "r1", "kind": "form", "target": {"form_id": "f1"}, "reason": "The select has no options.",
       "evidence": [{"form_id": "f1"}]}


def _files(tmp_path, site_map, items, sha=None):
    folder = tmp_path / "site"
    folder.mkdir(exist_ok=True)
    (folder / "site-map.json").write_text(json.dumps(site_map), "utf-8")
    draft = json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))
    draft["rescan_requests"] = items
    draft["rescan_site_map_sha256"] = sha or site_map_sha256(site_map)
    path = folder / "scan-result.json"
    path.write_text(json.dumps(draft), "utf-8")
    return path


@pytest.fixture
def example_map():
    return json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))


def test_a_list_for_another_site_map_is_refused_before_any_network(tmp_path, example_map, capsys):
    path = _files(tmp_path, example_map, [ASK], sha="0" * 64)
    assert main(["--rescan", str(path)]) == 2  # localhost:3003 is not running: no network was tried
    assert "does not match this site map" in capsys.readouterr().err


@pytest.mark.parametrize("argv, message", [
    (["--only", "r9"], "--only names requests that are not in the draft: r9"),
    (["http://localhost:3003/"], "--rescan takes no url"),
])
def test_bad_arguments_are_refused(tmp_path, example_map, capsys, argv, message):
    path = _files(tmp_path, example_map, [ASK])
    assert main(["--rescan", str(path), *argv]) == 2
    assert message in capsys.readouterr().err


def test_a_draft_without_requests_and_an_unknown_form_are_refused(tmp_path, example_map, capsys):
    assert main(["--rescan", str(_files(tmp_path, example_map, []))]) == 2
    assert "has no rescan_requests" in capsys.readouterr().err
    path = _files(tmp_path, example_map, [{**ASK, "target": {"form_id": "f9"}}])
    assert main(["--rescan", str(path)]) == 2
    err = capsys.readouterr().err
    assert "refused: scan-result: rescan r1: form f9 is not in the site map" in err
    assert "nothing was run" in err


def test_an_explore_request_is_left_to_the_explorer(tmp_path, example_map, capsys):
    """#375: kind explore needs a browser and a model; a list of only those runs nothing here."""
    explore = {**ASK, "kind": "explore", "target": {"url": "/"}, "reason": "Open one room page."}
    assert main(["--rescan", str(_files(tmp_path, example_map, [explore]))]) == 2
    err = capsys.readouterr().err
    assert "skipped r1: kind explore runs with webmcp-forge-explore --rescan" in err
    assert "no rescan request for the scanner" in err


def test_a_normal_scan_still_needs_a_url_and_a_site_id(capsys):
    assert main(["--site-id", "x"]) == 2
    assert "the url and --site-id are required" in capsys.readouterr().err
    assert main(["http://localhost:1/", "--site-id", "x", "--only", "r1"]) == 2


@pytest.mark.browser
def test_a_form_rescan_fills_the_empty_select_on_the_same_form_id(site, tmp_path, capsys):
    out = tmp_path / "out"
    assert main([site.url + "/cascade", "--site-id", "cascade", "--max-depth", "0", "--out", str(out)]) == 0
    path = out / "cascade" / "site-map.json"
    site_map = json.loads(path.read_text("utf-8"))
    booking = next(f for f in site_map["forms"] if (f["action"] or "").endswith("/api/booking"))
    assert next(x for x in booking["fields"] if x["name"] == "branch")["options"] == []
    ask = {**ASK, "target": {"form_id": booking["id"]}, "evidence": [{"form_id": booking["id"]}]}
    draft = _files(tmp_path, site_map, [ask])
    (draft.parent / "site-map.json").replace(path.parent / "unused.json")
    draft = draft.replace(path.parent / "scan-result.json")
    site.hits.clear()

    assert main(["--rescan", str(draft)]) == 0
    printed = capsys.readouterr().out
    assert f"r1 form {booking['id']}: done" in printed
    after = json.loads(path.read_text("utf-8"))
    again = next(f for f in after["forms"] if f["id"] == booking["id"])
    assert next(x for x in again["fields"] if x["name"] == "branch")["options"] == ["dizengoff", "port"]
    assert after["rescans"][0]["status"] == "done"
    assert not any(m == "POST" for m, _, _ in site.hits)  # Book now was never pressed
    assert (path.parent / "site-map.before-rescan.json").exists()
    assert validate_doc("site-map", after) == []
    # The same list again is refused: the site map changed, so its ids may mean something else.
    assert main(["--rescan", str(draft)]) == 2


def test_nothing_is_written_when_no_rescan_could_load_its_page(tmp_path, example_map, capsys):
    """No probe outside the guard: each rescan loads its own target, and localhost:3003 is not running."""
    path = _files(tmp_path, example_map, [ASK])
    before = (path.parent / "site-map.json").read_text("utf-8")
    assert main(["--rescan", str(path)]) == 3
    assert "no rescan could load its page" in capsys.readouterr().err
    assert (path.parent / "site-map.json").read_text("utf-8") == before


def test_a_rescan_that_did_not_load_for_a_reason_still_writes_nothing(tmp_path, example_map, capsys, monkeypatch):
    """#289: the skipped entry now says why ('the page did not load: rate limited (HTTP 429)'); it is
    still a failed load, so exit 3 and nothing written."""
    path = _files(tmp_path, example_map, [ASK])
    before = (path.parent / "site-map.json").read_text("utf-8")
    monkeypatch.setattr("webmcp_forge_scanner.cli.run_rescans", lambda site_map, items, **kw: [
        {"rescan_id": "r1", "kind": "form", "target": "f1", "status": "skipped",
         "detail": "the page did not load: rate limited (HTTP 429)"}])
    assert main(["--rescan", str(path)]) == 3
    assert "rate limited (HTTP 429)" in capsys.readouterr().out
    assert (path.parent / "site-map.json").read_text("utf-8") == before
    assert not (path.parent / "site-map.before-rescan.json").exists()
