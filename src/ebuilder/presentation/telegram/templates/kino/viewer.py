"""End-user side of the movie-code template: codes in, movies out, and buying."""

from __future__ import annotations

from uuid import UUID

import structlog
from aiogram import Bot
from aiogram.filters import CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from dishka.integrations.aiogram import FromDishka

from ebuilder.application.bots.resolve_tenant import TenantBot
from ebuilder.application.tenants.members import JoinBot, JoinCommand
from ebuilder.application.tenants.movie_purchases import (
    ConfirmationOutcome,
    ConfirmMoviePurchase,
    StartMoviePurchase,
    StartPurchaseCommand,
)
from ebuilder.application.tenants.movies import OpenMovie, RedeemAccessCode
from ebuilder.domain.tenants.movies import (
    AccessCodeUsedError,
    InvalidAccessCodeError,
    MovieAlreadyOwnedError,
    MovieId,
    MovieIsFreeError,
    MovieNotFoundError,
    PaymentsNotConfiguredError,
    PaymentsUnavailableError,
    PurchaseId,
    parse_public_code,
)
from ebuilder.presentation.telegram.templates.common import is_owner, language_of
from ebuilder.presentation.telegram.templates.kino.callbacks import BuyCb, CheckCb, WatchCb
from ebuilder.presentation.telegram.templates.kino.render import (
    code_message,
    price_label,
    send_movie,
    t,
)

log = structlog.get_logger(__name__)


async def join_member(join: JoinBot, tenant: TenantBot, message: Message) -> str:
    sender = message.from_user
    assert sender is not None
    result = await join(
        JoinCommand(
            bot_id=tenant.bot_id,
            telegram_user_id=sender.id,
            first_name=sender.first_name,
            username=sender.username,
            language_code=sender.language_code,
        )
    )
    return result.member.language


async def show_movie(
    message: Message, bot: Bot, tenant: TenantBot, open_movie: OpenMovie, code: int, lang: str
) -> None:
    assert message.from_user is not None
    try:
        access = await open_movie(
            tenant.bot_id,
            message.from_user.id,
            code,
            is_owner=is_owner(tenant, message.from_user.id),
        )
    except MovieNotFoundError:
        await message.answer(t(lang, "movie.not_found"))
        return
    movie = access.movie
    if access.unlocked:
        await send_movie(bot, message.chat.id, movie, lang)
        return
    assert movie.id is not None
    price = price_label(lang, movie.price)
    await message.answer(
        t(lang, "movie.locked", title=movie.title, price=price),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=t(lang, "buy", price=price),
                        callback_data=BuyCb(movie_id=movie.id).pack(),
                    )
                ]
            ]
        ),
    )


async def start_with_code(
    message: Message,
    command: CommandObject,
    bot: Bot,
    tenant: TenantBot,
    join: FromDishka[JoinBot],
    open_movie: FromDishka[OpenMovie],
) -> None:
    """Deep link t.me/<bot>?start=125 opens movie 125 straight away."""
    lang = await join_member(join, tenant, message)
    code = parse_public_code(command.args)
    assert code is not None  # guaranteed by the filter
    await show_movie(message, bot, tenant, open_movie, code, lang)


async def public_code(
    message: Message,
    bot: Bot,
    tenant: TenantBot,
    join: FromDishka[JoinBot],
    open_movie: FromDishka[OpenMovie],
) -> None:
    lang = await join_member(join, tenant, message)
    code = parse_public_code(message.text)
    assert code is not None
    await show_movie(message, bot, tenant, open_movie, code, lang)


async def _redeem(
    bot: Bot,
    chat_id: int,
    user_id: int,
    lang: str,
    tenant: TenantBot,
    redeem: RedeemAccessCode,
    code: str,
) -> str | None:
    """Redeem and send the movie; returns an error text, or None on success."""
    try:
        movie = await redeem(tenant.bot_id, user_id, code)
    except InvalidAccessCodeError:
        return t(lang, "code.invalid")
    except AccessCodeUsedError:
        return t(lang, "code.used")
    except MovieNotFoundError:
        return t(lang, "gone")
    await send_movie(bot, chat_id, movie, lang)
    return None


