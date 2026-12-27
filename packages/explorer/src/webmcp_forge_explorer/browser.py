"""Start and stop a Chrome we own, so an agent can connect to it over CDP.

Example:
    with ChromeProcess() as cdp_url:      # e.g. "http://127.0.0.1:9333"
        ...connect to cdp_url...
    # Chrome is gone, its temp profile is deleted.

Payment hosts: Chrome is started with `--host-resolver-rules` (guard.blocked_host_rules) that make
every payment host, plus `blocked_hosts`, unresolvable. Pass the guard's extra hosts:
    ChromeProcess(blocked_hosts=guard.extra_payment_hosts)

Safety: close() kills only the process tree of the Chrome we started (by its PID).
It never kills by program name, so the user's own Chrome windows are not touched.
- Windows: `taskkill /T /F /PID <pid>` (the tree under that one PID) while that PID is alive. If
  Chrome's main process already exited, its helpers cannot be found by PID tree any more; close()
  then retries deleting the profile and warns if it stays locked.
- Linux/macOS: Chrome starts in its own session (`start_new_session=True`), so its helper
  processes share its process group (group id = Chrome's PID); close() sends SIGTERM to that group,
  waits until the whole group is gone (not only the main process), then SIGKILL. It does this
  also when the main process already exited.
- Linux also gets `--no-sandbox` (Playwright's own launcher adds it; a raw Popen does not, and
  Chrome's sandbox often cannot start in containers and CI runners).
"""
from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import warnings
import urllib.request

from .guard import blocked_host_rules


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


WINDOW_SIZE = (1366, 900)   # width, height of the explorer's Chrome window (and page)
_TERM_GRACE = 5.0   # seconds between SIGTERM and SIGKILL on Linux/macOS


def _chrome_args(executable: str, port: int, profile_dir: str, headless: bool,
                 platform: str = sys.platform, blocked_hosts: tuple[str, ...] = (),
                 extra_args: tuple[str, ...] = ()) -> list[str]:
    args = [
        executable,
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        f"--host-resolver-rules={blocked_host_rules(tuple(blocked_hosts))}",
        # Behind a proxy Chrome hands the host name to the proxy and never resolves it, so the
        # resolver rules would do nothing. The run therefore ignores the system proxy.
        "--no-proxy-server",
        # A laptop-sized window (#161). Chrome's default 800x600 gave demostore.example.com its phone
        # layout: a phone-only search box, no recommendation cards, so the recorded selectors did
        # not fit a visitor on a laptop (one matched 9 buttons there).
        f"--window-size={WINDOW_SIZE[0]},{WINDOW_SIZE[1]}",
    ]
    if headless:
        args.insert(1, "--headless=new")
    if platform.startswith("linux"):
        args.append("--no-sandbox")
    args.extend(extra_args)   # e.g. ("--enable-features=WebMCP",) for Chrome Canary
    args.append("about:blank")
    return args


def _popen_kwargs(platform: str = sys.platform) -> dict:
    """Linux/macOS: a new session, so the whole Chrome tree is one process group we can kill."""
    return {} if platform == "win32" else {"start_new_session": True}


def _group_gone(proc, pgid: int, timeout: float) -> bool:
    """Wait until no process is left in the group. Reaps the main process on the way (a zombie
    main process still counts as a member)."""
    deadline = time.monotonic() + timeout
    while True:
        proc.poll()
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            return True   # e.g. EPERM: not ours any more
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _kill_posix(proc, pgid: int | None = None) -> None:
    """SIGTERM the Chrome process group, wait for the whole group, then SIGKILL what is left.
    The group id is Chrome's PID (start_new_session), saved at start, so this works after the main
    process exited. If the main process was already reaped, its PID may be reused: then we only
    signal when the group still has members (POSIX never reuses a PID that is still the id of a
    live process group, so those members are Chrome's helpers)."""
    pgid = proc.pid if pgid is None else pgid
    if proc.poll() is not None:
        try:
            os.killpg(pgid, 0)
        except OSError:
            return   # empty group: nothing of ours is left, and the id may belong to someone else
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        return   # no process left in the group
    if _group_gone(proc, pgid, _TERM_GRACE):
        return
    try:
        os.killpg(pgid, getattr(signal, "SIGKILL", 9))
    except (ProcessLookupError, OSError):
        return
    _group_gone(proc, pgid, _TERM_GRACE)


