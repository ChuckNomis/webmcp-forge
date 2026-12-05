"""Shared selector rules for the scanner and the agent (they never import each other)."""
import re

_QUOTED = re.compile(r'"(?:\\.|[^"\\])*"' + r"|'(?:\\.|[^'\\])*'")
_BRACKETED = re.compile(r"\[[^\]]*\]")

# Playwright-only syntax, or positional syntax that breaks when siblings change.
# Tested against the selector with quoted strings and attribute contents removed.
_NOT_CSS = re.compile(
    r"""
    >>
  | :(?:has-text|has-not-text|text|text-is|text-matches|visible|light|nth-[a-z-]+
        |right-of|left-of|above|below|near)\b
  | (?<![\w-])(?:text|css|xpath|id|nth|role)\s*=
    """,
    re.VERBOSE | re.IGNORECASE,
)


_NTH_ARG = r"\s*(?:odd|even|[-+]?\d*n\s*(?:[-+]\s*\d+)?|[-+]?\d+)\s*"   # (2), (odd), (2n+1); not (1 of #id)
_PART = rf"[a-z][a-z0-9-]*(?::nth-(?:of-type|child)\({_NTH_ARG}\))*"
_POSITION_PATH = re.compile(rf"{_PART}(?:\s*>\s*{_PART}|\s+{_PART})*", re.IGNORECASE)


def split_shadow(selector: str) -> list[str]:
    """#690: the parts of a selector, cut at each `>>>`. Each `>>>` goes into the open shadow root of what the part
    before it found (`promo-widget >>> [name="coupon"]`), as the loader runs it (#560). Inside quotes, brackets or a
    `/* comment */` it is text. The same rules as the loader's `shadowParts` (a node test in the scanner keeps them
    equal); the parts keep their spaces, and a selector with no `>>>` is one part."""
    if ">>>" not in selector:
        return [selector]
    parts: list[str] = []
    start, quote, depth, i = 0, "", 0, 0
    while i < len(selector):
        c = selector[i]
        if c == "\\":
            i += 1
        elif quote:
            if c == quote:
                quote = ""
        elif c == "/" and selector[i + 1:i + 2] == "*":
            end = selector.find("*/", i + 2)
            i = len(selector) if end < 0 else end + 1
        elif c in "\"'":
            quote = c
        elif c == "[":
            depth += 1
        elif c == "]":
            depth = max(0, depth - 1)
        elif depth == 0 and selector.startswith(">>>", i):
            parts.append(selector[start:i])
            start, i = i + 3, i + 2
        i += 1
    return [*parts, selector[start:]]


def is_position_path(selector: str) -> bool:
    """#530: True when the selector is only tag names and positions (`div > div:nth-of-type(2) > button`):
    no id, class or attribute names the element, so a small change of the page can make it find nothing.
    With `>>>` (#690), every part must be only tag names and positions, and one part must have a position."""
    parts = [p.strip() for p in split_shadow(selector)]
    return any(":nth-" in p.lower() for p in parts) and all(_POSITION_PATH.fullmatch(p) for p in parts)


def _pure_part(selector: str) -> bool:
    s = selector.strip()
    if not s or s.lower().startswith("html") or s.startswith(("//", "..", "(//")):
        return False
    bare = _BRACKETED.sub("[]", _QUOTED.sub('""', s))
    return _NOT_CSS.search(bare) is None


def is_pure_css(selector: str) -> bool:
    """True when `document.querySelector` can run the selector and it is not positional.

    Rejects the Playwright-only forms (see schema/README.md), positional pseudos
    (any `:nth-*`), DOM paths (anything starting with `html`) and XPath / parent paths.
    Quoted attribute values are ignored, so `[aria-label="a text= b"]` is accepted.
    A selector with `>>>` (#690: into open shadow roots, as the loader runs it) is pure when every part is,
    and no part is empty or starts with a combinator (`a >>>> b` is Playwright's `>>` chain).
    """
    parts = split_shadow(selector)
    if len(parts) > 1 and any(p.strip()[:1] in ("", ">", "+", "~") for p in parts):
        return False
    return all(_pure_part(p) for p in parts)
