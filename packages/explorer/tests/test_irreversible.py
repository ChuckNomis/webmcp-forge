"""Fast tests: what the seed marked irreversible is blocked by the guard (forms) or told to the
agent (buttons), and the gate tells the agent when a click was blocked."""
import pytest
from langchain_core.tools import StructuredTool

from scripted_model import run_async
from test_briefing import _state
from webmcp_forge_explorer.briefing import build_briefing
from webmcp_forge_explorer.guard import Guard
from webmcp_forge_explorer.irreversible import irreversible_buttons, irreversible_forms, matches
from webmcp_forge_explorer.mcp import guard_browser_tools

SEED = {
    "forms": [
        {"id": "f1", "method": "post", "action": "http://x.test/reserve", "risk": "irreversible"},
        {"id": "f2", "method": "get", "action": "http://x.test/reserve/availability",
         "risk": "irreversible"},
        {"id": "f3", "method": "post", "action": "http://x.test/contact", "risk": "mutating"},
        {"id": "f4", "method": "post", "action": "http://x.test/orders/123/cancel",
         "risk": "irreversible"},
        {"id": "f5", "method": "post", "action": "http://x.test/reserve", "risk": "irreversible"},
    ],
    "actions": [
        {"id": "a1", "text": "Order now", "risk": "irreversible"},
        {"id": "a2", "text": " order NOW ", "risk": "irreversible"},
        {"id": "a3", "text": "Menu", "risk": "safe"},
        {"id": "a4", "text": "", "risk": "irreversible"},
        {"id": "a5", "text": "Reserve", "risk": "irreversible"},
    ],
}


def test_forms_are_write_method_and_path_template_once_each():
    assert irreversible_forms(SEED) == (("POST", "/orders/{id}/cancel"), ("POST", "/reserve"))


def test_get_forms_are_not_blocked():
    assert ("GET", "/reserve/availability") not in irreversible_forms(SEED)


def test_no_seed_no_forms_no_buttons():
    assert irreversible_forms(None) == ()
    assert irreversible_buttons(None) == ()
    assert irreversible_forms({"forms": [{"risk": "irreversible"}]}) == ()   # no method/action


def test_buttons_are_texts_once_each_in_seed_order():
    assert irreversible_buttons(SEED) == ("Order now", "Reserve")


def test_buttons_are_capped():
    seed = {"actions": [{"text": f"Buy {i}", "risk": "irreversible"} for i in range(100)]}
    assert len(irreversible_buttons(seed, limit=40)) == 40


def test_matches_by_method_and_template():
    forms = irreversible_forms(SEED)
    assert matches(forms, "post", "http://x.test/reserve?x=1")
    assert matches(forms, "POST", "http://x.test/orders/987/cancel")
    assert not matches(forms, "GET", "http://x.test/reserve")
    assert not matches(forms, "POST", "http://x.test/contact")


def test_guard_blocks_a_tagged_form_and_does_not_count_it_as_a_write():
    guard = Guard("http://x.test", irreversible_forms=irreversible_forms(SEED))
    assert guard.decide("POST", "http://x.test/reserve", True) == "block_irreversible"
    assert guard.writes_seen == 0
    assert guard.blocked[-1]["reason"] == "block_irreversible"
    assert guard.stopped_by is None          # not a run stop: the agent goes on with other flows
    assert not Guard.is_stop(guard.blocked[-1])


def test_guard_lets_untagged_writes_and_reads_through():
    guard = Guard("http://x.test", irreversible_forms=irreversible_forms(SEED))
    assert guard.decide("POST", "http://x.test/contact", True) == "allow"
    assert guard.decide("GET", "http://x.test/reserve", True) == "allow"


def test_guard_without_seed_blocks_nothing_new():
    assert Guard("http://x.test").decide("POST", "http://x.test/reserve", True) == "allow"


class _BlockingGuard:
    """Stands in for the guard: the click 'sends' POST /reserve, which the guard blocks."""
    def __init__(self):
        self.blocked = []


def _click_tool(guard, block):
    async def run(**kwargs):
        if block:
            guard.blocked.append({"reason": "block_irreversible", "method": "POST",
                                  "url": "http://x.test/reserve?token=abc", "how": "request",
                                  "navigation": True, "trigger": None})
        return "clicked"
    schema = {"type": "object", "properties": {"uid": {}}}
    tool = StructuredTool.from_function(coroutine=run, name="click", description="Fake.",
                                        args_schema=schema, infer_schema=False)
    return guard_browser_tools([tool], same_site=lambda u: True, guard=guard)[0]


def test_gate_tells_the_agent_a_click_was_blocked():
    guard = _BlockingGuard()
    answer = run_async(_click_tool(guard, block=True).ainvoke({"uid": "1_2"}))
    assert answer.startswith("Refused: the browser did not send POST /reserve")
    assert "token" not in answer
    assert answer.endswith("clicked")


def test_gate_answer_unchanged_without_a_block():
    guard = _BlockingGuard()
    assert run_async(_click_tool(guard, block=False).ainvoke({"uid": "1_2"})) == "clicked"


def test_briefing_lists_buttons_not_to_press():
    text = build_briefing(_state(), _state()["tasks"][0], do_not_press=("Order now", "Reserve"))
    assert "Do not press" in text
    assert "- Order now" in text and "- Reserve" in text


