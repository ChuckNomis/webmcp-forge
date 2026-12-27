"""The site record: the owner's permission file, shared by the scanner and the explorer.

Example file (only the first three fields are required; an old three-field file means read scope):
    {"site": "https://tickets.example.com", "approved_by": "Dana Levi", "date": "2026-10-22",
     "scope": "write", "contact": "dana@tickets.example.com",
     "main_jobs": ["order tickets", "buy a gift card"], "never_touch": ["/admin"],
     "read_posts": ["/api/events/search", {"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}}]}

localhost and 127.0.0.1 need no file. Any other host needs one that names the same site, and a
scan that writes (needs_write=True) needs `"scope": "write"`. Fields are checked against
site-record.schema.json.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlparse, urlsplit

from . import validate_doc
from .bodies import MAX_BODY, media_type, multipart_pairs
from .paths import norm_path, url_paths
from .sites import same_site

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class PermissionDenied(Exception):
    pass


def _host(url: str) -> str:
    try:
        h = (urlparse(url if "//" in url else "//" + url).hostname or "").lower()
    except ValueError:      # for example http://[oops: no host
        return ""
    return h[4:] if h.startswith("www.") else h


def load_permission(path: Path | None, site_url: str, needs_write: bool = False) -> dict | None:
    """The record (`scope` filled in), or None for localhost without a file. A file given for
    localhost is checked and used too. Raises PermissionDenied."""
    host = _host(site_url)
    if path is None:
        if host in LOCAL_HOSTS:
            return None
        raise PermissionDenied(f"{host} is not localhost: --permission <file> is required")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PermissionDenied(f"cannot read permission file {path}: {e}") from e
    return check_record(data, site_url, needs_write)


def check_record(data: object, site_url: str, needs_write: bool = False) -> dict:
    """A record that is already read (the content of a permission file, or the `permission` of the drift check's
    site file): checked against the schema and against `site_url`, with `scope` filled in. Raises PermissionDenied."""
    host = _host(site_url)
    if not isinstance(data, dict):
        raise PermissionDenied("permission file must be a JSON object")
    if errors := validate_doc("site-record", data):
        raise PermissionDenied(f"permission file is not valid: {'; '.join(errors)}")
    for key in ("never_touch", "read_posts"):
        try:
            for p in data.get(key, ()):
                norm_path(p["path"] if isinstance(p, dict) else p)
        except ValueError as e:
            raise PermissionDenied(f"permission file: a {key} path cannot be read: {e}") from e
    if _host(data["site"]) != host:
        raise PermissionDenied(f"permission file is for {data['site']}, not {host}")
    record = {"scope": "read", **data}
    if needs_write and record["scope"] != "write":
        raise PermissionDenied('this scan writes: the permission file needs "scope": "write"')
    return record


def is_never_touch(paths: tuple[str, ...], url: str) -> bool:
    """Is the URL's path one of `paths` or below one? Both sides are read with paths.py (case,
    %-encoding, //, ;params, backslash and .. ignored; the request's .. read resolved and kept), so
    /ADMIN/, /%61dmin and /x/../admin all match "/admin". A path that cannot be read counts as a match."""
    if not paths:
        return False
    read = url_paths(url)
    if read is None:
        return True
    wanted = [norm_path(p) for p in paths]
    return any(p == "/" or r == p or r.startswith(p + "/") for p in wanted for r in read)


def may_reach_never_touch(paths: tuple[str, ...], path: str) -> bool:
    """A tool's root-relative request path (not a full URL) that is, or may be, under one of `paths`.
    A path that is not root-relative (a full URL, //host/...) cannot be read here: refused. A
    {{template}} is read as its fixed start (`/api/{{area}}` -> `/api/`): refused when a forbidden
    path is at or under that folder, because an input could fill the gap. Over-blocking is the
    accepted cost (see paths.py). Used by the publisher's owner check and the agent (#352)."""
    if not path.startswith("/") or path[1:2] in ("/", "\\"):
        return True
    folder = path.split("{", 1)[0]
    if "{" in path:
        folder = folder[: folder.rindex("/") + 1]
        return is_never_touch(paths, "http://site" + folder) or any(
            norm_path(p).startswith(norm_path(folder).rstrip("/") + "/") for p in paths)
    return is_never_touch(paths, "http://site" + path)


def _origin_key(url: str) -> tuple[str, str, int | None] | None:
    try:
        p = urlparse(url)
        port = p.port if p.port is not None else {"http": 80, "https": 443}.get(p.scheme.lower())
    except ValueError:
        return None
    return (p.scheme.lower(), (p.hostname or "").lower(), port) if p.hostname else None


# What the browser leaves as it is in a URL path (the rest is %-encoded): read_posts entries and a tool's path are
# both spelled this way before they are compared (#484)
PATH_AS_SENT = "/:@!$&'()*+,;=%[]|^"


_PERCENT_U = re.compile(r"%u([0-9a-fA-F]{4})")


def _loose(name: str) -> str:
    """A field name as a server may read it: PHP ends it at a NUL, drops leading spaces, reads `action[]` as `action`
    and "." or " " as "_"; ASP.NET ignores case and reads `%u0061` as "a". Two names that read the same here may be
    one field to the server."""
    name = _PERCENT_U.sub(lambda m: chr(int(m[1], 16)), name).split("\0", 1)[0]
    return re.sub(r"[ .]", "_", name.lstrip().split("[", 1)[0]).lower()


def _utf8(content_type: str) -> bool:
    """No charset, or exactly one that is UTF-8: the body is read here as UTF-8, and a server reads it in its charset."""
    charsets = [v.strip().strip('"').lower() for k, _, v in (p.partition("=") for p in content_type.split(";")[1:])
                if k.strip().lower() == "charset"]
    return charsets in ([], ["utf-8"])


def _body_has(field: dict, url: str, body: str | None, content_type: str | None) -> bool:
    """#712: the body (urlencoded or multipart) holds the entry's one field once, with its exact value, and the
    query does not hold it (a server may read either). Anything else, also a body that can not be read, one over
    MAX_BODY bytes, a charset that is not UTF-8 and text after a multipart body's close delimiter: False."""
    (name, value), = field.items()
    media = media_type(content_type)
    if (body is None or media not in ("application/x-www-form-urlencoded", "multipart/form-data")
            or not _utf8(content_type) or len(body) > MAX_BODY or len(body.encode("utf-8", "replace")) > MAX_BODY):
        return False
    pairs = parse_qsl(body, keep_blank_values=True) if media.startswith("application/") \
        else multipart_pairs(body, content_type, strict=True)
    try:
        query = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    except ValueError:
        return False
    if pairs is None or any(_loose(k) == _loose(name) for k, _ in query):
        return False
    return [(k, v) for k, v in pairs if _loose(k) == _loose(name)] == [(name, value)]


def is_read_post(read_posts: tuple[str | dict, ...], method: str, url: str, site_url: str,
                 body: str | None = None, content_type: str | None = None) -> bool:
    """A POST the owner named as a read (`read_posts` in the site record, #339): the URL's path, as the
    browser sends it, is exactly one of `read_posts` (no case folding, no decoding: `/API/search`,
    `/api/search;x`, `//api/search` and `/api/search/` are other paths; list each spelling the site
    uses; a non-ASCII path in the list is %-encoded first, as the browser sends it), on the site's own origin or another host of the same site (`sites.same_site`) with the same
    scheme and port. The query is ignored. Never another method. An allow rule must be exact: the
    loose paths.py reading is right for never_touch (a wider refusal is safer) but not here. The caller
    still checks never_touch and its own fixed refusals first. Example: `/api/EventBoard/he/search` on
    api2.lakeside.example.com for the site www.lakeside.example.com. An entry `{"path", "body": {field: value}}` (#712)
    also needs `body` and `content_type` (the request's) to hold that field (`_body_has`): on the laptop shop,
    `{"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}}` lets the compare go, not
    `action=add_item_to_cart` to the same path. A caller with no body (a redirect hop) passes none: no match."""
    if method.upper() != "POST" or not read_posts:
        return False
    there, home = _origin_key(url), _origin_key(site_url)
    if there is None or home is None or there[0] != home[0] or there[2] != home[2]:
        return False
    if there[1] != home[1] and not same_site(url, site_url):
        return False
    try:
        path = urlsplit(url).path  # not urlparse: it would cut a ";params" part off the path
    except ValueError:
        return False
    # a listed path is compared as the browser sends it: non-ASCII (Hebrew) %-encoded, "%" kept as it is
    sent = lambda p: path == quote(p, safe=PATH_AS_SENT)  # noqa: E731
    return any(sent(p) if isinstance(p, str) else sent(p["path"]) and _body_has(p["body"], url, body, content_type)
               for p in read_posts)
