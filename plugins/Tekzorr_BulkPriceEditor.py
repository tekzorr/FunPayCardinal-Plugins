from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr BulkPriceEditor"
VERSION = "1.0.0"
DESCRIPTION = "Массовое изменение цен лотов на ±%, фикс или красивое округление (.99 / кратно 10) с откатом · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2002-7e4c-4d8a-9f11-2a2b3c4d5e02"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrBulkPriceEditor")
DATA_DIR = Path("storage/plugins/tekzorr_bulk_price")
UNDO_PATH = DATA_DIR / "last_undo.json"


def _apply_formula(price: float, expr: str) -> float:
    e = expr.strip().lower()
    if e == "round99":
        return max(1.0, math.floor(price) + 0.99)
    if e == "round10":
        return max(10.0, float(round(price / 10.0) * 10))
    if e.endswith("%"):
        pct = float(e[:-1])
        return max(1.0, round(price * (1.0 + pct / 100.0), 2))
    delta = float(e)
    return max(1.0, round(price + delta, 2))


def init_plugin(cardinal: "Cardinal") -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("bulk_price", "Массово изменить цены: /bulk_price фильтр +10%|-5%|round99", True),
        ("bulk_undo", "Откатить последнее массовое изменение цен", True),
    ])

    @bot.message_handler(commands=["bulk_price"])
    def _cmd_bulk(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=2)
        if len(parts) < 3:
            bot.reply_to(
                m,
                "🏷 <b>Tekzorr BulkPriceEditor</b>\n\n"
                "Формат: <code>/bulk_price фильтр изменение</code>\n"
                "• <code>/bulk_price all +10%</code> — поднять все лоты на 10%\n"
                "• <code>/bulk_price steam -5%</code> — снизить лоты со словом steam на 5%\n"
                "• <code>/bulk_price all round99</code> — округлить все цены до .99\n"
                "• <code>/bulk_price all round10</code> — округлить кратно 10 ₽\n"
                "Откат: <code>/bulk_undo</code> · <i>@tekzorr_fpc</i>",
                parse_mode="HTML",
            )
            return
        flt, expr = parts[1].strip().lower(), parts[2].strip()
        try:
            _apply_formula(100.0, expr)
        except Exception:
            bot.reply_to(m, "❌ Неверный формат изменения. Пример: <code>+10%</code>, <code>-50</code>, <code>round99</code>.", parse_mode="HTML")
            return
        try:
            user = cardinal.account.get_user(cardinal.account.id)
            lots = list(user.get_lots() or [])
        except Exception as e:
            bot.reply_to(m, f"❌ Ошибка получения лотов: {e}")
            return

        undo_map: dict[str, float] = {}
        changed = 0
        for lot in lots:
            desc = str(getattr(lot, "description", "") or "").lower()
            if flt not in ("all", "*") and flt not in desc:
                continue
            lid = getattr(lot, "id", None)
            if not lid:
                continue
            try:
                fields = cardinal.account.get_lot_fields(int(lid))
                old_p = float(getattr(fields, "price", 0.0) or 0.0)
                if old_p <= 0:
                    continue
                new_p = _apply_formula(old_p, expr)
                if abs(new_p - old_p) < 0.01:
                    continue
                undo_map[str(lid)] = old_p
                fields.price = new_p
                cardinal.account.save_lot(fields)
                changed += 1
            except Exception as e:
                LOG.warning(f"BulkPrice lot {lid} error: {e}")

        if undo_map:
            UNDO_PATH.write_text(json.dumps(undo_map, indent=2), encoding="utf-8")
        bot.reply_to(
            m,
            f"✅ <b>Цены обновлены!</b> Изменено лотов: <b>{changed}</b> (фильтр: <code>{flt}</code>, правило: <code>{expr}</code>).\n"
            f"Для отката введите <code>/bulk_undo</code>.",
            parse_mode="HTML",
        )

    @bot.message_handler(commands=["bulk_undo"])
    def _cmd_undo(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        if not UNDO_PATH.is_file():
            bot.reply_to(m, "⚠️ Нет сохранённой точки отката.")
            return
        undo_map = json.loads(UNDO_PATH.read_text(encoding="utf-8"))
        restored = 0
        for lid_s, old_p in undo_map.items():
            try:
                fields = cardinal.account.get_lot_fields(int(lid_s))
                fields.price = float(old_p)
                cardinal.account.save_lot(fields)
                restored += 1
            except Exception:
                pass
        UNDO_PATH.unlink(missing_ok=True)
        bot.reply_to(m, f"↩️ Откат выполнен: возвращены цены для <b>{restored}</b> лотов.", parse_mode="HTML")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_DELETE = []
