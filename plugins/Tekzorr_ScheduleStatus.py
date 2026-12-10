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

NAME = "Tekzorr ScheduleStatus"
VERSION = "1.0.0"
DESCRIPTION = "График работы магазина (День/Ночь): ночной автоответчик и расписание сна · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a1010-7e4c-4d8a-9f11-1a2b3c4d5e10"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrScheduleStatus")
DATA_DIR = Path("storage/plugins/tekzorr_schedule")
CFG_PATH = DATA_DIR / "config.json"

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "force_night": False,
    "sleep_start_hour": 0,
    "sleep_end_hour": 8,
    "cooldown_min": 60,
    "night_reply": (
        "🌙 Здравствуйте! Сейчас нерабочее время магазина (00:00–08:00 МСК). "
        "Лоты с автовыдачей работают 24/7, а по ручным заказам я отвечу сразу после открытия!"
    ),
}
CFG: dict[str, Any] = {}
_LAST_NIGHT_REPLY: dict[int, float] = {}
_LOCK = threading.RLock()


def _save_cfg() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CFG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(CFG, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, CFG_PATH)


def _load_cfg() -> None:
    global CFG
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CFG_PATH.is_file():
        try:
            CFG = {**DEFAULT_CFG, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
            return
        except Exception:
            pass
    CFG = dict(DEFAULT_CFG)
    _save_cfg()


def is_night_mode() -> bool:
    if CFG.get("force_night"):
        return True
    if not CFG.get("enabled", True):
        return False
    h = datetime.now().hour
    s = int(CFG.get("sleep_start_hour", 0))
    e = int(CFG.get("sleep_end_hour", 8))
    if s == e:
        return False
    return (h >= s or h < e) if s > e else (s <= h < e)


def on_new_message(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    if not is_night_mode():
        return
    msg = getattr(event, "message", None)
    if not msg:
        return
    author_id = getattr(msg, "author_id", None)
    my_id = getattr(getattr(cardinal, "account", None), "id", None)
    if author_id == my_id or author_id == 0:
        return
    chat_id = getattr(msg, "chat_id", None)
    if not chat_id:
        return
    now = time.time()
    cd = int(CFG.get("cooldown_min", 60)) * 60
    with _LOCK:
        if now - _LAST_NIGHT_REPLY.get(int(chat_id), 0.0) < cd:
            return
        _LAST_NIGHT_REPLY[int(chat_id)] = now
    try:
        cardinal.send_message(chat_id, str(CFG.get("night_reply", DEFAULT_CFG["night_reply"])), str(getattr(msg, "author", "") or ""))
    except Exception as e:
        LOG.warning(f"ScheduleStatus night reply failed: {e}")


def _render_menu() -> tuple[str, K]:
    en = CFG.get("enabled", True)
    fn = CFG.get("force_night", False)
    now_night = is_night_mode()
    txt = (
        f"🌙 <b>{NAME} v{VERSION}</b>\n\n"
        f"Расписание: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b> ({CFG.get('sleep_start_hour'):02d}:00 – {CFG.get('sleep_end_hour'):02d}:00)\n"
        f"Ручной «Ночной режим»: <b>{'🌙 ВКЛ' if fn else '☀️ ВЫКЛ'}</b>\n"
        f"Текущее состояние: <b>{'🌙 Ночь (автоответ активен)' if now_night else '☀️ День (обычный режим)'}</b>\n\n"
        f"<i>Tekzorr Hub · @tekzorr_fpc</i>"
    )
    kb = K()
    kb.row(
        B(f"{'🟢 Расписание ВКЛ' if en else '🔴 Расписание ВЫКЛ'}", callback_data="tz_sch_tgl"),
        B(f"{'☀️ Выйти из ночи' if fn else '🌙 Включить ночь'}", callback_data="tz_sch_force"),
    )
    kb.row(
        B("00–08", callback_data="tz_sch_hrs:0:8"),
        B("23–08", callback_data="tz_sch_hrs:23:8"),
        B("01–09", callback_data="tz_sch_hrs:1:9"),
    )
    return txt, kb


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [("schedule_status", "График работы и ночной режим магазина", True)])

    @bot.message_handler(commands=["schedule_status"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        txt, kb = _render_menu()
        bot.send_message(m.chat.id, txt, parse_mode="HTML", reply_markup=kb)

    @bot.callback_query_handler(func=lambda c: str(c.data or "").startswith("tz_sch_"))
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        d = c.data
        if d == "tz_sch_tgl":
            CFG["enabled"] = not CFG.get("enabled", True)
        elif d == "tz_sch_force":
            CFG["force_night"] = not CFG.get("force_night", False)
        elif d.startswith("tz_sch_hrs:"):
            _, s_h, e_h = d.split(":")
            CFG["sleep_start_hour"] = int(s_h)
            CFG["sleep_end_hour"] = int(e_h)
        _save_cfg()
        txt, kb = _render_menu()
        try:
            bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_MESSAGE = [on_new_message]
BIND_TO_DELETE = []
