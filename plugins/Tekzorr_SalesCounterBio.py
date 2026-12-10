from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr SalesCounterBio"
VERSION = "1.0.0"
DESCRIPTION = "Живой счётчик продаж (день / неделя / всего) в описаниях лотов FunPay для роста конверсии · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a1007-7e4c-4d8a-9f11-1a2b3c4d5e07"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrSalesCounterBio")
DATA_DIR = Path("storage/plugins/tekzorr_sales_counter")
CFG_PATH = DATA_DIR / "config.json"
STATS_PATH = DATA_DIR / "sales_timestamps.json"
_LOCK = threading.RLock()

MARKER_START = "📊 Статистика продаж:"
DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "lot_ids": [],  # ID лотов для автообновления описания
    "template": "📊 Статистика продаж: за 24ч — {day} | за 7д — {week} | всего — {total} ⚡",
    "base_offset": 0,
}
CFG: dict[str, Any] = {}
TIMESTAMPS: list[float] = []


def _save_json(path: Path, data: Any) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _load_all() -> None:
    global CFG, TIMESTAMPS
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CFG_PATH.is_file():
        try:
            CFG = {**DEFAULT_CFG, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
        except Exception:
            CFG = dict(DEFAULT_CFG)
    else:
        CFG = dict(DEFAULT_CFG)
        _save_json(CFG_PATH, CFG)
    if STATS_PATH.is_file():
        try:
            TIMESTAMPS = [float(x) for x in json.loads(STATS_PATH.read_text(encoding="utf-8"))]
        except Exception:
            TIMESTAMPS = []


def _get_counts() -> tuple[int, int, int]:
    now = time.time()
    day = sum(1 for t in TIMESTAMPS if now - t <= 86400)
    week = sum(1 for t in TIMESTAMPS if now - t <= 86400 * 7)
    total = len(TIMESTAMPS) + int(CFG.get("base_offset", 0))
    return day, week, total


def _sync_lots(cardinal: "Cardinal") -> int:
    day, week, total = _get_counts()
    line = str(CFG.get("template", DEFAULT_CFG["template"])).format(day=day, week=week, total=total)
    updated = 0
    for lot_id in list(CFG.get("lot_ids") or []):
        try:
            fields = cardinal.account.get_lot_fields(int(lot_id))
            desc_ru = str(getattr(fields, "description_ru", "") or "")
            if MARKER_START in desc_ru:
                desc_ru = re.sub(rf"{re.escape(MARKER_START)}[^\n]*", line, desc_ru)
            else:
                desc_ru = (desc_ru.rstrip() + "\n\n" + line).strip()
            fields.description_ru = desc_ru
            cardinal.account.save_lot(fields)
            updated += 1
        except Exception as e:
            LOG.warning(f"SalesCounterBio failed for lot {lot_id}: {e}")
    return updated


def on_new_order(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    if not CFG.get("enabled", True):
        return
    with _LOCK:
        TIMESTAMPS.append(time.time())
        _save_json(STATS_PATH, TIMESTAMPS[-5000:])
    if CFG.get("lot_ids"):
        threading.Thread(target=_sync_lots, args=(cardinal,), daemon=True).start()


def init_plugin(cardinal: "Cardinal") -> None:
    _load_all()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("sales_bio", "Статус счётчика продаж в лотах", True),
        ("sales_bio_add", "Привязать лот: /sales_bio_add <lot_id>", True),
        ("sales_bio_sync", "Обновить описания лотов сейчас", True),
    ])

    @bot.message_handler(commands=["sales_bio"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        day, week, total = _get_counts()
        bot.reply_to(
            m,
            f"📊 <b>{NAME} v{VERSION}</b>\n\n"
            f"• Продаж за 24ч: <b>{day}</b> · 7д: <b>{week}</b> · Всего: <b>{total}</b>\n"
            f"• Привязано лотов: <b>{len(CFG.get('lot_ids') or [])}</b> (<code>{CFG.get('lot_ids')}</code>)\n\n"
            f"Привязать лот: <code>/sales_bio_add 12345678</code>\n"
            f"Обновить сейчас: <code>/sales_bio_sync</code>\n"
            f"<i>Tekzorr Hub · @tekzorr_fpc</i>",
            parse_mode="HTML",
        )

    @bot.message_handler(commands=["sales_bio_add"])
    def _cmd_add(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 2 or not parts[1].isdigit():
            bot.reply_to(m, "Использование: <code>/sales_bio_add 12345678</code>", parse_mode="HTML")
            return
        lid = int(parts[1])
        ids = list(CFG.get("lot_ids") or [])
        if lid not in ids:
            ids.append(lid)
            CFG["lot_ids"] = ids
            _save_json(CFG_PATH, CFG)
        bot.reply_to(m, f"✅ Лот <code>{lid}</code> добавлен в автообновление счётчика продаж.", parse_mode="HTML")

    @bot.message_handler(commands=["sales_bio_sync"])
    def _cmd_sync(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        n = _sync_lots(cardinal)
        bot.reply_to(m, f"✅ Обновлено описаний лотов: <b>{n}</b>", parse_mode="HTML")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_ORDER = [on_new_order]
BIND_TO_DELETE = []
