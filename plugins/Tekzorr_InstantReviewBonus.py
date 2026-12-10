from __future__ import annotations

import json
import logging
import os
import random
import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from telebot.types import InlineKeyboardButton as B
from telebot.types import InlineKeyboardMarkup as K

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr InstantReviewBonus"
VERSION = "1.0.0"
DESCRIPTION = "Автовыдача случайного бонуса/ключа из .txt за отзыв 5★ с защитой от дублей и контролем остатка · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2005-7e4c-4d8a-9f11-2a2b3c4d5e05"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrInstantReviewBonus")
DATA_DIR = Path("storage/plugins/tekzorr_review_bonus")
CFG_PATH = DATA_DIR / "config.json"
BONUS_FILE = DATA_DIR / "bonuses.txt"
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "min_stars": 5,
    "low_stock_alert": 10,
    "given_orders": [],
    "reply_template": "Спасибо за отзыв 5⭐, {buyer}! 🎁\nВаш обещанный бонус за заказ #{order_id}:\n{bonus}",
}
CFG: dict[str, Any] = {}


def _save_cfg() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CFG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(CFG, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, CFG_PATH)


def _load_cfg() -> None:
    global CFG
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not BONUS_FILE.exists():
        BONUS_FILE.write_text("", encoding="utf-8")
    if CFG_PATH.is_file():
        try:
            CFG = {**DEFAULT_CFG, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
            return
        except Exception:
            pass
    CFG = dict(DEFAULT_CFG)
    _save_cfg()


def _pop_random_bonus() -> tuple[str | None, int]:
    with _LOCK:
        lines = [l.strip() for l in BONUS_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
        if not lines:
            return None, 0
        idx = random.randrange(len(lines))
        bonus = lines.pop(idx)
        BONUS_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        return bonus, len(lines)


def on_new_message(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    if not CFG.get("enabled", True):
        return
    msg = getattr(event, "message", None)
    if not msg:
        return
    mtype = str(getattr(getattr(msg, "type", None), "name", "")).upper()
    text = str(getattr(msg, "text", "") or "")
    if "FEEDBACK" not in mtype and "отзыв" not in text.lower():
        return
    m = re.search(r"#([A-Z0-9]{6,12})", text)
    if not m:
        return
    oid = m.group(1)
    if oid in (CFG.get("given_orders") or []):
        return
    try:
        order = cardinal.account.get_order(oid)
    except Exception:
        return
    review = getattr(order, "review", None)
    stars = int(getattr(review, "stars", 0) or 0) if review else 0
    if stars < int(CFG.get("min_stars", 5)):
        return

    bonus, left = _pop_random_bonus()
    if not bonus:
        return
    with _LOCK:
        given = list(CFG.get("given_orders") or [])
        given.append(oid)
        CFG["given_orders"] = given[-2000:]
        _save_cfg()

    buyer = str(getattr(order, "buyer_username", "") or "")
    chat_id = getattr(msg, "chat_id", None)
    if chat_id:
        reply = str(CFG.get("reply_template", DEFAULT_CFG["reply_template"])).format(
            buyer=buyer, order_id=oid, bonus=bonus
        )
        cardinal.send_message(chat_id, reply, buyer)

    if left <= int(CFG.get("low_stock_alert", 10)):
        tg = getattr(cardinal, "telegram", None)
        bot = getattr(tg, "bot", None) if tg else None
        if bot:
            for aid in getattr(tg, "authorized_users", {}):
                try:
                    bot.send_message(aid, f"⚠️ <b>InstantReviewBonus:</b> осталось мало бонусов (<b>{left}</b> шт.)!", parse_mode="HTML")
                except Exception:
                    pass


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("rev_bonus", "Меню бонусов за отзыв 5★", True),
        ("rev_bonus_add", "Добавить бонус(ы) построчно: /rev_bonus_add ...", True),
    ])

    @bot.message_handler(commands=["rev_bonus"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        left = len([l for l in BONUS_FILE.read_text(encoding="utf-8").splitlines() if l.strip()])
        en = CFG.get("enabled", True)
        kb = K()
        kb.row(B(f"{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}", callback_data="tz_rb_tgl"))
        bot.send_message(
            m.chat.id,
            f"🎁 <b>{NAME} v{VERSION}</b>\n\n"
            f"Статус: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b>\n"
            f"Остаток бонусов в базе: <b>{left} шт.</b>\n"
            f"Выдано за всё время: <b>{len(CFG.get('given_orders') or [])}</b>\n\n"
            f"Добавить бонусы: <code>/rev_bonus_add ключ1</code> (можно списком с новой строки)\n"
            f"<i>Tekzorr Hub · @tekzorr_fpc</i>",
            parse_mode="HTML",
            reply_markup=kb,
        )

    @bot.message_handler(commands=["rev_bonus_add"])
    def _cmd_add(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        body = (m.text or "").split(maxsplit=1)
        if len(body) < 2:
            bot.reply_to(m, "Использование: <code>/rev_bonus_add ключ_или_промокод</code>", parse_mode="HTML")
            return
        new_lines = [l.strip() for l in body[1].splitlines() if l.strip()]
        with _LOCK:
            with open(BONUS_FILE, "a", encoding="utf-8") as f:
                for line in new_lines:
                    f.write(line + "\n")
        bot.reply_to(m, f"✅ Добавлено бонусов: <b>{len(new_lines)}</b>.", parse_mode="HTML")

    @bot.callback_query_handler(func=lambda c: c.data == "tz_rb_tgl")
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        CFG["enabled"] = not CFG.get("enabled", True)
        _save_cfg()
        bot.answer_callback_query(c.id, f"Статус: {'ВКЛ' if CFG['enabled'] else 'ВЫКЛ'}")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_MESSAGE = [on_new_message]
BIND_TO_DELETE = []
