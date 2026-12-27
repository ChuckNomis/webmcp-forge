"""DevTools MCP client: one persistent chrome-devtools-mcp server, only 12 allowed tools, and a
gate on the ARGUMENTS of every browser tool call.

The server (started with npx) attaches to the explorer's own Chrome through its debugging port.
It keeps state (for example which page is selected), so all tool calls share ONE session.

Example of the gate (`guard_browser_tools`): navigate_page(url="file:///etc/passwd") answers
"Refused: ..." and the real tool is never called; click(uid="1_4") passes through untouched.
"""
import re
import sys
from contextlib import AsyncExitStack
from typing import Awaitable, Callable
from urllib.parse import urlsplit

from webmcp_forge_explorer.guard import is_checkout_write
from webmcp_forge_explorer.identity import is_identity_value
from webmcp_forge_explorer.redact import redact_cards
from webmcp_forge_explorer.transcript import NAMED_KEYS   # named, non-printing keys press_key may send

ALLOWED_TOOLS: tuple[str, ...] = (
    "navigate_page", "click", "fill", "fill_form", "press_key", "hover", "wait_for",
    "take_snapshot", "list_pages", "select_page", "list_network_requests", "get_network_request",
)

SERVER_NAME = "devtools"
# Pinned: SAFE_ARGS below was audited against the tool schemas of exactly this version.
SERVER_PACKAGE = "chrome-devtools-mcp@1.12.0"

# The arguments each allowed tool may get. Left out on purpose: navigate_page.initScript (runs any
# JavaScript), take_snapshot.filePath and get_network_request.requestFilePath/responseFilePath
# (they write raw page or network data to disk).
SAFE_ARGS: dict[str, frozenset[str]] = {
    "navigate_page": frozenset({"pageId", "type", "url", "ignoreCache", "handleBeforeUnload",
                                "timeout"}),
    "click": frozenset({"pageId", "uid", "dblClick", "includeSnapshot"}),
    "fill": frozenset({"pageId", "uid", "value", "includeSnapshot"}),
    "fill_form": frozenset({"pageId", "elements", "includeSnapshot"}),
    "press_key": frozenset({"pageId", "key", "includeSnapshot"}),
    "hover": frozenset({"pageId", "uid", "includeSnapshot"}),
    "wait_for": frozenset({"pageId", "text", "timeout", "visible"}),
    "take_snapshot": frozenset({"pageId", "verbose"}),
    "list_pages": frozenset(),
    "select_page": frozenset({"pageId", "bringToFront"}),
    "list_network_requests": frozenset({"pageId", "pageSize", "pageIdx", "resourceTypes",
                                        "includePreservedRequests"}),
    "get_network_request": frozenset({"pageId", "reqid"}),
}

CARD_STOP = "stopped: a card field was found, this run is ending"
_SECRET_KEYS = ("password", "passwd", "secret")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_PHONE = re.compile(r"(?:\+?972|0)\d{8,9}")   # checked after removing spaces, dashes, dots, ()
_ID_NUMBER = re.compile(r"\d{9}")


def devtools_server_config(browser_url: str, *, platform: str = sys.platform) -> dict:
    """chrome-devtools-mcp sends usage data to Google by default; both switches turn it off (the
    MCP client adds `env` to its default environment, it does not replace it)."""
    return {
        "transport": "stdio",
        "command": "npx.cmd" if platform == "win32" else "npx",
        "args": [SERVER_PACKAGE, f"--browser-url={browser_url}", "--no-usage-statistics"],
        "env": {"CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS": "1"},
    }


def filter_tools(tools: list) -> list:
    """Keep only allowlisted tools (anything with a `.name`); extra tools are dropped, never an error."""
    allowed = set(ALLOWED_TOOLS)
    return [t for t in tools if getattr(t, "name", None) in allowed]


def _digits(value: str) -> str:
    return re.sub(r"[\s().-]", "", value)


def _identity_like(identity: dict, value: str) -> bool:
    """The value is one of the fake identity's values (also when spaces or dashes differ)."""
    if is_identity_value(identity, value):
        return True
    return any(_digits(value) == _digits(str(v)) for v in identity.values() if str(v).strip())


