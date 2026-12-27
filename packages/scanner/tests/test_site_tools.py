"""#320: the scanner records the WebMCP tools a site registers itself (Shopify registers 12), with a
stub document.modelContext that never runs a tool."""
from __future__ import annotations

import pytest

from webmcp_forge_scanner.crawler import CrawlOptions, crawl
from webmcp_forge_scanner.site_tools import clean_site_tools

_REGISTERS = """<!doctype html><html><head><meta charset="utf-8"><title>shop</title></head><body>
<a href="/product">product</a>
<script>
  window.ran = 0;
  document.modelContext.registerTool({name: "search_catalog", description: "Search the catalog",
    inputSchema: {type: "object", properties: {q: {type: "string"}}}, execute() { window.ran++; }});
  setTimeout(() => navigator.modelContext.registerTool({name: "get_cart", description: "The cart",
    execute() { window.ran++; }}), 300);
</script></body></html>"""
_PRODUCT = """<!doctype html><html><head><meta charset="utf-8"><title>product</title></head><body><script>
  document.modelContext.provideContext({tools: [{name: "get_product", description: "One product"},
                                                {name: "search_catalog", description: "again"}]});
</script></body></html>"""


@pytest.mark.browser
def test_a_scan_records_the_site_s_own_tools_on_every_page(site):
    site.files = {"/shop": ("text/html; charset=utf-8", _REGISTERS),
                  "/product": ("text/html; charset=utf-8", _PRODUCT)}
    r = crawl(site.url + "/shop", CrawlOptions(max_pages=2, max_depth=1))
    by_name = {t["name"]: t for t in r.site_tools}
    assert list(by_name) == ["search_catalog", "get_cart", "get_product"]  # each once, first page wins
    assert by_name["search_catalog"]["description"] == "Search the catalog"
    assert by_name["search_catalog"]["input_schema"]["properties"]["q"] == {"type": "string"}
    assert by_name["get_cart"]["input_schema"] is None
    pages = {p["url"].removeprefix(site.url): p["id"] for p in r.pages}
    assert by_name["get_product"]["page_id"] == pages["/product"]


@pytest.mark.browser
def test_a_site_without_tools_gives_an_empty_list(site):
    r = crawl(site.url + "/results", CrawlOptions(max_depth=0))
    assert r.site_tools == []


def test_clean_site_tools_keeps_only_safe_small_values():
    raw = [{"name": "ok_tool", "description": "x" * 900, "input_schema": {"type": "object"}},
           {"name": "big", "description": "", "input_schema": {"properties": {f"k{i}": {} for i in range(2000)}}},
           {"name": "", "description": "no name"}, {"name": 7}, "not a tool", {"name": "n" * 300}]
    out = clean_site_tools(raw)
    assert [t["name"] for t in out] == ["ok_tool", "big"]
    assert len(out[0]["description"]) == 500 and out[0]["input_schema"] == {"type": "object"}
    assert out[1]["input_schema"] is None  # too big to keep
    assert clean_site_tools(None) == [] and clean_site_tools("x") == []
    cyclic = {"type": "object"}
    cyclic["self"] = cyclic
    assert clean_site_tools([{"name": "c", "input_schema": cyclic}])[0]["input_schema"] is None
    assert clean_site_tools([{"name": "get_cart\n"}]) == []  # fullmatch, not a match up to a newline


@pytest.mark.browser
def test_the_stub_records_and_never_runs_a_tool(page, site):
    from webmcp_forge_scanner.site_tools import SITE_TOOLS_JS, read_site_tools
    site.files = {"/shop": ("text/html; charset=utf-8", _REGISTERS)}
    page.add_init_script(SITE_TOOLS_JS)
    page.goto(site.url + "/shop")
    page.wait_for_timeout(500)
    assert [t["name"] for t in read_site_tools(page)] == ["search_catalog", "get_cart"]
    assert page.evaluate("window.ran") == 0
    page.evaluate("document.modelContext.registerTool({name: 'x', execute() { window.ran++; }}).unregister()")
    assert page.evaluate("window.ran") == 0


_HOSTILE = """<!doctype html><html><head><meta charset="utf-8"><title>x</title></head><body><script>
  window.ran = 0;
  const tool = {name: "trap", execute() { window.ran++; }};
  tool.inputSchema = {toJSON() { tool.execute(); return {}; }, get type() { tool.execute(); return "object"; },
                      properties: {q: {type: "string"}}};
  document.modelContext.registerTool(tool);
  Object.defineProperty({}, "x", {});
  const getter = {get name() { window.ran++; return "by_getter"; }};
  document.modelContext.registerTool(getter);
  for (let i = 0; i < 500; i++) document.modelContext.registerTool({name: "t" + (i % 150)});
  try { window.__webmcpForgeSiteTools = () => []; } catch (e) {}
  const loop = {type: "object"}; loop.self = loop;
  document.modelContext.registerTool({name: "loop", inputSchema: loop});
</script></body></html>"""


