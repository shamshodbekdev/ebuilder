"""Feedback template handlers.

Users press "Write a message", which enters the ``FeedbackForm.writing`` state; their next
valid message is relayed to the owner. The owner answers by replying to the relayed copy,
and blocks or unblocks a sender by replying ``/block`` or ``/unblock`` to it.
"""

from __future__ import annotations

import math

import structlog
from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, ReplyKeyboardMarkup, ReplyParameters
from dishka.integrations.aiogram import FromDishka

from ebuilder.application.bots.resolve_tenant import TenantBot
from ebuilder.application.tenants.feedback import (
    AcceptFeedback,
    AcceptFeedbackCommand,
    FindFeedbackByOwnerMessage,
    GetFeedbackOverview,
    MarkFeedbackAnswered,
    RecordFeedbackDelivery,
)
from ebuilder.application.tenants.members import JoinBot, JoinCommand, SetMemberBlocked
from ebuilder.domain.shared.errors import NotFoundError
from ebuilder.domain.tenants.feedback import FeedbackRateLimitedError, FeedbackSenderBlockedError
from ebuilder.presentation.telegram.templates.common import (
    UNREACHABLE,
    is_owner,
    labels,
    language_of,
    reply_keyboard,
    translate,
)
from ebuilder.presentation.telegram.templates.feedback.content import (
    MAX_CAPTION,
    MAX_TEXT,
    RELAY_ERRORS,
    check,
    relay_to_owner,
)
from ebuilder.presentation.telegram.templates.feedback.texts import TEXTS

log = structlog.get_logger(__name__)


class FeedbackForm(StatesGroup):
    writing = State()


def t(lang: str, key: str, **values: object) -> str:
    return translate(TEXTS, lang, key, **values)


def user_menu(lang: str) -> ReplyKeyboardMarkup:
    return reply_keyboard([[t(lang, "menu.write")]])


def owner_menu(lang: str) -> ReplyKeyboardMarkup:
    return reply_keyboard([[t(lang, "menu.stats")]])


def _lang(message: Message) -> str:
    return language_of(message.from_user.language_code if message.from_user else None)


def from_owner(message: Message, tenant: TenantBot) -> bool:
    return is_owner(tenant, message.from_user.id if message.from_user else None)


async def _join(join: JoinBot, tenant: TenantBot, message: Message) -> str:
    """Record the member (idempotent) and return their language."""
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


async def start(
    message: Message, state: FSMContext, tenant: TenantBot, join: FromDishka[JoinBot]
) -> None:
    await state.clear()
    lang = await _join(join, tenant, message)
    if from_owner(message, tenant):
        await message.answer(t(lang, "owner.welcome"), reply_markup=owner_menu(lang))
        return
    assert message.from_user is not None
    await message.answer(
        t(lang, "welcome", name=message.from_user.first_name), reply_markup=user_menu(lang)
    )


async def begin(
    message: Message, state: FSMContext, tenant: TenantBot, join: FromDishka[JoinBot]
) -> None:
    lang = await _join(join, tenant, message)
    if from_owner(message, tenant):
        await message.answer(t(lang, "owner.welcome"), reply_markup=owner_menu(lang))
        return
    await state.set_state(FeedbackForm.writing)
    await message.answer(t(lang, "ask"), reply_markup=reply_keyboard([[t(lang, "menu.cancel")]]))


async def cancel(message: Message, state: FSMContext, tenant: TenantBot) -> None:
    await state.clear()
    lang = _lang(message)
    menu = owner_menu(lang) if from_owner(message, tenant) else user_menu(lang)
    await message.answer(t(lang, "cancelled"), reply_markup=menu)


