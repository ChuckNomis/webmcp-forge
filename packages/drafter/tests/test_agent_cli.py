import copy
import json

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from langchain_aws import ChatBedrockConverse

from fakes import ScriptedChatModel, call, final
from webmcp_forge_drafter.cli import main as cli_main, make_llm
from webmcp_forge_schema import EXAMPLES_DIR, validate_doc


def main(argv, **kwargs):
    """Most tests here script the single flow's answers, so they ask for it; units is the default."""
    return cli_main(argv if "--flow" in argv else [*argv, "--flow", "single"], **kwargs)

BEDROCK_MODEL = "anthropic.claude-sonnet-4-5-20250929-v1:0"


@pytest.fixture
def site_map_file(tmp_path, site_map):
    path = tmp_path / "site-map.json"
    path.write_text(json.dumps(site_map), "utf-8")
    return path


def factory(responses, seen=None):
    def make(model_id, profile, **settings):
        if seen is not None:
            seen.update(model_id=model_id, profile=profile, **settings)
        return ScriptedChatModel(responses=responses)
    return make


def transcript(out):
    return json.loads((out / "restful-booker-local" / "agent-transcript.json").read_text("utf-8"))


def test_writes_valid_scan_result(site_map_file, example_result, tmp_path, monkeypatch):
    monkeypatch.delenv("WEBMCP_FORGE_MODEL", raising=False)
    out = tmp_path / "out"
    code = main([str(site_map_file), "--model", "test-model", "--out", str(out)],
                llm_factory=factory([final(example_result)]))
    assert code == 0
    doc = json.loads((out / "restful-booker-local" / "scan-result.json").read_text("utf-8"))
    assert validate_doc("scan-result", doc) == []
    assert doc["scan"]["model"] == "test-model"
    assert isinstance(doc["scan"]["token_usage"]["input_tokens"], int)
    assert set(doc["scan"]["code"]) == {"commit", "dirty"}       # which checkout drafted (#341)
    search = next(t for t in doc["manifest"]["tools"] if t["name"] == "search_rooms")   # #678: written by code
    assert search["output_schema"] == {"type": ["object", "null"], "properties": {"rooms": {"type": ["array", "null"]}}}


def test_model_from_env(site_map_file, example_result, tmp_path, monkeypatch):
    monkeypatch.setenv("WEBMCP_FORGE_MODEL", "env-model")
    code = main([str(site_map_file), "--out", str(tmp_path / "o")], llm_factory=factory([final(example_result)]))
    assert code == 0
    doc = json.loads((tmp_path / "o/restful-booker-local/scan-result.json").read_text("utf-8"))
    assert doc["scan"]["model"] == "env-model"


def test_missing_model_is_exit_2(site_map_file, monkeypatch, capsys):
    monkeypatch.delenv("WEBMCP_FORGE_MODEL", raising=False)
    assert main([str(site_map_file)]) == 2
    assert "model id required (--model or WEBMCP_FORGE_MODEL)" in capsys.readouterr().err
    monkeypatch.setenv("MANIFEST_CREATOR_MODEL", "old-model")       # the old name of #571: said in the error (#594)
    assert main([str(site_map_file)]) == 2
    assert "your environment has MANIFEST_CREATOR_MODEL, the old name: rename it to WEBMCP_FORGE_MODEL" in capsys.readouterr().err


