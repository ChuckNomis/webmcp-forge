"""Scanning behind a login: log in once before the crawl, and keep the login while scanning.

Example: `--login-url /login --login-user ada@silver.test` with the password in the environment
variable `WEBMCP_FORGE_LOGIN_PASSWORD`. Before the crawl starts, `log_in` opens `/login`, finds the one
form with a password field, fills the username and the password, submits it once and checks that
the page moved on. Then the crawl runs with that session.

Rules (see docs/plans/2026-10-19-scanning-behind-a-login.md):

* The password is never printed, written, or put in an error message. `Login` hides it from `repr`.
* The login runs before the crawler's network recorder exists, so the login request is never recorded.
* One try. A failed login raises `LoginFailed` at once (a retry could lock the account).
* While logged in, `is_logout_request` tells the origin guard which requests would end the session.
"""
from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass, field, fields
from urllib.parse import quote, quote_plus, unquote, urlsplit

from playwright.sync_api import Error as PlaywrightError, Page


@dataclass(frozen=True)
class Login:
    url: str  # absolute, same origin as the scan (the CLI checks)
    username: str
    password: str = field(repr=False)


class LoginFailed(Exception):
    """The login step did not work. The message never holds the username or the password."""


SECRET_REGION = "eu-north-1"  # same as the agent's DEFAULT_REGION


def secret_password(name: str) -> str:
    """The password kept in AWS Secrets Manager secret `name`: a plain string, or a JSON object
    with a "password" key. Raises ValueError; the message never holds the value or boto's text."""
    import boto3  # imported here: only a scan with --login-secret needs AWS

    # botocore's DEBUG log lines hold the SecretId and the SecretString: mute logging during the call.
    muted = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        reply = boto3.client("secretsmanager", region_name=SECRET_REGION).get_secret_value(SecretId=name)
    except Exception as exc:  # boto's message can name the secret's ARN and account: show the class only
        raise ValueError(f"could not read the login secret ({type(exc).__name__})") from None
    finally:
        logging.disable(muted)
    if "SecretString" not in reply:
        raise ValueError("the login secret is binary; store the password as text")
    text = reply["SecretString"] or ""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if isinstance(data, dict):
        password = data.get("password") or ""
        if not isinstance(password, str):
            raise ValueError('the login secret password must be a string')
        return password  # a JSON secret without "password" is empty, never sent whole
    return text


@dataclass
class LoginState:
    """What the crawler needs to notice that the login ended. Names only, never cookie values."""
    login_path: str  # "/login": a page on it (or below it) is the login wall
    landing_url: str  # where the browser was right after the login
    cookies: frozenset[tuple[str, str, str]]  # (name, domain, path) the login set or changed
    # Every value those cookies had during the scan, held in memory only for scrub_login (a session
    # echoed by a page and then rotated or deleted must still be scrubbed). Never written or shown.
    values: set[str] = field(default_factory=set, repr=False)
    names: frozenset[str] = frozenset()  # their names, to keep collecting values after a rotation

    def note_values(self, cookies: list[dict]) -> None:
        self.values.update(c["value"] for c in cookies if c["name"] in self.names and c["value"])


# A path segment that means "end my session": logout, log-out, log_out, logoff, signout, sign-out...
# The segment may carry a file suffix (/logout.php). A longer slug (/logout-tips-for-admins) is not one.
_LOGOUT_SEGMENT = re.compile(r"^(?:log|sign)[-_ ]?(?:out|off)(?:\.[a-z0-9]+)?$", re.IGNORECASE)
_SESSION_SEGMENT = re.compile(r"^sessions?$", re.IGNORECASE)


def is_logout_request(method: str, url: str) -> bool:
    """True for a request that would end the login: a logout path (any method), or a DELETE to a
    `session`/`sessions` path ("log out all devices"). Only the path counts, never host or query."""
    segments = [s for s in unquote(urlsplit(url).path).split("/") if s]
    if any(_LOGOUT_SEGMENT.match(s) for s in segments):
        return True
    return method.upper() == "DELETE" and any(_SESSION_SEGMENT.match(s) for s in segments)


