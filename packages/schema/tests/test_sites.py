import pytest

from webmcp_forge_schema.sites import endpoint_allowlist_for, same_site, split_target

START = "https://www.springfield.muni.il/"


@pytest.mark.parametrize("url, want", [
    ("https://api-m.springfield.muni.il/x", True),
    ("https://www.tel-aviv.muni.il/", False),
    ("http://api-m.springfield.muni.il/", False),
    ("https://muni.il/", False),
])
def test_same_site(url, want):
    assert same_site(url, START) is want


@pytest.mark.parametrize("path, want", [
    ("/api/s", ("", "/api/s")),
    ("https://api-m.x.il/api/s", ("https://api-m.x.il", "/api/s")),
    ("https://api-m.x.il:8443", ("https://api-m.x.il:8443", "/")),
    ("//evil.example/x", ("", "//evil.example/x")),
])
def test_split_target(path, want):
    assert split_target(path) == want


def test_endpoint_allowlist_for():
    def tool(path, kind="api_call"):
        return {"action": {"type": kind, "request": {"method": "GET", "path": path}}}
    tools = [tool("/a"), tool("https://api-m.x.il/b"), tool("https://api-m.x.il/c"), {"action": {"type": "dom_simulation"}}]
    assert endpoint_allowlist_for(tools) == ["https://api-m.x.il"]
