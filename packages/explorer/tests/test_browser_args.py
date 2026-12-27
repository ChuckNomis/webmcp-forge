"""How ChromeProcess builds its command line and kills Chrome, per platform (no browser)."""
from __future__ import annotations

import signal

from webmcp_forge_explorer import browser
from webmcp_forge_explorer.browser import _chrome_args, _popen_kwargs


def _args(platform, headless=True):
    return _chrome_args("/x/chrome", 9333, "/tmp/prof", headless, platform)


def test_linux_adds_no_sandbox_and_own_session():
    args = _args("linux")
    assert args[0] == "/x/chrome" and "--no-sandbox" in args
    assert "--remote-debugging-port=9333" in args and "--user-data-dir=/tmp/prof" in args
    assert "--headless=new" in args and args[-1] == "about:blank"
    assert _popen_kwargs("linux") == {"start_new_session": True}


def test_macos_own_session_but_sandbox_kept():
    assert "--no-sandbox" not in _args("darwin")
    assert _popen_kwargs("darwin") == {"start_new_session": True}


def test_windows_unchanged():
    args = _args("win32", headless=False)
    assert "--no-sandbox" not in args and "--headless=new" not in args
    assert _popen_kwargs("win32") == {}


class _Proc:
    pid = 4242

    def __init__(self, dies_after_term=True):
        self.dies_after_term = dies_after_term
        self.alive = True

    def poll(self):
        return None if self.alive else 0

    def wait(self, timeout=None):
        if self.alive:
            raise browser.subprocess.TimeoutExpired("chrome", timeout)
        return 0


class _Group:
    """A fake process group: alive until a signal kills it; signal 0 only asks."""

    def __init__(self, proc, dies_on):
        self.proc, self.dies_on, self.alive, self.sent = proc, dies_on, True, []

    def killpg(self, pgid, sig):
        if not self.alive:
            raise ProcessLookupError(pgid)
        if sig != 0:
            self.sent.append((pgid, sig))
        if sig in self.dies_on:
            self.alive = False
            self.proc.alive = False


def test_posix_kill_signals_the_process_group(monkeypatch):
    proc = _Proc()
    group = _Group(proc, dies_on={signal.SIGTERM})
    monkeypatch.setattr(browser.os, "killpg", group.killpg, raising=False)
    browser._kill_posix(proc)
    assert group.sent == [(4242, signal.SIGTERM)]   # start_new_session: the group id is Chrome's PID


def test_posix_kill_escalates_to_sigkill(monkeypatch):
    proc = _Proc(dies_after_term=False)
    sigkill = getattr(signal, "SIGKILL", 9)
    group = _Group(proc, dies_on={sigkill})
    monkeypatch.setattr(browser.os, "killpg", group.killpg, raising=False)
    monkeypatch.setattr(browser, "_TERM_GRACE", 0.01)
    browser._kill_posix(proc)
    assert group.sent == [(4242, signal.SIGTERM), (4242, sigkill)]


