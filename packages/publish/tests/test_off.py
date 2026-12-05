"""`webmcp-forge-publish off`: the kill switch. Publish the live manifest again with no tools, or without the tools named. A fake bucket and a Stubber, never AWS."""
import json

import pytest
from s3_fakes import KEY, SITE, FakeBucket, example_manifest, manifest_bytes, stored

from webmcp_forge_publish import cdn
from webmcp_forge_publish.check import NO_TOOLS, check_manifest
from webmcp_forge_publish.cli import main

BUCKET = "webmcp-forge-test-cdn-123456789012"
CDN_URL = "https://d111.cloudfront.net"
LIVE_URL = f"{CDN_URL}/{KEY}"
HEADERS = {"ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL}
TOOLS = [t["name"] for t in example_manifest()["tools"]]        # search_rooms, get_room, get_room_unavailable_dates, create_booking, send_contact_message


class NoAws:
    def __getattr__(self, name):
        raise AssertionError(f"S3 was called ({name}) but this case must stop before that")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("WEBMCP_FORGE_CDN_BUCKET", "WEBMCP_FORGE_CDN_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def folder(tmp_path):
    """The manifest folder of the repo, with the published manifest in it, as git would have it."""
    manifests = tmp_path / "manifest"
    manifests.mkdir()
    (manifests / f"{SITE}.json").write_bytes(manifest_bytes(example_manifest()))
    return manifests


@pytest.fixture
def bucket():
    """A bucket whose live manifest is the example with all 5 tools (one upload)."""
    fake = FakeBucket(BUCKET)
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(example_manifest()), **HEADERS)
    return fake


def off(client, folder, *extra, bucket=BUCKET, url=CDN_URL, site=SITE):
    argv = ["off", site, "--manifest-dir", str(folder)]
    argv += ["--bucket", bucket] if bucket else []
    argv += ["--cdn-url", url] if url else []
    return main([*argv, *extra], s3_client=client)


def live(fake):
    return json.loads(fake.live_body(KEY))


def test_off_publishes_the_same_manifest_with_an_empty_tool_list(bucket, folder, capsys):
    code = off(bucket, folder)

    out = capsys.readouterr().out
    assert code == 0
    after, before = live(bucket), example_manifest()
    assert after["tools"] == []
    assert {k: v for k, v in after.items() if k != "tools"} == {k: v for k, v in before.items() if k != "tools"}      # origins, schema_version, ... stay
    assert bucket.live_body(KEY).endswith(b"\n") and b"\r" not in bucket.live_body(KEY)                              # the form `publish` writes
    assert bucket.history[KEY][-1]["headers"] == HEADERS
    assert "Live now: version ver1" in out and "5 tools: search_rooms" in out and "After:    no tools (off)" in out
    assert "has no tools now" in out and "was live: version ver1" in out and "live now: version ver2" in out
    assert LIVE_URL in out


def test_off_prints_how_to_turn_it_back_on_and_that_open_pages_keep_their_tools(bucket, folder, capsys):
    off(bucket, folder)

    out = capsys.readouterr().out
    assert f"webmcp-forge-publish rollback {SITE}" in out and "number 1 is the version that was live before this" in out
    assert "until it is reloaded" in out


def test_the_old_manifest_stays_as_an_older_version_and_nothing_is_deleted(bucket, folder):
    before = bucket.live_body(KEY)

    off(bucket, folder)

    assert "delete_object" not in bucket.calls
    assert [e["body"] for e in bucket.history[KEY]] == [before, bucket.live_body(KEY)]


def test_the_output_says_the_live_manifest_differs_from_git_and_that_git_cannot_show_off(bucket, folder, capsys):
    off(bucket, folder)

    out = capsys.readouterr().out
    assert "NOT the same as manifests/restful-booker-local.json" in out
    assert "did not touch that file" in out and f"Do not run `webmcp-forge-publish upload {SITE}`" in out
    assert "refuse a manifest with no tools" in out and "Tell the team" in out


def test_off_changes_the_bucket_only_never_the_file_in_the_repo(bucket, folder):
    before = (folder / f"{SITE}.json").read_bytes()

    off(bucket, folder)

    assert (folder / f"{SITE}.json").read_bytes() == before


def test_the_off_manifest_is_one_that_publish_and_upload_still_refuse(bucket, folder):
    """The normal checks are not weakened: only `off` and `rollback` may put a manifest with no tools live."""
    off(bucket, folder)

    assert NO_TOOLS in check_manifest(live(bucket), expected_site_id=SITE)
    assert check_manifest(live(bucket), expected_site_id=SITE, allow_no_tools=True) == []


def test_upload_of_the_file_in_git_after_off_puts_the_tools_back_which_is_why_the_output_warns(bucket, folder):
    off(bucket, folder)
    assert live(bucket)["tools"] == []

    assert main(["upload", SITE, "--bucket", BUCKET, "--cdn-url", CDN_URL, "--manifest-dir", str(folder)], s3_client=bucket) == 0

    assert [t["name"] for t in live(bucket)["tools"]] == TOOLS


def test_one_tool_can_be_turned_off_without_a_full_review(bucket, folder, capsys):
    code = off(bucket, folder, "--tool", "create_booking")

    out = capsys.readouterr().out
    assert code == 0
    assert [t["name"] for t in live(bucket)["tools"]] == [n for n in TOOLS if n != "create_booking"]
    assert live(bucket)["tools"][0] == example_manifest()["tools"][0]                 # the others are untouched
    assert "turned off create_booking" in out and "After:    4 tools" in out and "last tool" not in out
    assert "NOT the same" in out


def test_several_tools_can_be_named(bucket, folder):
    assert off(bucket, folder, "--tool", "create_booking", "--tool", "send_contact_message") == 0

    assert [t["name"] for t in live(bucket)["tools"]] == TOOLS[:3]


def test_naming_the_last_tools_ends_with_the_site_off_and_says_so(bucket, folder, capsys):
    args = [x for name in TOOLS for x in ("--tool", name)]

    assert off(bucket, folder, *args) == 0

    assert live(bucket)["tools"] == [] and "last tool" in capsys.readouterr().out


def test_a_tool_that_is_not_live_is_bad_input_and_the_real_names_are_listed(bucket, folder, capsys):
    assert off(bucket, folder, "--tool", "creat_booking") == 2

    err = capsys.readouterr().err
    assert "creat_booking" in err and "create_booking" in err
    assert "put_object" not in bucket.calls[1:]


def test_one_wrong_name_among_right_ones_changes_nothing(bucket, folder):
    assert off(bucket, folder, "--tool", "create_booking", "--tool", "nope") == 2

    assert bucket.calls.count("put_object") == 1                       # only the setup upload


def test_turning_off_an_already_off_site_changes_nothing_and_does_not_use_up_a_version(bucket, folder, capsys):
    off(bucket, folder)
    puts = bucket.calls.count("put_object")

    code = off(bucket, folder)

    out = capsys.readouterr().out
    assert code == 0 and "Already off" in out
    assert bucket.calls.count("put_object") == puts and len(bucket.history[KEY]) == 2


def test_a_dry_run_shows_the_change_and_writes_nothing(bucket, folder, capsys):
    code = off(bucket, folder, "--dry-run", "--tool", "create_booking")

    out = capsys.readouterr().out
    assert code == 0
    assert "Dry run" in out and "After:    4 tools" in out and "Done" not in out
    assert bucket.calls.count("put_object") == 1 and len(bucket.history[KEY]) == 1


def test_nothing_live_is_bad_input_and_says_so(folder, capsys):
    assert off(FakeBucket(BUCKET), folder) == 2
    assert "nothing is live" in capsys.readouterr().err


def test_a_manifest_that_was_deleted_has_nothing_live_to_turn_off(bucket, folder, capsys):
    bucket.delete_object(Bucket=BUCKET, Key=KEY)

    assert off(bucket, folder) == 2
    assert "nothing is live" in capsys.readouterr().err


def test_a_live_file_that_is_not_json_is_refused_and_not_replaced(folder, capsys):
    fake = FakeBucket(BUCKET)
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=b"{ not json", **HEADERS)

    assert off(fake, folder) == 3
    err = capsys.readouterr().err
    assert "Refused" in err and "not valid JSON" in err and "rollback" in err
    assert fake.calls.count("put_object") == 1


