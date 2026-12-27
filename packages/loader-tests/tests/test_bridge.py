"""Slice 2 of the loader work: `bridge_call` tools.

A bridge tool calls one function that the site itself put on `window.__toolBridge` (the golden
checkout's `payWithWallet`, the silver billing page's `payInvoice`). The loader never runs anything
else: only the bridge's own functions, found when the tool is called.
"""
from __future__ import annotations

import pytest
from test_loader import api_fetches, call_tool, console, dismiss, manifest

pytestmark = pytest.mark.browser

# What the test page's bridge looks like. Every call is recorded in window.__bridgeCalls.
BRIDGE = """() => {
  window.__bridgeCalls = [];
  const record = (method, args, self) =>
    window.__bridgeCalls.push({ method, args, viaBridge: self === window.__toolBridge });
  window.__toolBridge = {
    pay: async function (args) { record("pay", args, this); return { status: "approved", ...args }; },
    nothing: function (args) { record("nothing", args, this); },
    boom: function () { throw new Error("boom " + "x".repeat(400)); },
    circular: function () { const o = {}; o.self = o; return o; },
    big: function () { return "x".repeat(200000); },
    hang: function (args, options) { window.__bridgeSignal = options && options.signal; return new Promise(() => {}); },
    notAFunction: "text",
  };
}"""


def bridge_tool(name: str, method: str, args: dict | None = None, *, consequential: bool = False,
                properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": f"Test bridge tool {name}.",
        "input_schema": {"type": "object", "properties": properties or {},
                         "required": required or [], "additionalProperties": False},
        "annotations": {},
        "consequential": consequential,
        "action": {"type": "bridge_call", "method": method, "args": args if args is not None else {}},
    }


PAY = bridge_tool("pay_invoice", "pay", {"invoice_id": "{{invoice_id}}", "amount": "{{amount}}"},
                  properties={"invoice_id": {"type": "string"}, "amount": {"type": "integer"}},
                  required=["invoice_id"])


def open_with_bridge(loader_page, *tools: dict, **kwargs):
    page = loader_page(manifest(*tools), **kwargs)
    page.evaluate(BRIDGE)
    return page


def calls(page) -> list[dict]:
    return page.evaluate("window.__bridgeCalls")


def say_yes(page) -> None:
    """`pay` looks hard to undo, so the loader asks even when the tool is not consequential (#123)."""
    page.on("dialog", lambda dialog: dialog.accept())


# ---- the happy path ----

def test_a_bridge_tool_is_registered_and_not_skipped(loader_page):
    page = open_with_bridge(loader_page, PAY)

    assert page.evaluate("window.__registered") == ["pay_invoice"]
    assert not any("pay_invoice" in line for line in console(page, "warn"))


def test_it_calls_the_named_method_with_the_filled_args_on_the_bridge(loader_page):
    page = open_with_bridge(loader_page, PAY)
    say_yes(page)

    out = call_tool(page, "pay_invoice", {"invoice_id": "INV-1005", "amount": 245})

    assert out["result"] == {"ok": True, "source": "site", "untrusted": True, "data": {"status": "approved", "invoice_id": "INV-1005", "amount": 245}}
    assert out["meta"] == {"runtime": "native", "site_id": "loader-test-site"}
    # a number stays a number, and `this` is the bridge
    assert calls(page) == [{"method": "pay", "args": {"invoice_id": "INV-1005", "amount": 245}, "viaBridge": True}]
    assert api_fetches(page) == []                  # a bridge call makes no request of the loader's own


def test_an_optional_input_that_was_not_given_is_left_out_of_the_args(loader_page):
    page = open_with_bridge(loader_page, PAY)
    say_yes(page)

    call_tool(page, "pay_invoice", {"invoice_id": "INV-1"})

    assert calls(page)[0]["args"] == {"invoice_id": "INV-1"}


def test_static_args_are_passed_as_written(loader_page):
    tool = bridge_tool("pay_wallet", "pay", {"wallet": "demo", "nested": {"a": [1, 2]}})
    page = open_with_bridge(loader_page, tool)
    say_yes(page)

    call_tool(page, "pay_wallet", {})

    assert calls(page)[0]["args"] == {"wallet": "demo", "nested": {"a": [1, 2]}}


