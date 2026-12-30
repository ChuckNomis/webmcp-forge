"""webmcp-forge-explore: options, refusals (exit 2, nothing written), start failures (exit 4), agent
errors (exit 1), budget stops (exit 0) and cleanup. Fakes only: no browser, no model, no MCP.

Named test_explore_cli.py, not test_cli.py: scanner/tests/test_cli.py has that basename.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

import webmcp_forge_explorer.cli as cli
from scripted_model import (FakeRecorder, ScriptedChatModel, call, fake_browser_tools, run_async,
                            say)
from webmcp_forge_explorer.runner import write_run_meta
from webmcp_forge_scanner.login import Login, LoginFailed
from webmcp_forge_schema import validate_doc

LOCAL = "http://127.0.0.1:9/"
OPTIONS = ("--site-id", "--permission", "--seed", "--rescan", "--resume", "--provider", "--model",
           "--profile", "--max-steps-per-task", "--max-tokens", "--max-minutes", "--max-writes",
           "--action-delay-ms", "--email-domain", "--login-url", "--login-user",
           "--login-password-env", "--login-secret", "--out")


def run_main(argv, **kw):
    """main() on a worker thread: in a full test run the shared sync Playwright holds an event
    loop on the main thread, and asyncio.run refuses to start there."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(cli.main, argv, **kw).result(timeout=120)


class Events(list):
    pass


@pytest.fixture
def fakes(monkeypatch):
    """Fake ChromeProcess and Recorder in the cli module; `events` records start/close calls."""
    events = Events()
    events.chrome_fails = False
    events.recorder_fails = False
    events.stop_interrupts = False
    events.login_fails = False

    class FakeChrome:
        def __init__(self, **kw):
            events.append(("chrome init", kw))

        def start(self):
            if events.chrome_fails:
                raise RuntimeError("Chrome did not open its debugging port in time")
            events.append("chrome start")
            return "http://127.0.0.1:1"

        def close(self):
            events.append("chrome close")

    class FakeRec(FakeRecorder):
        def __init__(self, cdp_url, guard, log_path, identity=None):
            super().__init__(pages=[{"id": "p1", "url": LOCAL}])
            events.append(("recorder init", cdp_url, log_path.name, identity["email"]))
            events.guard = guard
            del self.stop   # FakeRecorder keeps its canned stop text in `stop`; here it is the method

        def stop_reason(self):
            return None

        def start(self):
            if events.recorder_fails:
                raise RuntimeError("Recorder could not start")
            events.append("recorder start")

        def stop(self):
            events.append("recorder stop")
            if events.stop_interrupts:
                raise KeyboardInterrupt

        def log_in(self, login):
            events.append(("log in", login.url, login.username))
            if events.login_fails:
                raise LoginFailed("the site did not accept the login")

    monkeypatch.setattr(cli, "ChromeProcess", FakeChrome)
    monkeypatch.setattr(cli, "Recorder", FakeRec)
    monkeypatch.delenv("WEBMCP_FORGE_PROVIDER", raising=False)
    monkeypatch.delenv("WEBMCP_FORGE_MODEL", raising=False)
    return events


def tools_factory(events, fail=False):
    async def factory(cdp_url):
        if fail:
            raise RuntimeError("npx: chrome-devtools-mcp not found")
        events.append(("tools start", cdp_url))

        async def close():
            events.append("tools close")
        return fake_browser_tools(), close
    return factory


def llm_returning(model, seen=None):
    def factory(model_id, profile, **kw):
        if seen is not None:
            seen.append((model_id, profile, kw))
        return model
    return factory


def plan_over_budget():
    """A plan answer that spends the whole token budget (--max-tokens 1): pick stops at once."""
    return ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "order", "start_url": LOCAL}]}), tokens=50)], calls=[])


def base_args(tmp_path, *extra):
    return [LOCAL, "--site-id", "shop", "--model", "m1", "--out", str(tmp_path / "out"),
            "--action-delay-ms", "0", *extra]


def test_help_lists_every_option(capsys):
    assert run_main(["--help"]) == 0
    text = capsys.readouterr().out
    for option in OPTIONS:
        assert option in text, option
    assert "bedrock" in text and "openai" in text


def test_non_local_site_needs_a_permission_file_exit_2(tmp_path, fakes, capsys):
    out = tmp_path / "out"
    argv = ["https://shop.example.com/", "--site-id", "shop", "--model", "m1", "--out", str(out)]
    assert run_main(argv, browser_tools_factory=tools_factory(fakes)) == 2
    assert "--permission" in capsys.readouterr().err
    assert not out.exists() and fakes == []


def test_permission_for_another_site_exit_2(tmp_path, fakes, capsys):
    perm = tmp_path / "perm.json"
    perm.write_text(json.dumps({"site": "https://other.example.com", "approved_by": "Dana",
                                "date": "2026-10-22"}), encoding="utf-8")
    out = tmp_path / "out"
    argv = ["https://shop.example.com/", "--site-id", "shop", "--model", "m1", "--out", str(out),
            "--permission", str(perm)]
    assert run_main(argv, browser_tools_factory=tools_factory(fakes)) == 2
    assert "other.example.com" in capsys.readouterr().err
    assert not out.exists() and fakes == []


@pytest.mark.parametrize("site_id", ["Shop", "-shop", "shop_1", "shop\n", "a" * 64])
def test_bad_site_id_exit_2(tmp_path, fakes, site_id):
    out = tmp_path / "out"
    argv = [LOCAL, "--site-id", site_id, "--model", "m1", "--out", str(out)]
    assert run_main(argv) == 2
    assert not out.exists() and fakes == []


