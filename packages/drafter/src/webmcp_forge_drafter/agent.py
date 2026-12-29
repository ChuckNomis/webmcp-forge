"""The LLM loop: explore the site-map with read-only tools, return a draft, add `scan`, validate, repair once."""

from __future__ import annotations

import functools
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, NotRequired
from urllib.parse import urljoin, urlsplit

from botocore.exceptions import BotoCoreError, ClientError
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, AgentState, hook_config
from langchain.agents.structured_output import ToolStrategy
from langchain_aws.middleware import BedrockPromptCachingMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.errors import GraphRecursionError
from anthropic import AnthropicError
from langchain_core.exceptions import ModelError
from openai import OpenAIError

from webmcp_forge_schema.code_stamp import code_stamp
from webmcp_forge_schema.rescan import _page_keys
from webmcp_forge_schema.sites import endpoint_allowlist_for, same_site

from .account_skips import fix_answer_account_skips
from .auth_draft import add_auth, add_csrf
from .auth_skips import fix_answer_auth_skips
from .login_pages import fix_answer_go_to_login
from .scope_skips import fix_answer_scope_skips
from .api_routes import fix_answer_api_routes
from .read_post_paths import fix_answer_read_post_paths
from .choice_reads import fix_answer_choice_reads
from .family_routes import fix_answer_families
from .form_routes import fix_answer_form_routes
from .leftovers import settle_leftovers
from .job_checklist import refresh_checklist_notes
from .shop_names import refresh_shop_notes
from .unsent_forms import fix_answer_unsent_forms
from .models import DraftResult, ScanResult, TokenUsage
from .prompts import build_messages, system_prompt
from .route_text import fix_answer_routes
from .schema_gen import fill_array_items
from .select_options import fix_answer
from .paging_inputs import fix_answer_paging
from .site_index import SiteIndex
from .tools import make_tools
from .prompts import main_jobs
from .repeated_reads import join_repeated_reads
from .validate import CODE_NOTE, validate_scan_result

# Tool exploration plus a few tool rounds for the structured response.
RECURSION_LIMIT = 100
MAX_TOKENS_ERROR = "model output was cut at max_tokens; raise --max-tokens"
MAX_RESCANS = 10  # the schema's maxItems for rescan_requests (#56)
MAX_EXPLORE = 5   # explore experiments in the whole draft (#438): each unit of --flow units may ask for some


