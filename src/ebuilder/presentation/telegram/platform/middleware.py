from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

from ebuilder.application.users.register_user import RegisterUser, TelegramProfile
from ebuilder.presentation.telegram.platform.texts import t

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from aiogram.types import TelegramObject


class UserMiddleware(BaseMiddleware):
    """Register/refresh the sender and expose it to handlers as ``user``; stop banned users."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        sender = event.from_user if isinstance(event, Message | CallbackQuery) else None
        if sender is None or sender.is_bot:
            return None
        register = await data["dishka_container"].get(RegisterUser)
        user = await register(
            TelegramProfile(
                telegram_id=sender.id,
                first_name=sender.first_name,
                username=sender.username,
                language_code=sender.language_code,
            )
        )
        if user.is_banned:
            text = t(user.language, "error.user_banned")
            if isinstance(event, Message):
                await event.answer(text)
            elif isinstance(event, CallbackQuery):
                await event.answer(text, show_alert=True)
            return None
        data["user"] = user
        data["lang"] = user.language
        return await handler(event, data)
