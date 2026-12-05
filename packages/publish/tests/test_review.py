"""The review page: one HTML file a person reads instead of the raw draft JSON (`webmcp-forge-publish review`)."""
import base64
import copy
import hashlib
import html
import json
import re
from pathlib import Path

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish.cli import main
from webmcp_forge_publish.dashboard import render_page
from webmcp_forge_publish.review import find_drafts, load_draft


def load(name):
    return json.loads((EXAMPLES_DIR / name).read_text("utf-8"))


def put_draft(folder: Path, draft=None, *, site_map=True, name="scan-result.json") -> Path:
    """Write a draft (default: the restful-booker example) and, unless told not to, its site-map next to it."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(draft if draft is not None else load("scan-result.restful-booker.json"), indent=2), "utf-8")
    if site_map is True:
        site_map = load("site-map.restful-booker.json")
    if site_map:
        (folder / "site-map.json").write_text(json.dumps(site_map), "utf-8")
    return path


def tool(review, name):
    return next(t for t in review.tools if t.name == name)


@pytest.fixture
def draft():
    return copy.deepcopy(load("scan-result.restful-booker.json"))


# --- finding the drafts ------------------------------------------------------------------------

def test_a_folder_is_searched_for_every_draft_inside_it(tmp_path):
    b = put_draft(tmp_path / "out" / "b-site")
    a = put_draft(tmp_path / "out" / "compare" / "a-run" / "a-site")

    assert find_drafts([tmp_path / "out"]) == [b, a]          # sorted by path: "b-site" < "compare"


def test_a_file_path_is_used_as_it_is(tmp_path):
    path = put_draft(tmp_path, name="draft-v2.json")

    assert find_drafts([path]) == [path]


def test_the_same_draft_named_twice_is_listed_once(tmp_path):
    path = put_draft(tmp_path / "site")

    assert find_drafts([path, tmp_path]) == [path]


def test_a_path_that_does_not_exist_is_bad_input(tmp_path):
    with pytest.raises(ValueError, match="no such file or folder"):
        find_drafts([tmp_path / "nope"])


def test_a_folder_without_drafts_is_bad_input(tmp_path):
    with pytest.raises(ValueError, match="no scan-result.json"):
        find_drafts([tmp_path])


# --- what a person must decide -----------------------------------------------------------------

def test_a_good_draft_with_its_site_map_is_ready_to_publish(tmp_path):
    review = load_draft(put_draft(tmp_path / "site"))

    assert review.ready
    assert review.errors == []
    assert [t.name for t in review.tools] == ["search_rooms", "get_room", "get_room_unavailable_dates",
                                             "create_booking", "send_contact_message"]


def test_read_only_confident_tools_without_notes_need_no_decision(tmp_path):
    review = load_draft(put_draft(tmp_path / "site"))

    for name in ("search_rooms", "get_room", "get_room_unavailable_dates"):
        assert tool(review, name).decisions == []
        assert "read" in tool(review, name).flags


def test_a_tool_that_asks_the_visitor_first_needs_a_decision(tmp_path):
    review = load_draft(put_draft(tmp_path / "site"))

    booking = tool(review, "create_booking")
    assert "asks" in booking.flags
    assert any("asks the visitor" in d.lower() for d in booking.decisions)


def test_a_tool_that_changes_data_without_asking_needs_a_decision(tmp_path, draft):
    message = next(t for t in draft["manifest"]["tools"] if t["name"] == "send_contact_message")
    message["consequential"] = False
    del message["requires_end_user_approval"]

    review = load_draft(put_draft(tmp_path / "site", draft))

    flags = tool(review, "send_contact_message").flags
    assert "writes" in flags and "asks" not in flags
    assert any("without asking" in d for d in tool(review, "send_contact_message").decisions)


def test_a_delete_the_draft_calls_harmless_is_must_check_because_the_loader_asks(tmp_path, draft):
    message = next(t for t in draft["manifest"]["tools"] if t["name"] == "send_contact_message")
    message["action"]["request"]["method"] = "DELETE"
    message["consequential"] = False
    del message["requires_end_user_approval"]

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert "loader_asks" in tool(review, "send_contact_message").flags
    assert tool(review, "send_contact_message").must_check
    assert "loader_asks" not in tool(review, "create_booking").flags  # approved: the draft already asks


def test_a_login_pass_to_another_origin_is_must_check_because_the_loader_asks(tmp_path, draft):
    """#230: judged against the draft's manifest.origins, the same rule as the loader's."""
    search = draft["manifest"]["tools"][0]                                       # search_rooms, GET
    search["action"]["request"].update(path="https://api.other.example/rooms", auth=True)
    review = load_draft(put_draft(tmp_path / "site", draft))
    assert "loader_asks" in tool(review, "search_rooms").flags

    assert "approval level: <b>person</b> (it takes your login pass to another site)" in render_page([review], generated_at="now")  # Safety panel

    search["action"]["request"]["path"] = draft["manifest"]["origins"][0] + "/api/room"   # its own site
    review = load_draft(put_draft(tmp_path / "home", draft))
    assert "loader_asks" not in tool(review, "search_rooms").flags


def test_a_get_tool_marked_not_read_only_counts_as_changing_data(tmp_path, draft):
    draft["manifest"]["tools"][0]["annotations"] = {"readOnlyHint": False}       # search_rooms, GET

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert "writes" in tool(review, "search_rooms").flags
    assert any("GET" in d and "readOnlyHint" in d for d in tool(review, "search_rooms").decisions)


