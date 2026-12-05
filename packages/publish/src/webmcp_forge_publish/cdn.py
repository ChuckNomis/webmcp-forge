"""The CDN's S3 bucket: where a published manifest goes live, and the one place that talks to it.

The loader reads `manifests/<site_id>.json` from CloudFront, which reads it from this bucket. Putting a
file there makes it live at once (CloudFront keeps no copy of manifests). The bucket keeps older copies as
versions (Terraform: `aws_s3_bucket_versioning.cdn` and a lifecycle rule on the `manifests/` prefix), so
the last `VERSIONS_KEPT` of a manifest can be found again.

Every function takes the S3 client as an argument, so a test passes a fake and no code here ever
decides to reach AWS by itself. `make_client` is the only place that builds a real client.

Four groups of functions: `upload_manifest` (look at the live copy, then put a file), the rollback ones
(`list_versions`, `read_object`, `copy_version`: older copies are put back, never deleted),
`put_manifest` (a plain put, used by the "off" switch, which has already read the live copy) and the
loader ones (`loader_version`, `integrity`, `fill_stub`, `upload_loader`, #40 and #570: versioned loader files that never change).
"""
from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from botocore.exceptions import (BotoCoreError, ClientError, CredentialRetrievalError, NoCredentialsError, PartialCredentialsError,
                                 ProfileNotFound, SSOError, TokenRetrievalError)

from webmcp_forge_publish.check import SITE_ID_RE

MANIFEST_PREFIX = "manifests/"                      # the Terraform lifecycle rule trims this prefix; a test keeps them equal
VERSIONS_KEPT = 10                                  # the default of `manifest_versions_to_keep` in terraform/variables.tf
# Browsers may keep a copy but must ask the CDN before using it, so a new manifest (or the "off" switch) reaches
# the next page load. CloudFront itself caches nothing under /manifests/* (CachingDisabled).
CACHE_CONTROL = "no-cache"
CONTENT_TYPE = "application/json; charset=utf-8"    # the same as `webmcp-forge-publish serve` sends
DEFAULT_REGION = "eu-north-1"                       # where the POC bucket is
MAX_MANIFEST_BYTES = 2_000_000                      # a real manifest is tens of KB; anything this big is not one, so it is not read
_MAX_LIST_PAGES = 10                                # 1,000 entries a page; the bucket keeps about 10 per manifest

BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")      # S3's rule for a bucket name
_MISSING = ("404", "NoSuchKey", "NotFound")
_SIGN_IN = ("ExpiredToken", "ExpiredTokenException", "RequestExpired", "InvalidAccessKeyId", "InvalidClientTokenId")
_SIGN_IN_ERRORS = (NoCredentialsError, PartialCredentialsError, CredentialRetrievalError, TokenRetrievalError, SSOError)
SIGN_IN_HINT = "Sign in first (for example `aws login --profile personal`), then pass --profile personal or set AWS_PROFILE."


class CdnError(Exception):
    """An S3 call failed or could not be made. The text is one readable sentence for the terminal."""


@dataclass(frozen=True)
class Uploaded:
    key: str
    version_id: str | None      # None: the object was not put, or the bucket gave no version id (it is not versioned)
    already_live: bool          # the same file with the same headers was there, so nothing was put
    looked: bool = True         # False: S3 would not show what is live (no permission, an error), so "already live" was not checked


@dataclass(frozen=True)
class Version:
    """One entry in the history of `manifests/<site_id>.json`: a file that was live once, or a delete marker."""
    version_id: str
    last_modified: datetime | None
    size: int | None
    etag: str                   # the md5 of a single-part upload, without the quotes
    is_latest: bool             # True for the live one
    is_delete_marker: bool      # the manifest was deleted at this point: there is no file to read


@dataclass(frozen=True)
class Stored:
    """A file read from the bucket."""
    body: bytes
    version_id: str | None
    last_modified: datetime | None
    etag: str


