"""#618: the rules are a core plus sections; a unit call gets only the sections its unit needs."""
import copy

from fakes import ScriptedChatModel
from webmcp_forge_drafter.prompts import (API_RULES, AUTH_RULES, CORE_RULES, DOM_RULES, EDITOR_SECTION, FORM_RULES,
                                    OTHER_UNIT_FLOWS_SECTION, SECTIONS, SHOP_RULES, SYSTEM_PROMPT, UNIT_PROMPT,
                                    UNIT_SECTION, unit_prompt, unit_sections)
from webmcp_forge_drafter.repair import HINTS
from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.unit_flow import run_units_agent, unit_details
from webmcp_forge_schema.units import Unit, build_units
from test_unit_flow import script, unit_answers


def test_the_single_flow_and_a_call_without_sections_keep_every_rule():
    assert SYSTEM_PROMPT == CORE_RULES + API_RULES + FORM_RULES + DOM_RULES + SHOP_RULES + AUTH_RULES
    assert UNIT_PROMPT == SYSTEM_PROMPT + UNIT_SECTION
    assert unit_prompt({"scan": {}}).startswith(UNIT_PROMPT)


def _sections(kind, label, site_kinds=None, form_ids=(), action_ids=(), **details):
    unit = Unit(id="u1", kind=kind, label=label, form_ids=list(form_ids), action_ids=list(action_ids))
    return unit_sections(unit, {"unit": {"label": label}, **details}, site_kinds)


def test_the_kind_of_unit_picks_the_sections():
    assert _sections("request", "GET /api/rooms") == {"api"}
    assert _sections("js_only", "/api/x") == {"api"}
    assert _sections("action", "Show more") == {"api", "dom"}
    assert _sections("form", "f1 newsletter") == {"api", "forms", "dom"}
    assert _sections("flow", "fl1 search") == {"api", "forms", "dom", "editor"}


def test_what_a_request_unit_holds_adds_the_form_and_dom_rules():
    # the booking site's POST /api/message holds the contact form f1 (its limits are form rules)
    assert _sections("request", "POST /api/message", form_ids=["f1"]) == {"api", "forms", "dom"}
    assert _sections("request", "GET /api/x", action_ids=["a3"]) == {"api", "dom"}
    # silver's office list: the sales form's region field loads it
    offices = _sections("request", "GET /api/sales/offices", requests=[{"id": "r3", "triggered_by": "form:f10"}])
    assert offices == {"api", "forms", "dom"}
    assert _sections("request", "GET /api/x", requests=[{"id": "r1", "triggered_by": "action:a2"}]) == {"api", "dom"}
    assert _sections("request", "GET /api/x", requests=[{"id": "r1", "triggered_by": "page_load"}]) == {"api"}


def test_shop_and_log_in_words_add_their_sections_and_look_alike_words_do_not():
    assert "shop" in _sections("request", "GET /api/rooms", ["shop"])
    assert "shop" in _sections("form", "f2", forms=[{"name": "cc", "sensitive": True}])
    assert "shop" in _sections("request", "POST /cart/add.js")
    assert "shop" in _sections("request", "POST /api/addToCart") and "shop" in _sections("request", "POST /giftcard")
    assert "auth" in _sections("request", "GET /x", forms=[{"login_url": "/x"}])
    assert "auth" in _sections("form", "f3", forms=[{"type": "password"}])
    assert "auth" in _sections("js_only", "/api/signInUser") and "auth" in _sections("request", "POST /logon")
    assert "auth" in _sections("form", "f4 כניסה למערכת") and "shop" in _sections("form", "f5 מספר כרטיס אשראי")
    assert _sections("action", "display border-radius sorter") == {"api", "dom"}


def test_the_html_page_rule_is_an_api_rule_not_only_a_log_in_rule():
    assert "Never an api_call that reads a page (it gets only HTML)." in API_RULES
    assert "reads a page" not in AUTH_RULES


def test_a_request_unit_gets_the_core_and_the_api_rules_only():
    prompt = unit_prompt({"scan": {}}, {"api"})
    assert prompt.startswith(CORE_RULES + API_RULES + UNIT_SECTION)
    assert all(text not in prompt for text in (FORM_RULES, DOM_RULES, SHOP_RULES, AUTH_RULES, EDITOR_SECTION))
    assert len(prompt) < 0.7 * len(unit_prompt({"scan": {}}))


