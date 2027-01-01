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
from urllib.parse import urlsplit

from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from pydantic import SecretStr

from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.permission import PermissionDenied, load_permission
from webmcp_forge_schema.model_env import with_old_names
from webmcp_forge_schema.rescan import site_map_sha256

from .agent import AgentError, run_agent
from .fallbacks import fill_fallback_selectors
from .id_sources import fill_id_sources
from .output_schemas import fill_output_schemas
from .position_paths import position_path_notes
from .progress import PROGRESS_FILE, Progress, ResumeMismatch, run_identity
from .unit_flow import DEFAULT_PARALLEL, run_units_agent

DEFAULT_REGION = "eu-north-1"
DEFAULT_MAX_TOKENS = 16000
PROVIDERS = ("bedrock", "openai", "anthropic", "openai-compatible", "claude-code")
_UNSET = object()  # --temperature not given: see default_temperature
SITE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
# The key of an `openai-compatible` server (Ollama needs none). Never OPENAI_API_KEY: that key must not go to another
# company's server by mistake.
COMPATIBLE_KEY = "WEBMCP_FORGE_API_KEY"


PROVIDER_HELP = ("where the model runs (default: bedrock, or env WEBMCP_FORGE_PROVIDER). Keys from the environment: "
                 "openai OPENAI_API_KEY, anthropic ANTHROPIC_API_KEY, "
                 "openai-compatible WEBMCP_FORGE_API_KEY (optional) with --base-url; bedrock uses AWS sign-in; "
                 "claude-code needs no key: it runs your signed-in `claude` program")
BASE_URL_HELP = ("--provider openai-compatible: the server's address, for example http://localhost:11434/v1 (Ollama) "
                 "or https://openrouter.ai/api/v1 (or env WEBMCP_FORGE_BASE_URL)")


def default_temperature(provider: str) -> float | None:
    """0 (the same answer each run), but none for OpenAI and OpenAI-style servers (newer OpenAI models reject it)
    and for Claude Code (it has no such option)."""
    return None if provider in ("openai", "openai-compatible", "claude-code") else 0.0


def base_url_from(arg: str | None, provider: str) -> str | None:
    """`--base-url`, or env WEBMCP_FORGE_BASE_URL. Only `openai-compatible` uses it, and it needs one."""
    url = arg or os.environ.get("WEBMCP_FORGE_BASE_URL") or None
    if provider != "openai-compatible":
        if arg:
            raise ValueError(f"--base-url is only for --provider openai-compatible, not {provider}")
        return None
    if not url:
        raise ValueError("--provider openai-compatible needs --base-url (or env WEBMCP_FORGE_BASE_URL), "
                         "for example http://localhost:11434/v1 for Ollama")
    try:
        parts = urlsplit(url)
        parts.port                                       # raises ValueError for a port that is not a number
    except ValueError:
        parts = None
    if parts is None or parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("--base-url must be an http or https address with a valid port")
    if parts.username or parts.password:
        raise ValueError("--base-url must not hold a user name or password: put the key in WEBMCP_FORGE_API_KEY")
    return url


def factory_args(provider: str, base_url: str | None) -> dict[str, Any]:
    """The keywords for `make_llm` beyond the common ones. None for Bedrock, so a test's fake factory needs no more."""
    if provider == "bedrock":
        return {}
    return {"provider": provider, **({"base_url": base_url} if base_url else {})}


def _key(*names: str) -> SecretStr:
    """The key as a SecretStr, so an error of the client (a pydantic error shows its input) never prints it."""
    for name in names:
        if value := os.environ.get(name):
            return SecretStr(value)
    raise ValueError(f"{' or '.join(names)} is not set")


