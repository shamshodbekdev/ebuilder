from __future__ import annotations

import json
from uuid import uuid4

import httpx
import pytest
import respx

from ebuilder.application.payments.webhook_urls import (
    CheckoutWebhookUrls,
    MoviePurchaseWebhookUrls,
    WebhookTokenSigner,
)
from ebuilder.domain.tenants.movies import (
    ACCESS_CODE_ALPHABET,
    ACCESS_CODE_LENGTH,
    PurchaseId,
    normalize_access_code,
)
from ebuilder.infrastructure.payments.checkout_uz import CheckoutUzMerchants
from ebuilder.infrastructure.security.access_codes import HmacAccessCodeVault
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher

CIPHER = AesGcmTokenCipher(b"c" * 32)


def vault(key: bytes = b"k" * 32) -> HmacAccessCodeVault:
    return HmacAccessCodeVault(key, CIPHER)


def test_codes_are_random_canonical_and_unique() -> None:
    codes = {vault().new_code().plaintext for _ in range(2_000)}
    assert len(codes) == 2_000
    for code in codes:
        assert len(code) == ACCESS_CODE_LENGTH
        assert set(code) <= set(ACCESS_CODE_ALPHABET)
        assert normalize_access_code(code) == code  # what users type back maps to it


def test_digest_is_keyed_and_stable() -> None:
    fresh = vault().new_code()
    assert fresh.digest == vault().digest(fresh.plaintext)
    assert fresh.digest != vault(b"x" * 32).digest(fresh.plaintext)
    assert fresh.plaintext not in fresh.digest
    assert fresh.plaintext.encode() not in fresh.ciphertext


def test_ciphertext_reveals_the_code() -> None:
    fresh = vault().new_code()
    assert vault().reveal(fresh.ciphertext) == fresh.plaintext
    assert fresh.plaintext not in repr(fresh)


def test_short_key_is_rejected() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        HmacAccessCodeVault(b"short", CIPHER)


def test_purchase_tokens_never_validate_deposit_urls() -> None:
    key = b"s" * 32
    record = uuid4()
    deposit_signer = WebhookTokenSigner(key)
    purchase_urls = MoviePurchaseWebhookUrls(
        "https://ebuilder.uz/", WebhookTokenSigner(key, purpose="movie")
    )
    token = deposit_signer.sign(record)
    assert not purchase_urls.verify(PurchaseId(record), token)
    url = purchase_urls.for_purchase(PurchaseId(record))
    assert url.startswith(f"https://ebuilder.uz{CheckoutWebhookUrls.PATH_PREFIX}/movie/{record}/")
    assert purchase_urls.verify(PurchaseId(record), url.rsplit("/", 1)[1])


@respx.mock
async def test_merchant_clients_use_the_owners_key() -> None:
    route = respx.post("https://checkout.uz/api/v2/status_payment").respond(
        json={"status": "success", "data": {"status": "paid", "amount": 15000}}
    )
    async with httpx.AsyncClient() as http:
        merchants = CheckoutUzMerchants(http)
        payment = await merchants.for_merchant("owner-key", return_url=None).get_payment("u-1")
    assert payment.amount.tiyin == 1_500_000
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer owner-key"
    assert json.loads(request.content) == {"uuid": "u-1"}
