"""Signing manifests (#41): `upload`, `rollback` and `off` sign what goes live with a KMS key (a fake here, never AWS).

Short story: someone who can write to the CDN bucket changes a manifest. The loader registers nothing for a manifest
whose signature does not check, and only the KMS key makes one. These tests check the signature the way the loader
does: over the exact bytes that went live.
"""
import json

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from kms_fakes import FakeKms, checks
from s3_fakes import KEY, SITE, FakeBucket, example_manifest, manifest_bytes

from webmcp_forge_publish import cdn, sign
from webmcp_forge_publish.cli import NOT_SIGNED, main

BUCKET = "webmcp-forge-test-cdn-123456789012"
CDN_URL = "https://d111.cloudfront.net"
SIG = KEY + ".sig"
KEY_ALIAS = "alias/my-forge-manifest-signing"
HEADERS = {"ContentType": cdn.CONTENT_TYPE, "CacheControl": cdn.CACHE_CONTROL}


class NoAws:
    def __getattr__(self, name):
        raise AssertionError(f"AWS was called ({name}) but this case must stop before that")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("WEBMCP_FORGE_CDN_BUCKET", "WEBMCP_FORGE_CDN_URL", "WEBMCP_FORGE_SIGN_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def folder(tmp_path):
    manifests = tmp_path / "manifest"
    manifests.mkdir()
    (manifests / f"{SITE}.json").write_bytes(manifest_bytes(example_manifest()))
    return manifests


def put_signed(s3, kms, body):
    """A manifest that went live signed, as `upload --sign-key` leaves it."""
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=body, **HEADERS)
    sign.put_signature(s3, BUCKET, SITE, sign.Signer(kms, KEY_ALIAS).signature_file(body))


def fewer_tools():
    newer = example_manifest()
    newer["tools"] = newer["tools"][:2]
    return manifest_bytes(newer)


def run(command, folder, *extra, s3, kms, key=KEY_ALIAS):
    argv = [command, SITE, "--manifest-dir", str(folder), "--bucket", BUCKET, "--cdn-url", CDN_URL]
    argv += ["--sign-key", key] if key else []
    return main([*argv, *extra], s3_client=s3, kms_client=kms)


# ---- the signature itself ----

def test_a_der_signature_becomes_r_and_s_of_32_bytes_each():
    private = ec.generate_private_key(ec.SECP256R1())
    for message in (b"a", b"another message", b"x" * 5000):
        der = private.sign(message, ec.ECDSA(hashes.SHA256()))
        raw = sign.der_to_raw(der)
        r, s = utils.decode_dss_signature(der)
        assert len(raw) == 64 and raw == r.to_bytes(32, "big") + s.to_bytes(32, "big")


def test_numbers_with_a_top_bit_or_leading_zero_bytes_keep_their_place():
    # DER adds a zero byte before a number whose top bit is set, and drops leading zero bytes
    for r, s in ((2**255 + 7, 1), (5, 2**256 - 2), (2**200, 2**248 + 3)):
        raw = sign.der_to_raw(utils.encode_dss_signature(r, s))
        assert raw == r.to_bytes(32, "big") + s.to_bytes(32, "big")


def test_r_and_s_go_back_into_der_for_kms():
    for r, s in ((2**255 + 7, 1), (5, 2**256 - 2), (2**200, 2**248 + 3)):
        raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        assert sign.raw_to_der(raw) == utils.encode_dss_signature(r, s) and sign.der_to_raw(sign.raw_to_der(raw)) == raw


@pytest.mark.parametrize("bad", [b"", b"\x31\x00", b"\x30\x06\x02\x01\x01\x02\x01", b"\x30\x03\x02\x01\x01",
                                 b"\x30\x08\x02\x01\x01\x02\x01\x01\x00\x00", utils.encode_dss_signature(2**300, 1)])
def test_a_signature_that_is_not_one_is_refused(bad):
    with pytest.raises(ValueError):
        sign.der_to_raw(bad)