def test_a_non_get_call_counts_as_changing_data_even_if_marked_read_only(tmp_path, draft):
    message = next(t for t in draft["manifest"]["tools"] if t["name"] == "send_contact_message")
    message["consequential"] = False
    del message["requires_end_user_approval"]
    message["annotations"] = {"readOnlyHint": True}                              # but it is a POST

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert "writes" in tool(review, "send_contact_message").flags


def test_low_confidence_needs_a_decision_and_0_7_is_not_low(tmp_path, draft):
    draft["evidence"]["get_room"]["confidence"] = 0.55
    draft["evidence"]["search_rooms"]["confidence"] = 0.7

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert "low" in tool(review, "get_room").flags
    assert any("0.55" in d for d in tool(review, "get_room").decisions)
    assert "low" not in tool(review, "search_rooms").flags
    assert tool(review, "search_rooms").decisions == []


def test_a_tool_without_evidence_needs_a_decision(tmp_path, draft):
    del draft["evidence"]["get_room"]

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert "no_evidence" in tool(review, "get_room").flags


def test_review_notes_go_to_the_tools_they_name_and_the_rest_to_the_site(tmp_path):
    review = load_draft(put_draft(tmp_path / "site"))

    assert tool(review, "create_booking").notes == [
        "create_booking creates a real reservation -> marked consequential.",
        "create_booking: depositpaid is hardcoded to false: the public form never sets it.",
        "create_booking: POST /api/booking was only seen in JavaScript (main.js), never recorded, because mutations were off; check its method and body by hand.",
    ]
    assert tool(review, "send_contact_message").notes == ["send_contact_message sends a message to the owner -> marked consequential."]
    assert tool(review, "search_rooms").notes == []
    assert review.site_notes == ["Evidence ids refer to site-map.restful-booker.json."]


def test_a_tool_name_inside_a_longer_name_is_not_a_match(tmp_path, draft):
    draft["review_notes"] = ["get_room_unavailable_dates: the calendar needs a room id."]

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert tool(review, "get_room").notes == []
    assert tool(review, "get_room_unavailable_dates").notes == ["get_room_unavailable_dates: the calendar needs a room id."]


def test_a_validator_error_goes_to_the_tool_it_names_and_blocks_publish(tmp_path, draft):
    booking = next(t for t in draft["manifest"]["tools"] if t["name"] == "create_booking")
    booking["action"]["request"]["path"] = "/api/bookings"                       # never observed

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert not review.ready
    assert any("/api/bookings" in e for e in tool(review, "create_booking").errors)
    assert "problem" in tool(review, "create_booking").flags
    assert tool(review, "search_rooms").errors == []


def test_a_schema_error_goes_to_the_tool_at_its_position(tmp_path, draft):
    draft["manifest"]["tools"][2]["description"] = ""                         # get_room_unavailable_dates

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert not review.ready
    assert any("description" in e for e in tool(review, "get_room_unavailable_dates").errors)
    assert tool(review, "get_room").errors == []


def test_validation_errors_left_by_the_agent_block_publish(tmp_path, draft):
    draft["validation_errors"] = ["search_rooms: query roomid is not in the request"]

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert not review.ready
    assert tool(review, "search_rooms").errors == ["search_rooms: query roomid is not in the request"]


def test_without_a_site_map_the_draft_is_not_ready(tmp_path):
    review = load_draft(put_draft(tmp_path / "site", site_map=False))

    assert not review.ready
    assert any("site-map" in e for e in review.errors)


def test_a_file_that_is_not_json_is_reported_not_crashed(tmp_path):
    path = tmp_path / "scan-result.json"
    path.write_text("{ not json", "utf-8")

    review = load_draft(path)

    assert not review.ready
    assert "not valid JSON" in review.read_error
    assert review.tools == []
    assert "not valid JSON" in render_page([review], generated_at="2026-10-21 12:00")


def test_a_broken_manifest_still_loads_and_is_not_ready(tmp_path, draft):
    draft["manifest"]["tools"] = [{"name": 3}, "not a tool", {"name": "half_a_tool", "action": "x"}]
    draft["evidence"] = []
    draft["review_notes"] = "not a list"
    draft["skipped"] = [1, {"target": None}]

    review = load_draft(put_draft(tmp_path / "site", draft))
    html = render_page([review], generated_at="2026-10-21 12:00")

    assert not review.ready
    assert "half_a_tool" in html


def test_site_wide_things_a_person_must_check(tmp_path, draft):
    draft["manifest"]["endpoint_allowlist"] = ["https://api.example.com"]
    draft["manifest"]["auth"] = {"token": {"from": "cookie", "name": "session"}, "send": {"header": "Authorization"}}

    review = load_draft(put_draft(tmp_path / "site", draft))

    text = " ".join(review.site_decisions)
    assert "https://api.example.com" in text
    assert "auth block" in text
    assert "skipped 4" in " ".join(review.site_info)                            # the example skips four things: good to know


def test_sites_that_may_frame_the_site_are_a_thing_to_check(tmp_path, draft):
    draft["manifest"]["allow_in_frames_from"] = ["https://partner.example", "https://other.example"]

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert review.ready
    [line] = [d for d in review.site_decisions if "frame" in d]
    assert "https://partner.example, https://other.example" in line


def test_a_listed_frame_site_without_https_gets_a_warning(tmp_path, draft):
    draft["manifest"]["allow_in_frames_from"] = ["http://partner.example", "https://safe.example", "http://localhost:8090"]

    review = load_draft(put_draft(tmp_path / "site", draft))

    [line] = [d for d in review.site_decisions if "frame" in d]
    assert "Not encrypted: http://partner.example (" in line     # only the one that is not localhost


