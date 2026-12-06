"""The record of a run: `try.json` (for machines) and `report.html` (for a person).

`report.html` is one static file, no server and no script. The pictures sit next to it in `shots/` and are linked
with relative paths, so keep the folder together. Every text that came from the site, the tool or the plan is
escaped. The data is the dict made by `build_run` (the same dict is written as `try.json`).
"""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from webmcp_forge_drift.try_run import Card

EXIT_OK, EXIT_TOOL_FAILED, EXIT_BAD_INPUT, EXIT_COULD_NOT_RUN = 0, 1, 2, 3


def build_run(*, site_id: str, site_url: str, manifest_source: str, manifest_sha256: str, loader_source: str, loader_sha256: str,
              cards: list[Card], options: dict[str, Any], started: datetime, finished: datetime, trace: str | None,
              videos: list[str], plan_issues: list[Any] | None = None) -> dict[str, Any]:
    failed = [c for c in cards if c.status == "error"]
    skipped = [c for c in cards if c.status == "skipped"]
    not_ok = failed + skipped
    return {
        "site_id": site_id,
        "site": site_url,
        "started": started.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "finished": finished.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "manifest": {"source": manifest_source, "sha256": manifest_sha256},
        "loader": {"source": loader_source, "sha256": loader_sha256},
        "options": options,
        "result": "ok" if not not_ok else "failed",
        "exit_code": EXIT_OK if not not_ok else EXIT_TOOL_FAILED,
        "counts": {"planned": len(cards), "ok": len(cards) - len(not_ok), "failed": len(failed), "skipped": len(skipped)},
        "plan_check": [{"entry": i.number, "title": i.title, "problem": i.text} for i in (plan_issues or [])],
        "trace": trace,
        "videos": videos,
        "show_trace": f"uv run playwright show-trace {trace}" if trace else None,
        "tools": [card.to_dict() for card in cards],
    }


