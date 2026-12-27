"""Turn reviewed drafts (`review.DraftReview`) into one static HTML page.

The page needs no server: open the file in a browser. It loads nothing from the network, and its
Content-Security-Policy lets only its own style and script run (by hash), because the text on it comes
from a scanned site and from a model: every piece of it is escaped, and the policy is the backstop.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import re
from typing import Any
from urllib.parse import SplitResult, urlsplit

from webmcp_forge_schema.approval import approval_level, site_read_posts

from webmcp_forge_publish.review import DraftReview, ToolReview, _dict, _list, _origins, _plural, number_text

BADGES = {   # flag code -> (label, colour class); the order here is the order on a card
    "problem": ("Problem", "bad"),
    "asks": ("Asks first", "warn"),
    "writes": ("Changes data", "info"),
    "read": ("Read only", "ok"),
    "loader_asks": ("Loader asks", "warn"),
    "login": ("Uses login", "warn"),
    "low": ("Low confidence", "low"),
    "no_evidence": ("No evidence", "low"),
    "note": ("Agent note", "plain"),
    "checked": ("Checked", "ok"),
    "unchecked": ("Not checked", "plain"),
    "old_check": ("Old check", "warn"),
}
FILTERS = [("all", "All tools"), ("must", "Must check"), ("asks", "Asks first"),
           ("writes", "Changes data"), ("problem", "Problems")]
# The decision list starts with the most serious: a problem blocks publish; a login pass or a tool built
# on nothing can leak or misfire; a write without asking has no safety net; asking first has one.
SEVERITY = ["problem", "loader_asks", "login", "no_evidence", "low", "writes", "asks", "note"]
MAX_ENUM = 8


def e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _code(value: Any) -> str:
    return f"<code>{e(value)}</code>"


def _json(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def _split(url: Any) -> SplitResult | None:
    """The parts of an address, or None when it is not a string or cannot be parsed (`https://[broken`)."""
    if not isinstance(url, str):
        return None
    try:
        return urlsplit(url)
    except ValueError:
        return None


def _link(url: Any, text: Any) -> str:
    """A link only for an http(s) address; anything else (javascript:, data:, unparsable) is plain text."""
    parts = _split(url)
    if parts is not None and parts.scheme in ("http", "https"):
        return f'<a href="{e(url)}" rel="noreferrer noopener" target="_blank">{e(text)}</a>'
    return e(text)


_SHELL_SAFE = re.compile(r"[A-Za-z0-9_./:-]+")
_SINGLE_QUOTES = "'‘’‚‛"          # PowerShell also ends a '...' string at the curly ones
_DOUBLE_QUOTES = '"“”„'                # PowerShell reads the curly ones as " too
_DOUBLE_QUOTE_SPECIAL = '$`\\!'


def shell_arg(path: str) -> str | None:
    """`path` as one literal argument that bash and PowerShell read the same way, or None if no quoting fits both."""
    if path.startswith("-"):
        path = "./" + path                              # else argparse reads it as an option
    if any(q in path for q in _DOUBLE_QUOTES):
        return None                                     # PowerShell 5.1 drops a " inside an argument to a program
    if _SHELL_SAFE.fullmatch(path):
        return path
    if not any(q in path for q in _SINGLE_QUOTES):
        return f"'{path}'"                              # nothing is special inside '...' in either shell
    if not any(c in path for c in _DOUBLE_QUOTE_SPECIAL):
        return f'"{path}"'                              # without $ ` \ ! a "..." string is literal in both
    return None


def _csp_hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


# --- one tool ------------------------------------------------------------------------------------

def _schema_type(schema: dict[str, Any]) -> str:
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = " or ".join(str(k) for k in kind)
    if kind == "array":
        inner = _dict(schema.get("items")).get("type")
        return f"array of {inner}" if isinstance(inner, str) else "array"
    if "enum" in schema and not kind:
        return "choice"
    return str(kind) if kind else "any"


def _schema_rules(schema: dict[str, Any]) -> list[str]:
    rules = []
    if isinstance(schema.get("enum"), list):
        values = schema["enum"]
        shown = ", ".join(json.dumps(v, ensure_ascii=False) for v in values[:MAX_ENUM])
        more = f" and {len(values) - MAX_ENUM} more" if len(values) > MAX_ENUM else ""
        rules.append(f"one of {shown}{more}")
    if "const" in schema:
        rules.append(f"always {json.dumps(schema['const'], ensure_ascii=False)}")
    for key, word in (("format", "format"), ("pattern", "pattern"), ("minLength", "at least {} characters"),
                      ("maxLength", "at most {} characters"), ("minimum", "at least {}"), ("maximum", "at most {}"),
                      ("exclusiveMinimum", "more than {}"), ("exclusiveMaximum", "less than {}"),
                      ("multipleOf", "a multiple of {}"), ("minItems", "at least {} items"),
                      ("maxItems", "at most {} items")):
        if key in schema:
            rules.append(word.format(schema[key]) if "{}" in word else f"{word} {schema[key]}")
    if "default" in schema:
        rules.append(f"default {json.dumps(schema['default'], ensure_ascii=False)}")
    if isinstance(schema.get("properties"), dict) and schema["properties"]:
        rules.append("fields: " + ", ".join(schema["properties"]))
    return rules


def _inputs(tool: dict[str, Any]) -> str:
    schema = _dict(tool.get("input_schema"))
    props = _dict(schema.get("properties"))
    if not props:
        return '<p class="muted">No inputs.</p>'
    required = {r for r in _list(schema.get("required")) if isinstance(r, str)}
    rows = []
    for name, prop in props.items():
        prop = _dict(prop)
        rules = "<br>".join(e(r) for r in _schema_rules(prop)) or '<span class="muted">none</span>'
        rows.append(f"<tr><td>{_code(name)}</td><td>{e(_schema_type(prop))}</td>"
                    f"<td>{'yes' if name in required else 'no'}</td><td>{rules}</td>"
                    f"<td>{e(prop.get('description', ''))}</td></tr>")
    extra = "" if schema.get("additionalProperties") is False else '<p class="muted">Other inputs are not refused (no <code>additionalProperties: false</code>).</p>'
    return ('<div class="scroll"><table class="inputs"><thead><tr><th>Input</th><th>Type</th><th>Required</th>'
            f'<th>Rules</th><th>Description</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>{extra}')


def _action(tool: dict[str, Any]) -> str:
    action = _dict(tool.get("action"))
    kind = action.get("type")
    if kind == "api_call":
        req = _dict(action.get("request"))
        parts = [f'<p><code class="call">{e(req.get("method", "?"))} {e(req.get("path", "?"))}</code></p>']
        if req.get("query"):
            parts.append(f"<p>Query:</p><pre>{e(_json(req['query']))}</pre>")
        if "body" in req:
            encoding = f" (sent as {e(req['encoding'])})" if req.get("encoding") else ""
            parts.append(f"<p>Body{encoding}:</p><pre>{e(_json(req['body']))}</pre>")
        csrf = _dict(req.get("csrf"))
        if csrf:
            parts.append(f"<p>CSRF token: read from the {e(csrf.get('from', '?'))} {_code(csrf.get('name', '?'))}, "
                         f"sent as the {e(csrf.get('send_as', '?'))} {_code(csrf.get('key', '?'))}.</p>")
        if req.get("auth") is True:
            parts.append("<p>Sends the visitor's login pass (see the manifest's <code>auth</code> block).</p>")
        output = _dict(action.get("output"))
        if output:   # #4: what the agent gets, and where each field comes from
            rows = "".join(f"<tr><td>{_code(k)}</td><td>{_code(v)}</td></tr>" for k, v in _dict(output.get("fields")).items())
            source = _code(output["from"]) if "from" in output else "the answer"
            parts.append(f'<p>Returns only these fields of {source}:</p><table class="pairs"><thead><tr><th>New name</th>'
                         f'<th>Site field</th></tr></thead><tbody>{rows}</tbody></table>')
        if action.get("navigate_to"):
            parts.append(f"<p>Then opens {_code(action['navigate_to'])}.</p>")
        return "".join(parts)
    if kind == "declarative_form":
        fields = _dict(action.get("fields"))
        rows = "".join(f"<tr><td>{_code(k)}</td><td>{_code(v)}</td></tr>" for k, v in fields.items())
        table = (f'<table class="pairs"><thead><tr><th>Input</th><th>Field</th></tr></thead><tbody>{rows}</tbody></table>'
                 if rows else "")
        return f"<p>Fills and submits the form {_code(action.get('form_selector', '?'))}.</p>{table}"
    if kind == "dom_simulation":
        steps = []
        for step in _list(action.get("steps")):
            step = _dict(step)
            op = step.get("op", "?")
            text = e(op)
            if op == "navigate":
                text += f" to {_code(step.get('url', '?'))}"
            elif "selector" in step:
                text += f" {_code(step['selector'])}"
            if "value" in step and op != "navigate":
                text += f" with {_code(step['value'])}"
            steps.append(f"<li>{text}</li>")
        return f"<p>Drives the page step by step:</p><ol class=\"steps\">{''.join(steps)}</ol>"
    if kind == "bridge_call":
        return (f"<p>Calls the page's bridge method {_code(action.get('method', '?'))} with:</p>"
                f"<pre>{e(_json(action.get('args', {})))}</pre>")
    return f"<p class=\"bad-text\">Unknown action type {_code(kind)}.</p>"


def _safety(tool: dict[str, Any], origins: list[str], site_map: dict[str, Any] | None = None) -> str:
    chips = []
    for key in ("consequential", "requires_end_user_approval"):
        if key in tool:
            chips.append(f"<li>{e(key)}: <b>{e(json.dumps(tool[key]))}</b></li>")
    action = _dict(tool.get("action"))
    if action.get("type") in ("api_call", "bridge_call"):  # a form or a click is judged on the page
        level, why = approval_level(action, origins, *site_read_posts(site_map))
        chips.append(f"<li>approval level: <b>{e(level)}</b>{f' ({e(why)})' if why else ''}</li>")
    for key, value in _dict(tool.get("annotations")).items():
        chips.append(f"<li>{e(key)}: <b>{e(json.dumps(value, ensure_ascii=False))}</b></li>")
    pages = [p for p in _list(tool.get("available_on")) if isinstance(p, str)]
    where = ("Registered on " + ", ".join(_code(p) for p in pages) + ".") if pages else "Registered on every page of the site."
    return f'<ul class="chips">{"".join(chips)}</ul><p>{where}</p>'


def _page_text(page: dict[str, Any]) -> str:
    url = page.get("url", "")
    parts = _split(url)
    shown = (parts.path or "/") + (f"?{parts.query}" if parts.query else "") if parts and parts.netloc else url
    title = f" · {e(page['title'])}" if page.get("title") else ""
    return f"{_link(url, shown)}{title}"


def _evidence_item(draft: DraftReview, kind: str, item_id: Any) -> str:
    entry = draft.lookup.get(kind, {}).get(item_id) if isinstance(item_id, str) else None
    label = _code(item_id)
    if entry is None:
        missing = "" if draft.site_map is None else ' <span class="bad-text">not in the site-map</span>'
        return f"<li>{label}{missing}</li>"
    if kind == "page":
        return f"<li>{label} {_page_text(entry)}</li>"
    if kind == "request":
        status = entry.get("status")
        dry = " (not sent: dry run)" if entry.get("not_sent") else ""
        return (f"<li>{label} {e(entry.get('method', '?'))} {e(entry.get('path_template') or entry.get('url', '?'))}"
                f" → {e(status if status is not None else 'no answer')}{e(dry)}</li>")
    if kind == "form":
        return f"<li>{label} form {_code(entry.get('selector', '?'))} on {e(entry.get('page_id', '?'))}</li>"
    risk = f" (risk: {e(entry['risk'])})" if entry.get("risk") else ""
    return f"<li>{label} “{e(entry.get('text') or entry.get('selector', '?'))}”{risk}</li>"


def _evidence(draft: DraftReview, tool: ToolReview) -> str:
    ev = tool.evidence
    if ev is None:
        return '<p class="bad-text">No evidence for this tool.</p>'
    parts = []
    confidence = ev.get("confidence")
    if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
        meter = (f' <meter min="0" max="1" low="0.7" high="0.85" optimum="1" value="{e(confidence)}"></meter>'
                 if 0 <= confidence <= 1 else ' <span class="bad-text">(not between 0 and 1)</span>')
        parts.append(f'<p class="confidence">Confidence <b>{e(number_text(confidence))}</b>{meter}</p>')
    if ev.get("tier_reason"):
        parts.append(f"<p>{e(ev['tier_reason'])}</p>")
    if draft.site_map is None:
        parts.append('<p class="muted">No site-map next to the draft, so the evidence shows only ids.</p>')
    for kind, key, title in (("page", "page_ids", "Pages"), ("request", "request_ids", "Requests"),
                             ("form", "form_ids", "Forms"), ("action", "action_ids", "Buttons and links")):
        ids = _list(ev.get(key))
        if ids:
            items = "".join(_evidence_item(draft, kind, i) for i in ids)
            parts.append(f'<div class="ev"><h6>{title}</h6><ul>{items}</ul></div>')
    return "".join(parts)


def _rescans_table(draft: DraftReview) -> str:
    """#56: the draft's rescan requests, each with the last `rescans` log entry of the same list (its
    `list_sha256` is the draft's hash: ids restart at r1 with every agent run) and id and kind. Not the
    target: ids are unique in one list, and the explorer logs a redacted path (#375)."""
    sha = _dict(draft.result).get("rescan_site_map_sha256")
    log = {(x.get("rescan_id"), x.get("kind")): x
           for x in _list(_dict(draft.site_map).get("rescans"))
           if isinstance(x, dict) and sha and x.get("list_sha256") == sha}

    def evidence(items: Any) -> str:
        return ", ".join(_code(f"{k} {v}") for x in _list(items) if isinstance(x, dict) for k, v in x.items()) or "none"

    rows = []
    for r in draft.rescans:
        target = _dict(r.get("target"))
        ran = log.get((r.get("id"), r.get("kind")))
        result = f"{e(ran.get('status', ''))}: {e(ran.get('detail', ''))}" if ran else "not run yet"
        rows.append(f"<tr><td>{_code(r.get('id', ''))}</td><td>{e(r.get('kind', ''))}</td>"
                    f"<td>{_code(target.get('form_id') or target.get('url') or '')}</td><td>{e(r.get('reason', ''))}</td>"
                    f"<td>{evidence(r.get('evidence'))}</td><td>{result}</td></tr>")
    return (f'<div class="rescans"><h3>Rescans asked <span class="count">{len(draft.rescans)}</span></h3>'
            '<p class="muted">Advice, not a problem: publishing does not need them. Run them with '
            '<code>webmcp-forge-scan --rescan</code> on this draft (kind explore: <code>webmcp-forge-explore --rescan</code>), '
            'then the agent again. The two write kinds (probe_limits, retry_rejected) also need --allow-mutations '
            'and write scope.</p>'
            '<div class="scroll"><table><thead><tr><th>Id</th><th>Kind</th><th>Target</th><th>Why</th>'
            f'<th>Evidence</th><th>Result</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></div>')


def _badges(flags: list[str]) -> str:
    return "".join(f'<span class="badge {BADGES[f][1]}">{BADGES[f][0]}</span>' for f in BADGES if f in flags)


def _tool_card(draft_index: int, draft: DraftReview, tool: ToolReview) -> str:
    t = tool.tool
    action = _dict(t.get("action"))
    req = _dict(action.get("request"))
    flags = tool.flags + (["must"] if tool.must_check else [])
    search = " ".join(str(x) for x in (tool.name, t.get("description", ""), action.get("type", ""),
                                        req.get("method", ""), req.get("path", ""))).lower()
    why = "".join(f"<li>{e(d)}</li>" for d in tool.decisions)
    errors = "".join(f"<li>{e(x)}</li>" for x in tool.errors)
    notes = "".join(f"<li>{e(n)}</li>" for n in tool.notes)
    check = _dict(tool.check)
    checked = (f'<p class="check"><b>Check (webmcp-forge-replay):</b> {e(check.get("status", ""))}: {e(check.get("reason", ""))}</p>'
               if check else "")
    if tool.old_check:   # #485: the check is of another manifest, so its result says nothing now
        checked = '<p class="check"><b>Old check: run webmcp-forge-replay again.</b></p>' + checked
    return _card_html(draft_index, draft, tool, t, action, flags, search, why, errors, notes, checked)


def _allow_box(t: dict[str, Any]) -> str:
    """#105: the plain words of the loader's "Allow?" box, as the visitor will read them (placeholders still in)."""
    approval = _dict(t.get("approval"))
    summary = approval.get("summary") if isinstance(approval.get("summary"), str) else None
    terms = [x for x in approval.get("terms", []) if isinstance(x, str)] if isinstance(approval.get("terms"), list) else []
    shown = ", ".join(terms)
    if summary:
        return f'<p class="ask">The "Allow?" box says: {e(summary)}{f" (then: {e(shown)})" if shown else ""}</p>'
    if shown:
        return f'<p class="ask">The "Allow?" box shows: {e(shown)}</p>'
    if t.get("consequential") is True or t.get("requires_end_user_approval") is True:
        return ('<p class="ask muted">The "Allow?" box has no plain sentence: it shows the technical line and the input '
                "only (no approval block).</p>")
    return ""


def _card_html(draft_index, draft, tool, t, action, flags, search, why, errors, notes, checked) -> str:
    return f"""
<article class="tool{' decide' if tool.needs_decision else ''}" id="d{draft_index}-t{tool.index + 1}" data-flags="{e(' '.join(flags))}" data-text="{e(search)}">
  <div class="tool-head"><h4><code>{e(tool.name)}</code></h4><span class="tier">{e(action.get('type', 'no action'))}</span>{_badges(tool.flags)}</div>
  <p class="desc">{e(t.get('description', '')) or '<span class="muted">No description.</span>'}</p>
  {_allow_box(t)}
  {f'<div class="why"><h5>Why look</h5><ul>{why}</ul></div>' if why else ''}
  {f'<div class="errors"><h5>Problems</h5><ul>{errors}</ul></div>' if errors else ''}
  {f'<div class="tnotes"><h5>Agent notes</h5><ul>{notes}</ul></div>' if notes else ''}
  {checked}
  <div class="cols">
    <div><h5>What it does</h5>{_action(t)}</div>
    <div><h5>Safety</h5>{_safety(t, _origins(_dict(_dict(draft.result).get("manifest"))), draft.site_map)}</div>
  </div>
  <h5>Inputs</h5>{_inputs(t)}
  <h5>Evidence</h5>{_evidence(draft, tool)}
  <details class="raw"><summary>Raw JSON</summary><pre>{e(_json(tool.raw))}</pre></details>
</article>"""


# --- one draft -----------------------------------------------------------------------------------

def _facts(draft: DraftReview) -> str:
    result = _dict(draft.result)
    scan = _dict(result.get("scan"))
    manifest = _dict(result.get("manifest"))
    usage = _dict(scan.get("token_usage"))
    rows = [("File", _code(draft.label))]
    if scan.get("target_url"):
        rows.append(("Site", _link(scan["target_url"], scan["target_url"])))
    if scan.get("started_at"):
        mutations = _dict(scan.get("limits")).get("allow_mutations")
        mode = (" · scan sent forms (--allow-mutations)" if mutations is True
                else " · safe scan (no forms sent)" if mutations is False else "")
        rows.append(("Scanned", f"{e(scan['started_at'])}{e(mode)}"))
    if scan.get("model"):
        tokens = ""
        if isinstance(usage.get("input_tokens"), int) and isinstance(usage.get("output_tokens"), int):
            tokens = f" · {usage['input_tokens']:,} tokens in, {usage['output_tokens']:,} out"
        rows.append(("Model", f"{e(scan['model'])}{e(tokens)}"))
    origins = [o for o in _list(manifest.get("origins")) if isinstance(o, str)]
    if origins:
        rows.append(("Origins", ", ".join(_code(o) for o in origins)))
    allow = [o for o in _list(manifest.get("endpoint_allowlist")) if isinstance(o, str)]
    rows.append(("Other origins", ", ".join(_code(o) for o in allow) if allow else "none"))
    framers = [o for o in _list(manifest.get("allow_in_frames_from")) if isinstance(o, str)]
    if framers:
        rows.append(("May frame the site", ", ".join(_code(o) for o in framers)))
    rows.append(("Site-map", "next to the draft" if draft.site_map is not None else '<span class="bad-text">not found</span>'))
    if draft.sha256:
        rows.append(("sha256", f'<code class="hash">{e(draft.sha256)}</code>'))
    return '<dl class="facts">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"


def _status(draft: DraftReview) -> str:
    if draft.render_error:
        return '<span class="status bad">Cannot show</span>'
    if draft.read_error:
        return '<span class="status bad">Cannot read</span>'
    if draft.ready:
        return '<span class="status ok">Ready to publish</span>'
    return '<span class="status bad">Publish would refuse it</span>'


def _decisions(draft_index: int, draft: DraftReview) -> str:
    """One draft's block of the left list: its name and status, then what a person must check and what is good to know."""
    head = (f'<h3><a href="#d{draft_index}">{e(draft.site_id)}</a> {_status(draft)}</h3>')
    if draft.read_error or draft.render_error:
        return f'<section class="decisions">{head}<p class="muted">Nothing to check here: see the box on the right.</p></section>'

    def severity(tool: ToolReview) -> int:
        return min((SEVERITY.index(f) for f in tool.flags if f in SEVERITY), default=len(SEVERITY))

    key = (draft.sha256 or "x")[:12]                      # a changed draft has a new hash, so old ticks do not carry over

    def tool_item(tool: ToolReview) -> str:
        card = f"d{draft_index}-t{tool.index + 1}"
        return (f'<li><input type="checkbox" data-key="{e(key)}:{e(tool.name)}" data-card="{card}" aria-label="Checked: {e(tool.name)}"> '
                f'<a href="#{card}"><code>{e(tool.name)}</code></a> {_badges(tool.flags)}'
                f'<br><span class="muted">{e(" ".join(tool.decisions))}</span></li>')

    listed = sorted((t for t in draft.tools if t.needs_decision), key=lambda t: (severity(t), t.index))
    groups = [("Must check", [f'<li class="site-item">{e(d)}</li>' for d in draft.site_decisions]
               + [tool_item(t) for t in listed if t.must_check], sum(t.must_check for t in listed)),
              ("Good to know", [tool_item(t) for t in listed if not t.must_check]
               + [f'<li class="site-item">{e(d)}</li>' for d in draft.site_info], sum(not t.must_check for t in listed))]
    body = "".join(f'<h4 class="group">{title} <span class="count">{e(_plural(n, "tool"))}</span></h4><ol>{"".join(items)}</ol>'
                   for title, items, n in groups if items)
    if not body:
        body = '<p class="muted">Nothing: every tool is read only, confident and has no notes.</p>'
    progress = f'<p class="progress" data-total="{len(listed)}">0 of {len(listed)} checked</p>' if listed else ""
    return f'<section class="decisions">{head}{progress}{body}</section>'


def _side(drafts: list[DraftReview]) -> str:
    """The left list. It is built after the sections, because a section that fails sets `render_error`."""
    blocks = []
    for i, d in enumerate(drafts, 1):
        try:
            blocks.append(_decisions(i, d))
        except Exception as exc:
            blocks.append(f'<section class="decisions"><h3>{e(d.site_id)}</h3><p class="bad-text">{e(type(exc).__name__)}: {e(exc)}</p></section>')
    pages = []
    for i, d in enumerate(drafts, 1):
        try:
            pages.append(_pages(i, d))
        except Exception as exc:
            pages.append(f'<h3>{e(d.site_id)}</h3><p class="bad-text">{e(type(exc).__name__)}: {e(exc)}</p>')
    return ('<div class="tabs" role="tablist" aria-label="List">'
            '<button type="button" role="tab" id="tab-decide" data-tab="decide" aria-selected="true" aria-controls="panel-decide">Check these</button>'
            '<button type="button" role="tab" id="tab-pages" data-tab="pages" aria-selected="false" aria-controls="panel-pages">By page</button></div>'
            '<p class="muted ticks-note">Ticks are saved in this browser only. Publish does not read them: approving is still done by the publish command.</p>'
            f'<div id="panel-decide" role="tabpanel" aria-labelledby="tab-decide">{"".join(blocks)}</div>'
            f'<section class="by-page" id="panel-pages" role="tabpanel" aria-labelledby="tab-pages" hidden>{"".join(pages)}</section>')


def _route(draft: DraftReview, page_id: Any) -> str:
    """A page's route (`/reservation/{id}`) from the site-map, or its id when the site-map has no such page."""
    page = draft.lookup.get("page", {}).get(page_id) if isinstance(page_id, str) else None
    if page is None:
        return str(page_id)
    route = page.get("route_template")
    if isinstance(route, str) and route:
        return route
    parts = _split(page.get("url"))
    return (parts.path or "/") if parts and parts.netloc else str(page.get("url") or page_id)


def _tool_line(draft_index: int, tool: ToolReview, seen: str = "") -> str:
    return (f'<li><a href="#d{draft_index}-t{tool.index + 1}"><code>{e(tool.name)}</code></a> {_badges(tool.flags)}'
            f'{f" <span class=muted>{e(seen)}</span>" if seen else ""}</li>')


def _pages(draft_index: int, draft: DraftReview) -> str:
    """One draft's tools per page: first the pages some tools are limited to (`available_on`), then the tools the
    loader registers on every page, each with the pages the scan saw it on."""
    head = f'<h3><a href="#d{draft_index}">{e(draft.site_id)}</a></h3>'
    if draft.read_error or draft.render_error or not draft.tools:
        return f'{head}<p class="muted">No tools to list.</p>'
    limited: dict[str, list[ToolReview]] = {}
    everywhere: list[ToolReview] = []
    for tool in draft.tools:
        pages = [p for p in _list(tool.tool.get("available_on")) if isinstance(p, str)]
        for page in dict.fromkeys(pages):
            limited.setdefault(page, []).append(tool)
        if not pages:
            everywhere.append(tool)
    parts = [head]
    for page in sorted(limited):
        lines = "".join(_tool_line(draft_index, t) for t in limited[page])
        parts.append(f'<h4><code>{e(page)}</code> <span class="count">{e(_plural(len(limited[page]), "tool"))}</span></h4><ul>{lines}</ul>')
    if everywhere:
        lines = []
        for tool in everywhere:
            seen = list(dict.fromkeys(_route(draft, i) for i in _list(_dict(tool.evidence).get("page_ids"))))
            lines.append(_tool_line(draft_index, tool, f"seen on {', '.join(seen)}" if seen else ""))
        parts.append(f'<h4>Registered on every page <span class="count">{e(_plural(len(everywhere), "tool"))}</span></h4><ul>{"".join(lines)}</ul>')
    return "".join(parts)


def _draft_section(draft_index: int, draft: DraftReview) -> str:
    head = f'<div class="site-head"><h2 id="d{draft_index}-h">{e(draft.site_id)}</h2>{_status(draft)}</div>'
    if draft.read_error:
        return (f'<section class="site" id="d{draft_index}" aria-labelledby="d{draft_index}-h">{head}'
                f'<dl class="facts"><dt>File</dt><dd>{_code(draft.label)}</dd></dl>'
                f'<div class="problems"><h3>Why it cannot be shown</h3><p>{e(draft.read_error)}</p></div></section>')
    parts = [head, _facts(draft)]
    if draft.errors:
        items = "".join(f"<li>{e(x.strip())}</li>" for x in draft.errors)
        parts.append(f'<div class="problems"><h3>Why publish would refuse it</h3><ul>{items}</ul>'
                     "<p>Fix the draft (or run the agent again), then build this page again.</p></div>")
    else:
        flags = f"--approve --expect-sha256 {(draft.sha256 or '')[:12]}"
        arg = shell_arg(draft.label)   # None: no quoting fits both shells, so no command
        how = (f"<pre><code>{e(f'uv run webmcp-forge-publish export {arg} {flags}')}</code></pre>" if arg is not None else
               f"<p>Run <code>webmcp-forge-publish export</code> on this file with <code>{e(flags)}</code>. Its path needs "
               "quoting that differs between bash and PowerShell, so no command is shown.</p>")
        parts.append(f'<div class="publish"><h3>To export it after your review</h3>{how}'
                     "<p class=\"muted\">Run it from the folder you built this page in. The hash ties your approval to "
                     "this exact file: if the file changes, export refuses it. It writes the folder for your site and its DEPLOY.md.</p>"
                     "<p class=\"muted\">To try the tools on the real site first, add <code>--preview</code>: only visitors "
                     "who open a page of the site with <code>?webmcp-forge=preview</code> (or have the cookie "
                     "<code>webmcp_forge_preview=1</code>) get them, until you export again without it (#319).</p></div>")
    if draft.changes:
        items = "".join(f"<li>{e(c)}</li>" for c in draft.changes)
        parts.append(f'<div class="problems"><h3>Hand edits since the drafter wrote it</h3><ul>{items}</ul></div>')
    else:
        parts.append('<p class="muted">' + ("No hand edits since the drafter wrote it." if draft.original_found
                     else "No agent original found (scan-result.original.json), so hand edits cannot be shown.") + "</p>")
    cards = "".join(_tool_card(draft_index, draft, t) for t in draft.tools)
    parts.append(f'<h3>Tools <span class="count">{len(draft.tools)}</span></h3>'
                 f'<div class="tools">{cards}<p class="none-shown muted" hidden>No tool here matches the filter.</p></div>')
    if draft.jobs:
        rows = "".join(f"<tr><td>{e(j.get('job', ''))}</td><td>{e(j.get('tool') or 'none: ' + str(j.get('skip', '')))}</td></tr>"
                       for j in draft.jobs)
        parts.append(f'<div class="jobs"><h3>Main jobs of the owner</h3><div class="scroll"><table><thead><tr><th>Job</th>'
                     f'<th>Done by</th></tr></thead><tbody>{rows}</tbody></table></div></div>')
    if draft.rescans:
        parts.append(_rescans_table(draft))
    if draft.skipped:
        rows = "".join(f"<tr><td>{e(s.get('target', ''))}</td><td>{e(s.get('reason', ''))}</td></tr>" for s in draft.skipped)
        parts.append(f'<details class="skipped"><summary>Skipped by the agent ({len(draft.skipped)})</summary>'
                     f'<div class="scroll"><table><thead><tr><th>What</th><th>Why</th></tr></thead><tbody>{rows}</tbody></table></div></details>')
    evidence = [x for x in _list(_dict(draft.result).get("auth_evidence")) if isinstance(x, dict)]
    if evidence:
        def ids(v: Any) -> str:
            return ", ".join(_code(i) for i in _list(v)) or "none"
        rows = "".join(f"<tr><td>{_code(x.get('header', ''))}</td><td>{ids(x.get('source_request_ids'))}</td>"
                       f"<td>{ids(x.get('protected_request_ids'))}</td><td>{e(x.get('confidence', ''))}</td></tr>" for x in evidence)
        parts.append('<div class="auth-evidence"><h3>Why the login pass is believed</h3><div class="scroll"><table><thead><tr>'
                     "<th>Header</th><th>Read from request</th><th>Sent by requests</th><th>Confidence</th></tr></thead>"
                     f"<tbody>{rows}</tbody></table></div></div>")
    if draft.site_notes:
        notes = "".join(f"<li>{e(n)}</li>" for n in draft.site_notes)
        parts.append(f'<div class="site-notes"><h3>Notes about the whole draft</h3><ul>{notes}</ul></div>')
    return f'<section class="site" id="d{draft_index}" aria-labelledby="d{draft_index}-h">{"".join(parts)}</section>'


def _safe_section(draft_index: int, draft: DraftReview) -> str:
    """One draft's section. If this code fails on it: a box that says so, `draft.render_error` is set (so nothing
    calls it ready), and the other drafts still show."""
    try:
        return _draft_section(draft_index, draft)
    except Exception as exc:
        draft.render_error = f"{type(exc).__name__}: {exc}"
        return (f'<section class="site" id="d{draft_index}" aria-labelledby="d{draft_index}-h">'
                f'<div class="site-head"><h2 id="d{draft_index}-h">{e(draft.site_id)}</h2>{_status(draft)}</div>'
                f'<dl class="facts"><dt>File</dt><dd>{_code(draft.label)}</dd></dl>'
                '<div class="problems"><h3>The review page could not show this draft</h3>'
                f"<p>{e(draft.render_error)}</p><p>Read the JSON by hand, and report this as a bug.</p></div></section>")


def _overview(drafts: list[DraftReview]) -> str:
    rows = []
    for i, d in enumerate(drafts, 1):
        asks = sum("asks" in t.flags for t in d.tools)
        decide = sum(t.must_check for t in d.tools)
        rows.append(f'<tr><td><a href="#d{i}">{e(d.site_id)}</a></td><td>{_code(d.label)}</td>'
                    f'<td class="num">{len(d.tools)}</td><td class="num">{decide}</td><td class="num">{asks}</td>'
                    f"<td>{_status(d)}</td></tr>")
    return ('<section class="overview"><div class="scroll"><table><thead><tr><th>Site</th><th>File</th>'
            '<th class="num">Tools</th><th class="num">Must check</th><th class="num">Ask first</th>'
            f'<th>Publish</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>')


# --- the page ------------------------------------------------------------------------------------

STYLE = """
:root{color-scheme:light dark;--bg:#f5f6f8;--panel:#fff;--ink:#1c2330;--muted:#5b6575;--line:#e1e4ea;--accent:#2f55d4;
--code:#eef1f5;--ok:#1d6b34;--ok-bg:#e3f3e8;--bad:#a41f1f;--bad-bg:#fbe6e6;--warn:#835600;--warn-bg:#fdf0d2;
--info:#28469f;--info-bg:#e5ecfb;--low:#954606;--low-bg:#fbe8d8;--plain:#4a5363;--plain-bg:#eceef2}
@media (prefers-color-scheme:dark){:root{--bg:#11141a;--panel:#191d25;--ink:#e5e8ee;--muted:#9aa3b3;--line:#2a303b;
--accent:#8da7ff;--code:#222831;--ok:#83d69d;--ok-bg:#16301f;--bad:#ff9d9d;--bad-bg:#3a1a1c;--warn:#f1c766;
--warn-bg:#382c10;--info:#a8bbff;--info-bg:#1a2444;--low:#f4ab72;--low-bg:#382313;--plain:#c3c9d4;--plain-bg:#262b35}}
*{box-sizing:border-box}[hidden]{display:none!important}
html,body{height:100%}
body{display:flex;flex-direction:column;overflow:hidden;margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
h1{margin:0;font-size:24px;letter-spacing:-.01em}h2{margin:0;font-size:21px}h3{font-size:16px;margin:22px 0 10px}
h4{margin:0;font-size:16px}h5{margin:16px 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
h6{margin:8px 0 2px;font-size:13px;color:var(--muted)}
header.top{flex:none;display:flex;flex-wrap:wrap;align-items:center;gap:6px 16px;background:var(--panel);border-bottom:1px solid var(--line);padding:10px 16px}
.lede{flex:1 1 100%;margin:0;color:var(--muted);font-size:13px}.stats{display:flex;flex-wrap:wrap;gap:8px}
.app{flex:1;min-height:0;display:grid;grid-template-columns:minmax(300px,380px) minmax(0,1fr)}
.side,.pane{min-height:0;overflow-y:auto;overscroll-behavior:contain}.pane{padding:0 20px 24px}
.side{background:var(--panel);border-right:1px solid var(--line);padding:4px 14px 24px}
.side .decisions{border:0;border-bottom:1px solid var(--line);border-radius:0;padding:0 0 10px;margin:0}
.side h3{margin:14px 0 6px}.side .decisions li{font-size:14px}.side ol{padding-left:20px}.count-line{margin:0 0 6px;font-size:13px;color:var(--muted)}
.tabs{display:flex;gap:4px;position:sticky;top:0;background:var(--panel);padding:10px 0 6px;z-index:2}
.tabs button{flex:1;font:inherit;font-size:14px;padding:6px 8px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);cursor:pointer}
.tabs button[aria-selected=true]{background:var(--accent);border-color:var(--accent);color:var(--panel)}
.by-page h4{margin:14px 0 4px;font-size:14px}.by-page ul{margin:0;padding-left:18px;font-size:14px}.by-page li{margin:2px 0}
.progress{margin:0 0 4px;font-size:13px;color:var(--muted)}.group{margin:12px 0 4px;font-size:14px}.ticks-note{font-size:12px;margin:0 0 4px}
.side li input{margin:0 4px 0 0;vertical-align:middle}.side li.done{opacity:.6}.side li.done a{text-decoration:line-through}
.tool.checked{border-left-color:var(--ok)}
.side a.active{background:var(--info-bg);border-radius:4px}.tool.flash{outline:2px solid var(--accent)}
footer{color:var(--muted);font-size:13px;padding:10px 0 0}
@media (max-width:900px){body{display:block;overflow:auto}.app{display:block}.side{max-height:45vh;border-right:0;border-bottom:1px solid var(--line)}.side,.pane{overflow-y:visible}.side{overflow-y:auto}.pane{padding:0 12px 24px}}
.stat{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:6px 12px}.stat b{font-size:18px;margin-right:4px}
code,pre{font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;font-size:13px}
code{background:var(--code);border-radius:4px;padding:1px 5px;overflow-wrap:anywhere}
pre{background:var(--code);border-radius:6px;padding:10px 12px;overflow:auto;max-height:340px;margin:6px 0}pre code{padding:0;background:none}
a{color:var(--accent)}.muted{color:var(--muted)}.bad-text{color:var(--bad)}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);font-weight:600}.num{text-align:right}
.scroll{overflow-x:auto}
.overview{background:var(--panel);border:1px solid var(--line);border-radius:12px;margin:20px 0;padding:4px 8px}
.overview table{min-width:680px}
.toolbar{position:sticky;top:0;z-index:5;margin:0 -20px;display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:12px 20px;background:var(--bg);border-bottom:1px solid var(--line)}
.toolbar input{flex:1 1 260px;min-width:0;padding:8px 12px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);font:inherit}
.filters{display:flex;flex-wrap:wrap;gap:6px}
.filters button{font:inherit;font-size:14px;padding:6px 12px;border-radius:999px;border:1px solid var(--line);background:var(--panel);color:var(--ink);cursor:pointer}
.filters button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:var(--panel)}
#shown{color:var(--muted);font-size:14px}
.site{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:20px 22px;margin:22px 0}
.site-head{display:flex;flex-wrap:wrap;align-items:center;gap:12px}
.status{font-size:13px;font-weight:600;padding:3px 10px;border-radius:999px}.status.ok{color:var(--ok);background:var(--ok-bg)}.status.bad{color:var(--bad);background:var(--bad-bg)}
.facts{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:4px 18px;margin:14px 0 0}
.facts dt{color:var(--muted)}.facts dd{margin:0;min-width:0;overflow-wrap:anywhere}
.status,.overview td:first-child{white-space:nowrap}
.hash{font-size:12px}
.problems{background:var(--bad-bg);border-radius:10px;padding:4px 16px 8px;margin-top:16px}.problems h3{color:var(--bad);margin-top:12px}
.publish{background:var(--ok-bg);border-radius:10px;padding:4px 16px 8px;margin-top:16px}.publish h3{color:var(--ok);margin-top:12px}
.publish pre{background:var(--panel)}
.decisions{border:1px solid var(--warn);border-radius:10px;padding:2px 16px 8px;margin-top:18px}
.decisions h3{font-size:15px}.decisions ol{margin:0;padding-left:22px}.decisions li{margin:0 0 10px}.decisions .site-item{font-weight:500}
.count{font-size:13px;font-weight:600;color:var(--muted);background:var(--bg);border-radius:999px;padding:1px 9px;margin-left:6px}
.tools{display:grid;grid-template-columns:minmax(0,1fr);gap:14px}.tool,.cols>div{min-width:0}
.tool{border:1px solid var(--line);border-left:4px solid var(--line);border-radius:10px;padding:14px 18px;background:var(--panel);scroll-margin-top:60px}
.tool.decide{border-left-color:var(--warn)}.tool:target{outline:2px solid var(--accent)}
.tool-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px}.tool-head code{font-size:15px;font-weight:600}
.tier{font-size:12px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:1px 7px}
.badge{font-size:12px;font-weight:600;padding:2px 8px;border-radius:999px}
.badge.ok{color:var(--ok);background:var(--ok-bg)}.badge.bad{color:var(--bad);background:var(--bad-bg)}.badge.warn{color:var(--warn);background:var(--warn-bg)}
.badge.info{color:var(--info);background:var(--info-bg)}.badge.low{color:var(--low);background:var(--low-bg)}.badge.plain{color:var(--plain);background:var(--plain-bg)}
.desc{margin:8px 0 0}
.ask{margin:6px 0 0}
.why,.errors,.tnotes{border-radius:8px;padding:2px 12px 4px;margin-top:10px}.why{background:var(--warn-bg)}.errors{background:var(--bad-bg)}.tnotes{background:var(--plain-bg)}
.check{margin:10px 0 0}
.why h5,.errors h5,.tnotes h5{margin-top:8px}.why ul,.errors ul,.tnotes ul{margin:0 0 6px;padding-left:20px}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:0 24px}
.chips{list-style:none;padding:0;margin:0;display:flex;flex-wrap:wrap;gap:6px}.chips li{font-size:13px;background:var(--code);border-radius:6px;padding:2px 8px}
.steps{margin:0;padding-left:22px}.call{font-size:14px;font-weight:600}
.ev ul{margin:0;padding-left:20px}.confidence meter{width:120px;vertical-align:middle;margin-left:6px}
.raw summary,.skipped summary{cursor:pointer;color:var(--muted);margin-top:12px}
.site-notes ul{padding-left:20px}
@media (max-width:900px){.toolbar{margin:0 -12px;padding:10px 12px}}
@media (max-width:600px){.site{padding:16px 14px}.tool{padding:12px}.filters{flex-wrap:nowrap;overflow-x:auto;max-width:100%}
.filters button{flex:none}.facts{grid-template-columns:minmax(0,1fr);gap:0}.facts dd{margin-bottom:6px}}
"""

SCRIPT = """
(() => {
  const q = document.getElementById("q");
  const shown = document.getElementById("shown");
  const buttons = [...document.querySelectorAll("button[data-filter]")];
  const cards = [...document.querySelectorAll("article.tool")];
  let filter = "all";
  function apply() {
    const words = q.value.trim().toLowerCase().split(/\\s+/).filter(Boolean);
    let n = 0;
    for (const card of cards) {
      const flags = card.dataset.flags.split(" ");
      const text = card.dataset.text;
      card.hidden = !((filter === "all" || flags.includes(filter)) && words.every((w) => text.includes(w)));
      if (!card.hidden) n++;
    }
    for (const box of document.querySelectorAll(".tools")) {
      const none = box.querySelector(".none-shown");
      if (none) none.hidden = !!box.querySelector("article.tool:not([hidden])") || !box.querySelector("article.tool");
    }
    shown.textContent = n + " of " + cards.length + " tools shown";
  }
  function choose(name) {
    filter = name;
    for (const b of buttons) b.setAttribute("aria-pressed", String(b.dataset.filter === name));
    apply();
  }
  for (const b of buttons) b.addEventListener("click", () => choose(b.dataset.filter));
  q.addEventListener("input", apply);
  for (const tab of document.querySelectorAll("button[data-tab]")) {
    tab.addEventListener("click", () => {
      for (const t of document.querySelectorAll("button[data-tab]")) t.setAttribute("aria-selected", String(t === tab));
      document.getElementById("panel-decide").hidden = tab.dataset.tab !== "decide";
      document.getElementById("panel-pages").hidden = tab.dataset.tab !== "pages";
    });
  }
  const store = (fn) => { try { return fn(window.localStorage); } catch (err) { return null; } };
  function show(box) {
    const done = box.checked;
    box.closest("li").classList.toggle("done", done);
    const card = document.getElementById(box.dataset.card);
    if (card) card.classList.toggle("checked", done);
    const block = box.closest("section.decisions");
    const count = block.querySelectorAll("input[data-key]:checked").length;
    block.querySelector(".progress").textContent = count + " of " + block.querySelector(".progress").dataset.total + " checked";
  }
  for (const box of document.querySelectorAll("input[data-key]")) {
    box.checked = store((ls) => ls.getItem("review-tick:" + box.dataset.key)) === "1";
    show(box);
    box.addEventListener("change", () => {
      store((ls) => (box.checked ? ls.setItem("review-tick:" + box.dataset.key, "1") : ls.removeItem("review-tick:" + box.dataset.key)));
      show(box);
    });
  }
  const pane = document.querySelector("main.pane");
  const toolbar = document.querySelector(".toolbar");
  document.addEventListener("click", (ev) => {
    const link = ev.target.closest('a[href^="#"]');
    const target = link && document.getElementById(link.getAttribute("href").slice(1));
    if (!target) return;
    ev.preventDefault();
    if (target.hidden) { q.value = ""; choose("all"); }
    const still = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (pane.scrollHeight > pane.clientHeight && getComputedStyle(pane).overflowY !== "visible") {
      // the cards scroll inside their own pane; the list on the left is not touched
      const top = target.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop - toolbar.offsetHeight - 8;
      pane.scrollTo({ top: Math.max(0, top), behavior: still ? "smooth" : "auto" });
    } else {
      target.scrollIntoView({ block: "start", behavior: still ? "smooth" : "auto" });
    }
    for (const a of document.querySelectorAll("aside.side a.active")) a.classList.remove("active");
    if (link.closest("aside.side")) link.classList.add("active");
    for (const c of document.querySelectorAll("article.tool.flash")) c.classList.remove("flash");
    if (target.matches("article.tool")) target.classList.add("flash");
  });
  apply();
})();
"""


def render_page(drafts: list[DraftReview], *, generated_at: str) -> str:
    """The whole page as one string. Same drafts and time in, same page out."""
    sections = "".join(_safe_section(i, d) for i, d in enumerate(drafts, 1))   # first: it may set render_error
    side = _side(drafts)
    tools = sum(len(d.tools) for d in drafts)
    decide = sum(t.must_check for d in drafts for t in d.tools)
    refused = sum(not d.ready for d in drafts)
    csp = (f"default-src 'none'; style-src {_csp_hash(STYLE)}; script-src {_csp_hash(SCRIPT)}; "
           "base-uri 'none'; form-action 'none'")
    stats = "".join(f'<span class="stat"><b>{n}</b>{e(label)}</span>' for n, label in (
        (len(drafts), "draft" if len(drafts) == 1 else "drafts"), (tools, "tool" if tools == 1 else "tools"),
        (decide, "to check"),
        (refused, "would be refused")))
    filters = "".join(f'<button type="button" data-filter="{k}" aria-pressed="{str(k == "all").lower()}">{e(v)}</button>'
                      for k, v in FILTERS)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="referrer" content="no-referrer">
<title>Draft review</title>
<style>{STYLE}</style>
</head>
<body>
<header class="top">
<h1>Draft review</h1>
<div class="stats">{stats}</div>
<p class="lede">What the agent proposes, and what a person has to decide before it is published. Built {e(generated_at)} by <code>webmcp-forge-publish review</code>. Nothing here is published yet.</p>
</header>
<div class="app">
<aside class="side" aria-label="Check these">
{side}
</aside>
<main class="pane">
{_overview(drafts)}
<div class="toolbar" role="search">
<input type="search" id="q" placeholder="Search tools: name, description, path" aria-label="Search tools">
<div class="filters" role="group" aria-label="Show">{filters}</div>
<span id="shown" aria-live="polite"></span>
</div>
{sections}
<footer>How the flags are worked out: <code>packages/publish/README.md</code>, "webmcp-forge-publish review". The page holds site data: like everything in <code>out/</code>, never commit it.</footer>
</main>
</div>
<script>{SCRIPT}</script>
</body>
</html>
"""
