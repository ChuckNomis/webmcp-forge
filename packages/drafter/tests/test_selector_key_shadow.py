"""#690 (Codex review): a selector into a shadow root keeps each `>>>` step and its host chain in its key.

Since #690 `is_pure_css` accepts `>>>`, so the drafter's identity checks (`selector_key`, `_SelectorIndex`) see such
selectors. An id is unique only in its own document or root, so it is folded only inside its own part.
"""
from webmcp_forge_drafter.validate import selector_key
from webmcp_forge_drafter.validate.css import _SelectorIndex


def test_a_shadow_step_is_not_a_child_combinator():
    assert selector_key("x-a >>> button.go") != selector_key("x-a > button.go")
    assert selector_key("x-a>>>button.go") == selector_key("x-a >>> button.go") == "x-a >>> button.go"


def test_an_id_is_folded_only_inside_its_own_root():
    assert selector_key("x-a >>> #go") != selector_key("#go")
    assert selector_key("x-a >>> #go") != selector_key("x-b >>> #go")
    assert selector_key("x-a >>> form > button#go") == selector_key("x-a >>> #go") == "x-a >>> #go"
    assert selector_key("main x-a#w >>> [name=q]") == selector_key("#w >>> [name='q']")


def test_the_index_does_not_give_another_roots_recording():
    index = _SelectorIndex()
    index.add("x-a >>> #go", "in x-a")
    index.add("#go", "on the page")
    assert index.same("x-b >>> #go") == []
    assert index.same("x-a >>> button#go") == ["in x-a"]
    assert index.same("button#go") == ["on the page"]
