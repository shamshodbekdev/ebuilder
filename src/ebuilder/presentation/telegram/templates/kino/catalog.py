"""Owner side of the movie-code template: the catalog (list, card and per-movie actions).

Registered behind ``from_owner`` like the rest of the admin panel; every use case scopes the
movie id to the tenant bot, so a forged callback cannot reach another bot's movies.
"""

from __future__ import annotations

from html import escape

from aiogram import Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from dishka.integrations.aiogram import FromDishka

from ebuilder.application.bots.resolve_tenant import TenantBot
from ebuilder.application.tenants.movies import (
    MAX_CODES_PER_BATCH,
    DeleteMovie,
    GenerateAccessCodes,
    GetMovieCard,
    ListMovies,
    MovieCard,
    RevokeUnusedCodes,
    SetMoviePrice,
)
from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.tenants.movies import (
    MovieId,
    MovieIsFreeError,
    MovieNotFoundError,
    format_access_code,
)
from ebuilder.presentation.telegram.templates.kino.admin import (
    CodesForm,
    PriceForm,
    admin_menu,
    cancel_menu,
    is_free_label,
    lang_of,
)
from ebuilder.presentation.telegram.templates.kino.callbacks import MovieCb, MoviesPageCb
from ebuilder.presentation.telegram.templates.kino.render import (
    parse_price,
    price_bounds,
    price_label,
    t,
)


async def _render_list(
    lang: str, tenant: TenantBot, list_movies: ListMovies, page: int
) -> tuple[str, InlineKeyboardMarkup | None]:
    result = await list_movies(tenant.bot_id, page)
    if not result.movies:
        return t(lang, "list.empty"), None
    text = t(lang, "list.header", page=result.page + 1, pages=result.pages)
    rows: list[list[InlineKeyboardButton]] = []
    for movie in result.movies:
        assert movie.id is not None
        price = price_label(lang, movie.price)
        text += t(lang, "list.row", code=movie.code, title=movie.title, price=price)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{movie.code} · {movie.title[:40]}",
                    callback_data=MovieCb(action="open", movie_id=movie.id).pack(),
                )
            ]
        )
    nav = []
    if result.page > 0:
        nav.append(
            InlineKeyboardButton(text="◀️", callback_data=MoviesPageCb(page=result.page - 1).pack())
        )
    if result.page + 1 < result.pages:
        nav.append(
            InlineKeyboardButton(text="▶️", callback_data=MoviesPageCb(page=result.page + 1).pack())
        )
    if nav:
        rows.append(nav)
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def list_movies(
    message: Message, state: FSMContext, tenant: TenantBot, movies: FromDishka[ListMovies]
) -> None:
    await state.clear()
    text, markup = await _render_list(lang_of(message), tenant, movies, 0)
    await message.answer(text, reply_markup=markup)


async def list_page(
    callback: CallbackQuery,
    callback_data: MoviesPageCb,
    tenant: TenantBot,
    movies: FromDishka[ListMovies],
) -> None:
    text, markup = await _render_list(lang_of(callback), tenant, movies, callback_data.page)
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.edit_text(text, reply_markup=markup)


