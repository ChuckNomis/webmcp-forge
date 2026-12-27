"""Tickets #26, #27 and #28: a browser that has no WebMCP.

Short story. A visitor opens a customer's site in Safari. Safari has no `document.modelContext`.
The loader used to ask the CDN for `loader/webmcp-polyfill.js`, a file that does not exist, and Chrome
showed that 404 as a CORS error, which sent us looking in the wrong place. Now the loader stops early:
it asks for no file, says in the console (at info level, because most visitors' browsers have no WebMCP
today) why nothing happened, and sets the mode to `unsupported`.

The decision (2026-10-19): no polyfill is loaded or shipped for now. A polyfill only creates the object
in the page; an agent still has to read it, and the agents we build for run in a browser that has WebMCP.
Vendoring the MCP-B polyfill is parked until a real agent is seen reading it (see infrastructure/STATUS.md).
"""
from __future__ import annotations

import pytest
from test_loader import api_tool, console, manifest

pytestmark = pytest.mark.browser

HELLO = api_tool("hello", "GET", "/api/hello")
# A fake polyfill file at the old place, so a request for it would be answered (and noticed)
POLYFILL_ROUTE = {"/loader/webmcp-polyfill.js": (200, "text/javascript", "window.__polyfillRan = true;")}

# A site that installs its own WebMCP support a moment after the loader started (before the page's load event)
LATE_NATIVE = """<script>
  window.__lateRegistered = [];
  document.modelContext = { registerTool(tool) { window.__lateRegistered.push(tool.name); } };
</script>"""

# The older draft's name for the same object
LATE_ALIAS = """<script>
  window.__lateRegistered = [];
  navigator.modelContext = { registerTool(tool) { window.__lateRegistered.push(tool.name); } };
</script>"""

# Something (an extension, a site script) installs it 300 ms after the load event
AFTER_LOAD = """<script>
  window.__lateRegistered = [];
  addEventListener("load", () => setTimeout(() => {
    document.modelContext = { registerTool(tool) { window.__lateRegistered.push(tool.name); } };
  }, 300));
</script>"""

# What a polyfill that failed half way leaves behind: a getter that throws
THROWING_GETTER = """<script>
  Object.defineProperty(document, "modelContext", { configurable: true, get() { throw new Error("half installed"); } });
</script>"""


def paths(page) -> list[str]:
    return [path.split("?")[0] for _, path in page.site.hits]


def messages(page) -> list[str]:
    """The loader's own console lines about WebMCP being missing."""
    return [text for text in console(page, "info") if "[webmcp-forge]" in text and "document.modelContext" in text]


def test_a_browser_without_webmcp_gets_no_request_for_a_fallback_file(loader_page):
    page = loader_page(manifest(HELLO), POLYFILL_ROUTE, native=False)

    assert "/loader/webmcp-polyfill.js" not in paths(page)
    assert page.evaluate("window.__polyfillRan") is None


def test_it_does_not_even_fetch_the_manifest(loader_page):
    page = loader_page(manifest(HELLO), native=False)

    assert not any(p.startswith("/manifests/") for p in paths(page))


def test_the_mode_says_unsupported_everywhere_it_is_shown(loader_page):
    page = loader_page(manifest(HELLO), native=False)

    assert page.evaluate("window.__webmcpForgeLoader.mode") == "unsupported"
    assert page.evaluate("document.documentElement.dataset.webmcpForgeMode") == "unsupported"
    assert page.evaluate("window.__webmcpForgeLoader.siteId") == "loader-test-site"
    assert page.evaluate("window.__webmcpForgeLoader.tools") == []
    assert page.evaluate("window.__registered") == []


def test_the_console_says_what_is_wrong_and_how_to_turn_it_on(loader_page):
    page = loader_page(manifest(HELLO), native=False)

    found = messages(page)
    assert len(found) == 1
    message = found[0]
    assert "no tools" in message and "chrome://flags/#enable-webmcp-testing" in message and "loader-test-site" in message
    assert console(page, "error") == []                       # a browser without WebMCP is not a site error
    assert not [t for t in console(page, "warn") if "[webmcp-forge]" in t]   # and not a warning either: most visitors have none


def test_unregister_all_is_harmless_when_nothing_was_registered(loader_page):
    page = loader_page(manifest(HELLO), native=False)

    page.evaluate("window.__webmcpForgeLoader.unregisterAll()")

    assert page.evaluate("window.__webmcpForgeLoader.tools") == []


def test_two_loader_tags_in_a_browser_without_webmcp_give_one_message(loader_page):
    page = loader_page(manifest(HELLO), native=False, loader_tags=2)

    assert len(messages(page)) == 1


def test_a_browser_that_has_webmcp_never_sees_the_message(loader_page):
    page = loader_page(manifest(HELLO), POLYFILL_ROUTE)   # the default stub is a native modelContext

    assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
    assert page.evaluate("window.__webmcpForgeLoader.tools") == ["hello"]
    assert messages(page) == []
    assert "/loader/webmcp-polyfill.js" not in paths(page)


def test_support_that_the_site_adds_before_the_page_has_loaded_is_still_used(loader_page):
    """The site's own polyfill may arrive after the loader started but before the load event."""
    page = loader_page(manifest(HELLO), native=False, body=LATE_NATIVE)

    page.wait_for_function("window.__lateRegistered.length > 0", timeout=5000)
    assert page.evaluate("window.__lateRegistered") == ["hello"]
    assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"   # "native" = the page's own modelContext
    assert messages(page) == []


def test_the_older_navigator_alias_is_used_too(loader_page):
    page = loader_page(manifest(HELLO), native=False, body=LATE_ALIAS)

    page.wait_for_function("window.__lateRegistered.length > 0", timeout=5000)
    assert page.evaluate("window.__lateRegistered") == ["hello"]


def test_support_that_arrives_a_moment_after_the_load_event_is_still_used(loader_page):
    """An extension may inject its object after load; the loader keeps looking for modelContextWaitMs."""
    page = loader_page(manifest(HELLO), native=False, body=AFTER_LOAD, options={"modelContextWaitMs": 3000})

    page.wait_for_function("window.__lateRegistered.length > 0", timeout=5000)
    assert page.evaluate("window.__lateRegistered") == ["hello"]
    assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
    assert messages(page) == []


def test_the_default_wait_is_long_enough_for_a_late_extension(loader_page):
    """No option given: 300 ms after load is inside the default 1000 ms."""
    page = loader_page(manifest(HELLO), native=False, body=AFTER_LOAD)

    page.wait_for_function("window.__lateRegistered.length > 0", timeout=5000)
    assert page.evaluate("window.__lateRegistered") == ["hello"]


def test_support_that_arrives_after_the_wait_is_over_is_not_used(loader_page):
    page = loader_page(manifest(HELLO), native=False, body=AFTER_LOAD, options={"modelContextWaitMs": 0})

    assert page.evaluate("window.__webmcpForgeLoader.mode") == "unsupported"
    page.wait_for_timeout(700)                                  # it arrives now, too late
    assert page.evaluate("window.__lateRegistered") == []
    assert len(messages(page)) == 1


def test_a_half_installed_polyfill_counts_as_no_webmcp_not_as_a_site_error(loader_page):
    page = loader_page(manifest(HELLO), native=False, body=THROWING_GETTER, options={"modelContextWaitMs": 0})

    assert page.evaluate("window.__webmcpForgeLoader.mode") == "unsupported"
    assert console(page, "error") == []
    assert len(messages(page)) == 1
