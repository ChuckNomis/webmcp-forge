"""The second check of a draft before its manifest may be published, and the summary a person reads.

The agent already validated the draft once. Publishing checks it again, because a person may have
edited the file since, and because a draft that still has `validation_errors` must never go live.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema import Kind, validate_doc
from webmcp_forge_schema.sites import is_clean_origin, same_site
from webmcp_forge_schema.approval import approval_level
from webmcp_forge_schema.approval_text import approval_text_errors
from webmcp_forge_schema.patterns import REASONS, risky_patterns
from webmcp_forge_schema.rescan import site_map_sha256

# The same rule the scanner and the agent use for a site id (it becomes a file name and a URL part)
SITE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
MAX_SHOWN = 10
NO_TOOLS = "the manifest has no tools, so there is nothing to publish"


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)   # why the draft is refused; empty means it may be published
    notes: list[str] = field(default_factory=list)    # things the reviewer should know (a skipped check)
    manifest: dict[str, Any] | None = None            # the part that gets published


def _site_id_errors(label: str, value: Any) -> list[str]:
    if isinstance(value, str) and SITE_ID_RE.fullmatch(value):
        return []
    return [f"{label} site id {value!r} is not safe: use 1 to 63 lower-case letters, digits and dashes, starting with a letter or digit"]


def _schema_errors(kind: Kind, doc: Any) -> list[str]:
    """The first MAX_SHOWN schema errors of `doc`, each starting with the kind, and a line that counts the rest."""
    errors = validate_doc(kind, doc)
    shown = [f"{kind} {e}" for e in errors[:MAX_SHOWN]]
    if len(errors) > MAX_SHOWN:
        shown.append(f"... and {len(errors) - MAX_SHOWN} more schema errors")
    return shown


def approval_errors(manifest: dict[str, Any]) -> list[str]:
    """A tool whose own request is not a read (`approval_level`, #214) must ask the visitor: the loader only
    asks by itself for its own risk words, so a plain POST asks only when the manifest says so (#234)."""
    errors = []
    for tool in manifest.get("tools") or []:
        level, why = approval_level(tool["action"])
        if level != "none" and not (tool.get("consequential") is True and tool.get("requires_end_user_approval") is True):
            errors.append(f"{tool['name']}: {why}, so it needs consequential and requires_end_user_approval")
    return errors


def allowlist_errors(manifest: dict[str, Any]) -> list[str]:
    """#329: every origin in `endpoint_allowlist` must be another host of the manifest's own site (the
    loader calls any origin listed there, so a hand edit must not add a stranger). Needs no site-map."""
    origins = [o for o in manifest.get("origins") or [] if isinstance(o, str)]
    return [f"endpoint_allowlist: {o} is not a host of the site {origins[0] if origins else '(no origins)'}"
            for o in manifest.get("endpoint_allowlist") or []
            if not (origins and isinstance(o, str) and is_clean_origin(o) and same_site(o, origins[0]))]


def pattern_errors(manifest: dict[str, Any]) -> list[str]:
    """#229: an input pattern the loader will not run (webmcp_forge_schema.patterns): one whose shape can freeze the visitor's
    page (`^(a+)+$` on a long text takes billions of steps), or one that check cannot read. Needs no site-map."""
    return [f"{tool['name']}: input {path} has a pattern the loader will not run (it {REASONS[why]}): "
            f"{pattern!r}; rewrite it or remove it"
            for tool in manifest.get("tools") or [] if isinstance(tool, dict)
            for path, pattern, why in risky_patterns(tool.get("input_schema"))]


def check_manifest(manifest: Any, *, expected_site_id: str | None = None, allow_no_tools: bool = False) -> list[str]:
    """The checks that need the manifest alone: what `upload` runs again on a file in the manifest folder.

    The schema, a safe site id (the one asked for, when `expected_site_id` is given), at least one tool, and
    approval for every tool whose request is not a read (`approval_errors`). The checks that need the draft
    (no `validation_errors`) or the site-map (the agent's validator) were done by `publish` and cannot be
    repeated from the manifest alone.

    `allow_no_tools=True` drops only the "at least one tool" check. `off` (the kill switch) and `rollback`
    (which may go back to an "off" version) pass it; `publish` and `upload` never do, so a draft or a file
    with no tools by mistake is still refused. The schema itself allows an empty list.
    """
    if not isinstance(manifest, dict):
        return ["the file is not a JSON object"]
    errors = _schema_errors("manifest", manifest)
    if not errors:  # the approval check reads the tools, so it needs them well-formed
        errors += approval_errors(manifest) + allowlist_errors(manifest) + pattern_errors(manifest)
        errors += [e for tool in manifest.get("tools", []) for e in approval_text_errors(tool)]   # #105
    id_errors = _site_id_errors("the manifest's", manifest.get("site_id"))
    errors += id_errors
    if expected_site_id is not None and not id_errors and manifest.get("site_id") != expected_site_id:   # a bad id is said once
        errors.append(f"the manifest's site id {manifest.get('site_id')!r} is not {expected_site_id!r}, the one asked for")
    if not manifest.get("tools") and not allow_no_tools:
        errors.append(NO_TOOLS)
    return errors


def check_failed_errors(result: dict[str, Any], manifest: dict[str, Any] | None) -> list[str]:
    """#374: a tool whose automatic check (webmcp-forge-replay's `checks`) failed is refused."""
    checks = result.get("checks") if isinstance(result.get("checks"), dict) else {}
    tools = (manifest or {}).get("tools")
    names = [t.get("name") for t in (tools if isinstance(tools, list) else [])   # a broken one is a schema error
             if isinstance(t, dict) and isinstance(t.get("name"), str)]
    return [f"{name}: its check failed ({checks[name].get('reason')}); fix or remove the tool, then run "
            "webmcp-forge-replay again" for name in names
            if isinstance(checks.get(name), dict) and checks[name].get("status") == "failed"]


OLD_CHECKS = ("the checks are old: the manifest changed after webmcp-forge-replay checked it (or the draft does not say which "
              "manifest it checked); run webmcp-forge-replay again")


def checks_are_old(result: dict[str, Any]) -> bool:
    """#485: the draft has `checks`, but not for its manifest as it is now (a hand edit, a rename, or no hash)."""
    return ("checks" in result and isinstance(result.get("manifest"), dict)
            and result.get("checks_manifest_sha256") != site_map_sha256(result["manifest"]))


def check_draft(result: Any, site_map: dict[str, Any] | None = None, *, allow_no_site_map: bool = False) -> Report:
    """Everything that must be true before `result["manifest"]` is written to the manifest folder."""
    if not isinstance(result, dict):
        return Report(errors=["the file is not a JSON object"])

    report = Report()
    schema_errors = _schema_errors("scan-result", result)
    report.errors += schema_errors

    manifest = result.get("manifest") if isinstance(result.get("manifest"), dict) else None
    scan = result.get("scan") if isinstance(result.get("scan"), dict) else {}
    manifest_id = manifest.get("site_id") if manifest else None
    report.errors += _site_id_errors("the manifest's", manifest_id)
    if scan.get("site_id") != manifest_id and isinstance(scan.get("site_id"), str) and isinstance(manifest_id, str):
        report.errors.append(f"the scan's site id {scan['site_id']!r} is not the manifest's {manifest_id!r}")

    left = result.get("validation_errors")
    if isinstance(left, list) and left:
        report.errors.append(f"the draft still has {len(left)} validation errors from the agent; fix them or re-run the agent:")
        report.errors += [f"  {e}" for e in left[:MAX_SHOWN]]

    if manifest is not None and not manifest.get("tools"):
        report.errors.append(NO_TOOLS)
    report.errors += check_failed_errors(result, manifest)
    if checks_are_old(result):
        report.errors.append(OLD_CHECKS)

    if not schema_errors:
        if site_map is None:
            if allow_no_site_map:
                report.notes.append("the agent's validator was skipped (--allow-no-site-map): the draft was checked against "
                                    "the schema and the approval rule only")
                report.errors += approval_errors(manifest) + allowlist_errors(manifest)
            else:
                report.errors.append("there is no site-map to check the draft against: put site-map.json next to it, pass --site-map, or pass --allow-no-site-map")
        else:
            map_errors = validate_doc("site-map", site_map)
            if map_errors:
                report.errors += [f"site-map {e}" for e in map_errors[:MAX_SHOWN]]
            else:
                try:
                    report.errors += validate_scan_result(result, site_map)
                except Exception as exc:  # a draft the validator never expected must be refused, not crash the command
                    report.errors.append(f"the agent's validator crashed on this draft ({type(exc).__name__}: {exc}); it cannot be called checked")
        if manifest is not None:
            report.errors += pattern_errors(manifest)

    if not report.errors:
        report.manifest = manifest
    return report


def summarize(result: dict[str, Any]) -> str:
    """What a person reads before approving: the site, every tool with its safety flag, the notes, the skips."""
    manifest = result["manifest"]
    tools = manifest["tools"]
    lines = [f"Site: {manifest['site_id']}   origins: {', '.join(manifest['origins'])}"]
    if manifest.get("endpoint_allowlist"):
        lines.append(f"Other origins the tools may call: {', '.join(manifest['endpoint_allowlist'])}")
    if manifest.get("allow_in_frames_from"):
        lines.append(f"Sites that may show this site in a frame and still get its tools: {', '.join(manifest['allow_in_frames_from'])}")
    if manifest.get("auth"):
        lines.append("This manifest has an `auth` block: its tools can use the visitor's login pass. Check where the pass comes from and where it may go.")
    lines.append(f"{len(tools)} tools:")
    for tool in tools:
        asks = tool.get("consequential") or tool.get("requires_end_user_approval")
        lines.append(f"  - {tool['name']}  [{tool['action']['type']}]  {'CONSEQUENTIAL (the person is asked first)' if asks else 'read or low risk'}")
    notes = result.get("review_notes") or []
    if notes:
        lines.append("Review notes from the agent:")
        lines += [f"  {i}. {note}" for i, note in enumerate(notes, 1)]
    skipped = result.get("skipped") or []
    if skipped:
        lines.append(f"The agent skipped {len(skipped)} things:")
        lines += [f"  - {s['target']}: {s['reason']}" for s in skipped[:MAX_SHOWN]]
    return "\n".join(lines)
