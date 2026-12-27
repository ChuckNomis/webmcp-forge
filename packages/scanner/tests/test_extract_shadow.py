"""#690: the scanner records forms, field groups and buttons inside open shadow roots (web components).

An element inside a root gets a `css_selector` in the loader's `>>>` shape (#560): the host's selector, `>>>`, then
the element's selector inside the root. `/shadow` (fixtures/site/shadow.html) has one form in an open root, one in a
closed root, a root in a root, a group with no <form>, three hosts of one tag (two with no name), a host under
aria-hidden and two buttons outside any form.
"""
import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_scanner.crawler import CrawlOptions, crawl
from webmcp_forge_scanner.extract import IdAllocator, extract_page

pytestmark = pytest.mark.browser

# The loader's rule (#560), short: the first part in the document, each next part in the open shadow root of what the
# part before it found. The names of what it finds.
FIND = """(sel) => {
  const [first, ...inside] = sel.split(">>>");
  let found = [...document.querySelectorAll(first)];
  for (const part of inside) found = found.flatMap((h) => h.shadowRoot ? [...h.shadowRoot.querySelectorAll(part)] : []);
  return found.map((el) => el.getAttribute("name") || el.getAttribute("aria-label") || el.localName);
}"""


def _form(ex, name):
    [form] = [f for f in ex.forms if [x["name"] for x in f["fields"]] == [name]]
    return form


@pytest.fixture
def shadow(site, page):
    page.goto(site.url + "/shadow")
    page.wait_for_function("document.querySelector('search-bar').shadowRoot !== null")
    return page, extract_page(page, IdAllocator())


def test_a_form_in_an_open_root_is_recorded_with_selectors_that_go_into_the_root(shadow):
    page, ex = shadow
    form = _form(ex, "coupon")
    [field] = form["fields"]

    assert field["css_selector"] == 'promo-widget >>> [name="coupon"]'
    assert field["label"] == "Coupon"
    assert form["css_selector"] == 'promo-widget >>> form:has([name="coupon"])'
    assert form["submit_css_selector"] == 'promo-widget >>> form:has([name="coupon"]) button[type="submit"]'
    assert form["risk"] == "mutating" and form["native"] is True
    for sel, want in ((field["css_selector"], ["coupon"]), (form["css_selector"], ["form"]),
                      (form["submit_css_selector"], ["button"])):
        assert page.evaluate(FIND, sel) == want, sel
    # the crawler's own (Playwright) selectors find the same elements
    assert page.locator(form["selector"]).count() == 1 and page.locator(form["submit_selector"]).count() == 1
    assert page.locator(field["selector"]).count() == 1


def test_a_closed_root_stays_out_of_reach(shadow):
    _, ex = shadow
    assert not [f for f in ex.forms if any(x["name"] == "vip_code" for x in f["fields"])]
    assert not [a for a in ex.actions if a["text"] == "Unlock"]


def test_a_root_inside_a_root_gets_one_step_per_root_and_its_label(shadow):
    page, ex = shadow
    [field] = _form(ex, "deep")["fields"]

    assert field["css_selector"] == 'outer-box >>> inner-box >>> [name="deep"]'
    assert page.evaluate(FIND, field["css_selector"]) == ["deep"]
    assert field["label"] == "Deep"            # <label for="d"> in the same root


def test_a_group_with_no_form_in_a_root_is_recorded(shadow):
    page, ex = shadow
    group = _form(ex, "q")

    assert group["native"] is False
    assert group["fields"][0]["css_selector"] == 'search-bar >>> [name="q"]'
    assert group["css_selector"] == 'search-bar >>> div:has([name="q"])'
    assert page.evaluate(FIND, group["css_selector"]) == ["div"]


def test_a_host_that_no_selector_names_alone_gives_no_css_selector_but_the_crawler_still_finds_each(shadow):
    page, ex = shadow
    twins = [f for f in ex.forms if [x["name"] for x in f["fields"]] == ["twin"]]

    assert [f["fields"][0]["css_selector"] for f in twins] == [None, None, '#third >>> [name="twin"]']
    selectors = [f["fields"][0]["selector"] for f in twins]
    assert len(set(selectors)) == 3
    hosts = [page.locator(s).evaluate("(el) => el.getRootNode().host.id") for s in selectors]
    assert hosts == ["", "", "third"]


def test_a_field_in_a_host_under_aria_hidden_is_a_hidden_trap(shadow):
    _, ex = shadow
    [field] = _form(ex, "trap")["fields"]
    assert field["hidden"] is True


def test_buttons_in_a_root_are_actions_and_their_label_in_the_root_counts_for_the_risk(shadow):
    page, ex = shadow
    [share] = [a for a in ex.actions if a["css_selector"] == 'tool-bar >>> [aria-label="Share"]']
    [delete] = [a for a in ex.actions if a["text"] == "x"]

    assert delete["risk"] == "irreversible"     # "Delete account", from aria-labelledby inside the root ("x" alone: mutating)
    assert page.evaluate(FIND, share["css_selector"]) == ["Share"]


