from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests
from telebot.types import InlineKeyboardButton as B
from telebot.types import InlineKeyboardMarkup as K

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr AutoPriceCurrency"
VERSION = "1.0.0"
DESCRIPTION = "Автопересчёт цен лотов FunPay по живому курсу USD/EUR/USDT/TON с защитой маржи · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2001-7e4c-4d8a-9f11-2a2b3c4d5e01"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrAutoPriceCurrency")
DATA_DIR = Path("storage/plugins/tekzorr_currency_price")
CFG_PATH = DATA_DIR / "config.json"
_STOP = threading.Event()
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": False,
    "interval_min": 30,
    "min_change_pct": 1.0,
    "lots": {},  # {"lot_id": {"currency": "USD"|"TON"|"EUR", "base_amount": 5.0, "margin_pct": 15.0}}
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


def fetch_rates_rub() -> dict[str, float]:
    rates: dict[str, float] = {}
    try:
        r = requests.get("https://www.cbr-xml-daily.ru/daily_json.js", timeout=10).json()
        v = r.get("Valute") or {}
        if "USD" in v:
            rates["USD"] = float(v["USD"]["Value"])
            rates["USDT"] = rates["USD"]
        if "EUR" in v:
            rates["EUR"] = float(v["EUR"]["Value"])
    except Exception as e:
        LOG.warning(f"CBR rates fetch error: {e}")
    try:
        r2 = requests.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids": "the-open-network,tether", "vs_currencies": "rub"},
            timeout=10,
        ).json()
        if "the-open-network" in r2:
            rates["TON"] = float(r2["the-open-network"]["rub"])
        if "tether" in r2:
            rates["USDT"] = float(r2["tether"]["rub"])
    except Exception as e:
        LOG.warning(f"CoinGecko rates fetch error: {e}")
    return rates


def sync_prices(cardinal: "Cardinal") -> tuple[int, str]:
    lots = CFG.get("lots") or {}
    if not lots:
        return 0, "Нет привязанных лотов."
    rates = fetch_rates_rub()
    if not rates:
        return 0, "Не удалось получить курсы валют."
    min_pct = float(CFG.get("min_change_pct", 1.0))
    updated = 0
    for lid_s, spec in list(lots.items()):
        cur = str(spec.get("currency", "USD")).upper()
        rate = rates.get(cur)
        if not rate:
            continue
        base_amt = float(spec.get("base_amount", 1.0))
        margin = float(spec.get("margin_pct", 15.0))
        new_price = round(base_amt * rate * (1.0 + margin / 100.0), 2)
        try:
            fields = cardinal.account.get_lot_fields(int(lid_s))
            old_price = float(getattr(fields, "price", 0.0) or 0.0)
            if old_price > 0 and abs(new_price - old_price) / old_price * 100.0 < min_pct:
                continue
            fields.price = new_price
            cardinal.account.save_lot(fields)
            updated += 1
        except Exception as e:
            LOG.warning(f"AutoPriceCurrency lot {lid_s} error: {e}")
    return updated, f"Обновлено лотов: <b>{updated}</b> (USD≈{rates.get('USD', 0):.2f}₽, TON≈{rates.get('TON', 0):.2f}₽)"


def _worker(cardinal: "Cardinal") -> None:
    while not _STOP.is_set():
        mins = max(5, int(CFG.get("interval_min", 30)))
        if _STOP.wait(mins * 60):
            break
        if CFG.get("enabled"):
            sync_prices(cardinal)


def _render_menu() -> tuple[str, K]:
    en = CFG.get("enabled", False)
    lots = CFG.get("lots") or {}
    txt = (
        f"💱 <b>{NAME} v{VERSION}</b>\n\n"
        f"Автопересчёт: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b>\n"
        f"Интервал: <b>{CFG.get('interval_min')} мин</b> · Порог сдвига: <b>{CFG.get('min_change_pct')}%</b>\n"
        f"Привязано лотов: <b>{len(lots)}</b>\n\n"
        f"Привязать лот: <code>/cur_bind lot_id USD|USDT|EUR|TON сумма маржа%</code>\n"
        f"Пример: <code>/cur_bind 12345678 USD 5 15</code>\n"
        f"Удалить: <code>/cur_del lot_id</code> · <i>@tekzorr_fpc</i>"
    )
    kb = K()
    kb.row(B(f"{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}", callback_data="tz_cur_tgl"), B("🔄 Пересчитать сейчас", callback_data="tz_cur_sync"))
    kb.row(B("15 мин", callback_data="tz_cur_int:15"), B("30 мин", callback_data="tz_cur_int:30"), B("60 мин", callback_data="tz_cur_int:60"))
    return txt, kb


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    threading.Thread(target=_worker, args=(cardinal,), daemon=True, name="TekzorrAutoPriceCurrency").start()
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("cur_menu", "Автопересчёт цен по курсу валют", True),
        ("cur_bind", "Привязать лот: /cur_bind id USD сумма маржа%", True),
        ("cur_del", "Отвязать лот: /cur_del id", True),
    ])

    @bot.message_handler(commands=["cur_menu"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        txt, kb = _render_menu()
        bot.send_message(m.chat.id, txt, parse_mode="HTML", reply_markup=kb)

    @bot.message_handler(commands=["cur_bind"])
    def _cmd_bind(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 5:
            bot.reply_to(m, "Формат: <code>/cur_bind lot_id USD|USDT|EUR|TON базовая_цена маржа%</code>", parse_mode="HTML")
            return
        lid, cur, amt, mar = parts[1], parts[2].upper(), float(parts[3]), float(parts[4])
        if cur not in ("USD", "USDT", "EUR", "TON"):
            bot.reply_to(m, "❌ Поддерживаются валюты: USD, USDT, EUR, TON.")
            return
        with _LOCK:
            CFG.setdefault("lots", {})[str(lid)] = {"currency": cur, "base_amount": amt, "margin_pct": mar}
            _save_cfg()
        bot.reply_to(m, f"✅ Лот <code>{lid}</code> привязан: {amt} {cur} (+{mar}% маржа).", parse_mode="HTML")

    @bot.message_handler(commands=["cur_del"])
    def _cmd_del(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 2:
            return
        with _LOCK:
            removed = CFG.setdefault("lots", {}).pop(str(parts[1]), None)
            _save_cfg()
        bot.reply_to(m, "✅ Лот отвязан." if removed else "❌ Лот не найден.")

    @bot.callback_query_handler(func=lambda c: str(c.data or "").startswith("tz_cur_"))
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        d = c.data
        if d == "tz_cur_tgl":
            CFG["enabled"] = not CFG.get("enabled", False)
            _save_cfg()
        elif d.startswith("tz_cur_int:"):
            CFG["interval_min"] = int(d.split(":")[1])
            _save_cfg()
        elif d == "tz_cur_sync":
            _, msg = sync_prices(cardinal)
            bot.send_message(c.message.chat.id, f"💱 {msg}", parse_mode="HTML")
            return
        txt, kb = _render_menu()
        try:
            bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_DELETE = [lambda *a, **kw: _STOP.set()]
