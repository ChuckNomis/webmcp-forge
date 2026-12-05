"""#459: --dry-auth presses log-in, get-code and sign-up controls and sends their forms with fake
values while EVERY request they cause is refused (a GET too: a site can send the SMS with a GET),
keeps each refused request as `not_sent`, and never presses a log-out."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_scanner.crawler import CrawlOptions, crawl
from webmcp_forge_scanner.extract import RAW_CARD
from webmcp_forge_scanner.forms import _masked_date
from webmcp_forge_scanner.risk import kind_hint, says_auth, says_logout
from webmcp_forge_scanner.sitemap import build_site_map

_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>sign in</title></head><body>
<h1>Sign in</h1>
<label>ID number <input id="tz" name="tz"></label>
<button type="button" id="code" onclick="fetch('/icons/ok.svg'); fetch('/api/otp/send?tz=' + document.getElementById('tz').value)
  .then(() => { document.getElementById('sent').textContent = 'code sent'; })">Sign in with a code</button>
<p id="sent"></p>
<form id="login" onsubmit="event.preventDefault(); fetch('/api/login', {method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({user: this.user.value, password: this.password.value})})">
  <input name="user" type="email" required><input name="password" type="password" required>
  <button type="submit">Log in</button></form>
<form id="register" method="post" action="/api/register">
  <input name="full_name" required><input name="email" type="email" required>
  <button type="submit">Sign up</button></form>
<button type="button" id="out" onclick="fetch('/api/logout', {method: 'POST'})">Log out</button>
</body></html>"""


def _serve(site):
    site.files = {"/sign-in": ("text/html; charset=utf-8", _PAGE)}


def _not_sent(r, path):
    return [q for q in r.requests if q.get("not_sent") and q["path_template"] == path]


@pytest.mark.browser
def test_dry_auth_records_login_get_code_and_sign_up_and_the_site_gets_none(site):
    _serve(site)
    r = crawl(site.url + "/sign-in", CrawlOptions(dry_auth=True, max_depth=0))
    code = next(a for a in r.actions if a["text"] == "Sign in with a code")
    assert code["risk"] == "auth" and code["clicked"] and code["result"]["dry_auth"] is True
    otp = _not_sent(r, "/api/otp/send")
    assert otp and otp[0]["method"] == "GET" and otp[0]["id"] in code["result"]["request_ids"]
    forms = {f["selector"]: f for f in r.forms}
    login, register = forms["#login"], forms["#register"]
    sent = _not_sent(r, "/api/login")
    assert sent and sent[0]["id"] in login["submit_request_ids"] and login["dry_auth"] is True
    assert "WebMCP Forge-fake-1" not in (sent[0].get("request_body_sample") or "")  # the password is hidden
    assert _not_sent(r, "/api/register") and register["dry_auth"] is True
    assert login["submitted"] is False and login["risk"] == "auth"
    assert not _not_sent(r, "/api/logout")  # a log-out is never pressed
    assert not _not_sent(r, "/icons/ok.svg")  # a static file is refused, not kept
    assert not any(p.startswith(("/api/", "/icons/")) for _, p, _ in site.hits)  # no hit at all, GET or POST
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    opts = CrawlOptions(dry_auth=True)
    sm = build_site_map(r, site_id="s", target_url=site.url, opts=opts, started_at=t, finished_at=t)
    assert sm["scan"]["options"]["dry_auth"] is True and validate_doc("site-map", sm) == []


@pytest.mark.browser
def test_without_dry_auth_nothing_auth_is_pressed(site):
    _serve(site)
    r = crawl(site.url + "/sign-in", CrawlOptions(max_depth=0))
    assert not any(a.get("result") for a in r.actions if a["risk"] == "auth")
    assert not any(q["path_template"].startswith("/api/") for q in r.requests)
    assert not any("dry_auth" in f for f in r.forms)
    assert not any(p.startswith("/api/") for _, p, _ in site.hits)


