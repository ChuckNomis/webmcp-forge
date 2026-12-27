"""A review note for each default job of the site's kind that no tool has (job_checklist.py, #428)."""

import json

from fakes import ScriptedChatModel, final
from webmcp_forge_drafter.cli import main as cli_main
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.job_checklist import checklist_notes, refresh_checklist_notes
from webmcp_forge_drafter.prompts import MERGE_PROMPT, UNDERSTAND_PROMPT, system_prompt, unit_prompt
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.checklist import SITE_KINDS, job_checklist
from test_unit_flow import script, unit_answers


def _tools(*names):
    return [{"name": n} for n in names]


def _missing(notes):
    return [n.split("no tool ")[1].split(" ")[0] for n in notes if "no tool " in n]


def test_the_checklist_has_every_kind_and_the_jobs_of_every_site_first():
    assert [j["tool"] for j in job_checklist([])] == ["search_site", "get_business_info", "get_policies"]
    assert {j["kind"] for j in job_checklist()} == {"all", *SITE_KINDS}
    shop = [j["tool"] for j in job_checklist(["shop"]) if j["kind"] == "shop"]
    assert "get_cart" in shop and "proceed_to_checkout" in shop and "place_order" not in shop


def test_a_shop_gets_a_note_for_each_job_with_no_tool_of_that_name(site_map):
    notes = checklist_notes(_tools("search_site", "get_cart", "view_basket"), ["shop"], site_map)
    assert _missing(notes) == ["get_business_info", "get_policies", "search_catalog", "get_product", "update_cart",
                               "proceed_to_checkout", "get_checkout", "update_checkout", "get_order_status"]
    assert notes[0] == ("code: checklist (all): no tool get_business_info (read the business details (name, address, "
                        "phone, hours)); make it when the site has this job, or give the tool that does the same "
                        "action this name (#428)")


def test_a_name_the_site_registers_gets_no_note(site_map):
    site_map["site_tools"] = [{"name": "get_cart"}, {"name": "update_cart"}]
    assert not {"get_cart", "update_cart"} & set(_missing(checklist_notes([], ["shop"], site_map)))


def test_the_owners_kinds_win_and_refresh_makes_the_notes_again(site_map):
    doc = {"manifest": {"tools": _tools("list_events")}, "review_notes": ["list_events: the model's own note"]}
    refresh_checklist_notes(doc, site_map, ["shop"])
    assert doc["site_kinds"] == ["shop"]
    assert doc["review_notes"][1] == ("code: site kinds: shop (the agent's guess; the owner can set site_kinds in "
                                      "the site record) (#428)")
    site_map["scan"]["site_kinds"] = ["content"]   # the CLI's --permission puts the owner's kinds here
    refresh_checklist_notes(doc, site_map, ["shop"])
    refresh_checklist_notes(doc, site_map, ["shop"])   # a second time adds nothing
    assert doc["site_kinds"] == ["content"]
    assert doc["review_notes"][:2] == ["list_events: the model's own note",
                                       "code: site kinds: content (from the site record) (#428)"]
    assert _missing(doc["review_notes"]) == ["search_site", "get_business_info", "get_policies", "get_page",
                                             "find_form"]


def test_refresh_keeps_a_persons_note_that_starts_the_same_way(site_map):
    own = "code: checklist (shop): get_product is behind a login; the reviewer decided to keep it out (#428)"
    doc = {"manifest": {"tools": []}, "review_notes": [own]}
    refresh_checklist_notes(doc, site_map, ["shop"])
    assert doc["review_notes"][0] == own and len(doc["review_notes"]) == 1 + 1 + 11


def test_bad_owner_kinds_in_an_explorer_copy_are_ignored(site_map):
    # scan.explorer.permission is a free object in the site-map schema (Codex review).
    for bad in (1, "shop", ["blog"]):
        site_map["scan"]["explorer"] = {"permission": {"site_kinds": bad}}
        doc = {"manifest": {"tools": []}, "review_notes": []}
        refresh_checklist_notes(doc, site_map, ["booking"])
        assert doc["site_kinds"] == ["booking"]
    site_map["scan"]["explorer"] = {"permission": {"site_kinds": ["content"]}}
    refresh_checklist_notes(doc, site_map, ["booking"])
    assert doc["site_kinds"] == ["content"]