def test_a_draft_with_no_frame_list_has_no_frame_line(tmp_path, draft):
    review, html = page_for(tmp_path, draft)

    assert not [d for d in review.site_decisions + review.site_info if "frame" in d]
    assert "May frame the site" not in html


def test_the_facts_block_lists_the_sites_that_may_frame_the_site(tmp_path, draft):
    draft["manifest"]["allow_in_frames_from"] = ["https://partner.example"]

    _, html = page_for(tmp_path, draft)

    assert "May frame the site" in html and "https://partner.example" in html


# --- the page ----------------------------------------------------------------------------------

def page_for(tmp_path, draft=None, site_map=True):
    review = load_draft(put_draft(tmp_path / "site", draft, site_map=site_map))
    return review, render_page([review], generated_at="2026-10-21 12:00")


def section(html: str, cls: str) -> str:
    match = re.search(rf'<section class="{cls}".*?</section>', html, re.S)
    assert match, f"no section {cls}"
    return match.group(0)


def test_the_page_shows_the_site_and_every_tool_with_its_inputs(tmp_path):
    _, html = page_for(tmp_path)

    assert "restful-booker-local" in html
    for name in ("search_rooms", "get_room", "get_room_unavailable_dates", "create_booking", "send_contact_message"):
        assert f">{name}<" in html
    assert "roomid" in html                         # an input of get_room
    assert "POST /api/booking" in html              # what create_booking calls


def test_the_decision_list_names_the_tools_to_look_at_and_not_the_routine_ones(tmp_path):
    _, html = page_for(tmp_path)

    decisions = section(html, "decisions")
    assert "create_booking" in decisions and "send_contact_message" in decisions
    assert "search_rooms" not in decisions


def test_the_decision_list_puts_the_most_serious_first(tmp_path, draft):
    draft["validation_errors"] = ["send_contact_message: body key subject is not in the request"]   # last tool, a problem
    draft["evidence"]["get_room"]["confidence"] = 0.5                                                # unsure

    _, html = page_for(tmp_path, draft)

    decisions = section(html, "decisions")
    order = [decisions.index(f"<code>{name}</code>") for name in ("send_contact_message", "get_room", "create_booking")]
    assert order == sorted(order)                  # problem, then unsure, then asks first


def test_without_a_site_map_evidence_is_shown_as_ids_and_says_why(tmp_path):
    _, html = page_for(tmp_path, site_map=False)

    assert "<code>r5</code>" in html
    assert "so the evidence shows only ids" in html


def test_evidence_ids_are_shown_as_the_pages_and_requests_they_point_to(tmp_path):
    _, html = page_for(tmp_path)

    assert "POST /api/message → 200" in html                # r5, the contact form's request and its answer
    assert "/reservation/1" in html                         # p2, the page of get_room
    assert "Check Availability" in html                     # a1, the button behind search_rooms


def test_a_ready_draft_shows_the_exact_publish_command(tmp_path):
    review, html = page_for(tmp_path)

    sha = hashlib.sha256(review.path.read_bytes()).hexdigest()
    assert f"--approve --expect-sha256 {sha[:12]}" in html
    assert sha in html
    assert "add <code>--preview</code>" in html and "?webmcp-forge=preview" in html     # trying it on the real site first (#319)


def test_a_refused_draft_shows_why_and_no_publish_command(tmp_path, draft):
    draft["validation_errors"] = ["search_rooms: query roomid is not in the request"]

    _, html = page_for(tmp_path, draft)

    assert "query roomid is not in the request" in html
    assert "--approve" not in html


def test_text_from_the_draft_and_the_site_map_is_escaped(tmp_path, draft):
    draft["manifest"]["tools"][0]["description"] = "Find rooms <script>alert(1)</script>"
    draft["review_notes"].append('search_rooms: "><img src=x onerror=alert(2)>')
    draft["skipped"][0]["reason"] = "</section><b>bold</b>"
    site_map = load("site-map.restful-booker.json")
    site_map["pages"][0]["title"] = "</title><script>alert(3)</script>"

    _, html = page_for(tmp_path, draft, site_map)

    assert html.count("<script") == 1                       # only the page's own script
    assert "<img" not in html and "<b>bold" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "onerror=alert(2)" in html                       # shown as text, inside escaped markup


def test_only_http_page_addresses_become_links(tmp_path):
    site_map = load("site-map.restful-booker.json")
    site_map["pages"][0]["url"] = "javascript:alert(1)"

    _, html = page_for(tmp_path, site_map=site_map)

    assert 'href="javascript:' not in html
    assert 'href="http://localhost:3003/reservation/1"' in html


def csp_hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode() + "'"


def test_the_page_loads_nothing_and_runs_only_its_own_script(tmp_path):
    _, html = page_for(tmp_path)

    csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html).group(1)
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    assert "default-src 'none'" in csp
    assert f"script-src {csp_hash(script)}" in csp
    assert f"style-src {csp_hash(style)}" in csp
    assert " src=" not in html and "<link" not in html and " style=" not in html


# --- a bad draft never stops the page (Codex review findings) -----------------------------------

@pytest.mark.parametrize("value", [[], {}, "yes", None])
def test_a_wrong_type_for_allow_mutations_does_not_stop_the_page(tmp_path, draft, value):
    draft["scan"]["limits"]["allow_mutations"] = value

    review, html = page_for(tmp_path, draft)

    assert not review.ready                                    # the schema check refuses it
    assert "search_rooms" in html


