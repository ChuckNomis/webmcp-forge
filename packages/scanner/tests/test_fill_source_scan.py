"""#670, in a browser: `fill_source` says which field set off a request and which lists its answer
filled; a submit's late answer is in `submit_request_ids`."""
from datetime import datetime, timezone

import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_scanner.crawler import CrawlOptions, crawl
from webmcp_forge_scanner.sitemap import build_site_map

pytestmark = pytest.mark.browser


def _of(r, path):
    return [q for q in r.requests if q["path_template"] == path]


def _url(r, end):
    return [q for q in r.requests if q["url"].endswith(end)]


@pytest.fixture(scope="module")
def filled(serve_site):
    with serve_site() as site:
        return crawl(site.url + "/fill-source", CrawlOptions(allow_mutations=True, max_depth=0))


def test_a_list_load_names_its_field_and_the_list_it_filled(filled):
    [offices] = _of(filled, "/api/fs/offices")
    assert offices["fill_source"] == {"field": "region", "filled": ["office"]}


def test_an_autosave_next_to_the_list_load_filled_nothing(filled):
    autosave, _ = _url(filled, "/api/fs/autosave?region=emea")
    assert autosave["fill_source"] == {"field": "region"}


def test_a_call_300_ms_after_typing_names_the_field_that_was_typed(filled):
    [suggest] = _url(filled, "/api/fs/suggest?q=sample-name")
    assert suggest["fill_source"] == {"field": "name"}


def test_a_list_that_answers_after_the_wait_for_the_last_field_is_still_filled(filled):
    [desks] = _url(filled, "/api/fs/desks")
    assert desks["fill_source"] == {"field": "zone", "filled": ["desk"]}


def test_a_later_field_never_gives_an_earlier_answer_its_list(filled):
    """Codex: the plan's autosave echoes "emea", and the next field (Gift) adds the option emea to Bonus."""
    _, echo = _url(filled, "/api/fs/autosave?region=emea")
    assert echo["fill_source"] == {"field": "plan"}


def test_an_answer_that_comes_after_the_next_field_proves_nothing(filled):
    [slow] = _url(filled, "/api/fs/desks?slow")
    assert slow["fill_source"] == {"field": "slow"}


def test_two_fields_that_load_the_same_list_are_both_kept_and_a_list_of_another_group_is_not_filled(filled):
    """The same GET with the same answer, from two fields of a form and from a group without a form: its own
    list (next to a hidden button) counts, the other group's list does not."""
    assert [q["fill_source"] for q in _of(filled, "/api/fs/airports")] == [
        {"field": "from", "filled": ["gate_a"]}, {"field": "to", "filled": ["gate_b"]},
        {"field": "pick", "filled": ["mine"]}]


def test_a_new_timer_is_waited_for_when_an_old_one_is_stopped(filled):
    [suggest] = _url(filled, "/api/fs/suggest?two")
    assert suggest["fill_source"] == {"field": "two"}


def test_a_timer_that_sets_the_next_timer_is_waited_for(filled):
    [suggest] = _url(filled, "/api/fs/suggest?three")
    assert suggest["fill_source"] == {"field": "three"}


def test_a_page_load_and_a_submit_have_no_fill_source(filled):
    [hello], [post] = _of(filled, "/api/fs/hello"), _of(filled, "/api/contact")
    assert "fill_source" not in hello and "fill_source" not in post
    form = filled.forms[0]
    assert form["submit_request_ids"] == [post["id"]]


def test_the_site_map_is_valid(filled):
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    doc = build_site_map(filled, site_id="s", target_url="http://x", opts=CrawlOptions(), started_at=t, finished_at=t)
    assert validate_doc("site-map", doc) == []


def test_trying_the_other_options_names_the_field_too(site):
    r = crawl(site.url + "/fill-source", CrawlOptions(fill_dependent=True, max_depth=0))
    offices = _url(r, "/api/fs/offices?region=apac")
    assert offices and all(q["fill_source"] == {"field": "region", "filled": ["office"]} for q in offices)
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_a_submit_answer_after_the_settle_is_the_submits(site):
    r = crawl(site.url + "/late-submit", CrawlOptions(allow_mutations=True, max_depth=0, settle_timeout_ms=600))
    late, following, _ = r.forms
    [slow], [note] = _of(r, "/api/fs/late"), _of(r, "/api/note2")
    assert slow["triggered_by"] == f"form:{late['id']}"
    assert late["submit_request_ids"] == [slow["id"]]
    assert following["submit_request_ids"] == [note["id"]]
