"""The drift file: what the check needs to know about one site that the manifest does not say.

Example (`examples/golden-fork-local.drift.json`):

    {
      "site_id": "golden-fork-local",
      "site": "http://localhost:8090",
      "pages": {"/menu/{id}-{slug}": "/menu/1-margherita"},
      "samples": {"suggest_menu_items": {"q": "pizza"}}
    }

- `site_id`: the manifest's site id.
- `site`: the address of the live site (scheme and host, no path).
- `manifest` (optional): where to read the manifest, a path or an https address. Default: the CDN's
  `manifests/<site_id>.json`.
- `permission` (needed for any site but localhost): `{"site", "approved_by", "date"}` (see `permission.py`).
- `pages` (optional): a real page for each route that has a `{placeholder}` in the manifest's `available_on`.
- `samples` (optional): the saved input to call each read-only tool with, by tool name.
- `ignore_selectors` (optional): selectors to leave out, by tool name, written as the report names them
  (`"field city"`, `"form"`, `"step 3 (click)"`). For a field the page only adds after another choice, which the
  check cannot see without clicking.

Samples live here and not in the manifest because the manifest is public (it is served to every visitor and agent),
while a sample is a value only the check needs. Never put a real person's details or a password in a sample.
In the cloud job this file sits in the drift bucket as `sites/<site_id>.json`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from webmcp_forge_drift.permission import InputError

SITE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")      # the same rule as the publisher's and the agent's
KNOWN_KEYS = {"site_id", "site", "manifest", "permission", "pages", "samples", "ignore_selectors"}
MAX_BYTES = 200_000


@dataclass(frozen=True)
class DriftFile:
    site_id: str
    site: str
    manifest: str | None = None
    permission: dict[str, Any] | None = None
    pages: dict[str, str] = field(default_factory=dict)
    samples: dict[str, dict[str, Any]] = field(default_factory=dict)
    ignore_selectors: dict[str, list[str]] = field(default_factory=dict)


def check_site_id(value: Any) -> str:
    if not isinstance(value, str) or not SITE_ID_RE.fullmatch(value):
        raise InputError(f"site id {value!r} is not safe: use 1 to 63 lower-case letters, digits and dashes, starting with a letter or digit")
    return value


def site_origin(value: Any) -> str:
    """`http://localhost:8090` from the `site` text: a scheme and a host (and port), nothing else."""
    try:
        parts = urlsplit(value) if isinstance(value, str) else None
        bad = (parts is None or parts.scheme not in ("http", "https") or not parts.hostname
               or parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password)
    except ValueError:               # for example http://[oops
        bad = True
    if bad:
        raise InputError(f"the site address {value!r} must be like https://example.com (a scheme and a host, no path)")
    return f"{parts.scheme}://{parts.netloc}"


def _page(value: Any, what: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"/(?![/\\])\S*", value):
        raise InputError(f"{what} must be a path that starts with one /, got {value!r}")
    return value


def parse_drift_file(text: str | bytes, *, expect_site_id: str | None = None) -> DriftFile:
    """Read and check a drift file. Raises `InputError` with one sentence about what is wrong."""
    if len(text) > MAX_BYTES:
        raise InputError(f"the drift file is bigger than {MAX_BYTES} bytes")
    try:
        data = json.loads(text)
    except ValueError as error:
        raise InputError(f"the drift file is not valid JSON: {error}") from None
    if not isinstance(data, dict):
        raise InputError("the drift file must be a JSON object")
    unknown = sorted(set(data) - KNOWN_KEYS)
    if unknown:
        raise InputError(f"the drift file has unknown keys {unknown} (known: {sorted(KNOWN_KEYS)}): a typo would silently drop a sample")
    site_id = check_site_id(data.get("site_id"))
    if expect_site_id is not None and site_id != expect_site_id:
        raise InputError(f"the drift file is for {site_id!r}, not {expect_site_id!r}")
    pages = data.get("pages", {})
    if not isinstance(pages, dict):
        raise InputError("`pages` must be an object: route -> a real page path")
    samples = data.get("samples", {})
    if not isinstance(samples, dict) or not all(isinstance(name, str) and isinstance(value, dict) for name, value in samples.items()):
        raise InputError("`samples` must be an object: tool name -> the input object to call it with")
    ignore = data.get("ignore_selectors", {})
    if not isinstance(ignore, dict) or not all(isinstance(name, str) and isinstance(labels, list) and all(isinstance(label, str) for label in labels)
                                               for name, labels in ignore.items()):
        raise InputError("`ignore_selectors` must be an object: tool name -> a list of labels such as \"field city\" or \"step 3 (click)\"")
    manifest = data.get("manifest")
    if manifest is not None and not (isinstance(manifest, str) and manifest.strip()):
        raise InputError("`manifest` must be a path or an https address")
    permission = data.get("permission")
    if permission is not None and not isinstance(permission, dict):
        raise InputError("`permission` must be an object: site, approved_by, date")
    return DriftFile(
        site_id=site_id,
        site=site_origin(data.get("site")),
        manifest=manifest,
        permission=permission,
        pages={_page(route, "a route in `pages`"): _page(path, f"the page for {route!r}") for route, path in pages.items()},
        samples=dict(samples),
        ignore_selectors={name: list(labels) for name, labels in ignore.items()},
    )
