"""#396: the loader's size budget. Every page of a customer's site loads it, so it must not grow unnoticed.

Short story. On 2026-11-22 the loader grew from 148 KB to 181 KB in one day (about 45 KB to 56 KB gzipped), and nothing
said so. Now this fast test fails when the gzipped file passes the budget below. Gzip at its default level (6) is an
estimate of what a visitor downloads: most hosts compress JavaScript with their own gzip or brotli
settings, so the real bytes are close to this, not exactly it. A change that needs more raises the budget here on
purpose, in the same commit, and says why in loader-tests/README.md ("Loader size budget"). Not a browser test.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import re
from pathlib import Path

LOADER = Path(__file__).resolve().parents[3] / "loader" / "webmcp-forge-loader.js"
TERRAFORM = Path(__file__).resolve().parents[3] / "infrastructure" / "terraform" / "main.tf"

# The gzipped size the loader may have, in bytes. 2026-11-22: 56,325 bytes gzipped at level 6 (180,921 raw, LF line
# ends). It may grow about 7.7 KB (13.6%): a feature fits, a doubling does not, and raising it is a decision with a reason.
# 2026-11-30 (#581): raised from 64,000 to 72,000. The loader was 65,753 bytes with #581 (63,864 before it). Since #570,
# only a browser with WebMCP downloads the full loader; every other visitor gets the small first file below.
# 2026-12-01 (#719): lowered from 72,000 to 43,000. The file measured here is now built from loader/src/ with no
# comment-only lines (`webmcp-forge-publish build-loader`): 39,088 bytes gzipped (it was 67,789). About 10% of room, as before.
# 2026-12-27 (#3): raised from 43,000 to 47,000. What a tool changed on the page (11a-page-changes.js) needs about 2,400
# bytes: 44,200 with it, 41,762 before it.
GZIP_BUDGET = 47_000
# #570: the small first file, which every visitor downloads (the full loader only a browser with WebMCP).
# 2026-11-29: 1,711 bytes gzipped as it goes up (3,920 raw, with the full loader's name and hash written in). Its whole
# point is to stay small.
STUB = LOADER.with_name("webmcp-forge.js")
STUB_GZIP_BUDGET = 2_000


def gzipped_size(path: Path) -> int:
    """The size of the file gzipped at gzip's default level, with its line ends as git keeps them (LF)."""
    return len(gzip.compress(path.read_bytes().replace(b"\r\n", b"\n"), compresslevel=6, mtime=0))


def test_the_loader_stays_within_its_gzipped_budget():
    size = gzipped_size(LOADER)

    assert size <= GZIP_BUDGET, (
        f"webmcp-forge-loader.js is {size:,} bytes gzipped, over its budget of {GZIP_BUDGET:,}. Every page of every customer "
        "site loads it. Make it smaller, or raise GZIP_BUDGET in this file on purpose and say why in "
        "packages/loader-tests/README.md (\"Loader size budget\")."
    )


def test_the_small_first_file_stays_small():
    """Measured as a site gets it: `webmcp-forge-publish export` writes the full loader's versioned name and its hash in."""
    digest = base64.b64encode(hashlib.sha384(LOADER.read_bytes()).digest()).decode()
    text = STUB.read_bytes().replace(b"\r\n", b"\n")
    text = text.replace(b'"webmcp-forge-loader.js";', b'"webmcp-forge-loader.v10.10.10.js";').replace(
        b'const LOADER_INTEGRITY = "";', f'const LOADER_INTEGRITY = "sha384-{digest}";'.encode())
    size = len(gzip.compress(text, compresslevel=6, mtime=0))

    assert size <= STUB_GZIP_BUDGET, (
        f"webmcp-forge.js is {size:,} bytes gzipped, over its budget of {STUB_GZIP_BUDGET:,}. Every visitor downloads it, also "
        "in a browser with no WebMCP: keep the work in the full loader (#570)."
    )


def _without_comments(text: str) -> str:
    """Terraform text with its comments dropped (`#` and `//` to the end of the line, and `/* ... */`) and the inside of
    every quoted string emptied, so a `#`, a `//` or a brace in a string is neither a comment nor a block."""
    out, i, quoted = [], 0, False
    while i < len(text):
        c = text[i]
        if quoted:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                quoted = False
                out.append(c)
        elif c == '"':
            quoted = True
            out.append(c)
        elif c == "#" or text.startswith("//", i):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _block(text: str, name: str) -> str:
    """The body of the first `name {` block, found by matching braces (comments dropped)."""
    text = _without_comments(text)
    match = re.search(rf"(?m)^\s*{name}\s*\{{", text)
    assert match, f"main.tf has no {name} block"
    depth, start = 1, match.end()
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start:i]
    raise AssertionError(f"main.tf: the {name} block is not closed")


def _own_lines(block: str) -> str:
    """The lines of a block that are its own attributes, not those of a nested block."""
    out, depth = [], 0
    for line in block.splitlines():
        if depth == 0:
            out.append(line)
        depth += line.count("{") - line.count("}")
    return "\n".join(out)
