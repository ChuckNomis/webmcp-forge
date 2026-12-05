"""Fixtures for the explorer's browser tests.

Playwright's sync API allows one `sync_playwright()` per thread, so from `packages/` the
`explorer_browser` fixture borrows the workspace-wide `playwright_browser` (see ../../conftest.py),
the same Chromium the scanner, loader and publisher tests use. When `explorer/` is pytest's rootdir
(`uv run pytest explorer` finds explorer/pyproject.toml first) that conftest is not loaded, so this
one starts its own.
"""
import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "browser: tests that launch a real Chromium via Playwright")


@pytest.fixture(scope="session")
def explorer_browser(request):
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
