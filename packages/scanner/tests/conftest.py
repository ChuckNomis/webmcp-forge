"""Shared fixtures: a local fixture website and a Playwright page."""
from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

SITE_DIR = Path(__file__).parent / "fixtures" / "site"
PRODUCTS = [
    {"id": 1, "name": "Desk Lamp", "price": 25},
    {"id": 2, "name": "Reading Chair", "price": 140},
]
_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/checkout": ("checkout.html", "text/html; charset=utf-8"),
    "/icon-names": ("icon-names.html", "text/html; charset=utf-8"),
    "/checkout-form": ("checkout-form.html", "text/html; charset=utf-8"),
    "/checkout-beacon": ("checkout-beacon.html", "text/html; charset=utf-8"),
    "/checkout-link": ("checkout-link.html", "text/html; charset=utf-8"),
    "/slow-draw": ("slow-draw.html", "text/html; charset=utf-8"),
    "/never-draws": ("never-draws.html", "text/html; charset=utf-8"),
    "/late-form": ("late-form.html", "text/html; charset=utf-8"),
    "/late-after-submit": ("late-after-submit.html", "text/html; charset=utf-8"),
    "/checkout-late": ("checkout-late.html", "text/html; charset=utf-8"),
    "/probe-risk": ("probe-risk.html", "text/html; charset=utf-8"),
    "/dry-chain": ("dry-chain.html", "text/html; charset=utf-8"),
    "/chain-next": ("chain-next.html", "text/html; charset=utf-8"),
    "/cards": ("cards.html", "text/html; charset=utf-8"),  # #246: the same form in every product card
    "/frame-safe": ("chain-next.html", "text/html; charset=utf-8"),
    "/stuck-host": ("stuck-host.html", "text/html; charset=utf-8"),
    "/startup-post": ("startup-post.html", "text/html; charset=utf-8"),
    "/rescan-two": ("rescan-two.html", "text/html; charset=utf-8"),
    "/rescan-risky-get": ("rescan-risky-get.html", "text/html; charset=utf-8"),
    "/rescan-csp": ("rescan-csp.html", "text/html; charset=utf-8"),
    "/rescan-csp.js": ("rescan-csp.js", "application/javascript"),
    "/rescan-csp-next": ("rescan-risky-get.html", "text/html; charset=utf-8"),
    "/stuck-two": ("stuck-two.html", "text/html; charset=utf-8"),
    "/ws-page": ("ws-page.html", "text/html; charset=utf-8"),
    "/fill-beacon": ("fill-beacon.html", "text/html; charset=utf-8"),
    "/dry-redirect": ("dry-redirect.html", "text/html; charset=utf-8"),
    "/dry-keepalive-get": ("dry-keepalive-get.html", "text/html; charset=utf-8"),
    "/frame-host": ("frame-host.html", "text/html; charset=utf-8"),
    "/frame-child": ("frame-child.html", "text/html; charset=utf-8"),
    "/checkout-queue2": ("checkout-queue2.html", "text/html; charset=utf-8"),
    "/cascade2": ("cascade2.html", "text/html; charset=utf-8"),
    "/dry-get": ("dry-get.html", "text/html; charset=utf-8"),
    "/dry-native": ("dry-native.html", "text/html; charset=utf-8"),
    "/dry-native-fetch": ("dry-native-fetch.html", "text/html; charset=utf-8"),
    "/dry-native-script": ("dry-native-script.html", "text/html; charset=utf-8"),
    "/dry-native-get": ("dry-native-get.html", "text/html; charset=utf-8"),
    "/dry-native-stop": ("dry-native-stop.html", "text/html; charset=utf-8"),
    "/dry-native-late": ("dry-native-late.html", "text/html; charset=utf-8"),
    "/dry-native-capture": ("dry-native-capture.html", "text/html; charset=utf-8"),
    "/dry-native-tamper": ("dry-native-tamper.html", "text/html; charset=utf-8"),
    "/dry-native-more": ("dry-native-more.html", "text/html; charset=utf-8"),
    "/checkout-clear": ("checkout-clear.html", "text/html; charset=utf-8"),
    "/checkout-queue": ("checkout-queue.html", "text/html; charset=utf-8"),
    "/checkout-stuck": ("checkout-stuck.html", "text/html; charset=utf-8"),
    "/checkout-stuck-nav": ("checkout-stuck-nav.html", "text/html; charset=utf-8"),
    "/stuck-nav-start": ("stuck-nav-start.html", "text/html; charset=utf-8"),
    "/probe-flip": ("probe-flip.html", "text/html; charset=utf-8"),
    "/probe-input-post": ("probe-input-post.html", "text/html; charset=utf-8"),
    "/probe-action": ("probe-action.html", "text/html; charset=utf-8"),
    "/cascade": ("cascade.html", "text/html; charset=utf-8"),
    "/idb-queue": ("idb-queue.html", "text/html; charset=utf-8"),
    "/cascade3": ("cascade3.html", "text/html; charset=utf-8"),
    "/fill-source": ("fill-source.html", "text/html; charset=utf-8"),
    "/shadow": ("shadow.html", "text/html; charset=utf-8"),  # #690: forms and buttons inside web components
    "/late-submit": ("late-submit.html", "text/html; charset=utf-8"),
    "/branch-field": ("branch-field.html", "text/html; charset=utf-8"),
    "/branch-date": ("branch-date.html", "text/html; charset=utf-8"),
    "/branch-pay": ("branch-pay.html", "text/html; charset=utf-8"),
    "/branch-password": ("branch-password.html", "text/html; charset=utf-8"),
    "/branch-hide": ("branch-hide.html", "text/html; charset=utf-8"),
    "/probe-msg": ("probe-msg.html", "text/html; charset=utf-8"),
    "/probe-unsent": ("probe-unsent.html", "text/html; charset=utf-8"),
    "/probe-reveal": ("probe-reveal.html", "text/html; charset=utf-8"),
    "/probe-refused": ("probe-refused.html", "text/html; charset=utf-8"),
    "/probe-offsite": ("probe-offsite.html", "text/html; charset=utf-8"),
    "/probe-offsite-form": ("probe-offsite-form.html", "text/html; charset=utf-8"),
    "/probe-card-reveal": ("probe-card-reveal.html", "text/html; charset=utf-8"),
    "/dry-card-reveal": ("dry-card-reveal.html", "text/html; charset=utf-8"),
    "/probe-dedupe-a": ("probe-dedupe.html", "text/html; charset=utf-8"),
    "/probe-dedupe-b": ("probe-dedupe.html", "text/html; charset=utf-8"),
    "/idb-new": ("idb-new.html", "text/html; charset=utf-8"),
    "/idb-change": ("idb-change.html", "text/html; charset=utf-8"),
    "/idb-after": ("idb-after.html", "text/html; charset=utf-8"),
    "/cascade-copy": ("cascade.html", "text/html; charset=utf-8"),
    "/contact-hp": ("contact-hp.html", "text/html; charset=utf-8"),
    "/login": ("login.html", "text/html; charset=utf-8"),
    "/comments": ("comments.html", "text/html; charset=utf-8"),
    "/redirects": ("redirects.html", "text/html; charset=utf-8"),
    "/loop-fetch": ("loop-fetch.html", "text/html; charset=utf-8"),
    "/beacon": ("beacon.html", "text/html; charset=utf-8"),
    "/checkbox-groups": ("checkbox-groups.html", "text/html; charset=utf-8"),
    "/keepalive-getter": ("keepalive-getter.html", "text/html; charset=utf-8"),
    "/keepalive-proto": ("keepalive-proto.html", "text/html; charset=utf-8"),
    "/keepalive-inherit": ("keepalive-inherit.html", "text/html; charset=utf-8"),
    "/spa": ("spa.html", "text/html; charset=utf-8"),
    "/he": ("he.html", "text/html; charset=utf-8"),
    "/hidden-controls": ("hidden-controls.html", "text/html; charset=utf-8"),
    "/dialog": ("dialog.html", "text/html; charset=utf-8"),
    "/workers": ("workers.html", "text/html; charset=utf-8"),
    "/worker.js": ("worker.js", "text/javascript; charset=utf-8"),
    "/more-a": ("more-a.html", "text/html; charset=utf-8"),
    "/more-b": ("more-b.html", "text/html; charset=utf-8"),
    "/slow-form": ("slow-form.html", "text/html; charset=utf-8"),
    "/prefs": ("prefs.html", "text/html; charset=utf-8"),
    "/search-widget": ("search-widget.html", "text/html; charset=utf-8"),
    "/submit-ids": ("submit-ids.html", "text/html; charset=utf-8"),
    "/validity": ("validity.html", "text/html; charset=utf-8"),
    "/prefs2": ("prefs.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/csrf": ("csrf.html", "text/html; charset=utf-8"),
    "/auth": ("auth.html", "text/html; charset=utf-8"),
    "/look": ("look.html", "text/html; charset=utf-8"),
    "/look-ws": ("look-ws.html", "text/html; charset=utf-8"),
    "/look-unload": ("look-unload.html", "text/html; charset=utf-8"),
    "/look-bye": ("look-bye.html", "text/html; charset=utf-8"),  # not "logout": its own path would be refused
    "/look-dialog": ("look-dialog.html", "text/html; charset=utf-8"),
    "/look-later": ("look-later.html", "text/html; charset=utf-8"),
    "/look-clear": ("look-clear.html", "text/html; charset=utf-8"),
    "/look-next": ("look-next.html", "text/html; charset=utf-8"),
    "/look-stuck": ("look-stuck.html", "text/html; charset=utf-8"),
}
# Extra response headers for some static pages (the CSRF page sets an XSRF cookie).
_STATIC_HEADERS = {
    "/csrf": {"Set-Cookie": "XSRF-TOKEN=SECRETVALUE5678; Path=/"},
    "/auth": {"Set-Cookie": "AUTH-XSRF=SECRETVALUE-CSRF-0003; Path=/"},
    "/rescan-csp": {"Content-Security-Policy": "script-src 'self'"},  # no inline script runs
    "/frame-safe": {"Content-Security-Policy": "default-src * 'unsafe-inline'; frame-ancestors 'self' https://partner.example",
                    "X-Frame-Options": "SAMEORIGIN"},  # #224: a page that may not be framed by other sites
}
_PRODUCT_PAGE = re.compile(r"^/(?:product|reservation)/(\d+)$")
_PRODUCT_API = re.compile(r"^/api/products/(\d+)$")
_SLUG_PATHS = ("/3-lamps", "/4-chairs", "/1-1-desk-lamp.html", "/2-5-reading-chair.html")
_SLUG_PAGE = re.compile(r"^/(?:3-lamps|4-chairs|1-1-desk-lamp\.html|2-5-reading-chair\.html)$")


