"""Signed manifests (#41): with a key built in, the loader registers nothing for a manifest whose signature does not check.

Short story: someone who can write to the CDN bucket changes `manifests/<site>.json`. Its signature
(`manifests/<site>.json.sig`, made by `webmcp-forge-publish upload --sign-key` with the KMS key) then no longer matches,
and the loader registers no tools (mode `unsigned`, one error). Today the loader has no key built in, so it checks
nothing; these tests put a test key into the loader the test site serves (`manifest_keys`).

The signatures are made the way the publisher makes them: ECDSA P-256 over the exact bytes, turned from DER into
r and s by `webmcp_forge_publish.sign.der_to_raw` and written by `signature_document`.
"""
from __future__ import annotations

import base64
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from test_loader import GET_ROOM, JSON_TYPE, ROOM_3, call_tool, console, manifest

from webmcp_forge_publish import sign

pytestmark = pytest.mark.browser

ROOM = {"/api/room/3": (200, JSON_TYPE, json.dumps(ROOM_3))}


def key_pair():
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return private, public


def built_in(public: bytes) -> dict[str, str]:
    """The MANIFEST_KEYS entry `webmcp-forge-publish signing-key` prints for this key."""
    return {sign.key_id(public): base64.b64encode(public).decode("ascii")}


def signed_by(private, public: bytes, *, change=None, kid: str | None = None):
    """A `.sig` maker: signs the served bytes (or `change(bytes)`, to sign something else) as the publisher does."""
    def make(body: bytes) -> bytes:
        der = private.sign(body if change is None else change(body), ec.ECDSA(hashes.SHA256()))
        return sign.signature_document(kid or sign.key_id(public), sign.der_to_raw(der))
    return make


def state(page) -> dict:
    return page.evaluate("({ mode: window.__webmcpForgeLoader.mode, tools: window.__webmcpForgeLoader.tools })")


def errors(page) -> list[str]:
    return console(page, "error")


def test_a_manifest_with_a_good_signature_registers_its_tools(loader_page):
    private, public = key_pair()
    page = loader_page(manifest(GET_ROOM), ROOM, manifest_keys=built_in(public), signature=signed_by(private, public))

    assert state(page) == {"mode": "native", "tools": ["get_room"]}
    assert call_tool(page, "get_room", {"roomid": 3})["result"]["ok"] is True


def test_a_changed_byte_registers_nothing(loader_page):
    private, public = key_pair()
    page = loader_page(manifest(GET_ROOM), ROOM, manifest_keys=built_in(public),
                       signature=signed_by(private, public, change=lambda body: body.replace(b"get_room", b"get_roam")))

    assert state(page) == {"mode": "unsigned", "tools": []}
    assert page.evaluate("document.documentElement.dataset.webmcpForgeMode") == "unsigned"
    assert page.evaluate("window.__registered") == []
    assert any("no good signature" in e and "does not match" in e for e in errors(page))


def test_a_manifest_without_a_signature_registers_nothing(loader_page):
    _, public = key_pair()
    page = loader_page(manifest(GET_ROOM), ROOM, manifest_keys=built_in(public), signature=lambda body: None)

    assert state(page)["mode"] == "unsigned"
    assert any("it has no signature (HTTP 404" in e for e in errors(page))


def test_a_signature_from_a_key_the_loader_does_not_know_registers_nothing(loader_page):
    _, public = key_pair()
    other_private, other_public = key_pair()
    page = loader_page(manifest(GET_ROOM), ROOM, manifest_keys=built_in(public), signature=signed_by(other_private, other_public))

    assert state(page)["mode"] == "unsigned"
    assert any(f"signed with key {sign.key_id(other_public)}, which this loader does not know" in e for e in errors(page))


def test_another_key_that_claims_a_known_key_id_does_not_match(loader_page):
    _, public = key_pair()
    other_private, _ = key_pair()
    page = loader_page(manifest(GET_ROOM), ROOM, manifest_keys=built_in(public),
                       signature=signed_by(other_private, public))          # the kid of the known key, signed by another

    assert state(page)["mode"] == "unsigned"
    assert any("does not match" in e for e in errors(page))


@pytest.mark.parametrize("document", [b"not json", b'{"alg": "RS256", "kid": "x", "sig": "y"}', b'["ES256"]'])
def test_a_signature_file_the_loader_cannot_read_registers_nothing(loader_page, document):
    _, public = key_pair()
    page = loader_page(manifest(GET_ROOM), ROOM, manifest_keys=built_in(public), signature=lambda body: document)

    assert state(page)["mode"] == "unsigned"


def test_a_key_can_be_one_of_several(loader_page):
    # key rotation: the loader holds the current key and the next one
    _, current = key_pair()
    next_private, next_public = key_pair()
    page = loader_page(manifest(GET_ROOM), ROOM, manifest_keys={**built_in(current), **built_in(next_public)},
                       signature=signed_by(next_private, next_public))

    assert state(page) == {"mode": "native", "tools": ["get_room"]}


def test_with_no_key_built_in_no_signature_is_asked_for(loader_page):
    # today: the loader's MANIFEST_KEYS is empty, so nothing is checked and the tools register as before
    page = loader_page(manifest(GET_ROOM), ROOM, signature=lambda body: b"anything")

    assert state(page) == {"mode": "native", "tools": ["get_room"]}
    assert not [path for _, path in page.site.hits if path.endswith(".sig")]