def test_on_a_map_with_flows_only_a_flow_unit_gets_the_editor_section():
    flows = {"scan": {}, "flows": [{"id": "fl1"}]}
    assert EDITOR_SECTION in unit_prompt(flows, {"api", "forms", "dom", "editor"})
    other = unit_prompt(flows, {"api"})
    assert EDITOR_SECTION not in other and OTHER_UNIT_FLOWS_SECTION in other
    assert EDITOR_SECTION in unit_prompt(flows)  # without sections: as before


def test_every_section_has_a_title_and_names_its_rules():
    for name, text in SECTIONS.items():
        assert text.startswith("\n## Rules for "), name
    assert "- CSRF:" in API_RULES and "- Form inputs" in FORM_RULES and "- dom_simulation steps:" in DOM_RULES
    assert "- Payments:" in SHOP_RULES and "go_to_login" in AUTH_RULES


def test_each_unit_call_of_the_unit_flow_gets_the_sections_of_its_unit(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    llm = ScriptedChatModel(responses=script(copy.deepcopy(answers)))
    run_units_agent(site_map, llm, model_name="m", parallel=1)
    units = build_units(site_map)
    index = SiteIndex(site_map)
    prompts = [c[0].content for c in llm.calls[1:1 + len(units)]]  # after the understand call, one per unit
    for unit, prompt in zip(units, prompts):
        wanted = unit_sections(unit, unit_details(unit, index), [])
        assert prompt.startswith(CORE_RULES + API_RULES), unit.id
        for name, text in SECTIONS.items():
            assert (text in prompt) == (name in wanted), (unit.id, name)
    # a request unit that holds the form that sends it (POST /api/message and the contact form) gets the form rules
    holder = next(u for u in units if u.kind == "request" and u.form_ids)
    assert FORM_RULES in prompts[units.index(holder)]
    assert any(FORM_RULES not in p for u, p in zip(units, prompts) if u.kind == "request")


def test_sources_and_fields_come_from_the_units_own_recorded_requests_and_forms():
    site_map = {"requests": [{"id": "r1", "triggered_by": "page_load"}, {"id": "r2", "triggered_by": "form:f9"},
                             {"id": "r3", "triggered_by": "step:s4"}],
                "forms": [{"id": "f2", "fields": [{"name": "cc_number", "type": "text", "sensitive": True},
                                                  {"name": "pw", "type": "password"}]}]}
    shown = {"unit": {"label": "GET /api/x"}, "requests": [{"id": "r1", "triggered_by": "page_load"}]}  # one per status
    two = Unit(id="u1", kind="request", label="GET /api/x", request_ids=["r1", "r2"])
    assert unit_sections(two, shown, [], site_map) == {"api", "forms", "dom"}
    assert unit_sections(two, shown, []) == {"api"}  # without the site map only the details are read
    # an explorer step sent it (the recorder writes step:sN): it may be a form's submit
    step = Unit(id="u2", kind="request", label="POST /api/message", request_ids=["r3"])
    assert unit_sections(step, {"unit": {"label": "POST /api/message"}}, [], site_map) == {"api", "forms", "dom"}
    # a capped form in the details hides its fields; the recorded form still shows them
    card = Unit(id="u3", kind="form", label="form f2", form_ids=["f2"])
    assert {"shop", "auth"} <= unit_sections(card, {"unit": {"label": "form f2"}, "forms": [{"partial_text": "..."}]},
                                             [], site_map)


def test_acronyms_are_split_before_the_word_search():
    assert "auth" in _sections("js_only", "/api/APIRegister")


def test_a_unit_that_is_not_a_flow_still_gets_the_flow_rules_that_hold_for_every_tool():
    other = unit_prompt({"scan": {}, "flows": [{"id": "fl1"}]}, {"api"})
    for words in ("at least as strict as the design", "stopped_at_payment", "stopped_before_send"):
        assert words in other


def test_the_api_rules_say_how_to_pick_output_fields():
    assert '"fields": {"show_id": "id"' in API_RULES and "output" in HINTS
