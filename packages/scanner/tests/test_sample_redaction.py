"""Capture helpers without a browser: secrets are redacted before a body sample is stored,
a request the recorder could not record is reported instead of vanishing, and API paths are
found in JavaScript."""
import json
import time

from webmcp_forge_scanner.capture import MAX_BODY, _redacted_sample, find_bundle_endpoints, post_text
from webmcp_forge_scanner.crawler import CrawlOptions, _Crawler, _OriginGuard


def test_short_secret_keys_are_redacted_in_bodies():
    out = _redacted_sample('{"pw": "hunter2", "otp": "123456", "shipping": "fast"}', "application/json")
    assert "hunter2" not in out and "123456" not in out and "fast" in out
    form = _redacted_sample("pin=9876&cookie=abc&city=Oslo", "application/x-www-form-urlencoded")
    assert "9876" not in form and "abc" not in form and "Oslo" in form


_MULTIPART = "multipart/form-data; boundary=----WebKitFormBoundaryZ9"


def _part(name: str, value: str, head: str = "") -> str:
    return f'------WebKitFormBoundaryZ9\r\nContent-Disposition: form-data; name="{name}"{head}\r\n\r\n{value}\r\n'


def test_multipart_text_fields_are_kept_like_a_form_body():
    # #730: the laptop shop's compare sends FormData; a secret field is REDACTED, a file part keeps only its field name
    body = (_part("action", "shop_compare") + _part("ids", "2101,3202") + _part("password", "s3cret-pw")
            + _part("cv", "%PDF-SECRETFILE�", '; filename="cv-dana.pdf"\r\nContent-Type: application/pdf')
            + _part("note", "token=abc123") + "------WebKitFormBoundaryZ9--\r\n")
    out = _redacted_sample(body, _MULTIPART)
    assert out == "action=shop_compare&ids=2101%2C3202&password=REDACTED&cv=<file>&note=token%3DREDACTED"


def test_multipart_part_with_a_content_type_is_never_kept():
    # a part with its own Content-Type is a file or a blob even without a file name: fail closed
    out = _redacted_sample(_part("blob", "BLOBTEXT", "\r\nContent-Type: text/plain") + "------WebKitFormBoundaryZ9--",
                           'multipart/form-data; boundary="----WebKitFormBoundaryZ9"')
    assert out == "blob=<file>"


def test_multipart_boundary_text_inside_a_file_is_not_a_new_part():
    # Codex review: a delimiter counts only at the start of a line, so file content can not make a field
    out = _redacted_sample(_part("cv", 'x------WebKitFormBoundaryZ9\r\nContent-Disposition: form-data; name="note"'
                                 '\r\n\r\nPRIVATE-FILE', '; filename="a"') + "------WebKitFormBoundaryZ9--\r\n", _MULTIPART)
    assert out == "cv=<file>"


def test_multipart_header_spellings_are_read_like_mime():
    body = ('------WebKitFormBoundaryZ9\r\nContent-Disposition: form-data; name="cv"; filename = private.txt\r\n\r\n'
            'PRIVATE-FILE\r\n------WebKitFormBoundaryZ9\r\nContent-Disposition: form-data; name=action\r\n\r\nhb\r\n'
            '------WebKitFormBoundaryZ9\r\nX-Note: a; name="evil"\r\n\r\nv\r\n------WebKitFormBoundaryZ9--\r\nepilogue')
    assert _redacted_sample(body, _MULTIPART) == "cv=<file>&action=hb"


def test_multipart_odd_parts_never_keep_file_content():
    # Codex review, round 2: each part here holds PRIVATE-FILE and must not show it
    end = "------WebKitFormBoundaryZ9--\r\n"
    backslash = _part("cv\\\\", "PRIVATE-FILE", '; filename="private.txt"') + end   # legacy reading ate filename
    two_headers = ('------WebKitFormBoundaryZ9\r\nContent-Disposition: form-data; name="cv"\r\n'
                   'Content-Disposition: form-data; filename="private.txt"\r\n\r\nPRIVATE-FILE\r\n' + end)
    encoded = _part("note", "UFJJVkFURS1GSUxF", "\r\nContent-Transfer-Encoding: base64") + end   # not scrubbed
    for body in (backslash, two_headers, encoded):
        out = _redacted_sample(body, _MULTIPART)
        assert out is not None and "PRIVATE" not in out and "UFJJ" not in out and "private" not in out


def test_multipart_header_the_parser_must_repair_gives_no_sample():
    # Codex review, round 3: a browser leaves a backslash in a name as it is, MIME reads it as an escape and
    # repairs the header, so the file name went into the name and the file content was kept
    for cd in ('form-data; name="cv\\"; filename="private.txt"', 'form-data; name="cv\\"; filename=private.txt'):
        body = f'------WebKitFormBoundaryZ9\r\nContent-Disposition: {cd}\r\n\r\nPRIVATE-FILE\r\n------WebKitFormBoundaryZ9--\r\n'
        assert _redacted_sample(body, _MULTIPART) is None


