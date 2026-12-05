"""`webmcp-forge-publish serve`: the loader and the published manifests, with the headers the loader needs from another origin."""
import http.client
import json
import threading

import pytest

from webmcp_forge_publish.serve import make_server

MANIFEST = {"schema_version": "2", "site_id": "demo-site", "origins": ["http://localhost:3003"],
            "endpoint_allowlist": [], "tools": []}


@pytest.fixture
def server(tmp_path):
    manifests = tmp_path / "manifest"
    manifests.mkdir()
    (manifests / "demo-site.json").write_text(json.dumps(MANIFEST), "utf-8")
    (manifests / "notes.txt").write_text("not a manifest", "utf-8")
    (tmp_path / "secret.json").write_text('{"secret": true}', "utf-8")     # next to the folder, never served
    loader = tmp_path / "webmcp-forge-loader.js"
    loader.write_text("console.log('loader');", "utf-8")
    (tmp_path / "webmcp-forge.js").write_text("console.log('small first file');", "utf-8")
    srv = make_server(manifests, loader, "127.0.0.1", 0, log=False)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    srv.base = ("127.0.0.1", srv.server_address[1])
    srv.manifests = manifests
    yield srv
    srv.shutdown()
    srv.server_close()


def ask(srv, method, path, headers=None):
    """A raw request, so a path like /manifests/../x reaches the server as written."""
    conn = http.client.HTTPConnection(*srv.base, timeout=5)
    conn.putrequest(method, path, skip_host=False, skip_accept_encoding=True)
    for key, value in (headers or {}).items():
        conn.putheader(key, value)
    conn.endheaders()
    response = conn.getresponse()
    body = response.read()
    headers = {k.lower(): v for k, v in response.getheaders()}
    conn.close()
    return response.status, headers, body


def assert_cdn_headers(headers):
    assert headers["access-control-allow-origin"] == "*"
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"


def test_the_manifest_is_served_as_json_with_no_cache_and_cors(server):
    status, headers, body = ask(server, "GET", "/manifests/demo-site.json")

    assert status == 200
    assert headers["content-type"].startswith("application/json")
    assert_cdn_headers(headers)
    assert json.loads(body) == MANIFEST


def test_the_loader_is_served_as_javascript(server):
    status, headers, body = ask(server, "GET", "/loader/webmcp-forge-loader.js")

    assert status == 200
    assert headers["content-type"].startswith("text/javascript")
    assert_cdn_headers(headers)
    assert body == b"console.log('loader');"


def test_the_small_first_file_next_to_the_loader_is_served_too(server):
    """#570: a local try-out of the small file, which loads the loader from the same folder."""
    status, headers, body = ask(server, "GET", "/loader/webmcp-forge.js")

    assert status == 200
    assert headers["content-type"].startswith("text/javascript")
    assert_cdn_headers(headers)
    assert body == b"console.log('small first file');"


def test_a_missing_manifest_is_a_json_404_that_still_has_cors(server):
    status, headers, body = ask(server, "GET", "/manifests/other-site.json")

    assert status == 404
    assert headers["content-type"].startswith("application/json")
    assert_cdn_headers(headers)              # without CORS the browser would hide the real status
    assert "other-site" in json.loads(body)["error"]


def test_an_unknown_path_is_a_404_with_cors(server):
    status, headers, _ = ask(server, "GET", "/nothing-here")

    assert status == 404
    assert_cdn_headers(headers)


def test_a_preflight_is_answered_with_cors(server):
    status, headers, body = ask(server, "OPTIONS", "/manifests/demo-site.json", {"Access-Control-Request-Method": "GET"})

    assert status == 204 and body == b""
    assert headers["access-control-allow-origin"] == "*"
    assert "GET" in headers["access-control-allow-methods"]


def test_head_has_the_headers_and_no_body(server):
    status, headers, body = ask(server, "HEAD", "/manifests/demo-site.json")

    assert status == 200 and body == b""
    assert int(headers["content-length"]) == len(json.dumps(MANIFEST))
    assert_cdn_headers(headers)


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_other_methods_are_refused_with_cors(server, method):
    status, headers, _ = ask(server, method, "/manifests/demo-site.json", {"Content-Length": "0"})

    assert status == 405
    assert headers["allow"] == "GET, HEAD, OPTIONS"
    assert_cdn_headers(headers)


@pytest.mark.parametrize("path", [
    "/manifests/../secret.json",
    "/manifests/..%2fsecret.json",
    "/manifests/%2e%2e/secret.json",
    "/manifests/notes.txt",
    "/manifests/demo-site.json/",
    "/manifests/Demo-Site.json",
    "/manifests//demo-site.json",
    "/loader/../secret.json",
    "/loader/webmcp-forge-loader.js/extra",
    "/loader/webmcp-forge.js/extra",
    "/manifests/demo-site.json%00",
])
def test_nothing_outside_the_two_routes_is_ever_served(server, path):
    status, _, body = ask(server, "GET", path)

    assert status == 404
    assert b"secret" not in body and b"not a manifest" not in body


def test_the_published_file_is_read_at_every_request_so_a_new_publish_is_live_at_once(server):
    new = {**MANIFEST, "tools": [{"name": "x"}]}
    (server.manifests / "demo-site.json").write_text(json.dumps(new), "utf-8")

    _, _, body = ask(server, "GET", "/manifests/demo-site.json")

    assert json.loads(body) == new


def test_the_index_lists_the_manifests_and_the_script_tag(server):
    status, headers, body = ask(server, "GET", "/")

    text = body.decode("utf-8")
    assert status == 200 and headers["content-type"].startswith("text/plain")
    assert_cdn_headers(headers)
    assert "demo-site" in text and "data-site-id=\"demo-site\"" in text
    assert f"http://127.0.0.1:{server.base[1]}/loader/webmcp-forge-loader.js" in text
    assert "http://localhost:3003" in text                       # the origin the page must have
    assert "notes" not in text                                  # only real manifest files are listed