@pytest.mark.parametrize("argv", [
    ["ftp://x/", "--site-id", "shop", "--model", "m1"],           # not http(s)
    [LOCAL, "--site-id", "shop"],                                  # no model anywhere
    [LOCAL, "--site-id", "shop", "--model", "m1", "--max-writes", "-1"],
    [LOCAL, "--site-id", "shop", "--model", "m1", "--max-steps-per-task", "0"],
    [LOCAL, "--site-id", "shop", "--model", "m1", "--provider", "geminy"],
    [LOCAL, "--model", "m1"],                                      # no --site-id
])
def test_bad_input_exit_2(tmp_path, fakes, argv):
    out = tmp_path / "out"
    assert run_main([*argv, "--out", str(out)]) == 2
    assert not out.exists() and fakes == []


def test_no_model_names_the_old_env_name(tmp_path, fakes, monkeypatch, capsys):
    monkeypatch.setenv("MANIFEST_CREATOR_MODEL", "old-model")     # #594
    assert run_main([LOCAL, "--site-id", "shop", "--out", str(tmp_path / "out")]) == 2
    assert "your environment has MANIFEST_CREATOR_MODEL, the old name: rename it to WEBMCP_FORGE_MODEL" in capsys.readouterr().err


def test_bad_seed_exit_2(tmp_path, fakes, capsys):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"kind": "webmcp-forge.site_map"}), encoding="utf-8")
    assert run_main(base_args(tmp_path, "--seed", str(seed))) == 2
    assert "seed" in capsys.readouterr().err
    assert not (tmp_path / "out").exists() and fakes == []


def _seed_for(tmp_path, target_url):
    from webmcp_forge_schema import EXAMPLES_DIR
    seed = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    seed["scan"]["target_url"] = target_url
    path = tmp_path / "seed.json"
    path.write_text(json.dumps(seed), encoding="utf-8")
    return path


@pytest.mark.parametrize("seed_url", ["http://localhost:3003/", "http://127.0.0.1:8/",
                                      "https://127.0.0.1:9/"])
def test_a_seed_from_another_site_exit_2_before_chrome(tmp_path, fakes, capsys, seed_url):
    """A seed scanned on another origin would have its pages and forms rebound to the explored
    site (the merged map takes the run's target_url): refused, nothing written, no Chrome."""
    seed = _seed_for(tmp_path, seed_url)
    code = run_main(base_args(tmp_path, "--seed", str(seed)),
                    llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 2
    err = capsys.readouterr().err
    assert "seed" in err and seed_url.rstrip("/") in err
    assert not (tmp_path / "out").exists() and fakes == []


def test_a_seed_from_the_same_site_runs(tmp_path, fakes):
    seed = _seed_for(tmp_path, "http://127.0.0.1:9/start")   # another path, same origin
    code = run_main(base_args(tmp_path, "--seed", str(seed), "--max-tokens", "1"),
                    llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0 and "chrome start" in fakes


def _rescan_draft(tmp_path, items, sha=None):
    """#375: a draft with these rescan requests, next to the site map it was made for (the seed)."""
    from webmcp_forge_schema import EXAMPLES_DIR
    from webmcp_forge_schema.rescan import site_map_sha256
    seed = json.loads(_seed_for(tmp_path, LOCAL).read_text("utf-8"))
    folder = tmp_path / "scan"
    folder.mkdir(exist_ok=True)
    (folder / "site-map.json").write_text(json.dumps(seed), encoding="utf-8")
    draft = json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))
    draft["rescan_requests"] = items
    draft["rescan_site_map_sha256"] = sha or site_map_sha256(seed)
    path = folder / "scan-result.json"
    path.write_text(json.dumps(draft), encoding="utf-8")
    return path


EXPLORE = {"id": "r1", "kind": "explore", "target": {"url": "/start"}, "reason": "Open one room page.",
           "evidence": [{"page": "/"}]}
PAGE_ASK = {**EXPLORE, "id": "r2", "kind": "page", "reason": "Read the page."}


def test_rescan_runs_only_the_agents_experiments(tmp_path, fakes, capsys):
    model = ScriptedChatModel(responses=[say("done", tokens=1)], calls=[])
    code = run_main(base_args(tmp_path, "--rescan", str(_rescan_draft(tmp_path, [EXPLORE, PAGE_ASK]))),
                    llm_factory=llm_returning(model), browser_tools_factory=tools_factory(fakes))
    assert code == 0
    assert "experiments: r1" in capsys.readouterr().err   # the page kind is the scanner's
    assert len(model.calls) == 1 and "Open one room page." in model.calls[0][1].content   # no plan call
    doc = json.loads((tmp_path / "out" / "shop" / "site-map.json").read_text("utf-8"))
    assert validate_doc("site-map", doc) == []
    assert doc["pages"][0]["id"] == "p1" and len(doc["pages"]) > 1   # the seed (the site map next to the draft) is in it
    assert [(r["rescan_id"], r["kind"], r["status"]) for r in doc["rescans"]] == [("r1", "explore", "done")]
    assert doc["scan"]["explorer"]["limits"]["max_steps_per_task"] == 15


