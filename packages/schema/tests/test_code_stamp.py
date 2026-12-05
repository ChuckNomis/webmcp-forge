"""`code_stamp`: the git commit a stage tool runs from, written into its own output (#341)."""
from __future__ import annotations

import copy
import json
import subprocess

import pytest
from webmcp_forge_schema import EXAMPLES_DIR, validate_doc
from webmcp_forge_schema.code_stamp import code_stamp


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "t@example.test")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.txt").write_text("one", "utf-8")
    git(tmp_path, "add", "a.txt")
    git(tmp_path, "commit", "-q", "-m", "one")
    return tmp_path


def test_a_clean_checkout_gives_its_commit_and_not_dirty(repo):
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    assert code_stamp(repo) == {"commit": head, "dirty": False}


def test_a_changed_tracked_file_is_dirty_and_an_untracked_one_is_not(repo):
    (repo / "new.txt").write_text("untracked", "utf-8")
    assert code_stamp(repo)["dirty"] is False

    (repo / "a.txt").write_text("two", "utf-8")
    assert code_stamp(repo)["dirty"] is True


def test_a_folder_that_is_not_a_checkout_gives_nulls_and_never_raises(tmp_path):
    assert code_stamp(tmp_path) == {"commit": None, "dirty": None}


def test_the_default_is_this_checkout():
    stamp = code_stamp()
    assert set(stamp) == {"commit", "dirty"}


@pytest.mark.parametrize("kind, example, where", [
    ("site-map", "site-map.restful-booker.json", ("scan",)),
    ("site-map", "site-map-explorer.json", ("scan", "explorer")),
    ("scan-result", "scan-result.restful-booker.json", ("scan",)),
])
def test_the_schemas_take_the_stamp_and_refuse_anything_else(kind, example, where):
    doc = json.loads((EXAMPLES_DIR / example).read_text("utf-8"))
    for stamp in ({"commit": "a" * 40, "dirty": False}, {"commit": None, "dirty": None}):
        good = copy.deepcopy(doc)
        target = good
        for key in where:
            target = target[key]
        target["code"] = stamp
        assert validate_doc(kind, good) == [], stamp
    bad = copy.deepcopy(doc)
    target = bad
    for key in where:
        target = target[key]
    target["code"] = {"commit": "a" * 40, "dirty": False, "branch": "main"}
    assert validate_doc(kind, bad) != []
