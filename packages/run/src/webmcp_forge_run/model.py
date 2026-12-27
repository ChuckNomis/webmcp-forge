"""What the run page shows, as plain data: one box per stage and one row per tool. No HTML here.

Every number and sentence comes from a file in the run folder. Nothing is guessed: a stage that has no file is
"missing" and gets the command that makes it. The review flags come from the publisher (`load_draft`), not from
a second copy of its rules.
"""
from __future__ import annotations

import shutil
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote as url_quote

from webmcp_forge_publish.review import DraftReview, ToolReview, load_draft

from webmcp_forge_run import layout

STAGES = ("scan", "draft", "review", "published", "try")
EVIDENCE_KINDS = (("page", "page_ids", "pages"), ("form", "form_ids", "forms"),
                  ("action", "action_ids", "actions"), ("request", "request_ids", "requests"))
TRY_ORDER = {"error": 3, "skipped": 2, "ok": 1}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _int(value: Any, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _short(value: Any, n: int = 160) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _stage(present: bool, **extra: Any) -> dict[str, Any]:
    return {"present": present, "summary": "", "command": None, "error": None, **extra}


# ---- one stage at a time ----

def _stamps(*parts: tuple[str, Any]) -> list[dict[str, Any]]:
    """The code stamps the stage tools wrote into their own output (#341): `{by, commit, dirty}`, only the ones there."""
    out = []
    for by, stamp in parts:
        if isinstance(stamp, dict):
            commit = stamp.get("commit")
            dirty = stamp.get("dirty")
            out.append({"by": by, "commit": commit if isinstance(commit, str) and commit else None,
                        "dirty": dirty if isinstance(dirty, bool) else None})      # None: not known (git status failed)
    return out


def stamp_text(c: dict[str, Any]) -> str:
    """One stamp in words: `aaaaaaa (explorer, tracked files changed)`, `unknown (agent)`."""
    state = "" if not c["commit"] else ", tracked files changed" if c["dirty"] else ", changes unknown" if c["dirty"] is None else ""
    return f"{c['commit'][:7] if c['commit'] else 'unknown'} ({c['by']}{state})"


def _scan(files: layout.RunFiles, run: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    stage = _stage(files.site_map is not None)
    stage["command"] = (f"uv run webmcp-forge-scan <site-url> --site-id {files.site_id} --out {layout.quote(run)}"
                        f"    (or webmcp-forge-explore <site-url> --site-id {files.site_id} --out {layout.quote(run)})")
    if files.site_map is None:
        return stage, None
    data, error = layout.read_json(files.site_map)
    if error or not isinstance(data, dict):
        stage.update(present=False, error=error or "not a JSON object", summary="unreadable")
        return stage, None
    counts = {k: len(_list(data.get(k))) for k in ("pages", "forms", "actions", "requests")}
    # The explorer's tasks that were planned but never ran (#333, #340): `detail` is the goal with the stop reason.
    # One line per task: a seed map's entries are kept by the explorer, so the same one can be there twice.
    not_run: list[dict[str, str]] = []
    for entry in _list(data.get("not_explored")):
        if isinstance(entry, dict) and entry.get("reason") == "task_not_run":
            task = {"goal": _short(entry.get("detail") or "(no goal recorded)", 300), "target": _short(entry.get("target") or "", 300)}
            if task not in not_run:
                not_run.append(task)
    # an explorer run that stopped before its first step has no steps or flows, but its meta and its unrun tasks say who made it
    explored = _list(data.get("steps")) or _list(data.get("flows")) or _dict(data.get("scan")).get("explorer") or not_run
    by = "explorer" if explored else "scanner"
    text = f"{by}: " + ", ".join(plural(counts[k], k[:-1]) for k in counts)
    if by == "explorer":
        text += f", {plural(len(_list(data.get('steps'))), 'step')}, {plural(len(_list(data.get('flows'))), 'flow')}"
    stage["by"], stage["counts"], stage["summary"], stage["not_run"] = by, counts, text, not_run
    scan = _dict(data.get("scan"))
    stage["code"] = _stamps(("scanner", scan.get("code")), ("explorer", _dict(scan.get("explorer")).get("code")))
    if files.scanner_map is not None:
        other, err = layout.read_json(files.scanner_map)
        if err or not isinstance(other, dict):
            stage["extra"] = f"scanner map not readable ({err or 'not a JSON object'})"
        else:
            stage["extra"] = "merged with a scanner map: " + ", ".join(plural(len(_list(other.get(k))), k[:-1]) for k in counts)
    return stage, data


def _review_of(files: layout.RunFiles) -> DraftReview | None:
    """The publisher's own review of the draft. It reads `site-map.json` next to the draft, so copy it there if needed."""
    if files.draft is None:
        return None
    if files.site_map is None or (files.site_map.parent == files.draft.parent and files.site_map.name == "site-map.json"):
        return load_draft(files.draft, "draft")
    with tempfile.TemporaryDirectory(prefix="webmcp-forge-run-") as tmp:
        folder = Path(tmp)
        shutil.copyfile(files.draft, folder / "scan-result.json")
        shutil.copyfile(files.site_map, folder / "site-map.json")
        if files.original is not None:
            shutil.copyfile(files.original, folder / "scan-result.original.json")
        return load_draft(folder / "scan-result.json", "draft")


def _draft_and_review(files: layout.RunFiles, run: str) -> tuple[dict[str, Any], dict[str, Any], DraftReview | None]:
    draft = _stage(files.draft is not None)
    site_map = layout.quote(files.rel(files.site_map)) if files.site_map else "<site-map.json>"
    site_map_arg = layout.quote(f"{run}/{files.rel(files.site_map)}") if files.site_map else "<site-map.json>"
    draft["command"] = f"uv run webmcp-forge-draft {site_map_arg} --out {layout.quote(run)}"
    review = _stage(files.review is not None, href=f"{layout.REVIEW}" if files.review else None)
    draft_arg = layout.quote(f"{run}/{files.rel(files.draft)}") if files.draft else f"{layout.quote(run)}/{layout.DRAFT}"
    review["command"] = f"uv run webmcp-forge-publish review {draft_arg} --out {layout.quote(run + '/' + layout.REVIEW)}"
    review["needs_site_map_beside"] = files.draft is not None and not (files.site_map and files.site_map.parent == files.draft.parent)
    if files.draft is None:
        return draft, review, None
    result = _review_of(files)
    if result is None or result.read_error:
        error = result.read_error if result else "unreadable"
        draft.update(present=False, error=error, summary=f"cannot read the draft ({error})")
        return draft, review, None
    kinds = Counter(str(_dict(_dict(t.tool).get("action")).get("type") or "no action") for t in result.tools)
    all_notes = len([n for n in _list(_dict(result.result).get("review_notes")) if isinstance(n, str)])
    draft["code"] = _stamps(("drafter", _dict(_dict(result.result).get("scan")).get("code")))
    draft["counts"] = {"tools": len(result.tools), "kinds": dict(kinds), "tools_with_notes": sum(1 for t in result.tools if t.notes),
                       "review_notes": all_notes}
    draft["summary"] = (plural(len(result.tools), "tool") + (" (" + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())) + ")" if kinds else "")
                        + f"; {plural(all_notes, 'review note')}" + (f", {sum(1 for t in result.tools if t.notes)} naming a tool" if all_notes else ""))
    flags: Counter[str] = Counter(f for t in result.tools for f in t.flags)
    check = sum(1 for t in result.tools if t.must_check)
    review["counts"] = {"to_check": check, "problem": flags["problem"], "asks": flags["asks"], "writes": flags["writes"], "read": flags["read"],
                        "refused": 1 if result.errors else 0}
    parts = [f"{check} of {plural(len(result.tools), 'tool')} to check"]
    parts += [f"{flags[c]} {label}" for c, label in (("problem", "publish would refuse"), ("asks", "ask the visitor"), ("writes", "change data"), ("read", "read only")) if flags[c]]
    review["summary"] = ", ".join(parts) + ("; publish would refuse the draft" if result.errors else "")
    if result.errors:
        review["errors"] = [x.strip() for x in result.errors[:5]]
    if not review["present"]:
        review["summary"] += " (worked out from the draft; review.html is not made yet)"
    return draft, review, result


