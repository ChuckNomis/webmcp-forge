"""The manifest's optional `auth` block and `request.auth` (loader slice 5)."""
import copy
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc


def example():
    return copy.deepcopy(json.loads((EXAMPLES_DIR / "manifest.auth.json").read_text("utf-8")))


def test_the_auth_example_validates():
    assert validate_doc("manifest", example()) == []


def test_a_manifest_without_auth_still_validates():
    doc = example()
    del doc["auth"]
    for tool in doc["tools"]:
        tool["action"]["request"].pop("auth")
    assert validate_doc("manifest", doc) == []


# One block per way a site keeps its pass (see docs/plans/2026-10-18-loader-session-field-draft.md)
VALID_BLOCKS = {
    "endpoint with a csrf header (silver)": {
        "token": {"from": "request", "method": "POST", "path": "/api/auth/token", "read": {"json": "access_token"},
                  "csrf": {"from": "meta", "name": "csrf-token", "send_as": "header", "key": "X-CSRF-Token"}},
        "send": {"header": "Authorization", "prefix": "Bearer "},
    },
    "pass in a response header": {
        "token": {"from": "request", "method": "GET", "path": "/token", "read": {"header": "X-Auth-Token"}},
        "send": {"header": "X-Auth-Token"},
    },
    "pass in localStorage as JSON, API on another origin": {
        "token": {"from": "local_storage", "name": "sb-auth-token", "json": "data.access_token"},
        "send": {"header": "Authorization", "prefix": "Bearer "},
        "send_to": ["https://api.example.com"],
    },
    "pass in a cookie": {"token": {"from": "cookie", "name": "access_token"}, "send": {"header": "Authorization", "prefix": "Token "}},
    "pass in a meta tag, api key header": {"token": {"from": "meta", "name": "api-key"}, "send": {"header": "X-Api-Key", "prefix": ""}},
    "pass in sessionStorage, renewed on 401 and 403": {
        "token": {"from": "session_storage", "name": "jwt"}, "send": {"header": "Authorization"}, "renew_on": [401, 403]},
}


@pytest.mark.parametrize("name", VALID_BLOCKS)
def test_each_way_to_keep_a_pass_validates(name):
    doc = example()
    doc["auth"] = copy.deepcopy(VALID_BLOCKS[name])
    assert validate_doc("manifest", doc) == [], name


def _set(path, value):
    def mutate(doc):
        node = doc
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
    return mutate


BAD = {
    "unknown field in auth": _set(["auth", "login"], True),
    "token missing": lambda d: d["auth"].pop("token"),
    "send missing": lambda d: d["auth"].pop("send"),
    "unknown token source": _set(["auth", "token"], {"from": "url", "name": "t"}),
    "request source with a cross-origin path": _set(["auth", "token", "path"], "//evil.example/token"),
    "request source with a PUT": _set(["auth", "token", "method"], "PUT"),
    "request source without read": lambda d: d["auth"]["token"].pop("read"),
    "read with two ways": _set(["auth", "token", "read"], {"json": "t", "header": "X-T"}),
    "json path with a space": _set(["auth", "token", "read"], {"json": "a b"}),
    "json path with an empty part": _set(["auth", "token", "read"], {"json": "a..b"}),
    "header name with a colon": _set(["auth", "send", "header"], "X-A: b"),
    "prefix with a line break": _set(["auth", "send", "prefix"], "Bearer \r\nX-Evil: 1"),
    "prefix with a NUL": _set(["auth", "send", "prefix"], "Bearer \x00"),
    "prefix with a non-ASCII letter": _set(["auth", "send", "prefix"], "Bearer \u0100"),
    "prefix ending in a line feed": _set(["auth", "send", "prefix"], "Bearer " + chr(10)),
    "header name ending in a line feed": _set(["auth", "send", "header"], "X-Api-Key" + chr(10)),
    "renew_on 200": _set(["auth", "renew_on"], [200]),
    "renew_on empty": _set(["auth", "renew_on"], []),
    "send_to with a path": _set(["auth", "send_to"], ["https://api.example.com/v1"]),
    "send_to not an origin": _set(["auth", "send_to"], ["api.example.com"]),
    "extra header without a value": lambda d: d["auth"]["extra_headers"][0].pop("value"),
    "extra header method PURGE": _set(["auth", "extra_headers", 0, "on_methods"], ["PURGE"]),
    "request.auth not a boolean": lambda d: d["tools"][0]["action"]["request"].update(auth="yes"),
}


@pytest.mark.parametrize("name", BAD)
def test_bad_auth_is_rejected(name):
    doc = example()
    BAD[name](doc)
    assert validate_doc("manifest", doc) != [], name
