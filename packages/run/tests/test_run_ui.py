"""`webmcp-forge-run ui`: the settings check, the stage commands, the runner (with fake stage commands) and the local server.

No browser, no model, no network: the stages here are tiny `python -c` commands, and the server is called with
`http.client` on 127.0.0.1.
"""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
from pathlib import Path

import pytest

from webmcp_forge_run import pipeline
from webmcp_forge_run.cli import main
from webmcp_forge_run.collect import InputError
from webmcp_forge_run.pipeline import (DONE, FAILED, SKIPPED, STOPPED, WARNING, Runner, Stage, Step, command_text, parse_settings,
                                 plan_stages)
from webmcp_forge_run.ui import RUN_FILE_CSP, UiState, make_server, own_hosts, serve

ROOT = Path("out") / "runs"


@pytest.fixture(autouse=True)
def model_in_env(monkeypatch):
    """Start needs a model (#594): these tests give it in the environment, so the stage commands have no --model."""
    monkeypatch.setenv("WEBMCP_FORGE_MODEL", "env-model")


def form(**extra):
    data = {"url": "http://localhost:8090/", "site_id": "golden-fork-local", "run_name": "r1"}
    data.update(extra)
    return data


def argv_of(stages, key):
    return [list(step.argv) for stage in stages if stage.key == key for step in stage.steps]


def all_words(stages):
    return [word for stage in stages for step in stage.steps for word in step.argv]


def permission(tmp_path, site="http://localhost:8090/", scope=None):
    record = {"site": site, "approved_by": "A Owner", "date": "2026-11-01", **({"scope": scope} if scope else {})}
    file = tmp_path / f"permission-{scope}.json"
    file.write_text(json.dumps(record), "utf-8")
    return str(file)


# --- settings -----------------------------------------------------------------------------------

def test_settings_are_checked_before_anything_runs(tmp_path):
    perm = tmp_path / "permission.json"
    perm.write_text("{}", "utf-8")
    s = parse_settings(form(permission=str(perm), never_touch="/a\n\n /b \n/a", explore=True, max_tokens="3000000",
                            max_minutes=45, provider="openai", model="gpt-6-luna", max_pages="6", max_depth=0,
                            rules=" Never pay.  \n\nNever log in.\nNever pay."), tmp_path)
    assert (s.never_touch, s.max_tokens, s.max_minutes, s.provider, s.permission) == (("/a", "/b"), 3000000, 45, "openai", str(perm))
    assert (s.max_pages, s.max_depth, s.rules) == (6, 0, ("Never pay.", "Never log in."))
    assert parse_settings(form(run_name=""), tmp_path).run_name      # empty: the date and time
    empty = parse_settings(form(max_pages="", max_depth=""), tmp_path)
    assert (empty.max_pages, empty.max_depth, empty.rules) == (None, None, ())     # empty: the scanner's own defaults


@pytest.mark.parametrize("bad, words", [
    ({"url": "--allow-mutations"}, "site URL"),
    ({"url": "file:///etc/passwd"}, "http"),
    ({"url": "javascript:alert(1)"}, "http"),
    ({"url": "https://user:pw@example.com/"}, "password"),
    ({"url": "http://localhost:8090/\n--approve"}, "one line"),
    ({"site_id": "Bad Id"}, "site id"),
    ({"site_id": "--approve"}, "option"),
    ({"run_name": "../up"}, "run name"),
    ({"never_touch": "contact"}, "must start with /"),
    ({"never_touch": "/a b"}, "must start with /"),
    ({"never_touch": "/search?q=1"}, "no query"),
    ({"model": "--allow-writes"}, "option"),
    ({"model": "a b"}, "model"),
    ({"provider": "azure"}, "provider"),
    ({"max_tokens": "-5"}, "whole number"),
    ({"max_minutes": True}, "whole number"),
    ({"max_minutes": "0"}, "1 or more"),           # the explorer refuses --max-minutes 0: refused here, before the scan runs
    ({"explore": "yes"}, "true or false"),
    ({"permission": "no/such/file.json"}, "not a file"),
    ({"try_plan": "--allow-writes"}, "option"),
    ({"max_pages": "0"}, "1 or more"),             # the scanner wants --max-pages >= 1 and --max-depth >= 0
    ({"max_depth": "-1"}, "whole number"),
    ({"dry_press": "yes"}, "true or false"),
    ({"rules": "-x"}, "option"),
    ({"rules": "x" * 201}, "200 characters"),
    ({"rules": "\n".join(f"rule {i}" for i in range(11))}, "at most 10"),
    ({"rules": ["a", 1]}, "one rule per line"),
    ({"try_approved": True}, "needs a try plan"),   # the second try is the try plan's second run
])
def test_bad_settings_are_refused(tmp_path, bad, words):
    with pytest.raises(InputError, match=words):
        parse_settings(form(**bad), tmp_path)


