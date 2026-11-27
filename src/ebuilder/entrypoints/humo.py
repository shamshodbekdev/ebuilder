"""HUMO auto-pay listener process (``ebuilder-humo``).

    ebuilder-humo          # run the listener (container command)
    ebuilder-humo login    # one-time, interactive: create the Telethon session string

The listener logs in as a Telegram *user* account subscribed to the HUMO notification bot and
credits deposits whose unique amount matches an incoming transfer. Run exactly one replica:
the same Telegram session must not be connected twice.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
import sys

import structlog
from humo_auto_pay import HumoAutoPay
from telethon.sessions import StringSession

from ebuilder.application.payments.match_humo_payment import (
    HumoPaymentReceived,
    MatchHumoPayment,
    MatchResult,
)
from ebuilder.config import LogFormat, Settings
from ebuilder.di import build_container
from ebuilder.infrastructure.observability.logging import configure_logging
from ebuilder.infrastructure.payments.humo_listener import HumoPaymentHandler

log = structlog.get_logger(__name__)


async def _listen(settings: Settings) -> None:
    cfg = settings.humo
    if cfg is None:
        sys.exit("HUMO__* settings are not configured; nothing to listen for")
    if cfg.session_string is None:
        sys.exit("HUMO__SESSION_STRING is empty; create it once with `ebuilder-humo login`")

    container = build_container(settings)

    async def match(event: HumoPaymentReceived) -> MatchResult:
        async with container() as request:
            use_case = await request.get(MatchHumoPayment)
            return await use_case(event)

    humo = HumoAutoPay(
        cfg.api_id,
        cfg.api_hash.get_secret_value(),
        session_name=StringSession(cfg.session_string.get_secret_value()),
        cards=[cfg.card_number],
        bot_username=cfg.bot_username,
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    try:
        await humo.start(HumoPaymentHandler(match), block=False)
        log.info("humo.listener_started", card_last4=cfg.card_number[-4:])
        disconnected = asyncio.ensure_future(humo.client.run_until_disconnected())
        stopping = asyncio.ensure_future(stop.wait())
        await asyncio.wait({disconnected, stopping}, return_when=asyncio.FIRST_COMPLETED)
        if disconnected.done():
            # Telethon gave up reconnecting: exit non-zero so Docker restarts the process.
            log.error("humo.listener_disconnected")
            raise SystemExit(1)
    finally:
        with contextlib.suppress(Exception):
            await humo.stop()
        await container.close()
        log.info("humo.listener_stopped")


async def _login(settings: Settings) -> None:
    """Interactively authorise a user session and print it as a StringSession."""
    cfg = settings.humo
    if cfg is None:
        sys.exit("set HUMO__API_ID, HUMO__API_HASH, HUMO__CARD_NUMBER and HUMO__CARD_HOLDER first")
    humo = HumoAutoPay(cfg.api_id, cfg.api_hash.get_secret_value(), session_name=StringSession())
    await humo.login()
    session = humo.client.session.save()
    await humo.stop()
    # Written to the operator's terminal only; never logged.
    sys.stdout.write(
        "\nStore this value as HUMO__SESSION_STRING in .env (it grants full account access):\n\n"
        f"{session}\n"
    )


def run() -> None:
    settings = Settings()
    configure_logging(level=settings.app.log_level, json=settings.app.log_format is LogFormat.JSON)
    if sys.argv[1:] == ["login"]:
        asyncio.run(_login(settings))
    else:
        asyncio.run(_listen(settings))
