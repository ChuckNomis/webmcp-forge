"""The plain words of a tool's "Allow?" box (#105): every placeholder and term must be an input of the tool.

The schema checks the shape of `approval` ({"summary": "...", "terms": [...]}); this checks what the schema cannot see:
that `{{dish_id}}` in the summary and `dish_id` in the terms name a property of the tool's `input_schema`. The loader
fills a placeholder from the agent's input, so one that is not an input would always show "(not given)". The drafter's
validator and `webmcp-forge-publish` (check_manifest) both run it.
"""
from __future__ import annotations

import re
from typing import Any

PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}", re.ASCII)   # as the loader's PLACEHOLDER: ASCII names only
_ANY_BRACES = re.compile(r"\{\{[^}]*\}\}")


def approval_text_errors(tool: dict[str, Any]) -> list[str]:
    approval = tool.get("approval")
    if not isinstance(approval, dict):
        return []                                    # none, or a shape the schema refuses already
    name = tool.get("name", "?")
    schema = tool.get("input_schema")
    props = schema.get("properties") if isinstance(schema, dict) else None
    inputs = set(props) if isinstance(props, dict) else set()
    errors: list[str] = []
    summary = approval.get("summary")
    if isinstance(summary, str):
        for braces in _ANY_BRACES.findall(summary):
            if not PLACEHOLDER.fullmatch(braces):
                errors.append(f"{name}: malformed placeholder {braces} in approval.summary")
        rest = _ANY_BRACES.sub("", summary)
        if "{{" in rest or "}}" in rest:                 # `Book {{dish_id.` would stay as it is in the box
            errors.append(f"{name}: approval.summary has a {{{{ or }}}} that is not a placeholder")
        for placeholder in dict.fromkeys(PLACEHOLDER.findall(summary)):
            if placeholder not in inputs:
                errors.append(f"{name}: approval.summary placeholder {{{{{placeholder}}}}} is not an input")
    terms = approval.get("terms")
    for term in terms if isinstance(terms, list) else []:
        if isinstance(term, str) and term not in inputs:
            errors.append(f"{name}: approval.terms names {term}, which is not an input")
    return errors
