"""Text of the messages the platform bot sends on its own (see ``DeliverNotifications``)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ebuilder.domain.notifications.entities import NotificationKind
from ebuilder.domain.shared.money import Money
from ebuilder.presentation.telegram.platform.texts import t

if TYPE_CHECKING:
    from ebuilder.domain.notifications.entities import Notification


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
