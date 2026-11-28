from __future__ import annotations

import json
from typing import TYPE_CHECKING

import httpx
import pytest
import respx

from ebuilder.application.ports.telegram import (
    BotIdentity,
    InvalidBotTokenError,
    RecipientUnavailableError,
    TelegramApiError,
)
from ebuilder.infrastructure.telegram.bot_api import TelegramHttpBotApi

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

TOKEN = "123456789:" + "A" * 35
API = f"https://api.telegram.org/bot{TOKEN}"


@pytest.fixture
async def api() -> AsyncIterator[TelegramHttpBotApi]:
    async with httpx.AsyncClient() as http:
        yield TelegramHttpBotApi(http)


@respx.mock
async def test_get_me_returns_identity(api: TelegramHttpBotApi) -> None:
    respx.post(f"{API}/getMe").mock(
        return_value=httpx.Response(
            200,
            json={
                "ok": True,
                "result": {
                    "id": 123456789,
                    "is_bot": True,
                    "first_name": "Shop",
                    "username": "shop_bot",
                },
            },
        )
    )
    assert await api.get_me(TOKEN) == BotIdentity(123456789, "shop_bot", "Shop")


@pytest.mark.parametrize(
    "token",
    ["", "abc", "123:short", f"123456789:{'A' * 35}/../../other", f"123456789:{'A' * 34}?x=1"],
)
async def test_malformed_tokens_never_reach_the_network(
    api: TelegramHttpBotApi, token: str
) -> None:
    with respx.mock(assert_all_called=False) as router:
        route = router.route()
        with pytest.raises(InvalidBotTokenError):
            await api.get_me(token)
    assert not route.called


@pytest.mark.parametrize("status", [401, 404])
@respx.mock
async def test_revoked_token_is_invalid(api: TelegramHttpBotApi, status: int) -> None:
    respx.post(f"{API}/getMe").mock(
        return_value=httpx.Response(status, json={"ok": False, "error_code": status})
    )
    with pytest.raises(InvalidBotTokenError):
        await api.get_me(TOKEN)


@respx.mock
async def test_user_account_token_is_rejected(api: TelegramHttpBotApi) -> None:
    respx.post(f"{API}/getMe").mock(
        return_value=httpx.Response(
            200, json={"ok": True, "result": {"id": 1, "is_bot": False, "first_name": "x"}}
        )
    )
    with pytest.raises(InvalidBotTokenError):
        await api.get_me(TOKEN)


@respx.mock
async def test_set_webhook_payload(api: TelegramHttpBotApi) -> None:
    route = respx.post(f"{API}/setWebhook").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": True})
    )
    await api.set_webhook(
        TOKEN,
        url="https://ebuilder.uz/webhook/abc",
        secret_token="s3cr3t",
        allowed_updates=["message", "callback_query"],
    )
    sent = json.loads(route.calls.last.request.content)
    assert sent["url"] == "https://ebuilder.uz/webhook/abc"
    assert sent["secret_token"] == "s3cr3t"
    assert sent["allowed_updates"] == ["message", "callback_query"]


@respx.mock
async def test_rate_limit_carries_retry_after(api: TelegramHttpBotApi) -> None:
    respx.post(f"{API}/deleteWebhook").mock(
        return_value=httpx.Response(
            429,
            json={
                "ok": False,
                "error_code": 429,
                "description": "Too Many Requests: retry after 7",
                "parameters": {"retry_after": 7},
            },
        )
    )
    with pytest.raises(TelegramApiError) as info:
        await api.delete_webhook(TOKEN)
    assert info.value.retry_after == 7


@respx.mock
async def test_transport_error_message_does_not_leak_token(api: TelegramHttpBotApi) -> None:
    respx.post(f"{API}/getMe").mock(side_effect=httpx.ConnectError(f"failed for {API}/getMe"))
    with pytest.raises(TelegramApiError) as info:
        await api.get_me(TOKEN)
    assert TOKEN not in str(info.value)
    assert info.value.__cause__ is None


@respx.mock
async def test_send_message_uses_html_without_previews(api: TelegramHttpBotApi) -> None:
    route = respx.post(f"{API}/sendMessage").respond(json={"ok": True, "result": {}})
    await api.send_message(TOKEN, 7, "<b>hi</b>")
    assert json.loads(route.calls.last.request.content) == {
        "chat_id": 7,
        "text": "<b>hi</b>",
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }


@respx.mock
async def test_send_message_to_user_who_blocked_the_bot(api: TelegramHttpBotApi) -> None:
    respx.post(f"{API}/sendMessage").respond(
        400, json={"ok": False, "description": "Bad Request: chat not found"}
    )
    with pytest.raises(TelegramApiError):
        await api.send_message(TOKEN, 7, "hi")


@pytest.mark.parametrize(
    ("status", "description"),
    [
        (403, "Forbidden: bot was blocked by the user"),
        (403, "Forbidden: user is deactivated"),
        (400, "Bad Request: chat not found"),
    ],
)
@respx.mock
async def test_unreachable_recipient_is_distinguished(
    api: TelegramHttpBotApi, status: int, description: str
) -> None:
    respx.post(f"{API}/sendMessage").mock(
        return_value=httpx.Response(status, json={"ok": False, "description": description})
    )
    with pytest.raises(RecipientUnavailableError):
        await api.send_message(TOKEN, 42, "hi")


@respx.mock
async def test_other_bad_requests_are_plain_api_errors(api: TelegramHttpBotApi) -> None:
    respx.post(f"{API}/sendMessage").mock(
        return_value=httpx.Response(
            400, json={"ok": False, "description": "Bad Request: can't parse entities"}
        )
    )
    with pytest.raises(TelegramApiError) as caught:
        await api.send_message(TOKEN, 42, "<b>")
    assert not isinstance(caught.value, RecipientUnavailableError)
