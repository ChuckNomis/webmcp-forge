"""#370: the scanner opens 2 pages of each page family before a third of any, and reads
robots.txt and sitemap.xml for addresses that no link shows."""
from __future__ import annotations

from collections import deque

import pytest

from webmcp_forge_scanner.crawler import CrawlOptions, crawl, next_by_family
from webmcp_forge_scanner.robots import parse_sitemap, robots_sitemaps


# --- the readers (no browser) --------------------------------------------------------------------

def test_robots_sitemap_lines():
    text = "User-agent: *\nDisallow: /admin\nSitemap: https://x.test/a.xml\n  sitemap:https://x.test/b.xml # b\n"
    assert robots_sitemaps(text) == ["https://x.test/a.xml", "https://x.test/b.xml"]
    assert robots_sitemaps("") == []


def test_a_sitemap_and_a_sitemap_index():
    urlset = ('<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
              "<url><loc> https://x.test/a?b=1&amp;c=2 </loc></url><url><loc>https://x.test/b</loc></url></urlset>")
    assert parse_sitemap(urlset) == (["https://x.test/a?b=1&c=2", "https://x.test/b"], [])
    index = ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
             "<sitemap><loc>https://x.test/s1.xml</loc></sitemap></sitemapindex>")
    assert parse_sitemap(index) == ([], ["https://x.test/s1.xml"])
    assert parse_sitemap("<html>not a sitemap</html>") == ([], [])


# --- the order (no browser) ----------------------------------------------------------------------

def _take_all(urls, opened=()):
    queue, done = deque((u, 1) for u in urls), list(opened)
    while queue:
        done.append(next_by_family(queue, done)[0])
    return done[len(opened):]


def test_two_pages_of_each_family_come_first():
    urls = [f"https://x.test/people/{n}" for n in "abcde"] + ["https://x.test/topics/x", "https://x.test/topics/y"]
    assert _take_all(urls)[:4] == ["https://x.test/people/a", "https://x.test/people/b",
                                   "https://x.test/topics/x", "https://x.test/topics/y"]


def test_a_family_is_one_segment_different_on_the_same_host():
    urls = ["https://x.test/a/text-pages/1", "https://x.test/a/text-pages/2",
            "https://x.test/a/text-pages/3",
            "https://x.test/b/text-pages/9",       # two segments differ from the first two
            "https://y.test/a/text-pages/4"]       # another host
    assert _take_all(urls) == [urls[0], urls[1], urls[3], urls[4], urls[2]]


def test_the_old_order_stays_when_every_family_is_small():
    urls = ["https://x.test/", "https://x.test/about", "https://x.test/events/1", "https://x.test/contact"]
    assert _take_all(urls) == urls


def test_a_deeper_family_waits_for_the_shallower_pages():
    """Codex review (#370): ranking across depths opened /bridge (depth 2) before /people/c (depth 1). Since #656
    only a deeper family with no opened page jumps, and only past a third page of a known family."""
    queue = deque([("https://x.test/people/c", 1), ("https://x.test/bridge/one", 2)])
    opened = ["https://x.test/start", "https://x.test/people/a", "https://x.test/people/b", "https://x.test/bridge/x"]
    assert next_by_family(queue, opened) == ("https://x.test/people/c", 1)
    queue = deque([("https://x.test/people/c", 1), ("https://x.test/x/new", 1), ("https://x.test/bridge/one", 2)])
    assert next_by_family(queue, opened[:3]) == ("https://x.test/x/new", 1)   # a small family at depth 1 first


def test_a_deeper_page_of_a_new_family_goes_before_a_third_page_of_a_known_one():
    """#656 (Lakeside run 5): the menu pages at depth 1 used the page budget, and no event page at depth 2 was opened."""
    queue = deque([("https://x.test/museums", 1), ("https://x.test/theaters", 1), ("https://x.test/a/b/c", 3),
                   ("https://x.test/events/one", 2), ("https://x.test/events/two", 2)])
    opened = ["https://x.test/", "https://x.test/event-board", "https://x.test/library"]
    for _ in range(3):
        opened.append(next_by_family(queue, opened)[0])
    # each new family gets its page, then the depth order again
    assert opened[3:] == ["https://x.test/events/one", "https://x.test/a/b/c", "https://x.test/museums"]


def _enqueuer(monkeypatch, max_depth):
    """A _Crawler with only what enqueue needs."""
    from webmcp_forge_scanner.options import CrawlResult
    c, _ = _reader(monkeypatch, {})
    c.opts.max_depth = max_depth
    c.queue, c.claimed, c.tried, c.spares, c.failed, c.risky_links = deque(), {}, {}, {}, set(), {}
    c._skipped, c.result = set(), CrawlResult()
    return c


