from __future__ import annotations

from datetime import timedelta

import pytest

from ebuilder.application.bots.catalog import DEFAULT_CATALOG
from ebuilder.domain.bots.catalog import (
    Catalog,
    Plan,
    Template,
    UnknownPlanError,
    UnknownTemplateError,
)
from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.shared.money import Money


def template(**kw: object) -> Template:
    fields: dict[str, object] = {
        "code": "demo",
        "titles": {"uz": "Demo", "ru": "Демо"},
        "descriptions": {"uz": "D"},
        "monthly_price": Money.from_uzs(10_000),
    }
    fields.update(kw)
    return Template(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("plan", "expected_uzs"),
    [
        (Plan("1m", 1), 10_000),
        (Plan("3m", 3, discount_percent=10), 27_000),
        (Plan("6m", 6, discount_percent=15), 51_000),
    ],
)
def test_price_applies_discount(plan: Plan, expected_uzs: int) -> None:
    assert template().price(plan) == Money.from_uzs(expected_uzs)


def test_discounted_price_rounds_down_to_whole_uzs() -> None:
    priced = template(monthly_price=Money.from_uzs(9_999)).price(Plan("x", 1, discount_percent=33))
    assert priced == Money.from_uzs(6_699)  # 6 699.33 rounded in the customer's favour
    assert priced.tiyin % 100 == 0


def test_plan_period_and_validation() -> None:
    assert Plan("3m", 3).period == timedelta(days=90)
    with pytest.raises(ValidationError):
        Plan("0m", 0)
    with pytest.raises(ValidationError):
        Plan("free", 1, discount_percent=100)


def test_template_validation_and_language_fallback() -> None:
    t = template()
    assert t.title("ru") == "Демо"
    assert t.title("en") == "Demo"  # falls back to Uzbek
    with pytest.raises(ValidationError):
        template(titles={"ru": "only russian"})
    with pytest.raises(ValidationError):
        template(monthly_price=Money(150))


def test_catalog_lookup_and_quote() -> None:
    catalog = Catalog(templates=(template(),), plans=(Plan("1m", 1),))
    t, p, price = catalog.quote("demo", "1m")
    assert (t.code, p.code, price) == ("demo", "1m", Money.from_uzs(10_000))
    with pytest.raises(UnknownTemplateError):
        catalog.template("nope")
    with pytest.raises(UnknownPlanError):
        catalog.plan("99y")


def test_catalog_rejects_duplicate_codes() -> None:
    with pytest.raises(ValidationError, match="duplicate template"):
        Catalog(templates=(template(), template()), plans=())
    with pytest.raises(ValidationError, match="duplicate plan"):
        Catalog(templates=(), plans=(Plan("1m", 1), Plan("1m", 2)))


def test_default_catalog_is_consistent() -> None:
    codes = {t.code for t in DEFAULT_CATALOG.templates}
    assert codes == {"referral", "feedback", "kino"}
    for t in DEFAULT_CATALOG.templates:
        assert {"uz", "ru"} <= set(t.titles)
        for plan in DEFAULT_CATALOG.plans:
            assert t.price(plan) <= t.monthly_price * plan.months
