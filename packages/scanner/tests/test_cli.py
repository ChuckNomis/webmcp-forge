import json

import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_scanner.cli import _reachable, _safe_target, main
from webmcp_forge_scanner.crawler import CrawlOptions, CrawlResult
from webmcp_forge_scanner.sitemap import build_site_map, write_site_map
from datetime import datetime, timezone


def test_merge_summary_names_the_routes_that_swallowed_most_urls():
    from webmcp_forge_scanner.cli import merge_summary
    dup = lambda t, d: {"target": t, "reason": "duplicate_route", "detail": d}
    entries = [dup(f"http://h/{n}-x.html", "same route as http://h/3-clothes") for n in range(3)]
    entries += [dup("http://h/old", "redirected to http://h/cart?x=1"),
                {"target": "http://h/y", "reason": "off_origin"}]
    assert merge_summary(entries) == "merged 4 URLs into existing routes (top: /3-clothes x3, /cart x1)"
    assert merge_summary([{"target": "a1", "reason": "irreversible"}]) is None
    family = "same route as /collections/{handle} (3 of its pages had the same forms and requests)"   # #593
    assert merge_summary([dup(f"http://h/collections/{n}", family) for n in "ab"]) == (
        "merged 2 URLs into existing routes (top: /collections/{handle} x2)")


def test_bad_scheme_exit_2(tmp_path, capsys):
    assert main(["ftp://x", "--site-id", "a", "--out", str(tmp_path)]) == 2
    assert "http" in capsys.readouterr().err


# "abc\n": `$` alone would match before a final newline; the whole id must match.
@pytest.mark.parametrize("sid", ["Bad Id", "-x", "A", "x" * 64, "", "abc\n"])
def test_bad_site_id_exit_2(tmp_path, sid):
    assert main(["http://127.0.0.1:9", "--site-id", sid, "--out", str(tmp_path)]) == 2
    assert not any(tmp_path.iterdir())


def test_max_actions_per_page_must_be_positive(tmp_path):
    assert main(["http://x", "--site-id", "a", "--max-actions-per-page", "0"]) == 2


def test_max_actions_per_page_reaches_the_crawler(site, tmp_path, monkeypatch):
    seen = {}

    def fake_crawl(url, opts):
        seen["n"] = opts.max_actions_per_page
        raise RuntimeError("stop")

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    main([site.url, "--site-id", "a", "--max-actions-per-page", "7", "--out", str(tmp_path)])
    assert seen["n"] == 7


def test_argparse_errors_return_2():
    assert main([]) == 2
    assert main(["http://x", "--site-id", "a", "--max-pages", "zero"]) == 2


def test_negative_page_delay_returns_2():
    assert main(["http://x", "--site-id", "a", "--page-delay-ms", "-1"]) == 2


def test_unreachable_exit_3_no_file(tmp_path, capsys):
    assert main(["http://127.0.0.1:9", "--site-id", "a", "--out", str(tmp_path)]) == 3
    assert not any(tmp_path.iterdir())
    assert capsys.readouterr().err.strip()


def test_build_and_write(tmp_path):
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    sm = build_site_map(CrawlResult(), site_id="s", target_url="http://x", opts=CrawlOptions(),
                        started_at=t, finished_at=t)
    assert sm["scan"]["started_at"] == "2026-01-01T00:00:00Z"
    assert set(sm["scan"]["code"]) == {"commit", "dirty"}       # which checkout scanned (#341)
    assert write_site_map(sm, tmp_path) == tmp_path / "s" / "site-map.json"


@pytest.mark.parametrize("sid", ["../x", "a/b", "/abs/path", "C:\abs", "Upper", "..", "a\b"])
def test_write_rejects_unsafe_site_id(tmp_path, sid):
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    out = tmp_path / "out"
    out.mkdir()
    sm = build_site_map(CrawlResult(), site_id=sid, target_url="http://x", opts=CrawlOptions(),
                        started_at=t, finished_at=t)
    with pytest.raises(ValueError):
        write_site_map(sm, out)
    assert not any(tmp_path.rglob("*.json"))