def test_a_link_found_again_by_a_shorter_path_takes_the_smaller_depth(monkeypatch):
    """#656: a page opened out of depth order can find a link first by a longer path."""
    c = _enqueuer(monkeypatch, 3)
    c.enqueue("https://x.test/p/q/r", 3)
    c.enqueue("https://x.test/p/q/r", 2)
    assert list(c.queue) == [("https://x.test/p/q/r", 2)]
    c = _enqueuer(monkeypatch, 2)
    c.enqueue("https://x.test/p/q/r", 3)   # too deep: noted, not queued
    assert c.result.not_explored == [{"target": "https://x.test/p/q/r", "reason": "limit_max_depth"}]
    c.enqueue("https://x.test/p/q/r", 2)
    assert list(c.queue) == [("https://x.test/p/q/r", 2)] and c.result.not_explored == []


def test_a_spare_url_of_a_route_takes_the_smaller_depth_and_loses_its_depth_note(monkeypatch):
    """#656 Codex review: the next URL of a failed route (#605) is queued with the depth it was found at."""
    c = _enqueuer(monkeypatch, 3)
    for url, depth in (("https://x.test/products/1", 3), ("https://x.test/products/2", 3), ("https://x.test/products/2", 1)):
        c.enqueue(url, depth)
    c.queue.clear()   # /products/1 is being visited, and it fails
    c.route_failed("https://x.test/products/1")
    assert list(c.queue) == [("https://x.test/products/2", 1)]
    c = _enqueuer(monkeypatch, 2)
    for url, depth in (("https://x.test/products/2", 3), ("https://x.test/products/1", 2), ("https://x.test/products/2", 2)):
        c.enqueue(url, depth)
    c.queue.clear()
    c.route_failed("https://x.test/products/1")
    assert list(c.queue) == [("https://x.test/products/2", 2)]
    assert [n for n in c.result.not_explored if n["target"] == "https://x.test/products/2"] == []


def test_robots_and_sitemap_readers_are_linear_and_lenient():
    import time
    start = time.monotonic()
    assert parse_sitemap("<urlset>" + "<loc>" * 200_000) == ([], [])
    assert robots_sitemaps("\n" * 500_000 + "x") == []
    assert time.monotonic() - start < 2
    assert parse_sitemap("<urlset><url><loc><![CDATA[https://x.test/a]]></loc></url></urlset>") == (
        ["https://x.test/a"], [])


def _reader(monkeypatch, files, never_touch=()):
    """A _Crawler with only what read_sitemaps needs, and a fake fetch that records each address."""
    import webmcp_forge_scanner.crawl_loop as crawler   # read_sitemaps and its fetches live there (#404)
    import webmcp_forge_scanner.guard as guard
    fetched = []
    def fake_fetch(url, max_bytes):
        fetched.append(url)
        return files.get(url, "")
    monkeypatch.setattr(crawler, "fetch_text", fake_fetch)
    monkeypatch.setattr(guard, "fetch_robots", fake_fetch)   # the guard reads robots.txt (#387, #405)
    c = crawler._Crawler.__new__(crawler._Crawler)
    c.origin = ("https", "x.test")
    c.opts = CrawlOptions(never_touch=list(never_touch))
    c.guard = guard._OriginGuard(None, c.origin, False, tuple(never_touch))
    return c, fetched


def test_a_sitemap_file_that_logs_out_or_deletes_is_never_fetched(monkeypatch):
    robots = ("Sitemap: https://x.test/logout\nSitemap: https://x.test/cart/delete?id=3\n"
              "Sitemap: https://x.test/private/s.xml\nSitemap: https://evil.test/s.xml\nSitemap: http://[bad\n")
    c, fetched = _reader(monkeypatch, {"https://x.test/robots.txt": robots}, never_touch=["/private"])
    assert c.read_sitemaps() == []
    assert fetched == ["https://x.test/robots.txt", "https://x.test/sitemap.xml"]


def test_the_default_sitemap_is_read_first(monkeypatch):
    many = "<urlset>" + "".join(f"<loc>https://x.test/p/{i}</loc>" for i in range(600)) + "</urlset>"
    files = {"https://x.test/robots.txt": "Sitemap: https://x.test/big.xml\n", "https://x.test/big.xml": many,
             "https://x.test/sitemap.xml": "<urlset><loc>https://x.test/home-page</loc></urlset>"}
    c, fetched = _reader(monkeypatch, files)
    pages = c.read_sitemaps()
    assert pages[0] == "https://x.test/home-page" and len(pages) == 500


