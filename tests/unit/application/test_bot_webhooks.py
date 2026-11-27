from __future__ import annotations

import re

import pytest

from ebuilder.application.bots.webhooks import BotWebhooks, new_webhook_id


def test_webhook_ids_are_random_and_url_safe() -> None:
    ids = {new_webhook_id() for _ in range(1000)}
    assert len(ids) == 1000
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{24}", i) for i in ids)


def test_secret_is_deterministic_per_bot_and_telegram_compatible() -> None:
    hooks = BotWebhooks("https://ebuilder.uz/", b"k" * 32)
    secret = hooks.secret("abc")
    assert secret == hooks.secret("abc")
    assert secret != hooks.secret("abd")
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret)
    assert BotWebhooks("https://ebuilder.uz", b"x" * 32).secret("abc") != secret


def test_verify() -> None:
    hooks = BotWebhooks("https://ebuilder.uz", b"k" * 32)
    assert hooks.verify("abc", hooks.secret("abc"))
    assert not hooks.verify("abc", hooks.secret("other"))
    assert not hooks.verify("abc", None)
    assert not hooks.verify("abc", "")


def test_url_uses_opaque_id_not_token() -> None:
    assert (
        BotWebhooks("https://ebuilder.uz/", b"k" * 32).url("abc")
        == "https://ebuilder.uz/webhook/abc"
    )


def test_short_key_rejected() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        BotWebhooks("https://ebuilder.uz", b"short")
