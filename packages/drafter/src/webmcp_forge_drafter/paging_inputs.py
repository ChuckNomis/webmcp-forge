"""#3: a page number and a page size in a query are optional whole numbers.

A model wrote them as required text, so an agent had to give "1" and "24" to see the first page. Code corrects each
api_call input that is the whole value of one paging key (schema_gen.is_page_number: page, limit, offset, ...) when every
recorded value has only digits: type integer, a minimum, no text limits, not required. The loader leaves a query key with
no value out, so the site gives its own first page. Left alone: an input with a choice that is not a number, one also
used elsewhere, and a key the scan never sent.
"""
from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel

from .schema_gen import is_page_number
from .validate.api import recorded_requests
from .validate.forms import _WHOLE_PLACEHOLDER

Answer = TypeVar("Answer", bound=BaseModel)


def _number(value: Any) -> Any:
    if isinstance(value, list):
        return [_number(v) for v in value]
    return int(value) if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value) else value


def fix_paging_inputs(doc: dict[str, Any], site_map: dict[str, Any]) -> None:
    """Edit a draft (`manifest.tools`) or a unit's answer (`tools`) in place."""
    for tool in doc["manifest"]["tools"] if "manifest" in doc else doc.get("tools") or []:
        request = tool["action"].get("request") or {}
        schema = tool["input_schema"]
        for key, value in (request.get("query") or {}).items():
            match = _WHOLE_PLACEHOLDER.match(value) if isinstance(value, str) else None
            prop = (schema.get("properties") or {}).get(match.group(1)) if match else None
            if not isinstance(prop, dict) or json.dumps(request).count(match.group(0)) != 1:
                continue
            sent = [v for r in recorded_requests(request, site_map) for v in (r.get("query") or {}).get(key) or []]
            if not is_page_number(key, sent):
                continue
            named = {k: _number(prop[k]) for k in ("enum", "const", "default", "examples") if k in prop}
            if not all(isinstance(v, int) for value in named.values() for v in (value if isinstance(value, list) else [value])):
                continue
            prop.update(named)
            for limit in ("pattern", "minLength", "maxLength", "format"):
                prop.pop(limit, None)
            least = 0 if "offset" in key.lower() else 1
            prop.update(type="integer", minimum=min(least, *map(int, sent)))
            if match.group(1) in (schema.get("required") or []):
                schema["required"] = [n for n in schema["required"] if n != match.group(1)]
                if not schema["required"]:
                    del schema["required"]


def fix_answer_paging(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """The same for the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    before = repr(doc)
    fix_paging_inputs(doc, site_map)
    return answer if repr(doc) == before else type(answer).model_validate(doc)
