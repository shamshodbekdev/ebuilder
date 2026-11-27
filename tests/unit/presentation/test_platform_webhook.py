from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

from ebuilder.application.ports.telegram import InvalidBotTokenError
from ebuilder.di import build_container
from ebuilder.presentation.api.app import create_app
from ebuilder.presentation.telegram.platform.runtime import PlatformBot
from tests.fakes import FakeTelegramApi
from tests.telegram_harness import recording_bot

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ebuilder.config import Settings

SECRET = "p" * 40


class RecordingPlatform:
    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []
        self._real = PlatformBot(None, recording_bot(), secret=SECRET, token="1:x")  # type: ignore[arg-type]

    def verify(self, presented: str | None) -> bool:
        return self._real.verify(presented)

    async def handle(self, payload: dict[str, Any]) -> None:
        self.updates.append(payload)

    async def close(self) -> None:
        return None


@pytest.fixture
def platform() -> RecordingPlatform:
    return RecordingPlatform()


@pytest.fixture
def client(settings: Settings, platform: RecordingPlatform) -> Iterator[TestClient]:
    async def factory(_: object) -> RecordingPlatform:
        return platform

    app = create_app(build_container(settings), settings, platform_bot_factory=factory)  # type: ignore[arg-type]
    with TestClient(app) as c:
        yield c


def test_platform_route_takes_precedence_over_tenant_route(
    client: TestClient, platform: RecordingPlatform
) -> None:
    resp = client.post(
        "/webhook/platform",
        json={"update_id": 7},
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRET},
    )
    assert resp.status_code == 200
    assert platform.updates == [{"update_id": 7}]


@pytest.mark.parametrize("headers", [{}, {"X-Telegram-Bot-Api-Secret-Token": "wrong"}])
def test_platform_route_requires_secret(
    client: TestClient, platform: RecordingPlatform, headers: dict[str, str]
) -> None:
    assert client.post("/webhook/platform", json={}, headers=headers).status_code == 401
    assert platform.updates == []


def test_platform_route_absent_without_platform_bot(settings: Settings) -> None:
    with TestClient(create_app(build_container(settings), settings)) as c:
        assert c.post("/webhook/platform", json={}).status_code == 404


async def test_register_webhook_targets_platform_path() -> None:
    api = FakeTelegramApi()
    bot = PlatformBot(None, recording_bot(), secret=SECRET, token="1:x")  # type: ignore[arg-type]
    assert await bot.register_webhook(api, "https://ebuilder.uz/")
    assert api.webhooks["1:x"] == {
        "url": "https://ebuilder.uz/webhook/platform",
        "secret_token": SECRET,
        "allowed_updates": ["message", "callback_query"],
    }


async def test_register_webhook_failure_is_not_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeTelegramApi()

    async def reject(*args: object, **kwargs: object) -> None:
        raise InvalidBotTokenError

    monkeypatch.setattr(api, "set_webhook", reject)
    bot = PlatformBot(None, recording_bot(), secret=SECRET, token="1:x")  # type: ignore[arg-type]
    assert await bot.register_webhook(api, "https://ebuilder.uz") is False
