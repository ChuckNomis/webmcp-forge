"""Fixtures for the drift tests: a tiny local site (`site`) and a Chromium for the browser tests (`drift_browser`).

`drift_browser` is the workspace-wide Chromium (`playwright_browser` in packages/conftest.py): only one sync
Playwright can run per thread, so a browser test borrows it instead of starting its own. When `drift/` is pytest's
rootdir that conftest is not loaded, and this one starts its own.
"""
from __future__ import annotations

from collections.abc import Iterator

import pytest
from drift_support import Site


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "browser: tests that launch a real Chromium via Playwright")


@pytest.fixture
def site() -> Iterator[Site]:
    started = Site()
    try:
        yield started
    finally:
        started.close()


@pytest.fixture(scope="session")
def drift_browser(request):
    try:
        shared = request.getfixturevalue("playwright_browser")
    except pytest.FixtureLookupError:
        shared = None
    if shared is not None:
        yield shared
        return

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        chromium = pw.chromium.launch()
        try:
            yield chromium
        finally:
            chromium.close()