def make_llm(model_id: str, profile: str | None, *, max_tokens: int, temperature: float | None,
             region: str = DEFAULT_REGION, provider: str = "bedrock", base_url: str | None = None) -> BaseChatModel:
    """A chat model. `profile=None` uses the normal AWS credential chain; `temperature=None` sends none.

    The key of each provider comes from the environment (`profile` is for Bedrock only):
    `openai` OPENAI_API_KEY, `anthropic` ANTHROPIC_API_KEY, `openai-compatible` WEBMCP_FORGE_API_KEY (optional) and `base_url` (Ollama, OpenRouter, vLLM, ...).
    """
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=model_id, max_tokens=max_tokens, temperature=temperature, api_key=_key("OPENAI_API_KEY"))
    if provider == "openai-compatible":
        from langchain_openai import ChatOpenAI

        if not base_url:
            raise ValueError("--provider openai-compatible needs --base-url")
        key = SecretStr(os.environ.get(COMPATIBLE_KEY) or "not-needed")   # the client wants some key; a local server reads none
        return ChatOpenAI(model=model_id, max_tokens=max_tokens, temperature=temperature, api_key=key, base_url=base_url)
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=model_id, max_tokens=max_tokens, temperature=temperature, api_key=_key("ANTHROPIC_API_KEY"))
    if provider == "claude-code":
        from .claude_code import make_claude_code

        return make_claude_code(model_id, max_tokens=max_tokens, temperature=temperature)
    if provider != "bedrock":
        raise ValueError(f"unknown provider {provider!r} (use one of: {', '.join(PROVIDERS)})")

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


def read_site_map(path: Path, permission: Path | None) -> tuple[dict[str, Any], str]:
    """The site map and the hash of the file as read. With `permission`, the owner's jobs, site kinds and never_touch
    paths go in `scan`. A ValueError gives the message for the person (exit 2)."""
    try:
        site_map = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read site-map: {exc}") from None
    problems = validate_doc("site-map", site_map)
    if problems:
        raise ValueError("invalid site-map:\n" + "\n".join(f"  {p}" for p in problems[:10]))
    site_map_hash = site_map_sha256(site_map)  # #56: of the file as read, before anything fills it in
    site_id = site_map["scan"]["site_id"]
    if not SITE_ID_RE.fullmatch(site_id):
        raise ValueError(f"invalid site_id {site_id!r}")
    if permission:
        try:
            record = load_permission(permission, site_map["scan"]["target_url"])
        except PermissionDenied as exc:
            raise ValueError(f"bad --permission: {exc}") from None
        site_map["scan"]["main_jobs"] = record.get("main_jobs", [])
        site_map["scan"]["site_kinds"] = record.get("site_kinds", [])  # #428: read by job_checklist.py
        site_map["scan"]["never_touch"] = record.get("never_touch", [])  # #352: read by account_skips.py
        site_map["scan"]["read_posts"] = record.get("read_posts", [])  # read by approval_level (site_read_posts)
    return site_map, site_map_hash


def save_draft(doc: dict[str, Any], site_map: dict[str, Any], site_map_hash: str, site_dir: Path) -> Path:
    """Code's last steps on a draft, then write scan-result.json and its untouched copy. Returns the draft's path."""
    fill_fallback_selectors(doc, site_map)   # #497: code, never the model
    position_path_notes(doc, site_map)   # #530
    fill_id_sources(doc, site_map)   # #612: which read tool gives each id
    fill_output_schemas(doc, site_map)   # #678: the shape of each api_call's answer, for Chrome's outputSchema
    if doc.get("rescan_requests"):  # the scanner refuses the list for any other site map
        doc["rescan_site_map_sha256"] = site_map_hash
    out_path = _write_json(site_dir / "scan-result.json", doc)
    # Untouched copy: `webmcp-forge-publish review` compares it with the hand-edited draft.
    _write_json(site_dir / "scan-result.original.json", doc)
    return out_path