def manifest_key(site_id: str) -> str:
    """`manifests/<site_id>.json`. The id becomes part of a key and a URL, so it must pass the same rule as everywhere."""
    if not isinstance(site_id, str) or not SITE_ID_RE.fullmatch(site_id):
        raise ValueError(f"site id {site_id!r} is not safe: use 1 to 63 lower-case letters, digits and dashes, starting with a letter or digit")
    return f"{MANIFEST_PREFIX}{site_id}.json"


def check_bucket_name(name: str) -> str:
    if not isinstance(name, str) or not BUCKET_RE.fullmatch(name):
        raise ValueError(f"{name!r} is not a bucket name: give the name only (3 to 63 lower-case letters, digits, dots and dashes), "
                         "not an s3:// address. `terraform output -raw bucket` prints it")
    return name


def cdn_base(text: str) -> str:
    """`https://host` from what a person typed. A bare host is fine (`terraform output -raw cdn_domain` prints one)."""
    raw = (text or "").strip()
    bad = ValueError(f"the CDN address {text!r} must be an https host such as https://d111.cloudfront.net "
                     "(`terraform output -raw cdn_domain` prints it)")
    if not raw:
        raise bad
    try:
        parts = urlsplit(raw if "://" in raw else f"https://{raw}")
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or parts.path.strip("/"):
            raise bad
    except ValueError:
        raise bad from None
    return f"https://{parts.netloc}"


def live_url(cdn_url: str, site_id: str) -> str:
    """Where the loader finds the manifest."""
    return f"{cdn_base(cdn_url)}/{manifest_key(site_id)}"


def make_client(profile: str | None = None, region: str = DEFAULT_REGION) -> Any:
    """A real S3 client. Making it calls nothing; the first request does. The only place that builds one."""
    import boto3                                     # late: the other commands should not pay for the import

    try:
        return boto3.Session(profile_name=profile, region_name=region).client("s3")
    except ProfileNotFound as exc:
        raise ValueError(f"AWS profile not found ({exc}). Check the name with `aws configure list-profiles`") from None
    except (BotoCoreError, ValueError) as exc:           # for example an invalid --region (botocore raises both kinds)
        raise ValueError(f"cannot set up the S3 client ({exc})") from None


def _explain(action: str, target: str, exc: Exception) -> CdnError:
    """One sentence for a failed call, with the way out when the cause is a missing or expired sign-in."""
    if isinstance(exc, NoCredentialsError):
        return CdnError(f"could not {action} {target}: no AWS credentials found. {SIGN_IN_HINT}")
    if isinstance(exc, _SIGN_IN_ERRORS):                # an expired or half-set sign-in (SSO, `aws login`, a missing key half)
        return CdnError(f"could not {action} {target}: {str(exc).rstrip('.')}. {SIGN_IN_HINT}")
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        code = str(error.get("Code", "unknown"))
        hint = f" {SIGN_IN_HINT}" if code in _SIGN_IN else ""
        return CdnError(f"could not {action} {target}: {code}: {str(error.get('Message', exc)).rstrip('.')}.{hint}")
    return CdnError(f"could not {action} {target}: {exc}")


def _live_copy(client: Any, bucket: str, key: str) -> tuple[dict[str, Any] | None, bool]:
    """`(what S3 says about the object that is there now, whether we could look)`.

    `(None, True)`: S3 says there is none. `(None, False)`: S3 would not say (no permission, a 400 for an expired
    token, a 5xx). Looking is only a help (to skip a useless upload), so a refusal is not a reason to stop: the put
    that follows is the real call, and if the sign-in or the permission is wrong it fails there with its own reason.
    A HEAD answer has no body, so S3 gives only the bare status here ("400", "403"), which is why the put explains better.
    """
    try:
        return client.head_object(Bucket=bucket, Key=key), True
    except ClientError as exc:
        return None, str(exc.response.get("Error", {}).get("Code")) in _MISSING
    except BotoCoreError as exc:                         # no credentials, no network: the put would fail the same way
        raise _explain("check", f"s3://{bucket}/{key}", exc) from None


def _is_this_file(live: dict[str, Any], body: bytes, content_type: str = CONTENT_TYPE, cache_control: str = CACHE_CONTROL) -> bool:
    """The same bytes (a single-part upload's ETag is their md5; anything else just fails the test) and the same headers."""
    etag = str(live.get("ETag", "")).strip('"')
    return (etag == hashlib.md5(body, usedforsecurity=False).hexdigest()
            and live.get("CacheControl") == cache_control and live.get("ContentType") == content_type)