# Like Springfield's /sign-in (#459): an ID number with a check digit (`cardId`, the Israeli ID card),
# SMS or email, and "get a verification code". The page sends nothing for a number that fails its check.
_RG = """<!doctype html><html lang="he" dir="rtl"><head><meta charset="utf-8"><title>sign in</title></head><body>
<h1>כניסה לאזור האישי</h1>
<div class="login-box"><div class="field">
  <label for="cardId">תעודת זהות* (כולל ספרת ביקורת)</label>
  <input id="cardId" name="cardId" minlength="9" maxlength="9" placeholder="_ _ _ _ _ _ _ _ _"></div>
  <label><input type="radio" name="otp" value="SMS_OTP" checked>קוד אימות בSMS</label>
  <label><input type="radio" name="otp" value="EMAIL_OTP">קוד אימות בדוא"ל</label>
  <button type="button" id="get" onclick="
    const v = document.getElementById('cardId').value;
    const ok = /^[0-9]{9}$/.test(v) && [...v].reduce((s, d, i) => {
      const n = Number(d) * (i % 2 + 1); return s + (n > 9 ? n - 9 : n); }, 0) % 10 === 0;
    if (!ok) { document.getElementById('err').textContent = 'bad id'; return; }
    fetch('/api/PersonalArea/otp', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({cardId: v, type: document.querySelector('[name=otp]:checked').value})});
  ">קבלת קוד אימות</button><p id="err"></p></div>
</body></html>"""


def test_the_card_rule_is_unchanged_and_get_code_is_auth():
    # Every scan still reads an ID card's name as a card (Codex review); only --dry-auth looks closer
    # (`identity_form`, see below).
    assert RAW_CARD.search("cardId") and RAW_CARD.search("card_id") and RAW_CARD.search("cardIssueDate")
    assert kind_hint(("cardId", "otp"), ("text", "radio"), "קבלת קוד אימות", None) == "checkout"
    assert says_auth("קבלת קוד אימות") and says_auth("Send code") and not says_auth("Search")
    assert says_logout("התנתקות") and says_logout("Log out") and not says_logout("Log in")
    assert _masked_date("DD/MM/YYYY") == "15/01/1990" and _masked_date("yyyy-mm-dd") == "1990-01-15"
    assert _masked_date("dd/dd/yyyy") is None and _masked_date("Your name") is None


@pytest.mark.browser
def test_dry_auth_sends_the_id_number_form_with_a_valid_fake_id(site):
    site.files = {"/sign-in": ("text/html; charset=utf-8", _RG)}
    r = crawl(site.url + "/sign-in", CrawlOptions(dry_auth=True, max_depth=0))
    sent = _not_sent(r, "/api/PersonalArea/otp")
    assert sent and sent[0]["method"] == "POST" and "000000018" in (sent[0].get("request_body_sample") or "")
    form = next(f for f in r.forms if any(x["name"] == "cardId" for x in f["fields"]))
    assert form["risk"] == "auth" and form["dry_auth"] is True and sent[0]["id"] in form["submit_request_ids"]
    assert not any(p.startswith("/api/") for _, p, _ in site.hits)


# Like Springfield's /sign-up (#459): ID number and birth date, and a "continue" button with no auth word.
_SIGN_UP = """<!doctype html><html lang="he" dir="rtl"><head><meta charset="utf-8"><title>sign up</title></head><body>
<h1>הרשמה</h1>
<form id="su" onsubmit="event.preventDefault(); if (this.cardIssueDate.value.split('/').length !== 3) return; fetch('/api/Users/signup', {method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({id: this.cardId.value, born: this.cardIssueDate.value})})">
  <label for="cardId">תעודת זהות</label><input id="cardId" name="cardId" maxlength="9" required>
  <label for="born">תאריך לידה</label><input id="born" name="cardIssueDate" placeholder="DD/MM/YYYY" required>
  <button type="submit">המשך</button></form>
</body></html>"""


@pytest.mark.browser
def test_dry_auth_sends_the_form_of_a_sign_up_page(site):
    site.files = {"/sign-up": ("text/html; charset=utf-8", _SIGN_UP)}
    r = crawl(site.url + "/sign-up", CrawlOptions(dry_auth=True, max_depth=0))
    sent = _not_sent(r, "/api/Users/signup")
    form = r.forms[0]
    assert sent and form["risk"] == "auth" and form["dry_auth"] is True and sent[0]["id"] in form["submit_request_ids"]
    assert not any(p.startswith("/api/") for _, p, _ in site.hits)
    plain = crawl(site.url + "/sign-up", CrawlOptions(max_depth=0))  # without the flag: as before
    assert plain.forms[0]["risk"] != "auth" and "dry_auth" not in plain.forms[0]
    assert not any(p.startswith("/api/") for _, p, _ in site.hits)


