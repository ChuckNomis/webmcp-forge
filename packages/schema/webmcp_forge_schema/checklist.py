"""The default job checklist for each site kind (job-checklist.json, #428).

Example: job_checklist(["shop"]) -> the three jobs of every site, then the eight shop jobs, each
{"kind": "shop", "tool": "get_cart", "job": "read the cart"} (kind "all" for a job of every site).
job_checklist() (no kinds) gives every kind's jobs.
"""
from __future__ import annotations

import json
from pathlib import Path

SITE_KINDS = ("shop", "booking", "content")
_DATA = json.loads((Path(__file__).parent / "job-checklist.json").read_text("utf-8"))


def job_checklist(kinds: list[str] | None = None) -> list[dict[str, str]]:
    """The jobs of every site plus the jobs of `kinds` (all kinds when None), in file order."""
    return [job for kind in ("all", *SITE_KINDS) if kind == "all" or kinds is None or kind in kinds
            for job in ({"kind": kind, **j} for j in _DATA[kind])]
