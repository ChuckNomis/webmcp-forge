"""What a person must look at in a draft before approving it: the data behind the review page.

`find_drafts` finds the drafts, `load_draft` reads one (and the `site-map.json` next to it), runs the
same checks `webmcp-forge-publish publish` runs, and works out tool by tool what needs a human decision.
`dashboard.render_page` turns the result into HTML. Nothing here writes a file or calls a site.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from webmcp_forge_schema.approval import loader_asks_why as _loader_asks_why

from webmcp_forge_publish.check import check_draft, checks_are_old

DRAFT_NAME = "scan-result.json"
ORIGINAL_NAME = "scan-result.original.json"   # the agent's untouched copy, written next to the draft
MUST_CHECK = {"problem", "login", "no_evidence", "low", "note", "loader_asks"}   # flags that put a tool under "Must check"
LOW_CONFIDENCE = 0.7          # evidence below this: the agent was unsure, a person should look
_TOOL_AT = re.compile(r"\$\.manifest\.tools\[(\d+)\]")   # how a schema error points at a tool


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _origins(manifest: dict[str, Any]) -> list[str]:
    return [o for o in _list(manifest.get("origins")) if isinstance(o, str)]


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def number_text(value: int | float) -> str:
    """A number for people. A JSON integer can be far too big for a float, so `:g` alone can raise."""
    try:
        return f"{value:g}"
    except OverflowError:
        digits = str(abs(value))
        return f"{'-' if value < 0 else ''}{digits[:6]}... ({len(digits)} digits)"


def _names(text: str, name: str) -> bool:
    """`text` names the tool `name` as a whole word (`get_room` is not inside `get_room_dates`)."""
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text) is not None


@dataclass
class ToolReview:
    index: int                                   # position in manifest.tools
    name: str
    tool: dict[str, Any]                         # the tool ({} if the draft has something else there)
    raw: Any                                     # exactly what the draft has, for the raw JSON view
    evidence: dict[str, Any] | None
    errors: list[str] = field(default_factory=list)      # check errors that are about this tool
    notes: list[str] = field(default_factory=list)       # the agent's review notes that name it
    flags: list[str] = field(default_factory=list)       # short codes for the badges and filters
    decisions: list[str] = field(default_factory=list)   # why a person must look; empty means routine
    check: dict[str, Any] | None = None                  # webmcp-forge-replay's check of it (#374): status and reason
    old_check: bool = False                              # #485: the checks are of another manifest

    @property
    def needs_decision(self) -> bool:
        """Something about it is worth a look: it is in the left list, under "Must check" or "Good to know"."""
        return bool(self.decisions)

    @property
    def must_check(self) -> bool:
        """A problem, a login pass, low confidence, no evidence or an agent note. Asking first or changing data alone is "good to know"."""
        return any(f in MUST_CHECK for f in self.flags)


@dataclass
class DraftReview:
    path: Path
    label: str                                   # how the page names the file
    sha256: str | None = None
    result: dict[str, Any] | None = None
    site_map: dict[str, Any] | None = None
    read_error: str | None = None                # the draft could not be read at all
    errors: list[str] = field(default_factory=list)          # why publish would refuse it (check_draft)
    tools: list[ToolReview] = field(default_factory=list)
    site_notes: list[str] = field(default_factory=list)      # review notes that name no tool
    site_decisions: list[str] = field(default_factory=list)  # things about the whole draft that must be checked
    site_info: list[str] = field(default_factory=list)       # things about the whole draft that are good to know
    skipped: list[dict[str, Any]] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)  # the draft's job_coverage: job -> tool or skip reason
    rescans: list[dict[str, Any]] = field(default_factory=list)  # #56: the draft's rescan_requests (advice, never refused)
    lookup: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)  # site-map entries by kind and id
    original_found: bool = False                 # scan-result.original.json is next to the draft and readable
    changes: list[str] = field(default_factory=list)         # hand edits since the drafter wrote it
    render_error: str | None = None              # set by dashboard.render_page when it could not show this draft

    @property
    def ready(self) -> bool:
        """Publish would accept it and the page could show it (the page shows the command to run)."""
        return self.read_error is None and self.render_error is None and not self.errors

    @property
    def site_id(self) -> str:
        manifest = _dict(_dict(self.result).get("manifest"))
        site_id = manifest.get("site_id") or _dict(_dict(self.result).get("scan")).get("site_id")
        return site_id if isinstance(site_id, str) and site_id else "(no site id)"


def find_drafts(paths: list[Path]) -> list[Path]:
    """Every draft to show: a file is used as it is, a folder is searched for `scan-result.json`."""
    found: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        if path.is_file():
            candidates = [path]
        elif path.is_dir():
            candidates = sorted(path.rglob(DRAFT_NAME))
        else:
            raise ValueError(f"{path}: no such file or folder")
        for candidate in candidates:
            key = candidate.resolve()
            if key not in seen:
                seen.add(key)
                found.append(candidate)
    if not found:
        raise ValueError(f"no {DRAFT_NAME} found in {', '.join(str(p) for p in paths)}")
    return found


def _read_site_map(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, None
    try:
        return json.loads(path.read_text("utf-8")), None
    except (OSError, ValueError, RecursionError) as exc:
        return None, f"{path.name} next to the draft cannot be read ({exc})"


def _lookup(site_map: dict[str, Any] | None) -> dict[str, dict[str, dict[str, Any]]]:
    table: dict[str, dict[str, dict[str, Any]]] = {}
    for kind, key in (("page", "pages"), ("form", "forms"), ("action", "actions"), ("request", "requests")):
        entries = [e for e in _list(_dict(site_map).get(key)) if isinstance(e, dict) and isinstance(e.get("id"), str)]
        table[kind] = {e["id"]: e for e in entries}
    return table


SAFETY_FIELDS = ("consequential", "requires_end_user_approval", "annotations")


def _j(value: Any) -> str:
    """JSON text with sorted keys: equal only when the JSON is equal (Python's `false == 0` is not)."""
    return json.dumps(value, sort_keys=True)


def _short(value: Any, whole: bool) -> str:
    text = _j(value)
    return text if whole or len(text) <= 200 else text[:200] + "..."   # safety values are never cut


def hand_edits(original: Any, draft: dict[str, Any]) -> list[str]:
    """Tools added, removed, renamed and changed (any field) and the skipped list, since the agent wrote the draft.

    Renamed: a removed and an added tool with the same `action` (same api call or form) are one tool with a new name.
    """
    def tools(doc: Any) -> dict[str, dict[str, Any]]:
        found = [_dict(t) for t in _list(_dict(_dict(doc).get("manifest")).get("tools"))]
        return {t["name"]: t for t in found if isinstance(t.get("name"), str)}

    old, new = tools(original), tools(draft)
    gone = {n: t for n, t in old.items() if n not in new}
    fresh = {n: t for n, t in new.items() if n not in old}
    out: list[str] = []
    for name, t in list(gone.items()):
        match = next((n for n, u in fresh.items() if u.get("action") and _j(u.get("action")) == _j(t.get("action"))), None)
        if match:
            out.append(f"Renamed: {name} -> {match}")
            del gone[name], fresh[match]
            old[match] = t   # compare the rest of its fields under the new name
    out += [f"Removed: {n}" for n in gone] + [f"Added: {n}" for n in fresh]
    for name, t in new.items():
        before = old.get(name)
        if before is None or name in fresh:
            continue
        for key in sorted(set(before) | set(t)):
            if _j(before.get(key)) == _j(t.get(key)):
                continue
            if key == "description":
                out.append(f"Description changed: {name}")
            else:
                label = "Safety changed" if key in SAFETY_FIELDS else "Changed"
                out.append(f"{label}: {name}.{key}: {_short(before.get(key), key in SAFETY_FIELDS)} -> {_short(t.get(key), key in SAFETY_FIELDS)}")
    if _j(_list(_dict(original).get("skipped"))) != _j(_list(draft.get("skipped"))):
        out.append("Changed: the skipped list")
    return out


def _judge(tool: ToolReview, origins: list[str]) -> None:
    """Set the flags and the reasons a person must look at this tool. `origins`: the manifest's (#230)."""
    t = tool.tool
    action = _dict(t.get("action"))
    request = _dict(action.get("request"))
    asks = t.get("consequential") is True or t.get("requires_end_user_approval") is True
    read_only = _dict(t.get("annotations")).get("readOnlyHint") is True
    method = request.get("method") if action.get("type") == "api_call" else None
    writes = not read_only or (isinstance(method, str) and method.upper() != "GET")

    def flag(code: str, reason: str | None = None) -> None:
        tool.flags.append(code)
        if reason:
            tool.decisions.append(reason)

    if tool.errors:
        flag("problem", f"Publish would refuse it: {_plural(len(tool.errors), 'problem')}, listed on its card.")
    if asks:
        flag("asks", "Asks the visitor before it runs. Check that it really needs that, and that the description says what will happen.")
    elif writes and isinstance(method, str) and method.upper() == "GET":
        flag("writes", "Marked as changing data (readOnlyHint is not true) but it only sends a GET. "
                       "Check which is right, and if it does change data, whether it should ask first.")
    elif writes:
        flag("writes", "Changes data without asking the visitor. Check that this is safe to do without asking.")
    else:
        flag("read")
    if not (t.get("consequential") is True and t.get("requires_end_user_approval") is True):
        why = _loader_asks_why(action, origins)
        if why:
            flag("loader_asks", f"The loader will ask the visitor before it runs ({why}) even though the draft says it "
                                "need not. Check that the draft should say so too.")
    if request.get("auth") is True:
        flag("login", "Sends the visitor's login pass to the site.")
    if tool.evidence is None:
        flag("no_evidence", "No evidence: the draft does not say which pages or requests it is built from.")
    else:
        confidence = tool.evidence.get("confidence")
        if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) and confidence < LOW_CONFIDENCE:
            flag("low", f"The agent was unsure (confidence {number_text(confidence)}).")
    if tool.notes:
        flag("note", f"The agent left {_plural(len(tool.notes), 'note')} about it.")
    status = _dict(tool.check).get("status")   # a failed check is a problem already (check_failed_errors)
    if tool.old_check:
        flag("old_check")
    elif status == "passed":
        flag("checked")
    elif status == "not checked":
        flag("unchecked")


