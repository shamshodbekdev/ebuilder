"""Payment provider callbacks.

Checkout.uz v2 neither signs webhooks nor documents their payload. This endpoint therefore:

1. authenticates the *URL*: it must carry the HMAC token we issued for that deposit, checked
   in constant time before anything else runs;
2. ignores the request body entirely;
3. asks ``ConfirmCheckoutDeposit`` to fetch the authoritative status from Checkout.uz over our
   authenticated API and settle the deposit idempotently.

A forged or replayed call can at most trigger a harmless status check of a deposit whose
signed URL the caller already knows.
"""

from __future__ import annotations

from uuid import UUID

import structlog
from dishka.integrations.fastapi import FromDishka, inject
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse

from ebuilder.application.payments.confirm_checkout_deposit import ConfirmCheckoutDeposit
from ebuilder.application.payments.webhook_urls import CheckoutWebhookUrls, WebhookTokenSigner
from ebuilder.application.ports.payments import PaymentGatewayError
from ebuilder.domain.billing.entities import DepositId

log = structlog.get_logger(__name__)

router = APIRouter(prefix=CheckoutWebhookUrls.PATH_PREFIX, tags=["payments"])

_NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not_found")


@router.api_route("/{deposit_id}/{token}", methods=["POST", "GET"], include_in_schema=False)
@inject
async def checkout_webhook(
    deposit_id: str,
    token: str,
    signer: FromDishka[WebhookTokenSigner],
    confirm: FromDishka[ConfirmCheckoutDeposit],
) -> JSONResponse:
    try:
        parsed = DepositId(UUID(deposit_id))
    except ValueError:
        raise _NOT_FOUND from None
    if not signer.verify(parsed, token):
        # Same response as an unknown deposit: never reveal which part was wrong.
        log.warning("checkout.webhook_bad_token", deposit_id=deposit_id)
        raise _NOT_FOUND

    try:
        outcome = await confirm(parsed)
    except PaymentGatewayError:
        # Checkout.uz is unreachable right now; ask the caller to retry. The reconciliation
        # job will settle the deposit even if no retry ever comes.
        log.warning("checkout.webhook_confirm_deferred", deposit_id=deposit_id)
        return JSONResponse({"status": "retry"}, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    log.info("checkout.webhook_processed", deposit_id=deposit_id, outcome=outcome.value)
    return JSONResponse({"status": "ok"})