@pytest.mark.browser
def test_a_bad_address_in_a_sitemap_does_not_stop_the_scan(site):
    site.files = {"/sitemap.xml": ("application/xml", "<urlset><loc>http://[bad</loc>"
                                                      f"<loc>{site.url}/results</loc></urlset>")}
    r = crawl(site.url + "/fam-none", CrawlOptions(max_pages=3, max_depth=1))
    assert any(p["url"].endswith("/results") for p in r.pages)


def test_fetch_text_stops_at_the_limit_and_never_follows_a_redirect(site):
    from webmcp_forge_scanner.robots import fetch_text
    site.files = {"/big.txt": ("text/plain", "x" * 5000), "/small.txt": ("text/plain", "ok")}
    assert fetch_text(site.url + "/small.txt", 100) == "ok"
    assert fetch_text(site.url + "/big.txt", 100) == ""
    assert fetch_text(site.url + "/to-product", 100_000) == ""   # a redirect, even on the same site
    assert fetch_text("http://[bad", 100) == ""


# --- a crawl (browser) ---------------------------------------------------------------------------

def _page(links):
    body = "".join(f'<a href="{href}">{href}</a> ' for href in links)
    return ("text/html; charset=utf-8",
            f'<!doctype html><html><head><meta charset="utf-8"><title>x</title></head><body>{body}</body></html>')


@pytest.mark.browser
def test_menu_pages_do_not_use_the_whole_budget_before_a_new_family(site):
    """#656: the menu pages (one family, depth 1) would fill max_pages; the event page (depth 2) and a page only a
    deeper page names first (/p/q/r, depth 3 from the event page, 2 from /b) are opened too."""
    site.files = {"/": _page(["/lobby", "/a", "/b", "/c", "/d"]), "/lobby": _page(["/events/1"]),
                  "/events/1": _page(["/p/q/r"]), "/b": _page(["/p/q/r"]),
                  **{p: _page(["/"]) for p in ("/a", "/c", "/d", "/p/q/r")}}   # an empty body is "not drawn"
    r = crawl(site.url + "/", CrawlOptions(max_pages=6, max_depth=2))
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/", "/lobby", "/a", "/events/1", "/b", "/p/q/r"]
    reasons = {n["target"].removeprefix(site.url): n["reason"] for n in r.not_explored}
    assert reasons == {"/c": "limit_max_pages", "/d": "limit_max_pages"}


@pytest.mark.browser
def test_a_deeper_page_that_lands_on_a_shallower_queued_one_takes_its_depth(site):
    """#656 Codex review: /events/1 (depth 2) is opened before /target (depth 1) and redirects to it; /target's
    link /x/y is at depth 2, in reach, not 3."""
    site.files = {"/": _page(["/lobby", "/a", "/target"]), "/lobby": _page(["/events/1"]),
                  "/events/1": ("redirect", "/target"), "/target": _page(["/x/y"]),
                  "/a": _page(["/"]), "/x/y": _page(["/"])}
    r = crawl(site.url + "/", CrawlOptions(max_pages=6, max_depth=2))
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/", "/lobby", "/a", "/target", "/x/y"]


@pytest.mark.browser
def test_a_crawl_opens_each_family_and_reads_the_sitemap(site):
    people = [f"/people/{n}" for n in "abcde"]
    site.files = {"/fam": _page(people + ["/topics/x", "/topics/y"]),
                  **{p: _page([]) for p in people + ["/topics/x", "/topics/y", "/hidden/one"]},
                  "/robots.txt": ("text/plain", f"User-agent: *\nSitemap: {site.url}/sm-index.xml\n"),
                  "/sm-index.xml": ("application/xml", f"<sitemapindex><sitemap><loc>{site.url}/sm-pages.xml"
                                                       "</loc></sitemap></sitemapindex>"),
                  "/sm-pages.xml": ("application/xml", f"<urlset><url><loc>{site.url}/hidden/one</loc></url>"
                                                       "<url><loc>http://other.test/x</loc></url></urlset>")}
    r = crawl(site.url + "/fam", CrawlOptions(max_pages=6, max_depth=2))
    opened = [p["url"].removeprefix(site.url) for p in r.pages]
    assert opened[0] == "/fam"
    assert set(opened) == {"/fam", "/hidden/one", "/people/a", "/people/b", "/topics/x", "/topics/y"}
    reasons = {n["target"].removeprefix(site.url): n["reason"] for n in r.not_explored}
    assert reasons["/people/c"] == "limit_max_pages" and reasons["http://other.test/x"] == "off_origin"
    assert ("GET", "/sitemap.xml") in {(m, p) for m, p, _ in site.hits}  # the default name is read too


