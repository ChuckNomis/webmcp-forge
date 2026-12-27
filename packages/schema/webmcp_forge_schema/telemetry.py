"""The beacon hosts (analytics, error and ad pings), shared by the scanner, the explorer and the agent's validator.

The explorer calls a write to one a passive ping (#313), webmcp-forge-replay calls it the page's own (#464), and the
agent's validator does not count it as a click's write (#552). They live here so all three agree.
"""
from __future__ import annotations

from urllib.parse import urlsplit

# Not a whole service domain: sentry.io and datadoghq.com also take real writes (user feedback, a new dashboard),
# intercom.io sends chat messages; those writes stay counted. No Sentry host at all: its feedback widget sends what
# the user typed through the same ingest envelope.
TELEMETRY_HOST_SUFFIXES = (
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "api.segment.io",
    "api-js.mixpanel.com",
    "browser-intake-datadoghq.com",
    "bf.dynatrace.com",  # the Dynatrace beacon (#368); dynatrace.com itself also serves its own app
    "analytics.tiktok.com",  # the TikTok pixel; tiktok.com itself takes real writes
    "analytics.getlimy.ai",  # an AI-visibility pixel
)

# (host suffix, path prefix) pairs. All telemetry today: the Facebook pixel and the Google beacons
# (GA4, Ads, Merchant Center, #315). By path, because these hosts also serve real pages and writes.
TELEMETRY_HOST_PATHS = (
    ("facebook.com", "/tr"),
    ("google.com", "/g/collect"),   # also analytics.google.com
    ("google.com", "/ccm/collect"),
    ("google.com", "/pagead/1p-conversion"),
    ("merchant-center-analytics.goog", "/mc/collect"),
    ("googleadservices.com", "/pagead/conversion"),
    # Not a beacon: the Google Maps widget asks what its view shows when a page moves the map. It reads only.
    ("maps.googleapis.com", "/$rpc/google.internal.maps.mapsjs.v1.MapsJsInternalService/GetViewportInfo"),
)


def analytics_host(url: str) -> bool:
    """A beacon host from the lists above (#313: not every noise host of the scanner, nor its read rules)."""
    parts = urlsplit(url)
    host, path = (parts.hostname or "").lower(), parts.path
    if any(host == s or host.endswith("." + s) for s in TELEMETRY_HOST_SUFFIXES):
        return True
    return any((host == h or host.endswith("." + h)) and (path == p or path.startswith(p + "/"))
               for h, p in TELEMETRY_HOST_PATHS)
