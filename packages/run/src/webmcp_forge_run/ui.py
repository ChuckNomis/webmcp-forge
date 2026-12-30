"""`webmcp-forge-run ui`: a page on your own machine to start a whole run from a URL and watch each stage.

It starts the same commands a person types (`pipeline.plan_stages`), one by one, and shows each stage's state and
log. When the run ends it links to the run's `run.html`. Safety:

- it listens on 127.0.0.1 only, and answers only a `Host` of 127.0.0.1 or localhost on its own port, so a web page
  on another name cannot reach it (DNS rebinding);
- Start and Stop need the page's own `Origin` and a JSON body, so another web page you visit cannot start a run;
- one run at a time;
- the files under the out root (`out/runs/`) are served read only, inside a sandbox (their text comes from a
  scanned site and from a model, so a script in them gets no access to this server).
"""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote, unquote, urlsplit

from webmcp_forge_publish.dashboard import _csp_hash, e

from webmcp_forge_run.collect import InputError
from webmcp_forge_run.pipeline import Runner, Settings, Stage, parse_settings, plan_stages

DEFAULT_PORT = 8400
LOG_TAIL = 64 * 1024            # the page shows the end of a log
MAX_BODY = 64 * 1024
RUN_FILES = "/runs/"            # GET /runs/<path under the out root>
RUN_FILE_CSP = "sandbox allow-scripts allow-downloads"

# Dark by default, light for prefers-color-scheme: light. Colors are tokens on :root; no font or file from elsewhere.
STYLE = """
:root{color-scheme:dark;--bg:#0d1117;--panel:#161b22;--line:#30363d;--text:#e6edf3;--dim:#8b949e;--field:#0d1117;
--accent:#58a6ff;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--log:#010409;--cmd:#79c0ff}
@media (prefers-color-scheme: light){:root{color-scheme:light;--bg:#f6f8fa;--panel:#fff;--line:#d0d7de;--text:#1f2328;
--dim:#59636e;--field:#fff;--accent:#0969da;--ok:#1a7f37;--warn:#9a6700;--bad:#cf222e;--log:#f6f8fa;--cmd:#0550ae}}
*{box-sizing:border-box}
body{font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0 auto;max-width:1120px;padding:28px 16px 48px;
background:var(--bg);color:var(--text);--c:var(--dim)}
h1{font-size:24px;margin:0 0 6px;letter-spacing:-.01em}h1 span{color:var(--dim);font-weight:400}
h2{font-size:16px;margin:28px 0 10px;display:flex;align-items:center;gap:10px}
code{font:12.5px ui-monospace,SFMono-Regular,Consolas,monospace}
.note,.hint{color:var(--dim)}.note{margin:0 0 20px;max-width:80ch}.hint{font-size:12.5px;font-weight:400;margin:0}
form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
@media (max-width:760px){form{grid-template-columns:1fr}}
fieldset{min-width:0;margin:0;border:1px solid var(--line);border-radius:12px;padding:12px 16px 16px;background:var(--panel);
display:flex;flex-direction:column;gap:10px}
legend{padding:0 6px;font-weight:600;color:var(--dim);font-size:12.5px;text-transform:uppercase;letter-spacing:.05em}
legend label.check{text-transform:none;letter-spacing:0;font-size:14px;color:var(--text)}
fieldset:disabled>:not(legend){opacity:.4}fieldset>*{transition:opacity .2s}
.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
label{display:flex;flex-direction:column;gap:4px;font-weight:600;min-width:0}
label.check{flex-direction:row;align-items:flex-start;gap:8px;font-weight:400;cursor:pointer}
label.check input{margin:3px 0 0;accent-color:var(--accent)}
input,select,textarea{min-width:0;font:inherit;font-weight:400;color:var(--text);background:var(--field);padding:6px 9px;
border:1px solid var(--line);border-radius:8px;transition:border-color .15s}
input::placeholder,textarea::placeholder{color:var(--dim);opacity:.8}
input:focus-visible,select:focus-visible,textarea:focus-visible,button:focus-visible,li.stage:focus-visible{
outline:2px solid var(--accent);outline-offset:1px;border-color:var(--accent)}
.wide{grid-column:1/-1}
.actions{display:flex;gap:10px;align-items:center}
button{font:inherit;font-weight:600;padding:8px 22px;border-radius:8px;border:0;background:var(--ok);color:var(--bg);cursor:pointer;
transition:filter .15s,opacity .15s}
button:hover:not(:disabled){filter:brightness(1.12)}
button#stop{background:var(--bad)}
button:disabled{opacity:.4;cursor:default}
#error,#offline{color:var(--bad);font-weight:600;margin:0}#error:empty,#offline:empty{display:none}
.pill{--soft:color-mix(in srgb,var(--c) 16%,transparent);font-size:12px;font-weight:600;padding:2px 10px;border-radius:999px;
color:var(--c);background:var(--soft);
transition:color .3s,background-color .3s}
ol{padding:0;margin:0;list-style:none;display:grid;gap:8px}
li.stage{background:var(--panel);border:1px solid var(--line);border-left:4px solid var(--c);border-radius:10px;
padding:10px 14px;cursor:pointer;transition:border-color .3s,box-shadow .2s,opacity .3s}
li.stage:hover{box-shadow:0 0 0 1px var(--c)}li.chosen{box-shadow:0 0 0 2px var(--accent)}
.head{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.dot{width:10px;height:10px;border-radius:50%;background:var(--c);flex:none;transition:background-color .3s}
.badge{margin-left:auto;font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--c)}
.exit{font-size:12px;color:var(--dim)}.time{font:12.5px ui-monospace,SFMono-Regular,Consolas,monospace;color:var(--dim)}
.running{--c:var(--accent)}.done,.finished{--c:var(--ok)}.warning,.stopping{--c:var(--warn)}.failed,.stopped{--c:var(--bad)}
.skipped{opacity:.55}
.running .dot{animation:pulse 1.4s ease-in-out infinite}
@keyframes pulse{0%,100%{box-shadow:0 0 0 0 color-mix(in srgb,var(--c) 60%,transparent)}50%{box-shadow:0 0 0 6px transparent}}
.msg{margin-top:6px}
code.cmd{display:block;margin-top:6px;color:var(--dim);white-space:pre-wrap;word-break:break-all}
#result{margin-top:12px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
#result a{font-weight:600;color:var(--bg);background:var(--accent);padding:8px 16px;border-radius:8px;text-decoration:none}
pre{font:12.5px/1.6 ui-monospace,SFMono-Regular,Consolas,monospace;background:var(--log);color:var(--text);
border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:0;min-height:120px;max-height:560px;overflow:auto;
white-space:pre-wrap;word-break:break-word;tab-size:4}
.l-cmd{color:var(--cmd);font-weight:600}.l-ok{color:var(--ok);font-weight:600}.l-bad{color:var(--bad);font-weight:600}
@media (prefers-reduced-motion: reduce){*{transition:none!important;animation:none!important}}
"""

