"""The owner page (plain words, no server) and the sign-off the site record keeps.

`render_owner_page` turns a draft into a short page for the site owner. `sign_off` writes the owner's
name, the date and the draft's hash into the site record; `check_sign_off` is what `publish --approve` asks.
"""
from __future__ import annotations

import json
from datetime import date
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.permission import LOCAL_HOSTS, PermissionDenied, load_permission, may_reach_never_touch

from webmcp_forge_publish.review import _loader_asks_why, _origins

STYLE = ("body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem}"
         "li{margin:.5rem 0}code{background:#eee;padding:0 .25rem}.hint{color:#555}")


def _asks(tool: dict[str, Any], origins: list[str]) -> bool:
    """The draft says so, or the loader asks anyway (the same rule as the review page's "Loader asks")."""
    action = tool.get("action") if isinstance(tool.get("action"), dict) else {}
    return (tool.get("consequential") is True or tool.get("requires_end_user_approval") is True
            or _loader_asks_why(action, origins) is not None)


def _example(tool: dict[str, Any]) -> str:
    """One line: the first sentence of the tool's description."""
    text = str(tool.get("description") or "").strip().split(". ")[0]
    return text if len(text) <= 160 else text[:157] + "..."


def render_owner_page(result: dict[str, Any], draft_sha256: str, never_touch: list[str], draft_arg: str, record_arg: str) -> str:
    """Every value from the draft goes through escape(): draft text is untrusted."""
    manifest = result.get("manifest") if isinstance(result.get("manifest"), dict) else {}
    tools = [t for t in manifest.get("tools", []) if isinstance(t, dict)]
    ask = [t for t in tools if _asks(t, _origins(manifest))]
    free = [t for t in tools if not _asks(t, _origins(manifest))]
    skipped = [s for s in result.get("skipped", []) if isinstance(s, dict)]

    def items(group: list[dict[str, Any]]) -> str:
        return "".join(f"<li><b>{escape(str(t.get('name')))}</b>: {escape(_example(t))}</li>" for t in group)

    never = "".join(f"<li><code>{escape(p)}</code> (you asked us to stay away)</li>" for p in never_touch)
    left_out = "".join(f"<li>{escape(str(s.get('target')))}: {escape(str(s.get('reason')))}</li>" for s in skipped)
    command = f"webmcp-forge-publish sign-off {draft_arg} --record {record_arg} --name \"YOUR NAME\" --expect-sha256 {draft_sha256}"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Approval page: {escape(str(manifest.get('site_id')))}</title><style>{STYLE}</style></head><body>
<h1>What an AI can do on your site</h1>
<p>Site: <b>{escape(str(manifest.get('site_id')))}</b>. These {len(tools)} things an AI assistant can do for a visitor.
{len(ask)} of them ask the visitor first.</p>
<h2>{len(free)} things with no question asked first</h2>
<p class="hint">No question is set up for these; the visitor's browser may still ask in some cases.</p><ul>{items(free) or '<li>None.</li>'}</ul>
<h2>{len(ask)} things that ask the visitor first</h2><ul>{items(ask) or '<li>None.</li>'}</ul>
<h2>What our scans never touch</h2><ul>{never or '<li>Nothing was listed.</li>'}</ul>
<p class="hint">This is about scanning your site. It does not stop a tool from calling these paths.</p>
<h2>Not included, or only partly, in this draft</h2><ul>{left_out or '<li>Nothing.</li>'}</ul>
<h2>Your sign-off</h2>
<p>If this is right, give your name to the person who runs WebMCP Forge. They run this and it is written into your site record:</p>
<p><code>{escape(command)}</code></p>
<p class="hint">It covers this exact draft (sha256 {escape(draft_sha256)}). If the draft changes, you sign again.</p>
<h2>Trying it first</h2>
<p>The tools can go live in preview first: then only someone who opens a page of your site with
<code>?webmcp-forge=preview</code> at the end of the address (that tab keeps it), or who has the cookie <code>webmcp_forge_preview=1</code>,
gets them, and every other visitor gets nothing until they are published for everyone. Ask the person who runs WebMCP Forge.</p>
</body></html>
"""


def sign_off(record_path: Path, name: str, draft_sha256: str) -> str:
    """The record's new text with the owner's name, today's date and the draft hash added. The caller writes it."""
    try:
        record = json.loads(record_path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{record_path}: cannot read the site record ({exc})") from None
    if not isinstance(record, dict):
        raise ValueError(f"{record_path}: the site record must be a JSON object")
    record.update(signed_off_by=name.strip(), signed_off_date=date.today().isoformat(), signed_off_sha256=draft_sha256)
    if errors := validate_doc("site-record", record):
        raise ValueError(f"{record_path}: not a valid site record after sign-off: {'; '.join(errors)}")
    return json.dumps(record, indent=2, ensure_ascii=False) + "\n"


def check_sign_off(record_path: Path | None, origins: list[str], draft_sha256: str) -> str | None:
    """None when publishing may go on, else the reason it is refused. localhost-only manifests need no record."""
    real = [o for o in origins if (urlparse(o).hostname or "").lower() not in LOCAL_HOSTS]
    if record_path is None:
        return f"{real[0]} is not localhost: --record <site record> with the owner's sign-off is required" if real else None
    try:
        for origin in real or origins[:1]:                    # every real origin must be the record's site
            record = load_permission(record_path, origin)
    except PermissionDenied as exc:
        return str(exc)
    if not record.get("signed_off_by") or not record.get("signed_off_date"):
        return "the site record has no owner sign-off: run `webmcp-forge-publish sign-off` after the owner read the owner page"
    if record.get("signed_off_sha256") != draft_sha256:
        return "the owner signed off a different draft than this one: build the owner page again and sign again"
    return None


def check_record(record_path: Path, result: dict[str, Any], manifest: dict[str, Any]) -> list[str]:
    """Reasons the draft does not fit the record as it is now (the record may have changed since the draft):
    each of the record's main_jobs needs an entry in the draft's job_coverage (a tool of the manifest, or a skip),
    and no tool's request path may be at or below a never_touch path. The record was already checked by check_sign_off."""
    record = json.loads(record_path.read_text("utf-8"))
    tools = {t["name"] for t in manifest["tools"]}
    cover = {c["job"]: c for c in result.get("job_coverage") or []}
    errors = []
    for job in record.get("main_jobs", []):
        c = cover.get(job)
        if c is None:
            errors.append(f"the site record's main job {job!r} has no entry in the draft's job_coverage: run the agent again")
        elif "tool" in c and c["tool"] not in tools:
            errors.append(f"the site record's main job {job!r} names tool {c['tool']}, which is not in the manifest")
    never = tuple(record.get("never_touch", ()))
    for tool in manifest["tools"]:
        path = ((tool.get("action") or {}).get("request") or {}).get("path")
        if isinstance(path, str) and never and may_reach_never_touch(never, path):
            errors.append(f"tool {tool['name']} calls {path}, which is under (or may reach) a never_touch path of the site record")
    return errors
