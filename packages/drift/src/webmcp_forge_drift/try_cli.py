"""The `webmcp-forge-try` command line: run the tools of a plan through the real loader, and show what they did.

    webmcp-forge-try <site_id> --manifest PATH_OR_URL --plan PLAN.json [--site URL] [--permission FILE] [--loader PATH_OR_URL]
               [--out DIR] [--allow-writes] [--allow-write-path REGEX] [--no-approval] [--dry-run] [--watch] [--slow-ms N] [--step] [--trace snapshots|full|off]

It writes `report.html`, `try.json`, `shots/`, `video/` and `trace.zip` under `--out` (default
`out/try/<site_id>/<timestamp>/`). Exit codes: 0 every planned tool answered ok, 1 a tool failed, 2 bad input (a bad
file, an unknown tool, a site that needs a permission record; one line `error: ...`, nothing is written),
3 the run could not start (the browser did not start).
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from webmcp_forge_drift.browser import launched_browser, short
from webmcp_forge_drift.cli import _Parser
from webmcp_forge_drift.drift_file import check_site_id, parse_drift_file, site_origin
from webmcp_forge_drift.permission import InputError, is_never_touch, read_permission_file, require_permission
from webmcp_forge_drift.sources import load_loader, load_manifest
from webmcp_forge_drift.try_check import PlanIssue, check_plan
from webmcp_forge_drift.try_guard import WritePolicy
from webmcp_forge_drift.try_plan import FORM_TYPE, Entry, form_text, parse_plan, plan_origin, run_order
from webmcp_forge_drift.try_routes import browser_path
from webmcp_forge_drift.try_report import EXIT_BAD_INPUT, EXIT_COULD_NOT_RUN, build_run, default_out, text_summary, write_run
from webmcp_forge_drift.try_run import Live, Runner, start_session, stdin_lines


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="webmcp-forge-try", description="Run the tools of a plan through the real loader and show what they did on the page. "
                                                "Only the planned tools run; writes are off unless --allow-writes (a POST the "
                                                "permission file lists in read_posts is a read).")
    p.add_argument("site_id", help="the manifest's site id")
    p.add_argument("--manifest", required=True, metavar="PATH_OR_URL", help="the manifest to run (a file, or the https address of the site's tools.json)")
    p.add_argument("--plan", required=True, type=Path, metavar="PLAN.json", help='the plan: [{"tool": ..., "page": ..., "args": {...}}, ...]')
    p.add_argument("--site", metavar="URL", help="the live site, like https://example.com. Default: the site of the first full address in the plan")
    p.add_argument("--permission", type=Path, metavar="FILE", help="the owner's site record. Needed for any site but localhost")
    p.add_argument("--loader", metavar="PATH_OR_URL", help="the loader to run. Default: loader/webmcp-forge-loader.js of this repo")
    p.add_argument("--drift-file", type=Path, metavar="FILE", help="a drift file: its `pages` give a page to an entry that has none (see the plan check)")
    p.add_argument("--out", type=Path, metavar="DIR", help="where to write the record (default: out/try/<site_id>/<timestamp>/)")
    p.add_argument("--allow-writes", action="store_true",
                   help="let tools write to the site's own host (never to checkout, contact, account, sign-up, newsletter, payment or chat places)")
    p.add_argument("--allow-write-path", action="append", default=[], metavar="REGEX",
                   help="with --allow-writes: write only to a path that matches this pattern (repeat for more), for example '^/cart/'")
    p.add_argument("--no-approval", action="store_true",
                   help="say no to every \"Allow?\" box of the loader, also with --allow-writes (a tool that asks first then never runs)")
    p.add_argument("--dry-run", action="store_true", help="print what would run and open nothing")
    p.add_argument("--watch", action="store_true", help="open a visible, slowed-down Chromium with a panel and red boxes")
    p.add_argument("--slow-ms", type=int, default=500, help="with --watch: the pause between the parts of each tool (default 500)")
    p.add_argument("--step", action="store_true", help="wait for Enter in the terminal (or Next in the panel) before each tool")
    p.add_argument("--settle-ms", type=int, default=1000, help="how long to wait after a page opened before the first tool (default 1000)")
    p.add_argument("--trace", choices=["snapshots", "full", "off"], default="snapshots",
                   help="the Playwright trace: page snapshots of every step (default), `full` adds a screenshot filmstrip (can be gigabytes on a page with animations), or `off`")
    p.add_argument("--locale", metavar="TAG", help="the browser's language, like he-IL (default: the browser's)")
    return p


def _read_plan(args: argparse.Namespace) -> tuple[str, list[Entry]]:
    try:
        text = args.plan.read_bytes()
    except OSError as error:
        raise InputError(f"cannot read the plan {args.plan}: {error.strerror or error}") from None
    site = args.site or plan_origin(text)
    if site is None:
        raise InputError("which site? pass --site URL (or use full addresses in the plan)")
    site = site_origin(site)
    return site, parse_plan(text, site_url=site)


def _policy(args: argparse.Namespace, site: str) -> tuple[WritePolicy, dict | None]:
    record = read_permission_file(args.permission, site) if args.permission else None
    if record is None and not args.permission:
        record = require_permission(None, site)       # localhost: None. Any other host: InputError (a record is needed)
    try:
        allow = tuple(re.compile(pattern) for pattern in args.allow_write_path)
    except re.error as error:
        raise InputError(f"--allow-write-path is not a valid pattern: {error}") from None
    if args.allow_write_path and not args.allow_writes:
        raise InputError("--allow-write-path only makes sense with --allow-writes")
    return WritePolicy(site_url=site, allow_writes=args.allow_writes, approve=not args.no_approval, never_touch=tuple((record or {}).get("never_touch", ())),
                       allow_paths=allow, read_posts=tuple((record or {}).get("read_posts", ()))), record


def _check_plan(entries: list[Entry], manifest: dict, policy: WritePolicy) -> None:
    for number, entry in enumerate(entries, start=1):
        for path in (entry.page, entry.request["path"] if entry.request else None):
            if path and is_never_touch(policy.never_touch, policy.site_url + path):
                raise InputError(f"plan entry {number}: {path} is under a never_touch path of the site record")
        form = entry.request and entry.request.get("encoding") == "form"   # a read_posts body entry reads it (#748)
        if entry.request and entry.request["method"] != "GET" and not policy.allow_writes                 and policy.refusal(entry.request["method"], policy.site_url + browser_path(entry.request["path"])
                                   + (f"?{query}" if (query := urlsplit(entry.request["path"]).query) else ""),
                                   form_text(entry.request["body"]) if form else None, FORM_TYPE if form else None) is not None:
            raise InputError(f"plan entry {number}: a {entry.request['method']} request is a write: pass --allow-writes")


def _drift_pages(args: argparse.Namespace, site_id: str) -> dict[str, str]:
    if args.drift_file is None:
        return {}
    try:
        return dict(parse_drift_file(args.drift_file.read_bytes(), expect_site_id=site_id).pages)
    except OSError as error:
        raise InputError(f"cannot read the drift file {args.drift_file}: {error.strerror or error}") from None


def _dry_run(entries: list[Entry], policy: WritePolicy, site: str, issues: list[PlanIssue]) -> None:
    mode = "writes allowed" + (f" only to {[p.pattern for p in policy.allow_paths]}" if policy.allow_paths else "") if policy.allow_writes else "writes off"
    print(f"Dry run: {len(entries)} entries on {site} ({mode}). Nothing is opened.")
    for number, entry in enumerate(entries, start=1):
        what = entry.tool if entry.tool else f"request {entry.title}"
        extra = " (clean-up)" if entry.cleanup else ""
        skip = f"  NOT RUN: {entry.skip}" if entry.skip else ""
        print(f"  {number:>2}. {what}{extra}  page={entry.page or '(none)'}  args={entry.args if entry.tool else entry.request.get('body', '')}{skip}")
    print(f"Plan check: {len(issues)} problem(s)" + ("" if not issues else ":"))
    for issue in issues:
        print(f"  entry {issue.number} {issue.title}: {issue.text}")


def _run(args: argparse.Namespace) -> int:
    site_id = check_site_id(args.site_id)
    for number, name in ((args.slow_ms, "--slow-ms"), (args.settle_ms, "--settle-ms")):
        if number < 0:
            raise InputError(f"{name} must be 0 or more")
    site, entries = _read_plan(args)
    policy, _record = _policy(args, site)
    manifest, manifest_loaded = load_manifest(args.manifest, expect_site_id=site_id)
    loader = load_loader(args.loader)
    _check_plan(entries, manifest, policy)
    entries, issues = check_plan(entries, manifest, _drift_pages(args, site_id))
    if args.dry_run:
        _dry_run(entries, policy, site, issues)
        return 1 if issues else 0
    for issue in issues:
        print(f"plan check: entry {issue.number} {issue.title}: {issue.text}", file=sys.stderr)

    folder = args.out or default_out(site_id)
    folder.mkdir(parents=True, exist_ok=True)
    live = Live(watch=args.watch, slow_ms=args.slow_ms, step=args.step)
    started = datetime.now()
    old_videos = {p.name for p in (folder / "video").glob("*.webm")}      # from an earlier run into the same folder
    interrupted = False
    with launched_browser(headless=not args.watch) as browser:
        session = start_session(browser, site_id=site_id, site_url=site, manifest=manifest_loaded, loader=loader, policy=policy,
                                live=live, video_dir=folder / "video", locale=args.locale)
        trace = folder / "trace.zip"
        trace.unlink(missing_ok=True)
        if args.trace != "off":
            session.context.tracing.start(screenshots=args.trace == "full", snapshots=True, sources=False)
        runner = Runner(session, entries, folder, live=live, settle_ms=args.settle_ms, steps=stdin_lines() if args.step else None, manifest=manifest)
        try:
            cards = runner.run()
            if args.watch:
                runner._pause()
        except KeyboardInterrupt:
            cards, interrupted = runner.cards, True      # Ctrl+C: keep the record of what already ran
        finally:
            try:
                if args.trace != "off":
                    session.context.tracing.stop(path=str(trace))
            except Exception as error:      # noqa: BLE001 - a lost trace must not hide the report
                print(f"warning: the trace could not be saved: {short(error)}", file=sys.stderr)
            session.close()
    videos = sorted(f"video/{p.name}" for p in (folder / "video").glob("*.webm") if p.name not in old_videos)
    run = build_run(site_id=site_id, site_url=site, manifest_source=manifest_loaded.source, manifest_sha256=manifest_loaded.sha256,
                    loader_source=loader.source, loader_sha256=loader.sha256, cards=cards, started=started, finished=datetime.now(),
                    trace=(trace.as_posix() if trace.is_file() else None), videos=videos, plan_issues=issues,
                    options={"allow_writes": args.allow_writes, "allow_write_path": args.allow_write_path, "no_approval": args.no_approval, "watch": args.watch,
                             "step": args.step, "slow_ms": args.slow_ms, "plan": str(args.plan),
                             "preview": manifest.get("preview") is True})
    page, data = write_run(run, folder)
    print(text_summary(run), end="")
    if manifest.get("preview") is True:
        print("Preview (#319): this manifest is in preview. The try saw its tools, but a visitor gets them only after opening a "
              "page of the site with ?webmcp-forge=preview (or with the cookie webmcp_forge_preview=1).")
    print(f"Report: {page}\nData:   {data}")
    if run["show_trace"]:
        print(f"Trace:  {run['show_trace']}")
    if videos:
        print(f"Video:  {folder / 'video'}")
    if interrupted:
        print(f"stopped with Ctrl+C: the record above holds the {len(cards)} entries that ran (the clean-up steps did not)", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    if not policy.local and policy.allow_writes:
        print("(writes were allowed on a real site: check the requests in the report)")
    return run["exit_code"]


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except (InputError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except SystemExit as done:      # --help
        return int(done.code or 0)
    try:
        return _run(args)
    except (InputError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    except Exception as error:      # noqa: BLE001 - the browser or the network failed: say so in one line
        print(f"error: the run could not start: {type(error).__name__}: {short(error, 300)}", file=sys.stderr)
        return EXIT_COULD_NOT_RUN


if __name__ == "__main__":
    sys.exit(main())