def test_help_returns_0(capsys):
    assert main(["--help"]) == 0


def test_target_url_strips_userinfo_and_redacts_query():
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    url = "http://user:pw@127.0.0.1:1234/?token=abc"
    sm = build_site_map(CrawlResult(), site_id="s", target_url=_safe_target(url),
                        opts=CrawlOptions(), started_at=t, finished_at=t)
    tu = sm["scan"]["target_url"]
    assert "pw" not in tu and "user" not in tu and "abc" not in tu
    assert tu.startswith("http://127.0.0.1:1234/")


def test_crawl_exception_is_exit_1(tmp_path, site, monkeypatch, capsys):
    import webmcp_forge_scanner.cli as cli

    def boom(*a, **k):
        raise RuntimeError("Executable doesn't exist")

    monkeypatch.setattr(cli, "crawl", boom)
    assert main([site.url, "--site-id", "a", "--out", str(tmp_path)]) == 1
    assert "scan failed: RuntimeError" in capsys.readouterr().err
    assert not any(tmp_path.iterdir())


def test_preflight_does_not_follow_redirects():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    hits = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    t = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    tport = t.server_address[1]

    class Redir(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{tport}/off")
            self.end_headers()

        def log_message(self, *a):
            pass

    r = ThreadingHTTPServer(("127.0.0.1", 0), Redir)
    for srv in (t, r):
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        assert _reachable(f"http://127.0.0.1:{r.server_address[1]}/") is None
        assert hits == []
    finally:
        for srv in (t, r):
            srv.shutdown()
            srv.server_close()


def test_write_invalid_raises_and_writes_nothing(tmp_path):
    with pytest.raises(ValueError):
        write_site_map({"kind": "nope"}, tmp_path)
    assert not any(tmp_path.iterdir())


@pytest.mark.browser
def test_e2e(site, tmp_path, capsys):
    rc = main([site.url, "--site-id", "fixture", "--out", str(tmp_path),
               "--max-pages", "3", "--max-depth", "1"])
    assert rc == 0
    doc = json.loads((tmp_path / "fixture/site-map.json").read_text("utf-8"))
    assert validate_doc("site-map", doc) == []
    assert doc["scan"]["limits"]["max_pages"] == 3
    assert "site-map.json" in capsys.readouterr().out


def test_csrf_sightings_merge_by_source_and_name():
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = CrawlResult(csrf_sightings=[
        {"from": "cookie", "name": "XSRF-TOKEN", "page_id": "p1"},
        {"from": "meta", "name": "csrf-token", "page_id": "p1"},
        {"from": "cookie", "name": "XSRF-TOKEN", "page_id": "p2"},
        {"from": "input", "name": "csrf-token", "page_id": "p2"},  # same name, other source
        {"from": "cookie", "name": "XSRF-TOKEN", "page_id": "p2"},  # repeat on one page
    ])
    sm = build_site_map(result, site_id="s", target_url="http://x", opts=CrawlOptions(),
                        started_at=t, finished_at=t)
    assert sm["csrf_sources"] == [
        {"from": "cookie", "name": "XSRF-TOKEN", "page_ids": ["p1", "p2"]},
        {"from": "meta", "name": "csrf-token", "page_ids": ["p1"]},
        {"from": "input", "name": "csrf-token", "page_ids": ["p2"]},
    ]
    assert validate_doc("site-map", sm) == []


def test_site_map_without_csrf_has_empty_csrf_sources():
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    sm = build_site_map(CrawlResult(), site_id="s", target_url="http://x", opts=CrawlOptions(),
                        started_at=t, finished_at=t)
    assert sm["csrf_sources"] == []


@pytest.mark.browser
def test_csrf_value_never_written(site, tmp_path):
    # Started at /csrf directly so the fixture home page (and other tests' page counts) is unchanged.
    rc = main([site.url + "/csrf", "--site-id", "csrf", "--out", str(tmp_path),
               "--max-pages", "1", "--max-depth", "0"])
    assert rc == 0
    text = (tmp_path / "csrf/site-map.json").read_text("utf-8")
    doc = json.loads(text)
    assert validate_doc("site-map", doc) == []
    assert sorted((c["from"], c["name"], tuple(c["page_ids"])) for c in doc["csrf_sources"]) == [
        ("cookie", "XSRF-TOKEN", ("p1",)), ("input", "_token", ("p1",)), ("meta", "csrf-token", ("p1",)),
    ]
    for secret in ("SECRETVALUE1234", "SECRETVALUE5678", "SECRETVALUE9999"):
        assert secret not in text


@pytest.mark.parametrize("args, expected", [([], False), (["--dry-run-irreversible"], True)])
def test_dry_run_flag_reaches_the_crawler(site, tmp_path, monkeypatch, args, expected):
    seen = {}

    def fake_crawl(url, opts):
        seen["on"] = opts.dry_run_irreversible
        raise RuntimeError("stop")

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    main([site.url, "--site-id", "a", "--out", str(tmp_path), *args])
    assert seen["on"] is expected


def test_dry_press_flag_reaches_the_crawler_and_the_site_map_options(site, tmp_path, monkeypatch):
    seen = {}

    def fake_crawl(url, opts):
        seen["on"] = opts.dry_press
        raise RuntimeError("stop")

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    main([site.url, "--site-id", "a", "--out", str(tmp_path), "--dry-press"])
    assert seen["on"] is True


def test_dry_auth_flag_reaches_the_crawler(site, tmp_path, monkeypatch):
    seen = {}

    def fake_crawl(url, opts):
        seen["on"] = opts.dry_auth
        raise RuntimeError("stop")

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    main([site.url, "--site-id", "a", "--out", str(tmp_path), "--dry-auth"])
    assert seen["on"] is True


def test_probe_limits_flag_reaches_the_crawler(site, tmp_path, monkeypatch):
    seen = {}

    def fake_crawl(url, opts):
        seen["on"] = opts.probe_limits
        raise RuntimeError("stop")

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    main([site.url, "--site-id", "a", "--out", str(tmp_path), "--probe-limits"])
    assert seen["on"] is True


def test_retry_rejected_flag_reaches_the_crawler(site, tmp_path, monkeypatch):
    seen = {}

    def fake_crawl(url, opts):
        seen["on"] = opts.retry_rejected
        raise RuntimeError("stop")

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    main([site.url, "--site-id", "a", "--out", str(tmp_path), "--allow-mutations", "--retry-rejected"])
    assert seen["on"] is True


def test_site_map_records_the_scanner_flags():
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    sm = build_site_map(CrawlResult(), site_id="s", target_url="http://x",
                        opts=CrawlOptions(probe_limits=True), started_at=t, finished_at=t)
    assert sm["scan"]["options"] == {"probe_limits": True, "dry_run_irreversible": False, "dry_press": False,
                                     "dry_auth": False,
                                     "fill_dependent": False, "retry_rejected": False,
                                     "login": False}
    assert validate_doc("site-map", sm) == []


@pytest.mark.parametrize("args, flag", [(["--branch-lists", "0"], "--branch-lists"),
                                        (["--branch-lists", "11"], "--branch-lists"),
                                        (["--branch-options", "21"], "--branch-options"),
                                        (["--branch-options", "0"], "--branch-options")])
def test_branch_caps_out_of_range_exit_2(tmp_path, capsys, args, flag):
    assert main(["http://127.0.0.1:9", "--site-id", "a", "--out", str(tmp_path), *args]) == 2
    assert flag in capsys.readouterr().err
    assert not any(tmp_path.iterdir())


def test_branch_caps_reach_the_crawler(site, tmp_path, monkeypatch):
    seen = {}

    def fake_crawl(url, opts):
        seen["caps"] = (opts.branch_lists, opts.branch_options)
        raise RuntimeError("stop")

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    main([site.url, "--site-id", "a", "--out", str(tmp_path), "--branch-lists", "10", "--branch-options", "20"])
    assert seen["caps"] == (10, 20)
    main([site.url, "--site-id", "a", "--out", str(tmp_path)])
    assert seen["caps"] == (3, 5)


@pytest.mark.browser
def test_auth_facts_name_each_pass_and_its_source_but_never_a_value(site, tmp_path):
    # /auth gets a token from POST /api/auth/session, sends it as a Bearer pass, echoes a
    # signature header, and sends keys from localStorage, a meta tag and a cookie.
    rc = main([site.url + "/auth", "--site-id", "auth", "--out", str(tmp_path),
               "--max-pages", "1", "--max-depth", "0", "--allow-mutations"])
    assert rc == 0
    text = (tmp_path / "auth/site-map.json").read_text("utf-8")
    assert "SECRETVALUE" not in text and "1000-NEKOT" not in text  # nor the reversed token
    doc = json.loads(text)
    assert validate_doc("site-map", doc) == []
    facts = {f["header"]: f for f in doc["auth_facts"]}
    by_id = {r["id"]: r for r in doc["requests"]}
    path_of = lambda rid: by_id[rid]["path_template"]

    bearer = facts["authorization"]
    assert (bearer["role"], bearer["prefix"]) == ("pass", "Bearer ")
    assert [path_of(r) for r in bearer["request_ids"]] == ["/api/auth/items"]
    [src] = bearer["sources"]
    assert {k: v for k, v in src.items() if k != "request_id"} == {
        "from": "request", "method": "POST", "path": "/api/auth/session", "read": {"json": "data.token"}}
    assert path_of(src["request_id"]) == "/api/auth/session"
    assert bearer["statuses"] == [200] and bearer["sent_to"] == [site.url]

    sig = facts["x-item-signature"]
    assert sig["role"] == "signature"
    assert [{k: v for k, v in s.items() if k != "request_id"} for s in sig["sources"]] == [
        {"from": "request", "method": "GET", "path": "/api/auth/items", "read": {"header": "x-item-signature"}}]
    assert facts["x-csrf-token"]["role"] == "csrf"
    assert {"from": "cookie", "name": "AUTH-XSRF"} in facts["x-csrf-token"]["sources"]
    assert facts["x-api-key"]["sources"] == [{"from": "local_storage", "name": "auth", "json": "key"}]
    assert facts["x-meta-token"]["sources"] == [{"from": "meta", "name": "api-token"}]
    assert facts["x-auth-token"]["sources"] == []  # changed by the page: honest "unknown"

    items = next(r for r in doc["requests"] if r["path_template"] == "/api/auth/items")
    assert items["secret_headers"] == ["authorization"]
    assert "authorization" not in items["request_headers"]
    assert "AUTH-XSRF" in items["sent_cookies"]
    session = next(r for r in doc["requests"] if r["path_template"] == "/api/auth/session")
    assert "secret_headers" not in session


# -- logging in (see test_login.py for the browser side) -------------------------------------------

_PW = "Pw-Cli-Secret-55"


@pytest.mark.parametrize("args, message", [
    (["--login-user", "ada"], "go together"),
    (["--login-url", "/login"], "go together"),
    (["--login-url", "http://other.test/login", "--login-user", "ada"], "same site"),
    (["--login-url", "https://127.0.0.1:9/login", "--login-user", "ada"], "same site"),
])
def test_login_flags_are_checked(tmp_path, capsys, monkeypatch, args, message):
    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", _PW)
    assert main(["http://127.0.0.1:9", "--site-id", "a", "--out", str(tmp_path), *args]) == 2
    assert message in capsys.readouterr().err
    assert not any(tmp_path.iterdir())


def test_login_needs_the_password_in_the_environment(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("WEBMCP_FORGE_LOGIN_PASSWORD", raising=False)
    monkeypatch.setenv("MY_PW", "")
    for extra in ([], ["--login-password-env", "MY_PW"]):
        assert main(["http://127.0.0.1:9", "--site-id", "a", "--out", str(tmp_path),
                     "--login-url", "/login", "--login-user", "ada", *extra]) == 2
    err = capsys.readouterr().err
    assert "WEBMCP_FORGE_LOGIN_PASSWORD" in err and "MY_PW" in err


def test_there_is_no_password_flag(tmp_path, capsys):
    assert main(["http://127.0.0.1:9", "--site-id", "a", "--out", str(tmp_path),
                 "--login-url", "/login", "--login-user", "ada", "--login-password", _PW]) == 2
    out = capsys.readouterr()
    assert _PW not in out.err + out.out
    for args in (["--login-password=" + _PW], ["--login-password", "--" + _PW]):
        assert main(["http://127.0.0.1:9", "--site-id", "a", "--out", str(tmp_path), *args]) == 2
        out = capsys.readouterr()
        assert _PW not in out.err + out.out and "not shown" in out.err


def test_login_reaches_the_crawler(site, tmp_path, monkeypatch):
    seen = {}

    def fake_crawl(url, opts):
        seen["login"] = opts.login
        raise RuntimeError("stop")

    monkeypatch.setenv("SITE_PW", _PW)
    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    main([site.url, "--site-id", "a", "--out", str(tmp_path), "--login-url", "/login",
          "--login-user", "ada", "--login-password-env", "SITE_PW"])
    assert seen["login"].url == site.url + "/login"
    assert (seen["login"].username, seen["login"].password) == ("ada", _PW)
    main([site.url, "--site-id", "a", "--out", str(tmp_path)])
    assert seen["login"] is None


def test_a_failed_login_is_exit_5_and_writes_nothing(site, tmp_path, monkeypatch, capsys):
    from webmcp_forge_scanner.login import LoginFailed

    def fake_crawl(url, opts):
        raise LoginFailed("the site did not accept the login")

    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", _PW)
    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    code = main([site.url, "--site-id", "a", "--out", str(tmp_path), "--login-url", "/login",
                 "--login-user", "ada"])
    out = capsys.readouterr()
    assert code == 5
    assert "login failed" in out.err and _PW not in out.err + out.out
    assert not any(tmp_path.iterdir())


def test_a_lost_login_writes_the_site_map_and_exits_5(site, tmp_path, monkeypatch, capsys):
    def fake_crawl(url, opts):
        result = CrawlResult(pages=[{
            "id": "p1", "url": url, "route_template": "/", "title": "t", "headings": [],
            "text_excerpt": "", "links": [], "form_ids": [], "action_ids": [], "request_ids": []}])
        result.login_lost = True
        result.not_explored = [{"target": url + "/x", "reason": "login_lost", "detail": "not visited"}]
        return result

    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", _PW)
    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    code = main([site.url, "--site-id", "a", "--out", str(tmp_path), "--login-url", "/login",
                 "--login-user", "ada"])
    out = capsys.readouterr()
    assert code == 5, out.err
    assert "login ended" in out.err
    written = json.loads((tmp_path / "a" / "site-map.json").read_text(encoding="utf-8"))
    assert written["scan"]["options"]["login"] is True
    assert _PW not in json.dumps(written)


def test_real_host_needs_a_permission_file(tmp_path, capsys):
    assert main(["https://shop.example", "--site-id", "a", "--out", str(tmp_path)]) == 2
    assert "permission" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--allow-mutations", "--dry-run-irreversible", "--dry-press", "--dry-auth", "--probe-limits",
                                  "--retry-rejected"])
