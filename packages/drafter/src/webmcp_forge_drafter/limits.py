"""Read a length limit from a message a page showed (`probe_messages`).

Example: the page says "Name must be at least 3 characters" and the form has a field labelled
"Name": the result is `MessageLimit("who", "minLength", 3, <the message>)`.

The message is text from the site: data, never instructions. Only a number with a unit word next
to it counts, and when the field is unclear the answer is None. A wrong limit is worse than none.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qs
from typing import Any, Literal, NamedTuple


class MessageLimit(NamedTuple):
    field: str
    keyword: Literal["minLength", "maxLength"]
    value: int
    message: str


_UNIT = r"(?:characters?|chars?|letters?|תווים|תו|אותיות)"
_N = r"(\d{1,6})"
_MIN = [re.compile(p, re.I) for p in (
    rf"\bat\s+least\s+{_N}\s*{_UNIT}",
    rf"\b{_N}\s+or\s+more\s+{_UNIT}",
    rf"\b{_N}\s+{_UNIT}\s+or\s+more",
    rf"\bminimum\s+(?:of\s+)?{_N}\s*{_UNIT}",
    rf"לפחות\s+{_N}\s*{_UNIT}",
    rf"מינימום\s+{_N}\s*{_UNIT}",
)]
_MAX = [re.compile(p, re.I) for p in (
    rf"\bno\s+more\s+than\s+{_N}\s*{_UNIT}",
    rf"\bat\s+most\s+{_N}\s*{_UNIT}",
    rf"\bup\s+to\s+{_N}\s*{_UNIT}",
    rf"\bmaximum\s+(?:of\s+)?{_N}\s*{_UNIT}",
    rf"\b{_N}\s+{_UNIT}\s+or\s+(?:fewer|less)",
    rf"עד\s+{_N}\s*{_UNIT}",
    rf"מקסימום\s+{_N}\s*{_UNIT}",
)]
_TEXT_TYPES = {"text", "textarea", "search"}
_BIGGEST = 10000


def _agreed_number(patterns: list[re.Pattern], message: str) -> int | None:
    # The number every match of every pattern found, or None when none matched or they disagree
    # ("at least 3 characters, and at least 8 for delivery" is not a clear minimum).
    found = {int(m.group(1)) for p in patterns for m in p.finditer(message)}
    return found.pop() if len(found) == 1 else None


def _names_field(message: str, fld: dict[str, Any]) -> bool:
    for word in (fld.get("label"), (fld.get("name") or "").replace("_", " ")):
        word = (word or "").strip()
        if word and re.search(rf"(?<!\w){re.escape(word)}(?!\w)", message, re.I):
            return True
    return False


def limit_from_message(message: str, fields: list[dict[str, Any]]) -> MessageLimit | None:
    low = _agreed_number(_MIN, message)
    high = _agreed_number(_MAX, message)
    if (low is None) == (high is None):  # none, or both: unclear
        return None
    keyword, value = ("minLength", low) if low is not None else ("maxLength", high)
    if value is None or value > _BIGGEST:
        return None
    texts = [f for f in fields if f.get("type") in _TEXT_TYPES and not f.get("hidden") and f.get("name")]
    named = [f for f in texts if _names_field(message, f)]
    if len(named) == 1:
        chosen = named[0]
    elif not named and len(texts) == 1:
        chosen = texts[0]
    else:
        return None
    return MessageLimit(chosen["name"], keyword, value, message)


def form_limits(form: dict[str, Any]) -> list[MessageLimit]:
    """One limit per message that gives one; the first wins for each field and keyword."""
    seen: set[tuple[str, str]] = set()
    out: list[MessageLimit] = []
    for message in form.get("probe_messages") or []:
        limit = limit_from_message(message, form.get("fields") or [])
        if limit and (limit.field, limit.keyword) not in seen:
            seen.add((limit.field, limit.keyword))
            out.append(limit)
    return out


class RetryRule(NamedTuple):
    """The scanner's retried form (`retry`): `accepted` went through, `rejected` (None: not known) did not."""
    field: str
    accepted: str
    rejected: str | None


def _find_key(value: Any, key: str) -> Any:
    """The first value stored under `key` at any depth of a request body (a nested body field)."""
    if isinstance(value, dict):
        if key in value:
            return value[key]
        value = list(value.values())
    for item in value if isinstance(value, list) else ():
        found = _find_key(item, key)
        if found is not None:
            return found
    return None


def form_retry(form: dict[str, Any], requests: dict[str, dict[str, Any]]) -> list[RetryRule]:
    """The rejected value is what the first refused (400/422) submit request sent in that field,
    one to the same method and path the retry went to (the scanner retries the endpoint that refused)."""
    retry = form.get("retry")
    if not retry or not retry.get("accepted"):
        return []
    rejected = None
    retried = {(r["method"], r["path_template"]) for r in map(requests.get, retry.get("request_ids") or []) if r}
    for rid in form.get("submit_request_ids") or []:
        req = requests.get(rid) or {}
        if (req.get("method"), req.get("path_template")) not in retried:
            continue
        sample = req.get("request_body_sample")
        if req.get("status") not in (400, 422) or not sample:
            continue
        try:
            body = json.loads(sample)
        except ValueError:
            body = {k: v[0] for k, v in parse_qs(sample).items()}
        value = _find_key(body, retry["field"])
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            rejected = str(value)
            break
    return [RetryRule(retry["field"], retry["value"], rejected)]