@pytest.mark.parametrize("items, sha, message", [
    ([EXPLORE], "0" * 64, "does not match this site map"),
    ([PAGE_ASK], None, "has no explore request that passed the check"),
    ([{**EXPLORE, "target": {"url": "http://evil.example/"}}], None, "refused: scan-result: rescan r1: url"),
])
def test_rescan_refusals_exit_2_before_chrome(tmp_path, fakes, capsys, items, sha, message):
    draft = _rescan_draft(tmp_path, items, sha)
    assert run_main(base_args(tmp_path, "--rescan", str(draft))) == 2
    assert message in capsys.readouterr().err
    assert not (tmp_path / "out").exists() and fakes == []


def test_rescan_never_writes_over_its_seed(tmp_path, fakes, capsys):
    """Codex: the draft's hash is bound to the seed; a run that wrote over it could not resume."""
    draft = _rescan_draft(tmp_path, [EXPLORE])
    argv = [LOCAL, "--site-id", "scan", "--model", "m1", "--out", str(tmp_path), "--rescan", str(draft)]
    assert run_main(argv) == 2
    assert "--rescan would write over its seed" in capsys.readouterr().err and fakes == []


def test_a_resume_needs_the_same_experiments(tmp_path, fakes, capsys):
    draft = _rescan_draft(tmp_path, [EXPLORE])
    site_dir = tmp_path / "out" / "shop"
    seed = json.loads((draft.parent / "site-map.json").read_text("utf-8"))
    write_run_meta(site_dir, site_id="shop", target_url=LOCAL, model="m1", seed=seed)   # a run without --rescan
    (site_dir / "explorer-state.sqlite").write_bytes(b"saved")
    assert run_main(base_args(tmp_path, "--rescan", str(draft), "--resume")) == 2
    assert "the --rescan experiments are not the ones of the saved run" in capsys.readouterr().err


def test_resume_mismatch_exit_2_and_writes_nothing(tmp_path, fakes, capsys):
    # No saved run at all: refused, and the folder is not even created.
    assert run_main(base_args(tmp_path, "--resume")) == 2
    assert not (tmp_path / "out").exists()
    # A saved run for another model: refused, the saved files are not touched.
    site_dir = tmp_path / "out" / "shop"
    write_run_meta(site_dir, site_id="shop", target_url=LOCAL, model="other-model")
    (site_dir / "explorer-state.sqlite").write_bytes(b"saved")
    before = {p.name: p.read_bytes() for p in site_dir.iterdir()}
    assert run_main(base_args(tmp_path, "--resume")) == 2
    assert "model" in capsys.readouterr().err
    assert {p.name: p.read_bytes() for p in site_dir.iterdir()} == before
    assert fakes == []


def test_existing_saved_run_without_resume_exit_2(tmp_path, fakes, capsys):
    site_dir = tmp_path / "out" / "shop"
    site_dir.mkdir(parents=True)
    (site_dir / "explorer-state.sqlite").write_bytes(b"saved")
    assert run_main(base_args(tmp_path)) == 2
    err = capsys.readouterr().err
    assert "--resume" in err and "--out" in err
    assert [p.name for p in site_dir.iterdir()] == ["explorer-state.sqlite"]
    assert (site_dir / "explorer-state.sqlite").read_bytes() == b"saved"
    assert fakes == []


def test_chrome_start_failure_exit_4(tmp_path, fakes, capsys):
    fakes.chrome_fails = True
    code = run_main(base_args(tmp_path), llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 4
    assert "Chrome" in capsys.readouterr().err
    assert "chrome close" in fakes and not any(isinstance(e, tuple) and e[0] == "tools start"
                                               for e in fakes)


def test_recorder_start_failure_exit_4(tmp_path, fakes):
    fakes.recorder_fails = True
    code = run_main(base_args(tmp_path), llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 4
    assert "chrome close" in fakes and "recorder stop" in fakes


def test_tools_start_failure_exit_4(tmp_path, fakes, capsys):
    code = run_main(base_args(tmp_path), llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes, fail=True))
    assert code == 4
    assert "DevTools" in capsys.readouterr().err
    assert fakes[-2:] == ["recorder stop", "chrome close"]


def test_agent_error_exit_1(tmp_path, fakes, capsys):
    broken = ScriptedChatModel(responses=[], calls=[])   # the plan call raises
    code = run_main(base_args(tmp_path), llm_factory=llm_returning(broken),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 1
    err = [l for l in capsys.readouterr().err.strip().splitlines() if not l.startswith("budget:")]
    assert len(err) == 1 and err[0].startswith("error:")


def test_budget_stop_exit_0_and_reported(tmp_path, fakes, capsys):
    code = run_main(base_args(tmp_path, "--max-tokens", "1"),
                    llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    site_dir = tmp_path / "out" / "shop"
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert "token budget spent" in last and str(site_dir / "site-map.json") in last
    doc = json.loads((site_dir / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert doc["scan"]["explorer"]["stop_reason"] == "token budget spent"
    assert doc["scan"]["explorer"]["limits"]["max_tokens"] == 1
    for name in ("explorer-state.sqlite", "explorer-run.json", "explorer-transcript.json"):
        assert (site_dir / name).exists(), name
    run = json.loads((site_dir / "explorer-run.json").read_text(encoding="utf-8"))
    import hashlib
    assert run == {"site_id": "shop", "target_url": LOCAL, "model": "m1", "login": False,
                   "target_url_sha256": hashlib.sha256(LOCAL.encode()).hexdigest(),
                   "never_send": [], "rules": [], "seed_sha256": None, "rescan_sha256": None}


def test_max_tokens_has_a_default_budget_printed_at_the_start(tmp_path, fakes, capsys):
    """A forgotten --max-tokens still stops the run (#248): 6.4M tokens in 11 minutes on demostore."""
    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "order", "start_url": LOCAL}]}),
            tokens=cli.DEFAULT_MAX_TOKENS)], calls=[])
    code = run_main(base_args(tmp_path), llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    printed = capsys.readouterr()
    budget = [l for l in printed.err.splitlines() if l.startswith("budget:")]
    assert budget == ["budget: 8000000 tokens (--max-tokens 0 for no limit), no time limit"]
    assert "token budget spent" in printed.out.strip().splitlines()[-1]
    doc = json.loads((tmp_path / "out" / "shop" / "site-map.json").read_text(encoding="utf-8"))
    assert doc["scan"]["explorer"]["limits"]["max_tokens"] == 8_000_000


def test_max_tokens_0_turns_the_budget_off(tmp_path, fakes, capsys):
    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "order", "start_url": LOCAL}]}), tokens=9_000_000),
        call("start_flow", {"name": "order"}),
        call("end_flow", {"why": "orders", "outcome": "completed"}),
        say("done"),
    ], calls=[])
    code = run_main(base_args(tmp_path, "--max-tokens", "0", "--max-minutes", "30"),
                    llm_factory=llm_returning(model), browser_tools_factory=tools_factory(fakes))
    assert code == 0
    printed = capsys.readouterr()
    assert "budget: no token limit, 30 minutes" in printed.err
    assert "all tasks done" in printed.out.strip().splitlines()[-1]
    doc = json.loads((tmp_path / "out" / "shop" / "site-map.json").read_text(encoding="utf-8"))
    assert doc["scan"]["explorer"]["limits"]["max_tokens"] is None


