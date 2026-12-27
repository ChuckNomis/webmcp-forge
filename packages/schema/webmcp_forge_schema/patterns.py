r"""An input pattern whose shape can freeze the visitor's page (#229).

Example: the loader checks an agent's input against its tool's `input_schema.pattern` in the visitor's page. The
pattern `^(a+)+$` checked against "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa!" takes the browser billions of steps, and the page
is frozen meanwhile (a regex cannot be stopped halfway). So such a pattern is never published (`webmcp-forge-publish`) and
never run (the loader's `riskyPattern`, kept the same as this file by loader-tests/fixtures/pattern-cases.json).

The rule. A group that repeats (`+`, `*`, `{2,}`, `{3}`: it can match more than once) is risky when
- its top level is a choice: `(a|ab)+` ("choice"), or
- it holds a part whose count can vary (`+`, `*`, `?`, `{1,3}`, or a group with a choice in it): `(a+)+` ("nested"),
  unless the group starts or ends with one required plain character that no such part can match:
  `([\w-]+\.)+` from e-mail patterns is fine, each round must end on the dot, so a text splits into rounds one way.
A part this check cannot read (a `\p{...}` class, a back-reference, a group inside) is taken as able to match any
character, so it errs on the side of "risky". Groups nested more than 50 deep are not read at all ("deep"). A
pattern it cannot read is "unreadable": never called safe (the loader runs only what this check can read).

Not caught: a shape that is slow but not endless, such as `\d+\d+$` on a very long text (the time grows with the
square of the length, not exponentially).
"""
from __future__ import annotations

import math
import re
from typing import Any

REASONS = {
    "nested": "repeats a part whose count can vary, like (a+)+, so it can freeze the page",
    "choice": "repeats a choice, like (a|ab)+, so it can freeze the page",
    "deep": "nests groups more than 50 deep, too deep to check",
    "unreadable": "uses syntax this check cannot read, so its shape cannot be checked",
}

# Groups nested deeper than this are not read at all: the pattern is "deep" (a reader that follows thousands of
# levels runs out of stack, and a pattern no person writes is not worth the risk)
MAX_GROUP_DEPTH = 50

# The places the loader checks (checkValue in webmcp-forge-loader.js): the input, its properties and items, 8 levels deep
MAX_DEPTH = 8

# JavaScript's \s (WhiteSpace and LineTerminator) and the line ends a "." does not match, as character codes
_WHITESPACE = {chr(c) for c in (0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029,
                                0x202F, 0x205F, 0x3000, 0xFEFF)}
_LINE_END = {chr(c) for c in (0x0A, 0x0D, 0x2028, 0x2029)}
_HEX = re.compile("[0-9a-fA-F]+")
_COUNT = re.compile("([0-9]+)(,?)([0-9]*)")
_MODIFIERS = re.compile(r"\?[ims]*(?:-[ims]+)?:")


class _Unreadable(Exception):
    pass


class _TooDeep(Exception):
    pass


def _in_shorthand(letter: str, ch: str) -> bool:
    low = letter.lower()
    hit = ("0" <= ch <= "9") if low == "d" else (ch.isascii() and (ch.isalnum() or ch == "_")) if low == "w" else ch in _WHITESPACE
    return hit != letter.isupper()


