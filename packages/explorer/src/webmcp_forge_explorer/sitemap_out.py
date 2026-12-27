"""Turns what the recorder saw into a site map (or adds it to a scanner's site map).

Example:
    doc = build_site_map(seed_or_None, rec.steps(), flows, rec.requests(),
                         {"site_id": "ticketshop", "target_url": "https://tickets.example.com/",
                          "pages": rec.pages(), "model": "...", "limits": {...},
                          "permission": record_or_None, "stop_reason": "task finished"})
    assert validate_doc("site-map", doc) == []

The recorder numbers its own pages (p1..), requests (r1..) and steps (s1..) from 1, so they can
collide with a seed's ids. Rule: nothing of the seed is changed except that a re-used seed page's
`request_ids` gets the explorer's requests on that page appended; every id the explorer made gets
a new number that continues after the highest number the base already has (steps and flows too).
A recorder page whose URL (no #fragment) is already in the base re-uses that page's id; else a
page on the same site (scheme, host, port) with the same route template re-uses that page's id
(one page per route, like the scanner: /login?next=x joins /login, /docs/7-api-keys joins
/docs/1-getting-started); any other becomes a new page. Each explorer request is listed on the page it happened on: a `page_load:pN`
request on pN, a `step:sN` request on that step's page.

Every URL the caller hands in (target_url, the permission's site, pages, navigated_to, request
URLs) goes through redact_url (no user:password@, no token-like path segments, no secret query). Every reference is renumbered together: a request's `triggered_by`
(`step:sN`, `page_load:pN`), a step's `request_ids` and `page_id`, a flow's `steps`,
`request_ids`, `start_page` and its tool's `inputs` and `fixed`. `form:`/`action:` triggers refer
to the seed and are left alone.
"""
from __future__ import annotations

import copy
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from webmcp_forge_schema.templating import path_template

from .guard import same_site
from .redact import redact_url

EXPLORER_VERSION = "webmcp-forge-explorer 0.1.0"


def _top(items: list[dict], prefix: str) -> int:
    nums = [int(m.group(1)) for i in items if (m := re.fullmatch(prefix + r"(\d+)", str(i.get("id", ""))))]
    return max(nums, default=0)


