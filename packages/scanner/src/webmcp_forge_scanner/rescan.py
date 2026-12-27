"""Run a draft's rescan requests (#56) and merge what they find into the site map, in place.

Example:
    webmcp-forge-scan --rescan out/ticketshop/scan-result.json --only r1

The agent asked `{"id": "r1", "kind": "form", "target": {"form_id": "f12"}, ...}` because f12's
branch select had no options. This reads the list, checks it again (webmcp_forge_schema.rescan: closed
format, every id in this very site map, the page URL on the site's own origin, and the hash of the
site map the agent read), then loads f12's page and reads only that form with every write refused.
The new facts replace f12's old record, which keeps its id, so the next agent run sees the options
on f12. The run is logged in the site map's `rescans`.

The kind is mapped to scanner options here, never by the model:

    page            one page, only looked at (inspect_only: nothing submitted, every write refused)
    form            that form's page, only that form, its lists read (inspect_only, fill_dependent)
    probe_limits    that form only, sent once more with a short text (needs --allow-mutations and write scope)
    retry_rejected  that form only, one retry after a 400/422 (needs --allow-mutations and write scope)

A write kind without --allow-mutations, or on a host whose site record has no write scope, is
skipped and logged (`not_explored` reason `scope`); a target under a never_touch path is skipped as
`never_touch`. The scanner's own rules still hold (an irreversible or auth form is never sent).
"""
from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from webmcp_forge_schema.permission import LOCAL_HOSTS, is_never_touch
from webmcp_forge_schema.rescan import WRITE_KINDS, same_origin_url
from webmcp_forge_schema.templating import dedupe_key

from .crawler import CrawlOptions, CrawlResult, crawl, why_no_page

_ONE_PAGE = {"max_pages": 1, "max_depth": 0}


@dataclass
class Plan:
    item: dict[str, Any]
    url: str = ""
    opts: CrawlOptions = field(default_factory=CrawlOptions)
    target: str = ""  # shown in the log: the form id or the page path
    page_id: str | None = None  # a form kind: the page the form is on
    form: dict[str, Any] | None = None
    skip: tuple[str, str] | None = None  # (not_explored reason, why)


def plan(item: dict[str, Any], site_map: dict[str, Any], *, allow_mutations: bool,
         write_scope: bool, never_touch: tuple[str, ...] = ()) -> Plan:
    """What the scanner does for one request that passed the shared check."""
    kind = item["kind"]
    base = site_map["scan"]["target_url"]
    p = Plan(item)
    if kind == "page":
        p.url = same_origin_url(item["target"]["url"], base) or ""
        p.target = urlsplit(p.url).path or "/"
        p.opts = CrawlOptions(inspect_only=True, never_touch=never_touch, **_ONE_PAGE)
    else:
        p.form = next(f for f in site_map["forms"] if f["id"] == item["target"]["form_id"])
        page = next(pg for pg in site_map["pages"] if pg["id"] == p.form["page_id"])
        p.url, p.page_id, p.target = page["url"], page["id"], p.form["id"]
        common = {"only_form": p.form["selector"], "never_touch": never_touch, **_ONE_PAGE}
        if kind == "form":
            p.opts = CrawlOptions(inspect_only=True, fill_dependent=True, **common)
        elif kind == "probe_limits":
            p.opts = CrawlOptions(allow_mutations=True, probe_limits=True, **common)
        else:
            p.opts = CrawlOptions(allow_mutations=True, retry_rejected=True, **common)
    if is_never_touch(never_touch, p.url):
        p.skip = ("never_touch", f"{p.target} is under a never_touch path of the site record")
    elif kind in WRITE_KINDS and not (allow_mutations and write_scope):
        p.skip = ("scope", f"{kind} writes to the site: it needs --allow-mutations and a site record "
                           "with write scope (localhost needs none)")
    return p


def write_scope_of(record: dict[str, Any] | None, target_url: str) -> bool:
    """localhost needs no record; any other host needs one with scope write."""
    if record is None:
        return urlsplit(target_url).hostname in LOCAL_HOSTS
    return record.get("scope") == "write"


def _num(item_id: str) -> int:
    return int(item_id[1:]) if item_id[1:].isdigit() else 0


def _ids(values: Any, ids: dict[str, str]) -> Any:
    return [ids.get(v, v) for v in values] if isinstance(values, list) else values


def _remap_page(page: dict[str, Any], ids: dict[str, str]) -> dict[str, Any]:
    out = {**page, "id": ids[page["id"]]}
    for key in ("form_ids", "action_ids", "request_ids"):
        out[key] = _ids(page[key], ids)
    return out


