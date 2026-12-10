from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr AutoRelistRestock"
VERSION = "1.0.0"
DESCRIPTION = "Авто-деактивация лотов при пустом .txt стоке и авто-включение обратно после пополнения · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2010-7e4c-4d8a-9f11-2a2b3c4d5e10"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrAutoRelistRestock")
DATA_DIR = Path("storage/plugins/tekzorr_relist_restock")
CFG_PATH = DATA_DIR / "config.json"
_STOP = threading.Event()
_LOCK = threading.RLock()

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "interval_sec": 60,
    "bindings": {},  # {"lot_id": "storage/products/file.txt"}
    "last_state": {},  # {"lot_id": True/False}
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


def _count_stock(path_str: str) -> int:
    p = Path(path_str)
    if not p.is_file():
        return 0
    return len([l for l in p.read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip()])


def check_and_sync(cardinal: "Cardinal") -> list[str]:
    events: list[str] = []
    for lid_s, fpath in list((CFG.get("bindings") or {}).items()):
        cnt = _count_stock(fpath)
        want_active = cnt > 0
        prev = (CFG.get("last_state") or {}).get(lid_s)
        if prev is not None and bool(prev) == want_active:
            continue
        try:
            fields = cardinal.account.get_lot_fields(int(lid_s))
            fields.active = want_active
            cardinal.account.save_lot(fields)
            CFG.setdefault("last_state", {})[lid_s] = want_active
            _save_cfg()
            events.append(
                f"{'🟢 Включён' if want_active else '🔴 Деактивирован'} лот <code>#{lid_s}</code> (остаток в <code>{Path(fpath).name}</code>: <b>{cnt}</b>)"
            )
        except Exception as e:
            LOG.warning(f"AutoRelistRestock error for {lid_s}: {e}")
    return events


def _worker(cardinal: "Cardinal") -> None:
    while not _STOP.is_set():
        if _STOP.wait(max(20, int(CFG.get("interval_sec", 60)))):
            break
        if not CFG.get("enabled", True) or not CFG.get("bindings"):
            continue
        evs = check_and_sync(cardinal)
        if evs:
            tg = getattr(cardinal, "telegram", None)
            bot = getattr(tg, "bot", None) if tg else None
            if bot:
                for aid in getattr(tg, "authorized_users", {}):
                    try:
                        bot.send_message(aid, "🔁 <b>AutoRelistRestock:</b>\n" + "\n".join(evs), parse_mode="HTML")
                    except Exception:
                        pass


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    threading.Thread(target=_worker, args=(cardinal,), daemon=True, name="TekzorrAutoRelistRestock").start()
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("relist_menu", "Статус авто-включения лотов по стоку", True),
        ("relist_bind", "Привязать: /relist_bind lot_id путь_к_txt", True),
        ("relist_check", "Проверить стоки и синхронизировать лоты", True),
    ])

    @bot.message_handler(commands=["relist_menu"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        binds = CFG.get("bindings") or {}
        lines = [f"🔁 <b>{NAME} v{VERSION}</b> (привязок: {len(binds)})\n"]
        for lid, fp in binds.items():
            lines.append(f"• Лот <code>#{lid}</code> → <code>{fp}</code> (остаток: <b>{_count_stock(fp)}</b>)")
        lines.append("\nПривязать: <code>/relist_bind 12345678 storage/products/keys.txt</code>\n<i>Tekzorr Hub · @tekzorr_fpc</i>")
        bot.reply_to(m, "\n".join(lines), parse_mode="HTML")

    @bot.message_handler(commands=["relist_bind"])
    def _cmd_bind(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=2)
        if len(parts) < 3 or not parts[1].isdigit():
            bot.reply_to(m, "Формат: <code>/relist_bind lot_id путь_к_файлу.txt</code>", parse_mode="HTML")
            return
        CFG.setdefault("bindings", {})[parts[1]] = parts[2].strip()
        _save_cfg()
        bot.reply_to(m, f"✅ Лот <code>#{parts[1]}</code> привязан к <code>{parts[2].strip()}</code>.", parse_mode="HTML")

    @bot.message_handler(commands=["relist_check"])
    def _cmd_check(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        evs = check_and_sync(cardinal)
        bot.reply_to(m, "✅ Проверено:\n" + ("\n".join(evs) if evs else "Все статусы лотов уже актуальны."), parse_mode="HTML")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_DELETE = [lambda *a, **kw: _STOP.set()]
