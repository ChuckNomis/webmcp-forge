"""Helpers for `rollback` and `off`: what a live manifest holds, how to turn tools off, and what to tell the person.

No S3 and no command line in here (`cdn.py` talks to S3, `cli.py` runs the commands), so every function is a
plain input-to-output one that a test can call.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from webmcp_forge_publish.publish import manifest_text

SHOWN_NAMES = 6          # a list of tools is cut after this many names


def parse_manifest(body: bytes) -> dict[str, Any]:
    """The JSON object in `body`. Raises ValueError with a short reason when it is not one."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError) as exc:             # UnicodeDecodeError is a ValueError
        raise ValueError(f"not valid JSON ({exc})") from None
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def tool_names(manifest: dict[str, Any] | None) -> list[str] | None:
    """The tool names in a manifest, or None when there is no readable tool list."""
    tools = manifest.get("tools") if isinstance(manifest, dict) else None
    if not isinstance(tools, list):
        return None
    return [str(t.get("name")) if isinstance(t, dict) else "?" for t in tools]


def tools_text(manifest: dict[str, Any] | None) -> str:
    """`no tools (off)`, `1 tool: a` or `12 tools: a, b, c, d, e, f and 6 more`; `unreadable` when the file has no tool list."""
    names = tool_names(manifest)
    if names is None:
        return "unreadable"
    if not names:
        return "no tools (off)"
    shown = ", ".join(names[:SHOWN_NAMES]) + (f" and {len(names) - SHOWN_NAMES} more" if len(names) > SHOWN_NAMES else "")
    return f"{len(names)} tool{'' if len(names) == 1 else 's'}: {shown}"


def when(moment: datetime | None) -> str:
    """`2026-11-03 10:15 UTC`: S3 gives times in UTC, and the same clock on every machine is easier to compare."""
    if moment is None:
        return "unknown time"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def turn_off(manifest: dict[str, Any], names: list[str] | None) -> tuple[dict[str, Any], list[str]]:
    """The manifest with every tool removed (`names` is None) or with just the named tools removed, and the names removed.

    Nothing else changes, so `auth`, `origins` and the rest stay as they are. The input is not changed.
    Raises ValueError when a named tool is not in the manifest (the message lists the tools that are).
    """
    if names is None:
        return {**manifest, "tools": []}, tool_names(manifest) or []
    have = tool_names(manifest)
    if have is None:
        raise ValueError("the live manifest has no readable tool list, so one tool cannot be picked out of it: use plain `off` to turn them all off")
    wanted = list(dict.fromkeys(names))                       # in the order given, each once
    unknown = [n for n in wanted if n not in have]
    if unknown:
        raise ValueError(f"the live manifest has no tool named {', '.join(map(repr, unknown))}. Its tools: {', '.join(have) or 'none'}")
    return {**manifest, "tools": [t for t in manifest["tools"] if not (isinstance(t, dict) and t.get("name") in wanted)]}, wanted


def git_note(site_id: str, live: dict[str, Any], manifest_dir: Path | None) -> list[str]:
    """The lines that say how the live manifest now relates to `manifests/<site_id>.json`.

    `rollback` and `off` change the bucket only. They never write that file (see the publisher README for why),
    so unless the live manifest happens to equal it, the file in git and what is live now differ, and a later
    `upload` of the file would undo the change. Three cases: the same, different, or "could not compare".
    """
    name = f"manifests/{site_id}.json"
    path = manifest_dir / f"{site_id}.json" if manifest_dir is not None else None
    problem = None
    local = None
    if path is None:
        problem = "no manifest folder was found"
    elif not path.is_file():
        problem = f"{path} does not exist"
    else:
        try:
            local = parse_manifest(path.read_bytes())
        except (OSError, ValueError) as exc:
            problem = f"{path} cannot be read ({exc})"
    if local is not None and manifest_text(local) == manifest_text(live):
        return [f"Git: {name} is the same as what is live now, so git and the CDN agree."]

    lines = []
    if problem:
        lines.append(f"Git: could not compare with {name} ({problem}). Treat it as different: the file in git is probably not what is live now.")
    else:
        lines.append(f"Git: what is live now is NOT the same as {name}. This command changed the CDN bucket only; it did not touch that file or git.")
    lines.append(f"  - Do not run `webmcp-forge-publish upload {site_id}` until you have decided what should be live: it puts the file from git live again, and what you just changed comes back.")
    if live.get("tools"):
        lines.append("  - To make git match what is live, change that file to match and commit it: remove a turned-off tool from it by hand, "
                     "or for a version you rolled back to, restore that older file from git history.")
    else:
        lines.append("  - Git cannot show an \"off\" manifest (publish and upload refuse a manifest with no tools), so the bucket is the only place that says this site is off. Tell the team.")
    lines.append(f"  - To make the CDN match git again, run `webmcp-forge-publish upload {site_id}`.")
    return lines
