"""Workspace-wide fixtures, loaded when pytest's rootdir is `packages/`.

Playwright's sync API allows one `sync_playwright()` per thread: a second one on the same thread
fails with "It looks like you are using Playwright Sync API inside the asyncio loop". So every
browser suite (the scanner's `browser`, the loader's `loader_browser`) borrows this one Chromium
instead of starting its own, and `uv run pytest scanner loader-tests -m browser` works in one
process. Product code that starts its own Playwright (`webmcp_forge_scanner.crawler.crawl`) does it on
a worker thread, so it runs fine while this one is open.

When pytest runs with a package as its rootdir (`uv run pytest scanner`), this file is not
loaded; the package conftests then start their own Chromium (see `browser` / `loader_browser`).
"""
from __future__ import annotations

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "browser: tests that launch a real Chromium via Playwright")
    config.addinivalue_line("markers", "mcp: tests that start chrome-devtools-mcp (opt-in, EXPLORER_MCP=1)")


@pytest.fixture(scope="session")
def playwright_browser():
    """One headless Chromium for the whole session, closed at the end.

    Playwright is imported here, not at the top, so `-m "not browser"` runs work on machines
    without Playwright's browsers installed."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        chromium = pw.chromium.launch(channel="chromium")  # new headless, as the scanner
        try:
            yield chromium
        finally:
            chromium.close()