@pytest.mark.parametrize("flag", ["dry_press", "dry_auth", "dry_run_irreversible", "allow_mutations"])
def test_a_scan_that_writes_needs_write_scope_before_anything_runs(tmp_path, flag):
    with pytest.raises(InputError, match='"scope": "write"'):
        parse_settings(form(permission=permission(tmp_path, scope="read"), **{flag: True}), tmp_path)
    with pytest.raises(InputError, match='"scope": "write"'):
        parse_settings(form(permission=permission(tmp_path), **{flag: True}), tmp_path)        # no scope: read
    with pytest.raises(InputError, match="is for http://localhost:8090/, not other.example"):
        parse_settings(form(permission=permission(tmp_path, scope="write"), url="https://other.example/", **{flag: True}), tmp_path)
    assert getattr(parse_settings(form(permission=permission(tmp_path, scope="write"), **{flag: True}), tmp_path), flag)
    assert getattr(parse_settings(form(**{flag: True}), tmp_path), flag)     # localhost without a file: as the scanner


def test_start_needs_a_model_before_the_scan_runs(tmp_path, monkeypatch):
    """The draft stage always uses the model: no Model field and no WEBMCP_FORGE_MODEL is refused before anything runs (#594)."""
    monkeypatch.delenv("WEBMCP_FORGE_MODEL")
    monkeypatch.setenv("MANIFEST_CREATOR_MODEL", "old-model")
    with pytest.raises(InputError, match="your environment has MANIFEST_CREATOR_MODEL, the old name: rename it to WEBMCP_FORGE_MODEL"):
        parse_settings(form(), tmp_path)
    assert parse_settings(form(model="gpt-x"), tmp_path).model == "gpt-x"


def test_an_existing_run_is_never_mixed_with_a_new_one(tmp_path):
    (tmp_path / "golden-fork-local" / "r1").mkdir(parents=True)
    with pytest.raises(InputError, match="exists already"):
        parse_settings(form(), tmp_path)


# --- the stage commands --------------------------------------------------------------------------

def test_scan_only_run_writes_into_the_run_folder():
    stages = plan_stages(parse_settings(form(), Path("nowhere")), ROOT)
    assert [s.key for s in stages] == ["new", "scan", "draft", "replay", "review", "page"]
    run = "out/runs/golden-fork-local/r1"
    assert argv_of(stages, "new") == [["webmcp-forge-run", "new", "golden-fork-local", "--name", "r1"]]
    assert argv_of(stages, "scan") == [["webmcp-forge-scan", "http://localhost:8090/", "--site-id", "golden-fork-local", "--out", run]]
    assert argv_of(stages, "draft") == [["webmcp-forge-draft", f"{run}/golden-fork-local/site-map.json", "--out", run]]
    assert argv_of(stages, "replay") == [["webmcp-forge-replay", f"{run}/golden-fork-local/scan-result.json"]]
    assert argv_of(stages, "review") == [["webmcp-forge-publish", "review", f"{run}/golden-fork-local/scan-result.json", "--out", f"{run}/review/review.html"]]
    assert argv_of(stages, "page") == [["webmcp-forge-run", "page", run]]
    assert [s.always for s in stages] == [False] * 5 + [True]


