"""Write tasks a read-scope explorer run left out go in `skipped` by code (#249).

Example: the homestore explorer ran with read scope and its plan left out "add a drill to the
cart". The explorer wrote it to not_explored: {"target": "https://site/p/drill", "reason": "scope",
"detail": "needs write scope: add a drill to the cart"}. No unit asks for such an entry, so after
the model's answer code adds one `skipped` entry per task: {"target": <the URL>, "reason":
"code: needs write scope: <goal> (...)"}. Two tasks on one URL (a newsletter and a contact form
on the home page) get two. None when the same entry is there already, so running it again adds
nothing. Like auth_skips.py, the reason starts with CODE_NOTE: the validator never counts it as a
decision (not even for the rule that a skip must not name a path a tool uses).
"""

from __future__ import annotations

from typing import Any, TypeVar

from pydantic import BaseModel

from .validate import CODE_NOTE

DETAIL = "needs write scope: "   # the explorer's detail (webmcp_forge_explorer.nodes.finish)
NOTE = " (the explorer planned it and left it out: the run had read scope)"
A = TypeVar("A", bound=BaseModel)


def scope_task_skips(skipped: list[dict[str, Any]], site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """The `skipped` entries code adds (see the module doc); [] when the draft names them all."""
    added: list[dict[str, Any]] = []
    for entry in site_map.get("not_explored") or []:
        target, detail = entry.get("target"), entry.get("detail") or ""
        if entry.get("reason") != "scope" or not detail.startswith(DETAIL) or not target:
            continue
        skip = {"target": target, "reason": CODE_NOTE + detail + NOTE}
        if skip not in skipped and skip not in added:
            added.append(skip)
    return added


def fix_answer_scope_skips(answer: A, site_map: dict[str, Any]) -> A:
    """scope_task_skips on the model's whole draft (DraftResult): a new answer when code added one."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    added = scope_task_skips(doc["skipped"], site_map)
    if not added:
        return answer
    doc["skipped"] += added
    return type(answer).model_validate(doc)