def test_turning_one_tool_off_works_on_a_damaged_manifest_too_and_says_what_is_wrong(folder, capsys):
    """Removing a tool cannot make a live manifest worse, so a problem elsewhere in it is reported, not a reason to leave a bad tool live."""
    fake = FakeBucket(BUCKET)
    broken = example_manifest()
    broken["tools"][0]["action"]["type"] = "teleport"                    # search_rooms is damaged; we turn another tool off
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(broken), **HEADERS)

    assert off(fake, folder, "--tool", "create_booking") == 0

    out = capsys.readouterr().out
    assert "Note: the live manifest has these problems" in out and "$.tools[0]" in out
    assert "create_booking" not in [t["name"] for t in live(fake)["tools"]] and len(live(fake)["tools"]) == 4


def test_a_write_that_does_not_ask_never_stops_the_kill_switch(folder, capsys):
    """#234: the approval rule is reported by `off` like any other problem, never a reason to stop."""
    fake = FakeBucket(BUCKET)
    unsafe = example_manifest()
    next(t for t in unsafe["tools"] if t["name"] == "send_contact_message").update(
        consequential=False, requires_end_user_approval=False)
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(unsafe), **HEADERS)

    assert off(fake, folder, "--tool", "create_booking") == 0

    out = capsys.readouterr().out
    assert "Note: the live manifest has these problems" in out and "send_contact_message: it is a POST request" in out
    assert "create_booking" not in [t["name"] for t in live(fake)["tools"]]


