from __future__ import annotations

from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from dishka.integrations.aiogram import FromDishka

from ebuilder.application.bots.create_bot import CreateBot, CreateBotCommand
from ebuilder.application.bots.renew_bot import RenewBot, RenewBotCommand
from ebuilder.application.users.account import ListMyBots
from ebuilder.domain.bots.catalog import Catalog
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.errors import DomainError
from ebuilder.domain.users.entities import User
from ebuilder.presentation.telegram.platform.callbacks import (
    PlanCb,
    RenewCb,
    RenewPlanCb,
    TemplateCb,
)
from ebuilder.presentation.telegram.platform.errors import error_text
from ebuilder.presentation.telegram.platform.keyboards import (
    main_menu,
    plans,
    renewable,
    renewal_plans,
    templates,
)
from ebuilder.presentation.telegram.platform.states import CreateBotFlow
from ebuilder.presentation.telegram.platform.texts import menu_labels, t

log = structlog.get_logger(__name__)

_TASHKENT = ZoneInfo("Asia/Tashkent")


def _date(value: datetime) -> str:
    return value.astimezone(_TASHKENT).strftime("%d.%m.%Y")


async def choose_template(message: Message, lang: str, catalog: FromDishka[Catalog]) -> None:
    await message.answer(t(lang, "bots.choose_template"), reply_markup=templates(lang, catalog))


async def choose_plan(
    query: CallbackQuery, callback_data: TemplateCb, lang: str, catalog: FromDishka[Catalog]
) -> None:
    await query.answer()
    try:
        template = catalog.template(callback_data.code)
    except DomainError:
        return
    if query.message is not None:
        await query.message.answer(
            t(
                lang,
                "bots.template_card",
                title=template.title(lang),
                description=template.description(lang),
            ),
            reply_markup=plans(lang, catalog, template),
        )


async def ask_token(
    query: CallbackQuery,
    callback_data: PlanCb,
    lang: str,
    state: FSMContext,
    catalog: FromDishka[Catalog],
) -> None:
    await query.answer()
    try:
        template, plan, price = catalog.quote(callback_data.template, callback_data.plan)
    except DomainError:
        return
    await state.set_state(CreateBotFlow.waiting_token)
    await state.update_data(template=template.code, plan=plan.code)
    if query.message is not None:
        await query.message.answer(
            t(lang, "bots.ask_token", title=template.title(lang), months=plan.months, price=price)
        )


async def receive_token(
    message: Message,
    user: User,
    lang: str,
    state: FSMContext,
    create_bot: FromDishka[CreateBot],
) -> None:
    token = message.text or ""
    # The token grants full control of the user's bot: remove it from the chat history.
    try:
        await message.delete()
    except TelegramBadRequest:
        log.info("platform.token_message_not_deleted")
    data = await state.get_data()
    progress = await message.answer(t(lang, "bots.creating"))
    assert user.id is not None
    try:
        created = await create_bot(
            CreateBotCommand(
                owner_id=user.id,
                template_code=str(data.get("template", "")),
                plan_code=str(data.get("plan", "")),
                token=token,
                request_id=f"{message.chat.id}:{message.message_id}",
            )
        )
    except DomainError as exc:
        await progress.edit_text(error_text(lang, exc))
        if exc.code != "invalid_bot_token":  # a wrong token may be re-sent; anything else ends
            await state.clear()
        return
    await state.clear()
    await progress.edit_text(
        t(
            lang,
            "bots.created",
            username=created.username,
            paid_until=_date(created.paid_until),
            balance=created.balance_after,
        )
    )


async def my_bots(
    message: Message,
    user: User,
    lang: str,
    list_bots: FromDishka[ListMyBots],
    catalog: FromDishka[Catalog],
) -> None:
    assert user.id is not None
    bots = await list_bots(user.id)
    if not bots:
        await message.answer(t(lang, "bots.list_empty"), reply_markup=main_menu(lang))
        return
    text = t(lang, "bots.list_header")
    for bot in bots:
        text += t(
            lang,
            "bots.list_item",
            username=bot.username,
            template=catalog.template(bot.template_code).title(lang),
            status=t(lang, f"bots.status.{bot.status.value}"),
            paid_until=_date(bot.paid_until),
        )
    # The reply keyboard stays; the inline one offers renewal right under the list.
    await message.answer(text, reply_markup=renewable(lang, bots) or main_menu(lang))


async def choose_renewal_plan(
    query: CallbackQuery,
    callback_data: RenewCb,
    user: User,
    lang: str,
    list_bots: FromDishka[ListMyBots],
    catalog: FromDishka[Catalog],
) -> None:
    await query.answer()
    assert user.id is not None
    # Only the requester's own bots are listed, so a forged id simply matches nothing.
    bot = next((b for b in await list_bots(user.id) if str(b.bot_id) == callback_data.bot), None)
    if bot is None or query.message is None:
        return
    template = catalog.template(bot.template_code)
    await query.message.answer(
        t(
            lang,
            "bots.renew_card",
            username=bot.username,
            status=t(lang, f"bots.status.{bot.status.value}"),
            paid_until=_date(bot.paid_until),
        ),
        reply_markup=renewal_plans(lang, catalog, template, str(bot.bot_id)),
    )


async def renew(
    query: CallbackQuery,
    callback_data: RenewPlanCb,
    user: User,
    lang: str,
    renew_bot: FromDishka[RenewBot],
) -> None:
    await query.answer()
    message = query.message
    if not isinstance(message, Message):
        return
    try:
        bot_id = BotId(UUID(callback_data.bot))
    except ValueError:
        return
    assert user.id is not None
    try:
        renewed = await renew_bot(
            RenewBotCommand(
                owner_id=user.id,
                bot_id=bot_id,
                plan_code=callback_data.plan,
                # One charge per button: a double tap on the same plan is a no-op.
                request_id=f"{message.chat.id}:{message.message_id}:{callback_data.plan}",
            )
        )
    except DomainError as exc:
        await message.answer(error_text(lang, exc))
        return
    text = t(
        lang,
        "bots.renewed",
        username=renewed.username,
        paid_until=_date(renewed.paid_until),
        price=renewed.price,
        balance=renewed.balance_after,
    )
    if renewed.reactivated:
        text += t(lang, "bots.reactivated")
    await message.edit_text(text)  # also removes the plan buttons


def build_router() -> Router:
    """A fresh router per dispatcher: aiogram routers can have only one parent."""
    router = Router(name="platform.bots")
    router.message.register(choose_template, F.text.in_(menu_labels("menu.create_bot")))
    router.callback_query.register(choose_plan, TemplateCb.filter())
    router.callback_query.register(ask_token, PlanCb.filter())
    router.message.register(receive_token, CreateBotFlow.waiting_token, F.text)
    router.message.register(my_bots, F.text.in_(menu_labels("menu.my_bots")))
    router.callback_query.register(choose_renewal_plan, RenewCb.filter())
    router.callback_query.register(renew, RenewPlanCb.filter())
    return router
