from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from dishka import Provider, Scope, provide
from fastapi.testclient import TestClient

from ebuilder.application.bots.resolve_tenant import ResolveTenantBot, TenantBot
from ebuilder.application.bots.webhooks import BotWebhooks
from ebuilder.di import build_container
from ebuilder.presentation.api.app import create_app
from ebuilder.presentation.telegram.tenant_runtime import TenantOutcome

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from ebuilder.config import Settings

HOOKS = BotWebhooks("https://ebuilder.uz", b"w" * 32)
WEBHOOK_ID = "abcdefghijklmnopqrstuvwx"


class RecordingRuntime:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.resolvers_built = 0

    async def handle(
        self,
        webhook_id: str,
        payload: dict[str, Any],
        resolve: Callable[[str], Awaitable[TenantBot | None]],
    ) -> TenantOutcome:
        self.calls.append((webhook_id, payload))
        return TenantOutcome.PROCESSED

    async def close(self) -> None:
        return None


@pytest.fixture
def runtime() -> RecordingRuntime:
    return RecordingRuntime()


@pytest.fixture
def client(settings: Settings, runtime: RecordingRuntime) -> Iterator[TestClient]:
    class FakeProvider(Provider):
        @provide(scope=Scope.APP)
        def hooks(self) -> BotWebhooks:
            return HOOKS

        @provide(scope=Scope.REQUEST)
        def resolve(self) -> ResolveTenantBot:
            runtime.resolvers_built += 1
            return object()  # type: ignore[return-value]  # the fake runtime never calls it

    async def factory(_: object) -> RecordingRuntime:
        return runtime

    app = create_app(
        build_container(settings, FakeProvider()),
        settings,
        tenant_runtime_factory=factory,  # type: ignore[arg-type]
    )
    with TestClient(app) as c:
        yield c


def post(client: TestClient, body: Any, secret: str | None, raw: bytes | None = None) -> Any:
    headers = {"X-Telegram-Bot-Api-Secret-Token": secret} if secret is not None else {}
    if raw is not None:
        return client.post(f"/webhook/{WEBHOOK_ID}", content=raw, headers=headers)
    return client.post(f"/webhook/{WEBHOOK_ID}", json=body, headers=headers)


def test_valid_secret_feeds_update(client: TestClient, runtime: RecordingRuntime) -> None:
    resp = post(client, {"update_id": 1}, HOOKS.secret(WEBHOOK_ID))
    assert resp.status_code == 200
    assert runtime.calls == [(WEBHOOK_ID, {"update_id": 1})]


@pytest.mark.parametrize("secret", [None, "", "wrong", HOOKS.secret("another-webhook-id-xyz")])
def test_bad_secret_is_rejected_before_any_processing(
    client: TestClient, runtime: RecordingRuntime, secret: str | None
) -> None:
    assert post(client, {"update_id": 1}, secret).status_code == 401
    assert runtime.calls == []
    assert runtime.resolvers_built == 0  # no unit of work created for forged requests


def test_malformed_and_oversized_bodies(client: TestClient, runtime: RecordingRuntime) -> None:
    secret = HOOKS.secret(WEBHOOK_ID)
    assert post(client, None, secret, raw=b"not json").status_code == 400
    assert post(client, [1, 2], secret).status_code == 400
    assert post(client, None, secret, raw=b"{" + b" " * 1_000_001 + b"}").status_code == 413
    assert runtime.calls == []
