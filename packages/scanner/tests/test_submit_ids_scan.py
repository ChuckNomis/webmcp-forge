"""`submit_request_ids`: the scanner writes down which requests were a form's real submit, so the
requests its fields set off (a list the page fills, a suggestion while typing) are told apart."""
import json
from urllib.parse import urlsplit

import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_scanner.crawler import CrawlOptions, crawl

pytestmark = pytest.mark.browser


def _form(r, html_id):
    [form] = [f for f in r.forms if f["selector"] == f"#{html_id}" or f.get("css_selector") == f"#{html_id}"]
    return form


def _ids(r, method, path):
    return [q["id"] for q in r.requests if q["method"] == method and q["path_template"] == path]


@pytest.fixture(scope="module")
def submit_ids(serve_site):
    with serve_site() as site:
        return site, crawl(site.url + "/submit-ids", CrawlOptions(allow_mutations=True, max_depth=0))


def test_a_js_forms_submit_is_only_what_the_click_sent(submit_ids):
    """Picking a region (GET /api/offices) and the debounced suggestion while typing (GET
    /api/suggest) are triggered by the form too, but they are not its submit."""
    site, r = submit_ids
    lead = _form(r, "lead")
    assert lead["submitted"] is True
    [post] = _ids(r, "POST", "/api/contact")
    [count] = _ids(r, "GET", "/api/contact-count")
    assert lead["submit_request_ids"] == [post, count]
    trigger = f"form:{lead['id']}"
    helpers = [q for q in r.requests if q["path_template"] in ("/api/offices", "/api/suggest")
               and q["triggered_by"] == trigger]
    # both helpers were really recorded, with the same trigger as before
    assert {q["path_template"] for q in helpers} == {"/api/offices", "/api/suggest"}
    assert not {q["id"] for q in helpers} & set(lead["submit_request_ids"])
    assert ("GET", "/api/suggest?q=sample-name") in [(m, p) for m, p, _ in site.hits]


def test_a_native_submit_is_a_page_load_so_its_list_is_empty(submit_ids):
    """The search form's submit loads /submit-ids-done (a document, not a recorded request); the
    reads of that new page and the suggestion while typing are not its submit."""
    site, r = submit_ids
    find = _form(r, "find")
    assert find["submitted"] is True and find["submit_request_ids"] == []
    trigger = f"form:{find['id']}"
    assert any(q["path_template"] == "/api/suggest" and q["triggered_by"] == trigger for q in r.requests)
    assert any(urlsplit(p).path == "/submit-ids-done" for _, p, _ in site.hits)
    assert any(q["path_template"] == "/api/products" and q["triggered_by"] == trigger for q in r.requests)


def test_a_suggestion_450_ms_after_typing_is_not_the_submit(submit_ids):
    """Longer than the settle's 300 ms grace: the scanner waits for a quiet spell before the click."""
    site, r = submit_ids
    slow = _form(r, "slow")
    [note] = _ids(r, "POST", "/api/note")
    assert slow["submitted"] is True and slow["submit_request_ids"] == [note]
    assert any(urlsplit(p).path == "/api/suggest-slow" for _, p, _ in site.hits)
    assert _ids(r, "GET", "/api/suggest-slow")  # recorded, with the form's trigger, but not on the list


def test_a_call_made_while_the_click_waits_for_the_button_is_not_the_submit(submit_ids):
    """The Save button is enabled 3.5 s after typing; the autosave at 3 s starts while Playwright's
    click still waits for it. The list counts from the real click on."""
    site, r = submit_ids
    later = _form(r, "later")
    [save] = _ids(r, "POST", "/api/save")
    [autosave] = _ids(r, "GET", "/api/autosave")
    assert later["submitted"] is True and later["submit_request_ids"] == [save]
    assert next(q for q in r.requests if q["id"] == autosave)["triggered_by"] == f"form:{later['id']}"


