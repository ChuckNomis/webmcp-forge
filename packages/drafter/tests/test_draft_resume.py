"""`webmcp-forge-draft --resume` (#18): a stopped unit-flow run goes on with its saved answers."""

import json

import pytest
from botocore.exceptions import EndpointConnectionError

from fakes import ScriptedChatModel
from test_unit_flow import script, unit_answers
from webmcp_forge_drafter import progress as progress_mod
from webmcp_forge_drafter.cli import main
from webmcp_forge_drafter.progress import PROGRESS_FILE


class Stops(ScriptedChatModel):
    """Raises `error` when its answers are used up."""
    error: object

    def _generate(self, *args, **kwargs):
        if self.cursor >= len(self.responses):
            raise self.error
        return super()._generate(*args, **kwargs)


class Run:
    def __init__(self, tmp_path, site_map, result):
        self.map_file = tmp_path / "site-map.json"
        self.map_file.write_text(json.dumps(site_map), "utf-8")
        self.out = tmp_path / "out"
        self.dir = self.out / "restful-booker-local"
        self.saved = self.dir / PROGRESS_FILE
        self.answers = script(unit_answers(site_map, result))  # understand, u1..u7, merge
        for message in self.answers:
            message.usage_metadata = {"input_tokens": 10, "output_tokens": 1, "total_tokens": 11}

    def __call__(self, responses, *options, model="m", error=None):
        llm = Stops(responses=responses, error=error or AssertionError("one call too many"))
        code = main([str(self.map_file), "--model", model, "--out", str(self.out), "--parallel", "1", *options],
                    llm_factory=lambda *a, **k: llm)
        return code, llm

    def draft(self):
        return json.loads((self.dir / "scan-result.json").read_text("utf-8"))


NO_NETWORK = EndpointConnectionError(endpoint_url="https://bedrock")


@pytest.fixture
def run(tmp_path, site_map, example_result):
    return Run(tmp_path, site_map, example_result)


@pytest.mark.parametrize("error", [NO_NETWORK, KeyboardInterrupt()])
def test_resume_asks_only_for_the_missing_units(run, capsys, error):
    assert run(run.answers)[0] == 0
    no_stop = run.draft()
    (run.dir / "scan-result.json").unlink()
    code, _ = run(run.answers[:4], error=error)  # understand, u1, u2, u3, then the stop
    assert code == 1 and "--resume" in capsys.readouterr().err
    assert not (run.dir / "scan-result.json").exists()

    code, llm = run(run.answers[4:], "--resume")
    assert code == 0 and len(llm.calls) == 5  # u4..u7 and the merge
    assert "Your unit: u4 " in llm.calls[0][-1].content and "A small hotel" in llm.calls[0][-1].content
    draft = run.draft()
    assert draft == no_stop
    assert len(draft["manifest"]["tools"]) == 5 and "validation_errors" not in draft
    assert draft["scan"]["token_usage"]["input_tokens"] == 90  # all 9 calls, those of the stopped run too
    transcript = json.loads((run.dir / "agent-transcript.json").read_text("utf-8"))
    assert list(transcript) == ["understand", "u1", "u2", "u3", "u4", "u5", "u6", "u7", "merge"]
    assert transcript["u1"][0]["type"] == "human"
    assert not run.saved.exists()  # finished: nothing to resume
    assert run([], "--resume")[0] == 2


def test_a_second_stop_keeps_both_parts_and_a_cut_line_is_asked_again(run):
    run(run.answers[:3], error=NO_NETWORK)
    run(run.answers[3:5], "--resume", error=NO_NETWORK)
    run.saved.write_bytes(run.saved.read_bytes()[:-20])  # a crash in the middle of u4's line
    run(run.answers[4:5], "--resume", error=NO_NETWORK)
    code, llm = run(run.answers[5:], "--resume")
    assert code == 0 and len(llm.calls) == 4
    assert run.draft()["scan"]["token_usage"]["input_tokens"] == 100  # u4 was paid for two times


