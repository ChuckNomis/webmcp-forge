"""The things a person hands the check: the drift file, the permission record, the manifest and the loader. No browser."""
from __future__ import annotations

import json

import pytest
from drift_support import SITE_ID, get_tool, manifest_of
from webmcp_forge_drift.drift_file import parse_drift_file, site_origin
from webmcp_forge_drift.permission import InputError, read_permission_file, require_permission
from webmcp_forge_drift.sources import check_address, load_loader, load_manifest, read_source

PERMISSION = {"site": "https://tickets.example.com", "approved_by": "Dana Levi", "date": "2026-10-22"}


# ---- the drift file ----


def test_a_drift_file_gives_pages_and_samples():
    drift = parse_drift_file(json.dumps({
        "site_id": "golden-fork-local", "site": "http://localhost:8090/", "pages": {"/menu/{id}": "/menu/1"},
        "samples": {"get_dish": {"id": 1}}}), expect_site_id="golden-fork-local")

    assert drift.site == "http://localhost:8090"          # the trailing slash is dropped
    assert drift.pages == {"/menu/{id}": "/menu/1"} and drift.samples == {"get_dish": {"id": 1}}
    assert drift.manifest is None and drift.permission is None


@pytest.mark.parametrize("text, message", [
    ("not json", "not valid JSON"),
    ("[]", "must be a JSON object"),
    (json.dumps({"site_id": "a", "site": "http://localhost", "sample": {}}), "unknown keys ['sample']"),       # a typo must not drop samples silently
    (json.dumps({"site_id": "Bad Id", "site": "http://localhost"}), "is not safe"),
    (json.dumps({"site_id": "a", "site": "ftp://example.com"}), "must be like https://example.com"),
    (json.dumps({"site_id": "a", "site": "https://example.com/menu"}), "no path"),
    (json.dumps({"site_id": "a", "site": "http://[oops"}), "must be like https://example.com"),
    (json.dumps({"site_id": "a", "site": "https://user:pw@example.com"}), "must be like"),
    (json.dumps({"site_id": "a", "site": "http://localhost", "samples": {"t": 5}}), "`samples` must be an object"),
    (json.dumps({"site_id": "a", "site": "http://localhost", "pages": {"/x/{id}": "//evil.example"}}), "must be a path"),
    (json.dumps({"site_id": "a", "site": "http://localhost", "pages": []}), "`pages` must be an object"),
    (json.dumps({"site_id": "a", "site": "http://localhost", "permission": "yes"}), "`permission` must be an object"),
])
def test_a_bad_drift_file_is_refused_with_a_sentence(text, message):
    with pytest.raises(InputError, match=message.replace("[", r"\[").replace("]", r"\]")):
        parse_drift_file(text)


def test_a_drift_file_for_another_site_is_refused():
    with pytest.raises(InputError, match="is for 'a', not 'b'"):
        parse_drift_file(json.dumps({"site_id": "a", "site": "http://localhost"}), expect_site_id="b")


def test_a_huge_drift_file_is_refused():
    with pytest.raises(InputError, match="bigger than"):
        parse_drift_file(b" " * 300_000)


def test_site_origin_keeps_scheme_host_and_port_only():
    assert site_origin("https://Example.com:8443") == "https://Example.com:8443"


def test_ignore_selectors_are_read_by_tool_name():
    drift = parse_drift_file(json.dumps({"site_id": "a", "site": "http://localhost", "ignore_selectors": {"book": ["field city", "form"]}}))

    assert drift.ignore_selectors == {"book": ["field city", "form"]}
    assert parse_drift_file(json.dumps({"site_id": "a", "site": "http://localhost"})).ignore_selectors == {}


@pytest.mark.parametrize("value", [["field city"], {"book": "field city"}, {"book": [3]}])
def test_ignore_selectors_must_be_tool_name_to_a_list_of_labels(value):
    with pytest.raises(InputError, match="`ignore_selectors` must be an object"):
        parse_drift_file(json.dumps({"site_id": "a", "site": "http://localhost", "ignore_selectors": value}))


# ---- the permission ----


def test_localhost_needs_no_permission():
    for site in ("http://localhost:8090", "http://127.0.0.1:3003", "http://[::1]:80"):
        assert require_permission(None, site) is None


def test_another_host_needs_a_record():
    with pytest.raises(InputError, match="https://tickets.example.com is not localhost, so the check needs the owner's permission record"):
        require_permission(None, "https://tickets.example.com")


def test_a_record_for_the_site_is_accepted_and_www_does_not_matter():
    assert require_permission(PERMISSION, "https://www.tickets.example.com") == {**PERMISSION, "scope": "read"}


def test_a_record_with_a_scope_and_never_touch_paths_is_the_same_site_record_the_scanner_reads():
    """The shared site record (#142): the check needs read scope only, and respects `never_touch`."""
    full = {**PERMISSION, "scope": "write", "contact": "dana@tickets.example.com", "main_jobs": ["order tickets"], "never_touch": ["/admin"]}

    assert require_permission(full, "https://tickets.example.com") == full


