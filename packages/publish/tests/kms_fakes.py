"""A fake AWS KMS for the signing tests (#41): a real P-256 key in memory that answers like boto3's KMS client.

It signs for real (with the `cryptography` package), so a test can check a signature the way the loader does: over
the exact bytes of the manifest. `calls` lists the method names in order.
"""
from __future__ import annotations

import base64
import json

from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils


class FakeKms:
    def __init__(self, *, spec: str = "ECC_NIST_P256", usage: str = "SIGN_VERIFY", fail: str | None = None, odd: str | None = None):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.spec, self.usage, self.fail = spec, usage, fail     # fail: "get_public_key", "sign" or "verify" raises AccessDenied
        self.odd = odd                                            # odd: "no_public_key" or "no_algorithms" in get_public_key's answer
        self.calls: list[str] = []

    @property
    def public_der(self) -> bytes:
        return self.private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)

    def _denied(self, operation: str) -> ClientError:
        return ClientError({"Error": {"Code": "AccessDeniedException", "Message": "not allowed"}}, operation)

    def get_public_key(self, KeyId, **_):
        self.calls.append("get_public_key")
        if self.fail == "get_public_key":
            raise self._denied("GetPublicKey")
        answer = {"KeyId": KeyId, "PublicKey": self.public_der, "KeySpec": self.spec, "KeyUsage": self.usage,
                  "SigningAlgorithms": ["ECDSA_SHA_256"] if self.spec == "ECC_NIST_P256" else ["RSASSA_PSS_SHA_256"]}
        if self.odd == "no_public_key":
            del answer["PublicKey"]
        if self.odd == "no_algorithms":
            answer["SigningAlgorithms"] = None
        return answer

    def sign(self, KeyId, Message, MessageType, SigningAlgorithm, **_):
        self.calls.append("sign")
        if self.fail == "sign":
            raise self._denied("Sign")
        assert MessageType == "DIGEST" and len(Message) == 32 and SigningAlgorithm == "ECDSA_SHA_256"
        der = self.private.sign(Message, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        return {"KeyId": KeyId, "Signature": der, "SigningAlgorithm": SigningAlgorithm}

    def verify(self, KeyId, Message, MessageType, Signature, SigningAlgorithm, **_):
        """Like KMS: a good signature answers SignatureValid, a bad one raises KMSInvalidSignatureException."""
        self.calls.append("verify")
        if self.fail == "verify":
            raise self._denied("Verify")
        assert MessageType == "DIGEST" and len(Message) == 32 and SigningAlgorithm == "ECDSA_SHA_256"
        try:
            self.private.public_key().verify(Signature, Message, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        except InvalidSignature:
            raise ClientError({"Error": {"Code": "KMSInvalidSignatureException", "Message": "invalid"}}, "Verify") from None
        return {"KeyId": KeyId, "SignatureValid": True, "SigningAlgorithm": SigningAlgorithm}


def checks(public_der: bytes, body: bytes, document: bytes) -> bool:
    """Does the `.sig` document hold a good signature of `body`, checked as the loader does (raw r and s, SHA-256)?"""
    doc = json.loads(document)
    raw = base64.urlsafe_b64decode(doc["sig"] + "=" * (-len(doc["sig"]) % 4))
    if doc["alg"] != "ES256" or len(raw) != 64:
        return False
    der = utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key = serialization.load_der_public_key(public_der)
    try:
        key.verify(der, body, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return False
    return True
