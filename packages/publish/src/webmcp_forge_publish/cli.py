"""The `webmcp-forge-publish` command line.

    webmcp-forge-publish review [PATH ...] [--out FILE]
    webmcp-forge-publish publish <scan-result.json> [--site-map P] [--allow-no-site-map] [--manifest-dir DIR] [--preview] [--approve]
    webmcp-forge-publish owner-page <scan-result.json> [--record P] [--out FILE]
    webmcp-forge-publish sign-off <scan-result.json> --record P --name NAME
    webmcp-forge-publish upload <site_id> [--bucket B] [--cdn-url URL] [--profile P] [--region R] [--sign-key K] [--manifest-dir DIR] [--dry-run]
    webmcp-forge-publish rollback <site_id> [--to N | --list] [--bucket B] [--cdn-url URL] [--profile P] [--region R] [--sign-key K] [--trusted-key K ...] [--manifest-dir DIR] [--dry-run]
    webmcp-forge-publish off <site_id> [--tool NAME ...] [--bucket B] [--cdn-url URL] [--profile P] [--region R] [--sign-key K] [--trusted-key K ...] [--manifest-dir DIR] [--dry-run]
    webmcp-forge-publish signing-key [--sign-key K] [--profile P] [--region R]
    webmcp-forge-publish build-loader [--src DIR] [--out FILE] [--check]
    webmcp-forge-publish upload-loader [--loader FILE] [--bucket B] [--cdn-url URL] [--profile P] [--region R] [--dry-run]
    webmcp-forge-publish serve [--manifest-dir DIR] [--loader FILE] [--host H] [--port N]

`review` builds one HTML page from drafts (default: every scan-result.json under out/) for a person to
read before approving. `publish` checks a reviewed draft again, prints what a person must read, and with
`--approve` writes the manifest alone to `manifests/<site_id>.json`. `upload` checks that
published file again and puts it on the CDN's S3 bucket, which makes it live. `rollback` puts an earlier
version of the live manifest back (a copy on top; nothing is deleted). `off` publishes the live manifest again
with no tools (or without the named ones), so the loader registers nothing. `rollback` and `off` change the
bucket only, never the file in the repo. With `--sign-key` (or `WEBMCP_FORGE_SIGN_KEY`) those three also sign the manifest that
goes live with a KMS key and put `manifests/<site_id>.json.sig` next to it (#41); `signing-key` prints the line that
builds that key into the loader. `build-loader` builds `loader/webmcp-forge-loader.js` from its source in
`loader/src/` (#719: the parts joined, comment-only lines removed); with `--check` it only says whether the file is
the build of the source. `upload-loader` refuses a loader that is not, then puts the loader at `loader/webmcp-forge-loader.v<LOADER_VERSION>.js`,
a file that never changes, and at `loader/webmcp-forge-loader.js`, the same for the small first file `loader/webmcp-forge.js` (#570),
and prints the script tags with their `integrity` hashes (#40). `serve` serves the manifest folder next to the loader the way the CDN
does, for a local try-out. `owner-page` builds the plain-language page for the site owner, and `sign-off`
writes the owner's name, the date and the draft's hash into the site record; `publish --approve` needs that
sign-off (`--record P`) unless every origin is localhost.

Exit codes: 0 done, 2 bad input (one line `error: ...`), 3 the draft or manifest was refused by the checks,
4 nothing was written because `--approve` was not given, 5 an S3 call failed (`upload`, `rollback`, `off`,
`upload-loader`) or a KMS call failed (`--sign-key`, `signing-key`). `upload-loader` answers 3 when its version is already on the CDN with other content.
`build-loader --check` answers 1 when the loader file is not the build of its source.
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
from typing import Any

from webmcp_forge_publish import cdn, loader_build, sign, switch
from webmcp_forge_publish.check import check_draft, check_manifest, summarize
from webmcp_forge_publish.dashboard import render_page, shell_arg
from webmcp_forge_publish.owner import check_record, check_sign_off, render_owner_page, sign_off
from webmcp_forge_publish.paths import default_loader, default_loader_src, default_manifest_dir
from webmcp_forge_publish.publish import describe_change, manifest_text, tool_changes, write_manifest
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
    review.add_argument("--record", type=Path, help="the site record: the publish command on the page then includes --record (publish needs it unless every origin is localhost)")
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
    publish.add_argument("--record", type=Path, help="the site record with the owner's sign-off (needed unless every origin is localhost)")
    publish.add_argument("--expect-sha256", metavar="HEX", help="the first 8 or more characters of the draft's sha256 (printed by the summary): refuse if the draft is not the one that was reviewed")

    owner = sub.add_parser("owner-page", help="build a plain-language HTML page for the site owner (needs no server)")
    owner.add_argument("scan_result", type=Path)
    owner.add_argument("--record", type=Path, help="the site record: its never_touch paths are shown")
    owner.add_argument("--out", type=Path, help="default: owner.html next to the draft")

    signoff = sub.add_parser("sign-off", help="write the owner's name, the date and the draft's hash into the site record")
    signoff.add_argument("scan_result", type=Path)
    signoff.add_argument("--record", type=Path, required=True)
    signoff.add_argument("--name", required=True, help="the owner's name")
    signoff.add_argument("--expect-sha256", required=True, metavar="HEX", help="the draft's sha256 as the owner page shows it: refuse if the draft is not the one the owner read")

    upload = sub.add_parser("upload", help="check a published manifest again and put it on the CDN's S3 bucket (this makes it live)")
    upload.add_argument("site_id", help="the site whose manifest to upload: the file <manifest-dir>/<site_id>.json")
    _cdn_options(upload, url_help="the CDN's address, used to print the live URL (default: the WEBMCP_FORGE_CDN_URL variable; `terraform output -raw cdn_domain` prints it)")
    _sign_options(upload, trusted=False)
    upload.add_argument("--manifest-dir", type=Path, help="default: manifests/ of this repo")
    upload.add_argument("--dry-run", action="store_true", help="run the checks and say what would be uploaded; make no AWS call at all")

    rollback = sub.add_parser("rollback", help="put an earlier version of the live manifest back (a copy on top; nothing is deleted)")
    rollback.add_argument("site_id", help="the site whose live manifest to roll back")
    which = rollback.add_mutually_exclusive_group()
    which.add_argument("--to", type=int, metavar="N", help="which version to put back: 1 (the default) is the one just before the live version, 2 the one before that. `--list` shows the numbers")
    which.add_argument("--list", action="store_true", help="show the versions in the bucket, numbered for --to, and change nothing")
    _cdn_options(rollback, url_help="the CDN's address, used to print the live URL (default: the WEBMCP_FORGE_CDN_URL variable; the command works without it)")
    _sign_options(rollback, trusted=True)
    rollback.add_argument("--manifest-dir", type=Path, help="where the published manifests are, to say whether git still matches what is live (default: manifests/ of this repo)")
    rollback.add_argument("--dry-run", action="store_true", help="say which version would come back; S3 is only read, nothing is changed")

    off = sub.add_parser("off", help="kill switch: publish the live manifest again with no tools (or without the tools named by --tool)")
    off.add_argument("site_id", help="the site to turn off")
    off.add_argument("--tool", action="append", metavar="NAME", help="turn off only this tool (repeat it for several); without it every tool goes")
    _cdn_options(off, url_help="the CDN's address, used to print the live URL (default: the WEBMCP_FORGE_CDN_URL variable; the command works without it)")
    _sign_options(off, trusted=True)
    off.add_argument("--manifest-dir", type=Path, help="where the published manifests are, to say whether git still matches what is live (default: manifests/ of this repo)")
    off.add_argument("--dry-run", action="store_true", help="say what would change; S3 is only read, nothing is changed")

    key = sub.add_parser("signing-key", help="print the id and public key of the KMS key that signs manifests, as the line to build into the loader (#41)")
    key.add_argument("--sign-key", help="the KMS key (an alias such as alias/my-forge-manifest-signing, a key id or an ARN; default: the WEBMCP_FORGE_SIGN_KEY variable)")
    key.add_argument("--profile", help="the AWS profile to use (default: AWS_PROFILE, or boto3's usual lookup)")
    key.add_argument("--region", default=cdn.DEFAULT_REGION, help=f"the key's region (default: {cdn.DEFAULT_REGION})")

    build = sub.add_parser("build-loader", help="build loader/webmcp-forge-loader.js from loader/src/ (the parts joined, comment-only lines removed)")
    build.add_argument("--src", type=Path, help="the folder of source parts, joined in name order (default: loader/src/ of this repo)")
    build.add_argument("--out", type=Path, help="the built file (default: loader/webmcp-forge-loader.js of this repo)")
    build.add_argument("--check", action="store_true", help="write nothing; exit 1 when the built file is not the build of the source")

    loader = sub.add_parser("upload-loader", help="put the loader on the CDN as a versioned file that never changes, and print the script tag with its integrity hash")
    loader.add_argument("--loader", type=Path, help="default: loader/webmcp-forge-loader.js of this repo; it must be the build of src/ next to it")
    _cdn_options(loader, url_help="the CDN's address, used in the script tag (default: the WEBMCP_FORGE_CDN_URL variable; `terraform output -raw cdn_domain` prints it)")
    loader.add_argument("--dry-run", action="store_true", help="say what would be uploaded and print the tag; make no AWS call at all")

    serve = sub.add_parser("serve", help="serve the loader and the manifests like the CDN does")
    serve.add_argument("--manifest-dir", type=Path, help="default: manifests/ of this repo")
    serve.add_argument("--loader", type=Path, help="default: loader/webmcp-forge-loader.js of this repo")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8300)
    return parser


def _cdn_options(parser: argparse.ArgumentParser, *, url_help: str) -> None:
    """The options that say which bucket and which AWS sign-in a command uses: the same on `upload`, `rollback` and `off`."""
    parser.add_argument("--bucket", help="the CDN bucket (default: the WEBMCP_FORGE_CDN_BUCKET variable; `terraform output -raw bucket` prints it)")
    parser.add_argument("--cdn-url", help=url_help)
    parser.add_argument("--profile", help="the AWS profile to use (default: AWS_PROFILE, or boto3's usual lookup)")
    parser.add_argument("--region", default=cdn.DEFAULT_REGION, help=f"the bucket's region (default: {cdn.DEFAULT_REGION})")


def _sign_options(parser: argparse.ArgumentParser, *, trusted: bool) -> None:
    """#41: the KMS key that signs what goes live (`upload`, `rollback`, `off`), and for the two that put back a file
    from the bucket, the other keys whose signatures show that the file was signed before."""
    parser.add_argument("--sign-key", help="the KMS key that signs the manifest that goes live (#41): an alias such as "
                        "alias/my-forge-manifest-signing, a key id or an ARN (default: the WEBMCP_FORGE_SIGN_KEY variable). Without one the "
                        "manifest goes up unsigned; a loader with a manifest key built in then registers nothing for it")
    if trusted:
        parser.add_argument("--trusted-key", action="append", default=[], metavar="KEY",
                            help="another KMS key whose signatures count when this command checks that a file was signed before (after a "
                            "key rotation: the old key). Repeat it for several. It never signs")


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


UPLOAD_PREVIEW_ON = ("Preview: on. This file is in preview: only visitors who open a page of the site with ?webmcp-forge=preview "
                     "(or have the cookie webmcp_forge_preview=1) get the tools (#319).")
UPLOAD_PREVIEW_OFF = "Preview: off. Every visitor of the site gets the tools of this file."


def preview_change(before: Any, after: Any) -> str | None:
    """The line for a live manifest that goes into or out of preview (#319), or None when that stays the same."""
    was, now = isinstance(before, dict) and before.get("preview") is True, isinstance(after, dict) and after.get("preview") is True
    if was and not now:
        return "Preview: off. The live manifest is in preview; the one going live gives the tools to every visitor of the site."
    if now and not was:
        return ("Preview: on. The one going live is in preview: only visitors who open a page of the site with ?webmcp-forge=preview "
                "(or have the cookie webmcp_forge_preview=1) get the tools.")
    return None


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


def _publish(args: argparse.Namespace) -> int:
    manifest_dir = args.manifest_dir or default_manifest_dir()
    if manifest_dir is None:
        raise ValueError("cannot find manifests/ from here: run from inside the repo or pass --manifest-dir")
    if not manifest_dir.is_dir():
        raise ValueError(f"{manifest_dir}: the manifest folder does not exist")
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
    if reason := check_sign_off(args.record, report.manifest["origins"], draft_hash):
        print(f"Refused: {reason}", file=sys.stderr)
        return 3
    if args.record and (problems := check_record(args.record, result, report.manifest)):
        print("Refused: the draft does not fit the site record.", file=sys.stderr)
        for line in problems:
            print(f"  {line}", file=sys.stderr)
        return 3
    try:
        path, digest = write_manifest(manifest_dir, manifest)
    except OSError as exc:
        raise ValueError(f"{manifest_dir}: cannot write the manifest ({exc.strerror or exc})") from None
    print(f"\nPublished {path}\nsha256 {digest}   (from the draft with sha256 {draft_hash})")
    print("Next: commit it (git add / git commit), then try it with `webmcp-forge-publish serve`, or put it on the CDN with:")
    print(f"  webmcp-forge-publish upload {manifest['site_id']}   (see `webmcp-forge-publish upload --help` for the bucket and address it needs)")
    return 0


NOT_SIGNED = ("Not signed: no --sign-key or WEBMCP_FORGE_SIGN_KEY. Today's loader checks no signature (no key is built into it yet, #41); "
              "once one is, it registers nothing for an unsigned manifest.")


def _sign_key(args: argparse.Namespace) -> str | None:
    key = args.sign_key if args.sign_key is not None else os.environ.get("WEBMCP_FORGE_SIGN_KEY")
    return key.strip() if key is not None and key.strip() else None


def _signer(args: argparse.Namespace, kms_client: Any) -> sign.Signer | None:
    """The KMS signer, with its key checked (a P-256 signing key) before anything is changed; None when no key is given."""
    key = _sign_key(args)
    if key is None:
        return None
    signer = sign.Signer(kms_client if kms_client is not None else sign.make_kms_client(args.profile, args.region), key)
    signer.public_key()
    return signer


UNSIGNED_WAY = ('run it with --sign-key "" (an empty key also overrides WEBMCP_FORGE_SIGN_KEY): the manifest then goes up unsigned, '
                "and a loader with a manifest key registers nothing for it")


def _trusted(signer: sign.Signer, args: argparse.Namespace) -> list[sign.Signer]:
    """The signing key and the --trusted-key ones: whose signature shows that a file was signed before."""
    return [signer, *(sign.Signer(signer.client, key.strip()) for key in args.trusted_key if key.strip())]


def _signed_before(signers: list[sign.Signer], body: bytes, client: Any, bucket: str, site_id: str) -> bool:
    """Does any version of the .sig (the live one first) hold a good signature of `body` by one of these keys?"""
    for version_id in [None, *sign.signature_versions(client, bucket, site_id)]:
        document = sign.read_signature(client, bucket, site_id, version_id)
        if document and any(signer.checks(body, document) for signer in signers):
            return True
    return False


def _would_sign(args: argparse.Namespace, target: str) -> str:
    key = _sign_key(args)
    return f"  It would sign it with KMS key {key} and put the signature at {target}{sign.SIG_SUFFIX}." if key else f"  {NOT_SIGNED}"


def _put_signature(signer: sign.Signer | None, document: bytes | None, client: Any, bucket: str, site_id: str,
                   command: str = "upload") -> None:
    """Put the `.sig` made before the manifest went up (so a KMS problem stopped the command before any change)."""
    if signer is None or document is None:
        print(NOT_SIGNED)
        return
    target = f"s3://{bucket}/{sign.signature_key(site_id)}"
    try:
        sign.put_signature(client, bucket, site_id, document)
    except cdn.CdnError as exc:
        # `upload` puts the same file from git again, so a second run repairs it. `rollback` and `off` start from what is
        # live, which they have just changed: a second rollback would go one more version back, a second off would say
        # "already off" and leave the old signature (#41 review). The file from git, signed, is the safe way back.
        again = ("Run the command again." if command == "upload" else
                 f"Do not run `{command}` again: it would start from the version that is live now. Fix the problem, then put a "
                 f"signed manifest live with `webmcp-forge-publish upload {site_id} --sign-key {signer.key}` (the file from git), "
                 f"and run `{command}` again from there if you still need it.")
        raise cdn.CdnError(f"{exc} The manifest itself is live; until its signature is too, a loader with a manifest key built in "
                           f"registers nothing for it (it fails closed). {again}") from None
    print(f"Signed: {target} (KMS key {signer.key}, key id {signer.kid})")


def _setting(option: str | None, variable: str, flag: str, what: str, hint: str) -> str:
    """An option, or else an environment variable; a clear error when neither is there."""
    value = option if option is not None else os.environ.get(variable)
    if value is None or not value.strip():
        raise ValueError(f"no {what}: pass {flag} or set {variable} ({hint})")
    return value.strip()


def _upload(args: argparse.Namespace, s3_client: Any = None, kms_client: Any = None) -> int:
    key = cdn.manifest_key(args.site_id)                  # refuses an id that is not safe, before it touches a path
    bucket = cdn.check_bucket_name(_setting(args.bucket, "WEBMCP_FORGE_CDN_BUCKET", "--bucket", "bucket name", "`terraform output -raw bucket` prints it"))
    cdn_url = _setting(args.cdn_url, "WEBMCP_FORGE_CDN_URL", "--cdn-url", "CDN address", "`terraform output -raw cdn_domain` prints it")
    live = cdn.live_url(cdn_url, args.site_id)
    manifest_dir = args.manifest_dir or default_manifest_dir()
    if manifest_dir is None:
        raise ValueError("cannot find manifests/ from here: run from inside the repo or pass --manifest-dir")
    if not manifest_dir.is_dir():
        raise ValueError(f"{manifest_dir}: the manifest folder does not exist")
    path = manifest_dir / f"{args.site_id}.json"
    if not path.is_file():
        raise ValueError(f"{path}: there is no published manifest for {args.site_id!r}: publish it first (`webmcp-forge-publish publish <scan-result.json> --approve`)")
    manifest = _read_json(path)

    errors = check_manifest(manifest, expected_site_id=args.site_id)
    if errors:
        print("Refused: this manifest is not uploaded.", file=sys.stderr)
        for line in errors:
            print(f"  {line}", file=sys.stderr)
        return 3
    # What goes up is the checked manifest in the form `publish` writes it (indented, LF, one newline at the end),
    # not the file's own bytes: a checkout with Windows line endings or a hand-formatted file then still gives
    # the same bytes, so the "already live" test below works from every machine.
    body = manifest_text(manifest).encode("utf-8")
    _say(summarize({"manifest": manifest}))
    # #319: what goes live is in preview or for everyone, said every time (the live file is not read, so a site leaving
    # preview is seen here too)
    print(UPLOAD_PREVIEW_ON if manifest.get("preview") is True else UPLOAD_PREVIEW_OFF)
    print(f"sha256 of what is uploaded: {hashlib.sha256(body).hexdigest()}   (the same as `publish` prints)")

    target = f"s3://{bucket}/{key}"
    if args.dry_run:
        print(f"\nDry run: nothing was uploaded and AWS was not called. It would put {path} at {target}")
        print(f"  Content-Type: {cdn.CONTENT_TYPE}   Cache-Control: {cdn.CACHE_CONTROL}")
        print(f"  and it would be live at {live}")
        print("  (A dry run does not look at the bucket, so it cannot say whether the same file is already live; a real run skips the upload then.)")
        print(_would_sign(args, target))
        return 0

    signer = _signer(args, kms_client)
    document = signer.signature_file(body) if signer else None
    client = s3_client if s3_client is not None else cdn.make_client(args.profile, args.region)
    result = cdn.upload_manifest(client, bucket, args.site_id, body)
    if result.already_live:
        print(f"\nAlready live: {target} holds this exact file with the right headers, so nothing was uploaded.")
        if signer and signer.checks(body, sign.read_signature(client, bucket, args.site_id)):
            # a new .sig version would push an older one out, and rollback needs the older ones
            print(f"Its signature is live too (KMS key {signer.key}), so nothing was signed.")
        else:
            if signer:                                        # an earlier upload went up unsigned, or with another key
                print("Its signature is put again.")
            _put_signature(signer, document, client, bucket, args.site_id)
        print(f"Live at {live}")
        return 0
    print(f"\nUploaded {target}")
    if not result.looked:
        print("  Note: S3 would not show the file that is live now, so this command could not tell whether it was already live. "
              "Each such run adds a version (see \"What AWS must allow\" in the publisher README).")
    if result.version_id:
        print(f"  version id: {result.version_id}   (the replaced file stays in the bucket as an older version; Terraform keeps the last {cdn.VERSIONS_KEPT} by default)")
    else:
        print("  Warning: S3 gave no version id, so this bucket is not keeping versions and the manifest it replaced is gone. "
              "Check that the Terraform in infrastructure/terraform/ has been applied (it turns versioning on).")
    _put_signature(signer, document, client, bucket, args.site_id)
    print(f"Live at {live}")
    print(f"The CDN keeps no copy of manifests, and browsers check again at every page load ({cdn.CACHE_CONTROL}), so it is live now.")
    return 0


def _read_lf(path: Path, what: str) -> bytes:
    """A loader file's bytes. The hash in a site's tag is for exact bytes, so every machine must send the same ones:
    the LF copy git keeps."""
    try:
        body = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"{path}: cannot read the {what} ({exc.strerror or exc})") from None
    if b"\r\n" in body:
        raise ValueError(f"{path} has Windows line ends (CRLF): upload the LF copy that git keeps (see .gitattributes), "
                         "so the file and its hash are the same from every machine")
    return body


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


