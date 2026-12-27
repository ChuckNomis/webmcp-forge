"""ChromeProcess starts its own Chrome and kills only that Chrome."""
from __future__ import annotations

import os
import socket
import urllib.request
from urllib.parse import urlparse

import pytest

from webmcp_forge_explorer.browser import ChromeProcess

pytestmark = pytest.mark.browser


def _port_closed(url: str) -> bool:
    port = urlparse(url).port
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) != 0


def test_chrome_starts_and_closes():
    chrome = ChromeProcess()
    with chrome as url:
        with urllib.request.urlopen(url + "/json/version", timeout=5) as r:
            assert r.status == 200
        profile = chrome.profile_dir
        assert os.path.isdir(profile)
    assert _port_closed(url)
    assert not os.path.exists(profile)


def test_close_kills_chrome_even_after_error():
    chrome = ChromeProcess()
    url = None
    with pytest.raises(RuntimeError):
        with chrome as url:
            raise RuntimeError("boom")
    assert _port_closed(url)
    assert not os.path.exists(chrome.profile_dir)


def test_works_next_to_the_shared_playwright(explorer_browser):
    """The session fixture already holds a sync Playwright on this thread."""
    with ChromeProcess() as url:
        with urllib.request.urlopen(url + "/json/version", timeout=5) as r:
            assert r.status == 200
