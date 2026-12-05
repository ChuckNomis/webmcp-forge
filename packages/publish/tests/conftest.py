"""Fixtures for the publisher's tests: a fake S3 (`s3`), and a Chromium for the browser tests (`publish_browser`).

Playwright's sync API allows one `sync_playwright()` per thread, so from `packages/` the
`publish_browser` fixture borrows the workspace-wide `playwright_browser` (see ../../conftest.py), the
same Chromium the scanner and loader tests use. When `publish/` is pytest's rootdir that conftest
is not loaded, so this one starts its own.
"""
import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "browser: tests that launch a real Chromium via Playwright")


@pytest.fixture(scope="session")
def publish_browser(request):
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


@pytest.fixture
def s3():
    """A real boto3 S3 client with a Stubber on it: it answers what the test queues and can reach nothing.

    Fake keys keep boto3 from looking for real credentials. Returns `(client, stubber)`.
    """
    import boto3
    from botocore.stub import Stubber

    client = boto3.client("s3", region_name="eu-north-1", aws_access_key_id="test", aws_secret_access_key="test")
    with Stubber(client) as stubber:
        yield client, stubber