def _remap_form(form: dict[str, Any], ids: dict[str, str]) -> dict[str, Any]:
    """Only the contract's reference fields: payloads (samples, schemas) are the site's data, never touched."""
    out = {**form, "id": ids[form["id"]], "page_id": ids.get(form["page_id"], form["page_id"])}
    if "submit_request_ids" in out:
        out["submit_request_ids"] = _ids(out["submit_request_ids"], ids)
    if isinstance(out.get("retry"), dict) and "request_ids" in out["retry"]:
        out["retry"] = {**out["retry"], "request_ids": _ids(out["retry"]["request_ids"], ids)}
    fields = []
    for f in form["fields"]:
        loaded = f.get("loaded_by_page")
        if isinstance(loaded, dict):
            loaded = {**loaded, "request_ids": _ids(loaded.get("request_ids"), ids)}
            if isinstance(loaded.get("more"), list):
                loaded["more"] = [{**m, "request_ids": _ids(m.get("request_ids"), ids)} if isinstance(m, dict) else m
                                  for m in loaded["more"]]
            f = {**f, "loaded_by_page": loaded}
        fields.append(f)
    out["fields"] = fields
    return out


def _remap_action(action: dict[str, Any], ids: dict[str, str]) -> dict[str, Any]:
    out = {**action, "id": ids[action["id"]], "page_id": ids.get(action["page_id"], action["page_id"])}
    if isinstance(out.get("result"), dict) and "request_ids" in out["result"]:
        out["result"] = {**out["result"], "request_ids": _ids(out["result"]["request_ids"], ids)}
    return out


def _remap_request(request: dict[str, Any], ids: dict[str, str]) -> dict[str, Any]:
    out = {**request, "id": ids[request["id"]]}
    kind, sep, ref = (request.get("triggered_by") or "").partition(":")
    if sep:
        out["triggered_by"] = f"{kind}:{ids.get(ref, ref)}"
    return out


def _options(form: dict[str, Any]) -> int:
    return sum(len(f.get("options") or []) for f in form["fields"])


def _union(a: list[str] | None, b: list[str] | None) -> list[str]:
    return list(dict.fromkeys((a or []) + (b or [])))


