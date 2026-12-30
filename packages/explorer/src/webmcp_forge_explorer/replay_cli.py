"""webmcp-forge-replay: replay the safe `dom_simulation` tools of a draft through the loader, and check each tool.

Example:
    webmcp-forge-replay out/golden/scan-result.json --site http://localhost:8090
Adds one line per DOM tool to the draft's `review_notes` (passed, failed, not verified, not replayed),
writes the check of every tool to the draft's `checks` (#374: two calls of a plain GET with two inputs
from the scan, two replays of a safe DOM tool on two new page loads), and writes the draft back. Tools
are never removed; webmcp-forge-publish refuses a tool whose check failed. The `site-map.json` next to the draft, if there is
one, gives a real page for a tool whose route has {placeholders} and the GETs that write.
With `--repair N` (1 or 2, #486) the agent then repairs the tools whose check failed (or a rescan
request of kind explore is added for them) and the draft is replayed again, N times at most; this
needs the site map and model access (--model or WEBMCP_FORGE_MODEL).
Exit 0 done, 1 the agent failed, 2 bad input or no permission.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

from webmcp_forge_schema import validate_doc

from webmcp_forge_schema.permission import PermissionDenied, load_permission
from webmcp_forge_schema.model_env import with_old_names
from .replay import replay_draft


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="webmcp-forge-replay", description=__doc__.split("\n\n")[0])
    p.add_argument("draft", type=Path, help="scan-result.json")
    p.add_argument("--site", help="the site to replay on (default: the draft's scan.target_url)")
    p.add_argument("--permission", type=Path, metavar="FILE", help="needed for any host other than localhost")
    p.add_argument("--settle-ms", type=int, default=1000, metavar="N",
                   help="how long to wait after a page opened before each call (default 1000, like webmcp-forge-try)")
    p.add_argument("--repair", type=int, choices=(1, 2), default=0, metavar="N",
                   help="then let the agent repair the failed tools and replay again, N rounds (1 or 2; uses a model)")
    p.add_argument("--model", help="--repair: model id (default: env WEBMCP_FORGE_MODEL)")
    p.add_argument("--provider", choices=("bedrock", "openai", "anthropic", "openai-compatible", "claude-code"),
                   help="--repair: where the model runs (default: env WEBMCP_FORGE_PROVIDER, else bedrock); "
                        "the keys as for webmcp-forge-draft")
    p.add_argument("--base-url", metavar="URL",
                   help="--repair with --provider openai-compatible: the server's address (or env WEBMCP_FORGE_BASE_URL)")
    p.add_argument("--profile", help="--repair: AWS profile (Bedrock)")
    args = p.parse_args(argv)
    try:
        draft = json.loads(args.draft.read_text(encoding="utf-8"))
        if errors := validate_doc("scan-result", draft):
            raise ValueError(f"not a valid scan-result: {errors[:3]}")
        site = args.site or draft["scan"]["target_url"]
        if args.settle_ms < 0:
            raise ValueError(f"--settle-ms must be 0 or more, not {args.settle_ms}")
        if urlsplit(site).scheme not in ("http", "https") or not urlsplit(site).netloc:
            raise ValueError(f"not an http(s) site URL: {site}")
        record = load_permission(args.permission, site)   # None for localhost without a file
        site_map = args.draft.with_name("site-map.json")
        site_map = json.loads(site_map.read_text(encoding="utf-8")) if site_map.exists() else None
        llm = _repair_model(args, site_map, draft) if args.repair else None
    except (OSError, ValueError, KeyError, PermissionDenied) as exc:
        print(f"webmcp-forge-replay: {exc}", file=sys.stderr)
        return 2
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        def replay(d: dict) -> dict:
            return replay_draft(d, site, browser, site_map,
                                never_touch=tuple((record or {}).get("never_touch") or ()),   # #483
                                read_posts=tuple((record or {}).get("read_posts") or ()),     # #484
                                settle_ms=args.settle_ms)                                      # #529
        try:
            if not args.repair:
                out = replay(draft)
            else:
                out = _rounds(args, draft, replay, site_map, llm)
                if out is None:
                    return 1
        finally:
            browser.close()
    if errors := validate_doc("scan-result", out):
        print(f"webmcp-forge-replay: the result is not a valid scan-result: {errors[:3]}", file=sys.stderr)
        return 2
    args.draft.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    old = set(draft.get("review_notes", []))
    for note in out["review_notes"]:
        if note not in old:
            print(note)
    for name, check in out["checks"].items():
        print(f"check: {name}: {check['status']}: {check['reason']}")
    return 0


def _repair_model(args, site_map, draft):
    """--repair: the site map and the chat model, checked before any browser starts."""
    import os

    from webmcp_forge_drafter.cli import PROVIDERS, base_url_from, default_temperature, factory_args, make_llm
    if site_map is None:
        raise ValueError("--repair needs the site-map.json next to the draft")
    if errors := validate_doc("site-map", site_map):
        raise ValueError(f"the site-map.json next to the draft is not a valid site map: {errors[:3]}")
    if site_map["scan"]["site_id"] != draft["scan"]["site_id"]:
        raise ValueError(f"the site-map.json next to the draft is of {site_map['scan']['site_id']}, "
                         f"the draft of {draft['scan']['site_id']}")
    model = args.model or os.environ.get("WEBMCP_FORGE_MODEL")
    if not model:
        raise ValueError(with_old_names("--repair needs a model id (--model or WEBMCP_FORGE_MODEL)"))
    args.provider = args.provider or os.environ.get("WEBMCP_FORGE_PROVIDER") or "bedrock"
    if args.provider not in PROVIDERS:
        raise ValueError(f"unknown provider {args.provider!r} (WEBMCP_FORGE_PROVIDER); use one of: {', '.join(PROVIDERS)}")
    args.model = model
    base_url = base_url_from(args.base_url, args.provider)
    return make_llm(model, args.profile, max_tokens=16000, temperature=default_temperature(args.provider),
                    **factory_args(args.provider, base_url))


def _rounds(args, draft, replay, site_map, llm):
    """--repair: replay_rounds with the agent's repair; None when the agent failed (the draft so far is saved)."""
    from webmcp_forge_drafter.agent import AgentError
    from webmcp_forge_drafter.repair import repair_draft
    from webmcp_forge_schema.rescan import site_map_sha256

    from .replay_repair import replay_rounds

    def repair(d, failures, round_no):
        return repair_draft(d, site_map, failures, llm, round_no=round_no, model_name=args.model,
                            prompt_caching=args.provider == "bedrock")   # cachePoint is for Bedrock only

    def save(d):
        if not validate_doc("scan-result", d):
            args.draft.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

    try:
        return replay_rounds(draft, args.repair, replay, repair, site_map, site_map_sha256(site_map), save=save)
    except AgentError as exc:
        print(f"webmcp-forge-replay: the agent failed: {exc} (the draft keeps the last replay)", file=sys.stderr)
        return None


if __name__ == "__main__":
    sys.exit(main())