@pytest.mark.browser
@pytest.mark.parametrize("max_pages", [2, 5])
def test_a_redirect_to_a_queued_page_keeps_the_page(site, max_pages):
    """#446: on Lakeside `/search/` was loaded, landed on `/search`, and was dropped because
    `/search` (the header link) was queued. Then the page limit cut `/search`, so it was never kept."""
    site.files = {"/r-start": _page(["/r-slash", "/r-other", "/r-target"]),
                  "/r-slash": ("redirect", "/r-target"),
                  "/r-other": _page([]), "/r-target": _page([])}
    r = crawl(site.url + "/r-start", CrawlOptions(max_pages=max_pages, max_depth=1))
    opened = [p["url"].removeprefix(site.url) for p in r.pages]
    assert opened[:2] == ["/r-start", "/r-target"]
    assert opened.count("/r-target") == 1   # it left the queue: never loaded a second time
    assert sum(path == "/r-target" for _, path, _ in site.hits) == 1
    assert not any(n["reason"] == "duplicate_route" for n in r.not_explored)


@pytest.mark.browser
def test_a_failed_read_after_a_redirect_leaves_the_queued_page(site, monkeypatch):
    """Codex review: the queued URL left the queue before the page was read, so a failed read lost it."""
    import webmcp_forge_scanner.crawl_loop as crawl_loop
    from playwright.sync_api import Error as PlaywrightError
    real, calls = crawl_loop.extract_page, []

    def fail_once(page, ids):
        calls.append(page.url)
        if len(calls) == 2:   # the read of /r-slash, which landed on /r-target
            raise PlaywrightError("Execution context was destroyed")
        return real(page, ids)

    monkeypatch.setattr(crawl_loop, "extract_page", fail_once)
    site.files = {"/r-start": _page(["/r-slash", "/r-target"]),
                  "/r-slash": ("redirect", "/r-target"), "/r-target": _page([])}
    r = crawl(site.url + "/r-start", CrawlOptions(max_pages=5, max_depth=1))
    assert calls[1].endswith("/r-target")
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/r-start", "/r-target"]


@pytest.mark.browser
def test_urls_of_a_route_the_limit_cut_are_listed_as_cut(site):
    """#447: on Lakeside every /my-area?category=... was `duplicate_route` of a URL that the
    page limit cut, so the route looked done. They are now `limit_max_pages` too."""
    site.files = {"/nb-start": _page(["/nb?c=1", "/nb?c=2", "/nb?c=3"]), "/nb": _page([])}
    r = crawl(site.url + "/nb-start", CrawlOptions(max_pages=1, max_depth=1))
    reasons = {n["target"].removeprefix(site.url): n for n in r.not_explored}
    assert reasons["/nb?c=1"]["reason"] == "limit_max_pages"
    for t in ("/nb?c=2", "/nb?c=3"):
        assert reasons[t]["reason"] == "limit_max_pages"
        assert reasons[t]["detail"] == f"same route as {site.url}/nb?c=1, which the page limit cut"


def _hits(site, prefix):
    return [p for _, p, _ in site.hits if p.startswith(prefix)]


@pytest.mark.browser
@pytest.mark.parametrize("route", ["/busy-always", "/rt"])   # always 429 (conftest); a 503 with no body: a load error
def test_a_route_whose_kept_url_fails_tries_the_next_url(site, route):
    """#605: on demostore the one kept /products/{id} URL answered 429 and the other product links
    were never tried, so no scan reached a product page."""
    site.files = {"/rt-start": _page([f"{route}/1", f"{route}/2", f"{route}/3"]),
                  "/rt/1": ("status", "503"), f"{route}/2": _page(["/rt-start"])}
    r = crawl(site.url + "/rt-start", CrawlOptions(max_pages=5, max_depth=1, page_delay_ms=0))
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/rt-start", f"{route}/2"]
    notes = {n["target"].removeprefix(site.url): n for n in r.not_explored}
    assert notes[f"{route}/1"]["reason"] == "error"
    assert f"{route}/2" not in notes   # opened: no longer "same route as .../1"
    assert notes[f"{route}/3"] == {"target": f"{site.url}{route}/3", "reason": "duplicate_route",
                                   "detail": f"same route as {site.url}{route}/2"}
    assert not _hits(site, f"{route}/3")


