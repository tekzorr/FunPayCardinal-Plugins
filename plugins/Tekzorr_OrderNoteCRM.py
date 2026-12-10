from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr OrderNoteCRM"
VERSION = "1.0.0"
DESCRIPTION = "Личные заметки и теги на покупателей FunPay (VIP, проблемный, постоянник) с авто-подсказкой в TG · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2008-7e4c-4d8a-9f11-2a2b3c4d5e08"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrOrderNoteCRM")
DATA_DIR = Path("storage/plugins/tekzorr_note_crm")
DB_PATH = DATA_DIR / "notes.db"
_LOCK = threading.RLock()
_LAST_PING: dict[str, float] = {}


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
                CREATE TABLE IF NOT EXISTS client_notes (
                    username TEXT PRIMARY KEY,
                    tag TEXT DEFAULT '',
                    note TEXT NOT NULL,
                    updated_at REAL
                )
                """
            )
            c.commit()
        finally:
            c.close()


def _get_note(username: str) -> dict[str, Any] | None:
    with _LOCK:
        c = _db()
        try:
            r = c.execute("SELECT * FROM client_notes WHERE username = ?", (username.strip().lower(),)).fetchone()
            return dict(r) if r else None
        finally:
            c.close()


def _notify_note(cardinal: "Cardinal", buyer: str, context: str) -> None:
    if not buyer:
        return
    rec = _get_note(buyer)
    if not rec:
        return
    now = time.time()
    key = buyer.lower()
    if now - _LAST_PING.get(key, 0.0) < 300:
        return
    _LAST_PING[key] = now
    tg = getattr(cardinal, "telegram", None)
    bot = getattr(tg, "bot", None) if tg else None
    if bot:
        for aid in getattr(tg, "authorized_users", {}):
            try:
                bot.send_message(
                    aid,
                    f"🧾 <b>CRM-заметка ({context}):</b> <code>{buyer}</code>\n"
                    f"• Тег: <b>{rec['tag'] or 'без тега'}</b>\n"
                    f"• Заметка: {rec['note']}",
                    parse_mode="HTML",
                )
            except Exception:
                pass


def on_new_order(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    order = getattr(event, "order", None)
    if order:
        _notify_note(cardinal, str(getattr(order, "buyer_username", "") or ""), f"Новый заказ #{getattr(order, 'id', '')}")


def on_new_message(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    msg = getattr(event, "message", None)
    if msg:
        _notify_note(cardinal, str(getattr(msg, "author", "") or ""), "Новое сообщение")


def init_plugin(cardinal: "Cardinal") -> None:
    _init_db()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("note_add", "Добавить заметку: /note_add ник тег | текст", True),
        ("note_get", "Посмотреть заметку: /note_get ник", True),
        ("note_list", "Список всех CRM-заметок", True),
        ("note_del", "Удалить заметку: /note_del ник", True),
    ])

    @bot.message_handler(commands=["note_add"])
    def _cmd_add(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        body = (m.text or "").split(maxsplit=1)
        if len(body) < 2 or "|" not in body[1]:
            bot.reply_to(m, "Формат: <code>/note_add nickname VIP | Постоянник, всегда 5★</code>", parse_mode="HTML")
            return
        left, note = [x.strip() for x in body[1].split("|", 1)]
        lparts = left.split(maxsplit=1)
        uname = lparts[0].lower()
        tag = lparts[1] if len(lparts) > 1 else "Заметка"
        with _LOCK:
            c = _db()
            c.execute("INSERT OR REPLACE INTO client_notes (username, tag, note, updated_at) VALUES (?,?,?,?)", (uname, tag, note, time.time()))
            c.commit()
            c.close()
        bot.reply_to(m, f"✅ Заметка для <code>{uname}</code> [<b>{tag}</b>] сохранена.", parse_mode="HTML")

    @bot.message_handler(commands=["note_get"])
    def _cmd_get(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            return
        rec = _get_note(parts[1])
        if not rec:
            bot.reply_to(m, "❌ Заметка не найдена.")
        else:
            bot.reply_to(m, f"🧾 <code>{rec['username']}</code> [<b>{rec['tag']}</b>]\n{rec['note']}", parse_mode="HTML")

    @bot.message_handler(commands=["note_list"])
    def _cmd_list(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        with _LOCK:
            c = _db()
            rows = c.execute("SELECT * FROM client_notes ORDER BY updated_at DESC LIMIT 20").fetchall()
            c.close()
        if not rows:
            bot.reply_to(m, "🧾 Список заметок пуст.")
            return
        lines = ["🧾 <b>CRM-заметки на покупателей:</b>\n"]
        for r in rows:
            lines.append(f"• <code>{r['username']}</code> [<b>{r['tag']}</b>]: {r['note'][:70]}")
        lines.append("\n<i>Tekzorr Hub · @tekzorr_fpc</i>")
        bot.reply_to(m, "\n".join(lines), parse_mode="HTML")

    @bot.message_handler(commands=["note_del"])
    def _cmd_del(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            return
        with _LOCK:
            c = _db()
            c.execute("DELETE FROM client_notes WHERE username = ?", (parts[1].strip().lower(),))
            c.commit()
            c.close()
        bot.reply_to(m, "✅ Заметка удалена.")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_ORDER = [on_new_order]
BIND_TO_NEW_MESSAGE = [on_new_message]
BIND_TO_DELETE = []
