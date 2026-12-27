import json

import pytest

from webmcp_forge_scanner.capture import NetworkRecorder
from webmcp_forge_scanner.extract import IdAllocator

pytestmark = pytest.mark.browser


def _record(page, site):
    rec = NetworkRecorder(page, IdAllocator())
    rec.set_trigger("page_load:p1")
    page.goto(site.url)
    page.wait_for_load_state("networkidle")
    return rec


def test_products_captured_with_trigger_and_schema(page, site):
    reqs = _record(page, site).drain()
    prod = next(r for r in reqs if r["method"] == "GET" and r["path_template"] == "/api/products")
    assert prod["triggered_by"] == "page_load:p1"
    assert prod["inferred_schema"]["response"]["type"] == "array"
    assert prod["status"] == 200
    assert prod["id"].startswith("r")


def test_noise_dropped_and_no_secret_headers(page, site):
    reqs = _record(page, site).drain()
    assert reqs
    assert not any("google-analytics" in r["url"] for r in reqs)
    for r in reqs:
        assert not {"cookie", "authorization"} & {k.lower() for k in r["request_headers"]}
    assert [r["id"] for r in reqs] == [f"r{n}" for n in range(1, len(reqs) + 1)]


def test_me_requires_auth(page, site):
    reqs = _record(page, site).drain()
    me = next(r for r in reqs if r["path_template"] == "/api/me")
    assert me["auth_required"] is True
    prod = next(r for r in reqs if r["path_template"] == "/api/products")
    assert prod["auth_required"] is False


def test_large_response_truncated_but_schema_full(page, site):
    rec = _record(page, site)
    rec.drain()
    rec.set_trigger("action:a1")
    page.evaluate("fetch('/api/big').then(r => r.text())")
    page.wait_for_timeout(300)
    big = next(r for r in rec.drain() if r["path_template"] == "/api/big")
    assert len(big["response_sample"]) == 2000
    assert big["inferred_schema"]["response"] is not None
    assert big["triggered_by"] == "action:a1"


def test_drain_is_incremental(page, site):
    rec = _record(page, site)
    assert rec.drain()
    assert rec.drain() == []


def test_request_body_secrets_redacted(page, site):
    rec = _record(page, site)
    rec.drain()
    rec.set_trigger("form:f1")
    page.evaluate(
        "fetch('/api/message', {method:'POST', headers:{'Content-Type':'application/json'},"
        " body: JSON.stringify({name:'a', password:'Zq9-DISTINCT-pw', nested:{token:'NESTEDSECRET77'}})}).then(r => r.text())"
    )
    page.evaluate(
        "fetch('/api/order', {method:'POST', headers:{'Content-Type':'application/x-www-form-urlencoded'},"
        " body: 'item=1&_token=SECRETVAL'}).then(r => r.text())"
    )
    page.wait_for_timeout(300)
    out = {r["path_template"]: r for r in rec.drain()}
    msg = out["/api/message"]
    assert "Zq9-DISTINCT-pw" not in msg["request_body_sample"] and "NESTEDSECRET77" not in msg["request_body_sample"]
    assert "Zq9-DISTINCT-pw" not in msg["response_sample"]
    assert json.loads(msg["request_body_sample"])["name"] == "a"
    order = out["/api/order"]
    assert "SECRETVAL" not in order["request_body_sample"]
    assert "item=1" in order["request_body_sample"]
    assert "_token" in order["inferred_schema"]["request"]["properties"]


_FORM_DATA_POST = """async () => {
  // #730: the laptop shop's compare sends FormData; the file is not UTF-8, so Playwright's post_data fails on it
  const fd = new FormData();
  fd.append('action', 'shop_compare'); fd.append('ids', '2101,3202'); fd.append('password', 'Zq9-DISTINCT-pw');
  fd.append('cv', new File([new Uint8Array([0x25, 0xff, 0xfe, 0x00]), 'SECRETFILE'], 'cv-dana.pdf'));
  await fetch('/api/message', {method: 'POST', body: fd}).then(r => r.text());
}"""


def test_form_data_post_keeps_its_text_fields_never_the_file(page, site):
    rec = _record(page, site)
    rec.drain()
    page.evaluate(_FORM_DATA_POST)
    page.wait_for_timeout(300)
    msg = next(r for r in rec.drain() if r["path_template"] == "/api/message")
    assert msg["content_type"].startswith("multipart/form-data; boundary=")
    assert msg["request_body_sample"] == "action=shop_compare&ids=2101%2C3202&password=REDACTED&cv=<file>"
    text = json.dumps(msg)   # the echoed answer is multipart too
    assert "SECRETFILE" not in text and "cv-dana" not in text and "Zq9-DISTINCT-pw" not in text