# Installed in every document of a logged-in scan. sendBeacon and fetch(..., {keepalive: true}) sent
# while a page unloads are not seen by request routing, so a logout sent that way is refused here.
# Same rule as is_logout_request (a path segment; DELETE to a session path). Unreadable: refused.
NO_DETACHED_LOGOUT_JS = r"""
(() => {
  const SEG = /^(?:log|sign)[-_ ]?(?:out|off)(?:\.[a-z0-9]+)?$/i, SES = /^sessions?$/i;
  const isLogout = (url, method) => {
    try {
      const parts = decodeURIComponent(new URL(String(url), location.href).pathname).split("/").filter(Boolean);
      return parts.some((p) => SEG.test(p)) || (String(method || "GET").toUpperCase() === "DELETE" && parts.some((p) => SES.test(p)));
    } catch (e) { return true; }
  };
  // Wraps whatever Navigator.prototype.sendBeacon is now (the detached-write blocker, installed just
  // before in the same script), on the prototype too, so that blocker still sees every other beacon.
  try {
    const inner = Navigator.prototype.sendBeacon;
    if (typeof inner === "function") Object.defineProperty(Navigator.prototype, "sendBeacon", {
      value: function sendBeacon(url) { return isLogout(url, "POST") ? false : inner.apply(this, arguments); },
      writable: true, configurable: true });
  } catch (e) {}
  // One native Request, read through the browser's own getters kept before the page runs, and sent
  // as is (#288, like the detached-write blocker, #271): an init whose getters change their answer
  // between reads, or a redefined Request.prototype getter, cannot hide a keepalive logout.
  const realFetch = window.fetch;
  const RealRequest = window.Request;
  const apply = Reflect.apply;
  const nativeGet = (name) => { const d = RealRequest && Object.getOwnPropertyDescriptor(RealRequest.prototype, name); return d && d.get; };
  const getMethod = nativeGet("method"), getUrl = nativeGet("url"), getKeepalive = nativeGet("keepalive");
  if (typeof realFetch === "function" && getMethod && getUrl && getKeepalive) window.fetch = function fetch(input, init) {
    if (arguments.length === 0) return apply(realFetch, this, []);
    let req;
    try { req = new RealRequest(input, init); } catch (e) { return Promise.reject(e); }
    if (apply(getKeepalive, req, []) && isLogout(apply(getUrl, req, []), apply(getMethod, req, [])))
      return Promise.reject(new TypeError("refused: it would end the login"));
    return apply(realFetch, this, [req]);
  };
})();
"""


def under_path(url: str, base: str) -> bool:
    """True when `url`'s path is `base` or below it (`/login/2fa` is under `/login`)."""
    path = urlsplit(url).path.rstrip("/") or "/"
    base = base.rstrip("/") or "/"
    if base == "/":
        return path == "/"
    return path == base or path.startswith(base + "/")


