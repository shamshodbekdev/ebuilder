"""Regression: handlers fed via webhook must get their Dishka dependencies.

``setup_dishka(auto_inject=True)`` injects only on the dispatcher's startup event, which never
fires in webhook mode. This test feeds an update without any startup and expects injection.
"""

from __future__ import annotations

from aiogram import Router
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, Update
from dishka import Provider, Scope, make_async_container, provide
from dishka.integrations.aiogram import FromDishka

from ebuilder.presentation.telegram.setup import build_tenant_dispatchers
from tests.telegram_harness import recording_bot


class Greeting(str):
    pass


async def test_webhook_fed_handlers_receive_dependencies() -> None:
    received: list[str] = []

    def make_router() -> Router:
        router = Router()

        async def handler(message: Message, greeting: FromDishka[Greeting]) -> None:
            received.append(f"{greeting}:{message.text}")

        router.message.register(handler)
        return router

    class P(Provider):
        @provide(scope=Scope.REQUEST)
        def greeting(self) -> Greeting:
            return Greeting("hello")

    container = make_async_container(P())
    dispatcher = build_tenant_dispatchers(container, MemoryStorage(), {"demo": make_router})["demo"]
    bot = recording_bot()
    update = Update.model_validate(
        {
            "update_id": 1,
            "message": {
                "message_id": 1,
                "date": 0,
                "chat": {"id": 1, "type": "private"},
                "from": {"id": 1, "is_bot": False, "first_name": "A"},
                "text": "hi",
            },
        },
        context={"bot": bot},
    )
    await dispatcher.feed_update(bot, update)  # note: no emit_startup()
    await container.close()
    assert received == ["hello:hi"]