def test_scripts_returns_same_origin_js(page, site):
    rec = _record(page, site)
    urls = [u for u, _ in rec.scripts()]
    assert site.url + "/app.js" in urls
    assert not any(r["path_template"] == "/app.js" for r in rec.drain())


def test_trigger_attributed_at_request_start(page, site):
    rec = _record(page, site)
    rec.drain()
    rec.set_trigger("action:a1")
    page.evaluate("window.__p = fetch('/api/slow').then(r => r.text())")
    page.wait_for_timeout(100)
    rec.set_trigger("action:a2")
    page.evaluate("window.__p")
    page.wait_for_timeout(300)
    slow = next(r for r in rec.drain() if r["path_template"] == "/api/slow")
    assert slow["triggered_by"] == "action:a1"


def test_header_case_variants_stripped(page, site):
    rec = _record(page, site)
    rec.drain()
    page.evaluate(
        "fetch('/api/products', {headers: {'AUTHORIZATION': 'Bearer HDRSECRET', 'X-Api-Key': 'HDRKEY',"
        " 'X-CSRF-Token': 'HDRCSRF', 'X-Custom': 'ok'}}).then(r => r.text())"
    )
    page.wait_for_timeout(300)
    reqs = rec.drain()
    assert reqs
    blob = json.dumps(reqs)
    assert "HDRSECRET" not in blob and "HDRKEY" not in blob and "HDRCSRF" not in blob


def test_url_query_secret_redacted(page, site):
    rec = _record(page, site)
    rec.drain()
    page.evaluate("fetch('/api/products?token=URLSECRET1&accessToken=URLSECRET2&q=1').then(r => r.text())")
    page.wait_for_timeout(300)
    r = next(r for r in rec.drain() if r["path_template"] == "/api/products")
    assert "URLSECRET1" not in json.dumps(r) and "URLSECRET2" not in json.dumps(r)
    assert r["query"]["q"] == ["1"]


def test_response_echoing_secret_redacted(page, site):
    rec = _record(page, site)
    rec.drain()
    page.evaluate("fetch('/api/echo-secret').then(r => r.text())")
    page.wait_for_timeout(300)
    r = next(r for r in rec.drain() if r["path_template"] == "/api/echo-secret")
    assert "ECHOSECRET123" not in r["response_sample"] and "ECHOBEARER456" not in r["response_sample"]


def test_text_plain_and_camel_case_bodies(page, site):
    rec = _record(page, site)
    rec.drain()
    page.evaluate(
        "fetch('/api/message', {method:'POST', headers:{'Content-Type':'text/plain'},"
        " body: '{\"csrfToken\":\"CAMELSECRET9\", \"ok\": 1'}).then(r => r.text())"
    )
    page.evaluate(
        "fetch('/api/order', {method:'POST', headers:{'Content-Type':'text/plain'},"
        " body: 'hello password=PLAINSECRET7 world'}).then(r => r.text())"
    )
    page.evaluate(
        "fetch('/api/order', {method:'POST', headers:{'Content-Type':'application/json'},"
        " body: JSON.stringify({accessToken:'CAMELJSON5', note:'eyJhbGciOi.eyJzdWIiOi.sigpart'})}).then(r => r.text())"
    )
    page.wait_for_timeout(400)
    blob = json.dumps(rec.drain())
    for secret in ("CAMELSECRET9", "PLAINSECRET7", "CAMELJSON5", "eyJzdWIiOi"):
        assert secret not in blob


def test_scripts_deduped(page, site):
    rec = _record(page, site)
    page.goto(site.url)
    page.wait_for_timeout(300)
    urls = [u for u, _ in rec.scripts()]
    assert len(urls) == len(set(urls))


def test_graphql_operation_is_recorded_from_the_whole_body(page, site):
    # #496: a long query is cut in the sample, but its name and type come from the whole body
    rec = _record(page, site)
    rec.drain()
    rec.set_trigger("form:f1")
    page.evaluate(
        "fetch('/api/message', {method:'POST', headers:{'Content-Type':'application/json'},"
        " body: JSON.stringify({variables: {note: 'x'.repeat(3000)},"
        " query: 'mutation cartLinesAdd { cartLinesAdd { id } }'})}).then(r => r.text())"
    )
    page.wait_for_timeout(300)
    msg = next(r for r in rec.drain() if r["path_template"] == "/api/message")
    assert msg["graphql"] == [{"operation_name": "cartLinesAdd", "operation_type": "mutation"}]
    assert "cartLinesAdd" not in msg["request_body_sample"]   # the sample was cut before the query


def test_a_request_that_is_not_graphql_has_no_graphql_key(page, site):
    reqs = _record(page, site).drain()
    assert reqs and all("graphql" not in r for r in reqs)
