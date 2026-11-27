from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from ebuilder.domain.users.entities import User
from ebuilder.presentation.telegram.platform.keyboards import main_menu
from ebuilder.presentation.telegram.platform.texts import t


async def start(message: Message, user: User, lang: str, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        t(lang, "start.welcome", name=user.first_name), reply_markup=main_menu(lang)
    )


async def cancel(message: Message, lang: str, state: FSMContext) -> None:
    await state.clear()
    await message.answer(t(lang, "cancel"), reply_markup=main_menu(lang))


def build_router() -> Router:
    """A fresh router per dispatcher: aiogram routers can have only one parent."""
    router = Router(name="platform.start")
    router.message.register(start, CommandStart())
    router.message.register(cancel, Command("cancel"))
    router.message.register(cancel, F.text.casefold() == "/bekor")
    return router
