"""Assemble and write the webmcp-forge.site_map document."""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.code_stamp import code_stamp

from . import __version__
from .crawler import CrawlOptions, CrawlResult
from .repeats import collapse_repeated_forms


_SITE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def merge_csrf_sources(sightings: list[dict]) -> list[dict]:
    """One `csrf_sources` entry per (from, name), with the ids of every page it was seen on.

    Order follows first sighting, so the output is stable for the same crawl.
    """
    merged: dict[tuple[str, str], dict] = {}
    for s in sightings:
        entry = merged.setdefault((s["from"], s["name"]),
                                  {"from": s["from"], "name": s["name"], "page_ids": []})
        if s["page_id"] not in entry["page_ids"]:
            entry["page_ids"].append(s["page_id"])
    return list(merged.values())


# #369: full records kept for each read (host, path template, status, answer keys); a later read is a
# short repeat.
FULL_SAMPLES = 3
# The same rule as `_sample_keys` in the agent's validate/api.py: strings are read left to right, so a
# `"x:` inside a value cannot start a false key. Keep the two the same.
_JSON_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"(\s*:)?')


def _answer_keys(sample: str | None) -> frozenset[str]:
    """The JSON keys of a response sample (a sample cut at 2000 characters does not parse: its keys
    are read as text). The agent's validator reads these keys (a `comments` key needs the untrusted
    content hint), so an answer with other keys is never shortened."""
    try:
        data, keys = json.loads(sample or "null"), set()
    except ValueError:
        return frozenset(m[1] for m in _JSON_STRING.finditer(sample or "") if m[2])
    stack = [data]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            keys.update(v)
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
    return frozenset(keys)


def slim_repeated_reads(requests: list[dict]) -> None:
    """Shorten, in place, each page load's GET after the first FULL_SAMPLES with the same host, path
    template, status and answer keys: no headers, samples or schema, and `sample_of` names the first
    full record. Its id, URL, query, status and `triggered_by` stay, so every list of ids stays true.
    A write, a click's or a form submit's read and a request that was not sent are always kept whole.
    A record already shortened is left as it is (a rescan merge runs it again)."""
    first: dict[tuple, str] = {}
    count: Counter = Counter()
    for r in requests:
        if (r["method"] != "GET" or not r["triggered_by"].startswith("page_load:") or r.get("not_sent")
                or r.get("sample_of")):
            continue
        key = (urlsplit(r["url"]).netloc.lower(), r["path_template"], r["status"],
               _answer_keys(r["response_sample"]))
        count[key] += 1
        first.setdefault(key, r["id"])
        if count[key] > FULL_SAMPLES:
            r.update(request_headers={}, request_body_sample=None, response_sample=None,
                     inferred_schema={"request": None, "response": None}, sample_of=first[key])


def build_site_map(result: CrawlResult, *, site_id: str, target_url: str, opts: CrawlOptions,
                   started_at: datetime, finished_at: datetime) -> dict:
    doc = {
        "kind": "webmcp-forge.site_map",
        "schema_version": "1",
        "scan": {
            "site_id": site_id,
            "target_url": target_url,
            "started_at": _iso(started_at),
            "finished_at": _iso(finished_at),
            "scanner_version": __version__,
            "code": code_stamp(),                 # which checkout made it (#341)
            "limits": {
                "max_pages": opts.max_pages,
                "max_depth": opts.max_depth,
                "max_actions_per_page": opts.max_actions_per_page,
                "allow_mutations": opts.allow_mutations,
            },
            "options": {
                "probe_limits": opts.probe_limits,
                "dry_run_irreversible": opts.dry_run_irreversible,
                "dry_press": opts.dry_press,
                "dry_auth": opts.dry_auth,
                "fill_dependent": opts.fill_dependent,
                "retry_rejected": opts.retry_rejected,
                "login": opts.login is not None,  # only that a login was used, never who or how
            },
        },
        "pages": result.pages,
        "forms": result.forms,
        "actions": result.actions,
        "requests": result.requests,
        "bundle_endpoints": result.bundle_endpoints,
        "bundle_routes": result.bundle_routes,
        "bundle_templates": result.bundle_templates,
        **({"site_tools": result.site_tools} if result.site_tools is not None else {}),
        "not_explored": result.not_explored,
        "csrf_sources": merge_csrf_sources(result.csrf_sightings),
        "auth_facts": result.auth_facts,
    }
    collapse_repeated_forms(doc)  # #246: one form per product-card grid
    slim_repeated_reads(doc["requests"])
    return doc


def write_site_map(site_map: dict, out_dir: Path) -> Path:
    errors = validate_doc("site-map", site_map)
    if errors:
        raise ValueError("site map failed schema validation:\n" + "\n".join(errors))
    site_id = site_map["scan"]["site_id"]
    if not _SITE_ID.fullmatch(site_id):
        raise ValueError(f"invalid site_id {site_id!r}: must match ^[a-z0-9][a-z0-9-]{{0,62}}$")
    path = Path(out_dir) / site_id / "site-map.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(site_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
