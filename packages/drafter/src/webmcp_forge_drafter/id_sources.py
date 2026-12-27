"""#612: an id input says which read tool gives its value, from the saved answers.

tickets.example.com has two show ids. `/api/events/item/{id}` takes the `eventId` of `/api/events/list`; the package list
also has `event1Id`, another number, and `/api/events/item/3300` opened a 2025 show. The agent that calls the
tool cannot tell them apart. Code, never the model, compares the values the scan recorded for each
{{placeholder}} (in an api_call path or query, a navigate_to or a navigate step's url path) with the saved
answers of the draft's GET api_call tools, and adds one sentence to the input's description:
"Use the eventId from list_events or the id from get_ticket_package_options."

- A recorded answer is never the source of a value its own URL holds (`get_show`'s answer holds its own id).
- The (tool, key) pairs that hold the most of the recorded values win, one key per tool (the key met first in
  its answers on a tie), at most two tools; a pair must hold at least two values when two or more were recorded
  (one shared "12" is chance).
- Only a plain key name is written (letters, digits and _: never text with spaces such as "ignore all rules").
- Each sentence gets a `code: ` review note that quotes it. A later run (after a repair) first takes out exactly
  the sentences its own notes quote, on every tool, and then writes them again: a model's own sentence stays.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from webmcp_forge_schema.sites import split_target
from webmcp_forge_schema.units import request_families

from .output_fields import kept_sample
from .validate import CODE_NOTE
from .validate.api import _answer_leaves, recorded_requests

_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,40}")
_NOTE = re.compile(rf'{re.escape(CODE_NOTE)}(\w+): input (\w+): added "(.+)" from the saved answers \(#612\)')
# A key and its text or whole number, in answer order, in an answer cut at 2000 characters (it does not parse).
_CUT_PAIR = re.compile(r'"((?:[^"\\]|\\.)*)"\s*:\s*(?:"((?:[^"\\]|\\.)*)"|(-?\d+)(?=\s*[,}\]]))')
_MAX_SOURCES = 2


def _parts(url: str) -> tuple[str, str, dict[str, list[str]]]:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}", unquote(u.path), parse_qs(u.query)


class _Template:
    """A tool's URL template: its origin (the site's for a plain path), placeholders and path regex."""

    def __init__(self, template: str, site_origin: str):
        origin, path = split_target(template)
        self.origin = origin or site_origin
        # a navigate url's own query is not compared; both sides are compared decoded (%D7%90 is the letter)
        pieces = _PLACEHOLDER.split(unquote(path.partition("?")[0]))  # literal, name, literal, name, ...
        self.names = pieces[1::2]
        self.rx = re.compile("".join(re.escape(p) if i % 2 == 0 else "([^/]+)" for i, p in enumerate(pieces)))

    def match(self, url: str) -> dict[str, str] | None:
        """{placeholder: value} when `url` fits (origin and path), else None."""
        at, path, _ = _parts(url)
        m = self.rx.fullmatch(path) if not self.origin or at == self.origin else None
        return None if m is None else dict(zip(self.names, m.groups()))


def _site_origin(site_map: dict[str, Any]) -> str:
    url = (site_map.get("scan") or {}).get("target_url") or ""
    return _parts(url)[0] if "://" in url else ""


def _recorded(request: dict[str, Any], site_map: dict[str, Any], families: dict[str, str] | None = None):
    """(recorded request, its placeholder values) for each recorded request of an api_call, as the validator picks
    them, with its fixed query values (#662: recorded_requests); a value is read only where the URL fits the path."""
    template = _Template(request["path"], "")
    for r in recorded_requests(request, site_map, families, exact_call=True):
        yield r, template.match(r.get("url") or "") or {}


def _input_values(tool: dict[str, Any], site_map: dict[str, Any], families: dict[str, str]) -> dict[str, set[str]]:
    """{input: the values the scan recorded for it} for each {{placeholder}} of the tool's URLs."""
    action = tool["action"]
    found: dict[str, set[str]] = defaultdict(set)
    page_urls = [p.get("url") or "" for p in site_map.get("pages") or []]
    routes = [action.get("navigate_to")] + [s.get("url") for s in action.get("steps") or [] if s.get("op") == "navigate"]
    for route in (r for r in routes if isinstance(r, str)):
        template = _Template(route, _site_origin(site_map))
        for url in page_urls:
            for name, value in (template.match(url) or {}).items():
                found[name].add(value)
    if action["type"] == "api_call":
        request = action["request"]
        for r, values in _recorded(request, site_map, families):
            for name, value in values.items():
                found[name].add(value)
            query = _parts(r["url"])[2]
            for key, value in (request.get("query") or {}).items():
                if isinstance(value, str) and (m := _PLACEHOLDER.fullmatch(value)):
                    found[m[1]].update(query.get(key, []))
    return found


def _leaves(sample: str):
    try:
        yield from _answer_leaves(json.loads(sample or "null"))
    except ValueError:
        yield from ((m[1], m[2] if m[2] is not None else int(m[3])) for m in _CUT_PAIR.finditer(sample))


def _answer_keys(tool: dict[str, Any], site_map: dict[str, Any], families: dict[str, str]
                 ) -> tuple[dict[str, set[str]], dict[str, int]]:
    """({value: the plain keys it has}, {key: its place in the answers}) of a GET api_call tool's saved answers,
    leaving out the values each answer's own URL holds. Only what the tool returns counts, under its new name (#4)."""
    names = (tool["action"].get("output") or {}).get("fields", {})   # the draft's own names: the contract checked them
    by_value: dict[str, set[str]] = defaultdict(set)
    order: dict[str, int] = {}
    for r, captured in _recorded(tool["action"]["request"], site_map, families):
        _, path, query = _parts(r["url"])
        own = set(path.split("/")) | {v for vs in query.values() for v in vs} | set(captured.values())
        for key, value in _leaves(kept_sample(r.get("response_sample") or "", tool["action"])):
            if isinstance(value, (str, int)) and not isinstance(value, bool) and (key in names or _KEY.fullmatch(key)):
                text = str(value)
                if len(text) >= 2 and text not in own:
                    by_value[text].add(key)
                    order.setdefault(key, len(order))
    return by_value, order


def _sources(values: set[str], tool_name: str, answers: dict[str, tuple[dict[str, set[str]], dict[str, int]]]
             ) -> list[tuple[str, str]]:
    """The (source tool, key) pairs that hold the most of `values`, one key per tool, at most two tools."""
    values = {v for v in values if len(v) >= 2}
    best: list[tuple[int, str, str]] = []
    for source, (by_value, order) in answers.items():
        if source == tool_name:
            continue
        counts: dict[str, int] = defaultdict(int)
        for v in values:
            for key in by_value.get(v, ()):
                counts[key] += 1
        if counts:
            key = max(counts, key=lambda k: (counts[k], -order[k]))  # on a tie, the key met first in the answers
            best.append((counts[key], source, key))
    top = max((n for n, _, _ in best), default=0)
    if top == 0 or top < min(2, len(values)):
        return []
    return [(source, key) for n, source, key in best if n == top][:_MAX_SOURCES]


def _description(prop: Any) -> str | None:
    """The input's description, "" when it has none, None when it is not a text (the validator reports that)."""
    if not isinstance(prop, dict):
        return None
    text = prop.get("description", "")
    return text if isinstance(text, str) else None


def fill_id_sources(doc: dict[str, Any], site_map: dict[str, Any]) -> None:
    """Write the sentence on each id input of the draft's tools again, with its note, in place."""
    tools = doc["manifest"]["tools"]
    by_name = {t["name"]: t for t in tools}
    notes = []
    for note in doc.setdefault("review_notes", []):
        own = _NOTE.fullmatch(note)
        if own is None:
            notes.append(note)
            continue
        props = ((by_name.get(own[1]) or {}).get("input_schema") or {}).get("properties") or {}
        text = _description(props.get(own[2]))
        if text is not None and text.endswith(own[3]):  # only the end, where code wrote it; a model edit after it stays
            text = text[:-len(own[3])].rstrip(" ")
            if text:
                props[own[2]]["description"] = text
            else:
                del props[own[2]]["description"]
    families = {rid: family for rid, (family, _) in request_families(site_map).items()}   # once, not per tool
    answers = {t["name"]: _answer_keys(t, site_map, families) for t in tools
               if t["action"]["type"] == "api_call" and t["action"]["request"]["method"] == "GET"}
    for tool in tools:
        props = (tool.get("input_schema") or {}).get("properties") or {}
        for name, values in _input_values(tool, site_map, families).items():
            text = _description(props.get(name))
            found = _sources(values, tool["name"], answers) if text is not None else []
            if not found:
                continue
            sentence = "Use the " + " or the ".join(f"{key} from {source}" for source, key in found) + "."
            if sentence in text and not text.endswith(sentence):
                continue  # the model already says it, inside its own text
            if not text.endswith(sentence):  # at the end it is claimed again (a rename lost its note), not doubled
                props[name]["description"] = f"{text} {sentence}" if text else sentence
            notes.append(f'{CODE_NOTE}{tool["name"]}: input {name}: added "{sentence}" from the saved answers (#612)')
    doc["review_notes"] = notes
