"""Where the repo's loader and published manifests are: the folder that holds `loader/` and `manifests/`."""
from __future__ import annotations

from pathlib import Path

# Where to start looking besides the current folder. A test points it somewhere else.
REPO_HINT = Path(__file__)

LOADER_PARTS = ("loader", "webmcp-forge-loader.js")
LOADER_SRC_PARTS = ("loader", "src")      # the loader's source, built into LOADER_PARTS by `build-loader` (#719)
MANIFEST_PARTS = ("manifests",)


def find_repo_root() -> Path | None:
    """The nearest folder, going up from here and from this file, with `loader/webmcp-forge-loader.js` or the loader's source
    folder `loader/src/` (a checkout where the built file is gone can still build it)."""
    for start in (Path.cwd(), REPO_HINT.resolve()):
        for folder in (start, *start.parents):
            if folder.joinpath(*LOADER_PARTS).is_file() or folder.joinpath(*LOADER_SRC_PARTS).is_dir():
                return folder
    return None


def default_manifest_dir() -> Path | None:
    root = find_repo_root()
    return root.joinpath(*MANIFEST_PARTS) if root else None


def default_loader() -> Path | None:
    root = find_repo_root()
    return root.joinpath(*LOADER_PARTS) if root else None


def default_loader_src() -> Path | None:
    root = find_repo_root()
    return root.joinpath(*LOADER_SRC_PARTS) if root else None
