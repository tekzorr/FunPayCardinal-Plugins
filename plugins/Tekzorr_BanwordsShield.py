from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr BanwordsShield"
VERSION = "1.0.0"
DESCRIPTION = "Сканер банвордов и опасных формулировок FunPay в лотах и текстах перед публикацией · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a1009-7e4c-4d8a-9f11-1a2b3c4d5e09"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrBanwordsShield")

RISK_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("Внешние мессенджеры (TG/DS/VK/WA)", re.compile(r"\b(telegram|телеграм|тг|t\.me|discord|дискорд|дс|whatsapp|ватсап|vk\.com|вк)\b", re.I)),
    ("Внешние ссылки / контакты", re.compile(r"(https?://|@[A-Za-z0-9_]{4,}|\+7\d{9,})", re.I)),
    ("Перевод оплаты мимо FunPay", re.compile(r"\b(на карту|сбербанк|тинькофф|крипт\w*|usdt|переведи напрямую|без комиссии мимо)\b", re.I)),
    ("Запрещённые/рисковые слова", re.compile(r"\b(брут|стиллер|фишинг|взлом\w*|краден\w*|кардинг|вбив|чит\w*)\b", re.I)),
    ("Вымогательство отзыва", re.compile(r"\b(только после 5|поставь 5 звезд иначе|гарантия только за отзыв)\b", re.I)),
]


def scan_text(text: str) -> list[tuple[str, list[str]]]:
    findings = []
    for label, pat in RISK_RULES:
        hits = sorted(set(m.group(0) for m in pat.finditer(text or "")))
        if hits:
            findings.append((label, hits[:5]))
    return findings


def init_plugin(cardinal: "Cardinal") -> None:
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("fp_check", "Проверить текст на банворды FunPay: /fp_check <текст>", True),
        ("fp_scan_lots", "Просканировать свои лоты на риски бана", True),
    ])

    @bot.message_handler(commands=["fp_check"])
    def _cmd_check(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            bot.reply_to(m, "Использование: <code>/fp_check текст вашего лота</code>", parse_mode="HTML")
            return
        hits = scan_text(parts[1])
        if not hits:
            bot.reply_to(m, "✅ <b>Опасных слов и контактов не найдено!</b> Текст безопасен для FunPay.", parse_mode="HTML")
            return
        lines = ["⚠️ <b>Обнаружены риски нарушения правил FunPay:</b>\n"]
        for label, words in hits:
            lines.append(f"• <b>{label}:</b> <code>{', '.join(words)}</code>")
        lines.append("\n<i>Удалите эти упоминания перед публикацией · @tekzorr_fpc</i>")
        bot.reply_to(m, "\n".join(lines), parse_mode="HTML")

    @bot.message_handler(commands=["fp_scan_lots"])
    def _cmd_scan_lots(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        try:
            user = cardinal.account.get_user(cardinal.account.id)
            lots = list(user.get_lots() or [])
        except Exception as e:
            bot.reply_to(m, f"❌ Не удалось получить список лотов: {e}")
            return
        risky = []
        for lot in lots:
            desc = str(getattr(lot, "description", "") or "")
            hits = scan_text(desc)
            if hits:
                risky.append((getattr(lot, "id", "?"), desc[:55], [h[0] for h in hits]))
        if not risky:
            bot.reply_to(m, f"✅ Проверено <b>{len(lots)}</b> лотов — рисков бана не обнаружено!", parse_mode="HTML")
            return
        lines = [f"⚠️ <b>Найдено {len(risky)} рискованных лотов из {len(lots)}:</b>\n"]
        for lid, title, cats in risky[:15]:
            lines.append(f"• <code>#{lid}</code> {title}…\n  ↳ <i>{', '.join(cats)}</i>")
        lines.append("\n<i>Tekzorr Hub · @tekzorr_fpc</i>")
        bot.reply_to(m, "\n".join(lines), parse_mode="HTML")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_DELETE = []
