"""Platform bot texts (Uzbek default, Russian).

Every user-visible string lives here, keyed by a stable id. Domain error codes map to
``error.<code>`` keys, so business logic never contains UI wording. Values may contain HTML;
dynamic values are escaped by ``t()``.
"""

from __future__ import annotations

from html import escape
from typing import Any

_UZ: dict[str, str] = {
    "menu.create_bot": "🤖 Bot yaratish",
    "menu.my_bots": "📋 Botlarim",
    "menu.balance": "💰 Balans",
    "menu.topup": "➕ Hisobni to'ldirish",
    "menu.language": "🌐 Til",
    "start.welcome": (
        "Assalomu alaykum, <b>{name}</b>!\n\n"
        "<b>eBuilder</b> - Telegram botlarini kod yozmasdan yaratish platformasi.\n"
        "Shablonni tanlang, bot tokenini yuboring va botingiz bir zumda ishga tushadi."
    ),
    "balance.summary": "💰 Balansingiz: <b>{balance}</b>",
    "balance.recent_header": "\n\nSo'nggi amallar:",
    "balance.entry": "\n{sign}{amount} · {kind} · {date}",
    "balance.empty": "\n\nHali amallar yo'q.",
    "notify.deposit_credited": (
        "✅ Hisobingiz to'ldirildi: <b>+{amount}</b>\n💰 Joriy balans: <b>{balance}</b>"
    ),
    "notify.bot_suspended": (
        "⏸ <b>@{username}</b> to'xtatildi: obuna muddati {paid_until} da tugadi.\n\n"
        "Bot sozlamalari va ma'lumotlari saqlanadi. Qayta ishga tushirish uchun "
        "«📋 Botlarim» bo'limida «🔄 uzaytirish» tugmasini bosing."
    ),
    "notify.daily_summary": (
        "📊 <b>Kunlik hisobot · {day}</b>\n\n"
        "🤖 Faol botlar: <b>{active}</b>\n"
        "⏳ 3 kun ichida tugaydi: <b>{expiring_soon}</b>\n"
        "⏸ So'nggi 24 soatda to'xtatildi: <b>{ended}</b>{ended_list}\n\n"
        "💰 To'lovlar (24 soat): <b>{deposits}</b> ta, <b>{revenue}</b>"
    ),
    "topup.choose_provider": "To'lov usulini tanlang:",
    "topup.no_providers": "Hozircha to'lov usullari mavjud emas. Keyinroq urinib ko'ring.",
    "topup.provider.checkout": "💳 Click / Payme / Plum",
    "topup.provider.humo": "💳 HUMO karta",
    "topup.ask_amount": "Qancha summa kiritmoqchisiz? (so'mda, masalan: <code>50000</code>)",
    "topup.bad_amount": "Summani raqam bilan yozing, masalan: <code>50000</code>",
    "topup.checkout_ready": (
        "✅ To'lov sahifasi tayyor: <b>{amount}</b>\n"
        "To'lov tasdiqlangach, balansingizga avtomatik qo'shiladi."
    ),
    "topup.pay_button": "💳 To'lash",
    "topup.humo_instructions": (
        "Quyidagi kartaga <b>aynan {amount}</b> o'tkazing:\n\n"
        "<code>{card}</code>\n{holder}\n\n"
        "⚠️ Summa aniq bo'lishi shart: u to'lovingizni aniqlaydi.\n"
        "Muddat: {expires} gacha. Pul tushishi bilan balansingiz avtomatik to'ldiriladi."
    ),
    "bots.choose_template": "Shablonni tanlang:",
    "bots.template_card": "<b>{title}</b>\n{description}\n\nTarifni tanlang:",
    "bots.plan_button": "{months} oy - {price}",
    "bots.plan_discount": " (-{discount}%)",
    "bots.ask_token": (
        "<b>{title}</b>, {months} oy - <b>{price}</b>\n\n"
        "@BotFather orqali bot yarating va uning tokenini shu yerga yuboring.\n"
        "Xavfsizlik uchun token yozilgan xabaringiz o'chiriladi."
    ),
    "bots.creating": "⏳ Bot ulanmoqda...",
    "bots.created": (
        "✅ @{username} ishga tushdi!\nTo'langan muddat: {paid_until} gacha.\nBalans: {balance}"
    ),
    "bots.list_header": "Sizning botlaringiz:",
    "bots.list_item": "\n• @{username} - {template} · {status} · {paid_until} gacha",
    "bots.list_empty": "Sizda hali bot yo'q. «🤖 Bot yaratish» tugmasini bosing.",
    "bots.status.active": "✅ faol",
    "bots.status.suspended": "⏸ to'xtatilgan (to'lov kerak)",
    "bots.status.disabled": "⛔️ o'chirilgan",
    "language.choose": "Tilni tanlang:",
    "language.changed": "✅ Til o'zgartirildi.",
    "cancel": "Bekor qilindi.",
    "kind.deposit": "to'ldirish",
    "kind.refund": "qaytarish",
    "kind.referral_bonus": "bonus",
    "kind.bot_purchase": "bot xaridi",
    "kind.bot_renewal": "bot uzaytirish",
    "kind.adjustment": "tuzatish",
    "error.generic": "⚠️ Kutilmagan xatolik. Birozdan so'ng qayta urinib ko'ring.",
    "error.user_banned": "⛔️ Hisobingiz bloklangan.",
    "error.insufficient_funds": "❌ Balansda mablag' yetarli emas. Avval hisobni to'ldiring.",
    "error.invalid_bot_token": "❌ Token noto'g'ri yoki bekor qilingan. @BotFather dan tekshiring.",
    "error.bot_already_registered": "ℹ️ Bu bot allaqachon eBuilder'ga ulangan.",
    "error.bot_provisioning_failed": "⚠️ Telegram bilan bog'lanib bo'lmadi. Qayta urinib ko'ring.",
    "error.bot_not_renewable": "❌ Bu botni uzaytirib bo'lmaydi.",
    "error.renewal_already_applied": "ℹ️ Bu uzaytirish allaqachon amalga oshirilgan.",
    "error.not_found": "❌ Topilmadi.",
    "bots.renew_button": "🔄 @{username} - uzaytirish",
    "bots.renew_card": (
        "🔄 <b>@{username}</b> obunasini uzaytirish\n"
        "Hozir: {status} · {paid_until} gacha\n\n"
        "Tarifni tanlang (to'lov balansdan yechiladi):"
    ),
    "bots.renewed": (
        "✅ @{username} obunasi {paid_until} gacha uzaytirildi.\n"
        "Yechildi: {price} · Balans: {balance}"
    ),
    "bots.reactivated": "\n▶️ Bot yana ishga tushdi.",
    "error.deposit_amount_out_of_range": "❌ Summa {min} dan {max} gacha bo'lishi kerak.",
    "error.humo_amounts_exhausted": "⚠️ Hozir juda ko'p to'lovlar kutilmoqda. Birozdan so'ng urinib ko'ring.",
    "error.payment_gateway": "⚠️ To'lov tizimi vaqtincha ishlamayapti. Keyinroq urinib ko'ring.",
}

