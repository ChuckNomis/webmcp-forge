"""The check of a scan-result's `rescan_requests` (#56), shared by the agent's validator and the scanner.

Example:
    doc["rescan_requests"] = [{"id": "r1", "kind": "form", "target": {"form_id": "f12"},
                               "reason": "The branch select has no options.",
                               "evidence": [{"form_id": "f12"}, {"not_explored": 4}]}]
    doc["rescan_site_map_sha256"] = site_map_sha256(site_map)
    assert rescan_errors(doc, site_map) == []

Kind `explore` (#375) is an experiment for `webmcp-forge-explore --rescan`: the reason is its goal, the
target a page URL to start on ("apply the date filter" on /event-lobby). The scanner skips it.

The schema already checks the shape (closed objects, the five kinds, at most 10). This checks what
the schema cannot: the kind fits the target, every id and index is in that very site map, a page URL
is on the site map's own origin (scheme, host and port; no `//host`, backslash, credentials or
control character), and, with `check_hash`, that the list was made for this site map. Permission
(read or write scope) is not checked here: the scanner's runner does that.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urljoin, urlsplit

KINDS = ("page", "form", "probe_limits", "retry_rejected", "explore")
URL_KINDS = ("page", "explore")   # a target url; the others a form_id
WRITE_KINDS = ("probe_limits", "retry_rejected")
_BAD_URL_CHARS = re.compile(r"[\\\x00-\x20\x7f]")


def site_map_sha256(site_map: dict) -> str:
    """The hash of a site map (or a manifest, #485) as data (key order and spacing do not count)."""
    text = json.dumps(site_map, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    # surrogatepass: a lone surrogate (json.loads accepts an escaped one) hashes too; other text gives the same bytes
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _origin(url: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(url)
        port = parts.port if parts.port is not None else {"http": 80, "https": 443}.get(parts.scheme)
    except ValueError:
        return None
    if parts.username is not None or parts.password is not None or not parts.hostname:
        return None
    return parts.scheme, parts.hostname.lower(), port


def same_origin_url(url: str, target_url: str) -> str | None:
    """The absolute URL of `url` (a path like /rooms, or a full URL) when it is on `target_url`'s
    origin, else None."""
    if not url or _BAD_URL_CHARS.search(url) or url.startswith("//"):
        return None
    if not url.startswith("/") and not url.lower().startswith(("http://", "https://")):
        return None
    try:
        absolute = urljoin(target_url, url)
    except ValueError:  # http://[oops
        return None
    home = _origin(target_url)
    return absolute if home is not None and _origin(absolute) == home else None


def _page_keys(site_map: dict) -> set[str]:
    keys = set()
    for p in site_map["pages"]:
        keys.add(p["route_template"])
        try:
            keys.add(urlsplit(p["url"]).path or "/")
        except ValueError:  # a page URL that cannot be parsed names no page
            pass
    return keys


def rescan_errors(scan_result: dict, site_map: dict, check_hash: bool = True) -> list[str]:
    """Errors of `scan_result["rescan_requests"]` against `site_map`; [] when there are none."""
    items = scan_result.get("rescan_requests")
    if not items:
        return []
    errors: list[str] = []
    if check_hash:
        given = scan_result.get("rescan_site_map_sha256")
        if not given:
            errors.append("scan-result: rescan_site_map_sha256 is missing")
        elif given != site_map_sha256(site_map):
            errors.append("scan-result: rescan_site_map_sha256 does not match this site map "
                          "(the list was made for another scan)")
    forms = {f["id"] for f in site_map["forms"]}
    form_pages = {f["id"]: f["page_id"] for f in site_map["forms"]}
    page_urls = {p["id"]: p["url"] for p in site_map["pages"]}
    requests = {r["id"] for r in site_map["requests"]}
    pages = _page_keys(site_map)
    skipped = len(site_map["not_explored"])
    seen: set[str] = set()
    for item in items:
        head = f"scan-result: rescan {item.get('id')}"
        if item.get("id") in seen:
            errors.append(f"{head}: id used twice")
            continue
        seen.add(item.get("id"))
        target = item.get("target") or {}
        kind = item.get("kind")
        if kind in URL_KINDS:
            if "url" not in target:
                errors.append(f"{head}: kind {kind} needs a target url")
            elif same_origin_url(target["url"], site_map["scan"]["target_url"]) is None:
                errors.append(f"{head}: url {target['url']!r} is not a path on {site_map['scan']['target_url']}")
        elif kind in KINDS:
            if "form_id" not in target:
                errors.append(f"{head}: kind {kind} needs a target form_id")
            elif target["form_id"] not in forms:
                errors.append(f"{head}: form {target['form_id']} is not in the site map")
            elif same_origin_url(page_urls.get(form_pages[target["form_id"]], ""),
                                 site_map["scan"]["target_url"]) is None:
                # The scanner loads the form's page: it must be on the scan's own site too.
                errors.append(f"{head}: form {target['form_id']} is not on a page of {site_map['scan']['target_url']}")
        for ev in item.get("evidence") or []:
            if "form_id" in ev and ev["form_id"] not in forms:
                errors.append(f"{head}: evidence form {ev['form_id']} is not in the site map")
            if "request_id" in ev and ev["request_id"] not in requests:
                errors.append(f"{head}: evidence request {ev['request_id']} is not in the site map")
            if "page" in ev and ev["page"] not in pages:
                errors.append(f"{head}: evidence page {ev['page']} is not in the site map")
            if "not_explored" in ev and not (isinstance(ev["not_explored"], int) and 0 <= ev["not_explored"] < skipped):
                errors.append(f"{head}: evidence not_explored {ev['not_explored']} is not in the site map "
                              f"(it has {skipped})")
    return errors
