"""CSS selector keys: two spellings of one selector compare equal; the index of recorded step selectors."""
from __future__ import annotations

import functools
import re
from typing import Any

from webmcp_forge_schema.selectors import split_shadow

_LEADING_TAG = re.compile(r"^[A-Za-z][\w-]*(?=[.#\[:])")
# A whole CSS escape: a backslash and 1-6 hex digits with one optional whitespace that ends it
# (CSS.escape("1pay") is `\31 pay`), or a backslash and any one other character.
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?|.)", re.DOTALL)
_ATTR_OP = re.compile(r"[~|^$*]?=")


def _is_ident_char(c: str) -> bool:
    return c.isascii() and (c.isalnum() or c in "-_") or not c.isascii()


def _decode_escape(s: str, i: int) -> tuple[str, int]:
    """The character the CSS escape at s[i] (a backslash) stands for, and where the escape ends:
    `\\62 `, `\\000062` and `\\b` are all `b`. Code point 0, a surrogate or one past U+10FFFF is U+FFFD."""
    m = _CSS_ESCAPE.match(s, i)
    if m.group(1) is None:
        return m.group(0)[1], m.end()
    cp = int(m.group(1), 16)
    return (chr(cp) if 0 < cp <= 0x10FFFF and not 0xD800 <= cp <= 0xDFFF else "\ufffd"), m.end()


def _read_ident(s: str, i: int) -> tuple[str, int]:
    """The identifier that starts at s[i], with its escapes decoded (`pa\\79` is `pay`), and where it ends."""
    out = []
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            ch, i = _decode_escape(s, i)
            out.append(ch)
        elif _is_ident_char(s[i]):
            out.append(s[i])
            i += 1
        else:
            break
    return "".join(out), i


def _read_string(s: str, i: int) -> tuple[str, int]:
    """The quoted string that starts at s[i] (a quote), decoded, and where it ends (after its quote)."""
    quote, out, i = s[i], [], i + 1
    while i < len(s) and s[i] != quote:
        if s[i] == "\\":
            if i + 1 >= len(s):
                i += 1
            elif s[i + 1] in "\r\n\f":  # a line continuation: no character
                i += 3 if s[i + 1:i + 3] == "\r\n" else 2
            else:
                ch, i = _decode_escape(s, i)
                out.append(ch)
        else:
            out.append(s[i])
            i += 1
    return "".join(out), i + 1


def _hex_escape(ch: str) -> str:
    return "\\" + format(ord(ch), "x") + " "


def _css_escape(text: str, identifier: bool = True) -> str:
    """One way to write a decoded identifier, as CSS.escape writes it: letters, digits, `-`, `_` and
    non-ASCII as they are, control characters as a hex escape with its space (`\\a `), every other
    character as a backslash and the character (`\\!`, `\\#`, `\\ `), so a decoded character never
    reads as syntax. For an id or a class name (`identifier`) a leading digit, or a digit after a
    leading `-`, is a hex escape too (`\\31 pay`), and a lone `-` is `\\-`."""
    out = []
    for n, ch in enumerate(text):
        if ch == "\0":
            out.append("\ufffd")
        elif ord(ch) < 0x20 or ch == "\x7f":
            out.append(_hex_escape(ch))
        elif identifier and "0" <= ch <= "9" and (n == 0 or (n == 1 and text[0] == "-")):
            out.append(_hex_escape(ch))
        elif identifier and text == "-":
            out.append("\\-")
        elif _is_ident_char(ch):
            out.append(ch)
        else:
            out.append("\\" + ch)
    return "".join(out)


def _css_string(text: str) -> str:
    """One way to write a decoded string: in double quotes, `"` and `\\` escaped, control characters as
    hex escapes. `'a"b'`, `"a\\"b"` and `"a\\22 b"` are all `"a\\"b"`."""
    out = []
    for ch in text:
        if ch == "\0":
            out.append("\ufffd")
        elif ord(ch) < 0x20 or ch == "\x7f":
            out.append(_hex_escape(ch))
        elif ch in "\"\\":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _skip_space(s: str, i: int) -> int:
    while i < len(s) and s[i].isspace():
        i += 1
    return i


