"""The command line: arguments, the permission gate, exit codes and the files it writes. The browser check is replaced."""
from __future__ import annotations

import json

import pytest
import webmcp_forge_drift.cli as cli
from drift_support import SITE_ID, get_tool, manifest_of
from webmcp_forge_drift.report import BROKEN, OK, Report, ToolResult


@pytest.fixture
def files(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(manifest_of("http://localhost:8090", [get_tool("get_menu", "/api/menu")])), encoding="utf-8")
    drift = tmp_path / "drift.json"
    drift.write_text(json.dumps({"site_id": SITE_ID, "site": "http://localhost:8090", "samples": {"get_menu": {}}}), encoding="utf-8")
    return SimpleFiles(manifest, drift, tmp_path / "out")


class SimpleFiles:
    def __init__(self, manifest, drift, out):
        self.manifest, self.drift, self.out = manifest, drift, out

    def args(self, *more):
        return ["check", SITE_ID, "--manifest", str(self.manifest), "--site", "http://localhost:8090", "--out", str(self.out), *more]


@pytest.fixture
def fake_run(monkeypatch):
    """Replace the browser check with one that answers with the given tool status and remembers what it was asked."""
    asked = []

    def install(status=OK):
        def run(inp, **more):
            asked.append(inp)
            return Report(inp.site_id, inp.site_url, "2026-11-03T02:00:12Z", tools=[ToolResult("get_menu", "api_call", status, "because")]).finish()
        monkeypatch.setattr(cli, "run_check", run)
        return asked
    return install


def test_a_clean_check_exits_0_and_writes_both_reports(files, fake_run, capsys):
    fake_run(OK)

    assert cli.main(files.args()) == 0

    folder = files.out / SITE_ID
    assert json.loads((folder / "drift-report.json").read_text("utf-8"))["result"] == "ok"
    assert "OK" in (folder / "drift-report.txt").read_text("utf-8")
    out = capsys.readouterr().out
    assert "Drift check for drift-test-site" in out and "drift-report.json" in out


def test_drift_exits_1(files, fake_run):
    fake_run(BROKEN)

    assert cli.main(files.args()) == 1
    assert json.loads((files.out / SITE_ID / "drift-report.json").read_text("utf-8"))["result"] == "drift"


def test_the_drift_file_supplies_the_site_and_the_samples(files, fake_run):
    asked = fake_run()

    assert cli.main(["check", SITE_ID, "--manifest", str(files.manifest), "--drift-file", str(files.drift), "--out", str(files.out)]) == 0
    assert asked[0].site_url == "http://localhost:8090" and asked[0].samples == {"get_menu": {}}


def test_the_command_line_wins_over_the_drift_file(files, fake_run):
    asked = fake_run()

    cli.main(["check", SITE_ID, "--manifest", str(files.manifest), "--drift-file", str(files.drift), "--site", "http://127.0.0.1:9", "--out", str(files.out)])

    assert asked[0].site_url == "http://127.0.0.1:9"


@pytest.mark.parametrize("make_args, message", [
    (lambda f: ["check", SITE_ID, "--manifest", str(f.manifest)], "which site?"),
    (lambda f: ["check", SITE_ID, "--site", "http://localhost:8090"], "which manifest?"),
    (lambda f: f.args("--drift-file", "nope.json"), "cannot read the drift file"),
    (lambda f: ["check", "Bad Id", "--manifest", str(f.manifest), "--site", "http://localhost"], "is not safe"),
    (lambda f: ["check", SITE_ID, "--manifest", "missing.json", "--site", "http://localhost:8090"], "cannot read the manifest"),
    (lambda f: ["check", SITE_ID, "--manifest", str(f.manifest), "--site", "http://localhost:8090", "--loader", "missing.js"], "cannot read the loader"),
    (lambda f: ["check", "other-id", "--manifest", str(f.manifest), "--site", "http://localhost:8090"], "is for 'drift-test-site', not 'other-id'"),
    (lambda f: ["check"], "required"),
    (lambda f: f.args("--site-minutes", "0"), "--site-minutes must be more than 0"),
])
def test_bad_input_exits_2_with_one_line_and_writes_nothing(files, fake_run, capsys, make_args, message):
    asked = fake_run()

    assert cli.main(make_args(files)) == 2

    err = capsys.readouterr().err
    assert err.startswith("error:") and message in err and err.count("\n") == 1
    assert not files.out.exists() and asked == []


