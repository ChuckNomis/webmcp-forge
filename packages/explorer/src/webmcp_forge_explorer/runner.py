"""Run the explorer graph with a SQLite save after every node.

Example:
    async with make_checkpointer(Path("out/shop/explorer-state.sqlite")) as saver:
        final = await run_explorer(deps, new_state("shop", url, identity),
                                   checkpointer=saver, thread_id="shop")
    # state=None later (same file, same thread_id) continues from the last saved node.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from webmcp_forge_explorer.graph import GRAPH_RECURSION_LIMIT, build_graph
from webmcp_forge_explorer.paths import norm_path
from webmcp_forge_explorer.nodes import Deps, empty_segment
from webmcp_forge_explorer.redact import display_url
from webmcp_forge_explorer.state import ExplorerState


@asynccontextmanager
async def make_checkpointer(path: Path):
    """The async SQLite saver for `path`; the folder is created, the connection closed on exit."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(path)) as conn:
        saver = AsyncSqliteSaver(conn)
        await saver.setup()
        yield saver


async def run_explorer(deps: Deps, state: ExplorerState | None, *, checkpointer,
                       thread_id: str,
                       recursion_limit: int = GRAPH_RECURSION_LIMIT) -> ExplorerState:
    """Run the graph; `state=None` continues from the saved checkpoint of `thread_id`.

    The config's recursion_limit wins over the graph's own one, so the default is the graph's
    limit (a task takes three steps; the budgets and task caps end a run long before)."""
    graph = build_graph(deps, checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": recursion_limit}
    return await graph.ainvoke(state, config=config)


RUN_FILE = "explorer-run.json"


class ResumeMismatch(Exception):
    """The saved run was made for another site, URL, model, login choice, --never-send paths or
    --rule options (or there is none)."""


def seed_hash(seed: dict | None) -> str | None:
    """SHA-256 (hex) of a seed site map as JSON with sorted keys (spacing and key order do not
    matter), or None without a seed. The seed decides which forms the guard refuses."""
    if seed is None:
        return None
    text = json.dumps(seed, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _rescan_hash(experiments: tuple[dict, ...]) -> str | None:
    return seed_hash({"experiments": list(experiments)}) if experiments else None


def _paths(never_send) -> list[str]:
    """--never-send paths as the guard reads them (norm_path), sorted, each once."""
    return sorted({norm_path(str(p)) for p in never_send})


def url_hash(url: str) -> str:
    """SHA-256 (hex) of the exact URL: a resume must match it, but the URL is never saved."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def write_run_meta(out_dir: Path, *, site_id: str, target_url: str, model: str,
                   login: bool = False, never_send: tuple[str, ...] = (),
                   rules: tuple[str, ...] = (), seed: dict | None = None,
                   experiments: tuple[dict, ...] = ()) -> Path:
    """Write out_dir/explorer-run.json: what a resume must match. The folder is created.
    `login`: the run logged in (--login-user); never the account or the password.
    `never_send` (--never-send, saved as the guard reads them) and `rules` (--rule): a resume
    without them would explore with fewer stops, so it must give the same ones. `seed`: only its
    SHA-256 is saved (seed_hash), never the seed. `experiments` (--rescan, #375): only their SHA-256.

    The URL is saved only redacted (`display_url`: no user:password@, no query values) plus the
    SHA-256 of the exact URL (`target_url_sha256`), which `check_resume` compares."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / RUN_FILE
    tmp = out_dir / (RUN_FILE + ".tmp")   # write beside it, then swap: never a half-written file
    tmp.write_text(json.dumps({"site_id": site_id, "target_url": display_url(target_url),
                               "target_url_sha256": url_hash(target_url), "model": model,
                               "login": bool(login), "never_send": _paths(never_send),
                               "rules": list(rules), "seed_sha256": seed_hash(seed),
                               "rescan_sha256": _rescan_hash(experiments)},
                              indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def check_resume(out_dir: Path, *, site_id: str, target_url: str, model: str,
                 login: bool = False, never_send: tuple[str, ...] = (),
                 rules: tuple[str, ...] = (), seed: dict | None = None,
                 experiments: tuple[dict, ...] = ()) -> None:
    """Raise ResumeMismatch unless the saved run has this site_id, target_url (by its SHA-256),
    model, login (used or not; a saved run from before it was recorded counts as no login), and
    the same --never-send paths (order and spelling ignored, see guard.norm_path) and --rule
    options (order ignored), and the same seed (by seed_hash: the seed's tagged forms are refused
    in code); a saved run from before they were recorded counts as none.
    The message shows redacted URLs only."""
    out_dir = Path(out_dir)
    try:
        saved = json.loads((out_dir / RUN_FILE).read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        raise ResumeMismatch(f"no saved run in {out_dir}") from None
    for field, value in (("site_id", site_id), ("model", model)):
        if saved.get(field) != value:
            raise ResumeMismatch(f"cannot resume: {field} was {saved.get(field)!r} in the saved "
                                 f"run, now {value!r}")
    if bool(saved.get("login")) != bool(login):
        raise ResumeMismatch("cannot resume: the saved run " + (
            "logged in: add the same --login-url and --login-user" if saved.get("login")
            else "did not log in: drop --login-url and --login-user"))
    # The saved paths are already as the guard reads them: compared as they are, never read again
    saved_paths = sorted({str(p) for p in saved.get("never_send") or ()})
    now_paths = _paths(never_send)
    if saved_paths != now_paths:
        raise ResumeMismatch(f"cannot resume: --never-send was {', '.join(saved_paths) or 'none'} in "
                             f"the saved run, now: {', '.join(now_paths) or 'none'} (give the same "
                             "--never-send paths)")
    saved_seed, now_seed = saved.get("seed_sha256"), seed_hash(seed)
    if saved_seed != now_seed:
        raise ResumeMismatch("cannot resume: " + (
            "the saved run used a seed site map: add the same --seed" if now_seed is None
            else "the saved run used no seed site map: drop --seed" if saved_seed is None
            else "this --seed is not the seed of the saved run (compared by its SHA-256)"))
    if saved.get("rescan_sha256") != _rescan_hash(experiments):
        raise ResumeMismatch("cannot resume: the --rescan experiments are not the ones of the saved run "
                             "(give the same --rescan draft, or none)")
    if sorted(saved.get("rules") or ()) != sorted(rules):
        raise ResumeMismatch("cannot resume: the --rule options are not the ones of the saved run "
                             "(give the same --rule options)")
    if saved.get("target_url_sha256") != url_hash(target_url):
        raise ResumeMismatch(f"cannot resume: target_url was "
                             f"{display_url(str(saved.get('target_url')))!r} in the saved run, "
                             f"now {display_url(target_url)!r} (compared exactly, by its hash)")


async def resume_state(graph, thread_id: str) -> ExplorerState | None:
    """Get the saved run ready to continue; None when `thread_id` has no saved state, or only the
    state from before `plan` finished (no tasks: a crash in plan). Then the caller starts again.

    Tasks that were `running` (the crash hit them) go back to `open`; their flows (the recording
    died with the old Chrome) and their `outcome` are dropped. `current` is cleared and a new empty
    segment is added for the new recorder. A saved `stop_reason` is cleared, except a card-field
    stop (a safety stop stays; a saved flow with `stopped_by` "card field ..." counts too, so a
    crash between `check` and the next `pick` cannot lose it): budget stops are worked out again
    by `pick` from the current limits, so a larger --max-tokens works on resume. The time clock restarts (`started_at` is
    None; `pick` sets it); used tokens stay counted. The graph is moved to just after `check`, so
    the next node is `pick`. `graph` is the compiled graph (build_graph(deps, checkpointer)).
    """
    config = {"configurable": {"thread_id": thread_id}}
    snap = await graph.aget_state(config)
    if not snap.values or not snap.values.get("tasks"):
        # LangGraph saves the input before `plan` runs. `plan` always adds at least one task (the
        # default task is the fallback), so no tasks means planning never finished: nothing saved.
        return None
    saved = snap.values
    tasks = copy.deepcopy(saved.get("tasks") or [])
    reopened = set()
    for t in tasks:
        if t.get("status") == "running":
            t["status"] = "open"
            t.pop("outcome", None)
            reopened.add(t["id"])
    flows = [f for f in copy.deepcopy(saved.get("flows") or []) if f.get("task") not in reopened]
    budget = {**(saved.get("budget") or {}), "started_at": None}
    stop = saved.get("stop_reason")
    keep_stop = stop if isinstance(stop, str) and stop.startswith("card field") else None
    if keep_stop is None:   # check saved a card-field flow, then a crash came before pick
        keep_stop = next((f["stopped_by"] for f in saved.get("flows") or []
                          if isinstance(f.get("stopped_by"), str)
                          and f["stopped_by"].startswith("card field")), None)
    segments = copy.deepcopy(saved.get("segments") or [])
    segments.append(empty_segment())
    patch = {"tasks": tasks, "flows": flows, "current": None, "open_flow": None,
             "segments": segments, "budget": budget, "stop_reason": keep_stop}
    await graph.aupdate_state(config, patch, as_node="check")
    return {**copy.deepcopy(saved), **patch}
