"""Build `run.html`, `run.json` and the index of every run. Writes only inside the run folder and its out root."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from webmcp_forge_run import layout
from webmcp_forge_run.code_version import describe
from webmcp_forge_run.collect import InputError, check_names, refresh_run_json
from webmcp_forge_run.model import build_view
from webmcp_forge_run.page import render_index, render_run


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def build_page(run_dir: Path) -> Path:
    """Build `run.html` (and `index.html` of the out root) from what is in `run_dir`. Returns the path of `run.html`."""
    if not run_dir.is_dir():
        raise InputError(f"{run_dir} is not a folder")
    old, _ = layout.read_json(run_dir / "run.json")
    if not (isinstance(old, dict) and old.get("kind") in ("webmcp-forge.run", "webmcp.run")):
        raise InputError(f"{run_dir} has no run.json: make the folder with `webmcp-forge-run new` or `webmcp-forge-run collect` first")
    site_id = old.get("site_id") if isinstance(old.get("site_id"), str) else run_dir.resolve().parent.name
    run_name = run_dir.resolve().name
    check_names(site_id, run_name)
    doc = refresh_run_json(run_dir, site_id, run_name)
    view = build_view(run_dir, site_id, run_name, display=run_dir.as_posix())
    doc["summary"] = view["line"]
    view["code"] = {"text": describe(doc["code_version"]), "status": doc["code_version"]["status"],
                    "mixed": len({h.get("commit") for h in doc["code_history"]}) > 1}
    (run_dir / "run.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    page = run_dir / "run.html"
    page.write_text(render_run(view, generated_at=_stamp()), encoding="utf-8")
    build_index(run_dir.resolve().parent.parent)
    return page


def build_index(out_root: Path) -> Path:
    """Rewrite `<out_root>/index.html`: every run that has a `run.json`, newest first."""
    runs = []
    for run_json in sorted(out_root.glob("*/*/run.json")):
        data, _ = layout.read_json(run_json)
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) for k in ("site_id", "run_name")):
            continue
        if run_json.parent.name != data["run_name"] or run_json.parent.parent.name != data["site_id"]:
            continue                                # a folder that was renamed by hand: its links would be wrong
        runs.append({"site_id": data["site_id"], "run_name": data["run_name"], "updated": str(data.get("updated") or data.get("created") or ""),
                     "line": str(data.get("summary") or "(page not built yet)"),
                     "code": describe(data["code_version"]) if isinstance(data.get("code_version"), dict) else ""})
    runs.sort(key=lambda r: (r["updated"], r["site_id"], r["run_name"]), reverse=True)
    path = out_root / "index.html"
    path.write_text(render_index(runs, generated_at=_stamp()), encoding="utf-8")
    return path
