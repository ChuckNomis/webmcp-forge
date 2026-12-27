"""#327: a read may reach a sister host of the scanned site (same registrable domain, by the public
suffix list); writes and page loads there stay refused, and an API call refused for going to another
site is kept for the report. The guard is driven with stand-in requests (no browser): this machine
cannot give two local host names to both Chromium and Playwright's own fetch."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from webmcp_forge_scanner.crawler import CrawlOptions, _Crawler, _OriginGuard, same_site

START = "https://www.lakeside.example.com/"
API = "https://api2.lakeside.example.com/api/common/locale"


@pytest.mark.parametrize("url, start, want", [
    (API, START, True),
    ("https://API2.Lakeside.example.com:443/x", START, True),
    (START, START, True),
    ("https://www.town-b.gov.uk/", "https://www.town-a.gov.uk/", False),  # another town under the same suffix
    ("https://gov.uk/", "https://www.town-a.gov.uk/", False),  # the public suffix itself
    ("http://api2.lakeside.example.com/", START, False),         # another scheme
    ("https://b.github.io/", "https://a.github.io/", False),   # the private part of the list counts too
    ("http://localhost:8092/", "http://localhost:8090/", False),
    ("http://10.0.0.1/", "http://127.0.0.1/", False),          # IP addresses: never by suffix
    ("http://10.0.0.1./", "http://127.0.0.1./", False),        # an IP address with the DNS trailing dot
])
def test_same_site(url, start, want):
    assert same_site(url, start) is want


class _Req:
    def __init__(self, url, method="GET", navigation=False, framed=False, rtype="fetch"):
        self.url, self.method, self.resource_type = url, method, rtype
        self.headers, self.post_data = {}, None
        self._navigation = navigation
        self.frame = SimpleNamespace(parent_frame=object() if framed else None)

    def is_navigation_request(self):
        return self._navigation

    def header_value(self, name):
        return None


class _Route:
    def __init__(self, request, status=200, location=None):
        self.request, self.fetched, self.outcome = request, False, None
        self._answer = SimpleNamespace(status=status, headers={"location": location} if location else {})

    def fetch(self, max_redirects=0):
        self.fetched = True
        return self._answer

    def fulfill(self, status=None, body=None, response=None, **_):
        self.outcome = "answered" if response is not None else f"cancelled {status}"

    def abort(self):
        self.outcome = "aborted"


def _guard(allow_mutations=False, never_touch=(), hops=None):
    """`hops`: url -> (status, location) answers for the redirect hops the guard fetches itself."""
    def get(url, max_redirects=0):
        status, location = (hops or {})[url]
        return SimpleNamespace(status=status, headers={"location": location} if location else {})

    context = SimpleNamespace(request=SimpleNamespace(get=get))
    return _OriginGuard(context, ("https", "www.lakeside.example.com"), allow_mutations, never_touch)


def _send(guard, request, **answer):
    route = _Route(request, **answer)
    guard.http(route)
    return route


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_a_read_reaches_a_sister_host(method):
    route = _send(_guard(), _Req(API, method))
    assert route.fetched and route.outcome == "answered"


@pytest.mark.parametrize("allow", [False, True])
def test_a_write_to_a_sister_host_is_refused_even_with_allow_mutations(allow):
    route = _send(_guard(allow), _Req(API, "POST"))
    assert not route.fetched and route.outcome == "aborted"


def test_a_page_load_on_a_sister_host_is_refused():
    guard = _guard()
    top = _send(guard, _Req("https://api2.lakeside.example.com/", navigation=True))
    framed = _send(guard, _Req("https://api2.lakeside.example.com/embed", navigation=True, framed=True))
    assert not top.fetched and top.outcome == "cancelled 204"
    assert guard.blocked == ["https://api2.lakeside.example.com/"]
    assert not framed.fetched and framed.outcome == "aborted"


def test_the_other_rules_still_apply_on_a_sister_host():
    route = _send(_guard(never_touch=("/admin",)), _Req("https://api2.lakeside.example.com/admin/users"))
    assert not route.fetched and route.outcome == "aborted"


def test_a_sister_read_that_redirects_off_the_site_is_refused():
    route = _send(_guard(), _Req(API), status=302, location="https://tracker.example/x")
    assert route.outcome == "aborted"


def test_a_redirect_to_a_sister_host_is_followed():
    guard = _guard(hops={"https://api2.lakeside.example.com/api/next": (200, None)})
    route = _send(guard, _Req(START + "api/start"), status=302, location="https://api2.lakeside.example.com/api/next")
    assert route.outcome == "answered"


def test_a_refusal_after_the_first_redirect_hop_is_kept_for_the_report():
    guard = _guard(hops={"https://api2.lakeside.example.com/api/next": (302, "https://third.example/api/final")})
    route = _send(guard, _Req(START + "api/start"), status=302, location="https://api2.lakeside.example.com/api/next")
    assert route.outcome == "aborted"
    assert guard.refused_calls == [("GET", "https://third.example/api/final")]


def test_a_later_hop_refusal_counts_in_a_dry_run_but_a_never_touch_stop_is_no_off_origin():
    hops = {"https://api2.lakeside.example.com/api/next": (302, "https://third.example/api/final"),
            "https://api2.lakeside.example.com/admin/x": (200, None)}
    guard = _guard(never_touch=("/admin",), hops=hops)
    guard.dry_run = True
    _send(guard, _Req(START + "api/start"), status=302, location="https://api2.lakeside.example.com/api/next")
    assert guard.refused_off_origin == 1  # a dry probe knows the page tried to leave the site
    _send(guard, _Req(START + "api/go"), status=302, location="https://api2.lakeside.example.com/admin/x")
    assert guard.refused_off_origin == 1 and len(guard.refused_calls) == 1  # never_touch: not off_origin
    assert guard.touch_blocked == ["https://api2.lakeside.example.com/admin/x"]


def test_an_api_call_to_another_site_is_refused_and_kept_for_the_report():
    guard = _guard()
    route = _send(guard, _Req("https://www.riverton.example.org/api/x?token=s3cret"))
    assert not route.fetched and route.outcome == "aborted"
    assert [(m, u.split("?")[0]) for m, u in guard.refused_calls] == [("GET", "https://www.riverton.example.org/api/x")]
    assert "s3cret" not in str(guard.refused_calls)


def test_only_api_calls_are_kept_for_the_report():
    guard = _guard()
    _send(guard, _Req("https://cdn.example/logo.png", rtype="image"))
    _send(guard, _Req("https://www.google-analytics.com/g/collect"))      # analytics noise
    _send(guard, _Req("https://other.example/", navigation=True))          # a page load: in `blocked`
    assert guard.refused_calls == []


class _Page:
    def on(self, event, handler):
        pass

    def wait_for_timeout(self, ms):
        pass


def _crawler():
    return _Crawler(_Page(), START, CrawlOptions(), _guard())


def test_each_refused_endpoint_is_reported_once_and_says_why():
    crawler = _crawler()
    crawler.guard.refused_calls += [("GET", "https://www.riverton.example.org/api/x?page=1"),
                                    ("GET", "https://www.riverton.example.org/api/x?page=2"),  # same endpoint
                                    ("POST", "https://api2.lakeside.example.com/api/save")]
    crawler.report_unrecorded()
    assert crawler.result.not_explored == [
        {"target": "https://www.riverton.example.org/api/x?page=1", "reason": "off_origin",
         "detail": "the scanner refused GET /api/x: it goes to another site; not recorded"},
        {"target": "https://api2.lakeside.example.com/api/save", "reason": "off_origin",
         "detail": "the scanner refused POST /api/save: only reads may reach another host of this site; not recorded"},
    ]
    assert crawler.guard.refused_calls == []


def test_a_refused_call_still_waiting_is_not_called_unanswered(monkeypatch):
    # Lakeside: the page asked again and again, so a refused copy was always waiting when the
    # scanner stopped waiting, and it was reported as "had no answer after 5000 ms".
    crawler = _crawler()
    monkeypatch.setattr(crawler.recorder, "has_abandoned", lambda: True)
    monkeypatch.setattr(crawler.recorder, "wait_idle", lambda timeout_ms: [
        "GET https://www.riverton.example.org/api/x", "GET https://api2.lakeside.example.com/api/slow"])
    crawler.settle()
    assert [n["target"] for n in crawler.result.not_explored] == ["https://api2.lakeside.example.com/api/slow"]


def test_one_path_on_two_hosts_gets_two_notes(monkeypatch):
    crawler = _crawler()
    slow = ["GET https://www.lakeside.example.com/api/slow", "GET https://api2.lakeside.example.com/api/slow"]
    monkeypatch.setattr(crawler.recorder, "has_abandoned", lambda: True)
    monkeypatch.setattr(crawler.recorder, "wait_idle", lambda timeout_ms: slow)
    crawler.settle()
    crawler.recorder._failures += [("GET", "https://www.lakeside.example.com/api/deep", "RecursionError"),
                                   ("GET", "https://api2.lakeside.example.com/api/deep", "RecursionError")]
    crawler.report_unrecorded()
    assert len(crawler.result.not_explored) == 4