class _Parser:
    """A small reader of a JavaScript (unicode mode) pattern: just enough to see its groups and counts."""

    def __init__(self, source: str) -> None:
        self.s = source
        self.i = 0
        self.depth = 0

    def peek(self, k: int = 0) -> str:
        return self.s[self.i + k] if self.i + k < len(self.s) else ""

    def alts(self) -> list[list[dict]]:
        out = [self.seq()]
        while self.peek() == "|":
            self.i += 1
            out.append(self.seq())
        return out

    def seq(self) -> list[dict]:
        items = []
        while self.i < len(self.s) and self.peek() not in "|)":
            item = self.atom()
            self.count(item)
            items.append(item)
        return items

    def escape_char(self) -> str:
        """The character of an escape that stands for one (after the backslash), or raises _Unreadable."""
        c = self.peek()
        self.i += 1
        if c in "ux":
            if c == "u" and self.peek() == "{":
                end = self.s.find("}", self.i)
                if end < 0:
                    raise _Unreadable
                text, self.i = self.s[self.i + 1:end], end + 1
            else:
                size = 4 if c == "u" else 2
                text, self.i = self.s[self.i:self.i + size], self.i + size
                if len(text) != size:
                    raise _Unreadable
            if not _HEX.fullmatch(text) or int(text, 16) > 0x10FFFF:
                raise _Unreadable
            return chr(int(text, 16))
        if c == "c":
            self.i += 1
            return chr(ord(self.s[self.i - 1]) % 32) if self.i <= len(self.s) else ""
        return {"t": "\t", "n": "\n", "r": "\r", "v": "\v", "f": "\f", "0": "\0"}.get(c, c)

    def atom(self) -> dict:
        c = self.peek()
        self.i += 1
        if c == "(":
            self.depth += 1
            if self.depth > MAX_GROUP_DEPTH:
                raise _TooDeep
            if self.s.startswith("?<=", self.i) or self.s.startswith("?<!", self.i):
                self.i += 3
            elif self.s.startswith("?<", self.i):
                end = self.s.find(">", self.i)
                if end < 0:
                    raise _Unreadable
                self.i = end + 1
            elif self.peek() == "?" and self.peek(1) in ":=!":
                self.i += 2
            elif self.peek() == "?" and (m := _MODIFIERS.match(self.s, self.i)):
                self.i = m.end()                                # (?i:...), (?-m:...): a group with its own flags
            alts = self.alts()
            if self.peek() != ")":
                raise _Unreadable
            self.i += 1
            self.depth -= 1
            return {"kind": "group", "alts": alts}
        if c in ")*+?{}]":                                      # unicode mode: nothing to repeat, a lone bracket
            raise _Unreadable
        if c == "[":
            return self.char_class()
        if c == ".":
            return {"kind": "set", "parts": [("line",)], "negated": True}
        if c in "^$":
            return {"kind": "zero"}
        if c == "\\":
            e = self.peek()
            if e == "":
                raise _Unreadable
            if e in "dDwWsS":
                self.i += 1
                return {"kind": "set", "parts": [("short", e)], "negated": False}
            if e in "bB":
                self.i += 1
                return {"kind": "zero"}
            if e in "pP":
                self.i += 1
                if self.peek() == "{":
                    end = self.s.find("}", self.i)
                    if end < 0:
                        raise _Unreadable
                    self.i = end + 1
                return {"kind": "set", "parts": [("unknown",)], "negated": False}
            if e == "k" or ("1" <= e <= "9"):
                self.i += 1
                if e == "k" and self.peek() == "<":
                    end = self.s.find(">", self.i)
                    if end < 0:
                        raise _Unreadable
                    self.i = end + 1
                while "0" <= self.peek() <= "9":
                    self.i += 1
                return {"kind": "unknown"}
            return {"kind": "char", "char": self.escape_char()}
        return {"kind": "char", "char": c}

    def char_class(self) -> dict:
        negated = self.peek() == "^"
        if negated:
            self.i += 1
        parts: list[tuple] = []
        while True:
            c = self.peek()
            if c == "":
                raise _Unreadable
            self.i += 1
            if c == "]":
                return {"kind": "set", "parts": parts, "negated": negated}
            if c == "\\":
                e = self.peek()
                if e in "dDwWsS":
                    self.i += 1
                    parts.append(("short", e))
                    continue
                if e in "pP":
                    self.i += 1
                    if self.peek() == "{":
                        end = self.s.find("}", self.i)
                        if end < 0:
                            raise _Unreadable
                        self.i = end + 1
                    parts.append(("unknown",))
                    continue
                low = "\b" if e == "b" else None
                if low is not None:
                    self.i += 1
                else:
                    low = self.escape_char()
            else:
                low = c
            if self.peek() == "-" and self.peek(1) not in ("]", ""):
                self.i += 1
                h = self.peek()
                self.i += 1
                if h == "\\":
                    if self.peek() in "dDwWsSpP":          # a range to a class: not a range, read loosely
                        parts.append(("unknown",))
                        self.i += 1
                        continue
                    h = self.escape_char()
                parts.append(("range", low, h))
            else:
                parts.append(("range", low, low))

    def count(self, item: dict) -> None:
        c = self.peek()
        lo, hi = 1, 1
        if c == "*":
            lo, hi = 0, None
        elif c == "+":
            lo, hi = 1, None
        elif c == "?":
            lo, hi = 0, 1
        elif c == "{":
            end = self.s.find("}", self.i)
            m = _COUNT.fullmatch(self.s[self.i + 1:end] if end > 0 else "")
            if not m:
                raise _Unreadable                               # unicode mode: a "{" that is not a count
            lo, hi = _number(m[1]), (_number(m[3]) if m[3] else (None if m[2] else _number(m[1])))
            self.i = end
        else:
            item["min"], item["max"] = 1, 1
            return
        self.i += 1
        if self.peek() == "?":                                  # lazy: the same count
            self.i += 1
        item["min"], item["max"] = lo, hi