def _published(files: layout.RunFiles, run: str, draft: DraftReview | None) -> tuple[dict[str, Any], set[str] | None]:
    stage = _stage(files.manifest is not None)
    draft_arg = layout.quote(f"{run}/{files.rel(files.draft)}") if files.draft else "<scan-result.json>"
    site_map = layout.quote(f"{run}/{files.rel(files.site_map)}") if files.site_map else "<site-map.json>"
    stage["command"] = (f"uv run webmcp-forge-publish publish {draft_arg} --site-map {site_map} "
                        f"--manifest-dir {layout.quote(run + '/manifest')} --approve")
    if files.manifest is None:
        return stage, None
    data, error = layout.read_json(files.manifest)
    if error or not isinstance(data, dict):
        stage.update(present=False, error=error or "not a JSON object", summary="unreadable")
        return stage, None
    names = {t["name"] for t in _list(data.get("tools")) if isinstance(t, dict) and isinstance(t.get("name"), str)}
    text = plural(len(_list(data.get("tools"))), "tool") + " in the manifest"
    if draft is not None:
        left_out = [t.name for t in draft.tools if t.name not in names]
        stage["not_published"] = left_out
        text += f"; {len(left_out)} in the draft but not in the manifest" + (f": {', '.join(left_out[:6])}" + (" …" if len(left_out) > 6 else "") if left_out else "")
    stage["count"], stage["summary"] = len(_list(data.get("tools"))), text
    return stage, names