@pytest.mark.browser
def test_a_route_whose_urls_all_fail_stops_after_three_tries(site):
    site.files = {"/rt-start": _page([f"/busy-always/{n}" for n in range(1, 6)])}
    r = crawl(site.url + "/rt-start", CrawlOptions(max_pages=10, max_depth=1, page_delay_ms=0))
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/rt-start"]
    assert _hits(site, "/busy-always/") == [f"/busy-always/{n}" for n in (1, 1, 2, 2, 3, 3)]  # #275's retry each
    notes = {n["target"].removeprefix(site.url): n for n in r.not_explored}
    for n in (1, 2, 3):
        assert (notes[f"/busy-always/{n}"]["reason"], notes[f"/busy-always/{n}"]["detail"]) ==             ("error", "rate limited (HTTP 429)")
    for n in (4, 5):
        assert notes[f"/busy-always/{n}"]["detail"] == f"same route as {site.url}/busy-always/3"


@pytest.mark.browser
def test_a_redirect_to_a_failed_route_keeps_the_page(site):
    site.files = {"/rt-start": _page(["/busy-always/1", "/rt-go"]), "/rt-go": ("redirect", "/busy-always/7"),
                  "/busy-always/7": _page(["/rt-start"])}
    r = crawl(site.url + "/rt-start", CrawlOptions(max_pages=5, max_depth=1, page_delay_ms=0))
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/rt-start", "/busy-always/7"]


@pytest.mark.browser
def test_a_risky_next_url_passes_the_turn_on(site):
    """Codex review: a queued next URL that a later page shows as risky must not end the route's tries."""
    site.files = {"/rt-start": _page(["/busy-always/1", "/rt-bridge", "/busy-always/2", "/busy-always/3"]),
                  "/rt-bridge": ("text/html; charset=utf-8",
                                 '<!doctype html><html><body><a href="/busy-always/2">Delete account</a></body></html>'),
                  "/busy-always/3": _page(["/rt-start"])}
    r = crawl(site.url + "/rt-start", CrawlOptions(max_pages=5, max_depth=1, page_delay_ms=0))
    assert not _hits(site, "/busy-always/2")
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/rt-start", "/rt-bridge", "/busy-always/3"]


@pytest.mark.browser
def test_a_url_a_failed_load_redirected_to_is_not_tried_again(site):
    """Codex review: /1 redirects to /2 and /3 of the same route, which answer 429: they were then
    loaded once more (round 2: every hop, not only the last)."""
    site.files = {"/rt-start": _page([f"/busy-always/{n}" for n in (1, 2, 3, 4)]),
                  "/busy-always/1": ("redirect", "/busy-always/2"), "/busy-always/2": ("redirect", "/busy-always/3"),
                  "/busy-always/4": _page(["/rt-start"])}
    r = crawl(site.url + "/rt-start", CrawlOptions(max_pages=5, max_depth=1, page_delay_ms=0))
    assert _hits(site, "/busy-always/2") == ["/busy-always/2"] * 2   # #275's retry, never a third time
    assert _hits(site, "/busy-always/3") == ["/busy-always/3"] * 2
    assert not _hits(site, "/busy-always/4")   # 3 URLs of the route were tried: the limit
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/rt-start"]


@pytest.mark.browser
def test_the_next_url_of_a_failed_route_stays_inside_the_page_limit(site):
    site.files = {"/rt-start": _page(["/busy-always/1", "/busy-always/2", "/busy-always/3", "/rt-other"]),
                  "/busy-always/2": _page(["/rt-start"]), "/rt-other": _page(["/rt-start"])}
    r = crawl(site.url + "/rt-start", CrawlOptions(max_pages=2, max_depth=1, page_delay_ms=0))
    assert [p["url"].removeprefix(site.url) for p in r.pages] == ["/rt-start", "/rt-other"]
    assert not _hits(site, "/busy-always/2")
    notes = {n["target"].removeprefix(site.url): n for n in r.not_explored}
    assert notes["/busy-always/2"]["reason"] == "limit_max_pages"
    assert notes["/busy-always/3"] == {   # #447 still true
        "target": site.url + "/busy-always/3", "reason": "limit_max_pages",
        "detail": f"same route as {site.url}/busy-always/2, which the page limit cut"}


@pytest.mark.browser
def test_a_one_page_scan_reads_no_sitemap(site):
    site.files = {"/robots.txt": ("text/plain", f"Sitemap: {site.url}/sm.xml\n")}
    crawl(site.url + "/results", CrawlOptions(max_depth=0))
    assert not any(p in ("/sitemap.xml", "/sm.xml") for _, p, _ in site.hits)
    assert ("GET", "/robots.txt") in {(m, p) for m, p, _ in site.hits}   # #387: its rules apply to the start page too


