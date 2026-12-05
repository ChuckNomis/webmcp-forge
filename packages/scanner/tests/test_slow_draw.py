"""#331: the scanner waits until a slow app has drawn the page before it reads it."""
from __future__ import annotations

import pytest

from webmcp_forge_scanner.crawler import CrawlOptions, crawl

pytestmark = pytest.mark.browser


def _page(r):
    return r.pages[0]


def test_a_page_drawn_after_3_5_seconds_is_read_full(site):
    r = crawl(site.url + "/slow-draw", CrawlOptions(max_depth=0, page_delay_ms=0))
    assert _page(r)["headings"] == ["Drawn late"]
    assert any("checkout" in link for link in _page(r)["links"])
    assert not [n for n in r.not_explored if "drawn" in n.get("detail", "")]


def test_a_page_that_never_draws_is_kept_and_reported(site):
    r = crawl(site.url + "/never-draws", CrawlOptions(max_depth=0, page_delay_ms=0, drawn_timeout_ms=1500))
    assert len(r.pages) == 1 and _page(r)["headings"] == []
    note = [n for n in r.not_explored if n["reason"] == "error" and "had not drawn after 1500 ms" in n.get("detail", "")]
    assert len(note) == 1 and note[0]["target"].endswith("/never-draws")


def test_a_normal_page_is_not_reported(site):
    r = crawl(site.url + "/late-form", CrawlOptions(max_depth=0, page_delay_ms=0))
    assert not [n for n in r.not_explored if "drawn" in n.get("detail", "")]


def test_a_zero_cap_reads_at_once_and_says_nothing(site):
    r = crawl(site.url + "/slow-draw", CrawlOptions(max_depth=0, page_delay_ms=0, drawn_timeout_ms=0))
    assert _page(r)["headings"] == [] and not [n for n in r.not_explored if "drawn" in n.get("detail", "")]