def _number(digits: str) -> float:
    """A count; a very long one is taken as no limit (int() refuses more than 4,300 digits)."""
    return int(digits) if len(digits) <= 15 else math.inf


def _varies(item: dict) -> bool:
    return item["max"] is None or item["max"] > item["min"]


def _repeats(item: dict) -> bool:
    return item["max"] is None or item["max"] > 1


def _varying_parts(seq: list[dict]) -> list[dict]:
    out = []
    for item in seq:
        if item["kind"] == "group":
            if _varies(item) or len(item["alts"]) > 1:
                out.append(item)
            for alt in item["alts"]:
                out += _varying_parts(alt)
        elif _varies(item):
            out.append(item)
    return out


def _can_match(item: dict, ch: str) -> bool:
    if item["kind"] == "char":
        return item["char"] == ch
    if item["kind"] != "set":
        return True                                             # a group, a back-reference: anything
    hit = False
    for part in item["parts"]:
        if part[0] == "unknown":
            return True
        if part[0] == "line":
            hit = hit or ch in _LINE_END
        elif part[0] == "short":
            hit = hit or _in_shorthand(part[1], ch)
        else:
            hit = hit or part[1] <= ch <= part[2]
    return hit != item["negated"]


def _separated(seq: list[dict], parts: list[dict]) -> bool:
    for end in (seq[0], seq[-1]) if seq else ():
        if end["kind"] == "char" and end["min"] == 1 and end["max"] == 1 and not any(_can_match(p, end["char"]) for p in parts):
            return True
    return False


def _risk(seq: list[dict]) -> str | None:
    for item in seq:
        if item["kind"] != "group":
            continue
        if _repeats(item):
            if len(item["alts"]) > 1:
                return "choice"
            body = item["alts"][0]
            parts = _varying_parts(body)
            if parts and not _separated(body, parts):
                return "nested"
        for alt in item["alts"]:
            found = _risk(alt)
            if found:
                return found
    return None


def risky_pattern(source: Any) -> str | None:
    """A key of REASONS for a pattern that must not run in the page ("nested", "choice", "deep", "unreadable"),
    else None. A pattern this check cannot read is never called safe, and anything else that goes wrong while
    checking it counts as "deep"."""
    if not isinstance(source, str):
        return None
    parser = _Parser(source)
    try:
        alts = parser.alts()
        if parser.i != len(source):
            raise _Unreadable                                   # a ")" with no "("
    except (_Unreadable, IndexError):
        return "unreadable"
    except Exception:                                           # _TooDeep, RecursionError, or a bug: never safe
        return "deep"
    try:
        for alt in alts:
            found = _risk(alt)
            if found:
                return found
    except Exception:
        return "deep"
    return None


def risky_patterns(schema: Any, path: str = "", depth: int = 0) -> list[tuple[str, str, str]]:
    """(input path, pattern, reason key) for each risky pattern where the loader would run it: the input itself,
    its properties ("address.street") and its items ("tags[]"), down to MAX_DEPTH levels."""
    if not isinstance(schema, dict) or depth > MAX_DEPTH:
        return []
    out = []
    pattern = schema.get("pattern")
    if isinstance(pattern, str) and (found := risky_pattern(pattern)):
        out.append((path or "input", pattern, found))
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for key, sub in properties.items():
            out += risky_patterns(sub, f"{path}.{key}" if path else key, depth + 1)
    out += risky_patterns(schema.get("items"), f"{path or 'input'}[]", depth + 1)
    return out