def test_every_setting_goes_to_the_flag_of_the_readme_steps(tmp_path):
    p, plan = permission(tmp_path, site="https://www.example.com/", scope="write"), tmp_path / "plan.json"
    plan.write_text("[]", "utf-8")
    s = parse_settings(form(url="https://www.example.com/products/1", site_id="shop", permission=p, allow_mutations=True,
                            dry_press=True, dry_auth=True, dry_run_irreversible=True, max_pages="6", max_depth="1",
                            never_touch="/contact\n/account", explore=True, provider="bedrock", model="m-1", max_tokens=3000000,
                            max_minutes=45, rules="Never pay.\nNever send a form, don't sign up.", try_plan=str(plan),
                            try_approved=True), tmp_path)
    stages = plan_stages(s, ROOT)
    run = "out/runs/shop/r1"
    assert [st.key for st in stages] == ["new", "scan", "explore", "draft", "replay", "review", "try", "try-approved", "page"]
    assert argv_of(stages, "scan") == [["webmcp-forge-scan", "https://www.example.com/products/1", "--site-id", "shop", "--permission", p,
                                        "--allow-mutations", "--dry-press", "--dry-auth", "--dry-run-irreversible",
                                        "--max-pages", "6", "--max-depth", "1",
                                        "--never-touch", "/contact", "--never-touch", "/account", "--out", f"{run}/scanner"]]
    explore, copy = argv_of(stages, "explore")
    assert explore == ["webmcp-forge-explore", "https://www.example.com/products/1", "--site-id", "shop", "--permission", p,
                       "--seed", f"{run}/scanner/shop/site-map.json", "--never-send", "/contact", "--never-send", "/account",
                       "--rule", "Never pay.", "--rule", "Never send a form, don't sign up.",
                       "--provider", "bedrock", "--model", "m-1", "--max-tokens", "3000000", "--max-minutes", "45", "--out", run]
    assert copy == ["webmcp-forge-run", "collect", "shop", "--name", "r1", "--scanner-site-map", f"{run}/scanner/shop/site-map.json"]
    assert argv_of(stages, "draft") == [["webmcp-forge-draft", f"{run}/shop/site-map.json", "--permission", p,
                                         "--provider", "bedrock", "--model", "m-1", "--out", run]]
    assert argv_of(stages, "replay") == [["webmcp-forge-replay", f"{run}/shop/scan-result.json", "--permission", p]]
    extract, try_ = argv_of(stages, "try")
    assert extract[:2] == ["python", "-c"] and extract[3:] == [f"{run}/shop/scan-result.json", f"{run}/try-manifest/shop.json"]
    assert try_ == ["webmcp-forge-try", "shop", "--manifest", f"{run}/try-manifest/shop.json", "--plan", str(plan),
                    "--site", "https://www.example.com", "--permission", p, "--out", f"{run}/try/first"]
    assert argv_of(stages, "try-approved") == [["webmcp-forge-try", "shop", "--manifest", f"{run}/try-manifest/shop.json", "--plan", str(plan),
                                                "--site", "https://www.example.com", "--permission", p,
                                                "--allow-writes", "--allow-write-path", "^/__no_write__$", "--out", f"{run}/try/approved"]]
    assert command_text(stages[7].steps[0]).endswith("--allow-writes --allow-write-path '^/__no_write__$' --out out/runs/shop/r1/try/approved")


def test_rules_and_explore_budgets_need_explore():
    s = parse_settings(form(rules="Never pay.", max_tokens=5), Path("nowhere"))
    assert "--rule" not in all_words(plan_stages(s, ROOT))


def test_the_ui_never_adds_a_flag_that_approves_and_writes_only_to_a_path_that_does_not_exist(tmp_path):
    plan = tmp_path / "plan.json"
    plan.write_text("[]", "utf-8")
    for explore in (False, True):
        for mutations in (False, True):
            for second in (False, True):
                s = parse_settings(form(explore=explore, allow_mutations=mutations, try_plan=str(plan), try_approved=second), tmp_path)
                stages = plan_stages(s, ROOT)
                words = all_words(stages)
                assert not {"--approve", "--repair", "--resume"} & set(words)
                assert ("--allow-mutations" in words) == mutations
                writes = [step.argv for st in stages for step in st.steps if "--allow-writes" in step.argv]
                assert len(writes) == second and words.count("--allow-write-path") == second
                for argv in writes:         # only the second try, and only to the fixed path no site has
                    assert argv[0] == "webmcp-forge-try" and argv[argv.index("--allow-write-path") + 1] == "^/__no_write__$"


def test_the_draft_manifest_is_extracted_like_readme_step_6(tmp_path):
    import subprocess
    import sys
    s = parse_settings(form(try_plan=__file__), tmp_path)
    extract = argv_of(plan_stages(s, tmp_path), "try")[0]
    draft = tmp_path / "draft.json"
    draft.write_text(json.dumps({"manifest": {"site_id": "golden-fork-local", "name": "מסעדה"}}), "utf-8")
    out = tmp_path / "try-manifest" / "golden-fork-local.json"
    subprocess.run([sys.executable, extract[1], extract[2], str(draft), str(out)], check=True)
    assert json.loads(out.read_text("utf-8")) == {"site_id": "golden-fork-local", "name": "מסעדה"}


