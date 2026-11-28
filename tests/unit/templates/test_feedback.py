"""Feedback template conversations through the real tenant dispatcher and use cases."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from aiogram.methods import CopyMessage, SendMessage

from ebuilder.domain.tenants.feedback import FeedbackStatus
from ebuilder.presentation.telegram.templates.feedback import build_router
from ebuilder.presentation.telegram.templates.feedback.texts import TEXTS
from tests.unit.templates.conftest import OWNER_ID

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from aiogram import Router

    from ebuilder.domain.tenants.feedback import Feedback
    from tests.fakes import FakeDatabase
    from tests.telegram_harness import Conversation

UZ, RU = TEXTS["uz"], TEXTS["ru"]
PHOTO = [{"file_id": "p", "file_unique_id": "u", "width": 1, "height": 1}]


@pytest.fixture
async def chat(
    open_chat: Callable[[Callable[[], Router]], AsyncIterator[Conversation]],
) -> AsyncIterator[Conversation]:
    async for conversation in open_chat(build_router):
        yield conversation


@pytest.fixture
def owner(chat: Conversation) -> Conversation:
    return chat.as_user(OWNER_ID, "Owner")


def keyboard_labels(message: SendMessage) -> list[str]:
    markup = message.reply_markup
    assert markup is not None
    return [b.text for row in markup.keyboard for b in row]  # type: ignore[union-attr]


def to_owner(chat: Conversation) -> list[SendMessage | CopyMessage]:
    return [
        r
        for r in chat.session.of(SendMessage) + chat.session.of(CopyMessage)
        if r.chat_id == OWNER_ID
    ]


def only_feedback(db: FakeDatabase) -> Feedback:
    [feedback] = db.state.feedback.values()
    return feedback


async def write(chat: Conversation, text: str) -> None:
    await chat.say(UZ["menu.write"])
    await chat.say(text)


async def test_start_shows_write_button(chat: Conversation, db: FakeDatabase) -> None:
    await chat.say("/start")
    reply = chat.session.last_message()
    assert "Ali" in reply.text
    assert keyboard_labels(reply) == [UZ["menu.write"]]
    assert len(db.state.members) == 1


async def test_owner_start_explains_replying(owner: Conversation) -> None:
    await owner.say("/start")
    reply = owner.session.last_message()
    assert reply.text == UZ["owner.welcome"]
    assert keyboard_labels(reply) == [UZ["menu.stats"]]


async def test_text_is_relayed_to_owner_with_sender_header(
    chat: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    await chat.say(UZ["menu.write"])
    assert keyboard_labels(chat.session.last_message()) == [UZ["menu.cancel"]]
    await chat.say("Narxlar qancha? <script>")

    [relayed] = to_owner(chat)
    assert isinstance(relayed, SendMessage)
    assert 'href="tg://user?id=4242"' in relayed.text
    assert "Narxlar qancha? &lt;script&gt;" in relayed.text
    assert chat.session.last_message().text == UZ["sent"]
    feedback = only_feedback(db)
    assert feedback.status is FeedbackStatus.DELIVERED
    assert feedback.owner_message_id is not None


async def test_media_is_copied_with_header_in_caption(chat: Conversation, db: FakeDatabase) -> None:
    await chat.say("/start")
    await chat.say(UZ["menu.write"])
    photo_id = await chat.send({"photo": PHOTO, "caption": "Mana chek"})

    [copied] = to_owner(chat)
    assert isinstance(copied, CopyMessage)
    assert (copied.from_chat_id, copied.message_id) == (4242, photo_id)
    assert copied.caption is not None
    assert "tg://user?id=4242" in copied.caption
    assert "Mana chek" in copied.caption
    assert only_feedback(db).status is FeedbackStatus.DELIVERED


async def test_empty_message_is_rejected_and_user_can_retry(
    chat: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    await chat.say(UZ["menu.write"])
    await chat.say("\u3164")  # renders as an empty message
    assert chat.session.last_message().text == UZ["error.empty"]
    assert db.state.feedback == {}
    await chat.say("Endi to'g'ri")  # still in the writing state
    assert chat.session.last_message().text == UZ["sent"]


async def test_unsupported_and_too_long_content_is_explained(
    chat: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    await chat.say(UZ["menu.write"])
    await chat.send({"location": {"latitude": 41.3, "longitude": 69.2}})
    assert chat.session.last_message().text == UZ["error.unsupported"]
    await chat.say("x" * 5000)
    assert "3800" in chat.session.last_message().text
    assert db.state.feedback == {}
    assert to_owner(chat) == []


async def test_messages_outside_the_writing_state_are_not_relayed(
    chat: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    await chat.say("Salom")
    assert chat.session.last_message().text == UZ["hint"]
    assert db.state.feedback == {}


@pytest.mark.parametrize("how", ["button", "command"])
async def test_cancel_leaves_the_writing_state(
    chat: Conversation, db: FakeDatabase, how: str
) -> None:
    await chat.say("/start")
    await chat.say(UZ["menu.write"])
    await chat.say(UZ["menu.cancel"] if how == "button" else "/cancel")
    assert chat.session.last_message().text == UZ["cancelled"]
    await chat.say("Salom")
    assert chat.session.last_message().text == UZ["hint"]
    assert db.state.feedback == {}


async def test_start_resets_the_writing_state(chat: Conversation, db: FakeDatabase) -> None:
    await chat.say(UZ["menu.write"])
    await chat.say("/start")
    await chat.say("Salom")
    assert db.state.feedback == {}


async def test_spam_is_rate_limited(chat: Conversation, db: FakeDatabase) -> None:
    await chat.say("/start")
    for i in range(5):
        await write(chat, f"Xabar {i}")
        assert chat.session.last_message().text == UZ["sent"]
    await write(chat, "Yana bitta")
    assert chat.session.last_message().text == UZ["error.rate_limited"].format(minutes=10)
    assert len(to_owner(chat)) == 5
    assert len(db.state.feedback) == 5


async def test_unreachable_owner_is_reported_and_not_counted(
    chat: Conversation, db: FakeDatabase
) -> None:
    chat.session.blocked_chats.add(OWNER_ID)  # the owner never started their bot
    await chat.say("/start")
    for _ in range(6):
        await write(chat, "Javob bering")
        assert chat.session.last_message().text == UZ["error.unavailable"]
    assert {f.status for f in db.state.feedback.values()} == {FeedbackStatus.FAILED}
    chat.session.blocked_chats.clear()
    await write(chat, "Endi-chi?")  # failures did not use up the spam quota
    assert chat.session.last_message().text == UZ["sent"]


async def test_redelivered_update_is_relayed_once(chat: Conversation, db: FakeDatabase) -> None:
    await chat.say("/start")
    await chat.say(UZ["menu.write"])
    message_id = await chat.say("Bir marta")
    await chat.say(UZ["menu.write"])
    chat.session.clear()
    await chat.send({"text": "Bir marta"}, message_id=message_id)  # Telegram retried
    assert chat.session.requests == []
    assert len(db.state.feedback) == 1


async def test_owner_reply_reaches_the_user_threaded(
    chat: Conversation, owner: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    await chat.say(UZ["menu.write"])
    question_id = await chat.say("Yetkazib berish bormi?")
    relayed_id = only_feedback(db).owner_message_id
    assert relayed_id is not None

    chat.session.clear()
    answer_id = await owner.say("Ha, bepul!", reply_to=relayed_id)
    [copy] = chat.session.of(CopyMessage)
    assert (copy.chat_id, copy.from_chat_id, copy.message_id) == (4242, OWNER_ID, answer_id)
    assert copy.reply_parameters is not None
    assert copy.reply_parameters.message_id == question_id
    assert copy.reply_parameters.allow_sending_without_reply is True
    assert chat.session.last_message().text == UZ["owner.replied"]
    assert only_feedback(db).answered_at is not None


async def test_owner_reply_to_other_message_is_explained(
    chat: Conversation, owner: Conversation
) -> None:
    await owner.say("/start")
    await owner.say("Hello", reply_to=99_999)
    assert owner.session.last_message().text == UZ["owner.not_feedback"]
    assert owner.session.of(CopyMessage) == []


async def test_owner_reply_to_user_who_blocked_the_bot(
    chat: Conversation, owner: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    await write(chat, "Savol")
    relayed_id = only_feedback(db).owner_message_id
    assert relayed_id is not None
    chat.session.blocked_chats.add(4242)
    await owner.say("Javob", reply_to=relayed_id)
    assert owner.session.last_message().text == UZ["owner.user_unreachable"]
    assert only_feedback(db).answered_at is None


async def test_owner_blocks_and_unblocks_a_spammer(
    chat: Conversation, owner: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    await write(chat, "Spam")
    relayed_id = only_feedback(db).owner_message_id
    assert relayed_id is not None

    await owner.say("/block", reply_to=relayed_id)
    assert owner.session.last_message().text == UZ["owner.blocked"]
    await owner.say("/block", reply_to=relayed_id)
    assert owner.session.last_message().text == UZ["owner.already_blocked"]
    await write(chat, "Yana spam")
    assert chat.session.last_message().text == UZ["error.blocked"]
    assert len(db.state.feedback) == 1
    assert owner.session.of(CopyMessage) == []  # /block was not relayed to the user

    await owner.say("/unblock", reply_to=relayed_id)
    assert owner.session.last_message().text == UZ["owner.unblocked"]
    await owner.say("/unblock", reply_to=relayed_id)
    assert owner.session.last_message().text == UZ["owner.not_blocked"]
    await write(chat, "Uzr")
    assert chat.session.last_message().text == UZ["sent"]


async def test_block_without_reply_is_not_a_block(
    chat: Conversation, owner: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    await owner.say("/block")
    assert owner.session.last_message().text == UZ["owner.welcome"]
    assert all(not m.is_blocked for m in db.state.members.values())


async def test_users_cannot_use_owner_actions(chat: Conversation, db: FakeDatabase) -> None:
    await chat.say("/start")
    await write(chat, "Savol")
    relayed_id = only_feedback(db).owner_message_id
    assert relayed_id is not None
    chat.session.clear()
    await chat.say("/block", reply_to=relayed_id)  # a user guessing the owner's message id
    await chat.say(UZ["menu.stats"])
    assert all(not m.is_blocked for m in db.state.members.values())
    assert chat.session.of(CopyMessage) == []
    assert {m.text for m in chat.session.of(SendMessage)} == {UZ["hint"]}


async def test_owner_does_not_enter_the_writing_state(
    owner: Conversation, db: FakeDatabase
) -> None:
    await owner.say(UZ["menu.write"])
    await owner.say("Salom")
    assert owner.session.last_message().text == UZ["owner.welcome"]
    assert db.state.feedback == {}


async def test_owner_statistics(chat: Conversation, owner: Conversation, db: FakeDatabase) -> None:
    await owner.say("/start")
    await chat.say("/start")
    await write(chat, "Birinchi")
    await write(chat, "Ikkinchi")
    first = min(db.state.feedback.values(), key=lambda f: f.sender_message_id)
    assert first.owner_message_id is not None
    await owner.say("Javob", reply_to=first.owner_message_id)
    await owner.say(UZ["menu.stats"])
    text = owner.session.last_message().text
    assert "Foydalanuvchilar: <b>2</b>" in text  # the user and the owner
    assert "Jami xabarlar: <b>2</b>" in text
    assert "Javob berilmagan: <b>1</b>" in text


async def test_russian_user(chat: Conversation) -> None:
    chat.language_code = "ru"
    await chat.say("/start")
    assert keyboard_labels(chat.session.last_message()) == [RU["menu.write"]]
    await chat.say(RU["menu.write"])
    await chat.say("Здравствуйте")
    assert chat.session.last_message().text == RU["sent"]


async def test_group_chats_are_ignored(chat: Conversation) -> None:
    await chat._feed(
        {
            "update_id": 1,
            "message": {
                "message_id": 1,
                "date": 0,
                "chat": {"id": -100, "type": "group"},
                "from": chat._from(),
                "text": "/start",
            },
        }
    )
    assert chat.session.requests == []