def pytest_configure(config: pytest.Config) -> None:
    # Registered here too so the marker is known when pytest runs from the workspace root.
    config.addinivalue_line("markers", "browser: tests that launch a real Chromium via Playwright")


@dataclass
class FixtureSite:
    url: str
    hits: list[tuple[str, str, bytes]] = field(default_factory=list)
    # Extra GET answers a test sets (path -> (content type, body)): `/robots.txt`, `/sitemap.xml` (#370).
    # A content type "redirect" answers 302 to the body, "status" answers that status (#387).
    files: dict[str, tuple[str, str]] = field(default_factory=dict)


def _make_handler(site: FixtureSite) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # keep test output clean
            pass

        def _record(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            site.hits.append((self.command, self.path, body))
            return body

        def _send(self, status: int, body: bytes = b"", content_type: str | None = None,
                  headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: object) -> None:
            self._send(status, json.dumps(payload).encode(), "application/json")

        def do_GET(self) -> None:
            self._record()
            path = urlsplit(self.path).path
            if path in site.files:
                ctype, text = site.files[path]
                if ctype == "redirect":     # ("redirect", "/to"): a 302 (#387)
                    self._send(302, headers={"Location": text})
                elif ctype == "status":     # ("status", "503"): that status, no body (#387)
                    self._send(int(text))
                else:
                    self._send(200, text.encode(), ctype)
            elif path in ("/busy-once", "/busy-always", "/gone") or path.startswith("/busy-always/"):  # #275, #276, #605
                busy = path.startswith("/busy-always") or sum(h[1] == path for h in site.hits) == 1
                status = 404 if path == "/gone" else (429 if busy else 200)
                title = {404: "Not found", 429: "Too many requests", 200: "Calm page"}[status]
                page = (f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>'
                        f'<body><h1>{title}</h1><a href="/">Home</a></body></html>')
                self._send(status, page.encode(), "text/html; charset=utf-8",
                           {"Retry-After": "0"} if status == 429 else None)
            elif path in _STATIC:
                name, ctype = _STATIC[path]
                self._send(200, (SITE_DIR / name).read_bytes(), ctype, _STATIC_HEADERS.get(path))
            elif _PRODUCT_PAGE.match(path):
                self._send(200, (SITE_DIR / "product.html").read_bytes(), "text/html; charset=utf-8")
            elif path in ("/shared-a", "/shared-b"):
                # 25 safe controls repeated on both pages, then one only /shared-b has.
                tabs = "<header>" + "".join(
                    f'<button type="button" role="tab">Shared {i}</button>' for i in range(25)) + "</header>"
                other = "/shared-b" if path == "/shared-a" else "/shared-a"
                own = '<button type="button" role="tab">Only on B</button>' if path == "/shared-b" else ""
                page = (f'<!doctype html><html><head><meta charset="utf-8"><title>{path}</title></head>'
                        f'<body><nav><a href="{other}">Other</a></nav>{tabs}{own}</body></html>')
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif path in ("/forms-a", "/forms-b"):
                # 25 safe controls in <main>, then the same footer search form on both pages.
                tabs = "<main>" + "".join(
                    f'<button type="button" role="tab">Tab {i}</button>' for i in range(25)) + "</main>"
                other = "/forms-b" if path == "/forms-a" else "/forms-a"
                footer = ('<footer><form method="get" action="/results">'
                          '<input type="text" name="q"><button type="submit">Search</button>'
                          '</form></footer>')
                page = (f'<!doctype html><html><head><meta charset="utf-8"><title>{path}</title></head>'
                        f'<body><nav><a href="{other}">Other</a></nav>{tabs}{footer}</body></html>')
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif path == "/submit-ids-done":  # where /submit-ids' search form goes; it reads on load
                page = ('<!doctype html><html><head><meta charset="utf-8"><title>Found</title></head>'
                        '<body><h1>Found</h1><script src="/app.js"></script></body></html>')
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif path in ("/api/suggest", "/api/offices", "/api/contact-count", "/api/suggest-slow",
                          "/api/autosave", "/api/other", "/api/forged"):  # /submit-ids' reads
                self._json(200, {"ok": True})
            elif path in ("/api/fs/hello", "/api/fs/suggest"):  # /fill-source's reads (#670)
                self._json(200, {"ok": True})
            elif path == "/api/fs/autosave":
                self._json(200, {"saved": True, "region": urlsplit(self.path).query.split("region=")[1]})
            elif path == "/api/fs/offices":
                region = urlsplit(self.path).query.split("region=")[1]
                offices = {"emea": [(31, "London"), (32, "Berlin")], "apac": [(41, "Tokyo"), (42, "Osaka")]}[region]
                self._json(200, {"offices": [{"id": i, "name": n} for i, n in offices]})
            elif path == "/api/fs/desks":
                time.sleep(1.3)  # later than the scanner waits for one field, before the fill settles
                self._json(200, {"desks": [{"id": "d1", "name": "Front desk"}]})
            elif path == "/api/fs/airports":
                self._json(200, {"airports": ["TLV", "LHR"]})
            elif path == "/api/fs/late":
                time.sleep(2.0)  # longer than the test's settle limit
                self._json(200, {"late": True})
            elif path == "/results":
                page = ('<!doctype html><html><head><meta charset="utf-8"><title>Results</title></head>'
                        '<body><h1>Results</h1></body></html>')
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif path == "/catalog" or _SLUG_PAGE.match(path):
                # PrestaShop-style routes: categories /3-lamps, products /1-1-desk-lamp.html
                links = "".join(f'<a href="{p}">{p}</a> ' for p in _SLUG_PATHS)
                page = (f'<!doctype html><html><head><meta charset="utf-8"><title>{path}</title></head>'
                        f'<body><nav>{links}</nav><h1>{path}</h1></body></html>')
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif path.startswith("/retry-"):  # --retry-rejected: one form that posts to /api<path>
                loads = sum(1 for m, p, _ in site.hits if m == "GET" and urlsplit(p).path == path)
                self._send(200, _retry_page(path, loads).encode(), "text/html; charset=utf-8")
            elif path in _LOOK_PAGES:  # look before pressing (#103): pages that change per load
                loads = sum(1 for m, p, _ in site.hits if m == "GET" and urlsplit(p).path == path)
                self._send(200, _look_page(path, loads).encode(), "text/html; charset=utf-8")
            elif path in ("/api/look/slots", "/api/look/token"):
                self._json(200, {"ok": True})
            elif path == "/api/retry-read-check":  # a read that refuses the phone
                self._json(422, {"error": "Phone is invalid"})
            elif path == "/hop":  # two-hop chain that ends off-origin
                self._send(302, headers={"Location": "/go-pay"})
            elif path == "/to-product":  # same-origin redirect
                self._send(302, headers={"Location": "/product/1"})
            elif path == "/api/redir-del":  # a neutral read that redirects to a deleting GET (#367)
                self._send(302, headers={"Location": "/delete-account"})
            elif path == "/api/redir":  # same-origin subresource redirect
                self._send(302, headers={"Location": "/api/products"})
            elif path == "/api/redir-off":  # subresource redirect to a third party
                self._send(302, headers={"Location": "https://payments.example.invalid/api"})
            elif path == "/spa-go":  # target of /spa's post-load JS redirect
                self._send(302, headers={"Location": "/comments"})
            elif path == "/partner":  # neutral-looking link that redirects off-origin
                self._send(302, headers={"Location": "https://payments.example.invalid/"})
            elif path == "/go-pay":
                self._send(302, headers={"Location": "https://payments.example.invalid/"})
            elif path == "/api/products":
                self._json(200, PRODUCTS)
            elif m := _PRODUCT_API.match(path):
                product = next((p for p in PRODUCTS if p["id"] == int(m.group(1))), None)
                if product:
                    self._json(200, product)
                else:
                    self._json(404, {"error": "not found"})
            elif path == "/api/big":
                self._json(200, {"blob": "x" * 5000})
            elif path == "/api/loader-anim":  # /loop-fetch asks for it again and again
                self._json(200, {"frames": 60})
            elif path == "/api/slow":
                time.sleep(0.4)
                self._json(200, {"slow": True})
            elif path == "/api/echo-secret":
                self._json(200, {"accessToken": "ECHOSECRET123", "note": "Bearer ECHOBEARER456"})
            elif path == "/api/branches":
                city = (urlsplit(self.path).query.split("city=") + [""])[1]
                self._json(200, {"branches": {"tlv": ["dizengoff", "port"], "hfa": ["carmel"]}.get(city, [])})
            elif path == "/api/times":
                branch = (urlsplit(self.path).query.split("branch=") + [""])[1]
                times = {"carmel": ["18:00"]}.get(branch, ["12:00", "13:30"])
                self._json(200, {"times": times if branch else []})
            elif path == "/api/slots":  # the slots of one day: "<day>:00" and "<day>:30"
                day = (urlsplit(self.path).query.split("date=") + [""])[1][8:10]
                self._json(200, {"slots": [f"{day}:00", f"{day}:30"] if day else []})
            elif path == "/api/preview":  # a harmless-looking read that redirects to a delete
                self._send(302, headers={"Location": "/delete-account"})
            elif path == "/api/idb-seen":  # /idb-change reports what its databases hold
                self._json(200, {"ok": True})
            elif path == "/api/auth/items":  # needs the Bearer pass; answers a signature header
                self._send(200, b'{"items": []}', "application/json",
                           {"X-Item-Signature": "SECRETVALUE-SIG-0002"})
            elif path == "/api/auth/profile":
                self._json(200, {"name": "Dana"})
            elif path == "/api/me":
                self._json(401, {"error": "unauthorized"})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            body = self._record()
            path = urlsplit(self.path).path
            if path == "/api/message":
                self._send(201, body, self.headers.get("Content-Type") or "application/json")
            elif path == "/api/comment":
                try:
                    text = json.loads(body).get("comment", "")
                except ValueError:
                    text = ""
                if len(text) < 5:  # a limit that is only in the server code
                    self._json(400, {"error": "comment must be at least 5 characters"})
                else:
                    self._json(201, {"ok": True})
            elif path.startswith("/api/retry-"):
                self._send(*_retry_answer(path[len("/api"):], body))
            elif path in ("/api/cart/remove", "/api/save", "/api/prefs-sync"):
                self._json(201, {"ok": True})
            elif path == "/api/slow-save":
                time.sleep(2.0)  # answers long after the page's load events have fired
                self._json(201, {"saved": True})
            elif path in ("/api/worker-write", "/api/ping-write"):
                self._json(201, {"ok": True})
            elif path in ("/api/beacon-order", "/api/note", "/api/pay2", "/api/note2", "/api/queued-order",
                          "/api/contact", "/api/booking", "/api/pay", "/api/save2", "/api/save3", "/api/note3",
                          "/api/book-probe", "/api/coupon"):
                self._json(201, {"ok": True})
            elif path == "/api/auth/session":  # hands out the pass the /auth page sends
                self._json(200, {"data": {"token": "SECRETVALUE-TOKEN-0001"}})
            elif path == "/api/auth/save":
                self._json(201, {"ok": True})
            elif path == "/api/order":
                self._json(201, {"order_id": 1001, "status": "placed"})
            elif path.startswith("/api/look/"):
                self._json(201, {"ok": True})
            else:
                self._json(404, {"error": "not found"})

        def do_DELETE(self) -> None:
            # Recorded like every other request, so a test can prove a DELETE never arrived.
            self._record()
            if urlsplit(self.path).path.startswith("/api/look/"):
                self._send(204)
            else:
                self._json(404, {"error": "not found"})

    return Handler


# Look before pressing a wordless button (#103). Each page shows one button with no words and
# no code names that say anything; what it is (or does) depends on how many times the page was
# loaded, so the look (first load) and the real press (after the look's reload) see different pages.
#  /look-swap:   the reload draws another icon (a different button): the press must not happen.
#  /look-switch: the same HTML, but after the reload the click posts to an "orders" path: the
#                guard on the real press refuses it.
#  /look-nav-a, /look-nav-b: the same header button (it orders) on two pages: looked at once.
_LOOK_PAGES = ("/look-swap", "/look-switch", "/look-nav-a", "/look-nav-b")


def _look_page(path: str, loads: int) -> str:
    first = loads % 2 == 1
    header = ""
    if path == "/look-swap":
        icon = "M0 0h16v16z" if first else "M8 0l8 16H0z"
        target = "/api/look/swap-favorites"
    elif path == "/look-switch":
        icon = "M0 0h16v16z"
        target = "/api/look/switch-favorites" if first else "/api/look/switch-orders"
    else:
        icon = "M1 1h14v14H1z"
        target = "/api/look/nav-orders"
        other = "/look-nav-b" if path == "/look-nav-a" else "/look-nav-a"
        header = f'<nav><a href="{other}">Other page</a></nav>'
    button = (f'<button type="button" class="btn"><svg width="16" height="16" aria-hidden="true">'
              f'<path d="{icon}"></path></svg></button>')
    body = f"<header>{header}{button}</header>" if header else f"<main><h1>{path}</h1><p>{button}</p></main>"
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{path}</title></head><body>{body}'
            f'<script>document.querySelector("button.btn").addEventListener("click", () => '
            f'fetch("{target}", {{method: "POST"}}));</script></body></html>')


