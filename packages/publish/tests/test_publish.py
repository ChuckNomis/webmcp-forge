"""`webmcp-forge-publish publish`: approve a reviewed draft and write its manifest."""
import copy
import hashlib
import json
import os

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish.cli import main

SITE = "restful-booker-local"


def load(name):
    return json.loads((EXAMPLES_DIR / name).read_text("utf-8"))


@pytest.fixture
def work(tmp_path):
    """out/<site>/ with the draft and its site-map, and an empty manifest folder, like a real run."""
    site_dir = tmp_path / "out" / SITE
    site_dir.mkdir(parents=True)
    draft = copy.deepcopy(load("scan-result.restful-booker.json"))
    (site_dir / "scan-result.json").write_text(json.dumps(draft), "utf-8")
    (site_dir / "site-map.json").write_text(json.dumps(load("site-map.restful-booker.json")), "utf-8")
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    return {"draft_path": site_dir / "scan-result.json", "site_map_path": site_dir / "site-map.json",
            "manifests": manifests, "draft": draft, "site_dir": site_dir}


def publish(work, *extra):
    return main(["publish", str(work["draft_path"]), "--manifest-dir", str(work["manifests"]), *extra])


def test_without_approve_nothing_is_written_and_the_summary_is_shown(work, capsys):
    code = publish(work)

    out = capsys.readouterr().out
    assert code == 4
    assert list(work["manifests"].iterdir()) == []
    assert "create_booking" in out and "CONSEQUENTIAL" in out
    assert work["draft"]["review_notes"][0] in out
    assert "--approve" in out


def test_with_approve_the_manifest_alone_is_written_to_the_folder(work, capsys):
    code = publish(work, "--approve")

    target = work["manifests"] / f"{SITE}.json"
    out = capsys.readouterr().out
    assert code == 0 and target.is_file()
    written = json.loads(target.read_text("utf-8"))
    assert written == work["draft"]["manifest"]            # only the manifest: no evidence, notes or scan block
    assert target.read_text("utf-8").endswith("}\n")
    assert str(target) in out and hashlib.sha256(target.read_bytes()).hexdigest() in out
    assert [p.name for p in work["manifests"].iterdir()] == [f"{SITE}.json"]   # no temp file left behind


def test_a_draft_with_validation_errors_is_refused_and_nothing_is_written(work, capsys):
    work["draft"]["validation_errors"] = ["create_booking: path /api/bookings not observed"]
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")

    code = publish(work, "--approve")

    assert code == 3
    assert list(work["manifests"].iterdir()) == []
    assert "validation errors" in capsys.readouterr().err


def test_without_a_site_map_next_to_the_draft_it_is_refused_unless_allowed(work, capsys):
    work["site_map_path"].unlink()

    assert publish(work, "--approve") == 3
    assert list(work["manifests"].iterdir()) == []
    assert "--allow-no-site-map" in capsys.readouterr().err

    assert publish(work, "--approve", "--allow-no-site-map") == 0
    assert (work["manifests"] / f"{SITE}.json").is_file()
    assert "skipped" in capsys.readouterr().out


def test_a_site_map_can_be_given_by_path(work, tmp_path):
    elsewhere = tmp_path / "somewhere" / "map.json"
    elsewhere.parent.mkdir()
    work["site_map_path"].rename(elsewhere)

    assert publish(work, "--approve", "--site-map", str(elsewhere)) == 0


def test_a_site_map_path_that_does_not_exist_is_bad_input(work, capsys):
    assert publish(work, "--approve", "--site-map", str(work["site_dir"] / "nope.json")) == 2
    assert "nope.json" in capsys.readouterr().err


def test_a_missing_or_broken_draft_file_is_bad_input(work, capsys):
    work["draft_path"].write_text("{ not json", "utf-8")
    assert publish(work, "--approve") == 2
    assert "scan-result.json" in capsys.readouterr().err

    work["draft_path"].unlink()
    assert publish(work, "--approve") == 2


def test_publishing_again_says_what_changed_and_replaces_the_file(work, capsys):
    assert publish(work, "--approve") == 0
    capsys.readouterr()
    work["draft"]["manifest"]["tools"] = [t for t in work["draft"]["manifest"]["tools"] if t["name"] != "get_room"]
    work["draft"]["evidence"].pop("get_room")
    # The coverage rule: a request with no tool needs a skipped entry naming it.
    work["draft"]["skipped"].append({"target": "GET /api/room/{id} (u2)", "reason": "dropped on review"})
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")

    assert publish(work, "--approve") == 0

    out = capsys.readouterr().out
    assert "replaces" in out and "get_room" in out
    names = [t["name"] for t in json.loads((work["manifests"] / f"{SITE}.json").read_text("utf-8"))["tools"]]
    assert "get_room" not in names


def test_publishing_the_same_draft_twice_says_unchanged(work, capsys):
    assert publish(work, "--approve") == 0
    capsys.readouterr()

    assert publish(work, "--approve") == 0

    assert "unchanged" in capsys.readouterr().out


def test_an_unsafe_site_id_never_writes_outside_the_folder(work, tmp_path):
    work["draft"]["manifest"]["site_id"] = "../evil"
    work["draft"]["scan"]["site_id"] = "../evil"
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")

    assert publish(work, "--approve", "--allow-no-site-map") == 3
    assert not (tmp_path / "evil.json").exists()
    assert list(work["manifests"].iterdir()) == []


def test_a_manifest_folder_that_does_not_exist_is_a_clear_error_not_a_traceback(work, tmp_path, capsys):
    missing = tmp_path / "no-such-folder"

    code = main(["publish", str(work["draft_path"]), "--manifest-dir", str(missing), "--approve"])

    assert code == 2 and not missing.exists()
    assert "no-such-folder" in capsys.readouterr().err


