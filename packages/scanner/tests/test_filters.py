import pytest

from webmcp_forge_scanner.filters import is_noise


@pytest.mark.parametrize(
    ("url", "resource_type", "expected"),
    [
        ("https://www.google-analytics.com/g/collect?v=2", "fetch", True),
        ("https://api.segment.io/v1/t", "xhr", True),
        ("https://o42.ingest.sentry.io/api/1/envelope/", "fetch", True),
        ("https://browser-intake-datadoghq.com/api/v2/rum", "fetch", True),
        ("https://www.facebook.com/tr?id=1", "image", True),
        ("https://www.facebook.com/tr?id=1", "fetch", True),
        ("https://www.facebook.com/api/graphql", "fetch", False),
        ("https://evilfacebook.com/tr", "fetch", False),
        ("http://localhost:3003/logo.png", "image", True),
        ("http://localhost:3003/product/1?_rsc=abc", "fetch", True),
        ("http://localhost:3003/_next/data/build/x.json", "fetch", True),
        ("http://localhost:3003/x/__data.json", "fetch", True),
        ("http://localhost:3003/x/_payload.json", "fetch", True),
        ("http://localhost:3003/api/room", "fetch", False),
        ("http://localhost:3003/api/room", "xhr", False),
        ("http://localhost:3003/app.js", "script", False),
        ("https://api.stripe.com/v1/tokens", "fetch", False),
        ("https://notsentry.io.example.com/api", "fetch", False),
        ("https://evilsentry.io/api", "fetch", False),
        # #368: the Dynatrace beacon (567 of 1473 records on Lakeside run 5)
        ("https://bf12345abc.bf.dynatrace.com/bf?type=js3", "xhr", True),
        ("https://bf12345abc.bf.dynatrace.com/bf", "fetch", True),
        ("https://notdynatrace.com/bf", "fetch", False),
    ],
)
def test_is_noise(url, resource_type, expected):
    assert is_noise(url, resource_type) is expected


OLD_NOISE = {"google-analytics.com", "googletagmanager.com", "doubleclick.net", "segment.io", "segment.com",
             "mixpanel.com", "sentry.io", "datadoghq.com", "browser-intake-datadoghq.com", "hotjar.com",
             "hotjar.io", "connect.facebook.net", "intercom.io", "intercomcdn.com", "dynatrace.com", "analytics.tiktok.com",
             "analytics.getlimy.ai"}


def test_telemetry_hosts_are_noise_and_noise_is_unchanged():
    """#313: the explorer's beacon hosts are all dropped as noise; the noise lists stay as they were."""
    from webmcp_forge_scanner.filters import NOISE_HOST_PATHS, NOISE_HOST_SUFFIXES, TELEMETRY_HOST_SUFFIXES
    assert set(NOISE_HOST_SUFFIXES) == OLD_NOISE and len(NOISE_HOST_SUFFIXES) == 17
    assert NOISE_HOST_PATHS[0] == ("facebook.com", "/tr") and len(NOISE_HOST_PATHS) == 7
    assert all(is_noise(f"https://x.{h}/collect", "fetch") for h in TELEMETRY_HOST_SUFFIXES)


GOOGLE_BEACONS = (   # #315: seen on every demostore page load
    "https://analytics.google.com/g/collect?v=2&tid=G-X",
    "https://www.google.com/g/collect?v=2",
    "https://www.google.com/ccm/collect?en=page_view",
    "https://www.google.com/pagead/1p-conversion/123456789/?random=1",
    "https://www.merchant-center-analytics.goog/mc/collect?v=1",
    "https://www.googleadservices.com/pagead/conversion/123456789/?label=x",
)


def test_google_beacons_are_noise_but_google_itself_is_not():
    assert all(is_noise(u, "fetch") for u in GOOGLE_BEACONS)
    for url in ("https://accounts.google.com/o/oauth2/auth", "https://www.google.com/search?q=x",
                "https://analytics.google.com/analytics/web/", "https://www.google.com/recaptcha/api2/reload",
                "https://www.google.com/g/collector", "https://notgoogle.com/g/collect"):
        assert not is_noise(url, "fetch"), url


def test_the_dynatrace_beacon_is_telemetry_for_the_explorer():
    """#368: the explorer imports the same list, so a POST /bf to Dynatrace is a passive ping there."""
    from webmcp_forge_scanner.filters import TELEMETRY_HOST_SUFFIXES
    assert "bf.dynatrace.com" in TELEMETRY_HOST_SUFFIXES and "dynatrace.com" not in TELEMETRY_HOST_SUFFIXES


def _item(url, trigger="page_load:p1", method="GET"):
    return {"url": url, "method": method, "triggered_by": trigger}


def test_a_static_json_file_of_the_app_is_kept_once_in_a_scan():
    """#368: each Lakeside page loaded /assets/i18n/he.json again (about 250 copies in run 5)."""
    from webmcp_forge_scanner.traffic import _repeat_static_file
    origin, kept = ("https", "www.example.test"), set()
    he = "https://www.example.test/assets/i18n/he.json"
    assert _repeat_static_file(_item(he), origin, kept) is False  # the first copy is kept
    assert _repeat_static_file(_item(he, "page_load:p2"), origin, kept) is True
    assert _repeat_static_file(_item(he, "page_load:p9"), origin, kept) is True


def test_only_a_page_load_of_a_plain_static_json_file_of_the_site_is_dropped():
    from webmcp_forge_scanner.traffic import _repeat_static_file
    origin = ("https", "www.example.test")
    for item in (_item("https://www.example.test/assets/i18n/he.json?v=2"),  # a query
                 _item("https://api2.example.test/assets/i18n/he.json"),     # another host
                 _item("https://www.example.test/api/assets/x.json"),         # not below /assets/
                 _item("https://www.example.test/assets/app.js"),             # not .json
                 _item("https://www.example.test/assets/i18n/he.json", method="POST"),
                 _item("https://www.example.test/assets/i18n/he.json", "action:a1"),  # a click's copy
                 _item("https://www.example.test/assets/i18n/he.json", "form:f1")):   # a submit's copy
        kept = {"https://www.example.test/assets/i18n/he.json", item["url"]}
        assert _repeat_static_file(item, origin, kept) is False, item