def test_the_page_shows_the_command_a_person_types():
    step = Step(("webmcp-forge-scan", "https://x.example/", "--never-touch", "/a b", "--permission", "../o'brien/p.json"))
    assert command_text(step) == """uv run webmcp-forge-scan https://x.example/ --never-touch '/a b' --permission "../o'brien/p.json\""""
    assert command_text(Step(("python", "-c", "print('x')"))) == """uv run python -c "print('x')\""""
    # a ' and a $ together: no quoting reads the same in bash and PowerShell, so it is marked, never shown wrong
    assert "cannot be quoted" in command_text(Step(("webmcp-forge-try", "--plan", "../o'brien/$x/plan.json")))


# --- the runner ---------------------------------------------------------------------------------

def py(code: str, **kw) -> Step:
    return Step(("python", "-c", code), **kw)


def run_all(stages, run_dir: Path, timeout: float = 30) -> Runner:
    runner = Runner(stages, run_dir)
    runner.start()
    runner.join(timeout)
    assert runner.finished
    return runner


def statuses(runner):
    return {s["key"]: s["status"] for s in runner.snapshot()["stages"]}


def test_runner_runs_each_stage_and_writes_its_log(tmp_path):
    run_dir = tmp_path / "run"
    runner = run_all([Stage("one", "One", (py("print('hello שלום')"), py("print('second')"))),
                      Stage("two", "Two", (py("raise SystemExit(3)", warn={3: "draft written"}),)),
                      Stage("page", "Page", (py("print('page')"),), always=True)], run_dir)
    snap = runner.snapshot()
    assert snap["state"] == "finished"
    assert statuses(runner) == {"one": DONE, "two": WARNING, "page": DONE}
    assert snap["stages"][1]["message"] == "exit code 3: draft written"
    log = (run_dir / "logs" / "one.log").read_text("utf-8")
    assert "hello שלום" in log and "second" in log and log.count("exit code 0") == 2
    assert log.startswith("$ uv run python -c ")


def test_a_failed_stage_skips_the_rest_but_the_page_is_built(tmp_path):
    runner = run_all([Stage("one", "One", (py("raise SystemExit(5)"), py("print('never')"))),
                      Stage("two", "Two", (py("print('never')"),)),
                      Stage("page", "Page", (py("print('page')"),), always=True)], tmp_path / "run")
    assert statuses(runner) == {"one": FAILED, "two": SKIPPED, "page": DONE}
    assert runner.snapshot()["stages"][0]["exit_code"] == 5
    assert "never" not in (tmp_path / "run" / "logs" / "one.log").read_text("utf-8")
    assert not (tmp_path / "run" / "logs" / "two.log").exists()


def test_a_command_that_is_not_installed_fails_its_stage(tmp_path):
    runner = run_all([Stage("one", "One", (Step(("webmcp-forge-no-such-tool",)),))], tmp_path / "run")
    assert statuses(runner) == {"one": FAILED}
    assert "uv sync" in runner.snapshot()["stages"][0]["message"]


CHILD = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2], sys.argv[3]]); time.sleep(60)"
GRANDCHILD = "import pathlib, sys, time; pathlib.Path(sys.argv[1]).write_text('up'); time.sleep(2); pathlib.Path(sys.argv[2]).write_text('alive')"


def wait_for(check, timeout: float = 20) -> None:
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)


def test_stop_ends_the_stage_and_every_process_it_started(tmp_path):
    up, alive = tmp_path / "up", tmp_path / "alive"
    runner = Runner([Stage("long", "Long", (Step(("python", "-c", CHILD, GRANDCHILD, str(up), str(alive))),)),
                     Stage("next", "Next", (py("print('never')"),)),
                     Stage("page", "Page", (py("print('page')"),), always=True)], tmp_path / "run")
    runner.start()
    wait_for(up.exists)                 # the grandchild (like Chrome under the explorer) is running
    runner.stop()
    runner.join(30)
    assert runner.finished
    assert statuses(runner) == {"long": STOPPED, "next": SKIPPED, "page": DONE}
    time.sleep(3)
    assert not alive.exists(), "a process the stage started was still running after Stop"