def main(argv: list[str] | None = None, *, llm_factory: Callable[..., BaseChatModel] = make_llm) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("prompt", "site", "finish"):   # agent mode: the person's own agent does the model's work
        from .agent_mode import main as agent_mode_main

        return agent_mode_main(argv)
    parser = argparse.ArgumentParser(
        prog="webmcp-forge-draft", description=__doc__,
        epilog="agent mode (no key; your own agent is the model): webmcp-forge-draft prompt|site|finish --help")
    parser.add_argument("site_map", type=Path, help="path to site-map.json")
    parser.add_argument("--provider", choices=PROVIDERS, default=None,
                        help=PROVIDER_HELP)
    parser.add_argument("--base-url", metavar="URL", help=BASE_URL_HELP)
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
                        help="sampling temperature (default: 0; none on openai, openai-compatible and "
                             "claude-code); 'none' sends none (the model's default)")
    parser.add_argument("--no-prompt-caching", action="store_true",
                        help="do not ask Bedrock to cache the conversation prefix")
    parser.add_argument("--cache-ttl", choices=("5m", "1h"), default="5m",
                        help="how long Bedrock keeps the cache (default: 5m)")
    parser.add_argument("--flow", choices=("single", "units"), default="units",
                        help="units: one small call per distinct thing on the site, then a merge (default); "
                             "single: one long conversation writes the whole draft (cheaper)")
    parser.add_argument("--parallel", type=_positive_int, default=DEFAULT_PARALLEL, metavar="N",
                        help=f"--flow units only: how many unit calls run at once (default: {DEFAULT_PARALLEL})")
    parser.add_argument("--resume", action="store_true",
                        help="--flow units only: continue the stopped run in the output directory; the model is asked "
                             "only for the units with no saved answer (same site map, permission, model and code)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.resume and args.flow != "units":
        print("--resume is only for --flow units: the single flow is one conversation", file=sys.stderr)
        return 2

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
        base_url = base_url_from(args.base_url, provider)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    try:
        site_map, site_map_hash = read_site_map(args.site_map, args.permission)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    site_id = site_map["scan"]["site_id"]
    site_dir = args.out / site_id
    progress = None
    if args.flow == "units":
        try:
            progress = Progress(site_dir / PROGRESS_FILE, resume=args.resume, identity=run_identity(
                site_map, site_map_hash, provider=provider, base_url=base_url, model=model_id))
        except ResumeMismatch as exc:
            print(str(exc), file=sys.stderr)
            return 2

    if args.temperature is _UNSET:
        args.temperature = default_temperature(provider)
    try:
        llm = llm_factory(model_id, args.profile, max_tokens=args.max_tokens, temperature=args.temperature,
                          **factory_args(provider, base_url))
    except (BotoCoreError, ClientError, ValueError) as exc:  # langchain-aws reports a bad profile as ValueError
        print(f"{provider} error: cannot create the {provider} client: {exc}", file=sys.stderr)
        return 1
    resume_hint = "the finished answers are saved: run the same command with --resume to continue"
    try:
        # OpenAI caches long prompts by itself; the cachePoint middleware is Bedrock-only.
        caching = {"prompt_caching": not args.no_prompt_caching and provider == "bedrock", "cache_ttl": args.cache_ttl}
        if args.flow == "units":
            run = run_units_agent(site_map, llm, model_name=model_id, parallel=args.parallel,
                                  progress=progress, **caching)
        else:
            run = run_agent(site_map, llm, model_name=model_id, **caching)
    except AgentError as exc:
        transcript = ({k: _transcript(v) for k, v in exc.sections.items()} if exc.sections
                      else _transcript(exc.messages))
        transcript_path = _write_json(site_dir / "agent-transcript.json", transcript)
        print(f"agent failed: {exc}", file=sys.stderr)
        print(f"conversation saved to {transcript_path}", file=sys.stderr)
        if progress and progress.can_resume():
            print(resume_hint, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped by Ctrl+C; no draft written", file=sys.stderr)
        if progress and progress.can_resume():
            print(resume_hint, file=sys.stderr)
        return 1

    out_path = save_draft(run.result.to_json(), site_map, site_map_hash, site_dir)
    # The unit flow has one conversation per step: {"understand": [...], "u1": [...], "merge": [...]}.
    transcript = ({k: _transcript(v) for k, v in run.sections.items()} if run.sections
                  else _transcript(run.messages))
    transcript_path = _write_json(site_dir / "agent-transcript.json", transcript)
    if progress:
        progress.discard()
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