def test_an_address_that_cannot_be_parsed_is_shown_as_text(tmp_path, draft):
    draft["scan"]["target_url"] = "https://[broken"
    site_map = load("site-map.restful-booker.json")
    site_map["pages"][1]["url"] = "http://[broken/reservation"

    _, html = page_for(tmp_path, draft, site_map)

    assert "https://[broken" in html and "http://[broken/reservation" in html
    assert 'href="https://[broken' not in html and 'href="http://[broken' not in html


@pytest.mark.parametrize("confidence", [10 ** 500, -(10 ** 500)])
def test_a_huge_confidence_does_not_stop_the_page(tmp_path, draft, confidence):
    draft["evidence"]["get_room"]["confidence"] = confidence

    review, html = page_for(tmp_path, draft)

    assert ("low" in tool(review, "get_room").flags) == (confidence < 0)
    assert "get_room" in html


def test_one_draft_that_breaks_the_page_code_does_not_stop_the_others(tmp_path, monkeypatch):
    import webmcp_forge_publish.dashboard as dashboard

    good = load_draft(put_draft(tmp_path / "a"))
    bad = load_draft(put_draft(tmp_path / "b"))
    real = dashboard._facts
    monkeypatch.setattr(dashboard, "_facts", lambda d: real(d) if d is good else 1 / 0)

    html = render_page([good, bad], generated_at="2026-10-21 12:00")

    assert html.count("search_rooms") >= 1
    assert "ZeroDivisionError" in html
    overview = section(html, "overview")
    assert overview.count("Ready to publish") == 1 and overview.count("Cannot show") == 1   # the row agrees with the box
    assert not bad.ready and good.ready
    assert '<b>1</b>would be refused' in html


def test_the_command_does_not_call_a_draft_ready_when_its_section_failed(tmp_path, monkeypatch, capsys):
    import webmcp_forge_publish.dashboard as dashboard

    put_draft(tmp_path / "out" / "site")
    monkeypatch.setattr(dashboard, "_facts", lambda d: 1 / 0)

    assert main(["review", str(tmp_path / "out"), "--out", str(tmp_path / "page.html")]) == 0
    printed = capsys.readouterr().out
    assert "ready to publish" not in printed and "cannot show" in printed


def test_a_lone_surrogate_in_a_draft_does_not_stop_the_page(tmp_path, draft):
    draft["manifest"]["tools"][0]["description"] = "Find rooms \ud800"       # json.loads accepts this

    put_draft(tmp_path / "out" / "site", draft)

    assert main(["review", str(tmp_path / "out"), "--out", str(tmp_path / "page.html")]) == 0
    assert "Find rooms" in (tmp_path / "page.html").read_text("utf-8")


def test_a_site_id_the_console_cannot_print_does_not_stop_the_command(tmp_path, draft, monkeypatch):
    import io
    import sys

    draft["manifest"]["site_id"] = draft["scan"]["site_id"] = "site-→-☃"
    put_draft(tmp_path / "out" / "site", draft)
    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")              # a piped Windows console
    monkeypatch.setattr(sys, "stdout", console)

    assert main(["review", str(tmp_path / "out"), "--out", str(tmp_path / "page.html")]) == 0
    console.flush()
    assert b"site-" in console.buffer.getvalue()


def test_one_draft_that_breaks_the_loading_code_does_not_stop_the_others(tmp_path, monkeypatch, capsys):
    import webmcp_forge_publish.review as review_module

    put_draft(tmp_path / "out" / "a")
    put_draft(tmp_path / "out" / "b")
    calls = []
    real = review_module._judge

    def judge(tool, origins):
        calls.append(tool.name)
        if len(calls) == 6:                                    # the first tool of the second draft
            raise RuntimeError("boom")
        real(tool, origins)

    monkeypatch.setattr(review_module, "_judge", judge)
    out = tmp_path / "page.html"

    assert main(["review", str(tmp_path / "out"), "--out", str(out)]) == 0
    page = out.read_text("utf-8")
    assert "RuntimeError: boom" in page
    assert "search_rooms" in page


def publish_argument(page: str) -> str | None:
    """The path argument of the publish command shown on the page, as a person copies it."""
    match = re.search(r"uv run webmcp-forge-publish publish (.*?) --approve", page)
    return None if match is None else html.unescape(match.group(1))


@pytest.mark.parametrize("label, want", [
    ("out/site/scan-result.json", "out/site/scan-result.json"),
    ("C:/Users/me/out/site/scan-result.json", "C:/Users/me/out/site/scan-result.json"),
    ("out/my site/scan-result.json", "'out/my site/scan-result.json'"),            # literal in bash and PowerShell
    ("out/Alice's site/scan-result.json", '"out/Alice\'s site/scan-result.json"'),  # no $ ` \\ ! inside: literal in both
    ("-review/scan-result.json", "./-review/scan-result.json"),                    # not read as an option
])
def test_the_publish_command_keeps_the_path_one_argument_in_bash_and_powershell(tmp_path, label, want):
    review = load_draft(put_draft(tmp_path / "site"), label=label)

    assert publish_argument(render_page([review], generated_at="x")) == want