def is_live(client: Any, bucket: str, site_id: str, body: bytes) -> bool:
    """True only when the live file has exactly these bytes and the manifest headers. Any doubt (no permission, an error) is False."""
    try:
        live, _ = _live_copy(client, bucket, manifest_key(site_id))
    except CdnError:
        return False
    return live is not None and _is_this_file(live, body)


def upload_manifest(client: Any, bucket: str, site_id: str, body: bytes) -> Uploaded:
    """Put `body` at `manifests/<site_id>.json` with the manifest headers, unless that exact file is already live.

    Skipping the same file matters: the bucket keeps only the last few versions, and uploading the same
    file ten times would push every older version out. A file with the same bytes but wrong headers is
    put again, to fix the headers.
    """
    key = manifest_key(site_id)
    live, looked = _live_copy(client, bucket, key)
    if live is not None and _is_this_file(live, body):
        return Uploaded(key, None, True, True)
    return Uploaded(key, put_manifest(client, bucket, site_id, body), False, looked)


def put_manifest(client: Any, bucket: str, site_id: str, body: bytes) -> str | None:
    """Put `body` at `manifests/<site_id>.json` with the manifest headers, with no look at the live copy first.

    Returns the new version's id, or None when the bucket gave none (it is not versioned). The previous live
    file stays as an older version.
    """
    key = manifest_key(site_id)
    try:
        answer = client.put_object(Bucket=bucket, Key=key, Body=body, ContentType=CONTENT_TYPE, CacheControl=CACHE_CONTROL)
    except (ClientError, BotoCoreError) as exc:
        raise _explain("upload to", f"s3://{bucket}/{key}", exc) from None
    return _version_id(answer)


def _version_id(answer: dict[str, Any]) -> str | None:
    version = answer.get("VersionId")
    return None if version in (None, "null") else version


def list_versions(client: Any, bucket: str, site_id: str) -> list[Version]:
    """Every version and delete marker of this one manifest, newest first, so the live one is `[0]`.

    S3 lists by key prefix, so a neighbour such as `<key>.bak` is filtered out. A bucket with no versioning
    lists the one file with the version id "null".
    """
    key = manifest_key(site_id)
    params: dict[str, Any] = {"Bucket": bucket, "Prefix": key}
    found: list[Version] = []
    for _ in range(_MAX_LIST_PAGES):
        try:
            page = client.list_object_versions(**params)
        except (ClientError, BotoCoreError) as exc:
            raise _explain("list the versions of", f"s3://{bucket}/{key}", exc) from None
        for marker, entries in ((False, page.get("Versions", [])), (True, page.get("DeleteMarkers", []))):
            found += [Version(str(item["VersionId"]), item.get("LastModified"), item.get("Size"), str(item.get("ETag", "")).strip('"'),
                              bool(item.get("IsLatest")), marker)
                      for item in entries if item.get("Key") == key]
        if not page.get("IsTruncated"):
            break
        params["KeyMarker"], params["VersionIdMarker"] = page.get("NextKeyMarker"), page.get("NextVersionIdMarker")
    else:                                                    # still more pages after the last one we are willing to read: the live entry might be missing
        raise CdnError(f"s3://{bucket}/{key} has more than {_MAX_LIST_PAGES} pages of versions, which is far more than the bucket should keep "
                       f"(about {VERSIONS_KEPT}), so the history was not read. Check the lifecycle rule in infrastructure/terraform/")
    # S3 times have whole-second precision. Within the files, S3 lists newest first and this sort is stable, so two files
    # made in the same second keep S3's order. A file and a delete marker made in the same second cannot be ordered from
    # the answer (they come in two lists); that needs a delete and an upload within one second, so it is not handled.
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(found, key=lambda v: (v.is_latest, v.last_modified or oldest), reverse=True)


