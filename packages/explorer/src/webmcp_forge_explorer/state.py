"""The state the explorer graph passes from node to node.

A node returns whole new lists (tasks, flows, notes, segments); there are no reducers.
"""

from __future__ import annotations

from typing import TypedDict

from webmcp_forge_explorer.redact import display_url

TASK_STATUSES = ("open", "running", "done", "failed", "gave_up", "skipped")   # skipped: never runs (#249)


class ExplorerState(TypedDict, total=False):
    site_id: str
    target_url: str
    identity: dict
    tasks: list[dict]
    current: str | None
    flows: list[dict]
    notes: list[str]
    budget: dict
    segments: list[dict]
    stop_reason: str | None
    open_flow: str | None      # a flow the last task left open; check closes it as unfinished
    transcripts: list[dict]    # one {"task", "messages": [{"role", "content"}]} per chat
    started_at: str            # when plan first ran (UTC, "2026-10-23T09:00:00Z"); scan.started_at


def new_state(site_id: str, target_url: str, identity: dict) -> ExplorerState:
    return {
        "site_id": site_id,
        "target_url": target_url,
        "identity": identity,
        "tasks": [],
        "current": None,
        "flows": [],
        "notes": [],
        "budget": {"tokens": 0, "started_at": None},
        "segments": [],
        "stop_reason": None,
        "open_flow": None,
        "transcripts": [],
    }


def add_task(state: ExplorerState, goal: str, start_url: str, source: str) -> str:
    """Add an open task and return its id. The same goal and URL while open, or skipped (a write
    task a read-scope plan left out, #249), returns the old id and opens nothing.

    The state keeps only the redacted start URL (`display_url`: no user:password@, no query
    values), because the state is saved to SQLite and shown in briefings."""
    start_url = display_url(start_url)
    tasks = state.setdefault("tasks", [])
    for t in tasks:
        if t["status"] in ("open", "skipped") and t["goal"] == goal and t["start_url"] == start_url:
            return t["id"]
    # Tasks are only appended, never removed, so len(tasks)+1 is always a new id.
    task_id = f"t{len(tasks) + 1}"
    tasks.append({"id": task_id, "goal": goal, "start_url": start_url,
                  "status": "open", "source": source, "result": None})
    return task_id


def next_open_task(state: ExplorerState) -> dict | None:
    for t in state.get("tasks", []):
        if t["status"] == "open":
            return t
    return None


def budget_left(state: ExplorerState, limits: dict, now: float) -> str | None:
    """The stop text when a limit is used up, else None."""
    budget = state.get("budget", {})
    max_tokens = limits.get("max_tokens")
    if max_tokens is not None and budget.get("tokens", 0) >= max_tokens:
        return "token budget spent"
    max_minutes = limits.get("max_minutes")
    started = budget.get("started_at")
    if max_minutes is not None and started is not None and now - started >= max_minutes * 60:
        return "time budget spent"
    return None
