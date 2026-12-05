"""How the guard reads a URL path, so a refused path cannot hide behind another spelling.

Example:
    norm_path("//Contact;x/a/%2e%2e/%73end/")      # "/contact/send"
    url_paths("https://shop.test/checkout%2f..%2fsafe")
    # ("/safe", "/checkout/../safe"): .. resolved, and kept (some routers do not resolve it)

Used for checkout paths and --never-send paths (guard.py) and for the forms a seed tagged
irreversible (irreversible.py), on both sides: the path that is refused and the request's path.
Over-blocking a path a server reads literally (a case-sensitive path, a real ;param) is the
accepted cost: a write the guard refuses by mistake ends one flow; a write it lets through by
mistake can place an order.
"""
from __future__ import annotations

from urllib.parse import unquote, urlsplit

MAX_DECODES = 5   # %2563 -> %63 -> c: a server stack may decode more than once


def segments(path: str) -> list[str]:
    """A path's segments the way many servers read them: %-decoded until nothing changes, lower
    case, a backslash read as a slash, empty segments (//), "." and each segment's ;params dropped.
    ".." is kept (see resolved). Raises ValueError if the path still changes after MAX_DECODES
    decodes: the caller refuses what it cannot read."""
    for _ in range(MAX_DECODES):
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    else:
        if unquote(path) != path:
            raise ValueError(f"still %-encoded after {MAX_DECODES} decodes")
    out = []
    for seg in path.lower().replace("\\", "/").split("/"):
        seg = seg.split(";", 1)[0]
        if seg not in ("", "."):
            out.append(seg)
    return out


def resolved(segs: list[str]) -> list[str]:
    """The segments with each ".." removing the one before it (never above the root)."""
    out: list[str] = []
    for seg in segs:
        if seg != "..":
            out.append(seg)
        elif out:
            out.pop()
    return out


def norm_path(path: str) -> str:
    """A path as segments() reads it, with .. resolved. Used for --never-send paths and request
    paths alike. Example: norm_path("//Contact;x/a/%2e%2e/%73end/") == "/contact/send"."""
    return "/" + "/".join(resolved(segments(path)))


def url_segments(url: str) -> tuple[list[str], list[str]] | None:
    """A request's path segments read two ways: with .. resolved, and with it kept, because some
    routers resolve ".." and others do not (Starlette reads /checkout/../safe as below /checkout).
    A refused path in either one is refused. None if the URL cannot be read (also a path still
    %-encoded after MAX_DECODES decodes). urlsplit keeps every segment's ;params (urlparse would
    cut the last one)."""
    try:
        segs = segments(urlsplit(url).path)
    except ValueError:
        return None
    return resolved(segs), segs


def url_paths(url: str) -> tuple[str, str] | None:
    """url_segments as two paths: ("/a/b", "/x/../a/b"), or None if the URL cannot be read."""
    both = url_segments(url)
    if both is None:
        return None
    return "/" + "/".join(both[0]), "/" + "/".join(both[1])