_RU: dict[str, str] = {
    "menu.create_bot": "🤖 Создать бота",
    "menu.my_bots": "📋 Мои боты",
    "menu.balance": "💰 Баланс",
    "menu.topup": "➕ Пополнить",
    "menu.language": "🌐 Язык",
    "start.welcome": (
        "Здравствуйте, <b>{name}</b>!\n\n"
        "<b>eBuilder</b> - платформа для создания Telegram-ботов без кода.\n"
        "Выберите шаблон, отправьте токен бота - и он сразу заработает."
    ),
    "balance.summary": "💰 Ваш баланс: <b>{balance}</b>",
    "balance.recent_header": "\n\nПоследние операции:",
    "balance.entry": "\n{sign}{amount} · {kind} · {date}",
    "balance.empty": "\n\nОпераций пока нет.",
    "notify.deposit_credited": (
        "✅ Баланс пополнен: <b>+{amount}</b>\n💰 Текущий баланс: <b>{balance}</b>"
    ),
    "notify.bot_suspended": (
        "⏸ <b>@{username}</b> приостановлен: подписка закончилась {paid_until}.\n\n"
        "Настройки и данные бота сохранены. Чтобы снова запустить бота, нажмите "
        "«🔄 Продлить» в разделе «📋 Мои боты»."
    ),
    "notify.daily_summary": (
        "📊 <b>Ежедневный отчёт · {day}</b>\n\n"
        "🤖 Активных ботов: <b>{active}</b>\n"
        "⏳ Истекают в течение 3 дней: <b>{expiring_soon}</b>\n"
        "⏸ Приостановлено за 24 часа: <b>{ended}</b>{ended_list}\n\n"
        "💰 Платежи (24 часа): <b>{deposits}</b>, <b>{revenue}</b>"
    ),
    "topup.choose_provider": "Выберите способ оплаты:",
    "topup.no_providers": "Способы оплаты пока недоступны. Попробуйте позже.",
    "topup.provider.checkout": "💳 Click / Payme / Plum",
    "topup.provider.humo": "💳 Карта HUMO",
    "topup.ask_amount": "Какую сумму внести? (в сумах, например: <code>50000</code>)",
    "topup.bad_amount": "Введите сумму числом, например: <code>50000</code>",
    "topup.checkout_ready": (
        "✅ Страница оплаты готова: <b>{amount}</b>\n"
        "После подтверждения оплаты баланс пополнится автоматически."
    ),
    "topup.pay_button": "💳 Оплатить",
    "topup.humo_instructions": (
        "Переведите <b>ровно {amount}</b> на карту:\n\n"
        "<code>{card}</code>\n{holder}\n\n"
        "⚠️ Сумма должна быть точной: по ней определяется ваш платёж.\n"
        "Срок: до {expires}. Баланс пополнится автоматически."
    ),
    "bots.choose_template": "Выберите шаблон:",
    "bots.template_card": "<b>{title}</b>\n{description}\n\nВыберите тариф:",
    "bots.plan_button": "{months} мес. - {price}",
    "bots.plan_discount": " (-{discount}%)",
    "bots.ask_token": (
        "<b>{title}</b>, {months} мес. - <b>{price}</b>\n\n"
        "Создайте бота через @BotFather и отправьте сюда его токен.\n"
        "Сообщение с токеном будет удалено ради безопасности."
    ),
    "bots.creating": "⏳ Подключаем бота...",
    "bots.created": "✅ @{username} запущен!\nОплачено до: {paid_until}.\nБаланс: {balance}",
    "bots.list_header": "Ваши боты:",
    "bots.list_item": "\n• @{username} - {template} · {status} · до {paid_until}",
    "bots.list_empty": "У вас пока нет ботов. Нажмите «🤖 Создать бота».",
    "bots.status.active": "✅ активен",
    "bots.status.suspended": "⏸ приостановлен (нужна оплата)",
    "bots.status.disabled": "⛔️ отключён",
    "language.choose": "Выберите язык:",
    "language.changed": "✅ Язык изменён.",
    "cancel": "Отменено.",
    "kind.deposit": "пополнение",
    "kind.refund": "возврат",
    "kind.referral_bonus": "бонус",
    "kind.bot_purchase": "покупка бота",
    "kind.bot_renewal": "продление",
    "kind.adjustment": "корректировка",
    "error.generic": "⚠️ Непредвиденная ошибка. Попробуйте ещё раз чуть позже.",
    "error.user_banned": "⛔️ Ваш аккаунт заблокирован.",
    "error.insufficient_funds": "❌ Недостаточно средств. Сначала пополните баланс.",
    "error.invalid_bot_token": "❌ Токен неверный или отозван. Проверьте в @BotFather.",
    "error.bot_already_registered": "ℹ️ Этот бот уже подключён к eBuilder.",
    "error.bot_provisioning_failed": "⚠️ Не удалось связаться с Telegram. Попробуйте ещё раз.",
    "error.bot_not_renewable": "❌ Этого бота нельзя продлить.",
    "error.renewal_already_applied": "ℹ️ Это продление уже выполнено.",
    "error.not_found": "❌ Не найдено.",
    "bots.renew_button": "🔄 Продлить @{username}",
    "bots.renew_card": (
        "🔄 Продление подписки <b>@{username}</b>\n"
        "Сейчас: {status} · до {paid_until}\n\n"
        "Выберите тариф (оплата с баланса):"
    ),
    "bots.renewed": (
        "✅ Подписка @{username} продлена до {paid_until}.\nСписано: {price} · Баланс: {balance}"
    ),
    "bots.reactivated": "\n▶️ Бот снова работает.",
    "error.deposit_amount_out_of_range": "❌ Сумма должна быть от {min} до {max}.",
    "error.humo_amounts_exhausted": "⚠️ Сейчас слишком много ожидающих платежей. Попробуйте позже.",
    "error.payment_gateway": "⚠️ Платёжная система временно недоступна. Попробуйте позже.",
}

TEXTS: dict[str, dict[str, str]] = {"uz": _UZ, "ru": _RU}
# Languages offered in the picker; any other language falls back to Uzbek.
LANGUAGE_NAMES = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский"}


def t(language: str, key: str, **values: Any) -> str:
    """Translate ``key``, falling back to Uzbek, and HTML-escape every interpolated value."""
    template = TEXTS.get(language, _UZ).get(key) or _UZ.get(key) or key
    return template.format(**{k: escape(str(v)) for k, v in values.items()})


def menu_labels(key: str) -> set[str]:
    """All translations of a menu button, so handlers match it in any language."""
    return {texts[key] for texts in TEXTS.values() if key in texts}
