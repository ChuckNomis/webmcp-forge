"""#339: the site record may name POST paths that only read (read_posts)."""
from __future__ import annotations

import pytest

from webmcp_forge_schema.permission import PermissionDenied, check_record, is_read_post

SITE = "https://www.lakeside.example.com/"
POSTS = ("/api/EventBoard/he/search",)


@pytest.mark.parametrize("method, url, expected", [
    ("POST", "https://api2.lakeside.example.com/api/EventBoard/he/search", True),   # a sister host
    ("POST", "https://www.lakeside.example.com/api/EventBoard/he/search?x=1", True),  # the query is ignored
    ("post", "https://lakeside.example.com/api/EventBoard/he/search", True),          # the bare domain is the site too
    # an allow rule is exact (Codex review): other spellings are other paths
    ("POST", "https://www.lakeside.example.com/API/eventboard/HE/search", False),
    ("POST", "https://www.lakeside.example.com/api/EventBoard/he/search;x=1", False),
    ("POST", "https://www.lakeside.example.com//api/EventBoard/he/search", False),
    ("POST", "https://www.lakeside.example.com/api/EventBoard/he/search/", False),
    ("POST", "https://www.lakeside.example.com/api/EventBoard/he/%73earch", False),
    ("POST", "http://www.lakeside.example.com/api/EventBoard/he/search", False),      # another scheme
    ("POST", "https://www.lakeside.example.com:8443/api/EventBoard/he/search", False),  # another port
    ("PUT", "https://api2.lakeside.example.com/api/EventBoard/he/search", False),
    ("DELETE", "https://api2.lakeside.example.com/api/EventBoard/he/search", False),
    ("GET", "https://api2.lakeside.example.com/api/EventBoard/he/search", False),    # a read needs no list
    ("POST", "https://api2.lakeside.example.com/api/EventBoard/he/search/delete", False),  # no path below
    ("POST", "https://api2.lakeside.example.com/api/EventBoard/he", False),
    ("POST", "https://api2.lakeside.example.com/api/EventBoard/he/search/../../../orders", False),
    ("POST", "https://api2.lakeside.example.com/api/x/../EventBoard/he/search", False),  # the kept reading differs
    ("POST", "https://evil.example/api/EventBoard/he/search", False),             # another site
    ("POST", "https://riverton.example.org/api/EventBoard/he/search", False),         # another town
    ("POST", "http://[bad/api/EventBoard/he/search", False),
])
def test_is_read_post(method, url, expected):
    assert is_read_post(POSTS, method, url, SITE) is expected


def test_no_list_means_no_read_post():
    assert not is_read_post((), "POST", "https://www.lakeside.example.com/api/EventBoard/he/search", SITE)


def test_localhost_matches_its_own_origin_only():
    assert is_read_post(("/api/search",), "POST", "http://localhost:8090/api/search", "http://localhost:8090/")
    assert not is_read_post(("/api/search",), "POST", "http://127.0.0.1:8090/api/search", "http://localhost:8090/")
    assert not is_read_post(("/api/search",), "POST", "http://localhost:9000/api/search", "http://localhost:8090/")


def test_port_zero_is_not_the_default_port():
    assert not is_read_post(POSTS, "POST", "https://www.lakeside.example.com:0/api/EventBoard/he/search", SITE)


def test_a_non_ascii_path_matches_as_the_browser_sends_it():
    # the browser %-encodes Hebrew in the path; the request is never decoded
    posts = ("/api/אירועים/search",)
    sent = "https://www.lakeside.example.com/api/%D7%90%D7%99%D7%A8%D7%95%D7%A2%D7%99%D7%9D/search"
    assert is_read_post(posts, "POST", sent, SITE)
    assert is_read_post(("/api/%D7%90%D7%99%D7%A8%D7%95%D7%A2%D7%99%D7%9D/search",), "POST", sent, SITE)
    assert not is_read_post(posts, "POST", sent.lower(), SITE)  # lower-case hex is another spelling


def test_the_record_checks_the_paths():
    rec = {"site": SITE, "approved_by": "Owner", "date": "2026-11-11", "read_posts": list(POSTS)}
    assert check_record(rec, SITE)["read_posts"] == list(POSTS)
    with pytest.raises(PermissionDenied):
        check_record({**rec, "read_posts": ["api/no-slash"]}, SITE)
    with pytest.raises(PermissionDenied):
        check_record({**rec, "read_posts": ["/a?q=1"]}, SITE)


