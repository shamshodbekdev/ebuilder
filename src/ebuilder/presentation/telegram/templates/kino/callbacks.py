"""Callback data of the movie-code template. Ids only: prices and permissions are always
resolved on the server."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData


class MovieCb(CallbackData, prefix="mv"):
    action: str  # open | codes | revoke | price | delete | delete_yes
    movie_id: int


class MoviesPageCb(CallbackData, prefix="mvp"):
    page: int


class PaymentsCb(CallbackData, prefix="mpay"):
    action: str  # set | remove


class BuyCb(CallbackData, prefix="buy"):
    movie_id: int


class CheckCb(CallbackData, prefix="chk"):
    purchase: str  # uuid hex


class WatchCb(CallbackData, prefix="watch"):
    code: str  # the buyer's own access code, in their own chat
