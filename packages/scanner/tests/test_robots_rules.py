"""#387: the scanner obeys the `User-agent: *` rules of robots.txt (RFC 9309)."""
from __future__ import annotations

import time

import pytest

from webmcp_forge_scanner.cli import main
from webmcp_forge_scanner.crawler import CrawlOptions, crawl
from webmcp_forge_scanner.robots import fetch_robots, robots_allows, robots_rules

SPRINGFIELD = "User-agent: *\nAllow: /\nDisallow: */search-results\nDisallow: */maintenance\n\nSitemap: https://x/sitemap.xml\n"
HOMESTORE = "User-agent: Googlebot\nDisallow: /cart\nDisallow: */search\n\nUser-agent: Googlebot-image\nDisallow:\n"


@pytest.mark.parametrize("path, allowed", [
    ("/he/search-results?q=x", False),   # the longer rule wins over Allow: / (not the first one)
    ("/search-results", False),
    ("/he/maintenance", False),
    ("/he/search", True),
    ("/", True),
    ("/he/events", True),
])
def test_springfield(path, allowed):
    assert robots_allows(robots_rules(SPRINGFIELD), path) is allowed


def test_only_the_star_group_counts():
    assert robots_rules(HOMESTORE) == []          # rules for Googlebot only: none for us
    assert robots_allows(robots_rules(HOMESTORE), "/cart")


def test_no_file_and_an_empty_disallow_allow_everything():
    assert robots_rules("") == []
    assert robots_rules("User-agent: *\nDisallow:\n") == []
    assert robots_allows([], "/anything")


def test_dollar_star_ties_and_groups():
    text = ("User-agent: Googlebot\nUser-agent: *\nDisallow: /*.pdf$\nDisallow: /shop\nAllow: /shop\n"
            "Disallow: /private  # a comment\n\nuser-agent: Bingbot\nDisallow: /\n")
    rules = robots_rules(text)
    assert not robots_allows(rules, "/files/a.pdf")
    assert robots_allows(rules, "/files/a.pdf?x=1")   # $ ends the pattern
    assert robots_allows(rules, "/shop/x")            # a tie of the same length: Allow wins
    assert not robots_allows(rules, "/private/a")     # the comment is not part of the path
    assert robots_allows(rules, "/elsewhere")         # the Bingbot group is not ours


# --- Codex review round 1 ------------------------------------------------------------------------

def test_a_bom_and_crlf_are_read():
    assert not robots_allows(robots_rules("﻿User-agent: *\r\nDisallow: /secret\r\n"), "/secret/a")


def test_a_hostile_pattern_cannot_hang_the_scan():
    began = time.monotonic()
    assert robots_allows([(False, "/" + "*a" * 30 + "b$")], "/" + "a" * 60)   # a regex backtracks for hours
    assert time.monotonic() - began < 1


@pytest.mark.parametrize("pattern, path, refused", [
    ("/a.b", "/a.b/x", True), ("/a.b", "/axb", False),        # no regex characters
    ("/x$y", "/x$y/z", True),                                  # a $ inside is a letter
    ("/*/private", "/a/b/private", True), ("/*.pdf$", "/a.pdf.html", False), ("/*.pdf$", "/a.pdf", True),
    ("*", "/anything", True), ("/p*q*r", "/pxqyr", True), ("/p*q*r", "/pxryq", False),
])
def test_wildcards(pattern, path, refused):
    assert robots_allows([(False, pattern)], path) is not refused


# --- #409: both sides %-encoded the same way (RFC 9309 2.2.2) -------------------------------------

@pytest.mark.parametrize("pattern, path, refused", [
    ("/search", "/%73earch", True), ("/%73ecret", "/secret/a", True),     # an unreserved letter is decoded
    ("/a-b_c.d~e", "/%61%2D%62%5F%63%2E%64%7E%65", True),
    ("/caf%c3%a9", "/caf%C3%A9", True), ("/café", "/caf%C3%A9", True),   # hex case; a raw letter is encoded
    ("/caf%C3%A9", "/café", True), ("/אירועים", "/%D7%90%D7%99%D7%A8%D7%95%D7%A2%D7%99%D7%9D/x", True),
    ("/a%2Fb", "/a/b", False), ("/a%2fb", "/a%2Fb", True),               # a reserved character stays encoded
    ("/x%2A", "/xyz", False), ("/x%2A", "/x%2a", True),                  # %2A is not a wildcard
    ("/p%24", "/p", False), ("/100%", "/100%/x", True),                  # nor %24 an end; a lone % stays
    ("/%G1", "/%G1x", True), ("/%25", "/%x", False), ("/%2573", "/s", False),   # bad hex; %25 decoded once
    ("/v1", "/v%31", True), ("/a?q=%7Ex", "/a?q=~x", True), ("/*/%73ecret$", "/x/secret", True),
    ("/\ud800", "/%ED%A0%80", True),                                     # a lone surrogate does not raise
])
def test_percent_encoding(pattern, path, refused):
    assert robots_allows([(False, pattern)], path) is not refused


