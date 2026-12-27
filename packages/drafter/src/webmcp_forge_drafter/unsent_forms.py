"""A review note for a form the scan never sent, before the check.

Golden `/reserve` (form f8) is irreversible, so the scanner never submits it and there is no 422 to
read. The HTML marks only date and time `required`; the server also wants name, email and phone.
A tool built on such a form can only copy the HTML's `required` marks, so code adds a note:

    code: book_table: form f8 was never sent by the scan, so its required fields (date, time) come only from the HTML; check which fields the server really requires

It does not touch the tool. The note starts with `code: ` (validate.CODE_NOTE), so it counts for no rule.
A form with `submitted: true` (the scanner clicked it; the flag does not prove a response was read), a search form and a tool that cites no such form get none.
"""

from __future__ import annotations

from typing import Any, TypeVar

from pydantic import BaseModel

from .validate import CODE_NOTE

Answer = TypeVar("Answer", bound=BaseModel)
MARK = " was never sent by the scan, so its required "  # unit_flow._join rebuilds notes that hold it


def unsent_form_notes(tools: list[dict[str, Any]], evidence: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    forms = {f["id"]: f for f in site_map["forms"]}
    notes = []
    for tool in tools:
        for fid in dict.fromkeys((evidence.get(tool["name"]) or {}).get("form_ids") or []):
            form = forms.get(fid) or {}
            required = [f["name"] for f in form.get("fields") or []
                        if f.get("required") and f.get("type") != "hidden" and not f.get("hidden")]
            if required and not form.get("submitted") and form.get("kind_hint") != "search":
                notes.append(f"{CODE_NOTE}{tool['name']}: form {fid}{MARK}"
                             f"fields ({', '.join(required)}) come only from the HTML; check which fields the "
                             "server really requires")
    return notes


def fix_answer_unsent_forms(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """A draft (`manifest.tools`) or a unit's answer (`tools`) with the notes added to its `review_notes`."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    tools = doc["manifest"]["tools"] if "manifest" in doc else doc.get("tools") or []
    notes = [n for n in unsent_form_notes(tools, doc.get("evidence") or {}, site_map)
             if n not in doc.get("review_notes", [])]
    if not notes:
        return answer
    doc["review_notes"] = doc.get("review_notes", []) + notes
    return type(answer).model_validate(doc)