# Marks the login form's fields with data-webmcp-forge-login="user|password|submit" and returns
# null, or a reason the page cannot be used. Only visible fields count.
_FIND_JS = r"""
() => {
  const visible = (el) => {
    const s = getComputedStyle(el);
    if (s.display === "none" || s.visibility === "hidden" || el.disabled) return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };
  for (const el of document.querySelectorAll("[data-webmcp-forge-login]")) el.removeAttribute("data-webmcp-forge-login");
  const passwords = [...document.querySelectorAll("input[type=password]")].filter(visible);
  if (passwords.length === 0) return "no visible password field on the login page";
  if (passwords.length > 1) return "more than one password field on the login page (a sign-up form?)";
  const pw = passwords[0];
  const box = pw.form || document.body;
  const texts = [...box.querySelectorAll("input")].filter((el) => {
    const t = (el.getAttribute("type") || "text").toLowerCase();
    return ["text", "email", "tel", ""].includes(t) && visible(el);
  });
  const named = (el) => /user|email|login|account|mail/i.test(
    [el.name, el.id, el.getAttribute("aria-label") || "", el.placeholder || ""].join(" "));
  const before = texts.filter((el) => el.compareDocumentPosition(pw) & Node.DOCUMENT_POSITION_FOLLOWING);
  const user = texts.find((el) => (el.getAttribute("autocomplete") || "").toLowerCase() === "username")
    || texts.find((el) => (el.getAttribute("type") || "").toLowerCase() === "email")
    || texts.find(named)
    || before[before.length - 1];
  if (!user) return "no username field next to the password field";
  user.setAttribute("data-webmcp-forge-login", "user");
  pw.setAttribute("data-webmcp-forge-login", "password");
  const submits = [...box.querySelectorAll(
    "button[type=submit], button:not([type]), input[type=submit], input[type=image]")].filter(visible);
  if (submits.length) submits[0].setAttribute("data-webmcp-forge-login", "submit");
  return null;
}
"""

_SET_VALUE_JS = r"""
(el, v) => {
  el.focus();
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, v);
  el.dispatchEvent(new Event("input", {bubbles: true}));
  el.dispatchEvent(new Event("change", {bubbles: true}));
}
"""

_HAS_PASSWORD_JS = r"""
() => [...document.querySelectorAll("input[type=password]")].some((el) => {
  const s = getComputedStyle(el); const r = el.getBoundingClientRect();
  return s.display !== "none" && s.visibility !== "hidden" && r.width > 1 && r.height > 1;
})
"""


# Keys whose values are the site-map's own structure (ids, enums, links between records): never scrubbed.
# An id-shaped value is exempt only under `target` (not_explored); page text equal to it is scrubbed.
_STRUCTURE_KEYS = frozenset({"id", "kind", "reason", "risk", "method", "type", "role", "from", "operation_type",
                             "status", "kind_hint", "triggered_by", "what", "prefix"})
_ID = re.compile(r"^[a-z]\d+$")  # p1, f2, a3, r4: an id wherever it appears (a not_explored target too)
_MIN = {"[login-cookie]": 6, "[login-user]": 4}  # the password has no minimum: it is always scrubbed


def _password_forms(password: str) -> set[str]:
    """The password as a page or an API could echo it: raw, URL-encoded (%20 and +), JSON-escaped
    (escaped or not) and HTML-escaped."""
    return {f for f in (password, quote(password, safe=""), quote_plus(password),
                        quote(password), json.dumps(password)[1:-1].replace("/", "\\/"), json.dumps(password)[1:-1], json.dumps(password, ensure_ascii=False)[1:-1],
                        html.escape(password)) if f}


def scrub_login(result, login: Login, state: LoginState, context) -> None:
    """Replace the password, the username and the login cookies' values wherever page text or an
    API answer put them in the result (a "Signed in as ada@..." greeting, an /api/me answer that
    echoes the session id). Only string values: never dict keys, ids or enum fields, so the site-map
    keeps its shape. The password (and its URL-, JSON- and HTML-encoded forms) is replaced anywhere,
    whatever its length. The username and cookie values are replaced only as a whole word, and not when
    shorter than _MIN (too common to tell apart from ordinary text). Changes `result` in place."""
    try:
        state.note_values(context.cookies())  # the values now, plus every one seen during the scan
    except Exception:
        pass
    pairs = ([(f, "[login-password]") for f in _password_forms(login.password)]
             + [(v, "[login-cookie]") for v in state.values] + [(login.username, "[login-user]")])
    # The password is replaced anywhere, even inside a longer word and of any length: a leaked
    # password is worse than a mangled word. The username and cookies only as whole words.
    marks = [(re.compile(re.escape(text) if mark == "[login-password]"
                         else r"(?<![A-Za-z0-9_])" + re.escape(text) + r"(?![A-Za-z0-9_])", re.IGNORECASE), mark)
             for text, mark in sorted(pairs, key=lambda p: -len(p[0] or ""))  # longest first
             if text and len(text) >= _MIN.get(mark, 1)]
    if not marks:
        return

    def clean(value, key: str | None = None):
        if isinstance(value, str):
            if key in _STRUCTURE_KEYS or (key or "").endswith(("_id", "_ids")) or (key == "target" and _ID.match(value)):
                return value
            cleaned = value
            for pattern, mark in marks:
                cleaned = pattern.sub(mark, cleaned)
            # #496: "[login-user]" is not a GraphQL name, so a name that held a login value goes
            return None if key == "operation_name" and cleaned != value else cleaned
        if isinstance(value, list):
            return [clean(v, key) for v in value]
        if isinstance(value, dict):
            return {k: clean(v, k) for k, v in value.items()}
        return value

    for f in fields(result):
        setattr(result, f.name, clean(getattr(result, f.name), f.name))


