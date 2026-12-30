"""webmcp-forge-explore: explore a website in a Chrome of its own and write site-map.json.

Example:
    webmcp-forge-explore http://localhost:8090 --site-id golden --model MODEL_ID
    # out/golden/site-map.json, explorer-log.jsonl, explorer-transcript.json,
    # explorer-state.sqlite and explorer-run.json are written

Order (a refused run writes nothing): read the options -> check the URL, site id, provider and
model, limits -> the permission file -> the --login-* options -> the seed -> the saved run (--resume
must match it; without --resume a saved run is never overwritten) -> make the model -> print the
budget (stderr) -> start Chrome
-> start the recorder -> log in (with --login-user) -> (one asyncio.run) DevTools MCP tools, the graph, close the tools -> stop the recorder -> close
Chrome. The last three steps always run, also on an error or Ctrl+C.

Exit codes: 0 finished (a budget stop counts, and the last line says why it stopped; failed tasks
are listed on stderr when at least one task was done), 1 the agent failed, every task that ran
failed, or Ctrl+C, 2 bad input, 4 Chrome, DevTools MCP or the recorder could not start, 5 the
login failed (nothing explored).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urljoin, urlsplit

from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.tools import BaseTool, StructuredTool
from webmcp_forge_drafter.cli import (BASE_URL_HELP, PROVIDER_HELP, PROVIDERS, SITE_ID_RE, base_url_from,
                                       default_temperature, factory_args, make_llm)
from webmcp_forge_scanner.login import Login, LoginFailed, secret_password
from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.rescan import rescan_errors, same_origin_url

from .browser import ChromeProcess
from .graph import build_graph
from .guard import Guard, same_site
from .irreversible import irreversible_forms
from .paths import norm_path
from .identity import make_identity
from .mcp import load_devtools_tools
from .nodes import DEFAULT_MAX_STEPS, MODEL_STOP, Deps

RESCAN_MAX_STEPS = 15   # --rescan: one small experiment per task (#375)
from webmcp_forge_schema.permission import LOCAL_HOSTS, PermissionDenied, load_permission
from webmcp_forge_schema.model_env import with_old_names
from .recorder import Recorder

PASSWORD_ENV = "WEBMCP_FORGE_LOGIN_PASSWORD"   # the scanner's default too
from .redact import MIN_TYPED, display_url
from .runner import (ResumeMismatch, check_resume, make_checkpointer, resume_state, run_explorer,
                     write_run_meta)
from .state import new_state

DEFAULT_MAX_WRITES = 30
DEFAULT_MAX_TOKENS = 8_000_000   # a forgotten --max-tokens still stops the run (#248)
DEFAULT_ACTION_DELAY_MS = 1000
DEFAULT_EMAIL_DOMAIN = "example.com"
MODEL_MAX_TOKENS = 16000   # most tokens the model may write in one answer (not the run budget)
STATE_FILE = "explorer-state.sqlite"
LOG_FILE = "explorer-log.jsonl"


class _StartFailed(Exception):
    """Chrome, DevTools MCP or the recorder could not start (exit 4)."""


class _LoginFailed(Exception):
    """--login-user: the site did not accept the login (exit 5). Never holds the password."""


def _err(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)


def _redacted(text) -> str:
    """One line of model or error text, redacted like the transcript (URLs, headers, cards)."""
    from .transcript import redact_text
    return " ".join(redact_text(str(text or "")).split())[:200]


def _whole_number(low: int):
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            value = low - 1
        if value < low:
            raise argparse.ArgumentTypeError(f"must be a whole number of {low} or more, not {text!r}")
        return value
    return parse


def _path(text: str) -> str:
    """A --never-send path: starts with "/", at most 100 characters, no query or fragment."""
    bad = not text.startswith("/") or len(text) > 100 or any(c in text for c in "?# ") or not text.isprintable()
    try:
        norm_path(text)   # the guard must be able to read it
    except ValueError:
        bad = True
    if bad:
        raise argparse.ArgumentTypeError("must be a path such as /contact (starts with /, no query, "
                                         "at most 100 characters)")
    return text


def _rule(text: str) -> str:
    """A --rule: one line of 1 to 200 characters."""
    text = " ".join(text.split())
    if not 1 <= len(text) <= 200:
        raise argparse.ArgumentTypeError("must be one line of 1 to 200 characters")
    return text


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        """No error shows an argument's value: one may be a password typed on the command line by
        mistake (there is no password flag). "unrecognized arguments: a b" -> "2 unrecognized
        arguments (not shown ...)"; a quoted value ('x') -> '...'."""
        prefix = "unrecognized arguments: "
        if message.startswith(prefix):
            n = len(message[len(prefix):].split())
            message = (f"{n} unrecognized argument{'s' if n != 1 else ''} (not shown: they may "
                       "hold a password; there is no password flag, see --help)")
        else:
            message = re.sub(r"'[^']*'", "'...'", message)
        super().error(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="webmcp-forge-explore", allow_abbrev=False,
        description="Explore a website in a Chrome of its own (an AI agent drives it through "
                    "DevTools MCP) and write <out>/<site_id>/site-map.json with steps and flows.")
    p.add_argument("url", help="the site to explore (http or https)")
    p.add_argument("--site-id", required=True, metavar="ID",
                   help="short name for the output folder: ^[a-z0-9][a-z0-9-]{0,62}$")
    p.add_argument("--permission", type=Path, metavar="FILE",
                   help="the owner's permission file (site, approved_by, date, optional scope, never_touch ...); needed for any "
                        "host other than localhost or 127.0.0.1")
    p.add_argument("--seed", type=Path, metavar="SITE_MAP",
                   help="a scanner's site-map.json of the same site: the explorer adds to it")
    p.add_argument("--rescan", type=Path, metavar="SCAN_RESULT",
                   help="run only the agent's experiments (rescan_requests of kind explore, #375) of this draft, "
                        "one task each, no plan and no new tasks; the seed defaults to the site-map.json next to it")
    p.add_argument("--resume", action="store_true",
                   help="continue the saved run in the output folder (same site id, URL, model)")
    p.add_argument("--provider", choices=PROVIDERS, default=None, help=PROVIDER_HELP)
    p.add_argument("--base-url", metavar="URL", help=BASE_URL_HELP)
    p.add_argument("--model", metavar="ID", help="model id (or env WEBMCP_FORGE_MODEL)")
    p.add_argument("--profile", metavar="NAME",
                   help="AWS profile (default: the normal AWS credential chain)")
    p.add_argument("--max-steps-per-task", type=_whole_number(1), default=None,
                   metavar="N", help=f"agent steps per task (default: {DEFAULT_MAX_STEPS}, "
                                     f"{RESCAN_MAX_STEPS} with --rescan)")
    p.add_argument("--max-tokens", type=_whole_number(0), default=DEFAULT_MAX_TOKENS, metavar="N",
                   help=f"tokens for the whole run; 0 for no limit (default: {DEFAULT_MAX_TOKENS})")
    p.add_argument("--max-minutes", type=_whole_number(1), metavar="N",
                   help="minutes for the whole run (default: no limit)")
    p.add_argument("--max-writes", type=_whole_number(0), default=DEFAULT_MAX_WRITES, metavar="N",
                   help=f"writes (POST, PUT, ...) the guard lets through; then it blocks every "
                        f"write (default: {DEFAULT_MAX_WRITES})")
    p.add_argument("--never-send", type=_path, action="append", default=[], metavar="PATH",
                   help="a path no write may go to, on any host, also below it (e.g. /contact); "
                        "repeat for more; the agent is told")
    p.add_argument("--rule", type=_rule, action="append", default=[], metavar="TEXT",
                   help="a rule for the agent, in the plan and every task (e.g. \"never send a "
                        "newsletter form\"); repeat for more (at most 10); followed by the model, "
                        "not checked in code")
    p.add_argument("--action-delay-ms", type=_whole_number(0), default=DEFAULT_ACTION_DELAY_MS,
                   metavar="N", help=f"pause after each browser tool call "
                                     f"(default: {DEFAULT_ACTION_DELAY_MS})")
    p.add_argument("--email-domain", default=DEFAULT_EMAIL_DOMAIN, metavar="D",
                   help=f"domain of the fake email typed into forms "
                        f"(default: {DEFAULT_EMAIL_DOMAIN})")
    p.add_argument("--login-url", metavar="URL",
                   help="log in once before the agent starts, on this page (a path like /login or "
                        "a full URL on the same site); needs --login-user; localhost only")
    p.add_argument("--login-user", metavar="NAME",
                   help="the username or email of a test account; the password comes from the "
                        "environment variable named by --login-password-env")
    p.add_argument("--login-password-env", metavar="VAR", default=PASSWORD_ENV,
                   help=f"the environment variable that holds the password (default: {PASSWORD_ENV})")
    p.add_argument("--login-secret", metavar="NAME",
                   help="read the password from this AWS Secrets Manager secret instead of the "
                        "environment variable (it wins if both are set)")
    p.add_argument("--out", type=Path, default=Path("out"), metavar="DIR",
                   help="output folder; files go to DIR/<site_id>/ (default: out)")
    return p


