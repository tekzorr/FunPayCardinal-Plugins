from __future__ import annotations

import logging
import random
import sqlite3
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from telebot.types import InlineKeyboardButton as B
from telebot.types import InlineKeyboardMarkup as K

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr PromoBroadcaster"
VERSION = "1.0.0"
DESCRIPTION = "Аккуратная рассылка акций и новинок по прошлым покупателям FunPay с безопасными паузами · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2006-7e4c-4d8a-9f11-2a2b3c4d5e06"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrPromoBroadcaster")
DATA_DIR = Path("storage/plugins/tekzorr_promo_bc")
DB_PATH = DATA_DIR / "buyers_chats.db"
_LOCK = threading.RLock()
_CANCEL = threading.Event()
_RUNNING = False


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
                CREATE TABLE IF NOT EXISTS buyer_chats (
                    chat_id INTEGER PRIMARY KEY,
                    buyer TEXT,
                    last_lot TEXT,
                    last_order_at REAL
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
    chat_id = getattr(order, "chat_id", None)
    if not chat_id:
        return
    with _LOCK:
        c = _db()
        try:
            c.execute(
                "INSERT OR REPLACE INTO buyer_chats (chat_id, buyer, last_lot, last_order_at) VALUES (?,?,?,?)",
                (int(chat_id), str(getattr(order, "buyer_username", "") or ""), str(getattr(order, "description", "") or "")[:120], time.time()),
            )
            c.commit()
        finally:
            c.close()


def _run_bc(cardinal: "Cardinal", admin_chat: int, text: str, kw_filter: str = "") -> None:
    global _RUNNING
    _RUNNING = True
    _CANCEL.clear()
    sent = err = 0
    tg = getattr(cardinal, "telegram", None)
    bot = getattr(tg, "bot", None) if tg else None
    try:
        with _LOCK:
            c = _db()
            try:
                rows = c.execute("SELECT * FROM buyer_chats ORDER BY last_order_at DESC LIMIT 200").fetchall()
            finally:
                c.close()
        targets = [r for r in rows if not kw_filter or kw_filter.lower() in str(r["last_lot"]).lower()]
        for r in targets:
            if _CANCEL.is_set():
                break
            try:
                cardinal.send_message(int(r["chat_id"]), text.format(buyer=r["buyer"]), str(r["buyer"]))
                sent += 1
            except Exception:
                err += 1
            time.sleep(random.uniform(15.0, 28.0))
    finally:
        _RUNNING = False
        if bot:
            bot.send_message(
                admin_chat,
                f"📣 <b>Рассылка FunPay завершена!</b>\n• Отправлено: <b>{sent}</b> · Ошибок: <b>{err}</b>",
                parse_mode="HTML",
            )


def init_plugin(cardinal: "Cardinal") -> None:
    _init_db()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("fp_broadcast", "Рассылка по прошлым покупателям FunPay", True),
        ("fp_broadcast_stop", "Остановить текущую рассылку FunPay", True),
    ])

    @bot.message_handler(commands=["fp_broadcast"])
    def _cmd_bc(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        if _RUNNING:
            bot.reply_to(m, "⏳ Рассылка уже идёт. Остановить: <code>/fp_broadcast_stop</code>", parse_mode="HTML")
            return
        body = (m.text or "").split(maxsplit=1)
        if len(body) < 2:
            with _LOCK:
                c = _db()
                cnt = c.execute("SELECT COUNT(*) FROM buyer_chats").fetchone()[0]
                c.close()
            bot.reply_to(
                m,
                f"📣 <b>{NAME} v{VERSION}</b>\n\n"
                f"В базе прошлых покупателей: <b>{cnt}</b>\n"
                f"Запуск: <code>/fp_broadcast Привет, {{buyer}}! У нас скидки -20% до конца дня!</code>\n"
                f"С фильтром по лоту: <code>/fp_broadcast steam | Текст акции</code>\n"
                f"<i>Безопасная задержка 15–28 сек между чатами · @tekzorr_fpc</i>",
                parse_mode="HTML",
            )
            return
        raw = body[1].strip()
        kw, txt = ([x.strip() for x in raw.split("|", 1)] if "|" in raw else ("", raw))
        threading.Thread(target=_run_bc, args=(cardinal, m.chat.id, txt, kw), daemon=True).start()
        kb = K()
        kb.row(B("⏹ Остановить рассылку", callback_data="tz_pbc_stop"))
        bot.send_message(m.chat.id, f"🚀 Запустил безопасную рассылку (фильтр: <code>{kw or 'все'}</code>)…", parse_mode="HTML", reply_markup=kb)

    @bot.message_handler(commands=["fp_broadcast_stop"])
    def _cmd_stop(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        _CANCEL.set()
        bot.reply_to(m, "⏹ Останавливаю рассылку…")

    @bot.callback_query_handler(func=lambda c: c.data == "tz_pbc_stop")
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        _CANCEL.set()
        bot.answer_callback_query(c.id, "⏹ Останавливаю…")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_ORDER = [on_new_order]
BIND_TO_DELETE = [lambda *a, **kw: _CANCEL.set()]