def _upload_loader(args: argparse.Namespace, s3_client: Any = None) -> int:
    """#40, #570: the full loader and the small first file, each as `loader/<name>.v<version>.js` (never changes) and as
    `loader/<name>.js` (the newest). The small file gets the full loader's versioned name and hash written in."""
    bucket = cdn.check_bucket_name(_setting(args.bucket, "WEBMCP_FORGE_CDN_BUCKET", "--bucket", "bucket name", "`terraform output -raw bucket` prints it"))
    base = cdn.cdn_base(_setting(args.cdn_url, "WEBMCP_FORGE_CDN_URL", "--cdn-url", "CDN address", "`terraform output -raw cdn_domain` prints it"))
    path = args.loader or default_loader()
    if path is None or not path.is_file():
        raise ValueError(f"{path or 'loader/webmcp-forge-loader.js'}: the loader file was not found: run from inside the repo or pass --loader")
    stub_path = path.with_name(f"{cdn.STUB_NAME}.js")
    if not stub_path.is_file():
        raise ValueError(f"{stub_path}: the small first file (#570) was not found next to the loader")
    body = _read_lf(path, "loader file")
    stub_text = _read_lf(stub_path, "small first file")
    # #719: only a file built from the source goes up, never one changed by hand or left behind by a source change
    src = path.parent / "src"
    if loader_build.build(src) != body:
        raise ValueError(f"{_label(path)} is not the build of {_label(src)}: run `uv run webmcp-forge-publish build-loader` first "
                         "(change the files in loader/src/, never the built file)")
    try:
        version = cdn.loader_version(body.decode("utf-8"))
        stub = cdn.fill_stub(stub_text.decode("utf-8"), version, cdn.integrity(body))
    except UnicodeDecodeError:
        raise ValueError(f"{path} or {stub_path} is not UTF-8 text") from None
    files = [(cdn.LOADER_NAME, body), (cdn.STUB_NAME, stub)]

    def tag(name: str, data: bytes) -> str:
        return (f'<script async src="{base}/{cdn.pinned_loader_key(version, name)}" integrity="{cdn.integrity(data)}" '
                'crossorigin="anonymous" data-site-id="YOUR-SITE-ID"></script>')

    print(f"Loader version {version} ({_label(path)}, {len(body):,} bytes; {_label(stub_path)}, {len(stub):,} bytes)")
    print(f"integrity of the full loader:      {cdn.integrity(body)}")
    print(f"integrity of the small first file: {cdn.integrity(stub)}")

    if args.dry_run:
        print("\nDry run: nothing was uploaded and AWS was not called. It would put")
        for name, _ in files:
            print(f"  s3://{bucket}/{cdn.pinned_loader_key(version, name)}   (never changes: Cache-Control: {cdn.LOADER_PINNED_CACHE}; "
                  "refused if that version holds other content)")
        for name, _ in files:
            print(f"  s3://{bucket}/{cdn.latest_loader_key(name)}   (the newest, for a tag with no version: Cache-Control: {cdn.LOADER_LATEST_CACHE})")
    else:
        client = s3_client if s3_client is not None else cdn.make_client(args.profile, args.region)
        try:
            results = cdn.upload_loader(client, bucket, files, version)
        except cdn.VersionTaken as exc:
            print(f"Refused: {exc}. Raise LOADER_VERSION in {_label(src)} (version {version} is taken), run "
                  "`uv run webmcp-forge-publish build-loader`, then run this again. No newest-file key was changed.", file=sys.stderr)
            return 3
        already = "Already on the CDN (this exact file, nothing was put):"
        print()
        for result in results:
            print(f"{'Uploaded' if result.pinned_put else already} s3://{bucket}/{result.pinned_key}")
        for result in results:
            print(f"{'Uploaded' if result.latest_put else already} s3://{bucket}/{result.latest_key}")
    print("\nThe script tag for a site: the small first file, which loads the full loader only in a browser with WebMCP (#570).")
    print("The browser runs only these exact files (put the site's id in data-site-id):")
    print(f"  {tag(cdn.STUB_NAME, stub)}")
    print("For a site that requires Trusted Types (the small file cannot add a tag there): the full loader's tag.")
    print(f"  {tag(cdn.LOADER_NAME, body)}")
    print(f'A tag with src="{base}/{cdn.latest_loader_key(cdn.STUB_NAME)}" and no integrity gets the newest loader instead '
          "(within 5 minutes of an upload).")
    return 0


