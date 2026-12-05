"""#329: a tool on another host of the site names it with a full URL in request.path. The loader
needs nothing new: the origin must be in endpoint_allowlist, the query is encoded once, and the page's
csrf token and login pass never go there. (The second local site stands in for api-m.)"""
import pytest
from test_loader import api_tool, call_tool, manifest, refused

pytestmark = pytest.mark.browser

SEARCH = {"q": {"type": "string"}}


def _tool(url):
    return api_tool("search_site", "GET", url + "/api/echo", properties=SEARCH, required=["q"], query={"Query": "{{q}}"})


def test_a_listed_sister_host_is_called_with_the_query_encoded_once(loader_page, other_site):
    other_site.cors = True   # api-m answers the page's origin
    page = loader_page({**manifest(_tool(other_site.url)), "endpoint_allowlist": [other_site.url]})
    out = call_tool(page, "search_site", {"q": "גן ילדים & more"})
    assert out["result"]["ok"] is True, out
    assert [h for h in other_site.hits if h[0] == "GET"][-1][1] == "/api/echo?Query=%D7%92%D7%9F+%D7%99%D7%9C%D7%93%D7%99%D7%9D+%26+more"


def test_an_unlisted_host_is_blocked(loader_page, other_site):
    page = loader_page(manifest(_tool(other_site.url)))
    out = call_tool(page, "search_site", {"q": "x"})
    assert "not allowed" in refused(out), out   # an answer, not a throw (#579)
    assert other_site.hits == []
