from __future__ import annotations

from aiogram import Router

from ebuilder.presentation.telegram.platform.handlers import account, bots, start, topup
from ebuilder.presentation.telegram.platform.middleware import UserMiddleware


def build_platform_router() -> Router:
    root = Router(name="platform")
    middleware = UserMiddleware()
    root.message.middleware(middleware)
    root.callback_query.middleware(middleware)
    # start first: /start and /cancel must work from any FSM state.
    root.include_routers(
        start.build_router(), account.build_router(), topup.build_router(), bots.build_router()
    )
    return root