def test_the_key_id_is_the_start_of_the_sha256_of_the_public_key_and_the_loader_line_names_it():
    kms = FakeKms()
    kid = sign.key_id(kms.public_der)
    assert len(kid) == 16 and all(c in "0123456789abcdef" for c in kid)
    assert sign.loader_entry(kms.public_der).startswith(f'"{kid}": "MFkw')     # a P-256 public key in DER starts so


def test_the_signature_sits_under_the_manifest_prefix_so_the_lifecycle_rule_keeps_its_versions_too():
    assert sign.signature_key(SITE) == SIG and SIG.startswith(cdn.MANIFEST_PREFIX)


# ---- upload, rollback and off ----

def test_upload_signs_the_exact_bytes_that_go_live(folder, capsys):
    s3, kms = FakeBucket(BUCKET), FakeKms()

    assert run("upload", folder, s3=s3, kms=kms) == 0

    body, document = s3.live_body(KEY), s3.live_body(SIG)
    assert checks(kms.public_der, body, document)
    doc = json.loads(document)
    assert doc["alg"] == "ES256" and doc["kid"] == sign.key_id(kms.public_der)
    assert s3.history[SIG][-1]["headers"] == HEADERS
    assert kms.calls == ["get_public_key", "sign"]
    assert f"Signed: s3://{BUCKET}/{SIG}" in capsys.readouterr().out


def test_a_changed_byte_does_not_check():
    s3, kms = FakeBucket(BUCKET), FakeKms()
    body = manifest_bytes(example_manifest())
    document = sign.Signer(kms, KEY_ALIAS).signature_file(body)

    assert checks(kms.public_der, body, document)
    assert not checks(kms.public_der, body.replace(b"search_rooms", b"search_roomz"), document)


def test_an_upload_of_a_file_that_is_already_live_puts_its_signature_again(folder, capsys):
    s3, kms = FakeBucket(BUCKET), FakeKms()
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(example_manifest()), **HEADERS)   # an earlier, unsigned upload

    assert run("upload", folder, s3=s3, kms=kms) == 0

    assert len(s3.history[KEY]) == 1                                     # the manifest was not put again
    assert checks(kms.public_der, s3.live_body(KEY), s3.live_body(SIG))
    assert "Its signature is put again." in capsys.readouterr().out


def test_rollback_signs_the_version_it_puts_back(folder):
    s3, kms = FakeBucket(BUCKET), FakeKms()
    old = manifest_bytes(example_manifest())
    put_signed(s3, kms, old)
    put_signed(s3, kms, fewer_tools())

    assert run("rollback", folder, s3=s3, kms=kms) == 0

    assert s3.live_body(KEY) == old
    assert checks(kms.public_der, old, s3.live_body(SIG))


def test_rollback_does_not_sign_a_version_the_key_never_signed(folder, capsys):
    # someone with bucket access but not the key put a file there; rolling back to it must not make it trusted
    s3, kms = FakeBucket(BUCKET), FakeKms()
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=fewer_tools(), **HEADERS)        # never signed
    put_signed(s3, kms, manifest_bytes(example_manifest()))
    before = {key: len(entries) for key, entries in s3.history.items()}
    kms.calls.clear()

    assert run("rollback", folder, s3=s3, kms=kms) == 3

    assert {key: len(entries) for key, entries in s3.history.items()} == before
    assert "sign" not in kms.calls
    assert "has no good signature from KMS key" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [(), ("--tool", "create_booking")])
def test_off_signs_the_manifest_it_puts_live(folder, extra):
    s3, kms = FakeBucket(BUCKET), FakeKms()
    put_signed(s3, kms, manifest_bytes(example_manifest()))

    assert run("off", folder, *extra, s3=s3, kms=kms) == 0

    assert json.loads(s3.live_body(KEY))["tools"] != example_manifest()["tools"]
    assert checks(kms.public_der, s3.live_body(KEY), s3.live_body(SIG))


