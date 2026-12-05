"""Addresses the check never talks to: the ones where a cloud machine keeps its keys.

Example: on an AWS machine `http://169.254.169.254/` (and for a container task `http://169.254.170.2/`) answers with
instance details, and the newer IPv6 address `fd00:ec2::254` does the same. A customer's page is someone else's
JavaScript, so it must never be able to ask them. This blocks them by their number (the browser guard in `browser.py`,
and the loader and manifest fetches in `sources.py`).

Known limit: a *name* that resolves to such an address (DNS rebinding) is not caught here, because the browser does its
own name lookup. On Fargate the keys sit behind a path with a secret id that a page cannot know, and the task role is
small (see `infrastructure/terraform/drift.tf`); that is what limits the harm.
"""
from __future__ import annotations

import ipaddress

_AWS_IPV6_METADATA = ipaddress.ip_network("fd00:ec2::/32")


def is_metadata_address(host: str) -> bool:
    """A link-local address (169.254.x.x, fe80::), or AWS's IPv6 metadata range, also written as an IPv4-mapped IPv6 address."""
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_link_local or (isinstance(address, ipaddress.IPv6Address) and address in _AWS_IPV6_METADATA)
