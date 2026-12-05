"""A shop tool with another name than the common one gets a review note (shop_names.py, #421)."""

import copy

from fakes import ScriptedChatModel, call, final
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.prompts import MERGE_PROMPT, SYSTEM_PROMPT, UNIT_PROMPT
from webmcp_forge_drafter.shop_names import COMMON_NAMES, refresh_shop_notes, shop_name_notes
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_drafter.validate import CODE_NOTE
from test_unit_flow import script, unit_answers


def _tools(*names):
    return [{"name": n} for n in names]


def test_a_cart_tool_with_its_own_name_gets_a_note(site_map):
    notes = shop_name_notes(_tools("view_my_cart"), site_map)
    assert notes == [f"{CODE_NOTE}view_my_cart: a shop action (cart); if it does what get_cart or update_cart "
                     "does, use that name; keep view_my_cart when it does something else (#421)"]


def test_each_shop_word_names_its_common_names(site_map):
    notes = shop_name_notes(_tools("add_to_basket", "fill_checkout_form", "search_products", "browse_catalog"),
                            site_map)
    assert [n.split("; ")[1] for n in notes] == [
        "if it does what get_cart or update_cart does, use that name",
        "if it does what get_checkout or update_checkout does, use that name",
        "if it does what get_product or search_catalog does, use that name",
        "if it does what search_catalog does, use that name"]


def test_a_common_name_or_another_tool_gets_no_note(site_map):
    assert shop_name_notes(_tools(*COMMON_NAMES, "create_booking", "get_room_list", "cartography"), site_map) == []


def test_a_name_the_site_registers_is_never_suggested(site_map):
    # A Shopify store registers get_cart and get_checkout itself; the validator refuses a tool with that name.
    site_map["site_tools"] = [{"name": "get_cart"}, {"name": "get_checkout"}, {"name": "update_checkout"}]
    assert shop_name_notes(_tools("view_cart"), site_map)[0].split("; ")[1] == \
        "if it does what update_cart does, use that name"
    assert shop_name_notes(_tools("start_checkout"), site_map) == []


def test_an_explorer_map_with_shopify_traffic_gets_no_registered_name(site_map):
    # No site_tools (an explorer-only map), but a recorded /cart.js: site_tool_names falls back to Shopify's list.
    site_map.pop("site_tools", None)
    site_map["requests"][0]["url"] = "http://localhost:3003/cart.js"
    assert shop_name_notes(_tools("view_cart"), site_map)[0].split("; ")[1] == \
        "if it does what update_cart does, use that name"


def test_refresh_makes_the_notes_again_and_keeps_every_other_note(site_map):
    moved = "code: get_room (note about view_cart, merged into it): view_cart: a shop action (cart) of its own; keep it"
    doc = {"manifest": {"tools": _tools("view_my_cart")},
           "review_notes": ["view_my_cart: the model's own note", moved]}
    refresh_shop_notes(doc, site_map)
    refresh_shop_notes(doc, site_map)   # a second time adds nothing
    assert doc["review_notes"][:2] == ["view_my_cart: the model's own note", moved]
    assert len(doc["review_notes"]) == 3 and doc["review_notes"][2].startswith("code: view_my_cart: a shop action")
    doc["manifest"]["tools"] = _tools("add_product_to_cart_2")   # two words: four suggestions in one note
    refresh_shop_notes(doc, site_map)
    assert doc["review_notes"][2] == (
        "code: add_product_to_cart_2: a shop action (product, cart); if it does what get_product or search_catalog "
        "or get_cart or update_cart does, use that name; keep add_product_to_cart_2 when it does something else (#421)")
    doc["manifest"]["tools"] = _tools("get_cart")   # renamed: the old note goes, the moved model note stays
    refresh_shop_notes(doc, site_map)
    assert doc["review_notes"] == ["view_my_cart: the model's own note", moved]


def test_a_duplicate_that_code_drops_keeps_no_note(site_map, example_result):
    # #242's settle_leftovers drops view_cart (an exact duplicate of get_room) after the last repair round.
    get_room = next(t for t in example_result["manifest"]["tools"] if t["name"] == "get_room")
    example_result["manifest"]["tools"].append(copy.deepcopy(get_room) | {"name": "view_cart"})
    example_result["evidence"]["view_cart"] = copy.deepcopy(example_result["evidence"]["get_room"])
    llm = ScriptedChatModel(responses=[final(example_result), final(example_result)])
    run = run_agent(site_map, llm, model_name="m")
    assert "view_cart" not in [t.name for t in run.result.manifest.tools]
    assert not any("a shop action" in n for n in run.result.review_notes)


def test_the_unit_flow_notes_the_name_the_merge_gave(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    merge = call("MergeEdits", {"rename": [{"tool": "get_room", "new_name": "view_cart"}]})
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers, merge=merge)), model_name="m",
                          parallel=1)
    assert [n for n in run.result.review_notes if "a shop action" in n] == [
        "code: view_cart: a shop action (cart); if it does what get_cart or update_cart does, use that name; "
        "keep view_cart when it does something else (#421)"]


def test_the_prompt_names_the_common_names_for_both_flows():
    for prompt in (SYSTEM_PROMPT, UNIT_PROMPT):
        assert all(n in prompt for n in COMMON_NAMES)
        assert "Keep your own name when the action differs" in prompt
    assert all(n in MERGE_PROMPT for n in COMMON_NAMES)   # a merge rename keeps a common name