@pytest.fixture
def held(monkeypatch):
    """Stage commands the test controls: the first one 'runs' until the test releases it; kill_tree is only recorded."""
    made, kills = [], []

    class HeldProc:
        def __init__(self, *args, **kwargs):
            self.pid, self.code, self.running = 4242 + len(made), 0, True
            self.released = threading.Event()
            if made:
                self.released.set()             # only the first command waits for the test
            made.append(self)

        def poll(self):
            return None if self.running else self.code

        def wait(self, timeout=None):
            assert self.released.wait(10)
            self.running = False
            return self.code

    monkeypatch.setattr(pipeline.subprocess, "Popen", HeldProc)
    monkeypatch.setattr(pipeline, "kill_tree", kills.append)
    return made, kills


def three_stages():
    return [Stage("one", "One", (py("x"),)), Stage("two", "Two", (py("x"),)), Stage("page", "Page", (py("x"),), always=True)]


def test_a_stage_that_ended_by_itself_before_stop_stays_done(tmp_path, held):
    made, kills = held
    runner = Runner(three_stages(), tmp_path / "run")
    runner.start()
    wait_for(lambda: made)
    made[0].running = False                     # it ended with exit 0; the runner has not seen it yet
    runner.stop()
    assert kills == [made[0]]                   # its process group is still signalled: what it started may still run
    made[0].released.set()
    runner.join(10)
    assert statuses(runner) == {"one": DONE, "two": SKIPPED, "page": DONE}


def test_each_stage_and_the_whole_run_have_a_time(tmp_path, held):
    """The server measures the time (#591): live while a stage runs, fixed when it ended, none for a skipped stage."""
    made, _ = held
    now = [1000.0]
    runner = Runner(three_stages(), tmp_path / "run", clock=lambda: now[0])
    runner.start()
    wait_for(lambda: made)
    now[0] += 65
    snap = runner.snapshot()
    assert (snap["seconds"], [s["seconds"] for s in snap["stages"]]) == (65, [65, None, None])
    now[0] += 3660                              # the stage runs for 1h 02m 05s in all, then Stop
    runner.stop()
    made[0].released.set()
    runner.join(10)
    now[0] += 500                               # after the end, no time grows
    snap = runner.snapshot()
    assert statuses(runner) == {"one": STOPPED, "two": SKIPPED, "page": DONE}
    assert (snap["seconds"], [s["seconds"] for s in snap["stages"]]) == (3725, [3725, None, 0])
    assert (tmp_path / "run" / "logs" / "one.log").read_text("utf-8").splitlines()[-1] == "exit code 0 after 1h 02m 05s"
    assert (tmp_path / "run" / "logs" / "page.log").read_text("utf-8").splitlines()[-1] == "exit code 0 after 0m 00s"


def test_a_stage_that_ends_with_no_exit_code_still_logs_its_time(tmp_path):
    """Codex review (#591): a missing command, and a stage Stop came to before its command started."""
    now = [0.0]
    def find(name):
        now[0] += 7                             # the lookup "takes" 7 s
        return None
    runner = Runner([Stage("one", "One", (Step(("webmcp-forge-no-such-tool",)),))], tmp_path / "run", find=find, clock=lambda: now[0])
    runner.start()
    runner.join(10)
    last = (tmp_path / "run" / "logs" / "one.log").read_text("utf-8").splitlines()[-1]
    assert last.startswith("cannot find webmcp-forge-no-such-tool") and last.endswith(" after 0m 07s")
    looked = []
    def stop_at_second_step(name):              # Stop comes after the first step ended, before the second one starts
        looked.append(name)
        if len(looked) == 2:
            now[0] += 3
            stopped.stop(kill=False)
        return pipeline.find_tool(name)
    stopped = Runner([Stage("two", "Two", (py("print(1)"), py("print(2)")))], tmp_path / "run2", find=stop_at_second_step,
                     clock=lambda: now[0])
    stopped.start()
    stopped.join(10)
    assert statuses(stopped) == {"two": STOPPED}
    assert (tmp_path / "run2" / "logs" / "two.log").read_text("utf-8").splitlines()[-1] == "stopped before it started after 0m 03s"


