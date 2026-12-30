"""The stages of `webmcp-forge-run ui`: the settings of one run, the commands of each stage, and the runner.

Every stage is a command a person types in the README steps (`packages/run/README.md`). The runner adds
no stage logic: it starts each command as a child process (in the folder the UI was started in: packages/), writes
what the command prints to `logs/<stage>.log` in the run folder, and reads its exit code. The stage commands keep
their own checks (permission file, never_touch, no writes without --allow-writes). Nothing here adds --approve,
--repair or --resume. The only --allow-writes is the second try's, always with the fixed --allow-write-path
NO_WRITE_PATH, so every real write is still refused (step 7 of the real-site READMEs).
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from webmcp_forge_publish.dashboard import shell_arg
from webmcp_forge_schema.model_env import with_old_names
from webmcp_forge_schema.permission import PermissionDenied, load_permission

from webmcp_forge_run import layout
from webmcp_forge_run.collect import InputError, check_names

PROVIDERS = ("", "bedrock", "openai", "anthropic", "openai-compatible", "claude-code")
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")
NEVER_TOUCH_RE = re.compile(r"/[^\x00-\x20\x7f?#]{0,99}")     # starts with /, no space, no query (the scanner checks the rest)
COUNT_RE = re.compile(r"\d{1,12}")
MAX_NEVER_TOUCH = 20
MAX_RULES, RULE_LIMIT = 10, 200     # the explorer's own limits for --rule
NO_WRITE_PATH = "^/__no_write__$"   # the second try's only allowed write path: a real site does not have it, so every write is refused
DRY_FLAGS = (("dry_press", "--dry-press"), ("dry_auth", "--dry-auth"), ("dry_run_irreversible", "--dry-run-irreversible"))

# Step 6 of the real-site READMEs: the try runs the draft's own manifest (no publish, no owner sign-off).
TRY_MANIFEST_CODE = ("import json,sys,pathlib; d=json.load(open(sys.argv[1],encoding='utf-8')); p=pathlib.Path(sys.argv[2]); "
                     "p.parent.mkdir(parents=True,exist_ok=True); "
                     "p.write_text(json.dumps(d['manifest'],ensure_ascii=False,indent=1),encoding='utf-8')")

WAITING, RUNNING, DONE, WARNING, FAILED, STOPPED, SKIPPED = "waiting", "running", "done", "warning", "failed", "stopped", "skipped"


@dataclass(frozen=True)
class Settings:
    """What the form sends, checked. Paths are relative to the folder the UI was started in (packages/)."""
    url: str
    site_id: str
    run_name: str
    permission: str = ""
    allow_mutations: bool = False
    dry_press: bool = False
    dry_auth: bool = False
    dry_run_irreversible: bool = False
    max_pages: int | None = None        # the scanner's limits (empty: its defaults, 50 pages and depth 3)
    max_depth: int | None = None
    never_touch: tuple[str, ...] = ()
    explore: bool = False
    provider: str = ""
    model: str = ""
    max_tokens: int | None = None       # the explorer's token budget (empty: its default)
    max_minutes: int | None = None      # the explorer's time budget (empty: no limit)
    rules: tuple[str, ...] = ()         # the explorer's --rule texts
    try_plan: str = ""
    try_approved: bool = False          # the second try: --allow-writes, writes only to NO_WRITE_PATH


@dataclass(frozen=True)
class Step:
    """One command. argv[0] is a command of this workspace (webmcp-forge-scan, ...) or `python`."""
    argv: tuple[str, ...]
    warn: dict[int, str] = field(default_factory=dict)   # exit code -> why the stage is still done (with a warning)


@dataclass(frozen=True)
class Stage:
    key: str
    title: str
    steps: tuple[Step, ...]
    always: bool = False                # runs even after a stage failed or the run was stopped (the run page)


# --- the settings -------------------------------------------------------------------------------

def _text(form: dict[str, Any], key: str, label: str, limit: int = 500) -> str:
    value = form.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InputError(f"{label}: must be text")
    value = value.strip()
    if len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise InputError(f"{label}: at most {limit} characters, on one line")
    if value.startswith("-"):
        raise InputError(f"{label}: may not start with - (it would be read as an option)")
    return value


def _flag(form: dict[str, Any], key: str, label: str) -> bool:
    value = form.get(key, False)
    if not isinstance(value, bool):
        raise InputError(f"{label}: must be true or false")
    return value


def _count(form: dict[str, Any], key: str, label: str, low: int) -> int | None:
    value = form.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, str) and COUNT_RE.fullmatch(value.strip()):
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or value < low:
        raise InputError(f"{label}: a whole number, {low} or more")
    return value


def _file(form: dict[str, Any], key: str, label: str) -> str:
    value = _text(form, key, label)
    if value and not Path(value).is_file():
        raise InputError(f"{label}: {value} is not a file (paths are relative to {Path.cwd().as_posix()}, "
                         "the folder webmcp-forge-run ui was started in)")
    return value


def _lines(form: dict[str, Any], key: str, label: str, noun: str, most: int) -> tuple[str, ...]:
    """One value per line (or a list), stripped; empty lines and repeats are dropped."""
    raw = form.get(key) or ""
    items = raw.splitlines() if isinstance(raw, str) else raw
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise InputError(f"{label}: one {noun} per line")
    values = tuple(dict.fromkeys(v.strip() for v in items if v.strip()))
    if len(values) > most:
        raise InputError(f"{label}: at most {most} {noun}s")
    return values


def _never_touch(form: dict[str, Any]) -> tuple[str, ...]:
    paths = _lines(form, "never_touch", "never touch", "path", MAX_NEVER_TOUCH)
    for path in paths:
        if not NEVER_TOUCH_RE.fullmatch(path):
            raise InputError(f"never touch: {path!r} must start with / and have no space and no query")
    return paths


def _rules(form: dict[str, Any]) -> tuple[str, ...]:
    rules = _lines(form, "rules", "explorer rules", "rule", MAX_RULES)
    for rule in rules:
        if len(rule) > RULE_LIMIT or any(ord(c) < 32 or ord(c) == 127 for c in rule):
            raise InputError(f"explorer rules: each rule is one line of at most {RULE_LIMIT} characters")
        if rule.startswith("-"):
            raise InputError(f"explorer rules: {rule[:40]!r} may not start with - (it would be read as an option)")
    return rules


def _check_write_scope(permission: str, url: str) -> None:
    """A scan that writes needs "scope": "write" (the scanner's own check, done here so nothing starts)."""
    try:
        record = load_permission(Path(permission) if permission else None, url)
    except PermissionDenied as exc:
        raise InputError(f"permission file: {exc}") from None
    if record is not None and record["scope"] != "write":
        raise InputError('Allow mutations and the dry options write, so the permission file needs "scope": "write", '
                         "and this one has read scope: untick them, or give a file with write scope.")


def parse_settings(form: dict[str, Any], out_root: Path) -> Settings:
    """Check what the form sent. Raises `InputError` with one plain sentence; nothing is started then."""
    url = _text(form, "url", "site URL", 2000)
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InputError("site URL: give a full address that starts with http:// or https://")
    if parts.username is not None or parts.password is not None:
        raise InputError("site URL: no user name or password in the address (the logs would keep it)")
    site_id = _text(form, "site_id", "site id", 63)
    run_name = _text(form, "run_name", "run name", 64) or datetime.now().strftime("%Y%m%d-%H%M%S")
    check_names(site_id, run_name)
    if (out_root / site_id / run_name).exists():
        raise InputError(f"a run called {run_name} exists already in {(out_root / site_id).as_posix()}: pick another run name")
    provider = _text(form, "provider", "provider", 20)
    if provider not in PROVIDERS:
        raise InputError("provider: bedrock, openai, anthropic, openai-compatible, claude-code or empty (the tool's default)")
    model = _text(form, "model", "model", 200)
    if model and not MODEL_RE.fullmatch(model):
        raise InputError("model: letters, digits and . _ : / @ + - only")
    if not model and not os.environ.get("WEBMCP_FORGE_MODEL"):     # the draft stage always needs one: refused before the scan (#594)
        raise InputError(with_old_names("model id required (the Model field or WEBMCP_FORGE_MODEL)"))
    s = Settings(
        url=url, site_id=site_id, run_name=run_name,
        permission=_file(form, "permission", "permission file"),
        allow_mutations=_flag(form, "allow_mutations", "allow mutations"),
        **{key: _flag(form, key, flag) for key, flag in DRY_FLAGS},
        max_pages=_count(form, "max_pages", "max pages", 1),                    # the scanner's own limits
        max_depth=_count(form, "max_depth", "max depth", 0),
        never_touch=_never_touch(form),
        explore=_flag(form, "explore", "explore"),
        provider=provider, model=model,
        max_tokens=_count(form, "max_tokens", "explore token budget", 0),      # the explorer's own limits: 0 is no limit
        max_minutes=_count(form, "max_minutes", "explore minutes", 1),          # here 0 is refused (empty: no limit)
        rules=_rules(form),
        try_plan=_file(form, "try_plan", "try plan"),
        try_approved=_flag(form, "try_approved", "second try"),
    )
    if s.try_approved and not s.try_plan:
        raise InputError("second try: it needs a try plan (it runs the same plan again, with approval)")
    if s.allow_mutations or any(getattr(s, key) for key, _ in DRY_FLAGS):
        _check_write_scope(s.permission, url)
    return s


# --- the stages ---------------------------------------------------------------------------------

def plan_stages(s: Settings, out_root: Path) -> list[Stage]:
    """The commands of the README steps, filled in from the settings."""
    run = (out_root / s.site_id / s.run_name).as_posix()
    root = () if out_root == layout.DEFAULT_ROOT else ("--out-root", out_root.as_posix())
    perm = ("--permission", s.permission) if s.permission else ()
    model = (("--provider", s.provider) if s.provider else ()) + (("--model", s.model) if s.model else ())
    scan_out = f"{run}/scanner" if s.explore else run       # the explorer writes run/<site_id>/site-map.json itself
    site_map, draft = f"{run}/{s.site_id}/site-map.json", f"{run}/{s.site_id}/scan-result.json"

    stages = [Stage("new", "Run folder", (Step(("webmcp-forge-run", "new", s.site_id, "--name", s.run_name, *root)),))]
    scan = ["webmcp-forge-scan", s.url, "--site-id", s.site_id, *perm]
    if s.allow_mutations:
        scan.append("--allow-mutations")
    scan += [flag for key, flag in DRY_FLAGS if getattr(s, key)]
    for flag, value in (("--max-pages", s.max_pages), ("--max-depth", s.max_depth)):
        if value is not None:
            scan += [flag, str(value)]
    for path in s.never_touch:
        scan += ["--never-touch", path]
    stages.append(Stage("scan", "Scan (no AI)", (Step((*scan, "--out", scan_out)),)))
    if s.explore:
        scanner_map = f"{scan_out}/{s.site_id}/site-map.json"
        explore = ["webmcp-forge-explore", s.url, "--site-id", s.site_id, *perm, "--seed", scanner_map]
        for path in s.never_touch:
            explore += ["--never-send", path]
        for rule in s.rules:
            explore += ["--rule", rule]
        explore += model
        if s.max_tokens is not None:
            explore += ["--max-tokens", str(s.max_tokens)]
        if s.max_minutes is not None:
            explore += ["--max-minutes", str(s.max_minutes)]
        copy = ("webmcp-forge-run", "collect", s.site_id, "--name", s.run_name, *root, "--scanner-site-map", scanner_map)
        stages.append(Stage("explore", "Explore (a model, costs money)", (Step((*explore, "--out", run)), Step(copy))))
    stages.append(Stage("draft", "Draft (a model, costs money)", (
        Step(("webmcp-forge-draft", site_map, *perm, *model, "--out", run),
             warn={3: "the draft was written, but validation errors remain (the review page shows them)"}),)))
    stages.append(Stage("replay", "Replay (no AI)", (Step(("webmcp-forge-replay", draft, *perm)),)))
    stages.append(Stage("review", "Review page", (Step(("webmcp-forge-publish", "review", draft, "--out", f"{run}/{layout.REVIEW}")),)))
    if s.try_plan:
        parts = urlsplit(s.url)
        manifest = f"{run}/try-manifest/{s.site_id}.json"
        try_ = ("webmcp-forge-try", s.site_id, "--manifest", manifest, "--plan", s.try_plan, "--site", f"{parts.scheme}://{parts.netloc}", *perm)
        try_warn = {1: "a tool failed or was skipped (the try report says which)"}
        stages.append(Stage("try", "Try the tools (no AI, no writes)", (
            Step(("python", "-c", TRY_MANIFEST_CODE, draft, manifest)),
            Step((*try_, "--out", f"{run}/{layout.TRY_DIR}/first"), warn=try_warn))))
        if s.try_approved:      # step 7 of the real-site READMEs: "yes" to the loader's question, every real write still refused
            stages.append(Stage("try-approved", "Second try (with approval, no writes)", (
                Step((*try_, "--allow-writes", "--allow-write-path", NO_WRITE_PATH, "--out", f"{run}/{layout.TRY_DIR}/approved"),
                     warn=try_warn),)))
    stages.append(Stage("page", "Run page", (Step(("webmcp-forge-run", "page", run)),), always=True))
    return stages


def command_text(step: Step) -> str:
    """The command as a person types it (for the page and the log). Quoted so bash and PowerShell read it the same way;
    an argument no quoting fits in both (it holds a double quote) is marked, so nobody copies a wrong command."""
    words = []
    for arg in step.argv:
        # No value may start with - (parse_settings), so a word that does is an option plan_stages wrote: shown as it is.
        quoted = arg if arg.startswith("-") else shell_arg(arg)
        words.append(quoted if quoted is not None else f"<cannot be quoted for both shells: {arg}>")
    return "uv run " + " ".join(words)


# --- the runner ---------------------------------------------------------------------------------

def find_tool(name: str) -> str | None:
    """The command's program in this workspace's environment (next to this Python)."""
    if name == "python":
        return sys.executable
    return shutil.which(name, path=str(Path(sys.executable).parent))


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"            # Hebrew in a log: no charmap error on Windows
    env["PYTHONUNBUFFERED"] = "1"      # the log fills while the stage runs, not at its end
    return env


def _own_group() -> dict[str, Any]:
    # POSIX: a process group of its own, so Stop reaches its children too, also after the stage's first process ended.
    # Windows: taskkill /T walks the tree from the stage's process, so it finds the children only while that one lives.
    return {} if os.name == "nt" else {"start_new_session": True}


GRACE_S = 10        # POSIX: how long the stage's group may take to end after Ctrl+C (SIGINT) before it is killed


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop a stage and every process it started (Chrome, npx, ...)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return
    try:
        os.killpg(proc.pid, signal.SIGINT)       # first like Ctrl+C: the explorer closes its recorder and Chrome
    except (ProcessLookupError, PermissionError):
        return                                   # the whole group is gone already
    end = time.monotonic() + GRACE_S
    while time.monotonic() < end:                # wait for the whole group, not only its first process
        try:
            os.killpg(proc.pid, 0)
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(0.1)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def duration_text(seconds: float) -> str:
    """The time a stage took, for its log: 12m 04s, or 1h 02m 05s after one hour."""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m {secs:02d}s" if hours else f"{minutes}m {secs:02d}s"


def _seconds(span: list[float | None], now: float) -> int | None:
    """Whole seconds from the start of `span` to its end, or to `now` while it runs; None before it started."""
    start, end = span
    return None if start is None else int((now if end is None else end) - start)


class Runner:
    """Runs the stages of one run, one command at a time, in a thread of its own. It also measures the time of each
    stage and of the whole run (#591): in this server, not in the browser, so a reload of the page shows the same time."""

    def __init__(self, stages: list[Stage], run_dir: Path, *, find: Callable[[str], str | None] = find_tool,
                 clock: Callable[[], float] = time.monotonic):
        self.stages = stages
        self.run_dir = run_dir
        self.logs = run_dir / "logs"
        self._find = find
        self._clock = clock
        self._times: list[list[float | None]] = [[None, None] for _ in stages]   # [start, end] of each stage
        self._run_time: list[float | None] = [None, None]                          # [start, end] of the whole run
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._proc_always = False        # the running command belongs to the run page stage: Stop leaves it alone
        self._cut: subprocess.Popen | None = None   # the command Stop came to while it was still running
        self._finished = False
        self._state = [{"key": st.key, "title": st.title, "commands": [command_text(x) for x in st.steps],
                        "status": WAITING, "exit_code": None, "message": ""} for st in stages]
        self._thread = threading.Thread(target=self._run, name="webmcp-forge-run-ui", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    @property
    def finished(self) -> bool:
        with self._lock:
            return self._finished

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = "finished" if self._finished else "stopping" if self._stop.is_set() else "running"
            now = self._clock()
            return {"state": state, "run_dir": self.run_dir.as_posix(), "seconds": _seconds(self._run_time, now),
                    "stages": [{**s, "seconds": _seconds(span, now)} for s, span in zip(self._state, self._times)]}

    def log_file(self, key: str) -> Path | None:
        return self.logs / f"{key}.log" if any(st.key == key for st in self.stages) else None

    def stop(self, *, kill: bool = True) -> None:
        """Stop the run: no new command starts and the stages after this one are skipped. With `kill` (the Stop button)
        the running command and what it started are ended too. The run page is still built, and never stopped."""
        with self._lock:
            self._stop.set()
            proc = None if self._proc_always else self._proc
            if proc is not None and proc.poll() is None:
                self._cut = proc        # still running when Stop came: it is *stopped*, whatever its exit code
        if kill and proc is not None:   # also when it has just exited: on POSIX what it started may still run (its group)
            kill_tree(proc)

    def _set(self, index: int, **values: Any) -> None:
        with self._lock:
            self._state[index].update(values)

    def _run(self) -> None:
        broken = False
        with self._lock:
            self._run_time[0] = self._clock()
        try:
            self.logs.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            broken = True
            self._set(0, status=FAILED, message=f"cannot make {self.logs.as_posix()} ({exc.strerror or exc})")
        for index, stage in enumerate(self.stages):
            if self._state[index]["status"] != WAITING:
                continue
            if (broken or self._stop.is_set()) and not stage.always:
                self._set(index, status=SKIPPED)
                continue
            with self._lock:
                self._times[index][0] = self._clock()
                self._state[index]["status"] = RUNNING
            status, code, message = self._run_stage(stage, self._times[index][0])
            with self._lock:
                self._times[index][1] = self._clock()
                self._state[index].update(status=status, exit_code=code, message=message)
            broken = broken or status in (FAILED, STOPPED)
        with self._lock:
            self._run_time[1] = self._clock()
            self._finished = True

    def _log_end(self, log: Any, note: str, start: float) -> None:
        """A stage that ends with no exit code still gets its time on the last line of its log (#591)."""
        log.write(f"{note} after {duration_text(self._clock() - start)}\n".encode("utf-8"))

    def _run_stage(self, stage: Stage, start: float) -> tuple[str, int | None, str]:
        status, code, message = DONE, None, ""
        try:
            log = open(self.logs / f"{stage.key}.log", "ab")
        except OSError as exc:
            return FAILED, None, f"cannot write its log ({exc.strerror or exc})"
        with log:
            for step in stage.steps:
                log.write(f"$ {command_text(step)}\n".encode("utf-8"))
                log.flush()
                program = self._find(step.argv[0])
                if program is None:
                    note = f"cannot find {step.argv[0]} in this environment: run `uv sync` in packages/"
                    self._log_end(log, note, start)
                    return FAILED, None, note
                with self._lock:                # Stop either sees this process or is seen here: never one started after Stop
                    if self._stop.is_set() and not stage.always:
                        self._log_end(log, "stopped before it started", start)
                        return STOPPED, code, "stopped before it started"
                    try:
                        proc = subprocess.Popen([program, *step.argv[1:]], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                                env=_child_env(), **_own_group())
                    except OSError as exc:
                        note = f"cannot start {step.argv[0]} ({exc.strerror or exc})"
                        self._log_end(log, note, start)
                        return FAILED, None, note
                    self._proc, self._proc_always = proc, stage.always
                code = proc.wait()
                with self._lock:
                    stopped = self._cut is proc          # not when it had ended by itself before Stop came
                    self._proc, self._proc_always, self._cut = None, False, None
                # The stage's time so far: on the last line it is the whole stage, and it stays after a restart of the UI.
                log.write(f"exit code {code} after {duration_text(self._clock() - start)}\n".encode("utf-8"))
                log.flush()
                if stopped:
                    return STOPPED, code, "stopped (Stop was pressed)"
                if code in step.warn:
                    status, message = WARNING, f"exit code {code}: {step.warn[code]}"
                elif code != 0:
                    return FAILED, code, f"exit code {code}: the log says why"
        return status, code, message