def test_a_run_saves_its_never_send_paths_and_rules_and_a_resume_must_give_the_same(tmp_path, fakes,
                                                                                    capsys):
    safety = ("--never-send", "/contact", "--rule", "never send a newsletter form")
    code = run_main(base_args(tmp_path, "--max-tokens", "1", *safety),
                    llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    site_dir = tmp_path / "out" / "shop"
    run = json.loads((site_dir / "explorer-run.json").read_text(encoding="utf-8"))
    assert run["never_send"] == ["/contact"] and run["rules"] == ["never send a newsletter form"]
    capsys.readouterr()
    n = len(fakes)
    # Without them, a resume would explore with no path refused: it is refused itself
    assert run_main(base_args(tmp_path, "--resume"), browser_tools_factory=tools_factory(fakes)) == 2
    assert "--never-send" in capsys.readouterr().err
    assert run_main(base_args(tmp_path, "--resume", "--never-send", "/contact"),
                    browser_tools_factory=tools_factory(fakes)) == 2
    assert "--rule" in capsys.readouterr().err
    assert len(fakes) == n                     # nothing started


def test_a_full_task_runs_with_the_identity_and_guard_of_the_options(tmp_path, fakes, capsys):
    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "order", "start_url": LOCAL}]})),
        call("start_flow", {"name": "order"}),
        call("end_flow", {"why": "orders", "outcome": "completed"}),
        say("done"),
    ], calls=[])
    code = run_main(base_args(tmp_path, "--email-domain", "test.dev", "--max-writes", "7"),
                    llm_factory=llm_returning(model), browser_tools_factory=tools_factory(fakes))
    assert code == 0
    assert "all tasks done" in capsys.readouterr().out.strip().splitlines()[-1]
    assert ("recorder init", "http://127.0.0.1:1", "explorer-log.jsonl",
            "scan+shop@test.dev") in fakes
    assert fakes.guard.max_writes == 7 and fakes.guard.site_host == "127.0.0.1"
    chrome_kw = next(e[1] for e in fakes if isinstance(e, tuple) and e[0] == "chrome init")
    assert chrome_kw["blocked_hosts"] == fakes.guard.extra_payment_hosts
    assert model.cursor == len(model.responses)


def test_resume_continues_the_saved_run(tmp_path, fakes, capsys):
    # Run one stops on the token budget after the plan; run two (same model) resumes it with a
    # larger budget and finishes the open task.
    first = run_main(base_args(tmp_path, "--max-tokens", "1"),
                     llm_factory=llm_returning(plan_over_budget()),
                     browser_tools_factory=tools_factory(fakes))
    assert first == 0
    model = ScriptedChatModel(responses=[call("give_up", {"reason": "no"}), say("bye")], calls=[])
    second = run_main(base_args(tmp_path, "--resume"), llm_factory=llm_returning(model),
                      browser_tools_factory=tools_factory(fakes))
    assert second == 0
    assert "all tasks done" in capsys.readouterr().out.strip().splitlines()[-1]
    assert model.cursor == len(model.responses)   # no new plan call: the saved tasks were used


