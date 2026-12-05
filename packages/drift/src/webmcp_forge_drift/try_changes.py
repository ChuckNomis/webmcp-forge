"""Turn what the page watcher saw (`try_page.js`, `watchStop()`) into short lines a person can read.

The page sends raw facts, per element: the text that was added, the text that was removed, attribute flips; and per
field: its value before and after. This module (no browser) makes the sentences:

    span.cart-count: "0" -> "1"
    new text: "Added to cart" (in div.toast)
    text gone: "Loading" (in p.status)
    #Quantity-1: 1 -> 2
    details: open: (none) -> ""

The lines are capped (`MAX_LINES`), and one that is too long is cut.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

MAX_LINES = 30
MAX_LINE = 160
MAX_BOXES = 12


def _cut(text: str, limit: int = MAX_LINE) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _net(added: list[str], removed: list[str]) -> tuple[list[str], list[str]]:
    """Take away the text that was removed and added again (a flicker): what is left is the real change."""
    both = Counter(added) & Counter(removed)

    def drop(items: list[str]) -> list[str]:
        left, kept = Counter(both), []
        for text in items:
            if left[text] > 0:
                left[text] -= 1
            else:
                kept.append(text)
        return kept

    return drop(added), drop(removed)


def element_lines(item: dict[str, Any]) -> list[str]:
    label = item.get("label", "page")
    added, removed = _net(list(item.get("added", [])), list(item.get("removed", [])))
    lines: list[str] = []
    if added and removed:
        more = f" (+{max(len(added), len(removed)) - 1} more)" if max(len(added), len(removed)) > 1 else ""
        lines.append(f'{label}: "{removed[0]}" -> "{added[0]}"{more}')
    elif added:
        more = f" (+{len(added) - 1} more)" if len(added) > 1 else ""
        lines.append(f'new text: "{added[0]}" (in {label}){more}')
    elif removed:
        more = f" (+{len(removed) - 1} more)" if len(removed) > 1 else ""
        lines.append(f'text gone: "{removed[0]}" (in {label}){more}')
    lines.extend(f"{label}: {attr}" for attr in item.get("attrs", []))
    return lines


def summarize(raw: dict[str, Any] | None) -> list[str]:
    """The change lines for one tool, field changes first, capped. Empty list: nothing changed."""
    if not raw:
        return []
    lines = [f"{field['label']}: {field['before']} -> {field['after']}" for field in raw.get("fields", [])]
    for item in raw.get("elements", []):
        lines.extend(element_lines(item))
    lines = [_cut(line) for line in lines]
    if len(lines) > MAX_LINES:
        return lines[:MAX_LINES] + [f"... and {len(lines) - MAX_LINES} more changes"]
    return lines


def touches(raw: dict[str, Any] | None) -> list[str]:
    """What the tool touched, such as `input#qty: fill: 2` and `button.add: click`."""
    return [f"{t.get('what', '?')}: {t.get('text', t.get('kind', ''))}" for t in (raw or {}).get("touches", [])][:20]


def boxes(raw: dict[str, Any] | None) -> tuple[list[dict[str, Any]], int]:
    """The red boxes for the "after" picture: (rectangles in the viewport, how many changed elements are off screen)."""
    out: list[dict[str, Any]] = []
    off = 0
    if not raw:
        return out, off
    candidates = [(field.get("label", ""), [field.get("rect")]) for field in raw.get("fields", [])]
    candidates += [(item.get("label", ""), item.get("rects", [])) for item in raw.get("elements", []) if element_lines(item)]
    for label, rects in candidates:
        rects = [r for r in rects if r]
        if not rects:
            continue
        for rect in rects:
            if rect.get("off"):
                off += 1
            elif len(out) < MAX_BOXES:
                out.append({"x": rect["x"], "y": rect["y"], "w": rect["w"], "h": rect["h"], "label": _cut(label, 28)})
    return out, off
