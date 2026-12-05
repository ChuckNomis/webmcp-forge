import pytest

from webmcp_forge_scanner.elements import ElementInfo
from webmcp_forge_scanner.selectors import candidate_selectors, is_generated_id


def test_never_uses_classes():
    assert all(
        "." not in s.split("[")[0]
        for s in candidate_selectors(ElementInfo("button", "", {"class": "_btn_1f2a css-19xa8"}))
    )
    assert candidate_selectors(ElementInfo("button", "", {"class": "_btn_1f2a"})) == []


@pytest.mark.parametrize(
    "value",
    [":r1:", "rc-tabs-0-tab-1", "react-select-3-input", "ember123", "mui-42", "headlessui-menu-button-7", "btn-8f3a2c",
     "facet_input_39124_0", "field-88357"],
)
def test_generated_ids_rejected(value):
    assert is_generated_id(value)


@pytest.mark.parametrize("value", ["addBtn", "checkout", "email", "submit-order"])
def test_stable_ids_accepted(value):
    assert not is_generated_id(value)


def test_generated_id_not_in_ladder():
    assert candidate_selectors(ElementInfo("input", "", {"id": ":r1:"})) == []


def test_quotes_and_hebrew_are_escaped():
    assert candidate_selectors(ElementInfo("button", 'Say "hi"', {})) == ['button:has-text("Say \\"hi\\"")']
    assert candidate_selectors(ElementInfo("button", "הזמן עכשיו", {})) == ['button:has-text("הזמן עכשיו")']


def test_attribute_value_escaping():
    el = ElementInfo("input", "", {"aria-label": 'He said "x"'})
    assert candidate_selectors(el) == ['[aria-label="He said \\"x\\""]']


def test_text_trimmed_and_truncated():
    long_text = "word " * 20  # spaces keep it from looking like a token run
    el = ElementInfo("a", "  " + long_text + "  ", {})
    assert candidate_selectors(el) == ['a:has-text("' + long_text[:50].strip() + '")']


def test_full_ladder_order():
    el = ElementInfo(
        "button",
        "Go",
        {"aria-label": "L", "name": "n", "data-qa": "q", "data-cy": "c", "data-test": "t", "data-testid": "i", "id": "go"},
    )
    assert candidate_selectors(el) == [
        '[data-testid="i"]',
        '[data-test="t"]',
        '[data-cy="c"]',
        '[data-qa="q"]',
        '[name="n"]',
        '[aria-label="L"]',
        "#go",
        'button:has-text("Go")',
    ]


_SECRETS = ["sk_live_AbCdEf1234567890abcd", "9f86d081884c7d659a2feaa0c55ad015"]


@pytest.mark.parametrize("attr", ["data-testid", "data-test", "data-cy", "data-qa", "name", "aria-label"])
@pytest.mark.parametrize("secret", _SECRETS)
def test_secret_attribute_values_never_become_rungs(attr, secret):
    sels = candidate_selectors(ElementInfo("button", "", {attr: secret}))
    assert not any(secret in s for s in sels)


def test_secret_rung_dropped_ladder_continues():
    el = ElementInfo("button", "Go", {"data-testid": _SECRETS[0], "aria-label": "Cart"})
    assert candidate_selectors(el) == ['[aria-label="Cart"]', 'button:has-text("Go")']


def test_secret_text_never_becomes_rung():
    assert candidate_selectors(ElementInfo("button", _SECRETS[0], {})) == []
    assert candidate_selectors(ElementInfo("button", "tok " + _SECRETS[1], {})) == []


def test_secret_cut_by_text_truncation_never_becomes_rung():
    # 41 chars of prose, then the secret: the 50-char cut leaves only 9 secret chars
    text = "Your key is shown below for copying now: " + _SECRETS[0]
    assert candidate_selectors(ElementInfo("button", text, {})) == []


def test_secret_id_never_becomes_rung():
    secret_id = "sk_live_AbCdEfGhIjKlMnOpQrSt"  # no digits, so is_generated_id lets it through
    assert candidate_selectors(ElementInfo("button", "", {"id": secret_id})) == []


def test_only_secret_rungs_gives_empty_ladder():
    el = ElementInfo("button", _SECRETS[1], {"aria-label": _SECRETS[0], "name": _SECRETS[1]})
    assert candidate_selectors(el) == []


def test_normal_aria_label_still_used():
    assert candidate_selectors(ElementInfo("button", "", {"aria-label": "Cart"})) == ['[aria-label="Cart"]']


def _raw(tag, attrs=None, inner=None):
    return {"tag": tag, "attrs": attrs or {}, "inner_names": inner or []}


def test_extra_rungs_skip_secret_descendant_names():
    from webmcp_forge_scanner.extract import _extra_rungs

    rungs = _extra_rungs(_raw("button", inner=[("alt", _SECRETS[0]), ("title", _SECRETS[1]), ("alt", "Cart")]))
    assert rungs == ['button:has([alt="Cart"])']


def test_extra_rungs_skip_href_with_userinfo():
    from webmcp_forge_scanner.extract import _extra_rungs

    assert _extra_rungs(_raw("a", {"href": "https://user:pw@host/x"})) == []
    assert _extra_rungs(_raw("a", {"href": "https://user@host/x"})) == []
    assert _extra_rungs(_raw("a", {"href": "/cart"})) == ['a[href="/cart"]']
