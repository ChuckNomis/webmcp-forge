"""The manifest's optional `allow_in_frames_from` list (#126): sites that may frame the shop and still get its tools."""
import copy
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc


def manifest():
    return copy.deepcopy(json.loads((EXAMPLES_DIR / "manifest.auth.json").read_text("utf-8")))


def test_a_manifest_without_the_list_still_validates():
    assert "allow_in_frames_from" not in manifest()
    assert validate_doc("manifest", manifest()) == []


@pytest.mark.parametrize("origins", [
    [],
    ["https://partner.example"],
    ["https://partner.example", "http://localhost:8090", "https://shop.partner.example:8443"],
    ["http://127.0.0.1:34560", "http://[::1]:8000", "https://xn--e1afmkfd.example", "https://my_shop.example"],
    ["http://partner.example:8080", "https://partner.example:80", "http://partner.example:443"],   # not the default port of its scheme
    ["https://partner.example:1", "https://partner.example:65535", "http://partner.example:9999"],
])
def test_a_list_of_origins_validates(origins):
    doc = manifest()
    doc["allow_in_frames_from"] = origins
    assert validate_doc("manifest", doc) == []


@pytest.mark.parametrize("bad", [
    "https://partner.example",             # a text, not a list
    None,
    [None],
    [5],
    [""],
    ["null"],                              # a page with no origin names nobody
    ["partner.example"],                   # no scheme
    ["https://partner.example/"],          # a trailing slash never matches an origin
    ["https://partner.example/checkout"],  # a path
    ["https://partner.example?x=1"],
    ["https://partner.example#top"],
    ["ftp://partner.example"],
    ["https://partner example"],
    ["https://partner.example", "https://partner.example"],   # the same origin twice
    # Strings a browser never reports as an origin, so the loader could never match them
    ["https://Partner.Example"],            # upper case
    ["https://partner.example:443"],        # the default port of https
    ["http://partner.example:80"],          # the default port of http
    ["https://*.partner.example"],          # a wildcard
    ["https://user@partner.example"],       # a user name
    ["https://partner.example:"],           # an empty port
    ["https://partner.example:123456"],     # a port that is too long
    ["https://partner.example:65536"],      # a port past the last one
    ["https://partner.example:0"],          # port 0
    ["https://partner.example:08080"],      # a leading zero: a browser writes 8080
    ["https://partner.example:0443"],
    ["http://partner.example:080"],
    ["https://partner.example" + chr(10)],  # a newline at the end
    ["https://partner.example "],
    ["https://-partner.example"],
    ["https://partner..example"],
], ids=repr)
def test_a_list_that_is_not_origins_is_refused(bad):
    doc = manifest()
    doc["allow_in_frames_from"] = bad
    assert validate_doc("manifest", doc) != []


def test_a_draft_may_carry_the_list_inside_its_manifest():
    """A person adds it to the draft at review; the draft's schema is the manifest schema plus the draft rules."""
    draft = json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))
    assert validate_doc("scan-result", draft) == []
    draft["manifest"]["allow_in_frames_from"] = ["https://partner.example"]
    assert validate_doc("scan-result", draft) == []
    draft["manifest"]["allow_in_frames_from"] = "https://partner.example"
    assert validate_doc("scan-result", draft) != []
