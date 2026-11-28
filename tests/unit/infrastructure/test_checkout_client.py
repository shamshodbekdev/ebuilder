from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import httpx
import pytest
import respx
from pydantic import SecretStr

from ebuilder.application.ports.payments import PaymentGatewayError, ProviderPaymentStatus
from ebuilder.config import CheckoutSettings
from ebuilder.domain.billing.entities import DepositId
from ebuilder.domain.shared.money import Money
from ebuilder.infrastructure.payments.checkout_uz import CheckoutUzClient

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

BASE = "https://checkout.uz/api/v2"
DEPOSIT = DepositId(uuid4())


@pytest.fixture
async def client() -> AsyncIterator[CheckoutUzClient]:
    settings = CheckoutSettings(
        api_key=SecretStr("shop-key"),
        webhook_secret=SecretStr("w" * 32),
        return_url="https://t.me/ebuilder_bot",  # type: ignore[arg-type]
    )
    async with httpx.AsyncClient() as http:
        yield CheckoutUzClient.from_settings(settings, http)


def created(amount: int = 50_000) -> dict[str, object]:
    return {
        "status": "success",
        "idempotent_replay": False,
        "payment": {
            "_id": 12345,
            "_uuid": "78144b2f-95be-4c1a-9c2e-abcdef123456",
            "_url": "https://checkout.uz/pay/78144b2f",
            "_amount": amount,
            "_status": "pending",
        },
    }


async def create(client: CheckoutUzClient) -> object:
    return await client.create_invoice(
        deposit_id=DEPOSIT,
        amount=Money.from_uzs(50_000),
        description="top-up",
        webhook_url="https://ebuilder.uz/payments/checkout/webhook/x/y",
        expire_seconds=3600,
    )


@respx.mock
async def test_create_invoice_wire_format(client: CheckoutUzClient) -> None:
    route = respx.post(f"{BASE}/create_payment").mock(
        return_value=httpx.Response(200, json=created())
    )
    invoice = await create(client)

    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer shop-key"
    assert request.headers["Idempotency-Key"] == str(DEPOSIT)
    assert json.loads(request.content) == {
        "amount": 50_000,  # whole UZS on the wire
        "description": "top-up",
        "webhook_url": "https://ebuilder.uz/payments/checkout/webhook/x/y",
        "expire_time": 3600,
        "return_url": "https://t.me/ebuilder_bot",
    }
    assert invoice.external_id == "78144b2f-95be-4c1a-9c2e-abcdef123456"  # type: ignore[attr-defined]


@respx.mock
async def test_create_invoice_rejects_amount_drift(client: CheckoutUzClient) -> None:
    respx.post(f"{BASE}/create_payment").mock(
        return_value=httpx.Response(200, json=created(amount=49_000))
    )
    with pytest.raises(PaymentGatewayError, match="different amount"):
        await create(client)


@respx.mock
async def test_get_payment_parses_status_and_time(client: CheckoutUzClient) -> None:
    respx.post(f"{BASE}/status_payment").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "id": 12345,
                    "amount": 50000,
                    "status": "paid",
                    "created_at": "2026-09-27 10:00:00",
                    "paid_at": "2026-09-27 10:05:12",
                    "provider": "payme",
                },
            },
        )
    )
    payment = await client.get_payment("uuid-1")
    assert payment.status is ProviderPaymentStatus.PAID
    assert payment.amount == Money.from_uzs(50_000)
    # Tashkent is UTC+5.
    assert payment.paid_at == datetime(2026, 9, 27, 5, 5, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, json={"error": "not found"}),
        httpx.Response(502, text="<html>bad gateway</html>"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"status": "error", "message": "nope"}),
        httpx.Response(200, json={"status": "success", "data": {"status": "weird", "amount": 1}}),
        httpx.Response(
            200, json={"status": "success", "data": {"status": "paid", "amount": 0.001}}
        ),
    ],
)
@respx.mock
async def test_unexpected_responses_become_gateway_errors(
    client: CheckoutUzClient, response: httpx.Response
) -> None:
    respx.post(f"{BASE}/status_payment").mock(return_value=response)
    with pytest.raises(PaymentGatewayError):
        await client.get_payment("uuid-1")


@respx.mock
async def test_transport_errors_become_gateway_errors(client: CheckoutUzClient) -> None:
    respx.post(f"{BASE}/status_payment").mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(PaymentGatewayError, match="transport"):
        await client.get_payment("uuid-1")
