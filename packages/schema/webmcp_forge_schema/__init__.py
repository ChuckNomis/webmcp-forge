"""JSON schemas and validation for the WebMCP Forge packages contracts."""

import json
from pathlib import Path
from typing import Literal

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

Kind = Literal["site-map", "scan-result", "manifest", "site-record"]

PACKAGE_DIR = Path(__file__).parent
EXAMPLES_DIR = PACKAGE_DIR.parent / "examples"


def load_schema(kind: Kind) -> dict:
    path = PACKAGE_DIR / f"{kind}.schema.json"
    if not path.exists():
        raise FileNotFoundError(f"no schema for kind {kind!r}: {path}")
    return json.loads(path.read_text("utf-8"))


def _registry() -> Registry:
    """Registry holding every schema by its $id so cross-file $refs resolve offline."""
    registry = Registry()
    for path in PACKAGE_DIR.glob("*.schema.json"):
        schema = json.loads(path.read_text("utf-8"))
        registry = registry.with_resource(
            schema["$id"], Resource.from_contents(schema, default_specification=DRAFT202012)
        )
    return registry


def validate_doc(kind: Kind, doc: dict) -> list[str]:
    """Return a list of "<json path>: <message>" strings; empty means valid."""
    validator = Draft202012Validator(load_schema(kind), registry=_registry())
    errors = sorted(validator.iter_errors(doc), key=lambda e: e.json_path)
    return [f"{e.json_path}: {e.message}" for e in errors]
