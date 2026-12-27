"""The `webmcp-forge-drift` command line.

    webmcp-forge-drift check <site_id> [--manifest PATH_OR_URL] [--site URL] [--drift-file FILE] [--permission FILE]
                       [--loader PATH_OR_URL] [--out DIR] [--wait-ms N] [--delay-ms N] [--site-minutes N]
    webmcp-forge-drift browser-check

`check` looks at one site: it opens the site's pages with the real loader and the manifest, calls each plain read
tool once with its saved sample, counts what the selectors of each form and DOM tool match, and never runs anything
that writes. It prints a short summary and writes `drift-report.json` and `drift-report.txt` under `--out`
(default `out/drift/<site_id>/`). `browser-check` only starts the browser the way the check does and loads one
page, to see that Playwright's Chromium works on this machine.

Exit codes of `check`: 0 every tool is ok or not checked, 1 drift (at least one tool is broken), 2 bad input (a bad
file or address, no permission for a site that is not localhost; one line `error: ...`, nothing is written),
3 the check could not run (the browser did not start).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from webmcp_forge_drift.browser import launched_browser, short
from webmcp_forge_drift.check import build_input, run_check
from webmcp_forge_drift.drift_file import DriftFile, check_site_id, parse_drift_file, site_origin
from webmcp_forge_drift.permission import InputError, read_permission_file, require_permission
from webmcp_forge_drift.report import EXIT_BAD_INPUT, EXIT_COULD_NOT_RUN, Report
from webmcp_forge_drift.sources import load_loader

DEFAULT_OUT = Path("out") / "drift"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # never SystemExit out of main()
        raise InputError(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="webmcp-forge-drift", description="Check a live manifest: are its tools still there and working? Reads only; never runs anything that writes.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    check = sub.add_parser("check", help="check one site and write its report")
    check.add_argument("site_id", help="the manifest's site id")
    check.add_argument("--manifest", metavar="PATH_OR_URL", help="the manifest to check (a file, or the https address of the site's tools.json). Default: `manifest` in the drift file")
    check.add_argument("--site", metavar="URL", help="the live site, like https://example.com. Default: `site` in the drift file")
    check.add_argument("--drift-file", type=Path, metavar="FILE", help="the site's drift file: pages, samples, permission (see the README)")
    check.add_argument("--permission", type=Path, metavar="FILE", help="the owner's permission record (site, approved_by, date). Needed for any site but localhost, unless the drift file has one")
    check.add_argument("--loader", metavar="PATH_OR_URL", help="the loader to run. Default: loader/webmcp-forge-loader.js of this repo")
    check.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"where to write the report (default: {DEFAULT_OUT.as_posix()}/<site_id>/)")
    _tuning(check)

    sub.add_parser("browser-check", help="start the browser as the check does and load one page (to see that Playwright works)")
    return parser


def _tuning(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--wait-ms", type=int, default=3000, help="how long to keep looking for a selector that has not shown up (default 3000)")
    parser.add_argument("--delay-ms", type=int, default=500,
                        help="a pause before each call, so the site is not hit in a burst and the loader's own limit (30 calls in 10 seconds) is not reached (default 500)")
    parser.add_argument("--site-minutes", type=float, default=10,
                        help="stop looking at a site after this long; the rest of its tools are not_checked and the report is an error (default 10)")


def _site_seconds(args: argparse.Namespace) -> float:
    if args.site_minutes <= 0:
        raise InputError("--site-minutes must be more than 0")
    return args.site_minutes * 60


def _drift_file(args: argparse.Namespace) -> DriftFile:
    """The drift file (if given) with the command line on top of it."""
    if args.drift_file is not None:
        try:
            base = parse_drift_file(args.drift_file.read_bytes(), expect_site_id=args.site_id)
        except OSError as error:
            raise InputError(f"cannot read the drift file {args.drift_file}: {error.strerror or error}") from None
    else:
        base = None
    site = args.site if args.site is not None else (base.site if base else None)
    if site is None:
        raise InputError("which site? pass --site URL (or a drift file that has `site`)")
    return DriftFile(
        site_id=check_site_id(args.site_id),
        site=site_origin(site),
        manifest=args.manifest or (base.manifest if base else None),
        permission=base.permission if base else None,
        pages=base.pages if base else {},
        samples=base.samples if base else {},
        ignore_selectors=base.ignore_selectors if base else {},
    )


def _permission(args: argparse.Namespace, drift: DriftFile):
    """The site record: the file given with --permission, else the drift file's `permission`; `None` for localhost with none."""
    if args.permission is not None:
        return read_permission_file(args.permission, drift.site)
    return require_permission(drift.permission, drift.site)


def _write_report(report: Report, out: Path) -> Path:
    folder = out / report.site_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "drift-report.json").write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    (folder / "drift-report.txt").write_text(report.to_text(), encoding="utf-8")
    return folder


def _check(args: argparse.Namespace) -> int:
    drift = _drift_file(args)
    record = _permission(args, drift)
    if drift.manifest is None:
        raise InputError("which manifest? pass --manifest PATH_OR_URL (or a drift file that has `manifest`)")
    loader = load_loader(args.loader)
    inp = build_input(drift, drift.manifest, loader, wait_ms=args.wait_ms, delay_ms=args.delay_ms, site_seconds=_site_seconds(args),
                      never_touch=tuple((record or {}).get("never_touch", ())))
    report = run_check(inp)
    folder = _write_report(report, args.out)
    print(report.to_text(), end="")
    print(f"Report: {folder / 'drift-report.json'}")
    return report.exit_code


def _browser_check() -> int:
    with launched_browser() as browser:
        page = browser.new_page()
        try:
            page.goto("data:text/html,<title>webmcp-forge-drift</title><p>ok</p>")
            title = page.title()
        finally:
            page.close()
        print(f"Browser ok: Chromium {browser.version} opened a page titled {title!r}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except (InputError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except SystemExit as done:      # --help
        return int(done.code or 0)
    try:
        if args.command == "check":
            return _check(args)
        return _browser_check()
    except (InputError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return EXIT_COULD_NOT_RUN
    except Exception as error:      # noqa: BLE001 - the browser or the network failed: say so in one line
        print(f"error: the check could not run: {type(error).__name__}: {short(error, 300)}", file=sys.stderr)
        return EXIT_COULD_NOT_RUN


if __name__ == "__main__":
    sys.exit(main())
