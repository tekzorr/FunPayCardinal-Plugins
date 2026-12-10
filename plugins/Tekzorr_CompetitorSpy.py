from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr CompetitorSpy"
VERSION = "1.0.0"
DESCRIPTION = "Мониторинг конкурентов FunPay: алерты о новых лотах, снижении цен и уходе в оффлайн · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2007-7e4c-4d8a-9f11-2a2b3c4d5e07"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrCompetitorSpy")
DATA_DIR = Path("storage/plugins/tekzorr_competitor_spy")
CFG_PATH = DATA_DIR / "config.json"
SNAP_PATH = DATA_DIR / "snapshots.json"
_STOP = threading.Event()
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "interval_min": 15,
    "competitor_ids": [],
}
CFG: dict[str, Any] = {}
SNAPS: dict[str, dict[str, Any]] = {}


def _save_json(path: Path, data: Any) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _load_all() -> None:
    global CFG, SNAPS
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CFG_PATH.is_file():
        try:
            CFG = {**DEFAULT_CFG, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
        except Exception:
            CFG = dict(DEFAULT_CFG)
    else:
        CFG = dict(DEFAULT_CFG)
        _save_json(CFG_PATH, CFG)
    if SNAP_PATH.is_file():
        try:
            SNAPS = json.loads(SNAP_PATH.read_text(encoding="utf-8"))
        except Exception:
            SNAPS = {}


def check_competitors(cardinal: "Cardinal") -> list[str]:
    alerts: list[str] = []
    for uid in list(CFG.get("competitor_ids") or []):
        uid_s = str(uid)
        try:
            u = cardinal.account.get_user(int(uid))
            uname = str(getattr(u, "username", uid_s) or uid_s)
            online = bool(getattr(u, "online", False))
            cur_lots: dict[str, dict[str, Any]] = {}
            for lot in (u.get_lots() or []):
                lid = str(getattr(lot, "id", ""))
                if lid:
                    cur_lots[lid] = {
                        "desc": str(getattr(lot, "description", "") or "")[:60],
                        "price": float(getattr(lot, "price", 0.0) or 0.0),
                    }
            prev = SNAPS.get(uid_s)
            if prev:
                if prev.get("online") and not online:
                    alerts.append(f"🔴 Конкурент <b>{uname}</b> ушёл в оффлайн (можно поднять цены!)")
                prev_lots = prev.get("lots") or {}
                for lid, info in cur_lots.items():
                    if lid not in prev_lots:
                        alerts.append(f"🆕 <b>{uname}</b> добавил лот: {info['desc']} ({info['price']:.0f} ₽)")
                    else:
                        old_p = float(prev_lots[lid].get("price", 0.0))
                        if old_p > 0 and abs(info["price"] - old_p) / old_p >= 0.05:
                            arrow = "📉" if info["price"] < old_p else "📈"
                            alerts.append(f"{arrow} <b>{uname}</b> изменил цену: {info['desc']} ({old_p:.0f} → <b>{info['price']:.0f} ₽</b>)")
            with _LOCK:
                SNAPS[uid_s] = {"username": uname, "online": online, "lots": cur_lots}
        except Exception as e:
            LOG.warning(f"CompetitorSpy error for {uid}: {e}")
    with _LOCK:
        _save_json(SNAP_PATH, SNAPS)
    return alerts


def _worker(cardinal: "Cardinal") -> None:
    while not _STOP.is_set():
        mins = max(5, int(CFG.get("interval_min", 15)))
        if _STOP.wait(mins * 60):
            break
        if not CFG.get("enabled", True) or not CFG.get("competitor_ids"):
            continue
        alerts = check_competitors(cardinal)
        if alerts:
            tg = getattr(cardinal, "telegram", None)
            bot = getattr(tg, "bot", None) if tg else None
            if bot:
                body = "🕵️ <b>CompetitorSpy — изменения у конкурентов:</b>\n\n" + "\n".join(alerts[:15])
                for aid in getattr(tg, "authorized_users", {}):
                    try:
                        bot.send_message(aid, body, parse_mode="HTML")
                    except Exception:
                        pass


def init_plugin(cardinal: "Cardinal") -> None:
    _load_all()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    threading.Thread(target=_worker, args=(cardinal,), daemon=True, name="TekzorrCompetitorSpy").start()
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("spy_menu", "Список отслеживаемых конкурентов", True),
        ("spy_add", "Добавить конкурента: /spy_add <user_id>", True),
        ("spy_del", "Удалить конкурента: /spy_del <user_id>", True),
        ("spy_now", "Проверить конкурентов прямо сейчас", True),
    ])

    @bot.message_handler(commands=["spy_menu"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        ids = CFG.get("competitor_ids") or []
        bot.reply_to(
            m,
            f"🕵️ <b>{NAME} v{VERSION}</b>\n\n"
            f"Отслеживается профилей: <b>{len(ids)}</b> (<code>{ids}</code>)\n"
            f"Интервал проверки: <b>{CFG.get('interval_min')} мин</b>\n\n"
            f"Добавить: <code>/spy_add 1234567</code> (ID из ссылки funpay.com/users/1234567/)\n"
            f"Проверить сейчас: <code>/spy_now</code> · <i>@tekzorr_fpc</i>",
            parse_mode="HTML",
        )

    @bot.message_handler(commands=["spy_add"])
    def _cmd_add(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 2 or not parts[1].isdigit():
            bot.reply_to(m, "Формат: <code>/spy_add 1234567</code>", parse_mode="HTML")
            return
        cid = int(parts[1])
        ids = list(CFG.get("competitor_ids") or [])
        if cid not in ids:
            ids.append(cid)
            CFG["competitor_ids"] = ids
            _save_json(CFG_PATH, CFG)
        bot.reply_to(m, f"✅ Конкурент <code>{cid}</code> добавлен в мониторинг.", parse_mode="HTML")

    @bot.message_handler(commands=["spy_del"])
    def _cmd_del(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 2 or not parts[1].isdigit():
            return
        cid = int(parts[1])
        ids = [x for x in (CFG.get("competitor_ids") or []) if x != cid]
        CFG["competitor_ids"] = ids
        _save_json(CFG_PATH, CFG)
        bot.reply_to(m, f"✅ Конкурент <code>{cid}</code> удалён.", parse_mode="HTML")

    @bot.message_handler(commands=["spy_now"])
    def _cmd_now(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        alerts = check_competitors(cardinal)
        if not alerts:
            bot.reply_to(m, "✅ Снимки обновлены — заметных изменений у конкурентов пока нет.")
        else:
            bot.reply_to(m, "🕵️ <b>Обнаружены изменения:</b>\n\n" + "\n".join(alerts[:15]), parse_mode="HTML")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_DELETE = [lambda *a, **kw: _STOP.set()]
