"""#486: webmcp-forge-replay --repair: sort the failed checks, explore requests, at most 2 rounds (no browser, no model)."""
import copy
import json

from webmcp_forge_schema import EXAMPLES_DIR
from webmcp_forge_schema.rescan import site_map_sha256

from webmcp_forge_explorer.replay import drop_replay_notes
from webmcp_forge_explorer.replay_repair import add_explore_requests, replay_rounds, sort_failures

DRAFT = json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))
SITE_MAP = json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
HASH = site_map_sha256(SITE_MAP)
NAMES = [t["name"] for t in DRAFT["manifest"]["tools"]]


class Usage:
    input_tokens, output_tokens = 100, 20


def _with_checks(draft, failed):
    out = copy.deepcopy(draft)
    out["checks"] = {n: ({"status": "failed", "reason": failed[n]} if n in failed else
                         {"status": "passed", "reason": "ok"}) for n in NAMES if n in {t["name"] for t in out["manifest"]["tools"]}}
    return out


def _dom(draft, *names):
    out = copy.deepcopy(draft)
    for t in out["manifest"]["tools"]:
        if t["name"] in names:
            t["action"] = {"type": "dom_simulation", "steps": [{"op": "click", "selector": "a#x"}]}
    return out


def test_failures_are_sorted_by_what_can_fix_them():
    draft = _with_checks(_dom(DRAFT, "search_rooms", "create_booking"), {"get_room": "the call with roomid=1 answered 404",
                                 "search_rooms": "page load 1: step 1 (fill input.q) is not on the page",
                                 "create_booking": "passed on page load 1, failed on page load 2 (does a selector "
                                                   "change between loads?): step 2 (click a#x) is not on the page"})
    draft["checks"]["send_contact_message"] = {"status": "not checked", "reason": "it is consequential"}
    agent, explore = sort_failures(draft)
    assert agent == {"get_room": "the call with roomid=1 answered 404"}
    assert set(explore) == {"search_rooms", "create_booking"}


def test_an_explore_failure_becomes_one_rescan_request_on_the_tools_page():
    out, left = add_explore_requests(DRAFT, {"search_rooms": "step 1 is not on the page"}, SITE_MAP, HASH)
    assert left == {}
    [ask] = out["rescan_requests"]
    assert ask["kind"] == "explore" and ask["id"] == "r1" and "(tool search_rooms)" in ask["reason"]
    assert out["rescan_site_map_sha256"] == HASH
    again, left = add_explore_requests(out, {"search_rooms": "step 1 is not on the page"}, SITE_MAP, HASH)
    assert again["rescan_requests"] == out["rescan_requests"] and left == {}   # one experiment per tool


def test_a_list_made_for_another_site_map_gets_a_note_not_a_request():
    draft = {**copy.deepcopy(DRAFT), "rescan_requests": [{"id": "r1", "kind": "page", "target": {"url": "/"},
                                                          "reason": "x", "evidence": [{"page": "/"}]}],
             "rescan_site_map_sha256": "0" * 64}
    out, left = add_explore_requests(draft, {"search_rooms": "not on the page"}, SITE_MAP, HASH)
    assert "another site map" in left["search_rooms"] and len(out["rescan_requests"]) == 1
    assert any(n.startswith("code: search_rooms: the replay failed") and "fix it by hand" in n for n in out["review_notes"])


def test_old_replay_notes_of_a_tool_are_dropped():
    notes = ["get_room: replay failed: x - fix or remove", "get_room: preflight passed (all 1 steps)",
             "get_room: not verified: y", "get_room: not replayed, check by hand (it is consequential)",
             "get_room: not verified on /room/1: y", "get_room: preflight on /room/1 tried to send GET /x; check by hand",
             "get_room_unavailable_dates: replay passed", "code: get_room: repaired after replay round 1",
             "get_room: not verified by hand yet"]   # not a replay note: kept
    assert drop_replay_notes(notes, {"get_room"}) == notes[6:]   # #620: the notes that name their page too


def _rounds(failing_per_round, rounds=2, draft=DRAFT, repaired=None):
    """replay_rounds with a fake replay (round i fails the tools in failing_per_round[i]) and a fake repair."""
    seen = {"replays": 0, "repairs": []}

    def replay(d):
        i = seen["replays"]
        seen["replays"] += 1
        return _with_checks(d, failing_per_round[min(i, len(failing_per_round) - 1)])

    def repair(d, failures, round_no):
        seen["repairs"].append((round_no, dict(failures)))
        out = copy.deepcopy(d)
        out["review_notes"].append(f"code: repaired round {round_no}")
        if repaired:
            repaired(out)
        return out, Usage(), []

    lines = []
    out = replay_rounds(draft, rounds, replay, repair, SITE_MAP, HASH, log=lines.append)
    return out, seen, lines


def test_two_rounds_at_most_and_each_repair_is_replayed():
    fail = {"get_room": "answered 404"}
    out, seen, lines = _rounds([fail, fail, fail, fail], rounds=2)
    assert [r for r, _ in seen["repairs"]] == [1, 2] and seen["replays"] == 3   # replay, (repair, replay) x 2
    assert out["checks"]["get_room"]["status"] == "failed"                        # the last replay's result
    assert lines[0].startswith("replay round 0") and "still failed: get_room" in lines[-1]
    assert any("120 tokens" in line for line in lines)