def read_object(client: Any, bucket: str, site_id: str, version_id: str | None = None) -> Stored | None:
    """The live file, or the older version `version_id`. None when S3 says nothing is live (no file, or a delete marker on top).

    A named version that S3 cannot find is an error (the listing said it was there). A file bigger than
    `MAX_MANIFEST_BYTES` is refused without being read whole.
    """
    key = manifest_key(site_id)
    target = f"s3://{bucket}/{key}" + (f" (version {version_id})" if version_id else "")
    params = {"Bucket": bucket, "Key": key, **({"VersionId": version_id} if version_id else {})}
    try:
        answer = client.get_object(**params)
        stream = answer["Body"]
        try:
            body = stream.read(MAX_MANIFEST_BYTES + 1)
        finally:
            stream.close()                                   # also when the file is too big and only part of it was read: give the connection back
    except ClientError as exc:
        if version_id is None and str(exc.response.get("Error", {}).get("Code")) in _MISSING:
            return None
        raise _explain("read", target, exc) from None
    except BotoCoreError as exc:
        raise _explain("read", target, exc) from None
    if len(body) > MAX_MANIFEST_BYTES:
        raise CdnError(f"{target} is too big to be a manifest (over {MAX_MANIFEST_BYTES:,} bytes), so it was not read")
    return Stored(body, answer.get("VersionId"), answer.get("LastModified"), str(answer.get("ETag", "")).strip('"'))


def copy_version(client: Any, bucket: str, site_id: str, version_id: str) -> str | None:
    """Make the older version `version_id` the live file again, as a new version on top. Nothing is deleted.

    The copy gets the manifest headers (so a version that was put by hand without them is fixed on the way).
    Returns the new live version's id, or None when the bucket gave none (it is not versioned).
    """
    key = manifest_key(site_id)
    try:
        answer = client.copy_object(Bucket=bucket, Key=key, CopySource={"Bucket": bucket, "Key": key, "VersionId": version_id},
                                    MetadataDirective="REPLACE", ContentType=CONTENT_TYPE, CacheControl=CACHE_CONTROL)
    except (ClientError, BotoCoreError) as exc:
        raise _explain("put back a version of", f"s3://{bucket}/{key}", exc) from None
    return _version_id(answer)


# --- the loader (#40, #570) -----------------------------------------------------------------------------------------
# A site's script tag can name a versioned file with its hash (`integrity`): the browser then runs only that exact
# file, so the file under a version must never change. Two files go up: the full loader, and the small first file
# (#570) that loads the full loader only in a browser with WebMCP. The small file gets the full loader's versioned name
# and hash written into it, so the whole chain is checked. The newest copy of each also stays at `loader/<name>.js`
# for a tag with no version (no hash is possible there), cached 5 minutes as before.

LOADER_PREFIX = "loader/"
LOADER_NAME = "webmcp-forge-loader"                          # the full loader
STUB_NAME = "webmcp-forge"                                   # the small first file (#570)
LOADER_CONTENT_TYPE = "text/javascript; charset=utf-8"     # the same as `webmcp-forge-publish serve` sends; CloudFront compresses it
LOADER_PINNED_CACHE = "public, max-age=31536000, immutable"
LOADER_LATEST_CACHE = "public, max-age=300"
_LOADER_VERSION_RE = re.compile(r'^\s*const LOADER_VERSION = "([^"]*)";', re.M)
_SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_STUB_FILE_LINE = 'const LOADER_FILE = "webmcp-forge-loader.js";'       # in the repo: the newest file of the same folder
_STUB_HASH_LINE = 'const LOADER_INTEGRITY = "";'                   # in the repo: no hash (a local try-out)


class VersionTaken(Exception):
    """A versioned loader file with other content is already on the CDN: the version must be raised."""


@dataclass(frozen=True)
class LoaderUpload:
    pinned_key: str
    pinned_put: bool            # False: this exact file was already there
    latest_key: str
    latest_put: bool            # False: the newest-file key already held this exact file with its headers


def loader_version(text: str) -> str:
    """The one `const LOADER_VERSION = "X.Y.Z";` of the loader file. Anything else is a ValueError."""
    found = _LOADER_VERSION_RE.findall(text)
    if len(found) != 1:
        raise ValueError(f"the loader must have exactly one line `const LOADER_VERSION = \"X.Y.Z\";` (found {len(found)})")
    if not _SEMVER_RE.match(found[0]):
        raise ValueError(f"LOADER_VERSION {found[0]!r} is not a version like 1.2.3")
    return found[0]


