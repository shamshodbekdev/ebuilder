from __future__ import annotations

from uuid import uuid4

import pytest

from ebuilder.application.payments.webhook_urls import CheckoutWebhookUrls, WebhookTokenSigner
from ebuilder.domain.billing.entities import DepositId


def test_token_round_trip_and_tamper_detection() -> None:
    signer = WebhookTokenSigner(b"k" * 32)
    deposit, other = DepositId(uuid4()), DepositId(uuid4())
    token = signer.sign(deposit)
    assert signer.verify(deposit, token)
    assert not signer.verify(other, token)
    assert not signer.verify(deposit, token[:-1] + ("A" if token[-1] != "A" else "B"))
    assert not WebhookTokenSigner(b"x" * 32).verify(deposit, token)


def test_token_is_url_safe_and_compact() -> None:
    token = WebhookTokenSigner(b"k" * 32).sign(DepositId(uuid4()))
    assert len(token) == 22
    assert all(c.isalnum() or c in "-_" for c in token)


def test_short_secret_is_rejected() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        WebhookTokenSigner(b"short")


def test_url_shape() -> None:
    deposit = DepositId(uuid4())
    signer = WebhookTokenSigner(b"k" * 32)
    url = CheckoutWebhookUrls("https://ebuilder.uz/", signer).for_deposit(deposit)
    assert url == f"https://ebuilder.uz/payments/checkout/webhook/{deposit}/{signer.sign(deposit)}"
