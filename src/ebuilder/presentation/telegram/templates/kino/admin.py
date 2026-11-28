"""Owner side of the movie-code template: the admin panel.

Every handler here is registered behind ``from_owner``; on top of that, each use case scopes
movie ids to the tenant bot, so a forged callback can never reach another bot's movies.
"""

from __future__ import annotations

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardMarkup,
)
from dishka.integrations.aiogram import FromDishka

from ebuilder.application.bots.resolve_tenant import TenantBot
from ebuilder.application.tenants.members import JoinBot
from ebuilder.application.tenants.movies import (
    AddMovie,
    AddMovieCommand,
    GetMovieStats,
)
from ebuilder.application.tenants.payment_accounts import GetPaymentAccount, SetCheckoutKey
from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.tenants.movies import (
    MAX_TITLE,
    MediaKind,
)
from ebuilder.presentation.telegram.templates.common import (
    is_owner,
    labels,
    language_of,
    reply_keyboard,
)
from ebuilder.presentation.telegram.templates.kino.callbacks import (
    PaymentsCb,
)
from ebuilder.presentation.telegram.templates.kino.render import (
    parse_price,
    price_bounds,
    t,
)
from ebuilder.presentation.telegram.templates.kino.texts import TEXTS
from ebuilder.presentation.telegram.templates.kino.viewer import join_member

log = structlog.get_logger(__name__)


class AddMovieForm(StatesGroup):
    media = State()
    title = State()
    price = State()


class PriceForm(StatesGroup):
    amount = State()


class CodesForm(StatesGroup):
    count = State()


class KeyForm(StatesGroup):
    key = State()


def from_owner(message: Message, tenant: TenantBot) -> bool:
    return is_owner(tenant, message.from_user.id if message.from_user else None)


def from_owner_cb(callback: CallbackQuery, tenant: TenantBot) -> bool:
    return is_owner(tenant, callback.from_user.id)


def lang_of(event: Message | CallbackQuery) -> str:
    user = event.from_user
    return language_of(user.language_code if user else None)


def admin_menu(lang: str) -> ReplyKeyboardMarkup:
    return reply_keyboard(
        [
            [t(lang, "admin.add"), t(lang, "admin.list")],
            [t(lang, "admin.payments"), t(lang, "admin.stats")],
        ]
    )


def cancel_menu(lang: str, *, free: bool = False) -> ReplyKeyboardMarkup:
    row = [t(lang, "admin.free")] if free else []
    return reply_keyboard([[*row, t(lang, "admin.cancel")]])


def is_free_label(text: str | None) -> bool:
    return text in labels(TEXTS, "admin.free")


# ---------------------------------------------------------------- entry points


async def admin_start(
    message: Message, state: FSMContext, tenant: TenantBot, join: FromDishka[JoinBot]
) -> None:
    await state.clear()
    lang = await join_member(join, tenant, message)
    await message.answer(t(lang, "admin.welcome"), reply_markup=admin_menu(lang))


async def cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    lang = lang_of(message)
    await message.answer(t(lang, "admin.cancelled"), reply_markup=admin_menu(lang))


# ---------------------------------------------------------------- adding a movie


async def add_begin(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AddMovieForm.media)
    lang = lang_of(message)
    await message.answer(t(lang, "add.media"), reply_markup=cancel_menu(lang))


async def add_media(message: Message, state: FSMContext) -> None:
    lang = lang_of(message)
    if message.video is not None:
        file_id, kind = message.video.file_id, MediaKind.VIDEO
    elif message.document is not None:
        file_id, kind = message.document.file_id, MediaKind.DOCUMENT
    else:
        await message.answer(t(lang, "add.media_wrong"))
        return
    await state.update_data(file_id=file_id, kind=kind.value)
    await state.set_state(AddMovieForm.title)
    await message.answer(t(lang, "add.title"))