def _tries(files: layout.RunFiles, run: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    stage = _stage(bool(files.tries))
    stage["command"] = (f"uv run webmcp-forge-try {files.site_id} --manifest {layout.quote(run + '/' + layout.manifest_rel(files.site_id))} "
                        f"--plan <plan.json> --site <site-url> --out {layout.quote(run + '/try/<name>')}")
    runs: list[dict[str, Any]] = []
    for folder in files.tries:
        data, error = layout.read_json(folder / "try.json")
        item: dict[str, Any] = {"name": folder.name, "dir": f"{layout.TRY_DIR}/{url_quote(folder.name)}", "error": None}
        if error or not isinstance(data, dict):
            item.update(error=error or "not a JSON object", started="", counts={}, cards={})
            runs.append(item)
            continue
        counts = _dict(data.get("counts"))
        item["started"] = str(data.get("started") or "")
        item["result"] = str(data.get("result") or "")
        item["counts"] = {k: _int(counts.get(k)) for k in ("planned", "ok", "failed", "skipped")}
        item["report"] = f"{item['dir']}/report.html" if (folder / "report.html").is_file() else None
        item["trace_command"] = (f"uv run playwright show-trace {layout.quote(run + '/try/' + folder.name + '/trace.zip')}"
                                 if (folder / "trace.zip").is_file() else None)
        cards: dict[str, list[dict[str, Any]]] = {}
        for card in _list(data.get("tools")):
            card = _dict(card)
            if card.get("kind") == "tool" and isinstance(card.get("title"), str):
                cards.setdefault(card["title"], []).append(card)
        item["cards"] = cards
        runs.append(item)
    runs.sort(key=lambda r: (r["started"], r["name"]), reverse=True)
    stage["runs"] = runs
    if runs:
        stage["summary"] = "; ".join(
            f"{r['name']}: " + (r["error"] or f"{r['counts']['ok']} ok / {r['counts']['failed']} failed" + (f" / {r['counts']['skipped']} skipped" if r["counts"]["skipped"] else ""))
            for r in runs[:3]) + (f"; {len(runs) - 3} older" if len(runs) > 3 else "")
    return stage, runs


# ---- one row per tool ----

def _evidence(tool: ToolReview | None, lookup: dict[str, dict[str, dict[str, Any]]], have_map: bool) -> dict[str, Any]:
    if tool is None:
        return {"state": "no_tool"}
    ev = tool.evidence
    if ev is None:
        return {"state": "none"}
    groups, missing = [], 0
    for kind, key, label in EVIDENCE_KINDS:
        items = []
        for item_id in _list(ev.get(key)):
            entry = lookup.get(kind, {}).get(item_id) if isinstance(item_id, str) else None
            found = entry is not None
            if not found and have_map:
                missing += 1
            items.append({"id": str(item_id), "found": found or not have_map, "text": _evidence_text(kind, _dict(entry))})
        groups.append({"label": label, "items": items})
    return {"state": "ok", "groups": groups, "missing": missing, "have_map": have_map,
            "confidence": ev.get("confidence") if isinstance(ev.get("confidence"), (int, float)) and not isinstance(ev.get("confidence"), bool) else None}


def _evidence_text(kind: str, entry: dict[str, Any]) -> str:
    if not entry:
        return ""
    if kind == "page":
        return str(entry.get("route_template") or entry.get("url") or "")
    if kind == "request":
        return f"{entry.get('method', '?')} {entry.get('path_template') or entry.get('url', '?')}"
    if kind == "form":
        return f"{str(entry.get('method') or entry.get('own_method') or '?').upper()} form {entry.get('selector', '?')} on {entry.get('page_id', '?')}"
    return str(entry.get("text") or entry.get("selector") or "")


def _try_cells(name: str, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for run in runs:
        cards = _list(run.get("cards", {}).get(name))
        if not cards:
            out.append({"run": run["name"], "status": "not_tried", "cards": []})
            continue
        status = max((str(c.get("status")) for c in cards), key=lambda s: TRY_ORDER.get(s, 3))
        out.append({"run": run["name"], "status": status, "dir": run["dir"], "has_report": bool(run.get("report")),
                    "cards": [{"index": c.get("index") if isinstance(c.get("index"), int) else None, "status": str(c.get("status")),
                               "answer": _short(c.get("answer", ""), 140)} for c in cards]})
    return out


def _break(row: dict[str, Any], flags: dict[str, bool]) -> tuple[str | None, str | None]:
    """The first stage where this tool's chain breaks, as (stage, sentence)."""
    if not row["in_draft"] and flags["have_draft"]:
        return "draft", "not in the draft" + (" (but in the manifest)" if row["published"] else " (but in the try)")
    ev = row["evidence"]
    if ev.get("state") == "none":
        return "scan", "the draft gives no evidence for it"
    if ev.get("missing"):
        return "scan", f"evidence points to {plural(ev['missing'], 'id')} that the site map does not have"
    if row["review"] and "problem" in row["review"]["flags"]:
        return "review", "publish would refuse it"
    newest = row["try"][0] if row["try"] else None
    if flags["have_manifest"] and row["in_draft"] and not row["published"]:
        return "published", "in the draft but not published"
    if newest and newest["status"] == "error":
        return "try", ("published, but failed in try" if row["published"] else "failed in try (and not published)")
    if newest and newest["status"] == "skipped":
        return "try", "skipped in try (the plan check)"
    if newest and newest["status"] == "not_tried" and flags["have_try"]:
        return "try", ("published, but not tried" if row["published"] else "not tried")
    return None, None


def _rows(draft: DraftReview | None, names: set[str] | None, runs: list[dict[str, Any]], have_map: bool) -> list[dict[str, Any]]:
    order: list[str] = list(dict.fromkeys(t.name for t in draft.tools)) if draft else []
    for extra in sorted(names or ()):
        if extra not in order:
            order.append(extra)
    tried: list[str] = []
    for run in runs:
        for name in run.get("cards", {}):
            if name not in order and name not in tried:
                tried.append(name)
    order += tried
    flags = {"have_draft": draft is not None, "have_manifest": names is not None, "have_try": bool(runs)}
    by_name: dict[str, ToolReview] = {}
    for t in (draft.tools if draft else []):
        by_name.setdefault(t.name, t)
    rows = []
    for name in order:
        tool = by_name.get(name)
        spec = _dict(tool.tool) if tool else {}
        action = _dict(spec.get("action"))
        row: dict[str, Any] = {
            "name": name, "in_draft": tool is not None,
            "evidence": _evidence(tool, draft.lookup if draft else {}, have_map),
            "draft": ({"kind": str(action.get("type") or "no action"), "description": _short(spec.get("description", ""), 200),
                       "consequential": spec.get("consequential") is True, "confidence": _dict(tool.evidence).get("confidence") if tool.evidence else None,
                       "notes": list(tool.notes)} if tool else None),
            "review": ({"flags": list(tool.flags), "must_check": tool.must_check, "errors": list(tool.errors)} if tool else None),
            "published": (name in names) if names is not None else None,
            "try": _try_cells(name, runs) if runs else [],
        }
        row["break_stage"], row["break_text"] = _break(row, flags)
        newest = row["try"][0]["status"] if row["try"] else None
        row["filters"] = [f for f, on in (("failed", newest == "error"), ("notpub", names is not None and row["published"] is False),
                                          ("review", bool(row["review"] and (row["review"]["must_check"]))),
                                          ("broken", row["break_stage"] is not None)) if on]
        rows.append(row)
    return rows


# ---- the whole run ----

def stage_line(view: dict[str, Any]) -> str:
    """The short line the index shows, for example `scan ok, draft 25 tools, published 25, try 16 ok / 9 failed`."""
    parts = []
    scan, draft, pub, tries = view["scan"], view["draft"], view["published"], view["try"]
    not_run = len(scan.get("not_run") or [])
    parts.append(("scan ok" + (f" ({plural(not_run, 'task')} not run)" if not_run else "")) if scan["present"] else "scan missing")
    parts.append(f"draft {plural(draft['counts']['tools'], 'tool')}" if draft["present"] and "counts" in draft else "draft missing")
    parts.append(f"published {pub['count']}" if pub["present"] and "count" in pub else "published missing")
    runs = tries.get("runs") or []
    if not runs:
        parts.append("try missing")
    else:
        c = runs[0]["counts"]
        parts.append(f"try {c.get('ok', 0)} ok / {c.get('failed', 0)} failed" if not runs[0]["error"] else "try unreadable")
    return ", ".join(parts)


def build_view(run_dir: Path, site_id: str, run_name: str, display: str | None = None) -> dict[str, Any]:
    """Everything the page needs. `display` is the run folder as the commands on the page should write it."""
    run = display or run_dir.as_posix()
    files = layout.find_files(run_dir, site_id)
    scan, site_map = _scan(files, run)
    draft_stage, review_stage, draft = _draft_and_review(files, run)
    published, names = _published(files, run, draft)
    try_stage, runs = _tries(files, run)
    notes = []
    if draft is not None and draft.site_id not in (site_id, "(no site id)"):
        notes.append(f"The draft says its site id is {draft.site_id}, but this run is {site_id}.")
    if site_map is not None and _dict(site_map.get("scan")).get("site_id") not in (None, site_id):
        notes.append(f"The site map says its site id is {_dict(site_map.get('scan')).get('site_id')}, but this run is {site_id}.")
    # #341: the stages compared with each other (not with the checkout that builds this page, which may have moved on)
    stamps = (scan.get("code") or []) + (draft_stage.get("code") or [])
    # the same code: the same commit with no changed tracked files; changed or unknown files count as other code
    stage_mixed = len({(c["commit"], c["dirty"]) for c in stamps}) > 1
    if stage_mixed:
        notes.append("Mixed code across stages: " + ", ".join(stamp_text(c) for c in stamps)
                     + ". The stages of this run did not all run from the same code.")
    view = {"site_id": site_id, "run_name": run_name, "run_dir": run, "scan": scan, "draft": draft_stage, "review": review_stage,
            "published": published, "try": try_stage, "notes": notes, "stage_mixed": stage_mixed,
            "rows": _rows(draft, names, runs, have_map=files.site_map is not None and site_map is not None)}
    view["line"] = stage_line(view)
    return view
