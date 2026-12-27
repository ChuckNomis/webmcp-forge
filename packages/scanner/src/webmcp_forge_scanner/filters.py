from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from webmcp_forge_schema.telemetry import TELEMETRY_HOST_PATHS, TELEMETRY_HOST_SUFFIXES  # noqa: F401 (re-exported)

NOISE_RESOURCE_TYPES = frozenset({"image", "font", "stylesheet", "media", "manifest", "other"})

# Host suffixes matched on whole labels, never as substrings.
NOISE_HOST_SUFFIXES = (
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "segment.io",
    "segment.com",
    "mixpanel.com",
    "sentry.io",
    "datadoghq.com",
    "browser-intake-datadoghq.com",
    "hotjar.com",
    "hotjar.io",
    "connect.facebook.net",
    "intercom.io",
    "intercomcdn.com",
    "dynatrace.com",
    "analytics.tiktok.com",  # the TikTok pixel
    "analytics.getlimy.ai",  # an AI-visibility pixel
)

# The beacon hosts among them (analytics, error and ad pings, #313) live in webmcp_forge_schema.telemetry (#552: the
# agent's validator reads them too).
NOISE_HOST_PATHS = TELEMETRY_HOST_PATHS


def _host_matches(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith("." + suffix)


def _path_matches(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def is_noise(url: str, resource_type: str) -> bool:
    if resource_type in NOISE_RESOURCE_TYPES:
        return True
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path
    if any(_host_matches(host, s) for s in NOISE_HOST_SUFFIXES):
        return True
    if any(_host_matches(host, h) and _path_matches(path, p) for h, p in NOISE_HOST_PATHS):
        return True
    if any(k == "_rsc" for k, _ in parse_qsl(parts.query, keep_blank_values=True)):
        return True
    return (
        path.startswith("/_next/data/")
        or path.endswith("/__data.json")
        or path.endswith("/_payload.json")
    )
