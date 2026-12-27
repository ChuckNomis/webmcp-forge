"""The fake person the explorer types into forms. Same values on every run of one task, and
nothing real: a made-up name, an email on a test domain, a fixed phone, a valid-looking ID and a
made-up address (a form that asks for a ZIP code gets one)."""
from __future__ import annotations

_ID_BASE = "12345678"  # 8 digits; the 9th is the check digit
_PHONE = "050-0000000"


def _israeli_id_sum(digits: str) -> int:
    total = 0
    for i, ch in enumerate(digits):
        d = int(ch) * (1 if i % 2 == 0 else 2)
        total += d // 10 + d % 10
    return total


def is_valid_israeli_id(s: str) -> bool:
    """True for exactly 9 digits whose weighted digit sum (weights 1,2,1,2...) ends in 0."""
    return len(s) == 9 and s.isascii() and s.isdigit() and _israeli_id_sum(s) % 10 == 0


def make_identity(task: str, email_domain: str = "example.com") -> dict:
    check = (10 - _israeli_id_sum(_ID_BASE) % 10) % 10
    return {
        "full_name": "Sample Name",
        "email": f"scan+{task}@{email_domain}",
        "phone": _PHONE,
        "id_number": f"{_ID_BASE}{check}",
        "street": "1 Sample Street",
        "city": "Sample City",
        "zip": "12345",
    }


def is_identity_value(identity: dict, value: str) -> bool:
    """True when `value` (trimmed) equals one of the identity's values."""
    v = (value or "").strip()
    return bool(v) and any(v == str(x).strip() for x in identity.values())