def test_a_stage_cut_by_stop_is_stopped_even_with_exit_0(tmp_path, held):
    made, kills = held
    runner = Runner(three_stages(), tmp_path / "run")
    runner.start()
    wait_for(lambda: made)
    runner.stop()                               # still running: Stop cuts it
    made[0].released.set()                      # it handles Ctrl+C and exits 0
    runner.join(10)
    assert kills == [made[0]]
    assert statuses(runner) == {"one": STOPPED, "two": SKIPPED, "page": DONE}


def test_ctrl_c_gives_the_stage_time_to_stop_its_own_way(tmp_path, held):
    made, kills = held
    state = UiState(tmp_path / "runs", lambda settings, out_root: three_stages())
    state.start(form())
    wait_for(lambda: made)
    closing = threading.Thread(target=state.stop, kwargs={"grace": 10, "wait": 10})
    closing.start()                             # what serve() does after Ctrl+C on Windows
    wait_for(lambda: state.runner.snapshot()["state"] == "stopping")
    made[0].code = 1
    made[0].released.set()                      # the stage got the Ctrl+C too and ends by itself, inside the grace
    closing.join(15)
    assert kills == []                          # so nothing had to be killed
    assert statuses(state.runner) == {"one": STOPPED, "two": SKIPPED, "page": DONE}


def test_the_hosts_the_ui_answers():
    assert own_hosts(8400) == {"127.0.0.1:8400", "localhost:8400"}
    assert own_hosts(80) == {"127.0.0.1:80", "localhost:80", "127.0.0.1", "localhost"}   # a browser leaves out :80


def test_stop_never_cuts_the_run_page(tmp_path):
    started = tmp_path / "started"
    code = f"import pathlib, time; pathlib.Path({str(started)!r}).write_text('x'); time.sleep(1); print('page built')"
    runner = Runner([Stage("page", "Page", (py(code),), always=True)], tmp_path / "run")
    runner.start()
    wait_for(started.exists)
    runner.stop()                       # e.g. Ctrl+C while the page is being built
    runner.join(30)
    assert statuses(runner) == {"page": DONE}
    assert "page built" in (tmp_path / "run" / "logs" / "page.log").read_text("utf-8")


# --- the server ---------------------------------------------------------------------------------

def fake_plan(settings, out_root):
    return [Stage("one", "One", (py("import time; print('working', flush=True); time.sleep(30)"),)),
            Stage("page", "Page", (py("print('page')"),), always=True)]


def quick_plan(settings, out_root):
    run = out_root / settings.site_id / settings.run_name
    code = f"import pathlib; pathlib.Path({str(run / 'run.html')!r}).write_text('<p>run</p>')"
    return [Stage("page", "Page", (py(code),), always=True)]


@pytest.fixture
def ui(tmp_path, request):
    plan = getattr(request, "param", fake_plan)
    server = make_server(tmp_path / "runs", port=0, plan=plan)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.state.stop(wait=30)
    server.server_close()


def call(server, method, path, body=None, headers=None):
    port = server.server_address[1]
    sent = {"Host": f"127.0.0.1:{port}"}
    if body is not None:
        sent.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
    sent.update(headers or {})
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=sent)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, {k.lower(): v for k, v in response.getheaders()}, data


