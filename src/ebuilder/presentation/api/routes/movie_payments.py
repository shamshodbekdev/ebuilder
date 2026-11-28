"""Checkout.uz callbacks for movie purchases paid into bot owners' own shops.

Same rules as the deposit webhook: the URL's HMAC token is checked in constant time before
anything else, the body is ignored, and ``ConfirmMoviePurchase`` asks Checkout.uz itself (with
the owner's key) whether the purchase is paid. When this call issues the access code, the
buyer gets it from the tenant bot right away; if that message fails, the "check payment"
button shows the code again.
"""

from __future__ import annotations

from uuid import UUID

import structlog
from dishka.integrations.fastapi import FromDishka, inject
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse

from ebuilder.application.payments.webhook_urls import MoviePurchaseWebhookUrls
from ebuilder.application.ports.telegram import (
    InvalidBotTokenError,
    TelegramApiError,
    TelegramBotApi,
)
from ebuilder.application.tenants.movie_purchases import (
    ConfirmationOutcome,
    ConfirmMoviePurchase,
    PurchaseConfirmation,
)
from ebuilder.domain.tenants.movies import PaymentsUnavailableError, PurchaseId
from ebuilder.presentation.telegram.templates.kino.render import code_message

log = structlog.get_logger(__name__)

router = APIRouter(prefix=MoviePurchaseWebhookUrls.PATH_PREFIX, tags=["payments"])

_NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not_found")


@router.api_route("/{purchase_id}/{token}", methods=["POST", "GET"], include_in_schema=False)
@inject
async def movie_purchase_webhook(
    purchase_id: str,
    token: str,
    urls: FromDishka[MoviePurchaseWebhookUrls],
    confirm: FromDishka[ConfirmMoviePurchase],
    telegram: FromDishka[TelegramBotApi],
) -> JSONResponse:
    try:
        parsed = PurchaseId(UUID(purchase_id))
    except ValueError:
        raise _NOT_FOUND from None
    if not urls.verify(parsed, token):
        log.warning("movie.webhook_bad_token", purchase_id=purchase_id)
        raise _NOT_FOUND
    try:
        result = await confirm(parsed)
    except PaymentsUnavailableError:
        log.warning("movie.webhook_confirm_deferred", purchase_id=purchase_id)
        return JSONResponse({"status": "retry"}, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    if result.outcome is ConfirmationOutcome.PAID_NOW:
        await _notify_buyer(telegram, result)
    log.info("movie.webhook_processed", purchase_id=purchase_id, outcome=result.outcome.value)
    return JSONResponse({"status": "ok"})


async def _notify_buyer(telegram: TelegramBotApi, result: PurchaseConfirmation) -> None:
    if result.bot_token is None or result.code is None or result.purchase is None:
        return
    text, _ = code_message(result.buyer_language, result.title, result.code)
    try:
        await telegram.send_message(result.bot_token, result.purchase.buyer_telegram_id, text)
    except (TelegramApiError, InvalidBotTokenError):
        # The buyer still gets the code from the "check payment" button.
        log.warning("movie.buyer_not_notified", purchase_id=str(result.purchase.id))