def test_fetch_text_gives_up_on_a_server_that_sends_a_byte_at_a_time(monkeypatch):
    """Codex review round 2: read() waited to fill its buffer, so a slow server could hold the scan."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import webmcp_forge_scanner.robots as robots

    class Slow(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            try:
                for _ in range(1000):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.05)
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    monkeypatch.setattr(robots, "FETCH_TIMEOUT_S", 0.5)
    try:
        start = time.monotonic()
        assert robots.fetch_text(f"http://127.0.0.1:{server.server_address[1]}/s.xml", 100_000) == ""
        assert time.monotonic() - start < 3
    finally:
        server.shutdown()
        server.server_close()


def test_dry_auth_takes_the_log_in_and_sign_up_pages_first_at_any_depth():
    """#528: with --dry-auth, a queued page whose path says log in or sign up comes first, also from a deeper level."""
    queue = deque([("https://x.test/events", 1), ("https://x.test/about", 1), ("https://x.test/sign-in", 1),
                   ("https://x.test/news", 1), ("https://x.test/x/sign-up", 2), ("https://x.test/x/register", 3)])
    taken = [next_by_family(queue, [], auth_first=True)[0] for _ in range(4)]
    assert taken == ["https://x.test/sign-in", "https://x.test/x/sign-up", "https://x.test/x/register", "https://x.test/events"]


def test_without_dry_auth_the_order_does_not_change():
    queue = deque([("https://x.test/events", 1), ("https://x.test/sign-in", 1), ("https://x.test/sign-up", 2)])
    assert [next_by_family(queue, [])[0] for _ in range(3)] == ["https://x.test/events", "https://x.test/sign-in",
                                                                  "https://x.test/sign-up"]


def test_the_fallback_takes_the_smallest_depth_also_when_the_queue_is_not_sorted():
    """#528 Codex review: auth pages opened early put deeper pages in the queue before shallower ones."""
    queue = deque([("https://x.test/p/a/b", 3), ("https://x.test/q/c", 2)])
    opened = ["https://x.test/p/a/x", "https://x.test/p/a/y", "https://x.test/q/x", "https://x.test/q/y"]
    assert next_by_family(queue, opened) == ("https://x.test/q/c", 2)


# --- sibling pages with one shape become one route (#593, no browser) ----------------------------

from webmcp_forge_scanner.families import FAMILY_SAME, Families, page_shape  # noqa: E402


def _opened(path, forms=(), requests=(), route=None):
    """A page record as the scanner writes it, with its forms and requests: (method, action, field names) and
    (method, url[, trigger]); a request without a trigger came with the page load."""
    url = "https://x.test" + path
    page = {"id": path, "url": url, "route_template": route or path,
            "form_ids": [f"{path}#f{i}" for i in range(len(forms))], "request_ids": [f"{path}#r{i}" for i in range(len(requests))]}
    form_recs = {f"{path}#f{i}": {"method": m, "action": a and "https://x.test" + a, "fields": [{"name": n} for n in names]}
                 for i, (m, a, names) in enumerate(forms)}
    request_recs = {f"{path}#r{i}": {"method": r[0], "url": r[1] if "://" in r[1] else "https://x.test" + r[1],
                                     "triggered_by": r[2] if len(r) > 2 else f"page_load:{path}"} for i, r in enumerate(requests)}
    return page, form_recs, request_recs


def _collection(handle, filters=("filter.brand",), extra=(), assets=False):
    return _opened(f"/collections/{handle}",
                   forms=[("get", "/search", ["q"]), (None, f"/collections/{handle}", [*filters, "sort_by"])],
                   requests=[("GET", f"/collections/{handle}?section_id=grid&sort_by=price"),
                             ("GET", f"/search.js?q=handle:{handle}"), *([("GET", "/assets/he.json")] if assets else []),
                             *extra])


def _feed(families, *opened):
    """Add pages one by one as the crawl opens them; return what each add gave."""
    pages, forms, requests, got = [], {}, {}, []
    for page, f, r in opened:
        pages.append(page)
        forms.update(f)
        requests.update(r)
        got.append([p["id"] for p in families.add(page, pages, forms, requests)])
    return pages, got


def test_three_collections_with_one_shape_are_one_route():
    families = Families()
    # each collection has its own filters (field names), and only the first loads the /assets/ file (kept once a scan)
    pages, got = _feed(families, _collection("garden-lamps", ("filter.brand", "filter.price"), assets=True), _collection("routers", ("filter.size",)),
                       _opened("/about"), _collection("laptops"))
    assert FAMILY_SAME == 3 and got == [[], [], [], ["/collections/garden-lamps", "/collections/routers", "/collections/laptops"]]
    # the pages keep their own route: one family for a tool is the drafter's decision, with its own proof
    assert [p["route_template"] for p in pages] == [p["id"] for p in pages]
    assert families.route_of("https://x.test/collections/mice") == "/collections/{handle}"
    assert families.route_of("https://x.test/collections/mice?page=2") == "/collections/{handle}"
    for other in ("https://x.test/collections/12345", "https://x.test/collections/mice/products",
                  "https://y.test/collections/mice", "https://x.test/products/mice"):
        assert families.route_of(other) is None