def test_invalid_site_map_is_exit_2(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{}", "utf-8")
    assert main([str(bad), "--model", "m"]) == 2


def test_bad_site_id_is_exit_2(tmp_path, site_map):
    site_map["scan"]["site_id"] = "../evil"
    path = tmp_path / "sm.json"
    path.write_text(json.dumps(site_map), "utf-8")
    assert main([str(path), "--model", "m", "--out", str(tmp_path / "o")]) == 2
    assert not (tmp_path / "o").exists()


def test_validation_errors_exit_3_and_file_written(site_map_file, example_result, tmp_path, capsys):
    broken = copy.deepcopy(example_result)
    for t in broken["manifest"]["tools"]:
        if t["name"] == "create_booking":
            t["action"]["request"]["path"] = "/api/bookings"
    code = main([str(site_map_file), "--model", "m", "--out", str(tmp_path / "o")],
                llm_factory=factory([final(broken), final(broken)]))
    assert code == 3
    doc = json.loads((tmp_path / "o/restful-booker-local/scan-result.json").read_text("utf-8"))
    assert validate_doc("scan-result", doc) == []
    assert "create_booking: path /api/bookings not observed" in doc["validation_errors"]
    assert "see validation_errors" in capsys.readouterr().err


def test_agent_failure_is_exit_1_with_message(site_map_file, tmp_path, capsys):
    from langchain_core.messages import AIMessage
    out = tmp_path / "o"
    code = main([str(site_map_file), "--model", "m", "--out", str(out)],
                llm_factory=factory([AIMessage(content="x"), AIMessage(content="y")]))
    assert code == 1
    assert "agent failed" in capsys.readouterr().err
    assert not (out / "restful-booker-local" / "scan-result.json").exists()
    # The conversation is still saved, so a failed (paid) run can be debugged.
    assert [e["content"] for e in transcript(out) if e["type"] == "ai"] == ["x", "y"]


@pytest.mark.parametrize("argv, expected", [
    ([], {"profile": None, "max_tokens": 16000, "temperature": 0.0}),
    (["--max-tokens", "9000"], {"max_tokens": 9000}),
    (["--temperature", "0.3"], {"temperature": 0.3}),
    (["--temperature", "none"], {"temperature": None}),
    (["--profile", "work"], {"profile": "work"}),
])
def test_run_settings_reach_the_model_factory(argv, expected, site_map_file, example_result, tmp_path):
    seen = {}
    code = main([str(site_map_file), "--model", "m", "--out", str(tmp_path / "o"), *argv],
                llm_factory=factory([final(example_result)], seen))
    assert code == 0
    assert set(seen) == {"model_id", "profile", "max_tokens", "temperature"}
    assert {k: seen[k] for k in expected} == expected


@pytest.mark.parametrize("argv", [["--max-tokens", "0"], ["--max-tokens", "lots"], ["--temperature", "hot"]])
def test_bad_run_settings_are_exit_2(argv, site_map_file, tmp_path):
    assert main([str(site_map_file), "--model", "m", "--out", str(tmp_path / "o"), *argv]) == 2


def test_make_llm_sends_the_run_settings(monkeypatch):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    llm = make_llm(BEDROCK_MODEL, None, max_tokens=9000, temperature=0.0)
    assert (llm.max_tokens, llm.temperature, llm.region_name) == (9000, 0.0, "eu-north-1")
    assert llm.credentials_profile_name is None  # the normal AWS credential chain


def test_transcript_is_written_on_success(site_map_file, example_result, tmp_path):
    out = tmp_path / "o"
    code = main([str(site_map_file), "--model", "m", "--out", str(out)],
                llm_factory=factory([call("get_site_overview", {}), final(example_result)]))
    assert code == 0
    entries = transcript(out)
    assert all(set(e) == {"type", "content", "tool_calls", "usage"} for e in entries)
    assert entries[0]["type"] == "human"
    assert [c["name"] for e in entries for c in e["tool_calls"]] == ["get_site_overview", "DraftResult"]
    assert any(e["type"] == "tool" for e in entries)


class FailingBedrock:
    """Stands in for the boto3 bedrock-runtime client; every Converse call raises `error`."""

    meta = type("Meta", (), {"region_name": "eu-north-1"})()

    def __init__(self, error):
        self.error = error

    def converse(self, **request):
        raise self.error


@pytest.mark.parametrize("error, text", [
    (ClientError({"Error": {"Code": "ThrottlingException", "Message": "Too many requests"}}, "Converse"),
     "ThrottlingException"),
    (EndpointConnectionError(endpoint_url="https://bedrock-runtime.eu-north-1.amazonaws.com"),
     "Could not connect"),
])
def test_bedrock_error_is_exit_1_without_traceback(error, text, site_map_file, tmp_path, capsys):
    out = tmp_path / "o"
    code = main([str(site_map_file), "--model", BEDROCK_MODEL, "--out", str(out)],
                llm_factory=lambda model_id, profile, **settings: ChatBedrockConverse(
                    model=model_id, region_name="eu-north-1", client=FailingBedrock(error)))
    assert code == 1
    err = capsys.readouterr().err
    assert "bedrock error" in err and text in err and "Traceback" not in err
    assert not (out / "restful-booker-local" / "scan-result.json").exists()
    assert transcript(out)[0]["type"] == "human"


def test_unknown_aws_profile_is_exit_1(site_map_file, tmp_path, capsys):
    code = main([str(site_map_file), "--model", BEDROCK_MODEL, "--out", str(tmp_path / "o"),
                 "--profile", "no-such-profile-for-webmcp-forge-tests"])
    assert code == 1
    err = capsys.readouterr().err
    assert "bedrock error" in err and "no-such-profile-for-webmcp-forge-tests" in err


def test_openai_provider_without_key_is_exit_1(site_map_file, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    code = main([str(site_map_file), "--provider", "openai", "--model", "gpt-4.1", "--out", str(tmp_path)])
    err = capsys.readouterr().err
    assert code == 1
    assert "openai error" in err and "OPENAI_API_KEY" in err and "Traceback" not in err


def test_openai_provider_is_passed_to_the_factory_and_caching_is_off(site_map_file, tmp_path, monkeypatch):
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    import webmcp_forge_drafter.cli as cli

    seen = {}

    def factory(model_id, profile, **settings):
        seen["factory"] = settings
        return FakeListChatModel(responses=["x"])

    def fake_run_agent(site_map, llm, **kwargs):
        seen["agent"] = kwargs
        raise cli.AgentError("stop here", [])

    monkeypatch.setattr(cli, "run_agent", fake_run_agent)
    monkeypatch.setenv("WEBMCP_FORGE_PROVIDER", "openai")
    assert main([str(site_map_file), "--model", "gpt-6-luna", "--out", str(tmp_path)], llm_factory=factory) == 1
    assert seen["factory"]["provider"] == "openai"
    assert seen["factory"]["temperature"] is None  # newer OpenAI models reject a fixed temperature
    assert seen["agent"]["prompt_caching"] is False


def test_unknown_provider_in_env_is_exit_2(site_map_file, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("WEBMCP_FORGE_PROVIDER", "opnai")
    assert main([str(site_map_file), "--model", "m", "--out", str(tmp_path)]) == 2
    assert "unknown provider" in capsys.readouterr().err


def test_flow_units_writes_one_transcript_section_per_step(site_map_file, site_map, example_result, tmp_path):
    from test_unit_flow import script, unit_answers
    out = tmp_path / "out"
    code = main([str(site_map_file), "--model", "m", "--out", str(out), "--flow", "units", "--parallel", "1"],
                llm_factory=factory(script(unit_answers(site_map, example_result))))
    assert code == 0
    sections = transcript(out)
    assert list(sections) == ["understand", "u1", "u2", "u3", "u4", "u5", "u6", "u7", "merge"]
    assert sections["u1"][0]["type"] == "human"
    doc = json.loads((out / "restful-booker-local" / "scan-result.json").read_text("utf-8"))
    assert validate_doc("scan-result", doc) == [] and len(doc["manifest"]["tools"]) == 5


def test_parallel_must_be_positive(site_map_file, tmp_path):
    assert main([str(site_map_file), "--model", "m", "--flow", "units", "--parallel", "0"],
                llm_factory=factory([])) == 2


def test_units_is_the_default_flow(site_map_file, site_map, example_result, tmp_path):
    from test_unit_flow import script, unit_answers
    out = tmp_path / "out"
    code = cli_main([str(site_map_file), "--model", "m", "--out", str(out), "--parallel", "1"],
                    llm_factory=factory(script(unit_answers(site_map, example_result))))
    assert code == 0 and "understand" in transcript(out)


def test_code_writes_fallback_selectors_into_the_saved_draft(tmp_path, site_map):
    # #497: the model never writes them; the CLI copies them from the site map before it saves the draft
    site_map["actions"][1]["fallback_css_selectors"] = ['[name="checkin"]']     # a2: #checkin
    path = tmp_path / "site-map.json"
    path.write_text(json.dumps(site_map), "utf-8")
    tiers = json.loads((EXAMPLES_DIR / "scan-result.tiers.json").read_text("utf-8"))
    main([str(path), "--model", "m", "--out", str(tmp_path / "o")], llm_factory=factory([final(tiers), final(tiers)]))
    doc = json.loads((tmp_path / "o/restful-booker-local/scan-result.json").read_text("utf-8"))
    dom = next(t for t in doc["manifest"]["tools"] if t["name"] == "check_availability_ui")["action"]
    assert dom["fallback_selectors"] == {"#checkin": ['[name="checkin"]']}


# --- the providers (phase 3): anthropic, openai-compatible; gemini not yet ------------------------------------------------

def test_each_provider_makes_its_own_client_with_its_own_key(monkeypatch):
    from langchain_anthropic import ChatAnthropic
    from langchain_openai import ChatOpenAI

    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    a = make_llm("claude-x", None, max_tokens=900, temperature=0.0, provider="anthropic")
    assert isinstance(a, ChatAnthropic) and a.max_tokens == 900 and a.anthropic_api_key.get_secret_value() == "a-key"
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    monkeypatch.delenv("WEBMCP_FORGE_API_KEY", raising=False)
    c = make_llm("llama3", None, max_tokens=900, temperature=None, provider="openai-compatible",
                 base_url="http://localhost:11434/v1")
    assert isinstance(c, ChatOpenAI) and c.openai_api_base == "http://localhost:11434/v1"
    assert c.openai_api_key.get_secret_value() != "openai-secret"     # an OpenAI key never goes to another server


def test_anthropic_without_its_key_is_refused(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY is not set"):
        make_llm("m", None, max_tokens=10, temperature=0.0, provider="anthropic")


def test_gemini_is_not_offered_yet(site_map_file, tmp_path, capsys):
    """Its LangChain client turns the free-form fields of the answer into strings (see the README), so not yet."""
    assert main([str(site_map_file), "--provider", "gemini", "--model", "m", "--out", str(tmp_path)]) == 2


@pytest.mark.parametrize("provider, env", [("openai", "OPENAI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY"),
                                           ("openai-compatible", "WEBMCP_FORGE_API_KEY")])
def test_a_client_error_never_shows_the_key(monkeypatch, provider, env):
    """A bad setting makes the client refuse at once (no request): its error must not hold the key."""
    monkeypatch.setenv(env, "very-secret-key-123")
    with pytest.raises(Exception) as info:
        make_llm("m", None, max_tokens=10, temperature="hot", provider=provider, base_url="http://localhost:1/v1")
    assert "very-secret-key-123" not in str(info.value)


def test_the_base_url_rules(monkeypatch):
    from webmcp_forge_drafter.cli import base_url_from
    monkeypatch.delenv("WEBMCP_FORGE_BASE_URL", raising=False)
    assert base_url_from("http://localhost:11434/v1", "openai-compatible") == "http://localhost:11434/v1"
    with pytest.raises(ValueError, match="needs --base-url"):
        base_url_from(None, "openai-compatible")
    with pytest.raises(ValueError, match="only for --provider openai-compatible"):
        base_url_from("http://x", "openai")
    for bad in ("file:///etc", "http://localhost:nope/v1", "http://localhost:99999/v1"):
        with pytest.raises(ValueError, match="http or https address with a valid port"):
            base_url_from(bad, "openai-compatible")
    with pytest.raises(ValueError, match="user name or password"):
        base_url_from("https://me:secret@openrouter.ai/api/v1", "openai-compatible")
    monkeypatch.setenv("WEBMCP_FORGE_BASE_URL", "https://openrouter.ai/api/v1")
    assert base_url_from(None, "openai-compatible") == "https://openrouter.ai/api/v1"
    assert base_url_from(None, "anthropic") is None     # the variable is read only by openai-compatible


def test_openai_compatible_passes_its_address_to_the_factory(site_map_file, tmp_path, monkeypatch, capsys):
    seen = {}
    code = main([str(site_map_file), "--provider", "openai-compatible", "--model", "llama3", "--out", str(tmp_path)],
                llm_factory=factory([], seen))
    assert code == 2 and "needs --base-url" in capsys.readouterr().err
    def stop(model_id, profile, **settings):
        seen.update(settings)
        raise ValueError("stop here")
    assert main([str(site_map_file), "--provider", "openai-compatible", "--base-url", "http://localhost:11434/v1",
                 "--model", "llama3", "--out", str(tmp_path)], llm_factory=stop) == 1
    assert seen["provider"] == "openai-compatible" and seen["base_url"] == "http://localhost:11434/v1"
    assert seen["temperature"] is None


def test_replay_offers_the_same_providers():
    import re
    from pathlib import Path

    from webmcp_forge_drafter.cli import PROVIDERS
    text = (Path(__file__).resolve().parents[2] / "explorer" / "src" / "webmcp_forge_explorer" / "replay_cli.py").read_text("utf-8")
    choices = re.search(r'"--provider", choices=\(([^)]*)\)', text).group(1)
    assert tuple(re.findall(r'"([^"]+)"', choices)) == PROVIDERS


def test_openai_compatible_talks_to_the_given_server_with_its_own_key(monkeypatch):
    """A tiny OpenAI-style server on this machine: the request goes there, with WEBMCP_FORGE_API_KEY, never OpenAI's."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = {}

    class Answer(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"], seen["auth"] = self.path, self.headers.get("Authorization")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.dumps({"id": "1", "object": "chat.completion", "created": 0, "model": "llama3",
                               "choices": [{"index": 0, "finish_reason": "stop",
                                            "message": {"role": "assistant", "content": "hello"}}],
                               "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
        monkeypatch.setenv("WEBMCP_FORGE_API_KEY", "local-key")
        llm = make_llm("llama3", None, max_tokens=50, temperature=None, provider="openai-compatible",
                       base_url=f"http://127.0.0.1:{server.server_address[1]}/v1")
        assert llm.invoke("hi").content == "hello"
    finally:
        server.shutdown()
        server.server_close()
    assert seen["path"] == "/v1/chat/completions" and seen["auth"] == "Bearer local-key"
    assert seen["body"]["model"] == "llama3"
