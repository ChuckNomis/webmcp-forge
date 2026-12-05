"""read_script.js (the reader the recorder runs in an isolated world) on tests/pages/job.html, a page shaped like a
jobsboard.co.il job page: it finds the element that holds the words and a selector for it that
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


def _read(page, starts, ends=""):
    return page.evaluate(f"([s, e]) => ({READER})(s, e)", [starts, ends])


def _accepted(page, answer, *words):
    assert "refused" not in answer, answer
    assert page.query_selector_all(answer["css_selector"])
    for w in words:
        assert w in answer["text"]
    return answer["css_selector"]


def test_the_title_is_found_by_its_class_despite_a_hidden_copy(job_page):
    answer = _read(job_page, "הכשרה מקצועית – תחזוקת")
    assert _accepted(job_page, answer, "תחזוקת מערכות רכב") == "h3.job_title"
    assert " | " not in answer["text"]  # the copy in the hidden dialog is not read


def test_a_block_by_its_first_and_last_words(job_page):
    answer = _read(job_page, "איזור", "מקצועות הרכב")
    assert _accepted(job_page, answer, "גוש דן", "מקצועות הרכב") == "div.job_cfields_desk"


def test_a_bare_paragraph_gets_a_stable_ancestor(job_page):
    answer = _read(job_page, "רוצה להשתלב")
    assert _accepted(job_page, answer, "חובה!") == "div.desc p"


def test_a_heading_and_its_text_as_one_block(job_page):
    answer = _read(job_page, "תיאור המשרה", "חובה!")
    assert _accepted(job_page, answer, "תיאור המשרה", "חובה!") == "div.desc"


def test_an_id_with_digits_is_never_used(job_page):
    answer = _read(job_page, "Only here")
    assert "refused" in answer or "536" not in answer["css_selector"]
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