SCRIPT = """
const $ = (id) => document.getElementById(id);
let chosen = null, follow = true, seq = 0, shown = "", shownLog = null;
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}
async function post(path, body) {
  const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
  return data;
}
const explore = $("settings").elements.explore;
function syncExplore() { $("explore-options").disabled = !explore.checked; }   // its legend (the box) stays usable
explore.addEventListener("change", syncExplore);
syncExplore();
$("settings").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const form = $("settings"), body = {};
  for (const [k, v] of new FormData(form).entries()) body[k] = v;      // a field of a greyed group is left out
  for (const box of form.querySelectorAll("input[type=checkbox]")) body[box.name] = box.checked && !box.matches(":disabled");
  $("error").textContent = "";
  try { await post("/start", body); chosen = null; follow = true; } catch (e) { $("error").textContent = e.message; }
  refresh();
});
$("stop").addEventListener("click", async () => {
  try { await post("/stop"); } catch (e) { $("error").textContent = e.message; }
  refresh();
});
function clock(sec) {               // mm:ss, or h:mm:ss after one hour (the server measures the time, #591)
  const two = (n) => String(n).padStart(2, "0"), h = Math.floor(sec / 3600), m = Math.floor(sec / 60) % 60;
  return (h ? h + ":" : "") + two(m) + ":" + two(sec % 60);
}
function show(status) {
  const stages = status.stages || [];
  const running = stages.find((s) => s.status === "running");
  if (follow && running) chosen = running.key;
  const now = JSON.stringify(status, (k, v) => k === "seconds" ? undefined : v);
  if (now !== shown) {                // redrawn only when the run changed, so a command you selected stays selected
    shown = now;
    draw(status, stages);
  }
  stages.forEach((s, i) => {          // the timers tick without a redraw; a stage that did not run shows no time
    $("stages").children[i].querySelector(".time").textContent = s.seconds == null ? "" : clock(s.seconds);
  });
  $("total").textContent = status.seconds == null ? "" : "total " + clock(status.seconds);
  for (const li of $("stages").children) li.classList.toggle("chosen", li.dataset.key === chosen);
}
function card(key) {
  const li = el("li");
  li.dataset.key = key;
  li.tabIndex = 0;
  const pick = () => { chosen = key; follow = false; refresh(); };
  li.addEventListener("click", pick);
  li.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); pick(); } });
  return li;
}
function draw(status, stages) {
  const list = $("stages");
  if ([...list.children].map((li) => li.dataset.key).join() !== stages.map((s) => s.key).join())
    list.replaceChildren(...stages.map((s) => card(s.key)));
  stages.forEach((s, i) => {          // the same card gets the new state, so its colors fade from one to the next
    const li = list.children[i], head = el("div", "head");
    li.className = "stage " + s.status;
    head.append(el("span", "dot"), el("strong", "", s.title));
    if (s.exit_code !== null) head.append(el("span", "exit", "exit " + s.exit_code));
    head.append(el("span", "time"), el("span", "badge", s.status));
    li.replaceChildren(head);
    if (s.message) li.append(el("div", "msg", s.message));
    for (const c of s.commands) li.append(el("code", "cmd", c));
  });
  $("state").className = "pill " + status.state;
  $("state").textContent = status.state;
  $("start").disabled = status.state === "running" || status.state === "stopping";
  $("stop").disabled = status.state !== "running";
  const result = $("result");
  result.replaceChildren();
  if (status.page) {
    const a = el("a", "", "Open the run page (run.html)");
    a.href = status.page; a.target = "_blank"; a.rel = "noopener";
    result.append(a);
  }
  if (status.run_dir) result.append(el("div", "hint", "Run folder: " + status.run_dir));
  if (status.state === "stopping") result.append(el("div", "hint", "Stopping..."));
}
function paintLog(pre, text) {       // the runner's own lines get a color: "$ command" and "exit code N"
  const out = document.createDocumentFragment();
  let plain = "";
  for (const line of text.split("\\n")) {
    const cls = line.startsWith("$ ") ? "l-cmd" : /^exit code 0( after .*)?$/.test(line) ? "l-ok" : /^exit code -?\\d+( after .*)?$/.test(line) ? "l-bad" : "";
    if (!cls) { plain += line + "\\n"; continue; }
    out.append(plain, el("span", cls, line), "\\n");
    plain = "";
  }
  out.append(plain);
  pre.replaceChildren(out);
}
async function refresh() {
  const mine = ++seq;                // only the newest refresh paints: an older, slower answer is dropped
  try {
    const status = await (await fetch("/status")).json();
    if (mine !== seq) return;
    $("offline").textContent = "";
    show(status);
    if (chosen) {
      const asked = chosen;
      const text = await (await fetch("/log?stage=" + encodeURIComponent(asked))).text();
      if (mine !== seq || asked !== chosen) return;
      $("logname").textContent = "(" + asked + ")";
      const sel = window.getSelection(), pre = $("log");
      const selecting = sel && !sel.isCollapsed && pre.contains(sel.anchorNode);   // the log waits while you select in it
      if (!selecting && shownLog !== asked + "\\n" + text) {
        shownLog = asked + "\\n" + text;
        const atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30;
        paintLog(pre, text);
        if (atEnd) pre.scrollTop = pre.scrollHeight;
      }
    }
  } catch (e) {
    if (mine === seq) $("offline").textContent = "The UI does not answer. Was it stopped? Start it again with: webmcp-forge-run ui";
  }
}
async function loop() {
  await refresh();
  setTimeout(loop, 1000);             // the next one starts after this one ended: they never pile up
}
loop();
"""

