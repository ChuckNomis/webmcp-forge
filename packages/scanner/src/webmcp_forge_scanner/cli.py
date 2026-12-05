"""webmcp-forge-scan command line."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.paths import norm_path
from webmcp_forge_schema.permission import PermissionDenied, is_never_touch, load_permission
from webmcp_forge_schema.rescan import rescan_errors

from .payloads import redact_url
from .crawler import SITEMAP_MAX_BYTES, CrawlOptions, crawl, rate_limit_wait, why_no_page
from .robots import fetch_robots, robots_allows, robots_path, robots_rules
from .login import Login, LoginFailed, secret_password
from .rescan import run_rescans
from .repeats import collapse_repeated_forms, repeat_summary
from .sitemap import build_site_map, slim_repeated_reads, write_site_map

_SITE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
# The allowed range of the two branching caps (inclusive).
_BRANCH_LISTS_RANGE = (1, 10)
_BRANCH_OPTIONS_RANGE = (1, 20)
_PASSWORD_ENV = "WEBMCP_FORGE_LOGIN_PASSWORD"
# Exit code when the login failed (nothing written) or ended during the scan (the site-map is written).
EXIT_LOGIN = 5


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # never SystemExit out of main()
        raise ValueError(message)


def _no_values(message: str) -> str:
    """An "unrecognized arguments" error shows none of them: any of them may be a password
    (`--login-password SECRET`, `--login-password=SECRET`, a password that starts with dashes)."""
    prefix = "unrecognized arguments: "
    if not message.startswith(prefix):
        return message
    count = len(message[len(prefix):].split())
    return (f"{count} unrecognized argument{'s' if count != 1 else ''} (not shown: they may hold a "
            "password; there is no password flag, see --help)")


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="webmcp-forge-scan", description="Scan a website into a webmcp-forge site map.",
                exit_on_error=False,
                # No shortened flags: `--login-password SECRET` must be an error, not be read as
                # `--login-password-env SECRET` (then echoed in the "no such variable" message).
                allow_abbrev=False)
    p.add_argument("url", nargs="?", help="the site to scan (not with --rescan)")
    p.add_argument("--site-id", help="required unless --rescan")
    p.add_argument("--rescan", type=Path, metavar="SCAN_RESULT",
                   help="run the rescan_requests of an agent's draft (#56) against its site map and merge what they find into it, in place; read kinds run alone, write kinds also need --allow-mutations and write scope; kind explore is skipped (webmcp-forge-explore --rescan runs it)")
    p.add_argument("--only", metavar="IDS",
                   help="with --rescan: only these requests, comma-separated (r1,r3)")
    p.add_argument("--site-map", type=Path, metavar="FILE",
                   help="with --rescan: the site map to check and update (default: site-map.json next to the draft)")
    p.add_argument("--allow-mutations", action="store_true")
    p.add_argument("--probe-limits", action="store_true",
                   help="fill forms with a 1-character text to record the minimum length the site asks for: with --allow-mutations an accepted form is submitted once more; a form the scan does not send (no --allow-mutations, or Book now with --dry-run-irreversible) is clicked as a dry run, nothing sent, and its new page messages kept")
    p.add_argument("--retry-rejected", action="store_true",
                   help="with --allow-mutations: when a submitted form is rejected (400 or 422) and the answer names one of its fields, send it once more with another value for that field from a fixed list (tel, email, number, url, date)")
    p.add_argument("--dry-run-irreversible", action="store_true",
                   help="click Place order / Pay style buttons with every write refused, to record the request they would make")
    p.add_argument("--dry-press", action="store_true",
                   help="without --allow-mutations: press each 'mutating' plain button with every write refused and the page put back after, to record what it does and the write it would send (never an irreversible or auth button)")
    p.add_argument("--dry-auth", action="store_true",
                   help="press log-in, get-code and sign-up buttons and send their forms with fake values (a fake password too) while EVERY request they cause is refused, GET included, to record the request each one would send (not_sent); the site receives none of them; never a log-out or a payment (#459)")
    p.add_argument("--fill-dependent", action="store_true",
                   help="fill each form, look again, fill what the page added (select options, new fields) until nothing changes; never submits forms it would not submit anyway")
    p.add_argument("--branch-lists", type=int, default=CrawlOptions.branch_lists,
                   help=f"with --fill-dependent: at most this many lists (or dates) per form whose other options are tried ({_BRANCH_LISTS_RANGE[0]}-{_BRANCH_LISTS_RANGE[1]}, default {CrawlOptions.branch_lists})")
    p.add_argument("--branch-options", type=int, default=CrawlOptions.branch_options,
                   help=f"with --fill-dependent: at most this many options per list, the first one included ({_BRANCH_OPTIONS_RANGE[0]}-{_BRANCH_OPTIONS_RANGE[1]}, default {CrawlOptions.branch_options})")
    p.add_argument("--login-url", metavar="URL",
                   help="log in once before the scan on this page (a path like /login, or a full URL on the same site); needs --login-user")
    p.add_argument("--login-user", metavar="NAME",
                   help="the username or email to log in with; the password comes from --login-secret if given, else from the environment variable named by --login-password-env")
    p.add_argument("--login-password-env", metavar="VAR", default=_PASSWORD_ENV,
                   help=f"the environment variable that holds the password (default {_PASSWORD_ENV}); never pass a password on the command line")
    p.add_argument("--login-secret", metavar="NAME",
                   help="read the password from this AWS Secrets Manager secret (region eu-north-1, normal AWS credentials) instead of an environment variable; wins over --login-password-env")
    p.add_argument("--max-pages", type=int, default=CrawlOptions.max_pages)
    p.add_argument("--max-depth", type=int, default=CrawlOptions.max_depth)
    p.add_argument("--max-actions-per-page", type=int, default=CrawlOptions.max_actions_per_page)
    p.add_argument("--ignore-robots", action="store_true",
                   help="visit pages the site's robots.txt Disallow rules refuse (#387); needs --permission (the owner's sign-off), not with --rescan")
    p.add_argument("--permission", type=Path, metavar="FILE",
                   help="the site owner's permission file (site record: site, approved_by, date, optional scope, never_touch ...); needed for any host other than localhost, and a scan that writes (--allow-mutations, --dry-run-irreversible, --dry-press, --dry-auth, --probe-limits, --retry-rejected) needs \"scope\": \"write\" in it")
    p.add_argument("--never-touch", type=_touch_path, action="append", default=[], metavar="PATH",
                   help="never load or request this path or anything below it (/interaction-form), in this scan only; "
                        "added to the permission file's never_touch list (the file is not changed), never in "
                        "place of it; not /robots.txt; repeat for more (#446)")
    p.add_argument("--page-delay-ms", type=int, default=CrawlOptions.page_delay_ms,
                   help="pause before every page after the first, in ms (default %(default)s)")
    p.add_argument("--drawn-timeout-ms", type=int, default=CrawlOptions.drawn_timeout_ms,
                   help="most a page may take to draw itself before it is read, in ms (default %(default)s)")
    p.add_argument("--out", default="out")
    return p


def _err(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # never follow: any 3xx surfaces as HTTPError


def _reachable(url: str) -> str | None:
    """Return None if the server answers at all (any HTTP status), else a reason.
    Never follows redirects (a 3xx counts as reachable) and reads at most 4 KB. A rate-limit answer
    (429, or 503 with Retry-After) waits as the crawler would before its own load (#289)."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, method="GET"), timeout=10) as resp:
            resp.read(4096)
    except urllib.error.HTTPError as exc:
        headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
        wait = rate_limit_wait(exc.code, headers)
        if wait:
            print(f"the site answered {exc.code}: waiting {wait:g} s before the scan", file=sys.stderr)
            time.sleep(wait)
        return None
    except Exception as exc:
        return type(exc).__name__
    return None


def merge_summary(not_explored: list[dict]) -> str | None:
    """One line naming the routes that absorbed the most URLs, so a large merge is noticed."""
    into: Counter[str] = Counter()
    for item in not_explored:
        if item["reason"] != "duplicate_route":
            continue
        detail = item.get("detail", "")
        for prefix in ("same route as ", "redirected to "):
            if detail.startswith(prefix):
                into[urlsplit(detail[len(prefix):].split(" ")[0]).path or "/"] += 1   # a family's detail goes on after its route (#593)
    if not into:
        return None
    top = ", ".join(f"{path} x{n}" for path, n in into.most_common(3))
    return f"merged {into.total()} URLs into existing routes (top: {top})"


def _safe_target(url: str) -> str:
    """Drop URL userinfo and redact secret-looking query values."""
    parts = urlsplit(url)
    host = parts.netloc.rpartition("@")[2]
    return redact_url(urlunsplit(parts._replace(netloc=host)))


def _touch_path(text: str) -> str:
    """A --never-touch path: starts with "/", no query or fragment, and readable by the guard."""
    try:
        norm_path(text)
    except ValueError:
        text = ""
    if not text.startswith("/") or any(c in text for c in "?# ") or not text.isprintable():
        raise argparse.ArgumentTypeError("must be a path such as /contact (starts with /, no query)")
    return text


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except (ValueError, argparse.ArgumentError) as exc:
        _err(_no_values(str(exc)))
        return 2
    except SystemExit as exc:  # --help
        return 0 if exc.code in (0, None) else 2
    if args.ignore_robots and args.rescan is not None:
        _err("--ignore-robots goes with a normal scan, not with --rescan")
        return 2
    if args.never_touch and args.rescan is not None:
        _err("--never-touch goes with a normal scan, not with --rescan (put the path in the permission file)")
        return 2
    if args.ignore_robots and args.permission is None:
        _err("--ignore-robots needs --permission FILE (the site owner's sign-off), also on localhost")
        return 2
    if args.rescan is not None:
        return _rescan_main(args)
    if args.only or args.site_map:
        _err("--only and --site-map go with --rescan")
        return 2
    if not args.url or not args.site_id:
        _err("the url and --site-id are required (or --rescan SCAN_RESULT)")
        return 2
    parts = urlsplit(args.url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        _err("url must be an absolute http or https URL")
        return 2
    if not _SITE_ID.fullmatch(args.site_id):  # match() would let "abc\n" through ($ before \n)
        _err("--site-id must match ^[a-z0-9][a-z0-9-]{0,62}$")
        return 2
    if args.max_pages < 1 or args.max_depth < 0 or args.max_actions_per_page < 1 or args.page_delay_ms < 0 or args.drawn_timeout_ms < 0:
        _err("--max-pages and --max-actions-per-page must be >= 1, --max-depth, --page-delay-ms and --drawn-timeout-ms >= 0")
        return 2
    for flag, value, (low, high) in (("--branch-lists", args.branch_lists, _BRANCH_LISTS_RANGE),
                                     ("--branch-options", args.branch_options, _BRANCH_OPTIONS_RANGE)):
        if not low <= value <= high:
            _err(f"{flag} must be between {low} and {high}")
            return 2

    writes = (args.allow_mutations or args.dry_run_irreversible or args.dry_press or args.dry_auth or args.probe_limits
              or args.retry_rejected)
    try:
        record = load_permission(args.permission, args.url, needs_write=writes)
    except PermissionDenied as exc:
        _err(f"no permission: {exc}")
        return 2

    login = None
    if args.login_url or args.login_user or args.login_secret is not None:
        if not (args.login_url and args.login_user):
            _err("--login-url and --login-user go together")
            return 2
        login_url = urljoin(args.url, args.login_url)
        lparts = urlsplit(login_url)
        if lparts.scheme not in ("http", "https") or (lparts.scheme, lparts.netloc.lower()) !=                 (parts.scheme, parts.netloc.lower()):
            _err("--login-url must be on the same site as the url (same scheme, host and port)")
            return 2
        if args.login_secret == "":
            _err("--login-secret needs a secret name")
            return 2
        if args.login_secret is not None:
            try:
                password = secret_password(args.login_secret)
            except ValueError as exc:  # never holds the secret value
                _err(str(exc))
                return 2
        else:
            password = os.environ.get(args.login_password_env, "")
        if not password:
            _err(f"--login-user needs the password in the environment variable {args.login_password_env}"
                 if args.login_secret is None else "the login secret is empty")
            return 2
        login = Login(url=login_url, username=args.login_user, password=password)

    touch = (*(record or {}).get("never_touch", ()), *args.never_touch)
    if is_never_touch(touch, args.url):
        _err("the start URL is under a never_touch path of the permission file or --never-touch")
        return 2
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    if is_never_touch(tuple(args.never_touch), robots_url):   # it would skip robots.txt's rules: wider, not narrower
        _err("--never-touch may not cover /robots.txt")
        return 2
    if not args.ignore_robots:   # #387: before the reachability GET below, which sends the start URL
        text = "" if is_never_touch(touch, robots_url) else fetch_robots(robots_url, SITEMAP_MAX_BYTES)
        if text is None:
            _err("the site's robots.txt could not be read (a 5xx or no answer), so every page counts as refused")
            return 3
        rules = robots_rules(text)
        for name, url in (("the start URL", args.url), ("--login-url", login.url if login else None)):
            if url and not robots_allows(rules, robots_path(url)):
                _err(f"{name} is refused by the site's robots.txt (--ignore-robots with --permission visits it)")
                return 2
    reason = _reachable(args.url)
    if reason:
        _err(f"target unreachable ({reason})")
        return 3
    opts = CrawlOptions(max_pages=args.max_pages, max_depth=args.max_depth,
                        max_actions_per_page=args.max_actions_per_page,
                        page_delay_ms=args.page_delay_ms,
                        drawn_timeout_ms=args.drawn_timeout_ms,
                        allow_mutations=args.allow_mutations,
                        dry_run_irreversible=args.dry_run_irreversible,
                        dry_press=args.dry_press,
                        dry_auth=args.dry_auth,
                        probe_limits=args.probe_limits,
                        retry_rejected=args.retry_rejected,
                        fill_dependent=args.fill_dependent,
                        branch_lists=args.branch_lists,
                        branch_options=args.branch_options,
                        login=login,
                        never_touch=touch, read_posts=tuple((record or {}).get("read_posts", ())),
                        ignore_robots=args.ignore_robots)
    started = datetime.now(timezone.utc)
    try:
        result = crawl(args.url, opts)
    except LoginFailed as exc:  # the message never holds the username or the password
        _err(f"login failed: {exc}; nothing written (the login is tried once, never again)")
        return EXIT_LOGIN
    except Exception as exc:
        _err(f"scan failed: {type(exc).__name__}")
        return 1
    if not result.pages:
        why = why_no_page(result, args.url)
        _err(f"target unreachable (start page did not load{': ' + why if why else ''})")
        return 3
    site_map = build_site_map(result, site_id=args.site_id, target_url=_safe_target(args.url), opts=opts,
                              started_at=started, finished_at=datetime.now(timezone.utc))
    try:
        path = write_site_map(site_map, Path(args.out))
    except ValueError as exc:
        _err(str(exc))
        return 4
    print(f"scanned {len(result.pages)} pages, {len(result.forms)} forms, "
          f"{len(result.actions)} actions, {len(result.requests)} requests")
    if summary := merge_summary(result.not_explored):
        print(summary)
    if summary := repeat_summary(site_map["forms"]):
        print(summary)
    if result.site_tools:  # #320: a tool of ours with one of these names would clash
        names = ", ".join(t["name"] for t in result.site_tools)
        print(f"the site registers {len(result.site_tools)} WebMCP tools of its own: {names}")
    print(f"wrote {path}")
    if result.login_lost:
        left = sum(1 for n in result.not_explored if n["reason"] == "login_lost")
        _err(f"the login ended during the scan; the scan stopped early ({left} entries marked login_lost)")
        return EXIT_LOGIN
    return 0


def _read_json(path: Path, what: str) -> dict | None:
    try:
        doc = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        _err(f"cannot read {what} {path}: {type(exc).__name__}")
        return None
    if not isinstance(doc, dict):
        _err(f"{what} {path} is not a JSON object")
        return None
    return doc


def _rescan_main(args: argparse.Namespace) -> int:
    """webmcp-forge-scan --rescan: every check runs before any network access (#56)."""
    if args.url or args.site_id:
        _err("--rescan takes no url and no --site-id: they come from the site map")
        return 2
    doc = _read_json(args.rescan, "draft")
    site_map_path = args.site_map or args.rescan.parent / "site-map.json"
    site_map = _read_json(site_map_path, "site map") if doc is not None else None
    if doc is None or site_map is None:
        return 2
    for kind, value, path in (("scan-result", doc, args.rescan), ("site-map", site_map, site_map_path)):
        if problems := validate_doc(kind, value):
            _err(f"{path} is not a valid {kind}: {problems[0]}")
            return 2
    items = doc.get("rescan_requests") or []
    if not items:
        _err(f"{args.rescan} has no rescan_requests")
        return 2
    errors = rescan_errors(doc, site_map)
    if any("rescan_site_map_sha256" in e for e in errors):
        _err(f"{errors[0]}; nothing was run")
        return 2
    if args.only:
        wanted = [x.strip() for x in args.only.split(",") if x.strip()]
        unknown = [x for x in wanted if x not in {i["id"] for i in items}]
        if unknown:
            _err(f"--only names requests that are not in the draft: {', '.join(unknown)}")
            return 2
        items = [i for i in items if i["id"] in wanted]
    # #375: an experiment needs a browser and a model, not the crawler
    if explore := [i["id"] for i in items if i["kind"] == "explore"]:
        print(f"skipped {', '.join(explore)}: kind explore runs with webmcp-forge-explore --rescan", file=sys.stderr)
        items = [i for i in items if i["kind"] != "explore"]
        if not items:
            _err("no rescan request for the scanner: kind explore runs with webmcp-forge-explore --rescan")
            return 2
    bad = {e.split(":", 2)[1].removeprefix(" rescan ") for e in errors}
    for e in errors:
        print(f"refused: {e}", file=sys.stderr)
    items = [i for i in items if i["id"] not in bad]
    if not items:
        _err("no rescan request passed the check; nothing was run")
        return 2
    target = site_map["scan"]["target_url"]
    try:
        record = load_permission(args.permission, target)
    except PermissionDenied as exc:
        _err(f"no permission: {exc}")
        return 2
    # No reachability probe here: it would be a request outside the crawl's guard (a never_touch
    # start page, for one). Each rescan loads only its own checked target.
    before = site_map_path.read_text("utf-8")
    log = run_rescans(site_map, items, allow_mutations=args.allow_mutations, record=record,
                      list_sha256=doc["rescan_site_map_sha256"])
    if not any(e["status"] == "done" for e in log) and any(
            e["detail"].startswith(("the page did not load", "scan failed")) for e in log):
        for entry in log:
            print(f"{entry['rescan_id']} {entry['kind']} {entry['target']}: {entry['status']} - {entry['detail']}")
        _err("no rescan could load its page (is the site running?); nothing written")
        return 3
    collapse_repeated_forms(site_map)  # a page rescan of a listing page adds its card copies again (#246)
    slim_repeated_reads(site_map["requests"])  # and the reads every page loads (#369)
    if problems := validate_doc("site-map", site_map):
        _err(f"the merged site map is not valid ({problems[0]}); nothing written")
        return 4
    backup = site_map_path.with_name("site-map.before-rescan.json")
    backup.write_text(before, encoding="utf-8")
    site_map_path.write_text(json.dumps(site_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for entry in log:
        print(f"{entry['rescan_id']} {entry['kind']} {entry['target']}: {entry['status']} - {entry['detail']}")
    print(f"wrote {site_map_path} (the old one is {backup.name}); run the agent again on it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
