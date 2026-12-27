"""Request bodies, read the same way by the scanner, the explorer and webmcp-forge-try.

Example: the laptop shop's compare sends FormData, a multipart body. `multipart_pairs` reads it as
[("action", "shop_compare"), ("ids", "2101,3202"), ("cv", None)]: a file part's value is None, so its
content can never be kept or compared. `post_text` reads a Playwright request's body as text (it
needs no import of Playwright).
"""
from __future__ import annotations

import email
import email.policy
import re

MAX_BODY = 2_000_000


def media_type(content_type: str | None) -> str:
    """`multipart/form-data` of `multipart/form-data; boundary=x`, lower case ("" for None)."""
    return (content_type or "").split(";", 1)[0].strip().lower()


FORM_MEDIA = ("application/x-www-form-urlencoded", "multipart/form-data")


def is_form_body(content_type: str | None) -> bool:
    """A body of form fields: urlencoded or multipart. The loader sends such a call as `encoding: "form"` (urlencoded,
    it has no multipart), which a server that reads form fields (PHP's $_POST, admin-ajax.php) reads the same way."""
    return media_type(content_type) in FORM_MEDIA


def multipart_pairs(body: str, content_type: str | None, strict: bool = False) -> list[tuple[str, str | None]] | None:
    """(name, value) of each part of a multipart body, in order, read as MIME (the standard library's parser: a
    delimiter only at a line start, the epilogue ignored); a part with no name is left out. A file part's value is
    None: a part that is not form-data (an attachment), has a file name, a Content-Type or Content-Transfer-Encoding
    of its own (a blob, an encoded value the scrub can not read), parts inside it, or two Content-Disposition headers.
    Its file name and content are never kept. None (fail closed) without a boundary, when the body can not be read,
    when the boundary text follows a bare LF or CR (the parser takes it as a delimiter, a browser never writes one:
    text inside a file could make a field), or when the parser reports a defect of the message (a missing closing
    delimiter), of a part (headers it could not read) or of a part's first Content-Disposition (one it had to
    repair; Chrome writes one only for a field name that ends in a backslash). Assumed: a browser picks a boundary
    that no file holds, so a delimiter line inside a file can not be told from a real one. `strict` (a `read_posts`
    rule, #712): also None when text other than white space follows the close delimiter (PHP reads a part there)."""
    # shortcut: thousands of tiny parts take seconds to read (20,000: 2.4 s); cap the parts if a site sends that.
    try:
        msg = email.message_from_string(f"Content-Type: {content_type}\r\n\r\n{body}", policy=email.policy.HTTP)
        if (not msg.is_multipart() or msg.defects
                or re.search(r"(?:(?<!\r)\n|\r(?!\n))--" + re.escape(msg.get_boundary()), body)):
            return None
        if strict and (msg.epilogue or "").strip():
            return None
        pairs = []
        for part in msg.iter_parts():
            if part.defects:
                return None  # part headers the parser could not read
            disposition = part.get_all("content-disposition") or []
            if not disposition:
                continue
            head = disposition[0]  # the parsed header, not get_param (#730 review)
            params = head.params
            if head.defects or '"' in str(params.get("name", "")):
                return None  # a header the parser had to repair (a browser leaves a backslash in a name as it is)
            if params.get("name") is None:
                continue
            file = (head.content_disposition != "form-data" or len(disposition) > 1 or part.is_multipart()
                    or part.get("content-type") is not None or part.get("content-transfer-encoding") is not None
                    or any(k.lower().startswith("filename") for k in params))
            pairs.append((params["name"], None if file else str(part.get_payload())))
        return pairs
    except Exception:  # a body the parser refuses: no sample
        return None


def post_text(request) -> str | None:
    """A Playwright request's body as text, UTF-8 as `post_data` reads it; None when it has none, it can not be read,
    or it is over MAX_BODY bytes (no sample anyway, so never decoded). A multipart body with a binary file is not
    UTF-8 (#730): its bad bytes are replaced (the text parts are UTF-8, and a file part is never kept)."""
    try:
        data = request.post_data_buffer
        if not data:
            return request.post_data  # no body (None), or an empty one ("")
        if len(data) > MAX_BODY:
            return None
        try:
            return data.decode()
        except UnicodeDecodeError:
            if media_type(request.headers.get("content-type")).startswith("multipart/"):
                return data.decode("utf-8", errors="replace")
    except Exception:
        pass
    return None