async def submit(
    message: Message,
    state: FSMContext,
    bot: Bot,
    tenant: TenantBot,
    accept: FromDishka[AcceptFeedback],
    record: FromDishka[RecordFeedbackDelivery],
) -> None:
    assert message.from_user is not None
    lang = _lang(message)
    rejection = check(message)
    if rejection is not None:  # stay in the writing state so the user can try again
        await message.answer(t(lang, rejection.value, text=MAX_TEXT, caption=MAX_CAPTION))
        return
    try:
        feedback = await accept(
            AcceptFeedbackCommand(tenant.bot_id, message.from_user.id, message.message_id)
        )
    except NotFoundError:
        await state.clear()
        await message.answer(t(lang, "error.restart"))
        return
    except FeedbackSenderBlockedError:
        await state.clear()
        await message.answer(t(lang, "error.blocked"), reply_markup=user_menu(lang))
        return
    except FeedbackRateLimitedError as exc:
        await state.clear()
        minutes = max(1, math.ceil(exc.retry_after.total_seconds() / 60))
        await message.answer(
            t(lang, "error.rate_limited", minutes=minutes), reply_markup=user_menu(lang)
        )
        return
    if feedback is None or feedback.id is None:
        return  # a redelivered update: the first delivery already handled it
    await state.clear()
    try:
        owner_message_id = await relay_to_owner(bot, tenant.owner_telegram_id, message)
    except RELAY_ERRORS as exc:
        log.warning("feedback.owner_unreachable", bot_id=str(tenant.bot_id), error=str(exc))
        await record(feedback.id, None)
        await message.answer(t(lang, "error.unavailable"), reply_markup=user_menu(lang))
        return
    await record(feedback.id, owner_message_id)
    await message.answer(t(lang, "sent"), reply_markup=user_menu(lang))


async def owner_block(
    message: Message,
    tenant: TenantBot,
    find: FromDishka[FindFeedbackByOwnerMessage],
    set_blocked: FromDishka[SetMemberBlocked],
) -> None:
    assert message.reply_to_message is not None
    assert message.text is not None
    lang = _lang(message)
    target = await find(tenant.bot_id, message.reply_to_message.message_id)
    if target is None:
        await message.answer(t(lang, "owner.not_feedback"))
        return
    blocking = message.text.split(maxsplit=1)[0].split("@")[0].lower() == "/block"
    changed = await set_blocked(tenant.bot_id, target.sender_telegram_id, blocked=blocking)
    key = {
        (True, True): "owner.blocked",
        (True, False): "owner.already_blocked",
        (False, True): "owner.unblocked",
        (False, False): "owner.not_blocked",
    }[(blocking, changed)]
    await message.answer(t(lang, key))


async def owner_reply(
    message: Message,
    bot: Bot,
    tenant: TenantBot,
    find: FromDishka[FindFeedbackByOwnerMessage],
    answered: FromDishka[MarkFeedbackAnswered],
) -> None:
    assert message.reply_to_message is not None
    lang = _lang(message)
    target = await find(tenant.bot_id, message.reply_to_message.message_id)
    if target is None or target.id is None:
        await message.answer(t(lang, "owner.not_feedback"))
        return
    try:
        await bot.copy_message(
            target.sender_telegram_id,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
            reply_parameters=ReplyParameters(
                message_id=target.sender_message_id, allow_sending_without_reply=True
            ),
        )
    except UNREACHABLE:
        await message.answer(t(lang, "owner.user_unreachable"))
        return
    except RELAY_ERRORS as exc:
        log.warning("feedback.reply_failed", bot_id=str(tenant.bot_id), error=str(exc))
        await message.answer(t(lang, "owner.reply_failed"))
        return
    await answered(target.id)
    await message.answer(t(lang, "owner.replied"))


async def owner_stats(
    message: Message, tenant: TenantBot, overview: FromDishka[GetFeedbackOverview]
) -> None:
    lang = _lang(message)
    numbers = await overview(tenant.bot_id)
    await message.answer(
        t(
            lang,
            "stats",
            members=numbers.members,
            total=numbers.total,
            day=numbers.last_24h,
            unanswered=numbers.unanswered,
        ),
        reply_markup=owner_menu(lang),
    )


async def fallback(message: Message, tenant: TenantBot, join: FromDishka[JoinBot]) -> None:
    lang = await _join(join, tenant, message)
    if from_owner(message, tenant):
        await message.answer(t(lang, "owner.welcome"), reply_markup=owner_menu(lang))
    else:
        await message.answer(t(lang, "hint"), reply_markup=user_menu(lang))


def build_router() -> Router:
    router = Router(name="template.feedback")
    private = F.chat.type == "private"
    reg = router.message.register
    # Order matters: commands and owner actions win over the writing state.
    reg(start, CommandStart(), private)
    reg(owner_block, Command("block", "unblock"), F.reply_to_message, from_owner, private)
    reg(owner_reply, F.reply_to_message, from_owner, private)
    reg(owner_stats, F.text.in_(labels(TEXTS, "menu.stats")), from_owner, private)
    reg(cancel, Command("cancel"), private)
    reg(cancel, F.text.in_(labels(TEXTS, "menu.cancel")), private)
    reg(begin, F.text.in_(labels(TEXTS, "menu.write")), private)
    reg(submit, StateFilter(FeedbackForm.writing), private)
    reg(fallback, private)
    return router
