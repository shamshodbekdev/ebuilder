from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

import structlog

from ebuilder.infrastructure.observability.logging import (
    REDACTED,
    configure_logging,
    redact_secrets,
)

if TYPE_CHECKING:
    import pytest


def test_sensitive_keys_are_masked() -> None:
    out = redact_secrets(
        None,
        "info",
        {"event": "x", "bot_token": "1:abc", "db_password": "pw", "user_id": 7},
    )
    assert out["bot_token"] == REDACTED
    assert out["db_password"] == REDACTED
    assert out["user_id"] == 7


def test_fingerprint_keys_are_kept() -> None:
    out = redact_secrets(None, "info", {"event": "x", "token_fingerprint": "ab12cd34"})
    assert out["token_fingerprint"] == "ab12cd34"


def test_bot_token_inside_free_text_is_masked() -> None:
    token = "1234567890:" + "FAKE_token-for-tests" + "x" * 15
    out = redact_secrets(None, "error", {"event": f"request to /bot{token}/getMe failed"})
    assert token not in out["event"]
    assert REDACTED in out["event"]


def test_stdlib_records_are_rendered_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="INFO", json=True)
    try:
        logging.getLogger("thirdparty").info("hello %s", "world")
        structlog.get_logger("ours").info("deposit.credited", amount=100, secret="s")
        lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    finally:
        structlog.reset_defaults()
        logging.getLogger().handlers.clear()

    assert lines[0]["event"] == "hello world"
    assert lines[0]["logger"] == "thirdparty"
    assert lines[1] == lines[1] | {"event": "deposit.credited", "amount": 100, "secret": REDACTED}
    assert "timestamp" in lines[1]


def test_uvicorn_access_log_is_suppressed(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="INFO", json=True)
    try:
        logging.getLogger("uvicorn.access").info("GET /webhook/secret-id 200")
        logging.getLogger("uvicorn.error").info("Started server process")
        out = capsys.readouterr().out
    finally:
        structlog.reset_defaults()
        logging.getLogger().handlers.clear()

    assert "secret-id" not in out
    assert "Started server process" in out


def test_httpx_request_logs_are_suppressed(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="INFO", json=True)
    try:
        logging.getLogger("httpx").info("HTTP Request: POST https://api.telegram.org/bot1:x/getMe")
        logging.getLogger("httpx").warning("pool exhausted")
        out = capsys.readouterr().out
    finally:
        structlog.reset_defaults()
        logging.getLogger().handlers.clear()

    assert "api.telegram.org" not in out
    assert "pool exhausted" in out
