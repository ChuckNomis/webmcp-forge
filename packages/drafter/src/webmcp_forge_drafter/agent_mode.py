"""Agent mode: the person's own agent (Claude Code, Codex) does the model's work of `webmcp-forge-draft`.

  webmcp-forge-draft prompt SITE_MAP                 the instructions the model gets, and the answer's JSON Schema
  webmcp-forge-draft site SITE_MAP TOOL [ID|TEXT]    one read-only tool of the model, the same JSON output
  webmcp-forge-draft finish ANSWER --site-map P      code's fixes and checks, then write scan-result.json

The skill `skills/webmcp-forge/SKILL.md` gives the order. This file adds no AI: the agent is the model.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .agent import _run_stamp_cached, _with_scan, fix_draft
from .cli import read_site_map, save_draft
from .job_checklist import refresh_checklist_notes
from .models import DraftResult, ScanResult, TokenUsage
from .prompts import build_messages
from .schema_gen import fill_array_items
from .shop_names import refresh_shop_notes
from .site_index import SiteIndex
from .tools import _ARGS, MAX_TOOL_OUTPUT, make_tools
from .validate import validate_scan_result

# Fields of scan-result.json that code writes; an answer that holds one is a scan-result given by mistake.
CODE_FIELDS = ("scan", "validation_errors", "rescan_site_map_sha256", "checks", "checks_manifest_sha256")
MAX_ERRORS_SHOWN = 40

HEADER = """\
# Agent mode: you do the work of the drafter's model

Below are the drafter's own instructions. They name tools (get_site_overview, get_form, ...). Each tool is a
command. Run it to read the site map (SITE_MAP is {site_map}):

  webmcp-forge-draft site SITE_MAP TOOL [ID_OR_TEXT] [--page-id P] [--risk R] [--include-quiet] [--offset N]

  Examples: webmcp-forge-draft site SITE_MAP get_site_overview
            webmcp-forge-draft site SITE_MAP get_form f1
            webmcp-forge-draft site SITE_MAP search_site "book a room"
            webmcp-forge-draft site SITE_MAP list_actions --page-id p2 --risk mutating

An answer longer than {cap} characters is cut; it then says "next_offset": run the same command with --offset N.

Where the instructions say "call DraftResult", do this: write your answer as one JSON file (the JSON Schema is
at the end of this text; leave out `scan`, code writes it), then run:

  webmcp-forge-draft finish ANSWER.json --site-map SITE_MAP{permission}

Exit 3 lists the errors: fix them in the answer file and run finish again, until exit 0.

"""


def _utf8_output() -> None:
    """A Windows console is not UTF-8 by default; a site's text (Hebrew, emoji) must print."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _read(path: Path, permission: Path | None) -> tuple[dict[str, Any], str]:
    site_map, site_map_hash = read_site_map(path, permission)
    fill_array_items(site_map)  # as run_agent does: an array seen empty in one request learns its items from another
    return site_map, site_map_hash


def _prompt(args: argparse.Namespace) -> int:
    site_map, _ = _read(args.site_map, args.permission)
    permission = f" --permission {args.permission}" if args.permission else ""
    print(HEADER.format(site_map=args.site_map, cap=MAX_TOOL_OUTPUT, permission=permission))
    for message in build_messages(site_map):
        print(message.content, end="\n\n")
    print("# The answer's JSON Schema (DraftResult)\n")
    print(json.dumps(DraftResult.model_json_schema(), ensure_ascii=False, indent=1))
    return 0


def _site(args: argparse.Namespace) -> int:
    site_map, _ = _read(args.site_map, None)
    tools = {t.name: t for t in make_tools(SiteIndex(site_map))}
    tool = tools.get(args.tool)
    if tool is None:
        raise ValueError(f"unknown tool {args.tool!r} (use one of: {', '.join(tools)})")
    fields = _ARGS[args.tool].model_fields
    call: dict[str, Any] = {}
    value_field = next((f for f in ("id", "text") if f in fields), None)
    if args.value is not None:
        if value_field is None:
            raise ValueError(f"{args.tool} takes no id or text")
        call[value_field] = args.value
    elif value_field is not None:
        raise ValueError(f"{args.tool} needs an {value_field}")
    for option, field in (("page_id", "page_id"), ("risk", "risk"), ("include_quiet", "include_quiet"),
                          ("offset", "offset")):
        given = getattr(args, option)
        if given in (None, False):
            continue
        if field not in fields:
            raise ValueError(f"{args.tool} does not take --{option.replace('_', '-')}")
        call[field] = given
    print(tool.invoke(call))
    return 0


