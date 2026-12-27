from webmcp_forge_explorer.identity import is_identity_value, is_valid_israeli_id, make_identity


def test_made_id_is_valid():
    assert is_valid_israeli_id(make_identity("t1")["id_number"])


def test_known_ids():
    assert is_valid_israeli_id("000000018")
    assert not is_valid_israeli_id("000000019")
    assert not is_valid_israeli_id("12345")
    assert not is_valid_israeli_id("abcdefghi")


def test_email_and_phone():
    ident = make_identity("t1", "my.test")
    assert ident["email"] == "scan+t1@my.test"
    assert make_identity("t1")["email"] == "scan+t1@example.com"
    assert ident["phone"] == "050-0000000"
    assert ident["full_name"] == "Sample Name"


def test_is_identity_value():
    ident = make_identity("t1")
    assert is_identity_value(ident, ident["email"])
    assert is_identity_value(ident, "  Sample Name ")
    assert not is_identity_value(ident, "a@b.com")
    assert not is_identity_value(ident, "")
