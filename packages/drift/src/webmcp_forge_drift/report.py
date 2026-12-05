"""The report of one check: a small JSON for machines and a short text for people.

Example of the JSON (shortened):

    {"report_version": 1, "site_id": "golden-fork-local", "site": "http://localhost:8090",
     "checked_at": "2026-11-03T02:00:12Z", "result": "drift",
     "counts": {"ok": 12, "broken": 1, "not_checked": 14},
     "manifest": {"source": "https://d1.cloudfront.net/manifests/golden-fork-local.json", "sha256": "...", "tools": 27},
     "tools": [{"name": "search_menu", "type": "declarative_form", "status": "broken", "page": "/menu",
                "reason": "form: the selector matches 0 elements", "checks": [...]}],
     "notes": [], "blocked_requests": []}

`result` is `ok` (no tool is broken and at least one was verified), `drift` (at least one is broken), `refused` (the
permission or the drift file was not good, so the site was not opened) or `error` (the check could not run or did not
finish, or verified nothing: the browser did not start, the time ran out, every tool is `not_checked`).
Each tool is `ok`, `broken` or `not_checked`, with one plain reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

REPORT_VERSION = 1

OK = "ok"
BROKEN = "broken"
NOT_CHECKED = "not_checked"
WARNING = "warning"             # a check only (#497): the selector finds nothing, but a fallback the loader tries fits

RESULT_OK = "ok"
RESULT_DRIFT = "drift"
RESULT_REFUSED = "refused"
RESULT_ERROR = "error"

# Exit codes of `webmcp-forge-drift check`.
EXIT_OK, EXIT_DRIFT, EXIT_BAD_INPUT, EXIT_COULD_NOT_RUN = 0, 1, 2, 3
EXIT_FOR_RESULT = {RESULT_OK: EXIT_OK, RESULT_DRIFT: EXIT_DRIFT, RESULT_REFUSED: EXIT_BAD_INPUT, RESULT_ERROR: EXIT_COULD_NOT_RUN}


def summarize_blocked(items: list[str]) -> list[str]:
    """The writes the browser refused, each once: `POST shop.example/track (x13)` when it was refused 13 times."""
    counts: dict[str, int] = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return [item if n == 1 else f"{item} (x{n})" for item, n in counts.items()]


@dataclass
class Check:
    """One thing that was looked at for a tool: that it is registered, a call, or one selector."""

    kind: str                       # "registered", "call" or "selector"
    status: str                     # OK, BROKEN or NOT_CHECKED
    detail: str
    selector: str | None = None
    matches: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "status": self.status, "detail": self.detail}
        if self.selector is not None:
            out["selector"] = self.selector
        if self.matches is not None:
            out["matches"] = self.matches
        return out


@dataclass
class ToolResult:
    name: str
    type: str
    status: str
    reason: str
    page: str | None = None
    how: str | None = None          # "called", "selectors", or None when nothing was done to the tool
    checks: list[Check] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "type": self.type, "status": self.status, "reason": self.reason,
                "page": self.page, "how": self.how, "checks": [check.to_dict() for check in self.checks]}


@dataclass
class Report:
    site_id: str
    site: str
    checked_at: str                 # UTC, "2026-11-03T02:00:12Z"
    result: str = RESULT_OK
    tools: list[ToolResult] = field(default_factory=list)
    manifest_source: str | None = None
    manifest_sha256: str | None = None
    loader_source: str | None = None
    loader_sha256: str | None = None
    notes: list[str] = field(default_factory=list)
    blocked_requests: list[str] = field(default_factory=list)   # writes the browser refused to send, as "POST host/path"
    reason: str | None = None       # why a `refused` or `error` report is one
    incomplete: str | None = None   # set when the check stopped looking before it was through (its time ran out)

    def finish(self) -> "Report":
        """Set `result` from the tools (a refused or failed report keeps its own).

        A broken tool is drift, whatever else happened. With none broken, a run that did not finish, or that verified
        nothing (every tool `not_checked`: a site behind a login, say), is an `error` and not an `ok`: a quiet "ok"
        must never mean "I looked at nothing". A manifest with no tools at all (the kill switch) is fine."""
        if self.result in (RESULT_OK, RESULT_DRIFT):
            if any(tool.status == BROKEN for tool in self.tools):
                self.result = RESULT_DRIFT
            elif self.incomplete:
                self.result, self.reason = RESULT_ERROR, f"the check did not finish: {self.incomplete}"
            elif self.tools and not any(tool.status == OK for tool in self.tools):
                self.result = RESULT_ERROR
                self.reason = "nothing could be verified: every tool is not_checked (see the reasons below)"
            else:
                self.result = RESULT_OK
        return self

    @property
    def counts(self) -> dict[str, int]:
        return {status: sum(1 for tool in self.tools if tool.status == status) for status in (OK, BROKEN, NOT_CHECKED)}

    @property
    def exit_code(self) -> int:
        return EXIT_FOR_RESULT[self.result]

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "report_version": REPORT_VERSION,
            "site_id": self.site_id,
            "site": self.site,
            "checked_at": self.checked_at,
            "result": self.result,
            "counts": self.counts,
            "manifest": {"source": self.manifest_source, "sha256": self.manifest_sha256, "tools": len(self.tools)},
            "loader": {"source": self.loader_source, "sha256": self.loader_sha256},
            "tools": [tool.to_dict() for tool in self.tools],
            "notes": list(self.notes),
            "blocked_requests": list(self.blocked_requests),
        }
        if self.reason is not None:
            out["reason"] = self.reason
        return out

    def to_text(self) -> str:
        """A short summary for a person: broken tools first, then the ones that were not checked, then the ok ones."""
        counts = self.counts
        lines = [f"Drift check for {self.site_id} ({self.site}) at {self.checked_at}: {self.result.upper()}"]
        if self.reason:
            lines.append(f"  {self.reason}")
        if self.tools:
            lines.append(f"{len(self.tools)} tools: {counts[OK]} ok, {counts[BROKEN]} broken, {counts[NOT_CHECKED]} not checked")
        for title, status in (("BROKEN", BROKEN), ("NOT CHECKED", NOT_CHECKED), ("OK", OK)):
            rows = [tool for tool in self.tools if tool.status == status]
            if not rows:
                continue
            lines.append("")
            lines.append(f"{title} ({len(rows)})")
            for tool in rows:
                where = f" [{tool.page}]" if tool.page else ""
                lines.append(f"  {tool.name} ({tool.type}){where}: {tool.reason}")
        warned = [tool for tool in self.tools if tool.status == OK and any(check.status == WARNING for check in tool.checks)]
        if warned:
            lines.append("")
            lines.append(f"{len(warned)} tool{' works' if len(warned) == 1 else 's work'} only on a fallback selector "
                         f"(warning, not a break): " + ", ".join(tool.name for tool in warned))
        if self.blocked_requests:
            lines.append("")
            lines.append(f"Writes the browser refused to send ({len(self.blocked_requests)}): " + ", ".join(self.blocked_requests[:5])
                         + (", ..." if len(self.blocked_requests) > 5 else ""))
        for note in self.notes:
            lines.append(f"Note: {note}")
        return "\n".join(lines) + "\n"
