"""--retry-rejected: when the site rejects a submitted form (400 or 422) and its answer names
exactly one field, the crawler sends the form once more with another value for that field.

Example: the waitlist answers 422 `{"error": "Phone must be 10 to 15 digits"}` to the scanner's
`+972500000000`. The message names the Phone field, so the retry sends `0501234567` instead.

The new value always comes from `RETRY_VALUES`, a fixed list per field type. Text from the site
is only read to find the field; it is never typed into the form.
"""

from __future__ import annotations

import re

# Answers that mean "your input is wrong". 401/403 (a login wall), 404, 409 and 429 are not.
RETRY_STATUSES = frozenset({400, 422})

# One other value per field type. Text boxes are not here: what a site wants in free text cannot
# be guessed (length limits are --probe-limits' job).
RETRY_VALUES = {
    "tel": "0501234567",            # digits only, no plus sign or spaces
    "email": "scan@example.com",    # no "+tag" part
    "number": "1",
    "url": "https://example.org/",
    "date": "2030-02-01",
}

# A name or label shorter than this ("id", "q") is too common a word to point at one field.
_MIN_WORD = 3


def _phrases(field: dict) -> list[str]:
    """How a message may call the field: its label and its name, lower case, `_` read as a space."""
    out = []
    for text in (field.get("label"), field.get("name")):
        phrase = " ".join(str(text or "").replace("_", " ").lower().split())
        if len(phrase) >= _MIN_WORD and phrase not in out:
            out.append(phrase)
    return out


def _names(message: str, phrase: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", message) is not None


def field_named(message: str | None, fields: list[dict]) -> dict | None:
    """The one field the message names (by label or name, as a whole word), or None when it names
    none or more than one. Hidden, sensitive and password fields never count."""
    if not message:
        return None
    text = " ".join(message.replace("_", " ").lower().split())
    found = [f for f in fields
             if not f.get("hidden") and not f.get("sensitive")
             and (f.get("type") or "text").lower() not in ("hidden", "password", "file")
             and any(_names(text, p) for p in _phrases(f))]
    return found[0] if len(found) == 1 else None


def retry_value(field: dict, sent: str | None) -> str | None:
    """The value to try for this field, or None: no value for its type, or it is what was sent."""
    value = RETRY_VALUES.get((field.get("type") or "text").lower())
    return None if value is None or value == sent else value