def test_the_page_has_a_strict_policy(ui):
    status, headers, body = call(ui, "GET", "/")
    assert status == 200 and b"Start" in body and b"Stop" in body
    assert Path.cwd().as_posix().encode() in body        # the page names the folder its paths are relative to
    csp = headers["content-security-policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp and "script-src 'sha256-" in csp
    assert headers["x-frame-options"] == "DENY"
    for name in ("dry_press", "dry_auth", "dry_run_irreversible", "max_pages", "max_depth", "rules", "try_approved"):
        assert f'name="{name}"'.encode() in body
    assert b'placeholder="empty: 50' in body and b'placeholder="empty: 3' in body      # the scanner's defaults
    assert b"prefers-color-scheme: light" in body and b"prefers-reduced-motion" in body
    assert b"url(" not in body and b"@import" not in body and b"style=" not in body      # nothing the policy would block


@pytest.mark.parametrize("host", ["evil.example:80", "127.0.0.1", "127.0.0.1.nip.io"])
def test_another_host_name_gets_nothing(ui, host):
    for path in ("/", "/status", "/log?stage=one"):
        assert call(ui, "GET", path, headers={"Host": host})[0] == 403
    assert call(ui, "POST", "/start", form(), headers={"Host": host})[0] == 403


@pytest.mark.parametrize("headers, code", [
    ({"Origin": ""}, 403),
    ({"Origin": "http://evil.example"}, 403),
    ({"Origin": "null"}, 403),
    ({"Content-Type": "text/plain"}, 415),
    ({"Content-Type": "application/x-www-form-urlencoded"}, 415),
])
def test_another_web_page_cannot_start_a_run(ui, headers, code):
    assert call(ui, "POST", "/start", form(), headers=headers)[0] == code
    assert json.loads(call(ui, "GET", "/status")[2])["state"] == "idle"


def test_start_shows_progress_and_stop_ends_it(ui, tmp_path):
    status, _, body = call(ui, "POST", "/start", form())
    assert status == 200, body
    wait_for(lambda: b"working" in call(ui, "GET", "/log?stage=one")[2])
    snap = json.loads(call(ui, "GET", "/status")[2])
    assert snap["state"] == "running" and snap["run_dir"].endswith("runs/golden-fork-local/r1")
    assert [(s["key"], s["status"]) for s in snap["stages"]] == [("one", "running"), ("page", "waiting")]
    status, _, body = call(ui, "POST", "/start", form(run_name="r2"))
    assert status == 409 and b"going already" in body           # one run at a time
    assert call(ui, "POST", "/stop", {})[0] == 200
    wait_for(lambda: json.loads(call(ui, "GET", "/status")[2])["state"] == "finished")
    snap = json.loads(call(ui, "GET", "/status")[2])
    assert [s["status"] for s in snap["stages"]] == ["stopped", "done"]
    assert snap["page"] is None                                    # the fake page stage writes no run.html


def test_bad_settings_come_back_as_one_sentence(ui):
    status, _, body = call(ui, "POST", "/start", form(url="--allow-mutations"))
    assert status == 400 and "site URL" in json.loads(body)["error"]


@pytest.mark.parametrize("ui", [quick_plan], indirect=True)
def test_the_finished_run_links_to_its_page_and_serves_it_in_a_sandbox(ui, tmp_path):
    assert call(ui, "POST", "/start", form())[0] == 200
    wait_for(lambda: json.loads(call(ui, "GET", "/status")[2])["state"] == "finished")
    link = json.loads(call(ui, "GET", "/status")[2])["page"]
    assert link == "/runs/golden-fork-local/r1/run.html"
    status, headers, body = call(ui, "GET", link)
    assert status == 200 and body == b"<p>run</p>"
    assert headers["content-security-policy"] == RUN_FILE_CSP and headers["content-type"].startswith("text/html")


@pytest.mark.parametrize("path", ["/runs/../secret.txt", "/runs/%2e%2e/secret.txt", "/runs/..%2fsecret.txt",
                                  "/runs/golden-fork-local", "/runs/C:/Windows/win.ini", "/runs/%00"])
def test_only_files_under_the_runs_folder_are_served(ui, tmp_path, path):
    (tmp_path / "secret.txt").write_text("secret", "utf-8")
    (tmp_path / "runs" / "golden-fork-local").mkdir(parents=True)
    status, _, body = call(ui, "GET", path)
    assert status == 404 and b"secret" not in body


def test_other_methods_are_refused(ui):
    assert call(ui, "PUT", "/start", form())[0] == 405
    assert call(ui, "POST", "/elsewhere", {})[0] == 404


def test_ui_exits_2_when_the_port_is_taken(tmp_path, capsys):
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    try:
        assert serve(tmp_path, blocker.getsockname()[1]) == 2
    finally:
        blocker.close()
    assert "cannot listen" in capsys.readouterr().err


def test_ui_is_a_subcommand(capsys):
    with pytest.raises(SystemExit) as exit_:
        main(["ui", "--help"])
    assert exit_.value.code == 0 and "--port" in capsys.readouterr().out


@pytest.mark.parametrize("provider", ["anthropic", "openai-compatible", "claude-code"])
def test_every_provider_of_the_drafter_can_be_picked(provider):
    """The page offers each provider the commands take, and the settings accept it."""
    from webmcp_forge_drafter.cli import PROVIDERS as TOOL_PROVIDERS
    from webmcp_forge_run.pipeline import PROVIDERS
    from webmcp_forge_run.ui import BODY
    assert set(PROVIDERS) - {""} == set(TOOL_PROVIDERS)
    assert f"<option>{provider}</option>" in BODY
