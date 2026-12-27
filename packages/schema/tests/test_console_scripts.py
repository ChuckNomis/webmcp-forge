"""Every command of the workspace must at least import (a moved module broke `webmcp-forge-replay`, #279)."""
import importlib
import tomllib
from pathlib import Path

import pytest

WORKSPACE = Path(__file__).resolve().parents[2]
SCRIPTS = sorted(
    (name, target)
    for pyproject in WORKSPACE.glob("*/pyproject.toml")
    for name, target in tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {}).get("scripts", {}).items()
)


def test_the_workspace_has_commands():
    assert len(SCRIPTS) >= 8   # scan, explore, replay, draft, publish, drift, try, run


@pytest.mark.parametrize("name,target", SCRIPTS, ids=[s[0] for s in SCRIPTS])
def test_console_script_imports(name, target):
    module, _, func = target.partition(":")
    assert callable(getattr(importlib.import_module(module), func)), f"{name} -> {target}"