def test_a_script_click_on_another_control_does_not_start_the_submit(submit_ids):
    """While the click waits for Send, a page timer calls click() on #other (a synthetic event, on
    another control), which reads /api/other. Only the real click on the form's button counts."""
    _, r = submit_ids
    form = _form(r, "timer")
    [note] = _ids(r, "POST", "/api/note2")
    other = [q for q in r.requests if q["path_template"] == "/api/other" and q["triggered_by"] == f"form:{form['id']}"]
    assert other  # the script's click really happened during the submit
    assert form["submitted"] is True and form["submit_request_ids"] == [note]


def test_a_page_cannot_forge_the_click_time(submit_ids):
    """While the click waits for Send, a page timer calls every __webmcp_forge_* function it can find with
    a time 900 ms in the future (which would leave the real POST out), then reads /api/forged."""
    _, r = submit_ids
    form = _form(r, "forge")
    [note] = _ids(r, "POST", "/api/note3")
    assert _ids(r, "GET", "/api/forged")
    assert form["submitted"] is True and form["submit_request_ids"] == [note]


def test_every_listed_id_is_a_request_of_the_site_map(submit_ids):
    from datetime import datetime, timezone
    from webmcp_forge_scanner.sitemap import build_site_map
    _, r = submit_ids
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    doc = build_site_map(r, site_id="s", target_url="http://x", opts=CrawlOptions(), started_at=t, finished_at=t)
    assert validate_doc("site-map", doc) == []
    known = {q["id"] for q in doc["requests"]}
    assert all(set(f.get("submit_request_ids", [])) <= known for f in doc["forms"])


def test_a_form_never_submitted_has_no_list(site):
    r = crawl(site.url + "/submit-ids", CrawlOptions(max_depth=0))  # no --allow-mutations
    assert _form(r, "lead")["submitted"] is False
    assert "submit_request_ids" not in _form(r, "lead")


def test_the_limit_probe_adds_its_short_submit(site):
    r = crawl(site.url + "/comments", CrawlOptions(allow_mutations=True, probe_limits=True, max_depth=0))
    first, probe = _ids(r, "POST", "/api/comment")
    [form] = [f for f in r.forms if f["submitted"] and any(x["name"] == "comment" for x in f["fields"])]
    assert form["submit_request_ids"] == [first, probe]


def test_a_dry_probe_lists_the_refused_short_submit(site):
    r = crawl(site.url + "/comments", CrawlOptions(probe_limits=True, max_depth=0))
    [probe] = _ids(r, "POST", "/api/comment")
    [form] = [f for f in r.forms if any(x["name"] == "comment" for x in f["fields"])]
    assert form["submitted"] is False and form["submit_request_ids"] == [probe]


def test_a_dry_run_lists_the_refused_order(site):
    r = crawl(site.url + "/checkout-form", CrawlOptions(allow_mutations=True, dry_run_irreversible=True, max_depth=0))
    place = next(f for f in r.forms if any(x["name"] == "street" for x in f["fields"]))
    [order] = _ids(r, "POST", "/api/order")
    assert place["submitted"] is False and place["submit_request_ids"] == [order]


def test_the_retry_adds_its_second_submit(site):
    r = crawl(site.url + "/retry-phone", CrawlOptions(allow_mutations=True, retry_rejected=True, max_depth=0))
    first, again = _ids(r, "POST", "/api/retry-phone")
    [form] = [f for f in r.forms if urlsplit(f["action"] or "").path == "/api/retry-phone"]
    assert form["submit_request_ids"] == [first, again]
    assert json.loads(r.requests[[q["id"] for q in r.requests].index(again)]["request_body_sample"])["phone"]


def test_a_native_post_is_submitted_with_an_empty_list(site):
    r = crawl(site.url + "/retry-native-phone", CrawlOptions(allow_mutations=True, max_depth=0))
    [form] = [f for f in r.forms if urlsplit(f["action"] or "").path == "/api/retry-native-phone"]
    assert form["submitted"] is True and form["submit_request_ids"] == []