@pytest.mark.parametrize("label", [
    "out/it's $HOME/scan-result.json",            # needs '...' for $ and "..." for ': no quoting fits both
    'out/a"b/scan-result.json',                   # PowerShell 5.1 drops " inside a native argument
    "out/a“b/scan-result.json",              # PowerShell reads a curly double quote as "
])
def test_a_path_no_quoting_fits_both_shells_gets_no_command_but_the_hash(tmp_path, label):
    review = load_draft(put_draft(tmp_path / "site"), label=label)

    html = render_page([review], generated_at="x")

    assert publish_argument(html) is None
    assert f"--expect-sha256 {review.sha256[:12]}" in html


def test_the_publish_command_has_the_record_when_given(tmp_path):
    review = load_draft(put_draft(tmp_path / "site"))

    html = render_page([review], generated_at="x", record=Path("site-record.json"))

    assert "publish" in html and "--record site-record.json --approve" in html
    assert "--record" not in render_page([review], generated_at="x")
    odd = render_page([review], generated_at="x", record=Path("it's $HOME/r.json"))   # no quoting fits both shells
    assert publish_argument(odd) is None and "your site record file" in odd


# --- the command -------------------------------------------------------------------------------

def test_writing_the_page_leaves_no_temporary_file_and_keeps_other_files(tmp_path):
    put_draft(tmp_path / "out" / "site")
    (tmp_path / "page.html.tmp").write_text("someone else's file", "utf-8")

    assert main(["review", str(tmp_path / "out"), "--out", str(tmp_path / "page.html")]) == 0
    assert (tmp_path / "page.html.tmp").read_text("utf-8") == "someone else's file"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["out", "page.html", "page.html.tmp"]

def test_review_writes_the_page_and_says_where(tmp_path, capsys):
    put_draft(tmp_path / "out" / "site")
    out = tmp_path / "page.html"

    code = main(["review", str(tmp_path / "out"), "--out", str(out)])

    assert code == 0
    assert "search_rooms" in out.read_text("utf-8")
    printed = capsys.readouterr().out
    assert str(out) in printed
    assert "1 draft" in printed and "2 tools to check" in printed


def test_review_reads_out_and_writes_out_review_html_by_default(tmp_path, monkeypatch):
    put_draft(tmp_path / "out" / "site")
    monkeypatch.chdir(tmp_path)

    assert main(["review"]) == 0
    assert "restful-booker-local" in (tmp_path / "out" / "review.html").read_text("utf-8")