async def access_code(
    message: Message,
    bot: Bot,
    tenant: TenantBot,
    join: FromDishka[JoinBot],
    redeem: FromDishka[RedeemAccessCode],
) -> None:
    assert message.from_user is not None and message.text is not None
    lang = await join_member(join, tenant, message)
    error = await _redeem(
        bot, message.chat.id, message.from_user.id, lang, tenant, redeem, message.text
    )
    if error:
        await message.answer(error)


async def watch(
    callback: CallbackQuery,
    callback_data: WatchCb,
    bot: Bot,
    tenant: TenantBot,
    redeem: FromDishka[RedeemAccessCode],
) -> None:
    lang = language_of(callback.from_user.language_code)
    error = await _redeem(
        bot, callback.from_user.id, callback.from_user.id, lang, tenant, redeem, callback_data.code
    )
    await callback.answer(error or None, show_alert=bool(error))


async def buy(
    callback: CallbackQuery,
    callback_data: BuyCb,
    bot: Bot,
    tenant: TenantBot,
    start: FromDishka[StartMoviePurchase],
) -> None:
    user = callback.from_user
    lang = language_of(user.language_code)
    try:
        invoice = await start(
            StartPurchaseCommand(
                bot_id=tenant.bot_id,
                buyer_telegram_id=user.id,
                movie_id=MovieId(callback_data.movie_id),
                bot_username=tenant.username,
            )
        )
    except (MovieAlreadyOwnedError, MovieIsFreeError) as exc:
        # Bought earlier, or it became free meanwhile: just send it.
        await callback.answer()
        if exc.movie is not None:
            await send_movie(bot, user.id, exc.movie, lang)
        return
    except MovieNotFoundError:
        await callback.answer(t(lang, "gone"), show_alert=True)
        return
    except PaymentsNotConfiguredError:
        await callback.answer(t(lang, "purchase.not_configured"), show_alert=True)
        return
    except PaymentsUnavailableError:
        await callback.answer(t(lang, "purchase.retry"), show_alert=True)
        return
    await callback.answer()
    await bot.send_message(
        user.id,
        t(lang, "purchase.invoice", title=invoice.title, price=invoice.amount.format_uzs()),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=t(lang, "pay"), url=invoice.pay_url)],
                [
                    InlineKeyboardButton(
                        text=t(lang, "check"),
                        callback_data=CheckCb(purchase=invoice.purchase_id.hex).pack(),
                    )
                ],
            ]
        ),
    )


async def check_payment(
    callback: CallbackQuery,
    callback_data: CheckCb,
    bot: Bot,
    confirm: FromDishka[ConfirmMoviePurchase],
) -> None:
    lang = language_of(callback.from_user.language_code)
    try:
        purchase_id = PurchaseId(UUID(hex=callback_data.purchase))
    except ValueError:
        await callback.answer()
        return
    try:
        result = await confirm(purchase_id, requester=callback.from_user.id)
    except PaymentsUnavailableError:
        await callback.answer(t(lang, "purchase.retry"), show_alert=True)
        return
    match result.outcome:
        case ConfirmationOutcome.PAID_NOW | ConfirmationOutcome.ALREADY_PAID if result.code:
            await callback.answer()
            text, markup = code_message(lang, result.title, result.code)
            await bot.send_message(callback.from_user.id, text, reply_markup=markup)
        case ConfirmationOutcome.CANCELED:
            await callback.answer(t(lang, "purchase.canceled"), show_alert=True)
        case ConfirmationOutcome.STILL_PENDING | ConfirmationOutcome.NOT_READY:
            await callback.answer(t(lang, "purchase.pending"), show_alert=True)
        case _:
            log.warning("movie.check_unexpected", outcome=result.outcome.value)
            await callback.answer(t(lang, "purchase.retry"), show_alert=True)


async def welcome(message: Message, tenant: TenantBot, join: FromDishka[JoinBot]) -> None:
    lang = await join_member(join, tenant, message)
    assert message.from_user is not None
    await message.answer(t(lang, "welcome", name=message.from_user.first_name))


async def hint(message: Message, tenant: TenantBot, join: FromDishka[JoinBot]) -> None:
    lang = await join_member(join, tenant, message)
    await message.answer(t(lang, "hint"))
