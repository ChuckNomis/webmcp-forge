"""Where each file of a run lives, and how to read it. Pure functions, nothing is written here.

The fixed layout (`canonical`):

    <run>/scan/site-map.json   (+ scan/scanner-site-map.json)   <run>/draft/scan-result.json
    <run>/review/review.html   <run>/manifest/<site_id>.json    <run>/try/<try_run>/{try.json,report.html,...}

A stage that is told `--out <run>` writes `<run>/<site_id>/site-map.json` and `<run>/<site_id>/scan-result.json`
instead (the scanner, the explorer and the agent all do). `find_files` accepts both, the fixed layout first.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from webmcp_forge_publish.dashboard import shell_arg

SITE_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
RUN_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
DEFAULT_ROOT = Path("out") / "runs"

SITE_MAP = "scan/site-map.json"
SCANNER_MAP = "scan/scanner-site-map.json"
DRAFT = "draft/scan-result.json"
ORIGINAL = "draft/scan-result.original.json"
REVIEW = "review/review.html"
TRY_DIR = "try"


def manifest_rel(site_id: str) -> str:
    return f"manifest/{site_id}.json"


def read_json(path: Path) -> tuple[Any, str | None]:
    """The JSON in `path` and no error, or None and one plain sentence."""
    try:
        return json.loads(path.read_text("utf-8")), None
    except OSError as exc:
        return None, f"cannot read {path.name} ({exc.strerror or exc})"
    except (ValueError, RecursionError) as exc:
        return None, f"{path.name} is not valid JSON ({type(exc).__name__})"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def quote(path: str) -> str:
    """A path as one shell argument that bash and PowerShell read the same way (the publisher's helper)."""
    return shell_arg(path) or path


@dataclass
class RunFiles:
    run_dir: Path
    site_id: str
    site_map: Path | None = None
    scanner_map: Path | None = None
    draft: Path | None = None
    original: Path | None = None      # the agent's untouched copy, only when it sits next to the draft
    review: Path | None = None
    manifest: Path | None = None
    tries: list[Path] = field(default_factory=list)   # try run folders (each holds try.json)

    def rel(self, path: Path) -> str:
        return path.relative_to(self.run_dir).as_posix()


def _first(run_dir: Path, *candidates: str) -> Path | None:
    for candidate in candidates:
        path = run_dir / candidate
        if path.is_file():
            return path
    return None


def find_files(run_dir: Path, site_id: str) -> RunFiles:
    files = RunFiles(run_dir=run_dir, site_id=site_id)
    files.site_map = _first(run_dir, SITE_MAP, f"{site_id}/site-map.json")
    files.scanner_map = _first(run_dir, SCANNER_MAP)
    files.draft = _first(run_dir, DRAFT, f"{site_id}/scan-result.json")
    if files.draft is not None:
        beside = files.draft.parent / "scan-result.original.json"
        files.original = beside if beside.is_file() else None
    files.review = _first(run_dir, REVIEW)
    files.manifest = _first(run_dir, manifest_rel(site_id))
    try_root = run_dir / TRY_DIR
    if try_root.is_dir():
        files.tries = sorted(p for p in try_root.iterdir() if p.is_dir() and (p / "try.json").is_file())
    return files
