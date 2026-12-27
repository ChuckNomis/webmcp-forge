"""#3: the replay chooses a recorded option, never a made-up text."""
from webmcp_forge_explorer.replay import sample_args

TOOL = {"input_schema": {"type": "object", "properties": {"show": {"type": "string"}}, "required": ["show"]},
        "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": "ul > li", "value": "{{show}}"}]}}
STEP = {"choices": {"selector": "ul > li", "labels": ["Show A", "Show B"], "selectors": ["a", "b"]}}


def test_a_choice_is_replayed_with_a_recorded_option():
    assert sample_args(TOOL, {"steps": [STEP]}) == {"show": "Show A"}
    assert "enum" not in TOOL["input_schema"]["properties"]["show"]


def test_without_a_recorded_option_the_sample_is_as_before():
    assert sample_args(TOOL, None) == {"show": "xxxxxx"}