def test_a_claude_code_limit_stops_the_run_and_a_resume_does_the_task(tmp_path, fakes, capsys):
    """#2: the plan's limit is not a failed task (every next one would fail too): exit 1, then --resume."""
    from webmcp_forge_drafter.claude_code import ClaudeCodeStop

    class Limited(ScriptedChatModel):
        def _generate(self, *a, **kw):
            if self.cursor == len(self.responses):
                raise ClaudeCodeStop("claude-code stopped: You've hit your limit")
            return super()._generate(*a, **kw)

    plan = say(json.dumps({"tasks": [{"goal": "buy", "start_url": LOCAL}, {"goal": "sign up", "start_url": LOCAL}]}))
    first = Limited(responses=[plan, call("note", {"text": "seen"}, tokens=200)], calls=[])
    assert run_main(base_args(tmp_path), llm_factory=llm_returning(first),
                    browser_tools_factory=tools_factory(fakes)) == 1
    err = capsys.readouterr().err
    assert "hit your limit" in err and "--resume" in err and "tokens used: 200" in err   # the calls before it count
    doc = json.loads((tmp_path / "out" / "shop" / "site-map.json").read_text("utf-8"))   # what it found is kept
    assert doc["scan"]["explorer"]["stop_reason"].startswith("model stopped: ")
    assert [n["detail"].split(" (")[0] for n in doc["not_explored"]] == ["buy", "sign up"]
    model = ScriptedChatModel(responses=[call("give_up", {"reason": "no"}), say("bye")] * 2, calls=[])
    assert run_main(base_args(tmp_path, "--resume"), llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes)) == 0
    assert model.cursor == 4   # the stopped task ran again, then the next one


