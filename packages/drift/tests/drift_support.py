"""Helpers for the drift tests: a tiny local site that a test can "redesign", and manifests to put on it.

(Not in conftest.py: no test file may import from `conftest`, see loader-tests/tests/test_no_conftest_imports.py.)

`Site` is a real HTTP server on 127.0.0.1. A test sets its pages (`site.pages["/menu"] = "<html>..."`) and its API
answers (`site.api["/api/dish"] = (200, "application/json", "{}")`), runs the check against it, changes a page
(the "redesign"), and runs the check again. Everything the site receives is in `site.hits`, so a test can prove that
a POST never arrived.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from webmcp_forge_drift.check import CheckInput
from webmcp_forge_drift.sources import Loaded, load_loader

SITE_ID = "drift-test-site"


class Site:
    """A small website a test can change while the check is not running."""

    def __init__(self) -> None:
        self.pages: dict[str, str] = {}
        self.api: dict[str, tuple[int, str, str]] = {}
        self.redirects: dict[str, str] = {}
        self.redirect_status = 302                            # 307 keeps the method and the body of a POST
        self.hits: list[tuple[str, str]] = []                  # (method, path and query) of every request
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def _answer(self, status: int, kind: str, body: str, headers: dict[str, str] | None = None) -> None:
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def _any(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                path = urlsplit(self.path).path
                outer.hits.append((self.command, self.path))
                if path in outer.redirects:
                    return self._answer(outer.redirect_status, "text/plain", "moved", {"Location": outer.redirects[path]})
                if path in outer.pages:
                    return self._answer(200, "text/html; charset=utf-8", outer.pages[path])
                if path in outer.api:
                    status, kind, body = outer.api[path]
                    return self._answer(status, kind, body)
                self._answer(404, "text/html", "<h1>not found</h1>")

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def writes(self) -> list[tuple[str, str]]:
        """Every request that was not a GET, HEAD or OPTIONS: what the check must never cause."""
        return [hit for hit in self.hits if hit[0] not in ("GET", "HEAD", "OPTIONS")]

    def gets(self, path: str) -> int:
        return sum(1 for method, seen in self.hits if method == "GET" and urlsplit(seen).path == path)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# ---- manifests ----


def tool(name: str, action: dict[str, Any], *, consequential: bool = False, available_on: list[str] | None = None,
         required: list[str] | None = None, properties: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": properties or {}}
    if required:
        schema["required"] = required
    made: dict[str, Any] = {"name": name, "description": f"The {name} tool", "input_schema": schema, "annotations": {},
                            "consequential": consequential, "action": action, **more}
    if available_on is not None:
        made["available_on"] = available_on
    return made


def get_tool(name: str, path: str, query: dict[str, str] | None = None, **kw: Any) -> dict[str, Any]:
    request: dict[str, Any] = {"method": "GET", "path": path}
    if query:
        request["query"] = query
    return tool(name, {"type": "api_call", "request": request}, **kw)


def post_tool(name: str, path: str, **kw: Any) -> dict[str, Any]:
    return tool(name, {"type": "api_call", "request": {"method": "POST", "path": path, "body": {}}}, **kw)


def form_tool(name: str, form_selector: str, fields: dict[str, str], **kw: Any) -> dict[str, Any]:
    return tool(name, {"type": "declarative_form", "form_selector": form_selector, "fields": fields}, **kw)


def dom_tool(name: str, steps: list[dict[str, str]], **kw: Any) -> dict[str, Any]:
    return tool(name, {"type": "dom_simulation", "steps": steps}, **kw)


def bridge_tool(name: str, method: str, **kw: Any) -> dict[str, Any]:
    return tool(name, {"type": "bridge_call", "method": method, "args": {}}, **kw)


def manifest_of(site_url: str, tools: list[dict[str, Any]], site_id: str = SITE_ID) -> dict[str, Any]:
    return {"schema_version": "2", "site_id": site_id, "origins": [site_url], "endpoint_allowlist": [], "tools": tools}


def make_input(site: Site, tools: list[dict[str, Any]], *, pages: dict[str, str] | None = None,
               samples: dict[str, dict[str, Any]] | None = None, wait_ms: int = 300, delay_ms: int = 0) -> CheckInput:
    """A check of `tools` on `site`, with the real loader of this repo."""
    manifest = manifest_of(site.url, tools)
    data = json.dumps(manifest).encode("utf-8")
    return CheckInput(site_id=SITE_ID, site_url=site.url, manifest=manifest, manifest_loaded=Loaded("test manifest", data),
                      loader_loaded=load_loader(None), pages=pages or {}, samples=samples or {}, wait_ms=wait_ms, delay_ms=delay_ms)
