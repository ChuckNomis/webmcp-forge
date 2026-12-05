"""_navigate and _snapshot send pageId to tools that ask for it (chrome-devtools-mcp 1.12.0)."""
from langchain_core.tools import StructuredTool

from scripted_model import FakeRecorder, ScriptedChatModel, run_async
from webmcp_forge_explorer.nodes import Deps, _navigate, _snapshot

PAGES = "0: about:blank\n1: http://x/ [selected]"


def _tool(name, calls, with_page_id=True, answer="ok", raises=False):
    async def run(**kwargs) -> str:
        calls.append((name, dict(kwargs)))
        if raises:
            raise RuntimeError("boom")
        return answer
    props = {"url": {}, "type": {}}
    if with_page_id:
        props["pageId"] = {}
    schema = {"type": "object", "properties": props,
              "required": ["pageId"] if with_page_id else []}
    return StructuredTool.from_function(coroutine=run, name=name, description=name,
                                        args_schema=schema, infer_schema=False)


def _deps(tools, tmp_path):
    return Deps(llm=ScriptedChatModel(responses=[]), browser_tools=tools, recorder=FakeRecorder(),
                guard=None, clock=lambda: 0.0, limits={}, base_site_map=None,
                clear_site_data=lambda: None, out_dir=tmp_path)


def test_navigate_sends_the_selected_page_id(tmp_path):
    calls = []
    deps = _deps([_tool("list_pages", calls, False, PAGES), _tool("navigate_page", calls)], tmp_path)
    run_async(_navigate(deps, "http://x/a"))
    nav = [a for n, a in calls if n == "navigate_page"]
    assert nav == [{"type": "url", "url": "http://x/a", "pageId": 1}]


def test_snapshot_sends_the_page_id(tmp_path):
    calls = []
    deps = _deps([_tool("list_pages", calls, False, PAGES), _tool("take_snapshot", calls)], tmp_path)
    run_async(_snapshot(deps))
    assert [a for n, a in calls if n == "take_snapshot"] == [{"pageId": 1}]


def test_no_page_id_asked_no_list_pages_call(tmp_path):
    calls = []
    deps = _deps([_tool("list_pages", calls, False, PAGES),
                  _tool("navigate_page", calls, False), _tool("take_snapshot", calls, False)], tmp_path)
    run_async(_navigate(deps, "http://x/a"))
    run_async(_snapshot(deps))
    assert [n for n, _ in calls] == ["navigate_page", "take_snapshot"]
    assert all("pageId" not in a for _, a in calls)


def test_list_pages_failure_does_not_crash(tmp_path):
    calls = []
    deps = _deps([_tool("list_pages", calls, False, raises=True),
                  _tool("navigate_page", calls, answer="went")], tmp_path)
    assert run_async(_navigate(deps, "http://x/a")) == "went"
    nav = [a for n, a in calls if n == "navigate_page"]
    assert nav == [{"type": "url", "url": "http://x/a"}]


# The exact answer of the real list_pages (chrome-devtools-mcp 1.12.0, seen in test_mcp_live.py):
# a list of one text block, a "## Pages" header, then "N: Title (url) [selected]".
REAL_PAGES = [{"type": "text", "id": "lc_1",
               "text": "## Pages\n1: Second (http://127.0.0.1:5/second.html)\n"
                       "2: about:blank [selected]"}]


def test_page_id_reads_the_real_list_pages_answer(tmp_path):
    calls = []
    deps = _deps([_tool("list_pages", calls, False, REAL_PAGES), _tool("take_snapshot", calls)],
                 tmp_path)
    run_async(_snapshot(deps))
    assert [a for n, a in calls if n == "take_snapshot"] == [{"pageId": 2}]


def _page_id_of(text, tmp_path):
    from webmcp_forge_explorer.nodes import _page_id
    deps = _deps([_tool("list_pages", [], False, text)], tmp_path)
    return run_async(_page_id(deps))


def test_selected_inside_a_title_is_not_the_marker(tmp_path):
    text = "## Pages\n1: [selected] (http://site/old)\n2: Current (http://site/current) [selected]"
    assert _page_id_of(text, tmp_path) == 2


def test_selected_only_in_a_title_falls_back_to_the_first_page(tmp_path):
    assert _page_id_of("## Pages\n3: A [selected] b (http://s/a)\n4: C (http://s/c)", tmp_path) == 3


def test_two_trailing_markers_send_no_page_id(tmp_path):
    assert _page_id_of("1: A (http://s/a) [selected]\n2: B (http://s/b) [selected]", tmp_path) is None


def test_page_ids_above_nine(tmp_path):
    assert _page_id_of("9: A (http://s/a)\n10: B (http://s/b)\n11: C (http://s/c) [selected]\n",
                       tmp_path) == 11