def pinned_loader_key(version: str, name: str = LOADER_NAME) -> str:
    return f"{LOADER_PREFIX}{name}.v{version}.js"


def latest_loader_key(name: str = LOADER_NAME) -> str:
    return f"{LOADER_PREFIX}{name}.js"


LOADER_LATEST_KEY = latest_loader_key()


def integrity(body: bytes) -> str:
    """The value of a script tag's `integrity` attribute for these exact bytes (SHA-384, as most sites use)."""
    return "sha384-" + base64.b64encode(hashlib.sha384(body).digest()).decode("ascii")


def fill_stub(text: str, version: str, loader_integrity: str) -> bytes:
    """The small first file as it goes up: the full loader's versioned file name and its hash written in (#570)."""
    for line in (_STUB_FILE_LINE, _STUB_HASH_LINE):
        if text.count(line) != 1:
            raise ValueError(f"the small first file must have exactly one line `{line}` (found {text.count(line)})")
    file_name = pinned_loader_key(version).removeprefix(LOADER_PREFIX)
    text = text.replace(_STUB_FILE_LINE, f'const LOADER_FILE = "{file_name}";')
    return text.replace(_STUB_HASH_LINE, f'const LOADER_INTEGRITY = "{loader_integrity}";').encode("utf-8")


def _put_pinned(client: Any, bucket: str, key: str, body: bytes) -> bool:
    """Put `body` at the versioned `key` only if that key is empty (S3's conditional write, so two runs cannot race).
    True: it was put. False: this exact file was already there. Other content there is VersionTaken."""
    target = f"s3://{bucket}/{key}"
    try:
        client.put_object(Bucket=bucket, Key=key, Body=body, ContentType=LOADER_CONTENT_TYPE,
                          CacheControl=LOADER_PINNED_CACHE, IfNoneMatch="*")
        return True
    except ClientError as exc:
        if str(exc.response.get("Error", {}).get("Code")) != "PreconditionFailed":
            raise _explain("upload to", target, exc) from None
    except BotoCoreError as exc:
        raise _explain("upload to", target, exc) from None
    live, looked = _live_copy(client, bucket, key)
    if live is None:
        reason = "S3 would not show it" if not looked else "it was gone when looked at"
        raise CdnError(f"{target} is already there, but this command cannot check that it is this file ({reason})")
    if not _is_this_file(live, body, LOADER_CONTENT_TYPE, LOADER_PINNED_CACHE):
        raise VersionTaken(f"{target} already holds other content (or other headers), and a versioned loader file "
                           "never changes (a pinned script tag holds its hash)")
    return False


def _put_latest(client: Any, bucket: str, key: str, body: bytes) -> bool:
    """Put `body` at the newest-file `key`, unless that exact file with its headers is already there."""
    live, _ = _live_copy(client, bucket, key)
    if live is not None and _is_this_file(live, body, LOADER_CONTENT_TYPE, LOADER_LATEST_CACHE):
        return False
    try:
        client.put_object(Bucket=bucket, Key=key, Body=body, ContentType=LOADER_CONTENT_TYPE, CacheControl=LOADER_LATEST_CACHE)
    except (ClientError, BotoCoreError) as exc:
        raise _explain("upload to", f"s3://{bucket}/{key}", exc) from None
    return True


def upload_loader(client: Any, bucket: str, files: list[tuple[str, bytes]], version: str) -> list[LoaderUpload]:
    """Put each `(name, body)` at its versioned key first (in order: the full loader before the small file that names
    it), then at its newest-file key. A version that is taken stops the run before any newest-file key is put."""
    pinned = [(name, body, _put_pinned(client, bucket, pinned_loader_key(version, name), body)) for name, body in files]
    return [LoaderUpload(pinned_loader_key(version, name), put, latest_loader_key(name),
                         _put_latest(client, bucket, latest_loader_key(name), body)) for name, body, put in pinned]