def test_openai_provider_goes_through_the_factory(tmp_path, fakes, monkeypatch):
    seen = []
    monkeypatch.setenv("WEBMCP_FORGE_MODEL", "gpt-x")
    argv = [LOCAL, "--site-id", "shop", "--provider", "openai", "--max-tokens", "1",
            "--out", str(tmp_path / "out"), "--action-delay-ms", "0"]
    code = run_main(argv, llm_factory=llm_returning(plan_over_budget(), seen),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    model_id, profile, kw = seen[0]
    assert model_id == "gpt-x" and kw["provider"] == "openai"


def test_bedrock_is_the_default_provider_and_profile_is_passed(tmp_path, fakes):
    seen = []
    code = run_main(base_args(tmp_path, "--max-tokens", "1", "--profile", "dev"),
                    llm_factory=llm_returning(plan_over_budget(), seen),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    model_id, profile, kw = seen[0]
    assert (model_id, profile) == ("m1", "dev") and kw.get("provider", "bedrock") == "bedrock"


def test_chrome_and_recorder_closed_on_every_exit(tmp_path, fakes):
    # agent error
    run_main(base_args(tmp_path), llm_factory=llm_returning(ScriptedChatModel(responses=[],
                                                                              calls=[])),
             browser_tools_factory=tools_factory(fakes))
    assert fakes[-3:] == ["tools close", "recorder stop", "chrome close"]
    # normal end
    fakes.clear()
    run_main(base_args(tmp_path, "--max-tokens", "1", "--out", str(tmp_path / "o2")),
             llm_factory=llm_returning(plan_over_budget()),
             browser_tools_factory=tools_factory(fakes))
    assert fakes[-3:] == ["tools close", "recorder stop", "chrome close"]


def test_ctrl_c_cleans_up_and_exits_1(tmp_path, fakes):
    class Interrupting(ScriptedChatModel):
        def _generate(self, *a, **kw):
            raise KeyboardInterrupt

    code = run_main(base_args(tmp_path), llm_factory=llm_returning(Interrupting(responses=[],
                                                                                calls=[])),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 1
    assert fakes[-3:] == ["tools close", "recorder stop", "chrome close"]


def test_action_delay_sleeps_after_each_browser_tool_call():
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    tools = cli.with_action_delay(fake_browser_tools(), 250, sleep=fake_sleep)
    by_name = {t.name: t for t in tools}
    assert set(by_name) == {t.name for t in fake_browser_tools()}
    assert by_name["click"].description == "Fake click."

    async def go():
        await by_name["navigate_page"].ainvoke({"url": "http://x/"})
        return await by_name["click"].ainvoke({"text": "a"})
    assert run_async(go()) == "click ok"
    assert slept == [0.25, 0.25]
    assert cli.with_action_delay(fake_browser_tools(), 0)[0].name == "navigate_page"


def test_resume_after_a_crash_in_plan_plans_again(tmp_path, fakes, capsys):
    broken = ScriptedChatModel(responses=[], calls=[])   # the plan call raises
    assert run_main(base_args(tmp_path), llm_factory=llm_returning(broken),
                    browser_tools_factory=tools_factory(fakes)) == 1
    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "order", "start_url": LOCAL}]})),
        call("give_up", {"reason": "no"}), say("bye"),
    ], calls=[])
    code = run_main(base_args(tmp_path, "--resume"), llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    out = capsys.readouterr()
    assert "starting the run again" in out.err
    assert "all tasks done" in out.out.strip().splitlines()[-1]
    assert model.cursor == len(model.responses)          # plan ran again, then the task
    assert "Website:" in model.calls[0][-1].content       # the first call is the plan call
    doc = json.loads((tmp_path / "out" / "shop" / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []


def test_clear_site_data_gives_up_after_its_timeout(monkeypatch):
    import threading
    import time

    release = threading.Event()

    def hanging(cdp_url, origin):
        release.wait(30)   # a CDP call that never answers
    monkeypatch.setattr(cli, "_clear_site_data_now", hanging)
    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            cli.clear_site_data("http://127.0.0.1:1", "http://127.0.0.1:9", timeout=0.2)
        assert time.monotonic() - started < 5
    finally:
        release.set()


SECRET_URL = "http://alice:pw-s3cret@127.0.0.1:9/?token=secret-token"


def test_a_secret_in_the_url_is_written_nowhere(tmp_path, fakes, capsys):
    out = tmp_path / "out"
    argv = [SECRET_URL, "--site-id", "shop", "--model", "m1", "--out", str(out),
            "--action-delay-ms", "0", "--max-tokens", "1"]
    assert run_main(argv, llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes)) == 0
    site_dir = out / "shop"
    run = json.loads((site_dir / "explorer-run.json").read_text(encoding="utf-8"))
    assert run["target_url"] == "http://127.0.0.1:9/?token=REDACTED"
    doc = json.loads((site_dir / "site-map.json").read_text(encoding="utf-8"))
    assert doc["scan"]["target_url"] == "http://127.0.0.1:9/?token=REDACTED"
    printed = capsys.readouterr()
    for secret in ("secret-token", "alice", "pw-s3cret@"):
        for f in site_dir.iterdir():
            assert secret.encode() not in f.read_bytes(), (secret, f.name)
        assert secret not in printed.out and secret not in printed.err
    # The same URL resumes (matched by its hash); another token is refused, shown redacted.
    model = ScriptedChatModel(responses=[call("give_up", {"reason": "no"}), say("bye")], calls=[])
    assert run_main([*argv[:-2], "--resume"], llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes)) == 0
    other = SECRET_URL.replace("secret-token", "other-secret")
    assert run_main([other, *argv[1:-2], "--resume"]) == 2
    err = capsys.readouterr().err
    assert "target_url" in err and "other-secret" not in err and "secret-token" not in err


def test_resume_needs_the_exact_url(tmp_path):
    from webmcp_forge_explorer.runner import ResumeMismatch, check_resume
    write_run_meta(tmp_path, site_id="shop", target_url="http://h/?q=a", model="m")
    check_resume(tmp_path, site_id="shop", target_url="http://h/?q=a", model="m")
    with pytest.raises(ResumeMismatch) as exc:
        check_resume(tmp_path, site_id="shop", target_url="http://h/?q=b", model="m")
    assert "q=a" not in str(exc.value) and "q=b" not in str(exc.value)


def test_every_task_failed_exit_1(tmp_path, fakes, capsys):
    model = ScriptedChatModel(responses=[   # the task's agent call runs out of answers: it fails
        say(json.dumps({"tasks": [{"goal": "order http://u:pw@x/?token=abc", "start_url": LOCAL}]})),
    ], calls=[])
    code = run_main(base_args(tmp_path), llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 1
    err = [l for l in capsys.readouterr().err.strip().splitlines() if not l.startswith("budget:")]
    assert len(err) == 1 and "failed" in err[0] and "pw@" not in err[0] and "abc" not in err[0]
    assert (tmp_path / "out" / "shop" / "site-map.json").exists()


def test_some_tasks_failed_exit_0_and_listed(tmp_path, fakes, capsys):
    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "order", "start_url": LOCAL},
                                  {"goal": "sign up", "start_url": LOCAL + "join"}]})),
        say("order done"),
    ], calls=[])   # t2's agent call runs out of answers: it fails
    code = run_main(base_args(tmp_path), llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    printed = capsys.readouterr()
    assert "1 task(s) failed" in printed.err and "sign up" in printed.err
    assert "all tasks done" in printed.out.strip().splitlines()[-1]


@pytest.mark.parametrize("url", ["http://[bad", "http://localhost:bad/", "http:///nohost"])
def test_malformed_url_exit_2_and_nothing_written(tmp_path, fakes, capsys, url):
    out = tmp_path / "out"
    assert run_main([url, "--site-id", "shop", "--model", "m1", "--out", str(out)]) == 2
    assert "url" in capsys.readouterr().err
    assert not out.exists() and fakes == []


def test_ctrl_c_while_the_recorder_stops_still_closes_chrome(tmp_path, fakes):
    fakes.stop_interrupts = True
    code = run_main(base_args(tmp_path, "--max-tokens", "1"),
                    llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 1
    assert fakes[-2:] == ["recorder stop", "chrome close"]


def test_task_start_urls_keep_no_secret_of_the_target(tmp_path, fakes, capsys):
    # A relative plan URL, the default-task path (a second run whose plan answer has no task) and
    # the check path (an unexplained write, no page) all build start URLs from the target.
    from scripted_model import request
    out = tmp_path / "out"

    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "shop", "start_url": "/shop"}]})),
        say("done"),    # t1
        say("done"),    # t2: the check task
    ], calls=[])
    real_requests = cli.Recorder.requests

    def requests_with_a_lone_write(self):
        return [request("r1", "POST", "/api/track", "page_load:p9")]
    cli.Recorder.requests = requests_with_a_lone_write
    try:
        argv = [SECRET_URL, "--site-id", "shop", "--model", "m1", "--out", str(out),
                "--action-delay-ms", "0"]
        assert run_main(argv, llm_factory=llm_returning(model),
                        browser_tools_factory=tools_factory(fakes)) == 0
        default = ScriptedChatModel(responses=[say("no json here"), say("done")], calls=[])
        argv2 = [SECRET_URL, "--site-id", "shop2", "--model", "m1", "--out", str(out),
                 "--action-delay-ms", "0"]
        assert run_main(argv2, llm_factory=llm_returning(default),
                        browser_tools_factory=tools_factory(fakes)) == 0
    finally:
        cli.Recorder.requests = real_requests
    printed = capsys.readouterr()
    for site_id in ("shop", "shop2"):
        for f in (out / site_id).iterdir():
            for secret in (b"alice", b"pw-s3cret", b"secret-token"):
                assert secret not in f.read_bytes(), (secret, f.name)
    for secret in ("alice", "pw-s3cret", "secret-token"):
        assert secret not in printed.out + printed.err
        for m in model.calls + default.calls:
            assert secret not in "".join(str(x.content) for x in m[1:])   # briefings, plan text
    chats = json.loads((out / "shop" / "explorer-transcript.json").read_text(encoding="utf-8"))
    assert [c["task"] for c in chats] == ["plan", "t1", "t2"]   # the check task ran


