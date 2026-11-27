from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from ebuilder.application.bots.resolve_tenant import ResolveTenantBot
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes import FakeClock, FakeDatabase, FakeUnitOfWork

TOKEN = "123456789:" + "T" * 35


@pytest.fixture
def setup() -> tuple[FakeDatabase, FakeClock, AesGcmTokenCipher, ResolveTenantBot]:
    db, clock, cipher = FakeDatabase(), FakeClock(), AesGcmTokenCipher(b"c" * 32)
    return db, clock, cipher, ResolveTenantBot(FakeUnitOfWork(db), cipher, clock)


def add_bot(
    db: FakeDatabase,
    clock: FakeClock,
    cipher: AesGcmTokenCipher,
    *,
    status: BotStatus = BotStatus.ACTIVE,
    paid_for: timedelta = timedelta(days=1),
    ciphertext: bytes | None = None,
) -> Bot:
    owner = db.add_user(telegram_id=4242)
    assert owner.id
    bot = Bot(
        id=BotId(uuid4()),
        owner_id=owner.id,
        telegram_bot_id=123456789,
        username="tenant_test_bot",
        template_code="feedback",
        token_ciphertext=ciphertext or cipher.encrypt(TOKEN),
        token_fingerprint="f" * 16,
        webhook_id="w" * 24,
        status=status,
        paid_until=clock.now() + paid_for,
    )
    db.state.bots[bot.id] = bot
    return bot


async def test_active_paid_bot_is_resolved_with_decrypted_token(
    setup: tuple[FakeDatabase, FakeClock, AesGcmTokenCipher, ResolveTenantBot],
) -> None:
    db, clock, cipher, resolve = setup
    bot = add_bot(db, clock, cipher)
    tenant = await resolve(bot.webhook_id)
    assert tenant is not None
    assert (tenant.bot_id, tenant.template_code, tenant.owner_telegram_id) == (
        bot.id,
        "feedback",
        4242,
    )
    assert tenant.token == TOKEN
    assert TOKEN not in repr(tenant)


@pytest.mark.parametrize(
    "status", [BotStatus.PENDING, BotStatus.SUSPENDED, BotStatus.DISABLED, BotStatus.DELETED]
)
async def test_inactive_bots_are_not_served(
    setup: tuple[FakeDatabase, FakeClock, AesGcmTokenCipher, ResolveTenantBot],
    status: BotStatus,
) -> None:
    db, clock, cipher, resolve = setup
    bot = add_bot(db, clock, cipher, status=status)
    assert await resolve(bot.webhook_id) is None


async def test_unpaid_bot_is_not_served_even_before_suspension(
    setup: tuple[FakeDatabase, FakeClock, AesGcmTokenCipher, ResolveTenantBot],
) -> None:
    db, clock, cipher, resolve = setup
    bot = add_bot(db, clock, cipher, paid_for=timedelta(0))
    assert await resolve(bot.webhook_id) is None


async def test_unknown_or_undecryptable(
    setup: tuple[FakeDatabase, FakeClock, AesGcmTokenCipher, ResolveTenantBot],
) -> None:
    db, clock, cipher, resolve = setup
    assert await resolve("x" * 24) is None
    foreign = AesGcmTokenCipher(b"z" * 32).encrypt(TOKEN)
    bot = add_bot(db, clock, cipher, ciphertext=foreign)
    assert await resolve(bot.webhook_id) is None