def test_write_flags_need_write_scope(tmp_path, capsys, flag):
    rec = {"site": "https://shop.example", "approved_by": "Dana", "date": "2026-10-22"}
    f = tmp_path / "p.json"
    f.write_text(json.dumps(rec), encoding="utf-8")
    assert main(["https://shop.example", "--site-id", "a", "--out", str(tmp_path), "--permission", str(f), flag]) == 2
    assert "scope" in capsys.readouterr().err


def test_start_url_under_never_touch_is_refused(tmp_path, capsys):
    rec = {"site": "https://shop.example", "approved_by": "Dana", "date": "2026-10-22", "never_touch": ["/admin"]}
    f = tmp_path / "p.json"
    f.write_text(json.dumps(rec), encoding="utf-8")
    assert main(["https://shop.example/Admin/x", "--site-id", "a", "--out", str(tmp_path), "--permission", str(f)]) == 2
    assert "never_touch" in capsys.readouterr().err


def test_never_touch_flag_adds_to_the_permission_file(tmp_path, capsys, monkeypatch):
    """#446: --never-touch adds paths to the site record's never_touch list; it never removes one."""
    rec = {"site": "https://shop.example", "approved_by": "Dana", "date": "2026-10-22", "never_touch": ["/admin"]}
    f = tmp_path / "p.json"
    f.write_text(json.dumps(rec), encoding="utf-8")
    base = ["--site-id", "a", "--out", str(tmp_path), "--permission", str(f), "--never-touch", "/form"]
    assert main(["https://shop.example/form/x", *base]) == 2
    assert "never_touch" in capsys.readouterr().err
    seen = {}

    def fake_crawl(url, opts):
        seen["touch"] = opts.never_touch
        raise SystemExit(0)

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    monkeypatch.setattr("webmcp_forge_scanner.cli._reachable", lambda url: None)
    monkeypatch.setattr("webmcp_forge_scanner.cli.fetch_robots", lambda url, limit: "")
    with pytest.raises(SystemExit):
        main(["https://shop.example/", *base, "--never-touch", "/me"])
    assert seen["touch"] == ("/admin", "/form", "/me")
    for bad in ("form", "/a?b=1", "/robots.txt", "/"):   # Codex review: no way past robots.txt's rules
        assert main(["https://shop.example/", *base[:-2], "--never-touch", bad]) == 2
    capsys.readouterr()
    assert main(["--rescan", str(tmp_path / "s.json"), "--never-touch", "/form"]) == 2
    assert "not with --rescan" in capsys.readouterr().err