class _Live:
    """What `rollback` and `off` need to know about the manifest they act on, worked out before any call to AWS."""

    def __init__(self, args: argparse.Namespace):
        self.site_id = args.site_id
        self.key = cdn.manifest_key(args.site_id)                # refuses an id that is not safe
        self.bucket = cdn.check_bucket_name(_setting(args.bucket, "WEBMCP_FORGE_CDN_BUCKET", "--bucket", "bucket name", "`terraform output -raw bucket` prints it"))
        self.target = f"s3://{self.bucket}/{self.key}"
        url = args.cdn_url if args.cdn_url is not None else os.environ.get("WEBMCP_FORGE_CDN_URL")
        # The address only decides whether the live URL is printed, so unlike `upload` these commands work without it
        # (in an emergency one thing less to look up), and a wrong one is no reason to stop either: they say so at the end.
        self.url, self.url_problem = None, None
        if url is not None and url.strip():
            try:
                self.url = cdn.live_url(url, args.site_id)
            except ValueError as exc:
                self.url_problem = str(exc)
        self.manifest_dir = args.manifest_dir or default_manifest_dir()    # may be None: it is only used to compare with git
        self.args = args

    def client(self, s3_client: Any) -> Any:
        return s3_client if s3_client is not None else cdn.make_client(self.args.profile, self.args.region)

    def finish(self, manifest: dict[str, Any], *, changed: bool = True) -> None:
        """The lines every change ends with: where it is live, when it takes effect, and how git now relates to it."""
        if self.url:
            _say(f"Live at {self.url}")
        if self.url_problem:
            _say(f"Note: the live address is not shown, because {self.url_problem}")
        if changed:
            _say("It takes effect at the next page load. A page that is open right now keeps the tools it already registered until it is reloaded.")
        for line in switch.git_note(self.site_id, manifest, self.manifest_dir):
            _say(line)


