"""Deterministic base input schemas from recorded requests.

The LLM may refine a base schema (descriptions, formats, limits) but may not
invent properties or change types; `structural_errors` enforces that.
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from webmcp_forge_schema.bodies import is_form_body
from webmcp_forge_schema.csrf import CSRF_NAME
from webmcp_forge_schema.templating import FILE_ENDING

_PLACEHOLDER = re.compile(r"^\{id\d*\}$")
_ID_ENDING = re.compile(r"^(\{id\d*\})(" + FILE_ENDING + ")$")  # path_template's {id}.js


# #3: the query keys of a page number and a page size, in lower case with no "_" or "-"
_PAGING_KEYS = {"page", "pageno", "pagenumber", "perpage", "pagesize", "limit", "offset"}


def is_page_number(key: str, values: list[Any]) -> bool:
    """A query key that names a page number or a page size, with only digits in each recorded value."""
    return re.sub(r"[-_]", "", key.lower()) in _PAGING_KEYS and bool(values) and all(
        isinstance(v, str) and re.fullmatch(r"[0-9]{1,9}", v) for v in values)


def _singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    return word[:-1] if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3 else word


def _snake(text: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return text or "value"


def _leaf_schema(schema: dict[str, Any]) -> dict[str, Any]:
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "string")
    leaf: dict[str, Any] = {"type": kind or "string"}
    items = schema.get("items")
    if leaf["type"] == "array" and isinstance(items, dict) and items.get("type"):
        # An array keeps the type of its elements (toppings: ["Basil"] is an array of strings), so an
        # agent can offer it as an input instead of pinning it to [].
        leaf["items"] = _leaf_schema(items)
    return leaf


def fill_array_items(site_map: dict[str, Any]) -> None:
    """In place: a recorded request whose array was empty (`"toppings": []` has no `items`) takes the
    `items` of the same array in another request to the same method and path template. The scanner
    sees many empty arrays and sometimes one that is filled."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for req in site_map.get("requests", []):
        body = (req.get("inferred_schema") or {}).get("request")
        if isinstance(body, dict):
            groups.setdefault((req["method"], req["path_template"]), []).append(body)

    def arrays(schema: Any, path: tuple[str, ...] = ()):
        if not isinstance(schema, dict):
            return
        for key, sub in (schema.get("properties") or {}).items():
            if isinstance(sub, dict) and sub.get("type") == "array":
                yield path + (key,), sub
            elif isinstance(sub, dict):
                yield from arrays(sub, path + (key,))

    for bodies in groups.values():
        known: dict[tuple[str, ...], Any] = {}
        for body in bodies:
            for path, sub in arrays(body):
                if isinstance(sub.get("items"), dict) and sub["items"].get("type"):
                    known.setdefault(path, sub["items"])
        for body in bodies:
            for path, sub in arrays(body):
                if "items" not in sub and path in known:
                    sub["items"] = copy.deepcopy(known[path])


def _leaves(schema: dict[str, Any], path: tuple[str, ...] = ()):
    """Yield (path, leaf schema) for every leaf of an object schema, in document order.

    An object with properties is walked into; anything else (string, array, bare object) is a leaf.
    """
    for key, sub in (schema.get("properties") or {}).items():
        if isinstance(sub, dict) and sub.get("type") == "object" and sub.get("properties"):
            yield from _leaves(sub, path + (key,))
        else:
            yield path + (key,), sub if isinstance(sub, dict) else {}


def _flatten(schema: dict[str, Any], props: dict[str, dict]) -> dict[str, Any]:
    """Add leaf properties to `props`; return the body template for this object.

    A nested leaf gets its parent's name as a prefix whenever its plain name is used by another
    leaf or is already an input, whichever comes first (A9). A top-level leaf whose name is
    already a path or query input gets `body_` (its parent is the body). Any clash left gets
    `_2`, `_3`, ... so two fields never share one input.
    """
    leaves = list(_leaves(schema))
    plain = Counter(_snake(path[-1]) for path, _ in leaves)
    outside = set(props)  # path and query inputs, named before the body
    names: dict[tuple[str, ...], str] = {}
    # Top-level leaves first, so they keep the plain name whatever the key order.
    for path, sub in sorted(leaves, key=lambda leaf: len(leaf[0]) > 1):
        name = _snake(path[-1])
        if len(path) > 1 and (plain[name] > 1 or name in props):
            name = f"{_snake(path[-2])}_{name}"
        elif len(path) == 1 and name in outside:
            name = f"body_{name}"
        base, n = name, 2
        while name in props:
            name, n = f"{base}_{n}", n + 1
        props[name] = _leaf_schema(sub)
        names[path] = name
    template: dict[str, Any] = {}
    for path, _ in leaves:
        node = template
        for key in path[:-1]:
            node = node.setdefault(key, {})
        node[path[-1]] = "{{" + names[path] + "}}"
    return template


def body_keys(schema: dict[str, Any] | None) -> set[str]:
    """Dotted leaf paths of a recorded request body schema (`bookingdates.checkin`).

    Only an object schema has keys; None, an array or a bare `{"type": "object"}` gives none.
    """
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return set()
    return {".".join(path) for path, _ in _leaves(schema)}


def template_keys(body: Any) -> dict[str, Any]:
    """Dotted leaf path -> value of a request template body (`{"a": {"b": 1}}` -> `{"a.b": 1}`).

    A non-empty dict is walked into; any other value (string, number, list, `{}`) is a leaf.
    A body that is not an object at all comes back under the empty path "".
    """
    if not isinstance(body, dict):
        return {"": body}
    out: dict[str, Any] = {}

    def walk(node: dict[str, Any], prefix: str) -> None:
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, dict) and value:
                walk(value, path)
            else:
                out[path] = value

    walk(body, "")
    return out


