"""Which code made this run: the git commit of the checkout `webmcp-forge-run` runs from, and whether it is behind origin/main.

Local git only (no network): "behind" means behind the origin/main of the last fetch. Anything that goes wrong
(no git, not a checkout, no origin/main, a timeout) gives status "unknown"; this never raises.
"""
from __future__ import annotations

from pathlib import Path

from webmcp_forge_schema.code_stamp import _git, code_stamp      # one git helper for both (#341)


def code_version(repo: Path | None = None) -> dict:
    """`{commit, branch, dirty, behind_main, status}`; status is "ok", "behind" or "unknown". `dirty` counts tracked changes only."""
    repo = repo or Path(__file__).resolve().parent
    stamp = code_stamp(repo)                     # the commit and tracked changes, as the stage tools stamp them (#341)
    commit = stamp["commit"]
    if not commit:
        return {"commit": None, "branch": None, "dirty": None, "behind_main": None, "status": "unknown"}
    behind = _git(repo, "rev-list", "--count", "HEAD..origin/main")
    behind_n = int(behind) if behind and behind.isdigit() else None
    if _git(repo, "rev-parse", "--is-shallow-repository") != "false":
        behind_n = None                 # a shallow clone hides history: the count would be wrong, so say unknown
    return {"commit": commit, "branch": _git(repo, "branch", "--show-current") or None,
            "dirty": stamp["dirty"], "behind_main": behind_n,
            "status": "unknown" if behind_n is None or stamp["dirty"] is None else ("behind" if behind_n else "ok")}


def describe(cv: dict) -> str:
    """One plain line, for the page and the index."""
    if not cv.get("commit"):
        return "code version unknown (not a git checkout, or git is missing)"
    text = f"commit {cv['commit'][:7]}" + (f" on {cv['branch']}" if cv.get("branch") else "")
    if cv.get("behind_main") is None:
        text += ", behind origin/main: unknown (no origin/main here)"
    elif cv["behind_main"]:
        text += f", {cv['behind_main']} commit{'s' if cv['behind_main'] != 1 else ''} behind origin/main (as of the last fetch)"
    else:
        text += ", level with origin/main"
    if cv.get("dirty"):
        text += ", tracked files changed"
    return text
