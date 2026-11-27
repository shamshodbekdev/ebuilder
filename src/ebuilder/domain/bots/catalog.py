"""What can be bought: bot templates and subscription plans.

Prices are always computed here, on the server, from codes. Clients send a template code and a
plan code, never an amount (ANALYSIS.md §3.1, item 3: competitors read prices from callback
data and could be made to sell bots for free).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, TypeVar

from ebuilder.domain.shared.errors import DomainError, ValidationError
from ebuilder.domain.shared.money import TIYIN_PER_UZS, Money

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


class UnknownTemplateError(DomainError):
    code = "unknown_template"


class UnknownPlanError(DomainError):
    code = "unknown_plan"


@dataclass(frozen=True, slots=True)
class Plan:
    """A subscription length with a discount relative to paying monthly."""

    code: str
    months: int
    discount_percent: int = 0

    def __post_init__(self) -> None:
        if self.months < 1:
            raise ValidationError("plan must last at least one month")
        if not 0 <= self.discount_percent < 100:
            raise ValidationError("discount must be within 0-99%")

    @property
    def period(self) -> timedelta:
        # Billing months are 30 days, so every plan has the same length in every month.
        return timedelta(days=30 * self.months)


@dataclass(frozen=True, slots=True)
class Template:
    code: str
    titles: Mapping[str, str]  # language code -> title
    descriptions: Mapping[str, str]
    monthly_price: Money
    # Update types the bot needs; passed to setWebhook so Telegram sends nothing else.
    allowed_updates: tuple[str, ...] = ("message", "callback_query")

    def __post_init__(self) -> None:
        if "uz" not in self.titles or "uz" not in self.descriptions:
            raise ValidationError(f"template {self.code!r} needs Uzbek texts")
        if self.monthly_price.tiyin % TIYIN_PER_UZS:
            raise ValidationError("template prices must be whole UZS")

    def title(self, language: str) -> str:
        return self.titles.get(language, self.titles["uz"])

    def description(self, language: str) -> str:
        return self.descriptions.get(language, self.descriptions["uz"])

    def price(self, plan: Plan) -> Money:
        """Full price for ``plan``, rounded down to whole UZS in the customer's favour."""
        gross = self.monthly_price * plan.months
        net_uzs = gross.tiyin * (100 - plan.discount_percent) // (100 * TIYIN_PER_UZS)
        return Money.from_uzs(net_uzs)


_Coded = TypeVar("_Coded", Template, Plan)


@dataclass(frozen=True, slots=True)
class Catalog:
    templates: tuple[Template, ...]
    plans: tuple[Plan, ...]
    _by_template: dict[str, Template] = field(init=False, repr=False, compare=False)
    _by_plan: dict[str, Plan] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_template", _index(self.templates, "template"))
        object.__setattr__(self, "_by_plan", _index(self.plans, "plan"))

    def template(self, code: str) -> Template:
        try:
            return self._by_template[code]
        except KeyError:
            raise UnknownTemplateError(code) from None

    def plan(self, code: str) -> Plan:
        try:
            return self._by_plan[code]
        except KeyError:
            raise UnknownPlanError(code) from None

    def quote(self, template_code: str, plan_code: str) -> tuple[Template, Plan, Money]:
        template, plan = self.template(template_code), self.plan(plan_code)
        return template, plan, template.price(plan)


def _index(items: Iterable[_Coded], kind: str) -> dict[str, _Coded]:
    index: dict[str, _Coded] = {}
    for item in items:
        if item.code in index:
            raise ValidationError(f"duplicate {kind} code {item.code!r}")
        index[item.code] = item
    return index
