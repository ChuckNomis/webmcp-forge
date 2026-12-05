"""`webmcp-forge-replay` starts and rejects bad input (#279). No browser: every case ends before Chromium."""
import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_explorer.replay_cli import main


def test_help_exits_0(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0
    assert "webmcp-forge-replay" in capsys.readouterr().out


def test_missing_draft_exits_2(tmp_path, capsys):
    assert main([str(tmp_path / "nope.json")]) == 2
    assert "webmcp-forge-replay:" in capsys.readouterr().err


def test_other_host_without_permission_exits_2(capsys):
    draft = EXAMPLES_DIR / "scan-result.restful-booker.json"
    assert main([str(draft), "--site", "https://example.com"]) == 2
    assert "--permission" in capsys.readouterr().err


def test_the_permission_files_never_touch_paths_reach_the_replay(tmp_path, monkeypatch):
    # #483: the file was checked and then forgotten; its never_touch paths must reach replay_draft
    import json
    import shutil

    import playwright.sync_api

    import webmcp_forge_explorer.replay_cli as cli

    draft = shutil.copy(EXAMPLES_DIR / "scan-result.restful-booker.json", tmp_path / "scan-result.json")
    record = tmp_path / "permission.json"
    record.write_text(json.dumps({"site": "http://localhost:3003", "approved_by": "the owner", "date": "2026-11-18",
                                  "never_touch": ["/admin", "/account"], "read_posts": ["/api/search"]}), "utf-8")
    seen = {}

    def fake_replay(d, site, browser, site_map, never_touch=(), read_posts=(), settle_ms=None):
        seen["never_touch"], seen["read_posts"], seen["settle_ms"] = never_touch, read_posts, settle_ms
        return {**d, "checks": {}}

    class Browser:
        def close(self):
            pass

    class Playwright:
        chromium = type("C", (), {"launch": staticmethod(lambda: Browser())})

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(cli, "replay_draft", fake_replay)
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", lambda: Playwright())

    assert main([str(draft), "--permission", str(record)]) == 0
    assert seen["never_touch"] == ("/admin", "/account") and seen["read_posts"] == ("/api/search",)   # #484 too
    assert seen["settle_ms"] == 1000   # #529: the default wait, like webmcp-forge-try
    fresh = shutil.copy(EXAMPLES_DIR / "scan-result.restful-booker.json", tmp_path / "fresh.json")   # not the first call's output
    assert main([str(fresh)]) == 0 and seen["never_touch"] == ()        # localhost without a file: nothing to keep out
    again = shutil.copy(EXAMPLES_DIR / "scan-result.restful-booker.json", tmp_path / "again.json")
    assert main([str(again), "--settle-ms", "4000"]) == 0 and seen["settle_ms"] == 4000


def test_a_negative_settle_wait_exits_2(capsys):
    draft = EXAMPLES_DIR / "scan-result.restful-booker.json"
    assert main([str(draft), "--settle-ms", "-1"]) == 2
    assert "--settle-ms" in capsys.readouterr().err


def test_the_replayed_manifest_is_never_in_preview():
    """#319: a draft that carries "preview": true (a hand edit) would give the replay no tools."""
    from webmcp_forge_explorer.replay import replay_manifest

    tool = {"name": "t"}
    one = replay_manifest({"schema_version": "2", "site_id": "x", "origins": ["http://a"], "tools": [], "preview": True},
                          tool, "http://127.0.0.1:9")

    assert "preview" not in one and one["tools"] == [tool] and one["origins"] == ["http://127.0.0.1:9"]