BODY = """<h1>WebMCP Forge <span>&middot; start a run</span></h1>
<p class="note">Runs the README steps one by one: run folder, scan, explore (if ticked), draft, replay, review, try and
second try (if a plan is given), run page. Each stage is the same command you can type yourself (shown under it). Paths
are relative to the folder <code>webmcp-forge-run ui</code> runs in: <code>@FOLDER@</code>. <strong>Draft and Explore use a
model and cost money.</strong> Stop (or Ctrl+C in the terminal of <code>webmcp-forge-run ui</code>) stops the running stage and
skips the rest; the run page is still built.</p>
<form id="settings">
<fieldset><legend>Site</legend>
<label>Site URL <input name="url" required placeholder="https://www.example.com/"></label>
<div class="pair"><label>Site id <input name="site_id" required placeholder="demostore"></label>
<label>Run name <input name="run_name" placeholder="empty: the date and time"></label></div>
<label>Permission file <input name="permission" placeholder="permission.json"></label>
<p class="hint">Needed for any site but localhost. Allow mutations and the dry options need "scope": "write" in it.</p>
<label>Never touch: one path per line <span class="hint">scan --never-touch, explore --never-send</span>
<textarea name="never_touch" rows="3" placeholder="/my-account"></textarea></label>
</fieldset>
<fieldset><legend>Scan (no AI)</legend>
<div class="pair"><label>Max pages <input name="max_pages" inputmode="numeric" placeholder="empty: 50 (--max-pages)"></label>
<label>Max depth <input name="max_depth" inputmode="numeric" placeholder="empty: 3 (--max-depth)"></label></div>
<label class="check"><input type="checkbox" name="allow_mutations"><span>Allow mutations: the scan sends forms
(--allow-mutations). Never on a real site</span></label>
<label class="check"><input type="checkbox" name="dry_press"><span>Dry press: press each plain button that changes
something, every write refused (--dry-press)</span></label>
<label class="check"><input type="checkbox" name="dry_auth"><span>Dry auth: press log-in, get-code and sign-up with fake
values, every request they cause refused (--dry-auth)</span></label>
<label class="check"><input type="checkbox" name="dry_run_irreversible"><span>Dry irreversible: click Place order and Pay
buttons, every write refused (--dry-run-irreversible)</span></label>
</fieldset>
<fieldset><legend>Model (draft and explore)</legend>
<div class="pair"><label>Provider <select name="provider"><option value="">default (bedrock, or WEBMCP_FORGE_PROVIDER)</option>
<option>bedrock</option><option>openai</option><option>anthropic</option>
<option>openai-compatible</option><option>claude-code</option></select></label>
<label>Model <input name="model" placeholder="empty: WEBMCP_FORGE_MODEL"></label></div>
<p class="hint">The draft stage always uses the model. It costs money. The keys come from <code>.env</code>; openai-compatible
reads its address from WEBMCP_FORGE_BASE_URL there; claude-code uses your Claude Code sign-in and needs no key.</p>
</fieldset>
<fieldset id="explore-options" disabled><legend><label class="check"><input type="checkbox" name="explore"><span>Explore: a
model uses the site in a Chrome of its own (costs money)</span></label></legend>
<label>Explorer rules: one rule per line <span class="hint">each line is one --rule, at most 10. The model follows them, no code checks them: use Never touch for a hard limit</span>
<textarea name="rules" rows="3" placeholder="Never send a contact, newsletter or sign-up form."></textarea></label>
<div class="pair"><label>Token budget <input name="max_tokens" inputmode="numeric" placeholder="empty: 8000000 (0: no limit)"></label>
<label>Minutes <input name="max_minutes" inputmode="numeric" placeholder="empty: no limit"></label></div>
</fieldset>
<fieldset class="wide"><legend>Try the tools (no AI)</legend>
<label>Try plan <input name="try_plan" placeholder="empty: no try. try-plan.json (a tool the draft does not have is skipped)"></label>
<label class="check"><input type="checkbox" name="try_approved"><span>Second try: run the plan again and answer "yes" to the
loader's question, but every real write is still refused (--allow-writes --allow-write-path '^/__no_write__$', into
try/approved)</span></label>
</fieldset>
<div class="wide actions"><button type="submit" id="start">Start</button><button type="button" id="stop" disabled>Stop</button></div>
<p id="error" class="wide" role="alert"></p>
</form>
<h2>Stages <span id="state" class="pill idle">idle</span><span id="total" class="time"></span></h2><p id="offline" role="status"></p>
<p class="hint">Click a stage to see its log.</p><ol id="stages"></ol><div id="result"></div>
<h2>Log <span id="logname" class="hint"></span></h2><pre id="log"></pre>"""


