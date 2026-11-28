from __future__ import annotations

from urllib.parse import quote

import structlog
from aiogram import Bot, F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardMarkup,
)
from dishka.integrations.aiogram import FromDishka

from ebuilder.application.bots.resolve_tenant import TenantBot
from ebuilder.application.tenants.members import JoinBot, JoinCommand, JoinResult
from ebuilder.application.tenants.referral import (
    GetAudienceStats,
    GetInvitedCount,
    GetLeaderboard,
)
from ebuilder.domain.tenants.members import referral_payload
from ebuilder.presentation.telegram.templates.common import (
    UNREACHABLE,
    is_owner,
    labels,
    language_of,
    reply_keyboard,
    translate,
)
from ebuilder.presentation.telegram.templates.referral.texts import TEXTS

log = structlog.get_logger(__name__)

_MEDALS = ("🥇", "🥈", "🥉")


def t(lang: str, key: str, **values: object) -> str:
    return translate(TEXTS, lang, key, **values)


def menu(lang: str, *, owner: bool) -> ReplyKeyboardMarkup:
    rows = [[t(lang, "menu.link"), t(lang, "menu.top")]]
    if owner:
        rows.append([t(lang, "menu.stats")])
    return reply_keyboard(rows)


async def _join(
    join: JoinBot, tenant: TenantBot, message: Message, payload: str | None
) -> JoinResult:
    sender = message.from_user
    assert sender is not None
    return await join(
        JoinCommand(
            bot_id=tenant.bot_id,
            telegram_user_id=sender.id,
            first_name=sender.first_name,
            username=sender.username,
            language_code=sender.language_code,
            start_payload=payload,
        )
    )


async def start(
    message: Message,
    command: CommandObject,
    bot: Bot,
    tenant: TenantBot,
    join: FromDishka[JoinBot],
    invited: FromDishka[GetInvitedCount],
) -> None:
    result = await _join(join, tenant, message, command.args)
    lang = result.member.language
    owner = is_owner(tenant, result.member.telegram_user_id)
    await message.answer(
        t(lang, "welcome", name=result.member.first_name), reply_markup=menu(lang, owner=owner)
    )
    if result.credited_referrer is not None:
        count = await invited(tenant.bot_id, result.credited_referrer)
        try:
            await bot.send_message(
                result.credited_referrer,
                t(lang, "new_referral", name=result.member.first_name, count=count),
            )
        except UNREACHABLE:
            log.info("referral.referrer_unreachable", bot_id=str(tenant.bot_id))


async def my_link(
    message: Message,
    tenant: TenantBot,
    join: FromDishka[JoinBot],
    invited: FromDishka[GetInvitedCount],
) -> None:
    result = await _join(join, tenant, message, None)
    lang = result.member.language
    link = (
        f"https://t.me/{tenant.username}?start={referral_payload(result.member.telegram_user_id)}"
    )
    count = await invited(tenant.bot_id, result.member.telegram_user_id)
    share = f"https://t.me/share/url?url={quote(link)}&text={quote(t(lang, 'share_text'))}"
    await message.answer(
        t(lang, "link", link=link, count=count),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=t(lang, "share"), url=share)]]
        ),
    )


async def leaderboard(message: Message, tenant: TenantBot, top: FromDishka[GetLeaderboard]) -> None:
    lang = language_of(message.from_user.language_code if message.from_user else None)
    ranks = await top(tenant.bot_id)
    if not ranks:
        await message.answer(t(lang, "top.empty"))
        return
    text = t(lang, "top.header")
    for place, rank in enumerate(ranks, start=1):
        marker = _MEDALS[place - 1] if place <= len(_MEDALS) else f"{place}."
        text += t(lang, "top.row", place=marker, name=rank.first_name, count=rank.invited)
    await message.answer(text)


async def owner_stats(
    message: Message, tenant: TenantBot, stats: FromDishka[GetAudienceStats]
) -> None:
    sender = message.from_user
    if sender is None or not is_owner(tenant, sender.id):
        return
    lang = language_of(sender.language_code)
    audience = await stats(tenant.bot_id)
    text = t(lang, "stats", total=audience.total, day=audience.last_24h)
    if audience.top:
        text += t(lang, "stats.top")
        for place, rank in enumerate(audience.top, start=1):
            text += t(
                lang, "top.row", place=_MEDALS[place - 1], name=rank.first_name, count=rank.invited
            )
    await message.answer(text)


async def fallback(message: Message, tenant: TenantBot, join: FromDishka[JoinBot]) -> None:
    result = await _join(join, tenant, message, None)
    lang = result.member.language
    await message.answer(
        t(lang, "welcome", name=result.member.first_name),
        reply_markup=menu(lang, owner=is_owner(tenant, result.member.telegram_user_id)),
    )


def build_router() -> Router:
    router = Router(name="template.referral")
    private = F.chat.type == "private"
    router.message.register(start, CommandStart(), private)
    router.message.register(my_link, F.text.in_(labels(TEXTS, "menu.link")), private)
    router.message.register(leaderboard, F.text.in_(labels(TEXTS, "menu.top")), private)
    router.message.register(owner_stats, F.text.in_(labels(TEXTS, "menu.stats")), private)
    router.message.register(fallback, private)
    return router
