from __future__ import annotations

import csv
import io
import json
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr ProfitTracker"
VERSION = "1.0.0"
DESCRIPTION = "Бухгалтерия и P&L-аналитика продавца: выручка, комиссия, себестоимость, чистая прибыль и CSV · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a1004-7e4c-4d8a-9f11-1a2b3c4d5e04"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrProfitTracker")
DATA_DIR = Path("storage/plugins/tekzorr_profit")
DB_PATH = DATA_DIR / "profit.db"
CFG_PATH = DATA_DIR / "config.json"
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "fp_fee_pct": 3.5,
    "default_cost_pct": 40.0,
    "keyword_costs": {},  # {"keyword": fixed_cost_rub}
}
CFG: dict[str, Any] = {}


def _db() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _init_storage() -> None:
    global CFG
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CFG_PATH.is_file():
        try:
            CFG = {**DEFAULT_CFG, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
        except Exception:
            CFG = dict(DEFAULT_CFG)
    else:
        CFG = dict(DEFAULT_CFG)
        CFG_PATH.write_text(json.dumps(CFG, indent=2, ensure_ascii=False), encoding="utf-8")
    with _LOCK:
        c = _db()
        try:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS sales (
                    order_id TEXT PRIMARY KEY,
                    buyer TEXT,
                    title TEXT,
                    revenue REAL,
                    cost REAL,
                    fee REAL,
                    profit REAL,
                    created_at REAL
                );
                """
            )
            c.commit()
        finally:
            c.close()


def _estimate_cost(title: str, revenue: float) -> float:
    low = title.lower()
    for kw, fixed in (CFG.get("keyword_costs") or {}).items():
        if str(kw).lower() in low:
            return float(fixed)
    return revenue * (float(CFG.get("default_cost_pct", 40.0)) / 100.0)


def on_new_order(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    order = getattr(event, "order", None)
    if not order:
        return
    oid = str(getattr(order, "id", "") or "")
    if not oid:
        return
    rev = float(getattr(order, "sum", 0.0) or 0.0)
    title = str(getattr(order, "description", "") or "")[:120]
    buyer = str(getattr(order, "buyer_username", "") or "")
    fee = rev * (float(CFG.get("fp_fee_pct", 3.5)) / 100.0)
    cost = _estimate_cost(title, rev)
    profit = rev - fee - cost
    with _LOCK:
        c = _db()
        try:
            c.execute(
                "INSERT OR IGNORE INTO sales (order_id, buyer, title, revenue, cost, fee, profit, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (oid, buyer, title, rev, cost, fee, profit, time.time()),
            )
            c.commit()
        finally:
            c.close()


def _summary_since(seconds: int) -> dict[str, float]:
    cutoff = time.time() - seconds
    with _LOCK:
        c = _db()
        try:
            r = c.execute(
                "SELECT COUNT(*) as cnt, COALESCE(SUM(revenue),0) as rev, COALESCE(SUM(cost),0) as cost, COALESCE(SUM(fee),0) as fee, COALESCE(SUM(profit),0) as prof FROM sales WHERE created_at >= ?",
                (cutoff,),
            ).fetchone()
            return dict(r)
        finally:
            c.close()


def init_plugin(cardinal: "Cardinal") -> None:
    _init_storage()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("profit", "P&L отчёт: выручка и чистая прибыль", True),
        ("profit_cost", "Задать себестоимость: /profit_cost слово цена", True),
        ("profit_csv", "Выгрузить продажи в CSV", True),
    ])

    @bot.message_handler(commands=["profit"])
    def _cmd_profit(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        d1 = _summary_since(86400)
        d7 = _summary_since(86400 * 7)
        d30 = _summary_since(86400 * 30)
        bot.reply_to(
            m,
            f"💰 <b>P&L Отчёт ({NAME})</b>\n\n"
            f"📅 <b>24 часа:</b> {d1['cnt']} зак. · Выручка: <b>{d1['rev']:.0f} ₽</b> · Прибыль: <b>{d1['prof']:.0f} ₽</b>\n"
            f"📆 <b>7 дней:</b> {d7['cnt']} зак. · Выручка: <b>{d7['rev']:.0f} ₽</b> · Прибыль: <b>{d7['prof']:.0f} ₽</b>\n"
            f"🗓 <b>30 дней:</b> {d30['cnt']} зак. · Выручка: <b>{d30['rev']:.0f} ₽</b> · Прибыль: <b>{d30['prof']:.0f} ₽</b>\n\n"
            f"<i>Комиссия FP: {CFG.get('fp_fee_pct')}% · Базовая себест.: {CFG.get('default_cost_pct')}% · @tekzorr_fpc</i>",
            parse_mode="HTML",
        )

    @bot.message_handler(commands=["profit_cost"])
    def _cmd_cost(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 3:
            bot.reply_to(m, "Использование: <code>/profit_cost ключ_слово цена_руб</code>\nПример: <code>/profit_cost stars 120</code>", parse_mode="HTML")
            return
        kw, val = parts[1].lower(), float(parts[2])
        CFG.setdefault("keyword_costs", {})[kw] = val
        CFG_PATH.write_text(json.dumps(CFG, indent=2, ensure_ascii=False), encoding="utf-8")
        bot.reply_to(m, f"✅ Себестоимость для «<code>{kw}</code>» установлена: <b>{val:.2f} ₽</b>", parse_mode="HTML")

    @bot.message_handler(commands=["profit_csv"])
    def _cmd_csv(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        with _LOCK:
            c = _db()
            try:
                rows = c.execute("SELECT * FROM sales ORDER BY created_at DESC LIMIT 500").fetchall()
            finally:
                c.close()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["order_id", "date", "buyer", "title", "revenue", "cost", "fee", "profit"])
        for r in rows:
            dt = datetime.fromtimestamp(r["created_at"]).strftime("%Y-%m-%d %H:%M")
            w.writerow([r["order_id"], dt, r["buyer"], r["title"], r["revenue"], r["cost"], r["fee"], r["profit"]])
        raw = buf.getvalue().encode("utf-8-sig")
        bot.send_document(m.chat.id, ("tekzorr_profit.csv", io.BytesIO(raw)), caption="📊 Экспорт продаж (Tekzorr ProfitTracker)")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_ORDER = [on_new_order]
BIND_TO_DELETE = []
