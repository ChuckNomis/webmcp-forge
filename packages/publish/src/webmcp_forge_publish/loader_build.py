"""Build the loader file from its source (#719): `loader/src/*.js` -> `loader/webmcp-forge-loader.js`.

The source keeps every comment. The file that `export` copies (and that every other part loads) is the parts joined
in name order, with each line that is only a comment removed. Nothing else changes: no minify, no renamed names, no
moved code, so the built file stays readable and its line order is the source's.

A line that starts with `//` is only a comment when the line starts in code, not inside a template string or a block
comment. So the build reads each part once, the way JavaScript does, and knows at the start of each line whether it
is in code: it follows strings, template strings (with their `${...}` parts), regular expressions and comments. It is
not a full JavaScript reader, so it refuses what it cannot be sure of: anything that is still open at a line end (a
template string, a block comment, a string or a regular expression), and the line breaks that JavaScript knows and a
line of text does not (CR, U+2028, U+2029). The loader has none of these. Where JavaScript cannot tell a `/` from its
neighbours alone (division or the start of a regular expression), the build takes the reading whose mistake makes it
refuse, never the reading whose mistake hides a character.
"""
from __future__ import annotations

import gzip
import re
from pathlib import Path

HEADER = ("// Built from loader/src/ by `webmcp-forge-publish build-loader`. Do not change this file: change loader/src/, "
          "then build again.\n")

# After these words a `/` starts a regular expression (`return /x/.test(s)`). Only reserved words: `of`, `yield` and
# `await` can also be names (`of / 2`), so after them a `/` is read as division, the reading that refuses on a mistake.
_REGEX_AFTER_WORDS = frozenset({"return", "typeof", "instanceof", "in", "new", "delete", "void", "throw", "case", "do",
                                "else"})
_OTHER_LINE_BREAKS = {" ": "U+2028 (a line break for JavaScript)", " ": "U+2029 (a line break for JavaScript)"}
_COMMENT_LINE = re.compile(r"[ \t]*//")


def _is_word_char(c: str) -> bool:
    return c.isalnum() or c in "_$\\" or ord(c) > 127


class _Reader:
    """One pass over a part. `comment_lines` gets the number of each line that is only a comment."""

    def __init__(self, text: str, name: str) -> None:
        self.text, self.name = text, name
        self.line = 1
        self.comment_lines: set[int] = set()
        self.open_parts: list[int] = []      # one item for each open `${`: the depth of `{` inside it
        self.regex_may_follow = True         # False after a value (a name, a number, `)`, ...): a `/` is division
        self.after_dot = False               # the word after `.` is a property name, never a keyword

    def fail(self, why: str) -> None:
        raise ValueError(f"{self.name}:{self.line}: the build cannot remove comment lines safely: {why}")

    def read(self) -> set[int]:
        text, i, n = self.text, 0, len(self.text)
        line_start = True
        while i < n:
            if line_start:
                line_start = False
                if self.open_parts:
                    self.fail("a template string goes on over the line end (a ${...} part is still open)")
                if _COMMENT_LINE.match(text, i):
                    self.comment_lines.add(self.line)
            c = text[i]
            if c == "\n":
                self.line += 1
                line_start = True
                i += 1
            elif c in " \t":
                i += 1
            elif text.startswith("//", i):
                end = text.find("\n", i)
                i = n if end < 0 else end
            elif text.startswith("/*", i):
                end, line_end = text.find("*/", i + 2), text.find("\n", i)
                if end < 0 or 0 <= line_end < end:
                    self.fail("a block comment goes on over the line end; use // comments")
                i = end + 2
            elif c in "'\"":
                i = self._string(i, c)
                self._value()
            elif c == "`":
                i = self._template_text(i + 1)
            elif c == "/":
                if self.regex_may_follow:
                    i = self._regex(i)
                    self._value()
                else:
                    i += 1
                    self._operator()
            elif c == "{":
                if self.open_parts:
                    self.open_parts[-1] += 1
                i += 1
                self._operator()
            elif c == "}":
                i += 1
                if self.open_parts and self.open_parts[-1] == 0:
                    self.open_parts.pop()
                    i = self._template_text(i)          # back in the template string around the ${...}
                else:
                    if self.open_parts:
                        self.open_parts[-1] -= 1
                    self._value()                       # a block or an object: division is the reading that refuses
            elif c in ")]":
                i += 1
                self._value()
            elif c in "+-" and text.startswith(c * 2, i):
                i += 2
                self._value()                           # `a++ / 2`
            elif c.isdigit() or (c == "." and text[i + 1:i + 2].isdigit()):
                i = self._number(i)                     # `1./2`: the dot is the number's
                self._value()
            elif _is_word_char(c):
                start = i
                while i < n and _is_word_char(text[i]):
                    i += 1
                word = text[start:i]
                keyword = not self.after_dot and word in _REGEX_AFTER_WORDS
                self.after_dot = False
                self.regex_may_follow = keyword
            else:
                i += 1
                self._operator()
                self.after_dot = c in ".#"              # `o.return / 2`, `this.#return / 2`: a name, not a keyword
        if self.open_parts:
            self.fail("a template string is not closed at the end of the part")
        return self.comment_lines

    def _value(self) -> None:
        self.regex_may_follow = False
        self.after_dot = False

    def _operator(self) -> None:
        self.regex_may_follow = True
        self.after_dot = False

    def _number(self, i: int) -> int:
        """The end of a number. (The sign of an exponent, `1e-5`, is read as an operator: the digits after it are a
        value again, so a `/` after them is division in both readings.)"""
        text = self.text
        while i < len(text) and (text[i].isalnum() or text[i] in "_."):
            i += 1
        return i

    def _string(self, i: int, quote: str) -> int:
        text = self.text
        i += 1
        while i < len(text):
            c = text[i]
            if c == "\\":
                if text.startswith("\n", i + 1):
                    self.fail("a string goes on over the line end (a backslash at the line end)")
                i += 2
            elif c == quote:
                return i + 1
            elif c == "\n":
                break
            else:
                i += 1
        self.fail("a string is not closed on its line")
        return i

    def _template_text(self, i: int) -> int:
        """Read template string text from `i` up to its closing backtick (back in code after it) or a `${`."""
        text = self.text
        while i < len(text):
            c = text[i]
            if c == "\\":
                if text.startswith("\n", i + 1):
                    break
                i += 2
            elif c == "`":
                self._value()
                return i + 1
            elif text.startswith("${", i):
                self.open_parts.append(0)
                self._operator()
                return i + 2
            elif c == "\n":
                break
            else:
                i += 1
        self.fail("a template string goes on over the line end, where a line that starts with // is text")
        return i

    def _regex(self, i: int) -> int:
        text = self.text
        i += 1
        in_class = False
        while i < len(text):
            c = text[i]
            if c == "\n":
                break
            if c == "\\":
                if text.startswith("\n", i + 1):
                    break
                i += 2
                continue
            if c == "[":
                # A `[` inside a class is a plain character here: JavaScript finds where the expression ends this
                # way with every flag (with the flag v, `[a--[b]]` is read as a class only after that)
                in_class = True
            elif c == "]":
                in_class = False
            elif c == "/" and not in_class:
                i += 1
                while i < len(text) and _is_word_char(text[i]):
                    i += 1
                return i
            i += 1
        self.fail("a regular expression (or a / the build reads as one) is not closed on its line")
        return i