def value_refusal(value: str, identity: dict) -> str | None:
    """Why a typed text value is refused, or None (search words, counts, choices, names pass).

    Refused: a card number (13-19 digits that pass the Luhn check), and an email address, an
    Israeli-style phone number or a 9-digit ID number that is not the fake identity's."""
    v = (value or "").strip()
    if not v:
        return None
    if redact_cards(v) != v:
        return "Refused: that looks like a card number. Never type card numbers."
    compact = _digits(v)
    personal = _EMAIL.fullmatch(v) or _PHONE.fullmatch(compact) or _ID_NUMBER.fullmatch(compact)
    if personal and not _identity_like(identity, v):
        return ("Refused: that looks like an email, phone or ID number that is not the fake "
                "identity. Use only the fake identity values from the briefing.")
    return None


def _secret_key(args) -> bool:
    """An argument named password/passwd/secret with a non-empty text, at any depth."""
    if isinstance(args, dict):
        return any((str(k).lower() in _SECRET_KEYS and isinstance(v, str) and bool(v.strip()))
                   or _secret_key(v) for k, v in args.items())
    if isinstance(args, list):
        return any(_secret_key(v) for v in args)
    return False


def _is_empty(value) -> bool:
    """None, a blank text, or an empty list or dict: a value that says nothing."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return isinstance(value, (list, dict)) and not value


def drop_empty_extras(name: str, args: dict) -> dict:
    """args without the keys that are not allowed for this tool AND have an empty value.

    Models fill every optional parameter of a schema with an empty value (`filePath: ""`). That
    asks for nothing, so the key is dropped and the call goes on. A not-allowed key with a real
    value stays, so `call_refusal` still refuses it. Allowed keys are never touched. Pure."""
    allowed = SAFE_ARGS.get(name)
    if allowed is None:
        return args
    return {k: v for k, v in args.items() if k in allowed or not _is_empty(v)}


def no_snapshot(name: str, args: dict) -> dict:
    """args with includeSnapshot forced off, for a tool that takes it (#357): an action answers
    without the whole page (12k to 19k characters on a big site, sent again on every later model
    call); the agent calls take_snapshot when it needs to see the page. Pure."""
    return {**args, "includeSnapshot": False} if "includeSnapshot" in SAFE_ARGS.get(name, ()) else args


def call_refusal(name: str, args: dict, *, same_site: Callable[[str], bool],
                 identity: dict | None = None) -> str | None:
    """Why this browser tool call must not run, or None. Pure: nothing is called."""
    allowed = SAFE_ARGS.get(name)
    if allowed is None:
        return f"Refused: {name} is not an allowed tool."
    extra = sorted(str(k) for k in drop_empty_extras(name, args) if k not in allowed)
    if extra:
        return f"Refused: {name} does not accept {', '.join(extra)}."
    identity = identity or {}
    if name == "navigate_page" and args.get("url") is not None:
        url = str(args["url"])
        if url != "about:blank":
            try:
                parts = urlsplit(url)
                ok = parts.scheme in ("http", "https") and bool(parts.hostname) and same_site(url)
            except ValueError:
                ok = False
            if not ok:
                return "Refused: navigate_page only opens http or https pages of this site."
    key = args.get("key")
    if name == "press_key" and not (isinstance(key, str) and key in NAMED_KEYS):
        return ("Refused: press_key only sends one named key such as Enter, Tab or ArrowDown; "
                "type text with fill.")
    if name in ("fill", "fill_form"):
        if _secret_key(args):
            return "Refused: do not type passwords or secrets."
        values = [args.get("value")] if name == "fill" else [
            e.get("value") for e in (args.get("elements") or []) if isinstance(e, dict)]
        for value in values:   # fill_form: the whole batch is checked before anything is typed
            if isinstance(value, str):
                reason = value_refusal(value, identity)
                if reason:
                    return reason
    return None


def card_stopped(recorder) -> bool:
    """A card field was focused: the run is ending, so no browser tool may run any more."""
    if recorder is None:
        return False
    if getattr(recorder, "card_field_seen", False):
        return True
    try:
        reason = recorder.stop_reason()
    except Exception:
        return False
    return isinstance(reason, str) and reason.startswith("card field")


def irreversible_note(entries: list[dict]) -> str | None:
    """The line the agent reads when its call made the guard block an irreversible form, or None.
    Only the method and path are shown (no query: it can hold a token)."""
    hits = [e for e in entries if e.get("reason") == "block_irreversible"]
    if not hits:
        return None
    sent = ", ".join(dict.fromkeys(f"{e['method'].upper()} {urlsplit(e['url']).path or '/'}"
                                   for e in hits))
    # The guard stamps which rule refused it (Guard.refusal_cause); an entry without one is read
    # from its URL. Each reason once, in the order of the entries.
    causes = dict.fromkeys(e.get("cause") or ("checkout" if is_checkout_write(e["method"], e["url"])
                                              else "seed") for e in hits)
    why = "; ".join(_REFUSAL_WHY.get(c, _REFUSAL_WHY["seed"]) for c in causes)
    return (f"Refused: the browser did not send {sent}: {why}. End this flow here and do "
            "not try it again.")


_REFUSAL_WHY = {
    "seed": "the earlier scan marked this form irreversible (it books, orders, pays or deletes for real)",
    "checkout": "it is a write to a checkout step (it may place an order)",
    "never_touch": "the site owner's permission file says never to touch this path",
    "never_send": "the person running this scan said never to send to this path (--never-send)",
}


def _with_note(note: str, answer):
    if isinstance(answer, list):   # content blocks
        return [{"type": "text", "text": note}, *answer]
    return f"{note}\n\n{answer}"


def guard_browser_tools(tools: list, *, same_site: Callable[[str], bool], recorder=None,
                        identity: dict | None = None, guard=None) -> list:
    """The same tools (names, descriptions, schemas), each behind the gate. After a card field
    every call answers CARD_STOP; a call that `call_refusal` refuses answers its reason. In both
    cases the real tool is NOT called and nothing is raised (the model reads the answer).
    When the call made `guard` block an irreversible form, its answer starts with that refusal
    (`irreversible_note`). Every answer, also an error text, has the login's secrets replaced
    (`recorder.scrub_login_text`, with --login-user): the model never reads them."""
    return [_gate(t, recorder, guard,
                  lambda name, kwargs: call_refusal(name, kwargs, same_site=same_site, identity=identity),
                  lambda name, kwargs: no_snapshot(name, drop_empty_extras(name, kwargs))) for t in tools]


def guard_own_actions(tools: list, *, recorder=None, guard=None) -> list:
    """Our own tools that act on the page (`choose`) behind the same gate, without the argument
    checks of DevTools MCP's tools: after a card field they answer CARD_STOP, a blocked
    irreversible form puts its refusal first, and every answer has the login's secrets replaced."""
    return [_gate(t, recorder, guard, lambda name, kwargs: None, lambda name, kwargs: kwargs) for t in tools]


def _gate(tool, recorder, guard, refusal, prepare):
    from langchain_core.tools import StructuredTool

    scrub = getattr(recorder, "scrub_login_text", None) or (lambda v: v)

    async def run(**kwargs):
        if card_stopped(recorder):
            return CARD_STOP
        reason = refusal(tool.name, kwargs)
        if reason:
            return reason
        blocked = getattr(guard, "blocked", None)
        before = len(blocked) if blocked is not None else 0
        try:
            answer = await tool.ainvoke(prepare(tool.name, kwargs))
        except Exception as exc:   # the block can make the tool fail: still tell the agent
            note = irreversible_note(blocked[before:]) if blocked is not None else None
            if not note:
                text = str(exc)
                if scrub(text) != text:   # an error that quotes a login secret
                    raise RuntimeError(f"{type(exc).__name__}: {scrub(text)}") from None
                raise
            return scrub(f"{note}\n\n(the tool then failed: {type(exc).__name__}: {exc})")
        note = irreversible_note(blocked[before:]) if blocked is not None else None
        return scrub(_with_note(note, answer) if note else answer)
    return StructuredTool.from_function(coroutine=run, name=tool.name,
                                        description=tool.description,
                                        args_schema=tool.args_schema, infer_schema=False)


async def load_devtools_tools(browser_url: str) -> tuple[list, Callable[[], Awaitable[None]]]:
    """Start the server once, keep its session open, and return (filtered tools, close)."""
    from langchain_mcp_adapters.client import MultiServerMCPClient
    from langchain_mcp_adapters.tools import load_mcp_tools

    client = MultiServerMCPClient({SERVER_NAME: devtools_server_config(browser_url)})
    stack = AsyncExitStack()
    try:
        session = await stack.enter_async_context(client.session(SERVER_NAME))
        tools = filter_tools(await load_mcp_tools(session))
    except BaseException:
        await stack.aclose()
        raise

    async def close() -> None:
        await stack.aclose()

    return tools, close