# Codex review of #459: a pushState URL, a cookie the press set, a keepalive submit, a log-out icon and
# a submit that turns into Pay.
_TRICKS = """<!doctype html><html><head><meta charset="utf-8"><title>tricks</title>
<script>if (document.cookie.includes('pendingOtp=1')) fetch('/api/otp/resend');</script></head><body>
<h1>Sign in</h1>
<button type="button" id="push" onclick="history.pushState({}, '', '/api/otp/push?u=1');
  document.body.append('pushed')">Get code by SMS</button>
<button type="button" id="cookie" onclick="document.cookie = 'pendingOtp=1; path=/';
  document.body.append('set')">Send code by email</button>
<button type="button" id="exit" class="fa-sign-out" onclick="fetch('/api/end', {method: 'POST'})">Exit</button>
<form id="keep" onsubmit="event.preventDefault(); fetch('/api/keep-login', {method: 'POST', keepalive: true,
  body: 'u=' + this.u.value})"><input name="u" type="email"><input name="p" type="password">
  <button type="submit">Log in</button></form>
<form id="turn" onsubmit="event.preventDefault(); fetch('/api/pay', {method: 'POST'})">
  <input name="u" type="email" oninput="document.getElementById('tb').textContent = 'Pay now'">
  <input name="p" type="password"><button type="submit" id="tb">Log in</button></form>
</body></html>"""


@pytest.mark.browser
def test_dry_auth_closes_the_holes_codex_found(site):
    site.files = {"/sign-in": ("text/html; charset=utf-8", _TRICKS)}
    r = crawl(site.url + "/sign-in", CrawlOptions(dry_auth=True, max_depth=1, max_pages=5))
    hits = [p for _, p, _ in site.hits]
    assert not any(p.startswith("/api/") for p in hits), hits  # no pushState URL opened, no cookie replay
    keep = next(f for f in r.forms if f["selector"] == "#keep")
    kept = _not_sent(r, "/api/keep-login")
    assert kept and kept[0]["id"] in keep["submit_request_ids"]  # a keepalive submit is recorded
    assert not _not_sent(r, "/api/end")  # a log-out icon is never pressed
    assert not _not_sent(r, "/api/pay")  # a submit that became Pay is never clicked
    assert "dry_auth" not in next(f for f in r.forms if f["selector"] == "#turn")  # and gets no mark
    push = next(a for a in r.actions if a["text"] == "Get code by SMS")
    assert push["result"]["dry_auth"] is True


_CARDS = """<!doctype html><html><head><meta charset="utf-8"><title>c</title></head><body><h1>Pay</h1>
<form id="saved" method="post" action="/api/process"><select name="card_id"><option value="saved_visa">Visa 4242</option>
</select><button type="submit">Continue</button></form>
<form id="id" method="post" action="/api/Resident/approve"><label for="cardId">תעודת זהות</label>
<input id="cardId" name="cardId"><button type="submit">המשך</button></form>
</body></html>"""


@pytest.mark.browser
def test_without_dry_auth_a_card_id_form_is_never_sent(site):
    """Codex review: the ID-card rule must not reach a scan without --dry-auth (a stored card's card_id)."""
    site.files = {"/sign-up": ("text/html; charset=utf-8", _CARDS)}
    r = crawl(site.url + "/sign-up", CrawlOptions(allow_mutations=True, max_depth=0))
    assert all(f["risk"] == "irreversible" and not f["submitted"] for f in r.forms)
    assert not any(m == "POST" for m, _, _ in site.hits)


def test_an_identity_form_needs_an_id_label_and_no_card_words():
    from webmcp_forge_scanner.crawl_shared import identity_form
    f = lambda name, label, ph="": {"name": name, "label": label, "placeholder": ph}  # noqa: E731
    assert identity_form({"fields": [f("cardId", "תעודת זהות* (כולל ספרת ביקורת)"), f("cardIssueDate", "תאריך לידה*", "DD/MM/YYYY")]})
    assert not identity_form({"fields": [f("card_id", "Saved card")]})  # no ID label
    assert not identity_form({"fields": [f("cardId", "ID number"), f("cardNumber", "Card number")]})
    assert not identity_form({"fields": [f("cardId", "תעודת זהות"), f("num", "מספר כרטיס אשראי")]})


@pytest.mark.browser
def test_cookies_that_cannot_be_put_back_stop_the_scan_before_the_page_loads_again(site, monkeypatch):
    """Codex review round 2: a failed cookie restore let the page load again and resend the code."""
    import webmcp_forge_scanner.dry_run as dry_run
    monkeypatch.setattr(dry_run, "_same_cookies", lambda a, b: False)
    site.files = {"/sign-in": ("text/html; charset=utf-8", _TRICKS)}
    r = crawl(site.url + "/sign-in", CrawlOptions(dry_auth=True, max_depth=0))
    assert any("cookies could not be put back" in (n.get("detail") or "") for n in r.not_explored)
    assert not any(p.startswith("/api/") for _, p, _ in site.hits)
