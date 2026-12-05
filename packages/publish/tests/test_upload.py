"""`webmcp-forge-publish upload`: check a published manifest again and put it on the CDN bucket (a fake S3 here, never AWS)."""
import copy
import hashlib
import json

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish import cdn
from webmcp_forge_publish.check import SITE_ID_RE
from webmcp_forge_publish.cli import main
from webmcp_forge_publish.publish import manifest_text

SITE = "restful-booker-local"
BUCKET = "webmcp-forge-test-cdn-123456789012"
CDN_URL = "https://d111.cloudfront.net"
LIVE = f"{CDN_URL}/manifests/{SITE}.json"


def example_manifest():
    return copy.deepcopy(json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))["manifest"])


CANONICAL = manifest_text(example_manifest()).encode("utf-8")      # LF line ends on every machine, like `publish` writes it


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
    """A manifest folder holding the published restful-booker manifest, written the way `publish` writes it."""
    manifests = tmp_path / "manifest"
    manifests.mkdir()
    (manifests / f"{SITE}.json").write_bytes(CANONICAL)
    return manifests


def upload(folder, *extra, client=None, bucket=BUCKET, url=CDN_URL, site=SITE):
    argv = ["upload", site, "--manifest-dir", str(folder)]
    argv += ["--bucket", bucket] if bucket else []
    argv += ["--cdn-url", url] if url else []
    return main([*argv, *extra], s3_client=client)


def put_params(folder=None, site=SITE):
    """What the put must carry: the manifest in the form `publish` writes it, whatever the file looks like."""
    return {"Bucket": BUCKET, "Key": f"manifests/{site}.json", "Body": CANONICAL,
            "ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL}


def queue_new_upload(stubber, folder, version="3Lg.vnWz"):
    stubber.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)
    stubber.add_response("put_object", {"VersionId": version}, put_params(folder))


def test_the_manifest_is_put_with_the_right_headers_and_the_live_url_is_printed(folder, s3, capsys):
    client, stubber = s3
    queue_new_upload(stubber, folder)

    code = upload(folder, client=client)

    out = capsys.readouterr().out
    stubber.assert_no_pending_responses()                 # the put had the body, Content-Type and Cache-Control of put_params
    assert code == 0
    assert LIVE in out and "3Lg.vnWz" in out
    assert f"s3://{BUCKET}/manifests/{SITE}.json" in out
    assert hashlib.sha256(CANONICAL).hexdigest() in out
    assert "create_booking" in out and "CONSEQUENTIAL" in out      # the person sees what goes live


@pytest.mark.parametrize("how", ["crlf", "compact"])
def test_a_file_with_windows_line_ends_or_hand_formatting_goes_up_in_the_published_form(folder, s3, how):
    """Same manifest, same bytes on every machine: otherwise the "already live" test would see a change that is not one."""
    client, stubber = s3
    text = CANONICAL.decode("utf-8").replace("\n", "\r\n") if how == "crlf" else json.dumps(example_manifest(), separators=(",", ":"))
    (folder / f"{SITE}.json").write_bytes(text.encode("utf-8"))
    queue_new_upload(stubber, folder)

    assert upload(folder, client=client) == 0
    stubber.assert_no_pending_responses()


def test_the_bucket_and_the_cdn_address_can_come_from_the_environment(folder, s3, monkeypatch, capsys):
    client, stubber = s3
    monkeypatch.setenv("WEBMCP_FORGE_CDN_BUCKET", BUCKET)
    monkeypatch.setenv("WEBMCP_FORGE_CDN_URL", "d111.cloudfront.net")
    queue_new_upload(stubber, folder)

    assert upload(folder, client=client, bucket=None, url=None) == 0
    assert LIVE in capsys.readouterr().out


def test_an_option_wins_over_the_environment(folder, s3, monkeypatch):
    client, stubber = s3
    monkeypatch.setenv("WEBMCP_FORGE_CDN_BUCKET", "webmcp-forge-someone-elses-bucket")
    queue_new_upload(stubber, folder)

    assert upload(folder, client=client) == 0           # the stub only accepts BUCKET
    stubber.assert_no_pending_responses()


@pytest.mark.parametrize("missing, text", [("bucket", "WEBMCP_FORGE_CDN_BUCKET"), ("url", "WEBMCP_FORGE_CDN_URL")])
def test_without_a_bucket_or_a_cdn_address_it_says_which_and_how_to_give_it(folder, capsys, missing, text):
    code = upload(folder, client=NoAws(), **{missing: None})

    assert code == 2
    assert text in capsys.readouterr().err


