"""The owner's permission for the check: a site other than localhost may be opened only with a site record.

The record is the shared one (`webmcp_forge_schema.permission`, ticket #142; the scanner and the explorer read it too):

    {"site": "https://tickets.example.com", "approved_by": "Dana Levi", "date": "2026-10-22",
     "scope": "read", "never_touch": ["/admin"]}

Only the first three fields are needed. The check only ever reads, so `scope` (read or write) does not matter to it.
`never_touch` does: a page or a read address under one of those paths is not opened or called.

In the cloud job the record is the `permission` object inside the site's drift file; on a laptop it can also be a
separate file (`--permission FILE`). This module only turns the shared code's `PermissionDenied` into `InputError`
(a bad file or missing permission, exit code 2) and decides what localhost needs.
"""
from __future__ import annotations

from typing import Any

from webmcp_forge_schema.permission import LOCAL_HOSTS, PermissionDenied, check_record, is_never_touch, load_permission

__all__ = ["InputError", "LOCAL_HOSTS", "is_never_touch", "read_permission_file", "require_permission"]


class InputError(ValueError):
    """Something the person who started the check got wrong (a bad file, a missing permission). Exit code 2."""


def read_permission_file(path, site_url: str) -> dict[str, Any] | None:
    """A permission file read with the shared loader: the record, or `None` for localhost without a file."""
    try:
        return load_permission(path, site_url)
    except PermissionDenied as error:
        raise InputError(str(error)) from None


def require_permission(record: Any, site_url: str) -> dict[str, Any] | None:
    """The site record for `site_url`, or `None` for localhost with no record (nothing is needed there).

    A record given for localhost is checked and used too (its `never_touch` applies). Raises `InputError` when the site is
    not local and the record is missing, incomplete, or for another site."""
    try:
        if record is not None:
            return check_record(record, site_url)
        return load_permission(None, site_url)
    except PermissionDenied as error:
        if record is not None:
            raise InputError(str(error)) from None
        raise InputError(f"{site_url} is not localhost, so the check needs the owner's permission record (the site record): "
                         "pass --permission FILE, or put it under `permission` in the drift file") from None
