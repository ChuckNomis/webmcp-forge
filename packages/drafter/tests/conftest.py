import copy
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR


def _load(name):
    return json.loads((EXAMPLES_DIR / name).read_text("utf-8"))


@pytest.fixture
def site_map():
    return copy.deepcopy(_load("site-map.restful-booker.json"))


@pytest.fixture
def example_result():
    return copy.deepcopy(_load("scan-result.restful-booker.json"))
