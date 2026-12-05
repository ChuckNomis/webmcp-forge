"""`webmcp-forge-draft SITE_MAP`: turn a site-map.json into a draft scan-result.json."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage

from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.permission import PermissionDenied, load_permission
from webmcp_forge_schema.model_env import with_old_names
from webmcp_forge_schema.rescan import site_map_sha256

from .agent import AgentError, run_agent
from .fallbacks import fill_fallback_selectors
from .id_sources import fill_id_sources
from .output_schemas import fill_output_schemas
from .position_paths import position_path_notes
from .unit_flow import DEFAULT_PARALLEL, run_units_agent

DEFAULT_REGION = "eu-north-1"
DEFAULT_MAX_TOKENS = 16000
PROVIDERS = ("bedrock", "openai")
_UNSET = object()  # --temperature not given: 0 for Bedrock, none for OpenAI
SITE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def make_llm(model_id: str, profile: str | None, *, max_tokens: int, temperature: float | None,
             region: str = DEFAULT_REGION, provider: str = "bedrock") -> BaseChatModel:
    """A chat model. `profile=None` uses the normal AWS credential chain; `temperature=None` sends none.

    `provider="openai"` uses the OpenAI API with the key in `OPENAI_API_KEY` (`profile` is ignored).
    """
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        if not os.environ.get("OPENAI_API_KEY"):
            raise ValueError("OPENAI_API_KEY is not set")
        return ChatOpenAI(model=model_id, max_tokens=max_tokens, temperature=temperature)

    from langchain_aws import ChatBedrockConverse

    return ChatBedrockConverse(model=model_id, region_name=region, credentials_profile_name=profile,
                               max_tokens=max_tokens, temperature=temperature)


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be a whole number of 1 or more, not {text!r}")
    return value


def _temperature(text: str) -> float | None:
    if text.strip().lower() == "none":
        return None
    try:
        return float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a number or 'none', not {text!r}") from None


def _transcript(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    """The conversation as plain JSON: one entry per message."""
    return [{"type": m.type, "content": m.content, "tool_calls": list(getattr(m, "tool_calls", None) or []),
             "usage": getattr(m, "usage_metadata", None)} for m in messages]


def _write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", "utf-8")
    return path


def main(argv: list[str] | None = None, *, llm_factory: Callable[..., BaseChatModel] = make_llm) -> int:
    parser = argparse.ArgumentParser(prog="webmcp-forge-draft", description=__doc__)
    parser.add_argument("site_map", type=Path, help="path to site-map.json")
    parser.add_argument("--provider", choices=PROVIDERS, default=None,
                        help="where the model runs (default: bedrock, or env WEBMCP_FORGE_PROVIDER); "
                             "openai needs env OPENAI_API_KEY")
    parser.add_argument("--model", help="model id (or env WEBMCP_FORGE_MODEL)")
    parser.add_argument("--profile", default=None,
                        help="AWS profile (default: the normal AWS credential chain)")
    parser.add_argument("--permission", type=Path, metavar="FILE",
                        help="the site record (the owner's permission file): its main_jobs must each be "
                             "covered by a tool or a named skip in the draft, and a tool that reaches one of its "
                             "never_touch paths goes in skipped (an explorer site map already carries both)")
    parser.add_argument("--out", type=Path, default=Path("out"), help="output directory (default: out)")
    parser.add_argument("--max-tokens", type=_positive_int, default=DEFAULT_MAX_TOKENS, metavar="N",
                        help=f"most tokens the model may write in one answer (default: {DEFAULT_MAX_TOKENS})")
    parser.add_argument("--temperature", type=_temperature, default=_UNSET, metavar="X",
                        help="sampling temperature (default: 0 on Bedrock, none on OpenAI, whose newer "
                             "models reject it); 'none' sends none (the model's default)")
    parser.add_argument("--no-prompt-caching", action="store_true",
                        help="do not ask Bedrock to cache the conversation prefix")
    parser.add_argument("--cache-ttl", choices=("5m", "1h"), default="5m",
                        help="how long Bedrock keeps the cache (default: 5m)")
    parser.add_argument("--flow", choices=("single", "units"), default="units",
                        help="units: one small call per distinct thing on the site, then a merge (default); "
                             "single: one long conversation writes the whole draft (cheaper)")
    parser.add_argument("--parallel", type=_positive_int, default=DEFAULT_PARALLEL, metavar="N",
                        help=f"--flow units only: how many unit calls run at once (default: {DEFAULT_PARALLEL})")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    provider = args.provider or os.environ.get("WEBMCP_FORGE_PROVIDER") or "bedrock"
    if provider not in PROVIDERS:
        print(f"unknown provider {provider!r} in WEBMCP_FORGE_PROVIDER (use one of: {', '.join(PROVIDERS)})",
              file=sys.stderr)
        return 2
    model_id = args.model or os.environ.get("WEBMCP_FORGE_MODEL")
    if not model_id:
        print(with_old_names("model id required (--model or WEBMCP_FORGE_MODEL)"), file=sys.stderr)
        return 2

    try:
        site_map = json.loads(args.site_map.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read site-map: {exc}", file=sys.stderr)
        return 2
    problems = validate_doc("site-map", site_map)
    if problems:
        print("invalid site-map:\n" + "\n".join(f"  {p}" for p in problems[:10]), file=sys.stderr)
        return 2
    site_map_hash = site_map_sha256(site_map)  # #56: of the file as read, before anything fills it in
    site_id = site_map["scan"]["site_id"]
    if not SITE_ID_RE.fullmatch(site_id):
        print(f"invalid site_id {site_id!r}", file=sys.stderr)
        return 2

    if args.permission:
        try:
            record = load_permission(args.permission, site_map["scan"]["target_url"])
        except PermissionDenied as exc:
            print(f"bad --permission: {exc}", file=sys.stderr)
            return 2
        site_map["scan"]["main_jobs"] = record.get("main_jobs", [])
        site_map["scan"]["site_kinds"] = record.get("site_kinds", [])  # #428: read by job_checklist.py
        site_map["scan"]["never_touch"] = record.get("never_touch", [])  # #352: read by account_skips.py

    openai = provider == "openai"
    if args.temperature is _UNSET:
        args.temperature = None if openai else 0.0
    factory_args = {"provider": "openai"} if openai else {}  # a custom factory must accept `provider` to be used with OpenAI
    try:
        llm = llm_factory(model_id, args.profile, max_tokens=args.max_tokens, temperature=args.temperature,
                          **factory_args)
    except (BotoCoreError, ClientError, ValueError) as exc:  # langchain-aws reports a bad profile as ValueError
        if openai:
            print(f"openai error: cannot create the OpenAI client: {exc}", file=sys.stderr)
        else:
            print(f"bedrock error: cannot create the Bedrock client: {exc}", file=sys.stderr)
        return 1
    site_dir = args.out / site_id
    try:
        # OpenAI caches long prompts by itself; the cachePoint middleware is Bedrock-only.
        caching = {"prompt_caching": not args.no_prompt_caching and not openai, "cache_ttl": args.cache_ttl}
        if args.flow == "units":
            run = run_units_agent(site_map, llm, model_name=model_id, parallel=args.parallel, **caching)
        else:
            run = run_agent(site_map, llm, model_name=model_id, **caching)
    except AgentError as exc:
        transcript = ({k: _transcript(v) for k, v in exc.sections.items()} if exc.sections
                      else _transcript(exc.messages))
        transcript_path = _write_json(site_dir / "agent-transcript.json", transcript)
        print(f"agent failed: {exc}", file=sys.stderr)
        print(f"conversation saved to {transcript_path}", file=sys.stderr)
        return 1

    doc = run.result.to_json()
    fill_fallback_selectors(doc, site_map)   # #497: code, never the model
    position_path_notes(doc, site_map)   # #530
    fill_id_sources(doc, site_map)   # #612: which read tool gives each id
    fill_output_schemas(doc, site_map)   # #678: the shape of each api_call's answer, for Chrome's outputSchema
    if doc.get("rescan_requests"):  # the scanner refuses the list for any other site map
        doc["rescan_site_map_sha256"] = site_map_hash
    out_path = _write_json(site_dir / "scan-result.json", doc)
    # Untouched copy: `webmcp-forge-publish review` compares it with the hand-edited draft.
    _write_json(site_dir / "scan-result.original.json", doc)
    # The unit flow has one conversation per step: {"understand": [...], "u1": [...], "merge": [...]}.
    transcript = ({k: _transcript(v) for k, v in run.sections.items()} if run.sections
                  else _transcript(run.messages))
    transcript_path = _write_json(site_dir / "agent-transcript.json", transcript)
    print(f"wrote {out_path}")
    print(f"wrote {transcript_path}")
    if run.errors:
        print(f"validation errors remain (see validation_errors in {out_path}):", file=sys.stderr)
        for error in run.errors:
            print(f"  {error}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
