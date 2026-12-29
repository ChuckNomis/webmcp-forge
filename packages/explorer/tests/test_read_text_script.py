"""read_script.js (the reader the recorder runs in an isolated world) on tests/pages/job.html, a page shaped like a
jobs.example.com job page: it finds the element that holds the words and a selector for it that
does not depend on position, and proves the loader's extract would read those words."""
from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from webmcp_forge_explorer import read_script_path

pytestmark = pytest.mark.browser
PAGES = Path(__file__).parent / "pages"
READER = read_script_path().read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def job_site():
    handler = partial(SimpleHTTPRequestHandler, directory=str(PAGES))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def job_page(explorer_browser, job_site):
    context = explorer_browser.new_context()
    page = context.new_page()
    page.goto(job_site + "/job.html")
    yield page
    context.close()


def _read(page, starts, ends="", every=False):
    return page.evaluate(f"([s, e, a]) => ({READER})(s, e, a)", [starts, ends, every])


def _accepted(page, answer, *words):
    assert "refused" not in answer, answer
    assert page.query_selector_all(answer["css_selector"])
    for w in words:
        assert w in answer["text"]
    return answer["css_selector"]


def test_the_title_is_found_by_its_class_despite_a_hidden_copy(job_page):
    answer = _read(job_page, "קורס מעשי – תחזוקת")
    assert _accepted(job_page, answer, "תחזוקת מערכות מים") == "h3.ad_title"
    assert " | " not in answer["text"]  # the copy in the hidden dialog is not read


def test_a_block_by_its_first_and_last_words(job_page):
    answer = _read(job_page, "איזור", "מקצועות הגינון")
    assert _accepted(job_page, answer, "גוש דן", "מקצועות הגינון") == "div.ad_facts"


@pytest.mark.parametrize("ends", ["קורס מעשי – תחזוקת", "תחזוקת"])
def test_ends_with_that_repeats_the_end_of_starts_with_reads_that_block(job_page, ends):
    """A chain-store site run: starts_with and ends_with were the same title, or ends_with was the last words of
    starts_with; the reader looked for a second copy after it and refused. One block is meant."""
    answer = _read(job_page, "קורס מעשי – תחזוקת", ends)
    assert _accepted(job_page, answer, "תחזוקת מערכות מים") == "h3.ad_title"


def test_a_bare_paragraph_gets_a_stable_ancestor(job_page):
    answer = _read(job_page, "אוהבים לעבוד")
    assert _accepted(job_page, answer, "חובה!") == "div.desc p"


def test_a_heading_and_its_text_as_one_block(job_page):
    answer = _read(job_page, "תיאור המשרה", "חובה!")
    assert _accepted(job_page, answer, "תיאור המשרה", "חובה!") == "div.desc"


def test_an_id_with_digits_is_never_used(job_page):
    answer = _read(job_page, "Only here")
    assert "refused" in answer or "412" not in answer["css_selector"]
    if "refused" not in answer:
        assert _accepted(job_page, answer, "Only here") == "div.extra"  # a wrapper with the same text (rule 1)


def test_a_position_only_element_is_refused(job_page):
    assert "larger block" in _read(job_page, "Position only")["refused"]


def test_words_in_a_script_or_a_field_are_not_found(job_page):
    assert "not found" in _read(job_page, "secret words")["refused"]
    assert "not found" in _read(job_page, "typed words")["refused"]


def test_ends_after_the_loader_cut_is_refused(job_page):
    assert "2000" in _read(job_page, "Long start", "Long end")["refused"]


def test_ends_must_come_after_starts(job_page):
    assert "not found" in _read(job_page, "חובה!", "תיאור המשרה")["refused"]


def test_the_words_must_be_read_in_one_block(job_page):
    # Two copies of a block that is cut at 2000: START in the first copy and END at the start of
    # the second must not count (Codex review 2026-11-01).
    block = "END " + "START " + "w " * 1100 + "END"
    job_page.set_content(f'<div class="dup">{block}</div><div class="dup">{block}</div>')
    assert "2000" in _read(job_page, "START", "END")["refused"]


def test_the_loaders_total_cap_is_kept(job_page):
    text = "same text " + "y" * 1980
    job_page.set_content("".join(f'<p class="rep">{text}</p>' for _ in range(60)))
    answer = _read(job_page, "same text")
    assert answer["css_selector"] == "p.rep"
    assert len(answer["text"].split(" | ")) == 50   # the loader stops at 100000 characters


def test_a_very_big_page_is_refused(job_page):
    job_page.set_content("<div>" + "<span>x</span>" * 20001 + "<p class='t'>needle words</p></div>")
    assert "too big" in _read(job_page, "needle words")["refused"]


def test_the_paragraphs_of_one_block_share_a_selector(job_page):
    # Live run 5 (2026-11-01): a job whose description has two paragraphs got no `div.desc p`, so its
    # reads differed from the first job's. All matches inside the same block count as one block.
    job_page.set_content('<div class="desc"><h4>About</h4><p>first para words</p><p>second para</p></div>')
    answer = _read(job_page, "first para")
    assert answer["css_selector"] == "div.desc p" and answer["text"] == "first para words | second para"