def _peek(client: Any, live: _Live, version: cdn.Version) -> dict[str, Any] | None:
    """The manifest in one version, or None when it cannot be read (a delete marker, no permission, not JSON). Only a help for the text."""
    if version.is_delete_marker:
        return None
    try:
        stored = cdn.read_object(client, live.bucket, live.site_id, version.version_id)
        return switch.parse_manifest(stored.body) if stored else None
    except (cdn.CdnError, ValueError):
        return None


def _describe(version: cdn.Version, manifest: dict[str, Any] | None) -> str:
    if version.is_delete_marker:
        return f"a delete marker from {switch.when(version.last_modified)} (the manifest was deleted, so no tools are live)"
    return f"version {version.version_id}, {switch.when(version.last_modified)}, {switch.tools_text(manifest)}"


def _show_history(client: Any, live: _Live, versions: list[cdn.Version]) -> int:
    _say(f"History of {live.target}: {len(versions)} entr{'y' if len(versions) == 1 else 'ies'}, newest first.")
    _say("The number is what `--to` takes: 1 is the version just before the live one, 2 the one before that.")
    for index, version in enumerate(versions):
        label = "live" if index == 0 else str(index)
        _say(f"  {label:<5} {_describe(version, _peek(client, live, version))}")
    _say(f"\nTo go back to one: webmcp-forge-publish rollback {live.site_id} --to N   (without --to, N is 1).")
    _say(f"The bucket keeps about the last {cdn.VERSIONS_KEPT} versions; older ones are removed by the Terraform lifecycle rule.")
    return 0


