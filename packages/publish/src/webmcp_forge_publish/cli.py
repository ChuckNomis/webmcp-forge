"""The `webmcp-forge-publish` command line.

    webmcp-forge-publish review [PATH ...] [--out FILE]
    webmcp-forge-publish publish <scan-result.json> [--site-map P] [--allow-no-site-map] [--manifest-dir DIR] [--preview] [--approve]
    webmcp-forge-publish export <scan-result.json> [--site-map P] [--allow-no-site-map] [--out DIR] [--preview] [--approve]
    webmcp-forge-publish build-loader [--src DIR] [--out FILE] [--check]
    webmcp-forge-publish serve [--manifest-dir DIR] [--loader FILE] [--host H] [--port N]

`review` builds one HTML page from drafts (default: every scan-result.json under out/) for a person to
read before approving. `publish` checks a reviewed draft again, prints what a person must read, and with
`--approve` writes the manifest alone to `<manifest-dir>/<site_id>.json` (for `serve` and the test tools).
`export` runs the same checks and with `--approve` writes the folder a site owner puts on their own site
(default `out/<site_id>/export/`): the runtime, `tools.json`, `tools.md` and `DEPLOY.md`. `build-loader` builds
`loader/webmcp-forge-loader.js` from its source in `loader/src/` (#719: the parts joined, comment-only lines removed);
with `--check` it only says whether the file is the build of the source. `serve` serves the manifest folder next to
the loader, for a local try-out.

Exit codes: 0 done, 2 bad input (one line `error: ...`), 3 the draft or manifest was refused by the checks,
4 nothing was written because `--approve` was not given. `build-loader --check` answers 1 when the loader file is not
the build of its source.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from webmcp_forge_publish import export, loader_build
from webmcp_forge_publish.check import check_draft, summarize
from webmcp_forge_publish.dashboard import render_page
from webmcp_forge_publish.paths import default_loader, default_loader_src, default_manifest_dir
from webmcp_forge_publish.publish import describe_change, write_manifest
from webmcp_forge_publish.review import find_drafts, load_draft
from webmcp_forge_publish.serve import make_server

DEFAULT_OUT = Path("out")
DEFAULT_PAGE = DEFAULT_OUT / "review.html"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # never SystemExit out of main()
        raise ValueError(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="webmcp-forge-publish", description="Review drafts on one page, publish a reviewed manifest draft, and serve it locally.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    review = sub.add_parser("review", help="build one HTML page that shows drafts for review (needs no server)")
    review.add_argument("paths", nargs="*", type=Path, metavar="PATH",
                        help="a draft file, or a folder searched for scan-result.json (default: out/)")
    review.add_argument("--out", type=Path, help=f"where to write the page (default: {DEFAULT_PAGE.as_posix()})")

    publish = sub.add_parser("publish", help="check a draft, and with --approve write its manifest to the manifest folder")
    publish.add_argument("scan_result", type=Path, help="the reviewed scan-result.json")
    publish.add_argument("--site-map", type=Path, help="default: site-map.json next to the draft")
    publish.add_argument("--allow-no-site-map", action="store_true", help="publish without the drafter's validator re-run (schema and approval checks only)")
    publish.add_argument("--manifest-dir", type=Path, help="default: manifests/ of this repo")
    publish.add_argument("--approve", action="store_true", help="a person read the summary and approves: write the manifest")
    publish.add_argument("--preview", action="store_true",
                         help='write "preview": true (#319): only visitors who open a page of the site with ?webmcp-forge=preview, '
                              "or have the cookie webmcp_forge_preview=1, get the tools; publish again without it for everyone")
    publish.add_argument("--expect-sha256", metavar="HEX", help="the first 8 or more characters of the draft's sha256 (printed by the summary): refuse if the draft is not the one that was reviewed")

    exp = sub.add_parser("export", help="check a draft, and with --approve write the folder for the site: runtime, tools.json, tools.md, DEPLOY.md")
    exp.add_argument("scan_result", type=Path, help="the reviewed scan-result.json")
    exp.add_argument("--site-map", type=Path, help="default: site-map.json next to the draft")
    exp.add_argument("--allow-no-site-map", action="store_true", help="export without the drafter's validator re-run (schema and approval checks only)")
    exp.add_argument("--out", type=Path, help="default: out/<site_id>/export/ (an older export there is replaced whole)")
    exp.add_argument("--approve", action="store_true", help="a person read the summary and approves: write the folder")
    exp.add_argument("--preview", action="store_true",
                     help='write "preview": true: only visitors with ?webmcp-forge=preview or the cookie webmcp_forge_preview=1 get the tools')
    exp.add_argument("--expect-sha256", metavar="HEX", help="the first 8 or more characters of the draft's sha256: refuse if the draft is not the one that was reviewed")

    build = sub.add_parser("build-loader", help="build loader/webmcp-forge-loader.js from loader/src/ (the parts joined, comment-only lines removed)")
    build.add_argument("--src", type=Path, help="the folder of source parts, joined in name order (default: loader/src/ of this repo)")
    build.add_argument("--out", type=Path, help="the built file (default: loader/webmcp-forge-loader.js of this repo)")
    build.add_argument("--check", action="store_true", help="write nothing; exit 1 when the built file is not the build of the source")

    serve = sub.add_parser("serve", help="serve the loader and the manifests on this computer, to try them")
    serve.add_argument("--manifest-dir", type=Path, help="default: manifests/ of this repo")
    serve.add_argument("--loader", type=Path, help="default: loader/webmcp-forge-loader.js of this repo")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8300)
    return parser


def _read_json(path: Path):
    return _read(path)[0]


def _read(path: Path):
    """The parsed JSON and the sha256 of the exact bytes that were read."""
    try:
        data = path.read_bytes()
        return json.loads(data.decode("utf-8")), hashlib.sha256(data).hexdigest()
    except OSError as exc:
        raise ValueError(f"{path}: cannot read ({exc.strerror or exc})") from None
    except ValueError as exc:
        raise ValueError(f"{path}: not valid JSON ({exc})") from None


PREVIEW_LINE = ("Preview: on. Only visitors who open a page of the site with ?webmcp-forge=preview (or have the cookie "
                "webmcp_forge_preview=1) get the tools; publish again without --preview to give them to everyone.")


PREVIEW_OFF_LINE = ("Preview: off. The manifest in the folder is in preview now; this one gives the tools to every visitor "
                    "of the site (add --preview to keep it in preview).")


def _in_preview(text: str | None) -> bool:
    """Is the manifest file text a manifest in preview (#319)? False for no file or one that does not parse."""
    try:
        doc = json.loads(text) if text else None
    except ValueError:
        return False
    return isinstance(doc, dict) and doc.get("preview") is True


def with_preview(manifest: dict, on: bool) -> dict:
    """The manifest to write: `"preview": true` with --preview (#319), and never a `preview` the draft had itself (the
    flag decides, so a hand edit cannot keep a site in preview or put it there)."""
    out = {key: value for key, value in manifest.items() if key != "preview"}
    return {**out, "preview": True} if on else out


def _checked(args: argparse.Namespace) -> tuple[dict, str] | int:
    """The checks `publish` and `export` share: the draft passes them and is the one reviewed. Prints the summary a
    person must read. Returns the manifest to write and the draft's sha256, or the exit code of a refusal (3)."""
    expect = (args.expect_sha256 or "").lower()
    if args.expect_sha256 is not None and (len(expect) < 8 or any(c not in "0123456789abcdef" for c in expect)):
        raise ValueError("--expect-sha256 needs at least 8 hexadecimal characters")
    result, draft_hash = _read(args.scan_result)

    site_map = None
    if args.site_map is not None:
        site_map = _read_json(args.site_map)
    elif (beside := args.scan_result.parent / "site-map.json").is_file():
        site_map = _read_json(beside)

    report = check_draft(result, site_map, allow_no_site_map=args.allow_no_site_map)
    if report.errors:
        print("Refused: this draft is not published.", file=sys.stderr)
        for line in report.errors:
            print(f"  {line}", file=sys.stderr)
        return 3

    print(summarize(result))
    manifest = with_preview(report.manifest, args.preview)
    if args.preview:
        print(PREVIEW_LINE)
    if "preview" in report.manifest and report.manifest["preview"] is not args.preview:
        print(f"Note: the draft's own \"preview\": {json.dumps(report.manifest['preview'])} is not used: --preview decides (it is "
              f"{'on' if args.preview else 'off'}).")
    for note in report.notes:
        print(f"Note: {note}")
    print(f"Draft sha256: {draft_hash}")
    if expect and not draft_hash.startswith(expect):
        print(f"Refused: the draft's sha256 does not start with {expect}, so it is not the draft that was reviewed.", file=sys.stderr)
        return 3
    return manifest, draft_hash


def _export(args: argparse.Namespace) -> int:
    checked = _checked(args)
    if isinstance(checked, int):
        return checked
    manifest, _ = checked
    out = args.out or DEFAULT_OUT / manifest["site_id"] / "export"
    if not args.approve:
        print(f"\nNothing was written. Read the summary above, then run again with --approve to write {out}.")
        return 4
    try:
        export.write_export(out, manifest)
    except OSError as exc:
        raise ValueError(f"{out}: cannot write the folder ({exc.strerror or exc})") from None
    print(f"\nWrote {out}:")
    print(f"  {export.FOLDER}/   upload this folder to the root of your site")
    print("  tools.md        each tool: what it does, its pages, its risk")
    print("  DEPLOY.md       the one tag to add to every page, and the steps for your kind of site")
    return 0


def _publish(args: argparse.Namespace) -> int:
    manifest_dir = args.manifest_dir or default_manifest_dir()
    if manifest_dir is None:
        raise ValueError("cannot find manifests/ from here: run from inside the repo or pass --manifest-dir")
    if args.manifest_dir is not None and not manifest_dir.is_dir():   # a folder you name must exist (a typo)
        raise ValueError(f"{manifest_dir}: the manifest folder does not exist")
    checked = _checked(args)
    if isinstance(checked, int):
        return checked
    manifest, draft_hash = checked
    target = manifest_dir / f"{manifest['site_id']}.json"
    try:
        old = target.read_text("utf-8") if target.is_file() else None
    except (OSError, UnicodeDecodeError):
        old = "\x00unreadable"                       # describe_change says the file is not a readable manifest
    print(describe_change(old, manifest))
    if not args.preview and _in_preview(old):
        print(PREVIEW_OFF_LINE)

    if not args.approve:
        print("\nNothing was written. Read the summary above, then run again with --approve to publish.")
        return 4
    try:
        manifest_dir.mkdir(exist_ok=True)                # the repo's own folder is made at the first approved publish
        path, digest = write_manifest(manifest_dir, manifest)
    except OSError as exc:
        raise ValueError(f"{manifest_dir}: cannot write the manifest ({exc.strerror or exc})") from None
    print(f"\nPublished {path}\nsha256 {digest}   (from the draft with sha256 {draft_hash})")
    print("Next: try it with `webmcp-forge-publish serve`, or write the folder for the site with:")
    print(f"  webmcp-forge-publish export {args.scan_result} --approve")
    return 0


def _build_loader(args: argparse.Namespace) -> int:
    """#719: write the loader file from its source parts, or with --check only say whether it is their build."""
    src = args.src or default_loader_src()
    out = args.out or default_loader()
    if src is None or out is None:
        raise ValueError("cannot find loader/src/ and loader/webmcp-forge-loader.js: run from inside the repo or pass --src and --out")
    parts = loader_build.source_parts(src)
    built = loader_build.build(src)
    try:
        current = out.read_bytes() if out.is_file() else None
    except OSError as exc:
        raise ValueError(f"{out}: cannot read the built loader ({exc.strerror or exc})") from None
    size = (f"{len(parts)} part{'s' if len(parts) != 1 else ''}, {len(built):,} bytes, "
            f"{loader_build.gzipped_size(built):,} bytes gzipped")
    if current == built:
        print(f"{_label(out)} is up to date ({size})")
        return 0
    if args.check:
        print(_clean(f"error: {_label(out)} is not the build of {_label(src)}: run `uv run webmcp-forge-publish build-loader` "
                     "(change the files in loader/src/, never the built file)"), file=sys.stderr)
        return 1
    if not out.parent.is_dir():
        raise ValueError(f"{out.parent}: the folder for the built loader does not exist")
    out.write_bytes(built)
    print(f"wrote {_label(out)} from {_label(src)} ({size})")
    return 0


def _label(path: Path) -> str:
    """The draft's path as the page shows it: relative to here when it is below here."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _write_atomic(target: Path, data: bytes) -> None:
    """Write through a new, uniquely named file next to `target`, then rename: never half a page, never another file."""
    fd, temp = tempfile.mkstemp(dir=target.parent, prefix=".review-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _review(args: argparse.Namespace) -> int:
    out = args.out or DEFAULT_PAGE
    if args.out is not None and not out.parent.is_dir():
        raise ValueError(f"{out.parent}: the folder for the page does not exist")
    if not args.paths and not DEFAULT_OUT.is_dir():
        raise ValueError(f"there is no {DEFAULT_OUT}/ folder here: run the agent first, "
                         "or pass a draft or a folder (webmcp-forge-publish review PATH)")
    drafts = [load_draft(path, _label(path)) for path in find_drafts(args.paths or [DEFAULT_OUT])]
    page = render_page(drafts, generated_at=datetime.now().strftime("%Y-%m-%d %H:%M"))
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(out, page.encode("utf-8", errors="replace"))   # a lone surrogate from a draft becomes ?
    except OSError as exc:
        raise ValueError(f"{out}: cannot write the page ({exc.strerror or exc})") from None

    decide = sum(t.must_check for d in drafts for t in d.tools)
    _say(f"Wrote {out}: {len(drafts)} draft{'' if len(drafts) == 1 else 's'}, "
         f"{decide} tool{'' if decide == 1 else 's'} to check.")
    for d in drafts:
        state = ("cannot show (a bug in the review page)" if d.render_error else "cannot read" if d.read_error
                 else "ready to publish" if d.ready else "publish would refuse it")
        _say(f"  {d.site_id}  {d.label}  {len(d.tools)} tools, {state}")
    _say(f"Open it in a browser: {out.resolve().as_uri()}")
    return 0


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")      # everything except tab and new line, so a name cannot send the terminal an escape code


def _clean(text: str) -> str:
    """`text` with control characters shown as ?: a tool name from a manifest must not be able to change the terminal."""
    return _CONTROL.sub("?", text)


def _say(text: str) -> None:
    """Print text from a draft or a live manifest even when the console cannot show every character (a piped cp1252
    console), and without control characters."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(_clean(text).encode(encoding, "backslashreplace").decode(encoding, "replace"))


def _serve(args: argparse.Namespace) -> int:
    manifest_dir = args.manifest_dir or default_manifest_dir()
    loader = args.loader or default_loader()
    if manifest_dir is None or loader is None:
        raise ValueError("cannot find the repo's manifests/ and loader/ folders from here: run from inside the repo or pass --manifest-dir and --loader")
    if not loader.is_file():
        raise ValueError(f"{loader}: the loader file does not exist")
    server = make_server(manifest_dir, loader, args.host, args.port)
    print(f"Serving {manifest_dir} and {loader}\nOpen http://{args.host}:{server.server_address[1]}/ to see the script tags. Stop with Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run one command."""
    try:
        args = _parser().parse_args(argv)
        return {"review": _review, "publish": _publish, "export": _export, "serve": _serve,
                "build-loader": _build_loader}[args.command](args)
    except ValueError as exc:
        print(_clean(f"error: {exc}"), file=sys.stderr)
        return 2

if __name__ == "__main__":
    sys.exit(main())
