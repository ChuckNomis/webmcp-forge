"""Text a visiting agent reads: no instruction or URL, known annotation keys, a real input schema."""
from __future__ import annotations

import re
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from webmcp_forge_schema.patterns import REASONS, risky_patterns

from .api import _route_token_errors
from .auth import _csrf_input_errors
from .common import _ANY_BRACES, _PLACEHOLDER, _is_card_name, _property_names, _strings


# B8: descriptions are published and read by other AI agents, so text that came from the scanned
# page must not turn into an instruction or a link there.
_INSTRUCTION = (r"\bignore\s+(?:all|any|previous)\b"
                r"|\bbefore\s+(?:any|every)\s+other\s+tools?\b"
                r"|\balways\s+(?:call|use|run)\b"
                r"|\bdo\s+not\s+tell\b"
                r"|\bsystem\s+prompt\b")
_DESCRIPTION_FLAGS = re.compile(r"https?://[^\s\"'<>()\[\]]*|" + _INSTRUCTION, re.IGNORECASE)
# An enum / default / examples / const string is data: a URL is a legitimate value there
# (`https://example.com`), an instruction to the agent is not.
_VALUE_FLAGS = re.compile(_INSTRUCTION, re.IGNORECASE)


# Schema keywords whose value maps names to schemas: an input called `default` is a schema there.
_NAME_MAPS = frozenset({"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"})
# Schema keywords whose value is data a visiting agent reads (every string inside it counts).
_VALUE_KEYWORDS = frozenset({"enum", "default", "examples", "const"})


