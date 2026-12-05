"""The public repo never gets back the old name, data of real third-party sites, the private test sites, or the hosting."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SELF = "packages/repo-tests/test_public_repo.py"   # holds the banned words; the only file the word check skips
SKIP_DIRS = {".venv", "node_modules", "__pycache__", ".git", ".pytest_cache", "out"}
BANNED_WORDS = ["sonder", "סונדר", "ramat-gan", "ramat_gan", "ramat gan", "barby", "hondabike", "homecenter", "tamari",
                "career-mct", "career.mct",
                "117227382458", "dv2e1i97kgsf1", "webmcp-poc"]   # the old private AWS account, CDN and resource names
# muni.il stays: a public suffix (every Israeli town), not one site.
BANNED_PATHS = ["sites/", "infrastructure/", "manifests/", "out/", "packages/golden/", "packages/bench/"]
BANNED_FILE_NAMES = {".env"}   # .env.example is fine: it holds no value
# A README path under these folders must exist here: they stayed in the private repo (a new public one is fine).
PRIVATE_ROOTS = ("docs/", "infrastructure/", "sites/", "packages/golden/", "packages/bench/")


def repo_files() -> list[str]:
    """The files git tracks (or would track); every file under the root when it is not a git checkout yet."""
    if (ROOT / ".git").exists():
        done = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                              capture_output=True, check=True)
        return [rel for rel in done.stdout.decode("utf-8").split("\0") if rel and (ROOT / rel).is_file()]
    return [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*")
            if p.is_file() and not SKIP_DIRS & set(p.relative_to(ROOT).parts)]


def text_files() -> list[tuple[str, str]]:
    out = []
    for rel in repo_files():
        try:
            out.append((rel, (ROOT / rel).read_text(encoding="utf-8")))
        except UnicodeDecodeError:
            continue
    return out


def banned_word_hits(files: list[tuple[str, str]]) -> list[str]:
    hits = []
    for rel, text in files:
        hits += [f"{rel}: {word} (in the path)" for word in BANNED_WORDS if word in rel.lower()]
        if rel == SELF:
            continue
        for number, line in enumerate(text.lower().splitlines(), 1):
            hits += [f"{rel}:{number}: {word}" for word in BANNED_WORDS if word in line]
    return hits


def banned_path_hits(paths: list[str]) -> list[str]:
    return [rel for rel in paths
            if any(f"/{p}" in f"/{rel}" for p in BANNED_PATHS) or rel.rsplit("/", 1)[-1] in BANNED_FILE_NAMES]


def private_folder_hits(files: list[tuple[str, str]], exists=lambda rel: (ROOT / rel).exists()) -> list[str]:
    hits = []
    for rel, text in files:
        if not rel.endswith(".md"):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for path in re.findall(r"`([^`\s]+)`", line):
                path = path.rstrip(".,;:)…")
                if path.startswith(PRIVATE_ROOTS) and not exists(path):
                    hits.append(f"{rel}:{number}: {path}")
    return hits


def test_the_checks_catch_what_they_promise():
    assert banned_word_hits([("x/repo-tests/test_public_repo.py", "sonder")]) != []   # only the exact guard file is skipped
    assert banned_word_hits([(SELF, "sonder")]) == []
    assert banned_path_hits([".env", "packages/.env", "a/b/.env"]) == [".env", "packages/.env", "a/b/.env"]
    assert banned_path_hits(["packages/.env.example", "packages/scanner/out.py"]) == []
    assert private_folder_hits([("a.md", "see `docs/plans/x.md`")], exists=lambda rel: False) != []
    assert private_folder_hits([("a.md", "see `docs/plans/x.md`")], exists=lambda rel: True) == []


def test_no_banned_word():
    assert banned_word_hits(text_files()) == []


def test_no_banned_path():
    files = text_files()
    links = [rel for rel, text in files if "../sites/" in text and rel != SELF]
    assert banned_path_hits(repo_files()) == [] and links == []


def test_no_readme_names_a_private_folder():
    assert private_folder_hits(text_files()) == []


def test_license_is_apache():
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.lstrip().startswith("Apache License") and "Version 2.0, January 2004" in text


def test_every_relative_link_in_a_readme_points_to_a_file():
    """A link like [x](../docs/plan.md) must not point to a file that stayed in the private repo."""
    dead = []
    for rel, text in text_files():
        if not rel.endswith(".md"):
            continue
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if re.match(r"[a-z]+:|#", target):
                continue
            path = (ROOT / rel).parent / target.split("#")[0]
            if not path.exists():
                dead.append(f"{rel}: {target}")
    assert dead == []
