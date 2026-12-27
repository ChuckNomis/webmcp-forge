"""#388: content a page fetches only after the visitor scrolls (golden HIDE-10) is recorded in a safe scan."""
from __future__ import annotations

import pytest

from webmcp_forge_scanner.crawler import CrawlOptions, crawl

# As golden's dish page: the sentinel is watched only after the first scroll, so a scanner that never scrolls never sees
# /api/more. No button on the page: nothing a press could scroll into view.
_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>reviews</title></head><body>
<h1>Reviews</h1><div style="height: 3000px">five reviews</div><div id="end"></div><script>
  const seen = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) { seen.disconnect(); fetch('/api/more?offset=5'); }
  });
  window.addEventListener('scroll', () => seen.observe(document.getElementById('end')), {once: true});
</script></body></html>"""


@pytest.mark.browser
def test_a_fetch_that_waits_for_a_scroll_is_recorded_as_part_of_the_page_load(site):
    site.files = {"/reviews": ("text/html; charset=utf-8", _PAGE)}
    r = crawl(site.url + "/reviews", CrawlOptions(max_depth=0))
    more = [q for q in r.requests if q["path_template"] == "/api/more"]
    assert more and more[0]["method"] == "GET" and more[0]["triggered_by"].startswith("page_load:")


def _on_scroll(script: str) -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>p</title></head><body><h1>Page</h1>
<div style="height: 3000px">long</div><script>
  window.addEventListener('scroll', () => {{ {script} }}, {{once: true}});
</script></body></html>"""


@pytest.mark.browser
def test_a_fetch_a_page_sends_a_moment_after_the_scroll_is_recorded(site):
    """Codex review: a debounced request (500 ms after the scroll) is waited for."""
    site.files = {"/later": ("text/html; charset=utf-8", _on_scroll("setTimeout(() => fetch('/api/later'), 500);"))}
    r = crawl(site.url + "/later", CrawlOptions(max_depth=0))
    assert [q["path_template"] for q in r.requests if q["path_template"] == "/api/later"] == ["/api/later"]


@pytest.mark.browser
def test_a_write_a_scroll_starts_is_not_sent_in_a_safe_scan_on_localhost(site):
    """Codex review: on localhost a write of the page load goes through; a write started by our scroll must not."""
    site.files = {"/w": ("text/html; charset=utf-8", _on_scroll("fetch('/api/scroll-delete', {method: 'DELETE'});"))}
    crawl(site.url + "/w", CrawlOptions(max_depth=0))
    assert [p for m, p, _ in site.hits if m != "GET"] == []


@pytest.mark.browser
def test_a_scroll_that_moves_the_page_keeps_the_record_of_the_page_as_loaded_and_follows_the_move(site):
    """Codex review: a page that goes to another address on scroll is still recorded as itself, with its own status, and
    the new address is a page to visit too."""
    site.files = {"/check": ("text/html; charset=utf-8", _on_scroll("location.href = '/target';")),
                  "/target": ("text/html; charset=utf-8", "<!doctype html><title>t</title><h1>Target</h1>")}
    r = crawl(site.url + "/check", CrawlOptions(max_depth=1))
    assert [(p["url"].rsplit("/", 1)[-1], p.get("status")) for p in r.pages] == [("check", 200), ("target", 200)]


@pytest.mark.browser
def test_a_get_whose_path_says_delete_is_not_sent_by_a_scroll(site):
    """Codex review round 2: the scroll is our action, so it is guarded like a press (request_risk)."""
    site.files = {"/r": ("text/html; charset=utf-8", _on_scroll("fetch('/api/delete-account');"))}
    r = crawl(site.url + "/r", CrawlOptions(max_depth=0))
    assert not any("delete-account" in p for _m, p, _b in site.hits)
    assert [q.get("not_sent") for q in r.requests if q["path_template"] == "/api/delete-account"] == [True]


@pytest.mark.browser
def test_a_fetch_a_page_sends_a_moment_after_the_scroll_back_to_the_top_is_recorded_with_the_page_load(site):
    page = _on_scroll("").replace("{once: true}", "{}").replace(
        "() => {  }", "() => { if (window.scrollY === 0) setTimeout(() => fetch('/api/top'), 500); }")
    site.files = {"/top": ("text/html; charset=utf-8", page)}
    r = crawl(site.url + "/top", CrawlOptions(max_depth=0))
    assert [q["triggered_by"][:10] for q in r.requests if q["path_template"] == "/api/top"] == ["page_load:"]