def _rollback(args: argparse.Namespace, s3_client: Any = None, kms_client: Any = None) -> int:
    live = _Live(args)
    if args.to is not None and args.to < 1:
        raise ValueError(f"--to {args.to}: the number must be 1 or more. 1 is the version just before the live one; `rollback {args.site_id} --list` shows them all")
    client = live.client(s3_client)
    versions = cdn.list_versions(client, live.bucket, args.site_id)
    if not versions:
        raise ValueError(f"{live.target} has no versions: nothing was uploaded for {args.site_id!r} yet (or the site id is wrong)")
    if args.list:
        return _show_history(client, live, versions)

    number = 1 if args.to is None else args.to
    now, older = versions[0], versions[1:]
    if number > len(older):
        raise ValueError(f"there is no version {number}: {live.target} has {len(versions)} entr{'y' if len(versions) == 1 else 'ies'}, so "
                         f"{'there is nothing older than the live one' if not older else f'--to can be 1 to {len(older)}'}. See `rollback {args.site_id} --list`")
    chosen = older[number - 1]
    if chosen.is_delete_marker:
        raise ValueError(f"number {number} is a delete marker (the manifest was deleted at that point), not a file to put back. Pick another with --to (see --list)")

    wanted = cdn.read_object(client, live.bucket, args.site_id, chosen.version_id)
    try:
        manifest = switch.parse_manifest(wanted.body)
    except ValueError as exc:
        return _refused(f"number {number} (version {chosen.version_id}) is {exc}")
    errors = check_manifest(manifest, expected_site_id=args.site_id, allow_no_tools=True)
    if errors:                                                # an old file the schema no longer accepts, or one from another site
        return _refused(f"number {number} (version {chosen.version_id}) is not a valid manifest for {args.site_id}:", errors)
    # The same bytes are not enough to stop: the live copy may lack the manifest headers (a hand upload), and the copy puts them right.
    if not now.is_delete_marker and chosen.etag and chosen.etag == now.etag and cdn.is_live(client, live.bucket, args.site_id, wanted.body):
        raise ValueError(f"number {number} holds the same file as the live one, so putting it back would change nothing. Pick another with --to (see --list)")

    current = _peek(client, live, now)
    _say(f"Live now:      {_describe(now, current)}")
    _say(f"Going back to: number {number}, {_describe(chosen, manifest)}")
    try:
        changes = tool_changes(current, manifest) if current is not None else ""
    except (KeyError, TypeError):
        changes = ""
    if changes:
        _say(f"What changes:  {changes}")
    if line := preview_change(current, manifest):
        _say(line)
    if args.dry_run:
        print(f"\nDry run: nothing was changed (S3 was only read). A real run copies version {chosen.version_id} over {live.target}, as a new live version on top.")
        print(_would_sign(args, live.target) + (" It first checks that this version was signed by that key." if _sign_key(args) else ""))
        return 0

    signer = _signer(args, kms_client)
    document = None
    if signer:
        # Only a version this key signed before is signed again: a file someone put in the bucket without the key must
        # not come back trusted. Its own signature is one of the older versions of the .sig.
        if not _signed_before(_trusted(signer, args), wanted.body, client, live.bucket, args.site_id):
            return _refused(f"number {number} (version {chosen.version_id}) has no good signature from KMS key {signer.key} (or a --trusted-key) "
                            "in the bucket, so it is not signed now: it may be a file someone put there without the key.",
                            ["It may also be one signed before a key rotation (pass the old key with --trusted-key), or one whose signature the "
                             f"bucket no longer keeps (it keeps about the last {cdn.VERSIONS_KEPT} of each).",
                             "Pick a version that was uploaded signed (see --list), or upload the file from git with --sign-key.",
                             f"To put it back unsigned anyway, {UNSIGNED_WAY}."])
        document = signer.signature_file(wanted.body)                       # the copy has exactly these bytes
    new_id = cdn.copy_version(client, live.bucket, args.site_id, chosen.version_id)
    print(f"\nDone: {live.target} is now a copy of version {chosen.version_id}.")
    print(f"  was live: {'nothing (a delete marker)' if now.is_delete_marker else 'version ' + now.version_id}")
    print(f"  live now: version {new_id or '(S3 gave no version id)'}")
    print("This command deleted nothing: every older version, the one you left included, is still in the bucket "
          f"(the bucket's own rule removes versions beyond the last {cdn.VERSIONS_KEPT}, a day after they were replaced).")
    print(f"To undo this, run `webmcp-forge-publish rollback {args.site_id}` (number 1 is now the version you left).")
    _put_signature(signer, document, client, live.bucket, args.site_id, "rollback")
    live.finish(manifest)
    return 0