def card_view(lang: str, card: MovieCard) -> tuple[str, InlineKeyboardMarkup]:
    movie = card.movie
    assert movie.id is not None

    def button(key: str, action: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(
            text=t(lang, key), callback_data=MovieCb(action=action, movie_id=movie.id).pack()
        )

    rows = []
    if not movie.is_free:
        rows += [[button("card.codes", "codes")], [button("card.revoke", "revoke")]]
    rows += [[button("card.price", "price"), button("card.delete", "delete")]]
    text = t(
        lang,
        "card",
        title=movie.title,
        code=movie.code,
        price=price_label(lang, movie.price),
        issued=card.codes.issued,
        redeemed=card.codes.redeemed,
        revoked=card.codes.revoked,
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _card(
    callback: CallbackQuery, tenant: TenantBot, cards: GetMovieCard, movie_id: MovieId
) -> MovieCard | None:
    try:
        return await cards(tenant.bot_id, movie_id)
    except MovieNotFoundError:
        await callback.answer(t(lang_of(callback), "gone"), show_alert=True)
        return None


async def _edit(callback: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None) -> None:
    if isinstance(callback.message, Message):
        await callback.message.edit_text(text, reply_markup=markup)


async def movie_open(
    callback: CallbackQuery,
    callback_data: MovieCb,
    tenant: TenantBot,
    cards: FromDishka[GetMovieCard],
) -> None:
    card = await _card(callback, tenant, cards, MovieId(callback_data.movie_id))
    if card is None:
        return
    await callback.answer()
    await _edit(callback, *card_view(lang_of(callback), card))


async def movie_codes(
    callback: CallbackQuery,
    callback_data: MovieCb,
    state: FSMContext,
    bot: Bot,
    tenant: TenantBot,
    cards: FromDishka[GetMovieCard],
) -> None:
    lang = lang_of(callback)
    card = await _card(callback, tenant, cards, MovieId(callback_data.movie_id))
    if card is None:
        return
    if card.movie.is_free:
        await callback.answer(t(lang, "card.free_no_codes"), show_alert=True)
        return
    await state.set_state(CodesForm.count)
    await state.update_data(movie_id=callback_data.movie_id)
    await callback.answer()
    await bot.send_message(
        callback.from_user.id,
        t(lang, "codes.count", max=MAX_CODES_PER_BATCH),
        reply_markup=cancel_menu(lang),
    )


async def movie_revoke(
    callback: CallbackQuery,
    callback_data: MovieCb,
    tenant: TenantBot,
    cards: FromDishka[GetMovieCard],
    revoke: FromDishka[RevokeUnusedCodes],
) -> None:
    lang = lang_of(callback)
    movie_id = MovieId(callback_data.movie_id)
    try:
        count = await revoke(tenant.bot_id, movie_id)
    except MovieNotFoundError:
        await callback.answer(t(lang, "gone"), show_alert=True)
        return
    await callback.answer(t(lang, "codes.revoked", count=count), show_alert=True)
    card = await cards(tenant.bot_id, movie_id)
    await _edit(callback, *card_view(lang, card))


async def movie_price(
    callback: CallbackQuery,
    callback_data: MovieCb,
    state: FSMContext,
    bot: Bot,
    tenant: TenantBot,
    cards: FromDishka[GetMovieCard],
) -> None:
    lang = lang_of(callback)
    if await _card(callback, tenant, cards, MovieId(callback_data.movie_id)) is None:
        return
    await state.set_state(PriceForm.amount)
    await state.update_data(movie_id=callback_data.movie_id)
    await callback.answer()
    await bot.send_message(
        callback.from_user.id,
        t(lang, "price.ask", **price_bounds()),
        reply_markup=cancel_menu(lang, free=True),
    )


async def movie_delete(
    callback: CallbackQuery,
    callback_data: MovieCb,
    tenant: TenantBot,
    cards: FromDishka[GetMovieCard],
) -> None:
    lang = lang_of(callback)
    movie_id = MovieId(callback_data.movie_id)
    card = await _card(callback, tenant, cards, movie_id)
    if card is None:
        return
    await callback.answer()
    text = t(lang, "card.delete_confirm", title=card.movie.title, code=card.movie.code)
    await _edit(callback, text, _delete_confirm(lang, movie_id))


async def movie_delete_yes(
    callback: CallbackQuery,
    callback_data: MovieCb,
    tenant: TenantBot,
    delete: FromDishka[DeleteMovie],
) -> None:
    lang = lang_of(callback)
    try:
        await delete(tenant.bot_id, MovieId(callback_data.movie_id))
    except MovieNotFoundError:
        await callback.answer(t(lang, "gone"), show_alert=True)
        return
    await callback.answer()
    await _edit(callback, t(lang, "card.deleted"), None)


def _delete_confirm(lang: str, movie_id: MovieId) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=t(lang, "card.delete_yes"),
                    callback_data=MovieCb(action="delete_yes", movie_id=movie_id).pack(),
                ),
                InlineKeyboardButton(
                    text=t(lang, "card.back"),
                    callback_data=MovieCb(action="open", movie_id=movie_id).pack(),
                ),
            ]
        ]
    )


async def codes_count(
    message: Message,
    state: FSMContext,
    tenant: TenantBot,
    generate: FromDishka[GenerateAccessCodes],
    cards: FromDishka[GetMovieCard],
) -> None:
    lang = lang_of(message)
    raw = (message.text or "").strip()
    if not raw.isdigit() or not 1 <= int(raw) <= MAX_CODES_PER_BATCH:
        await message.answer(t(lang, "codes.count_wrong", max=MAX_CODES_PER_BATCH))
        return
    movie_id = MovieId(int((await state.get_data())["movie_id"]))
    await state.clear()
    try:
        codes = await generate(tenant.bot_id, movie_id, int(raw))
        title = (await cards(tenant.bot_id, movie_id)).movie.title
    except (MovieNotFoundError, MovieIsFreeError):
        await message.answer(t(lang, "gone"), reply_markup=admin_menu(lang))
        return
    listing = "\n".join(f"<code>{escape(format_access_code(c))}</code>" for c in codes)
    header = t(lang, "codes.header", title=title, count=len(codes))
    await message.answer(
        f"{header}\n\n{listing}\n\n{t(lang, 'codes.footer')}", reply_markup=admin_menu(lang)
    )


async def price_amount(
    message: Message, state: FSMContext, tenant: TenantBot, set_price: FromDishka[SetMoviePrice]
) -> None:
    lang = lang_of(message)
    try:
        price = None if is_free_label(message.text) else parse_price(message.text)
    except ValidationError:
        await message.answer(t(lang, "add.price_wrong", **price_bounds()))
        return
    movie_id = MovieId(int((await state.get_data())["movie_id"]))
    await state.clear()
    try:
        movie = await set_price(tenant.bot_id, movie_id, price)
    except MovieNotFoundError:
        await message.answer(t(lang, "gone"), reply_markup=admin_menu(lang))
        return
    await message.answer(
        t(lang, "price.done", price=price_label(lang, movie.price)), reply_markup=admin_menu(lang)
    )
