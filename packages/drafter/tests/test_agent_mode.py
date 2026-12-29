"""Agent mode (phase 4): `webmcp-forge-draft prompt|site|finish`, the commands a person's own agent runs."""

import json
import shlex
from pathlib import Path

import pytest

from webmcp_forge_drafter.cli import main
from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.tools import make_tools
from webmcp_forge_schema import validate_doc


@pytest.fixture
def site_map_file(tmp_path, site_map):
    path = tmp_path / "site-map.json"
    path.write_text(json.dumps(site_map), "utf-8")
    return path


@pytest.fixture
def answer_file(tmp_path, example_result):
    path = tmp_path / "answer.json"
    path.write_text(json.dumps({k: v for k, v in example_result.items() if k != "scan"}), "utf-8")
    return path


def test_prompt_prints_instructions_and_answer_schema(site_map_file, capsys):
    assert main(["prompt", str(site_map_file)]) == 0
    out = capsys.readouterr().out
    assert "webmcp-forge-draft site" in out          # how a tool name becomes a command
    assert "webmcp-forge-draft finish" in out
    assert "## Coverage" in out                      # the drafter's own instructions
    assert "site_id=restful-booker-local" in out     # the start message
    assert '"manifest"' in out and '"evidence"' in out   # the answer's JSON Schema


def test_site_prints_what_the_model_gets(site_map_file, site_map, capsys):
    form_id = site_map["forms"][0]["id"]
    assert main(["site", str(site_map_file), "get_form", form_id]) == 0
    out = capsys.readouterr().out.strip()
    tool = next(t for t in make_tools(SiteIndex(site_map)) if t.name == "get_form")
    assert json.loads(out) == json.loads(tool.invoke({"id": form_id}))


def test_site_list_with_options(site_map_file, capsys):
    assert main(["site", str(site_map_file), "list_actions", "--risk", "safe", "--include-quiet"]) == 0
    assert isinstance(json.loads(capsys.readouterr().out), (list, dict))
    assert main(["site", str(site_map_file), "list_pages", "--offset", "9999"]) == 0
    assert json.loads(capsys.readouterr().out) == []


@pytest.mark.parametrize("argv, words", [
    (["no_such_tool"], "unknown tool"),
    (["get_form"], "needs an id"),
    (["list_pages", "--risk", "safe"], "does not take --risk"),
    (["list_pages", "p1"], "takes no id"),
])
def test_site_bad_input_is_exit_2(site_map_file, capsys, argv, words):
    assert main(["site", str(site_map_file), *argv]) == 2
    assert words in capsys.readouterr().err


def test_finish_writes_a_valid_draft(site_map_file, answer_file, tmp_path, capsys):
    out = tmp_path / "out"
    assert main(["finish", str(answer_file), "--site-map", str(site_map_file), "--out", str(out)]) == 0
    doc = json.loads((out / "restful-booker-local" / "scan-result.json").read_text("utf-8"))
    assert validate_doc("scan-result", doc) == []
    assert doc["scan"]["model"] == "agent"
    assert doc["scan"]["token_usage"] == {"input_tokens": 0, "output_tokens": 0}
    assert "validation_errors" not in doc
    search = next(t for t in doc["manifest"]["tools"] if t["name"] == "search_rooms")   # a code step of key mode
    assert "output_schema" in search
    assert (out / "restful-booker-local" / "scan-result.original.json").exists()
    assert "wrote" in capsys.readouterr().out


def test_finish_fills_endpoint_allowlist_when_the_answer_leaves_it_out(site_map_file, answer_file, tmp_path):
    """The instructions say "Code fills endpoint_allowlist; do not write it", so its absence is no error (#5)."""
    answer = json.loads(answer_file.read_text("utf-8"))
    del answer["manifest"]["endpoint_allowlist"]
    answer_file.write_text(json.dumps(answer), "utf-8")
    out = tmp_path / "out"
    assert main(["finish", str(answer_file), "--site-map", str(site_map_file), "--out", str(out)]) == 0
    doc = json.loads((out / "restful-booker-local" / "scan-result.json").read_text("utf-8"))
    assert doc["manifest"]["endpoint_allowlist"] == []


def test_finish_model_name(site_map_file, answer_file, tmp_path):
    out = tmp_path / "out"
    assert main(["finish", str(answer_file), "--site-map", str(site_map_file), "--out", str(out),
                 "--model", "claude-code"]) == 0
    doc = json.loads((out / "restful-booker-local" / "scan-result.json").read_text("utf-8"))
    assert doc["scan"]["model"] == "claude-code"