def test_it_stops_when_nothing_is_left_for_the_agent():
    out, seen, _ = _rounds([{"get_room": "answered 404"}, {}], rounds=2)
    assert len(seen["repairs"]) == 1 and seen["replays"] == 2
    assert out["checks"]["get_room"]["status"] == "passed"


def test_an_explore_failure_is_not_sent_to_the_agent():
    out, seen, _ = _rounds([{"search_rooms": "page load 1: step 1 (click a) is not on the page"}], rounds=2,
                           draft=_dom(DRAFT, "search_rooms"))
    assert seen["repairs"] == [] and seen["replays"] == 1
    assert [a["kind"] for a in out["rescan_requests"]] == ["explore"]


def test_repair_needs_the_site_map_and_a_model(tmp_path, monkeypatch, capsys):
    import shutil

    from webmcp_forge_explorer.replay_cli import main
    monkeypatch.delenv("WEBMCP_FORGE_MODEL", raising=False)
    draft = shutil.copy(EXAMPLES_DIR / "scan-result.restful-booker.json", tmp_path / "scan-result.json")
    assert main([str(draft), "--repair", "1"]) == 2
    assert "site-map.json" in capsys.readouterr().err
    shutil.copy(EXAMPLES_DIR / "site-map.restful-booker.json", tmp_path / "site-map.json")
    monkeypatch.setenv("TOOL_CREATOR_MODEL", "old-model")
    assert main([str(draft), "--repair", "1"]) == 2
    err = capsys.readouterr().err
    assert "model id" in err and "your environment has TOOL_CREATOR_MODEL, the old name" in err    # #594


def test_an_api_reason_that_quotes_the_words_goes_to_the_agent():
    draft = _with_checks(DRAFT, {"get_room": 'the call with {"q": "is not on the page"} answered 404'})
    assert set(sort_failures(draft)[0]) == {"get_room"}


def test_an_explore_failure_without_a_request_never_goes_to_the_agent():
    draft = _dom(DRAFT, "search_rooms")
    draft["rescan_requests"] = [{"id": f"r{i}", "kind": "explore", "target": {"url": "/"}, "reason": "x",
                                 "evidence": [{"page": "/"}]} for i in range(1, 6)]
    draft["rescan_site_map_sha256"] = HASH
    out, seen, _ = _rounds([{"search_rooms": "page load 1: step 1 (click a) is not on the page"}], draft=draft)
    assert seen["repairs"] == [] and len(out["rescan_requests"]) == 5
    assert any("5 explore requests" in n for n in out["review_notes"])


def test_a_repaired_tool_that_is_not_checked_again_stays_failed():
    # the fix made get_room consequential, so the new replay does not run it: no proof, so it stays failed
    seen2 = {"n": 0}

    def replay(d):
        seen2["n"] += 1
        out = _with_checks(d, {"get_room": "answered 404"} if seen2["n"] == 1 else {})
        if seen2["n"] > 1:
            out["checks"]["get_room"] = {"status": "not checked", "reason": "it is consequential"}
        return out

    def repair(d, failures, round_no):
        return copy.deepcopy(d), Usage(), []

    out = replay_rounds(DRAFT, 1, replay, repair, SITE_MAP, HASH, log=lambda line: None)
    assert out["checks"]["get_room"]["status"] == "failed"
    assert "did not pass it: it is consequential" in out["checks"]["get_room"]["reason"]


def test_a_failure_of_the_last_replay_still_gets_its_explore_request():
    out, seen, _ = _rounds([{"get_room": "answered 404"},
                            {"search_rooms": "page load 1: step 1 (click a) is not on the page"}],
                           rounds=1, draft=_dom(DRAFT, "search_rooms"))
    assert len(seen["repairs"]) == 1 and [a["kind"] for a in out["rescan_requests"]] == ["explore"]


def test_repair_checks_the_site_map_and_the_provider(tmp_path, monkeypatch, capsys):
    import shutil

    from webmcp_forge_explorer.replay_cli import main
    draft = shutil.copy(EXAMPLES_DIR / "scan-result.restful-booker.json", tmp_path / "scan-result.json")
    other = copy.deepcopy(SITE_MAP)
    other["scan"]["site_id"] = "another-site"
    (tmp_path / "site-map.json").write_text(json.dumps(other), "utf-8")
    assert main([str(draft), "--repair", "1", "--model", "m"]) == 2
    assert "another-site" in capsys.readouterr().err
    (tmp_path / "site-map.json").write_text("[]", "utf-8")
    assert main([str(draft), "--repair", "1", "--model", "m"]) == 2
    shutil.copy(EXAMPLES_DIR / "site-map.restful-booker.json", tmp_path / "site-map.json")
    monkeypatch.setenv("WEBMCP_FORGE_PROVIDER", "typo")
    assert main([str(draft), "--repair", "1", "--model", "m"]) == 2
    assert "unknown provider" in capsys.readouterr().err


def test_an_old_request_in_a_stale_list_still_gets_the_note():
    draft = _dom(DRAFT, "search_rooms")
    draft["rescan_requests"] = [{"id": "r1", "kind": "explore", "target": {"url": "/"},
                                 "reason": "an old one (tool search_rooms)", "evidence": [{"page": "/"}]}]
    draft["rescan_site_map_sha256"] = "0" * 64
    out, left = add_explore_requests(draft, {"search_rooms": "not on the page"}, SITE_MAP, HASH)
    assert "another site map" in left["search_rooms"]
    assert any("fix it by hand" in n for n in out["review_notes"])