@pytest.mark.parametrize("live", ["unsigned", "changed after signing"])
def test_off_does_not_sign_a_live_file_the_key_did_not_sign(folder, capsys, live):
    s3, kms = FakeBucket(BUCKET), FakeKms()
    if live == "unsigned":
        s3.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(example_manifest()), **HEADERS)
    else:
        put_signed(s3, kms, manifest_bytes(example_manifest()))
        s3.put_object(Bucket=BUCKET, Key=KEY, Body=fewer_tools(), **HEADERS)     # someone without the key changed it
    before = {key: len(entries) for key, entries in s3.history.items()}

    assert run("off", folder, s3=s3, kms=kms) == 3

    assert {key: len(entries) for key, entries in s3.history.items()} == before
    err = capsys.readouterr().err
    assert "has no good signature from KMS key" in err and 'with --sign-key ""' in err


class Keys:
    """A KMS with several keys, by KeyId (an old key and a new one, around a rotation)."""

    def __init__(self, **keys):
        self.keys = keys

    def __getattr__(self, name):
        return lambda KeyId, **kwargs: getattr(self.keys[KeyId], name)(KeyId=KeyId, **kwargs)


def test_after_a_key_rotation_the_old_keys_signatures_count_with_trusted_key(folder, capsys):
    s3, old, new = FakeBucket(BUCKET), FakeKms(), FakeKms()
    kms = Keys(**{"alias/old": old, "alias/new": new})
    first = manifest_bytes(example_manifest())
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=first, **HEADERS)
    sign.put_signature(s3, BUCKET, SITE, sign.Signer(kms, "alias/old").signature_file(first))     # signed before the rotation
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=fewer_tools(), **HEADERS)
    sign.put_signature(s3, BUCKET, SITE, sign.Signer(kms, "alias/new").signature_file(fewer_tools()))

    assert run("rollback", folder, s3=s3, kms=kms, key="alias/new") == 3                       # the new key alone does not know it
    assert "--trusted-key" in capsys.readouterr().err
    assert run("rollback", folder, "--trusted-key", "alias/old", s3=s3, kms=kms, key="alias/new") == 0

    assert s3.live_body(KEY) == first and checks(new.public_der, first, s3.live_body(SIG))


def test_an_already_live_file_whose_signature_checks_is_not_signed_again(folder, capsys):
    # every new .sig version pushes an older one out of the bucket, and rollback needs the older ones
    s3, kms = FakeBucket(BUCKET), FakeKms()
    put_signed(s3, kms, manifest_bytes(example_manifest()))

    assert run("upload", folder, s3=s3, kms=kms) == 0

    assert len(s3.history[SIG]) == 1
    assert "Its signature is live too" in capsys.readouterr().out


def test_off_accepts_a_live_file_whose_signature_is_an_older_sig_version(folder):
    # rollback --sign-key "" put an older signed version back unsigned: the live .sig is the newer file's
    s3, kms = FakeBucket(BUCKET), FakeKms()
    put_signed(s3, kms, manifest_bytes(example_manifest()))
    put_signed(s3, kms, fewer_tools())
    first = s3.history[KEY][0]["version_id"]
    s3.copy_object(Bucket=BUCKET, Key=KEY, CopySource={"Bucket": BUCKET, "Key": KEY, "VersionId": first}, **HEADERS)

    assert run("off", folder, s3=s3, kms=kms) == 0

    assert checks(kms.public_der, s3.live_body(KEY), s3.live_body(SIG))


def test_an_empty_sign_key_goes_up_unsigned_even_with_the_variable_set(folder, monkeypatch, capsys):
    monkeypatch.setenv("WEBMCP_FORGE_SIGN_KEY", KEY_ALIAS)
    s3 = FakeBucket(BUCKET)
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(example_manifest()), **HEADERS)     # unsigned live file

    assert run("off", folder, "--sign-key", "", s3=s3, kms=NoAws(), key=None) == 0

    assert json.loads(s3.live_body(KEY))["tools"] == [] and SIG not in s3.history
    assert NOT_SIGNED in capsys.readouterr().out