def page_csp() -> str:
    return (f"default-src 'none'; style-src {_csp_hash(STYLE)}; script-src {_csp_hash(SCRIPT)}; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def render_page() -> str:
    body = BODY.replace("@FOLDER@", e(Path.cwd().as_posix()))
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>WebMCP Forge: start a run</title>'
            f'<meta name="referrer" content="no-referrer"><style>{STYLE}</style></head><body>{body}<script>{SCRIPT}</script></body></html>')


class UiState:
    """The one run of this UI (or none yet)."""

    def __init__(self, out_root: Path, plan: Callable[[Settings, Path], list[Stage]]):
        self.out_root = out_root
        self._plan = plan
        self._lock = threading.Lock()
        self.runner: Runner | None = None
        self.settings: Settings | None = None

    def start(self, form: dict[str, Any]) -> None:
        with self._lock:
            if self.runner is not None and not self.runner.finished:
                raise Busy("a run is going already: wait for it or press Stop")
            settings = parse_settings(form, self.out_root)
            runner = Runner(self._plan(settings, self.out_root), self.out_root / settings.site_id / settings.run_name)
            self.runner, self.settings = runner, settings
            runner.start()

    def stop(self, *, wait: float | None = None, grace: float = 0) -> None:
        """Stop the run; with `wait`, also wait (at most that many seconds) for its run page to be built. With `grace`,
        first give the running stage that many seconds to end by itself (it got the Ctrl+C too), then kill it."""
        runner = self.runner
        if runner is None:
            return
        if grace:
            runner.stop(kill=False)     # no new stage starts
            runner.join(grace)
        runner.stop()
        if wait is not None:
            runner.join(wait)

    def status(self) -> dict[str, Any]:
        with self._lock:
            runner, settings = self.runner, self.settings
        if runner is None or settings is None:
            return {"state": "idle", "stages": []}
        snap = runner.snapshot()
        page = runner.run_dir / "run.html"
        snap["page"] = (f"{RUN_FILES}{quote(settings.site_id)}/{quote(settings.run_name)}/run.html"
                        if snap["state"] == "finished" and page.is_file() else None)
        return snap