def test_posix_waits_for_the_whole_group_not_only_the_parent(monkeypatch):
    """The parent exits on SIGTERM but a helper keeps the group alive: escalate to SIGKILL."""
    proc = _Proc()
    sigkill = getattr(signal, "SIGKILL", 9)
    group = _Group(proc, dies_on={sigkill})

    def killpg(pgid, sig):
        group.killpg(pgid, sig)
        if sig == signal.SIGTERM:
            proc.alive = False          # parent gone, helper still in the group

    monkeypatch.setattr(browser.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(browser, "_TERM_GRACE", 0.01)
    browser._kill_posix(proc)
    assert group.sent == [(4242, signal.SIGTERM), (4242, sigkill)]


def test_posix_close_kills_the_group_even_when_the_parent_already_exited(monkeypatch, tmp_path):
    proc = _Proc()
    proc.alive = False                  # Chrome's main process is gone; helpers may not be
    group = _Group(proc, dies_on={signal.SIGTERM})
    monkeypatch.setattr(browser.os, "killpg", group.killpg, raising=False)
    monkeypatch.setattr(browser.sys, "platform", "linux")
    chrome = browser.ChromeProcess()
    chrome._proc, chrome.profile_dir = proc, str(tmp_path / "prof")
    chrome.close()
    assert group.sent == [(4242, signal.SIGTERM)]


def test_profile_that_stays_locked_is_reported(monkeypatch, tmp_path):
    import pytest
    prof = tmp_path / "prof"
    prof.mkdir()
    monkeypatch.setattr(browser.shutil, "rmtree", lambda *a, **k: None)
    monkeypatch.setattr(browser.time, "sleep", lambda s: None)
    chrome = browser.ChromeProcess()
    chrome.profile_dir = str(prof)
    with pytest.warns(RuntimeWarning, match="profile"):
        chrome.close()


def test_blocked_hosts_become_host_resolver_rules():
    from webmcp_forge_explorer.guard import PAYMENT_HOSTS
    args = _chrome_args("/x/chrome", 9333, "/tmp/prof", True, "win32", ("pay.test",))
    rules = [a for a in args if a.startswith("--host-resolver-rules=")]
    assert len(rules) == 1
    assert "MAP pay.test ~NOTFOUND" in rules[0] and "MAP *.pay.test ~NOTFOUND" in rules[0]
    assert all(f"MAP {h} ~NOTFOUND" in rules[0] for h in PAYMENT_HOSTS)


def test_payment_hosts_are_mapped_even_without_extra_hosts():
    args = _args("linux")
    assert any(a.startswith("--host-resolver-rules=") and "MAP *.stripe.com ~NOTFOUND" in a for a in args)
    assert browser.ChromeProcess(blocked_hosts=("pay.test",)).blocked_hosts == ("pay.test",)


# -- round 1 -----------------------------------------------------------------------------------
def test_no_proxy_server_so_resolver_rules_apply():
    """Behind a proxy Chrome hands the host name to the proxy and never resolves it itself."""
    for platform in ("win32", "linux", "darwin"):
        assert "--no-proxy-server" in _args(platform)


class _CallLog(_Group):
    def __init__(self, proc, dies_on):
        super().__init__(proc, dies_on)
        self.calls = []

    def killpg(self, pgid, sig):
        self.calls.append(sig)
        return super().killpg(pgid, sig)


def test_reaped_leader_with_an_empty_group_gets_no_signal(monkeypatch):
    """Chrome's main process was already reaped and its group is empty: its PID may be reused, so
    only the harmless signal 0 probe is sent."""
    proc = _Proc()
    proc.alive = False
    group = _CallLog(proc, dies_on={signal.SIGTERM})
    group.alive = False
    monkeypatch.setattr(browser.os, "killpg", group.killpg, raising=False)
    browser._kill_posix(proc, pgid=4242)
    assert group.calls == [0]


def test_reaped_leader_with_live_helpers_is_still_cleaned_up(monkeypatch):
    proc = _Proc()
    proc.alive = False
    group = _CallLog(proc, dies_on={signal.SIGTERM})
    monkeypatch.setattr(browser.os, "killpg", group.killpg, raising=False)
    browser._kill_posix(proc, pgid=4242)
    assert group.calls[:2] == [0, signal.SIGTERM]


# -- a busy debugging port: start() tries again, up to 3 times ----------------------------------
import pytest  # noqa: E402


def _fake_chrome(monkeypatch, outcomes):
    """Each start attempt takes the next outcome: True = Chrome comes up, False = it exits."""
    attempts = []

    class P:
        pid = 1

        def __init__(self, ok):
            self.ok = ok

        def poll(self):
            return None if self.ok else 1

        def wait(self, timeout=None):
            return 0

    def popen(args, **kw):
        attempts.append(args)
        return P(outcomes[len(attempts) - 1])

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    def urlopen(url, timeout=None):
        return Resp()

    monkeypatch.setattr(browser.subprocess, "Popen", popen)
    monkeypatch.setattr(browser.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(browser, "_chromium_path", lambda: "/x/chrome")
    monkeypatch.setattr(browser.ChromeProcess, "close", lambda self: setattr(self, "_proc", None))
    return attempts


def test_start_retries_busy_port(monkeypatch):
    attempts = _fake_chrome(monkeypatch, [False, True])
    assert browser.ChromeProcess().start().startswith("http://127.0.0.1:")
    assert len(attempts) == 2


def test_start_fails_after_three_tries(monkeypatch):
    attempts = _fake_chrome(monkeypatch, [False, False, False, True])
    with pytest.raises(RuntimeError, match="exited"):
        browser.ChromeProcess().start()
    assert len(attempts) == 3


def test_window_is_laptop_sized():
    """#161: the default 800x600 gave demostore.example.com its phone layout (a phone-only search box,
    no recommendation cards), so recorded selectors did not fit a visitor on a laptop."""
    for platform, headless in (("linux", True), ("win32", False)):
        assert "--window-size=1366,900" in _args(platform, headless)


def test_extra_args_come_before_the_start_page():
    args = _chrome_args("/x/chrome", 9333, "/tmp/prof", True, "win32", extra_args=("--enable-features=WebMCP",))
    assert args[-2:] == ["--enable-features=WebMCP", "about:blank"]
