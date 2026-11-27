"""Tenant bot templates: each template is an Aiogram ``Router`` factory keyed by template code.

A template's handlers receive ``tenant: TenantBot`` in their data (passed by ``TenantRuntime``),
and resolve use cases through Dishka (``FromDishka[...]``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from aiogram import Router

# Filled in by the template modules; the catalog test requires every sold template to be here.
TEMPLATE_ROUTERS: dict[str, Callable[[], Router]] = {}
