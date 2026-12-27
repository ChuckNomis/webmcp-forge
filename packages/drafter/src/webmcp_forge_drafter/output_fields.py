"""#4: read a saved answer through a tool's `output` (the fields it returns, each under its new name).

    output {"from": "data.shows", "fields": {"show_id": "id"}}
    the saved shape   {"data": {"shows": [{"id": integer, "img": string}]}}   ->  [{"show_id": integer}]
    the saved sample  '{"data": {"shows": [{"id": 5001, "img": "a.jpg"}, {"i'  ->  '[{"show_id": 5001}, {}]'

The loader does the same with the real answer (`pickFields` in loader/src/06-site-text.js). `validate` imports this
file, so this file must not import `validate`.
"""
from __future__ import annotations

import json
import re
from typing import Any

_GONE = object()
is_index = re.compile(r"0|[1-9][0-9]*").fullmatch   # as JavaScript names a list item: not "00"
# A JSON string (also one that the cut left open), or a mark that opens, closes or separates
_JSON_MARK = re.compile(r'"(?:[^"\\]|\\.)*(?:"|\\?\Z)|[\[\]{},]', re.S)


def branches(schema: Any) -> list[dict[str, Any]]:
    """The schema itself, or each of its alternatives."""
    if not isinstance(schema, dict):
        return []
    inner = [b for key in ("anyOf", "oneOf") for b in schema.get(key) or []]
    return [found for b in inner for found in branches(b)] if inner else [schema]


def shape_at(shape: dict[str, Any], path: str) -> dict[str, Any] | None:
    """The shape at a dotted path ("schedule.date", "items.0.id"), or None. A list needs an index."""
    found = branches(shape)
    for key in path.split("."):
        found = [b for s in found for b in branches(
            (s.get("properties") or {}).get(key) if "items" not in s else s["items"] if is_index(key) else None)]
    if not found:
        return None
    return found[0] if len(found) == 1 else {"anyOf": found}


def item_shapes(shape: dict[str, Any], output: dict[str, Any]) -> list[tuple[dict[str, Any], bool]]:
    """(the shape of one item, is it an item of a list) of each object and list of objects that `from` can be."""
    found = []
    for s in branches(shape_at(shape, output["from"]) if "from" in output else shape):
        items = [b for b in branches(s.get("items")) if "properties" in b]
        if items:
            found.append((items[0] if len(items) == 1 else {"anyOf": items}, True))
        elif "properties" in s:
            found.append((s, False))
    return found


def picked_shape(shape: dict[str, Any], output: dict[str, Any]) -> dict[str, Any] | None:
    """The shape of the answer that the tool returns, with the new names, or None when `from` finds no fields."""
    found = []
    for item, in_list in item_shapes(shape, output):
        fields = {name: s for name, path in output["fields"].items() if (s := shape_at(item, path)) is not None}
        picked = {"type": "object", "properties": fields}
        found.append({"type": "array", "items": picked} if in_list else picked)
    return {"anyOf": found} if len(found) > 1 else found[0] if found else None


def _whole(sample: str) -> str:
    """JSON text that the scanner cut at 2000 characters: only its complete values, with the brackets closed."""
    stack: list[str] = []
    end, open_then = 0, ""
    for m in _JSON_MARK.finditer(sample):
        mark = m[0]
        if mark in ("{", "["):
            stack.append("}" if mark == "{" else "]")
            end = m.end()
        elif mark in ("}", "]"):
            if not stack or stack.pop() != mark:
                break
            end = m.end()
        elif mark == ",":
            end = m.start()   # the value before it is complete
        else:
            continue
        open_then = "".join(reversed(stack))
    return sample[:end] + open_then


def _parsed(sample: str) -> Any:
    for text in (sample, _whole(sample)):
        try:
            return json.loads(text)
        except ValueError:
            continue
    return _GONE


def _value_at(value: Any, path: str) -> Any:
    for key in path.split("."):
        if value is None:
            return None
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and is_index(key) and int(key) < len(value):
            value = value[int(key)]
        else:
            return _GONE
    return value


def kept_sample(sample: str, action: dict[str, Any]) -> str:
    """The saved sample as the tool returns it, as JSON text: only the picked fields, under their new names. The same
    text when the tool has no `output`; "" when the sample can not be read or `from` is not in it."""
    output = action.get("output")
    if not output:
        return sample
    data = _parsed(sample)
    if "from" in output:
        data = _value_at(data, output["from"])

    def pick(item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):   # as in the loader
            return {}
        found = ((name, _value_at(item, path)) for name, path in output["fields"].items())
        return {name: value for name, value in found if value is not _GONE}

    if isinstance(data, list):
        return json.dumps([pick(item) for item in data], ensure_ascii=False)
    return json.dumps(pick(data), ensure_ascii=False) if isinstance(data, dict) else ""
