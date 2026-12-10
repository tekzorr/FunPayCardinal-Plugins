from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from telebot.types import InlineKeyboardButton as B
from telebot.types import InlineKeyboardMarkup as K

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr AntiSpamFilter"
VERSION = "1.0.0"
DESCRIPTION = "Фильтр спама и рекламы конкурентов в ЛС FunPay с белым списком и журналом блокировок · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2012-7e4c-4d8a-9f11-2a2b3c4d5e12"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrAntiSpamFilter")
DATA_DIR = Path("storage/plugins/tekzorr_antispam")
CFG_PATH = DATA_DIR / "config.json"
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "auto_blacklist": False,
    "custom_words": ["заходи в наш шоп", "дешевле у нас", "тг бот для скупки", "подпишись на канал"],
    "whitelist": [],
    "caught_log": [],
}
CFG: dict[str, Any] = {}

BUILTIN_SPAM_RE = [
    re.compile(r"(t\.me/[A-Za-z0-9_]+|https?://(?!funpay\.com)\S+)", re.I),
    re.compile(r"\b(скупаю\s+аккаунты|переходи\s+в\s+тг|наш\s+магазин\s+в\s+телеграм|раскрутка\s+профиля|продам\s+базу)\b", re.I),
]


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


def is_spam_message(text: str) -> str | None:
    low = (text or "").lower()
    for pat in BUILTIN_SPAM_RE:
        m = pat.search(text or "")
        if m:
            return m.group(0)[:40]
    for w in (CFG.get("custom_words") or []):
        if w and str(w).lower() in low:
            return str(w)
    return None


def on_new_message(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    if not CFG.get("enabled", True):
        return
    msg = getattr(event, "message", None)
    if not msg:
        return
    author_id = getattr(msg, "author_id", None)
    my_id = getattr(getattr(cardinal, "account", None), "id", None)
    if author_id == my_id or author_id == 0:
        return
    author = str(getattr(msg, "author", "") or "")
    if author.lower() in [w.lower() for w in (CFG.get("whitelist") or [])]:
        return
    text = str(getattr(msg, "text", "") or "")
    hit = is_spam_message(text)
    if not hit:
        return

    with _LOCK:
        log = list(CFG.get("caught_log") or [])
        log.append({"author": author, "hit": hit, "text": text[:100], "ts": time.time()})
        CFG["caught_log"] = log[-100:]
        _save_cfg()

    if CFG.get("auto_blacklist") and hasattr(cardinal, "blacklist"):
        if author not in cardinal.blacklist:
            cardinal.blacklist.append(author)

    tg = getattr(cardinal, "telegram", None)
    bot = getattr(tg, "bot", None) if tg else None
    if bot:
        for aid in getattr(tg, "authorized_users", {}):
            try:
                bot.send_message(
                    aid,
                    f"🧹 <b>AntiSpamFilter: пойман спам!</b>\n"
                    f"• От: <code>{author}</code> · Триггер: <code>{hit}</code>\n"
                    f"• Текст: <i>{text[:150]}</i>",
                    parse_mode="HTML",
                )
            except Exception:
                pass


def _render_menu() -> tuple[str, K]:
    en = CFG.get("enabled", True)
    bl = CFG.get("auto_blacklist", False)
    txt = (
        f"🧹 <b>{NAME} v{VERSION}</b>\n\n"
        f"Фильтр: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b>\n"
        f"Авто-ЧС спамеров: <b>{'🟢 ВКЛ' if bl else '🔴 ВЫКЛ'}</b>\n"
        f"Поймано спама: <b>{len(CFG.get('caught_log') or [])}</b>\n"
        f"Своих стоп-фраз: <b>{len(CFG.get('custom_words') or [])}</b>\n\n"
        f"Добавить стоп-фразу: <code>/antispam_add фраза</code>\n"
        f"<i>Tekzorr Hub · @tekzorr_fpc</i>"
    )
    kb = K()
    kb.row(
        B(f"{'🟢 Фильтр ВКЛ' if en else '🔴 Фильтр ВЫКЛ'}", callback_data="tz_as_tgl"),
        B(f"Авто-ЧС: {'ВКЛ' if bl else 'ВЫКЛ'}", callback_data="tz_as_bl"),
    )
    return txt, kb


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("antispam", "Настройки фильтра спама FunPay", True),
        ("antispam_add", "Добавить стоп-фразу: /antispam_add фраза", True),
    ])

    @bot.message_handler(commands=["antispam"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        txt, kb = _render_menu()
        bot.send_message(m.chat.id, txt, parse_mode="HTML", reply_markup=kb)

    @bot.message_handler(commands=["antispam_add"])
    def _cmd_add(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            return
        CFG.setdefault("custom_words", []).append(parts[1].strip())
        _save_cfg()
        bot.reply_to(m, f"✅ Стоп-фраза «<code>{parts[1].strip()}</code>» добавлена.", parse_mode="HTML")

    @bot.callback_query_handler(func=lambda c: str(c.data or "").startswith("tz_as_"))
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        if c.data == "tz_as_tgl":
            CFG["enabled"] = not CFG.get("enabled", True)
        elif c.data == "tz_as_bl":
            CFG["auto_blacklist"] = not CFG.get("auto_blacklist", False)
        _save_cfg()
        txt, kb = _render_menu()
        try:
            bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_MESSAGE = [on_new_message]
BIND_TO_DELETE = []
