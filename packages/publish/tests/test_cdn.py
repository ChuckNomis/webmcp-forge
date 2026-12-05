"""`webmcp_forge_publish.cdn`: put a manifest on the CDN's bucket, with a fake S3 (botocore's Stubber), never AWS."""
import hashlib
import re
from pathlib import Path

import pytest
from botocore.exceptions import (EndpointConnectionError, NoCredentialsError, PartialCredentialsError, TokenRetrievalError,
                                 UnauthorizedSSOTokenError)

from webmcp_forge_publish import cdn
from webmcp_forge_publish.paths import find_repo_root

BUCKET = "webmcp-forge-test-cdn-123456789012"
SITE = "demo-site"
KEY = "manifests/demo-site.json"
BODY = b'{"site_id": "demo-site"}\n'
PUT = {"Bucket": BUCKET, "Key": KEY, "Body": BODY, "ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL}
HEAD = {"Bucket": BUCKET, "Key": KEY}


def live_copy(body=BODY, **headers):
    """What S3 says about an object that is already there (its ETag is the md5 of a single-part upload)."""
    answer = {"ETag": '"' + hashlib.md5(body, usedforsecurity=False).hexdigest() + '"',
              "ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL}
    answer.update(headers)
    return answer


def not_there(stubber):
    stubber.add_client_error("head_object", service_error_code="404", service_message="Not Found", http_status_code=404)


def test_a_new_manifest_is_put_with_the_right_headers_and_the_version_id_is_returned(s3):
    client, stubber = s3
    not_there(stubber)
    stubber.add_response("put_object", {"VersionId": "v1", "ETag": '"x"'}, PUT)

    result = cdn.upload_manifest(client, BUCKET, SITE, BODY)

    stubber.assert_no_pending_responses()
    assert (result.key, result.version_id, result.already_live) == (KEY, "v1", False)


def test_the_same_file_with_the_same_headers_is_not_uploaded_again(s3):
    client, stubber = s3
    stubber.add_response("head_object", live_copy(), HEAD)             # no put_object queued: a put would fail the test

    result = cdn.upload_manifest(client, BUCKET, SITE, BODY)

    stubber.assert_no_pending_responses()
    assert result.already_live and result.version_id is None


def test_a_different_file_replaces_the_live_one(s3):
    client, stubber = s3
    stubber.add_response("head_object", live_copy(b"old"), HEAD)
    stubber.add_response("put_object", {"VersionId": "v2"}, PUT)

    assert not cdn.upload_manifest(client, BUCKET, SITE, BODY).already_live
    stubber.assert_no_pending_responses()


@pytest.mark.parametrize("wrong", [{"CacheControl": "max-age=3600"}, {"ContentType": "binary/octet-stream"}])
def test_the_same_file_with_other_headers_is_put_again_to_fix_the_headers(s3, wrong):
    client, stubber = s3
    stubber.add_response("head_object", live_copy(**wrong), HEAD)
    stubber.add_response("put_object", {"VersionId": "v2"}, PUT)

    assert not cdn.upload_manifest(client, BUCKET, SITE, BODY).already_live
    stubber.assert_no_pending_responses()


def test_a_bucket_without_versioning_gives_no_version_id(s3):
    client, stubber = s3
    not_there(stubber)
    stubber.add_response("put_object", {"ETag": '"x"'}, PUT)

    assert cdn.upload_manifest(client, BUCKET, SITE, BODY).version_id is None


@pytest.mark.parametrize("code, status", [("403", 403), ("400", 400), ("500", 500)])
def test_a_refusal_to_look_at_the_live_copy_is_not_a_reason_to_stop_but_is_reported(s3, code, status):
    """Without s3:ListBucket S3 answers 403 for a key that is not there; an expired token gives a bare 400 (a HEAD has no
    body, so no error name). Looking is only a help and the put is the real call, which explains its own failure."""
    client, stubber = s3
    stubber.add_client_error("head_object", service_error_code=code, service_message="Forbidden", http_status_code=status)
    stubber.add_response("put_object", {"VersionId": "v1"}, PUT)

    result = cdn.upload_manifest(client, BUCKET, SITE, BODY)

    stubber.assert_no_pending_responses()
    assert (result.version_id, result.already_live, result.looked) == ("v1", False, False)


def test_a_missing_live_copy_is_a_known_answer_not_a_failure_to_look(s3):
    client, stubber = s3
    not_there(stubber)
    stubber.add_response("put_object", {"VersionId": "v1"}, PUT)

    assert cdn.upload_manifest(client, BUCKET, SITE, BODY).looked


def test_an_expired_token_that_shows_on_the_head_still_ends_with_a_sign_in_hint_from_the_put(s3):
    client, stubber = s3
    stubber.add_client_error("head_object", service_error_code="400", service_message="Bad Request", http_status_code=400)
    stubber.add_client_error("put_object", service_error_code="ExpiredToken", service_message="The provided token has expired.", http_status_code=400)

    with pytest.raises(cdn.CdnError, match="aws login"):
        cdn.upload_manifest(client, BUCKET, SITE, BODY)


def test_a_refused_put_is_a_cdn_error_that_names_the_bucket_and_the_reason(s3):
    client, stubber = s3
    not_there(stubber)
    stubber.add_client_error("put_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    with pytest.raises(cdn.CdnError) as caught:
        cdn.upload_manifest(client, BUCKET, SITE, BODY)

    assert BUCKET in str(caught.value) and "AccessDenied" in str(caught.value)


class _Broken:
    """A client whose every call fails like botocore does when something is wrong around the call."""

    def __init__(self, error):
        self.error = error

    def head_object(self, **_):
        raise self.error


def test_missing_credentials_say_how_to_sign_in():
    with pytest.raises(cdn.CdnError, match="aws login"):
        cdn.upload_manifest(_Broken(NoCredentialsError()), BUCKET, SITE, BODY)


@pytest.mark.parametrize("error", [PartialCredentialsError(provider="env", cred_var="AWS_SECRET_ACCESS_KEY"),
                                   TokenRetrievalError(provider="sso", error_msg="the token expired"),
                                   UnauthorizedSSOTokenError()])
def test_every_kind_of_missing_or_expired_sign_in_says_how_to_sign_in(error):
    with pytest.raises(cdn.CdnError, match="aws login"):
        cdn.upload_manifest(_Broken(error), BUCKET, SITE, BODY)


def test_an_expired_token_from_s3_says_how_to_sign_in_and_has_no_double_full_stop(s3):
    client, stubber = s3
    stubber.add_client_error("head_object", service_error_code="404", http_status_code=404)
    stubber.add_client_error("put_object", service_error_code="ExpiredToken", service_message="The provided token has expired.", http_status_code=400)

    with pytest.raises(cdn.CdnError) as caught:
        cdn.upload_manifest(client, BUCKET, SITE, BODY)

    assert "aws login" in str(caught.value) and ".." not in str(caught.value)


def test_a_network_failure_is_a_cdn_error():
    error = EndpointConnectionError(endpoint_url="https://s3.eu-north-1.amazonaws.com")
    with pytest.raises(cdn.CdnError, match="s3.eu-north-1"):
        cdn.upload_manifest(_Broken(error), BUCKET, SITE, BODY)


@pytest.mark.parametrize("site_id", ["../x", "Upper", "a/b", "", "x" * 64, "-lead", "a.json"])
def test_an_unsafe_site_id_never_becomes_a_key(site_id):
    with pytest.raises(ValueError, match="site id"):
        cdn.manifest_key(site_id)


def test_the_key_is_under_the_manifests_prefix():
    assert cdn.manifest_key("restful-booker-local") == "manifests/restful-booker-local.json"


@pytest.mark.parametrize("given, url", [
    ("https://d111.cloudfront.net", "https://d111.cloudfront.net/manifests/demo-site.json"),
    ("https://d111.cloudfront.net/", "https://d111.cloudfront.net/manifests/demo-site.json"),
    ("d111.cloudfront.net", "https://d111.cloudfront.net/manifests/demo-site.json"),     # `terraform output -raw cdn_domain` has no scheme
    ("  https://cdn.example.com  ", "https://cdn.example.com/manifests/demo-site.json"),
])
def test_the_live_url_is_the_cdn_address_plus_the_key(given, url):
    assert cdn.live_url(given, SITE) == url


@pytest.mark.parametrize("given", ["", "http://d111.cloudfront.net", "ftp://x", "https://", "https://d111.cloudfront.net/path", "https://x.net?q=1"])
def test_a_cdn_address_must_be_just_an_https_host(given):
    with pytest.raises(ValueError, match="CDN"):
        cdn.live_url(given, SITE)


@pytest.mark.parametrize("name", ["my-forge-cdn-111122223333", "a.b-c", "abc"])
def test_good_bucket_names(name):
    assert cdn.check_bucket_name(name) == name


@pytest.mark.parametrize("name", ["", "s3://bucket", "Bucket", "ab", "has space", "-start", "end-", "a" * 64])
def test_bad_bucket_names(name):
    with pytest.raises(ValueError, match="bucket"):
        cdn.check_bucket_name(name)


def test_the_client_is_made_for_the_projects_region_and_makes_no_call():
    client = cdn.make_client(None)

    assert client.meta.region_name == cdn.DEFAULT_REGION == "eu-north-1"


@pytest.mark.parametrize("region", ["bad region!", ""])
def test_a_region_boto3_refuses_is_a_value_error_not_a_traceback(region):
    with pytest.raises(ValueError, match="S3 client"):
        cdn.make_client(None, region)


def test_a_profile_that_does_not_exist_is_a_value_error():
    with pytest.raises(ValueError, match="no-such-profile-xyz"):
        cdn.make_client("no-such-profile-xyz")
