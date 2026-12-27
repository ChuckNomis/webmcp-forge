"""Merge the data of several runs (the first run, then each resume) into one.

Each run has its own recorder, and every recorder numbers from 1 (s1, r1, p1, fl1), so the ids of
two runs collide. A segment is one run's data:

    {"pages": [{"id": "p1", "url": ...}], "steps": [...], "requests": [...], "flows": [...]}

Example: run 1 has s1, s2 and run 2 has s1. merge_segments([run1, run2]) gives s1, s2, s3: run 2's
ids move up by the highest number run 1 used (an offset per id kind: s, r, p, fl). Pages are
merged by URL (without #fragment): a page run 2 saw again keeps run 1's id. Every reference moves
along: a step's `page_id` and `request_ids`, a request's `triggered_by` (`step:sN`,
`page_load:pN`), a flow's `steps`, `request_ids`, `start_page` and its tool's `inputs` and
`fixed`. One segment comes back unchanged.
"""
from __future__ import annotations

import copy
import re

_NUM = re.compile(r"^([a-z]+)(\d+)$")


def _num(ident: str, prefix: str) -> int | None:
    m = _NUM.match(str(ident))
    return int(m.group(2)) if m and m.group(1) == prefix else None


def _top(ids, prefix: str) -> int:
    return max((n for i in ids if (n := _num(i, prefix)) is not None), default=0)


def _shift(ident, prefix: str, off: int):
    n = _num(ident, prefix) if isinstance(ident, str) else None
    return f"{prefix}{n + off}" if n is not None else ident


def _no_fragment(url: str) -> str:
    return url.split("#", 1)[0]


def merge_segments(segments: list[dict]) -> dict:
    out = {"pages": [], "steps": [], "requests": [], "flows": []}
    by_url: dict[str, str] = {}
    for seg in segments:
        seg = copy.deepcopy(seg)
        s_off = _top((s["id"] for s in out["steps"]), "s")
        r_off = _top((r["id"] for r in out["requests"]), "r")
        fl_off = _top((f["id"] for f in out["flows"]), "fl")
        p_off = _top((p["id"] for p in out["pages"]), "p")

        page_map: dict[str, str] = {}
        for page in seg.get("pages", []):
            url = _no_fragment(page["url"])
            if url in by_url:
                page_map[page["id"]] = by_url[url]
                if "frame_policy" in page:  # #278: a later visit's document answer is the newest
                    old = next(p for p in out["pages"] if p["id"] == by_url[url])
                    old.update({k: page[k] for k in ("frame_policy", "status") if k in page})
                continue
            new_id = _shift(page["id"], "p", p_off)
            page_map[page["id"]] = by_url[url] = new_id
            out["pages"].append({**page, "id": new_id})

        def page_id(pid):
            return page_map.get(pid, _shift(pid, "p", p_off)) if pid else pid

        def step_id(sid):
            return _shift(sid, "s", s_off)

        def req_id(rid):
            return _shift(rid, "r", r_off)

        for s in seg.get("steps", []):
            s["id"] = step_id(s["id"])
            s["page_id"] = page_id(s.get("page_id"))
            s["request_ids"] = [req_id(i) for i in s.get("request_ids", [])]
            out["steps"].append(s)
        for r in seg.get("requests", []):
            r["id"] = req_id(r["id"])
            kind, _, ident = str(r.get("triggered_by", "")).partition(":")
            if kind == "step":
                r["triggered_by"] = f"step:{step_id(ident)}"
            elif kind == "page_load":
                r["triggered_by"] = f"page_load:{page_id(ident)}"
            out["requests"].append(r)
        for f in seg.get("flows", []):
            f["id"] = _shift(f["id"], "fl", fl_off)
            f["steps"] = [step_id(i) for i in f.get("steps", [])]
            f["request_ids"] = [req_id(i) for i in f.get("request_ids", [])]
            f["start_page"] = page_id(f.get("start_page"))
            tool = f.get("tool")
            if tool:
                tool["inputs"] = {k: step_id(v) for k, v in (tool.get("inputs") or {}).items()}
                tool["fixed"] = [step_id(i) for i in tool.get("fixed") or []]
            out["flows"].append(f)
    return out