def source_parts(src: Path) -> list[Path]:
    """The parts of the source, in the order they are joined (by file name)."""
    if not src.is_dir():
        raise ValueError(f"the loader's source folder {src} was not found")
    found = sorted(path for path in src.glob("*.js") if path.is_file())
    if not found:
        raise ValueError(f"there is no source part (*.js) in {src}")
    return found


def build_text(texts: list[str], names: list[str] | None = None) -> str:
    """The built loader: the header, then each part without its comment-only lines."""
    names = names or [f"part {i + 1}" for i in range(len(texts))]
    out = [HEADER]
    for name, text in zip(names, texts, strict=True):
        if "\r" in text:
            raise ValueError(f"{name} has Windows line ends (CRLF) or a CR: the loader keeps LF (see .gitattributes)")
        for char, what in _OTHER_LINE_BREAKS.items():
            if char in text:
                raise ValueError(f"{name}:{text.count(chr(10), 0, text.index(char)) + 1}: it has the character {what}; "
                                 "write it as an escape (\\u2028 or \\u2029)")
        if not text.endswith("\n"):
            raise ValueError(f"{name} does not end with a line end, so its last line would join the next part")
        if text.startswith("#!"):
            raise ValueError(f"{name} starts with a #! line, which works only as the first line of a file, and the built "
                             "file starts with its header line")
        comment_lines = _Reader(text, name).read()
        out.extend(line + "\n" for number, line in enumerate(text.split("\n")[:-1], start=1)
                   if number not in comment_lines)
    return "".join(out)


def build(src: Path) -> bytes:
    """The built loader from the parts in `src`, as UTF-8 bytes with LF line ends."""
    found = source_parts(src)
    texts = []
    for path in found:
        try:
            texts.append(path.read_bytes().decode("utf-8"))
        except UnicodeDecodeError:
            raise ValueError(f"{path} is not UTF-8 text") from None
        except OSError as exc:
            raise ValueError(f"{path}: cannot read the source part ({exc.strerror or exc})") from None
    return build_text(texts, [path.name for path in found]).encode("utf-8")


def gzipped_size(data: bytes) -> int:
    """About what a visitor downloads: gzip at its default level (the size test, loader-tests, measures the same)."""
    return len(gzip.compress(data, compresslevel=6, mtime=0))
