"""The write cap on a real Chrome, guard and recorder.

The page pings POST /api/track on every load. After 3 loads with no step running that ping is
passive: still sent, not counted. A button (POST /api/favorites) and a form post to /api/track
always count, and are refused once --max-writes is spent. The server notes every POST it gets,
so "refused" means it never arrived. Fast version: test_write_cap.py."""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from webmcp_forge_explorer.browser import ChromeProcess
from webmcp_forge_explorer.guard import Guard
from webmcp_forge_explorer.recorder import BACKGROUND_REPEATS, Recorder

pytestmark = pytest.mark.browser

HTML = b"""<!doctype html><title>Write cap</title>
<button id="favorite" type="button">Favorite</button>
<button id="branch" type="button">Branch</button>
<form method="post" action="/api/track">
  <button id="submit" type="submit">Submit</button>
</form>
<script>
window.ping = fetch('/api/track', {method: 'POST'}).then(r => r.text(), () => 'refused');
document.querySelector('#branch').onclick = () => {   // the page's own ping, sent while a step runs
  fetch('/api/track', {method: 'POST'}).catch(() => {});
};
document.querySelector('#favorite').onclick = () => {
  fetch('/api/favorites', {method: 'POST'}).catch(() => {});
};
</script>"""


@pytest.fixture
def app():
    posts, bodies = [], []

    class Site(BaseHTTPRequestHandler):
        def _send(self, body):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(HTML)

        def do_POST(self):
            bodies.append((self.path, self.rfile.read(int(self.headers.get("Content-Length") or 0))))
            # Distinguish a form receipt from a ping to the exact same path, including
            # pings from the guard returning the page after a blocked navigation.
            posts.append((self.path, self.headers.get("Sec-Fetch-Mode") == "navigate"))
            self._send(b"<title>Submitted</title>")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}/", posts=posts, bodies=bodies)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def chrome():
    with ChromeProcess() as cdp:
        yield cdp


@pytest.fixture
def recorder(chrome, app, tmp_path):
    # Five leaves room for all three learning pings (the third may or may not count)
    # plus a form and a button; real clicks spend the remaining allowance in cap tests.
    guard = Guard(app.url, max_writes=5)
    rec = Recorder(chrome, guard, tmp_path / "write-cap.jsonl")
    rec.start()
    try:
        yield rec
    finally:
        rec.stop()