def test_finish_bad_shape_is_exit_3_and_writes_nothing(site_map_file, answer_file, tmp_path, capsys):
    answer = json.loads(answer_file.read_text("utf-8"))
    answer["manifest"]["tools"][0]["name"] = 5
    answer["scan"] = {}                         # the full scan-result.json given by mistake
    answer_file.write_text(json.dumps(answer), "utf-8")
    out = tmp_path / "out"
    assert main(["finish", str(answer_file), "--site-map", str(site_map_file), "--out", str(out)]) == 3
    err = capsys.readouterr().err
    assert "manifest.tools.0.name" in err
    assert "scan" in err and "code writes it" in err
    assert not out.exists()


def test_finish_validator_errors_are_exit_3_and_kept(site_map_file, answer_file, tmp_path, capsys):
    answer = json.loads(answer_file.read_text("utf-8"))
    answer["manifest"]["tools"].append(dict(answer["manifest"]["tools"][0]))   # the same tool twice
    answer_file.write_text(json.dumps(answer), "utf-8")
    out = tmp_path / "out"
    assert main(["finish", str(answer_file), "--site-map", str(site_map_file), "--out", str(out)]) == 3
    doc = json.loads((out / "restful-booker-local" / "scan-result.json").read_text("utf-8"))
    assert doc["validation_errors"]
    assert doc["validation_errors"][0] in capsys.readouterr().err


def test_finish_unreadable_answer_is_exit_2(site_map_file, tmp_path, capsys):
    bad = tmp_path / "answer.json"
    bad.write_text("{not json", "utf-8")
    assert main(["finish", str(bad), "--site-map", str(site_map_file)]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_non_ascii_text_prints(site_map_file, site_map, capsys):
    site_map["pages"][0]["title"] = "שלום"   # Hebrew, as on a real site
    site_map_file.write_text(json.dumps(site_map), "utf-8")
    assert main(["site", str(site_map_file), "list_pages"]) == 0
    assert "שלום" in capsys.readouterr().out


SKILL = Path(__file__).parents[3] / "skills" / "webmcp-forge" / "SKILL.md"


def test_every_draft_command_of_the_skill_runs(site_map_file, answer_file, example_result, tmp_path, capsys):
    """Each draft line of the skill runs; a scripted model stands in for every model, so no line can call one."""
    from fakes import ScriptedChatModel, final

    lines = [line.strip().replace("uv run --env-file .env ", "uv run ", 1) for line in SKILL.read_text("utf-8").splitlines()]
    lines = [line for line in lines if line.startswith("uv run webmcp-forge-draft ")]
    assert len(lines) >= 7
    paths = {"out/my-site/site-map.json": str(site_map_file), "out/my-site/answer.json": str(answer_file)}
    for line in lines:
        argv = [paths.get(a, a) for a in shlex.split(line)[3:]]
        if argv[0] == "finish":
            argv += ["--out", str(tmp_path / "out")]
        elif argv[0] not in ("prompt", "site"):      # key mode (step 2K)
            argv += ["--out", str(tmp_path / "key"), "--flow", "single"]
        scripted = lambda *a, **k: ScriptedChatModel(responses=[final(example_result)])
        assert main(argv, llm_factory=scripted) == 0, (line, capsys.readouterr().err)


def test_finish_out_that_cannot_be_written_is_exit_2(site_map_file, answer_file, tmp_path, capsys):
    blocker = tmp_path / "a-file"
    blocker.write_text("x", "utf-8")             # --out is a file, so its folder cannot be made
    assert main(["finish", str(answer_file), "--site-map", str(site_map_file), "--out", str(blocker)]) == 2
    assert "cannot write" in capsys.readouterr().err


def test_finish_gives_the_draft_key_mode_gives(site_map_file, answer_file, example_result, tmp_path):
    """The same answer, once from a scripted model (key mode, single flow) and once from a file (agent mode)."""
    from fakes import ScriptedChatModel, final

    key, agent = tmp_path / "key", tmp_path / "agent"
    assert main([str(site_map_file), "--model", "m", "--flow", "single", "--out", str(key)],
                llm_factory=lambda *a, **k: ScriptedChatModel(responses=[final(example_result)])) == 0
    assert main(["finish", str(answer_file), "--site-map", str(site_map_file), "--model", "m", "--out", str(agent)]) == 0
    docs = [json.loads((d / "restful-booker-local" / "scan-result.json").read_text("utf-8")) for d in (key, agent)]
    for doc in docs:
        doc["scan"].pop("token_usage")      # key mode counts the model's tokens; agent mode cannot
    assert docs[0] == docs[1]
