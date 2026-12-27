"""Fixtures for the run tests: a small run made from the schema's restful-booker examples."""
from __future__ import annotations

import copy

import pytest
from runs_support import card, load_example, make_try, write


@pytest.fixture
def parts(tmp_path):
    """Files as the stages leave them, in a folder that is not the run folder."""
    src = tmp_path / "stages"
    draft = load_example("scan-result.restful-booker.json")
    site_map = write(src / "site-map.json", load_example("site-map.restful-booker.json"))
    draft_path = write(src / "scan-result.json", draft)
    names = [t["name"] for t in draft["manifest"]["tools"]]
    manifest = copy.deepcopy(draft["manifest"])
    manifest["tools"] = manifest["tools"][1:]                      # the first tool is not published
    manifest_path = write(src / "manifest" / "restful-booker-local.json", manifest)
    review = src / "review.html"
    review.write_text("<html>review</html>", "utf-8")
    try_dir = make_try(src / "try-a", [card(1, names[1], "ok"), card(2, names[2], "error", "error: boom <script>x</script>")])
    return {"site_map": site_map, "draft": draft_path, "manifest": manifest_path, "review": review, "try": try_dir, "names": names,
            "out_root": tmp_path / "runs", "tmp": tmp_path}