def with_action_delay(tools: list, delay_ms: int, *,
                      sleep: Callable[[float], Awaitable] = asyncio.sleep) -> list:
    """The same tools (names, descriptions, schemas); each call is followed by a pause of
    `delay_ms`, so the site is not hit faster than a person would. 0 = the tools unchanged."""
    if delay_ms <= 0:
        return list(tools)
    seconds = delay_ms / 1000

    def wrap(tool: BaseTool) -> BaseTool:
        async def run(**kwargs):
            try:
                return await tool.ainvoke(kwargs)
            finally:
                await sleep(seconds)
        return StructuredTool.from_function(coroutine=run, name=tool.name,
                                            description=tool.description,
                                            args_schema=tool.args_schema, infer_schema=False)

    return [wrap(t) for t in tools]


CLEAR_TIMEOUT = 60.0   # seconds; a CDP call that hangs longer is given up


def _clear_site_data_now(cdp_url: str, origin: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(cdp_url)
        try:
            context = browser.contexts[0]
            # Storage.clearDataForOrigin fails on the browser session ("Internal error");
            # it works on a page's session (any page: storage belongs to the origin).
            made = None if context.pages else context.new_page()
            page = made or context.pages[0]
            try:
                session = context.new_cdp_session(page)
                session.send("Storage.clearDataForOrigin",
                             {"origin": origin, "storageTypes": "all"})
                session.detach()
            finally:
                if made is not None:
                    made.close()   # the tab we opened only for this
            browser_session = browser.new_browser_cdp_session()
            browser_session.send("Storage.clearCookies")   # every cookie of our own Chrome
            browser_session.detach()
        finally:
            browser.close()   # a CDP connection: this disconnects, Chrome keeps running


def clear_site_data(cdp_url: str, origin: str, *, timeout: float = CLEAR_TIMEOUT) -> None:
    """Delete cookies and storage of `origin` in our Chrome (a fresh visitor).

    Runs on its own daemon thread with its own Playwright connection: the caller may be inside an
    event loop, and one sync Playwright is allowed per thread. If it takes longer than `timeout`
    seconds, TimeoutError is raised and the thread is left behind (a daemon: it cannot keep the
    program alive). Only our Chrome is touched."""
    done = threading.Event()
    failure: list[BaseException] = []

    def work() -> None:
        try:
            _clear_site_data_now(cdp_url, origin)
        except BaseException as exc:
            failure.append(exc)
        finally:
            done.set()

    threading.Thread(target=work, name="webmcp-forge-clear-site-data", daemon=True).start()
    if not done.wait(timeout):
        raise TimeoutError(f"clearing the site data took longer than {timeout:g} s")
    if failure:
        raise failure[0]


def read_login(args) -> Login | None:
    """The --login-* options as a Login, or None. ValueError when they are wrong; the message
    never holds the password."""
    if not (args.login_url or args.login_user or args.login_secret is not None):
        return None
    if not (args.login_url and args.login_user):
        raise ValueError("--login-url and --login-user go together")
    host = (urlsplit(args.url).hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise ValueError(f"--login-url works only on localhost for now, not on {host}")
    login_url = urljoin(args.url, args.login_url)
    if not Guard(args.url).is_same_site(login_url):
        raise ValueError("--login-url must be on the same site as the url (same scheme, host "
                         "and port)")
    if args.login_secret == "":
        raise ValueError("--login-secret needs a secret name")
    password = (secret_password(args.login_secret) if args.login_secret is not None
                else os.environ.get(args.login_password_env, ""))   # ValueError: never the value
    # The variable's name is shown only when it is the default: a password typed by mistake as
    # --login-password-env SECRET must not come back in the message.
    where = (PASSWORD_ENV if args.login_password_env == PASSWORD_ENV
             else "named by --login-password-env")
    if not password and args.login_secret is not None:
        raise ValueError("the login secret is empty")
    if not password:
        raise ValueError(f"--login-user needs the password in the environment variable {where}")
    if len(password.strip()) < MIN_TYPED or len(args.login_user.strip()) < MIN_TYPED:
        raise ValueError(f"the --login-user name and the password need at least {MIN_TYPED} "
                         "characters (a shorter one could not be scrubbed from the output)")
    return Login(url=login_url, username=args.login_user, password=password)


def clear_then_log_in(cdp_url: str, origin: str, recorder, login: Login | None):
    """The agent's clear_site_data: clear, then log in again (the login already worked once)."""
    def clear() -> None:
        clear_site_data(cdp_url, origin)
        if login is not None:
            recorder.log_in(login)
    return clear


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}"


async def _explore(args, *, llm, model_id: str, cdp_url: str, guard, recorder, identity,
                   permission, seed, site_dir: Path, browser_tools_factory,
                   login: Login | None = None, experiments: tuple[dict, ...] = ()) -> dict:
    """Load the DevTools tools, run (or resume) the graph, close the tools in this same task."""
    try:
        tools, close = await browser_tools_factory(cdp_url)
    except Exception as exc:
        raise _StartFailed(f"DevTools MCP could not start: {type(exc).__name__}: {exc}") from exc
    try:
        limits = {"max_steps_per_task": args.max_steps_per_task, "max_tokens": args.max_tokens,
                  "max_minutes": args.max_minutes, "max_writes": args.max_writes,
                  "action_delay_ms": args.action_delay_ms}
        deps = Deps(llm=llm, browser_tools=with_action_delay(tools, args.action_delay_ms),
                    recorder=recorder, guard=guard, clock=time.time, limits=limits,
                    base_site_map=seed,
                    clear_site_data=clear_then_log_in(cdp_url, _origin(args.url), recorder, login),
                    out_dir=site_dir, permission=permission, target_url=args.url,
                    logged_in=login is not None, rules=tuple(args.rule),
                    never_send=tuple(args.never_send), experiments=experiments)
        thread_id = args.site_id
        async with make_checkpointer(site_dir / STATE_FILE) as saver:
            state = None
            if args.resume:
                state = await resume_state(build_graph(deps, checkpointer=saver), thread_id)
                if state is None:
                    print("nothing was saved yet: starting the run again", file=sys.stderr)
            if state is not None:
                return await run_explorer(deps, None, checkpointer=saver, thread_id=thread_id)
            write_run_meta(site_dir, site_id=args.site_id, target_url=args.url, model=model_id,
                           login=login is not None, never_send=tuple(args.never_send),
                           rules=tuple(args.rule), seed=seed, experiments=experiments)
            # The state (saved in SQLite) gets the redacted URL; the exact one stays in deps.
            state = new_state(args.site_id, display_url(args.url), identity)
            return await run_explorer(deps, state, checkpointer=saver, thread_id=thread_id)
    finally:
        await close()


def _experiments(path: Path, seed: dict) -> tuple[dict, ...] | None:
    """The draft's checked explore requests (#375) as {"id", "goal", "url", "list_sha256"}; None (and
    the reason printed) when there is none to run. The same checks as webmcp-forge-scan --rescan."""
    try:
        draft = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _err(f"cannot read the draft: {exc}")
        return None
    if problems := validate_doc("scan-result", draft):
        _err(f"{path} is not a valid scan-result: {problems[0]}")
        return None
    errors = rescan_errors(draft, seed)
    if any("rescan_site_map_sha256" in e for e in errors):
        _err(f"{errors[0]}; nothing was run")
        return None
    for e in errors:
        print(f"refused: {e}", file=sys.stderr)
    bad = {e.split(":", 2)[1].removeprefix(" rescan ") for e in errors}
    base = seed["scan"]["target_url"]
    out = tuple({"id": i["id"], "goal": i["reason"], "url": same_origin_url(i["target"]["url"], base),
                 "list_sha256": draft["rescan_site_map_sha256"]}
                for i in draft.get("rescan_requests") or [] if i["kind"] == "explore" and i["id"] not in bad)
    if not out:
        _err(f"{path} has no explore request that passed the check; nothing was run")
    return out or None


def main(argv: list[str] | None = None, *, llm_factory=make_llm,
         browser_tools_factory=load_devtools_tools) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:   # --help (0) or an argparse error (2, already printed)
        return 0 if exc.code in (0, None) else 2
    if len(args.rule) > 10:
        _err("at most 10 --rule options")
        return 2

    try:   # one check for every way the URL can be wrong, before anything else is done
        parts = urlsplit(args.url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("not an absolute http or https URL")
        parts.port   # raises ValueError for "http://host:bad/"
    except ValueError:
        _err(f"url must be an absolute http or https URL, not {display_url(args.url)!r}")
        return 2
    if not SITE_ID_RE.fullmatch(args.site_id):   # fullmatch: "abc\n" must not pass
        _err("--site-id must match ^[a-z0-9][a-z0-9-]{0,62}$")
        return 2
    provider = args.provider or os.environ.get("WEBMCP_FORGE_PROVIDER") or "bedrock"
    if provider not in PROVIDERS:
        _err(f"unknown provider {provider!r} in WEBMCP_FORGE_PROVIDER "
             f"(use one of: {', '.join(PROVIDERS)})")
        return 2
    model_id = args.model or os.environ.get("WEBMCP_FORGE_MODEL")
    if not model_id:
        _err(with_old_names("model id required (--model or WEBMCP_FORGE_MODEL)"))
        return 2
    try:
        base_url = base_url_from(args.base_url, provider)
    except ValueError as exc:
        _err(str(exc))
        return 2
    try:
        permission = load_permission(args.permission, args.url)
    except PermissionDenied as exc:
        _err(f"no permission: {exc}")
        return 2
    if permission and permission["scope"] != "write" and args.max_writes:
        print(f"note: the permission file has read scope: --max-writes {args.max_writes} becomes 0 "
              '(add "scope": "write" to allow writes)', file=sys.stderr)
        args.max_writes = 0
    # The record's never_touch paths join --never-send (writes, resume check, the agent is told);
    # the guard also refuses reads of them.
    never_touch = tuple((permission or {}).get("never_touch", ()))
    args.never_send = [*args.never_send, *(p for p in never_touch if p not in args.never_send)]

    try:
        login = read_login(args)
    except ValueError as exc:
        _err(str(exc))
        return 2

    if args.max_steps_per_task is None:
        args.max_steps_per_task = RESCAN_MAX_STEPS if args.rescan is not None else DEFAULT_MAX_STEPS
    if args.rescan is not None and args.seed is None:   # the site map the agent read
        args.seed = args.rescan.parent / "site-map.json"
    seed = None
    if args.seed is not None:
        try:
            seed = json.loads(args.seed.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            _err(f"cannot read the seed site map: {exc}")
            return 2
        problems = validate_doc("site-map", seed)
        if problems:
            _err("the seed is not a valid site map: " + "; ".join(map(str, problems[:5])))
            return 2
        # The merged map takes this run's target_url: a seed from another site would have its
        # pages, forms and requests rebound to this one (tools, writes too, on the wrong site).
        seed_url = seed["scan"]["target_url"]
        if not same_site(args.url, seed_url):
            _err(f"the seed site map is from {display_url(seed_url)}, not from the explored site "
                 f"{display_url(args.url)} (scheme, host and port must match; www. is ignored)")
            return 2

    experiments: tuple[dict, ...] = ()
    if args.rescan is not None:
        experiments = _experiments(args.rescan, seed)
        if experiments is None:
            return 2
        print(f"experiments: {', '.join(e['id'] for e in experiments)}", file=sys.stderr)

    site_dir = args.out / args.site_id
    # The run writes its site map there: over the seed the draft's hash is bound to, so a --resume
    # after a budget stop could not check the list again (Codex)
    if args.rescan is not None and (site_dir / "site-map.json").resolve() == args.seed.resolve():
        _err(f"--rescan would write over its seed {args.seed}: give another --out")
        return 2
    if args.resume:
        if not (site_dir / STATE_FILE).exists():
            _err(f"nothing to resume: no {STATE_FILE} in {site_dir}")
            return 2
        try:
            check_resume(site_dir, site_id=args.site_id, target_url=args.url, model=model_id,
                         login=login is not None, never_send=tuple(args.never_send),
                         rules=tuple(args.rule), seed=seed, experiments=experiments)
        except ResumeMismatch as exc:
            _err(str(exc))
            return 2
    elif (site_dir / STATE_FILE).exists():
        _err(f"{site_dir} already holds a saved run: add --resume to continue it, or choose "
             "another --out")
        return 2

    try:
        llm = llm_factory(model_id, args.profile, max_tokens=MODEL_MAX_TOKENS,
                          temperature=default_temperature(provider), **factory_args(provider, base_url))
    except (BotoCoreError, ClientError, ValueError) as exc:
        _err(f"{provider} error: cannot create the model client: {exc}")
        return 1

    args.max_tokens = args.max_tokens or None   # 0 = no limit
    tokens = f"{args.max_tokens} tokens (--max-tokens 0 for no limit)" if args.max_tokens         else "no token limit"
    minutes = f"{args.max_minutes} minutes" if args.max_minutes else "no time limit"
    print(f"budget: {tokens}, {minutes}", file=sys.stderr)

    # Nothing was written so far. From here on the run owns Chrome and the recorder.
    identity = make_identity(args.site_id, args.email_domain)
    guard = Guard(args.url, max_writes=args.max_writes, irreversible_forms=irreversible_forms(seed),
                  never_send=tuple(args.never_send), never_touch=never_touch,
                  read_posts=tuple((permission or {}).get("read_posts", ())))
    chrome = ChromeProcess(blocked_hosts=guard.extra_payment_hosts)
    recorder = None
    interrupted = False   # Ctrl+C while the recorder stopped (after the run itself ended)
    try:
        try:
            cdp_url = chrome.start()
        except Exception as exc:
            raise _StartFailed(f"Chrome could not start: {exc}") from exc
        recorder = Recorder(cdp_url, guard, site_dir / LOG_FILE, identity=identity)
        try:
            recorder.start()
        except Exception as exc:
            raise _StartFailed(f"the recorder could not start: {exc}") from exc
        if login is not None:
            try:
                recorder.log_in(login)
            except LoginFailed as exc:
                raise _LoginFailed(str(exc)) from None
        final = asyncio.run(_explore(
            args, llm=llm, model_id=model_id, cdp_url=cdp_url, guard=guard, recorder=recorder,
            identity=identity, permission=permission, seed=seed, site_dir=site_dir,
            browser_tools_factory=browser_tools_factory, login=login, experiments=experiments))
    except _StartFailed as exc:
        _err(str(exc))
        return 4
    except _LoginFailed as exc:
        _err(f"login failed: {exc}; nothing explored (the login is tried once, never again)")
        return 5
    except KeyboardInterrupt:
        _err("stopped by Ctrl+C; continue later with --resume")
        return 1
    except Exception as exc:
        first_line = (str(exc).splitlines() or [""])[0]
        _err(f"the explorer failed: {type(exc).__name__}: {first_line}; "
             "continue later with --resume")
        return 1
    finally:
        # Each step is guarded on its own, and Chrome is closed in the inner finally: a Ctrl+C
        # (BaseException) while the recorder stops must not leave our Chrome running.
        try:
            if recorder is not None:
                try:
                    recorder.stop()
                except KeyboardInterrupt:
                    interrupted = True
                except Exception as exc:
                    _err(f"could not stop the recorder: {exc}")
        finally:
            try:
                chrome.close()
            except Exception as exc:
                _err(f"could not close Chrome: {exc}")

    if interrupted:
        _err("stopped by Ctrl+C; continue later with --resume")
        return 1
    reason = final.get("stop_reason") or "all tasks done"
    used = int((final.get("budget") or {}).get("tokens") or 0)
    tail = f"stopped: {reason}; tokens used: {used}; site map written to {site_dir / 'site-map.json'}"
    if reason.startswith(MODEL_STOP):
        _err(f"{tail}; continue later with --resume")
        return 1
    tasks = final.get("tasks") or []
    failed = [t for t in tasks if t.get("status") == "failed"]
    if failed and not any(t.get("status") == "done" for t in tasks):
        _err(f"every task that ran failed ({len(failed)}); first: "
             f"{_redacted(failed[0].get('goal'))}: {_redacted(failed[0].get('result'))}; "
             f"{tail}")
        return 1
    if failed:
        print(f"{len(failed)} task(s) failed: "
              + "; ".join(_redacted(t.get("goal")) for t in failed), file=sys.stderr)
    print(tail)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
