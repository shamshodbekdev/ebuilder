"""Structured logging setup (structlog over stdlib logging).

All log records, including those from third-party libraries (uvicorn, aiogram, sqlalchemy),
are rendered by the same processor chain, so production output is uniform one-line JSON.
A redaction processor removes secrets as a last line of defence: callers should never log
secrets, but a stray ``token=`` must not end up in log storage.
"""

from __future__ import annotations

import logging
import re
import sys
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from structlog.typing import EventDict, Processor, WrappedLogger

_SENSITIVE_KEY = re.compile(r"(token|secret|password|passwd|authorization|api_key|card)", re.I)
# Telegram bot token shape: <bot_id>:<35 url-safe chars>. Digit lookbehind instead of \b so
# tokens embedded in API URLs ("/bot123:ABC.../getMe") are matched too.
_BOT_TOKEN = re.compile(r"(?<!\d)\d{6,12}:[A-Za-z0-9_-]{30,}")
REDACTED = "***"


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return _BOT_TOKEN.sub(REDACTED, value)
    return value


def redact_secrets(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Mask values of sensitive keys and any bot-token-shaped substrings."""
    for key, value in list(event_dict.items()):
        if _SENSITIVE_KEY.search(key) and not key.endswith("_fingerprint"):
            event_dict[key] = REDACTED
        else:
            event_dict[key] = _redact_value(value)
    return event_dict


def configure_logging(*, level: str = "INFO", json: bool = True) -> None:
    """Configure structlog and route stdlib logging through it. Idempotent."""
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        redact_secrets,
    ]
    renderer: Processor = (
        structlog.processors.JSONRenderer()
        if json
        else structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())
    )

    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            renderer,
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # Uvicorn installs its own handlers; let records propagate to ours instead.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # RequestContextMiddleware is the access log (with request ids and route templates);
    # uvicorn's own access log would duplicate every request and log raw webhook paths.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    # httpx logs every request URL at INFO; Bot API URLs contain the bot token. The redaction
    # processor would mask it, but such lines should not be emitted in the first place.
    logging.getLogger("httpx").setLevel(logging.WARNING)
