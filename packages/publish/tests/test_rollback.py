"""`webmcp-forge-publish rollback`: put an earlier version of the live manifest back. A fake bucket in memory and botocore's Stubber, never AWS."""
import json

import pytest
from s3_fakes import KEY, SITE, FakeBucket, example_manifest, listing, manifest_bytes, stored, version

from webmcp_forge_publish import cdn
from webmcp_forge_publish.cli import main

BUCKET = "webmcp-forge-test-cdn-123456789012"
CDN_URL = "https://d111.cloudfront.net"
LIVE_URL = f"{CDN_URL}/{KEY}"
HEADERS = {"ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL}


class NoAws:
    """Stands in for a client in a test that must never reach S3: any call fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"S3 was called ({name}) but this case must stop before that")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("WEBMCP_FORGE_CDN_BUCKET", "WEBMCP_FORGE_CDN_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def folder(tmp_path):
    """The manifest folder of the repo, with the newest manifest (5 tools) in it, as git would have it."""
    manifests = tmp_path / "manifest"
    manifests.mkdir()
    (manifests / f"{SITE}.json").write_bytes(manifest_bytes(example_manifest()))
    return manifests


def put(bucket, body):
    return bucket.put_object(Bucket=BUCKET, Key=KEY, Body=body, **HEADERS)["VersionId"]


@pytest.fixture
def bucket():
    """Three uploads of one site, oldest first: ver1 has 1 tool, ver2 has 3 tools, ver3 has all 5 and is live."""
    fake = FakeBucket(BUCKET)
    for tools in (1, 3, 5):
        put(fake, manifest_bytes(example_manifest(tools)))
    return fake


def rollback(client, folder, *extra, bucket=BUCKET, url=CDN_URL, site=SITE):
    argv = ["rollback", site, "--manifest-dir", str(folder)]
    argv += ["--bucket", bucket] if bucket else []
    argv += ["--cdn-url", url] if url else []
    return main([*argv, *extra], s3_client=client)


def live_tools(fake):
    return [t["name"] for t in json.loads(fake.live_body(KEY))["tools"]]


def test_without_a_number_it_goes_back_one_version_and_prints_what_was_live_and_what_is(bucket, folder, capsys):
    code = rollback(bucket, folder)

    out = capsys.readouterr().out
    assert code == 0
    assert bucket.live_body(KEY) == manifest_bytes(example_manifest(3))
    assert "Live now:" in out and "version ver3" in out and "5 tools" in out
    assert "Going back to: number 1" in out and "version ver2" in out and "3 tools" in out
    assert "What changes:  removed: create_booking, send_contact_message" in out            # what changes, by tool name
    assert "was live: version ver3" in out and "live now: version ver4" in out
    assert LIVE_URL in out


def test_a_number_goes_back_that_many_versions(bucket, folder):
    assert rollback(bucket, folder, "--to", "2") == 0

    assert live_tools(bucket) == [t["name"] for t in example_manifest(1)["tools"]]


def test_going_back_copies_and_deletes_nothing_so_the_whole_history_stays(bucket, folder):
    rollback(bucket, folder)

    assert "delete_object" not in bucket.calls and "put_object" in bucket.calls[:3] and bucket.calls[-1] == "copy_object"
    assert [e["version_id"] for e in bucket.history[KEY]] == ["ver1", "ver2", "ver3", "ver4"]
    assert bucket.history[KEY][2]["body"] == manifest_bytes(example_manifest())          # the version we left is still there, untouched
    assert bucket.history[KEY][-1]["headers"] == HEADERS


def test_rollback_changes_the_bucket_only_never_the_file_in_the_repo(bucket, folder):
    before = (folder / f"{SITE}.json").read_bytes()

    rollback(bucket, folder)

    assert (folder / f"{SITE}.json").read_bytes() == before


def test_the_output_says_the_live_manifest_now_differs_from_git_and_what_to_do(bucket, folder, capsys):
    rollback(bucket, folder)

    out = capsys.readouterr().out
    assert "NOT the same as manifests/restful-booker-local.json" in out
    assert "did not touch that file" in out and f"Do not run `webmcp-forge-publish upload {SITE}`" in out
    assert "commit" in out


def test_when_the_version_put_back_is_the_file_in_git_the_output_says_they_agree(bucket, folder, capsys):
    (folder / f"{SITE}.json").write_bytes(manifest_bytes(example_manifest(3)))

    rollback(bucket, folder)

    out = capsys.readouterr().out
    assert "is the same as what is live now" in out and "NOT" not in out


def test_the_output_says_a_page_that_is_open_keeps_its_tools_until_it_reloads(bucket, folder, capsys):
    rollback(bucket, folder)

    assert "until it is reloaded" in capsys.readouterr().out


def test_rollback_undoes_an_off(bucket, folder):
    """The point of the kill switch: it must be easy to take back. `off`, then `rollback`, and the same file is live again."""
    original = bucket.live_body(KEY)
    base = ["--bucket", BUCKET, "--manifest-dir", str(folder)]

    assert main(["off", SITE, *base], s3_client=bucket) == 0
    assert live_tools(bucket) == []
    assert main(["rollback", SITE, *base], s3_client=bucket) == 0

    assert bucket.live_body(KEY) == original
    assert "delete_object" not in bucket.calls
    assert len(bucket.history[KEY]) == 5                       # 3 uploads, the off, the rollback: nothing was lost


def test_rollback_undoes_turning_one_tool_off(bucket, folder):
    original = bucket.live_body(KEY)
    base = ["--bucket", BUCKET, "--manifest-dir", str(folder)]

    assert main(["off", SITE, "--tool", "create_booking", *base], s3_client=bucket) == 0
    assert "create_booking" not in live_tools(bucket)
    assert main(["rollback", SITE, *base], s3_client=bucket) == 0

    assert bucket.live_body(KEY) == original


def test_rolling_back_twice_without_a_number_goes_to_and_fro(bucket, folder):
    """Number 1 is always the version before the live one, so the second run undoes the first."""
    before = bucket.live_body(KEY)

    rollback(bucket, folder)
    assert bucket.live_body(KEY) == manifest_bytes(example_manifest(3))
    rollback(bucket, folder)

    assert bucket.live_body(KEY) == before


def test_going_back_to_an_off_version_is_allowed(bucket, folder):
    """An off manifest has no tools. `upload` refuses that, but rollback must be able to restore it."""
    off = example_manifest()
    off["tools"] = []
    put(bucket, manifest_bytes(off))                                  # ver4: off
    put(bucket, manifest_bytes(example_manifest()))                   # ver5: tools back on

    assert rollback(bucket, folder) == 0

    assert live_tools(bucket) == []


def test_list_shows_the_numbered_history_and_changes_nothing(bucket, folder, capsys):
    code = rollback(bucket, folder, "--list")

    out = capsys.readouterr().out
    assert code == 0
    lines = out.splitlines()
    assert any(l.strip().startswith("live") and "version ver3" in l and "5 tools" in l for l in lines)
    assert any(l.strip().startswith("1 ") and "version ver2" in l and "3 tools" in l for l in lines)
    assert any(l.strip().startswith("2 ") and "version ver1" in l and "1 tool: " in l for l in lines)
    assert "--to N" in out
    assert set(bucket.calls) <= {"put_object", "list_object_versions", "get_object"} and bucket.calls.count("put_object") == 3


def test_list_marks_an_off_version_and_a_delete_marker(bucket, folder, capsys):
    off = example_manifest()
    off["tools"] = []
    put(bucket, manifest_bytes(off))
    bucket.delete_object(Bucket=BUCKET, Key=KEY)

    rollback(bucket, folder, "--list")

    out = capsys.readouterr().out
    assert "no tools (off)" in out and "delete marker" in out


def test_a_tool_name_with_an_escape_code_in_an_old_version_cannot_change_the_terminal(bucket, folder, capsys):
    """The history shows text from files in the bucket, which nobody checked against the schema. Control characters are printed as ?."""
    hostile = example_manifest(1)
    hostile["tools"][0]["name"] = "\x1b[2Jevil\x07"
    put(bucket, manifest_bytes(hostile))

    rollback(bucket, folder, "--list")

    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "?[2Jevil?" in out


def test_a_dry_run_says_which_version_would_come_back_and_writes_nothing(bucket, folder, capsys):
    code = rollback(bucket, folder, "--dry-run")

    out = capsys.readouterr().out
    assert code == 0
    assert "Dry run" in out and "version ver2" in out and "was live" not in out
    assert "copy_object" not in bucket.calls and bucket.live_body(KEY) == manifest_bytes(example_manifest())


def test_when_the_manifest_was_deleted_rollback_brings_back_the_last_file(bucket, folder, capsys):
    """The old emergency switch was to delete the file. The history then starts with a delete marker; number 1 is the file before it."""
    bucket.delete_object(Bucket=BUCKET, Key=KEY)

    code = rollback(bucket, folder)

    out = capsys.readouterr().out
    assert code == 0
    assert "a delete marker" in out and "was live: nothing (a delete marker)" in out
    assert bucket.live_body(KEY) == manifest_bytes(example_manifest())


@pytest.mark.parametrize("number", ["0", "-1"])
def test_a_number_below_one_is_bad_input_before_anything_happens(folder, capsys, number):
    assert rollback(NoAws(), folder, "--to", number) == 2
    assert "must be 1 or more" in capsys.readouterr().err


def test_a_number_beyond_the_history_says_how_far_it_goes(bucket, folder, capsys):
    assert rollback(bucket, folder, "--to", "9") == 2
    err = capsys.readouterr().err
    assert "no version 9" in err and "1 to 2" in err
    assert "copy_object" not in bucket.calls


def test_to_and_list_together_are_bad_input(folder, capsys):
    assert rollback(NoAws(), folder, "--to", "1", "--list") == 2
    assert "not allowed with" in capsys.readouterr().err


def test_a_site_with_no_versions_is_bad_input(folder, capsys):
    assert rollback(FakeBucket(BUCKET), folder) == 2
    assert "no versions" in capsys.readouterr().err


def test_a_site_with_only_one_version_has_nothing_to_go_back_to(folder, capsys):
    only = FakeBucket(BUCKET)
    put(only, manifest_bytes(example_manifest()))

    assert rollback(only, folder) == 2
    assert "nothing older" in capsys.readouterr().err


def test_a_delete_marker_cannot_be_put_back_but_the_version_before_it_can(bucket, folder, capsys):
    bucket.delete_object(Bucket=BUCKET, Key=KEY)
    put(bucket, manifest_bytes(example_manifest(2)))                  # newest first: ver5 live, marker ver4 (number 1), ver3 (number 2), ...

    assert rollback(bucket, folder) == 2
    assert "delete marker" in capsys.readouterr().err and "copy_object" not in bucket.calls
    assert rollback(bucket, folder, "--to", "2") == 0
    assert bucket.live_body(KEY) == manifest_bytes(example_manifest())


def test_the_same_file_as_the_live_one_is_not_put_back(folder, capsys):
    twice = FakeBucket(BUCKET)
    put(twice, manifest_bytes(example_manifest()))
    put(twice, manifest_bytes(example_manifest()))                    # uploaded again, for example to fix headers

    assert rollback(twice, folder) == 2
    assert "same file as the live one" in capsys.readouterr().err
    assert "copy_object" not in twice.calls


def test_the_same_bytes_without_the_manifest_headers_are_put_back_to_fix_the_headers(folder, capsys):
    """A hand upload of the same bytes has no Cache-Control. The copy sets the headers, so it is not a "nothing to do"."""
    fake = FakeBucket(BUCKET)
    put(fake, manifest_bytes(example_manifest()))
    fake.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(example_manifest()))             # same bytes, no headers

    assert rollback(fake, folder) == 0

    assert fake.history[KEY][-1]["headers"] == HEADERS and fake.calls[-1] == "copy_object"


def test_a_version_that_is_not_json_is_refused_and_not_put_back(folder, capsys):
    fake = FakeBucket(BUCKET)
    put(fake, b"{ not json")
    put(fake, manifest_bytes(example_manifest()))

    assert rollback(fake, folder) == 3
    err = capsys.readouterr().err
    assert "Refused" in err and "not valid JSON" in err and "Nothing was changed" in err
    assert "copy_object" not in fake.calls


def test_a_version_the_schema_rejects_is_refused(folder, capsys):
    fake = FakeBucket(BUCKET)
    broken = example_manifest()
    broken["tools"][0]["action"]["type"] = "teleport"
    put(fake, manifest_bytes(broken))
    put(fake, manifest_bytes(example_manifest()))

    assert rollback(fake, folder) == 3
    err = capsys.readouterr().err
    assert "Refused" in err and "$.tools[0]" in err
    assert "copy_object" not in fake.calls


def test_a_version_with_a_write_that_does_not_ask_is_refused(folder, capsys):
    """#234: going back must not bring back a POST that asks nobody; `off` is the way out instead."""
    fake = FakeBucket(BUCKET)
    old = example_manifest()
    next(t for t in old["tools"] if t["name"] == "send_contact_message").update(
        consequential=False, requires_end_user_approval=False)
    put(fake, manifest_bytes(old))
    put(fake, manifest_bytes(example_manifest()))

    assert rollback(fake, folder) == 3
    assert "send_contact_message: it is a POST request" in capsys.readouterr().err
    assert "copy_object" not in fake.calls


def test_a_version_for_another_site_is_refused(folder, capsys):
    fake = FakeBucket(BUCKET)
    other = example_manifest()
    other["site_id"] = "another-site"
    put(fake, manifest_bytes(other))
    put(fake, manifest_bytes(example_manifest()))

    assert rollback(fake, folder) == 3
    assert "another-site" in capsys.readouterr().err


@pytest.mark.parametrize("site", ["../x", "UPPER", "a/b", "x" * 64, "a.json"])
def test_an_unsafe_site_id_is_refused_before_anything_happens(folder, capsys, site):
    assert rollback(NoAws(), folder, site=site) == 2
    assert "site id" in capsys.readouterr().err


def test_without_a_bucket_it_says_how_to_give_one(folder, capsys):
    assert rollback(NoAws(), folder, bucket=None) == 2
    assert "WEBMCP_FORGE_CDN_BUCKET" in capsys.readouterr().err


def test_the_bucket_can_come_from_the_environment(bucket, folder, monkeypatch):
    monkeypatch.setenv("WEBMCP_FORGE_CDN_BUCKET", BUCKET)

    assert rollback(bucket, folder, bucket=None) == 0


@pytest.mark.parametrize("url", ["http://d111.cloudfront.net", "https://x.net/manifests"])
def test_a_cdn_address_in_the_wrong_shape_is_no_reason_to_stop_it_is_only_not_shown(bucket, folder, capsys, url):
    """The address only decides whether the live URL is printed. An emergency command must not fail on it."""
    assert rollback(bucket, folder, url=url) == 0

    out = capsys.readouterr().out
    assert "Done" in out and "Live at" not in out and "Note: the live address is not shown" in out


def test_the_cdn_address_is_optional_it_only_decides_whether_the_live_url_is_printed(bucket, folder, capsys):
    assert rollback(bucket, folder, url=None) == 0

    out = capsys.readouterr().out
    assert "Done" in out and "Live at" not in out


def test_the_cdn_address_can_come_from_the_environment(bucket, folder, monkeypatch, capsys):
    monkeypatch.setenv("WEBMCP_FORGE_CDN_URL", "d111.cloudfront.net")

    rollback(bucket, folder, url=None)

    assert LIVE_URL in capsys.readouterr().out


def test_without_a_manifest_folder_it_still_works_and_says_it_could_not_compare_with_git(bucket, tmp_path, capsys):
    assert rollback(bucket, tmp_path / "nowhere") == 0

    out = capsys.readouterr().out
    assert "could not compare" in out and f"upload {SITE}" in out


def test_an_aws_profile_that_does_not_exist_is_bad_input(folder, capsys):
    assert rollback(None, folder, "--profile", "no-such-profile-xyz") == 2
    assert "profile" in capsys.readouterr().err


# ---- the real client's calls, checked by botocore against S3's own description of them ----

def test_the_calls_are_the_ones_s3_expects(s3, folder, capsys):
    """List, read the version to put back, read the live one for the text, copy. Stubber rejects a wrong parameter."""
    client, stubber = s3
    old, new = manifest_bytes(example_manifest(3)), manifest_bytes(example_manifest())
    stubber.add_response("list_object_versions", listing(BUCKET, KEY, versions=[version(KEY, "v2", 2, new, latest=True), version(KEY, "v1", 1, old)]),
                         {"Bucket": BUCKET, "Prefix": KEY})
    stubber.add_response("get_object", stored(old, "v1", 1), {"Bucket": BUCKET, "Key": KEY, "VersionId": "v1"})
    stubber.add_response("get_object", stored(new, "v2", 2), {"Bucket": BUCKET, "Key": KEY, "VersionId": "v2"})
    stubber.add_response("copy_object", {"VersionId": "v3", "CopyObjectResult": {"ETag": '"x"'}}, {
        "Bucket": BUCKET, "Key": KEY, "CopySource": {"Bucket": BUCKET, "Key": KEY, "VersionId": "v1"},
        "MetadataDirective": "REPLACE", **HEADERS})

    code = rollback(client, folder)

    stubber.assert_no_pending_responses()
    assert code == 0 and "live now: version v3" in capsys.readouterr().out


def test_a_refused_copy_is_exit_5_with_the_reason_and_it_never_says_done(s3, folder, capsys):
    client, stubber = s3
    old, new = manifest_bytes(example_manifest(3)), manifest_bytes(example_manifest())
    stubber.add_response("list_object_versions", listing(BUCKET, KEY, versions=[version(KEY, "v2", 2, new, latest=True), version(KEY, "v1", 1, old)]))
    stubber.add_response("get_object", stored(old, "v1", 1))
    stubber.add_response("get_object", stored(new, "v2", 2))
    stubber.add_client_error("copy_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    code = rollback(client, folder)

    captured = capsys.readouterr()
    assert code == 5
    assert captured.err.startswith("error: could not put back a version of s3://") and "AccessDenied" in captured.err
    assert "Done" not in captured.out


def test_a_refused_listing_is_exit_5_and_an_expired_sign_in_says_how_to_sign_in(s3, folder, capsys):
    client, stubber = s3
    stubber.add_client_error("list_object_versions", service_error_code="ExpiredToken", service_message="The provided token has expired.", http_status_code=400)

    assert rollback(client, folder) == 5
    assert "aws login" in capsys.readouterr().err


def test_the_version_text_still_comes_out_when_the_live_file_cannot_be_read(s3, folder, capsys):
    """Reading the live file is only a help for the text: a refusal there does not stop the rollback."""
    client, stubber = s3
    old, new = manifest_bytes(example_manifest(3)), manifest_bytes(example_manifest())
    stubber.add_response("list_object_versions", listing(BUCKET, KEY, versions=[version(KEY, "v2", 2, new, latest=True), version(KEY, "v1", 1, old)]))
    stubber.add_response("get_object", stored(old, "v1", 1))
    stubber.add_client_error("get_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)
    stubber.add_response("copy_object", {"VersionId": "v3"})

    code = rollback(client, folder)

    out = capsys.readouterr().out
    assert code == 0 and "unreadable" in out and "Done" in out


def test_going_back_to_a_version_before_preview_says_every_visitor_gets_the_tools(folder, capsys):
    """#319: the live manifest is in preview; the version before it is not."""
    fake = FakeBucket(BUCKET)
    put(fake, manifest_bytes(example_manifest(3)))
    put(fake, manifest_bytes({**example_manifest(3), "preview": True}))

    assert rollback(fake, folder) == 0

    out = capsys.readouterr().out
    assert "Preview: off. The live manifest is in preview; the one going live gives the tools to every visitor of the site." in out