def _attr_key(inner: str) -> str:
    """One way to write an attribute test: the name decoded and written by _css_escape, the value
    (quoted or not) decoded and written by _css_string, so `name=x`, `name='x'`, `name="x"`,
    `n\\61me=x` and `name="\\78"` are all `name="x"`. A flag (` i`, ` s`) is kept in lower case.
    Anything else (a namespace, say) is kept as written."""
    i = _skip_space(inner, 0)
    name, i = _read_ident(inner, i)
    if not name:
        return inner
    i = _skip_space(inner, i)
    if i == len(inner):
        return _css_escape(name)
    op = _ATTR_OP.match(inner, i)
    if op is None:
        return inner
    i = _skip_space(inner, op.end())
    if i < len(inner) and inner[i] in "\"'":
        value, i = _read_string(inner, i)
    else:
        value, i = _read_ident(inner, i)
        if not value:
            return inner
    i = _skip_space(inner, i)
    flag = ""
    if i < len(inner) and inner[i] in "iIsS" and _skip_space(inner, i + 1) == len(inner):
        flag, i = " " + inner[i].lower(), len(inner)
    if i != len(inner):
        return inner
    return f"{_css_escape(name)}{op.group(0)}{_css_string(value)}{flag}"


@functools.cache   # one check of a large site asks for the same 2,000 selectors over a million times
def _selector_keys(selector: str) -> tuple[str, str]:
    """(key, loose key) of a CSS selector; see selector_key. The loose key also drops a tag name in
    front of the last part (`div > button.book` -> `div > .book`). A selector into shadow roots (#690:
    `x-a >>> #go`) gets the key of each part, joined by ` >>> `: an id is unique only in its own root, so
    it is folded only inside its part, and the host chain stays."""
    parts = split_shadow(selector)
    if len(parts) == 1:
        return _plain_selector_keys(selector)
    keys = [_plain_selector_keys(part) for part in parts]
    hosts = " >>> ".join(key for key, _ in keys[:-1])
    return f"{hosts} >>> {keys[-1][0]}", f"{hosts} >>> {keys[-1][1]}"


def _plain_selector_keys(selector: str) -> tuple[str, str]:
    s, out, i, depth = selector.strip(), [], 0, 0
    # subject_id: the first id of the last part, outside () and [] and quotes. It is taken while
    # parsing, from an identifier right after a real `#` token, never by searching the text written
    # back: there a decoded `#` is `\#` too, so `.a\23 foo#pay` would name `foo`, not `pay`.
    last_start, is_list, subject_id = 0, False, None
    while i < len(s):
        c = s[i]
        if (c == "\\" and i + 1 < len(s)) or _is_ident_char(c):
            # A whole identifier, its escapes decoded, written one way: `#\62 ook` is `#book`.
            text, i = _read_ident(s, i)
            tok = _css_escape(text, identifier=bool(out) and out[-1] in ("#", "."))
            if depth == 0 and subject_id is None and out and out[-1] == "#":
                subject_id = "#" + tok
        elif c in "\"'":
            tok, i = _read_string(s, i)
            out.append(_css_string(tok))
            continue
        elif c == "[":
            j, quote = i + 1, None
            while j < len(s) and (quote or s[j] != "]"):
                if s[j] == "\\":
                    j += 1
                elif quote and s[j] == quote:
                    quote = None
                elif not quote and s[j] in "\"'":
                    quote = s[j]
                j += 1
            out.append("[" + _attr_key(s[i + 1:j]) + "]")
            i = j + 1
            continue
        elif depth == 0 and (c.isspace() or c in ">+~"):
            j, comb = i, " "
            while j < len(s) and (s[j].isspace() or s[j] in ">+~"):
                comb = s[j] if s[j] in ">+~" else comb
                j += 1
            out.append(" " if comb == " " else f" {comb} ")
            last_start, subject_id, i = len("".join(out)), None, j
            continue
        else:
            tok, i = c, i + 1
            is_list = is_list or (c == "," and depth == 0)
            depth += (c == "(") - (c == ")")
            if c in "()":
                out.append(tok)
                continue
        out.append(tok)
    key = "".join(out)
    if is_list:
        return key, key
    if subject_id:
        return subject_id, subject_id
    return key, key[:last_start] + _LEADING_TAG.sub("", key[last_start:])


