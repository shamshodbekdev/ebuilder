from __future__ import annotations

from ebuilder.application.bots.catalog import DEFAULT_CATALOG
from ebuilder.presentation.telegram.templates.registry import TEMPLATE_ROUTERS


def test_every_registered_template_is_sold() -> None:
    sold = {t.code for t in DEFAULT_CATALOG.templates}
    assert set(TEMPLATE_ROUTERS) <= sold


def test_router_factories_build_fresh_routers() -> None:
    for make in TEMPLATE_ROUTERS.values():
        assert make() is not make()


def test_every_sold_template_is_implemented() -> None:
    # A template sold without an implementation would take money and serve nothing.
    sold = {t.code for t in DEFAULT_CATALOG.templates}
    assert sold == set(TEMPLATE_ROUTERS)
