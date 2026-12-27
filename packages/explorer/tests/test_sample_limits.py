"""A body sample stays within the schema's length limit after scrubbing (scrub can make text longer)."""
from webmcp_forge_schema import validate_doc

from webmcp_forge_explorer.redact import TypedValues
from webmcp_forge_explorer.sitemap_out import build_site_map
from webmcp_forge_scanner.payloads import SAMPLE_LIMIT


def _long_item(word):
    # 1990 characters from the scanner, full of a 3-letter typed word: "<typed>" is 7 characters.
    body = (word + " ") * 497
    return {"id": "r1", "method": "POST", "url": "http://127.0.0.1:9/api/search", "path_template": "/api/search",
            "query": {}, "request_headers": {}, "content_type": "application/json",
            "request_body_sample": body[:SAMPLE_LIMIT], "status": 200,
            "response_sample": '{"items": [' + body[:1900] + "]}",
            "inferred_schema": {"request": None, "response": None},
            "triggered_by": "page_load:p1", "auth_required": False}


def test_scrub_item_cuts_samples_after_scrubbing():
    typed = TypedValues()
    typed.add("pzz")
    item = typed.scrub_item(_long_item("pzz"))
    assert "<typed>" in item["response_sample"]
    assert len(item["response_sample"]) <= SAMPLE_LIMIT
    assert len(item["request_body_sample"]) <= SAMPLE_LIMIT


def test_site_map_with_a_long_scrubbed_response_validates():
    typed = TypedValues()
    typed.add("pzz")
    req = {**typed.scrub_item(_long_item("pzz")), "role": "read"}
    meta = {"site_id": "shop", "target_url": "http://127.0.0.1:9/", "model": "m", "limits": {},
            "permission": None, "stop_reason": "done", "pages": [{"id": "p1", "url": "http://127.0.0.1:9/"}]}
    doc = build_site_map(None, [], [], [req], meta)
    assert validate_doc("site-map", doc) == []