class Busy(Exception):
    """A run is going already."""


def own_hosts(port: int) -> set[str]:
    """The `Host` values this UI answers (and, with http://, the `Origin` values Start and Stop accept)."""
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        hosts |= {"127.0.0.1", "localhost"}      # a browser leaves out the port 80
    return hosts


class _Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"     # on Windows it would let a second UI take the same port without an error
    state: UiState


def make_server(out_root: Path, port: int = DEFAULT_PORT, *, plan: Callable[[Settings, Path], list[Stage]] = plan_stages,
                log: bool = False) -> _Server:
    """The UI server on 127.0.0.1 (never another address). Port 0 picks a free port (tests)."""
    out_root = Path(out_root)

    class Handler(BaseHTTPRequestHandler):
        server_version = "webmcp-forge-run-ui"
        server: _Server

        def log_message(self, format: str, *args: object) -> None:
            if log:
                print(f"{self.address_string()} {format % args}", file=sys.stderr)

        def _send(self, status: int, content_type: str, body: bytes, extra: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, data: dict[str, Any]) -> None:
            self._send(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8"))

        def _error(self, status: int, message: str) -> None:
            self._json(status, {"error": message})

        def _own_host(self) -> bool:
            return self.headers.get("Host", "") in own_hosts(self.server.server_address[1])

        def do_GET(self) -> None:
            if not self._own_host():
                self._error(403, f"open this page as http://127.0.0.1:{self.server.server_address[1]}/")
                return
            parts = urlsplit(self.path)
            state = self.server.state
            if parts.path == "/":
                self._send(200, "text/html; charset=utf-8", render_page().encode("utf-8"),
                           {"Content-Security-Policy": page_csp(), "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})
            elif parts.path == "/status":
                self._json(200, state.status())
            elif parts.path == "/log":
                key = parse_qs(parts.query).get("stage", [""])[0]
                file = state.runner.log_file(key) if state.runner is not None else None
                self._send(200, "text/plain; charset=utf-8", _tail(file) if file is not None else b"")
            elif parts.path.startswith(RUN_FILES):
                self._run_file(unquote(parts.path[len(RUN_FILES):]))
            else:
                self._error(404, "not found")

        do_HEAD = do_GET

        def do_POST(self) -> None:
            port = self.server.server_address[1]
            if not self._own_host() or self.headers.get("Origin") not in {f"http://{h}" for h in own_hosts(port)}:
                self._error(403, "Start and Stop work only from the UI page itself")
                return
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                self._error(415, "send JSON")
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self._error(413, "the settings are too big")
                return
            try:
                form = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                form = None
            if not isinstance(form, dict):
                self._error(400, "send a JSON object")
                return
            path = urlsplit(self.path).path
            state = self.server.state
            if path == "/start":
                try:
                    state.start(form)
                except Busy as exc:
                    self._error(409, str(exc))
                    return
                except InputError as exc:
                    self._error(400, str(exc))
                    return
                self._json(200, state.status())
            elif path == "/stop":
                state.stop()
                self._json(200, state.status())
            else:
                self._error(404, "not found")

        def _not_allowed(self) -> None:
            self._send(405, "application/json; charset=utf-8", b'{"error": "method not allowed"}', {"Allow": "GET, HEAD, POST"})

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed

        def _run_file(self, rel: str) -> None:
            root = out_root.resolve()
            try:
                target = (root / rel).resolve()
                ok = target.is_relative_to(root) and target.is_file()
            except (OSError, ValueError):
                ok = False
            if not ok:
                self._error(404, "no such file in the runs folder")
                return
            kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if kind.startswith("text/") or kind == "application/json":
                kind += "; charset=utf-8"
            if target.suffix in (".log", ".txt"):
                kind = "text/plain; charset=utf-8"
            try:
                size = target.stat().st_size
                handle = target.open("rb")
            except OSError:
                self._error(404, "cannot read that file")
                return
            with handle:
                self.send_response(200)
                for key, value in (("Content-Type", kind), ("Content-Length", str(size)), ("Cache-Control", "no-store"),
                                   ("X-Content-Type-Options", "nosniff"), ("Content-Security-Policy", RUN_FILE_CSP)):
                    self.send_header(key, value)
                self.end_headers()
                if self.command != "HEAD":
                    shutil.copyfileobj(handle, self.wfile)

    server = _Server(("127.0.0.1", port), Handler)
    server.state = UiState(out_root, plan)
    return server


def _tail(file: Path) -> bytes:
    try:
        with file.open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - LOG_TAIL))
            data = handle.read()
    except OSError:
        return b""
    if size > LOG_TAIL:
        data = b"[... the start of the log is cut here; the whole log is in the run folder ...]\n" + data
    return data.decode("utf-8", errors="replace").encode("utf-8")      # a cut in the middle of a letter: still valid UTF-8


def serve(out_root: Path, port: int = DEFAULT_PORT) -> int:
    """`webmcp-forge-run ui`: serve until Ctrl+C, then stop the running stage. Exit 0, or 2 when the port cannot be used."""
    try:
        server = make_server(out_root, port, log=False)
    except (OSError, OverflowError) as exc:
        print(f"webmcp-forge-run: cannot listen on 127.0.0.1:{port} ({getattr(exc, 'strerror', None) or exc})", file=sys.stderr)
        return 2
    print(f"webmcp-forge-run ui: open http://127.0.0.1:{server.server_address[1]}/ in a browser. "
          f"Paths in the form are relative to {Path.cwd().as_posix()}. Ctrl+C here stops the UI and the running stage.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Windows: the stage shares this console, so it got the Ctrl+C too and stops its own way (the explorer closes its
        # recorder and Chrome); it is killed only if it has not ended after 15 s. POSIX: its own group got no Ctrl+C,
        # so kill_tree sends it one.
        server.state.stop(wait=60, grace=15 if os.name == "nt" else 0)
        server.server_close()
    return 0
