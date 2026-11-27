"""Telegram webhook endpoint for tenant bots: ``POST /webhook/{webhook_id}``.

Checks run cheapest first:

1. ``X-Telegram-Bot-Api-Secret-Token`` must equal HMAC(key, webhook_id), compared in constant
   time. This needs no database access, so forged requests cost almost nothing.
2. Body size is bounded and the JSON is parsed.
3. The bot is resolved (cached) and the update is fed to its template's dispatcher.

Every authenticated request gets ``200``, even when the bot is inactive or a handler fails.
Otherwise Telegram keeps retrying the same update.
"""

from __future__ import annotations

import json

import structlog
from dishka.integrations.fastapi import FromDishka, inject
from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, Response

from ebuilder.application.bots.resolve_tenant import ResolveTenantBot
from ebuilder.application.bots.webhooks import WEBHOOK_PATH_PREFIX, BotWebhooks
from ebuilder.presentation.telegram.tenant_runtime import TenantOutcome, TenantRuntime

log = structlog.get_logger(__name__)

router = APIRouter(prefix=WEBHOOK_PATH_PREFIX, tags=["telegram"])

SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"  # noqa: S105  # header name, not a secret
MAX_UPDATE_BYTES = 1_000_000  # Telegram updates are a few KB; Nginx also caps the body at 2 MB


@router.post("/{webhook_id}", include_in_schema=False)
@inject
async def tenant_webhook(
    webhook_id: str,
    request: Request,
    webhooks: FromDishka[BotWebhooks],
) -> Response:
    if not webhooks.verify(webhook_id, request.headers.get(SECRET_HEADER)):
        log.warning("tenant.webhook_bad_secret")
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)

    runtime: TenantRuntime | None = getattr(request.app.state, "tenant_runtime", None)
    if runtime is None:  # pragma: no cover - only if the app was built without a runtime
        return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    body = await request.body()
    if len(body) > MAX_UPDATE_BYTES:
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    # Resolved only now, after authentication: forged requests never even build a unit of work.
    resolve = await request.state.dishka_container.get(ResolveTenantBot)
    outcome = await runtime.handle(webhook_id, payload, resolve)
    if outcome is not TenantOutcome.PROCESSED:
        log.info("tenant.update_not_processed", outcome=outcome.value)
    return JSONResponse({})
