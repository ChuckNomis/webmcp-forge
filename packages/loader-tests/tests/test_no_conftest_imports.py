"""No test file imports from `conftest`.

Every part has its own `tests/conftest.py`, and Python keeps one module named `conftest`. When
several parts run in one process (the nightly `uv run pytest scanner explorer loader-tests
publisher -m browser -q`), `from conftest import X` gets whichever conftest came first, and the
whole run stops at collection: "cannot import name 'NEVER_ANSWERS' from 'conftest'
(.../publish/tests/conftest.py)". Put a shared value in the test file, or in a test module with
a unique name, instead.
"""
from __future__ import annotations

import re
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
CONFTEST_IMPORT = re.compile(r"^\s*(from\s+conftest\s+import|import\s+conftest\b)", re.MULTILINE)


def test_no_test_file_imports_from_conftest():
    offenders = [
        str(path.relative_to(WORKSPACE))
        for path in WORKSPACE.glob("*/tests/**/*.py")
        if CONFTEST_IMPORT.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
