"""`webmcp_forge_publish.cdn`, the part for older versions: list them, read one, copy one back (rollback), put a manifest (off).

A fake S3 (botocore's Stubber, through the `s3` fixture), never AWS.
"""
import hashlib

import pytest
import s3_fakes as fake

from webmcp_forge_publish import cdn

BUCKET = "webmcp-forge-test-cdn-123456789012"
SITE = "demo-site"
KEY = "manifests/demo-site.json"
BODY = b'{"site_id": "demo-site"}\n'
OLD, NEWER, NEWEST = b'{"v": 1}\n', b'{"v": 2}\n', b'{"v": 3}\n'
LIST = {"Bucket": BUCKET, "Prefix": KEY}
PUT = {"Bucket": BUCKET, "Key": KEY, "Body": BODY, "ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL}


def test_the_versions_come_newest_first_with_the_live_one_first_and_only_this_manifests_key(s3):
    client, stubber = s3
    stubber.add_response("list_object_versions", fake.listing(BUCKET, KEY, versions=[
        fake.version(KEY, "v1", 1, OLD),                                        # S3 may list in any order
        fake.version(KEY, "v3", 3, NEWEST, latest=True),
        fake.version(KEY + ".bak", "x9", 9, OLD),                               # same prefix, another object: not ours
        fake.version(KEY, "v2", 2, NEWER),
    ]), LIST)

    versions = cdn.list_versions(client, BUCKET, SITE)

    assert [v.version_id for v in versions] == ["v3", "v2", "v1"]
    assert [v.is_latest for v in versions] == [True, False, False]
    assert versions[0].etag == hashlib.md5(NEWEST, usedforsecurity=False).hexdigest()      # no quotes
    assert (versions[0].size, versions[0].last_modified, versions[0].is_delete_marker) == (len(NEWEST), fake.at(3), False)


def test_two_files_made_in_the_same_second_keep_the_order_s3_gave_them(s3):
    """S3 times have whole-second precision, and S3 lists the newest file first, so a tie must not flip the order."""
    client, stubber = s3
    stubber.add_response("list_object_versions", fake.listing(BUCKET, KEY, versions=[
        fake.version(KEY, "v3", 5, NEWEST, latest=True), fake.version(KEY, "v2", 5, NEWER), fake.version(KEY, "v1", 5, OLD)]), LIST)

    assert [v.version_id for v in cdn.list_versions(client, BUCKET, SITE)] == ["v3", "v2", "v1"]


def test_a_delete_marker_is_a_version_too_and_is_marked(s3):
    """A manifest that was deleted (the old emergency switch) has a marker on top. Rollback has to see it."""
    client, stubber = s3
    stubber.add_response("list_object_versions", fake.listing(
        BUCKET, KEY, versions=[fake.version(KEY, "v1", 1, OLD)], markers=[fake.marker(KEY, "d2", 2, latest=True)]), LIST)

    versions = cdn.list_versions(client, BUCKET, SITE)

    assert [(v.version_id, v.is_delete_marker, v.is_latest) for v in versions] == [("d2", True, True), ("v1", False, False)]


def test_a_long_history_is_read_page_by_page(s3):
    client, stubber = s3
    stubber.add_response("list_object_versions", fake.listing(
        BUCKET, KEY, versions=[fake.version(KEY, "v3", 3, NEWEST, latest=True)],
        IsTruncated=True, NextKeyMarker=KEY, NextVersionIdMarker="v3"), LIST)
    stubber.add_response("list_object_versions", fake.listing(
        BUCKET, KEY, versions=[fake.version(KEY, "v2", 2, NEWER), fake.version(KEY, "v1", 1, OLD)]),
        {**LIST, "KeyMarker": KEY, "VersionIdMarker": "v3"})

    assert [v.version_id for v in cdn.list_versions(client, BUCKET, SITE)] == ["v3", "v2", "v1"]
    stubber.assert_no_pending_responses()


def test_a_history_with_more_pages_than_we_read_is_an_error_not_a_guess(s3, monkeypatch):
    """Cutting the list short could leave the live entry out and make "number 1" the wrong version."""
    monkeypatch.setattr(cdn, "_MAX_LIST_PAGES", 2)
    client, stubber = s3
    stubber.add_response("list_object_versions", fake.listing(
        BUCKET, KEY, versions=[fake.version(KEY, "v3", 3, NEWEST, latest=True)], IsTruncated=True, NextKeyMarker=KEY, NextVersionIdMarker="v3"), LIST)
    stubber.add_response("list_object_versions", fake.listing(
        BUCKET, KEY, versions=[fake.version(KEY, "v2", 2, NEWER)], IsTruncated=True, NextKeyMarker=KEY, NextVersionIdMarker="v2"),
        {**LIST, "KeyMarker": KEY, "VersionIdMarker": "v3"})

    with pytest.raises(cdn.CdnError, match="more than 2 pages"):
        cdn.list_versions(client, BUCKET, SITE)


def test_no_versions_is_an_empty_list(s3):
    client, stubber = s3
    stubber.add_response("list_object_versions", fake.listing(BUCKET, KEY), LIST)

    assert cdn.list_versions(client, BUCKET, SITE) == []


def test_a_refused_listing_is_a_cdn_error_that_says_what_failed(s3):
    client, stubber = s3
    stubber.add_client_error("list_object_versions", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    with pytest.raises(cdn.CdnError, match="list the versions of s3://.*AccessDenied"):
        cdn.list_versions(client, BUCKET, SITE)


def test_the_live_file_is_read_with_its_version_id(s3):
    client, stubber = s3
    stubber.add_response("get_object", fake.stored(BODY, "v7", 5), {"Bucket": BUCKET, "Key": KEY})

    got = cdn.read_object(client, BUCKET, SITE)

    assert (got.body, got.version_id, got.last_modified) == (BODY, "v7", fake.at(5))


def test_an_older_version_is_read_by_its_id(s3):
    client, stubber = s3
    stubber.add_response("get_object", fake.stored(OLD, "v1"), {"Bucket": BUCKET, "Key": KEY, "VersionId": "v1"})

    assert cdn.read_object(client, BUCKET, SITE, "v1").body == OLD


def test_nothing_live_is_none_not_an_error(s3):
    client, stubber = s3
    stubber.add_client_error("get_object", service_error_code="NoSuchKey", service_message="The specified key does not exist.", http_status_code=404)

    assert cdn.read_object(client, BUCKET, SITE) is None


def test_a_version_that_cannot_be_found_is_an_error(s3):
    """The listing said it was there, so a missing answer for a named version is not "nothing live"."""
    client, stubber = s3
    stubber.add_client_error("get_object", service_error_code="NoSuchVersion", service_message="gone", http_status_code=404)

    with pytest.raises(cdn.CdnError, match="NoSuchVersion"):
        cdn.read_object(client, BUCKET, SITE, "v1")


def test_a_refused_read_is_a_cdn_error(s3):
    client, stubber = s3
    stubber.add_client_error("get_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    with pytest.raises(cdn.CdnError, match="read s3://.*AccessDenied"):
        cdn.read_object(client, BUCKET, SITE)


def test_a_file_far_too_big_to_be_a_manifest_is_not_read_into_memory(s3):
    client, stubber = s3
    big = b"x" * (cdn.MAX_MANIFEST_BYTES + 1)
    stubber.add_response("get_object", fake.stored(big, "v1"), {"Bucket": BUCKET, "Key": KEY})

    with pytest.raises(cdn.CdnError, match="too big"):
        cdn.read_object(client, BUCKET, SITE)


def test_the_connection_is_given_back_even_when_a_file_is_too_big_and_only_part_of_it_was_read():
    class Stream:
        closed = False

        def read(self, amount):
            return b"x" * amount

        def close(self):
            self.closed = True

    stream = Stream()

    class Client:
        def get_object(self, **_):
            return {"Body": stream}

    with pytest.raises(cdn.CdnError, match="too big"):
        cdn.read_object(Client(), BUCKET, SITE)
    assert stream.closed


def test_is_live_is_true_only_for_the_same_bytes_with_the_manifest_headers(s3):
    client, stubber = s3
    for headers, expected in (({}, True), ({"CacheControl": "max-age=3600"}, False)):
        answer = {"ETag": '"' + hashlib.md5(BODY, usedforsecurity=False).hexdigest() + '"', "ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL}
        stubber.add_response("head_object", {**answer, **headers}, {"Bucket": BUCKET, "Key": KEY})
        assert cdn.is_live(client, BUCKET, SITE, BODY) is expected
    stubber.add_client_error("head_object", service_error_code="403", http_status_code=403)
    assert cdn.is_live(client, BUCKET, SITE, BODY) is False                          # in doubt, not "live"


def test_going_back_copies_the_old_version_over_the_live_key_with_the_manifest_headers(s3):
    client, stubber = s3
    stubber.add_response("copy_object", {"VersionId": "v4", "CopyObjectResult": {"ETag": '"x"'}}, {
        "Bucket": BUCKET, "Key": KEY, "CopySource": {"Bucket": BUCKET, "Key": KEY, "VersionId": "v1"},
        "MetadataDirective": "REPLACE", "ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL})

    assert cdn.copy_version(client, BUCKET, SITE, "v1") == "v4"
    stubber.assert_no_pending_responses()                  # a copy, and nothing else: no delete call is queued


def test_a_copy_in_a_bucket_without_versions_gives_no_version_id(s3):
    client, stubber = s3
    stubber.add_response("copy_object", {"CopyObjectResult": {"ETag": '"x"'}})

    assert cdn.copy_version(client, BUCKET, SITE, "null") is None


def test_a_refused_copy_is_a_cdn_error(s3):
    client, stubber = s3
    stubber.add_client_error("copy_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    with pytest.raises(cdn.CdnError, match="put back a version of s3://.*AccessDenied"):
        cdn.copy_version(client, BUCKET, SITE, "v1")


def test_put_manifest_puts_without_looking_first_and_returns_the_version_id(s3):
    """`off` already read the live file, so it puts at once. (`upload_manifest` looks first, to skip a same file.)"""
    client, stubber = s3
    stubber.add_response("put_object", {"VersionId": "v5"}, PUT)

    assert cdn.put_manifest(client, BUCKET, SITE, BODY) == "v5"


def test_put_manifest_in_a_bucket_without_versions_gives_no_version_id(s3):
    client, stubber = s3
    stubber.add_response("put_object", {}, PUT)

    assert cdn.put_manifest(client, BUCKET, SITE, BODY) is None


def test_a_refused_put_is_a_cdn_error(s3):
    client, stubber = s3
    stubber.add_client_error("put_object", service_error_code="AccessDenied", service_message="Access Denied", http_status_code=403)

    with pytest.raises(cdn.CdnError, match="upload to s3://.*AccessDenied"):
        cdn.put_manifest(client, BUCKET, SITE, BODY)


@pytest.mark.parametrize("call", [
    lambda c: cdn.list_versions(c, BUCKET, "../x"),
    lambda c: cdn.read_object(c, BUCKET, "../x"),
    lambda c: cdn.copy_version(c, BUCKET, "../x", "v1"),
    lambda c: cdn.put_manifest(c, BUCKET, "../x", b"x"),
])
def test_the_functions_for_older_versions_refuse_an_unsafe_site_id_before_calling_s3(call):
    class NoAws:
        def __getattr__(self, name):
            raise AssertionError(f"S3 was called ({name})")

    with pytest.raises(ValueError, match="site id"):
        call(NoAws())
