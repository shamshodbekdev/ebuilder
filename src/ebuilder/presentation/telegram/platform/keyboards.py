from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from ebuilder.presentation.telegram.platform.callbacks import (
    LanguageCb,
    PlanCb,
    RenewCb,
    RenewPlanCb,
    TemplateCb,
    TopupCb,
)
from ebuilder.presentation.telegram.platform.texts import LANGUAGE_NAMES, t

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ebuilder.application.users.account import BotSummary
    from ebuilder.domain.bots.catalog import Catalog, Template


def main_menu(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t(lang, "menu.create_bot"))],
            [
                KeyboardButton(text=t(lang, "menu.my_bots")),
                KeyboardButton(text=t(lang, "menu.balance")),
            ],
            [
                KeyboardButton(text=t(lang, "menu.topup")),
                KeyboardButton(text=t(lang, "menu.language")),
            ],
        ],
        resize_keyboard=True,
    )


def templates(lang: str, catalog: Catalog) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=tpl.title(lang), callback_data=TemplateCb(code=tpl.code).pack()
                )
            ]
            for tpl in catalog.templates
        ]
    )


def plans(lang: str, catalog: Catalog, template: Template) -> InlineKeyboardMarkup:
    rows = []
    for plan in catalog.plans:
        label = t(lang, "bots.plan_button", months=plan.months, price=template.price(plan))
        if plan.discount_percent:
            label += t(lang, "bots.plan_discount", discount=plan.discount_percent)
        rows.append(
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=PlanCb(template=template.code, plan=plan.code).pack(),
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def renewable(lang: str, bots: Iterable[BotSummary]) -> InlineKeyboardMarkup | None:
    """One "Renew" button per bot that can be renewed; None if there are none."""
    rows = [
        [
            InlineKeyboardButton(
                text=t(lang, "bots.renew_button", username=bot.username),
                callback_data=RenewCb(bot=str(bot.bot_id)).pack(),
            )
        ]
        for bot in bots
        if bot.status.value in {"active", "suspended"}
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def renewal_plans(
    lang: str, catalog: Catalog, template: Template, bot_id: str
) -> InlineKeyboardMarkup:
    rows = []
    for plan in catalog.plans:
        label = t(lang, "bots.plan_button", months=plan.months, price=template.price(plan))
        if plan.discount_percent:
            label += t(lang, "bots.plan_discount", discount=plan.discount_percent)
        rows.append(
            [
                InlineKeyboardButton(
                    text=label, callback_data=RenewPlanCb(bot=bot_id, plan=plan.code).pack()
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def providers(lang: str, available: Iterable[str]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=t(lang, f"topup.provider.{code}"),
                    callback_data=TopupCb(provider=code).pack(),
                )
            ]
            for code in available
        ]
    )


def pay_link(lang: str, url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t(lang, "topup.pay_button"), url=url)]]
    )


def languages() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=name, callback_data=LanguageCb(code=code).pack())]
            for code, name in LANGUAGE_NAMES.items()
        ]
    )