def test_multipart_part_whose_headers_the_parser_could_not_read_gives_no_sample():
    # Codex review, round 4: a bad header line ends the part's headers, so the next header and the file became text
    body = ('--b\r\nContent-Disposition: form-data; name="cv"\r\nBad header line\r\n'
            'Content-Disposition: attachment; filename=private.txt\r\n\r\nPRIVATE-FILE\r\n--b--\r\n')
    assert _redacted_sample(body, "multipart/form-data; boundary=b") is None
    lead = '--b\r\nBad header line\r\nContent-Disposition: form-data; name="cv"\r\n\r\nX\r\n'   # round 5: no name read
    assert _redacted_sample(lead + '--b\r\nContent-Disposition: form-data; name="a"\r\n\r\n1\r\n--b--\r\n',
                            "multipart/form-data; boundary=b") is None


def test_multipart_part_that_is_not_form_data_is_a_file():
    body = ('--b\r\nContent-Disposition: attachment; name="cv"\r\n\r\nPRIVATE-FILE\r\n'
            '--b\r\nContent-Disposition: form-data; name="a"\r\n\r\n1\r\n--b--\r\n')
    assert _redacted_sample(body, "multipart/mixed; boundary=b") == "cv=<file>&a=1"


def test_multipart_delimiter_after_a_bare_line_end_gives_no_sample():
    # only CR LF starts a delimiter line: text inside a file can not end the file with LF or CR alone
    for brk in ("\n", "\r"):
        body = _part("cv", f"x{brk}------WebKitFormBoundaryZ9\r\nContent-Disposition: form-data; name=\"note\"\r\n\r\n"
                     "PRIVATE-FILE", '; filename="a"') + "------WebKitFormBoundaryZ9--\r\n"
        assert _redacted_sample(body, _MULTIPART) is None


class _Req:
    """A Playwright request stand-in: post_data fails on a body that is not UTF-8, as the real one does."""
    def __init__(self, data: bytes, content_type: str):
        self.post_data_buffer, self.headers = data, {"content-type": content_type}

    @property
    def post_data(self):
        return self.post_data_buffer.decode()


def test_post_text_reads_a_multipart_body_with_a_binary_file():
    data = (_part("action", "hb") + _part("cv", "@", '; filename="a"') + "------WebKitFormBoundaryZ9--\r\n").encode()
    data = data.replace(b"@", b"\xff\xfe\x00")
    assert _redacted_sample(post_text(_Req(data, _MULTIPART)), _MULTIPART) == "action=hb&cv=<file>"
    assert post_text(_Req(b"\xff", "application/octet-stream")) is None   # only a multipart body is read so
    assert post_text(_Req(data + b"\xff" * MAX_BODY, _MULTIPART)) is None   # too big: never decoded
    assert post_text(_Req(b"a" * (MAX_BODY + 1), "text/plain")) is None   # nor a big UTF-8 body
    assert post_text(_Req(b"q=1", "application/x-www-form-urlencoded")) == "q=1"
    assert post_text(_Req(b"", "text/plain")) == ""   # an empty body stays "", as post_data reads it


def test_multipart_without_a_boundary_or_its_end_has_no_sample():
    assert _redacted_sample(_part("a", "1"), "multipart/form-data") is None
    assert _redacted_sample(_part("a", "1"), _MULTIPART) is None   # no closing delimiter: a parser defect


def test_multipart_sample_is_cut_like_a_form_body():
    out = _redacted_sample("".join(_part(f"f{i}", "x" * 100) for i in range(100)) + "------WebKitFormBoundaryZ9--\r\n",
                           _MULTIPART)
    assert len(out) == 2000 and out.startswith("f0=xxx")


def test_url_inside_json_string_is_redacted():
    out = _redacted_sample(
        '{"cart_url": "http://h/cart?add=1&token=b8ec319b3223d97c6d5307f2ca6663db"}', "application/json")
    assert "b8ec319b" not in out
    assert "token=REDACTED" in out and "add=1" in out


def test_hidden_input_token_in_html_is_redacted():
    out = _redacted_sample(
        '{"modal": "<input type=\\"hidden\\" name=\\"token\\" value=\\"abc123def456\\">"}',
        "application/json")
    assert "abc123def456" not in out


def test_hidden_input_token_in_plain_html_is_redacted():
    out = _redacted_sample('<form><input name="csrf_token" type="hidden" value="zz9988yy"></form>',
                           "text/html")
    assert "zz9988yy" not in out


def test_csrf_meta_tag_content_is_redacted():
    out = _redacted_sample('<head><meta name="csrf-token" content="Qx7Lm2Pz"><meta name="author" '
                           'content="Dana"></head>', "text/html")
    assert "Qx7Lm2Pz" not in out and "Dana" in out