def test_the_site_map_with_shadow_selectors_is_valid(shadow):
    _, ex = shadow
    doc = {
        "kind": "webmcp-forge.site_map", "schema_version": "1",
        "scan": {"site_id": "fixture", "target_url": "http://127.0.0.1/", "started_at": "2026-12-01T00:00:00Z",
                 "finished_at": "2026-12-01T00:00:01Z", "scanner_version": "0.1.0",
                 "limits": {"max_pages": 1, "max_depth": 0, "max_actions_per_page": 50, "allow_mutations": False}},
        "pages": [ex.page], "forms": ex.forms, "actions": ex.actions, "requests": [], "bundle_endpoints": [],
        "not_explored": [],
    }
    assert validate_doc("site-map", doc) == []


def test_the_crawl_sends_the_form_in_a_root_and_records_its_request(site):
    r = crawl(site.url + "/shadow", CrawlOptions(allow_mutations=True, max_depth=0))
    [form] = [f for f in r.forms if [x["name"] for x in f["fields"]] == ["coupon"]]
    [coupon] = [q for q in r.requests if q["path_template"] == "/api/coupon"]

    assert form["submitted"] is True
    assert coupon["id"] in form["submit_request_ids"]
    assert [m for m, p, _ in site.hits if p == "/api/coupon"] == ["POST"]


DRAWER = """<x-drawer></x-drawer><script>
customElements.define("x-drawer", class extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" }).innerHTML = '<details><summary>More</summary><form><input name="note">'
      + '<input type="checkbox" name="topics" value="food"><input type="checkbox" name="topics" value="wine">'
      + ' <button type="submit">Save</button></form></details>';
  }
});
</script>"""


def test_a_drawer_and_a_checkbox_group_in_a_root_get_selectors_that_go_into_the_root(page):
    page.set_content(DRAWER)
    ex = extract_page(page, IdAllocator())
    [form] = ex.forms

    assert form["css_selector"] == 'x-drawer >>> form:has([name="note"])'
    assert form["opener_css_selector"] == 'x-drawer >>> details:has([name="note"]) > summary'
    assert form["checkbox_groups"] == [{"name": "topics", "css_selector": 'x-drawer >>> form:has([name="note"]) [name="topics"]',
                                        "values": ["food", "wine"]}]
    assert page.evaluate(FIND, form["opener_css_selector"]) == ["summary"]
    assert page.locator(form["opener_selector"]).count() == 1


def test_a_field_in_a_host_with_no_selector_never_takes_the_selector_of_a_field_outside(page):
    """The twins have no selector of their own, and the document has a field of the same name: a twin's field gets no
    css_selector, never `[name="twin"]`, which finds the field outside."""
    page.set_content('<twin-box></twin-box><twin-box></twin-box><form><input name="twin"> <button>Go</button></form>'
                     '<script>customElements.define("twin-box", class extends HTMLElement { constructor() { super();'
                     ' this.attachShadow({ mode: "open" }).innerHTML = \'<form><input name="twin"> <button>Send</button></form>\'; } });'
                     '</script>')
    ex = extract_page(page, IdAllocator())

    assert [f["fields"][0]["css_selector"] for f in ex.forms] == ['[name="twin"]', None, None]


def test_a_page_path_into_a_root_finds_only_its_own_element(page):
    """Codex review: two buttons with no name, one at the top of x-a's root and one in x-b's root inside it. Playwright's
    `>>` also looks into the nested root, so the page path alone finds both: each gets its place among them."""
    page.set_content('<x-a></x-a><script>'
                     'customElements.define("x-b", class extends HTMLElement { constructor() { super();'
                     ' this.attachShadow({ mode: "open" }).innerHTML = \'<button type="button"></button>\'; } });'
                     'customElements.define("x-a", class extends HTMLElement { constructor() { super();'
                     ' this.attachShadow({ mode: "open" }).innerHTML = \'<button type="button"></button><x-b></x-b>\'; } });'
                     '</script>')
    ex = extract_page(page, IdAllocator())
    selectors = [a["selector"] for a in ex.actions]

    assert len(selectors) == 2
    assert [page.locator(s).count() for s in selectors] == [1, 1]
    assert [page.locator(s).evaluate("(el) => el.getRootNode().host.localName") for s in selectors] == ["x-a", "x-b"]


def test_a_choice_in_a_root_gets_its_group_selector_inside_the_root(page):
    # Codex review: a region choice in a root and one of the same name and values outside; each field finds only its own
    page.set_content('<div id="out"><input type="radio" name="region" value="north" aria-label="North out">'
                     '<input type="radio" name="region" value="south" aria-label="South out"></div><region-box></region-box>')
    page.evaluate("""() => { const h = document.querySelector('region-box'); h.attachShadow({ mode: 'open' }).innerHTML =
      '<div><input type="radio" name="region" value="north" aria-label="North in"><input type="radio" name="region" value="south" aria-label="South in"></div>'; }""")
    ex = extract_page(page, IdAllocator())
    fields = [x for f in ex.forms for x in f["fields"] if x["name"] == "region"]
    assert sorted(x["css_selector"] for x in fields) == ['[name="region"]', 'region-box >>> [name="region"]'], fields
    for x in fields:
        assert len(page.evaluate(FIND, x["css_selector"])) == 2