def write_run(run: dict[str, Any], folder: Path) -> tuple[Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    data = folder / "try.json"
    data.write_text(json.dumps(run, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    page = folder / "report.html"
    page.write_text(render_html(run), encoding="utf-8")
    return page, data


def text_summary(run: dict[str, Any]) -> str:
    c = run["counts"]
    lines = [f"webmcp-forge-try {run['site_id']}: {c['ok']} of {c['planned']} answered ok" + (f", {c['failed']} failed" if c["failed"] else "") + (f", {c['skipped']} skipped by the plan check" if c["skipped"] else "")]
    for tool in run["tools"]:
        mark = {"ok": "ok   ", "skipped": "SKIP "}.get(tool["status"], "FAIL ")
        lines.append(f"  {mark}{tool['index']:>2}. {tool['title']}  {tool['answer'][:100]}")
    return "\n".join(lines) + "\n"


# ---- html ----

_CSS = """
body { font: 14px/1.45 system-ui, sans-serif; margin: 0; background: #f4f5f7; color: #1b1f24; }
header { background: #1b1f24; color: #fff; padding: 14px 24px; }
header h1 { margin: 0 0 4px; font-size: 20px; } header p { margin: 2px 0; color: #c9d1d9; }
main { max-width: 1100px; margin: 0 auto; padding: 16px 24px 40px; }
code, pre { font: 12px/1.4 ui-monospace, Consolas, monospace; }
pre { background: #eef0f3; padding: 6px 8px; border-radius: 4px; white-space: pre-wrap; word-break: break-word; margin: 4px 0; }
.card { background: #fff; border: 1px solid #d8dce2; border-left: 6px solid #888; border-radius: 6px; padding: 12px 16px; margin: 14px 0; }
.card.ok { border-left-color: #2da44e; } .card.error { border-left-color: #d1242f; }
.card h2 { margin: 0 0 6px; font-size: 16px; } .badge { font-size: 12px; padding: 1px 8px; border-radius: 10px; color: #fff; background: #888; }
.badge.ok { background: #2da44e; } .badge.error { background: #d1242f; } .badge.skipped { background: #9a6700; } .card.skipped { border-left-color: #9a6700; }
.planbox { background: #fff8c5; border: 1px solid #d4a72c; border-radius: 6px; padding: 8px 16px; margin: 12px 0; } .planbox.fine { background: #dafbe1; border-color: #4ac26b; }
details { margin: 4px 0; } summary { cursor: pointer; color: #0550ae; } .facts { background: #f6f8fa; border-radius: 4px; padding: 6px 10px; margin: 4px 0; } .badge.cleanup { background: #6e7781; }
.note { color: #57606a; font-style: italic; } h3 { margin: 12px 0 4px; font-size: 13px; text-transform: uppercase; color: #57606a; letter-spacing: .03em; }
table { border-collapse: collapse; font-size: 13px; } td, th { padding: 2px 10px 2px 0; text-align: left; vertical-align: top; }
.refused { color: #d1242f; font-weight: 600; } ul { margin: 4px 0; padding-left: 20px; }
.pair { display: flex; gap: 12px; flex-wrap: wrap; } .pair figure { margin: 0; flex: 1 1 420px; }
.pair img { width: 100%; border: 1px solid #d8dce2; border-radius: 4px; } figcaption { font-size: 12px; color: #57606a; }
.none { color: #8b949e; }
"""


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _list(items: list[str], css: str = "") -> str:
    return "<ul>" + "".join(f'<li class="{css}"><code>{_e(item)}</code></li>' for item in items) + "</ul>"


def _request_rows(rows: list[dict[str, Any]]) -> str:
    out = []
    for r in rows:
        status = _e(r["status"]) if r.get("status") is not None else f'<span class="refused">{_e(r.get("failed", "failed"))}</span>'
        mark = ' <span class="refused">refused</span>' if r.get("refused") else ""
        host = f' <span class="none">({_e(r["other_host"])})</span>' if r.get("other_host") else ""
        out.append(f"<tr><td>{_e(r['method'])}</td><td><code>{_e(r['path'])}</code>{host}{mark}</td><td>{status}</td></tr>")
    return "<table>" + "".join(out) + "</table>"


def _requests(tool: dict[str, Any]) -> str:
    groups = {"sent": [], "reaction": [], "background": []}
    for r in tool["requests"]:
        groups[r.get("group", "reaction")].append(r)
    parts = []
    parts.append("<p><b>Sent by the tool</b> (the loader's own request for this call)</p>"
                 + (_request_rows(groups["sent"]) if groups["sent"] else '<p class="none">none</p>'))
    parts.append("<p><b>The site's reaction</b> (same-site requests that followed the tool's click or fill)</p>"
                 + (_request_rows(groups["reaction"]) if groups["reaction"] else '<p class="none">none</p>'))
    bg = groups["background"]
    refused_bg = sum(1 for r in bg if r.get("refused"))
    parts.append(f'<details><summary>Background: {len(bg)} request(s) to other hosts (pixels, trackers, chat)'
                 + (f", {refused_bg} refused" if refused_bg else "") + "</summary>"
                 + (_request_rows(bg) if bg else '<p class="none">none</p>') + "</details>")
    if tool["refused"]:
        parts.append('<p class="refused">refused by the guard (never sent), with the reason:</p>' + _list(tool["refused"], "refused"))
    if tool["beacons"]:
        parts.append('<p class="refused">switched off (the page tried to send a write while closing):</p>' + _list(tool["beacons"], "refused"))
    return "".join(parts)


def _facts(tool: dict[str, Any]) -> str:
    info = tool.get("tool_info") or {}
    if not info:
        return ""
    rows = [f"kind: <code>{_e(info.get('kind'))}</code>" + (", <b>consequential</b>" if info.get("consequential") else ", not consequential")]
    routes = info.get("available_on")
    rows.append("available on: " + (", ".join(f"<code>{_e(r)}</code>" for r in routes) if routes else "every page"))
    if info.get("request"):
        rows.append(f"request template: <code>{_e(info['request'])}</code>")
        sent = [r for r in tool["requests"] if r.get("group") == "sent"]
        rows.append("request it sent: " + (", ".join(f"<code>{_e(r['method'])} {_e(r['path'])}</code>" for r in sent[:3]) if sent else "none seen"))
        for name, source in (info.get("sources") or {}).items():
            rows.append(f"value <code>{{{{{_e(name)}}}}}</code>: from {_e(source)}")
    if info.get("steps"):
        rows.append("steps: " + " &rarr; ".join(f"<code>{_e(step)}</code>" for step in info["steps"]))
    if info.get("schema"):
        rows.append(f"input: <code>{_e(info['schema'])}</code>")
    return '<div class="facts">' + "<br>".join(rows) + "</div>"


def _pictures(tool: dict[str, Any]) -> str:
    def figure(name: str | None, caption: str) -> str:
        if not name:
            return f'<figure><p class="none">no picture</p><figcaption>{caption}</figcaption></figure>'
        return f'<figure><a href="{_e(name)}"><img src="{_e(name)}" alt="{caption}" loading="lazy"></a><figcaption>{caption}</figcaption></figure>'

    after = "after (changed parts boxed in red" + (f"; {tool['off_screen']} more are off screen" if tool["off_screen"] else "") + ")"
    return '<div class="pair">' + figure(tool["before"], "before") + figure(tool["after"], after) + "</div>"


def _card(tool: dict[str, Any]) -> str:
    args = json.dumps(tool["args"], ensure_ascii=False)
    badges = f'<span class="badge {tool["status"]}">{tool["status"]}</span>'
    if tool["cleanup"]:
        badges += ' <span class="badge cleanup">clean-up</span>'
    out = [f'<section class="card {tool["status"]}" id="tool-{tool["index"]}">',
           f'<h2>{tool["index"]} of {tool["total"]}: <code>{_e(tool["title"])}</code> {badges}</h2>']
    if tool["note"]:
        out.append(f'<p class="note">{_e(tool["note"])}</p>')
    out.append(f'<p>on <code>{_e(tool["page"])}</code> &middot; {tool["seconds"]} s</p>')
    out.append(_facts(tool))
    out.append(f"<h3>Input</h3><pre>{_e(args)}</pre>")
    out.append(f"<h3>Answer</h3><pre>{_e(tool['answer'])}</pre>")
    if tool.get("answer_full"):
        out.append(f"<details><summary>The full answer ({len(tool['answer_full'])} characters)</summary><pre>{_e(tool['answer_full'])}</pre></details>")
    if tool.get("loader_lines"):
        out.append("<h3>The loader said</h3>" + _list(tool["loader_lines"]))
    if tool["status"] == "skipped":
        out.append("<h3>Not run</h3>" + f"<p>{_e(tool['answer'])}</p>")
        out.append("</section>")
        return "\n".join(out)
    out.append("<h3>Requests</h3>" + _requests(tool))
    out.append("<h3>What changed on the page</h3>" + (_list(tool["changes"]) if tool["changes"] else '<p class="none">nothing visible changed</p>'))
    if tool["touched"]:
        out.append("<h3>What it touched</h3>" + _list(tool["touched"]))
    if tool["dialogs"]:
        out.append("<h3>Boxes the page opened</h3>" + _list(tool["dialogs"]))
    out.append("<h3>Before and after</h3>" + _pictures(tool))
    if tool["notes"]:
        out.append("<h3>Notes</h3>" + _list(tool["notes"]))
    out.append("</section>")
    return "\n".join(out)


def render_html(run: dict[str, Any]) -> str:
    c = run["counts"]
    opts = run["options"]
    flags = ", ".join(f"{k}" for k in ("allow_writes", "no_approval", "watch", "step") if opts.get(k)) or "none"
    head = [f"<h1>webmcp-forge-try: {_e(run['site_id'])}</h1>",
            f"<p>{_e(run['site'])} &middot; {_e(run['started'])} &middot; <b>{c['ok']} of {c['planned']} answered ok</b>"
            + (f", <b>{c['failed']} failed</b>" if c["failed"] else "") + "</p>",
            f"<p>manifest <code>{_e(run['manifest']['source'])}</code> (sha256 {_e(run['manifest']['sha256'][:12])}) &middot; "
            f"loader <code>{_e(run['loader']['source'])}</code> (sha256 {_e(run['loader']['sha256'][:12])}) &middot; options: {_e(flags)}</p>"]
    if run["trace"]:
        head.append(f"<p>Trace (screenshots and page snapshots of every step): <code>{_e(run['show_trace'])}</code></p>")
    if run["videos"]:
        head.append("<p>Video: " + ", ".join(f"<code>{_e(v)}</code>" for v in run["videos"]) + "</p>")
    issues = run.get("plan_check") or []
    if issues:
        box = '<div class="planbox"><b>Plan check: ' + str(len(issues)) + ' entr' + ('y' if len(issues) == 1 else 'ies') + ' cannot run</b>' + _list([f"entry {i['entry']} {i['title']}: {i['problem']}" for i in issues]) + '</div>'
    else:
        box = '<div class="planbox fine"><b>Plan check:</b> every entry fits the manifest (the page is one the tool is available on).</div>'
    index = "".join(f'<a href="#tool-{t["index"]}">{t["index"]}</a> ' for t in run["tools"])
    body = "\n".join(_card(t) for t in run["tools"])
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>webmcp-forge-try {_e(run["site_id"])}</title>'
            f"<style>{_CSS}</style></head><body><header>{''.join(head)}</header><main>{box}<p>Jump to: {index}</p>{body}</main></body></html>\n")


def default_out(site_id: str, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return Path("out") / "try" / site_id / stamp
