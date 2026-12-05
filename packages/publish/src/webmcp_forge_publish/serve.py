"""A small local server for trying tools: the loader and the published manifests, with the headers the loader needs.

The page that loads the loader is on one origin and the loader is on another, so the browser needs
`Access-Control-Allow-Origin` on EVERY answer, errors too (without it a 404 shows up as a CORS error and
hides the real status). Manifests are never cached, so a new publish is live at once.
"""
from __future__ import annotations

import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOADER_PATH = "/loader/webmcp-forge-loader.js"
STUB_PATH = "/loader/webmcp-forge.js"                    # the small first file next to the loader (#570)
MANIFEST_RE = re.compile(r"/manifests/([a-z0-9][a-z0-9-]{0,62})\.json")   # matched against the raw path: %2e%2e never matches
ALLOWED = "GET, HEAD, OPTIONS"


def make_server(manifest_dir: Path, loader_file: Path, host: str = "127.0.0.1", port: int = 8300, *, log: bool = True) -> ThreadingHTTPServer:
    manifest_dir = Path(manifest_dir)
    loader_file = Path(loader_file)

    class Handler(BaseHTTPRequestHandler):
        server_version = "webmcp-forge-publish"

        def log_message(self, format: str, *args: object) -> None:
            if log:
                print(f"{self.address_string()} {format % args}", file=sys.stderr)

        def _send(self, status: int, content_type: str, body: bytes, extra: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Access-Control-Allow-Origin", "*")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, message: str, extra: dict[str, str] | None = None) -> None:
            self._send(status, "application/json; charset=utf-8", json.dumps({"error": message}).encode("utf-8"), extra)

        def _manifest_ids(self) -> list[str]:
            return sorted(p.stem for p in manifest_dir.glob("*.json") if MANIFEST_RE.fullmatch(f"/manifests/{p.name}"))

        def _index(self) -> str:
            base = f"http://{self.headers.get('Host') or f'{host}:{self.server.server_address[1]}'}"
            ids = self._manifest_ids()
            lines = ["webmcp-forge-publish: the loader and the published manifests", ""]
            if not ids:
                lines.append(f"No manifest in {manifest_dir}. Run `webmcp-forge-publish publish ... --approve` first.")
            for site_id in ids:
                try:
                    origins = ", ".join(json.loads((manifest_dir / f"{site_id}.json").read_text("utf-8")).get("origins", []))
                except (OSError, ValueError, AttributeError):
                    origins = "(unreadable manifest)"
                lines += [f"{site_id}   (the page must be on: {origins})",
                          f'  <script src="{base}{LOADER_PATH}" data-site-id="{site_id}" defer></script>', ""]
            return "\n".join(lines)

        def _handle(self) -> None:
            path = self.path.split("?", 1)[0]
            if self.command == "OPTIONS":
                self._send(204, "text/plain", b"", {"Access-Control-Allow-Methods": ALLOWED,
                                                    "Access-Control-Allow-Headers": self.headers.get("Access-Control-Request-Headers", "*"),
                                                    "Access-Control-Max-Age": "600"})
                return
            if self.command not in ("GET", "HEAD"):
                self._json(405, "method not allowed", {"Allow": ALLOWED})
                return
            if path == "/":
                self._send(200, "text/plain; charset=utf-8", self._index().encode("utf-8"))
            elif path == LOADER_PATH:
                self._file(loader_file, "text/javascript; charset=utf-8", "loader file not found")
            elif path == STUB_PATH:
                self._file(loader_file.with_name("webmcp-forge.js"), "text/javascript; charset=utf-8", "small first file not found")
            elif (match := MANIFEST_RE.fullmatch(path)):
                self._file(manifest_dir / f"{match.group(1)}.json", "application/json; charset=utf-8",
                           f"no published manifest for {match.group(1)}")
            else:
                self._json(404, "not found")

        def _file(self, file: Path, content_type: str, missing: str) -> None:
            try:
                body = file.read_bytes()                    # read at every request: a new publish is live at once
            except OSError:
                self._json(404, missing)
                return
            self._send(200, content_type, body)

        do_GET = do_HEAD = do_OPTIONS = do_POST = do_PUT = do_DELETE = do_PATCH = _handle

    return ThreadingHTTPServer((host, port), Handler)
