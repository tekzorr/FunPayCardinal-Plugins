from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from telebot.types import InlineKeyboardButton as B
from telebot.types import InlineKeyboardMarkup as K

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr SmartReminder"
VERSION = "1.0.0"
DESCRIPTION = "Умные каскадные напоминания о подтверждении заказа и отзыве с тихими часами · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a1001-7e4c-4d8a-9f11-1a2b3c4d5e01"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrSmartReminder")
DATA_DIR = Path("storage/plugins/tekzorr_smart_reminder")
CFG_PATH = DATA_DIR / "config.json"
STATE_PATH = DATA_DIR / "queue.json"
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "first_delay_min": 120,
    "second_delay_min": 1080,
    "quiet_start_hour": 23,
    "quiet_end_hour": 8,
    "keywords": [],
    "msg_1": (
        "Здравствуйте, {buyer}! Заказ #{order_id} выполнен. "
        "Если всё отлично — пожалуйста, подтвердите заказ и оставьте отзыв 5⭐. Спасибо!"
    ),
    "msg_2": (
        "Напоминаем про заказ #{order_id} 🙌 Если всё в порядке, подтвердите, пожалуйста, "
        "выполнение — это очень помогает магазину!"
    ),
}

CFG: dict[str, Any] = {}
QUEUE: dict[str, dict[str, Any]] = {}
_STOP = threading.Event()