def test_an_encoded_rule_competes_by_its_encoded_length():
    assert robots_allows([(False, "/secret"), (True, "/%73ecret/public")], "/secret/public/x")


def test_fetch_robots_tells_a_missing_file_from_one_that_cannot_be_read(site):
    site.files = {"/r200": ("text/plain", "User-agent: *\nDisallow: /\n" + "#" * 500),
                  "/r404": ("status", "404"), "/r503": ("status", "503"), "/r302": ("redirect", "/r200")}
    assert robots_rules(fetch_robots(site.url + "/r200", 30)) == [(False, "/")]   # too big: cut at the limit
    assert fetch_robots(site.url + "/r404", 100) == ""     # none: no rules
    assert fetch_robots(site.url + "/r302", 100) == ""     # a redirect is not followed: no rules
    assert fetch_robots(site.url + "/r503", 100) is None   # cannot be read: every page refused (RFC 9309)
    assert fetch_robots("http://127.0.0.1:9/robots.txt", 100) is None


def _raw_server(answer):
    """A one-route server whose GET runs `answer(handler)` (Codex round 2)."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            answer(self)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}/robots.txt"


def test_a_robots_file_cut_off_or_too_slow_cannot_be_read(monkeypatch):
    def cut(h):   # says 200 bytes, sends 23, closes: the Disallow lines never came
        h.send_response(200)
        h.send_header("Content-Length", "200")
        h.end_headers()
        h.wfile.write(b"User-agent: *\nAllow: /\n")

    def slow(h):  # sends the whole file, then holds the connection past the time limit
        h.send_response(200)
        h.end_headers()
        h.wfile.write(b"User-agent: *\nAllow: /\n")
        h.wfile.flush()
        time.sleep(1)

    import webmcp_forge_scanner.robots as robots
    monkeypatch.setattr(robots, "FETCH_TIMEOUT_S", 0.5)
    for answer in (cut, slow):
        srv, url = _raw_server(answer)
        try:
            assert fetch_robots(url, 1000) is None, answer.__name__
        finally:
            srv.shutdown()
            srv.server_close()


def test_the_cli_checks_the_start_and_login_pages_before_any_request(site, tmp_path, capsys, monkeypatch):
    site.files = {"/robots.txt": ("text/plain", "User-agent: *\nDisallow: /fam\n")}
    assert main([site.url + "/fam", "--site-id", "a", "--out", str(tmp_path)]) == 2
    assert "robots.txt" in capsys.readouterr().err
    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", "pw")
    assert main([site.url + "/open", "--site-id", "a", "--login-url", "/fam/login", "--login-user", "u",
                 "--out", str(tmp_path)]) == 2
    assert "robots.txt" in capsys.readouterr().err
    assert not [p for m, p, _ in site.hits if p.startswith(("/fam", "/open"))]   # nothing but robots.txt
    site.files = {"/robots.txt": ("status", "503")}
    assert main([site.url + "/open", "--site-id", "a", "--out", str(tmp_path)]) == 3
    assert "could not be read" in capsys.readouterr().err


def _page(links):
    body = "".join(f'<a href="{href}">{href}</a> ' for href in links)
    return ("text/html; charset=utf-8",
            f'<!doctype html><html><head><meta charset="utf-8"><title>x</title></head><body>{body}</body></html>')


def _robots_site(site, start_disallowed=False):
    site.files = {"/fam": _page(["/secret/a", "/open"]), "/open": _page([]), "/secret/a": _page([]),
                  "/robots.txt": ("text/plain", "User-agent: *\nDisallow: /secret\n"
                                                + ("Disallow: /fam\n" if start_disallowed else ""))}


@pytest.mark.browser
def test_a_page_robots_refuses_is_never_requested(site):
    _robots_site(site)
    r = crawl(site.url + "/fam", CrawlOptions(max_pages=5, max_depth=2))
    assert {p["url"].removeprefix(site.url) for p in r.pages} == {"/fam", "/open"}
    assert {n["target"].removeprefix(site.url): n["reason"] for n in r.not_explored}["/secret/a"] == "robots_disallow"
    assert ("GET", "/secret/a") not in {(m, p) for m, p, _ in site.hits}


@pytest.mark.browser
def test_the_start_page_obeys_robots_too_unless_ignored(site):
    _robots_site(site, start_disallowed=True)
    r = crawl(site.url + "/fam", CrawlOptions(max_pages=5, max_depth=2))
    assert r.pages == [] and ("GET", "/fam") not in {(m, p) for m, p, _ in site.hits}
    assert r.not_explored[0]["reason"] == "robots_disallow"
    r = crawl(site.url + "/fam", CrawlOptions(max_pages=5, max_depth=2, ignore_robots=True))
    assert {p["url"].removeprefix(site.url) for p in r.pages} == {"/fam", "/open", "/secret/a"}


@pytest.mark.browser
def test_a_redirect_to_a_refused_page_is_not_followed(site):
    """Codex review round 1: the crawler's own page load followed a redirect without the check."""
    _robots_site(site)
    site.files["/fam"] = _page(["/go"])
    site.files["/go"] = ("redirect", "/secret/a")
    r = crawl(site.url + "/fam", CrawlOptions(max_pages=5, max_depth=2))
    assert ("GET", "/secret/a") not in {(m, p) for m, p, _ in site.hits}
    assert {n["target"].removeprefix(site.url): n["reason"] for n in r.not_explored}["/secret/a"] == "robots_disallow"


