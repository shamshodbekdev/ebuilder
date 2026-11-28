"""Movie-code template ("kino"): users send a code and get the movie; paid movies are
unlocked with one-time access codes, bought through the owner's own Checkout.uz shop."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from magic_filter import MagicFilter

from ebuilder.domain.tenants.movies import normalize_access_code, parse_public_code
from ebuilder.presentation.telegram.templates.common import labels
from ebuilder.presentation.telegram.templates.kino import admin, catalog, viewer
from ebuilder.presentation.telegram.templates.kino.callbacks import (
    BuyCb,
    CheckCb,
    MovieCb,
    MoviesPageCb,
    PaymentsCb,
    WatchCb,
)
from ebuilder.presentation.telegram.templates.kino.texts import TEXTS

CODE = "kino"


def _label(key: str) -> MagicFilter:
    return F.text.in_(labels(TEXTS, key))


def build_router() -> Router:
    router = Router(name="template.kino")
    private = F.chat.type == "private"
    owner, owner_cb = admin.from_owner, admin.from_owner_cb
    msg, cb = router.message.register, router.callback_query.register

    # Order matters. Owner commands and menu buttons first (they also leave any form), then
    # the owner's forms, then what anyone may send.
    msg(admin.admin_start, CommandStart(), owner, private)
    msg(admin.cancel, Command("cancel"), owner, private)
    msg(admin.cancel, _label("admin.cancel"), owner, private)
    msg(admin.add_begin, _label("admin.add"), owner, private)
    msg(catalog.list_movies, _label("admin.list"), owner, private)
    msg(admin.payments_menu, _label("admin.payments"), owner, private)
    msg(admin.stats, _label("admin.stats"), owner, private)
    msg(admin.add_media, StateFilter(admin.AddMovieForm.media), owner, private)
    msg(admin.add_title, StateFilter(admin.AddMovieForm.title), owner, private)
    msg(admin.add_price, StateFilter(admin.AddMovieForm.price), owner, private)
    msg(catalog.price_amount, StateFilter(admin.PriceForm.amount), owner, private)
    msg(catalog.codes_count, StateFilter(admin.CodesForm.count), owner, private)
    msg(admin.key_input, StateFilter(admin.KeyForm.key), owner, private)

    deep_link = CommandStart(deep_link=True, magic=F.args.func(parse_public_code))
    msg(viewer.start_with_code, deep_link, private)
    msg(viewer.welcome, CommandStart(), private)
    msg(viewer.public_code, F.text.func(parse_public_code), private)
    msg(viewer.access_code, F.text.func(normalize_access_code), private)
    msg(admin.owner_fallback, owner, private)
    msg(viewer.hint, private)

    for action, handler in (
        ("open", catalog.movie_open),
        ("codes", catalog.movie_codes),
        ("revoke", catalog.movie_revoke),
        ("price", catalog.movie_price),
        ("delete", catalog.movie_delete),
        ("delete_yes", catalog.movie_delete_yes),
    ):
        cb(handler, MovieCb.filter(F.action == action), owner_cb)
    cb(catalog.list_page, MoviesPageCb.filter(), owner_cb)
    cb(admin.payments_action, PaymentsCb.filter(), owner_cb)
    cb(viewer.buy, BuyCb.filter())
    cb(viewer.check_payment, CheckCb.filter())
    cb(viewer.watch, WatchCb.filter())
    return router


__all__ = ["CODE", "build_router"]
