from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message
from dishka.integrations.aiogram import FromDishka

from ebuilder.application.users.account import GetAccountSummary, SetLanguage
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import User
from ebuilder.presentation.telegram.platform.callbacks import LanguageCb
from ebuilder.presentation.telegram.platform.keyboards import languages, main_menu
from ebuilder.presentation.telegram.platform.texts import menu_labels, t


async def balance(
    message: Message, user: User, lang: str, summary: FromDishka[GetAccountSummary]
) -> None:
    assert user.id is not None
    account = await summary(user.id)
    text = t(lang, "balance.summary", balance=account.balance)
    if not account.recent:
        text += t(lang, "balance.empty")
    else:
        text += t(lang, "balance.recent_header")
        for entry in account.recent:
            text += t(
                lang,
                "balance.entry",
                sign="+" if entry.amount > 0 else "-",
                amount=_money(abs(entry.amount)),
                kind=t(lang, f"kind.{entry.kind.value}"),
                date=entry.created_at.strftime("%d.%m.%Y") if entry.created_at else "",
            )
    await message.answer(text)


async def choose_language(message: Message, lang: str) -> None:
    await message.answer(t(lang, "language.choose"), reply_markup=languages())


async def set_language(
    query: CallbackQuery,
    callback_data: LanguageCb,
    user: User,
    set_lang: FromDishka[SetLanguage],
) -> None:
    assert user.id is not None
    await set_lang(user.id, callback_data.code)
    await query.answer()
    if query.message is not None:
        await query.message.answer(
            t(callback_data.code, "language.changed"), reply_markup=main_menu(callback_data.code)
        )


def _money(tiyin: int) -> str:
    return Money(tiyin).format_uzs()


def build_router() -> Router:
    """A fresh router per dispatcher: aiogram routers can have only one parent."""
    router = Router(name="platform.account")
    router.message.register(balance, F.text.in_(menu_labels("menu.balance")))
    router.message.register(choose_language, F.text.in_(menu_labels("menu.language")))
    router.callback_query.register(set_language, LanguageCb.filter())
    return router
