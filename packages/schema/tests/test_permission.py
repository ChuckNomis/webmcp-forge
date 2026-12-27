import json

import pytest

from webmcp_forge_schema.permission import PermissionDenied, load_permission

REC = {"site": "https://tickets.example.com", "approved_by": "Dana", "date": "2026-10-22"}


def _file(tmp_path, data):
    p = tmp_path / "permission.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_localhost_needs_no_file():
    assert load_permission(None, "http://localhost:8090") is None
    assert load_permission(None, "http://127.0.0.1:3003/x") is None


def test_real_site_without_file_is_denied():
    with pytest.raises(PermissionDenied):
        load_permission(None, "https://tickets.example.com")


def test_file_for_another_site_is_denied(tmp_path):
    with pytest.raises(PermissionDenied):
        load_permission(_file(tmp_path, {**REC, "site": "https://other.com"}), "https://tickets.example.com")


def test_missing_or_broken_file_is_denied(tmp_path):
    with pytest.raises(PermissionDenied):
        load_permission(tmp_path / "nope.json", "https://tickets.example.com")
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(PermissionDenied):
        load_permission(bad, "https://tickets.example.com")


def test_incomplete_record_is_denied(tmp_path):
    with pytest.raises(PermissionDenied):
        load_permission(_file(tmp_path, {"site": "https://tickets.example.com"}), "https://tickets.example.com")


def test_matching_file_returns_record(tmp_path):
    assert load_permission(_file(tmp_path, REC), "https://www.tickets.example.com/x") == {**REC, "scope": "read"}


def test_old_record_means_read_scope(tmp_path):
    assert load_permission(_file(tmp_path, REC), "https://tickets.example.com") == {**REC, "scope": "read"}


def test_check_record_judges_a_record_that_is_already_read():
    from webmcp_forge_schema.permission import check_record

    assert check_record(REC, "https://www.tickets.example.com/x") == {**REC, "scope": "read"}
    for bad in ("approved", [], {"site": "https://tickets.example.com"}, {**REC, "site": "https://other.com"}):
        with pytest.raises(PermissionDenied):
            check_record(bad, "https://tickets.example.com")
    with pytest.raises(PermissionDenied):
        check_record(REC, "https://tickets.example.com", needs_write=True)


def test_an_address_that_cannot_be_read_has_no_host_and_is_denied_not_a_crash():
    from webmcp_forge_schema.permission import check_record

    with pytest.raises(PermissionDenied):
        check_record({**REC, "site": "http://[oops"}, "https://tickets.example.com")
    with pytest.raises(PermissionDenied):
        check_record(REC, "http://[oops")


def test_write_scan_needs_write_scope(tmp_path):
    with pytest.raises(PermissionDenied):
        load_permission(_file(tmp_path, REC), "https://tickets.example.com", needs_write=True)
    full = {**REC, "scope": "write", "contact": "d@b.co", "main_jobs": ["order tickets"], "never_touch": ["/admin"]}
    assert load_permission(_file(tmp_path, full), "https://tickets.example.com", needs_write=True) == full
    assert load_permission(None, "http://localhost:8090", needs_write=True) is None


@pytest.mark.parametrize("bad", [{"scope": "root"}, {"never_touch": ["admin"]}, {"main_jobs": "x"}, {"oops": 1}])
def test_bad_new_fields_are_denied(tmp_path, bad):
    with pytest.raises(PermissionDenied):
        load_permission(_file(tmp_path, {**REC, **bad}), "https://tickets.example.com")


def test_is_never_touch():
    from webmcp_forge_schema.permission import is_never_touch
    paths = ("/admin",)
    for url in ("http://x/admin", "http://x/Admin/users?a=1", "http://x/%61dmin", "http://x/a/../admin/x"):
        assert is_never_touch(paths, url), url
    for url in ("http://x/administrator", "http://x/", "http://x/shop/admin"):
        assert not is_never_touch(paths, url), url


@pytest.mark.parametrize("entry,url", [
    ("/admin", "http://x/admin;a=1/users"), ("/admin", "http://x/admin%5cusers"), ("/admin", "http://x/admin/"),
    ("/%61dmin", "http://x/admin"), ("/Admin/", "http://x/ADMIN"), ("/admin", "http://x/%252561dmin"),
    ("/a/../admin", "http://x/admin"), ("/admin", "http://x//admin"),
])
def test_never_touch_reads_both_sides_the_same_way(entry, url):
    from webmcp_forge_schema.permission import is_never_touch
    assert is_never_touch((entry,), url)


def test_unreadable_url_counts_as_touched():
    from webmcp_forge_schema.permission import is_never_touch
    assert is_never_touch(("/admin",), "http://x/%" + "25" * 8 + "61")


def test_sign_off_fields_are_optional_and_checked(tmp_path):
    ok = {**REC, "signed_off_by": "Dana", "signed_off_date": "2026-11-01", "signed_off_sha256": "a" * 64}
    assert load_permission(_file(tmp_path, ok), "https://tickets.example.com")["signed_off_by"] == "Dana"
    with pytest.raises(PermissionDenied):
        load_permission(_file(tmp_path, {**ok, "signed_off_sha256": "xyz"}), "https://tickets.example.com")