def test_page_delay_is_passed_to_the_crawl(site, tmp_path, monkeypatch):
    seen = {}

    def fake_crawl(url, opts):
        seen["ms"] = opts.page_delay_ms
        raise SystemExit(0)

    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", fake_crawl)
    for args, want in (([], 500), (["--page-delay-ms", "0"], 0), (["--page-delay-ms", "30"], 30)):
        try:
            main([site.url, "--site-id", "a", "--out", str(tmp_path), *args])
        except SystemExit:
            pass
        assert seen["ms"] == want


# -- the password from AWS Secrets Manager (--login-secret); boto3 is faked, AWS is never called ------

def _fake_secrets(monkeypatch, value=None, error=None):
    calls = []

    class Client:
        def get_secret_value(self, SecretId):
            calls.append(SecretId)
            if error:
                raise error
            return {"SecretString": value}

    monkeypatch.setattr("boto3.client", lambda service, region_name: (calls.append((service, region_name)), Client())[1])
    return calls


@pytest.mark.parametrize("stored", [_PW, '{"password": "%s"}' % _PW])
def test_login_secret_reaches_the_crawler_and_wins_over_the_env(site, tmp_path, monkeypatch, stored):
    seen = {}
    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", "from-the-env")
    calls = _fake_secrets(monkeypatch, stored)
    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", lambda url, opts: seen.update(login=opts.login) or (_ for _ in ()).throw(RuntimeError("stop")))
    main([site.url, "--site-id", "a", "--out", str(tmp_path), "--login-url", "/login",
          "--login-user", "ada", "--login-secret", "webmcp/test"])
    assert seen["login"].password == _PW
    assert calls == [("secretsmanager", "eu-north-1"), "webmcp/test"]