def _chromium_path() -> str:
    """Playwright's Chromium path. Runs on a worker thread: one sync Playwright is allowed per
    thread, and the caller's thread may already hold one (e.g. the shared test fixture)."""
    from concurrent.futures import ThreadPoolExecutor

    def lookup() -> str:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            return pw.chromium.executable_path

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lookup).result()


START_TRIES = 3


class ChromeExited(RuntimeError):
    """Chrome quit before its debugging port was ready (often a busy port)."""


class ChromeProcess:
    def __init__(self, headless: bool = True, executable_path: str | None = None,
                 blocked_hosts: tuple[str, ...] = (), extra_args: tuple[str, ...] = ()) -> None:
        self.headless = headless
        self.extra_args = tuple(extra_args)
        self.executable_path = executable_path
        self.blocked_hosts = tuple(blocked_hosts)
        blocked_host_rules(self.blocked_hosts)   # a bad host name fails here, not inside Chrome
        self.port: int | None = None
        self.profile_dir: str | None = None
        self._proc: subprocess.Popen | None = None
        self._pgid: int | None = None   # Linux/macOS: Chrome's process group (= its PID)

    def start(self, timeout: float = 30.0) -> str:
        """Start Chrome. The free port we picked can be taken by someone else before Chrome binds
        it; Chrome then exits at once. That start is tried again (new port), up to 3 times."""
        if self._proc is not None:
            raise RuntimeError("Chrome is already started")
        for attempt in range(START_TRIES):
            try:
                return self._start_once(timeout)
            except ChromeExited:
                if attempt == START_TRIES - 1:
                    raise
        raise AssertionError("unreachable")

    def _start_once(self, timeout: float) -> str:
        try:
            self.port = _free_port()
            self.profile_dir = tempfile.mkdtemp(prefix="webmcp-forge-explorer-")
            args = _chrome_args(self.executable_path or _chromium_path(), self.port,
                                self.profile_dir, self.headless, blocked_hosts=self.blocked_hosts,
                                extra_args=self.extra_args)
            self._proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          **_popen_kwargs())
            self._pgid = self._proc.pid
        except BaseException:
            self.close()
            raise
        url = f"http://127.0.0.1:{self.port}"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                self.close()
                raise ChromeExited("Chrome exited before it was ready")
            try:
                with urllib.request.urlopen(url + "/json/version", timeout=1):
                    return url
            except OSError:
                time.sleep(0.1)
        self.close()
        raise RuntimeError("Chrome did not open its debugging port in time")

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            if sys.platform == "win32":
                if proc.poll() is None:   # the PID tree can only be found while the PID lives
                    r = subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                        capture_output=True, text=True,
                    )
                    if r.returncode != 0 and proc.poll() is None:
                        warnings.warn(f"taskkill failed for PID {proc.pid}: {r.stdout}{r.stderr}")
            else:
                _kill_posix(proc, self._pgid)   # also when the main process already exited
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"Chrome (PID {proc.pid}) is still running after kill") from None
        if self.profile_dir:
            # Chrome (or a helper that outlived it) may hold files for a while; retry, then warn.
            for _ in range(40):
                shutil.rmtree(self.profile_dir, ignore_errors=True)
                if not os.path.exists(self.profile_dir):
                    break
                time.sleep(0.25)
            else:
                warnings.warn(f"could not delete the Chrome profile {self.profile_dir}: a Chrome "
                              "helper process may still hold it", RuntimeWarning)

    def __enter__(self) -> str:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()