def _shape_errors(answer: Any, exc: ValidationError | None) -> list[str]:
    errors = [f"{key}: code writes it; leave it out of the answer"
              for key in CODE_FIELDS if isinstance(answer, dict) and key in answer]
    for e in exc.errors() if exc else []:
        if e["loc"] and e["loc"][0] in CODE_FIELDS:
            continue
        errors.append(f"{'.'.join(str(p) for p in e['loc']) or '(top)'}: {e['msg']}")
    return errors


def _finish(args: argparse.Namespace) -> int:
    site_map, site_map_hash = _read(args.site_map, args.permission)
    try:
        answer = json.loads(args.answer.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read the answer: {exc}") from None
    trimmed = {k: v for k, v in answer.items() if k not in CODE_FIELDS} if isinstance(answer, dict) else answer
    try:
        draft = DraftResult.model_validate(trimmed)
        errors = _shape_errors(answer, None)
    except ValidationError as exc:
        draft, errors = None, _shape_errors(answer, exc)
    if errors:
        _print_errors("the answer does not fit the JSON Schema (nothing written)", errors)
        return 3

    # The tail of run_agent, without settle_leftovers: the agent fixes each error itself.
    _run_stamp_cached.cache_clear()   # as run_agent: the checkout's stamp is read fresh for each draft
    doc = _with_scan(fix_draft(draft, site_map), site_map, args.model, TokenUsage(input_tokens=0, output_tokens=0))
    errors = validate_scan_result(doc, site_map)
    refresh_shop_notes(doc, site_map)
    refresh_checklist_notes(doc, site_map, doc.get("site_kinds"))
    if errors:
        doc["validation_errors"] = errors
    doc = ScanResult.model_validate(doc).to_json()
    out_path = save_draft(doc, site_map, site_map_hash, args.out / site_map["scan"]["site_id"])
    print(f"wrote {out_path}")
    if errors:
        _print_errors("validation errors (fix them in the answer and run finish again)", errors)
        return 3
    return 0


def _print_errors(title: str, errors: list[str]) -> None:
    print(f"{title}:", file=sys.stderr)
    for error in errors[:MAX_ERRORS_SHOWN]:
        print(f"  {error}", file=sys.stderr)
    if len(errors) > MAX_ERRORS_SHOWN:
        print(f"  ... and {len(errors) - MAX_ERRORS_SHOWN} more", file=sys.stderr)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="webmcp-forge-draft", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("prompt", help="print the drafter's instructions and the answer's JSON Schema")
    p.add_argument("site_map", type=Path)
    p.add_argument("--permission", type=Path, metavar="FILE", help="the site record (adds its main jobs)")

    s = sub.add_parser("site", help="run one read-only tool of the drafter on the site map")
    s.add_argument("site_map", type=Path)
    s.add_argument("tool", help="get_site_overview, list_pages, get_page, list_forms, get_form, list_actions, "
                                "list_requests, get_request, list_not_explored, search_site, and with the "
                                "explorer's flows list_flows, get_flow, get_step")
    s.add_argument("value", nargs="?", help="the id (get_page p1) or the text (search_site)")
    s.add_argument("--page-id")
    s.add_argument("--risk", choices=("safe", "mutating", "irreversible", "auth"))
    s.add_argument("--include-quiet", action="store_true")
    s.add_argument("--offset", type=int, help="the next_offset of a cut answer")

    f = sub.add_parser("finish", help="check the agent's answer and write scan-result.json")
    f.add_argument("answer", type=Path, help="the answer: a JSON file that fits the DraftResult schema")
    f.add_argument("--site-map", type=Path, required=True)
    f.add_argument("--permission", type=Path, metavar="FILE", help="the site record, as for webmcp-forge-draft")
    f.add_argument("--model", default="agent", help="the name to record in scan.model (default: agent)")
    f.add_argument("--out", type=Path, default=Path("out"), help="output directory (default: out)")

    _utf8_output()   # before argparse, which can print a value from the command line
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        return {"prompt": _prompt, "site": _site, "finish": _finish}[args.command](args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except OSError as exc:   # for example an --out folder that cannot be written
        print(f"cannot write: {exc}", file=sys.stderr)
        return 2
