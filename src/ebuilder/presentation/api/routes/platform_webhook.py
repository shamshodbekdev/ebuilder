"""Telegram webhook endpoint for the eBuilder platform bot: ``POST /webhook/platform``.

Registered before the tenant route, whose ``/webhook/{webhook_id}`` would otherwise match.
"""

from __future__ import annotations

import json

import structlog
from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, Response

from ebuilder.presentation.api.routes.telegram_webhook import MAX_UPDATE_BYTES, SECRET_HEADER
from ebuilder.presentation.telegram.platform.runtime import PLATFORM_WEBHOOK_PATH, PlatformBot

log = structlog.get_logger(__name__)

router = APIRouter(tags=["telegram"])


@router.post(PLATFORM_WEBHOOK_PATH, include_in_schema=False)
async def platform_webhook(request: Request) -> Response:
    platform: PlatformBot | None = getattr(request.app.state, "platform_bot", None)
    if platform is None:
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    if not platform.verify(request.headers.get(SECRET_HEADER)):
        log.warning("platform.webhook_bad_secret")
        return Response(status_code=status.HTTP_401_UNAUTHORIZED)
    body = await request.body()
    if len(body) > MAX_UPDATE_BYTES:
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    await platform.handle(payload)
    return JSONResponse({})
