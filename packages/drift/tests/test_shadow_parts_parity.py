"""#560: the drift probe splits a `>>>` selector exactly as the loader does.

Both are cut out of their sources (the loader's `shadowParts`, the probe's `parts` in `browser._PROBE`) and run with
node on one list of selectors (as loader-tests/tests/test_fixed_page_parity.py does), so the two copies cannot drift
apart silently. Not a browser test.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from webmcp_forge_drift.browser import _PROBE

LOADER = Path(__file__).resolve().parents[3] / "loader" / "webmcp-forge-loader.js"

SELECTORS = [
    "a", "a >>> b", "a>>>b", "a >>> b >>> c", 'a[x=">>>"] >>> b', "[x='a >>> b']", "p/* >>> */", "a /* x >>> y */ >>> b",
    "a\\>>>b", "a [b >>> c] >>> d", "a [b [c] >>> d] >>> e", "a >>>", ">>> a", "a >>> >>> b", "a /* not closed >>> b",
    '"not closed >>> b', "a >>>> b", "ä >>> ö",
]


def _cut(source: str, start: str, end: str) -> str:
    at = source.index(start)
    return source[at:source.index(end, at) + len(end)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_probe_splits_a_shadow_selector_as_the_loader_does():
    loader = _cut(LOADER.read_text("utf-8"), "  function shadowParts(selector) {", "\n  }\n")
    probe = _cut(_PROBE, "  const parts = (sel) => {", "\n  };\n")
    script = (loader + probe
              + "const all = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
              + "process.stdout.write(JSON.stringify(all.map((s) => [shadowParts(s), parts(s)])));\n")
    done = subprocess.run(["node", "-e", script], input=json.dumps(SELECTORS), capture_output=True, text=True,
                          encoding="utf-8", check=True, timeout=60)
    pairs = dict(zip(SELECTORS, json.loads(done.stdout)))

    assert {s: p[0] for s, p in pairs.items()} == {s: p[1] for s, p in pairs.items()}
    assert pairs["a >>> b"][0] == ["a ", " b"]
    assert pairs["p/* >>> */"][0] == ["p/* >>> */"] and pairs['a[x=">>>"] >>> b'][0] == ['a[x=">>>"] ', " b"]
    assert pairs["a >>> >>> b"][0] == ["a ", " ", " b"]       # the empty middle part is "not valid" when it is used