def test_a_saved_answer_that_fails_the_checks_is_asked_again(run):
    run(run.answers[:4], error=NO_NETWORK)
    lines = [json.loads(line) for line in run.saved.read_text("utf-8").split("\n") if line]
    for line in lines:
        if "answer" in line and line["step"] == "u2":
            line["answer"]["tools"][0]["action"]["request"]["path"] = "/api/not-observed"
        if "answer" in line and line["step"] == "u3":
            line["answer"] = {"tools": "no list"}
    run.saved.write_text("\n".join(map(json.dumps, lines)), "utf-8")
    code, llm = run([*run.answers[2:4], *run.answers[4:]], "--resume")
    assert code == 0
    assert ["Your unit: u2 " in llm.calls[0][-1].content, "Your unit: u3 " in llm.calls[1][-1].content] == [True, True]
    assert "/api/not-observed" not in json.dumps(run.draft())


def test_bad_numbers_in_the_file_do_not_stop_the_resume(run):
    run(run.answers[:4], error=NO_NETWORK)
    text = run.saved.read_text("utf-8").replace('"input_tokens": 10', '"input_tokens": -10', 1)
    head, u3 = text.rsplit('"repairs": 0', 1)
    run.saved.write_text(head + '"repairs": 1e999' + u3, "utf-8")
    code, llm = run(run.answers[3:], "--resume")  # u3 is asked again
    assert code == 0 and len(llm.calls) == 6


def test_the_cache_counts_of_the_stopped_run_stay(run):
    for message in run.answers[:4]:
        message.usage_metadata["input_token_details"] = {"cache_read": 5, "cache_creation": 2}
    run(run.answers[:4], error=NO_NETWORK)
    assert run(run.answers[4:], "--resume", "--no-prompt-caching")[0] == 0
    usage = run.draft()["scan"]["token_usage"]
    assert (usage["cache_read_tokens"], usage["cache_write_tokens"]) == (20, 8)


def test_a_changed_run_is_refused(run, site_map, monkeypatch, capsys):
    run(run.answers[:4], error=NO_NETWORK)
    before = run.saved.read_bytes()

    def refused(text, **options):
        capsys.readouterr()
        code, llm = run([], "--resume", **options)
        assert code == 2 and llm.calls == [] and text in capsys.readouterr().err

    refused("the model", model="other")
    with monkeypatch.context() as patch:
        patch.setattr(progress_mod, "_code_sha256", lambda: "other")
        refused("the drafter's code")
    with monkeypatch.context() as patch:
        patch.setenv("OPENAI_BASE_URL", "http://localhost:1/v1")
        refused("the server address")
    site_map["pages"][0]["title"] = "Changed"
    run.map_file.write_text(json.dumps(site_map), "utf-8")
    refused("the site map")
    assert run.saved.read_bytes() == before


def test_resume_needs_a_saved_run_and_the_unit_flow(run, capsys):
    assert run([], "--resume")[0] == 2
    assert "no saved run" in capsys.readouterr().err
    assert run([], "--resume", "--flow", "single")[0] == 2
    assert not run.out.exists()


def test_a_new_run_keeps_the_older_saved_answers_aside(run):
    run(run.answers[:4], error=NO_NETWORK)
    before = run.saved.read_bytes()
    run([], error=NO_NETWORK)  # never reached the model: nothing is replaced
    assert run.saved.read_bytes() == before
    run(run.answers[:1], error=NO_NETWORK)
    assert run.saved.with_suffix(".old.jsonl").read_bytes() == before


def test_a_disk_error_does_not_stop_a_paid_run(run, monkeypatch, capsys):
    run.saved.parent.mkdir(parents=True)
    run.saved.write_text("x", "utf-8")

    def locked(*args):
        raise PermissionError("locked")
    monkeypatch.setattr(progress_mod.os, "replace", locked)
    assert run(run.answers)[0] == 0
    assert capsys.readouterr().err.count("cannot save the progress") == 1
