import pytest

from webmcp_forge_scanner.templating import dedupe_key, path_template, split_query


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/api/room/1", "/api/room/{id}"),
        ("/api/report/room/1", "/api/report/room/{id}"),
        ("http://h/reservation/1?checkin=2026-12-10", "/reservation/{id}"),
        ("/orders/12/items/34", "/orders/{id}/items/{id2}"),
        ("/a/1/b/2/c/3", "/a/{id}/b/{id2}/c/{id3}"),
        ("/u/3f2b8c1e-9d4a-4b6f-8e2a-1c3d5e7f9a0b", "/u/{id}"),
        ("/o/0123456789abcdef", "/o/{id}"),
        ("/s/abc12345xyz", "/s/{id}"),
        ("/api/v2/items", "/api/v2/items"),
        ("/blog/hello-world", "/blog/hello-world"),
        ("/", "/"),
        ("http://h", "/"),
        # "<number>-<words>" slugs keep their shape, so a category (/3-clothes) and a
        # product page (/1-1-shirt.html) are different routes
        ("/3-clothes", "/{id}-{slug}"),
        ("/1-1-hummingbird-printed-t-shirt.html", "/{id}-{slug}.html"),
        ("/brand/2-graphic-corner", "/brand/{id}-{slug}"),
        ("/men/3-clothes/1-1-shirt.html", "/men/{id}-{slug}/{id2}-{slug2}.html"),
        ("/content/1-delivery", "/content/{id}-{slug}"),
        # An id with a file ending keeps the ending (#160): Shopify's /products/<handle>.js is
        # JSON, /products/<handle> is the HTML page, so they are different endpoints.
        ("/products/1791203649557.js", "/products/{id}.js"),
        ("/products/12.json", "/products/{id}.json"),
        ("/api/abc12345xyz.json", "/api/{id}.json"),
        ("/orders/12/items/34.xml", "/orders/{id}/items/{id2}.xml"),
        # A word with an ending is not an id; neither is a number-only ending
        ("/cart.js", "/cart.js"),
        ("/search.js", "/search.js"),
        ("/v/1.2", "/v/1.2"),
        # Only the part before the ending is judged (review of #160): these are names
        ("/products/abc12.js", "/products/abc12.js"),
        ("/x/page2.html", "/x/page2.html"),
        ("/a/12.min.js", "/a/12.min.js"),
    ],
)
def test_path_template(raw, expected):
    assert path_template(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # A percent-encoded word is read decoded: Hebrew letters are a word, not an id (I18N-02).
        # The segment is kept as it was written (still encoded).
        ("/he/%D7%AA%D7%A4%D7%A8%D7%99%D7%98", "/he/%D7%AA%D7%A4%D7%A8%D7%99%D7%98"),
        ("/he/תפריט", "/he/תפריט"),
        ("https://jobsboard.co.il/%d7%a7%d7%a6%d7%aa-%d7%a2%d7%9c%d7%99%d7%a0%d7%95/",
         "/%d7%a7%d7%a6%d7%aa-%d7%a2%d7%9c%d7%99%d7%a0%d7%95/"),
        ("/docs/hello%20world", "/docs/hello%20world"),          # %20 is a space, not a digit
        # A non-ASCII word with a number in it is still a word ...
        ("/jobs/%D7%9E%D7%9B%D7%95%D7%A0%D7%90%D7%992024", "/jobs/%D7%9E%D7%9B%D7%95%D7%A0%D7%90%D7%992024"),
        # ... and "<number>-<words>" keeps its shape, as in ASCII.
        ("/3-%D7%91%D7%92%D7%93%D7%99%D7%9D", "/{id}-{slug}"),
        # ids stay ids, encoded or not
        ("/o/%30%31%32%33", "/o/{id}"),
        ("/s/abc%31%32%33%34%35xyz", "/s/{id}"),
    ],
)
def test_path_template_reads_percent_encoded_segments_decoded(raw, expected):
    assert path_template(raw) == expected


def test_category_and_product_slugs_have_different_dedupe_keys():
    assert dedupe_key("http://h/3-clothes") == dedupe_key("http://h/6-accessories")
    assert dedupe_key("http://h/1-1-shirt.html") == dedupe_key("http://h/19-customizable-mug.html")
    assert dedupe_key("http://h/3-clothes") != dedupe_key("http://h/1-1-shirt.html")


def test_dedupe_key_ignores_query():
    assert dedupe_key("http://h/cal?date=2026-01-01") == dedupe_key("http://h/cal?date=2026-01-02")
    assert dedupe_key("http://h:3003/api/room/1?x=1") == "http://h:3003/api/room/{id}"


def test_split_query():
    assert split_query("/api/room?checkin=a&checkout=b") == {"checkin": ["a"], "checkout": ["b"]}
    assert split_query("/x?a=1&a=2") == {"a": ["1", "2"]}
    assert split_query("/x") == {}
