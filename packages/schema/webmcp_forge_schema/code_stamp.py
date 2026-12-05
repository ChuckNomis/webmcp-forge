"""Which code made a file: the git commit of the checkout a stage tool runs from (#341).

`webmcp-forge-scan`, `webmcp-forge-explore` and `webmcp-forge-draft` write `code_stamp()` into their own output
(`scan.code`, `scan.explorer.code`), so a run whose stages came from different code shows it stage by stage
(`webmcp-forge-run`). Local git only, no network. Anything that goes wrong (no git, not a checkout, a timeout) gives
nulls; this never raises.
"""
from __future__ import annotations

import subprocess
from pathlib import Path


def _git(repo: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def code_stamp(repo: Path | None = None) -> dict:
    """`{"commit": <sha or None>, "dirty": <bool or None>}`. `dirty`: tracked files changed (untracked ones do not count).

    `repo` defaults to this package's own folder, which is the checkout the whole workspace runs from."""
    repo = repo or Path(__file__).resolve().parent
    commit = _git(repo, "rev-parse", "HEAD") or None
    if commit is None:
        return {"commit": None, "dirty": None}
    changes = _git(repo, "--no-optional-locks", "status", "--porcelain", "--untracked-files=no")   # never takes the index lock
    return {"commit": commit, "dirty": None if changes is None else bool(changes)}
