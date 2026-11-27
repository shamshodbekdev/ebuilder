from __future__ import annotations

import pytest

from ebuilder.application.ports.crypto import TokenDecryptionError
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher

KEY_A = b"a" * 32
KEY_B = b"b" * 32
TOKEN = "123456789:" + "AAH" + "x" * 32


def test_round_trip() -> None:
    cipher = AesGcmTokenCipher(KEY_A)
    blob = cipher.encrypt(TOKEN)
    assert TOKEN.encode() not in blob
    assert cipher.decrypt(blob) == TOKEN


def test_encryption_is_randomised() -> None:
    cipher = AesGcmTokenCipher(KEY_A)
    assert cipher.encrypt(TOKEN) != cipher.encrypt(TOKEN)


@pytest.mark.parametrize("position", [0, 1, 9, 20, -1])
def test_any_tampering_is_detected(position: int) -> None:
    cipher = AesGcmTokenCipher(KEY_A)
    blob = bytearray(cipher.encrypt(TOKEN))
    blob[position] ^= 0x01
    with pytest.raises(TokenDecryptionError):
        cipher.decrypt(bytes(blob))


@pytest.mark.parametrize("blob", [b"", b"\x01", b"\x02" + b"0" * 40])
def test_malformed_input_is_rejected(blob: bytes) -> None:
    with pytest.raises(TokenDecryptionError):
        AesGcmTokenCipher(KEY_A).decrypt(blob)


def test_wrong_key_is_rejected() -> None:
    blob = AesGcmTokenCipher(KEY_A).encrypt(TOKEN)
    with pytest.raises(TokenDecryptionError, match="unknown key"):
        AesGcmTokenCipher(KEY_B).decrypt(blob)


def test_rotation_keeps_old_ciphertexts_readable() -> None:
    old_blob = AesGcmTokenCipher(KEY_A).encrypt(TOKEN)
    rotated = AesGcmTokenCipher(KEY_B, retired_keys=[KEY_A])
    assert rotated.decrypt(old_blob) == TOKEN
    assert rotated.needs_rotation(old_blob)
    new_blob = rotated.encrypt(TOKEN)
    assert not rotated.needs_rotation(new_blob)
    with pytest.raises(TokenDecryptionError):
        AesGcmTokenCipher(KEY_A).decrypt(new_blob)


def test_fingerprint_is_stable_keyed_and_short() -> None:
    cipher = AesGcmTokenCipher(KEY_A)
    fp = cipher.fingerprint(TOKEN)
    assert fp == cipher.fingerprint(TOKEN)
    assert len(fp) == 16
    assert fp != AesGcmTokenCipher(KEY_B).fingerprint(TOKEN)
    assert fp != cipher.fingerprint(TOKEN + "x")


def test_keys_must_be_256_bit() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        AesGcmTokenCipher(b"short")
    with pytest.raises(ValueError, match="32 bytes"):
        AesGcmTokenCipher(KEY_A, retired_keys=[b"short"])
