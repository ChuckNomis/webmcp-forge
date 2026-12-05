"""Signing a manifest (#41): what goes live on the CDN carries a signature that the loader checks.

A short story. Someone gets write access to the CDN bucket and changes `manifests/golden-fork.json`: every visitor of
that site now gets their tools. With signing, the loader registers nothing for a manifest whose signature does not
check against a public key built into the loader, and only the KMS key can make one. The private key never leaves
AWS KMS.

The signature: ECDSA P-256 with SHA-256 over the exact bytes of the manifest file, in the raw form the browser's
WebCrypto checks (r and s, 32 bytes each), base64url. It goes next to the manifest as `manifests/<site_id>.json.sig`:

    {"alg": "ES256", "kid": "3f2a...", "sig": "MEUCIQ..."}

`kid` is the first 16 hex characters of the sha256 of the public key (DER, SubjectPublicKeyInfo), so it is the same
wherever it is computed and says nothing about the AWS account. KMS is asked to sign the sha256 of the file
(`MessageType` DIGEST), because it signs at most 4,096 bytes of raw message and a manifest is bigger; it answers in
DER, which `der_to_raw` turns into r and s. Every function takes the KMS client as an argument, so a test passes a
fake; `make_kms_client` is the only place that builds a real one.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError, ProfileNotFound

from webmcp_forge_publish import cdn

ALG = "ES256"
SIG_SUFFIX = ".sig"
KMS_ALGORITHM = "ECDSA_SHA_256"
KEY_SPEC = "ECC_NIST_P256"
SIZE = 32                                           # bytes of r and of s on P-256


class SignError(cdn.CdnError):
    """KMS could not sign, or the key is not one that can sign a manifest. One readable sentence."""


def signature_key(site_id: str) -> str:
    """`manifests/<site_id>.json.sig`: next to the manifest, under the same prefix (the same lifecycle rule keeps its versions)."""
    return cdn.manifest_key(site_id) + SIG_SUFFIX


def key_id(public_key_der: bytes) -> str:
    """The id the loader knows the key by: the first 16 hex characters of the sha256 of its DER public key."""
    return hashlib.sha256(public_key_der).hexdigest()[:16]


_B64URL = re.compile(r"[A-Za-z0-9_-]+")


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _der_length(der: bytes, at: int) -> tuple[int, int]:
    first = der[at]
    if first < 0x80:
        return first, at + 1
    count = first & 0x7F
    if count == 0 or count > 2:
        raise ValueError("a DER length this long is not an ECDSA signature")
    return int.from_bytes(der[at + 1:at + 1 + count], "big"), at + 1 + count


def der_to_raw(der: bytes, size: int = SIZE) -> bytes:
    """An ECDSA signature as KMS gives it (DER: SEQUENCE { INTEGER r, INTEGER s }) as WebCrypto checks it (r then s, `size` bytes each)."""
    try:
        if der[0] != 0x30:
            raise ValueError("not a DER sequence")
        length, at = _der_length(der, 1)
        if at + length != len(der):
            raise ValueError("the sequence is not the whole signature")
        parts = []
        for _ in range(2):
            if der[at] != 0x02:
                raise ValueError("not a DER integer")
            n, at = _der_length(der, at + 1)
            value = der[at:at + n].lstrip(b"\x00")      # DER adds a zero byte before a number whose top bit is set
            if not value or len(value) > size or n > size + 1:
                raise ValueError("a number of the wrong size for this curve")
            parts.append(value.rjust(size, b"\x00"))
            at += n
        if at != len(der):
            raise ValueError("bytes after the two numbers")
    except IndexError:
        raise ValueError("the DER signature is cut short") from None
    return parts[0] + parts[1]


def raw_to_der(raw: bytes) -> bytes:
    """r and s back into DER, the form KMS checks (the reverse of `der_to_raw`)."""
    def integer(part: bytes) -> bytes:
        part = part.lstrip(b"\x00") or b"\x00"
        if part[0] & 0x80:
            part = b"\x00" + part
        return b"\x02" + bytes([len(part)]) + part
    body = integer(raw[:len(raw) // 2]) + integer(raw[len(raw) // 2:])
    return b"\x30" + bytes([len(body)]) + body


MAX_SIGNATURE_BYTES = 4096                          # a .sig is about 150 bytes; anything this big is not one


def read_signature(client: Any, bucket: str, site_id: str, version_id: str | None = None) -> bytes | None:
    """The live `.sig` (or the older version `version_id`); None when there is none."""
    key = signature_key(site_id)
    params = {"Bucket": bucket, "Key": key, **({"VersionId": version_id} if version_id else {})}
    try:
        answer = client.get_object(**params)
        stream = answer["Body"]
        try:
            data = stream.read(MAX_SIGNATURE_BYTES + 1)
        finally:
            stream.close()
    except ClientError as exc:
        if str(exc.response.get("Error", {}).get("Code")) in ("404", "NoSuchKey", "NotFound", "NoSuchVersion"):
            return None
        raise cdn._explain("read", f"s3://{bucket}/{key}", exc) from None
    except BotoCoreError as exc:
        raise cdn._explain("read", f"s3://{bucket}/{key}", exc) from None
    return None if len(data) > MAX_SIGNATURE_BYTES else data


def signature_versions(client: Any, bucket: str, site_id: str) -> list[str]:
    """The version ids of the `.sig`, newest first (the bucket keeps about the last ten)."""
    key = signature_key(site_id)
    params: dict[str, Any] = {"Bucket": bucket, "Prefix": key}
    found: list[dict[str, Any]] = []
    for _ in range(cdn._MAX_LIST_PAGES):           # every page, as cdn.list_versions reads them (#41 review)
        try:
            page = client.list_object_versions(**params)
        except (ClientError, BotoCoreError) as exc:
            raise cdn._explain("list the versions of", f"s3://{bucket}/{key}", exc) from None
        found += [item for item in page.get("Versions", []) if item.get("Key") == key]
        if not page.get("IsTruncated"):
            break
        params["KeyMarker"], params["VersionIdMarker"] = page.get("NextKeyMarker"), page.get("NextVersionIdMarker")
    else:
        raise cdn.CdnError(f"s3://{bucket}/{key} has more than {cdn._MAX_LIST_PAGES} pages of versions, which is far more than "
                           f"the bucket should keep (about {cdn.VERSIONS_KEPT}), so its history was not read. Check the lifecycle "
                           "rule in infrastructure/terraform/")
    found.sort(key=lambda item: (bool(item.get("IsLatest")), str(item.get("LastModified") or "")), reverse=True)
    return [str(item["VersionId"]) for item in found]


def make_kms_client(profile: str | None = None, region: str = cdn.DEFAULT_REGION) -> Any:
    """A real KMS client. Making it calls nothing; the first request does. The only place that builds one."""
    import boto3                                     # late, like the S3 client

    try:
        return boto3.Session(profile_name=profile, region_name=region).client("kms")
    except ProfileNotFound as exc:
        raise ValueError(f"AWS profile not found ({exc}). Check the name with `aws configure list-profiles`") from None
    except (BotoCoreError, ValueError) as exc:
        raise ValueError(f"cannot set up the KMS client ({exc})") from None


@dataclass
class Signer:
    """Signs manifests with one KMS key (an alias such as `alias/my-forge-manifest-signing`, a key id or an ARN)."""
    client: Any
    key: str
    _public: bytes | None = field(default=None, repr=False)

    def public_key(self) -> bytes:
        """The key's DER public key, after checking that it is a P-256 signing key. Asked once, before anything is changed."""
        if self._public is None:
            try:
                answer = self.client.get_public_key(KeyId=self.key)
            except (ClientError, BotoCoreError) as exc:
                raise SignError(str(cdn._explain("read the public key of", f"KMS key {self.key}", exc))) from None
            spec = answer.get("KeySpec") or answer.get("CustomerMasterKeySpec")
            if spec != KEY_SPEC or answer.get("KeyUsage") != "SIGN_VERIFY" or KMS_ALGORITHM not in (answer.get("SigningAlgorithms") or []):
                raise SignError(f"KMS key {self.key} cannot sign manifests: it must be a {KEY_SPEC} key for SIGN_VERIFY with {KMS_ALGORITHM} "
                                f"(it is {spec}, {answer.get('KeyUsage')}). The Terraform key is aws_kms_key.manifest_signing")
            if not answer.get("PublicKey"):
                raise SignError(f"KMS key {self.key} gave no public key")
            self._public = bytes(answer["PublicKey"])
        return self._public

    @property
    def kid(self) -> str:
        return key_id(self.public_key())

    def sign(self, body: bytes) -> bytes:
        """The raw signature (r and s) of `body`."""
        try:
            answer = self.client.sign(KeyId=self.key, Message=hashlib.sha256(body).digest(), MessageType="DIGEST",
                                      SigningAlgorithm=KMS_ALGORITHM)
        except (ClientError, BotoCoreError) as exc:
            raise SignError(str(cdn._explain("sign with", f"KMS key {self.key}", exc))) from None
        try:
            return der_to_raw(bytes(answer["Signature"]))
        except (KeyError, ValueError) as exc:
            raise SignError(f"KMS key {self.key} gave a signature this command cannot read ({exc})") from None

    def signature_file(self, body: bytes) -> bytes:
        """The `.sig` file for `body`."""
        return signature_document(self.kid, self.sign(body))

    def checks(self, body: bytes, document: bytes | None) -> bool:
        """Is `document` a good signature of `body` by this key? KMS answers (kms:Verify), so no cryptography runs here."""
        try:
            doc = json.loads(document or b"")
            # Only the alphabet `b64url` writes: Python's decoder skips other characters, the browser's atob refuses
            # them, so a damaged `.sig` that the loader rejects must not count as good here (#41 review)
            if not isinstance(doc["sig"], str) or not _B64URL.fullmatch(doc["sig"]):
                return False
            raw = base64.urlsafe_b64decode(doc["sig"] + "=" * (-len(doc["sig"]) % 4))
            if doc.get("alg") != ALG or doc.get("kid") != self.kid or len(raw) != 2 * SIZE:
                return False
        except (ValueError, KeyError, TypeError, AttributeError, binascii.Error):
            return False
        try:
            answer = self.client.verify(KeyId=self.key, Message=hashlib.sha256(body).digest(), MessageType="DIGEST",
                                        Signature=raw_to_der(raw), SigningAlgorithm=KMS_ALGORITHM)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) == "KMSInvalidSignatureException":
                return False
            raise SignError(str(cdn._explain("check a signature with", f"KMS key {self.key}", exc))) from None
        except BotoCoreError as exc:
            raise SignError(str(cdn._explain("check a signature with", f"KMS key {self.key}", exc))) from None
        return bool(answer.get("SignatureValid"))


def signature_document(kid: str, raw_signature: bytes) -> bytes:
    return (json.dumps({"alg": ALG, "kid": kid, "sig": b64url(raw_signature)}) + "\n").encode("utf-8")


def put_signature(client: Any, bucket: str, site_id: str, document: bytes) -> str | None:
    """Put the `.sig` file next to the manifest, with the manifest headers (no-cache: it changes with the manifest)."""
    key = signature_key(site_id)
    try:
        answer = client.put_object(Bucket=bucket, Key=key, Body=document, ContentType=cdn.CONTENT_TYPE, CacheControl=cdn.CACHE_CONTROL)
    except (ClientError, BotoCoreError) as exc:
        raise cdn._explain("upload to", f"s3://{bucket}/{key}", exc) from None
    version = answer.get("VersionId")
    return None if version in (None, "null") else version


def loader_entry(public_key_der: bytes) -> str:
    """The line to add to `MANIFEST_KEYS` in webmcp-forge-loader.js: the key id and the DER public key in base64."""
    return f'"{key_id(public_key_der)}": "{base64.b64encode(public_key_der).decode("ascii")}",'