def test_a_sibling_with_another_shape_keeps_every_route():
    families = Families()
    pages, got = _feed(families, _collection("a"), _collection("b", extra=[("POST", "/cart/add")]), _collection("c"),
                       _collection("d"))
    assert got == [[], [], [], []]                         # decided on the first three, and not again on a fourth
    assert [p["route_template"] for p in pages] == ["/collections/a", "/collections/b", "/collections/c", "/collections/d"]
    assert families.route_of("https://x.test/collections/e") is None


def test_no_family_under_a_language_code_or_the_first_segment_or_an_id():
    for paths in (["/en/about", "/en/contact", "/en/jobs"], ["/about", "/contact", "/jobs"]):
        families = Families()
        _, got = _feed(families, *(_opened(p) for p in paths))
        assert got == [[], [], []]
    families = Families()
    _, got = _feed(families, *(_opened(f"/items/{n}", route="/items/{id}") for n in (1, 2, 3)))
    assert got == [[], [], []]                            # an id is one route already


def test_an_assets_file_of_another_host_counts():
    """#593 Codex review: only the page load's /assets/*.json of the site itself is left out of the shape."""
    families = Families()
    _, got = _feed(families, _collection("a", extra=[("GET", "https://cdn.test/assets/he.json")]), _collection("b"),
                   _collection("c"))
    assert got == [[], [], []]


def test_a_click_or_a_submit_on_the_first_sibling_only_does_not_count():
    """#600: the scan clicks a header button and sends a header form once, so only the first sibling has their
    requests. Only the page load's requests are the shape."""
    families = Families()
    first = _collection("a", extra=[("GET", "/api/menu", "action:a1"), ("POST", "/api/search", "form:f1")])
    _, got = _feed(families, first, _collection("b"), _collection("c"))
    assert got == [[], [], ["/collections/a", "/collections/b", "/collections/c"]]


def test_an_encoded_segment_is_read_decoded():
    """#593 Codex review: /%65n/ is /en/, and /c/j, /c/%6a, /c/%6A are one handle, not three siblings."""
    families = Families()
    _, got = _feed(families, *(_opened(f"/%65n/{n}", forms=[("get", f"/%65n/{n}", ["q"])]) for n in ("about", "contact", "jobs")))
    assert got == [[], [], []]
    _, got = _feed(families, *(_opened(f"/c/{n}", forms=[("get", f"/c/{n}", ["q"])]) for n in ("j", "%6a", "%6A")))
    assert got == [[], [], []]


def test_pages_with_only_the_sites_own_forms_are_not_a_family():
    """Golden run (#593): /lab/hash, /lab/archive, ... and /menu/c/pizza, ... had only the newsletter form, so one shape,
    and 20 different pages were not opened. The handle must be in the shape."""
    families = Families()
    _, got = _feed(families, *(_opened(f"/lab/{n}", forms=[("post", "/newsletter", ["email"])]) for n in ("hash", "archive", "live")))
    assert got == [[], [], []] and families.route_of("https://x.test/lab/buttons") is None
    families = Families()       # round 3 review: a loose script form (no action) on each page is no handle either
    _, got = _feed(families, *(_opened(f"/lab/{n}", forms=[(None, None, ["q"])]) for n in ("hash", "archive", "live")))
    assert got == [[], [], []]


def test_the_handle_counts_only_as_a_whole_path_segment():
    page, forms, requests = _collection("chairs", extra=[("GET", "/collections/chairs/products.json"), ("GET", "/x?c=chairs")])
    sends, calls = page_shape(page, forms, requests, "chairs")
    assert ("GET", "x.test", "/collections/{handle}/products.json", ()) in calls
    assert ("GET", "x.test", "/x", ("c",)) in calls       # a query value is left out
    assert ("get", "x.test", "/collections/{handle}", ()) in sends    # a form with no method sends a GET


