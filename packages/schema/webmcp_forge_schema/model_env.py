"""The old .env names of WEBMCP_FORGE_MODEL and WEBMCP_FORGE_PROVIDER, for the error when no model is given (#594).

Since #571 the code reads only WEBMCP_FORGE_MODEL and WEBMCP_FORGE_PROVIDER. A person who did not rename the
old names in .env got only "model id required", with no hint why. The old values are never read.
"""
from __future__ import annotations

import os
from collections.abc import Mapping

OLD_NAMES = {f"{old}_{part}": f"WEBMCP_FORGE_{part}"
             for old in ("MANIFEST_CREATOR", "TOOL_CREATOR") for part in ("MODEL", "PROVIDER")}


def with_old_names(message: str, env: Mapping[str, str] = os.environ) -> str:
    """`message`, plus one hint for each old name that is set in `env`."""
    found = [f"your environment has {old}, the old name: rename it to {new}" for old, new in OLD_NAMES.items() if old in env]
    return f"{message}; {'; '.join(found)} (packages/README.md)" if found else message