def test_a_function_that_returns_nothing_answers_ok_without_data(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("do_nothing", "nothing"))

    assert call_tool(page, "do_nothing", {})["result"] == {"ok": True}


# ---- only the bridge's own functions ----

def test_no_bridge_on_the_page_is_a_clear_error(loader_page):
    page = loader_page(manifest(PAY))                # the page never defines window.__toolBridge

    out = call_tool(page, "pay_invoice", {"invoice_id": "INV-1"})

    assert out["result"] == {"ok": False, "error": "bridge not available on this page"}


@pytest.mark.parametrize("value", ["'text'", "42", "null", "[]"])
def test_a_bridge_that_is_not_an_object_is_refused(loader_page, value):
    page = open_with_bridge(loader_page, PAY)
    page.evaluate(f"window.__toolBridge = {value}")

    out = call_tool(page, "pay_invoice", {"invoice_id": "INV-1"})

    assert out["result"]["ok"] is False and "bridge" in out["result"]["error"], out


def test_the_bridge_is_looked_up_when_the_tool_is_called(loader_page):
    """A page may add the bridge after the loader ran and take it away again."""
    page = loader_page(manifest(PAY))
    say_yes(page)
    assert call_tool(page, "pay_invoice", {"invoice_id": "INV-1"})["result"]["ok"] is False

    page.evaluate(BRIDGE)
    assert call_tool(page, "pay_invoice", {"invoice_id": "INV-1"})["result"]["ok"] is True

    page.evaluate("delete window.__toolBridge")
    assert call_tool(page, "pay_invoice", {"invoice_id": "INV-1"})["result"]["ok"] is False
    assert len(calls(page)) == 1


@pytest.mark.parametrize("method", ["constructor", "toString", "hasOwnProperty", "valueOf", "__proto__"])
def test_a_method_the_bridge_only_inherits_is_never_called(loader_page, method):
    """The schema's name pattern allows these; the loader must not, or a manifest could reach Object."""
    page = open_with_bridge(loader_page, bridge_tool("sneaky", method))

    out = call_tool(page, "sneaky", {})

    assert out["result"] == {"ok": False, "error": f"bridge method {method} is not available"}
    assert calls(page) == []


def test_a_method_on_the_bridges_prototype_is_never_called(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("inherited", "inheritedPay"))
    page.evaluate("""() => {
      window.__toolBridge = Object.create({ inheritedPay() { window.__bridgeCalls.push({ method: "inheritedPay" }); } });
    }""")

    out = call_tool(page, "inherited", {})

    assert out["result"]["ok"] is False
    assert calls(page) == []


def test_a_method_that_is_not_a_function_is_refused(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("text", "notAFunction"))

    out = call_tool(page, "text", {})

    assert out["result"] == {"ok": False, "error": "bridge method notAFunction is not available"}


def test_an_unknown_method_is_refused(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("missing", "doesNotExist"))

    assert call_tool(page, "missing", {})["result"]["error"] == "bridge method doesNotExist is not available"


# ---- what comes back ----

def test_a_function_that_throws_is_reported_with_a_short_message(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("explode", "boom"))

    out = call_tool(page, "explode", {})["result"]

    assert out["ok"] is False and out["error"] == "bridge method failed"
    assert out["data"].startswith("boom ") and len(out["data"]) <= 300 and "message" not in out   # the page's words are under data (#127)


def test_a_result_that_is_not_json_is_refused(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("loop", "circular"))

    assert call_tool(page, "loop", {})["result"] == {"ok": False, "error": "bridge result is not JSON"}


def test_a_big_result_is_cut_like_an_api_answer(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("huge", "big"))

    out = call_tool(page, "huge", {})["result"]

    assert out["ok"] is True and out["truncated"] is True
    assert len(out["data"]) == 100_000


# ---- approval, cancel and time limit ----

CONSEQUENTIAL = bridge_tool("pay_for_real", "pay", {"invoice_id": "{{invoice_id}}"}, consequential=True,
                            properties={"invoice_id": {"type": "string"}}, required=["invoice_id"])


def test_a_consequential_bridge_tool_asks_first_and_names_the_method(loader_page):
    page = open_with_bridge(loader_page, CONSEQUENTIAL)
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.accept()))

    out = call_tool(page, "pay_for_real", {"invoice_id": "INV-1"})

    assert len(dialogs) == 1
    assert "pay_for_real" in dialogs[0] and "bridge pay" in dialogs[0] and "INV-1" in dialogs[0]
    assert out["result"]["ok"] is True and len(calls(page)) == 1


