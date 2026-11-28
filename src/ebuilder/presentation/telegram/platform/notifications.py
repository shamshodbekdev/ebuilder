"""Text of the messages the platform bot sends on its own (see ``DeliverNotifications``)."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from ebuilder.domain.notifications.entities import NotificationKind
from ebuilder.domain.shared.money import Money
from ebuilder.presentation.telegram.platform.texts import t

if TYPE_CHECKING:
    from ebuilder.domain.notifications.entities import Notification, Payload

_TASHKENT = ZoneInfo("Asia/Tashkent")


class PlatformNotificationRenderer:
    """Implements the ``NotificationRenderer`` port with the platform bot's translations."""

    def render(self, notification: Notification, *, language: str, balance: Money) -> str:
        payload = notification.payload
        match notification.kind:
            case NotificationKind.DEPOSIT_CREDITED:
                return t(
                    language,
                    "notify.deposit_credited",
                    amount=Money(int(payload["amount"])).format_uzs(),
                    balance=balance.format_uzs(),
                )
            case NotificationKind.BOT_SUSPENDED:
                ended = datetime.fromisoformat(str(payload["paid_until"])).astimezone(_TASHKENT)
                return t(
                    language,
                    "notify.bot_suspended",
                    username=payload["username"],
                    paid_until=ended.strftime("%d.%m.%Y %H:%M"),
                )
            case NotificationKind.DAILY_SUMMARY:
                return _daily_summary(payload, language)


def _daily_summary(payload: Payload, language: str) -> str:
    ended = int(payload["ended"])
    names = [f"@{name}" for name in str(payload["ended_usernames"]).split()]
    listed = ", ".join(names) + ("…" if ended > len(names) else "")
    return t(
        language,
        "notify.daily_summary",
        day=date.fromisoformat(str(payload["day"])).strftime("%d.%m.%Y"),
        active=payload["active"],
        expiring_soon=payload["expiring_soon"],
        ended=ended,
        ended_list=f"\n{listed}" if names else "",
        deposits=payload["deposits"],
        revenue=Money(int(payload["revenue"])).format_uzs(),
    )