def load_draft(path: Path, label: str | None = None) -> DraftReview:
    """Read one draft and everything a person needs to decide about it. Never raises on a bad draft."""
    review = DraftReview(path=path, label=label or path.as_posix())
    try:
        data = path.read_bytes()
    except OSError as exc:
        review.read_error = f"cannot read ({exc.strerror or exc})"
        return review
    review.sha256 = hashlib.sha256(data).hexdigest()
    try:
        result = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError) as exc:  # RecursionError: JSON nested too deep to parse
        review.read_error = f"not valid JSON ({type(exc).__name__}: {exc})"
        return review
    if not isinstance(result, dict):
        review.read_error = "the file is not a JSON object"
        return review
    review.result = result
    try:
        _fill(review, result)
    except Exception as exc:  # a draft this code never expected must show as a box, not stop the other drafts
        review.read_error = f"the review could not read this draft ({type(exc).__name__}: {exc})"
        review.tools, review.site_decisions, review.site_info = [], [], []
    return review


def _fill(review: DraftReview, result: dict[str, Any]) -> None:
    """Run the checks and work out each tool's errors, notes, badges and reasons."""
    path = review.path
    site_map, map_error = _read_site_map(path.parent / "site-map.json")
    review.site_map = site_map if isinstance(site_map, dict) else None
    review.lookup = _lookup(review.site_map)
    original, _ = _read_site_map(path.parent / ORIGINAL_NAME)   # same "read JSON next to the draft" job
    review.original_found = isinstance(original, dict)
    if review.original_found:
        review.changes = hand_edits(original, result)
    report = check_draft(result, site_map)
    review.errors = ([map_error] if map_error else []) + report.errors

    # every problem once, without the indent check_draft uses for the agent's own errors
    problems = list(dict.fromkeys([e.strip() for e in review.errors]
                                  + [e for e in _list(result.get("validation_errors")) if isinstance(e, str)]))
    notes = [n for n in _list(result.get("review_notes")) if isinstance(n, str)]
    manifest = _dict(result.get("manifest"))
    evidence = _dict(result.get("evidence"))
    checks = _dict(result.get("checks"))
    old_checks = checks_are_old(result)

    named_notes: set[int] = set()
    for index, raw in enumerate(_list(manifest.get("tools"))):
        t = _dict(raw)
        name = t.get("name") if isinstance(t.get("name"), str) and t.get("name") else None
        ev = evidence.get(name) if name else None
        tool = ToolReview(index=index, name=name or f"(tool {index + 1} has no name)", tool=t, raw=raw,
                          evidence=ev if isinstance(ev, dict) else None,
                          check=checks.get(name) if name and isinstance(checks.get(name), dict) else None,
                          old_check=old_checks)
        at_index = [p for p in problems if any(int(m) == index for m in _TOOL_AT.findall(p))]
        tool.errors = list(dict.fromkeys(at_index + ([p for p in problems if _names(p, name)] if name else [])))
        if name:
            for i, note in enumerate(notes):
                if _names(note, name):
                    tool.notes.append(note)
                    named_notes.add(i)
        _judge(tool, _origins(manifest))
        review.tools.append(tool)

    review.site_notes = [n for i, n in enumerate(notes) if i not in named_notes]
    review.skipped = [s for s in _list(result.get("skipped")) if isinstance(s, dict)]
    review.jobs = [j for j in _list(result.get("job_coverage")) if isinstance(j, dict)]
    review.rescans = [r for r in _list(result.get("rescan_requests")) if isinstance(r, dict)]

    decide = review.site_decisions.append
    if review.errors:
        decide("Publish would refuse this draft. The reasons are listed under it.")
    allowlist = [o for o in _list(manifest.get("endpoint_allowlist")) if isinstance(o, str)]
    if allowlist:
        decide(f"The tools may also call other origins: {', '.join(allowlist)}. Check that each one belongs to the site.")
    framers = [o for o in _list(manifest.get("allow_in_frames_from")) if isinstance(o, str)]
    if framers:
        plain = [o for o in framers if o.startswith("http://") and not o.startswith(("http://localhost", "http://127.0.0.1"))]
        decide(f"These sites may show the site in a frame and still get its tools: {', '.join(framers)}. Check that each one is a partner you trust; without this list a page in a frame of another site gets no tools."
               + (f" Not encrypted: {', '.join(plain)} (someone on the network could swap in another page)." if plain else ""))
    if review.site_map is not None and any(isinstance(t, dict) and t.get("consequential") is True
                                           for t in _list(manifest.get("tools"))):
        framed = [p for p in _list(_dict(review.site_map).get("pages")) if isinstance(_dict(p).get("frame_policy"), dict)]
        # #276: an error page (a 429 "Too many requests") often lacks the headers the real pages send
        errors = [p for p in framed if isinstance(p.get("status"), int) and p["status"] >= 400]
        checked = [p for p in framed if p not in errors]
        open_pages = [p for p in checked if p["frame_policy"].get("x_frame_options") is None
                      and p["frame_policy"].get("frame_ancestors") is None]
        if open_pages:  # #224: nothing stops another site from showing these pages in a frame
            routes = list(dict.fromkeys(str(p.get("route_template") or p.get("url")) for p in open_pages))
            left_out = f" ({_plural(len(errors), 'error page')} (4xx or 5xx) left out)" if errors else ""
            decide(f"This draft has consequential tools and the site sends no frame policy on {len(open_pages)} of "
                   f"{_plural(len(checked), 'page')} the scanner checked{left_out} (for example {', '.join(routes[:5])}): any site "
                   "could show them in a frame. Ask the owner to send Content-Security-Policy: frame-ancestors 'self' "
                   "(and X-Frame-Options: SAMEORIGIN for older browsers).")
    if manifest.get("auth"):
        decide("The manifest has an auth block: its tools can use the visitor's login pass. Check where the pass comes from and where it may go.")
    if review.rescans:
        review.site_info.append(f"The agent asked for {_plural(len(review.rescans), 'rescan')} of gaps in the site map "
                                "(see Rescans asked). Run webmcp-forge-scan --rescan on this draft (kind explore: "
                                "webmcp-forge-explore --rescan with another --out), then the agent again, "
                                "if the gap matters; publishing does not need it.")
    if review.skipped:
        review.site_info.append(f"The agent skipped {_plural(len(review.skipped), 'thing')}. Check that nothing a visitor needs was left out.")
    if review.site_notes:
        review.site_info.append(f"The agent left {_plural(len(review.site_notes), 'note')} about the whole draft.")
    if "checks" not in result:
        review.site_info.append("No automatic check ran on this draft. Run webmcp-forge-replay on it: it calls each plain GET "
                                "tool twice and replays each safe DOM tool on two new page loads (#374).")
