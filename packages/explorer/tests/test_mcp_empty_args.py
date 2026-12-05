"""Fast tests: the gate drops empty values of keys that are not allowed, and still refuses real ones."""
import pytest
from langchain_core.tools import StructuredTool

from scripted_model import run_async
from webmcp_forge_explorer.identity import make_identity
from webmcp_forge_explorer.mcp import ALLOWED_TOOLS, SAFE_ARGS, call_refusal, guard_browser_tools

SITE = "http://shop.test/"
IDENTITY = make_identity("shop")


def same_site(url):
    return url.startswith(SITE)


def _tools(seen):
    def make(name):
        async def run(**kwargs):
            seen.append((name, dict(kwargs)))
            return f"{name} ok"
        schema = {"type": "object",
                  "properties": {k: {} for k in SAFE_ARGS[name] | {"initScript", "filePath"}}}
        return StructuredTool.from_function(coroutine=run, name=name, description="Fake.",
                                            args_schema=schema, infer_schema=False)
    return {t.name: t for t in guard_browser_tools([make(n) for n in ALLOWED_TOOLS],
                                                   same_site=same_site, identity=IDENTITY)}


def _call(name, args):
    seen = []
    answer = run_async(_tools(seen)[name].ainvoke(args))
    return answer, seen


def test_evidence_take_snapshot_with_every_optional_filled_empty():
    answer, seen = _call("take_snapshot", {"pageId": 1, "verbose": False, "filePath": ""})
    assert answer == "take_snapshot ok"
    assert seen == [("take_snapshot", {"pageId": 1, "verbose": False})]


def test_evidence_navigate_page_with_empty_init_script():
    answer, seen = _call("navigate_page", {"pageId": 1, "url": SITE + "a", "initScript": ""})
    assert answer == "navigate_page ok"
    assert seen == [("navigate_page", {"pageId": 1, "url": SITE + "a"})]


@pytest.mark.parametrize("empty", [None, "", "   ", "\n\t", [], {}])
def test_every_kind_of_empty_value_is_dropped(empty):
    answer, seen = _call("take_snapshot", {"filePath": empty})
    assert answer == "take_snapshot ok"
    assert seen == [("take_snapshot", {})]
    assert call_refusal("take_snapshot", {"filePath": empty}, same_site=same_site) is None


@pytest.mark.parametrize("name,args,message", [
    ("navigate_page", {"url": SITE, "initScript": "alert(1)"},
     "Refused: navigate_page does not accept initScript."),
    ("take_snapshot", {"filePath": "/tmp/x.txt"}, "Refused: take_snapshot does not accept filePath."),
    ("take_snapshot", {"filePath": ["a"]}, "Refused: take_snapshot does not accept filePath."),
    ("take_snapshot", {"filePath": 0}, "Refused: take_snapshot does not accept filePath."),
])
def test_real_values_of_disallowed_keys_are_still_refused(name, args, message):
    answer, seen = _call(name, args)
    assert answer == message
    assert seen == []
    assert call_refusal(name, args, same_site=same_site) == message


def test_empty_and_real_disallowed_keys_together_are_refused_naming_only_the_real_one():
    answer, seen = _call("take_snapshot", {"filePath": "", "initScript": "x()"})
    assert answer == "Refused: take_snapshot does not accept initScript."
    assert seen == []


def test_allowed_keys_with_empty_values_are_kept_as_before():
    answer, seen = _call("take_snapshot", {"verbose": False})
    assert seen == [("take_snapshot", {"verbose": False})]
    answer, seen = _call("fill", {"uid": "1_2", "value": ""})
    assert seen == [("fill", {"uid": "1_2", "value": "", "includeSnapshot": False})]


def test_press_key_with_empty_key_is_still_refused_by_its_own_rule():
    answer, seen = _call("press_key", {"key": ""})
    assert answer.startswith("Refused: press_key only sends one named key")
    assert seen == []


def test_fill_form_elements_pass_through_unchanged_and_extra_empty_top_key_is_dropped():
    elements = [{"uid": "1_2", "value": "Ann"}, {"uid": "1_3", "value": ""}]
    answer, seen = _call("fill_form", {"elements": elements, "filePath": ""})
    assert seen == [("fill_form", {"elements": elements, "includeSnapshot": False})]


# #357: a click that sends the page back fills the chat (26 clicks, 150k characters on Springfield).
@pytest.mark.parametrize("name,args", [
    ("click", {"uid": "1_2", "includeSnapshot": True}),
    ("click", {"uid": "1_2"}),
    ("fill", {"uid": "1_2", "value": "x", "includeSnapshot": True}),
    ("fill_form", {"elements": [{"uid": "1_2", "value": "x"}], "includeSnapshot": True}),
    ("press_key", {"key": "Enter", "includeSnapshot": True}),
    ("hover", {"uid": "1_2", "includeSnapshot": True}),
])
def test_actions_never_ask_for_the_page_snapshot(name, args):
    answer, seen = _call(name, args)
    assert len(seen) == 1 and seen[0][1]["includeSnapshot"] is False


def test_tools_without_the_option_do_not_get_it():
    answer, seen = _call("wait_for", {"text": ["x"]})
    assert "includeSnapshot" not in seen[0][1]


def test_the_agent_is_told_to_take_a_snapshot_itself():
    from webmcp_forge_explorer.prompts import EXPLORE_PROMPT
    assert "answer without the page. Call take_snapshot" in EXPLORE_PROMPT
