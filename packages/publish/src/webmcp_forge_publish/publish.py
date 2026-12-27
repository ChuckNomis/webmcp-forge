"""Write an approved manifest into the manifest folder, and say what changed."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def manifest_text(manifest: dict[str, Any]) -> str:
    """The exact text that is published: the manifest alone, indented, one trailing newline."""
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def describe_change(old_text: str | None, manifest: dict[str, Any]) -> str:
    """One line for the reviewer: new, unchanged, or which tools were added, removed or changed."""
    new_text = manifest_text(manifest)
    if old_text is None:
        return f"New manifest ({len(manifest['tools'])} tools)."
    if old_text == new_text:
        return "The manifest in the folder is unchanged."
    try:
        old_tools = _by_name(json.loads(old_text))          # only the OLD file may be unreadable here: the new manifest was checked already
    except (ValueError, KeyError, TypeError):
        return "This replaces a file in the folder that is not a readable manifest."
    changes = _diff(old_tools, _by_name(manifest))
    return "This replaces the manifest in the folder (" + (changes or "only the top level changed") + ")."


def _by_name(manifest: dict[str, Any]) -> dict[str, Any]:
    return {t["name"]: t for t in manifest["tools"]}


def tool_changes(old: dict[str, Any], new: dict[str, Any]) -> str:
    """`added: a; removed: b; changed: c` for the tools of two manifests, or "" when no tool differs. Raises KeyError/TypeError on a broken tool list."""
    return _diff(_by_name(old), _by_name(new))


def _diff(old_tools: dict[str, Any], new_tools: dict[str, Any]) -> str:
    added = sorted(set(new_tools) - set(old_tools))
    removed = sorted(set(old_tools) - set(new_tools))
    changed = sorted(n for n in set(new_tools) & set(old_tools) if new_tools[n] != old_tools[n])
    return "; ".join(f"{label}: {', '.join(names)}" for label, names in (("added", added), ("removed", removed), ("changed", changed)) if names)


def write_manifest(manifest_dir: Path, manifest: dict[str, Any]) -> tuple[Path, str]:
    """Write `<manifest_dir>/<site_id>.json` in one step (a half-written file is never served). Returns the path and its sha256."""
    manifest_dir = manifest_dir.resolve()
    target = (manifest_dir / f"{manifest['site_id']}.json").resolve()
    if target.parent != manifest_dir:                       # the site id was checked already; this is the backstop
        raise ValueError(f"refusing to write outside {manifest_dir}")
    data = manifest_text(manifest).encode("utf-8")
    fd, temp = tempfile.mkstemp(dir=manifest_dir, prefix=".publish-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(temp, 0o644)                       # mkstemp makes a private file; the other manifests are readable by others
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return target, hashlib.sha256(data).hexdigest()
