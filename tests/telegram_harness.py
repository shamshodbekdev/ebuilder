"""Drive Aiogram dispatchers in tests without Telegram.

``RecordingSession`` captures every Bot API call a handler makes and returns plausible results.
``Conversation`` builds updates from a fake user and feeds them through a dispatcher, so tests
read like a chat transcript.
"""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import count
from typing import TYPE_CHECKING, Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from aiogram import Dispatcher
    from aiogram.methods.base import TelegramMethod, TelegramType


class RecordingSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []
        self._ids = count(10_000)
        # Chats that "blocked the bot": calls targeting them raise like Telegram's 403.
        self.blocked_chats: set[int] = set()

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[TelegramType],
        timeout: int | None = None,  # noqa: ASYNC109  # signature fixed by aiogram
    ) -> TelegramType:
        self.requests.append(method)
        if int(getattr(method, "chat_id", 0) or 0) in self.blocked_chats:
            raise TelegramForbiddenError(method=method, message="bot was blocked by the user")
        if method.__returning__ is Message:
            chat_id = int(getattr(method, "chat_id", 0) or 0)
            return Message(  # type: ignore[return-value]
                message_id=next(self._ids),
                date=datetime.now(UTC),
                chat=Chat(id=chat_id, type="private"),
                text=getattr(method, "text", None),
            ).as_(bot)  # bound like real responses, so e.g. message.edit_text() works
        return True  # type: ignore[return-value]

    async def stream_content(self, *args: Any, **kwargs: Any) -> AsyncGenerator[bytes, None]:
        raise NotImplementedError
        yield b""  # pragma: no cover

    async def close(self) -> None:
        return None

    def of(self, kind: type[TelegramMethod[Any]]) -> list[Any]:
        return [r for r in self.requests if isinstance(r, kind)]

    def texts(self) -> list[str]:
        return [str(getattr(r, "text", "")) for r in self.requests if hasattr(r, "text")]

    def last_message(self) -> SendMessage:
        return self.of(SendMessage)[-1]  # type: ignore[no-any-return]

    def clear(self) -> None:
        self.requests.clear()


class Conversation:
    """A private chat between one fake Telegram user and a bot under test."""

    def __init__(
        self,
        dispatcher: Dispatcher,
        bot: Bot,
        *,
        user_id: int = 4242,
        first_name: str = "Ali",
        language_code: str | None = "uz",
        context: dict[str, Any] | None = None,
    ) -> None:
        self.dispatcher = dispatcher
        self.bot = bot
        self.user_id = user_id
        self.first_name = first_name
        self.language_code = language_code
        # Extra handler data, e.g. ``tenant=...`` as passed by TenantRuntime.
        self.context = context or {}
        self._ids = count(1)

    @property
    def session(self) -> RecordingSession:
        return self.bot.session  # type: ignore[return-value]

    def _from(self) -> dict[str, Any]:
        user: dict[str, Any] = {"id": self.user_id, "is_bot": False, "first_name": self.first_name}
        if self.language_code:
            user["language_code"] = self.language_code
        return user

    async def say(self, text: str) -> int:
        message_id = next(self._ids)
        await self._feed(
            {
                "update_id": message_id,
                "message": {
                    "message_id": message_id,
                    "date": 0,
                    "chat": {"id": self.user_id, "type": "private"},
                    "from": self._from(),
                    "text": text,
                },
            }
        )
        return message_id

    async def press(self, callback_data: str) -> None:
        update_id = next(self._ids)
        await self._feed(
            {
                "update_id": update_id,
                "callback_query": {
                    "id": str(update_id),
                    "chat_instance": "ci",
                    "from": self._from(),
                    "data": callback_data,
                    "message": {
                        "message_id": update_id,
                        "date": 0,
                        "chat": {"id": self.user_id, "type": "private"},
                        "text": "...",
                    },
                },
            }
        )

    async def _feed(self, payload: dict[str, Any]) -> None:
        update = Update.model_validate(payload, context={"bot": self.bot})
        await self.dispatcher.feed_update(self.bot, update, **self.context)

    def as_user(
        self, user_id: int, first_name: str, language_code: str | None = "uz"
    ) -> Conversation:
        """Another user chatting with the same bot (shared dispatcher, session and ids)."""
        other = Conversation(
            self.dispatcher,
            self.bot,
            user_id=user_id,
            first_name=first_name,
            language_code=language_code,
            context=self.context,
        )
        other._ids = self._ids
        return other


def recording_bot(token: str = "123456:" + "T" * 35) -> Bot:
    return Bot(token, session=RecordingSession())
