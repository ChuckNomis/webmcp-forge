"""#495: a <form> the site owner already made a WebMCP tool (toolname) is the site's own tool: the
drafter makes no tool for it, and never reuses its name (#170)."""
import json

from webmcp_forge_drafter.site_index import SiteIndex, site_tool_names
from webmcp_forge_drafter.tools import make_tools
from webmcp_forge_drafter.validate import validate_scan_result


def _own_contact_form(site_map):
    form = next(f for f in site_map["forms"] if f["id"] == "f1")
    form.update(native=True, toolname="contact_us", tooldescription="Send the hotel a message")
    return site_map


def test_a_form_toolname_is_a_name_the_site_registers(site_map):
    site_map.pop("site_tools", None)
    assert site_tool_names(_own_contact_form(site_map)) == ["contact_us"]
    site_map["site_tools"] = [{"name": "get_cart", "description": "", "input_schema": None, "page_id": "p1"}]
    assert site_tool_names(site_map) == ["get_cart", "contact_us"]


def test_the_model_sees_the_owner_s_form_tool(site_map):
    tools = {t.name: t for t in make_tools(SiteIndex(_own_contact_form(site_map)))}
    ov = json.loads(tools["get_site_overview"].invoke({}))
    assert "contact_us" in ov["site_registered_tools"]
    assert ov["site_tool_descriptions"]["contact_us"] == "Send the hotel a message"
    rows = tools["list_forms"].invoke({})
    row = next(r for r in json.loads(rows) if r["id"] == "f1")
    assert row["toolname"] == "contact_us"


def test_a_tool_on_the_owner_s_form_is_refused(example_result, site_map):
    errors = validate_scan_result(example_result, _own_contact_form(site_map))
    assert ("send_contact_message: form f1 is the site's own WebMCP tool contact_us (its toolname); make no "
            "tool for it, put the job in skipped") in errors


def test_the_owner_s_name_is_never_reused(example_result, site_map):
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "search_rooms")
    tool["name"] = "contact_us"
    example_result["evidence"]["contact_us"] = example_result["evidence"].pop("search_rooms")
    errors = validate_scan_result(example_result, _own_contact_form(site_map))
    assert any(e.startswith("contact_us: the site already registers a tool named contact_us") for e in errors)


def test_a_toolname_without_a_description_is_not_a_browser_tool(site_map):
    """Chrome registers a declarative form only with both toolname and tooldescription."""
    site_map.pop("site_tools", None)
    next(f for f in site_map["forms"] if f["id"] == "f1").update(native=True, toolname="contact_us")
    assert site_tool_names(site_map) == []


def test_a_declarative_tool_on_the_owner_s_form_is_refused_without_citing_it(example_result, site_map):
    _own_contact_form(site_map)
    form = next(f for f in site_map["forms"] if f["id"] == "f1")
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "send_contact_message")
    tool["action"] = {"type": "declarative_form", "form_selector": form["css_selector"], "fields": {}}
    example_result["evidence"]["send_contact_message"]["form_ids"] = []
    assert any(e.startswith("send_contact_message: form f1 is the site's own WebMCP tool contact_us")
               for e in validate_scan_result(example_result, site_map))


def test_an_owned_form_is_not_grouped_with_a_plain_copy(site_map):
    import copy
    plain = next(f for f in site_map["forms"] if f["id"] == "f1")
    plain["native"] = True  # so only the toolname tells the two apart
    owned = {**copy.deepcopy(plain), "id": "f99", "native": True, "toolname": "contact_us", "tooldescription": "Send a message"}
    site_map["forms"].append(owned)
    rows = json.loads({t.name: t for t in make_tools(SiteIndex(site_map))}["list_forms"].invoke({}))
    assert {r["id"] for r in rows} >= {"f1", "f99"}


def test_every_owned_form_the_selector_reaches_is_checked(example_result, site_map):
    """Codex round 2: a plain form and an owned form share one selector on two pages the tool is offered on."""
    import copy
    plain = next(f for f in site_map["forms"] if f["id"] == "f1")
    plain["native"] = True
    page = {**copy.deepcopy(next(p for p in site_map["pages"] if p["id"] == plain["page_id"])),
            "id": "p99", "url": "http://localhost:3003/reservation/7", "route_template": "/reservation/{id}"}
    site_map["pages"].append(page)
    site_map["forms"].append({**copy.deepcopy(plain), "id": "f99", "page_id": "p99",
                              "toolname": "contact_us", "tooldescription": "Send a message"})
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "send_contact_message")
    tool["action"] = {"type": "declarative_form", "form_selector": plain["css_selector"], "fields": {}}
    tool["available_on"] = ["/", "/reservation/{id}"]
    example_result["evidence"]["send_contact_message"]["form_ids"] = []
    assert any(e.startswith("send_contact_message: form f99 is the site's own WebMCP tool contact_us")
               for e in validate_scan_result(example_result, site_map))
