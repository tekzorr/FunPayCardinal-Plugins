from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr HourlyHeatmap"
VERSION = "1.0.0"
DESCRIPTION = "Тепловая карта продаж по часам и дням недели: показывает пиковое время заказов и выручки · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2009-7e4c-4d8a-9f11-2a2b3c4d5e09"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrHourlyHeatmap")
DATA_DIR = Path("storage/plugins/tekzorr_heatmap")
DB_PATH = DATA_DIR / "heatmap.db"
_LOCK = threading.RLock()
DAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def _db() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def _init_db() -> None:
    with _LOCK:
        c = _db()
        try:
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS order_times (
                    order_id TEXT PRIMARY KEY,
                    hour INTEGER,
                    weekday INTEGER,
                    amount REAL,
                    created_at REAL
                )
                """
            )
            c.commit()
        finally:
            c.close()


def on_new_order(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    order = getattr(event, "order", None)
    if not order:
        return
    oid = str(getattr(order, "id", "") or "")
    if not oid:
        return
    dt = datetime.now()
    amt = float(getattr(order, "sum", 0.0) or 0.0)
    with _LOCK:
        c = _db()
        try:
            c.execute(
                "INSERT OR IGNORE INTO order_times (order_id, hour, weekday, amount, created_at) VALUES (?,?,?,?,?)",
                (oid, dt.hour, dt.weekday(), amt, time.time()),
            )
            c.commit()
        finally:
            c.close()


def build_heatmap_text(days: int = 30) -> str:
    cutoff = time.time() - days * 86400
    with _LOCK:
        c = _db()
        try:
            h_rows = c.execute(
                "SELECT hour, COUNT(*) as cnt, SUM(amount) as rev FROM order_times WHERE created_at >= ? GROUP BY hour ORDER BY rev DESC",
                (cutoff,),
            ).fetchall()
            d_rows = c.execute(
                "SELECT weekday, COUNT(*) as cnt, SUM(amount) as rev FROM order_times WHERE created_at >= ? GROUP BY weekday ORDER BY weekday ASC",
                (cutoff,),
            ).fetchall()
        finally:
            c.close()
    if not h_rows:
        return f"📊 <b>{NAME}</b>\n\nЗа последние {days} дн. ещё не накоплено заказов для тепловой карты."
    lines = [f"📊 <b>Тепловая карта продаж (за {days} дн.)</b>\n", "🔥 <b>ТОП-5 пиковых часов:</b>"]
    for r in h_rows[:5]:
        lines.append(f"• <b>{r['hour']:02d}:00–{r['hour']:02d}:59</b> — {r['cnt']} зак. (<b>{r['rev']:.0f} ₽</b>)")
    lines.append("\n📅 <b>По дням недели:</b>")
    max_rev = max((float(r["rev"]) for r in d_rows), default=1.0) or 1.0
    for r in d_rows:
        bars = max(1, int(round(float(r["rev"]) / max_rev * 8)))
        lines.append(f"{DAYS_RU[int(r['weekday'])]}: {'🟩' * bars} {r['cnt']} зак. ({r['rev']:.0f} ₽)")
    lines.append("\n<i>Tekzorr Hub · @tekzorr_fpc</i>")
    return "\n".join(lines)


def init_plugin(cardinal: "Cardinal") -> None:
    _init_db()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [("heatmap", "Тепловая карта пиковых часов и дней продаж", True)])

    @bot.message_handler(commands=["heatmap"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 30
        bot.reply_to(m, build_heatmap_text(days), parse_mode="HTML")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_ORDER = [on_new_order]
BIND_TO_DELETE = []
