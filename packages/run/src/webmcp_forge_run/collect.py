"""`webmcp-forge-run collect`: copy the files of a run into its folder, then write `run.json`.

Copies only. The originals are never moved, changed or deleted. Everything is checked before the first file is
copied, so a bad input leaves nothing behind. `refresh_run_json` is also what `webmcp-forge-run page` calls.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from webmcp_forge_run import layout
from webmcp_forge_run.code_version import code_version


class InputError(Exception):
    """Bad input: the message is printed and nothing was written."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_object(path: Path, what: str) -> None:
    if not path.is_file():
        raise InputError(f"{what}: {path} is not a file")
    data, error = layout.read_json(path)
    if error:
        raise InputError(f"{what}: {error}")
    if not isinstance(data, dict):
        raise InputError(f"{what}: {path.name} is not a JSON object")


def check_names(site_id: str, name: str) -> None:
    if not layout.SITE_ID_RE.fullmatch(site_id):
        raise InputError(f"site id {site_id!r}: use lower-case letters, digits and dashes (like homestore)")
    if not layout.RUN_NAME_RE.fullmatch(name):
        raise InputError(f"run name {name!r}: use letters, digits, dot, dash and underscore, at most 64 characters")


def collect(site_id: str, name: str, out_root: Path, *, site_map: Path | None = None, scanner_map: Path | None = None,
            draft: Path | None = None, review: Path | None = None, manifest: Path | None = None,
            tries: list[Path] | None = None) -> Path:
    """Copy what is given into `<out_root>/<site_id>/<name>/` and return that folder."""
    check_names(site_id, name)
    tries = tries or []
    for path, what in ((site_map, "--site-map"), (scanner_map, "--scanner-site-map"), (draft, "--draft"), (manifest, "--manifest")):
        if path is not None:
            _json_object(path, what)
    if review is not None and not review.is_file():
        raise InputError(f"--review: {review} is not a file")
    names: set[str] = set()
    for folder in tries:
        _json_object(folder / "try.json", "--try (a folder with try.json)")
        folder_name = folder.resolve().name
        if not layout.RUN_NAME_RE.fullmatch(folder_name):
            raise InputError(f"--try: the folder name {folder_name!r} has characters a run folder does not allow; rename the copy")
        if folder_name in names:
            raise InputError(f"--try: two folders are called {folder_name!r}; the second would replace the first")
        names.add(folder_name)

    run_dir = out_root / site_id / name
    sources: dict[str, str] = {}
    pairs = [(site_map, layout.SITE_MAP), (scanner_map, layout.SCANNER_MAP), (draft, layout.DRAFT),
             (review, layout.REVIEW), (manifest, layout.manifest_rel(site_id))]
    if draft is not None:
        original = draft.parent / "scan-result.original.json"
        if original.is_file():
            pairs.append((original, layout.ORIGINAL))
        else:
            (run_dir / layout.ORIGINAL).unlink(missing_ok=True)     # a copy of the previous draft's original must not pair with this draft
    for source, rel in pairs:
        if source is not None:
            _copy_file(source, run_dir / rel)
            sources[rel] = str(source.resolve())
    for folder in tries:
        rel = f"{layout.TRY_DIR}/{folder.resolve().name}"
        _copy_tree(folder, run_dir / rel)
        sources[rel] = str(folder.resolve())
    refresh_run_json(run_dir, site_id, name, sources)
    return run_dir


def new_run(site_id: str, name: str, out_root: Path) -> Path:
    """An empty run folder with `review/`, `manifest/` and `try/` in it: the stages that write straight in need their folder to exist."""
    check_names(site_id, name)
    run_dir = out_root / site_id / name
    for sub in ("review", "manifest", layout.TRY_DIR):
        (run_dir / sub).mkdir(parents=True, exist_ok=True)
    refresh_run_json(run_dir, site_id, name)
    return run_dir


def _copy_file(source: Path, target: Path) -> None:
    if target.exists() and source.resolve() == target.resolve():
        return                                  # already in place (the stage wrote straight into the run folder)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _copy_tree(source: Path, target: Path) -> None:
    if target.exists():
        if source.resolve() == target.resolve():
            return
        shutil.rmtree(target)                   # only the folder inside the run folder that is being replaced
    shutil.copytree(source, target)


def refresh_run_json(run_dir: Path, site_id: str, name: str, sources: dict[str, str] | None = None) -> dict[str, Any]:
    """Write `run.json` from what is in the folder. Keeps the source and copy time of files seen before."""
    old, _ = layout.read_json(run_dir / "run.json")
    old = old if isinstance(old, dict) else {}
    old_files = {f["path"]: f for f in old.get("files", []) if isinstance(f, dict) and isinstance(f.get("path"), str)}
    found = layout.find_files(run_dir, site_id)
    entries: list[tuple[str, Path, str]] = []   # (relative path, file that is hashed, kind)
    for path in (found.site_map, found.scanner_map, found.draft, found.original, found.review, found.manifest):
        if path is not None:
            entries.append((found.rel(path), path, "file"))
    for folder in found.tries:
        entries.append((found.rel(folder), folder / "try.json", "folder"))
    now, files = _now(), []
    for rel, hashed, kind in entries:
        before = old_files.get(rel, {})
        replaced = sources is not None and rel in sources
        files.append({
            "path": rel, "kind": kind, "sha256": layout.sha256_of(hashed), "sha256_of": found.rel(hashed),
            "copied_from": sources[rel] if replaced else before.get("copied_from"),
            "copied_at": now if replaced else before.get("copied_at"),
        })
    cv = code_version()
    history = [h for h in old.get("code_history", []) if isinstance(h, dict)]
    if cv["commit"] and (not history or history[-1].get("commit") != cv["commit"]):
        history.append({"commit": cv["commit"], "seen_at": now})      # a new entry only when the commit changes
    doc = {"kind": "webmcp-forge.run", "schema_version": "1", "site_id": site_id, "run_name": name,
           "created": old.get("created", now), "updated": now, "files": files, "summary": old.get("summary", ""),
           "code_version": cv, "code_history": history}
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return doc
