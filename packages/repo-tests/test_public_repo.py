"""The public repo never gets the private test sites, the hosting, or the web address of a real third-party site.

The list of names that must not come back is private: this file would publish it."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
SELF = "packages/repo-tests/test_public_repo.py"   # holds the banned forms; the only file the text checks skip
SKIP_DIRS = {".venv", "node_modules", "__pycache__", ".git", ".pytest_cache", "out"}
# Hosts that end in .il: a real site must not come in. Each one here is a payment provider the explorer blocks by name
# (PAYMENT_HOSTS in explorer/guard.py), or a false twin of one in its tests. An example uses example.com.
IL_HOST = re.compile(r"[a-z0-9][a-z0-9.-]*\.il(?![a-z0-9-])")
IL_HOSTS_ALLOWED = {"payplus.co.il", "secure.payplus.co.il", "notpayplus.co.il", "cardcom.co.il", "meshulam.co.il",
                    "growpay.co.il", "creditguard.co.il", "icredit.rivhit.co.il", "yaadpay.co.il", "paybox.co.il",
                    "bitpay.co.il",
                    "co.il"}   # the bare suffix names no site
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


def il_host_hits(files: list[tuple[str, str]]) -> list[str]:
    """Line 0 is the path. Percent escapes are read decoded too."""
    return [f"{rel}:{number}: {host}" for rel, text in files if rel != SELF
            for number, line in enumerate([rel, *text.splitlines()])
            for host in sorted({h for form in (line, unquote(line)) for h in IL_HOST.findall(form.lower())})
            if host not in IL_HOSTS_ALLOWED]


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
    for host in ("www.a-shop.co.il", "A-Town.muni.il", "api.a-town.muni.il:443", "shop.payplus.co.il", "a-club.org.il"):
        assert il_host_hits([("a.md", f"see https://{host}/x")]) != [], host
    assert il_host_hits([("x/repo-tests/test_public_repo.py", "a-shop.co.il")]) != []   # only the exact guard file is skipped
    assert il_host_hits([(SELF, "a-shop.co.il")]) == []
    assert il_host_hits([("a-shop.co.il.md", "")]) != [] and il_host_hits([("a.md", "https://a-shop%2eco%2eil/")]) != []
    assert il_host_hits([("a.md", "https://secure.payplus.co.il/pay, tickets.example.com and .co.il")]) == []
    assert banned_path_hits([".env", "packages/.env", "a/b/.env"]) == [".env", "packages/.env", "a/b/.env"]
    assert banned_path_hits(["packages/.env.example", "packages/scanner/out.py"]) == []
    assert private_folder_hits([("a.md", "see `docs/plans/x.md`")], exists=lambda rel: False) != []
    assert private_folder_hits([("a.md", "see `docs/plans/x.md`")], exists=lambda rel: True) == []


def test_no_host_of_a_real_israeli_site():
    assert il_host_hits(text_files()) == []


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
