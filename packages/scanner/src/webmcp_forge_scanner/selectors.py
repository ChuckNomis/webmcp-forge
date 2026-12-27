from __future__ import annotations

import re

from webmcp_forge_scanner.elements import ElementInfo
from webmcp_forge_scanner.payloads import looks_secret

_TEXT_LIMIT = 50
_HEX_RUN_AFTER_PREFIX = re.compile(r"^[A-Za-z]+[-_]?(?=[0-9a-f]*\d)[0-9a-f]{5,}$", re.I)
_ATTR_LADDER = ("data-testid", "data-test", "data-cy", "data-qa", "name", "aria-label")


def is_generated_id(value: str) -> bool:
    if not value:
        return True
    if value.startswith(":") and value.endswith(":"):
        return True
    if re.match(r"^(rc|react|mui|ember|headlessui|radix|downshift|chakra|mantine)[-_:]?\d", value, re.I):
        return True
    if re.match(r"^(rc|react|headlessui|radix|downshift|chakra|mantine)[-_:]", value, re.I):
        return True
    # a run of >= 4 digits is a counter or random number (facet_input_39124_0), new on every load
    if re.search(r"\d{4,}", value):
        return True
    # letter prefix followed by a run of >= 5 hex/digit chars containing a digit (btn-8f3a2c)
    return bool(_HEX_RUN_AFTER_PREFIX.match(value))


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def candidate_selectors(el: ElementInfo) -> list[str]:
    """Selector ladder for `el`. A credential-looking value never becomes part of a rung;
    such a rung is dropped and the ladder continues with the next one."""
    out: list[str] = []
    for attr in _ATTR_LADDER:
        value = el.attrs.get(attr)
        if value and not looks_secret(value):
            out.append(f"[{attr}={quote(value)}]")
    ident = el.attrs.get("id")
    if (ident and not is_generated_id(ident) and re.fullmatch(r"[A-Za-z_][\w-]*", ident)
            and not looks_secret(ident)):
        out.append(f"#{ident}")
    full_text = " ".join(el.text.split())
    text = full_text[:_TEXT_LIMIT].strip()
    # test the untruncated text: truncation can cut a secret below the detector's length
    if text and not looks_secret(full_text):
        out.append(f"{el.tag}:has-text({quote(text)})")
    return out