def test_review_without_an_out_folder_says_what_to_do(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    assert main(["review"]) == 2
    assert "run the agent first" in capsys.readouterr().err


def test_a_refused_draft_still_writes_the_page(tmp_path):
    put_draft(tmp_path / "site", site_map=False)

    assert main(["review", str(tmp_path), "--out", str(tmp_path / "page.html")]) == 0
    assert "site-map" in (tmp_path / "page.html").read_text("utf-8")


def test_review_with_nothing_to_read_is_bad_input(tmp_path, capsys):
    assert main(["review", str(tmp_path), "--out", str(tmp_path / "page.html")]) == 2
    assert "error:" in capsys.readouterr().err
    assert not (tmp_path / "page.html").exists()


def test_review_into_a_folder_that_does_not_exist_is_bad_input(tmp_path, capsys):
    put_draft(tmp_path / "site")

    assert main(["review", str(tmp_path), "--out", str(tmp_path / "nope" / "page.html")]) == 2
    assert "error:" in capsys.readouterr().err


# --- tools per page ----------------------------------------------------------------------------

def test_tools_are_listed_per_page_where_they_are_registered(tmp_path, draft):
    tools = {t["name"]: t for t in draft["manifest"]["tools"]}
    tools["get_room"]["available_on"] = ["/reservation/{id}"]
    tools["create_booking"]["available_on"] = ["/reservation/{id}", "/admin"]

    _, page = page_for(tmp_path, draft)

    by_page = section(page, "by-page")
    assert re.search(r"<h4><code>/reservation/\{id\}</code>.*?get_room.*?create_booking.*?</ul>", by_page, re.S)
    assert re.search(r"<h4><code>/admin</code>.*?create_booking.*?</ul>", by_page, re.S)
    assert by_page.count("create_booking") == 2                            # under each of its two pages
    assert 'href="#d1-t4"' in by_page                                      # a link to its card


def test_tools_without_available_on_are_listed_as_on_every_page_with_where_they_were_seen(tmp_path):
    _, page = page_for(tmp_path)

    by_page = section(page, "by-page")
    every = by_page[by_page.index("every page"):]
    assert all(name in every for name in ("search_rooms", "get_room", "send_contact_message"))
    assert "seen on /reservation/{id}" in every                            # p2, from the site-map
    assert "seen on /" in every


def test_the_page_list_is_there_when_a_draft_cannot_be_read(tmp_path):
    path = tmp_path / "scan-result.json"
    path.write_text("{ nope", "utf-8")

    assert "by-page" in render_page([load_draft(path)], generated_at="x")


# --- must check, good to know, and ticks -------------------------------------------------------

def without_notes(draft, name):
    draft["review_notes"] = [n for n in draft["review_notes"] if name not in n]
    return draft


def test_a_tool_is_must_check_for_a_problem_a_login_low_confidence_no_evidence_or_a_note(tmp_path, draft):
    tools = {t["name"]: t for t in draft["manifest"]["tools"]}
    tools["get_room"]["action"]["request"]["auth"] = True                       # login
    draft["evidence"]["get_room_unavailable_dates"]["confidence"] = 0.4          # low
    del draft["evidence"]["search_rooms"]                                        # no evidence

    review = load_draft(put_draft(tmp_path / "site", draft))

    assert [t.name for t in review.tools if t.must_check] == [
        "search_rooms", "get_room", "get_room_unavailable_dates", "create_booking", "send_contact_message"]   # the last two: notes


def test_asking_first_or_changing_data_alone_is_only_good_to_know(tmp_path, draft):
    draft = without_notes(draft, "send_contact_message")
    draft["manifest"]["tools"][0]["annotations"] = {"readOnlyHint": False}       # search_rooms: marked as changing data

    review = load_draft(put_draft(tmp_path / "site", draft))

    for name in ("send_contact_message", "search_rooms"):
        assert tool(review, name).needs_decision and not tool(review, name).must_check
    assert not tool(review, "get_room").needs_decision


def test_the_skipped_things_and_site_notes_are_good_to_know_not_must_check(tmp_path):
    review = load_draft(put_draft(tmp_path / "site"))

    assert any("skipped 4" in d for d in review.site_info) and any("note" in d for d in review.site_info)
    assert not any("skipped" in d for d in review.site_decisions)


def test_the_left_list_has_must_check_first_then_good_to_know(tmp_path, draft):
    draft = without_notes(draft, "send_contact_message")

    _, page = page_for(tmp_path, draft)

    decisions = section(page, "decisions")
    assert decisions.index("Must check") < decisions.index("create_booking") < decisions.index("Good to know") < decisions.index("send_contact_message")
    assert "Needs a decision" not in page


def test_a_group_with_nothing_in_it_has_no_heading(tmp_path, draft):
    draft["skipped"] = []                                                        # nothing skipped, no site notes,
    draft["checks"] = {}                                                         # the check ran (#374),
    draft["review_notes"] = [n for n in draft["review_notes"] if n.split(":")[0].split(" ")[0] in ("create_booking", "send_contact_message")]
    _, page = page_for(tmp_path, draft)                                          # and both asking tools have notes

    assert "Good to know" not in section(page, "decisions")


def test_every_tool_in_the_left_list_has_a_tick_box_tied_to_this_exact_draft(tmp_path):
    review, page = page_for(tmp_path)

    keys = re.findall(r'<input type="checkbox" data-key="([^"]+)"', section(page, "decisions"))
    assert keys == [f"{review.sha256[:12]}:create_booking", f"{review.sha256[:12]}:send_contact_message"]
    assert "saved in this browser only" in page and "publish does not read" in page.lower()


def test_the_main_jobs_table_shows_the_tool_or_the_skip_reason(tmp_path, draft):
    draft["job_coverage"] = [{"job": "book a room", "tool": "create_booking"},
                             {"job": "pay online", "skip": "<b>other site</b>"}]
    review = load_draft(put_draft(tmp_path, draft))
    html = render_page([review], generated_at="2026-10-21 12:00")
    assert "book a room" in html and "create_booking" in html
    assert "none: &lt;b&gt;other site&lt;/b&gt;" in html
    assert "Main jobs of the owner" not in render_page([load_draft(put_draft(tmp_path / "x"))], generated_at="x")


@pytest.mark.parametrize("text, asks", [
    ("/api/%64elete", True), ("payWithWallet", True), ("/api/checkout", True), ("/logout/delete", True),
    ("/api/payment", False), ("/api/cart/items", False), ("מחק", True),
])
def test_the_loader_asks_words_follow_the_loaders_rule(text, asks):
    from webmcp_forge_schema.approval import _risky
    assert _risky(text, path=True) is asks


def test_only_the_path_is_percent_decoded_like_the_loader(tmp_path, draft):
    message = next(t for t in draft["manifest"]["tools"] if t["name"] == "send_contact_message")
    message["consequential"] = False
    message["action"]["request"].update(path="/api/search", body={"q": "%64elete"})
    del message["requires_end_user_approval"]
    review = load_draft(put_draft(tmp_path / "site", draft))
    assert "loader_asks" not in tool(review, "send_contact_message").flags


# --- hand edits (agent original) ---------------------------------------------------------------

def test_hand_edits_are_listed_against_the_agent_original(tmp_path, draft):
    original = copy.deepcopy(draft)
    first, second, third = draft["manifest"]["tools"][:3]
    first["description"] = "changed by hand"
    second["consequential"] = not second.get("consequential", False)
    third["name"] = "renamed_by_hand"
    draft["manifest"]["tools"].append({**copy.deepcopy(first), "name": "brand_new", "action": {"type": "navigate", "url": "/x"}})
    put_draft(tmp_path, original, name="scan-result.original.json")
    review = load_draft(put_draft(tmp_path, draft))

    text = "\n".join(review.changes)
    assert review.original_found
    assert f"Renamed: {original['manifest']['tools'][2]['name']} -> renamed_by_hand" in text
    assert f"Description changed: {first['name']}" in text
    assert f"Safety changed: {second['name']}.consequential" in text
    assert "Added: brand_new" in text
    assert "Removed" not in text
    page = render_page([review], generated_at="now")
    assert "Hand edits since the drafter wrote it" in page


def test_without_an_original_the_page_says_so(tmp_path):
    review = load_draft(put_draft(tmp_path))

    assert not review.original_found and review.changes == []
    assert "No agent original found" in render_page([review], generated_at="now")


def test_changed_action_input_and_skipped_are_not_reported_as_no_edits(tmp_path, draft):
    original = copy.deepcopy(draft)
    t = draft["manifest"]["tools"][0]
    t["action"]["navigate_to"] = "/admin"
    t["input_schema"] = {"type": "object", "properties": {}}
    draft["skipped"] = [{"target": "x", "reason": "by hand"}]
    put_draft(tmp_path, original, name="scan-result.original.json")
    review = load_draft(put_draft(tmp_path, draft))

    text = "\n".join(review.changes)
    assert f"Changed: {t['name']}.action" in text and f"Changed: {t['name']}.input_schema" in text
    assert "the skipped list" in text


def test_false_to_zero_and_long_safety_values_are_shown(tmp_path, draft):
    draft["manifest"]["tools"][0]["annotations"] = {"title": "t" * 300, "readOnlyHint": True}
    original = copy.deepcopy(draft)
    first = draft["manifest"]["tools"][0]
    first["annotations"]["readOnlyHint"] = False
    draft["manifest"]["tools"][1]["x"] = 0
    original["manifest"]["tools"][1]["x"] = False
    put_draft(tmp_path, original, name="scan-result.original.json")
    review = load_draft(put_draft(tmp_path, draft))

    text = "\n".join(review.changes)
    assert '"readOnlyHint": true' in text and '"readOnlyHint": false' in text
    assert f"Changed: {draft['manifest']['tools'][1]['name']}.x: false -> 0" in text


@pytest.mark.parametrize("why, asks", [("a reason", True), (None, False)])
def test_the_badge_and_the_owner_page_use_the_shared_loader_rule(monkeypatch, why, asks):
    """Its cases run in schema/tests/test_approval.py and in the loader (test_loader_risk.py), so they cannot drift (#206)."""
    from webmcp_forge_publish import owner, review
    from webmcp_forge_schema.approval import loader_asks_why
    assert review._loader_asks_why is owner._loader_asks_why is loader_asks_why
    calls = []
    monkeypatch.setattr(owner, "_loader_asks_why", lambda *args: calls.append(args) or why)
    action = {"type": "api_call", "request": {"method": "GET", "path": "/api/me"}}
    assert owner._asks({"action": action}, ["https://shop.example"]) is asks
    assert calls == [(action, ["https://shop.example"])]       # the owner page asks the rule, with the site's origins (#230)


def test_the_auth_evidence_panel_shows_each_header_escaped_and_only_when_present(tmp_path, draft):
    draft["auth_evidence"] = [{"header": "<i>x</i>", "source_request_ids": ["r1"], "protected_request_ids": ["r2", "<b>"],
                               "confidence": 0.9}, "junk"]
    html = render_page([load_draft(put_draft(tmp_path, draft))], generated_at="2026-10-21 12:00")
    assert "Why the login pass is believed" in html and "&lt;i&gt;x&lt;/i&gt;" in html and "&lt;b&gt;" in html
    assert "<i>x</i>" not in html and "<b>" not in html.split("auth-evidence")[1]
    assert "Why the login pass is believed" not in render_page([load_draft(put_draft(tmp_path / "x"))], generated_at="x")


def test_each_call_shows_its_approval_level(tmp_path, draft):
    """#214: the shared rule's level and why, on the tool's Safety list; not for a form or a DOM tool."""
    _, html = page_for(tmp_path, draft)
    assert "approval level: <b>agent</b> (it is a POST request)" in html
    assert "approval level: <b>none</b>" in html                     # the GET tools
    tiers = copy.deepcopy(load("scan-result.tiers.json"))
    _, html = page_for(tmp_path / "tiers", tiers, site_map=False)
    assert html.count("approval level:") == 1                         # the bridge_call only


RESCAN = {"id": "r1", "kind": "form", "target": {"form_id": "f1"}, "reason": "The <topic> select has no options.",
          "evidence": [{"form_id": "f1"}, {"not_explored": 0}]}


def test_the_rescans_asked_list_shows_each_request_and_its_result(tmp_path, draft):
    """#56: advice for the reviewer, with what `webmcp-forge-scan --rescan` found when it ran."""
    draft["rescan_requests"] = [RESCAN, {**RESCAN, "id": "r2", "kind": "page", "target": {"url": "/rooms"}}]
    draft["rescan_site_map_sha256"] = "a" * 64
    site_map = load("site-map.restful-booker.json")
    site_map["rescans"] = [{"rescan_id": "r1", "kind": "form", "target": "f1", "status": "done", "list_sha256": "a" * 64,
                            "detail": "1 new requests, options 0 -> 2", "at": "2026-11-06T10:00:00Z"},
                           # an older round's r2 (another list): not this draft's r2
                           {"rescan_id": "r2", "kind": "page", "target": "/rooms", "status": "done", "list_sha256": "b" * 64,
                            "detail": "old", "at": "2026-11-05T10:00:00Z"}]
    review = load_draft(put_draft(tmp_path, draft, site_map=site_map))
    assert review.ready  # advice: never a reason to refuse
    assert any("asked for 2 rescans" in i for i in review.site_info)
    page = render_page([review], generated_at="x")
    assert "Rescans asked" in page and "The &lt;topic&gt; select has no options." in page
    assert "done: 1 new requests, options 0 -&gt; 2" in page and "not run yet" in page
    assert "<code>not_explored 0</code>" in page and "<code>/rooms</code>" in page


def test_an_explore_result_joins_by_id_kind_and_list_not_by_path(tmp_path, draft):
    """#375 (Codex): the explorer logs the redacted path (/events/{token}); the request may spell it
    another way (/x/../events/a8Fk...). Ids are unique in one list, so the result still shows."""
    draft["rescan_requests"] = [{"id": "r1", "kind": "explore", "target": {"url": "/x/../events/a8Fk2LmQ9xZ7pW3nB6vR1tY"},
                                 "reason": "Open one event.", "evidence": [{"page": "/"}]}]
    draft["rescan_site_map_sha256"] = "a" * 64
    site_map = load("site-map.restful-booker.json")
    site_map["rescans"] = [{"rescan_id": "r1", "kind": "explore", "target": "/events/{token}", "status": "done",
                            "list_sha256": "a" * 64, "detail": "1 flow(s)", "at": "2026-11-15T10:00:00Z"}]
    page = render_page([load_draft(put_draft(tmp_path, draft, site_map=site_map))], generated_at="x")
    assert "done: 1 flow(s)" in page and "not run yet" not in page


def test_a_draft_without_rescans_shows_no_list(tmp_path):
    review = load_draft(put_draft(tmp_path))
    assert review.rescans == [] and "Rescans asked" not in render_page([review], generated_at="x")


# --- frame headers the scanner saw (#224) ------------------------------------------------------

def _framing(draft, site_map, policies, consequential=True):
    """Give every site-map page the frame policy of `policies` (cycled; None = not checked) and mark the tools."""
    for i, page in enumerate(site_map["pages"]):
        policy = policies[i % len(policies)]
        if policy is not None:
            page["frame_policy"] = policy
    for t in draft["manifest"]["tools"]:
        t["consequential"] = consequential and t["consequential"]
    return draft, site_map


NO_POLICY = {"x_frame_options": None, "frame_ancestors": None}


def test_consequential_tools_on_a_site_without_a_frame_policy_are_a_thing_to_check(tmp_path, draft):
    draft, site_map = _framing(draft, load("site-map.restful-booker.json"), [NO_POLICY])
    assert any(t["consequential"] for t in draft["manifest"]["tools"])

    review = load_draft(put_draft(tmp_path / "site", draft, site_map=site_map))

    assert review.ready
    [line] = [d for d in review.site_decisions if "frame policy" in d]
    assert "frame-ancestors 'self'" in line
    assert f"{len(site_map['pages'])} of {len(site_map['pages'])} pages" in line


def test_no_frame_warning_when_every_checked_page_sends_a_policy(tmp_path, draft):
    policies = [{"x_frame_options": "SAMEORIGIN", "frame_ancestors": None},
                {"x_frame_options": None, "frame_ancestors": "'self'"}, None]   # None: an older page, not checked
    draft, site_map = _framing(draft, load("site-map.restful-booker.json"), policies)

    review = load_draft(put_draft(tmp_path / "site", draft, site_map=site_map))

    assert not [d for d in review.site_decisions if "frame policy" in d]


def test_no_frame_warning_without_consequential_tools_or_without_checked_pages(tmp_path, draft):
    calm, site_map = _framing(copy.deepcopy(draft), load("site-map.restful-booker.json"), [NO_POLICY], consequential=False)
    assert not [d for d in load_draft(put_draft(tmp_path / "a", calm, site_map=site_map)).site_decisions if "frame policy" in d]

    # an older site map: no page says what it sent, so there is nothing to warn about
    assert not [d for d in load_draft(put_draft(tmp_path / "b", draft)).site_decisions if "frame policy" in d]


def test_one_open_page_among_protected_ones_is_enough_for_the_warning(tmp_path, draft):
    protected = {"x_frame_options": "DENY", "frame_ancestors": None}
    draft, site_map = _framing(draft, load("site-map.restful-booker.json"), [NO_POLICY] + [protected] * 20)

    review = load_draft(put_draft(tmp_path / "site", draft, site_map=site_map))

    [line] = [d for d in review.site_decisions if "frame policy" in d]
    assert f"on 1 of {len(site_map['pages'])} pages" in line


def test_error_pages_are_left_out_of_the_frame_warning(tmp_path, draft):
    protected = {"x_frame_options": "DENY", "frame_ancestors": None}
    draft, site_map = _framing(draft, load("site-map.restful-booker.json"), [NO_POLICY] + [protected] * 20)
    site_map["pages"][0]["status"] = 429   # #276: the open page is an error page
    for page in site_map["pages"][1:]:
        page["status"] = 200

    review = load_draft(put_draft(tmp_path / "a", draft, site_map=site_map))
    assert not [d for d in review.site_decisions if "frame policy" in d]

    site_map["pages"][1]["frame_policy"] = NO_POLICY   # a real page without a policy: warned, the 429 one left out
    review = load_draft(put_draft(tmp_path / "b", draft, site_map=site_map))
    [line] = [d for d in review.site_decisions if "frame policy" in d]
    assert f"on 1 of {len(site_map['pages']) - 1} pages" in line
    assert "1 error page (4xx or 5xx) left out" in line


def test_each_card_shows_the_plain_words_of_the_allow_box(tmp_path, draft):
    """#105: the reviewer reads the sentence the visitor will read, escaped; a tool that asks with no sentence says so."""
    [booking] = [t for t in draft["manifest"]["tools"] if t["name"] == "create_booking"]
    booking["approval"] = {"summary": "Book room {{roomid}} <b>now</b>.", "terms": ["checkin", "checkout"]}

    _, html = page_for(tmp_path, draft)

    assert 'The "Allow?" box says: Book room {{roomid}} &lt;b&gt;now&lt;/b&gt;. (then: checkin, checkout)' in html
    assert "<b>now</b>" not in html
    contact = html.split('id="d1-t5"')[1].split("</article>")[0]          # send_contact_message: asks, no sentence
    assert 'The "Allow?" box has no plain sentence' in contact
    reads = html.split('id="d1-t1"')[1].split("</article>")[0]            # search_rooms: never asks
    assert "Allow?" not in reads