def test_briefing_without_buttons_has_no_section():
    assert "Do not press" not in build_briefing(_state(), _state()["tasks"][0])


# -- after the Codex review ------------------------------------------------------------------

def test_relative_action_is_resolved_against_its_page():
    seed = {"pages": [{"id": "p1", "url": "https://x.test/booking/new"}],
            "forms": [{"page_id": "p1", "method": "post", "action": "reserve",
                       "risk": "irreversible"}]}
    forms = irreversible_forms(seed)
    assert matches(forms, "POST", "https://x.test/booking/reserve")
    assert not matches(forms, "POST", "https://x.test/reserve")


def test_trailing_slash_does_not_matter():
    forms = irreversible_forms(SEED)
    assert matches(forms, "POST", "http://x.test/reserve/")
    slash = irreversible_forms({"forms": [{"method": "post", "action": "http://x.test/book/",
                                           "risk": "irreversible"}]})
    assert matches(slash, "POST", "http://x.test/book")


def test_note_is_kept_when_the_tool_raises():
    guard = _BlockingGuard()

    async def run(**kwargs):
        guard.blocked.append({"reason": "block_irreversible", "method": "POST",
                              "url": "http://x.test/reserve", "how": "request",
                              "navigation": True, "trigger": None})
        raise RuntimeError("navigation aborted")
    tool = StructuredTool.from_function(coroutine=run, name="click", description="Fake.",
                                        args_schema={"type": "object", "properties": {"uid": {}}},
                                        infer_schema=False)
    wrapped = guard_browser_tools([tool], same_site=lambda u: True, guard=guard)[0]
    answer = run_async(wrapped.ainvoke({"uid": "1_2"}))
    assert answer.startswith("Refused: the browser did not send POST /reserve")
    assert "navigation aborted" in answer


def test_do_not_press_survives_a_long_goal_and_a_small_cap():
    state = _state()
    task = dict(state["tasks"][0], goal="x" * 5000)
    buttons = tuple(f"Button {i}" for i in range(40))
    text = build_briefing(state, task, max_chars=1200, do_not_press=buttons)
    assert len(text) <= 1200
    assert all(f"- {b}" in text for b in buttons)


def test_the_note_for_a_refused_checkout_write_names_the_checkout():
    from webmcp_forge_explorer.mcp import irreversible_note
    note = irreversible_note([{"reason": "block_irreversible", "method": "POST",
                               "url": "https://shop.test/checkouts/unstable/graphql?operationName=SubmitForCompletion"}])
    assert note == ("Refused: the browser did not send POST /checkouts/unstable/graphql: it is a write to a "
                    "checkout step (it may place an order). End this flow here and do not try it again.")


def test_the_note_for_a_never_send_path_names_the_operator_rule():
    from webmcp_forge_explorer.mcp import irreversible_note
    note = irreversible_note([{"reason": "block_irreversible", "cause": "never_send", "method": "POST",
                               "url": "https://shop.test/contact"}])
    assert note == ("Refused: the browser did not send POST /contact: the person running this scan "
                    "said never to send to this path (--never-send). End this flow here and do not "
                    "try it again.")


def test_the_note_for_mixed_causes_gives_each_reason_once():
    from webmcp_forge_explorer.mcp import irreversible_note
    note = irreversible_note([
        {"reason": "block_irreversible", "cause": "seed", "method": "POST", "url": "https://shop.test/reserve"},
        {"reason": "block_irreversible", "cause": "never_send", "method": "POST", "url": "https://shop.test/contact"},
        {"reason": "block_irreversible", "cause": "seed", "method": "POST", "url": "https://shop.test/reserve"}])
    assert note == ("Refused: the browser did not send POST /reserve, POST /contact: the earlier scan "
                    "marked this form irreversible (it books, orders, pays or deletes for real); the "
                    "person running this scan said never to send to this path (--never-send). End this "
                    "flow here and do not try it again.")


@pytest.mark.parametrize("path", ["/%72eserve", "//reserve", "/reserve;x", "/RESERVE", "/x/../reserve",
                                  "/%2572eserve", "/orders/987;v=1/cancel"])
def test_a_tagged_form_spelled_another_way_still_matches(path):
    forms = irreversible_forms(SEED)
    method_ok = matches(forms, "POST", "http://x.test" + path)
    assert method_ok


def test_a_tagged_action_written_another_way_matches_the_plain_path():
    forms = irreversible_forms({"forms": [{"method": "post", "action": "http://x.test//Book;jsessionid=1/",
                                           "risk": "irreversible"}]})
    assert matches(forms, "POST", "http://x.test/book")
    assert not matches(forms, "POST", "http://x.test/books")



def test_an_id_with_an_encoded_slash_still_matches_its_sibling():
    forms = irreversible_forms({"forms": [{"method": "post", "action": "http://x.test/orders/abc12345%2Fxyz/cancel",
                                           "risk": "irreversible"}]})
    assert matches(forms, "POST", "http://x.test/orders/def67890%2Fuvw/cancel")
    assert matches(forms, "POST", "http://x.test/orders/abc12345/xyz/cancel")   # the decoded reading
