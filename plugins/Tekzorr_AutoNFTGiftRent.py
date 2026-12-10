from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests
from telebot.types import InlineKeyboardButton as B
from telebot.types import InlineKeyboardMarkup as K

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr AutoNFTGiftRent"
VERSION = "1.0.0"
DESCRIPTION = "Автоаренда Telegram NFT-подарков через MarketApp / TON API с учётом сроков · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2004-7e4c-4d8a-9f11-2a2b3c4d5e04"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrAutoNFTGiftRent")
DATA_DIR = Path("storage/plugins/tekzorr_nft_rent")
CFG_PATH = DATA_DIR / "config.json"
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": False,
    "marketapp_token": "",
    "api_base": "https://api.marketapp.ws",
    "lots_map": {},  # {"keyword": {"collection": "Plush Pepe", "days": 7}}
    "active_rents": [],
}
CFG: dict[str, Any] = {}
_PENDING: dict[int, dict[str, Any]] = {}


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


def extract_tg_username(text: str) -> str | None:
    m = re.search(r"(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,32})", text or "", re.I)
    if m:
        return "@" + m.group(1)
    m2 = re.search(r"@([A-Za-z0-9_]{4,32})", text or "")
    return "@" + m2.group(1) if m2 else None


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
        _PENDING[int(chat_id)] = {"order_id": oid, "buyer": buyer, **matched}
    cardinal.send_message(
        chat_id,
        f"🎁 Заказ #{oid} на аренду NFT-подарка ({matched.get('collection')}, {matched.get('days')} дн.) принят!\n"
        f"Отправьте ваш @username в Telegram для передачи подарка.",
        buyer,
    )


def on_new_message(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    msg = getattr(event, "message", None)
    if not msg:
        return
    chat_id = getattr(msg, "chat_id", None)
    if not chat_id:
        return
    with _LOCK:
        pend = _PENDING.get(int(chat_id))
    if not pend:
        return
    uname = extract_tg_username(str(getattr(msg, "text", "") or ""))
    if not uname:
        return
    token = str(CFG.get("marketapp_token") or "").strip()
    if not token:
        cardinal.send_message(chat_id, f"✅ Получен {uname}. Продавец передаст NFT-подарок вручную.", pend["buyer"])
        with _LOCK:
            _PENDING.pop(int(chat_id), None)
        return
    try:
        r = requests.post(
            f"{str(CFG.get('api_base')).rstrip('/')}/v1/rent/create",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"username": uname.lstrip("@"), "collection": pend.get("collection"), "days": int(pend.get("days", 7))},
            timeout=20,
        )
        if r.status_code in (200, 201):
            CFG.setdefault("active_rents", []).append({
                "order_id": pend["order_id"],
                "username": uname,
                "collection": pend.get("collection"),
                "days": pend.get("days"),
                "created_at": time.time(),
            })
            _save_cfg()
            cardinal.send_message(chat_id, f"🎉 NFT-подарок ({pend.get('collection')}) оформлен на {uname} на {pend.get('days')} дн.!", pend["buyer"])
            with _LOCK:
                _PENDING.pop(int(chat_id), None)
        else:
            cardinal.send_message(chat_id, "⚠️ API аренды временно недоступен — продавец завершит передачу вручную.", pend["buyer"])
    except Exception as e:
        LOG.error(f"AutoNFTGiftRent API error: {e}")


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("nft_rent", "Настройки аренды Telegram NFT Gifts", True),
        ("nft_token", "Задать токен MarketApp: /nft_token <token>", True),
        ("nft_lot", "Привязать лот: /nft_lot слово коллекция дни", True),
    ])

    @bot.message_handler(commands=["nft_rent"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        en = CFG.get("enabled", False)
        kb = K()
        kb.row(B(f"{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}", callback_data="tz_nft_tgl"))
        bot.send_message(
            m.chat.id,
            f"🎁 <b>{NAME} v{VERSION}</b>\n\n"
            f"Статус: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b>\n"
            f"Токен MarketApp: <b>{'✅ задан' if CFG.get('marketapp_token') else '❌ не задан'}</b>\n"
            f"Привязано лотов: <b>{len(CFG.get('lots_map') or {})}</b> · Аренд в логе: <b>{len(CFG.get('active_rents') or [])}</b>\n\n"
            f"Задать токен: <code>/nft_token YOUR_TOKEN</code>\n"
            f"Привязать лот: <code>/nft_lot pepe PlushPepe 7</code>\n"
            f"<i>Tekzorr Hub · @tekzorr_fpc</i>",
            parse_mode="HTML",
            reply_markup=kb,
        )

    @bot.message_handler(commands=["nft_token"])
    def _cmd_tok(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            return
        CFG["marketapp_token"] = parts[1].strip()
        _save_cfg()
        bot.reply_to(m, "✅ Токен MarketApp сохранён.")

    @bot.message_handler(commands=["nft_lot"])
    def _cmd_lot(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 4:
            bot.reply_to(m, "Формат: <code>/nft_lot ключевое_слово коллекция дни</code>", parse_mode="HTML")
            return
        CFG.setdefault("lots_map", {})[parts[1].lower()] = {"collection": parts[2], "days": int(parts[3])}
        _save_cfg()
        bot.reply_to(m, f"✅ NFT-лот «<code>{parts[1]}</code>» привязан ({parts[2]}, {parts[3]} дн.).", parse_mode="HTML")

    @bot.callback_query_handler(func=lambda c: c.data == "tz_nft_tgl")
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