def merge(site_map: dict[str, Any], result: CrawlResult, p: Plan) -> str:
    """Put a rescan's pages, forms, actions and requests into `site_map` (changed in place).

    A page with the same route as one in the map keeps that page's id (a form kind: the form's own
    page); a form or action with the same selector on that page keeps its id; everything else gets
    the next free number. Requests are always added. Only the contract's id fields are renumbered.

    What is replaced follows what the rescan looked at:
    - a form kind: only the asked form. Its new record wins, but a key it does not have now
      (`retry`, `probe_messages`, ...) keeps its old value, `submitted` stays true if it was, and the
      submit request ids are joined. Other forms of the page are not touched or added.
    - a page kind: the page's own text (title, headings, excerpt, links) is refreshed and its id lists
      joined; forms and actions already in the map are kept as they are (a look learns less than the
      fill, click or submit that made them), and new ones are added.
    Returns what changed, in one line."""
    top = {k: max([_num(x["id"]) for x in site_map[name]] or [0])
           for k, name in (("p", "pages"), ("f", "forms"), ("a", "actions"), ("r", "requests"))}
    ids: dict[str, str] = {}

    def fresh(prefix: str) -> str:
        top[prefix] += 1
        return f"{prefix}{top[prefix]}"

    by_route = {dedupe_key(pg["url"]): pg["id"] for pg in site_map["pages"]}
    for i, page in enumerate(result.pages):
        old = p.page_id if (p.page_id and i == 0) else by_route.get(dedupe_key(page["url"]))
        ids[page["id"]] = old or fresh("p")
    for kind, prefix in (("forms", "f"), ("actions", "a")):
        old = {(x["page_id"], x["selector"]): x["id"] for x in site_map[kind]}
        for x in getattr(result, kind):
            ids[x["id"]] = old.get((ids.get(x["page_id"]), x["selector"])) or fresh(prefix)
    for r in result.requests:
        ids[r["id"]] = fresh("r")

    pages = {pg["id"]: pg for pg in site_map["pages"]}
    forms = {f["id"]: i for i, f in enumerate(site_map["forms"])}
    actions = {a["id"] for a in site_map["actions"]}
    new_pages = new_forms = 0
    options_before = options_after = 0
    for page in (_remap_page(pg, ids) for pg in result.pages):
        old = pages.get(page["id"])
        if old is None:
            site_map["pages"].append(page)
            new_pages += 1
            continue
        if p.page_id is None:  # a page rescan: the page's text as it is now
            for key in ("title", "headings", "text_excerpt", "links"):
                old[key] = page[key]
            for key in ("form_ids", "action_ids"):
                old[key] = _union(old[key], page[key])
        old["request_ids"] = _union(old["request_ids"], page["request_ids"])
        for key in ("frame_policy", "status"):  # #224, #276: the page was loaded again; its answer now
            if key in page:
                old[key] = page[key]
    for form in (_remap_form(f, ids) for f in result.forms):
        if p.form is not None:  # a form rescan: only the asked form
            if form["id"] != p.form["id"]:
                continue
            old = site_map["forms"][forms[form["id"]]]
            options_before, options_after = _options(old), _options(form)
            # #497 fallbacks and #495 WebMCP attributes: only what the form has now
            old = {k: v for k, v in old.items() if k not in ("fallback_css_selectors", "submit_fallback_css_selectors",
                                                              "toolname", "tooldescription", "toolautosubmit")}
            merged = {**old, **form, "submitted": bool(old["submitted"] or form["submitted"])}
            if joined := _union(old.get("submit_request_ids"), form.get("submit_request_ids")):
                merged["submit_request_ids"] = joined
            site_map["forms"][forms[form["id"]]] = merged
        elif form["id"] not in forms:  # a page rescan adds new forms only
            site_map["forms"].append(form)
            new_forms += 1
    if p.form is None:
        site_map["actions"].extend(a for a in (_remap_action(x, ids) for x in result.actions) if a["id"] not in actions)
    added = [_remap_request(r, ids) for r in result.requests]
    site_map["requests"].extend(added)
    for key, field_name in (("bundle_endpoints", "path"), ("bundle_templates", "path"), ("bundle_routes", "pattern")):
        known = {b[field_name] for b in site_map.get(key, [])}  # a lazy chunk the rescan loaded (#371)
        new = [b for b in getattr(result, key) if b[field_name] not in known]
        if new:
            site_map.setdefault(key, []).extend(new)
    if result.site_tools:  # #320: a name seen now also counts (also when the old map recorded none)
        known = {t["name"] for t in site_map.get("site_tools", [])}
        site_map["site_tools"] = site_map.get("site_tools", []) + [{**t, "page_id": ids.get(t["page_id"], t["page_id"])}
                                   for t in result.site_tools if t["name"] not in known]
    parts = [f"{len(added)} new requests"]
    if new_pages:
        parts.append(f"{new_pages} new pages")
    if new_forms:
        parts.append(f"{new_forms} new forms")
    if options_after != options_before:
        parts.append(f"options {options_before} -> {options_after}")
    return ", ".join(parts)


def run_rescans(site_map: dict[str, Any], items: list[dict[str, Any]], *, allow_mutations: bool,
                record: dict[str, Any] | None, list_sha256: str | None = None,
                run: Callable[[str, CrawlOptions], CrawlResult] = crawl,
                now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> list[dict[str, Any]]:
    """Run each request in order and merge it into `site_map`; return the `rescans` log entries
    (also appended to the site map). A skipped one is also added to `not_explored`. `list_sha256`
    (the draft's rescan_site_map_sha256) marks which list each entry belongs to: ids restart at r1
    with every agent run, so the review page joins a result to its request by both."""
    write = write_scope_of(record, site_map["scan"]["target_url"])
    touch = tuple((record or {}).get("never_touch", ()))
    log = []
    for item in items:
        p = plan(item, site_map, allow_mutations=allow_mutations, write_scope=write, never_touch=touch)
        entry = {"rescan_id": item["id"], "kind": item["kind"], "target": p.target,
                 **({"list_sha256": list_sha256} if list_sha256 else {})}
        if p.skip is not None:
            reason, why = p.skip
            site_map["not_explored"].append({"target": f"rescan {item['id']}: {p.target}", "reason": reason,
                                             "detail": why})
            entry.update(status="skipped", detail=why)
        else:
            try:
                result = run(p.url, p.opts)
            except Exception as exc:  # one failed rescan does not stop the others
                entry.update(status="skipped", detail=f"scan failed: {type(exc).__name__}")
            else:
                if not result.pages:
                    why = why_no_page(result, p.url)
                    entry.update(status="skipped", detail="the page did not load" + (f": {why}" if why else ""))
                elif p.form is not None and not any(f["selector"] == p.form["selector"] for f in result.forms):
                    entry.update(status="skipped", detail=f"form {p.form['selector']} was not found on its page")
                else:
                    entry.update(status="done", detail=merge(site_map, copy.deepcopy(result), p))
        entry["at"] = now().isoformat().replace("+00:00", "Z")
        log.append(entry)
    site_map.setdefault("rescans", []).extend(log)
    return log
