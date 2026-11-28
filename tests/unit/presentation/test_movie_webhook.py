from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from dishka import Provider, Scope, provide
from fastapi.testclient import TestClient

from ebuilder.application.payments.webhook_urls import (
    MoviePurchaseWebhookUrls,
    WebhookTokenSigner,
)
from ebuilder.application.ports.telegram import TelegramBotApi
from ebuilder.application.tenants.movie_purchases import (
    ConfirmationOutcome,
    ConfirmMoviePurchase,
    PurchaseConfirmation,
)
from ebuilder.di import build_container
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import (
    MovieId,
    MoviePurchase,
    PaymentsUnavailableError,
    PurchaseId,
)
from ebuilder.presentation.api.app import create_app
from tests.fakes import FakeTelegramApi

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ebuilder.config import Settings

URLS = MoviePurchaseWebhookUrls(
    "https://ebuilder.uz", WebhookTokenSigner(b"m" * 32, purpose="movie")
)
TOKEN = "555000:" + "X" * 35


class RecordingConfirm:
    def __init__(self) -> None:
        self.calls: list[PurchaseId] = []
        self.outcome = ConfirmationOutcome.PAID_NOW
        self.fail = False

    async def __call__(
        self, purchase_id: PurchaseId, *, requester: int | None = None
    ) -> PurchaseConfirmation:
        assert requester is None  # the webhook never acts as a user
        self.calls.append(purchase_id)
        if self.fail:
            raise PaymentsUnavailableError
        purchase = MoviePurchase(
            id=purchase_id,
            bot_id=BotId(uuid4()),
            movie_id=MovieId(1),
            buyer_telegram_id=7,
            amount=Money.from_uzs(15_000),
            expires_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        return PurchaseConfirmation(
            self.outcome,
            purchase,
            title="Avatar <3>",
            code="TEST00000001",
            buyer_language="ru",
            bot_token=TOKEN if self.outcome is ConfirmationOutcome.PAID_NOW else None,
        )


@pytest.fixture
def confirm() -> RecordingConfirm:
    return RecordingConfirm()


@pytest.fixture
def telegram() -> FakeTelegramApi:
    return FakeTelegramApi()


@pytest.fixture
def client(
    settings: Settings, confirm: RecordingConfirm, telegram: FakeTelegramApi
) -> Iterator[TestClient]:
    class Fakes(Provider):
        @provide(scope=Scope.APP)
        def urls(self) -> MoviePurchaseWebhookUrls:
            return URLS

        @provide(scope=Scope.APP)
        def bot_api(self) -> TelegramBotApi:
            return telegram

        @provide(scope=Scope.REQUEST)
        def confirm_purchase(self) -> ConfirmMoviePurchase:
            return confirm  # type: ignore[return-value]

    # Mounted even though eBuilder's own Checkout account is not configured.
    assert settings.checkout is None
    app = create_app(build_container(settings, Fakes()), settings)
    with TestClient(app) as c:
        yield c


def path(purchase_id: PurchaseId) -> str:
    return URLS.for_purchase(purchase_id).removeprefix("https://ebuilder.uz")


@pytest.mark.parametrize("method", ["POST", "GET"])
def test_paid_purchase_notifies_the_buyer(
    client: TestClient,
    confirm: RecordingConfirm,
    telegram: FakeTelegramApi,
    method: str,
) -> None:
    purchase = PurchaseId(uuid4())
    resp = client.request(method, path(purchase), json={"status": "paid", "amount": 1})
    assert (resp.status_code, resp.json()) == (200, {"status": "ok"})
    assert confirm.calls == [purchase]
    [(token, chat_id, text)] = telegram.sent
    assert (token, chat_id) == (TOKEN, 7)
    assert "TEST-0000-0001" in text
    assert "Avatar &lt;3&gt;" in text
    assert "Оплата получена" in text  # the buyer's language


def test_repeated_confirmation_does_not_notify_again(
    client: TestClient, confirm: RecordingConfirm, telegram: FakeTelegramApi
) -> None:
    confirm.outcome = ConfirmationOutcome.ALREADY_PAID
    assert client.post(path(PurchaseId(uuid4()))).status_code == 200
    assert telegram.sent == []


def test_unreachable_buyer_still_acknowledges(
    client: TestClient, telegram: FakeTelegramApi
) -> None:
    telegram.unreachable.add(7)
    assert client.post(path(PurchaseId(uuid4()))).status_code == 200


def test_bad_tokens_are_rejected_before_any_logic(
    client: TestClient, confirm: RecordingConfirm
) -> None:
    purchase = PurchaseId(uuid4())
    prefix = MoviePurchaseWebhookUrls.PATH_PREFIX
    assert client.post(f"{prefix}/{purchase}/forged").status_code == 404
    other = path(PurchaseId(uuid4())).rsplit("/", 1)[1]
    assert client.post(f"{prefix}/{purchase}/{other}").status_code == 404
    assert client.post(f"{prefix}/not-a-uuid/{other}").status_code == 404
    deposit_token = WebhookTokenSigner(b"m" * 32).sign(purchase)  # same key, other purpose
    assert client.post(f"{prefix}/{purchase}/{deposit_token}").status_code == 404
    assert confirm.calls == []


def test_checkout_down_asks_for_a_retry(client: TestClient, confirm: RecordingConfirm) -> None:
    confirm.fail = True
    resp = client.post(path(PurchaseId(uuid4())))
    assert (resp.status_code, resp.json()) == (503, {"status": "retry"})
