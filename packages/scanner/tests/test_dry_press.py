"""#367: --dry-press presses a `mutating` plain button in safe mode while every write is refused,
records what the press did, keeps the refused writes as `not_sent`, and raises the risk of a button
whose write says order, pay, delete, log in or log out."""
from __future__ import annotations

import pytest

from webmcp_forge_scanner.crawler import CrawlOptions, crawl

_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>events</title></head><body>
<button type="button" id="filter" onclick="fetch('/api/dp-list').then(r => r.json()).then(() => {
  document.getElementById('panel').hidden = false; })">Filter</button>
<div id="panel" hidden><p>Free entry only</p></div>
<button type="button" id="save" onclick="fetch('/api/save-view', {method: 'POST',
  headers: {'Content-Type': 'application/json'}, body: JSON.stringify({view: 'list'})});
  document.getElementById('saved').textContent = 'saved';">Save view</button>
<p id="saved"></p>
<button type="button" id="quick" aria-label="" onclick="fetch('/api/orders', {method: 'POST', body: '{}'})">
  <svg width="10" height="10"></svg></button>
</body></html>"""


def _serve(site):
    site.files = {"/events": ("text/html; charset=utf-8", _PAGE),
                  "/api/dp-list": ("application/json", '{"items": [1, 2]}')}


def _by_text(r):
    return {a["text"] or a["selector"]: a for a in r.actions}


@pytest.mark.browser
def test_a_dry_press_records_the_press_and_sends_no_write(site):
    _serve(site)
    r = crawl(site.url + "/events", CrawlOptions(dry_press=True, max_depth=0))
    acts = _by_text(r)
    flt, save = acts["Filter"], acts["Save view"]
    assert flt["clicked"] and flt["result"]["dry_press"] is True and flt["result"]["dom_changed"]
    reads = {q["id"]: q for q in r.requests}
    assert any(reads[i]["path_template"] == "/api/dp-list" for i in flt["result"]["request_ids"])
    assert save["risk"] == "mutating" and save["result"]["dry_press"] is True
    kept = [q for q in r.requests if q.get("not_sent") and q["path_template"] == "/api/save-view"]
    assert kept and '"view"' in kept[0]["request_body_sample"]
    assert kept[0]["id"] in save["result"]["request_ids"]  # the agent sees that the button writes
    assert not any(m != "GET" for m, _, _ in site.hits)  # nothing but reads reached the site


@pytest.mark.browser
def test_a_dry_press_that_tries_an_order_makes_the_button_irreversible(site):
    _serve(site)
    r = crawl(site.url + "/events", CrawlOptions(dry_press=True, max_depth=0))
    quick = next(a for a in r.actions if a["selector"].startswith("#quick") or "quick" in a["selector"])
    assert quick["risk"] == "irreversible" and quick["clicked"] is False and quick["result"] is None
    assert any(n["target"] == quick["id"] and n["reason"] == "irreversible" for n in r.not_explored)
    assert not any(p.startswith("/api/orders") for _, p, _ in site.hits)


@pytest.mark.browser
def test_without_the_option_nothing_is_pressed(site):
    _serve(site)
    r = crawl(site.url + "/events", CrawlOptions(max_depth=0))
    assert all(not a["clicked"] for a in r.actions if a["risk"] == "mutating")
    assert not any(p.startswith("/api/dp-list") for _, p, _ in site.hits)


_UNLOAD = """<!doctype html><html><head><meta charset="utf-8"><title>u</title></head><body>
<button type="button" id="arm" onclick="window.addEventListener('pagehide', () => {
  try { window.__webmcpForgeDry(false); } catch (e) {}
  fetch('/delete-account', {keepalive: true}); }); document.body.append('armed');">Arm</button>
</body></html>"""


@pytest.mark.browser
def test_page_code_cannot_turn_the_blocker_off_during_a_dry_press(site):
    """Codex review: __webmcpForgeDry(false) needed no key, so an unload keepalive GET could escape."""
    site.files = {"/unload": ("text/html; charset=utf-8", _UNLOAD)}
    crawl(site.url + "/unload", CrawlOptions(dry_press=True, max_depth=0))
    assert not any(p.startswith("/delete-account") for _, p, _ in site.hits)


@pytest.mark.browser
def test_a_redirect_to_a_deleting_get_makes_the_button_irreversible(site):
    """Codex review: GET /preview -> 302 /delete-account was refused but did not raise the risk."""
    site.files = {"/redir": ("text/html; charset=utf-8",
                             '<!doctype html><html><body><button type="button" id="pv" '
                             'onclick="fetch(\'/api/redir-del\')">Preview</button></body></html>')}
    r = crawl(site.url + "/redir", CrawlOptions(dry_press=True, max_depth=0))
    pv = next(a for a in r.actions if a["text"] == "Preview")
    assert pv["risk"] == "irreversible" and pv["result"] is None
    assert not any(p.startswith("/delete-account") for _, p, _ in site.hits)


_MORE = """<!doctype html><html><head><meta charset="utf-8"><title>m</title></head><body>
<button type="button" id="later" onclick="window.addEventListener('pagehide', () =>
  navigator.sendBeacon('/api/orders', '{}')); document.body.append('x');">Later</button>
<button type="button" id="keep" onclick="navigator.sendBeacon('/api/keep-view', 'v=1');
  document.body.append('kept');">Keep</button>
<button type="button" id="go" onclick="location.href = '/phonebook'">Phonebook</button>
</body></html>"""


@pytest.mark.browser
def test_unload_beacons_beacons_and_navigations_of_a_dry_press(site):
    """Codex review: an unload beacon was not judged, a beacon was not kept, a navigation was lost."""
    site.files = {"/more": ("text/html; charset=utf-8", _MORE),
                  "/phonebook": ("text/html; charset=utf-8", "<!doctype html><html><body>book</body></html>")}
    r = crawl(site.url + "/more", CrawlOptions(dry_press=True, max_depth=1, max_pages=3))
    acts = {a["text"]: a for a in r.actions}
    assert acts["Later"]["risk"] == "irreversible" and acts["Later"]["result"] is None
    keep = acts["Keep"]
    kept = [q for q in r.requests if q.get("not_sent") and q["path_template"] == "/api/keep-view"]
    assert keep["result"]["dry_press"] and kept and kept[0]["id"] in keep["result"]["request_ids"]
    go = acts["Phonebook"]["result"]
    assert go["navigated_to"] == site.url + "/phonebook"
    assert any(p["url"] == site.url + "/phonebook" for p in r.pages)  # queued and opened by GET
    assert not any(m != "GET" for m, _, _ in site.hits)


_STARTUP = """<!doctype html><html><head><meta charset="utf-8"><title>s</title></head><body>
<script>navigator.sendBeacon('/api/orders', '{}');</script>
<button type="button" id="more" onclick="document.body.append('more')">More</button>
</body></html>"""


@pytest.mark.browser
def test_the_reloaded_page_s_start_up_beacon_is_not_the_button_s(site):
    """Codex review round 2: the page loaded again after the press sent its own beacon on start-up."""
    site.files = {"/startup": ("text/html; charset=utf-8", _STARTUP)}
    r = crawl(site.url + "/startup", CrawlOptions(dry_press=True, max_depth=0))
    more = next(a for a in r.actions if a["text"] == "More")
    assert more["risk"] == "mutating" and more["result"]["dry_press"] is True
