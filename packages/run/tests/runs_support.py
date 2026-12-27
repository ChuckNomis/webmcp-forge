"""Helpers for the run tests: examples and fake try folders. No browser, no network."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from webmcp_forge_schema import EXAMPLES_DIR


def load_example(name: str):
    return json.loads((EXAMPLES_DIR / name).read_text("utf-8"))


def write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), "utf-8")
    return path


def card(index: int, title: str, status: str = "ok", answer: str = "ok: fine", kind: str = "tool") -> dict:
    return {"index": index, "total": 3, "title": title, "kind": kind, "status": status, "answer": answer, "page": "/", "cleanup": False}


def make_try(folder: Path, cards: list[dict], *, started: str = "2026-11-04T10:00:00+00:00", report: bool = True, trace: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    bad = sum(c["status"] == "error" for c in cards)
    write(folder / "try.json", {"site_id": "restful-booker-local", "started": started, "result": "failed" if bad else "ok",
                                "counts": {"planned": len(cards), "ok": len(cards) - bad, "failed": bad, "skipped": 0}, "tools": cards})
    if report:
        (folder / "report.html").write_text("<html>report</html>", "utf-8")
    if trace:
        (folder / "trace.zip").write_bytes(b"zip")
    return folder