@pytest.mark.browser
def test_a_crawl_opens_three_siblings_of_one_shape_and_spends_the_rest_deeper(site):
    """#593: on demostore.example.com 44 collections used the page budget, and no product page was reached."""
    handles = ["chairs", "routers", "laptops", "mice", "desks", "lamps"]
    def collection(h):              # like a Shopify collection: a sort form that sends to the page's own handle
        kind, html = _page(["/item/1"])
        return kind, html.replace("</body>", f'<form action="/c/{h}"><select name="sort_by"><option>price</option>'
                                             "</select><button>Sort</button></form></body>")
    site.files = {"/shop": _page([f"/c/{h}" for h in handles] + ["/about", "/go"]),
                  **{f"/c/{h}": collection(h) for h in handles + ["hidden"]},
                  "/go": ("redirect", "/c/hidden"),      # a sibling no link names: the redirect is checked too
                  "/about": _page([]), "/item/1": _page([])}
    # 7: since #656 /item/1 (a new family, depth 2) comes before /go (a third one-segment page)
    r = crawl(site.url + "/shop", CrawlOptions(max_pages=7, max_depth=2))
    opened = {p["url"].removeprefix(site.url): p["route_template"] for p in r.pages}
    assert opened == {"/shop": "/shop", "/about": "/about", "/item/1": "/item/{id}",
                      "/c/chairs": "/c/chairs", "/c/routers": "/c/routers", "/c/laptops": "/c/laptops"}
    reasons = {n["target"].removeprefix(site.url): n for n in r.not_explored}
    for h in ("mice", "desks", "lamps"):
        assert reasons[f"/c/{h}"]["reason"] == "duplicate_route"
        assert reasons[f"/c/{h}"]["detail"] == "same route as /c/{handle} (3 of its pages had the same forms and requests)"
    assert reasons["/go"]["reason"] == "duplicate_route"
    assert reasons["/go"]["detail"] == f"redirected to {site.url}/c/hidden (same route as /c/{{handle}})"


@pytest.mark.browser
def test_a_crawl_that_starts_on_a_sibling_still_finds_the_family(site):
    """#600: the scan clicks the header button once, on the first page only. Its request made the first
    sibling's shape differ, so every sibling was opened."""
    handles = ["chairs", "routers", "laptops", "mice", "desks", "lamps"]
    def collection(h):
        kind, html = _page([f"/c/{o}" for o in handles if o != h] + ["/item/1"])
        header = '<header><button type="button" onclick="fetch(\'/api/menu\')">Menu</button></header>'
        return kind, html.replace("<body>", "<body>" + header).replace(
            "</body>", f'<form action="/c/{h}"><select name="sort_by"><option>price</option></select>'
                       "<button>Sort</button></form></body>")
    site.files = {**{f"/c/{h}": collection(h) for h in handles}, "/item/1": _page([]),
                  "/api/menu": ("application/json", "{}")}
    # with mutations allowed, as demostore's run 1: the Menu button is clicked (safe mode does not click it)
    r = crawl(site.url + "/c/chairs", CrawlOptions(max_pages=6, max_depth=2, allow_mutations=True))
    opened = {p["url"].removeprefix(site.url).split("?")[0] for p in r.pages}
    assert {"/c/chairs", "/c/routers", "/c/laptops"} <= opened
    path = {q["id"]: q["url"].removeprefix(site.url).split("?")[0] for q in r.requests}
    menu = ["/api/menu" in {path[i] for i in p["request_ids"]} for p in r.pages]
    assert menu[0] and not any(menu[1:])                                         # clicked on the first page only
    reasons = {n["target"].removeprefix(site.url): n["reason"] for n in r.not_explored}
    assert [reasons.get(f"/c/{h}") for h in ("mice", "desks", "lamps")] == ["duplicate_route"] * 3


def test_deep_pages_of_one_section_are_one_family_and_families_take_turns():
    """A chain-store site run: 13 news pages (/article/a/b/c/, /article/d/e/f/g/) went before the contact page /contact/,
    and the 50-page budget ran out first. Deep pages under one first segment are one family now, and when every
    family has its pages, the family with the fewest opened pages goes next."""
    arts = [f"https://x.test/article/n{i}/{'x/' * (i % 3)}p{i}/" for i in range(5)]
    queue = deque([(u, 1) for u in arts] + [("https://x.test/contact/", 1)])
    opened = ["https://x.test/", "https://x.test/sales/", "https://x.test/happy/"]
    for _ in range(4):
        opened.append(next_by_family(queue, opened)[0])
    assert opened[3:5] == arts[:2] and "https://x.test/contact/" in opened[5:7]


def test_a_language_code_first_does_not_join_two_sections():
    """Codex review: /en/news/a and /en/contact/locations are two sections, so the contact page is not starved."""
    queue = deque([("https://x.test/en/news/c/", 1), ("https://x.test/en/contact/locations/", 1)])
    opened = ["https://x.test/en/news/a/", "https://x.test/en/news/b/"]
    assert next_by_family(queue, opened)[0] == "https://x.test/en/contact/locations/"
