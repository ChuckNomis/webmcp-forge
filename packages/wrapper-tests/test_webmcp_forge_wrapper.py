"""Tests for the `webmcp-forge` wrapper at the repo root (webmcp-forge.ps1, webmcp-forge.cmd, webmcp-forge for bash).

The wrapper only goes to packages/, sets UTF-8, loads .env for the model commands and runs
`uv run <tool> ...`. These tests never run a model or open a site: they use `--help`, bad input
(exit 2) and the dry-run switch WEBMCP_FORGE_DRY_RUN=1 (tests only; prints the command, runs nothing).

Each test is skipped when its shell (PowerShell or bash) is not installed.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

GEN = Path(__file__).resolve().parents[1]
ROOT = GEN.parent


def _find_bash() -> str | None:
    if sys.platform == "win32":
        # "bash" on a Windows PATH can be WSL's; the wrapper is made for Git Bash.
        for p in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"):
            if Path(p).exists():
                return p
        return None
    return shutil.which("bash")


def _find_powershell() -> list[str] | None:
    exe = shutil.which("pwsh") or shutil.which("powershell")
    if exe is None:
        return None
    return [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "webmcp-forge.ps1")]


BASH = _find_bash()
PWSH = _find_powershell()

LAYERS = []
if PWSH:
    LAYERS.append(pytest.param(PWSH, id="ps1"))
if BASH:
    LAYERS.append(pytest.param([BASH, str(ROOT / "webmcp-forge")], id="bash"))
if sys.platform == "win32" and (ROOT / "webmcp-forge.cmd").exists():
    LAYERS.append(pytest.param(["cmd", "/c", str(ROOT / "webmcp-forge.cmd")], id="cmd"))

needs_a_shell = pytest.mark.skipif(not LAYERS, reason="no PowerShell or bash installed")
needs_uv = pytest.mark.skipif(shutil.which("uv") is None, reason="uv not installed")


def run(layer: list[str], *args: str, env: dict[str, str] | None = None):
    full_env = {k: v for k, v in os.environ.items() if not k.startswith("WEBMCP_FORGE_")}
    full_env.update(env or {})
    return subprocess.run(
        [*layer, *args], cwd=ROOT, env=full_env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )


def dry(layer: list[str], *args: str, env: dict[str, str] | None = None):
    return run(layer, *args, env={"WEBMCP_FORGE_DRY_RUN": "1", **(env or {})})


def script_commands() -> set[str]:
    names: set[str] = set()
    for pyproject in GEN.glob("*/pyproject.toml"):
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        names.update(data.get("project", {}).get("scripts", {}))
    return names


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_help_lists_every_short_name(layer):
    result = run(layer, "help")
    assert result.returncode == 0, result.stderr
    for name in ("setup", "scan", "explore", "draft", "replay", "review", "publish", "owner-page",
                 "sign-off", "serve", "upload", "rollback", "off", "signing-key", "build-loader", "upload-loader",
                 "drift", "try", "run", "test", "help"):
        assert re.search(rf"^  {re.escape(name)}\s", result.stdout, re.M), f"{name} missing from help"
    assert "RUN FOLDER" in result.stdout


@needs_a_shell
@needs_uv
@pytest.mark.parametrize("layer", LAYERS)
def test_scan_help_comes_from_the_tool(layer):
    result = run(layer, "scan", "--help")
    assert result.returncode == 0, result.stderr
    assert "webmcp-forge-scan" in result.stdout
    assert "running in packages" in result.stdout


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_every_project_script_has_a_short_name(layer):
    """A new `[project.scripts]` command that the wrapper does not know fails here."""
    seen: set[str] = set()
    for name in ("scan", "explore", "draft", "replay", "review", "publish", "owner-page", "sign-off",
                 "serve", "upload", "rollback", "off", "signing-key", "build-loader", "upload-loader", "drift",
                 "try", "run"):
        result = dry(layer, name)
        assert result.returncode == 0, (name, result.stdout, result.stderr)
        m = re.search(r"DRY RUN: uv run (\S+)", result.stdout)
        assert m, result.stdout
        seen.add(m.group(1))
    missing = script_commands() - seen
    assert not missing, f"no short name in webmcp-forge for: {sorted(missing)}"


def test_wrapper_files_name_every_project_script():
    """Works without any shell: the text of both scripts holds every command."""
    for path in (ROOT / "webmcp-forge.ps1", ROOT / "webmcp-forge"):
        text = path.read_text(encoding="utf-8")
        for command in script_commands():
            assert command in text, f"{command} missing from {path.name}"


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_arguments_pass_through_unchanged_and_nothing_is_added(layer):
    result = dry(layer, "publish", "out/x/scan-result.json", "--site-id", "ab", "/contact")
    assert result.returncode == 0, result.stderr
    assert "DRY RUN: uv run webmcp-forge-publish publish out/x/scan-result.json --site-id ab /contact" in result.stdout
    for flag in ("--approve", "--allow-writes", "--allow-mutations", "--permission"):
        assert flag not in result.stdout


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_test_and_setup_commands(layer):
    result = dry(layer, "test", "scanner")
    assert "DRY RUN: uv run pytest -m not browser -q scanner" in result.stdout
    result = dry(layer, "setup")
    assert "DRY RUN: uv sync" in result.stdout
    assert "DRY RUN: uv run playwright install chromium" in result.stdout


@needs_a_shell
@needs_uv
@pytest.mark.parametrize("layer", LAYERS)
def test_exit_code_of_the_tool_comes_back(layer):
    # webmcp-forge-run without a sub-command is an argparse error: exit 2
    result = run(layer, "run")
    assert result.returncode == 2, (result.stdout, result.stderr)


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_unknown_name_is_exit_2(layer):
    result = run(layer, "nope")
    assert result.returncode == 2
    assert "unknown name 'nope'" in result.stdout


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
@pytest.mark.parametrize("flag", ["--permission", "--plan", "--seed"])
def test_missing_file_gives_exit_2_and_names_it(layer, flag):
    result = run(layer, "scan", "https://example.com", flag, "no/such/file.json")
    assert result.returncode == 2
    assert flag in result.stdout and "no/such/file.json" in result.stdout
    result = run(layer, "scan", f"{flag}=no/such/other.json")
    assert result.returncode == 2
    assert "no/such/other.json" in result.stdout


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_existing_file_is_accepted_relative_to_manifest_generator(layer):
    result = dry(layer, "scan", "https://example.com", "--permission", "pyproject.toml")
    assert result.returncode == 0, result.stdout


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_model_commands_load_env_without_printing_it(layer, tmp_path):
    env_file = tmp_path / "fake.env"
    env_file.write_text(
        '# a comment\nWEBMCP_FORGE_FAKE_ONE=secret-value-1\nexport WEBMCP_FORGE_FAKE_TWO="secret value 2"\n\nnot a line\n',
        encoding="utf-8",
    )
    # WEBMCP_FORGE_ENV_FILE is the test-only switch; dry() would strip WEBMCP_FORGE_* from the parent env only.
    result = dry(layer, "draft", "out/x/site-map.json", env={"WEBMCP_FORGE_ENV_FILE": str(env_file)})
    assert result.returncode == 0, result.stderr
    assert "this uses a model and costs money" in result.stdout
    assert "env loaded: WEBMCP_FORGE_FAKE_ONE, WEBMCP_FORGE_FAKE_TWO" in result.stdout
    assert "secret" not in result.stdout and "secret" not in result.stderr


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_model_line_and_env_only_where_a_model_is_used(layer, tmp_path):
    env_file = tmp_path / "fake.env"
    env_file.write_text("WEBMCP_FORGE_FAKE_ONE=x\n", encoding="utf-8")
    env = {"WEBMCP_FORGE_ENV_FILE": str(env_file)}
    for args in (("scan", "https://example.com"), ("explore", "--help"), ("draft", "-h")):
        result = dry(layer, *args, env=env)
        assert "costs money" not in result.stdout, args
        assert "env loaded" not in result.stdout, args
    result = dry(layer, "draft", "x.json", env=env)
    assert "costs money" in result.stdout
    assert "env loaded: WEBMCP_FORGE_FAKE_ONE" in result.stdout
    result = dry(layer, "explore", "https://example.com", "--site-id", "x", env=env)
    assert "costs money" in result.stdout
    result = dry(layer, "replay", "out/x/scan-result.json", env=env)
    assert "costs money" not in result.stdout and "env loaded" not in result.stdout
    for repair in (("--repair", "2"), ("--repair=2",)):
        result = dry(layer, "replay", "out/x/scan-result.json", *repair, env=env)
        assert "costs money" in result.stdout and "env loaded: WEBMCP_FORGE_FAKE_ONE" in result.stdout, repair
    result = dry(layer, "run", "ui", "--port", "8401", env=env)        # the UI starts the draft (and explore) stages
    assert "costs money" in result.stdout and "env loaded: WEBMCP_FORGE_FAKE_ONE" in result.stdout
    assert "DRY RUN: uv run webmcp-forge-run ui --port 8401" in result.stdout
    for args in (("run", "page", "out/runs/x/r1"), ("run", "new", "x")):
        result = dry(layer, *args, env=env)
        assert "costs money" not in result.stdout and "env loaded" not in result.stdout, args


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_env_is_plain_text_and_never_overrides_your_shell(layer, tmp_path):
    env_file = tmp_path / "fake.env"
    env_file.write_text(
        "WEBMCP_FORGE_FAKE_ONE=from-file\nWEBMCP_FORGE_FAKE_TWO=a&b c$(echo hacked)d\nWEBMCP_FORGE_FAKE_EMPTY=\n",
        encoding="utf-8",
    )
    result = dry(layer, "draft", "x.json", env={"WEBMCP_FORGE_ENV_FILE": str(env_file), "WEBMCP_FORGE_FAKE_ONE": "mine"})
    assert result.returncode == 0, result.stderr
    assert "env loaded: WEBMCP_FORGE_FAKE_TWO" in result.stdout
    assert "WEBMCP_FORGE_FAKE_ONE" not in result.stdout and "WEBMCP_FORGE_FAKE_EMPTY" not in result.stdout
    assert "hacked" not in result.stdout and "not found" not in result.stderr


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_absolute_path_is_accepted(layer):
    result = dry(layer, "scan", "https://example.com", "--permission", str(GEN / "pyproject.toml"))
    assert result.returncode == 0, result.stdout


@needs_a_shell
@pytest.mark.parametrize("layer", LAYERS)
def test_run_word_elsewhere_is_not_golden_run(layer):
    result = dry(layer, "golden", "score", "--out", "run", "--with-drafter")
    assert "costs money" not in result.stdout


# The short alias `wmf` (wmf, wmf.ps1, wmf.cmd) only forwards to the full wrapper.
ALIASES = []
if PWSH:
    ALIASES.append(pytest.param(PWSH, PWSH[:-1] + [str(ROOT / "wmf.ps1")], id="ps1"))
if BASH:
    ALIASES.append(pytest.param([BASH, str(ROOT / "webmcp-forge")], [BASH, str(ROOT / "wmf")], id="bash"))
if sys.platform == "win32":
    ALIASES.append(pytest.param(["cmd", "/c", str(ROOT / "webmcp-forge.cmd")], ["cmd", "/c", str(ROOT / "wmf.cmd")], id="cmd"))


@pytest.mark.parametrize(("full", "alias"), ALIASES)
def test_the_short_alias_gives_the_same_help(full, alias):
    a, b = run(full, "help"), run(alias, "help")
    assert b.returncode == a.returncode == 0
    assert b.stdout == a.stdout
