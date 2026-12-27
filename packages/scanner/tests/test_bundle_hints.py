"""#371: read the route table and the API address templates from the app's script. The shapes are
those of the Lakeside Angular build (minified names, a base in a variable, lazy chunks)."""
from __future__ import annotations

from webmcp_forge_scanner.capture import find_bundle_endpoints, find_bundle_routes, find_bundle_templates, find_url_config

CONFIG_CHUNK = 'var s={production:!0,apiUrl:"https://api2.example.com",maps:"https://maps.other.test/js"};export{s as a};'
API_CHUNK = (
    'import{a as s}from"./chunk-A1.js";var e=`${s.apiUrl}/api`,a={'
    'start:o=>`${e}/start/${o}`,locale:()=>`${e}/common/locale`,'
    'eventBoardSearch:o=>`${e}/EventBoard/${o}/search`,'
    'searchResults:(o,r)=>`${e}/lookup/${r}?Query=${o}`,'
    'translations:(t)=>`${this.prefix}${t}.json`};'
)
ROUTES_CHUNK = (
    'var r=[{path:"",component:Ht},{path:"events",children:[{path:":eventBoardName",loadComponent:()=>'
    'import("./chunk-X.js")}]},{path:":orgUnit/events",component:Q},{path:"**",redirectTo:"not-found"},'
    '...hi.map(n=>({path:`${n}/search`,loadChildren:()=>import("./chunk-Q.js")})),'
    '{d:"M10 10",path:"not a route"}];var l={path:"/assets/lotties/loader.json"},m={path:"assets/x/mascot.json"};'
)


def test_api_templates_on_a_base_variable_become_full_addresses_on_the_sister_host():
    config = find_url_config([CONFIG_CHUNK, API_CHUNK])
    got = find_bundle_templates(API_CHUNK, config)
    assert got == ["https://api2.example.com/api/EventBoard/{id}/search",
                   "https://api2.example.com/api/common/locale",
                   "https://api2.example.com/api/lookup/{id}?Query={id}",
                   "https://api2.example.com/api/start/{id}"]


def test_a_base_whose_host_is_unknown_gives_only_the_path():
    assert find_bundle_templates(API_CHUNK, {}) == ["/api/EventBoard/{id}/search", "/api/common/locale",
                                                    "/api/lookup/{id}?Query={id}", "/api/start/{id}"]


def test_a_base_that_is_a_plain_string():
    js = 'const B="/api/v2",x=()=>fetch(`${B}/orders/${id}`),y=`${B}`;let C="https://shop.test/api";g(`${C}/cart`)'
    assert find_bundle_templates(js, {}) == ["/api/v2/orders/{id}", "https://shop.test/api/cart"]


def test_a_variable_that_is_not_an_api_base_is_not_read():
    js = 'var p=`${s.assets}/img`,q="/static";f(`${p}/a.png`);g(`${q}/b`)'
    assert find_bundle_templates(js, {}) == []


def test_a_name_with_two_bases_or_a_file_address_is_not_read():
    """Codex review: names are not scoped, so `e` in two functions gives no guess."""
    js = ('function a(){var e="/api/v1";return `${e}/users`}function b(){var e="/api/v2";return `${e}/orders`}'
          'var k="/api/v3";function img(k){return `${k}/logo.png`}g(`${k}/items`)')
    assert find_bundle_templates(js, {}) == ["/api/v3/items"]


def test_a_config_name_with_two_hosts_gives_only_the_path():
    config = find_url_config([CONFIG_CHUNK, 'var t={apiUrl:"https://third-party.test"};'])
    assert config["apiUrl"] is None
    assert find_bundle_templates(API_CHUNK, config)[0] == "/api/EventBoard/{id}/search"


def test_the_reader_is_one_pass_over_a_big_script():
    import time
    js = 'var e="/api";' * 20_000 + "`${e}/x`" * 20_000 + "${" * 50_000
    start = time.monotonic()
    assert find_bundle_templates(js, {}) == ["/api/x"]
    find_bundle_routes(js)
    assert time.monotonic() - start < 2


