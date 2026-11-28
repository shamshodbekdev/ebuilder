"""Template code -> router factory. Every template sold in the catalog must appear here."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ebuilder.presentation.telegram.templates import feedback, kino, referral

if TYPE_CHECKING:
    from collections.abc import Callable

    from aiogram import Router

TEMPLATE_ROUTERS: dict[str, Callable[[], Router]] = {
    referral.CODE: referral.build_router,
    feedback.CODE: feedback.build_router,
    kino.CODE: kino.build_router,
}
