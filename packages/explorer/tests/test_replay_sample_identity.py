"""#619: the replay's sample for an Israeli ID number and a phone field is the fake identity's (no browser)."""
from webmcp_forge_explorer.identity import is_valid_israeli_id, make_identity
from webmcp_forge_explorer.replay import sample_input

ME = make_identity("replay")


def schema(props):
    return {"type": "object", "required": list(props), "properties": props}


def test_ticketshop_ticket_form_gets_a_valid_id_and_the_phone():
    out = sample_input(schema({
        "full_name": {"type": "string", "minLength": 2},
        "identity_number": {"type": "string", "description": "Israeli identity number, 8 or 9 digits.",
                            "minLength": 8, "maxLength": 9},
        "phone": {"type": "string", "description": "Mobile phone number, 9 to 20 characters.",
                  "minLength": 9, "maxLength": 20},
        "email": {"type": "string", "format": "email"}}))
    assert is_valid_israeli_id(out["identity_number"])
    assert out["phone"] == ME["phone"]
    assert out["full_name"] == "xxxxxx" and out["email"] == "sample@example.com"


def test_field_found_by_key_or_by_hebrew_description():
    out = sample_input(schema({
        "id_number": {"type": "string"},
        "f1": {"type": "string", "description": "ת.ז"},
        "f2": {"type": "string", "description": "מספר טלפון נייד"},
        "tel": {"type": "string"}}))
    assert out == {"id_number": ME["id_number"], "f1": ME["id_number"], "f2": ME["phone"], "tel": ME["phone"]}


def test_an_id_of_something_else_is_not_the_identity_number():
    out = sample_input(schema({
        "product_id": {"type": "integer"},
        "order_id": {"type": "string", "description": "The order id."},
        "hotel": {"type": "string"}}))
    assert out == {"product_id": 1, "order_id": "xxxxxx", "hotel": "xxxxxx"}


def test_a_value_that_does_not_fit_the_limits_falls_back():
    out = sample_input(schema({
        "identity_number": {"type": "string", "maxLength": 8},
        "phone": {"type": "string", "minLength": 12}}))
    assert out == {"identity_number": "xxxxxx", "phone": "x" * 12}


def test_more_names_of_an_id_or_a_phone_field():
    s = {"type": "string"}
    out = sample_input(schema({
        "a": {**s, "description": "ID number"}, "b": {**s, "description": "Israeli ID"},
        "c": {**s, "description": "מספר זהות"}, "d": {**s, "description": "תז"}, "nationalId": s, "IDNumber": s,
        "phoneNumber": s, "mobilePhone": s, "e": {**s, "description": "מספר פלאפון"},
        "f": {**s, "description": "טלפון סלולרי"}}))
    ids, phones = "a b c d nationalId IDNumber".split(), "phoneNumber mobilePhone e f".split()
    assert out == {**{k: ME["id_number"] for k in ids}, **{k: ME["phone"] for k in phones}}


def test_words_that_only_contain_id_or_phone_get_x():
    s = {"type": "string"}
    out = sample_input(schema({
        "order_id_number": s, "product_id_number": s, "g": {**s, "description": "Order ID number"},
        "microphone": s, "automobile": s, "h": {**s, "description": "Select a smartphone model"}, "hotel": s}))
    assert set(out.values()) == {"xxxxxx"}


def test_the_limits_are_kept_at_the_edges():
    fits = sample_input(schema({"identity_number": {"type": "string", "minLength": 9, "maxLength": 9},
                                "phone": {"type": "string", "minLength": 11, "maxLength": 11}}))
    assert fits == {"identity_number": ME["id_number"], "phone": ME["phone"]}
    too_long = sample_input(schema({"phone": {"type": "string", "maxLength": 10}}))
    too_short = sample_input(schema({"identity_number": {"type": "string", "minLength": 10}}))
    assert too_long == {"phone": "xxxxxx"} and too_short == {"identity_number": "x" * 10}


def test_a_format_wins_over_the_name():
    assert sample_input(schema({"phone_email": {"type": "string", "format": "email"}})) == {
        "phone_email": "sample@example.com"}


def test_round_2_names_digits_acronyms_and_hebrew_words():
    s = {"type": "string"}
    out = sample_input(schema({"phone1": s, "phone2": s, "nationalIDNumber": s,
                               "m": {**s, "description": "ניידות"}}))
    assert out == {"phone1": ME["phone"], "phone2": ME["phone"], "nationalIDNumber": ME["id_number"], "m": "xxxxxx"}