@pytest.mark.browser
def test_a_robots_file_that_cannot_be_read_refuses_every_page(site):
    _robots_site(site)
    site.files["/robots.txt"] = ("status", "503")
    r = crawl(site.url + "/fam", CrawlOptions(max_pages=5, max_depth=2))
    assert r.pages == [] and ("GET", "/fam") not in {(m, p) for m, p, _ in site.hits}
    assert r.not_explored[0]["reason"] == "robots_disallow" and "could not be read" in r.not_explored[0]["detail"]


def test_ignore_robots_needs_a_permission_file(tmp_path, capsys):
    # localhost needs no permission file, but --ignore-robots does: the owner's sign-off
    assert main(["http://127.0.0.1:9", "--site-id", "a", "--ignore-robots", "--out", str(tmp_path)]) == 2
    assert "--ignore-robots needs --permission" in capsys.readouterr().err
    assert main(["--rescan", str(tmp_path / "x.json"), "--ignore-robots"]) == 2
    assert "--ignore-robots goes with a normal scan" in capsys.readouterr().err


_TEXT = "<p>" + "A page with enough words that the scan reads it at once. " * 3 + "</p>"


def _refused(r, site, path):
    return [n for n in r.not_explored if n["target"].removeprefix(site.url).startswith(path)
            and n["reason"] == "robots_disallow"]


@pytest.mark.browser
def test_a_click_or_a_frame_that_opens_a_refused_page_is_refused(site):
    """#405: the browser opens a page by itself (a button that navigates, a frame): the guard checks it."""
    _robots_site(site)
    site.files["/fam"] = ("text/html; charset=utf-8", '<!doctype html><title>x</title>'
                          + _TEXT + '<button type="button" role="tab" onclick="location.href=\'/secret/a\'">Open</button>'
                          '<iframe src="/secret/frame"></iframe>')
    r = crawl(site.url + "/fam", CrawlOptions(max_pages=5, max_depth=2))
    assert not [p for _, p, _ in site.hits if p.startswith("/secret")]
    assert _refused(r, site, "/secret/a") and _refused(r, site, "/secret/frame")


@pytest.mark.browser
def test_a_get_form_that_sends_to_a_refused_page_is_refused(site):
    _robots_site(site)
    site.files["/fam"] = ("text/html; charset=utf-8", '<!doctype html><title>x</title>'
                          + _TEXT + '<form action="/secret/search" method="get"><label>Word <input name="q"></label>'
                          '<button type="submit">Search</button></form>')
    r = crawl(site.url + "/fam", CrawlOptions(max_pages=5, max_depth=2))
    assert not [p for _, p, _ in site.hits if p.startswith("/secret")]
    assert _refused(r, site, "/secret/search")


def test_a_dry_run_keeps_a_frame_redirect_that_robots_also_refuses():
    """Codex review of #405: the dry run's record of a frame's redirect hop comes before the robots refusal."""
    from webmcp_forge_scanner.guard import _OriginGuard

    class FrameLoad:   # a frame's page load, as Playwright shows it
        method = "GET"

        def is_navigation_request(self):
            return True

    guard = _OriginGuard(None, ("https", "x.test"), False)
    guard.robots_txt = "User-agent: *\nDisallow: /cart\n"   # set, so never fetched
    guard.dry_run = True
    assert guard._follow(FrameLoad(), 302, "https://x.test/cart/delete") is None
    assert guard.dry_runs and not guard.robots_refused
    guard.dry_run = False
    assert guard._follow(FrameLoad(), 302, "https://x.test/cart/view") is None
    assert guard.robots_refused == ["https://x.test/cart/view"]
