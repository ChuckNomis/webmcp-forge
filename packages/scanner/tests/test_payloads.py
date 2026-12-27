import pytest

from webmcp_forge_scanner.payloads import infer_schema, redact_url, sanitize_headers, truncate


def test_json_schema_nested():
    body = '{"roomid":1,"firstname":"a","bookingdates":{"checkin":"2026-12-10"}}'
    schema = infer_schema(body, "application/json; charset=utf-8")
    assert schema["properties"]["roomid"]["type"] == "integer"
    assert schema["properties"]["bookingdates"]["properties"]["checkin"]["type"] == "string"
    assert "$schema" not in schema


def test_json_plus_json_content_type():
    assert infer_schema('{"a":1}', "application/vnd.api+json")["properties"]["a"]["type"] == "integer"


def test_list_of_objects_merges_keys():
    schema = infer_schema('[{"a":1},{"b":"x"}]', "application/json")
    assert set(schema["items"]["properties"]) == {"a", "b"}


def test_schema_never_contains_values():
    schema = infer_schema('{"token":"s3cr3t-value","n":42}', "application/json")
    assert "s3cr3t-value" not in repr(schema)
    assert "42" not in repr(schema)


def test_form_urlencoded():
    assert infer_schema("name=a&email=b", "application/x-www-form-urlencoded") == {
        "type": "object",
        "properties": {"name": {"type": "string"}, "email": {"type": "string"}},
    }


def test_form_keeps_token_key_not_value():
    schema = infer_schema("token=abc123secret&q=1", "application/x-www-form-urlencoded")
    assert "token" in schema["properties"]
    assert "abc123secret" not in repr(schema)


@pytest.mark.parametrize(
    ("body", "ctype"),
    [
        ("{bad", "application/json"),
        ("<html>", "text/html"),
        ("", "application/json"),
        (None, "application/json"),
        ('{"a":1}', None),
        ("", "application/x-www-form-urlencoded"),
    ],
)
def test_unusable_returns_none(body, ctype):
    assert infer_schema(body, ctype) is None


def test_sanitize_headers():
    assert sanitize_headers(
        {"Authorization": "x", "Cookie": "y", "Content-Type": "application/json"}
    ) == {"content-type": "application/json"}
    all_sensitive = {
        k: "v"
        for k in (
            "Authorization", "Cookie", "Set-Cookie", "Proxy-Authorization",
            "X-API-Key", "X-CSRF-Token", "X-XSRF-Token",
        )
    }
    assert sanitize_headers(all_sensitive) == {}


def test_secret_headers_are_dropped_by_name_rule():
    assert sanitize_headers({
        "X-CSRFToken": "a", "X-Auth-Token": "b", "RequestVerificationToken": "c",
        "X-Amz-Security-Token": "d", "Api-Key": "e", "X-Session-Id": "f",
        "Content-Type": "application/json", "Accept": "*/*",
    }) == {"content-type": "application/json", "accept": "*/*"}


def test_scanner_drops_every_header_the_schema_rejects():
    # A header the scanner keeps but the schema rejects would make the whole scan fail to save.
    import re

    from webmcp_forge_schema import load_schema

    names = load_schema("site-map")["$defs"]["request"]["properties"]["request_headers"]["propertyNames"]
    pattern = re.compile(names["not"]["pattern"].removeprefix("(?i)"), re.IGNORECASE)
    candidates = ["X-XSRF", "X-Secret", "X-Signature", "X-Password-Hint", "X-Auth", "Session",
                  "X-Api-Key", "X-Apikey", "Proxy-Authorization", "Set-Cookie", "X-Token"]
    assert all(pattern.search(n) for n in candidates)
    assert sanitize_headers({n: "v" for n in candidates}) == {}


def test_redact_url():
    assert redact_url("http://h/a?token=abc&q=1") == "http://h/a?token=REDACTED&q=1"
    assert redact_url("http://h/a?Access_Token=abc&API_KEY=z&code=1&sig=2") == (
        "http://h/a?Access_Token=REDACTED&API_KEY=REDACTED&code=REDACTED&sig=REDACTED"
    )
    assert redact_url("http://h/a?q=1#frag") == "http://h/a?q=1#frag"
    assert redact_url("http://h/a") == "http://h/a"
    assert redact_url("https://alice:PrivatePass42@other.example/p?token=x") ==         "https://alice:REDACTED@other.example/p?token=REDACTED"  # #289
    assert redact_url("https://alice@other.example/") == "https://alice@other.example/"
    assert redact_url("https://alice:DemoPassword@[broken/path?token=demo") ==         "https://alice:REDACTED@[broken/path?token=REDACTED"  # too broken for urlsplit: the fallback


def test_truncate():
    assert len(truncate("x" * 5000)) == 2000
    assert truncate("abc") == "abc"
    assert truncate(None) is None


def test_redact_url_fragment():
    assert redact_url("http://h/cb#access_token=abc&state=1") == "http://h/cb#access_token=REDACTED&state=1"
    assert redact_url("http://h/cb#section") == "http://h/cb#section"


def test_redact_url_semicolon_separator():
    assert redact_url("http://h/a?a=1;token=zz") == "http://h/a?a=1;token=REDACTED"


def test_redact_url_malformed_never_leaks():
    out = redact_url("http://[bad/a?q=1&token=SECRET&x=2")
    assert "SECRET" not in out
    assert out == "http://[bad/a?q=1&token=REDACTED&x=2"
    assert "SECRET" not in redact_url("http://[bad/a#access_token=SECRET")


def test_redact_url_preserves_encoding():
    assert redact_url("http://h/a?q=a%20b&token=1") == "http://h/a?q=a%20b&token=REDACTED"


def test_redact_url_hides_token_in_hash_router_fragment():
    assert redact_url("http://h/#/cart?token=abc&q=1") == "http://h/#/cart?token=REDACTED&q=1"


@pytest.mark.parametrize("key", ["pw", "pass", "otp", "pin", "cookie"])
def test_redact_url_hides_short_secret_keys(key):
    assert redact_url(f"http://h/a?{key}=hunter2&shipping=1") == f"http://h/a?{key}=REDACTED&shipping=1"


@pytest.mark.parametrize("key", ["auth_token", "refresh_token", "client_secret", "api-key",
                                 "sessionid", "jwt", "reset_token", "X-Csrf-Token"])
def test_redact_url_uses_the_substring_rule_for_secret_keys(key):
    assert redact_url(f"http://h/reset?{key}=abc123&page=2") == f"http://h/reset?{key}=REDACTED&page=2"


def test_redact_url_keeps_ordinary_keys():
    assert redact_url("http://h/a?monkey=1&keyword=x&shipping=2") == "http://h/a?monkey=1&keyword=x&shipping=2"


def test_a_multipart_body_gives_its_text_field_names():
    """A FormData POST (admin-ajax.php: action, ids) has a request schema, so a tool can take ids as an input."""
    ct = "multipart/form-data; boundary=XyZ"
    body = ('--XyZ\r\nContent-Disposition: form-data; name="action"\r\n\r\nshop_compare\r\n'
            '--XyZ\r\nContent-Disposition: form-data; name="ids"\r\n\r\n6563\r\n'
            '--XyZ\r\nContent-Disposition: form-data; name="cv"; filename="a.pdf"\r\nContent-Type: application/pdf\r\n\r\n%PDF\r\n'
            '--XyZ--\r\n')
    assert infer_schema(body, ct) == {"type": "object", "properties": {"action": {"type": "string"}, "ids": {"type": "string"}}}
    assert infer_schema("not multipart", ct) is None