# --retry-rejected pages. /retry-<kind> shows a waitlist-like form (name, phone, party size) that
# posts to /api/retry-<kind>: as JSON with fetch (like the golden waitlist), or, for kinds that
# start with "native", as a plain form post. What the server answers depends on <kind>.
_PHONE_RULE = re.compile(r"[0-9]{10,15}")


_RETRY_SEND = """function send(f) {
  return fetch(f.getAttribute("action"), {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({name: f.name.value, phone: f.phone.value, party_size: Number(f.party_size.value)})})
    .then(function (r) { return r.json(); })
    .then(function (d) { document.getElementById("msg").textContent = d.error || "Joined"; });
}"""
# What some kinds do on submit, instead of only sending the form.
_RETRY_ON_SUBMIT = {
    # A read that checks the phone first (and refuses it), then the write, which is accepted.
    "/retry-read": 'fetch("/api/retry-read-check").then(function () { return send(f); });',
    # The write (always refused), then, only for a phone without "+" (the retry), an accepted log write.
    "/retry-audit": 'send(f).then(function () { if (f.phone.value[0] !== "+") '
                    'return fetch("/api/retry-audit-log", {method: "POST"}); });',
}
# Typing a phone without a "+" moves the page to another address (a script route change).
_RETRY_PUSH = """document.getElementById("t").addEventListener("input", function (e) {
  if (e.target.value && e.target.value[0] !== "+") history.pushState({}, "", "/retry-elsewhere");
});"""