def test_a_site_that_is_not_localhost_is_refused_without_a_permission_record(files, fake_run, capsys, tmp_path):
    asked = fake_run()
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps(manifest_of("https://tickets.example.com", [get_tool("get_menu", "/api/menu")])), encoding="utf-8")
    base = ["check", SITE_ID, "--manifest", str(manifest), "--site", "https://tickets.example.com", "--out", str(files.out)]

    assert cli.main(base) == 2
    assert "needs the owner's permission record" in capsys.readouterr().err and asked == []

    permission = tmp_path / "permission.json"
    permission.write_text(json.dumps({"site": "https://tickets.example.com", "approved_by": "Dana Levi", "date": "2026-10-22"}), encoding="utf-8")
    assert cli.main([*base, "--permission", str(permission)]) == 0 and len(asked) == 1


def test_never_touch_paths_of_the_site_record_reach_the_check(files, fake_run, tmp_path):
    asked = fake_run()
    permission = tmp_path / "permission.json"
    permission.write_text(json.dumps({"site": "http://localhost:8090", "approved_by": "Dana", "date": "2026-10-22", "never_touch": ["/lab", "/admin"]}), encoding="utf-8")

    assert cli.main(files.args("--permission", str(permission))) == 0
    assert asked[0].never_touch == ("/lab", "/admin")


def test_a_permission_record_inside_the_drift_file_counts(files, fake_run, tmp_path):
    asked = fake_run()
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps(manifest_of("https://tickets.example.com", [get_tool("get_menu", "/api/menu")])), encoding="utf-8")
    drift = tmp_path / "d.json"
    drift.write_text(json.dumps({"site_id": SITE_ID, "site": "https://tickets.example.com",
                                 "permission": {"site": "https://tickets.example.com", "approved_by": "Dana", "date": "2026-10-22"}}), encoding="utf-8")

    assert cli.main(["check", SITE_ID, "--manifest", str(manifest), "--drift-file", str(drift), "--out", str(files.out)]) == 0
    assert len(asked) == 1


def test_a_permission_file_for_another_site_is_refused(files, fake_run, capsys, tmp_path):
    fake_run()
    permission = tmp_path / "permission.json"
    permission.write_text(json.dumps({"site": "https://other.example", "approved_by": "Dana", "date": "2026-10-22"}), encoding="utf-8")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps(manifest_of("https://tickets.example.com", [get_tool("get_menu", "/api/menu")])), encoding="utf-8")

    code = cli.main(["check", SITE_ID, "--manifest", str(manifest), "--site", "https://tickets.example.com", "--permission", str(permission)])

    assert code == 2 and "is for https://other.example, not tickets.example.com" in capsys.readouterr().err


def test_a_check_that_could_not_run_exits_3_and_still_writes_the_report(files, monkeypatch):
    monkeypatch.setattr(cli, "run_check", lambda inp, **more: Report(inp.site_id, inp.site_url, "2026-11-03T02:00:12Z",
                                                                       result="error", reason="the check could not run: no browser"))

    assert cli.main(files.args()) == 3
    assert json.loads((files.out / SITE_ID / "drift-report.json").read_text("utf-8"))["reason"].endswith("no browser")


def test_help_works_and_exits_0(capsys):
    assert cli.main(["--help"]) == 0
    assert "webmcp-forge-drift" in capsys.readouterr().out
    assert cli.main(["check", "--help"]) == 0
