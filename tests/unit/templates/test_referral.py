from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from aiogram.methods import SendMessage

from ebuilder.presentation.telegram.templates.referral import build_router
from ebuilder.presentation.telegram.templates.referral.texts import TEXTS
from tests.unit.templates.conftest import OWNER_ID

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from aiogram import Router

    from ebuilder.application.bots.resolve_tenant import TenantBot
    from tests.fakes import FakeDatabase
    from tests.telegram_harness import Conversation


@pytest.fixture
async def chat(
    open_chat: Callable[[Callable[[], Router]], AsyncIterator[Conversation]],
) -> AsyncIterator[Conversation]:
    async for conversation in open_chat(build_router):
        yield conversation


def keyboard_labels(message: SendMessage) -> list[str]:
    markup = message.reply_markup
    assert markup is not None
    return [b.text for row in markup.keyboard for b in row]  # type: ignore[union-attr]


async def test_start_greets_and_shows_menu(chat: Conversation, db: FakeDatabase) -> None:
    await chat.say("/start")
    reply = chat.session.last_message()
    assert "Ali" in reply.text
    assert keyboard_labels(reply) == [TEXTS["uz"]["menu.link"], TEXTS["uz"]["menu.top"]]
    assert len(db.state.members) == 1


async def test_owner_sees_statistics_button(chat: Conversation) -> None:
    owner = chat.as_user(OWNER_ID, "Owner")
    await owner.say("/start")
    assert TEXTS["uz"]["menu.stats"] in keyboard_labels(chat.session.last_message())


async def test_invite_link_points_at_tenant_bot(chat: Conversation, tenant: TenantBot) -> None:
    await chat.say("/start")
    await chat.say(TEXTS["uz"]["menu.link"])
    reply = chat.session.last_message()
    assert f"https://t.me/{tenant.username}?start=ref_4242" in reply.text
    assert "<b>0</b>" in reply.text


async def test_friend_joining_via_link_notifies_referrer(
    chat: Conversation, db: FakeDatabase
) -> None:
    await chat.say("/start")
    friend = chat.as_user(5005, "Vali")
    chat.session.clear()
    await friend.say("/start ref_4242")

    sent = chat.session.of(SendMessage)
    notification = next(m for m in sent if m.chat_id == 4242)
    assert "Vali" in notification.text
    assert "<b>1</b>" in notification.text

    # A repeated /start with the link neither re-credits nor re-notifies.
    chat.session.clear()
    await friend.say("/start ref_4242")
    assert all(m.chat_id != 4242 for m in chat.session.of(SendMessage))
    await chat.say(TEXTS["uz"]["menu.link"])
    assert "<b>1</b>" in chat.session.last_message().text


async def test_referrer_who_blocked_bot_does_not_break_join(chat: Conversation) -> None:
    await chat.say("/start")
    chat.session.blocked_chats.add(4242)
    friend = chat.as_user(5005, "Vali")
    chat.session.clear()
    await friend.say("/start ref_4242")  # would raise if the 403 were not contained
    sent = chat.session.of(SendMessage)
    assert any(m.chat_id == 5005 and "Vali" in m.text for m in sent)  # friend welcomed
    assert any(m.chat_id == 4242 for m in sent)  # notification was attempted


async def test_self_referral_does_nothing(chat: Conversation, db: FakeDatabase) -> None:
    await chat.say("/start ref_4242")
    [member] = db.state.members.values()
    assert member.referrer_telegram_id is None


async def test_leaderboard_escapes_names(chat: Conversation) -> None:
    await chat.say("/start")
    for uid, name in ((6001, "<script>x</script>"), (6002, "B")):
        await chat.as_user(uid, name).say("/start ref_4242")
    await chat.say(TEXTS["uz"]["menu.top"])
    text = chat.session.last_message().text
    assert "🥇 Ali - 2" in text
    await chat.as_user(6001, "<script>x</script>").say("/start")
    await chat.say(TEXTS["uz"]["menu.top"])
    assert "<script>" not in chat.session.last_message().text


async def test_empty_leaderboard(chat: Conversation) -> None:
    await chat.say(TEXTS["uz"]["menu.top"])
    assert chat.session.last_message().text == TEXTS["uz"]["top.empty"]


async def test_statistics_are_owner_only(chat: Conversation) -> None:
    await chat.say("/start")
    chat.session.clear()
    await chat.say(TEXTS["uz"]["menu.stats"])  # a regular member typing the label
    assert chat.session.of(SendMessage) == []

    owner = chat.as_user(OWNER_ID, "Owner")
    await owner.say(TEXTS["uz"]["menu.stats"])
    text = chat.session.last_message().text
    assert "<b>1</b>" in text  # one member so far (the owner pressed stats without /start)


async def test_russian_user_gets_russian_texts(chat: Conversation) -> None:
    chat.language_code = "ru"
    await chat.say("/start")
    assert "Здравствуйте" in chat.session.last_message().text
    await chat.say(TEXTS["ru"]["menu.link"])
    assert "Ваша пригласительная ссылка" in chat.session.last_message().text


async def test_any_other_message_shows_menu(chat: Conversation) -> None:
    await chat.say("hello?")
    assert chat.session.last_message().reply_markup is not None