def test_a_live_file_for_another_site_does_not_stop_turning_one_tool_off(folder, capsys):
    fake = FakeBucket(BUCKET)
    other = example_manifest()
    other["site_id"] = "another-site"
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(other), **HEADERS)

    assert off(fake, folder, "--tool", "create_booking") == 0
    assert "another-site" in capsys.readouterr().out and len(live(fake)["tools"]) == 4


def test_the_whole_switch_works_even_when_a_live_tool_is_broken(folder, capsys):
    fake = FakeBucket(BUCKET)
    broken = example_manifest()
    broken["tools"][0]["action"]["type"] = "teleport"
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(broken), **HEADERS)

    assert off(fake, folder) == 0
    assert live(fake)["tools"] == []


def test_a_lone_surrogate_in_a_damaged_live_manifest_does_not_stop_the_kill_switch(folder):
    """json accepts "\\ud800" but it cannot be written as UTF-8. It is put back escaped, as it was."""
    fake = FakeBucket(BUCKET)
    text = manifest_bytes(example_manifest()).decode("utf-8").replace('"origins"', '"note": "\\ud800", "origins"')
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=text.encode("utf-8"), **HEADERS)

    assert off(fake, folder) == 0

    assert live(fake)["tools"] == [] and live(fake)["note"] == "\ud800"


def test_plain_off_works_on_a_manifest_with_a_broken_top_level_and_says_what_is_wrong(folder, capsys):
    """The kill switch must not fail because of something else in a damaged manifest: with no tools the loader registers nothing anyway."""
    fake = FakeBucket(BUCKET)
    broken = example_manifest()
    del broken["origins"]
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(broken), **HEADERS)

    assert off(fake, folder) == 0

    out = capsys.readouterr().out
    assert "Note: the live manifest has these problems" in out and "origins" in out
    assert live(fake)["tools"] == []


def test_a_wrong_site_id_in_the_live_file_does_not_stop_plain_off_either(folder, capsys):
    fake = FakeBucket(BUCKET)
    other = example_manifest()
    other["site_id"] = "another-site"
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(other), **HEADERS)

    assert off(fake, folder) == 0
    assert "another-site" in capsys.readouterr().out and live(fake)["tools"] == []


@pytest.mark.parametrize("url", ["http://d111.cloudfront.net", "https://x.net/manifests"])
def test_a_wrong_cdn_address_is_no_reason_to_stop_the_kill_switch_it_is_only_not_shown(bucket, folder, capsys, url):
    assert off(bucket, folder, url=url) == 0

    out = capsys.readouterr().out
    assert live(bucket)["tools"] == [] and "Live at" not in out and "Note: the live address is not shown" in out


