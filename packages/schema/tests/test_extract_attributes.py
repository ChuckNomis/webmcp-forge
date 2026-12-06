"""#735: an extract step may name attributes to read with the text of each element.

Short story: a motorbike shop's model cards show "Ridge 500" but keep the id the compare call needs in `data-id="6384"`.
`{"op": "extract", "selector": "a.card", "attributes": ["data-id"]}` gives the agent both. Only data-* and href
are allowed (the schema), and never a name that may hold a secret (`secret_attribute_errors`, and the loader).
"""
import copy
import json
import re

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc
from webmcp_forge_schema.extract_attributes import SECRET_ATTR, secret_attribute_errors

LOADER_DOM = EXAMPLES_DIR.parents[2] / "loader" / "src" / "11-dom.js"


def manifest(step):
    doc = copy.deepcopy(json.loads((EXAMPLES_DIR / "manifest.auth.json").read_text("utf-8")))
    doc["tools"].append({"name": "list_models", "description": "Each model's name and id.",
                         "input_schema": {"type": "object", "properties": {}, "required": []},
                         "annotations": {"readOnlyHint": True}, "consequential": False,
                         "action": {"type": "dom_simulation", "steps": [step]}})
    return doc


@pytest.mark.parametrize("names", [["data-id"], ["data-id", "data-title", "href"], ["data-x.y:z_1"]])
def test_data_and_href_attributes_validate(names):
    assert validate_doc("manifest", manifest({"op": "extract", "selector": "a.card", "attributes": names})) == []


@pytest.mark.parametrize("names", [[], ["id"], ["style"], ["onclick"], ["Data-Id"], ["data-"], ["data-id", "data-id"],
                                   ["data-a", "data-b", "data-c", "data-d", "data-e", "data-f"]])
def test_other_attributes_do_not_validate(names):
    assert validate_doc("manifest", manifest({"op": "extract", "selector": "a.card", "attributes": names})) != []


def test_only_an_extract_step_names_attributes():
    assert validate_doc("manifest", manifest({"op": "click", "selector": "a.card", "attributes": ["data-id"]})) != []


@pytest.mark.parametrize("name", ["data-token", "data-csrf", "data-xsrf-value", "data-nonce", "data-session-id",
                                  "data-api-key", "data-api_key", "data-secret", "data-password", "data-jwt",
                                  "data-authorization", "data-cookie", "data-private-key", "data-signature",
                                  "data-passphrase", "data-credentials"])
def test_a_secret_like_name_is_an_error(name):
    tool = manifest({"op": "extract", "selector": "a.card", "attributes": ["data-id", name]})["tools"][-1]
    assert secret_attribute_errors(tool) == [f"list_models: step 1 reads the attribute {name}, whose name says it "
                                             f"may hold a secret; read another attribute or remove it"]


@pytest.mark.parametrize("name", ["data-id", "data-title", "data-author", "data-key", "data-price", "href"])
def test_a_plain_name_is_not_an_error(name):
    tool = manifest({"op": "extract", "selector": "a.card", "attributes": [name]})["tools"][-1]
    assert secret_attribute_errors(tool) == []


def test_the_loader_refuses_the_same_names():
    loader = LOADER_DOM.read_text("utf-8")
    assert re.search(r"const SECRET_ATTR = /(.+)/;", loader).group(1) == SECRET_ATTR.pattern
