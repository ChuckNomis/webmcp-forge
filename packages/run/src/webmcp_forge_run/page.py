"""`run.html` and `index.html`: static pages, no network, no outside file.

The text comes from a scanned site and from a model, so every piece of it goes through `e()` (HTML escape). The
Content-Security-Policy is the backstop: nothing may load from anywhere (`default-src 'none'`); the page's own style
and small filter script run only by hash; images are not allowed at all (the try report has the pictures). Links are
relative, so the folder still works when it is moved or zipped.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote as url_quote

from webmcp_forge_publish.dashboard import _csp_hash, e

from webmcp_forge_run.model import STAGES, plural, stamp_text

STYLE = """
body{font:14px/1.45 system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1b1f24}
header{background:#1b1f24;color:#fff;padding:12px 24px}header h1{margin:0 0 2px;font-size:20px}header p{margin:2px 0;color:#c9d1d9}
header a{color:#9ecbff}header code{background:#30363d;color:#fff}main{padding:14px 24px 40px}code{font:12px/1.4 ui-monospace,Consolas,monospace;background:#eef0f3;padding:0 3px;border-radius:3px;word-break:break-all}
.stages{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin:0 0 14px;padding:0;list-style:none}
.box{background:#fff;border:1px solid #d8dce2;border-top:6px solid #2da44e;border-radius:6px;padding:8px 10px;min-width:0}
.box.missing{border-top-color:#9a6700;background:#fffdf3}.box h2{margin:0 0 4px;font-size:15px}.box p{margin:3px 0}
.tag{font-size:11px;padding:1px 7px;border-radius:9px;color:#fff;background:#2da44e}.tag.missing{background:#9a6700}.tag.bad{background:#d1242f}.tag.warn{background:#9a6700}.tag.mute{background:#6e7781}
.cmd{display:block;margin-top:4px;white-space:pre-wrap;font-size:11px}.note{color:#24292f;background:#fff8c5;border:1px solid #d4a72c;border-radius:6px;padding:6px 12px;margin:8px 0}
.toolbar{display:flex;gap:6px;align-items:center;margin:10px 0;flex-wrap:wrap}button{font:inherit;padding:3px 10px;border:1px solid #afb8c1;background:#fff;border-radius:14px;cursor:pointer}
button[aria-pressed=true]{background:#1b1f24;color:#fff}table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}
th,td{border:1px solid #d8dce2;padding:5px 8px;text-align:left;vertical-align:top}th{background:#eef0f3;position:sticky;top:0}td.name{min-width:150px}
tr.broken td.name{border-left:6px solid #d1242f}tr.ok td.name{border-left:6px solid #2da44e}.muted{color:#6e7781}.bad-text{color:#d1242f;font-weight:600}
ul{margin:2px 0;padding-left:16px}details summary{cursor:pointer;color:#0550ae}.why{color:#d1242f;font-weight:600;margin-top:4px}a{color:#0550ae}
.tries{background:#fff;border:1px solid #d8dce2;border-radius:6px;padding:4px 12px;margin:0 0 14px}.tries li{margin:3px 0}
@media (max-width:900px){.stages{grid-template-columns:1fr}}
"""
SCRIPT = """
(function(){var rows=[].slice.call(document.querySelectorAll('tbody tr[data-f]'));var shown=document.getElementById('shown');
function apply(f){var n=0;rows.forEach(function(r){var on=f==='all'||(' '+r.getAttribute('data-f')+' ').indexOf(' '+f+' ')>=0;r.hidden=!on;if(on)n++;});shown.textContent=n+' of '+rows.length+' tools shown';}
[].slice.call(document.querySelectorAll('button[data-filter]')).forEach(function(b){b.addEventListener('click',function(){
[].slice.call(document.querySelectorAll('button[data-filter]')).forEach(function(x){x.setAttribute('aria-pressed',String(x===b));});apply(b.getAttribute('data-filter'));});});apply('all');})();
"""
FILTERS = (("all", "All"), ("failed", "Failed in try"), ("notpub", "Not published"), ("review", "Review problems"), ("broken", "Chain broken"))
STAGE_TITLE = {"scan": "1. Scan", "draft": "2. Draft", "review": "3. Review", "published": "4. Published", "try": "5. Try"}


def _csp() -> str:
    return (f"default-src 'none'; style-src {_csp_hash(STYLE)}; script-src {_csp_hash(SCRIPT)}; base-uri 'none'; form-action 'none'")


def _shell(title: str, body: str, script: bool) -> str:
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{e(_csp())}"><meta name="referrer" content="no-referrer">'
            f"<title>{e(title)}</title><style>{STYLE}</style></head><body>{body}"
            + (f"<script>{SCRIPT}</script>" if script else "") + "</body></html>\n")


def _link(href: str, text: str) -> str:
    return f'<a href="{e(href)}">{e(text)}</a>'


def _box(key: str, stage: dict[str, Any], view: dict[str, Any]) -> str:
    present = stage["present"]
    tag = '<span class="tag">present</span>' if present else '<span class="tag missing">missing</span>'
    out = [f'<li class="box{"" if present else " missing"}"><h2>{e(STAGE_TITLE[key])} {tag}</h2>']
    if stage.get("error"):
        out.append(f'<p class="bad-text">{e(stage["error"])}</p>')
    if present:
        out.append(f"<p>{e(stage['summary'])}</p>" if stage["summary"] else "")
        if stage.get("extra"):
            out.append(f'<p class="muted">{e(stage["extra"])}</p>')
        if stage.get("code"):                              # #341: which code made this stage; highlighted when the stages differ
            out.append(f'<p class="{"note" if view.get("stage_mixed") else "muted"}">{e("code: " + ", ".join(stamp_text(c) for c in stage["code"]))}</p>')
        if key == "scan" and stage.get("not_run"):         # #340: a gap the reviewer must see
            items = "".join(f'<li>{e(t["goal"])} <span class="muted">({e(t["target"])})</span></li>' for t in stage["not_run"])
            out.append(f'<details class="note" open><summary>{e(plural(len(stage["not_run"]), "explorer task"))} never ran</summary>'
                       f"<ul>{items}</ul></details>")
        if key == "review":
            out.append(f"<p>{_link(stage['href'], 'open review.html')}</p>")
            if stage.get("errors"):
                out.append("<details><summary>first reasons publish would refuse</summary>"
                           + "".join(f'<p class="bad-text">{e(err)}</p>' for err in stage["errors"]) + "</details>")
    else:
        if key == "review" and view["draft"]["present"] and stage.get("summary"):
            out.append(f"<p>{e(stage['summary'])}</p>")
        out.append(f'<p class="muted">Make it with:</p><code class="cmd">{e(stage["command"])}</code>')
        if key == "review" and stage.get("needs_site_map_beside"):
            out.append('<p class="muted">The review needs <code>site-map.json</code> next to the draft.</p>')
        if key == "published" and stage.get("summary"):
            out.append(f"<p>{e(stage['summary'])}</p>")
        out.append(f'<p class="muted">Or, if the file is somewhere else: <code>uv run webmcp-forge-run collect {e(view["site_id"])} --name {e(view["run_name"])} ...</code></p>')
    if key == "try" and present:
        out.append("<ul>" + "".join(_try_item(r) for r in stage["runs"]) + "</ul>")
    return "".join(out) + "</li>"


def _try_item(run: dict[str, Any]) -> str:
    if run["error"]:
        return f'<li><b>{e(run["name"])}</b> <span class="bad-text">{e(run["error"])}</span></li>'
    c = run["counts"]
    text = f"{c['ok']} ok / {c['failed']} failed" + (f" / {c['skipped']} skipped" if c["skipped"] else "")
    parts = [f"<b>{e(run['name'])}</b> {e(text)}", e(run["started"][:19].replace("T", " "))]
    if run["report"]:
        parts.append(_link(run["report"], "report.html"))
    if run["trace_command"]:
        parts.append(f"<code>{e(run['trace_command'])}</code>")
    return "<li>" + " &middot; ".join(parts) + "</li>"


def _evidence_cell(ev: dict[str, Any]) -> str:
    if ev["state"] == "no_tool":
        return '<span class="muted">no draft tool</span>'
    if ev["state"] == "none":
        return '<span class="bad-text">no evidence</span>'
    total = sum(len(g["items"]) for g in ev["groups"])
    head = ", ".join(plural(len(g["items"]), g["label"][:-1]) for g in ev["groups"] if g["items"]) or "no ids"
    out = [f"<details><summary>{e(head)}</summary>"]
    for group in ev["groups"]:
        if group["items"]:
            out.append(f"<b>{e(group['label'])}</b><ul>")
            for item in group["items"]:
                gone = '' if item["found"] else ' <span class="bad-text">missing from the site map</span>'
                out.append(f"<li><code>{e(item['id'])}</code> {e(item['text'])}{gone}</li>")
            out.append("</ul>")
    out.append("</details>")
    if not total:
        out = [f"<span>{e(head)}</span>"]
    if ev["missing"]:
        out.append(f'<div class="bad-text">{e(plural(ev["missing"], "id"))} missing from the site map</div>')
    if not ev["have_map"]:
        out.append('<div class="muted">no site map in this run: ids only</div>')
    return "".join(out)


def _draft_cell(d: dict[str, Any] | None) -> str:
    if d is None:
        return '<span class="bad-text">not in the draft</span>'
    conf = f", confidence {d['confidence']}" if isinstance(d["confidence"], (int, float)) and not isinstance(d["confidence"], bool) else ""
    out = [f"<code>{e(d['kind'])}</code>{'<b> consequential</b>' if d['consequential'] else ', not consequential'}{e(conf)}",
           f"<div>{e(d['description'])}</div>"]
    if d["notes"]:
        out.append('<details><summary>' + e(plural(len(d["notes"]), "review note")) + "</summary><ul>" + "".join(f"<li>{e(n)}</li>" for n in d["notes"]) + "</ul></details>")
    return "".join(out)


def _review_cell(r: dict[str, Any] | None) -> str:
    if r is None:
        return '<span class="muted">-</span>'
    tags = "".join(f'<span class="tag {"bad" if f in ("problem", "login", "no_evidence", "low") else "warn" if f in ("asks", "writes", "note", "loader_asks") else "mute"}">{e(f)}</span> ' for f in r["flags"])
    errs = "".join(f'<div class="bad-text">{e(x)}</div>' for x in r["errors"][:3])
    return tags + errs


def _try_cell(cells: list[dict[str, Any]]) -> str:
    if not cells:
        return '<span class="muted">no try run</span>'
    out = []
    for cell in cells:
        tone = {"ok": "", "error": "bad", "skipped": "warn", "not_tried": "mute"}.get(cell["status"], "bad")
        label = {"error": "failed", "not_tried": "not tried"}.get(cell["status"], cell["status"])
        line = f'<b>{e(cell["run"])}</b> <span class="tag {tone}">{e(label)}</span>'
        for card in cell["cards"]:
            link = ""
            if card["index"] is not None and cell.get("has_report"):
                link = " " + _link(f"{cell['dir']}/report.html#tool-{card['index']}", f"card {card['index']}")
            line += f"<div>{e(card['answer'])}{link}</div>"
        out.append(f"<div>{line}</div>")
    return "".join(out)


def _row(row: dict[str, Any]) -> str:
    broken = row["break_stage"] is not None
    first = f'<code>{e(row["name"])}</code>'
    if broken:
        first += f'<div class="why">breaks at {e(row["break_stage"])}: {e(row["break_text"])}</div>'
    pub = {True: '<span class="tag">yes</span>', False: '<span class="tag bad">no</span>', None: '<span class="muted">no manifest</span>'}[row["published"]]
    flags = " ".join(row["filters"])
    return (f'<tr class="{"broken" if broken else "ok"}" data-f="{e(flags)}"><td class="name">{first}</td>'
            f'<td>{_evidence_cell(row["evidence"])}</td><td>{_draft_cell(row["draft"])}</td><td>{_review_cell(row["review"])}</td>'
            f"<td>{pub}</td><td>{_try_cell(row['try'])}</td></tr>")


def render_run(view: dict[str, Any], *, generated_at: str) -> str:
    boxes = "".join(_box(k, view[k], view) for k in STAGES)
    notes = "".join(f'<div class="note">{e(n)}</div>' for n in view["notes"])
    filters = "".join(f'<button type="button" data-filter="{k}" aria-pressed="{str(k == "all").lower()}">{e(v)}</button>' for k, v in FILTERS)
    rows = "".join(_row(r) for r in view["rows"])
    table = ("<table><thead><tr><th>Tool</th><th>Scan: what it was built from</th><th>Draft</th><th>Review</th><th>Published</th>"
             f"<th>Try</th></tr></thead><tbody>{rows}</tbody></table>") if view["rows"] else '<p class="muted">No tools yet: there is no draft, manifest or try run to list.</p>'
    code = view["code"]
    warn = code["status"] != "ok" or code["mixed"]
    # code_history: the checkouts webmcp-forge-run itself ran from (#336); the stages' own stamps are the "across stages" note (#341)
    mixed = (" Mixed code: webmcp-forge-run collected or built this run from more than one commit (see code_history in run.json)."
             if code["mixed"] else "")
    body = (f'<header><h1>Run {e(view["run_name"])} of {e(view["site_id"])}</h1><p>{e(view["line"])}</p>'
            f'<p class="{"note" if warn else "muted"}">Code: {e(code["text"])}.{e(mixed)}</p>'
            f'<p>Built {e(generated_at)} by <code>webmcp-forge-run page</code> &middot; {_link("../../index.html", "all runs")} &middot; '
            f'{_link("run.json", "run.json")}</p></header><main>{notes}<ol class="stages">{boxes}</ol>'
            f'<div class="toolbar" role="group" aria-label="Show">{filters}<span id="shown" aria-live="polite"></span></div>{table}'
            '<p class="muted">The page holds site data: like everything in <code>out/</code>, never commit it.</p></main>')
    return _shell(f"Run {view['run_name']} of {view['site_id']}", body, script=True)


def render_index(runs: list[dict[str, Any]], *, generated_at: str) -> str:
    """`runs`: dicts with site_id, run_name, updated, line (newest first)."""
    items = "".join(
        f"<tr><td>{e(r['site_id'])}</td><td>{_link(url_quote(r['site_id']) + '/' + url_quote(r['run_name']) + '/run.html', r['run_name'])}</td>"
        f"<td>{e(r['updated'][:19].replace('T', ' '))}</td><td>{e(r['line'])}</td><td>{e(r['code'])}</td></tr>" for r in runs)
    table = (f"<table><thead><tr><th>Site</th><th>Run</th><th>Date (UTC)</th><th>Stages</th><th>Code</th></tr></thead><tbody>{items}</tbody></table>"
             if runs else '<p class="muted">No runs yet.</p>')
    body = (f'<header><h1>Runs</h1><p>{e(plural(len(runs), "run"))}, newest first. Built {e(generated_at)} by <code>webmcp-forge-run</code>.</p></header>'
            f'<main>{table}<p class="muted">The pages hold site data: like everything in <code>out/</code>, never commit them.</p></main>')
    return _shell("Runs", body, script=False)
