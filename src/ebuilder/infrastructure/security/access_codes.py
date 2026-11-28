"""Movie access codes: generation, lookup digests and encryption at rest.

* Codes come from ``secrets`` (CSPRNG): 12 Crockford base32 symbols, 60 bits.
* Lookups use HMAC-SHA256 under a dedicated key, so a database leak alone does not reveal
  usable codes, and digests cannot be precomputed without the key.
* The plaintext is also stored AES-GCM encrypted (``TokenCipher``) so the holder of a
  purchased code can be shown it again; it is never logged.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import TYPE_CHECKING

from ebuilder.application.ports.movies import NewAccessCode
from ebuilder.domain.tenants.movies import ACCESS_CODE_ALPHABET, ACCESS_CODE_LENGTH

if TYPE_CHECKING:
    from ebuilder.application.ports.crypto import TokenCipher


class HmacAccessCodeVault:
    """Implements the ``AccessCodeVault`` port."""

    def __init__(self, key: bytes, cipher: TokenCipher) -> None:
        if len(key) < 32:
            raise ValueError("access code key must be at least 32 bytes")
        self._key = key
        self._cipher = cipher

    def new_code(self) -> NewAccessCode:
        code = "".join(secrets.choice(ACCESS_CODE_ALPHABET) for _ in range(ACCESS_CODE_LENGTH))
        return NewAccessCode(
            plaintext=code, digest=self.digest(code), ciphertext=self._cipher.encrypt(code)
        )

    def digest(self, canonical_code: str) -> str:
        return hmac.new(self._key, canonical_code.encode(), hashlib.sha256).hexdigest()

    def reveal(self, ciphertext: bytes) -> str:
        return self._cipher.decrypt(ciphertext)
