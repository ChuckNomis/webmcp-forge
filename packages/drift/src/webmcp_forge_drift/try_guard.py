"""The write rules of `webmcp-forge-try`: which request may leave the browser.

A short story. A tool runs on a shop page and tries `POST /cart/add.js`. Reads (GET, HEAD, OPTIONS) always go.
For a write, the rules below are asked in this order, and the first "no" wins:

1. A write to a **never list** place is refused, with or without `--allow-writes`: a checkout, contact, account, sign-up,
   newsletter or payment path, a chat host or path, and any path the site record lists in `never_touch`.
2. On a site that is not localhost, a write to an order path (`/orders`) is refused too: the command never places an order
   on a real site. (On localhost, golden's "quick order" is a planned tool and may run.)
3. A POST the site record lists in `read_posts` (#386; a search sent as POST, also on a sister host such as `api2.` next to
   `www.`) is a read: it goes, with or without `--allow-writes`. An entry that names a body field (#712,
   `{"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}}`) needs the request's body to hold it; a
   redirect hop is checked without its body, so it never matches one.
4. Without `--allow-writes`, every other write is refused.
5. With `--allow-writes`, a write goes only to the site's own host (never to a third party: an analytics or chat
   call) and, when `--allow-write-path` was given, only to a path that matches one of those patterns.

The check is on the address as the browser sends it, so it also catches a form post that the page makes by itself.
Playwright's route sees only the first request of a redirect chain, so a redirect hop of a write (a listed POST that the
server answers with 307 to `POST /reserve`) is asked the same rules by a DevTools session (`try_run.TrySession`).
What it cannot see is a write hidden inside a GraphQL call to a path that looks harmless: keep the plan small, and
use `--allow-write-path` on a real site.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from webmcp_forge_drift.browser import SAFE_METHODS
from webmcp_forge_drift.permission import LOCAL_HOSTS, is_never_touch
from webmcp_forge_schema.permission import is_read_post

# A path segment that names one of these (checkout, checkouts, contact-us, my-account, sign_up ...).
NEVER_SEGMENT_RE = re.compile(
    r"(?:^|/|[-_.])(?:checkouts?|contact(?:s|-?us)?|accounts?|sign-?up|sign_?up|register|registration|newsletters?|subscribe|subscription|"
    r"payments?|pay|chat|livechat)(?=$|/|[-_.?#])", re.I)
CHAT_HOST_RE = re.compile(r"chat|intercom|zendesk|tawk|livechat|crisp\.|tidio|freshchat|olark|whatsapp|drift\.com|hubspot", re.I)
ORDER_SEGMENT_RE = re.compile(r"(?:^|/|[-_.])orders?(?=$|/|[-_.?#])", re.I)


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _path(url: str) -> str:
    try:
        return unquote(urlsplit(url).path).replace("\\", "/")
    except ValueError:
        return ""


@dataclass
class WritePolicy:
    site_url: str
    allow_writes: bool = False
    approve: bool = True                                    # with allow_writes: say yes to the loader's "Allow?" (--no-approval: no)
    never_touch: tuple[str, ...] = ()
    allow_paths: tuple[re.Pattern, ...] = ()
    read_posts: tuple[str | dict, ...] = ()                # POSTs the site record names as reads (#386, #712)
    refused: list[str] = field(default_factory=list)       # "POST host/path -> reason", for the report
    reads_sent: list[str] = field(default_factory=list)    # the POSTs that went as reads (read_posts), as sent (#688)

    @property
    def local(self) -> bool:
        return _host(self.site_url) in LOCAL_HOSTS

    def refusal(self, method: str, url: str, body: str | None = None, content_type: str | None = None) -> str | None:
        """Why this request must not leave the browser, or `None` when it may. `body` and `content_type`: the request's,
        for a `read_posts` entry that names a body field (#712)."""
        if method.upper() in SAFE_METHODS:
            return None
        host, path = _host(url), _path(url)
        if CHAT_HOST_RE.search(host) or NEVER_SEGMENT_RE.search(path):
            return "a write to a checkout, contact, account, sign-up, newsletter, payment or chat address is never sent"
        if is_never_touch(self.never_touch, url):
            return "the site record says never to touch this path (never_touch)"
        if not self.local and ORDER_SEGMENT_RE.search(path):
            return "a write to an order address is never sent on a real site"
        if is_read_post(self.read_posts, method, url, self.site_url, body, content_type):
            return None
        if not self.allow_writes:
            return "writes are off: pass --allow-writes to let a tool write"
        if host != _host(self.site_url):
            return "with --allow-writes a write goes only to the site's own host, not to a third party"
        if self.allow_paths and not any(pattern.search(path) for pattern in self.allow_paths):
            return "the path is not in --allow-write-path"
        return None

    def check(self, method: str, url: str, body: str | None = None, content_type: str | None = None) -> bool:
        """True: refuse it (and write it down)."""
        reason = self.refusal(method, url, body, content_type)
        if reason is not None:
            self.refused.append(f"{method.upper()} {_host(url)}{_path(url)} -> {reason}")
        elif is_read_post(self.read_posts, method, url, self.site_url, body, content_type):
            self.reads_sent.append(url)
        return reason is not None