@pytest.mark.parametrize("record", [
    {"site": "https://tickets.example.com", "approved_by": "Dana"},
    {"site": "https://tickets.example.com", "approved_by": "", "date": "2026-10-22"},
    {"site": "https://tickets.example.com", "approved_by": "Dana", "date": 20261022},
    {**PERMISSION, "never_touch": ["admin"]},
    "approved",
])
def test_an_incomplete_or_invalid_record_is_refused(record):
    with pytest.raises(InputError):
        require_permission(record, "https://tickets.example.com")


def test_a_record_for_another_site_is_refused():
    with pytest.raises(InputError, match="is for https://tickets.example.com, not example.com"):
        require_permission(PERMISSION, "https://example.com")


def test_a_record_given_for_localhost_is_checked_and_used_too():
    assert require_permission({**PERMISSION, "site": "http://localhost:8090", "never_touch": ["/lab"]}, "http://localhost:8090")["never_touch"] == ["/lab"]
    with pytest.raises(InputError):
        require_permission({"site": "http://localhost:8090"}, "http://localhost:8090")


def test_a_permission_file_is_read_with_the_shared_loader(tmp_path):
    path = tmp_path / "permission.json"
    path.write_text(json.dumps(PERMISSION), encoding="utf-8")

    assert read_permission_file(path, "https://tickets.example.com") == {**PERMISSION, "scope": "read"}
    assert read_permission_file(None, "http://localhost:8090") is None
    with pytest.raises(InputError, match="is for https://tickets.example.com, not example.com"):
        read_permission_file(path, "https://example.com")
    with pytest.raises(InputError, match="cannot read permission file"):
        read_permission_file(tmp_path / "nope.json", "https://tickets.example.com")


# ---- the manifest ----


def test_a_manifest_file_is_read_and_checked(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(manifest_of("http://localhost:1", [get_tool("get_menu", "/api/menu")])), encoding="utf-8")

    manifest, loaded = load_manifest(str(path), expect_site_id=SITE_ID)

    assert manifest["tools"][0]["name"] == "get_menu" and loaded.source == str(path) and len(loaded.sha256) == 64


@pytest.mark.parametrize("content, message", [
    ("nope", "not valid JSON"),
    ("[]", "must be a JSON object"),
    ('{"schema_version": "2"}', "does not match the manifest schema"),
    (json.dumps(manifest_of("http://localhost:1", [], site_id="other")), "is for 'other', not 'drift-test-site'"),
])
def test_a_bad_manifest_is_refused(tmp_path, content, message):
    path = tmp_path / "m.json"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(InputError, match=message):
        load_manifest(str(path), expect_site_id=SITE_ID)


def test_a_missing_file_is_a_clear_error():
    with pytest.raises(InputError, match="cannot read the manifest"):
        read_source("definitely-not-here.json", what="manifest")


def test_a_plain_http_address_is_refused_except_for_localhost():
    with pytest.raises(InputError, match="must be https"):
        read_source("http://example.com/manifests/a.json", what="manifest")
    with pytest.raises(InputError, match="cannot fetch the manifest"):
        read_source("http://localhost:9/manifests/a.json", what="manifest")     # allowed in principle; nothing listens on port 9


@pytest.mark.parametrize("address", ["https://169.254.169.254/latest", "http://169.254.170.2/v2/credentials", "https://[fd00:ec2::254]/x",
                                     "https://[::ffff:169.254.169.254]/x"])
def test_a_link_local_address_is_never_fetched(address):
    with pytest.raises(InputError, match="link-local"):
        check_address(address, "manifest")


def test_a_redirect_to_a_link_local_or_plain_http_address_is_not_followed(site):
    """The first address is fine (localhost); where it sends the check is not."""
    site.api["/ok.json"] = (200, "application/json", "{}")
    site.redirects["/to-metadata"] = "http://169.254.169.254/latest/meta-data/"
    site.redirects["/to-plain-http"] = "http://example.com/m.json"
    site.redirects["/to-ok"] = "/ok.json"

    for path, reason in (("/to-metadata", "link-local"), ("/to-plain-http", "must be https")):
        with pytest.raises(InputError, match=f"cannot fetch the manifest.*{reason}"):
            read_source(site.url + path, what="manifest")
    assert read_source(site.url + "/to-ok", what="manifest").data == b"{}"        # a redirect to a safe address is followed


# ---- the loader ----


def test_the_loader_defaults_to_the_one_in_this_repo():
    loaded = load_loader(None)

    assert loaded.source.replace("\\", "/").endswith("loader/webmcp-forge-loader.js")
    assert b"data-site-id" in loaded.data or b"siteId" in loaded.data


def test_a_file_that_is_not_the_loader_is_refused(tmp_path):
    path = tmp_path / "x.js"
    path.write_text("console.log('hi')", encoding="utf-8")

    with pytest.raises(InputError, match="does not look like the WebMCP Forge loader"):
        load_loader(str(path))
