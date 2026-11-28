from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.ports.tenants import DuplicateMemberError
from ebuilder.domain.shared.errors import NotFoundError
from ebuilder.domain.tenants.members import TenantMember, parse_referrer

if TYPE_CHECKING:
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.entities import BotId

log = structlog.get_logger(__name__)

_LANGUAGES = {"uz", "ru"}


def member_language(code: str | None) -> str:
    base = (code or "").split("-")[0].lower()
    return base if base in _LANGUAGES else "uz"


@dataclass(frozen=True, slots=True)
class JoinCommand:
    bot_id: BotId
    telegram_user_id: int
    first_name: str
    username: str | None
    language_code: str | None
    start_payload: str | None = None


@dataclass(frozen=True, slots=True)
class JoinResult:
    member: TenantMember
    is_new: bool
    # Set only when this join newly credited a referrer, so the caller can notify them.
    credited_referrer: int | None = None


class JoinBot:
    """Record that a Telegram user started a tenant bot (idempotent).

    The referrer is accepted only on the first join, only if it is an existing member of the same
    bot, and never for self-referrals. Re-sending /start with someone else's link changes
    nothing, so referral counts cannot be inflated by replaying links.
    """

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, cmd: JoinCommand) -> JoinResult:
        first_name = (cmd.first_name or "").strip()[:128] or "-"
        username = cmd.username[:64] if cmd.username else None
        async with self._uow as uow:
            existing = await uow.members.get(cmd.bot_id, cmd.telegram_user_id)
            if existing is not None:
                if (existing.first_name, existing.username) != (first_name, username):
                    existing.first_name, existing.username = first_name, username
                    await uow.members.save(existing)
                    await uow.commit()
                return JoinResult(existing, is_new=False)

            referrer = parse_referrer(cmd.start_payload, joining_user_id=cmd.telegram_user_id)
            if referrer is not None and await uow.members.get(cmd.bot_id, referrer) is None:
                referrer = None
            member = TenantMember(
                bot_id=cmd.bot_id,
                telegram_user_id=cmd.telegram_user_id,
                first_name=first_name,
                username=username,
                language=member_language(cmd.language_code),
                referrer_telegram_id=referrer,
                joined_at=self._clock.now(),
            )
            try:
                added = await uow.members.add(member)
            except DuplicateMemberError:
                # A concurrent /start won; the referrer it recorded (if any) stands.
                winner = await uow.members.get(cmd.bot_id, cmd.telegram_user_id)
                assert winner is not None
                return JoinResult(winner, is_new=False)
            await uow.commit()
        if referrer is not None:
            log.info("tenant.referral_recorded", bot_id=str(cmd.bot_id))
        return JoinResult(added, is_new=True, credited_referrer=referrer)


class SetMemberBlocked:
    """The bot owner blocks or unblocks one of the bot's members.

    Returns whether anything changed, so the caller can tell "blocked" from "already blocked".
    """

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, bot_id: BotId, telegram_user_id: int, *, blocked: bool) -> bool:
        async with self._uow as uow:
            member = await uow.members.get(bot_id, telegram_user_id, for_update=True)
            if member is None:
                raise NotFoundError("member not found")
            changed = member.block(self._clock.now()) if blocked else member.unblock()
            if changed:
                await uow.members.save(member)
                await uow.commit()
        if changed:
            log.info("tenant.member_block_changed", bot_id=str(bot_id), blocked=blocked)
        return changed