def _save_json(path: Path, data: Any) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _load_all() -> None:
    global CFG, QUEUE
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CFG_PATH.is_file():
        try:
            CFG = {**DEFAULT_CFG, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
        except Exception:
            CFG = dict(DEFAULT_CFG)
    else:
        CFG = dict(DEFAULT_CFG)
        _save_json(CFG_PATH, CFG)
    if STATE_PATH.is_file():
        try:
            QUEUE = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            QUEUE = {}


def _is_quiet_hour() -> bool:
    h = datetime.now().hour
    s = int(CFG.get("quiet_start_hour", 23))
    e = int(CFG.get("quiet_end_hour", 8))
    if s == e:
        return False
    return (h >= s or h < e) if s > e else (s <= h < e)


def _worker(cardinal: "Cardinal") -> None:
    while not _STOP.is_set():
        time.sleep(60)
        if not CFG.get("enabled", True) or _is_quiet_hour():
            continue
        now = time.time()
        d1 = int(CFG.get("first_delay_min", 120)) * 60
        d2 = int(CFG.get("second_delay_min", 1080)) * 60
        changed = False
        with _LOCK:
            items = list(QUEUE.items())
        for oid, item in items:
            if item.get("done"):
                continue
            age = now - float(item.get("created_at", now))
            stage = int(item.get("stage", 0))
            try:
                order = cardinal.account.get_order(oid)
                status_name = str(getattr(getattr(order, "status", None), "name", "")).upper()
                if status_name in ("CLOSED", "REFUNDED"):
                    with _LOCK:
                        QUEUE.pop(oid, None)
                    changed = True
                    continue
            except Exception:
                continue

            text_to_send = ""
            next_stage = stage
            if stage == 0 and age >= d1:
                text_to_send = str(CFG.get("msg_1", "")).format(buyer=item.get("buyer", ""), order_id=oid)
                next_stage = 1
            elif stage == 1 and d2 > 0 and age >= d2:
                text_to_send = str(CFG.get("msg_2", "")).format(buyer=item.get("buyer", ""), order_id=oid)
                next_stage = 2

            if text_to_send:
                try:
                    chat_id = item.get("chat_id")
                    if chat_id:
                        cardinal.send_message(chat_id, text_to_send, item.get("buyer", ""))
                    with _LOCK:
                        if next_stage >= 2:
                            QUEUE.pop(oid, None)
                        else:
                            QUEUE[oid]["stage"] = next_stage
                    changed = True
                except Exception as e:
                    LOG.warning(f"SmartReminder send error for {oid}: {e}")
        if changed:
            with _LOCK:
                _save_json(STATE_PATH, QUEUE)


def on_new_order(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    if not CFG.get("enabled", True):
        return
    order = getattr(event, "order", None)
    if not order:
        return
    desc = str(getattr(order, "description", "") or "").lower()
    kws = [str(k).lower() for k in (CFG.get("keywords") or []) if str(k).strip()]
    if kws and not any(k in desc for k in kws):
        return
    oid = str(getattr(order, "id", ""))
    if not oid:
        return
    with _LOCK:
        QUEUE[oid] = {
            "buyer": str(getattr(order, "buyer_username", "") or ""),
            "chat_id": getattr(order, "chat_id", None),
            "created_at": time.time(),
            "stage": 0,
        }
        _save_json(STATE_PATH, QUEUE)


def on_new_message(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    msg = getattr(event, "message", None)
    if not msg:
        return
    chat_id = getattr(msg, "chat_id", None)
    text = str(getattr(msg, "text", "") or "").lower()
    if any(w in text for w in ("подтвердил", "отзыв", "вернул", "спор", "арбитраж")):
        with _LOCK:
            to_del = [oid for oid, it in QUEUE.items() if it.get("chat_id") == chat_id]
            for oid in to_del:
                QUEUE.pop(oid, None)
            if to_del:
                _save_json(STATE_PATH, QUEUE)


def _render_menu() -> tuple[str, K]:
    en = CFG.get("enabled", True)
    txt = (
        f"⏰ <b>{NAME} v{VERSION}</b>\n\n"
        f"Статус: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b>\n"
        f"1-е напоминание: через <b>{CFG.get('first_delay_min')} мин</b>\n"
        f"2-е напоминание: через <b>{CFG.get('second_delay_min')} мин</b>\n"
        f"Тихие часы: <b>{CFG.get('quiet_start_hour')}:00 – {CFG.get('quiet_end_hour')}:00</b>\n"
        f"Заказов в очереди: <b>{len(QUEUE)}</b>\n\n"
        f"<i>Tekzorr Hub · @tekzorr_fpc</i>"
    )
    kb = K()
    kb.row(B(f"{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}", callback_data="tz_rem_tgl"))
    kb.row(
        B("1-е: 60м", callback_data="tz_rem_d1:60"),
        B("1-е: 120м", callback_data="tz_rem_d1:120"),
        B("1-е: 240м", callback_data="tz_rem_d1:240"),
    )
    kb.row(B("🗑 Очистить очередь", callback_data="tz_rem_clear"))
    return txt, kb


def init_plugin(cardinal: "Cardinal") -> None:
    _load_all()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    threading.Thread(target=_worker, args=(cardinal,), daemon=True, name="TekzorrSmartReminder").start()
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [("smart_reminder", "Настройки напоминаний о подтверждении", True)])

    @bot.message_handler(commands=["smart_reminder"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        txt, kb = _render_menu()
        bot.send_message(m.chat.id, txt, parse_mode="HTML", reply_markup=kb)

    @bot.callback_query_handler(func=lambda c: str(c.data or "").startswith("tz_rem_"))
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        d = c.data
        if d == "tz_rem_tgl":
            CFG["enabled"] = not CFG.get("enabled", True)
            _save_json(CFG_PATH, CFG)
        elif d.startswith("tz_rem_d1:"):
            CFG["first_delay_min"] = int(d.split(":")[1])
            _save_json(CFG_PATH, CFG)
        elif d == "tz_rem_clear":
            with _LOCK:
                QUEUE.clear()
                _save_json(STATE_PATH, QUEUE)
        txt, kb = _render_menu()
        try:
            bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_ORDER = [on_new_order]
BIND_TO_NEW_MESSAGE = [on_new_message]
BIND_TO_DELETE = [lambda *a, **kw: _STOP.set()]
