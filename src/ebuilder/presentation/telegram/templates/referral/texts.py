from __future__ import annotations

TEXTS: dict[str, dict[str, str]] = {
    "uz": {
        "menu.link": "🔗 Taklif havolam",
        "menu.top": "🏆 Reyting",
        "menu.stats": "📊 Statistika",
        "welcome": "Assalomu alaykum, <b>{name}</b>!\n\nDo'stlaringizni taklif qiling va reytingda yuqoriga chiqing.",
        "link": "🔗 Sizning taklif havolangiz:\n{link}\n\n👥 Siz taklif qilganlar: <b>{count}</b>",
        "share": "📤 Do'stlarga ulashish",
        "share_text": "Menga qo'shiling!",
        "new_referral": "🎉 Havolangiz orqali yangi a'zo qo'shildi: <b>{name}</b>\n👥 Jami: <b>{count}</b>",
        "top.header": "🏆 Eng faol taklifchilar:\n",
        "top.row": "\n{place} {name} - {count}",
        "top.empty": "Hali hech kim taklif qilmagan. Birinchi bo'ling!",
        "stats": "📊 Statistika\n\n👥 A'zolar: <b>{total}</b>\n🆕 Oxirgi 24 soat: <b>{day}</b>",
        "stats.top": "\n\nTop taklifchilar:",
    },
    "ru": {
        "menu.link": "🔗 Моя ссылка",
        "menu.top": "🏆 Рейтинг",
        "menu.stats": "📊 Статистика",
        "welcome": "Здравствуйте, <b>{name}</b>!\n\nПриглашайте друзей и поднимайтесь в рейтинге.",
        "link": "🔗 Ваша пригласительная ссылка:\n{link}\n\n👥 Вы пригласили: <b>{count}</b>",
        "share": "📤 Поделиться",
        "share_text": "Присоединяйся!",
        "new_referral": "🎉 По вашей ссылке присоединился: <b>{name}</b>\n👥 Всего: <b>{count}</b>",
        "top.header": "🏆 Самые активные:\n",
        "top.row": "\n{place} {name} - {count}",
        "top.empty": "Пока никто никого не пригласил. Будьте первым!",
        "stats": "📊 Статистика\n\n👥 Участников: <b>{total}</b>\n🆕 За 24 часа: <b>{day}</b>",
        "stats.top": "\n\nЛучшие:",
    },
}