@pytest.mark.parametrize("bucket, url", [("s3://" + BUCKET, CDN_URL), (BUCKET, "http://d111.cloudfront.net"), (BUCKET, "https://x.net/manifests")])
def test_a_bucket_or_address_in_the_wrong_shape_is_refused_before_anything_happens(folder, capsys, bucket, url):
    assert upload(folder, client=NoAws(), bucket=bucket, url=url) == 2
    assert capsys.readouterr().err.startswith("error: ")


@pytest.mark.parametrize("site", ["../x", "UPPER", "a/b", "x" * 64, "a.json", "a b"])
def test_an_unsafe_site_id_is_refused_before_anything_happens(folder, capsys, site):
    assert upload(folder, client=NoAws(), site=site) == 2
    assert "site id" in capsys.readouterr().err


def test_a_site_with_no_published_manifest_says_to_publish_first(folder, capsys):
    assert upload(folder, client=NoAws(), site="other-site") == 2
    err = capsys.readouterr().err
    assert "other-site" in err and "publish" in err


def test_a_missing_manifest_folder_is_a_clear_error(tmp_path, capsys):
    assert upload(tmp_path / "nowhere", client=NoAws()) == 2
    assert "manifest folder does not exist" in capsys.readouterr().err


def test_a_file_that_is_not_json_is_bad_input(folder, capsys):
    (folder / f"{SITE}.json").write_text("{ not json", "utf-8")

    assert upload(folder, client=NoAws()) == 2
    assert "not valid JSON" in capsys.readouterr().err


def test_a_manifest_that_breaks_the_schema_is_refused_and_nothing_is_uploaded(folder, capsys):
    manifest = example_manifest()
    manifest["tools"][0]["action"]["type"] = "teleport"                    # a hand edit after publish
    (folder / f"{SITE}.json").write_text(manifest_text(manifest), "utf-8")

    assert upload(folder, client=NoAws()) == 3
    err = capsys.readouterr().err
    assert "Refused" in err and "$.tools[0]" in err


def test_a_write_that_does_not_ask_is_refused_and_nothing_is_uploaded(folder, capsys):
    """#234: a schema-valid hand edit that stops a POST from asking the visitor."""
    manifest = example_manifest()
    tool = next(t for t in manifest["tools"] if t["name"] == "send_contact_message")
    tool.update(consequential=False, requires_end_user_approval=False)
    (folder / f"{SITE}.json").write_text(manifest_text(manifest), "utf-8")

    assert upload(folder, client=NoAws()) == 3
    assert "send_contact_message: it is a POST request, so it needs consequential and requires_end_user_approval" in capsys.readouterr().err


def test_a_manifest_without_tools_is_refused(folder, capsys):
    manifest = example_manifest()
    manifest["tools"] = []
    (folder / f"{SITE}.json").write_text(manifest_text(manifest), "utf-8")

    assert upload(folder, client=NoAws()) == 3
    assert "no tools" in capsys.readouterr().err


def test_a_file_whose_site_id_is_another_site_is_refused(folder, capsys):
    manifest = example_manifest()
    manifest["site_id"] = "another-site"
    (folder / f"{SITE}.json").write_text(manifest_text(manifest), "utf-8")

    assert upload(folder, client=NoAws()) == 3
    err = capsys.readouterr().err
    assert "another-site" in err and SITE in err


def test_a_dry_run_checks_and_says_what_it_would_do_but_makes_no_client(folder, monkeypatch, capsys):
    def no_client(*_a, **_k):
        raise AssertionError("a dry run must not build an S3 client")

    monkeypatch.setattr(cdn, "make_client", no_client)

    code = upload(folder, "--dry-run")

    out = capsys.readouterr().out
    assert code == 0
    assert "Dry run" in out and "nothing was uploaded" in out
    assert f"s3://{BUCKET}/manifests/{SITE}.json" in out and LIVE in out
    assert cdn.CACHE_CONTROL in out and cdn.CONTENT_TYPE in out


def test_a_dry_run_still_refuses_a_bad_manifest(folder, capsys):
    (folder / f"{SITE}.json").write_text("[]", "utf-8")

    assert upload(folder, "--dry-run") == 3


