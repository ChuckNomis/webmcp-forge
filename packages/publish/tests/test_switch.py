"""`webmcp_forge_publish.switch`: the small pure helpers behind `rollback` and `off` (no S3, no command line)."""
import copy
import json

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish import switch
from webmcp_forge_publish.publish import manifest_text, tool_changes

SITE = "restful-booker-local"


def example():
    return copy.deepcopy(json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))["manifest"])


def test_turning_everything_off_empties_the_tool_list_and_keeps_every_other_field():
    manifest = example()
    names = [t["name"] for t in manifest["tools"]]

    new, removed = switch.turn_off(manifest, None)

    assert new["tools"] == [] and removed == names
    assert {k: v for k, v in new.items() if k != "tools"} == {k: v for k, v in manifest.items() if k != "tools"}
    assert manifest["tools"], "the manifest that was passed in must not be changed"


def test_turning_one_tool_off_removes_just_that_tool():
    manifest = example()
    first, second = manifest["tools"][0]["name"], manifest["tools"][1]["name"]

    new, removed = switch.turn_off(manifest, [first])

    assert removed == [first]
    assert first not in [t["name"] for t in new["tools"]] and second in [t["name"] for t in new["tools"]]
    assert len(new["tools"]) == len(manifest["tools"]) - 1


def test_a_tool_named_twice_is_removed_once_and_a_name_that_is_not_there_is_an_error_that_lists_the_real_ones():
    manifest = example()
    first = manifest["tools"][0]["name"]

    assert switch.turn_off(manifest, [first, first])[1] == [first]
    with pytest.raises(ValueError) as caught:
        switch.turn_off(manifest, [first, "no_such_tool"])
    assert "no_such_tool" in str(caught.value) and first in str(caught.value)       # the real names help to find the typo


def test_naming_every_tool_ends_with_no_tools():
    manifest = example()

    new, removed = switch.turn_off(manifest, [t["name"] for t in manifest["tools"]])

    assert new["tools"] == [] and len(removed) == len(manifest["tools"])


def test_one_tool_cannot_be_removed_from_a_manifest_whose_tool_list_is_broken():
    manifest = example()
    manifest["tools"] = "oops"

    with pytest.raises(ValueError, match="plain `off`"):
        switch.turn_off(manifest, ["x"])
    assert switch.turn_off(manifest, None)[0]["tools"] == []          # the whole switch still works


def test_parse_manifest_wants_a_json_object():
    assert switch.parse_manifest(b'{"a": 1}') == {"a": 1}
    for bad in (b"{ nope", b"[1]", b"\xff\xfe", b"null"):
        with pytest.raises(ValueError):
            switch.parse_manifest(bad)


@pytest.mark.parametrize("manifest, text", [
    (None, "unreadable"), ({"tools": []}, "no tools (off)"), ({"tools": [{"name": "a"}]}, "1 tool: a"),
    ({"tools": [{"name": "a"}, {"name": "b"}]}, "2 tools: a, b"), ({"tools": "oops"}, "unreadable"),
])
def test_tools_text(manifest, text):
    assert switch.tools_text(manifest) == text


def test_a_long_tool_list_is_cut_after_a_few_names():
    text = switch.tools_text({"tools": [{"name": f"tool_{i}"} for i in range(30)]})

    assert text.startswith("30 tools: tool_0, tool_1") and text.endswith("and 24 more")


def test_a_time_is_shown_in_utc_and_a_missing_one_is_said():
    from s3_fakes import at

    assert switch.when(at(15)) == "2026-11-03 10:15 UTC"
    assert switch.when(None) == "unknown time"


def test_tool_changes_names_what_was_added_removed_and_changed():
    old, new = example(), example()
    gone = new["tools"].pop(0)["name"]
    new["tools"][0]["description"] = "something else"
    changed = new["tools"][0]["name"]

    assert tool_changes(old, new) == f"removed: {gone}; changed: {changed}"
    assert tool_changes(old, old) == ""


def test_describe_change_still_blames_only_the_old_file_when_it_is_unreadable():
    from webmcp_forge_publish.publish import describe_change

    assert "not a readable manifest" in describe_change("{ nope", example())
    with pytest.raises((KeyError, TypeError)):                          # a broken NEW manifest is a bug upstream, not "the old file is unreadable"
        describe_change(manifest_text(example()) + " ", {"tools": ["x"]})


# git_note: how the live manifest relates to the file in the manifest folder

def folder_with(tmp_path, manifest):
    folder = tmp_path / "manifest"
    folder.mkdir()
    if manifest is not None:
        (folder / f"{SITE}.json").write_text(manifest_text(manifest), "utf-8")
    return folder


def test_when_the_file_in_git_is_not_what_is_live_the_note_says_so_and_what_to_do(tmp_path):
    live = example()
    live["tools"] = live["tools"][:1]

    lines = switch.git_note(SITE, live, folder_with(tmp_path, example()))

    text = "\n".join(lines)
    assert f"{SITE}.json" in text and "NOT the same" in text
    assert f"upload {SITE}" in text and "commit" in text


def test_when_the_file_in_git_is_what_is_live_the_note_says_they_agree(tmp_path):
    lines = switch.git_note(SITE, example(), folder_with(tmp_path, example()))

    assert "same as" in "\n".join(lines) and "NOT" not in "\n".join(lines)


def test_the_comparison_ignores_formatting(tmp_path):
    folder = folder_with(tmp_path, None)
    (folder / f"{SITE}.json").write_text(json.dumps(example(), separators=(",", ":")), "utf-8")

    assert "NOT" not in "\n".join(switch.git_note(SITE, example(), folder))


@pytest.mark.parametrize("how", ["no folder", "no file", "not json"])
def test_when_the_file_cannot_be_compared_the_note_still_warns(tmp_path, how):
    folder = None if how == "no folder" else folder_with(tmp_path, None)
    if how == "not json":
        (folder / f"{SITE}.json").write_text("{ nope", "utf-8")

    text = "\n".join(switch.git_note(SITE, example(), folder))

    assert "could not compare" in text and f"upload {SITE}" in text
