"""The pure parts of --retry-rejected: which field a rejection names, and what to try instead."""

from webmcp_forge_scanner.retry import RETRY_STATUSES, RETRY_VALUES, field_named, retry_value


def fld(name, ftype="text", label=None, **extra):
    return {"name": name, "type": ftype, "label": label, "hidden": False, **extra}


WAITLIST = [fld("name", label="Name"), fld("phone", "tel", label="Phone"),
            fld("party_size", "select", label="Party size")]


def test_the_golden_waitlist_message_names_the_phone():
    assert field_named('{"error": "Phone must be 10 to 15 digits"}', WAITLIST)["name"] == "phone"


def test_a_field_is_found_by_its_label_or_by_its_name_with_underscores_as_spaces():
    fields = [fld("party_size", "number"), fld("x1", "email", label="E-mail address")]
    assert field_named("party size is too big", fields)["name"] == "party_size"
    assert field_named("Please give a valid e-mail address", fields)["name"] == "x1"


def test_the_name_must_be_a_whole_word():
    # "phone" inside "phones" or "telephone" is not the field.
    assert field_named("We do not take telephones", WAITLIST) is None


def test_no_field_when_two_fields_are_named():
    assert field_named("name and phone are both needed", WAITLIST) is None


def test_no_field_when_none_is_named():
    assert field_named("Something went wrong", WAITLIST) is None
    assert field_named(None, WAITLIST) is None


def test_hidden_and_sensitive_fields_are_never_the_named_field():
    fields = [fld("token", "hidden"), fld("phone", "tel", hidden=True), fld("card", "text", sensitive=True)]
    assert field_named("token phone card are wrong", fields) is None


def test_very_short_names_are_not_matched():
    # A two-letter name ("id", "q") is too common a word to point at one field.
    assert field_named("the id is wrong", [fld("id", "number")]) is None


def test_the_retry_value_comes_from_a_fixed_list_per_type():
    assert RETRY_VALUES == {"tel": "0501234567", "email": "scan@example.com", "number": "1",
                           "url": "https://example.org/", "date": "2030-02-01"}
    assert retry_value(fld("phone", "tel"), sent="+972500000000") == "0501234567"


def test_no_retry_value_for_text_or_when_it_is_what_was_sent():
    assert retry_value(fld("name", "text"), sent="sample-name") is None
    assert retry_value(fld("note", "textarea"), sent="x") is None
    assert retry_value(fld("mail", "email"), sent="scan@example.com") is None


def test_only_400_and_422_are_retried():
    assert RETRY_STATUSES == frozenset({400, 422})
