import pytest

from webmcp_forge_schema.get_verbs import get_verb_risk


@pytest.mark.parametrize("text, expected", [
    ("/logout", "auth"),
    ("/account/signOut", "auth"),
    ("התנתקות", "auth"),
    ("/api/room/ /delete", "irreversible"),
    ("/cart/remove-item", "irreversible"),
    ("ביטול הזמנה", "irreversible"),
    ("/about", None),
    ("/research/removal", None),
    ("מחקר", None),
])
def test_get_verb_risk(text, expected):
    assert get_verb_risk(text) == expected