def test_a_folder_that_cannot_be_written_is_a_clear_error(work, monkeypatch, capsys):
    def refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr("webmcp_forge_publish.publish.tempfile.mkstemp", refuse)

    assert publish(work, "--approve") == 2
    assert "cannot write" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="file modes are a POSIX thing")
def test_the_published_file_is_readable_by_others(work):
    assert publish(work, "--approve") == 0

    assert (work["manifests"] / f"{SITE}.json").stat().st_mode & 0o777 == 0o644


def test_a_validator_that_crashes_refuses_the_draft_instead_of_crashing_the_command(work, monkeypatch, capsys):
    def boom(result, site_map):
        raise KeyError("scan")
    monkeypatch.setattr("webmcp_forge_publish.check.validate_scan_result", boom)

    assert publish(work, "--approve") == 3
    assert list(work["manifests"].iterdir()) == []
    assert "validator crashed" in capsys.readouterr().err


def test_the_summary_prints_the_drafts_hash_and_the_published_line_repeats_it(work, capsys):
    digest = hashlib.sha256(work["draft_path"].read_bytes()).hexdigest()

    publish(work)
    assert f"Draft sha256: {digest}" in capsys.readouterr().out

    publish(work, "--approve")
    assert f"draft with sha256 {digest}" in capsys.readouterr().out


def test_expect_sha256_publishes_only_the_draft_that_was_reviewed(work, capsys):
    digest = hashlib.sha256(work["draft_path"].read_bytes()).hexdigest()

    assert publish(work, "--approve", "--expect-sha256", "0" * 8) == 3
    assert list(work["manifests"].iterdir()) == []
    assert "not the draft that was reviewed" in capsys.readouterr().err

    assert publish(work, "--approve", "--expect-sha256", digest[:8].upper()) == 0
    assert (work["manifests"] / f"{SITE}.json").is_file()


@pytest.mark.parametrize("bad", ["abc", "zzzzzzzz", ""])
def test_expect_sha256_needs_eight_hex_characters(work, bad, capsys):
    assert publish(work, "--approve", "--expect-sha256", bad) == 2
    assert list(work["manifests"].iterdir()) == []


def test_a_file_in_the_folder_that_is_not_a_manifest_is_replaced_with_a_note_not_a_crash(work, capsys):
    (work["manifests"] / f"{SITE}.json").write_bytes(b"\xff\xfe not text")

    assert publish(work, "--approve") == 0

    assert "not a readable manifest" in capsys.readouterr().out


def test_the_default_folder_is_manifests_of_the_repo(work, tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    (repo / "loader").mkdir(parents=True)
    (repo / "loader" / "webmcp-forge-loader.js").write_text("//", "utf-8")
    (repo / "manifests").mkdir()
    monkeypatch.chdir(repo)

    assert main(["publish", str(work["draft_path"]), "--approve"]) == 0

    assert (repo / "manifests" / f"{SITE}.json").is_file()


def test_outside_a_repo_a_folder_must_be_given(work, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("webmcp_forge_publish.paths.REPO_HINT", tmp_path / "nowhere" / "x.py")

    assert main(["publish", str(work["draft_path"]), "--approve"]) == 2
    assert "--manifest-dir" in capsys.readouterr().err


def test_open_rescan_requests_do_not_stop_publishing(work):
    """#56: a rescan request is advice; the manifest never carries it."""
    work["draft"]["rescan_requests"] = [{"id": "r1", "kind": "form", "target": {"form_id": "f1"},
                                         "reason": "no options", "evidence": [{"form_id": "f1"}]}]
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")
    assert publish(work, "--approve") == 0
    manifest = json.loads((work["manifests"] / f"{SITE}.json").read_text("utf-8"))
    assert "rescan_requests" not in json.dumps(manifest)


# ---- #319: --preview writes "preview": true, so only visitors who ask for it get the tools ----

PREVIEW_LINE = ("Preview: on. Only visitors who open a page of the site with ?webmcp-forge=preview (or have the cookie "
                "webmcp_forge_preview=1) get the tools; publish again without --preview to give them to everyone.")


def test_preview_writes_the_field_and_says_so(work, capsys):
    assert publish(work, "--preview", "--approve") == 0

    written = json.loads((work["manifests"] / f"{SITE}.json").read_text("utf-8"))
    assert written == {**work["draft"]["manifest"], "preview": True}
    assert PREVIEW_LINE in capsys.readouterr().out


def test_publishing_again_without_preview_gives_the_tools_to_everyone(work, capsys):
    publish(work, "--preview", "--approve")
    capsys.readouterr()

    assert publish(work, "--approve") == 0

    written = json.loads((work["manifests"] / f"{SITE}.json").read_text("utf-8"))
    out = capsys.readouterr().out
    assert "preview" not in written and PREVIEW_LINE not in out and "changed" in out
    assert ("Preview: off. The manifest in the folder is in preview now; this one gives the tools to every visitor of the "
            "site (add --preview to keep it in preview).") in out


def test_a_draft_that_says_preview_itself_follows_the_flag(work, capsys):
    """The flag decides, so a hand edit of the draft cannot keep a site in preview (or put it there) unnoticed."""
    work["draft"]["manifest"]["preview"] = True
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")

    assert publish(work, "--approve") == 0

    assert "preview" not in json.loads((work["manifests"] / f"{SITE}.json").read_text("utf-8"))
    assert '''Note: the draft's own "preview": true is not used: --preview decides (it is off).''' in capsys.readouterr().out


def test_a_draft_that_already_says_what_the_flag_says_gets_no_note(work, capsys):
    work["draft"]["manifest"]["preview"] = True
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")

    assert publish(work, "--preview", "--approve") == 0

    assert "is not used" not in capsys.readouterr().out

