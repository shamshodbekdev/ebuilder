from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from dishka import Provider, Scope, provide
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ebuilder.application.payments.confirm_checkout_deposit import (
    ConfirmationOutcome,
    ConfirmCheckoutDeposit,
)
from ebuilder.application.payments.webhook_urls import WebhookTokenSigner
from ebuilder.application.ports.payments import PaymentGatewayError
from ebuilder.config import CheckoutSettings, Settings
from ebuilder.di import build_container
from ebuilder.domain.billing.entities import DepositId
from ebuilder.presentation.api.app import create_app

if TYPE_CHECKING:
    from collections.abc import Iterator

SIGNER = WebhookTokenSigner(b"w" * 32)


class RecordingConfirm:
    def __init__(self) -> None:
        self.calls: list[DepositId] = []
        self.fail = False

    async def __call__(self, deposit_id: DepositId) -> ConfirmationOutcome:
        self.calls.append(deposit_id)
        if self.fail:
            raise PaymentGatewayError("down")
        return ConfirmationOutcome.CREDITED


@pytest.fixture
def confirm() -> RecordingConfirm:
    return RecordingConfirm()


@pytest.fixture
def client(settings: Settings, confirm: RecordingConfirm) -> Iterator[TestClient]:
    configured = settings.model_copy(
        update={
            "checkout": CheckoutSettings(api_key=SecretStr("k"), webhook_secret=SecretStr("w" * 32))
        }
    )

    class FakeProvider(Provider):
        @provide(scope=Scope.APP)
        def signer(self) -> WebhookTokenSigner:
            return SIGNER

        @provide(scope=Scope.REQUEST)
        def confirm_deposit(self) -> ConfirmCheckoutDeposit:
            return confirm  # type: ignore[return-value]

    app = create_app(build_container(configured, FakeProvider()), configured)
    with TestClient(app) as c:
        yield c


def url(deposit_id: DepositId, token: str | None = None) -> str:
    return f"/payments/checkout/webhook/{deposit_id}/{token or SIGNER.sign(deposit_id)}"


@pytest.mark.parametrize("method", ["POST", "GET"])
def test_valid_token_triggers_confirmation(
    client: TestClient, confirm: RecordingConfirm, method: str
) -> None:
    deposit = DepositId(uuid4())
    resp = client.request(method, url(deposit), json={"amount": 999_999_999, "status": "paid"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    # The body was ignored: only the deposit id reaches the use case.
    assert confirm.calls == [deposit]


def test_bad_token_is_rejected_before_any_logic(
    client: TestClient, confirm: RecordingConfirm
) -> None:
    deposit = DepositId(uuid4())
    assert client.post(url(deposit, "forged-token-value")).status_code == 404
    # A valid token for another deposit does not work either.
    assert client.post(url(deposit, SIGNER.sign(DepositId(uuid4())))).status_code == 404
    assert confirm.calls == []


def test_malformed_deposit_id_is_not_found(client: TestClient, confirm: RecordingConfirm) -> None:
    assert client.post("/payments/checkout/webhook/not-a-uuid/abc").status_code == 404
    assert confirm.calls == []


def test_gateway_outage_asks_for_retry(client: TestClient, confirm: RecordingConfirm) -> None:
    confirm.fail = True
    resp = client.post(url(DepositId(uuid4())))
    assert resp.status_code == 503


def test_route_absent_when_checkout_not_configured(settings: Settings) -> None:
    app = create_app(build_container(settings), settings)
    with TestClient(app) as c:
        assert c.post(url(DepositId(uuid4()))).status_code == 404