def test_final_line_reports_the_tokens_used(tmp_path, fakes, capsys):
    code = run_main(base_args(tmp_path, "--max-tokens", "1"),
                    llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    site_dir = tmp_path / "out" / "shop"
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last == (f"stopped: token budget spent; tokens used: 50; "
                    f"site map written to {site_dir / 'site-map.json'}")


# -- --login-user: log in once before the agent (localhost only) ------------------------------
PASSWORD = "Hunter2-very-secret"
LOGIN = ("--login-url", "/login", "--login-user", "ada@silver.test")


@pytest.fixture
def password(monkeypatch):
    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", PASSWORD)


def _one_task():
    return ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "order", "start_url": LOCAL}]})),
        say("done"),
    ], calls=[])


def _written(tmp_path) -> bytes:
    return b"".join(f.read_bytes() for f in (tmp_path / "out").rglob("*") if f.is_file())


def test_login_runs_after_the_recorder_starts_and_marks_the_site_map(tmp_path, fakes, password,
                                                                      capsys):
    model = _one_task()
    code = run_main(base_args(tmp_path, *LOGIN), llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    login = ("log in", "http://127.0.0.1:9/login", "ada@silver.test")
    assert fakes.index(login) == fakes.index("recorder start") + 1
    doc = json.loads((tmp_path / "out" / "shop" / "site-map.json").read_text(encoding="utf-8"))
    assert doc["scan"]["options"]["login"] is True
    assert validate_doc("site-map", doc) == []
    plan_text = " ".join(str(m.content) for m in model.calls[0])
    explore_text = " ".join(str(m.content) for m in model.calls[1])
    assert "logged in as a test account" in plan_text
    assert "Do not log out" in explore_text
    assert PASSWORD.encode() not in _written(tmp_path)
    assert PASSWORD not in capsys.readouterr().err


def test_without_login_nothing_says_logged_in(tmp_path, fakes):
    model = _one_task()
    assert run_main(base_args(tmp_path), llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes)) == 0
    doc = json.loads((tmp_path / "out" / "shop" / "site-map.json").read_text(encoding="utf-8"))
    assert "login" not in doc["scan"].get("options", {})
    assert not any(isinstance(e, tuple) and e[0] == "log in" for e in fakes)
    assert all("Do not log out" not in str(m.content) for c in model.calls for m in c)


def test_a_failed_login_exits_5_and_explores_nothing(tmp_path, fakes, password, capsys):
    fakes.login_fails = True
    model = _one_task()
    assert run_main(base_args(tmp_path, *LOGIN), llm_factory=llm_returning(model),
                    browser_tools_factory=tools_factory(fakes)) == 5
    err = capsys.readouterr().err
    assert "login failed" in err and PASSWORD not in err
    assert model.calls == [] and not (tmp_path / "out" / "shop" / "site-map.json").exists()
    assert "recorder stop" in fakes and "chrome close" in fakes


@pytest.mark.parametrize("extra, says", [
    (("--login-url", "/login"), "go together"),
    (("--login-user", "ada@silver.test"), "go together"),
    (("--login-url", "http://evil.test/login", "--login-user", "a@b.test"), "same site"),
    (("--login-url", "/login", "--login-user", "a@b.test", "--login-password-env", "NO_SUCH_VAR"),
     "named by --login-password-env"),
])
def test_bad_login_options_exit_2_and_nothing_written(tmp_path, fakes, password, capsys, extra,
                                                      says):
    assert run_main(base_args(tmp_path, *extra), browser_tools_factory=tools_factory(fakes)) == 2
    assert says in capsys.readouterr().err
    assert not (tmp_path / "out").exists() and fakes == []


def test_login_secret_wins_over_the_environment(tmp_path, fakes, monkeypatch, capsys):
    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", "from-the-env-1")
    monkeypatch.setattr("webmcp_forge_explorer.cli.secret_password",
                        lambda name: PASSWORD if name == "n" else "bad")
    code = run_main(base_args(tmp_path, *LOGIN, "--login-secret", "n"),
                    llm_factory=llm_returning(_one_task()), browser_tools_factory=tools_factory(fakes))
    assert code == 0
    assert PASSWORD.encode() not in _written(tmp_path) and PASSWORD not in capsys.readouterr().err


@pytest.mark.parametrize("name, value, says", [("", PASSWORD, "needs a secret name"),
                                               ("n", "", "login secret is empty")])
def test_bad_login_secret_exit_2(tmp_path, fakes, monkeypatch, capsys, name, value, says):
    monkeypatch.setattr("webmcp_forge_explorer.cli.secret_password", lambda n: value)
    assert run_main(base_args(tmp_path, *LOGIN, "--login-secret", name),
                    browser_tools_factory=tools_factory(fakes)) == 2
    assert says in capsys.readouterr().err and fakes == []