def test_a_wrong_cdn_address_in_the_environment_is_no_reason_to_stop_either(bucket, folder, monkeypatch, capsys):
    monkeypatch.setenv("WEBMCP_FORGE_CDN_URL", "http://d111.cloudfront.net")

    assert off(bucket, folder, url=None) == 0
    assert live(bucket)["tools"] == [] and "Note: the live address is not shown" in capsys.readouterr().out


def test_a_tool_name_with_an_escape_code_cannot_change_the_terminal_in_an_error_either(bucket, folder, capsys):
    assert off(bucket, folder, "--tool", "\x1b[2Jevil") == 2

    err = capsys.readouterr().err
    assert "\x1b" not in err and "evil" in err


def test_a_compact_hand_formatted_live_file_is_written_back_in_the_published_form(folder):
    fake = FakeBucket(BUCKET)
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=json.dumps(example_manifest(), separators=(",", ":")).encode(), **HEADERS)

    off(fake, folder)

    after = example_manifest()
    after["tools"] = []
    assert fake.live_body(KEY) == manifest_bytes(after)


def test_the_cdn_address_is_optional(bucket, folder, capsys):
    assert off(bucket, folder, url=None) == 0

    out = capsys.readouterr().out
    assert "Done" in out and "Live at" not in out


def test_without_a_bucket_it_says_how_to_give_one(folder, capsys):
    assert off(NoAws(), folder, bucket=None) == 2
    assert "WEBMCP_FORGE_CDN_BUCKET" in capsys.readouterr().err


@pytest.mark.parametrize("site", ["../x", "UPPER", "a/b", "x" * 64])
def test_an_unsafe_site_id_is_refused_before_anything_happens(folder, capsys, site):
    assert off(NoAws(), folder, site=site) == 2
    assert "site id" in capsys.readouterr().err


# ---- the real client's calls, checked by botocore ----

def test_the_calls_are_the_ones_s3_expects(s3, folder, capsys):
    client, stubber = s3
    live_body = manifest_bytes(example_manifest())
    off_manifest = example_manifest()
    off_manifest["tools"] = []
    stubber.add_response("get_object", stored(live_body, "v1"), {"Bucket": BUCKET, "Key": KEY})
    stubber.add_response("put_object", {"VersionId": "v2"}, {"Bucket": BUCKET, "Key": KEY, "Body": manifest_bytes(off_manifest), **HEADERS})

    code = off(client, folder)

    stubber.assert_no_pending_responses()
    assert code == 0 and "live now: version v2" in capsys.readouterr().out


def test_a_refused_put_is_exit_5_and_never_says_done(s3, folder, capsys):
    client, stubber = s3
    stubber.add_response("get_object", stored(manifest_bytes(example_manifest()), "v1"))
    stubber.add_client_error("put_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    code = off(client, folder)

    captured = capsys.readouterr()
    assert code == 5
    assert captured.err.startswith("error: could not upload to s3://") and "AccessDenied" in captured.err
    assert "Done" not in captured.out


def test_a_refused_read_of_the_live_file_is_exit_5(s3, folder, capsys):
    client, stubber = s3
    stubber.add_client_error("get_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    assert off(client, folder) == 5
    assert "could not read s3://" in capsys.readouterr().err


def test_a_bucket_that_keeps_no_versions_gets_a_warning_that_off_cannot_be_undone_by_rollback(s3, folder, capsys):
    client, stubber = s3
    stubber.add_response("get_object", stored(manifest_bytes(example_manifest()), "null"))
    stubber.add_response("put_object", {})

    code = off(client, folder)

    out = capsys.readouterr().out
    assert code == 0
    assert "no version id" in out and "has nothing to go back to" in out and "To turn it back on" not in out


def test_an_aws_profile_that_does_not_exist_is_bad_input(folder, capsys):
    assert off(None, folder, "--profile", "no-such-profile-xyz") == 2
    assert "profile" in capsys.readouterr().err
