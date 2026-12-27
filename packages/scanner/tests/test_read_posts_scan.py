"""#339: a POST the site record names as a read goes through a safe scan and is recorded."""
from __future__ import annotations

import pytest

from webmcp_forge_scanner.crawler import CrawlOptions, crawl

_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>events</title></head><body><script>
  setTimeout(() => fetch('/api/search-read', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                              body: JSON.stringify({q: 'jazz'})}), 400);
  setTimeout(() => fetch('/api/search-read/save', {method: 'POST', body: '{}'}), 450);
</script></body></html>"""


@pytest.fixture(autouse=True)
def read_scope(monkeypatch):
    """Read scope as on a real site: localhost would let a page-load POST through anyway."""
    monkeypatch.setattr("webmcp_forge_scanner.crawler.LOCAL_HOSTS", ())


def _posts(site):
    return [p for m, p, _ in site.hits if m == "POST"]


@pytest.mark.browser
def test_a_named_read_post_is_sent_and_recorded_in_a_safe_scan(site):
    site.files = {"/events": ("text/html; charset=utf-8", _PAGE)}
    r = crawl(site.url + "/events", CrawlOptions(max_depth=0, read_posts=("/api/search-read",)))
    assert _posts(site) == ["/api/search-read"]  # the path below it is still refused
    rec = [q for q in r.requests if q["path_template"] == "/api/search-read"]
    assert rec and rec[0]["method"] == "POST" and not rec[0].get("not_sent") and '"jazz"' in rec[0]["request_body_sample"]


@pytest.mark.browser
def test_without_the_list_the_post_is_refused(site):
    site.files = {"/events": ("text/html; charset=utf-8", _PAGE)}
    r = crawl(site.url + "/events", CrawlOptions(max_depth=0))
    assert _posts(site) == []
    assert any("blocked POST /api/search-read" in (n.get("detail") or "") for n in r.not_explored)


# #712: one path holds a read and a write; the entry names the body field that tells them apart
_ONE_PATH = """<!doctype html><html><head><meta charset="utf-8"><title>laptops</title></head><body><script>
  const form = (action) => { const f = new FormData(); f.append('action', action); f.append('ids', '2101,3202'); return f; };
  setTimeout(() => fetch('/ajax', {method: 'POST', body: form('shop_compare')}), 400);
  setTimeout(() => fetch('/ajax', {method: 'POST', body: form('add_item_to_cart')}), 450);
  setTimeout(() => fetch('/ajax', {method: 'POST', body: new URLSearchParams({action: 'shop_search'})}), 500);
  setTimeout(() => fetch('/ajax', {method: 'POST', body: new URLSearchParams({action: 'lead'})}), 550);
</script></body></html>"""
_ENTRIES = ({"path": "/ajax", "body": {"action": "shop_compare"}}, {"path": "/ajax", "body": {"action": "shop_search"}})


@pytest.mark.browser
def test_a_body_entry_sends_the_read_and_refuses_the_write_on_one_path(site):
    site.files = {"/laptops": ("text/html; charset=utf-8", _ONE_PATH)}
    r = crawl(site.url + "/laptops", CrawlOptions(max_depth=0, read_posts=_ENTRIES))
    sent = [b for m, p, b in site.hits if m == "POST" and p == "/ajax"]
    assert len(sent) == 2   # the compare (multipart) and the search (urlencoded); the cart and the lead never left
    assert any(b"shop_compare" in b for b in sent) and any(b"shop_search" in b for b in sent)
    assert not any(b"add_item_to_cart" in b or b"lead" in b for b in sent)
    assert sum("blocked POST /ajax" in (n.get("detail") or "") for n in r.not_explored) >= 1
