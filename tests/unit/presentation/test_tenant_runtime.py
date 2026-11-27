from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

import fakeredis.aioredis
import pytest
from aiogram import Dispatcher, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.fsm.storage.base import StorageKey

from ebuilder.application.bots.resolve_tenant import TenantBot
from ebuilder.di import RedisProvider
from ebuilder.domain.bots.entities import BotId
from ebuilder.presentation.telegram.tenant_runtime import TenantOutcome, TenantRuntime

if TYPE_CHECKING:
    from aiogram.types import Message


def tenant(template: str = "echo", token: str = "111111:" + "A" * 35) -> TenantBot:
    return TenantBot(
        bot_id=BotId(uuid4()),
        webhook_id="w" * 24,
        template_code=template,
        telegram_bot_id=111111,
        username="echo_bot",
        owner_telegram_id=99,
        token=token,
    )


def update(text: str = "hi", update_id: int = 1) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 0,
            "chat": {"id": 5, "type": "private"},
            "from": {"id": 5, "is_bot": False, "first_name": "A"},
            "text": text,
        },
    }


class Resolver:
    def __init__(self, result: TenantBot | None) -> None:
        self.result = result
        self.calls = 0

    async def __call__(self, webhook_id: str) -> TenantBot | None:
        self.calls += 1
        return self.result


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def seen() -> list[tuple[str, str | None]]:
    return []


@pytest.fixture
def runtime(seen: list[tuple[str, str | None]]) -> TenantRuntime:
    def make(code: str) -> Dispatcher:
        router = Router()

        @router.message()
        async def handle(message: Message, tenant: TenantBot) -> None:
            if message.text == "boom":
                raise RuntimeError("template bug")
            seen.append((tenant.template_code, message.text))

        dp = Dispatcher()
        dp.include_router(router)
        return dp

    return TenantRuntime(
        {"echo": make("echo"), "other": make("other")},
        AiohttpSession(),
        cache_ttl_seconds=60,
        max_cached_bots=2,
        clock=FakeTime(),
    )


async def test_update_is_routed_to_its_template_with_tenant_context(
    runtime: TenantRuntime, seen: list[tuple[str, str | None]]
) -> None:
    assert await runtime.handle("w1", update("hello"), Resolver(tenant("other"))) is (
        TenantOutcome.PROCESSED
    )
    assert seen == [("other", "hello")]


async def test_lookups_are_cached_including_negative_results(runtime: TenantRuntime) -> None:
    hit, miss = Resolver(tenant()), Resolver(None)
    for i in range(3):
        await runtime.handle("w1", update(update_id=i + 1), hit)
        assert await runtime.handle("w2", update(update_id=i + 1), miss) is TenantOutcome.IGNORED
    assert (hit.calls, miss.calls) == (1, 1)


async def test_cache_expires_and_token_change_builds_new_bot(runtime: TenantRuntime) -> None:
    clock: FakeTime = runtime._clock  # type: ignore[assignment]
    resolver = Resolver(tenant())
    await runtime.handle("w1", update(), resolver)
    first_bot = runtime._cache["w1"].bot

    clock.now += 61
    await runtime.handle("w1", update(update_id=2), resolver)
    assert resolver.calls == 2
    assert runtime._cache["w1"].bot is first_bot  # same token: Bot object reused

    clock.now += 61
    resolver.result = tenant(token="111111:" + "B" * 35)  # owner rotated the token
    await runtime.handle("w1", update(update_id=3), resolver)
    assert runtime._cache["w1"].bot is not first_bot


async def test_invalidate_forces_fresh_lookup(runtime: TenantRuntime) -> None:
    resolver = Resolver(tenant())
    await runtime.handle("w1", update(), resolver)
    runtime.invalidate("w1")
    await runtime.handle("w1", update(update_id=2), resolver)
    assert resolver.calls == 2


async def test_cache_is_bounded(runtime: TenantRuntime) -> None:
    for wid in ("a", "b", "c"):
        await runtime.handle(wid, update(), Resolver(tenant()))
    assert list(runtime._cache) == ["b", "c"]


async def test_failure_modes_are_contained(runtime: TenantRuntime) -> None:
    assert await runtime.handle("w1", update(), Resolver(tenant("unregistered"))) is (
        TenantOutcome.NO_TEMPLATE
    )
    assert await runtime.handle("w2", {"update_id": "x"}, Resolver(tenant())) is (
        TenantOutcome.INVALID_UPDATE
    )
    assert await runtime.handle("w3", update("boom"), Resolver(tenant())) is (
        TenantOutcome.HANDLER_ERROR
    )


def test_fsm_keys_include_bot_id_so_tenants_never_share_state() -> None:
    storage = RedisProvider().fsm_storage(fakeredis.aioredis.FakeRedis())
    key_a = StorageKey(bot_id=1, chat_id=5, user_id=5)
    key_b = StorageKey(bot_id=2, chat_id=5, user_id=5)
    builder = storage.key_builder  # type: ignore[attr-defined]
    assert builder.build(key_a, "state") != builder.build(key_b, "state")
