"""The templates and plans eBuilder sells.

This is product data, kept in code so that every price change is reviewed and versioned. Each
template code must match a tenant template implementation registered in the presentation layer;
a test enforces this once templates exist.
"""

from __future__ import annotations

from ebuilder.domain.bots.catalog import Catalog, Plan, Template
from ebuilder.domain.shared.money import Money

PLANS = (
    Plan(code="1m", months=1),
    Plan(code="3m", months=3, discount_percent=10),
    Plan(code="6m", months=6, discount_percent=15),
)

TEMPLATES = (
    Template(
        code="referral",
        titles={"uz": "Referal bot", "ru": "Реферальный бот", "en": "Referral bot"},
        descriptions={
            "uz": "Do'stlarni taklif qilish havolasi, takliflar reytingi va statistika.",
            "ru": "Реферальные ссылки, рейтинг приглашений и статистика.",
            "en": "Invite links, an invitation leaderboard and statistics.",
        },
        monthly_price=Money.from_uzs(30_000),
    ),
    Template(
        code="feedback",
        titles={"uz": "Murojaat bot", "ru": "Бот обратной связи", "en": "Feedback bot"},
        descriptions={
            "uz": "Foydalanuvchi xabarlari sizga yetkaziladi, javobingiz esa ularga qaytadi.",
            "ru": "Сообщения пользователей приходят вам, ваши ответы уходят им.",
            "en": "User messages reach you, and your replies go back to them.",
        },
        monthly_price=Money.from_uzs(15_000),
    ),
    Template(
        code="kino",
        titles={"uz": "Kino kod bot", "ru": "Кино-бот по коду", "en": "Movie code bot"},
        descriptions={
            "uz": "Kod yuborilganda tegishli kino yoki video yuboriladi.",
            "ru": "По коду бот отправляет нужный фильм или видео.",
            "en": "Sends the matching movie or video when a user sends its code.",
        },
        monthly_price=Money.from_uzs(25_000),
    ),
)

DEFAULT_CATALOG = Catalog(templates=TEMPLATES, plans=PLANS)
