"""#690: three copies of the `>>>` splitter cut a selector the same way: the loader's `shadowParts` (what runs on the
site), the scanner's page helper (`parts` in `extract._SHADOW_JS`, which checks the scanner's selectors) and the
shared Python one (`webmcp_forge_schema.selectors.split_shadow`, which the scanner, the drafter and the publisher check a
selector with). The two JS copies run with node on one list of selectors (as drift's test_shadow_parts_parity.py does).
Not a browser test.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from webmcp_forge_schema.selectors import split_shadow

from webmcp_forge_scanner.extract import _SHADOW_JS

LOADER = Path(__file__).resolve().parents[3] / "loader" / "webmcp-forge-loader.js"

SELECTORS = [
    "a", "a >>> b", "a>>>b", "a >>> b >>> c", 'a[x=">>>"] >>> b', "[x='a >>> b']", "p/* >>> */", "a /* x >>> y */ >>> b",
    "a\\>>>b", "a [b >>> c] >>> d", "a [b [c] >>> d] >>> e", "a >>>", ">>> a", "a >>> >>> b", "a /* not closed >>> b",
    '"not closed >>> b', "a >>>> b", "ä >>> ö", 'promo-widget >>> [name="coupon"]', "a\\", "a /", "a >>> /*",
]


def _cut(source: str, start: str, end: str) -> str:
    at = source.index(start)
    return source[at:source.index(end, at) + len(end)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_scanner_and_the_schema_split_a_shadow_selector_as_the_loader_does():
    loader = _cut(LOADER.read_text("utf-8"), "  function shadowParts(selector) {", "\n  }\n")
    scanner = _cut(_SHADOW_JS, "  const parts = (selector) => {", "\n  };\n")
    script = (loader + scanner
              + "const all = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
              + "process.stdout.write(JSON.stringify(all.map((s) => [shadowParts(s), parts(s)])));\n")
    done = subprocess.run(["node", "-e", script], input=json.dumps(SELECTORS), capture_output=True, text=True,
                          encoding="utf-8", check=True, timeout=60)
    runs = dict(zip(SELECTORS, json.loads(done.stdout)))

    assert {s: r[1] for s, r in runs.items()} == {s: r[0] for s, r in runs.items()}
    assert {s: split_shadow(s) for s in SELECTORS} == {s: r[0] for s, r in runs.items()}
    assert runs['a[x=">>>"] >>> b'][0] == ['a[x=">>>"] ', " b"]