def test_the_cli_reads_site_kinds_from_permission(tmp_path, site_map, example_result):
    sm = tmp_path / "site-map.json"
    sm.write_text(json.dumps(site_map), "utf-8")
    rec = tmp_path / "record.json"
    rec.write_text(json.dumps({"site": site_map["scan"]["target_url"], "approved_by": "Dana", "date": "2026-10-22",
                               "site_kinds": ["shop"]}), "utf-8")
    llm = ScriptedChatModel(responses=[final(example_result | {"site_kinds": ["booking"]})] * 2)
    code = cli_main([str(sm), "--model", "m", "--flow", "single", "--permission", str(rec), "--out", str(tmp_path / "o")],
                    llm_factory=lambda *a, **k: llm)
    doc = json.loads((tmp_path / "o" / site_map["scan"]["site_id"] / "scan-result.json").read_text("utf-8"))
    assert code == 0 and doc["site_kinds"] == ["shop"]
    assert "code: site kinds: shop (from the site record) (#428)" in doc["review_notes"]


def test_no_kind_checks_only_the_jobs_of_every_site(site_map):
    doc = {"manifest": {"tools": []}, "review_notes": []}
    refresh_checklist_notes(doc, site_map, None)
    assert doc["site_kinds"] == [] and doc["review_notes"][0].startswith("code: site kinds: none (")
    assert _missing(doc["review_notes"]) == ["search_site", "get_business_info", "get_policies"]


def test_the_single_flow_keeps_the_models_guess(site_map, example_result):
    llm = ScriptedChatModel(responses=[final(example_result | {"site_kinds": ["booking"]})])
    run = run_agent(site_map, llm, model_name="m")
    doc = run.result.model_dump(mode="json", exclude_none=True)
    assert doc["site_kinds"] == ["booking"] and validate_doc("scan-result", doc) == []
    missing = _missing(run.result.review_notes)
    assert "list_services" in missing and "create_booking" not in missing   # the example draft has create_booking


def test_the_unit_flow_takes_the_kinds_from_the_site_summary(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    responses = script(answers)
    responses[0].tool_calls[0]["args"]["site_kinds"] = ["booking"]   # the understand step's SiteSummary
    run = run_units_agent(site_map, ScriptedChatModel(responses=responses), model_name="m", parallel=1)
    assert run.result.site_kinds == ["booking"]
    assert "get_availability" in _missing(run.result.review_notes)


def test_the_prompts_name_the_checklist():
    names = [j["tool"] for j in job_checklist()]
    for prompt in (system_prompt({"scan": {}}), unit_prompt({"scan": {}}), MERGE_PROMPT):
        assert all(n in prompt for n in names)
    assert "site_kinds" in system_prompt({"scan": {}}) and "site_kinds" not in unit_prompt({"scan": {}})
    assert "site_kinds" in UNDERSTAND_PROMPT


def test_the_site_record_takes_site_kinds():
    record = {"site": "https://x.example", "approved_by": "A", "date": "2026-11-17"}
    assert validate_doc("site-record", record | {"site_kinds": ["shop", "content"]}) == []
    assert validate_doc("site-record", record | {"site_kinds": ["blog"]}) != []


def test_the_booking_checklist_has_the_order_up_to_payment():
    """#609: ticketshop (booking) had no tool to start a ticket order; the checklist now names that job."""
    from webmcp_forge_schema.checklist import job_checklist
    jobs = {j["tool"]: j["job"] for j in job_checklist(["booking"])}
    assert "stops before payment" in jobs["start_order"]


def test_the_rescan_prompt_asks_the_explorer_for_a_purchase_it_never_saw():
    from webmcp_forge_drafter.prompts import RESCAN_SECTION
    assert "only sold-out item pages" in RESCAN_SECTION and "consequential true" in RESCAN_SECTION
