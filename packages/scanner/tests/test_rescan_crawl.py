"""#56: the crawler's two rescan modes, inspect_only and only_form, on the local fixture site."""

import pytest

from webmcp_forge_scanner.crawler import CrawlOptions, crawl

pytestmark = pytest.mark.browser

ONE_PAGE = {"max_pages": 1, "max_depth": 0}


def test_only_form_touches_the_requested_form_and_nothing_else(site):
    r = crawl(site.url + "/rescan-two",
              CrawlOptions(allow_mutations=True, only_form="#newsletter", **ONE_PAGE))
    sent = {p for m, p, _ in site.hits if m == "POST"}
    assert sent == {"/api/rescan-newsletter"}  # not the feedback form, not the More button
    assert not any(p.startswith("/rescan-results") for _, p, _ in site.hits)  # nor the search form
    assert next(f for f in r.forms if f["selector"] == "#newsletter")["submitted"] is True


def test_a_page_rescan_sends_no_form_not_even_a_get_form(site):
    r = crawl(site.url + "/rescan-two", CrawlOptions(inspect_only=True, **ONE_PAGE))
    assert not any(m == "POST" for m, _, _ in site.hits)
    assert not any(p.startswith("/rescan-results") for _, p, _ in site.hits)
    assert {f["selector"] for f in r.forms} == {"#newsletter", "#feedback", "#search"}
    assert not any(f["submitted"] for f in r.forms)


def test_a_page_rescan_refuses_a_start_up_post_on_localhost_too(site):
    crawl(site.url + "/startup-post", CrawlOptions(inspect_only=True, **ONE_PAGE))
    assert any(p == "/startup-post" for _, p, _ in site.hits)  # the page itself was read
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_a_form_rescan_finds_the_options_of_an_empty_select(site):
    r = crawl(site.url + "/cascade",
              CrawlOptions(inspect_only=True, fill_dependent=True, only_form="#booking", **ONE_PAGE))
    form = next(f for f in r.forms if f["selector"] == "#booking")
    assert next(x for x in form["fields"] if x["name"] == "branch")["options"] == ["dizengoff", "port"]
    assert not any(m == "POST" for m, _, _ in site.hits)  # Book now is never pressed
    assert form["submitted"] is False


def test_a_read_rescan_refuses_a_get_that_changes_something(site):
    """Codex on #56: a page's own fetch('/api/delete-account') is refused in a read rescan."""
    crawl(site.url + "/rescan-risky-get", CrawlOptions(inspect_only=True, **ONE_PAGE))
    assert any(p == "/rescan-risky-get" for _, p, _ in site.hits)
    assert not any(p.startswith("/api/delete-account") for _, p, _ in site.hits)


def test_a_read_rescan_blocks_an_unload_keepalive_even_under_a_strict_csp(site):
    """Codex round 2 on #56: the blocker is on from the start, not armed by an inline script a CSP blocks."""
    crawl(site.url + "/rescan-csp", CrawlOptions(inspect_only=True, max_pages=1, max_depth=0, settle_timeout_ms=2000))
    assert any(p == "/rescan-csp.js" for _, p, _ in site.hits)
    assert not any(p.startswith("/api/delete-account") for _, p, _ in site.hits)
