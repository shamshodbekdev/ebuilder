from __future__ import annotations

from typing import Protocol


class TokenDecryptionError(Exception):
    """Ciphertext is corrupt, was tampered with, or was made with an unknown key."""


class TokenCipher(Protocol):
    """Authenticated encryption for tenant bot tokens at rest."""

    def encrypt(self, token: str) -> bytes: ...

    def decrypt(self, ciphertext: bytes) -> str:
        """Raises ``TokenDecryptionError`` on any integrity failure."""
        ...

    def fingerprint(self, token: str) -> str:
        """Short, non-reversible, keyed identifier for a token (for logs and support)."""
        ...