def _retry_page(path: str, loads: int = 1) -> str:
    """`loads`: how many times this page was asked for, this time included. /retry-card adds a
    filled card number field from the second load on (the retry's reload)."""
    native = path.startswith("/retry-native")
    on_submit = _RETRY_ON_SUBMIT.get(path, "send(f);")
    script = "" if native else f"""<script>
{_RETRY_SEND}
document.getElementById("w").addEventListener("submit", function (e) {{
  e.preventDefault();
  var f = e.target;
  {on_submit}
}});
{_RETRY_PUSH if path == "/retry-push" else ""}
</script>"""
    card = ('<label for="c">Card number</label><input id="c" type="text" name="card_number" value="4111111111111111">'
            if path == "/retry-card" and loads > 1 else "")
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>Waitlist</title></head><body>'
            f'<form id="w" method="post" action="/api{path}">'
            '<label for="n">Name</label><input id="n" type="text" name="name">'
            f'{card}'
            '<label for="t">Phone</label><input id="t" type="tel" name="phone">'
            '<label for="s">Party size</label><select id="s" name="party_size">'
            '<option value="2">2</option><option value="4">4</option></select>'
            '<button type="submit">Join the waitlist</button></form><p id="msg" role="status"></p>'
            f'{script}</body></html>')


def _retry_answer(path: str, body: bytes) -> tuple[int, bytes, str]:
    """(status, body, content type) for POST /api/retry-<kind>."""
    try:
        sent = json.loads(body)
    except ValueError:
        sent = {k: v[0] for k, v in parse_qs(body.decode()).items()}
    phone = str(sent.get("phone", ""))

    def answer(status: int, payload: dict) -> tuple[int, bytes, str]:
        return status, json.dumps(payload).encode(), "application/json"

    if path in ("/retry-phone", "/retry-native-phone", "/retry-card", "/retry-push"):
        if not _PHONE_RULE.fullmatch(phone):
            return answer(422, {"error": "Phone must be 10 to 15 digits"})
        return answer(201, {"ok": True})
    if path == "/retry-read":  # the write itself is accepted (its read was refused)
        return answer(201, {"ok": True})
    if path == "/retry-audit-log":
        return answer(201, {"logged": True})
    if path in ("/retry-always", "/retry-audit"):  # rejects every phone
        return answer(422, {"error": "Phone must be 10 to 15 digits"})
    if path == "/retry-text":  # names a text field: nothing in the fixed list for it
        return answer(422, {"error": "Name is too short"})
    if path == "/retry-two":  # names two fields: which one is wrong is not known
        return answer(422, {"error": "Name and phone do not match"})
    if path == "/retry-wall":  # names the phone, but 401 is a login wall, not bad input
        return answer(401, {"error": "Log in to add a phone"})
    return answer(404, {"error": "not found"})


