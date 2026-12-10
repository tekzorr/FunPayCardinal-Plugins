from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from telebot.types import InlineKeyboardButton as B
from telebot.types import InlineKeyboardMarkup as K

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr AutoWithdraw"
VERSION = "1.0.0"
DESCRIPTION = "Автовывод баланса FunPay по порогу и расписанию с уведомлениями в Telegram · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a1005-7e4c-4d8a-9f11-1a2b3c4d5e05"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrAutoWithdraw")
DATA_DIR = Path("storage/plugins/tekzorr_autowithdraw")
CFG_PATH = DATA_DIR / "config.json"
_STOP = threading.Event()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": False,
    "min_threshold_rub": 5000.0,
    "keep_reserve_rub": 500.0,
    "check_interval_min": 60,
    "wallet": "",
    "currency": "RUB",
    "total_withdrawn": 0.0,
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
    if CFG_PATH.is_file():
        try:
            CFG = {**DEFAULT_CFG, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
            return
        except Exception:
            pass
    CFG = dict(DEFAULT_CFG)
    _save_cfg()


def _get_rub_balance(cardinal: "Cardinal") -> float:
    bal = cardinal.account.get_balance()
    return float(getattr(bal, "total_rub", 0.0) or 0.0)


def _try_withdraw(cardinal: "Cardinal", manual: bool = False) -> tuple[bool, str]:
    wallet = str(CFG.get("wallet") or "").strip()
    if not wallet:
        return False, "Не указаны реквизиты (/withdraw_wallet <реквизиты>)."
    try:
        rub = _get_rub_balance(cardinal)
    except Exception as e:
        return False, f"Ошибка чтения баланса: {e}"
    thr = float(CFG.get("min_threshold_rub", 5000.0))
    reserve = float(CFG.get("keep_reserve_rub", 500.0))
    amount = round(rub - reserve, 2)
    if not manual and rub < thr:
        return False, f"Баланс {rub:.2f} ₽ ниже порога {thr:.2f} ₽."
    if amount <= 0:
        return False, f"Доступно к выводу с учётом резерва ({reserve:.0f} ₽): 0 ₽."
    try:
        from FunPayAPI.common.enums import Currency
        cardinal.account.withdraw(Currency.RUB, wallet, amount)
        CFG["total_withdrawn"] = float(CFG.get("total_withdrawn", 0.0)) + amount
        _save_cfg()
        return True, f"Выведено <b>{amount:.2f} ₽</b> на <code>{wallet}</code> (остаток резерва: ~{reserve:.0f} ₽)."
    except Exception as e:
        return False, f"Ошибка вывода FunPay: {e}"


def _worker(cardinal: "Cardinal") -> None:
    while not _STOP.is_set():
        interval = max(10, int(CFG.get("check_interval_min", 60))) * 60
        if _STOP.wait(interval):
            break
        if not CFG.get("enabled", False):
            continue
        ok, msg = _try_withdraw(cardinal, manual=False)
        if ok:
            tg = getattr(cardinal, "telegram", None)
            bot = getattr(tg, "bot", None) if tg else None
            if bot:
                for aid in getattr(tg, "authorized_users", {}):
                    try:
                        bot.send_message(aid, f"💸 <b>Tekzorr AutoWithdraw:</b>\n{msg}", parse_mode="HTML")
                    except Exception:
                        pass


def _render_menu(cardinal: "Cardinal") -> tuple[str, K]:
    en = CFG.get("enabled", False)
    w = CFG.get("wallet") or "<i>не задан</i>"
    txt = (
        f"💸 <b>{NAME} v{VERSION}</b>\n\n"
        f"Автовывод: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b>\n"
        f"Порог вывода: <b>{CFG.get('min_threshold_rub')} ₽</b>\n"
        f"Несгораемый резерв: <b>{CFG.get('keep_reserve_rub')} ₽</b>\n"
        f"Кошелёк/карта: {w}\n"
        f"Всего выведено: <b>{CFG.get('total_withdrawn', 0):.2f} ₽</b>\n\n"
        f"Задать реквизиты: <code>/withdraw_wallet реквизиты</code>\n"
        f"<i>Tekzorr Hub · @tekzorr_fpc</i>"
    )
    kb = K()
    kb.row(B(f"{'🟢 Автовывод ВКЛ' if en else '🔴 Автовывод ВЫКЛ'}", callback_data="tz_wd_tgl"))
    kb.row(
        B("Порог 2000₽", callback_data="tz_wd_thr:2000"),
        B("Порог 5000₽", callback_data="tz_wd_thr:5000"),
        B("Порог 10000₽", callback_data="tz_wd_thr:10000"),
    )
    kb.row(B("⚡ Вывести сейчас", callback_data="tz_wd_now"))
    return txt, kb


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    threading.Thread(target=_worker, args=(cardinal,), daemon=True, name="TekzorrAutoWithdraw").start()
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("autowithdraw", "Настройки автовывода FunPay", True),
        ("withdraw_wallet", "Задать реквизиты вывода", True),
    ])

    @bot.message_handler(commands=["autowithdraw"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        txt, kb = _render_menu(cardinal)
        bot.send_message(m.chat.id, txt, parse_mode="HTML", reply_markup=kb)

    @bot.message_handler(commands=["withdraw_wallet"])
    def _cmd_w(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            bot.reply_to(m, "Использование: <code>/withdraw_wallet номер_кошелька</code>", parse_mode="HTML")
            return
        CFG["wallet"] = parts[1].strip()
        _save_cfg()
        bot.reply_to(m, f"✅ Реквизиты сохранены: <code>{CFG['wallet']}</code>", parse_mode="HTML")

    @bot.callback_query_handler(func=lambda c: str(c.data or "").startswith("tz_wd_"))
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        d = c.data
        if d == "tz_wd_tgl":
            CFG["enabled"] = not CFG.get("enabled", False)
            _save_cfg()
        elif d.startswith("tz_wd_thr:"):
            CFG["min_threshold_rub"] = float(d.split(":")[1])
            _save_cfg()
        elif d == "tz_wd_now":
            ok, msg = _try_withdraw(cardinal, manual=True)
            bot.send_message(c.message.chat.id, f"{'✅ ' if ok else '❌ '}{msg}", parse_mode="HTML")
            return
        txt, kb = _render_menu(cardinal)
        try:
            bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_DELETE = [lambda *a, **kw: _STOP.set()]
