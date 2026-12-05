"""#356: only the newest page snapshot goes to the model; older ones become one line."""
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from scripted_model import FakeRecorder, ScriptedChatModel, call, fake_browser_tools, run_async, say
from webmcp_forge_explorer.nodes import Deps, explore, pick
from webmcp_forge_explorer.snapshots import MARK, drop_old_snapshots
from webmcp_forge_explorer.state import add_task, new_state

SITE = "http://shop.test/"


def snap(path: str, body: str = "menu menu menu") -> str:
    return f'{MARK}\nuid=1_0 RootWebArea "Shop" url="{SITE.rstrip("/")}{path}"\n  {body}'


def tool_msg(content, i: int) -> ToolMessage:
    return ToolMessage(content=content, tool_call_id=f"c{i}", name="take_snapshot")


def test_older_snapshots_become_one_line_and_the_newest_stays():
    msgs = [HumanMessage("task"), tool_msg(snap("/parking"), 1),
            tool_msg("Successfully clicked on the element\n" + snap("/parking/lots"), 2),
            tool_msg("read_text ok", 3), tool_msg(snap("/fees"), 4)]
    out = drop_old_snapshots(msgs)
    assert out[1].content == "(old page snapshot of /parking removed; call take_snapshot to see the page again)"
    assert out[2].content == ("Successfully clicked on the element\n(old page snapshot of /parking/lots removed; "
                              "call take_snapshot to see the page again)")
    assert out[3].content == "read_text ok"
    assert out[4].content == snap("/fees")
    assert [m.tool_call_id for m in out[1:]] == ["c1", "c2", "c3", "c4"]
    assert msgs[1].content == snap("/parking")   # the input is not changed


def test_a_section_after_the_snapshot_is_kept():
    text = snap("/a") + "\n## Network requests\nGET /api/x"
    out = drop_old_snapshots([tool_msg(text, 1), tool_msg(snap("/b"), 2)])
    assert out[0].content == ("(old page snapshot of /a removed; call take_snapshot to see the page again)"
                              "\n## Network requests\nGET /api/x")


def test_content_blocks_are_trimmed_too():
    blocks = [{"type": "text", "text": snap("/a")}]
    out = drop_old_snapshots([tool_msg(blocks, 1), tool_msg(snap("/b"), 2)])
    assert out[0].content == [{"type": "text", "text":
                               "(old page snapshot of /a removed; call take_snapshot to see the page again)"}]


def test_nothing_changes_with_one_snapshot_or_none():
    msgs = [HumanMessage("task"), AIMessage(content="x"), tool_msg(snap("/a"), 1)]
    assert drop_old_snapshots(msgs) == msgs
    assert drop_old_snapshots([]) == []


def test_a_snapshot_without_a_url_says_page():
    out = drop_old_snapshots([tool_msg(f"{MARK}\nuid=1_0 generic", 1), tool_msg(snap("/b"), 2)])
    assert out[0].content == "(old page snapshot of the page removed; call take_snapshot to see the page again)"


def test_explore_sends_the_model_only_the_newest_snapshot(tmp_path):
    big = snap("/home", "x" * 5000)
    deps = Deps(llm=ScriptedChatModel(responses=[call("take_snapshot", {}), call("take_snapshot", {}),
                                                 call("take_snapshot", {}), say("done")]),
                browser_tools=fake_browser_tools(snapshot=big), recorder=FakeRecorder(), guard=None,
                clock=lambda: 1000.0, limits={"max_steps_per_task": 40}, base_site_map=None,
                clear_site_data=lambda: None, out_dir=tmp_path)
    state = new_state("shop", SITE, {"full_name": "Sample Name"})
    add_task(state, "look", SITE, "plan")
    state = {**state, **pick(state, deps)}
    update = run_async(explore(state, deps))
    for sent in deps.llm.calls:
        assert sum(MARK in str(m.content) for m in sent) <= 1
    assert sum("old page snapshot of /home removed" in str(m.content) for m in deps.llm.calls[-1]) == 2
    # only the request is trimmed: the transcript keeps all three snapshots and no placeholder
    kept = [m["content"] for m in update["transcripts"][-1]["messages"]]
    assert sum(MARK in c for c in kept) == 3
    assert not any("old page snapshot" in c for c in kept)


def test_an_old_answer_with_two_snapshots_loses_both():
    out = drop_old_snapshots([tool_msg(snap("/a") + "\n" + snap("/b"), 1), tool_msg(snap("/c"), 2)])
    assert MARK not in out[0].content
    assert "/a removed" in out[0].content and "/b removed" in out[0].content


def test_plain_text_entries_of_a_block_list_are_trimmed():
    out = drop_old_snapshots([tool_msg([snap("/a"), {"type": "text", "text": "ok"}], 1), tool_msg(snap("/b"), 2)])
    assert out[0].content == ["(old page snapshot of /a removed; call take_snapshot to see the page again)",
                              {"type": "text", "text": "ok"}]