def test_unreadable_login_secret_exit_2(tmp_path, fakes, monkeypatch, capsys):
    def boom(name):
        raise ValueError("could not read the login secret (ClientError)")
    monkeypatch.setattr("webmcp_forge_explorer.cli.secret_password", boom)
    assert run_main(base_args(tmp_path, *LOGIN, "--login-secret", "n"),
                    browser_tools_factory=tools_factory(fakes)) == 2
    assert "could not read the login secret" in capsys.readouterr().err


def test_login_only_on_localhost_exit_2(tmp_path, fakes, password, capsys):
    perm = tmp_path / "perm.json"
    perm.write_text(json.dumps({"site": "https://shop.example.com", "approved_by": "Dana",
                                "date": "2026-10-22"}), encoding="utf-8")
    out = tmp_path / "out"
    argv = ["https://shop.example.com/", "--site-id", "shop", "--model", "m1", "--out", str(out),
            "--permission", str(perm), *LOGIN]
    assert run_main(argv, browser_tools_factory=tools_factory(fakes)) == 2
    assert "only on localhost" in capsys.readouterr().err
    assert not out.exists() and fakes == []


@pytest.mark.parametrize("argv", [["--login-password", PASSWORD], [f"--login-password={PASSWORD}"]])
def test_a_password_on_the_command_line_is_refused_and_not_echoed(tmp_path, fakes, capsys, argv):
    assert run_main(base_args(tmp_path, *argv), browser_tools_factory=tools_factory(fakes)) == 2
    captured = capsys.readouterr()
    assert PASSWORD not in captured.err + captured.out
    assert "not shown" in captured.err


def test_the_agent_clear_site_data_logs_in_again(monkeypatch):
    cleared, logins = [], []

    class Rec:
        def log_in(self, login):
            logins.append(login.username)

    monkeypatch.setattr(cli, "clear_site_data", lambda cdp, origin: cleared.append(origin))
    login = Login(url="http://127.0.0.1:9/login", username="ada@silver.test", password=PASSWORD)
    cli.clear_then_log_in("http://127.0.0.1:1", "http://127.0.0.1:9", Rec(), login)()
    assert cleared == ["http://127.0.0.1:9"] and logins == ["ada@silver.test"]
    cli.clear_then_log_in("http://127.0.0.1:1", "http://127.0.0.1:9", Rec(), None)()
    assert logins == ["ada@silver.test"]                # no login: nothing more


def test_a_password_given_as_the_env_var_name_is_not_echoed(tmp_path, fakes, capsys):
    argv = base_args(tmp_path, *LOGIN, "--login-password-env", PASSWORD)
    assert run_main(argv, browser_tools_factory=tools_factory(fakes)) == 2
    assert PASSWORD not in capsys.readouterr().err


def test_an_argument_value_is_never_echoed_by_a_parser_error(tmp_path, fakes, capsys):
    assert run_main(base_args(tmp_path, f"--resume={PASSWORD}"),
                    browser_tools_factory=tools_factory(fakes)) == 2
    assert PASSWORD not in capsys.readouterr().err


@pytest.mark.parametrize("user, secret", [("ada@silver.test", "ab"), ("ab", PASSWORD)])
def test_a_login_too_short_to_scrub_is_refused(tmp_path, fakes, capsys, monkeypatch, user, secret):
    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", secret)
    argv = base_args(tmp_path, "--login-url", "/login", "--login-user", user)
    assert run_main(argv, browser_tools_factory=tools_factory(fakes)) == 2
    assert "at least 3 characters" in capsys.readouterr().err
    assert fakes == []


def test_resume_needs_the_same_login_choice(tmp_path, fakes, password, capsys):
    site_dir = tmp_path / "out" / "shop"
    write_run_meta(site_dir, site_id="shop", target_url=LOCAL, model="m1", login=True)
    (site_dir / "explorer-state.sqlite").write_bytes(b"")
    assert run_main(base_args(tmp_path, "--resume"), browser_tools_factory=tools_factory(fakes)) == 2
    assert "add the same --login-url and --login-user" in capsys.readouterr().err
    write_run_meta(site_dir, site_id="shop", target_url=LOCAL, model="m1", login=False)
    assert run_main(base_args(tmp_path, "--resume", *LOGIN),
                    browser_tools_factory=tools_factory(fakes)) == 2
    assert "drop --login-url" in capsys.readouterr().err
    assert fakes == []



def test_a_resume_without_the_seed_of_the_saved_run_is_refused(tmp_path, fakes, capsys):
    seed = _seed_for(tmp_path, LOCAL)
    code = run_main(base_args(tmp_path, "--seed", str(seed), "--max-tokens", "1"),
                    llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes))
    assert code == 0
    run = json.loads((tmp_path / "out" / "shop" / "explorer-run.json").read_text(encoding="utf-8"))
    assert len(run["seed_sha256"]) == 64
    capsys.readouterr()
    n = len(fakes)
    assert run_main(base_args(tmp_path, "--resume"), browser_tools_factory=tools_factory(fakes)) == 2
    assert "add the same --seed" in capsys.readouterr().err
    assert len(fakes) == n
    # The same seed resumes (the run may change the seed in memory: the saved hash is of the file)
    assert run_main(base_args(tmp_path, "--resume", "--seed", str(seed), "--max-tokens", "1"),
                    llm_factory=llm_returning(plan_over_budget()),
                    browser_tools_factory=tools_factory(fakes)) == 0
