"""Fast tests for the DevTools MCP allowlist and config (no npx, no browser)."""
from types import SimpleNamespace

import pytest
from langchain_core.tools import StructuredTool

from scripted_model import run_async
from webmcp_forge_explorer.identity import make_identity
from webmcp_forge_explorer.mcp import (ALLOWED_TOOLS, CARD_STOP, SAFE_ARGS, call_refusal,
                                 devtools_server_config, filter_tools, guard_browser_tools)

TWELVE = {
    "navigate_page", "click", "fill", "fill_form", "press_key", "hover", "wait_for",
    "take_snapshot", "list_pages", "select_page", "list_network_requests", "get_network_request",
}


def _tools(*names):
    return [SimpleNamespace(name=n) for n in names]


def test_allowlist_is_exact():
    assert len(ALLOWED_TOOLS) == 12
    assert set(ALLOWED_TOOLS) == TWELVE


def test_config_uses_npx_cmd_on_windows():
    assert devtools_server_config("http://127.0.0.1:1", platform="win32")["command"] == "npx.cmd"
    assert devtools_server_config("http://127.0.0.1:1", platform="linux")["command"] == "npx"


def test_config_uses_the_browser_url():
    cfg = devtools_server_config("http://127.0.0.1:9222", platform="linux")
    assert cfg["transport"] == "stdio"
    assert cfg["args"][:2] == ["chrome-devtools-mcp@1.12.0", "--browser-url=http://127.0.0.1:9222"]


def test_config_turns_off_usage_statistics():
    # chrome-devtools-mcp sends usage data to Google unless told not to (flag or env variable).
    cfg = devtools_server_config("http://127.0.0.1:9222", platform="linux")
    assert "--no-usage-statistics" in cfg["args"]
    assert cfg["env"]["CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS"] == "1"


def test_filter_drops_evaluate_script_and_upload_file():
    kept = filter_tools(_tools("evaluate_script", "upload_file", "emulate", "click", "take_heapsnapshot"))
    assert [t.name for t in kept] == ["click"]


def test_filter_keeps_all_twelve():
    kept = filter_tools(_tools(*sorted(TWELVE), "evaluate_script", "new_page"))
    assert {t.name for t in kept} == TWELVE


# -- the argument gate (A2), the card-field stop (A3) and the value gate (A4) --------------------

SITE = "http://shop.test/"
IDENTITY = make_identity("shop")


def same_site(url):
    return url.startswith(SITE)


def refusal(name, args):
    return call_refusal(name, args, same_site=same_site, identity=IDENTITY)


def test_safe_args_cover_exactly_the_twelve_tools():
    assert set(SAFE_ARGS) == TWELVE
    assert "initScript" not in SAFE_ARGS["navigate_page"]
    assert "filePath" not in SAFE_ARGS["take_snapshot"]
    assert not {"requestFilePath", "responseFilePath"} & SAFE_ARGS["get_network_request"]


@pytest.mark.parametrize("name,args", [
    ("navigate_page", {"type": "url", "url": "file:///etc/passwd"}),
    ("navigate_page", {"url": "javascript:alert(1)"}),
    ("navigate_page", {"url": "data:text/html,<b>x</b>"}),
    ("navigate_page", {"url": "http://evil.test/"}),             # off-site http
    ("navigate_page", {"url": "http://[bad"}),
    ("navigate_page", {"url": SITE, "initScript": "alert(1)"}),
    ("take_snapshot", {"filePath": "C:/temp/page.txt"}),
    ("get_network_request", {"reqid": 3, "requestFilePath": "x.network-request"}),
    ("get_network_request", {"reqid": 3, "responseFilePath": "x.network-response"}),
    ("evaluate_script", {"function": "() => 1"}),
])
def test_dangerous_calls_are_refused(name, args):
    assert refusal(name, args).startswith("Refused")


@pytest.mark.parametrize("name,args", [
    ("navigate_page", {"type": "url", "url": SITE + "show/5", "pageId": 1}),
    ("navigate_page", {"url": "about:blank"}),
    ("navigate_page", {"type": "back"}),
    ("click", {"uid": "1_4", "pageId": 1}),
    ("take_snapshot", {"pageId": 1}),
    ("get_network_request", {"pageId": 1, "reqid": 3}),
    ("list_pages", {}),
])
def test_normal_calls_pass(name, args):
    assert refusal(name, args) is None


@pytest.mark.parametrize("args", [
    {"uid": "1", "value": "dana.cohen@example.net"},        # an email that is not the identity's
    {"uid": "1", "value": "052-123-4567"},                # a phone that is not the identity's
    {"uid": "1", "value": "+972 52 123 4567"},
    {"uid": "1", "value": "987654321"},                   # a 9-digit ID that is not the identity's
    {"uid": "1", "value": "4111 1111 1111 1111"},         # a card number
    {"uid": "1", "value": "x", "password": "Hunter2!"},   # an argument named password
])
def test_fill_refuses_personal_or_card_values(args):
    assert refusal("fill", args).startswith("Refused")


@pytest.mark.parametrize("value", [
    "jazz concert", "2", "Sample Name", "Moshe Levi", "Tel Aviv",
    IDENTITY["email"], IDENTITY["phone"], IDENTITY["phone"].replace("-", ""),
    IDENTITY["id_number"], "true",
])
def test_fill_passes_ordinary_and_identity_values(value):
    assert refusal("fill", {"uid": "1", "value": value}) is None


def test_fill_form_checks_the_whole_batch_first():
    good = {"uid": "1", "value": IDENTITY["email"]}
    bad = {"uid": "2", "value": "4111111111111111"}
    assert refusal("fill_form", {"elements": [good, bad]}).startswith("Refused")
    assert refusal("fill_form", {"elements": [good, {"uid": "3", "value": "2"}]}) is None


