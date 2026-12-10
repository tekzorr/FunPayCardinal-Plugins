from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests
from telebot.types import InlineKeyboardButton as B
from telebot.types import InlineKeyboardMarkup as K

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr AutoDiscordBoost"
VERSION = "1.0.0"
DESCRIPTION = "Автовыдача Discord Nitro Boosts с проверкой валидности инвайта через Discord API · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2003-7e4c-4d8a-9f11-2a2b3c4d5e03"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrAutoDiscordBoost")
DATA_DIR = Path("storage/plugins/tekzorr_discord_boost")
CFG_PATH = DATA_DIR / "config.json"
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": False,
    "api_url": "",
    "api_key": "",
    "lots_map": {},  # {"keyword": {"boosts": 2, "months": 1}}
    "ask_invite_msg": (
        "Спасибо за заказ #{order_id}! 🚀\n"
        "Пожалуйста, отправьте постоянную ссылку-приглашение на ваш Discord-сервер (например: https://discord.gg/xxxxxx)."
    ),
}
CFG: dict[str, Any] = {}
_PENDING_CHATS: dict[int, dict[str, Any]] = {}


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


def extract_discord_invite(text: str) -> str | None:
    m = re.search(r"(?:https?://)?(?:discord\.gg|discord\.com/invite)/([A-Za-z0-9-]{2,32})", text or "", re.I)
    return m.group(1) if m else None


def verify_discord_invite(code: str) -> tuple[bool, str]:
    try:
        r = requests.get(f"https://discord.com/api/v9/invites/{code}", timeout=10)
        if r.status_code == 200:
            guild = (r.json().get("guild") or {}).get("name", "Unknown Server")
            return True, guild
        return False, f"Инвайт недействителен (HTTP {r.status_code})"
    except Exception as e:
        return False, f"Ошибка проверки инвайта: {e}"


def on_new_order(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    if not CFG.get("enabled"):
        return
    order = getattr(event, "order", None)
    if not order:
        return
    desc = str(getattr(order, "description", "") or "").lower()
    matched = None
    for kw, spec in (CFG.get("lots_map") or {}).items():
        if str(kw).lower() in desc:
            matched = spec
            break
    if not matched:
        return
    chat_id = getattr(order, "chat_id", None)
    oid = str(getattr(order, "id", ""))
    buyer = str(getattr(order, "buyer_username", "") or "")
    if not chat_id:
        return
    with _LOCK:
        _PENDING_CHATS[int(chat_id)] = {"order_id": oid, "buyer": buyer, **matched}
    cardinal.send_message(chat_id, str(CFG["ask_invite_msg"]).format(order_id=oid), buyer)


def on_new_message(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    msg = getattr(event, "message", None)
    if not msg:
        return
    chat_id = getattr(msg, "chat_id", None)
    if not chat_id:
        return
    with _LOCK:
        pending = _PENDING_CHATS.get(int(chat_id))
    if not pending:
        return
    code = extract_discord_invite(str(getattr(msg, "text", "") or ""))
    if not code:
        return
    ok, info = verify_discord_invite(code)
    if not ok:
        cardinal.send_message(chat_id, f"❌ {info}. Пришлите рабочую бессрочную ссылку discord.gg/...", pending["buyer"])
        return

    api_url = str(CFG.get("api_url") or "").strip().rstrip("/")
    api_key = str(CFG.get("api_key") or "").strip()
    if not api_url or not api_key:
        cardinal.send_message(chat_id, f"✅ Сервер «{info}» проверен! Продавец запустит бусты вручную.", pending["buyer"])
        with _LOCK:
            _PENDING_CHATS.pop(int(chat_id), None)
        return

    try:
        r = requests.post(
            f"{api_url}/boost",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"invite": code, "amount": int(pending.get("boosts", 2)), "months": int(pending.get("months", 1))},
            timeout=20,
        )
        if r.status_code in (200, 201):
            cardinal.send_message(
                chat_id,
                f"🚀 Заказ #{pending['order_id']} принят! Бусты ({pending.get('boosts')} шт.) отправлены на сервер «{info}».",
                pending["buyer"],
            )
            with _LOCK:
                _PENDING_CHATS.pop(int(chat_id), None)
        else:
            cardinal.send_message(chat_id, "⚠️ Шлюз бустов временно занят. Продавец уже уведомлён и завершит выдачу.", pending["buyer"])
    except Exception as e:
        LOG.error(f"AutoDiscordBoost API error: {e}")


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("dboost_menu", "Настройки автовыдачи Discord Boosts", True),
        ("dboost_api", "Задать API поставщика: /dboost_api url key", True),
        ("dboost_lot", "Привязать лот: /dboost_lot слово бусты месяцы", True),
    ])

    @bot.message_handler(commands=["dboost_menu"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        en = CFG.get("enabled", False)
        kb = K()
        kb.row(B(f"{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}", callback_data="tz_db_tgl"))
        bot.send_message(
            m.chat.id,
            f"🚀 <b>{NAME} v{VERSION}</b>\n\n"
            f"Статус: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b>\n"
            f"API URL: <code>{CFG.get('api_url') or 'не задан'}</code>\n"
            f"Привязанных лотов: <b>{len(CFG.get('lots_map') or {})}</b>\n\n"
            f"Настроить API: <code>/dboost_api https://api.provider.com KEY</code>\n"
            f"Привязать лот: <code>/dboost_lot boost_14 14 3</code>\n"
            f"<i>Tekzorr Hub · @tekzorr_fpc</i>",
            parse_mode="HTML",
            reply_markup=kb,
        )

    @bot.message_handler(commands=["dboost_api"])
    def _cmd_api(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 3:
            bot.reply_to(m, "Формат: <code>/dboost_api https://api.example.com API_KEY</code>", parse_mode="HTML")
            return
        CFG["api_url"], CFG["api_key"] = parts[1], parts[2]
        _save_cfg()
        bot.reply_to(m, "✅ API поставщика Discord Boosts сохранён.")

    @bot.message_handler(commands=["dboost_lot"])
    def _cmd_lot(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 4:
            bot.reply_to(m, "Формат: <code>/dboost_lot ключевое_слово кол_во_бустов месяцы</code>", parse_mode="HTML")
            return
        CFG.setdefault("lots_map", {})[parts[1].lower()] = {"boosts": int(parts[2]), "months": int(parts[3])}
        _save_cfg()
        bot.reply_to(m, f"✅ Лот «<code>{parts[1]}</code>» привязан ({parts[2]} бустов / {parts[3]} мес.).", parse_mode="HTML")

    @bot.callback_query_handler(func=lambda c: c.data == "tz_db_tgl")
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        CFG["enabled"] = not CFG.get("enabled", False)
        _save_cfg()
        bot.answer_callback_query(c.id, f"Статус: {'ВКЛ' if CFG['enabled'] else 'ВЫКЛ'}")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_ORDER = [on_new_order]
BIND_TO_NEW_MESSAGE = [on_new_message]
BIND_TO_DELETE = []
