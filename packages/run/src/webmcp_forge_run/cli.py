"""`webmcp-forge-run`: `collect` copies the files of a run into one folder and builds its page; `page` builds the page again;
`ui` serves a local page that starts the stage commands of a whole run and shows their progress.

Exit codes: 0 done, 2 bad input (nothing written; for `ui`: the port cannot be used). `new`, `collect` and `page` run
no stage: no AI, no AWS, no browser, no network. Only `ui` starts stages (as the same commands a person types).
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from webmcp_forge_run import layout
from webmcp_forge_run.build import build_page
from webmcp_forge_run.code_version import code_version
from webmcp_forge_run.collect import InputError, collect, new_run

EXIT_OK, EXIT_BAD_INPUT = 0, 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="webmcp-forge-run", description="One folder and one page (run.html) for a whole pipeline run. collect, new and page copy files and build "
                                                                "a page and run no stage; ui is a local web page that starts the stage commands of a whole run.")
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("collect", help="copy the files of a run into out/runs/<site_id>/<name>/ and build its page")
    c.add_argument("site_id", help="the site id, like homestore")
    c.add_argument("--name", help="the run name, like run6 (default: the date and time)")
    c.add_argument("--out-root", type=Path, default=layout.DEFAULT_ROOT, help=f"where the runs live (default: {layout.DEFAULT_ROOT.as_posix()}, relative to where you run it)")
    c.add_argument("--site-map", type=Path, help="site-map.json (the explorer's, or the scanner's)")
    c.add_argument("--scanner-site-map", type=Path, help="the scanner's site-map.json, when --site-map is the explorer's map merged with it")
    c.add_argument("--draft", type=Path, help="scan-result.json (the draft; scan-result.original.json next to it is copied too)")
    c.add_argument("--review", type=Path, help="review.html made by webmcp-forge-publish review")
    c.add_argument("--manifest", type=Path, help="the published manifest, <site_id>.json")
    c.add_argument("--try", dest="tries", type=Path, action="append", default=[], metavar="DIR", help="a folder webmcp-forge-try wrote (report.html, try.json, ...); repeat for more")
    n = sub.add_parser("new", help="make an empty run folder with review/, manifest/ and try/ in it, for stages that write straight into it")
    n.add_argument("site_id")
    n.add_argument("--name", help="the run name (default: the date and time)")
    n.add_argument("--out-root", type=Path, default=layout.DEFAULT_ROOT, help=f"default: {layout.DEFAULT_ROOT.as_posix()}")
    p = sub.add_parser("page", help="build run.html (and index.html) again from what is in a run folder")
    p.add_argument("run_dir", type=Path, help="the run folder, like out/runs/homestore/run6")
    u = sub.add_parser("ui", help="a page on http://127.0.0.1 to start a whole run from a URL and watch each stage; "
                                  "it starts the same stage commands you type (the draft, and explore if ticked, use a model)")
    u.add_argument("--port", type=int, default=8400, help="default: 8400 (it listens on 127.0.0.1 only)")
    u.add_argument("--out-root", type=Path, default=layout.DEFAULT_ROOT, help=f"where the runs go (default: {layout.DEFAULT_ROOT.as_posix()})")
    return parser


def _warn_if_behind() -> None:
    cv = code_version()
    if cv["status"] == "behind":       # "unknown" is not printed: it is on the page and in run.json
        print(f"webmcp-forge-run: warning: this checkout is {cv['behind_main']} commit(s) behind origin/main (as of the last fetch). "
              "Run `git pull` first if you want the newest fixes.", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "ui":
        from webmcp_forge_run.ui import serve
        _warn_if_behind()
        return serve(args.out_root, args.port)
    try:
        if args.command == "collect":
            name = args.name or datetime.now().strftime("%Y%m%d-%H%M%S")
            run_dir = collect(args.site_id, name, args.out_root, site_map=args.site_map, scanner_map=args.scanner_site_map,
                              draft=args.draft, review=args.review, manifest=args.manifest, tries=args.tries)
        elif args.command == "new":
            run_dir = new_run(args.site_id, args.name or datetime.now().strftime("%Y%m%d-%H%M%S"), args.out_root)
            print(f"made {run_dir.as_posix()}")
            _warn_if_behind()
            return EXIT_OK
        else:
            run_dir = args.run_dir
        page = build_page(run_dir)
    except InputError as exc:
        print(f"webmcp-forge-run: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except OSError as exc:
        print(f"webmcp-forge-run: cannot write ({exc.strerror or exc})", file=sys.stderr)
        return EXIT_BAD_INPUT
    print(f"wrote {page.as_posix()}")
    _warn_if_behind()
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