def test_the_key_can_come_from_the_environment(folder, monkeypatch):
    monkeypatch.setenv("WEBMCP_FORGE_SIGN_KEY", KEY_ALIAS)
    s3, kms = FakeBucket(BUCKET), FakeKms()

    assert run("upload", folder, s3=s3, kms=kms, key=None) == 0

    assert checks(kms.public_der, s3.live_body(KEY), s3.live_body(SIG))


def test_without_a_key_the_manifest_goes_up_unsigned_and_the_command_says_so(folder, capsys):
    s3 = FakeBucket(BUCKET)

    assert run("upload", folder, s3=s3, kms=NoAws(), key=None) == 0

    assert s3.live_body(KEY) is not None and SIG not in s3.history
    assert NOT_SIGNED in capsys.readouterr().out


@pytest.mark.parametrize("problem", [{"fail": "get_public_key"}, {"fail": "sign"}, {"spec": "RSA_2048"}, {"usage": "ENCRYPT_DECRYPT"},
                                     {"odd": "no_public_key"}, {"odd": "no_algorithms"}])
def test_a_key_that_cannot_sign_stops_the_command_before_anything_changes(folder, capsys, problem):
    s3, kms = FakeBucket(BUCKET), FakeKms(**problem)

    assert run("upload", folder, s3=s3, kms=kms) == 5

    assert s3.calls == [] and s3.history == {}
    assert "KMS key alias/my-forge-manifest-signing" in capsys.readouterr().err


def test_a_signature_that_cannot_be_put_says_the_manifest_is_live_unsigned(folder, capsys):
    class NoSignatures(FakeBucket):
        def put_object(self, Bucket, Key, Body, **kwargs):
            if Key.endswith(".sig"):
                raise self._error("AccessDenied", 403, "PutObject")
            return super().put_object(Bucket=Bucket, Key=Key, Body=Body, **kwargs)

    s3 = NoSignatures(BUCKET)

    assert run("upload", folder, s3=s3, kms=FakeKms()) == 5

    assert s3.live_body(KEY) is not None
    assert "until its signature is too" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["upload", "rollback", "off"])
def test_a_dry_run_says_it_would_sign_and_calls_no_kms(folder, capsys, command):
    s3 = FakeBucket(BUCKET)
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(example_manifest()), **HEADERS)
    newer = example_manifest()
    newer["tools"] = newer["tools"][:2]
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=manifest_bytes(newer), **HEADERS)

    assert run(command, folder, "--dry-run", s3=s3 if command != "upload" else NoAws(), kms=NoAws()) == 0

    out = capsys.readouterr().out
    assert f"It would sign it with KMS key {KEY_ALIAS}" in out
    assert ("It first checks" in out) is (command != "upload")


# ---- signing-key ----

def test_signing_key_prints_the_line_to_build_into_the_loader(capsys):
    kms = FakeKms()

    assert main(["signing-key", "--sign-key", KEY_ALIAS], kms_client=kms) == 0

    out = capsys.readouterr().out
    assert f"key id:  {sign.key_id(kms.public_der)}" in out and sign.loader_entry(kms.public_der) in out
    assert "MANIFEST_KEYS" in out
    assert "loader/src/17-main.js" in out and "build-loader" in out


def test_the_part_that_signing_key_names_holds_the_key_list():
    """The line `signing-key` prints goes into this part of the loader's source (#719, #721)."""
    from webmcp_forge_publish.paths import default_loader_src

    src = default_loader_src()
    if src is None:
        pytest.skip("not inside the repo")
    assert (src / "17-main.js").read_text("utf-8").count("const MANIFEST_KEYS = ownFreeze({") == 1


def test_signing_key_without_a_key_is_bad_input(capsys):
    assert main(["signing-key"], kms_client=NoAws()) == 2
    assert "no KMS key" in capsys.readouterr().err


