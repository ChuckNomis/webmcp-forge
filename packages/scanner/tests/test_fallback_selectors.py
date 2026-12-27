"""#497: besides its css_selector, each control, form, submit and field gets up to 3 other plain-CSS selectors
that also find exactly that element on the page (never a position path, never :has-text)."""

import pytest

from webmcp_forge_scanner.extract import IdAllocator, extract_page

pytestmark = pytest.mark.browser

HTML = """
<form id="search-form" data-testid="search" method="get" action="/search">
  <input name="q" id="q" aria-label="Search" data-testid="q">
  <button type="submit" id="go" aria-label="Search now">Go</button>
</form>
<button data-testid="book" id="book-btn" aria-label="Book a table" title="Book">Book</button>
<button data-testid="twin" aria-label="Same">A</button><button aria-label="Same">B</button>
<button>Only words</button>
"""


def _same(page, selector, primary):
    return page.evaluate("([s, p]) => document.querySelectorAll(s).length === 1"
                         " && document.querySelector(s) === document.querySelector(p)", [selector, primary])


def test_each_element_gets_the_other_selectors_that_find_only_it(page):
    page.set_content(HTML)
    ex = extract_page(page, IdAllocator())
    book = next(a for a in ex.actions if a["text"] == "Book")
    assert book["css_selector"] == '[data-testid="book"]'
    assert book["fallback_css_selectors"] == ['[aria-label="Book a table"]', "#book-btn", 'button[title="Book"]']
    form = ex.forms[0]
    field = form["fields"][0]
    assert field["css_selector"] == '[data-testid="q"]'
    assert field["fallback_css_selectors"] == ['[name="q"]', '[aria-label="Search"]', "#q"]
    assert form["submit_fallback_css_selectors"] == ["#go"]
    assert "#search-form" in form["fallback_css_selectors"]
    for primary, fallbacks in [(book["css_selector"], book["fallback_css_selectors"]),
                               (field["css_selector"], field["fallback_css_selectors"]),
                               (form["css_selector"], form["fallback_css_selectors"]),
                               (form["submit_css_selector"], form["submit_fallback_css_selectors"])]:
        assert primary not in fallbacks
        assert all(_same(page, s, primary) for s in fallbacks), (primary, fallbacks)


def test_a_rung_that_finds_two_elements_or_only_words_is_never_a_fallback(page):
    page.set_content(HTML)
    ex = extract_page(page, IdAllocator())
    twin = next(a for a in ex.actions if a["text"] == "A")
    assert twin["css_selector"] == '[data-testid="twin"]'
    assert "fallback_css_selectors" not in twin            # [aria-label="Same"] finds two buttons
    words = next(a for a in ex.actions if a["text"] == "Only words")
    assert words["css_selector"] is None and "fallback_css_selectors" not in words
