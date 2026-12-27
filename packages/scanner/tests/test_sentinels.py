"""Sentinel (fake) values used to fill forms under --allow-mutations."""

import pytest

from webmcp_forge_scanner.forms import _sentinel

NONE = {"minlength": None, "maxlength": None, "min": None, "max": None, "pattern": None, "step": None}


def c(**kw):
    return {**NONE, **kw}


def test_short_text_is_unchanged():
    assert _sentinel("text", "name", NONE) == "sample-name"


def test_textarea_is_long_enough_for_typical_message_rules():
    value = _sentinel("textarea", "description", NONE)
    assert value.startswith("sample-description") and len(value) >= 30


def test_minlength_is_respected():
    value = _sentinel("text", "name", c(minlength=20))
    assert value.startswith("sample-name") and len(value) >= 20


def test_maxlength_cuts_the_value():
    assert len(_sentinel("text", "name", c(maxlength=5))) == 5


def test_maxlength_beats_the_long_textarea_default():
    assert len(_sentinel("textarea", "message", c(maxlength=10))) == 10


def test_maxlength_beats_minlength_when_they_clash():
    assert len(_sentinel("text", "name", c(minlength=30, maxlength=8))) == 8


def test_tel_respects_minlength_and_keeps_its_shape():
    value = _sentinel("tel", "phone", c(minlength=15))
    assert value.startswith("+") and value[1:].isdigit() and len(value) >= 15


def test_email_is_shortened_but_still_an_email():
    value = _sentinel("email", "email", c(maxlength=9))
    assert "@" in value and len(value) <= 9


def test_default_email_is_unchanged():
    assert _sentinel("email", "email", NONE) == "scan+email@example.com"


def test_email_keeps_only_letters_and_digits_of_the_field_name():
    # "scan+contact[email]@example.com" is not an email: the browser would refuse the submit.
    assert _sentinel("email", "contact[email]", NONE) == "scan+contactemail@example.com"
    assert _sentinel("email", "E-Mail_2", NONE) == "scan+email2@example.com"


def test_email_with_no_usable_letters_in_the_name_is_still_an_email():
    assert _sentinel("email", "דוא״ל", NONE) == "scan@example.com"


@pytest.mark.parametrize("constraints, expected", [
    (c(min=5), "5"),
    (c(min="2"), "2"),
    (c(max=3), "3"),
    (c(min=5, max=10), "5"),
    (NONE, "7"),
])
def test_number_stays_inside_min_and_max(constraints, expected):
    assert _sentinel("number", "qty", constraints) == expected


def test_constraints_given_as_strings_are_understood():
    assert len(_sentinel("text", "name", c(minlength="20"))) >= 20
    assert len(_sentinel("text", "name", c(maxlength="4"))) == 4


def test_garbage_constraints_are_ignored():
    assert _sentinel("text", "name", c(minlength="abc", maxlength=-3)) == "sample-name"


def test_other_types_are_unchanged():
    assert _sentinel("date", "d", NONE) == "2030-01-15"
    assert _sentinel("url", "u", NONE) == "https://example.com/"