@contextmanager
def _serve() -> Iterator[FixtureSite]:
    """Run a fresh fixture website (new port, empty `hits`) until the block ends."""
    fixture = FixtureSite(url="")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(fixture))
    server.daemon_threads = True
    fixture.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield fixture
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def site():
    with _serve() as fixture:
        yield fixture


@pytest.fixture(scope="session")
def serve_site():
    """`with serve_site() as site:` starts another fixture website, for fixtures that live
    longer than one test (a module-scoped fixture cannot use the per-test `site`)."""
    return _serve


@pytest.fixture(scope="session")
def browser(request):
    """Chromium for the whole session. From `packages/` this is the workspace-wide
    `playwright_browser` (packages/conftest.py), shared with the loader's tests: only one
    sync Playwright can run per thread. With `scanner/` as pytest's rootdir that conftest is not
    loaded, so we start our own."""
    try:
        shared = request.getfixturevalue("playwright_browser")
    except pytest.FixtureLookupError:
        shared = None
    if shared is not None:
        yield shared
        return

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        chromium = pw.chromium.launch(channel="chromium")  # new headless, as the scanner
        try:
            yield chromium
        finally:
            chromium.close()


def _local_only(route) -> None:
    # Keep tests hermetic: anything off 127.0.0.1 (analytics, external links,
    # the /go-pay redirect target) is aborted. Request events still fire.
    if urlsplit(route.request.url).hostname in ("127.0.0.1", "localhost"):
        route.continue_()
    else:
        route.abort()


@pytest.fixture
def page(browser):
    context = browser.new_context()
    context.route("**/*", _local_only)
    pg = context.new_page()
    try:
        yield pg
    finally:
        context.close()
