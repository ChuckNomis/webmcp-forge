"""`webmcp-forge-run`: collect copies and never touches the originals, the page joins every stage by tool name, the index, the exit codes."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest
from runs_support import card, load_example, make_try, write

from webmcp_forge_run.build import build_index, build_page
from webmcp_forge_run.cli import main
from webmcp_forge_run.collect import InputError, collect, new_run

SITE = "restful-booker-local"


def collect_all(parts, name="r1", **extra):
    args = dict(site_map=parts["site_map"], draft=parts["draft"], review=parts["review"], manifest=parts["manifest"], tries=[parts["try"]])
    args.update(extra)
    return collect(SITE, name, parts["out_root"], **args)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): sha(p) for p in sorted(folder.rglob("*")) if p.is_file()}


def page_of(parts, **extra) -> str:
    run = collect_all(parts, **extra)
    build_page(run)
    return (run / "run.html").read_text("utf-8")


def row_of(html: str, name: str) -> str:
    return re.search(rf'<tr class="[^"]*" data-f="[^"]*"><td class="name"><code>{re.escape(name)}</code>.*?</tr>', html, re.S).group(0)


# ---- collect ----

def test_collect_copies_the_files_and_leaves_the_originals_alone(parts):
    before = snapshot(parts["tmp"] / "stages")

    run = collect_all(parts)

    assert snapshot(parts["tmp"] / "stages") == before            # nothing moved, changed or deleted
    assert (run / "scan/site-map.json").read_bytes() == parts["site_map"].read_bytes()
    assert (run / "draft/scan-result.json").read_bytes() == parts["draft"].read_bytes()
    assert (run / "review/review.html").is_file()
    assert (run / f"manifest/{SITE}.json").is_file()
    assert (run / "try/try-a/try.json").is_file() and (run / "try/try-a/trace.zip").is_file()
    assert run == parts["out_root"] / SITE / "r1"


def test_run_json_lists_each_file_with_its_source_and_hash(parts):
    run = collect_all(parts)

    doc = json.loads((run / "run.json").read_text("utf-8"))
    files = {f["path"]: f for f in doc["files"]}
    assert doc["site_id"] == SITE and doc["run_name"] == "r1"
    assert set(files) == {"scan/site-map.json", "draft/scan-result.json", "review/review.html", f"manifest/{SITE}.json", "try/try-a"}
    entry = files["draft/scan-result.json"]
    assert entry["sha256"] == sha(parts["draft"]) and entry["copied_from"] == str(parts["draft"].resolve()) and entry["copied_at"]
    assert files["try/try-a"]["sha256"] == sha(parts["try"] / "try.json") and files["try/try-a"]["kind"] == "folder"


def test_a_second_collect_adds_a_try_run_and_keeps_the_rest(parts):
    run = collect_all(parts)
    first = json.loads((run / "run.json").read_text("utf-8"))
    second_try = make_try(parts["tmp"] / "stages" / "try-b", [card(1, parts["names"][1])], started="2026-11-04T12:00:00+00:00")

    again = collect(SITE, "r1", parts["out_root"], tries=[second_try])

    assert again == run
    doc = json.loads((run / "run.json").read_text("utf-8"))
    assert {f["path"] for f in doc["files"]} == {f["path"] for f in first["files"]} | {"try/try-b"}
    kept = next(f for f in doc["files"] if f["path"] == "draft/scan-result.json")
    assert kept["copied_at"] == next(f for f in first["files"] if f["path"] == "draft/scan-result.json")["copied_at"]
    assert (run / "try/try-a").is_dir() and (run / "try/try-b").is_dir()


def test_a_second_collect_replaces_only_the_file_it_is_given(parts):
    run = collect_all(parts)
    newer = write(parts["tmp"] / "stages2" / "scan-result.json", {**load_example("scan-result.restful-booker.json"), "review_notes": ["new note"]})

    collect(SITE, "r1", parts["out_root"], draft=newer)

    assert json.loads((run / "draft/scan-result.json").read_text("utf-8"))["review_notes"] == ["new note"]
    assert (run / "scan/site-map.json").read_bytes() == parts["site_map"].read_bytes()


def test_the_original_next_to_the_draft_is_copied_too(parts):
    shutil.copyfile(parts["draft"], parts["draft"].parent / "scan-result.original.json")

    run = collect_all(parts)

    assert (run / "draft/scan-result.original.json").is_file()


@pytest.mark.parametrize("bad", [
    {"site_map": "missing.json"}, {"draft": "notjson"}, {"manifest": "array"}, {"review": "missing.html"}, {"tries": ["nofolder"]},
])
def test_bad_input_raises_and_writes_nothing(parts, bad):
    junk = parts["tmp"] / "junk"
    junk.mkdir()
    (junk / "notjson").write_text("{oops", "utf-8")
    (junk / "array").write_text("[]", "utf-8")
    args = {k: (junk / v if k != "tries" else [junk / v[0]]) for k, v in bad.items()}

    with pytest.raises(InputError):
        collect(SITE, "r1", parts["out_root"], **args)

    assert not parts["out_root"].exists()


@pytest.mark.parametrize("site_id, name", [("Bad Site", "r1"), ("site", "../escape"), ("site", ""), ("-x", "r1")])
def test_bad_names_are_refused(parts, site_id, name):
    with pytest.raises(InputError):
        collect(site_id, name, parts["out_root"], draft=parts["draft"])


# ---- the page ----

def test_stage_boxes_show_facts_from_the_files(parts):
    html = page_of(parts)

    assert "scan ok, draft" in html and "try 1 ok / 1 failed" in html
    n = len(parts["names"])
    assert f"{n} tools" in html                                       # the draft box
    assert f"{n - 1} tools in the manifest" in html and f"1 in the draft but not in the manifest: {parts['names'][0]}" in html
    assert 'href="review/review.html"' in html
    assert "uv run playwright show-trace" in html and "try/try-a/trace.zip" in html
    assert 'href="try/try-a/report.html"' in html


def test_the_scan_box_lists_the_explorer_tasks_that_never_ran(parts):
    # #340: the explorer writes the tasks it planned but never ran into not_explored (#333)
    site_map = load_example("site-map.restful-booker.json")
    site_map["not_explored"] = [
        {"target": "https://example.test/events", "reason": "task_not_run", "detail": "find this week's events (token budget reached)"},
        {"target": "https://example.test/search", "reason": "task_not_run", "detail": "search <b>parking</b> (time limit)"},
        {"target": "https://example.test/admin", "reason": "auth", "detail": "needs a login"},
    ]
    html = page_of(parts, site_map=write(parts["tmp"] / "explored" / "site-map.json", site_map))

    assert "2 explorer tasks never ran" in html
    assert "find this week&#x27;s events (token budget reached)" in html and "https://example.test/events" in html
    assert "search &lt;b&gt;parking&lt;/b&gt; (time limit)" in html and "<b>parking</b>" not in html     # model text is escaped
    assert "needs a login" not in html                                       # other reasons are not tasks
    assert "scan ok (2 tasks not run)" in html                               # the short stage line, as the index shows it
    assert "scanner:" not in html and "explorer:" in html                    # no steps or flows, but the explorer made it
    assert "scan ok (2 tasks not run)" in (parts["out_root"] / "index.html").read_text("utf-8")


def test_a_task_listed_twice_or_without_a_goal_is_one_clear_line(parts):
    # a seed map's entries are kept by the explorer, so the same task can be there twice; a hand-edited map may have no goal
    site_map = load_example("site-map.restful-booker.json")
    twice = {"target": "https://example.test/events", "reason": "task_not_run", "detail": "find events (budget)"}
    site_map["not_explored"] = [twice, dict(twice), {"target": "https://example.test/x", "reason": "task_not_run", "detail": None}]
    html = page_of(parts, site_map=write(parts["tmp"] / "explored" / "site-map.json", site_map))

    assert "2 explorer tasks never ran" in html and html.count("find events (budget)") == 1
    assert "(no goal recorded)" in html and "None <span" not in html          # the scan line, not the review box's schema note


def test_a_site_map_where_every_task_ran_shows_no_line(parts):
    html = page_of(parts)

    assert "never ran" not in html and "tasks not run" not in html


def test_missing_stages_say_so_and_give_the_command(parts):
    run = collect(SITE, "r1", parts["out_root"], draft=parts["draft"])
    build_page(run)

    html = (run / "run.html").read_text("utf-8")

    assert html.count("missing</span>") >= 3
    assert "uv run webmcp-forge-scan &lt;site-url&gt; --site-id restful-booker-local" in html
    assert "uv run webmcp-forge-publish publish" in html and "--approve" in html
    assert "uv run webmcp-forge-try restful-booker-local --manifest" in html
    assert "uv run webmcp-forge-publish review" in html


def test_rows_join_the_stages_by_tool_name(parts):
    html = page_of(parts)
    unpublished, tried_ok, tried_bad = parts["names"][0], parts["names"][1], parts["names"][2]

    assert "in the draft but not published" in row_of(html, unpublished)
    ok_row = row_of(html, tried_ok)
    assert 'href="try/try-a/report.html#tool-1"' in ok_row and ">yes<" in ok_row
    bad_row = row_of(html, tried_bad)
    assert "published, but failed in try" in bad_row and 'href="try/try-a/report.html#tool-2"' in bad_row
    assert 'data-f="' in bad_row and "failed" in re.search(r'data-f="([^"]*)"', bad_row).group(1).split()


def test_the_scan_column_resolves_evidence_against_the_site_map(parts):
    html = page_of(parts)
    draft = load_example("scan-result.restful-booker.json")
    name = parts["names"][1]
    first_request = draft["evidence"][name]["request_ids"][0]

    row = row_of(html, name)

    assert f"<code>{first_request}</code>" in row
    assert "missing from the site map" not in row


def test_an_evidence_id_that_the_site_map_lacks_is_shown_as_missing(parts):
    draft = load_example("scan-result.restful-booker.json")
    draft["evidence"][parts["names"][1]]["request_ids"].append("r999999")
    bad_draft = write(parts["tmp"] / "bad" / "scan-result.json", draft)

    html = page_of(parts, draft=bad_draft)

    row = row_of(html, parts["names"][1])
    assert "<code>r999999</code>" in row and "missing from the site map" in row
    assert "breaks at scan" in row


def test_a_tool_that_only_the_try_knows_is_still_a_row(parts):
    extra = make_try(parts["tmp"] / "stages" / "try-c", [card(1, "ghost_tool", "ok")])

    html = page_of(parts, tries=[extra])

    ghost = row_of(html, "ghost_tool")
    assert "not in the draft" in ghost


def test_a_tool_the_newest_try_did_not_run_is_marked_not_tried(parts):
    html = page_of(parts)

    assert len(parts["names"]) > 3
    assert "published, but not tried" in row_of(html, parts["names"][3])


def test_several_try_runs_are_listed_newest_first(parts):
    newer = make_try(parts["tmp"] / "stages" / "try-new", [card(1, parts["names"][1], "error", "error: later")], started="2026-11-05T09:00:00+00:00")

    html = page_of(parts, tries=[parts["try"], newer])

    assert html.index("try-new") < html.index("try-a")
    assert "try 0 ok / 1 failed" in html                              # the line names the newest run


def test_hostile_text_is_escaped(parts):
    evil = "<img src=x onerror=alert(1)>"
    draft = load_example("scan-result.restful-booker.json")
    draft["manifest"]["tools"][1]["description"] = evil
    draft["review_notes"] = [f"{parts['names'][1]}: {evil}"]
    evil_try = make_try(parts["tmp"] / "stages" / "try-evil", [card(1, parts["names"][1], "error", evil)])

    html = page_of(parts, draft=write(parts["tmp"] / "evil" / "scan-result.json", draft), tries=[evil_try])

    assert evil not in html and "&lt;img src=x onerror=alert(1)&gt;" in html
    assert "<script>x</script>" not in html


def test_the_page_loads_nothing_from_the_network(parts):
    html = page_of(parts)

    assert "default-src &#x27;none&#x27;" in html
    assert not re.search(r'(src|href)="(https?:)?//', html)
    assert "<img" not in html and "<link" not in html and "@import" not in html and "url(" not in html
    assert re.search(r'<script>[^<]*</script>', html)                 # only the page's own filter script, allowed by hash
    assert not re.search(r'<script src', html)


def test_a_second_draft_without_an_original_drops_the_old_original(parts):
    shutil.copyfile(parts["draft"], parts["draft"].parent / "scan-result.original.json")
    run = collect_all(parts)
    other = write(parts["tmp"] / "other" / "scan-result.json", load_example("scan-result.restful-booker.json"))

    collect(SITE, "r1", parts["out_root"], draft=other)

    assert not (run / "draft/scan-result.original.json").exists()


def test_page_refuses_a_folder_that_is_not_a_run_and_writes_nothing(parts):
    stray = parts["tmp"] / "out" / "golden-fork-local"
    stray.mkdir(parents=True)

    with pytest.raises(InputError, match="no run.json"):
        build_page(stray)

    assert not (parts["tmp"] / "index.html").exists() and not (stray / "run.html").exists()


def test_an_unreadable_draft_is_a_missing_box_with_the_reason_and_the_index_agrees(parts):
    run = collect_all(parts)
    (run / "draft/scan-result.json").write_text("{oops", "utf-8")

    build_page(run)

    html = (run / "run.html").read_text("utf-8")
    assert "not valid JSON" in html
    assert "draft missing" in json.loads((run / "run.json").read_text("utf-8"))["summary"]


def test_a_draft_with_two_tools_of_one_name_gets_one_row(parts):
    draft = load_example("scan-result.restful-booker.json")
    draft["manifest"]["tools"].append(dict(draft["manifest"]["tools"][0]))

    html = page_of(parts, draft=write(parts["tmp"] / "dup" / "scan-result.json", draft))

    assert html.count(f'<td class="name"><code>{parts["names"][0]}</code>') == 1


def test_every_link_on_the_page_is_relative_and_points_at_a_file(parts):
    run = collect_all(parts)
    build_page(run)
    html = (run / "run.html").read_text("utf-8")

    for href in re.findall(r'href="([^"]+)"', html):
        target = (run / href.split("#")[0]).resolve()
        assert not href.startswith(("/", "http", "file:")), href
        assert target.exists(), href


def test_a_folder_the_stages_wrote_to_directly_gets_a_page(parts):
    run = new_run(SITE, "direct", parts["out_root"])
    # what `--out <run>` makes: <run>/<site_id>/site-map.json and scan-result.json, plus the manifest and review folders
    for source, target in ((parts["site_map"], f"{SITE}/site-map.json"), (parts["draft"], f"{SITE}/scan-result.json"),
                           (parts["manifest"], f"manifest/{SITE}.json"), (parts["review"], "review/review.html")):
        (run / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, run / target)
    shutil.copytree(parts["try"], run / "try" / "try-a")

    html = build_page(run).read_text("utf-8")

    n = len(parts["names"])
    assert f"scan ok, draft {n} tools, published {n - 1}, try 1 ok / 1 failed" in html
    assert json.loads((run / "run.json").read_text("utf-8"))["summary"].startswith("scan ok")


def test_a_broken_stage_file_shows_as_a_box_not_a_crash(parts):
    run = collect_all(parts)
    (run / "scan/site-map.json").write_text("{oops", "utf-8")

    build_page(run)

    html = (run / "run.html").read_text("utf-8")
    assert "is not valid JSON" in html


# ---- the index ----

def test_index_lists_runs_newest_first_with_the_stage_line(parts):
    collect_all(parts, name="old")
    build_page(parts["out_root"] / SITE / "old")
    run_json = parts["out_root"] / SITE / "old" / "run.json"
    doc = json.loads(run_json.read_text("utf-8"))
    doc["updated"] = "2020-01-01T00:00:00+00:00"
    run_json.write_text(json.dumps(doc), "utf-8")
    collect_all(parts, name="new")
    build_page(parts["out_root"] / SITE / "new")

    html = (parts["out_root"] / "index.html").read_text("utf-8")

    assert html.index(">new<") < html.index(">old<")
    assert f'href="{SITE}/new/run.html"' in html
    assert "scan ok, draft" in html and "try 1 ok / 1 failed" in html
    assert build_index(parts["out_root"]) == parts["out_root"] / "index.html"


# ---- the command line ----

def test_cli_collect_prints_the_page_path_and_exits_0(parts, capsys):
    code = main(["collect", SITE, "--name", "cli", "--out-root", str(parts["out_root"]), "--draft", str(parts["draft"]),
                 "--site-map", str(parts["site_map"]), "--try", str(parts["try"])])

    out = capsys.readouterr().out
    assert code == 0 and out.strip().endswith("run.html") and out.startswith("wrote ")
    assert (parts["out_root"] / SITE / "cli" / "run.html").is_file() and (parts["out_root"] / "index.html").is_file()


def test_cli_page_builds_again(parts, capsys):
    run = collect_all(parts)

    assert main(["page", str(run)]) == 0
    assert capsys.readouterr().out.strip().endswith("run.html")


def test_cli_new_makes_the_folders_the_stages_write_into(parts, capsys):
    assert main(["new", SITE, "--name", "fresh", "--out-root", str(parts["out_root"])]) == 0
    run = parts["out_root"] / SITE / "fresh"
    assert all((run / d).is_dir() for d in ("review", "manifest", "try"))
    assert capsys.readouterr().out.startswith("made ")
    assert main(["new", "Bad Site", "--out-root", str(parts["out_root"])]) == 2


def test_cli_bad_input_exits_2_and_writes_nothing(parts, capsys):
    assert main(["collect", SITE, "--name", "x", "--out-root", str(parts["out_root"]), "--draft", str(parts["tmp"] / "nope.json")]) == 2
    assert "webmcp-forge-run:" in capsys.readouterr().err
    assert not parts["out_root"].exists()
    assert main(["page", str(parts["tmp"] / "no-such-folder")]) == 2
    assert main(["collect", "Bad Site", "--name", "x", "--out-root", str(parts["out_root"])]) == 2


# ---- code version (#336) ----

def _git(repo: Path, *args: str) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], capture_output=True, text=True, check=True).stdout.strip()


def _repo(tmp: Path, behind: int = 0) -> Path:
    repo = tmp / "checkout"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.txt").write_text("1", "utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "one")
    for i in range(behind):                                    # origin/main is `behind` commits ahead of HEAD
        (repo / "a.txt").write_text(str(i + 2), "utf-8")
        _git(repo, "commit", "-qam", f"more {i}")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    if behind:
        _git(repo, "reset", "-q", "--hard", f"HEAD~{behind}")
    return repo


def test_code_version_level_behind_dirty_and_unknown(tmp_path):
    from webmcp_forge_run.code_version import code_version
    level = code_version(_repo(tmp_path))
    assert level["status"] == "ok" and level["behind_main"] == 0 and level["dirty"] is False and len(level["commit"]) == 40

    other = tmp_path / "other"
    other.mkdir()
    behind_repo = _repo(other, behind=3)
    (behind_repo / "a.txt").write_text("changed", "utf-8")
    behind = code_version(behind_repo)
    assert behind["status"] == "behind" and behind["behind_main"] == 3 and behind["dirty"] is True

    plain = tmp_path / "plain"
    plain.mkdir()
    assert code_version(plain)["status"] == "unknown" and code_version(plain)["commit"] is None


def test_code_version_without_git_is_unknown(tmp_path, monkeypatch):
    from webmcp_forge_run.code_version import code_version
    monkeypatch.setenv("PATH", str(tmp_path))
    assert code_version(tmp_path)["status"] == "unknown"


def test_run_json_history_grows_only_when_the_commit_changes_and_the_page_says_mixed(parts, monkeypatch):
    import webmcp_forge_run.collect as collect_mod
    cv = {"commit": "a" * 40, "branch": "main", "dirty": False, "behind_main": 0, "status": "ok"}
    monkeypatch.setattr(collect_mod, "code_version", lambda: dict(cv))
    run = collect_all(parts)
    build_page(run)
    doc = json.loads((run / "run.json").read_text("utf-8"))
    assert doc["code_version"]["commit"] == "a" * 40 and len(doc["code_history"]) == 1
    assert "Mixed code" not in (run / "run.html").read_text("utf-8")

    cv.update(commit="b" * 40, behind_main=2, status="behind", branch="x<script>")
    build_page(run)
    build_page(run)
    doc = json.loads((run / "run.json").read_text("utf-8"))
    assert [h["commit"] for h in doc["code_history"]] == ["a" * 40, "b" * 40]
    html = (run / "run.html").read_text("utf-8")
    assert "Mixed code" in html and "2 commits behind origin/main" in html and "bbbbbbb" in html and "x<script>" not in html
    assert "bbbbbbb on x&lt;script&gt;" in html
    assert "bbbbbbb on x&lt;script&gt;" in (parts["out_root"] / "index.html").read_text("utf-8")


def _stamped_page(parts, monkeypatch, scanner, explorer, agent, here="b" * 40):
    import webmcp_forge_run.collect as collect_mod
    monkeypatch.setattr(collect_mod, "code_version", lambda: {"commit": here, "branch": "main", "dirty": False, "behind_main": 0, "status": "ok"})
    site_map = load_example("site-map-explorer.json")
    site_map["scan"]["code"] = scanner
    site_map["scan"]["explorer"]["code"] = explorer
    draft = load_example("scan-result.restful-booker.json")
    draft["scan"]["code"] = agent
    return page_of(parts, site_map=write(parts["tmp"] / "stamped" / "site-map.json", site_map),
                   draft=write(parts["tmp"] / "stamped" / "scan-result.json", draft))


def test_each_stage_box_says_which_code_made_it_and_mixed_stages_are_flagged(parts, monkeypatch):
    # #341: the scanner, the explorer and the agent stamp their own output; the stages are compared with each other
    html = _stamped_page(parts, monkeypatch, {"commit": "a" * 40, "dirty": False}, {"commit": "c" * 40, "dirty": True},
                         {"commit": "a" * 40, "dirty": None})

    assert "code: aaaaaaa (scanner), ccccccc (explorer, tracked files changed)" in html
    assert "code: aaaaaaa (drafter, changes unknown)" in html               # git status failed: not shown as clean
    assert ("Mixed code across stages: aaaaaaa (scanner), ccccccc (explorer, tracked files changed), "
            "aaaaaaa (drafter, changes unknown)") in html


def test_one_commit_with_changed_files_in_one_stage_is_other_code(parts, monkeypatch):
    clean = {"commit": "a" * 40, "dirty": False}
    html = _stamped_page(parts, monkeypatch, clean, clean, {"commit": "a" * 40, "dirty": True})

    assert "Mixed code across stages" in html and "aaaaaaa (drafter, tracked files changed)" in html


def test_stages_from_one_commit_are_not_flagged_after_the_checkout_moved_on(parts, monkeypatch):
    # every stage ran from aaaaaaa; the page is built later from bbbbbbb (a git pull): nothing is mixed
    same = {"commit": "a" * 40, "dirty": False}
    html = _stamped_page(parts, monkeypatch, same, same, same, here="b" * 40)

    assert "code: aaaaaaa (scanner), aaaaaaa (explorer)" in html and "Mixed code across stages" not in html


def test_an_unknown_stage_next_to_known_ones_is_flagged(parts, monkeypatch):
    html = _stamped_page(parts, monkeypatch, {"commit": "a" * 40, "dirty": False}, {"commit": "a" * 40, "dirty": False},
                         {"commit": None, "dirty": None})

    assert "code: unknown (drafter)" in html and "Mixed code across stages" in html


def test_a_stage_without_a_stamp_shows_no_code_line(parts):
    html = page_of(parts)

    assert "code: " not in html


def test_cli_warns_only_when_behind(parts, capsys, monkeypatch):
    import webmcp_forge_run.cli as cli_mod
    for status, expect in (("behind", True), ("unknown", False), ("ok", False)):
        monkeypatch.setattr(cli_mod, "code_version", lambda s=status: {"status": s, "behind_main": 4})
        assert main(["new", SITE, "--name", f"w-{status}", "--out-root", str(parts["out_root"])]) == 0
        err = capsys.readouterr().err
        assert ("4 commit(s) behind origin/main" in err) is expect


def test_code_version_unknown_when_shallow_or_status_fails(tmp_path, monkeypatch):
    import webmcp_forge_run.code_version as cvm
    repo = _repo(tmp_path)
    real = cvm._git
    monkeypatch.setattr(cvm, "_git", lambda r, *a: "true" if a[0] == "rev-parse" and "--is-shallow-repository" in a else real(r, *a))
    assert cvm.code_version(repo)["status"] == "unknown"
    monkeypatch.setattr(cvm, "_git", real)
    import webmcp_forge_schema.code_stamp as stamp_mod                 # git status runs in the shared stamp (#341)
    real_stamp = stamp_mod._git
    monkeypatch.setattr(stamp_mod, "_git", lambda r, *a: None if "status" in a else real_stamp(r, *a))
    assert cvm.code_version(repo)["status"] == "unknown"