def test_matches_in_two_blocks_are_not_one_block(job_page):
    job_page.set_content('<div class="box"><p>needle words</p></div><div class="box"><p>other text</p></div>')
    answer = _read(job_page, "needle words")
    assert answer.get("css_selector") != "div.box p"


def test_words_only_in_a_field_or_a_shown_script_are_not_found(job_page):
    job_page.set_content('<div class="facts"><select size="2"><option>needle words</option></select></div>'
                         '<div class="more"><style style="display:block">style words</style></div>')
    assert "not found" in _read(job_page, "needle words")["refused"]
    assert "not found" in _read(job_page, "style words")["refused"]


OFFERS = ('<div id="sales"><div class="photoB3_tile_container">'
          '<a href="/a" class="photoB3_tile noM big"><div class="image_back"></div>'
          '<div class="photoB3_tile_text"><div class="textA1">Kids license</div><div class="text3">we pay it</div></div></a>'
          '<a href="/b" class="photoB3_tile noM dayDeal"><div class="image_back"></div>'
          '<div class="photoB3_tile_text"><div class="textA1">Zero km</div><div class="text3">special prices</div></div></a>'
          '</div></div><a class="noM" href="/c">Elsewhere</a>')


def test_one_offer_of_a_list_says_it_has_alike_blocks(job_page):
    # a chain-store site, run b8 (2026-12-23): the reader gave a.big, the class of the first card only, and the tool read 1 of 2 offers
    job_page.set_content(OFFERS)
    answer = _read(job_page, "Kids license", "we pay it")
    assert "Zero km" not in answer["text"] and answer["alike"] == 2


def test_every_reads_all_the_alike_blocks(job_page):
    job_page.set_content(OFFERS)
    answer = _read(job_page, "Kids license", "we pay it", every=True)
    assert _accepted(job_page, answer, "Kids license", "Zero km", "special prices") == "a.photoB3_tile"
    assert answer["count"] == 2


def test_every_finds_the_rows_of_a_price_list(job_page):
    # a style class with one digit is kept (price_rowA1); the total row is read too
    job_page.set_content('<div class="prices"><div class="price_rowA1"><div>Price</div><div>77,900</div></div>'
                         '<div class="price_rowA1"><div>License fee</div><div>357</div></div>'
                         '<div class="price_rowA1 total"><div>Total</div><div>79,277</div></div></div>')
    answer = _read(job_page, "Price", "77,900", every=True)
    assert _accepted(job_page, answer, "77,900", "357", "79,277") == "div.price_rowA1"


def test_every_with_no_alike_block_is_refused(job_page):
    job_page.set_content('<div class="desc"><p class="one">only block</p></div>')
    assert "no blocks like this" in _read(job_page, "only block", every=True)["refused"]


def test_a_class_with_an_item_number_is_never_used(job_page):
    job_page.set_content('<ul><li class="item-5 card">first card</li><li class="item-6 card">second card</li></ul>')
    answer = _read(job_page, "first card", every=True)
    assert _accepted(job_page, answer, "first card", "second card") in ("li.card", "li")
    assert "item-" not in answer["css_selector"]


def test_a_class_with_one_digit_names_no_single_block(job_page):
    # Codex review: div.item1 would find nothing on the next item's page (item2); only a list's shared class may have a digit
    job_page.set_content('<div class="item1">First job description</div>')
    answer = _read(job_page, "First job description")
    assert "refused" in answer or "item1" not in answer["css_selector"]


def test_a_page_with_radios_outside_a_form_names_its_choices(explorer_browser, job_site):
    """The answer lists a filter of radios with no form (a region filter), so the agent can choose each option."""
    context = explorer_browser.new_context()
    page = context.new_page()
    page.goto(job_site + "/regions.html")
    answer = _read(page, "all")
    context.close()
    assert answer.get("choices") == [["All", "North", "South"]], answer


def test_a_page_with_no_loose_radios_names_no_choices(job_page):
    assert "choices" not in _read(job_page, "קורס מעשי – תחזוקת")


def test_choices_skip_hidden_radios_values_and_odd_names(explorer_browser, job_site):
    """Codex review: radios under aria-hidden or in a hidden box, a label that is only a value, and a group named
    constructor (an inherited key) never break or leak into a read."""
    context = explorer_browser.new_context()
    page = context.new_page()
    page.goto(job_site + "/regions.html")
    page.evaluate("""() => {
      document.body.insertAdjacentHTML('beforeend',
        '<div aria-hidden="true"><input type="radio" name="h1" aria-label="Secret A"><input type="radio" name="h1" aria-label="Secret B"></div>' +
        '<div style="display:none"><input type="radio" name="h2" aria-label="Gone A"><input type="radio" name="h2" aria-label="Gone B"></div>' +
        '<div><input type="radio" name="v" value="internal-1"><input type="radio" name="v" value="internal-2"></div>' +
        '<div><input type="radio" name="constructor" aria-label="C1"><input type="radio" name="constructor" aria-label="C2"></div>');
    }""")
    answer = _read(page, "all")
    context.close()
    assert answer.get("choices") == [["All", "North", "South"], ["C1", "C2"]], answer


