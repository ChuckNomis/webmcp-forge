from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlsplit

_DIGITS = re.compile(r"\d+")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_HEX = re.compile(r"[0-9a-fA-F]{16,}")
# "<number>-<words>[.ext]": 3-clothes, 1-1-hummingbird-printed-t-shirt.html. The words and the
# extension are kept as a shape ({id}-{slug}.html) so that two page types that both start with a
# number (a category and a product) do not become the same route.
_SLUG = re.compile(r"\d+(?:-\d+)*-[^\W\d_][\w-]*?(\.[A-Za-z0-9]{1,5})?")
# "<id>.<ending>": 1791203649557.js, 12.json. The ending is kept ({id}.js): on Shopify
# /products/<handle>.js answers JSON while /products/<handle> is the HTML page (#160).
# The agent's base_tool and validator import FILE_ENDING, so all three read an ending the same way.
FILE_ENDING = r"\.[A-Za-z][A-Za-z0-9]{0,4}"
_ENDING = re.compile(r"(.+)(" + FILE_ENDING + ")")


def _is_variable(segment: str) -> bool:
    """`segment` is decoded. A number, a UUID or a hash is an id; so is an ASCII token that mixes
    letters and digits (8+ characters: abc12345xyz). A word in another script (Hebrew תפריט,
    even with a number in it) is a word: it is a page of its own, not an id."""
    if _DIGITS.fullmatch(segment) or _UUID.fullmatch(segment) or _HEX.fullmatch(segment):
        return True
    return (
        segment.isascii()
        and len(segment) >= 8
        and any(c.isalpha() for c in segment)
        and any(c.isdigit() for c in segment)
    )


def path_template(url_or_path: str) -> str:
    """The route of a URL: ids become {id}, {id2}, ...; everything else is kept as written.

    Each segment is judged decoded (`%D7%AA%D7%A4...` is the Hebrew word תפריט, `%20` a space),
    but written back as it was, still encoded: /he/%D7%AA%D7%A4%D7%A8%D7%99%D7%98 stays as it is
    (it used to become /he/{id}, because the encoded text mixes letters and digits)."""
    path = urlsplit(url_or_path).path or "/"
    out: list[str] = []
    count = 0
    for segment in path.split("/"):
        plain = unquote(segment)
        slug = _SLUG.fullmatch(plain) if segment else None
        ending = _ENDING.fullmatch(plain) if segment and not slug else None
        # A segment with an ending is judged by the part before it only: abc12.js and page2.html
        # are names, not ids, even though the whole text mixes letters and digits.
        variable = _is_variable(ending.group(1)) if ending else bool(segment) and _is_variable(plain)
        if not variable:
            ending = None
        if slug or variable:
            count += 1
            n = "" if count == 1 else str(count)
            out.append(f"{{id{n}}}-{{slug{n}}}{slug.group(1) or ''}" if slug
                       else f"{{id{n}}}{ending.group(2)}" if ending else f"{{id{n}}}")
        else:
            out.append(segment)
    return "/".join(out) or "/"


def dedupe_key(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{path_template(url)}"


def split_query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query, keep_blank_values=True)