def selector_key(selector: str) -> str:
    """One key for selectors that can only mean the same element on a valid HTML page.

    Rewrites, all provable: spaces around `>`, `+`, `~` and runs of spaces are made one (not inside
    quotes, brackets or parentheses); `[name=x]`, `[name='x']` and `[name="x"]` are one; a CSS
    escape is the character it stands for (`#\\62 ook`, `#b\\ook` and `#book` are one, so are `#\\!pay`
    and `#\\21 pay`), and every identifier, attribute value and string is written back one way
    (_css_escape, _css_string), so a decoded `#` or space never reads as syntax; and a
    selector whose last part names an id (`button#book`, `form#f > button#go.primary`) becomes
    `#book` / `#go`: ids are unique, so it can match that element or nothing. A list (`#a, #b`) is
    never rewritten. `button.book` and `.book` keep different keys: another element may have the class.
    """
    return _selector_keys(selector)[0]


class _SelectorIndex:
    """Recorded selectors -> items, looked up by selector_key."""

    def __init__(self) -> None:
        self._by_key: dict[str, list[Any]] = {}
        self._by_loose: dict[str, list[Any]] = {}

    def add(self, selector: str | None, item: Any) -> None:
        if selector:
            key, loose = _selector_keys(selector)
            self._by_key.setdefault(key, []).append(item)
            self._by_loose.setdefault(loose, []).append(item)

    def add_step(self, step: dict[str, Any], item: Any = None) -> None:
        """A recorded step: by its selector, and by the group of options it chose from (#3)."""
        for selector in (step.get("css_selector"), (step.get("choices") or {}).get("selector")):
            self.add(selector, step if item is None else item)

    def with_options(self, action: dict[str, Any]) -> dict[str, Any]:
        """#3: a dom_simulation whose click with a value may press any option of its group: the same action with a plain
        click on each option after it, so each one is judged and not only the option the explorer clicked."""
        if action["type"] != "dom_simulation":
            return action
        steps = []
        for st in action["steps"]:
            steps.append(st)
            if st["op"] == "click" and st.get("value") is not None:
                options = [o for s in self.same(st.get("selector")) if s.get("choices") for o in s["choices"]["selectors"]]
                steps += [{"op": "click", "selector": o} for o in dict.fromkeys(options)]
        return {**action, "steps": steps}

    @staticmethod
    def _join(*groups: list[Any]) -> list[Any]:
        seen: dict[int, Any] = {}
        for group in groups:
            for item in group:
                seen.setdefault(id(item), item)
        return list(seen.values())

    def same(self, selector: str | None) -> list[Any]:
        """Items whose selector can only mean the same element: the same key, or a recorded selector
        that this one only narrows by a tag name (`button.book` for a recorded `.book`, which matched
        one element on its page)."""
        if not selector:
            return []
        key, loose = _selector_keys(selector)
        return self._join(self._by_key.get(key, []), self._by_key.get(loose, []) if loose != key else [])

    def maybe(self, selector: str | None) -> list[Any]:
        """same(), plus, for a selector with no tag name in its last part, the recorded ones that add a
        tag (`[name="book"]` may be the recorded `button[name="book"]`). Only for rules where a wrong
        match makes the check stricter: the floors, the payment stop, the check designs and the writes
        a step sent."""
        if not selector:
            return []
        key, loose = _selector_keys(selector)
        return self._join(self.same(selector), self._by_loose.get(key, []) if key == loose else [])