def test_a_range_that_really_ends_with_the_repeated_words_wins(explorer_browser, job_site):
    """Codex review: a card 'Price USD ... 100 USD' read with ends_with USD stays the whole card."""
    context = explorer_browser.new_context()
    page = context.new_page()
    page.goto(job_site + "/regions.html")
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend',
      '<div class="card"><h2 class="title">Price USD</h2><p class="d">A fine laptop for town</p><p class="p">100 USD</p></div>')""")
    answer = _read(page, "Price USD", "USD")
    context.close()
    assert "refused" not in answer and "100 USD" in answer["text"], answer


def test_every_finds_a_list_item_four_levels_up(explorer_browser, job_site):
    """A chain-store site's branch list: li.branch-row > div > a > div.data holds the words; the li is four up."""
    context = explorer_browser.new_context()
    page = context.new_page()
    page.goto(job_site + "/regions.html")
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend', '<ul class="locs">' + ['Haifa', 'Eilat', 'Akko'].map(
      (c) => '<li class="loc"><div class="item"><a class="ld" href="#"><div class="data"><h2 class="title">Show ' + c +
             '</h2><div class="text">Street 5, ' + c + ' phone 03-1</div></div></a></div></li>').join('') + '</ul>')""")
    answer = _read(page, "Show Haifa", "phone 03-1", True)
    context.close()
    assert answer.get("count") == 3 and "Show Akko" in answer["text"], answer


def test_every_on_a_whole_list_reads_its_items(explorer_browser, job_site):
    """A chain-store site run: starts_with the first branch, ends_with the last one; the items are read, not refused."""
    context = explorer_browser.new_context()
    page = context.new_page()
    page.goto(job_site + "/regions.html")
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend', '<ul class="locs">' + ['Haifa', 'Eilat', 'Akko'].map(
      (c) => '<li class="loc"><b>Show ' + c + '</b> street</li>').join('') + '</ul>')""")
    answer = _read(page, "Show Haifa", "Show Akko street", True)
    context.close()
    assert answer.get("css_selector") == "li.loc" and answer.get("count") == 3, answer


def test_a_far_wrapper_with_hidden_text_is_not_a_list(explorer_browser, job_site):
    """Codex review: li > div > a > div.data with an opacity-0 span in the li: the loader would read that text."""
    context = explorer_browser.new_context()
    page = context.new_page()
    page.goto(job_site + "/regions.html")
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend', '<ul class="locs">' + ['Haifa', 'Eilat'].map(
      (c) => '<li class="loc"><div class="item"><a class="ld" href="#"><div class="data"><h2 class="title">Show ' + c +
             '</h2><div class="text">phone 03-1</div></div></a></div><span style="opacity:0">PRIVATE</span></li>').join('') + '</ul>')""")
    answer = _read(page, "Show Haifa", "phone 03-1", True)
    context.close()
    assert "PRIVATE" not in str(answer), answer


def test_a_whole_list_inside_repeated_panels_reads_its_own_items(explorer_browser, job_site):
    """Codex review: a marked ul inside one of two section.panel: its li items, not both panels."""
    context = explorer_browser.new_context()
    page = context.new_page()
    page.goto(job_site + "/regions.html")
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend', ['A', 'B'].map((p) =>
      '<section class="panel"><div class="w"><div class="v"><ul class="br">' + ['Haifa', 'Akko'].map(
        (c) => '<li class="it">' + p + ' ' + c + ' street</li>').join('') + '</ul></div></div><p>Account ' + p +
      '</p></section>').join(''))""")
    answer = _read(page, "A Haifa street", "A Akko street", True)
    context.close()
    assert "refused" in answer or ("Account" not in answer["text"] and "B Haifa" not in answer["text"]), answer


def test_a_list_split_into_sections_is_read_whole(job_page):
    """The model page of a chain-store site: each category has its own box of cards, and a filter hides some cards."""
    card = '<div class="card"><a><img alt="Model {0}"></a><div class="text_content"><div class="text"><a class="name">{0}</a></div></div></div>'
    job_page.set_content("".join(f'<div class="cat"><h2>{c}</h2><div class="box">{"".join(card.format(m) for m in ms)}</div></div>'
                                 for c, ms in (("Road", ("GB Classic", "Hornet")), ("Sport", ("Fireblade", "Racer")))))
    got = _read(job_page, "GB Classic", "GB Classic", True)
    assert (got["css_selector"], got["count"], got["text"]) == ("div.card", 4, "GB Classic | Hornet | Fireblade | Racer")
    # a card of the same class in another kind of box is not this list
    job_page.evaluate("() => document.body.insertAdjacentHTML('beforeend', '<div class=\"aside\"><div class=\"card\">An advert</div></div>')")
    got = _read(job_page, "GB Classic", "GB Classic", True)
    assert "An advert" not in got.get("text", "")