def test_the_old_quoted_api_paths_are_still_found():
    assert find_bundle_endpoints('fetch("/api/orders");x=\'/api/v1/menu\'') == ["/api/orders", "/api/v1/menu"]


def test_routes_of_the_router_table():
    assert find_bundle_routes(ROUTES_CHUNK) == [":eventBoardName", ":orgUnit/events", ":param/search", "events"]


def test_the_crawler_keeps_hints_of_the_site_only():
    from types import SimpleNamespace

    from webmcp_forge_scanner.crawler import CrawlResult, _Crawler
    other = 'var k=`${c.mapsUrl}/api`,c={mapsUrl:"https://maps.other.test"};f(`${k}/tiles/${z}`)'
    same = 'var w="https://www.example.com/api";g(`${w}/menu`)'
    c = _Crawler.__new__(_Crawler)
    c.origin = ("https", "www.example.com")
    c.result = CrawlResult()
    c.recorder = SimpleNamespace(scripts=lambda: [("https://www.example.com/main.js", CONFIG_CHUNK + ROUTES_CHUNK),
                                                  ("https://www.example.com/chunk-1.js", API_CHUNK + other + same)])
    c.result.requests = [{"path_template": "/api/EventBoard/{id}/search"}]  # recorded on api2
    c.collect_bundle_endpoints()
    paths = [b["path"] for b in c.result.bundle_endpoints]
    hints = [b["path"] for b in c.result.bundle_templates]
    # matches a recorded route: it joins that route's agent unit; the others make no unit (#371)
    assert paths == ["https://api2.example.com/api/EventBoard/{id}/search"]
    assert "/api/menu" in hints                                              # the scan's own origin
    assert "https://api2.example.com/api/common/locale" in hints        # another host of the site
    assert not any("other.test" in p for p in paths + hints)                # another site
    assert [r["pattern"] for r in c.result.bundle_routes] == [":eventBoardName", ":orgUnit/events",
                                                              ":param/search", "events"]
    assert {r["source_url"] for r in c.result.bundle_routes} == {"https://www.example.com/main.js"}


def _crawler(scripts, recorded=()):
    from types import SimpleNamespace

    from webmcp_forge_scanner.crawler import CrawlResult, _Crawler
    c = _Crawler.__new__(_Crawler)
    c.origin = ("https", "www.example.com")
    c.result = CrawlResult(requests=[{"path_template": p} for p in recorded])
    c.recorder = SimpleNamespace(scripts=lambda: [(f"https://www.example.com/{n}.js", js) for n, js in scripts])
    c.collect_bundle_endpoints()
    return [b["path"] for b in c.result.bundle_endpoints], [b["path"] for b in c.result.bundle_templates]


def test_a_template_joins_bundle_endpoints_only_on_the_validator_s_own_equality():
    """Codex review round 2: `/api/orders/` and `/api/orders/12` are not the route /api/orders/{id}."""
    js = 'var b="/api";f(`${b}/orders/`);g(`${b}/orders/12`);h(`${b}/orders/${i}`)'
    endpoints, templates = _crawler([("a", js)], recorded=["/api/orders/{id}"])
    assert endpoints == ["/api/orders/{id}"] and sorted(templates) == ["/api/orders/", "/api/orders/12"]


def test_a_template_never_hides_a_quoted_path_of_a_later_script():
    for order in ([("a", 'var b="/api";f(`${b}/orders`)'), ("b", 'fetch("/api/orders")')],
                  [("b", 'fetch("/api/orders")'), ("a", 'var b="/api";f(`${b}/orders`)')]):
        endpoints, templates = _crawler(order)
        assert endpoints == ["/api/orders"] and templates == []


def test_slot_path_is_the_validator_s_norm():
    from webmcp_forge_drafter.validate import _norm

    from webmcp_forge_scanner.capture import slot_path
    for p in ("/api/orders/{id}", "/api/orders/", "/api/orders/12", "/api/lookup/{id}?Query={id}",
              "https://api2.example.com/api/EventBoard/{id}/search", "/p/{id}-{slug}.html",
              "/api/x/{{order_id}}", "/api/Show{id}", "/"):
        assert slot_path(p) == _norm(p, False), p