def _wait_until(condition, what, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def _drive(cdp, url, actions):
    """Like test_recorder: raw CDP tab, second Playwright connection, separate thread."""
    def work():
        from playwright.sync_api import sync_playwright

        request = urllib.request.Request(cdp + "/json/new?about:blank", method="PUT")
        with urllib.request.urlopen(request, timeout=5) as response:
            target = json.load(response)["id"]
        with sync_playwright() as pw:
            context = pw.chromium.connect_over_cdp(cdp).contexts[0]
            page = None
            for candidate in context.pages:
                session = context.new_cdp_session(candidate)
                if session.send("Target.getTargetInfo")["targetInfo"]["targetId"] == target:
                    page = candidate
                session.detach()
            assert page is not None, "the driver's tab was not found"
            page.set_default_timeout(5000)
            page.goto(url)
            page.evaluate("window.ping")  # wait for the real fetch response before reloading
            actions(page)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(work).result(timeout=18)


def _writes(recorder):
    # Read recorder-owned state on its thread, also giving its event loop a barrier.
    return recorder._call(lambda: recorder.guard.writes_seen)


def _blocks(recorder, path, navigation):
    return recorder._call(lambda: [
        block for block in recorder.guard.blocked
        if block["reason"] == "block_writes" and block["method"] == "POST"
        and block["url"].endswith(path) and block["navigation"] == navigation
    ])


def _write_lines(recorder):
    recorder._call(recorder._tick)   # on the recorder thread: the guard's new writes reach the log
    lines = recorder.log_path.read_text(encoding="utf-8").splitlines()
    return [c for c in map(json.loads, lines) if c["type"] == "write_count"]


def _reload_ping(page, app):
    before = app.posts.count(("/api/track", False))
    page.reload()
    page.evaluate("window.ping")
    _wait_until(lambda: app.posts.count(("/api/track", False)) == before + 1,
                "the reloaded page's ping reaching the server")


def _learn_ping(page, recorder, app):
    for _ in range(BACKGROUND_REPEATS - 1):
        _reload_ping(page, app)
    _wait_until(lambda: recorder._call(
        lambda: not recorder.counts_write("POST", app.url + "api/track")), "a learned passive ping")
    assert recorder.steps() == []  # all learning requests occurred without an interaction
    assert 1 <= _writes(recorder) <= BACKGROUND_REPEATS
    assert app.posts.count(("/api/track", False)) == BACKGROUND_REPEATS


def _favorite(page, recorder, app):
    before = _writes(recorder)
    received = app.posts.count(("/api/favorites", False))
    with page.expect_response(lambda response: response.url.endswith("/api/favorites")):
        page.click("#favorite")
    _wait_until(lambda: any(
        request["path_template"] == "/api/favorites" and request["status"] == 200
        and request["triggered_by"].startswith("step:") for request in recorder.requests()
    ), "a favorite request attributed to a click step")
    assert _writes(recorder) == before + 1
    assert app.posts.count(("/api/favorites", False)) == received + 1


def _spend_cap(page, recorder, app):
    for _ in range(recorder.guard.max_writes - _writes(recorder)):
        _favorite(page, recorder, app)
    assert _writes(recorder) == recorder.guard.max_writes


def test_learned_load_ping_reaches_server_without_using_cap(recorder, chrome, app):
    def actions(page):
        _learn_ping(page, recorder, app)
        before = _writes(recorder)
        for _ in range(2):
            _reload_ping(page, app)
            assert _writes(recorder) == before
        assert not recorder.guard.blocked
        # The log says which pings counted: the first ones did, the learned ones did not.
        _wait_until(lambda: sum(1 for c in _write_lines(recorder) if not c["counted"]) >= 2,
                    "two uncounted pings in the log")
        lines = _write_lines(recorder)
        assert all(c["url"].endswith("/api/track") and c["max"] == 5 for c in lines)
        assert [c["why"] for c in lines if not c["counted"]][-2:] == ["passive ping"] * 2
        assert [c["n"] for c in lines if c["counted"]] == list(range(1, before + 1))

    _drive(chrome, app.url, actions)


def test_button_step_counts_exactly_one_write(recorder, chrome, app):
    def actions(page):
        _learn_ping(page, recorder, app)
        _favorite(page, recorder, app)
        assert any(step["kind"] == "click" and step["css_selector"] == "button#favorite"
                   for step in recorder.steps())
        assert not recorder.guard.blocked

    _drive(chrome, app.url, actions)


def test_spent_cap_blocks_button_but_allows_learned_ping(recorder, chrome, app):
    def actions(page):
        _learn_ping(page, recorder, app)
        _spend_cap(page, recorder, app)
        received = app.posts.count(("/api/favorites", False))
        with page.expect_event("requestfailed", predicate=lambda request:
                               request.url.endswith("/api/favorites") and request.method == "POST"):
            page.click("#favorite")
        _wait_until(lambda: _blocks(recorder, "/api/favorites", False), "the favorite write block")
        assert app.posts.count(("/api/favorites", False)) == received
        _reload_ping(page, app)
        assert _writes(recorder) == recorder.guard.max_writes
        assert not _blocks(recorder, "/api/track", False)

    _drive(chrome, app.url, actions)


def test_form_to_learned_ping_path_counts_and_is_blocked_at_cap(recorder, chrome, app):
    def actions(page):
        _learn_ping(page, recorder, app)
        before = _writes(recorder)
        with page.expect_navigation():
            page.click("#submit")
        assert page.url == app.url + "api/track"
        assert _writes(recorder) == before + 1
        assert app.posts.count(("/api/track", True)) == 1

        page.goto(app.url)
        page.evaluate("window.ping")
        assert _writes(recorder) == before + 1
        _spend_cap(page, recorder, app)
        with page.expect_event("requestfailed", predicate=lambda request:
                               request.url.endswith("/api/track") and request.method == "POST"
                               and request.is_navigation_request()):
            page.click("#submit", no_wait_after=True)
        _wait_until(lambda: _blocks(recorder, "/api/track", True), "the form navigation block")
        assert app.posts.count(("/api/track", True)) == 1
        assert _writes(recorder) == recorder.guard.max_writes

    _drive(chrome, app.url, actions)


@pytest.fixture
def read_scope(chrome, app, tmp_path):
    rec = Recorder(chrome, Guard(app.url, max_writes=0), tmp_path / "read-scope.jsonl")
    rec.start()
    try:
        yield rec
    finally:
        rec.stop()


def test_read_scope_marks_the_refused_load_ping_passive_also_when_a_click_sends_it(read_scope, chrome, app):
    """#311, demostore: read scope refuses every ping (role blocked), yet the site map says which writes
    were the page's own ping (passive_ping), so the validator need not guess from counts."""
    def tracks():
        return [r for r in read_scope.requests() if r["path_template"] == "/api/track"]

    def actions(page):
        for _ in range(BACKGROUND_REPEATS - 1):
            page.reload()
            page.evaluate("window.ping")
        _wait_until(lambda: read_scope._call(
            lambda: not read_scope.counts_write("POST", app.url + "api/track")), "a learned passive ping")
        page.click("#branch")
        _wait_until(lambda: any(r["triggered_by"].startswith("step:") for r in tracks()), "the click's ping")

    _drive(chrome, app.url, actions)
    pings = tracks()
    assert app.posts == []   # read scope: nothing was sent
    assert {r["role"] for r in pings} == {"blocked"}
    step = [r for r in pings if r["triggered_by"].startswith("step:")]
    assert step and all(r.get("passive_ping") is True for r in step)
    assert any(r.get("passive_ping") for r in pings if r["triggered_by"].startswith("page_load:"))


def test_a_refused_write_keeps_the_body_the_page_sent(recorder, chrome, app):
    """#334: a POST to another site never leaves, but its body reaches the guard's entry (the
    route or the CDP session, whichever decides first) so the agent can see what the page wanted."""
    other = app.url.replace("127.0.0.1", "localhost")   # another origin, a read-scope-style refusal

    def act(page):
        page.evaluate("u => fetch(u, {method: 'POST', body: JSON.stringify({q: 'dance', n: 2})})"
                      ".catch(() => 0)", other + "api/search")

    _drive(chrome, app.url, act)
    _wait_until(lambda: recorder._call(lambda: any(
        b["url"].endswith("/api/search") for b in recorder.guard.blocked)), "the refusal")
    blocked = recorder._call(lambda: [b for b in recorder.guard.blocked if b["url"].endswith("/api/search")])
    assert blocked[0]["reason"] == "block_origin" and '"q":"dance"' in blocked[0]["body"]
    assert all(p != "/api/search" for p, _ in app.posts)


def test_a_refused_form_data_post_keeps_its_text_fields_never_the_file(recorder, chrome, app):
    """#730: a refused FormData POST with a binary file (post_data can not decode it) keeps its text fields."""
    other = app.url.replace("127.0.0.1", "localhost")

    def act(page):
        page.evaluate("""u => { const fd = new FormData(); fd.append('action', 'shop_compare');
          fd.append('cv', new File([new Uint8Array([0x25, 0xff, 0xfe, 0x00]), 'SECRETFILE'], 'cv-dana.pdf'));
          return fetch(u, {method: 'POST', body: fd}).catch(() => 0); }""", other + "api/upload")

    _drive(chrome, app.url, act)
    _wait_until(lambda: recorder._call(lambda: any(
        b["url"].endswith("/api/upload") for b in recorder.guard.blocked)), "the refusal")
    row = [r for r in recorder.requests() if r["path_template"] == "/api/upload"][0]
    assert row["request_body_sample"] == "action=shop_compare&cv=<file>"
    assert "SECRETFILE" not in json.dumps(row) and "cv-dana" not in json.dumps(row)


def test_a_body_entry_sends_the_read_and_refuses_the_write_on_one_path(chrome, app, tmp_path):
    """#712: one path holds a read and a write. In read scope and with --never-send on the path, only the bodies the
    read_posts entries name leave Chrome (the route and the DevTools session both read the body)."""
    entries = ({"path": "/api/ajax", "body": {"action": "shop_compare"}},
               {"path": "/api/ajax", "body": {"action": "shop_search"}})
    guard = Guard(app.url, max_writes=0, read_posts=entries, never_send=("/api/ajax",))
    rec = Recorder(chrome, guard, tmp_path / "log.jsonl")
    rec.start()
    try:
        def act(page):
            page.evaluate("""async () => {
              const fd = a => { const f = new FormData(); f.append('action', a); f.append('ids', '2101,3202'); return f; };
              for (const body of [fd('shop_compare'), fd('add_item_to_cart'),
                                  new URLSearchParams({action: 'shop_search'}), new URLSearchParams({action: 'lead'})])
                await fetch('/api/ajax', {method: 'POST', body}).catch(() => 0);
            }""")

        _drive(chrome, app.url, act)
        sent = [b for path, b in app.bodies if path == "/api/ajax"]
        assert len(sent) == 2 and b"shop_compare" in sent[0] and sent[1] == b"action=shop_search"
        assert rec._call(lambda: guard.writes_seen) == 0
        causes = rec._call(lambda: {b.get("cause") for b in guard.blocked if b["url"].endswith("/api/ajax")})
        assert causes == {"never_send"}
    finally:
        rec.stop()
