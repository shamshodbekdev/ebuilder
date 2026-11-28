"""Checkout.uz merchant API v2 client (https://checkout.uz/api-docs/v2).

Wire format, per the v2 docs and the official SDK (checkout-uz/checkout-sdk-py):

* Base URL ``https://checkout.uz/api/v2``; ``Authorization: Bearer <shop API key>``; JSON body.
  The official SDK sends every method as POST, and this client does the same.
* Amounts are whole UZS on the wire; eBuilder uses tiyin internally.
* ``create_payment`` accepts an ``Idempotency-Key`` header; a repeat within 24h returns the
  original invoice. The deposit id is used as the key, so retries never create duplicates.
* Response bodies are validated strictly: anything unexpected becomes ``PaymentGatewayError``
  instead of propagating half-parsed data into billing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal, Self, TypeVar
from zoneinfo import ZoneInfo

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ebuilder.application.ports.payments import (
    Invoice,
    PaymentGatewayError,
    ProviderPayment,
    ProviderPaymentStatus,
)
from ebuilder.domain.shared.money import TIYIN_PER_UZS, Money

if TYPE_CHECKING:
    from ebuilder.config import CheckoutSettings
    from ebuilder.domain.billing.entities import DepositId

log = structlog.get_logger(__name__)

# Checkout.uz timestamps ("YYYY-MM-DD HH:mm:ss") carry no zone; the service operates in Tashkent.
_PROVIDER_TZ = ZoneInfo("Asia/Tashkent")


_M = TypeVar("_M", bound=BaseModel)

# ---------------------------------------------------------------- wire models


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _CreatedPayment(_Wire):
    uuid: str = Field(alias="_uuid", min_length=1)
    url: str = Field(alias="_url", min_length=1)
    amount: Decimal = Field(alias="_amount")


class _CreatePaymentResponse(_Wire):
    status: Literal["success"]
    payment: _CreatedPayment


class _PaymentData(_Wire):
    status: ProviderPaymentStatus
    amount: Decimal
    paid_at: str | None = None


class _StatusResponse(_Wire):
    status: Literal["success"]
    data: _PaymentData


# ---------------------------------------------------------------- client

DEFAULT_BASE_URL = "https://checkout.uz/api/v2"


class CheckoutUzClient:
    """Implements the ``CheckoutGateway`` port."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        return_url: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._http = http
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        self._return_url = return_url
        self._timeout = timeout_seconds

    @classmethod
    def from_settings(cls, settings: CheckoutSettings, http: httpx.AsyncClient) -> Self:
        """eBuilder's own shop (platform balance top-ups)."""
        return cls(
            http,
            api_key=settings.api_key.get_secret_value(),
            base_url=str(settings.base_url),
            return_url=str(settings.return_url) if settings.return_url else None,
            timeout_seconds=settings.timeout_seconds,
        )

    async def create_invoice(
        self,
        *,
        deposit_id: DepositId,
        amount: Money,
        description: str,
        webhook_url: str,
        expire_seconds: int,
    ) -> Invoice:
        body: dict[str, Any] = {
            "amount": _to_uzs(amount),
            "description": description,
            "webhook_url": webhook_url,
            "expire_time": expire_seconds,
        }
        if self._return_url:
            body["return_url"] = self._return_url
        raw = await self._post("create_payment", body, idempotency_key=str(deposit_id))
        resp = _parse(_CreatePaymentResponse, raw, "create_payment")
        if _from_uzs(resp.payment.amount) != amount:
            raise PaymentGatewayError("create_payment returned a different amount")
        return Invoice(external_id=resp.payment.uuid, pay_url=resp.payment.url)

    async def get_payment(self, external_id: str) -> ProviderPayment:
        raw = await self._post("status_payment", {"uuid": external_id})
        data = _parse(_StatusResponse, raw, "status_payment").data
        return ProviderPayment(
            external_id=external_id,
            status=data.status,
            amount=_from_uzs(data.amount),
            paid_at=_parse_time(data.paid_at),
        )

    async def _post(
        self, method: str, body: dict[str, Any], *, idempotency_key: str | None = None
    ) -> Any:
        headers = dict(self._headers)
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            response = await self._http.post(
                f"{self._base}/{method}", json=body, headers=headers, timeout=self._timeout
            )
        except httpx.HTTPError as exc:
            log.warning("checkout.transport_error", method=method, error=type(exc).__name__)
            raise PaymentGatewayError(f"{method}: transport error") from exc

        try:
            payload = response.json()
        except ValueError:
            payload = None
        if response.is_error:
            message = _error_message(payload)
            log.warning(
                "checkout.api_error", method=method, status=response.status_code, error=message
            )
            raise PaymentGatewayError(f"{method}: HTTP {response.status_code}: {message}")
        if payload is None:
            raise PaymentGatewayError(f"{method}: response is not JSON")
        return payload


def _parse(model: type[_M], raw: Any, method: str) -> _M:
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        log.error("checkout.unexpected_response", method=method, errors=exc.error_count())
        raise PaymentGatewayError(f"{method}: unexpected response shape") from exc


def _error_message(payload: Any) -> str:
    if isinstance(payload, dict):
        for key in ("error", "message"):
            if isinstance(payload.get(key), str):
                return str(payload[key])[:200]
    return "unknown error"


def _to_uzs(amount: Money) -> int:
    uzs, rest = divmod(amount.tiyin, TIYIN_PER_UZS)
    if rest:
        raise ValueError("Checkout.uz accepts whole UZS only")
    return uzs


def _from_uzs(value: Decimal) -> Money:
    tiyin = value * TIYIN_PER_UZS
    if tiyin != tiyin.to_integral_value():
        raise PaymentGatewayError(f"amount has sub-tiyin precision: {value}")
    return Money(int(tiyin))


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        local = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_PROVIDER_TZ)
    except ValueError:
        return None
    return local.astimezone(UTC)


class CheckoutUzMerchants:
    """Implements ``CheckoutGatewayFactory``: a client per bot owner's shop, sharing one pool."""

    def __init__(self, http: httpx.AsyncClient, *, base_url: str = DEFAULT_BASE_URL) -> None:
        self._http = http
        self._base_url = base_url

    def for_merchant(self, api_key: str, *, return_url: str | None) -> CheckoutUzClient:
        return CheckoutUzClient(
            self._http, api_key=api_key, base_url=self._base_url, return_url=return_url
        )
