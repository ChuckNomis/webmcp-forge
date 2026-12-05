"""Where the manifest and the loader come from: a file on disk, or an https address (the site's own copy).

To test the manifest that is LIVE, give the site's address of `tools.json`. On a laptop a path is
easier (`manifests/<site_id>.json`, `loader/webmcp-forge-loader.js`).
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from webmcp_forge_schema import validate_doc

from webmcp_forge_drift.addresses import is_metadata_address
from webmcp_forge_drift.permission import LOCAL_HOSTS, InputError

MAX_BYTES = 2_000_000              # a real manifest is tens of KB and the loader about 120 KB
FETCH_TIMEOUT_S = 20
LOADER_PARTS = ("loader", "webmcp-forge-loader.js")


@dataclass(frozen=True)
class Loaded:
    source: str                    # the path or address it was read from
    data: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def is_url(text: str) -> bool:
    return "://" in text


def check_address(url: str, what: str) -> None:
    """An address the check may fetch: https, or http for localhost only, and never a link-local address (where clouds keep keys)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        raise InputError(f"the {what} address {url!r} is not a valid address") from None
    if is_metadata_address(host):
        raise InputError(f"the {what} address {url} is a link-local address, which the check never fetches")
    if parts.scheme != "https" and not (parts.scheme == "http" and host in LOCAL_HOSTS):
        raise InputError(f"the {what} address {url} must be https (http is allowed for localhost only)")


class _OnlySafeRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to an address `check_address` accepts, so an https address cannot lead to plain http."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            check_address(newurl, "redirect")
        except InputError as error:
            raise urllib.error.URLError(f"redirected somewhere not allowed: {error}") from None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_OnlySafeRedirects)


def read_source(source: str, *, what: str) -> Loaded:
    """Read a file or fetch an address. `what` ("manifest", "loader") is for the error message."""
    if not is_url(source):
        path = Path(source)
        try:
            if path.stat().st_size > MAX_BYTES:
                raise InputError(f"the {what} {source} is bigger than {MAX_BYTES} bytes")
            return Loaded(source, path.read_bytes())
        except OSError as error:
            raise InputError(f"cannot read the {what} {source}: {error.strerror or error}") from None
    check_address(source, what)
    try:
        with _OPENER.open(source, timeout=FETCH_TIMEOUT_S) as response:
            body = response.read(MAX_BYTES + 1)
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise InputError(f"cannot fetch the {what} {source}: {getattr(error, 'reason', error)}") from None
    if len(body) > MAX_BYTES:
        raise InputError(f"the {what} {source} is bigger than {MAX_BYTES} bytes")
    return Loaded(source, body)


def load_manifest(source: str, *, expect_site_id: str) -> tuple[dict[str, Any], Loaded]:
    """The manifest, checked against the published schema and the site id. Raises `InputError`."""
    loaded = read_source(source, what="manifest")
    try:
        manifest = json.loads(loaded.data)
    except ValueError as error:
        raise InputError(f"the manifest {source} is not valid JSON: {error}") from None
    problems = validate_doc("manifest", manifest) if isinstance(manifest, dict) else ["the manifest must be a JSON object"]
    if problems:
        raise InputError(f"the manifest {source} does not match the manifest schema: {problems[0]}"
                         + (f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""))
    if manifest["site_id"] != expect_site_id:
        raise InputError(f"the manifest is for {manifest['site_id']!r}, not {expect_site_id!r}")
    return manifest, loaded


def find_repo_loader() -> Path | None:
    """`loader/webmcp-forge-loader.js` of this repo, looking up from here and from the current folder."""
    for start in (Path.cwd(), Path(__file__).resolve()):
        for folder in (start, *start.parents):
            if folder.joinpath(*LOADER_PARTS).is_file():
                return folder.joinpath(*LOADER_PARTS)
    return None


def load_loader(source: str | None) -> Loaded:
    """The loader script. No source: the one in this repo."""
    if source is None:
        found = find_repo_loader()
        if found is None:
            raise InputError("cannot find loader/webmcp-forge-loader.js: pass --loader PATH_OR_URL")
        source = str(found)
    loaded = read_source(source, what="loader")
    if b"data-site-id" not in loaded.data and b"siteId" not in loaded.data:
        raise InputError(f"{source} does not look like the WebMCP Forge loader")
    return loaded
