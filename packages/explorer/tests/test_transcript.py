"""What a chat may keep when it is saved: redact_messages (pure, no model, no browser)."""
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import pytest

from webmcp_forge_explorer.transcript import redact_messages, redact_text

IDENTITY = {"full_name": "Sample Name", "email": "scan+t1@example.com"}
CARD = "4111 1111 1111 1111"


def _ai(name, args, cid="c1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": cid}])


def _all(out):
    return "\n".join(m["content"] for m in out)


def test_fill_keeps_only_identity_values():
    out = redact_messages([
        _ai("fill", {"uid": "1_4", "value": "Hunter2!secret"}, "a"),
        _ai("fill", {"uid": "1_5", "value": "scan+t1@example.com"}, "b"),
        _ai("fill_form", {"elements": [{"uid": "1_6", "value": "my real name"},
                                       {"uid": "1_7", "value": "Sample Name"}]}, "c"),
    ], IDENTITY)
    text = _all(out)
    assert "Hunter2!secret" not in text and "my real name" not in text
    assert "scan+t1@example.com" in text and "Sample Name" in text and "1_4" in text
    assert "<redacted>" in text
    assert all(set(m) == {"role", "content"} for m in out)


def test_named_secret_arguments_are_redacted_for_any_tool():
    out = redact_messages([_ai("press_key", {"password": "pw123456", "secret": "s3cr3t!!",
                                             "key": "Enter"})], IDENTITY)
    text = _all(out)
    assert "pw123456" not in text and "s3cr3t!!" not in text and "Enter" in text


def test_network_tool_answers_are_not_stored():
    body = f"Cookie: sid=abc123\nAuthorization: Bearer xyz\n{{\"card\": \"{CARD}\"}}"
    out = redact_messages([
        _ai("get_network_request", {"reqid": 7}, "n1"),
        ToolMessage(content=body, tool_call_id="n1", name="get_network_request"),
        _ai("list_network_requests", {}, "n2"),
        ToolMessage(content="GET /api/x 200", tool_call_id="n2"),
    ], IDENTITY)
    text = _all(out)
    assert "sid=abc123" not in text and "xyz" not in text and CARD not in text
    assert f"<network data not stored: {len(body)} chars>" in text
    assert "<network data not stored: 14 chars>" in text   # found by its tool call id


def test_headers_cards_and_url_secrets_are_redacted_everywhere():
    out = redact_messages([
        HumanMessage("page says Set-Cookie: a=b;\ncard 4111-1111-1111-1111"),
        ToolMessage(content="Authorization: Basic Zm9vOmJhcg==\nopen https://u:pw@shop.test/x",
                    tool_call_id="z", name="take_snapshot"),
    ], IDENTITY)
    text = _all(out)
    assert "a=b" not in text and "4111-1111-1111-1111" not in text
    assert "Zm9vOmJhcg==" not in text and "u:pw@" not in text
    assert "<header redacted>" in text and "<card>" in text


def test_press_key_keeps_only_named_keys():
    out = redact_messages([_ai("press_key", {"key": "Enter"}, "a"),
                           _ai("press_key", {"key": "x9Secret"}, "b"),
                           _ai("press_key", {"key": "Tab"}, "c")], IDENTITY)
    text = _all(out)
    assert "x9Secret" not in text and '"Enter"' in text and '"Tab"' in text


def test_typed_values_are_removed_from_tool_answers():
    out = redact_messages([
        _ai("fill", {"uid": "1", "value": "Hunter2!pw"}, "a"),
        ToolMessage(content="Filled: Hunter2!pw", tool_call_id="a", name="fill"),
        ToolMessage(content="snapshot: input value=Hunter2!pw", tool_call_id="z",
                    name="take_snapshot"),
        _ai("fill", {"uid": "2", "value": "scan+t1@example.com"}, "b"),
        ToolMessage(content="Filled: scan+t1@example.com", tool_call_id="b", name="fill"),
    ], IDENTITY)
    text = _all(out)
    assert "Hunter2!pw" not in text
    assert "Filled: <redacted>" in text and "scan+t1@example.com" in text


def test_json_style_headers_are_redacted():
    out = redact_messages([HumanMessage(
        '{"Cookie": "sid=abc", "Set-Cookie": "t=1; Path=/", "authorization": "Bearer q\\"x", '
        '"ok": "kept"}')], IDENTITY)
    text = _all(out)
    assert "sid=abc" not in text and "t=1" not in text and "Bearer" not in text
    assert '"ok": "kept"' in text and text.count("<header redacted>") == 3


def test_a_malformed_url_does_not_break_redaction():
    out = redact_messages([HumanMessage("go to http://[bad and http://shop.test/ok")], IDENTITY)
    assert out[0]["content"] == "go to <unreadable url> and http://shop.test/ok"


@pytest.mark.parametrize("seen", [
    "http://shop.test/search?q=secret%26word x",     # percent-encoded
    "http://shop.test/search?q=secret+%26+word x",   # plus-encoded (value with spaces)
    '{"q": "say \\"secret\\" word"}',               # JSON-escaped
])
def test_encoded_forms_of_a_typed_value_are_hidden(seen):
    typed = {"secret&word", "secret & word", 'say "secret" word'}
    out = redact_text(seen, typed)
    assert "secret" not in out, out
