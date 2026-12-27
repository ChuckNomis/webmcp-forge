import pytest

from webmcp_forge_schema.csrf import CSRF_NAME


@pytest.mark.parametrize("name", [
    "csrf-token", "XSRF-TOKEN", "csrfmiddlewaretoken", "authenticity_token", "_token",
    "__RequestVerificationToken",
])
def test_csrf_names_match(name):
    assert CSRF_NAME.search(name)


@pytest.mark.parametrize("name", ["token_count", "first_name", "csv", "my_token", "_tokens", ""])
def test_other_names_do_not_match(name):
    assert not CSRF_NAME.search(name)
