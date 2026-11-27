"""Ports for external payment providers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from datetime import datetime

    from ebuilder.domain.billing.entities import DepositId
    from ebuilder.domain.shared.money import Money


class PaymentGatewayError(Exception):
    """The provider could not be reached or rejected the request.

    Retrying later is reasonable; the caller decides whether to surface it to the user.
    """


class ProviderPaymentStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    CANCELED = "canceled"
    REVERSED = "reversed"  # refunded/charged back after being paid


@dataclass(frozen=True, slots=True)
class Invoice:
    external_id: str  # provider's payment identifier (Checkout.uz: payment UUID)
    pay_url: str


@dataclass(frozen=True, slots=True)
class ProviderPayment:
    """The provider's authoritative view of a payment, fetched over an authenticated API."""

    external_id: str
    status: ProviderPaymentStatus
    amount: Money
    paid_at: datetime | None = None


class CheckoutGateway(Protocol):
    async def create_invoice(
        self,
        *,
        deposit_id: DepositId,
        amount: Money,
        description: str,
        webhook_url: str,
        expire_seconds: int,
    ) -> Invoice:
        """Create a hosted payment page. Must be idempotent per ``deposit_id``."""
        ...

    async def get_payment(self, external_id: str) -> ProviderPayment: ...
