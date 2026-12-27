"""`webmcp-forge-publish export`: the folder a site owner puts on their own site."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest

from webmcp_forge_publish import export
from webmcp_forge_publish.cli import main
from webmcp_forge_publish.paths import default_loader
from webmcp_forge_publish.publish import manifest_text

EXAMPLE = Path(__file__).resolve().parents[2] / "schema" / "examples" / "scan-result.restful-booker.json"


def manifest(**tool_changes) -> dict:
    doc = json.loads(EXAMPLE.read_text("utf-8"))["manifest"]
    doc = json.loads(json.dumps(doc))
    for key, value in tool_changes.items():
        doc["tools"][0][key] = value
    return doc


def sri(data: bytes) -> str:
    return "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()


def test_the_folder_has_the_runtime_the_tools_and_the_two_pages(tmp_path):
    doc = manifest()
    export.write_export(tmp_path / "export", doc)
    root = tmp_path / "export"
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    version = export.runtime_version()
    assert files == sorted(["DEPLOY.md", "tools.md", "webmcp-forge/tools.json", "webmcp-forge/webmcp-forge.js",
                            f"webmcp-forge/webmcp-forge-loader.v{version}.js"])
    assert (root / "webmcp-forge" / "tools.json").read_text("utf-8") == manifest_text(doc)
    runtime = (root / "webmcp-forge" / f"webmcp-forge-loader.v{version}.js").read_bytes()
    assert runtime == default_loader().read_bytes()
    stub = (root / "webmcp-forge" / "webmcp-forge.js").read_text("utf-8")
    assert f'const LOADER_FILE = "webmcp-forge-loader.v{version}.js";' in stub
    assert f'const LOADER_INTEGRITY = "{sri(runtime)}";' in stub


def test_a_second_export_replaces_the_whole_folder(tmp_path):
    out = tmp_path / "export"
    export.write_export(out, manifest())
    (out / "webmcp-forge" / "left-over.json").write_text("{}", "utf-8")
    export.write_export(out, manifest())
    assert not (out / "webmcp-forge" / "left-over.json").exists()


def test_the_deploy_page_has_the_tag_and_every_way_to_put_it_on(tmp_path):
    doc = manifest()
    text = export.deploy_md(doc, "webmcp-forge-loader.v9.9.9.js", "sha384-abc")
    assert (f'<script src="/webmcp-forge/webmcp-forge.js" data-site-id="{doc["site_id"]}" data-tools="tools.json" defer>'
            "</script>") in text
    for words in ("Developer", "WordPress", "Wix", "Shopify", "Content-Security-Policy", "frame-ancestors",
                  "?webmcp-forge=preview", "webmcp_forge_preview=1", "Turn it off", "Cache-Control"):
        assert words in text, words
    # Shopify and Trusted Types: the full runtime's tag with its hash
    assert 'integrity="sha384-abc" crossorigin="anonymous"' in text
    assert "connect-src 'self'`" in text


def test_the_deploy_page_names_the_api_hosts_for_connect_src():
    doc = manifest()
    doc["endpoint_allowlist"] = ["https://api.example.com"]
    assert "connect-src 'self' https://api.example.com" in export.deploy_md(doc, "r.js", "sha384-x")


def test_the_tools_page_lists_each_tool_with_its_pages_and_its_risk(tmp_path):
    doc = manifest(available_on=["/reserve", "/menu"], consequential=True)
    doc["tools"].append(dict(doc["tools"][0], name="read_menu", consequential=False, annotations={"readOnlyHint": True}))
    doc["tools"][-1].pop("available_on")
    text = export.tools_md(doc)
    first, second = doc["tools"][0]["name"], "read_menu"
    assert f"### `{first}`" in text and f"### `{second}`" in text
    assert "`/reserve`, `/menu`" in text and "every page" in text
    assert "asks the visitor first" in text and "reads only" in text


def test_markdown_from_the_site_is_shown_as_text():
    doc = manifest(description="Book <img src=x onerror=alert(1)> a [table](http://evil.example) *now*")
    text = export.tools_md(doc)
    assert "<img" not in text and "](http://evil.example)" not in text
    assert "&lt;img" in text and "\\[table\\]" in text


def test_export_needs_approve_and_refuses_what_publish_refuses(tmp_path, capsys):
    draft = tmp_path / "scan-result.json"
    draft.write_text(EXAMPLE.read_text("utf-8"), "utf-8")
    out = tmp_path / "export"
    assert main(["export", str(draft), "--allow-no-site-map", "--out", str(out)]) == 4
    assert not out.exists()
    assert main(["export", str(draft), "--allow-no-site-map", "--out", str(out), "--approve"]) == 0
    assert (out / "DEPLOY.md").is_file()
    broken = json.loads(draft.read_text("utf-8"))
    broken["manifest"]["tools"][0]["name"] = "Bad Name!"
    draft.write_text(json.dumps(broken), "utf-8")
    assert main(["export", str(draft), "--allow-no-site-map", "--out", str(tmp_path / "x"), "--approve"]) == 3
    assert not (tmp_path / "x").exists()


def test_a_tool_that_sends_the_login_off_the_site_is_listed_as_asking():
    """The runtime asks by its own rule too (the login pass to another host), so tools.md must say so."""
    doc = manifest(consequential=False, requires_end_user_approval=False)
    doc["tools"][0]["action"] = {"type": "api_call", "request": {"method": "GET", "path": "https://api.other.example/me", "auth": True}}
    text = export.tools_md(doc)
    assert "Risk:** reads only; asks the visitor first" in text.split("### ")[1]


def test_a_failed_swap_keeps_the_older_export(tmp_path, monkeypatch):
    out = tmp_path / "export"
    export.write_export(out, manifest())
    before = sorted(p.name for p in out.rglob("*"))
    real = Path.rename

    def rename(self, target):
        if Path(target) == out.resolve() and ".export-new-" in self.name:
            raise PermissionError("the folder is in use")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(PermissionError):
        export.write_export(out, manifest())
    assert sorted(p.name for p in out.rglob("*")) == before
    assert [p.name for p in tmp_path.iterdir()] == ["export"]


def test_a_run_that_stopped_between_the_renames_is_mended_by_the_next(tmp_path):
    out = tmp_path / "export"
    export.write_export(out, manifest())
    out.rename(tmp_path / ".export-old-abc")        # what a stop after the first rename leaves
    export.write_export(out, manifest())
    assert (out / "DEPLOY.md").is_file()
    assert [p.name for p in tmp_path.iterdir()] == ["export"]


def test_export_refuses_a_runtime_whose_source_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "_runtime_paths", lambda: (default_loader(), default_loader().with_name("webmcp-forge.js"), tmp_path / "no-src"))
    with pytest.raises(ValueError, match="cannot find"):
        export.write_export(tmp_path / "export", manifest())
    assert not (tmp_path / "export").exists()