def test_the_same_file_already_live_is_not_uploaded_again(folder, s3, capsys):
    client, stubber = s3
    stubber.add_response("head_object", {"ETag": '"' + hashlib.md5(CANONICAL, usedforsecurity=False).hexdigest() + '"',
                                         "ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL},
                         {"Bucket": BUCKET, "Key": f"manifests/{SITE}.json"})

    code = upload(folder, client=client)

    out = capsys.readouterr().out
    stubber.assert_no_pending_responses()
    assert code == 0
    assert "Already live" in out and "nothing was uploaded" in out and LIVE in out


def test_a_bucket_that_does_not_keep_versions_gets_a_warning(folder, s3, capsys):
    client, stubber = s3
    stubber.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)
    stubber.add_response("put_object", {}, put_params(folder))

    code = upload(folder, client=client)

    assert code == 0
    assert "no version id" in capsys.readouterr().out


def test_when_s3_will_not_show_the_live_copy_the_upload_goes_on_and_says_it_could_not_check(folder, s3, capsys):
    client, stubber = s3
    stubber.add_client_error("head_object", service_error_code="403", service_message="Forbidden", http_status_code=403)
    stubber.add_response("put_object", {"VersionId": "v9"}, put_params(folder))

    code = upload(folder, client=client)

    out = capsys.readouterr().out
    assert code == 0
    assert "could not tell whether it was already live" in out and "v9" in out


def test_a_normal_upload_has_no_could_not_check_note(folder, s3, capsys):
    client, stubber = s3
    queue_new_upload(stubber, folder)

    upload(folder, client=client)

    assert "could not tell" not in capsys.readouterr().out


def test_an_s3_refusal_is_exit_5_with_the_reason_and_no_traceback(folder, s3, capsys):
    client, stubber = s3
    stubber.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)
    stubber.add_client_error("put_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    code = upload(folder, client=client)

    captured = capsys.readouterr()
    assert code == 5
    assert captured.err.startswith("error: could not upload to s3://") and "AccessDenied" in captured.err
    assert LIVE not in captured.out                    # it never claims the file is live


def test_without_a_client_the_profile_and_region_options_build_one(folder, s3, monkeypatch):
    client, stubber = s3
    queue_new_upload(stubber, folder)
    asked = []
    monkeypatch.setattr(cdn, "make_client", lambda profile, region: asked.append((profile, region)) or client)

    assert upload(folder, "--profile", "personal", "--region", "eu-west-1") == 0
    assert asked == [("personal", "eu-west-1")]


def test_the_region_is_the_projects_by_default(folder, s3, monkeypatch):
    client, stubber = s3
    queue_new_upload(stubber, folder)
    asked = []
    monkeypatch.setattr(cdn, "make_client", lambda profile, region: asked.append((profile, region)) or client)

    assert upload(folder) == 0
    assert asked == [(None, "eu-north-1")]


def test_an_aws_profile_that_does_not_exist_is_bad_input_not_a_traceback(folder, capsys):
    assert upload(folder, "--profile", "no-such-profile-xyz") == 2
    assert "profile" in capsys.readouterr().err


def test_a_region_boto3_refuses_is_bad_input_not_a_traceback(folder, capsys):
    assert upload(folder, "--region", "bad region!") == 2
    assert capsys.readouterr().err.startswith("error: cannot set up the S3 client")


def test_outside_a_repo_the_folder_must_be_given(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("webmcp_forge_publish.paths.REPO_HINT", tmp_path / "nowhere" / "x.py")

    assert main(["upload", SITE, "--bucket", BUCKET, "--cdn-url", CDN_URL], s3_client=NoAws()) == 2
    assert "--manifest-dir" in capsys.readouterr().err


def test_a_manifest_in_preview_says_so_when_it_is_uploaded(folder, capsys):
    """#319: the file `publish --preview` wrote goes up as it is, and the output says the site stays in preview."""
    doc = json.loads((folder / f"{SITE}.json").read_text("utf-8"))
    (folder / f"{SITE}.json").write_text(json.dumps({**doc, "preview": True}), "utf-8")

    assert upload(folder, "--dry-run") == 0

    assert "Preview: on. This file is in preview" in capsys.readouterr().out


def test_a_manifest_that_is_not_in_preview_says_every_visitor_gets_the_tools(folder, capsys):
    """#319: the state is said every time, so an upload that takes a site out of preview is not silent."""
    assert upload(folder, "--dry-run") == 0

    assert "Preview: off. Every visitor of the site gets the tools of this file." in capsys.readouterr().out
