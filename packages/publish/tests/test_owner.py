"""The owner page, the sign-off write, and publish refusing without a sign-off."""
import copy
import hashlib
import json

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish.cli import main

SITE = "restful-booker-local"
RECORD = {"site": "https://shop.example.com", "approved_by": "Dana", "date": "2026-10-22", "never_touch": ["/admin"]}


def load(name):
    return json.loads((EXAMPLES_DIR / name).read_text("utf-8"))


@pytest.fixture
def work(tmp_path):
    site_dir = tmp_path / "out" / SITE
    site_dir.mkdir(parents=True)
    draft = copy.deepcopy(load("scan-result.restful-booker.json"))
    (site_dir / "scan-result.json").write_text(json.dumps(draft), "utf-8")
    (site_dir / "site-map.json").write_text(json.dumps(load("site-map.restful-booker.json")), "utf-8")
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    record = tmp_path / "record.json"
    record.write_text(json.dumps(RECORD), "utf-8")
    return {"draft_path": site_dir / "scan-result.json", "manifests": manifests, "draft": draft, "record": record}


def realize(work, origin="https://shop.example.com"):
    """Make the draft and its site-map belong to a real host (the example is for localhost)."""
    text = json.dumps(work["draft"]).replace("http://localhost:3003", origin)
    work["draft"] = json.loads(text)
    work["draft_path"].write_text(text, "utf-8")
    smap = work["draft_path"].parent / "site-map.json"
    smap.write_text(smap.read_text("utf-8").replace("http://localhost:3003", origin), "utf-8")


def publish(work, *extra):
    return main(["publish", str(work["draft_path"]), "--manifest-dir", str(work["manifests"]), "--approve", *extra])


def sign(work, *extra, name="Dana"):
    sha = hashlib.sha256(work["draft_path"].read_bytes()).hexdigest()
    return main(["sign-off", str(work["draft_path"]), "--record", str(work["record"]), "--name", name,
                 "--expect-sha256", *(extra or (sha,))])


def test_owner_page_counts_examples_and_never_touch_and_escapes(work, capsys):
    work["draft"]["manifest"]["tools"][0]["description"] = "<script>alert(1)</script> lists rooms. Second sentence."
    work["draft"]["skipped"][0]["reason"] = "<img src=x>"
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")

    assert main(["owner-page", str(work["draft_path"]), "--record", str(work["record"])]) == 0

    page = (work["draft_path"].parent / "owner.html").read_text("utf-8")
    assert "3 things with no question asked first" in page and "2 things that ask the visitor first" in page
    assert "<script>" not in page and "<img" not in page and "&lt;script&gt;" in page
    assert "Second sentence" not in page                      # one line per tool
    assert "<code>/admin</code>" in page and "admin only" in page and "Not included" in page
    assert "sign-off" in page
    assert "Trying it first" in page and "<code>?webmcp-forge=preview</code>" in page     # preview mode (#319)


def test_sign_off_writes_name_date_and_hash_and_keeps_the_record_valid(work):
    assert sign(work, name=" Dana Levi ") == 0

    record = json.loads(work["record"].read_text("utf-8"))
    assert record["signed_off_by"] == "Dana Levi" and len(record["signed_off_sha256"]) == 64
    assert record["signed_off_date"] and record["never_touch"] == ["/admin"]


def test_sign_off_on_a_broken_record_is_a_bad_input(work, capsys):
    work["record"].write_text("{}", "utf-8")
    assert sign(work, name="x") == 2


def test_publish_refuses_a_real_site_without_a_record_or_a_sign_off(work, capsys):
    realize(work)
    assert publish(work) == 3                                 # no --record
    assert publish(work, "--record", str(work["record"])) == 3   # record without sign-off
    assert "no owner sign-off" in capsys.readouterr().err
    assert list(work["manifests"].iterdir()) == []


def test_publish_works_after_sign_off_and_refuses_a_changed_draft(work):
    realize(work)
    sign(work)
    assert publish(work, "--record", str(work["record"])) == 0
    assert (work["manifests"] / f"{SITE}.json").is_file()

    work["draft"]["manifest"]["tools"][0]["description"] += " changed"
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")
    assert publish(work, "--record", str(work["record"])) == 3


def test_publish_refuses_a_draft_that_misses_the_records_current_jobs_or_calls_a_never_touch_path(work, capsys):
    realize(work)
    for change, why in [({"main_jobs": ["book a room"]}, "main job 'book a room' has no entry"),
                        ({"never_touch": ["/API/message/"]}, "tool send_contact_message calls /api/message")]:
        work["record"].write_text(json.dumps({**RECORD, **change}), "utf-8")
        sign(work)
        assert publish(work, "--record", str(work["record"])) == 3
        assert why in capsys.readouterr().err
    assert list(work["manifests"].iterdir()) == []
    work["draft"]["job_coverage"] = [{"job": "book a room", "tool": "create_booking"}]
    work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")
    work["record"].write_text(json.dumps({**RECORD, "main_jobs": ["book a room"], "never_touch": ["/api/messages"]}), "utf-8")   # not a prefix of /api/message
    sign(work)
    assert publish(work, "--record", str(work["record"])) == 0


@pytest.mark.parametrize("path, never, hit", [
    ("https://shop.example.com/admin", ["/admin"], True), ("//shop.example.com/admin", ["/admin"], True),
    ("/api/{{area}}", ["/api/admin"], True), ("/{{x}}", ["/admin"], True),
    ("/api/room/{{id}}", ["/api/message"], False), ("/api/room", ["/api/room/"], True), ("/api/roomy", ["/api/room"], False)])
def test_never_touch_reads_full_urls_and_templates_conservatively(path, never, hit):
    from webmcp_forge_schema.permission import may_reach_never_touch
    assert may_reach_never_touch(tuple(never), path) is hit


def test_localhost_manifest_needs_no_record(work):
    assert publish(work) == 0


def test_sign_off_refuses_a_draft_that_changed_since_the_page(work):
    assert sign(work, "0" * 64) == 2
    assert "signed_off_by" not in json.loads(work["record"].read_text("utf-8"))


def test_every_real_origin_needs_the_record_in_any_order(work):
    realize(work)
    for origins in (["https://shop.example.com", "https://other.example.org"],
                    ["https://other.example.org", "https://shop.example.com"]):
        work["draft"]["manifest"]["origins"] = origins
        work["draft_path"].write_text(json.dumps(work["draft"]), "utf-8")
        sign(work)
        assert publish(work, "--record", str(work["record"]), "--allow-no-site-map") == 3
    assert list(work["manifests"].iterdir()) == []


def test_a_failed_record_write_keeps_the_record_and_exits_2(work, monkeypatch):
    before = work["record"].read_text("utf-8")
    monkeypatch.setattr("webmcp_forge_publish.cli._write_atomic", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    assert sign(work) == 2
    assert work["record"].read_text("utf-8") == before
