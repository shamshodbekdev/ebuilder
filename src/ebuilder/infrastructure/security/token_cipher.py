"""AES-256-GCM encryption for tenant bot tokens.

Ciphertext layout (all binary)::

    version (1 byte = 0x01) | key id (8 bytes) | nonce (12 bytes) | ciphertext + GCM tag

* **Authenticated.** GCM detects any modification. The associated data binds the version and
  key id, so the header cannot be swapped either.
* **Key rotation.** The key id is derived from the key itself. Decryption looks the key up in
  a keyring holding the current key and any retired keys, so old rows stay readable while
  new writes use the current key.
* **Fingerprints** are HMAC-SHA256 under a subkey, not a plain hash. A plain hash of a token
  would let anyone holding a candidate token confirm it against our logs.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import TYPE_CHECKING

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ebuilder.application.ports.crypto import TokenDecryptionError

if TYPE_CHECKING:
    from collections.abc import Iterable

VERSION = b"\x01"
KEY_BYTES = 32
KEY_ID_BYTES = 8
NONCE_BYTES = 12
_HEADER = len(VERSION) + KEY_ID_BYTES
_AAD_PREFIX = b"ebuilder/bot-token"


def _key_id(key: bytes) -> bytes:
    return hashlib.sha256(b"ebuilder/key-id" + key).digest()[:KEY_ID_BYTES]


class AesGcmTokenCipher:
    """Implements the ``TokenCipher`` port."""

    def __init__(self, current_key: bytes, retired_keys: Iterable[bytes] = ()) -> None:
        keys = [current_key, *retired_keys]
        if any(len(k) != KEY_BYTES for k in keys):
            raise ValueError(f"all keys must be {KEY_BYTES} bytes")
        self._current_id = _key_id(current_key)
        self._keyring = {_key_id(k): AESGCM(k) for k in keys}
        self._fingerprint_key = hmac.new(current_key, b"ebuilder/fingerprint", "sha256").digest()

    def encrypt(self, token: str) -> bytes:
        header = VERSION + self._current_id
        nonce = os.urandom(NONCE_BYTES)
        sealed = self._keyring[self._current_id].encrypt(
            nonce, token.encode(), _AAD_PREFIX + header
        )
        return header + nonce + sealed

    def decrypt(self, ciphertext: bytes) -> str:
        if len(ciphertext) <= _HEADER + NONCE_BYTES or ciphertext[:1] != VERSION:
            raise TokenDecryptionError("unsupported or truncated ciphertext")
        header = ciphertext[:_HEADER]
        aead = self._keyring.get(header[1:])
        if aead is None:
            raise TokenDecryptionError("ciphertext was produced with an unknown key")
        nonce = ciphertext[_HEADER : _HEADER + NONCE_BYTES]
        try:
            plain = aead.decrypt(nonce, ciphertext[_HEADER + NONCE_BYTES :], _AAD_PREFIX + header)
        except InvalidTag as exc:
            raise TokenDecryptionError("ciphertext failed authentication") from exc
        return plain.decode()

    def needs_rotation(self, ciphertext: bytes) -> bool:
        """True when the ciphertext was made with a retired key and should be re-encrypted."""
        return ciphertext[1:_HEADER] != self._current_id

    def fingerprint(self, token: str) -> str:
        return hmac.new(self._fingerprint_key, token.encode(), "sha256").hexdigest()[:16]