# #712: one path holds a read and a write (the laptop shop: action=shop_compare reads, action=add_item_to_cart writes)
SHOP = "https://www.laptops.example.com/"
AJAX = "https://www.laptops.example.com/wp-admin/admin-ajax.php"
COMPARE = ({"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}},)
FORM = "application/x-www-form-urlencoded; charset=UTF-8"
MULTI = "multipart/form-data; boundary=b"


def _multipart(*fields: tuple[str, str]) -> str:
    parts = "".join(f'--b\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields)
    return parts + "--b--\r\n"


@pytest.mark.parametrize("url, body, ctype, expected", [
    (AJAX, "action=shop_compare&ids=2101%2C3202", FORM, True),
    (AJAX, "ids=1&action=shop_compare", "application/x-www-form-urlencoded", True),
    (AJAX, _multipart(("action", "shop_compare"), ("ids", "2101,3202")), MULTI, True),
    (AJAX, "action=add_item_to_cart&id=1", FORM, False),                          # the write on the same path
    (AJAX, _multipart(("action", "add_item_to_cart")), MULTI, False),
    (AJAX, None, FORM, False),                                                     # no body
    (AJAX, "", FORM, False),
    (AJAX, "ids=1", FORM, False),                                                  # the field is missing
    (AJAX, "action=shop_compare&action=add_item_to_cart", FORM, False),             # the field twice
    (AJAX, "action=shop_compare&action=shop_compare", FORM, False),
    (AJAX, "action=shop_compare&action[]=add_item_to_cart", FORM, False),          # PHP reads action[] as action
    (AJAX, "action=shop_compare&%20action=add_item_to_cart", FORM, False),         # PHP drops a leading space
    (AJAX, "action=shop_compare&ACTION=add_item_to_cart", FORM, False),            # ASP.NET ignores case
    (AJAX, "ACTION=shop_compare", FORM, False),                                    # the name is exact
    (AJAX, "action=SHOP_compare", FORM, False),                                    # the value is exact
    (AJAX, "action=shop_compare%20", FORM, False),
    (AJAX + "?action=add_item_to_cart", "action=shop_compare", FORM, False),        # the same field in the query
    (AJAX + "?action=shop_compare", "action=shop_compare", FORM, False),
    (AJAX + "?lang=he", "action=shop_compare", FORM, True),                          # another query field is fine
    (AJAX, '{"action": "shop_compare"}', "application/json", False),                # only urlencoded and multipart
    (AJAX, "action=shop_compare", "text/plain", False),
    (AJAX, "action=shop_compare", None, False),
    (AJAX, _multipart(("action", "shop_compare")), "multipart/form-data", False),  # no boundary: not read
    (AJAX, '--b\r\nContent-Disposition: form-data; name="action"; filename="a"\r\n\r\nshop_compare\r\n--b--\r\n',
     MULTI, False),                                                                # a file part is never a value
    (AJAX, _multipart(("action", "shop_compare")) + "\r\n", MULTI, True),        # an empty epilogue
    # Codex review: PHP reads a part after the close delimiter, so text there is no match
    (AJAX, _multipart(("action", "shop_compare")) + "x", MULTI, False),
    (AJAX, _multipart(("action", "shop_compare")) + _multipart(("action", "add_item_to_cart")), MULTI, False),
    (AJAX, "action=shop_compare&action%00=add_item_to_cart", FORM, False),         # PHP ends a name at NUL
    (AJAX + "?%u0061ction=shop_note", "action=shop_compare", FORM, False),           # ASP.NET reads %u0061 as "a"
    (AJAX, "action=shop_compare&%u0061ction=shop_note", FORM, False),
    (AJAX, "action=shop_compare", "application/x-www-form-urlencoded; charset=iso-8859-1", False),  # UTF-8 only
    (AJAX, "action=shop_compare", "application/x-www-form-urlencoded; charset=utf-7", False),
    (AJAX, "action=shop_compare", "application/x-www-form-urlencoded; charset=utf-8; charset=utf-7", False),
    (AJAX, "action=shop_compare", 'application/x-www-form-urlencoded; Charset="UTF-8"', True),
    pytest.param(AJAX, "action=shop_compare&pad=" + "x" * 2_000_000, FORM, False, id="over MAX_BODY: not read"),
    ("https://www.laptops.example.com/wp-admin/admin-ajax.php/", "action=shop_compare", FORM, False),  # the path is exact
    ("https://evil.example/wp-admin/admin-ajax.php", "action=shop_compare", FORM, False),
])
def test_a_body_entry_matches_one_field_and_its_value(url, body, ctype, expected):
    assert is_read_post(COMPARE, "POST", url, SHOP, body, ctype) is expected


def test_a_body_entry_never_matches_without_the_body():
    # a redirect hop, and every caller that has no body, passes none
    assert not is_read_post(COMPARE, "POST", AJAX, SHOP)


def test_a_path_entry_still_needs_no_body():
    assert is_read_post(("/wp-admin/admin-ajax.php",), "POST", AJAX, SHOP)
    assert is_read_post(("/wp-admin/admin-ajax.php",), "POST", AJAX, SHOP, "action=add_item_to_cart", FORM)


def test_entries_of_both_kinds_mix():
    posts = (*COMPARE, "/api/search")
    assert is_read_post(posts, "POST", "https://www.laptops.example.com/api/search", SHOP)
    assert is_read_post(posts, "POST", AJAX, SHOP, "action=shop_compare", FORM)
    assert not is_read_post(posts, "POST", AJAX, SHOP, "action=add_item_to_cart", FORM)


def test_the_record_checks_a_body_entry():
    rec = {"site": SHOP, "approved_by": "Owner", "date": "2026-12-03", "read_posts": [*COMPARE, "/api/search"]}
    assert check_record(rec, SHOP)["read_posts"] == rec["read_posts"]
    for bad in ({"path": "/a"},                                                    # no body
                {"path": "/a", "body": {}},                                        # no field
                {"path": "/a", "body": {"action": "x", "id": "1"}},               # two fields
                {"path": "/a", "body": {"action": ""}},                            # an empty value
                {"path": "/a", "body": {"action": 1}},                             # not text
                {"path": "/a", "body": {"": "x"}},                                 # no name
                {"path": "a", "body": {"action": "x"}},                            # not a path
                {"path": "/a?b=1", "body": {"action": "x"}},
                {"path": "/a", "body": {"action": "x"}, "method": "PUT"}):        # an unknown key
        with pytest.raises(PermissionDenied):
            check_record({**rec, "read_posts": [bad]}, SHOP)