def test_declining_the_dialog_never_calls_the_bridge(loader_page):
    page = open_with_bridge(loader_page, CONSEQUENTIAL)
    page.on("dialog", lambda dialog: dismiss(dialog))

    out = call_tool(page, "pay_for_real", {"invoice_id": "INV-1"})

    assert out["result"] == {"cancelled": True, "reason": "user declined"}
    assert calls(page) == []


def test_the_bridge_is_checked_before_the_person_is_asked(loader_page):
    """No point asking "allow?" for a call that cannot run."""
    page = loader_page(manifest(CONSEQUENTIAL))
    dialogs: list[str] = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.accept()))

    out = call_tool(page, "pay_for_real", {"invoice_id": "INV-1"})

    assert out["result"]["ok"] is False and dialogs == []


def test_a_call_cancelled_while_the_function_hangs_stops_waiting(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("stuck", "hang"))
    out = page.evaluate("""async () => {
      const controller = new AbortController();
      const started = window.__tools.stuck.execute({}, { signal: controller.signal });
      setTimeout(() => controller.abort(), 150);
      return JSON.parse((await started).content[0].text);
    }""")

    assert out == {"ok": False, "error": "cancelled"}


def test_the_function_gets_a_signal_it_can_watch(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("stuck", "hang"))
    page.evaluate("""() => {
      window.__controller = new AbortController();
      window.__started = window.__tools.stuck.execute({}, { signal: window.__controller.signal });
    }""")
    page.wait_for_function("window.__bridgeSignal !== undefined")

    assert page.evaluate("window.__bridgeSignal instanceof AbortSignal") is True
    assert page.evaluate("window.__bridgeSignal.aborted") is False
    page.evaluate("window.__controller.abort()")
    assert page.evaluate("window.__bridgeSignal.aborted") is True


def test_an_already_cancelled_call_never_reaches_the_bridge(loader_page):
    page = open_with_bridge(loader_page, PAY)
    out = page.evaluate("""async () => {
      const controller = new AbortController();
      controller.abort();
      const answer = await window.__tools.pay_invoice.execute({ invoice_id: "INV-1" }, { signal: controller.signal });
      return JSON.parse(answer.content[0].text);
    }""")

    assert out == {"ok": False, "error": "cancelled"} and calls(page) == []


def test_a_function_that_never_answers_times_out(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("stuck", "hang"), options={"fetchTimeoutMs": 500})

    assert call_tool(page, "stuck", {})["result"] == {"ok": False, "error": "timeout"}


def test_the_page_cannot_change_the_args_of_the_next_call(loader_page):
    """The args template is filled into new objects each time: a function that edits its args
    (even a nested array) cannot change what the manifest says for the next call."""
    tool = bridge_tool("pay_wallet", "mutate", {"wallet": "demo", "nested": {"a": [1, 2]}})
    page = open_with_bridge(loader_page, tool)
    page.evaluate("""() => {
      window.__toolBridge.mutate = (args) => {
        window.__bridgeCalls.push(JSON.parse(JSON.stringify(args)));
        args.wallet = "HACKED";
        args.nested.a.push(3);
      };
    }""")

    call_tool(page, "pay_wallet", {})
    call_tool(page, "pay_wallet", {})

    assert calls(page) == [{"wallet": "demo", "nested": {"a": [1, 2]}}] * 2


def test_a_null_optional_input_is_left_out_of_the_args(loader_page):
    """#580: the agent's null for an optional input is "not given", as in a request; a type that allows null keeps it."""
    tool = bridge_tool("note", "nothing", {"id": "{{id}}", "tag": "{{tag}}", "end": "{{end}}"},
                       properties={"id": {"type": "string"}, "tag": {"type": "string"}, "end": {"type": ["string", "null"]}},
                       required=["id"])
    page = open_with_bridge(loader_page, tool)

    assert call_tool(page, "note", {"id": "a", "tag": None, "end": None})["result"]["ok"] is True

    assert calls(page) == [{"method": "nothing", "args": {"id": "a", "end": None}, "viaBridge": True}]