def _refused(first: str, reasons: list[str] | None = None) -> int:
    print(_clean(f"Refused: {first}"), file=sys.stderr)
    for line in reasons or []:
        print(_clean(f"  {line}"), file=sys.stderr)
    print("Nothing was changed.", file=sys.stderr)
    return 3


def _off(args: argparse.Namespace, s3_client: Any = None, kms_client: Any = None) -> int:
    live = _Live(args)
    client = live.client(s3_client)
    stored = cdn.read_object(client, live.bucket, args.site_id)
    if stored is None:
        raise ValueError(f"nothing is live at {live.target}, so there is nothing to turn off. Check the site id "
                         f"(`rollback {args.site_id} --list` shows the history, if there is any)")
    try:
        manifest = switch.parse_manifest(stored.body)
    except ValueError as exc:
        return _refused(f"the live file {live.target} is {exc}, so it cannot be edited. The loader cannot read it either, so it registers nothing from it. "
                        f"To put a good one live, use `rollback {args.site_id}` or `upload {args.site_id}`.")
    if args.tool is None and manifest.get("tools") == []:
        print(f"Already off: {live.target} has no tools (version {stored.version_id}), so nothing was changed.")
        live.finish(manifest, changed=False)
        return 0
    new, removed = switch.turn_off(manifest, args.tool)       # ValueError: a tool that is not in the live manifest
    # The kill switch must not fail because of something else in a damaged manifest, and removing tools cannot make a
    # manifest that is live already any worse. So problems are reported and kept as they are, never a reason to stop.
    errors = check_manifest(new, expected_site_id=args.site_id, allow_no_tools=True)
    if errors:
        _say("Note: the live manifest has these problems. They were there already and are kept as they are (this command only removes tools):")
        for line in errors:
            _say(f"  {line}")

    _say(f"Live now: version {stored.version_id}, {switch.when(stored.last_modified)}, {switch.tools_text(manifest)}")
    _say(f"After:    {switch.tools_text(new)}")
    if args.dry_run:
        print(f"\nDry run: nothing was changed (S3 was only read). A real run puts the manifest above at {live.target}.")
        print(_would_sign(args, live.target) + (" It first checks that the live file was signed by that key." if _sign_key(args) else ""))
        return 0

    try:
        body = manifest_text(new).encode("utf-8")
    except UnicodeEncodeError:                                # a lone surrogate (\ud800) in a damaged manifest: write it escaped, as it was
        body = (json.dumps(new, indent=2) + "\n").encode("utf-8")
    signer = _signer(args, kms_client)
    document = None
    if signer:
        # The live file is signed again with tools removed only if this key signed it: a file someone put in the bucket
        # without the key must not come out of the kill switch trusted
        if not _signed_before(_trusted(signer, args), stored.body, client, live.bucket, args.site_id):
            return _refused(f"the live manifest {live.target} has no good signature from KMS key {signer.key} (or a --trusted-key), so a "
                            "version of it is not signed: it may be a file someone put there without the key.",
                            ["After a key rotation, pass the old key with --trusted-key.",
                             f"To turn the site off now, {UNSIGNED_WAY}. Then upload the file from git with --sign-key "
                             f"(`webmcp-forge-publish upload {args.site_id}`) and turn tools off from there."])
        document = signer.signature_file(body)
    new_id = cdn.put_manifest(client, live.bucket, args.site_id, body)
    if args.tool is None:
        print(f"\nDone: {live.target} has no tools now. The loader registers nothing for {args.site_id}.")
    else:
        _say(f"\nDone: turned off {', '.join(removed)} in {live.target}." + (" That was the last tool, so the site is off now." if not new["tools"] else ""))
    print(f"  was live: version {stored.version_id}")
    print(f"  live now: version {new_id or '(S3 gave no version id)'}")
    if new_id:
        print(f"To turn it back on, run `webmcp-forge-publish rollback {args.site_id}` (number 1 is the version that was live before this).")
    else:
        print("  Warning: S3 gave no version id, so this bucket is not keeping versions and the manifest it replaced is gone: `rollback` has nothing to go back to. "
              "To bring the tools back, upload the file from git (`webmcp-forge-publish upload`). Check that the Terraform in infrastructure/terraform/ has been applied (it turns versioning on).")
    _put_signature(signer, document, client, live.bucket, args.site_id, "off")
    live.finish(new)
    return 0


