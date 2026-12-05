from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class ElementInfo:
    tag: str
    text: str
    attrs: Mapping[str, str]
    role: str | None = None
    href: str | None = None
    form_method: str | None = None
    form_has_password: bool = False
    # Names developers gave the control and its children (class, id, name, data-*, an SVG
    # <use href="#icon-...">), joined with " | ". Read only by the second opinion in risk.py.
    code_names: str = ""


@dataclass(frozen=True)
class FormInfo:
    method: str | None
    native: bool
    field_types: tuple[str, ...]
    field_names: tuple[str, ...]
    submit_text: str
    kind_hint: str