def _cookie_view(page: Page) -> dict[tuple[str, str, str], str]:
    # Values are compared in memory only, to see which cookies the login set; never kept.
    return {(c["name"], c["domain"], c["path"]): c["value"] for c in page.context.cookies()}


def log_in(page: Page, guard, login: Login, goto, settle) -> LoginState:
    """Log in once on `page`. `guard` is the crawler's origin guard (its login window lets the
    submit through in every mode). `goto(url)` loads a page following same-origin redirects and
    returns an error or None; `settle()` waits for the page to go quiet. Raises `LoginFailed`."""
    error = goto(login.url)
    if error is not None or not under_path(page.url, urlsplit(login.url).path):
        raise LoginFailed("the login page did not load" if error is not None
                          else "the login page redirected somewhere else")
    try:
        problem = page.evaluate(_FIND_JS)
    except PlaywrightError:
        problem = "the login page could not be read"
    if problem:
        raise LoginFailed(problem)
    before = _cookie_view(page)
    guard.login_window = True
    try:
        page.locator('[data-webmcp-forge-login="user"]').fill(login.username)
        # Not .fill(): the driver's DEBUG=pw:api log prints fill values, but not evaluate arguments.
        page.locator('[data-webmcp-forge-login="password"]').evaluate(_SET_VALUE_JS, login.password)
        submit = page.locator('[data-webmcp-forge-login="submit"]')
        if submit.count() == 1:
            submit.click(no_wait_after=True)
        else:
            page.locator('[data-webmcp-forge-login="password"]').press("Enter", no_wait_after=True)
        try:
            page.wait_for_load_state("load", timeout=10000)
        except PlaywrightError:
            pass
        settle()
        # A form login answered with a 303: the guard cancelled the navigation and kept its target.
        if guard.nav_redirect:
            target, guard.nav_redirect = guard.nav_redirect, None
            if goto(target) is not None:
                raise LoginFailed("the page after the login did not load")
    except PlaywrightError:
        raise LoginFailed("the login form could not be filled or sent") from None
    finally:
        guard.login_window = False
    try:
        asks_password = page.evaluate(_HAS_PASSWORD_JS)
    except PlaywrightError:
        asks_password = True
    login_path = urlsplit(login.url).path or "/"
    # A login form on "/" itself: only the password field tells (every page would be "under" it).
    if asks_password or (login_path != "/" and under_path(page.url, login_path)):
        raise LoginFailed("the site did not accept the login (still on the login page, a wrong "
                          "password, or a second step such as a two-factor code)")
    after = _cookie_view(page)
    changed = frozenset(k for k, v in after.items() if before.get(k) != v)
    state = LoginState(login_path=login_path, landing_url=page.url, cookies=changed,
                       names=frozenset(k[0] for k in changed))
    state.values.update(after[k] for k in changed if after[k])
    return state
