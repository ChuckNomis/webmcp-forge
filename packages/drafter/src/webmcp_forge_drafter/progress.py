"""The saved work of a unit-flow run (#18), so `webmcp-forge-draft --resume` asks the model only for what is missing.

`draft-progress.jsonl`, next to the draft, is only added to: first the identity of the run, then a line per model call
(its tokens) and a line per finished step (its answer and conversation). Worker threads write it, so a Ctrl+C or a
provider error loses only the calls in flight. The file is data, not trusted: unit_flow.py checks each answer again.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, BaseMessage, messages_from_dict, messages_to_dict

import webmcp_forge_schema
from webmcp_forge_schema.rescan import site_map_sha256

from .agent import _token_usage

PROGRESS_FILE = "draft-progress.jsonl"
# The model clients read a server address from these too.
_BASE_URL_ENV = ("OPENAI_API_BASE", "OPENAI_BASE_URL", "ANTHROPIC_API_URL", "ANTHROPIC_BASE_URL")
# identity key -> what the person reads when it is not the same
_IDENTITY = {"site_map": "the site map", "permission": "the --permission record", "provider": "the provider",
             "base_url": "the server address (--base-url or its environment variable)", "model": "the model", "code": "the drafter's code"}


class ResumeMismatch(Exception):
    """The saved run is not this run, or there is none."""


def _code_sha256() -> str:
    """The files that make the prompts and the checks. Not the git commit: a README commit changes no prompt, and a
    checkout with local changes has the same commit."""
    digest = hashlib.sha256()
    for root in (Path(__file__).parent, Path(webmcp_forge_schema.__file__).parent):
        for path in sorted(p for p in root.rglob("*") if p.suffix in (".py", ".json")):
            digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def run_identity(site_map: dict[str, Any], site_map_hash: str, *, provider: str, base_url: str | None,
                 model: str) -> dict[str, str]:
    """`site_map` has the permission record filled in (cli.read_site_map); `site_map_hash` is of the file as read."""
    record = {k: site_map["scan"].get(k) for k in ("main_jobs", "site_kinds", "never_touch", "read_posts")}
    address = json.dumps([base_url, *(os.environ.get(name) for name in _BASE_URL_ENV)])
    return {"site_map": site_map_hash, "permission": site_map_sha256(record), "provider": provider,
            "base_url": hashlib.sha256(address.encode()).hexdigest(), "model": model, "code": _code_sha256()}


def _records(path: Path) -> list[dict[str, Any]]:
    """Every whole line. A line cut by a crash is left out, so its step is asked again."""
    records = []
    for line in path.read_text("utf-8", errors="replace").split("\n"):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


class Progress:
    """The saved steps and the tokens spent. With no `path` it only counts tokens."""

    def __init__(self, path: Path | None = None, identity: dict[str, str] | None = None, *, resume: bool = False) -> None:
        self.path = path
        self.identity = identity
        self.steps: dict[str, dict[str, Any]] = {}
        self.spent: list[BaseMessage] = []  # one message per model call, of the stopped runs too
        self.caching = False  # a call of this run or of a stopped one used prompt caching
        self._started = resume
        self._lock = threading.Lock()
        if resume:
            self._load()

    def _load(self) -> None:
        try:
            records = _records(self.path)
        except OSError:
            records = []
        saved = records[0].get("identity") if records else None
        if not isinstance(saved, dict):
            raise ResumeMismatch(f"cannot resume: no saved run in {self.path.parent}")
        changed = [text for key, text in _IDENTITY.items() if saved.get(key) != self.identity[key]]
        if changed:
            raise ResumeMismatch(f"cannot resume: not the same as in the saved run: {', '.join(changed)}. "
                                 "Run without --resume to start again")
        for record in records[1:]:
            if "usage" in record:
                try:
                    call = AIMessage(content="", usage_metadata=record["usage"])
                    _token_usage([call], True)  # refuses a negative count now, not after the paid calls
                except ValueError:
                    continue
                self.spent.append(call)
                self.caching |= record.get("caching") is True
            elif isinstance(record.get("step"), str):
                self.steps[record["step"]] = record

    def saved(self, step: str) -> tuple[Any, list[BaseMessage], int] | None:
        """The answer (as JSON, not checked), the conversation and the repair rounds of a finished step."""
        try:
            record = self.steps[step]
            return record["answer"], messages_from_dict(record["messages"]), int(record["repairs"])
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return None

    def save(self, step: str, answer: dict[str, Any], messages: list[BaseMessage], repairs: int = 0) -> None:
        self._append({"step": step, "answer": answer, "repairs": repairs, "messages": messages_to_dict(messages)})

    def count(self, step: str, messages: list[BaseMessage], caching: bool) -> None:
        self.caching |= caching
        for message in messages:
            if isinstance(message, AIMessage) and message.usage_metadata:
                self.spent.append(message)
                self._append({"step": step, "usage": message.usage_metadata, "caching": caching})

    def _append(self, record: dict[str, Any]) -> None:
        with self._lock:
            if self.path is None:
                return
            try:
                records = [record]
                if not self._started:  # only now: a run that never reaches the model leaves the older file alone
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    if self.path.exists():
                        os.replace(self.path, self.path.with_suffix(".old.jsonl"))
                    records.insert(0, {"identity": self.identity})
                    self._started = True
                with self.path.open("a", encoding="utf-8") as file:
                    # The line end comes first, so a line cut by a crash never joins the next one.
                    file.write("".join("\n" + json.dumps(r, default=str) for r in records))
            except OSError as exc:  # the run is paid for: go on without the file
                print(f"warning: cannot save the progress of this run ({exc}); --resume will miss the rest",
                      file=sys.stderr)
                self.path = None

    def can_resume(self) -> bool:
        return self.path is not None and self._started and self.path.exists()

    def discard(self) -> None:
        """The draft is written: nothing is left to resume."""
        if self.can_resume():
            try:
                self.path.unlink()
            except OSError as exc:
                print(f"warning: cannot remove {self.path}: {exc}", file=sys.stderr)


class CountTokens(AgentMiddleware):
    """Saves the tokens of each model call as soon as it ends, so a stopped conversation counts too."""

    def __init__(self, progress: Progress, step: str, caching: bool) -> None:
        super().__init__()
        self.progress = progress
        self.step = step
        self.caching = caching

    def wrap_model_call(self, request, handler):
        response = handler(request)
        self.progress.count(self.step, response.result, self.caching)
        return response