async def add_title(message: Message, state: FSMContext) -> None:
    lang = lang_of(message)
    title = (message.text or "").strip()
    if not 1 <= len(title) <= MAX_TITLE:
        await message.answer(t(lang, "add.title_wrong"))
        return
    await state.update_data(title=title)
    await state.set_state(AddMovieForm.price)
    await message.answer(
        t(lang, "add.price", **price_bounds()), reply_markup=cancel_menu(lang, free=True)
    )


async def add_price(
    message: Message, state: FSMContext, tenant: TenantBot, add: FromDishka[AddMovie]
) -> None:
    lang = lang_of(message)
    try:
        price = None if is_free_label(message.text) else parse_price(message.text)
    except ValidationError:
        await message.answer(t(lang, "add.price_wrong", **price_bounds()))
        return
    data = await state.get_data()
    await state.clear()
    movie = await add(
        AddMovieCommand(
            bot_id=tenant.bot_id,
            title=str(data["title"]),
            file_id=str(data["file_id"]),
            media_kind=MediaKind(str(data["kind"])),
            price=price,
        )
    )
    await message.answer(t(lang, "add.done", code=movie.code), reply_markup=admin_menu(lang))


# ---------------------------------------------------------------- payments and stats


async def payments_menu(
    message: Message, state: FSMContext, tenant: TenantBot, account: FromDishka[GetPaymentAccount]
) -> None:
    await state.clear()
    lang = lang_of(message)
    current = await account(tenant.bot_id)
    rows = [
        [
            InlineKeyboardButton(
                text=t(lang, "payments.set"), callback_data=PaymentsCb(action="set").pack()
            )
        ]
    ]
    if current is None:
        text = t(lang, "payments.status_off")
    else:
        text = t(lang, "payments.status_on", fingerprint=current.key_fingerprint[-6:])
        rows.append(
            [
                InlineKeyboardButton(
                    text=t(lang, "payments.remove"),
                    callback_data=PaymentsCb(action="remove").pack(),
                )
            ]
        )
    await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


async def payments_action(
    callback: CallbackQuery,
    callback_data: PaymentsCb,
    state: FSMContext,
    bot: Bot,
    tenant: TenantBot,
    set_key: FromDishka[SetCheckoutKey],
) -> None:
    lang = lang_of(callback)
    await callback.answer()
    if callback_data.action == "remove":
        await set_key(tenant.bot_id, None)
        if isinstance(callback.message, Message):
            await callback.message.edit_text(t(lang, "payments.removed"))
        return
    await state.set_state(KeyForm.key)
    await bot.send_message(
        callback.from_user.id, t(lang, "payments.ask"), reply_markup=cancel_menu(lang)
    )


async def key_input(
    message: Message,
    state: FSMContext,
    bot: Bot,
    tenant: TenantBot,
    set_key: FromDishka[SetCheckoutKey],
) -> None:
    lang = lang_of(message)
    try:  # the key must not stay visible in the chat history
        await bot.delete_message(message.chat.id, message.message_id)
    except TelegramBadRequest:
        log.warning("movie.key_message_not_deleted", bot_id=str(tenant.bot_id))
    try:
        account = await set_key(tenant.bot_id, message.text or "")
    except ValidationError:
        await message.answer(t(lang, "payments.bad_key"))
        return
    await state.clear()
    assert account is not None
    await message.answer(
        t(lang, "payments.saved", fingerprint=account.key_fingerprint[-6:]),
        reply_markup=admin_menu(lang),
    )


async def stats(
    message: Message, state: FSMContext, tenant: TenantBot, movie_stats: FromDishka[GetMovieStats]
) -> None:
    await state.clear()
    lang = lang_of(message)
    numbers = await movie_stats(tenant.bot_id)
    await message.answer(
        t(
            lang,
            "stats",
            movies=numbers.movies,
            members=numbers.members,
            redeemed=numbers.redeemed,
            paid=numbers.paid,
            revenue=numbers.revenue.format_uzs(),
        ),
        reply_markup=admin_menu(lang),
    )


async def owner_fallback(message: Message, tenant: TenantBot, join: FromDishka[JoinBot]) -> None:
    lang = await join_member(join, tenant, message)
    await message.answer(t(lang, "admin.welcome"), reply_markup=admin_menu(lang))
