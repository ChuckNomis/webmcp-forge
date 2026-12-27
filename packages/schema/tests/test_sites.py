import pytest

from webmcp_forge_schema.sites import endpoint_allowlist_for, same_site, split_target

START = "https://www.lakeside.example.com/"


@pytest.mark.parametrize("url, want", [
    ("https://api2.lakeside.example.com/x", True),
    ("https://www.riverton.example.org/", False),
    ("http://api2.lakeside.example.com/", False),
])
def test_same_site(url, want):
    assert same_site(url, START) is want


def test_two_towns_under_one_public_suffix_are_two_sites():
    town = "https://www.town-a.gov.uk/"
    assert same_site("https://api2.town-a.gov.uk/x", town)
    assert not same_site("https://www.town-b.gov.uk/", town) and not same_site("https://gov.uk/", town)


@pytest.mark.parametrize("path, want", [
    ("/api/s", ("", "/api/s")),
    ("https://api2.example.com/api/s", ("https://api2.example.com", "/api/s")),
    ("https://api2.example.com:8443", ("https://api2.example.com:8443", "/")),
    ("//evil.example/x", ("", "//evil.example/x")),
])
def test_split_target(path, want):
    assert split_target(path) == want


def test_endpoint_allowlist_for():
    def tool(path, kind="api_call"):
        return {"action": {"type": kind, "request": {"method": "GET", "path": path}}}
    tools = [tool("/a"), tool("https://api2.example.com/b"), tool("https://api2.example.com/c"), {"action": {"type": "dom_simulation"}}]
    assert endpoint_allowlist_for(tools) == ["https://api2.example.com"]