def _owner_page(args: argparse.Namespace) -> int:
    result, draft_hash = _read(args.scan_result)
    if not isinstance(result, dict):
        raise ValueError(f"{args.scan_result}: the file is not a JSON object")
    never = _read_json(args.record).get("never_touch", []) if args.record else []
    out = args.out or args.scan_result.parent / "owner.html"
    page = render_owner_page(result, draft_hash, never, shell_arg(str(args.scan_result)) or "<scan-result.json>", shell_arg(str(args.record or "site-record.json")) or "<site-record.json>")
    try:
        _write_atomic(out, page.encode("utf-8", errors="replace"))
    except OSError as exc:
        raise ValueError(f"{out}: cannot write the page ({exc.strerror or exc})") from None
    _say(f"Wrote {out}. Send it to the site owner; open it in a browser: {out.resolve().as_uri()}")
    return 0


def _sign_off(args: argparse.Namespace) -> int:
    _, draft_hash = _read(args.scan_result)
    if len(args.expect_sha256) < 8 or not draft_hash.startswith(args.expect_sha256.lower()):
        raise ValueError("the draft is not the one the owner read (its sha256 does not match --expect-sha256): build the owner page again")
    text = sign_off(args.record, args.name, draft_hash)
    try:
        _write_atomic(args.record, text.encode("utf-8"))
    except OSError as exc:
        raise ValueError(f"{args.record}: cannot write the site record ({exc.strerror or exc})") from None
    _say(f"Signed off by {args.name.strip()} in {args.record} (draft sha256 {draft_hash[:12]}).")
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
    page = render_page(drafts, generated_at=datetime.now().strftime("%Y-%m-%d %H:%M"), record=args.record)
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
        raise ValueError("cannot find the repo's infrastructure/ folder from here: run from inside the repo or pass --manifest-dir and --loader")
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