@pytest.mark.parametrize("option", ["--sign-key", "--trusted-key"])
def test_upload_loader_signs_nothing_and_has_no_signing_options(option, capsys):
    """The loader is not a manifest: it has an integrity hash in its tag (#40), and the signing options are only on the
    commands that put a manifest live."""
    assert main(["upload-loader", option, "alias/x", "--dry-run"]) == 2
    assert option in capsys.readouterr().err


def test_upload_has_no_trusted_key(capsys):
    """`upload` signs the checked file from git and never looks for an earlier signature, so a trusted key means nothing there."""
    assert main(["upload", SITE, "--trusted-key", "alias/old", "--dry-run"]) == 2
    assert "--trusted-key" in capsys.readouterr().err


# ---- #41 review of the port (Codex) ----

@pytest.mark.parametrize("command", ["rollback", "off"])
def test_a_signature_that_cannot_be_put_after_rollback_or_off_does_not_say_run_it_again(folder, capsys, command):
    """A second rollback would go one more version back, and a second off would say "already off": the safe way back is
    the file from git, signed."""
    class NoNewSignatures(FakeBucket):
        refuse = False

        def put_object(self, Bucket, Key, Body, **kwargs):
            if Key.endswith(".sig") and self.refuse:
                raise self._error("AccessDenied", 403, "PutObject")
            return super().put_object(Bucket=Bucket, Key=Key, Body=Body, **kwargs)

    s3, kms = NoNewSignatures(BUCKET), FakeKms()
    put_signed(s3, kms, manifest_bytes(example_manifest()))
    put_signed(s3, kms, fewer_tools())
    s3.refuse = True

    assert run(command, folder, s3=s3, kms=kms) == 5

    err = capsys.readouterr().err
    assert f"Do not run `{command}` again" in err and f"webmcp-forge-publish upload {SITE} --sign-key {KEY_ALIAS}" in err
    assert "Run the command again." not in err


@pytest.mark.parametrize("change", [lambda sig: "!!!!" + sig, lambda sig: sig[:10] + " " + sig[10:], lambda sig: sig + "=="],
                         ids=["characters atob refuses", "a space", "padding"])
def test_a_signature_the_browser_cannot_read_does_not_count_as_live(folder, capsys, change):
    """Python's decoder skips characters the browser's atob refuses. Such a `.sig` must not count as good, or `upload`
    would keep it while the loader registers nothing."""
    s3, kms = FakeBucket(BUCKET), FakeKms()
    body = manifest_bytes(example_manifest())
    s3.put_object(Bucket=BUCKET, Key=KEY, Body=body, **HEADERS)
    document = json.loads(sign.Signer(kms, KEY_ALIAS).signature_file(body))
    document["sig"] = change(document["sig"])
    s3.put_object(Bucket=BUCKET, Key=SIG, Body=json.dumps(document).encode(), **HEADERS)

    assert run("upload", folder, s3=s3, kms=kms) == 0

    assert "Its signature is put again." in capsys.readouterr().out
    assert checks(kms.public_der, body, s3.live_body(SIG))


def test_the_signature_history_is_read_over_every_page():
    """S3 answers at most 1,000 entries a page; a good signature on the second page still counts."""
    class TwoPages:
        def __init__(self):
            self.calls = []

        def list_object_versions(self, **params):
            self.calls.append(params)
            if "KeyMarker" not in params:
                return {"Versions": [{"Key": SIG, "VersionId": "v2", "IsLatest": True, "LastModified": "2026-12-01T10:00:00"}],
                        "IsTruncated": True, "NextKeyMarker": SIG, "NextVersionIdMarker": "v2"}
            return {"Versions": [{"Key": SIG, "VersionId": "v1", "IsLatest": False, "LastModified": "2026-12-01T09:00:00"}],
                    "IsTruncated": False}

    client = TwoPages()

    assert sign.signature_versions(client, BUCKET, SITE) == ["v2", "v1"]
    assert client.calls[1]["KeyMarker"] == SIG and client.calls[1]["VersionIdMarker"] == "v2"
