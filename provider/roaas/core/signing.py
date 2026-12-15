"""The lab's signing key, for every device: ECDSA P-256 / SHA-256, DER signatures, the key pinned by the SHA-256 of
its DER SubjectPublicKeyInfo (the fingerprint in every deal's signature check).

The code is the DOBOT kit's `signers.py` (software key or Windows TPM), which the kit's own tools also use: it stays
in the vendored kit, byte-identical (tests/test_vendored_kit.py), and this module is the service's only way to it.
Each lab PC has its own key folder (`--keys-dir`); a second device on another PC gets its own key and fingerprint.
"""
from __future__ import annotations

from ..robots.dobot_cr3a.kit import signers as _kit


def make_signer(kind: str, keys_dir):
    """The lab's signer: "software" (a PEM key in keys_dir) or "tpm" (Windows TPM 2.0)."""
    return _kit.make_signer(kind, keys_dir)


def fingerprint(public_key) -> str:
    """SHA-256 hex of the key's DER SubjectPublicKeyInfo."""
    return _kit.fingerprint(public_key)


def spki_der(public_key) -> bytes:
    return _kit.spki_der(public_key)


def public_pem(public_key) -> bytes:
    """The key as a PEM SubjectPublicKeyInfo (pubkey.pem in every episode)."""
    return public_key.public_bytes(_kit.serialization.Encoding.PEM, _kit.serialization.PublicFormat.SubjectPublicKeyInfo)