def _signing_key(args: argparse.Namespace, kms_client: Any = None) -> int:
    key = _sign_key(args)
    if key is None:
        raise ValueError("no KMS key: pass --sign-key or set WEBMCP_FORGE_SIGN_KEY (`terraform output -raw manifest_signing_key` prints the alias)")
    signer = sign.Signer(kms_client if kms_client is not None else sign.make_kms_client(args.profile, args.region), key)
    public = signer.public_key()
    print(f"KMS key: {key}")
    print(f"key id:  {sign.key_id(public)}")
    print("To make the loader check signatures made with it, add this line to MANIFEST_KEYS in loader/src/17-main.js, then run "
          "`uv run webmcp-forge-publish build-loader` (see packages/loader-tests/README.md, \"Signed manifests\"):")
    print(f"  {sign.loader_entry(public)}")
    print("From then on the loader registers nothing for a manifest without a good signature: upload every live manifest "
          "with --sign-key first.")
    return 0


def main(argv: list[str] | None = None, *, s3_client: Any = None, kms_client: Any = None) -> int:
    """Run one command. `s3_client` and `kms_client` are for tests: the AWS commands use them instead of building real clients."""
    try:
        args = _parser().parse_args(argv)
        if args.command in ("upload", "rollback", "off"):
            return {"upload": _upload, "rollback": _rollback, "off": _off}[args.command](args, s3_client, kms_client)
        if args.command == "upload-loader":
            return _upload_loader(args, s3_client)
        if args.command == "signing-key":
            return _signing_key(args, kms_client)
        return {"review": _review, "owner-page": _owner_page, "sign-off": _sign_off, "publish": _publish, "serve": _serve,
                "build-loader": _build_loader}[args.command](args)
    except ValueError as exc:
        print(_clean(f"error: {exc}"), file=sys.stderr)
        return 2
    except cdn.CdnError as exc:
        print(_clean(f"error: {exc}"), file=sys.stderr)
        return 5


if __name__ == "__main__":
    sys.exit(main())