@pytest.mark.parametrize("value, error", [
    (None, RuntimeError(f"AccessDenied for arn:aws:secretsmanager:eu-north-1:123:secret:x {_PW}")),
    ("", None),
    ('{"user": "ada"}', None),
])
def test_login_secret_problems_are_exit_2_and_show_no_value(tmp_path, capsys, monkeypatch, value, error):
    _fake_secrets(monkeypatch, value, error)
    assert main(["http://127.0.0.1:9", "--site-id", "a", "--out", str(tmp_path), "--login-url", "/login",
                 "--login-user", "ada", "--login-secret", "webmcp/test"]) == 2
    err = capsys.readouterr().err
    assert _PW not in err and "arn:" not in err and "secret" in err
    assert not any(tmp_path.iterdir())


def test_login_secret_alone_and_empty_name_are_exit_2(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("WEBMCP_FORGE_LOGIN_PASSWORD", "from-the-env")
    calls = _fake_secrets(monkeypatch, _PW)
    base = ["http://127.0.0.1:9", "--site-id", "a", "--out", str(tmp_path)]
    assert main([*base, "--login-secret", "x"]) == 2
    assert "go together" in capsys.readouterr().err
    assert main([*base, "--login-url", "/login", "--login-user", "ada", "--login-secret", ""]) == 2
    assert "needs a secret name" in capsys.readouterr().err
    assert not calls  # never read the environment or AWS


def test_login_secret_binary_and_non_string_password(monkeypatch):
    from webmcp_forge_scanner.login import secret_password
    for value, message in ((None, "binary"), ('{"password": {"a": 1}}', "string")):
        class Client:
            def get_secret_value(self, SecretId):
                return {"SecretBinary": b"x"} if value is None else {"SecretString": value}
        monkeypatch.setattr("boto3.client", lambda service, region_name: Client())
        with pytest.raises(ValueError, match=message):
            secret_password("n")


def test_reading_the_secret_mutes_botocore_logging(monkeypatch):
    import logging
    from webmcp_forge_scanner.login import secret_password
    seen = []

    class Handler(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    class Client:
        def get_secret_value(self, SecretId):
            logging.getLogger("botocore.parsers").debug("SecretString %s", _PW)
            return {"SecretString": _PW}

    logger = logging.getLogger("botocore")
    handler = Handler()
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    monkeypatch.setattr("boto3.client", lambda service, region_name: Client())
    try:
        assert secret_password("n") == _PW
        assert seen == []
        logging.getLogger("botocore").debug("after")  # logging works again afterwards
        assert seen == ["after"]
    finally:
        logger.removeHandler(handler)


@pytest.mark.browser
def test_a_form_in_every_product_card_is_written_once(site, tmp_path, capsys):
    # #246: four cards, four copies of the same add-to-cart form; the site map keeps one
    assert main([site.url + "/cards", "--site-id", "cards", "--max-depth", "0", "--out", str(tmp_path)]) == 0

    doc = json.loads((tmp_path / "cards" / "site-map.json").read_text("utf-8"))
    assert validate_doc("site-map", doc) == []
    [cart] = [f for f in doc["forms"] if f["action"].endswith("/cart/add")]
    assert cart["repeated"]["count"] == 4 and len(cart["repeated"]["examples"]) == 3
    assert doc["pages"][0]["form_ids"] == [cart["id"]]
    assert "merged 3 copies of repeated forms on 1 page" in capsys.readouterr().out


def test_a_start_page_that_did_not_load_says_why(site, tmp_path, monkeypatch, capsys):
    # #289: the reason the crawler recorded for the start page reaches the error line
    from webmcp_forge_scanner.crawler import CrawlResult
    busy = CrawlResult(not_explored=[  # an unrelated note first: the start page's own entry is the one shown
        {"target": site.url + "/api/poll", "reason": "error", "detail": "fetch abandoned"},
        {"target": site.url, "reason": "error", "detail": "rate limited (HTTP 429)"}])
    monkeypatch.setattr("webmcp_forge_scanner.cli.crawl", lambda url, opts: busy)
    assert main([site.url, "--site-id", "a", "--out", str(tmp_path)]) == 3
    assert "target unreachable (start page did not load: rate limited (HTTP 429))" in capsys.readouterr().err
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize("status, header, wait", [(429, "2", 2), (429, None, 5), (503, "1", 1), (503, None, None),
                                                  (404, "3", None)])
def test_the_reachability_check_waits_for_a_rate_limit(monkeypatch, status, header, wait):
    # #289: a 429 (or a 503 with Retry-After) is reachable, but the scan waits before the crawl's own load
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Busy(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            if header is not None:
                self.send_header("Retry-After", header)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    slept = []
    monkeypatch.setattr("webmcp_forge_scanner.cli.time.sleep", slept.append)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Busy)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        assert _reachable(f"http://127.0.0.1:{srv.server_address[1]}/") is None
    finally:
        srv.shutdown()
    assert slept == ([] if wait is None else [wait])