def number_rescans(asks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """#56: the model's rescan requests with ids r1, r2, ... (one per kind + target, at most
    MAX_RESCANS and at most MAX_EXPLORE of kind explore, the first ones kept) and how many were
    dropped for the caps."""
    seen: set[tuple] = set()
    unique, extra = [], 0
    for a in asks:
        key = (a["kind"], tuple(sorted(a["target"].items())))
        if key in seen:
            continue
        seen.add(key)
        if a["kind"] == "explore" and sum(u["kind"] == "explore" for u in unique) >= MAX_EXPLORE:
            extra += 1
            continue
        unique.append(a)
    return [{"id": f"r{i}", **a} for i, a in enumerate(unique[:MAX_RESCANS], 1)], max(len(unique) - MAX_RESCANS, 0) + extra


def job_experiments(doc: dict[str, Any], site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """An explore experiment (#375) for the owner's main jobs the draft skips: after an explore the prompt asks for
    no experiment (EXPERIMENTS_SECTION), so a job the explorer missed stayed skipped. One request for them all,
    from the start page (else the first page seen), first, so the caps never drop it; when the model asks for one
    at that page too, _with_scan adds the jobs to its reason (one request per target is kept, number_rescans).
    `webmcp-forge-explore --rescan` then tries the jobs; the drafter runs again on its map."""
    skipped = [c["job"] for c in doc.get("job_coverage") or [] if c.get("skip")]
    start = site_map["scan"]["target_url"]
    page = urlsplit(start).path or "/"
    if page not in _page_keys(site_map) and site_map["pages"]:  # the start page redirected: the first page seen
        start = site_map["pages"][0]["url"]
        page = urlsplit(start).path or "/"
    if not skipped or page not in _page_keys(site_map):
        return []
    return [{"kind": "explore", "target": {"url": start}, "evidence": [{"page": page}],
             "reason": ("Do these jobs of the site owner that no tool does yet, as a visitor does them (search, "
                        "filter, pick a choice, open a list), and never send a form that sends (contact, sign-up, a "
                        "request to the site owner): " + "; ".join(skipped))}]


def filter_experiments(doc: dict[str, Any], site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """An explore experiment for a filter the explorer used on one page and not on another. A chain-store site has the
    same region radios (`branch_regions`) on the outlet page and the repair-point page; the explorer
    clicked them only on the first, so the region read stayed off the second (no proof that its clicks only read,
    approval._choice_risks). For each lone radio form (not native, no submit) whose field a no-approval tool of the
    draft chooses in, on a page where no explorer click on an input has an option's label: one request per page (at
    most 2) to click each choice there and read. It claims nothing about writes: the explorer's guard still decides."""
    pages = {p["id"]: p for p in site_map["pages"]}
    chosen = {st.get("selector") for t in (doc.get("manifest") or {}).get("tools") or []
              if (t.get("action") or {}).get("type") == "dom_simulation" and t.get("consequential") is False
              for st in t["action"]["steps"] if st.get("op") == "select"}
    by_page: dict[str, dict[str, Any]] = {}
    for form in site_map["forms"]:
        page = pages.get(form["page_id"])
        if form["native"] or form.get("submit_selector") or page is None:
            continue
        for fld in form["fields"]:
            labels = [str(x) for x in fld.get("option_labels") or fld.get("options") or []]
            if fld["type"] != "radio" or fld.get("css_selector") not in chosen or not labels:
                continue
            clicked = any(st["kind"] == "click" and st["page_id"] == form["page_id"]
                          and str(st.get("css_selector") or "").startswith("input")
                          and str(st.get("label") or "").strip() in labels for st in site_map.get("steps") or [])
            if clicked:
                continue
            ask = by_page.setdefault(page["url"], {"kind": "explore", "target": {"url": page["url"]}, "evidence": [],
                                                   "reason": "On this page, use its filter as a visitor does:"})
            ask["evidence"].append({"form_id": form["id"]})
            ask["reason"] += (f" click each choice of {fld['name']} ({', '.join(labels)}) one at a time, and read the "
                              "list it shows after each click;")
    return list(by_page.values())[:2]


# Whole English words ("Findings" is no "find"; search_input is a search field), Hebrew with up to two attached
# prefix letters (לחפש, "to search"; לחיפוש, "for a search").
_SEARCH_WORDS = re.compile(r"(?<![A-Za-z])(?:search|find)(?![A-Za-z])|(?<![\u05d0-\u05ea])[והבלמכש]{0,2}(?:חיפוש|חפש)",
                           re.IGNORECASE)
_ARIA_LABEL = re.compile(r'aria-label="([^"]+)"')


def search_experiments(doc: dict[str, Any], site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """An explore experiment for the site's own search, which the explorer did not use. A chain-store site has its search
    behind an icon button in the header ("כפתור חיפוש" on 48 pages); the scanner never opens it, and the explorer used
    it in one run and not in the next, so the one tool that reads any model's page (an api_call on the search) came and
    went. When a main job says search or find, a button whose name says search is on 2 pages or more, and no fill step
    of a search field (its selector or label says search) sent a request to the site (a reCAPTCHA or analytics ping does not count): one request, at the button's first page (the start page when it is there), to open the
    search, type two words of the jobs one at a time and read the results. It claims nothing about writes: the
    explorer's guard still decides."""
    if not any(_SEARCH_WORDS.search(j) for j in main_jobs(site_map)):
        return []
    start_url = site_map["scan"]["target_url"]
    def origin(url: str) -> tuple[str, str | None, int | None]:
        p = urlsplit(url)
        return p.scheme.lower(), p.hostname, p.port or {"http": 80, "https": 443}.get(p.scheme.lower())

    def ours(url: str) -> bool:  # localhost and IP hosts have no registrable domain: their own origin counts
        return origin(url) == origin(start_url) or same_site(url, start_url)
    own = {r["id"] for r in site_map.get("requests") or []
           if ours(urljoin(start_url, r.get("url") or r.get("path") or ""))}
    if any(st.get("kind") == "fill" and own.intersection(st.get("request_ids") or [])
           and _SEARCH_WORDS.search(f"{st.get('css_selector') or ''} {st.get('label') or ''}")
           for st in site_map.get("steps") or []):
        return []  # the explorer typed in a search field and it sent a request to the site: the search is in the map
    pages = {p["id"]: p for p in site_map["pages"]}
    seen: dict[str, list[dict[str, Any]]] = {}
    for a in site_map["actions"]:
        name = (a.get("text") or "").strip() or next(iter(_ARIA_LABEL.findall(a.get("css_selector") or "")), "")
        if a.get("role") == "button" and a.get("css_selector") and a.get("page_id") in pages and _SEARCH_WORDS.search(name) \
                and a.get("risk") != "irreversible":
            seen.setdefault(a["css_selector"], []).append(a)
    found = [(sel, acts) for sel, acts in seen.items() if len({a["page_id"] for a in acts}) >= 2]
    if not found:
        return []
    sel, acts = found[0]
    start = urlsplit(site_map["scan"]["target_url"]).path or "/"
    page = next((pages[a["page_id"]] for a in acts if urlsplit(pages[a["page_id"]]["url"]).path == start),
                pages[acts[0]["page_id"]])
    path = urlsplit(page["url"]).path or "/"
    if path not in _page_keys(site_map):
        return []
    return [{"kind": "explore", "target": {"url": page["url"]}, "evidence": [{"page": path}],
             "reason": (f"Use the site's own search as a visitor does: click its search button ({sel}), type a word "
                        "of the owner's jobs (a product or a name) and read the results; then search for another "
                        "word. Never send a form that sends (contact, sign-up, a request to the site owner).")}]


def _same_target(a: dict[str, Any], b: dict[str, Any], site_map: dict[str, Any]) -> bool:
    """One page, spelled as a path (/branches/x/) or a full URL of the site."""
    def key(t: dict[str, Any]) -> str | None:
        url = t.get("url")
        if not isinstance(url, str):
            return None
        parts = urlsplit(urljoin(site_map["scan"]["target_url"], url))
        return parts.netloc.lower() + (parts.path or "/") + ("?" + parts.query if parts.query else "")
    return a.get("kind") == b.get("kind") == "explore" and key(a["target"]) is not None and key(a["target"]) == key(b["target"])


class AgentError(RuntimeError):
    """The agent could not produce a draft (no DraftResult call, step limit, cut output, Bedrock error).

    `messages` is the conversation up to the failure, so a failed (paid) run can still be debugged.
    """

    def __init__(self, message: str, messages: list[BaseMessage] | None = None,
                 sections: dict[str, list[BaseMessage]] | None = None) -> None:
        super().__init__(message)
        self.messages: list[BaseMessage] = list(messages or [])
        # Unit flow: every conversation so far, by step ("understand", "u1", ...).
        self.sections: dict[str, list[BaseMessage]] = dict(sections or {})


@dataclass
class AgentRun:
    result: ScanResult
    errors: list[str]
    repairs: int
    usage: TokenUsage
    messages: list[BaseMessage]
    # Unit flow only: one conversation per step ("understand", "u1" ... "uN", "merge").
    sections: dict[str, list[BaseMessage]] = field(default_factory=dict)


def _usage(messages: list[BaseMessage]) -> tuple[int, int, int, int]:
    """Running totals over a whole history: input, output, cache-read and cache-write tokens."""
    tokens_in = tokens_out = cache_read = cache_write = 0
    for message in messages:
        if isinstance(message, AIMessage) and message.usage_metadata:
            meta = message.usage_metadata
            tokens_in += meta.get("input_tokens", 0)
            tokens_out += meta.get("output_tokens", 0)
            details = meta.get("input_token_details") or {}
            cache_read += details.get("cache_read", 0) or 0
            cache_write += details.get("cache_creation", 0) or 0
    return tokens_in, tokens_out, cache_read, cache_write


def _cut_at_max_tokens(state: dict[str, Any]) -> bool:
    """True when the newest model answer stopped at max_tokens and gave no usable draft."""
    if state.get("structured_response") is not None:
        return False
    last_ai = next((m for m in reversed(state["messages"]) if isinstance(m, AIMessage)), None)
    if last_ai is None:
        return False
    meta = last_ai.response_metadata
    # Bedrock / OpenAI chat completions / Anthropic / LangChain's shared field / OpenAI Responses API
    return (meta.get("stopReason") == "max_tokens" or meta.get("finish_reason") in ("length", "max_tokens")
            or meta.get("stop_reason") == "max_tokens" or meta.get("normalized_finish_reason") == "length"
            or (meta.get("status") == "incomplete"
                and (meta.get("incomplete_details") or {}).get("reason") == "max_output_tokens"))


def fix_draft(answer: Any, site_map: dict[str, Any]) -> Any:
    """Code's fixes to the model's answer before it is checked: routes spelled the way the site map
    has them (route_text.py), then a form tool with no available_on gets the routes of the pages where
    its form was seen (form_routes.py, #442), then a POST tool whose templated path fits one owner-listed read_posts
    path gets that path and no approval (read_post_paths.py), then an api_call tool that reads nothing from the page
    loses its available_on, so it is offered on every page (api_routes.py, #325), then a no-input read that
    clicks each radio of one choice group gets that choice as its input (choice_reads.py), then a form tool's sibling routes joined into one family route when
    every covered page has the same native form (or a DOM tool's, when the explorer recorded its
    steps on every sibling, also a sibling it does not list) and that adds no error (family_routes.py), then
    select options from the form (select_options.py), then page numbers as optional whole numbers
    (paging_inputs.py, #3), then a review note per cited form the scan
    never sent (unsent_forms.py). Before all of them, a tool that reaches an account or session
    endpoint or a never_touch path moves to `skipped` (account_skips.py, #352). Routes first:
    the select options follow the steps route by route. A whole draft (DraftResult, not one unit's
    answer) also gets a `code: ` skip for each login/logout link it does not name (auth_skips.py),
    a go_to_login tool for each log-in or sign-up page no tool goes to (login_pages.py, #626),
    and one for each write task a read-scope explorer run left out (scope_skips.py, #249);
    the unit flow adds those once, to the joined draft (unit_flow._join; the go_to_login tools in
    unit_flow._whole_draft)."""
    answer = fix_answer_account_skips(answer, site_map)
    answer = fix_answer_form_routes(fix_answer_routes(answer, site_map), site_map)
    answer = fix_answer_api_routes(fix_answer_read_post_paths(answer, site_map), site_map)
    answer = fix_answer(fix_answer_families(fix_answer_choice_reads(answer, site_map), site_map), site_map)
    answer = fix_answer_unsent_forms(fix_answer_paging(answer, site_map), site_map)
    if not isinstance(answer, DraftResult):
        return answer
    answer = fix_answer_go_to_login(fix_answer_auth_skips(answer, site_map), site_map)
    return fix_answer_allowlist(fix_answer_scope_skips(answer, site_map))


def fix_answer_allowlist(answer: DraftResult) -> DraftResult:
    """#329: code, never the model, writes endpoint_allowlist: the other hosts of the site the tools call."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    wanted = endpoint_allowlist_for(doc["manifest"]["tools"])
    if doc["manifest"]["endpoint_allowlist"] == wanted:
        return answer
    doc["manifest"]["endpoint_allowlist"] = wanted
    return DraftResult.model_validate(doc)


class _ValidatedState(AgentState):
    """The agent state plus what the validator step keeps between turns."""

    repairs: NotRequired[int]
    validation_errors: NotRequired[list[str]]


class ValidateDraft(AgentMiddleware):
    """A graph step after the model: validate the draft, send errors back to the model once.

    It runs after every model turn. With no draft yet it does nothing. With a draft it builds the
    ScanResult JSON (`scan` from the site-map), runs the deterministic validator and then either lets
    the run end or jumps back to the model with the errors and a request for its whole answer again
    (up to `max_repairs` times).
    """

    state_schema = _ValidatedState

    def __init__(self, site_map: dict[str, Any], model_name: str, max_repairs: int, prompt_caching: bool,
                 check: Callable[[Any], list[str]] | None = None, answer_tool: str = DraftResult.__name__,
                 fix: Callable[[Any], Any] | None = None) -> None:
        """`check(answer)` replaces the whole-draft validation (the unit flow checks one unit's
        answer); `answer_tool` is the name of the tool the model answers with. `fix(answer)` runs
        first and returns the answer code corrected (fix_draft: routes spelled as observed, then
        select options); the corrected answer is the one checked and kept. Default: fix_draft on
        the site map."""
        super().__init__()
        self.fix = fix or (lambda answer: fix_draft(answer, site_map))
        self.site_map = site_map
        self.model_name = model_name
        self.max_repairs = max_repairs
        self.prompt_caching = prompt_caching
        self.check = check
        self.answer_tool = answer_tool

    @hook_config(can_jump_to=["model"])
    def after_model(self, state: _ValidatedState, runtime: Any) -> dict[str, Any] | None:
        draft = state.get("structured_response")
        if draft is None:
            return None
        last_ai = next((m for m in reversed(state["messages"]) if isinstance(m, AIMessage)), None)
        # The same turn also called other tools: they are still pending. Let the tools node answer
        # them first; a repair jump now would leave their tool calls without a result.
        if last_ai is not None and any(c["name"] != self.answer_tool for c in last_ai.tool_calls):
            return None
        draft = self.fix(draft)
        if self.check is not None:
            errors = self.check(draft)
        else:
            usage = _token_usage(state["messages"], self.prompt_caching)
            errors = validate_scan_result(_with_scan(draft, self.site_map, self.model_name, usage), self.site_map)
        repairs = state.get("repairs", 0)
        if not errors or repairs >= self.max_repairs:
            return {"validation_errors": errors, "repairs": repairs, "structured_response": draft}
        # The repair answer replaces the first one, so ask for all of it, not just the fixes (#252).
        message = HumanMessage(content="Validation failed. Send your whole answer again, with every part "
                                       "kept and these errors fixed:\n- " + "\n- ".join(errors))
        # structured_response is cleared so a plain-text answer after this is not mistaken for the old draft.
        return {"jump_to": "model", "messages": [message], "structured_response": None,
                "repairs": repairs + 1, "validation_errors": errors}


def _token_usage(messages: list[BaseMessage], prompt_caching: bool) -> TokenUsage:
    # `messages` is the whole history each time, so usage is the running total, not a delta.
    tokens_in, tokens_out, cache_read, cache_write = _usage(messages)
    return TokenUsage(
        input_tokens=tokens_in, output_tokens=tokens_out,
        cache_read_tokens=cache_read if prompt_caching else None,
        cache_write_tokens=cache_write if prompt_caching else None,
    )


def _run_graph(agent: Any, messages: list[BaseMessage], repairs: int = 0, limit: int = 0) -> dict[str, Any]:
    """Run the agent graph once and return its final state.

    It streams the state after every step, so a failure still has the conversation so far
    (`AgentError.messages`). A cut answer stops the run at once: a DraftResult call cut in half
    fails to parse, is sent back, and would most likely be cut again until the step limit.
    """
    state: dict[str, Any] = {"messages": messages}
    try:
        for state in agent.stream({"messages": messages, "repairs": repairs}, config={"recursion_limit": limit or RECURSION_LIMIT},
                                  stream_mode="values"):
            if _cut_at_max_tokens(state):
                raise AgentError(MAX_TOKENS_ERROR, state["messages"])
    except GraphRecursionError as exc:
        raise AgentError(f"agent hit the step limit ({limit or RECURSION_LIMIT}) before returning a draft",
                         state["messages"]) from exc
    except (BotoCoreError, ClientError) as exc:  # throttling, access denied, network ...
        raise AgentError(f"bedrock error: {exc}", state["messages"]) from exc
    except OpenAIError as exc:  # bad key, rate limit, network ... (also an openai-compatible server)
        raise AgentError(f"openai error: {exc}", state["messages"]) from exc
    except AnthropicError as exc:
        raise AgentError(f"anthropic error: {exc}", state["messages"]) from exc
    except ModelError as exc:  # LangChain's shared error of a model client
        raise AgentError(f"model error: {exc}", state["messages"]) from exc
    return state


def run_to_answer(agent: Any, messages: list[BaseMessage], limit: int, *, answer_tool: str = DraftResult.__name__,
                  what: str = "draft", repairs: int = 0) -> tuple[dict[str, Any], list[BaseMessage]]:
    """Run the graph until the model calls `answer_tool`; a plain-text ending gets one reminder."""
    reprompted = False
    while True:
        state = _run_graph(agent, messages, repairs, limit)
        messages = list(state["messages"])
        repairs = state.get("repairs", repairs)
        if state.get("structured_response") is not None:
            return state, messages
        if reprompted:
            raise AgentError(f"model did not return a {answer_tool} tool call, even after a reminder", messages)
        reprompted = True
        messages.append(HumanMessage(
            content=f"You must finish by calling the {answer_tool} tool with the complete {what}."))


@functools.cache
def _run_stamp_cached() -> tuple:
    return tuple(code_stamp().items())


def _run_stamp() -> dict:
    """The checkout's stamp, read once per run (run_agent clears it at the start): `_with_scan` runs on every repair pass."""
    return dict(_run_stamp_cached())


def _with_scan(draft: DraftResult, site_map: dict[str, Any], model_name: str, usage: TokenUsage) -> dict[str, Any]:
    """Return the draft as ScanResult JSON with `scan` filled from the site-map, never from the model."""
    doc = draft.model_dump(mode="json", exclude_none=True)
    asks = doc.pop("rescan_requests", None) or []
    for ask in reversed(filter_experiments(doc, site_map) + search_experiments(doc, site_map)):  # first: caps never drop them
        same = next((a for a in asks if _same_target(a, ask, site_map)), None)
        if same is not None:  # the model asked about that page too: one request, both goals, moved first
            asks.remove(same)
            ask = {**same, "reason": same["reason"] + " Also: " + ask["reason"],
                   "evidence": (same.get("evidence") or []) + [e for e in ask["evidence"] if e not in (same.get("evidence") or [])]}
        asks.insert(0, ask)
    for job in job_experiments(doc, site_map):
        same = next((a for a in asks if a["kind"] == "explore" and _same_target(a, job, site_map)), None)
        if same is not None:  # one request per target is kept: add the jobs to the model's, not in its place
            same["reason"] += " Also: " + job["reason"]
        else:
            asks.insert(0, job)
    if asks:
        doc["rescan_requests"], dropped = number_rescans(asks)
        if dropped:
            doc["review_notes"].append(f"{CODE_NOTE}rescan requests: {dropped} more were dropped "
                                       f"(at most {MAX_RESCANS}, {MAX_EXPLORE} of kind explore; the first ones are kept)")
    scan = site_map["scan"]
    doc["scan"] = {
        "site_id": scan["site_id"],
        "target_url": scan["target_url"],
        "started_at": scan["started_at"],
        "finished_at": scan["finished_at"],
        "scanner_version": scan["scanner_version"],
        "limits": scan["limits"],
        "model": model_name,
        "token_usage": usage.model_dump(exclude_none=True),
        "code": _run_stamp(),                     # which checkout drafted it (#341)
    }
    if jobs := main_jobs(site_map):
        doc["scan"]["main_jobs"] = jobs
    add_csrf(doc, site_map)
    add_auth(doc, site_map)  # site-level, from the scanner's auth_facts; the same for both flows
    join_repeated_reads(doc)  # #617: before every check, so the validator sees the steps that are saved
    return doc


def run_agent(
    site_map: dict[str, Any],
    llm: BaseChatModel,
    *,
    max_repairs: int = 1,
    model_name: str | None = None,
    prompt_caching: bool = True,
    cache_ttl: Literal["5m", "1h"] = "5m",
) -> AgentRun:
    fill_array_items(site_map)  # an array seen empty in one request learns its items from another
    _run_stamp_cached.cache_clear()   # the checkout's stamp is read fresh at the start of every run (#341)
    _run_stamp()
    index = SiteIndex(site_map)
    name = model_name or getattr(llm, "model_id", None) or getattr(llm, "model", None) or "unknown"
    agent = create_agent(
        llm,
        make_tools(index),
        system_prompt=system_prompt(site_map),
        # The model writes a DraftResult (no `scan`): writing `scan` would cost output tokens only to
        # be overwritten, and would be one more way for the final call to fail validation.
        response_format=ToolStrategy(DraftResult),
        # Each model turn re-reads the whole history, and the start of every request equals the
        # previous one, so Bedrock can serve it from cache at a fraction of the input price.
        # Models that do not support caching (or a scripted test model) are skipped silently.
        middleware=[
            *([BedrockPromptCachingMiddleware(ttl=cache_ttl, unsupported_model_behavior="ignore")]
              if prompt_caching else []),
            # The validator is a graph step: model -> validate -> (back to model | end).
            ValidateDraft(site_map, name, max_repairs, prompt_caching),
        ],
    )

    # The system prompt is passed to create_agent; build_messages' system message would duplicate it.
    messages: list[BaseMessage] = [m for m in build_messages(site_map) if isinstance(m, HumanMessage)]
    # Each repair round gets its own step budget, as when the repair was a second graph run.
    state, messages = run_to_answer(agent, messages, RECURSION_LIMIT * (max_repairs + 1))
    repairs = state.get("repairs", 0)

    usage = _token_usage(messages, prompt_caching)
    # The validator step already checked this draft (and kept its errors in the state).
    result, errors = final_draft(state["structured_response"], site_map, name, usage,
                                 list(state.get("validation_errors") or []))
    return AgentRun(result=result, errors=errors, repairs=repairs, usage=usage, messages=messages)


def final_draft(answer: DraftResult, site_map: dict[str, Any], model_name: str, usage: TokenUsage,
                errors: list[str] | None = None, *, settle: bool = True) -> tuple[ScanResult, list[str]]:
    """The single flow's last steps on a whole answer: code's fixes, `scan`, the checks, the notes. Agent mode
    (agent_mode.py) uses it too, so both give the same draft for the same answer.

    `errors` are the validator step's errors of this answer; None checks it here. `settle=False` leaves the errors
    for the author to fix (agent mode) instead of code's settle_leftovers."""
    # The validator step already fixed the routes and select options; again here, in case it was skipped.
    doc = _with_scan(fix_draft(answer, site_map), site_map, model_name, usage)
    if errors is None:
        errors = validate_scan_result(doc, site_map)
    if errors and settle:
        # #242: after the last repair round, code drops duplicates and skips unnamed forms itself
        notes = settle_leftovers(doc, site_map)
        if notes:
            doc["review_notes"] += notes
            errors = validate_scan_result(doc, site_map)
    refresh_shop_notes(doc, site_map)  # #421: last, so it names only tools of the final draft
    refresh_checklist_notes(doc, site_map, doc.get("site_kinds"))  # #428: the same, for the job checklist
    if errors:
        # Their own field, not review_notes: a note naming a tool would satisfy the validator's
        # "needs a review note" rules, so the errors would hide themselves on a second check.
        doc["validation_errors"] = errors
    return ScanResult.model_validate(doc), errors
