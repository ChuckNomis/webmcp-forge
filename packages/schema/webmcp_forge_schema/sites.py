"""One rule for "the same site" (#327, #329): `api2.lakeside.example.com` is the same site as
`www.lakeside.example.com` (same registrable domain by the public suffix list, same scheme).

A tool may call a host of its own site by writing the full URL in `request.path`:

    split_target("https://api2.example.com/api/s")   # ("https://api2.example.com", "/api/s")
    split_target("/api/s")                      # ("", "/api/s")

The agent, the publisher and the checks share these helpers; the loader needs nothing but the
origin in the manifest's `endpoint_allowlist`.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit

from publicsuffixlist import PublicSuffixList

_PSL = PublicSuffixList()  # the list ships inside the package: nothing is downloaded
_ABSOLUTE = re.compile(r"^(https?://[^/?#]*)(.*)$", re.IGNORECASE | re.DOTALL)


def _site(url: str) -> tuple[str, str] | None:
    """(scheme, registrable domain) of a URL, or None for an IP address or a host that is itself a
    public suffix (`gov.uk`, `localhost`)."""
    p = urlsplit(url)
    host = (p.hostname or "").rstrip(".")  # the DNS trailing dot: `127.0.0.1.` is an IP address too
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    domain = _PSL.privatesuffix(host)
    return (p.scheme.lower(), domain) if domain else None


def same_site(url: str, start: str) -> bool:
    """`api2.lakeside.example.com` is the same site as `www.lakeside.example.com`; two towns under
    `gov.uk`, two `github.io` pages, two IP addresses or two ports of localhost are not."""
    site = _site(url)
    return site is not None and site == _site(start)


def split_target(path: str) -> tuple[str, str]:
    """(origin, path) of a tool's `request.path`: origin is "" for a plain path, else the text before
    the first "/" of a full URL, as written (the validator checks it is a clean origin)."""
    m = _ABSOLUTE.match(path or "")
    return (m.group(1), m.group(2) or "/") if m else ("", path)


_CLEAN_ORIGIN = re.compile(r"^https?://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(?::([1-9][0-9]{0,4}))?$")


def is_clean_origin(origin: str) -> bool:
    """An origin written exactly as the browser writes it (the loader compares the text): lower case,
    no login, path or placeholder, a port from 1 to 65535 without leading zeros, and no default port."""
    m = _CLEAN_ORIGIN.match(origin)
    if not m:
        return False
    port = int(m.group(2)) if m.group(2) else None
    return port is None or (port <= 65535 and (origin.startswith("https") and port != 443 or origin.startswith("http:") and port != 80))


def endpoint_allowlist_for(tools: list[dict[str, Any]]) -> list[str]:
    """The origins the tools' api_calls go to besides the page's own, in order of first use. Code
    fills the manifest's `endpoint_allowlist` with this, never the model."""
    found: dict[str, None] = {}
    for tool in tools:
        action = tool.get("action") or {}
        if action.get("type") == "api_call":
            origin = split_target(str((action.get("request") or {}).get("path", "")))[0]
            if origin:
                found[origin] = None
    return list(found)
