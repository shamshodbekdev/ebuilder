from __future__ import annotations

import re
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from dishka.integrations.aiogram import FromDishka

from ebuilder.application.payments.create_checkout_deposit import (
    CreateCheckoutDeposit,
    CreateCheckoutDepositCommand,
)
from ebuilder.application.payments.create_humo_deposit import (
    CreateHumoDeposit,
    CreateHumoDepositCommand,
)
from ebuilder.application.ports.payments import PaymentGatewayError
from ebuilder.config import Settings
from ebuilder.domain.shared.errors import DomainError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import User
from ebuilder.presentation.telegram.platform.callbacks import TopupCb
from ebuilder.presentation.telegram.platform.errors import error_text
from ebuilder.presentation.telegram.platform.keyboards import main_menu, pay_link, providers
from ebuilder.presentation.telegram.platform.states import TopupFlow
from ebuilder.presentation.telegram.platform.texts import menu_labels, t

log = structlog.get_logger(__name__)

_AMOUNT = re.compile(r"^\d{1,9}$")
_TASHKENT = ZoneInfo("Asia/Tashkent")


def available_providers(settings: Settings) -> list[str]:
    configured = {"checkout": settings.checkout, "humo": settings.humo}
    return [code for code, cfg in configured.items() if cfg is not None]


async def choose_provider(message: Message, lang: str, settings: FromDishka[Settings]) -> None:
    codes = available_providers(settings)
    if not codes:
        await message.answer(t(lang, "topup.no_providers"))
        return
    await message.answer(t(lang, "topup.choose_provider"), reply_markup=providers(lang, codes))


async def ask_amount(
    query: CallbackQuery,
    callback_data: TopupCb,
    lang: str,
    state: FSMContext,
    settings: FromDishka[Settings],
) -> None:
    await query.answer()
    if callback_data.provider not in available_providers(settings) or query.message is None:
        return
    await state.set_state(TopupFlow.waiting_amount)
    await state.update_data(provider=callback_data.provider)
    await query.message.answer(t(lang, "topup.ask_amount"))


async def create_deposit(
    message: Message, user: User, lang: str, state: FSMContext, dishka_container: Any
) -> None:
    raw = (message.text or "").replace(" ", "").replace(",", "").replace(".", "")
    if not _AMOUNT.match(raw):
        await message.answer(t(lang, "topup.bad_amount"))
        return
    provider = (await state.get_data()).get("provider")
    await state.clear()
    assert user.id is not None
    amount = Money.from_uzs(int(raw))
    try:
        if provider == "checkout":
            create_checkout = await dishka_container.get(CreateCheckoutDeposit)
            created = await create_checkout(CreateCheckoutDepositCommand(user.id, amount))
            await message.answer(
                t(lang, "topup.checkout_ready", amount=created.amount),
                reply_markup=pay_link(lang, created.pay_url),
            )
        elif provider == "humo":
            create_humo = await dishka_container.get(CreateHumoDeposit)
            humo = await create_humo(CreateHumoDepositCommand(user.id, amount))
            await message.answer(
                t(
                    lang,
                    "topup.humo_instructions",
                    amount=humo.amount_to_pay,
                    card=_group(humo.card_number),
                    holder=humo.card_holder,
                    expires=humo.expires_at.astimezone(_TASHKENT).strftime("%H:%M"),
                ),
                reply_markup=main_menu(lang),
            )
    except PaymentGatewayError:
        await message.answer(t(lang, "error.payment_gateway"), reply_markup=main_menu(lang))
    except DomainError as exc:
        await message.answer(error_text(lang, exc), reply_markup=main_menu(lang))


def _group(card: str) -> str:
    return " ".join(card[i : i + 4] for i in range(0, len(card), 4))


def build_router() -> Router:
    """A fresh router per dispatcher: aiogram routers can have only one parent."""
    router = Router(name="platform.topup")
    router.message.register(choose_provider, F.text.in_(menu_labels("menu.topup")))
    router.callback_query.register(ask_amount, TopupCb.filter())
    router.message.register(create_deposit, TopupFlow.waiting_amount, F.text)
    return router