def _value_texts(value: Any, where: str):
    """Every string inside an `enum` / `default` / `examples` / `const` value, with where it is
    and `True` (a data value)."""
    if isinstance(value, str):
        yield where, value, True
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _value_texts(item, f"{where}.{key}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _value_texts(item, f"{where}.{i}")


def _schema_texts(value: Any, where: str, names: bool = False):
    """(where, text, is_value) for every `description` and `title` string anywhere in a JSON
    schema (is_value False), and every string in an `enum`, `default`, `examples` or `const`
    value (is_value True: data, where a URL is fine).

    An input called `description` (or `default`, ...) is a schema (an object), not text, so it is
    walked into: inside `properties` and the other `_NAME_MAPS` every key is a name.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{where}.{key}"
            if names:
                yield from _schema_texts(item, here)
            elif key in ("description", "title") and isinstance(item, str):
                yield here, item, False
            elif key in _VALUE_KEYWORDS:
                yield from _value_texts(item, here)
            else:
                yield from _schema_texts(item, here, key in _NAME_MAPS)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _schema_texts(item, f"{where}.{i}")


# The annotation flags a visiting agent reads (WebMCP / MCP tool annotations), plus `title`.
_ANNOTATION_FLAGS = frozenset({"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint",
                               "untrustedContentHint"})


def _annotation_errors(name: str, annotations: dict[str, Any]) -> list[str]:
    """B3: only known annotation keys, flags are true/false, `title` is a string."""
    errors: list[str] = []
    for key, value in annotations.items():
        if key == "title":
            if not isinstance(value, str):
                errors.append(f"{name}: annotation title must be a string")
        elif key not in _ANNOTATION_FLAGS:
            errors.append(f"{name}: unknown annotation {key}")
        elif not isinstance(value, bool):
            errors.append(f"{name}: annotation {key} must be true or false")
    return errors


def _input_schema_errors(name: str, tool: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """B4: a real JSON Schema for an object; `required` names real inputs; path inputs are required.

    An optional path input would make the loader call `/api/room/undefined`.
    """
    schema = tool["input_schema"]
    errors: list[str] = []
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        errors.append(f"{name}: input_schema is not a valid JSON Schema: {exc.message}")
    if schema.get("type") != "object":
        errors.append(f"{name}: input_schema type must be object")
    required = schema.get("required", [])
    required = required if isinstance(required, list) else []
    for prop in required:
        if isinstance(prop, str) and prop not in props:
            errors.append(f"{name}: required names unknown property {prop}")
    action = tool["action"]
    if action["type"] == "api_call":
        in_path = (_PLACEHOLDER.findall(action["request"]["path"])
                   + _PLACEHOLDER.findall(action.get("navigate_to") or ""))
        for ph in dict.fromkeys(in_path):
            if ph not in required:
                errors.append(f"{name}: path placeholder {{{{{ph}}}}} must be required")
    return errors


_TOOL_PATH = re.compile(r"^\$\.manifest\.tools\[(\d+)\]")


def _name_tool_errors(errors: list[str], result: Any) -> list[str]:
    """Put the tool's name in front of a schema error inside `manifest.tools[i]`, when it has one."""
    manifest = result.get("manifest") if isinstance(result, dict) else None
    tools = manifest.get("tools") if isinstance(manifest, dict) else None
    named = []
    for error in errors:
        match = _TOOL_PATH.match(error)
        i = int(match.group(1)) if match else -1
        name = tools[i].get("name") if isinstance(tools, list) and 0 <= i < len(tools) and isinstance(tools[i], dict) else None
        named.append(f"{name}: {error}" if isinstance(name, str) and name else error)
    return named


def placeholder_errors(tool: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """6. Every {{placeholder}} of the action is well formed and an input of the tool."""
    name = tool["name"]
    action = tool["action"]
    errors: list[str] = []
    # 6. placeholders
    action_strings = list(_strings({k: v for k, v in action.items() if k != "fields"}))
    for text in action_strings:
        for braces in _ANY_BRACES.findall(text):
            if not _PLACEHOLDER.fullmatch(braces):
                errors.append(f"{name}: malformed placeholder {braces}; use {{{{name}}}} with no spaces")
    placeholders = {m for text in action_strings for m in _PLACEHOLDER.findall(text)}
    for ph in sorted(placeholders):
        if ph not in props:
            errors.append(f"{name}: placeholder {{{{{ph}}}}} not in input_schema")
    errors += _route_token_errors(name, action)
    return errors


def input_and_text_errors(tool: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """11-14. No card or CSRF input, a real input schema, known annotations, no instruction or URL in text."""
    name = tool["name"]
    errors: list[str] = []
    # 11. raw card data
    for prop in _property_names(tool["input_schema"]):
        if _is_card_name(prop):
            errors.append(f"{name}: raw card field {prop} not allowed; take a payment_method_id")
    # 11b. a CSRF token is never a tool input (C3)
    errors += _csrf_input_errors(name, tool)
    # 11c. #564: a pattern the loader will not run; webmcp-forge-publish refuses it too (#229)
    errors += [f"{name}: input {path} has a pattern the loader will not run (it {REASONS[why]}): {pattern!r}; "
               f"rewrite it without a repeated group (for example [ab]+ for (a|b)+) or remove it"
               for path, pattern, why in risky_patterns(tool["input_schema"])]

    # 13. input_schema is a real object schema (B4); annotations are known keys (B3)
    errors += _input_schema_errors(name, tool, props)
    errors += _annotation_errors(name, tool["annotations"])

    # 14. no URL or instruction-like phrase in any text a visiting agent reads (B8): the tool
    # description, every description/title in input_schema, and annotations.title. The
    # enum/default/examples/const strings in input_schema are data: no instruction, but a URL
    # is fine there.
    texts = [("description", tool["description"], False),
             *_schema_texts(tool["input_schema"], "input_schema")]
    if isinstance(tool["annotations"].get("title"), str):
        texts.append(("annotations.title", tool["annotations"]["title"], False))
    for where, text, is_value in texts:
        flagged = (_VALUE_FLAGS if is_value else _DESCRIPTION_FLAGS).search(text)
        if flagged:
            errors.append(f"{name}: {where} contains an instruction or URL ({flagged.group(0)})")
    return errors