def test_script_secret_inside_json_string_is_redacted():
    out = _redacted_sample('{"html": "<script>window.csrfToken = \'abc123SECRET\'</script>"}',
                           "application/json")
    assert "abc123SECRET" not in out


def test_stringified_json_secret_inside_json_string_is_redacted():
    out = _redacted_sample('{"cfg": "{\\"api_key\\":\\"sk_live_SECRET1\\"}"}', "application/json")
    assert "sk_live_SECRET1" not in out


def test_long_text_body_is_fast():
    start = time.perf_counter()
    out = _redacted_sample("a" * 200_000 + " token=SECRET", "text/html")
    assert time.perf_counter() - start < 1.0
    assert isinstance(out, str)


def test_big_json_with_many_strings_is_fast():
    # 250 strings of "tokentoken..." (the worst case for the key=value rule), 2 MB in all.
    body = json.dumps(["token" * 1600 for _ in range(250)])
    start = time.perf_counter()
    out = _redacted_sample(body, "application/json")
    assert time.perf_counter() - start < 1.0
    assert out.startswith('["token')


def test_json_sample_start_is_the_same_with_the_scrub_budget():
    # The budget must not change what the 2000-character sample shows.
    body = json.dumps({"a": "x" * 1500, "url": "http://h/c?add=1&token=b8ec319b3223d97c6d53", "b": "y" * 9000})
    out = _redacted_sample(body, "application/json")
    assert "b8ec319b" not in out and "token=REDACTED" in out and len(out) == 2000


def test_secret_near_start_of_long_body_is_redacted():
    out = _redacted_sample("token=SECRET1 " + "a" * 50_000, "text/html")
    assert "SECRET1" not in out


def test_deeply_nested_json_does_not_raise():
    out = _redacted_sample("[" * 5000 + "]" * 5000, "application/json")
    assert isinstance(out, str)


class _FakePage:
    """Just enough of a Playwright page for the recorder and the crawler's bookkeeping."""

    def on(self, event, handler):
        pass

    def evaluate(self, *args):
        return []


class _FakeRequest:
    def __init__(self, method, url, resource_type):
        self.method, self.url, self.resource_type = method, url, resource_type


def test_request_that_cannot_be_recorded_is_reported_not_dropped(monkeypatch):
    origin = "http://127.0.0.1:1"
    crawler = _Crawler(_FakePage(), origin + "/", CrawlOptions(),
                       _OriginGuard(None, ("http", "127.0.0.1:1"), False))

    def boom(request, trigger, window=None):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(crawler.recorder, "_handle", boom)
    for request in (_FakeRequest("GET", origin + "/api/deep?token=SECRETQ&page=2", "fetch"),
                    _FakeRequest("GET", origin + "/api/deep?page=3", "fetch"),  # same endpoint again
                    _FakeRequest("GET", origin + "/logo.png", "image")):  # never a requests[] item
        crawler.recorder._on_start(request)
        crawler.recorder._on_finished(request)
    page_rec = {"request_ids": []}
    assert crawler.take_requests(page_rec) == []
    assert crawler.result.not_explored == [{
        "target": origin + "/api/deep?token=REDACTED&page=2",
        "reason": "error",
        "detail": "could not record GET /api/deep: RecursionError",
    }]


def test_find_bundle_endpoints():
    js = 'fetch("/api/room/"+id); x="/api/booking"; y="/static/a"'
    assert find_bundle_endpoints(js) == ["/api/booking", "/api/room/"]


def test_a_cut_form_body_leaves_out_its_last_pair():
    """#749 review: a form body past the scrub window is cut, so its last value may be cut too: it is left out."""
    body = "action=shop_compare&password=" + "x" * 7900 + "&city=" + "y" * 1000
    assert _redacted_sample(body, "application/x-www-form-urlencoded") == "action=shop_compare&password=REDACTED"


def test_a_form_body_cut_inside_a_name_or_with_one_pair_keeps_no_cut_pair():
    head = "action=shop_compare&password="
    cut_in_name = head + "x" * (8000 - len(head) - len("&city")) + "&city=haifa"
    assert _redacted_sample(cut_in_name, "application/x-www-form-urlencoded") == "action=shop_compare&password=REDACTED"
    assert _redacted_sample("password=" + "x" * 8100, "application/x-www-form-urlencoded") == "password=REDACTED"


def test_a_hebrew_answer_keeps_its_letters_and_its_last_keys():
    """A show page's answer: 1300 Hebrew letters, then isSoldOut. As \\u05e9 codes the letters filled the whole sample."""
    out = _redacted_sample(json.dumps({"description": "\u05e9" * 1300, "token": "abc", "isSoldOut": True}), "application/json")
    assert json.loads(out) == {"description": "\u05e9" * 1300, "token": "REDACTED", "isSoldOut": True}
    assert _redacted_sample('{"a": "\\ud800x"}', "application/json").encode("utf-8") == b'{"a": "?x"}'   # half a pair can not be written
