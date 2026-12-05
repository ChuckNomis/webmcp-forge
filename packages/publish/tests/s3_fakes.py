"""Answers for botocore's Stubber that look like what S3 sends back (versions, delete markers, an object body),
a small in-memory bucket (`FakeBucket`), and the example manifests the rollback and off tests put in it.

Shared by the cdn, rollback and off tests. A Stubber checks every answer against S3's own description of it, so a
test cannot invent a field that S3 does not have.
"""
import copy
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone

from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish.publish import manifest_text

SITE = "restful-booker-local"
KEY = f"manifests/{SITE}.json"


def example_manifest(tools: int | None = None) -> dict:
    """The restful-booker example manifest (5 tools), or its first `tools` tools."""
    manifest = copy.deepcopy(json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))["manifest"])
    if tools is not None:
        manifest["tools"] = manifest["tools"][:tools]
    return manifest


def manifest_bytes(manifest: dict) -> bytes:
    """The manifest the way `publish` writes it and `upload` puts it."""
    return manifest_text(manifest).encode("utf-8")


def at(minute: int, hour: int = 10) -> datetime:
    """A time on 2026-11-03 (UTC), the way botocore returns `LastModified`."""
    return datetime(2026, 11, 3, hour, minute, 0, tzinfo=timezone.utc)


def etag(body: bytes) -> str:
    """What S3 gives a single-part upload: the md5 of the bytes, in quotes."""
    return '"' + hashlib.md5(body, usedforsecurity=False).hexdigest() + '"'


def version(key: str, version_id: str, minute: int, body: bytes, *, latest: bool = False) -> dict:
    return {"Key": key, "VersionId": version_id, "IsLatest": latest, "LastModified": at(minute), "ETag": etag(body), "Size": len(body)}


def marker(key: str, version_id: str, minute: int, *, latest: bool = False) -> dict:
    return {"Key": key, "VersionId": version_id, "IsLatest": latest, "LastModified": at(minute)}


def listing(bucket: str, key: str, versions=(), markers=(), **more) -> dict:
    """An answer to list_object_versions. `more` adds IsTruncated, NextKeyMarker and NextVersionIdMarker."""
    answer = {"Name": bucket, "Prefix": key, "Versions": list(versions), "DeleteMarkers": list(markers), "IsTruncated": False}
    answer.update(more)
    return answer


def stored(body: bytes, version_id: str, minute: int = 0) -> dict:
    """An answer to get_object."""
    return {"Body": StreamingBody(io.BytesIO(body), len(body)), "ContentLength": len(body), "VersionId": version_id,
            "ETag": etag(body), "LastModified": at(minute)}


class FakeBucket:
    """A small versioned bucket in memory that answers like boto3's S3 client for the calls this package makes.

    Use it where a test follows a whole story (upload, turn off, roll back) and the next call depends on what
    the last one did; a Stubber needs every answer queued by hand. `calls` lists the method names in order, so a
    test can see that nothing was deleted. Each write is one minute later than the one before.
    """

    def __init__(self, bucket: str):
        self.bucket = bucket
        self.history: dict[str, list[dict]] = {}          # key -> entries, oldest first
        self.clock = 0
        self.calls: list[str] = []

    # -- helpers --
    def _add(self, key: str, body: bytes | None, headers: dict) -> str:
        self.clock += 1
        entry = {"version_id": f"ver{self.clock}", "body": body, "headers": headers,
                 "time": datetime(2026, 11, 3, 10, 0, tzinfo=timezone.utc) + timedelta(minutes=self.clock)}
        self.history.setdefault(key, []).append(entry)
        return entry["version_id"]

    def _pick(self, key: str, version_id: str | None) -> dict | None:
        entries = self.history.get(key, [])
        if version_id is None:
            return entries[-1] if entries else None
        return next((e for e in entries if e["version_id"] == version_id), None)

    @staticmethod
    def _error(code: str, status: int, operation: str) -> ClientError:
        return ClientError({"Error": {"Code": code, "Message": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, operation)

    def live_body(self, key: str) -> bytes | None:
        entry = self._pick(key, None)
        return None if entry is None else entry["body"]

    # -- the calls --
    def put_object(self, Bucket, Key, Body, ContentType=None, CacheControl=None, IfNoneMatch=None, **_):
        self.calls.append("put_object")
        live = self._pick(Key, None)
        if IfNoneMatch == "*" and live is not None and live["body"] is not None:     # S3's conditional write (#40)
            raise self._error("PreconditionFailed", 412, "PutObject")
        return {"VersionId": self._add(Key, Body, {"ContentType": ContentType, "CacheControl": CacheControl}), "ETag": etag(Body)}

    def copy_object(self, Bucket, Key, CopySource, MetadataDirective=None, ContentType=None, CacheControl=None, **_):
        self.calls.append("copy_object")
        source = self._pick(CopySource["Key"], CopySource.get("VersionId"))
        if source is None or source["body"] is None:
            raise self._error("NoSuchVersion", 404, "CopyObject")
        return {"VersionId": self._add(Key, source["body"], {"ContentType": ContentType, "CacheControl": CacheControl}),
                "CopyObjectResult": {"ETag": etag(source["body"])}}

    def delete_object(self, Bucket, Key, **_):
        self.calls.append("delete_object")
        return {"VersionId": self._add(Key, None, {}), "DeleteMarker": True}

    def head_object(self, Bucket, Key, **_):
        self.calls.append("head_object")
        entry = self._pick(Key, None)
        if entry is None or entry["body"] is None:
            raise self._error("404", 404, "HeadObject")
        return {"ETag": etag(entry["body"]), **entry["headers"]}

    def get_object(self, Bucket, Key, VersionId=None, **_):
        self.calls.append("get_object")
        entry = self._pick(Key, VersionId)
        if entry is None:
            raise self._error("NoSuchVersion" if VersionId else "NoSuchKey", 404, "GetObject")
        if entry["body"] is None:
            raise self._error("NoSuchKey", 404, "GetObject")
        return {"Body": StreamingBody(io.BytesIO(entry["body"]), len(entry["body"])), "VersionId": entry["version_id"],
                "ETag": etag(entry["body"]), "LastModified": entry["time"]}

    def list_object_versions(self, Bucket, Prefix="", **_):
        self.calls.append("list_object_versions")
        versions, markers = [], []
        for key, entries in self.history.items():
            if not key.startswith(Prefix):
                continue
            for index, e in enumerate(entries):
                latest = index == len(entries) - 1
                if e["body"] is None:
                    markers.append({"Key": key, "VersionId": e["version_id"], "IsLatest": latest, "LastModified": e["time"]})
                else:
                    versions.append({"Key": key, "VersionId": e["version_id"], "IsLatest": latest, "LastModified": e["time"],
                                     "ETag": etag(e["body"]), "Size": len(e["body"])})
        return {"Name": Bucket, "Prefix": Prefix, "Versions": versions, "DeleteMarkers": markers, "IsTruncated": False}