@pytest.mark.parametrize("key,ok", [("Enter", True), ("Tab", True), ("ArrowDown", True),
                                    ("a", False), ("Control+A", False), ("4111", False)])
def test_press_key_only_named_keys(key, ok):
    assert (refusal("press_key", {"key": key}) is None) is ok


def _counting_tools(counts):
    """Fake DevTools tools with JSON-schema arguments, like the real MCP tools (extra keys reach
    the function, so the gate must stop them)."""
    def make(name):
        async def run(**kwargs):
            counts[name] = counts.get(name, 0) + 1
            return f"{name} ok"
        schema = {"type": "object",
                  "properties": {k: {} for k in SAFE_ARGS[name] | {"initScript", "filePath"}}}
        return StructuredTool.from_function(coroutine=run, name=name, description=f"Fake {name}.",
                                            args_schema=schema, infer_schema=False)
    return [make(n) for n in ALLOWED_TOOLS]


def test_wrapper_refuses_without_calling_and_passes_normal_calls():
    counts = {}
    tools = {t.name: t for t in guard_browser_tools(_counting_tools(counts), same_site=same_site,
                                                     identity=IDENTITY)}

    async def go():
        return [await tools["navigate_page"].ainvoke({"url": "file:///etc/passwd"}),
                await tools["navigate_page"].ainvoke({"url": SITE, "initScript": "x()"}),
                await tools["take_snapshot"].ainvoke({"filePath": "/tmp/x"}),
                await tools["navigate_page"].ainvoke({"url": SITE + "a"}),
                await tools["click"].ainvoke({"uid": "1_4"})]
    answers = run_async(go())
    assert all(a.startswith("Refused") for a in answers[:3])
    assert answers[3:] == ["navigate_page ok", "click ok"]
    assert counts == {"navigate_page": 1, "click": 1}
    assert tools["click"].description == "Fake click."


class _CardRecorder:
    card_field_seen = False

    def stop_reason(self):
        return None


def test_after_a_card_field_every_browser_tool_is_refused():
    counts = {}
    rec = _CardRecorder()
    tools = {t.name: t for t in guard_browser_tools(_counting_tools(counts), same_site=same_site,
                                                     recorder=rec, identity=IDENTITY)}

    async def click():
        return await tools["click"].ainvoke({"uid": "1"})
    assert run_async(click()) == "click ok"
    rec.card_field_seen = True
    for _ in range(3):
        assert run_async(click()) == CARD_STOP
    assert counts == {"click": 1}


def test_a_card_stop_reason_alone_also_stops_the_browser_tools():
    class Rec:
        card_field_seen = False

        def stop_reason(self):
            return "card field on http://shop.test/pay"
    counts = {}
    tools = guard_browser_tools(_counting_tools(counts), same_site=same_site, recorder=Rec())
    assert run_async(tools[0].ainvoke({"url": SITE})) == CARD_STOP
    assert counts == {}


def test_choose_is_behind_the_same_card_stop():
    """choose clicks on the page: after a card field it is refused as every browser tool is."""
    from langchain_core.tools import StructuredTool
    from webmcp_forge_explorer.mcp import guard_own_actions
    calls = []
    choose = StructuredTool.from_function(func=lambda label: calls.append(label) or "Clicked", name="choose",
                                          description="x")
    rec = _CardRecorder()
    tool = guard_own_actions([choose], recorder=rec)[0]
    assert run_async(tool.ainvoke({"label": "North"})) == "Clicked"
    rec.card_field_seen = True
    assert run_async(tool.ainvoke({"label": "South"})) == CARD_STOP
    assert calls == ["North"]


@pytest.mark.parametrize("key", [["Enter"], {"k": "Enter"}, None, 5])
def test_press_key_with_a_non_text_key_is_refused_not_an_error(key):
    assert refusal("press_key", {"key": key}).startswith("Refused")


# -- --login-user: the model never reads the login's secrets ------------------------------------
def test_every_browser_answer_is_scrubbed_of_the_login_secrets(tmp_path):
    from webmcp_forge_explorer.guard import Guard
    from webmcp_forge_explorer.recorder import Recorder

    rec = Recorder("http://127.0.0.1:1", Guard(SITE), tmp_path / "log.jsonl")   # never started
    rec._secret("ada@silver.test")
    rec._secret("Hunter2-very-secret")

    async def snapshot(**kwargs):
        return "Signed in as ada@silver.test; your password is Hunter2-very-secret"

    async def blocks(**kwargs):
        return [{"type": "text", "text": "hello ada@silver.test"}, {"type": "image", "data": "x"}]

    async def broken(**kwargs):
        raise RuntimeError("cannot click: Hunter2-very-secret")

    def tool(name, fn):
        return StructuredTool.from_function(coroutine=fn, name=name, description=name,
                                            args_schema={"type": "object", "properties": {
                                                k: {} for k in SAFE_ARGS[name]}},
                                            infer_schema=False)
    tools = {t.name: t for t in guard_browser_tools(
        [tool("take_snapshot", snapshot), tool("list_pages", blocks), tool("click", broken)],
        same_site=same_site, recorder=rec)}

    async def go():
        return (await tools["take_snapshot"].ainvoke({}), await tools["list_pages"].ainvoke({}))
    text, content = run_async(go())
    assert text == "Signed in as <typed>; your password is <typed>"
    assert content == [{"type": "text", "text": "hello <typed>"}, {"type": "image", "data": "x"}]
    with pytest.raises(RuntimeError) as err:
        run_async(tools["click"].ainvoke({"uid": "1_1"}))
    assert "Hunter2-very-secret" not in str(err.value)