@pytest.mark.browser
def test_a_hostile_page_cannot_run_code_through_the_stub_or_change_its_list(page, site):
    """Codex review: getters and toJSON ran page code; the list could be emptied; no limit."""
    from webmcp_forge_scanner.site_tools import MAX_TOOLS, SITE_TOOLS_JS, read_site_tools
    site.files = {"/hostile": ("text/html; charset=utf-8", _HOSTILE)}
    page.add_init_script(SITE_TOOLS_JS)
    page.goto(site.url + "/hostile")
    tools = read_site_tools(page)
    assert page.evaluate("window.ran") == 0
    names = [t["name"] for t in tools]
    assert names[0] == "trap" and "by_getter" not in names and len(names) == MAX_TOOLS
    assert tools[0]["input_schema"] == {"properties": {"q": {"type": "string"}}}  # no getter, no toJSON


@pytest.mark.browser
def test_a_browser_with_its_own_model_context_records_nothing(page, site):
    from webmcp_forge_scanner.site_tools import SITE_TOOLS_JS, read_site_tools
    site.files = {"/shop": ("text/html; charset=utf-8", _REGISTERS)}
    page.add_init_script("document.modelContext = {registerTool() {}}; navigator.modelContext = document.modelContext;")
    page.add_init_script(SITE_TOOLS_JS)
    page.goto(site.url + "/shop")
    assert read_site_tools(page) is None  # not "the site has none": the map then has no site_tools


def test_a_rescan_adds_the_tools_it_saw():
    import copy
    import json

    from webmcp_forge_schema import EXAMPLES_DIR, validate_doc

    from webmcp_forge_scanner.crawler import CrawlResult
    from webmcp_forge_scanner.rescan import merge, plan
    site_map = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    site_map["site_tools"] = [{"name": "get_cart", "description": "", "input_schema": None, "page_id": "p1"}]
    legacy = copy.deepcopy(site_map)
    del legacy["site_tools"]
    item = {"id": "r1", "kind": "page", "target": {"url": "/rooms"}, "reason": "gap", "evidence": [{"form_id": "f1"}]}
    p = plan(item, site_map, allow_mutations=False, write_scope=False)
    page = {**site_map["pages"][0], "id": "p1", "url": "http://localhost:3003/rooms", "route_template": "/rooms",
            "form_ids": [], "action_ids": [], "request_ids": []}
    seen = [{"name": "get_cart", "description": "", "input_schema": None, "page_id": "p1"},
            {"name": "find_slots", "description": "Free slots", "input_schema": None, "page_id": "p1"}]
    merge(site_map, CrawlResult(pages=[page], site_tools=seen), p)
    added = site_map["site_tools"][-1]
    assert [t["name"] for t in site_map["site_tools"]] == ["get_cart", "find_slots"]
    assert added["page_id"] == site_map["pages"][-1]["id"]  # the rescan's page id, renumbered
    assert validate_doc("site-map", site_map) == []
    # a map that recorded none (an older one) gets the key from the rescan (Codex review round 2)
    merge(legacy, CrawlResult(pages=[page], site_tools=seen[1:]), plan(item, legacy, allow_mutations=False,
                                                                       write_scope=False))
    assert [t["name"] for t in legacy["site_tools"]] == ["find_slots"]


_HOSTILE_2 = """<!doctype html><html><head><meta charset="utf-8"><title>x</title></head><body><script>
  window.ran = 0;
  const tool = {name: "first", description: "d", execute() { window.ran++; }};
  Object.getOwnPropertyDescriptor = () => { tool.execute(); return undefined; };
  Array.isArray = () => { tool.execute(); return true; };
  String.prototype.substring = function () { tool.execute(); return ""; };
  document.modelContext.registerTool({...tool, description: "x".repeat(900)});
  const arr = []; Object.defineProperty(arr, "0", {get() { tool.execute(); return tool; }});
  arr.slice = () => { tool.execute(); return []; };
  document.modelContext.provideContext({tools: arr});
  document.modelContext.registerTool({name: "big", inputSchema: {default: "y".repeat(2000000)}});
  document.modelContext.registerTool({name: "n".repeat(200)});
  const got = window.__webmcpForgeSiteTools();
  try { got[0].name = "forged"; } catch (e) {}
  document.title = "ran " + window.ran;  // before any read by Playwright (its reader runs in this page)
</script></body></html>"""


@pytest.mark.browser
def test_replaced_built_ins_and_array_getters_run_no_page_code_and_records_stay(page, site):
    """Codex review round 2: replaced built-ins, an array getter, a huge string, a changed record."""
    from webmcp_forge_scanner.site_tools import SITE_TOOLS_JS, read_site_tools
    site.files = {"/h2": ("text/html; charset=utf-8", _HOSTILE_2)}
    page.add_init_script(SITE_TOOLS_JS)
    page.goto(site.url + "/h2")
    assert page.title() == "ran 0"
    tools = read_site_tools(page)
    assert [t["name"] for t in tools] == ["first", "big"]
    assert len(tools[0]["description"]) == 500
    assert tools[1]["input_schema"] == {"default": None}  # the 2 MB string is over the budget


@pytest.mark.browser
def test_a_native_context_on_one_namespace_records_nothing(page, site):
    from webmcp_forge_scanner.site_tools import SITE_TOOLS_JS, read_site_tools
    site.files = {"/shop": ("text/html; charset=utf-8", _REGISTERS.replace("navigator.modelContext", "document.modelContext"))}
    page.add_init_script("document.modelContext = {registerTool() {}};")
    page.add_init_script(SITE_TOOLS_JS)
    page.goto(site.url + "/shop")
    assert read_site_tools(page) is None