def _path_params(request: dict[str, Any]) -> tuple[list[tuple[str, str]], str]:
    """Return [(property name, recorded segment)] and the path with {{name}} placeholders."""
    template_segs = request["path_template"].split("/")
    recorded = urlsplit(request.get("url", "")).path.split("/")
    out: list[tuple[str, str]] = []
    segs: list[str] = []
    used: set[str] = set()
    for i, seg in enumerate(template_segs):
        ending = _ID_ENDING.match(seg)  # {id}.js: the id is the input, the ending stays fixed
        if ending:
            seg = ending.group(1)
        composite = "{" in seg and not _PLACEHOLDER.match(seg)  # e.g. {id}-{slug}.html
        if not _PLACEHOLDER.match(seg) and not composite:
            segs.append(seg)
            continue
        prev = template_segs[i - 1] if i > 0 and "{" not in template_segs[i - 1] else ""
        if composite:  # one string input holding the whole recorded segment
            name = f"{_snake(prev)}_slug" if prev else "slug"
        else:
            name = _singular(_snake(prev)) + "_id" if prev else "id"
        base, n = name, 2
        while name in used:
            name, n = f"{base}{n}", n + 1
        used.add(name)
        value = recorded[i] if len(recorded) == len(template_segs) else ""
        if ending and value.endswith(ending.group(2)):
            value = value[: -len(ending.group(2))]
        out.append((name, value))
        segs.append("{{" + name + "}}" + (ending.group(2) if ending else ""))
    return out, "/".join(segs)


def _without_csrf(schema: dict[str, Any], dropped: list[str]) -> dict[str, Any]:
    """The body schema minus every property whose key is a CSRF token name (any depth).

    The loader reads the token from the page at call time (`request.csrf`), so it is never a
    tool input. Each dropped key is appended to `dropped`.
    """
    props = schema.get("properties")
    if not isinstance(props, dict):
        return schema
    kept: dict[str, Any] = {}
    for key, sub in props.items():
        if CSRF_NAME.search(key):
            dropped.append(key)
        elif isinstance(sub, dict) and sub.get("type") == "object":
            kept[key] = _without_csrf(sub, dropped)
        else:
            kept[key] = sub
    return {**schema, "properties": kept}


_SAMPLE_CUT = 1990  # the scanner cuts a sample at 2000 characters (SAMPLE_LIMIT, with a mark)


def request_body_schema(request: dict[str, Any]) -> dict[str, Any] | None:
    """The recorded request's body schema: the scanner's `inferred_schema.request`, else, for a form or multipart
    body, the names of its `request_body_sample` (written as name=value pairs; an older scan inferred no schema for a
    multipart body, so admin-ajax.php's action and ids were missing)."""
    schema = (request.get("inferred_schema") or {}).get("request")
    sample = request.get("request_body_sample")
    if schema or not is_form_body(request.get("content_type")) or not sample:
        return schema
    pairs = parse_qsl(sample, keep_blank_values=True)
    if len(sample) >= _SAMPLE_CUT:
        pairs = pairs[:-1]  # a sample cut at its limit may end in half a name (&reg of &region)
    # a file part is written <file>: its file is never a tool input
    keys = dict.fromkeys(k for k, v in pairs if v != "<file>")
    return {"type": "object", "properties": {k: {"type": "string"} for k in keys}} if keys else None


def base_tool(request: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (input_schema, request_template) for one recorded request.

    C3: a request recorded as application/x-www-form-urlencoded or multipart/form-data gets `encoding: "form"`, and a
    body field named like a CSRF token is left out of both the inputs and the body. The template
    then says which one in `csrf_field_dropped`: a hint for the model (fill `request.csrf` from
    csrf_sources), never part of a manifest (the schema rejects it).
    """
    props: dict[str, dict] = {}
    required: list[str] = []

    params, path = _path_params(request)
    for name, value in params:
        props[name] = {"type": "integer" if value.isdigit() else "string"}
        required.append(name)

    template: dict[str, Any] = {"method": request["method"], "path": path}

    query = request.get("query") or {}
    if query:
        template["query"] = {}
        for key in query:
            # A query key named like a path input (or another query key) would silently share
            # one input with it: it gets `query_`, then `_2`, `_3`, ...
            name = _snake(key)
            if name in props:
                name = f"query_{name}"
            base, n = name, 2
            while name in props:
                name, n = f"{base}_{n}", n + 1
            values = query[key] if isinstance(query[key], list) else [query[key]]
            props[name] = {"type": "integer" if is_page_number(key, values) else "string"}
            template["query"][key] = "{{" + name + "}}"

    body_schema = request_body_schema(request)
    form = is_form_body(request.get("content_type"))
    dropped: list[str] = []
    if body_schema and body_schema.get("type") == "object":
        template["body"] = _flatten(_without_csrf(body_schema, dropped), props)

    if form:
        template["encoding"] = "form"
    if dropped:
        template["csrf_field_dropped"] = dropped[0]

    input_schema: dict[str, Any] = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        input_schema["required"] = required
    return input_schema, template


def structural_errors(base: dict[str, Any], final: dict[str, Any]) -> list[str]:
    """Errors for a final schema that adds properties or changes types."""
    errors: list[str] = []
    base_props = base.get("properties", {})
    for name, schema in (final.get("properties") or {}).items():
        if name not in base_props:
            errors.append(f"{name}: not in recorded request")
            continue
        old, new = base_props[name].get("type"), schema.get("type")
        if new is not None and old != new:
            errors.append(f"{name}: type changed {old} -> {new}")
    return errors