def _no_fragment(url: str) -> str:
    return url.split("#", 1)[0]


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _route_key(url: str, route_template: str | None = None) -> tuple[str, str]:
    """(scheme://host:port, route template): pages with the same key are one page.

    The port is the effective one (https://x and https://x:443 are one site). A hidden token
    ({token}, from redact_url) counts as {id}: the scanner templates the raw URL
    (/docs/<uuid> -> /docs/{id}), the recorder hands in the redacted one (/docs/{token})."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    try:
        port = parts.port or _DEFAULT_PORTS.get(scheme)
    except ValueError:   # a port that is not a number
        port = None
    origin = f"{scheme}://{(parts.hostname or '').lower()}:{port}"
    return origin, (route_template or path_template(url)).replace("{token}", "{id}")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_base(meta: dict) -> dict:
    missing = [k for k in ("site_id", "target_url") if not meta.get(k)]
    if missing:
        raise ValueError("a new site map needs " + " and ".join(f"explorer_meta[{k!r}]" for k in missing))
    now = _now()
    return {
        "kind": "webmcp-forge.site_map", "schema_version": "1",
        "scan": {
            "site_id": meta["site_id"], "target_url": redact_url(meta["target_url"]),
            "started_at": meta.get("started_at", now), "finished_at": meta.get("finished_at", now),
            "scanner_version": meta.get("scanner_version", EXPLORER_VERSION),
            # No crawl happened; the explorer may write, so allow_mutations is true.
            "limits": {"max_pages": 1, "max_depth": 0, "max_actions_per_page": 0, "allow_mutations": True},
        },
        "pages": [], "forms": [], "actions": [], "requests": [], "bundle_endpoints": [], "not_explored": [],
    }


KEPT_PERMISSION = ("site", "approved_by", "date", "scope", "never_touch", "read_posts", "main_jobs", "site_kinds")


def build_site_map(base: dict | None, steps: list[dict], flows: list[dict],
                   requests: list[dict], explorer_meta: dict) -> dict:
    """Return a new site map: `base` (not changed) plus the explorer's pages, steps, requests and flows.

    explorer_meta: `site_id` and `target_url` (needed when base is None; with a base they replace
    the base's); `pages` (the
    recorder's [{"id","url"}]); `logged_in` (sets scan.options.login); `model`, `limits`, `permission`, `stop_reason` (copied into
    `scan.explorer`); optional `started_at`, `finished_at` (with a base they replace the base's scan times; default now), `scanner_version`.

    Raises ValueError when the base is from another site than explorer_meta's target_url
    (guard.same_site): its pages and forms would be rebound to the explorer's site.
    """
    if base is not None and explorer_meta.get("target_url"):
        seed_url = str((base.get("scan") or {}).get("target_url") or "")
        if not same_site(explorer_meta["target_url"], seed_url):
            raise ValueError(f"the seed site map is from {redact_url(seed_url)!r}, not from the "
                             f"explored site {redact_url(explorer_meta['target_url'])!r}")
    doc = copy.deepcopy(base) if base is not None else _new_base(explorer_meta)
    steps, flows, requests = copy.deepcopy(steps), copy.deepcopy(flows), copy.deepcopy(requests)

    # page ids: re-use a page with the same URL, else one on the same site with the same route
    # (/login?next=x is /login, /docs/7-api-keys is /docs/{id}-{slug}), else a new one after the
    # base's highest. The first page of a route keeps its URL.
    by_url = {_no_fragment(p["url"]): p["id"] for p in doc["pages"]}
    by_route: dict[tuple[str, str], str] = {}
    for p in doc["pages"]:
        # The page's own route, and the route of its URL as the recorder would hand it in.
        for key in (_route_key(p["url"], p.get("route_template")), _route_key(redact_url(p["url"]))):
            by_route.setdefault(key, p["id"])
    next_p = _top(doc["pages"], "p")
    page_map: dict[str, str] = {}
    new_pages: list[dict] = []
    for page in explorer_meta.get("pages", []):
        full = redact_url(page["url"])
        url = _no_fragment(full)
        route = _route_key(full)
        if url not in by_url and route in by_route:
            by_url[url] = by_route[route]
            folded = next((p for p in new_pages if p["id"] == by_url[url]), None)
            if folded is not None and "frame_policy" in page and "frame_policy" not in folded:
                # an explorer page folded into another unchecked one: keep the checked answer (#278)
                folded.update({k: page[k] for k in ("frame_policy", "status") if k in page})
        if url not in by_url:
            next_p += 1
            by_url[url] = by_route[route] = f"p{next_p}"
            new_pages.append({
                "id": by_url[url], "url": full, "route_template": path_template(full),
                "title": "", "headings": [], "text_excerpt": "", "links": [],
                "form_ids": [], "action_ids": [], "request_ids": [],
                **{k: page[k] for k in ("frame_policy", "status") if k in page},  # #278
            })
        page_map[page["id"]] = by_url[url]

    r_off, s_off, fl_off = _top(doc["requests"], "r"), _top(doc.get("steps", []), "s"), _top(doc.get("flows", []), "fl")
    req_map = {r["id"]: f"r{r_off + n}" for n, r in enumerate(requests, 1)}
    step_map = {s["id"]: f"s{s_off + n}" for n, s in enumerate(steps, 1)}

    def page_id(pid):
        return page_map.get(pid, pid)

    def trigger(value: str) -> str:
        kind, _, ident = value.partition(":")
        if kind == "step":
            return f"step:{step_map.get(ident, ident)}"
        if kind == "page_load":
            return f"page_load:{page_id(ident)}"
        return value

    for r in requests:
        r["id"] = req_map[r["id"]]
        r["triggered_by"] = trigger(r.get("triggered_by", ""))
        if isinstance(r.get("url"), str):
            r["url"] = redact_url(r["url"])
    for s in steps:
        s["id"] = step_map[s["id"]]
        s["page_id"] = page_id(s["page_id"]) if s.get("page_id") else None
        s["request_ids"] = [req_map.get(i, i) for i in s["request_ids"]]
        if s.get("navigated_to"):
            s["navigated_to"] = redact_url(s["navigated_to"])
    for n, f in enumerate(flows, 1):
        f["id"] = f"fl{fl_off + n}"
        f["steps"] = [step_map.get(i, i) for i in f["steps"]]
        f["request_ids"] = [req_map.get(i, i) for i in f["request_ids"]]
        if f.get("start_page"):
            f["start_page"] = page_id(f["start_page"])
        tool = f.get("tool")
        if tool:
            tool["inputs"] = {k: step_map.get(v, v) if isinstance(v, str) else v
                              for k, v in tool.get("inputs", {}).items()}
            tool["fixed"] = [step_map.get(i, i) for i in tool.get("fixed", [])]

    # Index each request on the page it happened on (new pages and re-used seed pages alike).
    doc["pages"] += new_pages
    pages_by_id = {p["id"]: p for p in doc["pages"]}
    step_page = {s["id"]: s.get("page_id") for s in steps}
    for r in requests:
        kind, _, ident = r["triggered_by"].partition(":")
        pid = ident if kind == "page_load" else step_page.get(ident) if kind == "step" else None
        page = pages_by_id.get(pid)
        if page is not None and r["id"] not in page["request_ids"]:
            page["request_ids"].append(r["id"])
    doc["requests"] += requests
    if steps or "steps" in doc:
        doc["steps"] = doc.get("steps", []) + steps
    if flows or "flows" in doc:
        doc["flows"] = doc.get("flows", []) + flows

    permission = explorer_meta.get("permission")
    if isinstance(permission, dict):   # never copy the whole record (contact is private)
        permission = copy.deepcopy({k: permission[k] for k in KEPT_PERMISSION if k in permission})
    if isinstance(permission, dict) and isinstance(permission.get("site"), str):
        permission["site"] = redact_url(permission["site"])
    doc["scan"]["explorer"] = {
        "model": explorer_meta.get("model"), "limits": copy.deepcopy(explorer_meta.get("limits") or {}),
        "permission": permission, "stop_reason": explorer_meta.get("stop_reason"),
        **({"code": dict(explorer_meta["code"])} if explorer_meta.get("code") else {}),     # #341: which checkout explored
    }
    if explorer_meta.get("logged_in"):
        # The explorer logged in (--login-user): traps that say when {"login": true} apply.
        doc["scan"]["options"] = {**doc["scan"].get("options", {}), "login": True}
    if base is not None:
        # The merged map describes the explorer's visit: the seed's own times (hours older) would
        # say the scan began before the site was reset. The schema does not allow extra keys in
        # scan.explorer, so the seed's times are not kept.
        now = _now()
        doc["scan"]["started_at"] = explorer_meta.get("started_at") or now
        doc["scan"]["finished_at"] = explorer_meta.get("finished_at") or now
        # Likewise the run's own name and start URL (--site-id, the URL argument): the
        # webmcp-forge-draft writes its draft under scan.site_id. The seed's crawl fields
        # (limits, options, scanner_version) still describe the seed's part and stay.
        if explorer_meta.get("site_id"):
            doc["scan"]["site_id"] = explorer_meta["site_id"]
        if explorer_meta.get("target_url"):
            doc["scan"]["target_url"] = redact_url(explorer_meta["target_url"])
    return doc
