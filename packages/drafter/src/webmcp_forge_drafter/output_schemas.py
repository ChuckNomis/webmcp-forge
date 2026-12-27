"""Each api_call tool's `output_schema` (#678): the shape of its answer data, by code, never by the model.

The scanner recorded the shape of each answer (`inferred_schema.response` in the site map). The loader sends it
to Chrome as the `data` part of the tool's `outputSchema` (Chrome 159), so an agent knows what the tool returns
before it calls it:

    GET /api/reviews/summary answered {"rating": 4, "reviews": [...]}
    ->  output_schema {"type": ["object", "null"], "properties": {"rating": {"type": ["number", "null"]}, ...}}

The scanner saw one or two answers, so the schema is made loose enough to fit later answers of the same shape: no
`required`, `null` allowed everywhere, `integer` read as `number`, a value seen only as `null` left open, and only
`type`, `properties`, `items` and `anyOf` kept (the scanner's own `more_properties` and `summarized` are left out).
Only the 2xx answers of the tool's very call count (a shortened record through its `sample_of`); two shapes become
an `anyOf`. A tool with `output` (#4) gets the shape of its picked fields, under their new names. A tool with no
such answer gets no `output_schema`. A key is site text and the manifest is published,
so only a plain key name that does not look like a token is copied (a map keyed by a session id stays open).

It runs after the drafter (cli.py) and after a repair (repair.py), so a repaired tool gets it again.
"""

from __future__ import annotations

import json
import re
from collections.abc import Container
from typing import Any

from webmcp_forge_schema.units import request_families

from .id_sources import _KEY
from .output_fields import item_shapes, picked_shape
from .validate.api import CODE_NOTE, answer_shapes

# A long key with letters and digits looks like a session id or an API key, not a field name
_TOKEN_LIKE = re.compile(r"(?=.*[A-Za-z])(?=.*\d).{16,}")


def _plain(key: str) -> bool:
    """A key is site text and the manifest is published: only a plain name that is not token-like is copied."""
    return bool(_KEY.fullmatch(key)) and not _TOKEN_LIKE.fullmatch(key)


def loose(schema: Any, names: Container[str] = ()) -> dict[str, Any]:
    """The scanner's schema of a sample answer, made to fit every real answer of the same shape. `names`: the new
    names of an `output` (#4), which the contract checked, so each is copied."""
    if not isinstance(schema, dict):
        return {}
    out: dict[str, Any] = {}
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if set(types) == {"null"}:
            return {}   # seen only as null: says nothing about the type a later answer has
        out["type"] = list(dict.fromkeys(["number" if t == "integer" else t for t in types] + ["null"]))
    if isinstance(schema.get("properties"), dict):
        out["properties"] = {k: loose(v) for k, v in schema["properties"].items() if k in names or _plain(k)}
    if isinstance(schema.get("items"), dict):
        out["items"] = loose(schema["items"], names)
    if isinstance(schema.get("anyOf"), list):
        out["anyOf"] = [loose(s, names) for s in schema["anyOf"]]
    return out


WHOLE_ANSWER = ": returns the whole answer of the site (it has no output fields)"


def fill_output_schemas(doc: dict[str, Any], site_map: dict[str, Any]) -> None:
    """In place: write each api_call tool's `output_schema` from the scan, and remove every other one."""
    families = {rid: family for rid, (family, _) in request_families(site_map).items()}
    if "review_notes" in doc:   # written again below: a repair can add `output` to a tool that had the note
        doc["review_notes"] = [n for n in doc["review_notes"] if not (n.startswith(CODE_NOTE) and WHOLE_ANSWER in n)]
    for tool in doc["manifest"]["tools"]:
        tool.pop("output_schema", None)
        if tool["action"]["type"] != "api_call":
            continue
        shapes: dict[str, dict[str, Any]] = {}
        output = tool["action"].get("output")
        for seen in answer_shapes(tool["action"]["request"], site_map, families):
            if (not output and tool["action"]["request"]["method"] == "GET" and item_shapes(seen, {})
                    and (note := f"{CODE_NOTE}{tool['name']}{WHOLE_ANSWER}; check that the agent needs all of it") not in doc.setdefault("review_notes", [])):
                doc["review_notes"].append(note)     # #6
            if response := picked_shape(seen, output) if output else seen:   # #4: only the fields the tool returns
                shape = loose(response, output["fields"] if output else ())
                shapes[json.dumps(shape, sort_keys=True)] = shape
        if shapes:
            found = list(shapes.values())
            tool["output_schema"] = found[0] if len(found) == 1 else {"anyOf": found}
