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

NAME = "Tekzorr RublevkiUnpacker"
VERSION = "1.0.0"
DESCRIPTION = "Удобный распаковщик и заливщик .json паков рублёвок/лотов на FunPay прямо из Telegram с авто-чисткой чужих ссылок и пропуском дублей · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2099-7e4c-4d8a-9f11-2a2b3c4d5e99"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrRublevkiUnpacker")
DATA_DIR = Path("storage/plugins/tekzorr_rublevki_unpacker")
CFG_PATH = DATA_DIR / "config.json"
PACK_PATH = DATA_DIR / "loaded_pack.json"

_LOCK = threading.RLock()
_STOP_UPLOAD = threading.Event()
_WAITING_FILE: set[int] = set()
_UPLOAD_RUNNING = False

DEFAULT_CFG: dict[str, Any] = {
    "price_mode": "file",     # "file" | "1" | "2" | "5"
    "delay_sec": 2.5,
    "skip_duplicates": True,
    "clean_foreign_ads": True,
    "only_with_delivery": False,
    "last_pack_name": "",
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


def parse_lots_json(raw_bytes: bytes) -> list[dict[str, Any]]:
    """Поддерживает все форматы .json паков из приваток: list[dict] (FPC/lots.json/Cardinal bot.json) и {'lots': [...]}."""
    data = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
    if isinstance(data, dict):
        for k in ("lots", "items", "data"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    if not isinstance(data, list):
        return []
    valid = []
    for item in data:
        if not isinstance(item, dict):
            continue
        if "node_id" in item and ("fields[summary][ru]" in item or "fields[summary][en]" in item):
            valid.append(item)
    return valid


def _has_delivery(lot: dict[str, Any]) -> bool:
    sec = str(lot.get("secrets") or "").strip()
    pm = str(lot.get("fields[payment_msg][ru]") or lot.get("fields[payment_msg][en]") or "").strip()
    return bool(sec or "http" in pm.lower() or len(pm) > 15)


def _sanitize_text(val: str) -> str:
    if not CFG.get("clean_foreign_ads", True):
        return val
    s = re.sub(r"https?://t\.me/\S+", "", val)
    s = re.sub(r"@[A-Za-z0-9_]{4,}", "", s)
    return s.strip()


def prepare_lot_fields(raw_lot: dict[str, Any]) -> dict[str, Any]:
    """Готовит словарь полей для FunPayAPI LotFields(0, fields) с очисткой и настройкой цены."""
    fields: dict[str, Any] = {}
    for k, v in raw_lot.items():
        if k in ("offer_id", "deleted", "query", "form_created_at", "location"):
            continue
        if isinstance(v, str):
            if k in ("fields[summary][ru]", "fields[summary][en]", "fields[desc][ru]", "fields[desc][en]", "fields[payment_msg][ru]", "fields[payment_msg][en]", "secrets"):
                v = _sanitize_text(v)
        fields[k] = v

    fields["offer_id"] = 0
    fields["deleted"] = ""
    fields["active"] = "on"
    if not fields.get("amount"):
        fields["amount"] = "999"

    pmode = str(CFG.get("price_mode") or "file")
    if pmode != "file":
        fields["price"] = pmode
    elif not fields.get("price"):
        fields["price"] = "1"

    return fields


def _load_saved_pack() -> list[dict[str, Any]]:
    if not PACK_PATH.is_file():
        return []
    try:
        return json.loads(PACK_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []


def _get_existing_titles(cardinal: "Cardinal") -> set[str]:
    existing: set[str] = set()
    try:
        user = cardinal.account.get_user(cardinal.account.id)
        for lot in (user.get_lots() or []):
            desc = str(getattr(lot, "description", "") or "").strip().lower()
            if desc:
                existing.add(re.sub(r"\s+", " ", desc))
    except Exception as e:
        LOG.warning(f"RublevkiUnpacker could not read existing lots: {e}")
    return existing


def _run_upload(cardinal: "Cardinal", chat_id: int, limit_count: int) -> None:
    global _UPLOAD_RUNNING
    _UPLOAD_RUNNING = True
    _STOP_UPLOAD.clear()
    tg = getattr(cardinal, "telegram", None)
    bot = getattr(tg, "bot", None) if tg else None

    pack = _load_saved_pack()
    if CFG.get("only_with_delivery"):
        pack = [x for x in pack if _has_delivery(x)]
    if limit_count > 0:
        pack = pack[:limit_count]

    existing = _get_existing_titles(cardinal) if CFG.get("skip_duplicates", True) else set()
    total = len(pack)
    ok_cnt = skip_cnt = err_cnt = 0
    delay = max(1.0, float(CFG.get("delay_sec", 2.5)))

    status_mid = None
    kb_stop = K()
    kb_stop.row(B("⏹ Остановить заливку", callback_data="tz_rub_stop"))
    if bot:
        try:
            m = bot.send_message(
                chat_id,
                f"🚀 <b>Начинаю распаковку рублёвок ({total} шт.)…</b>\n"
                f"Цена: <b>{CFG.get('price_mode')}</b> · Пауза: <b>{delay}с</b>",
                parse_mode="HTML",
                reply_markup=kb_stop,
            )
            status_mid = m.message_id
        except Exception:
            pass

    try:
        from FunPayAPI.types import LotFields
        for idx, raw_lot in enumerate(pack, 1):
            if _STOP_UPLOAD.is_set():
                break
            fields = prepare_lot_fields(raw_lot)
            title_norm = re.sub(r"\s+", " ", str(fields.get("fields[summary][ru]") or "").strip().lower())
            if existing and title_norm in existing:
                skip_cnt += 1
                continue
            try:
                lf = LotFields(0, fields)
                cardinal.account.save_lot(lf)
                ok_cnt += 1
                if title_norm:
                    existing.add(title_norm)
            except Exception as e:
                err_cnt += 1
                LOG.warning(f"RublevkiUnpacker lot #{idx} error: {e}")
                if "429" in str(e):
                    time.sleep(10)

            if bot and status_mid and (idx % 10 == 0 or idx == total):
                try:
                    bot.edit_message_text(
                        f"⏳ <b>Распаковка рублёвок: {idx}/{total}</b>\n"
                        f"• ✅ Залито: <b>{ok_cnt}</b>\n"
                        f"• ⏭ Пропущено дублей: <b>{skip_cnt}</b>\n"
                        f"• ⚠️ Ошибок: <b>{err_cnt}</b>",
                        chat_id,
                        status_mid,
                        parse_mode="HTML",
                        reply_markup=kb_stop,
                    )
                except Exception:
                    pass
            time.sleep(delay)
    finally:
        _UPLOAD_RUNNING = False
        stopped_s = " (остановлено вручную)" if _STOP_UPLOAD.is_set() else ""
        if bot:
            bot.send_message(
                chat_id,
                f"🏁 <b>Распаковка завершена{stopped_s}!</b>\n\n"
                f"• ✅ Успешно залито: <b>{ok_cnt}</b>\n"
                f"• ⏭ Пропущено дублей: <b>{skip_cnt}</b>\n"
                f"• ⚠️ Ошибок: <b>{err_cnt}</b>\n\n"
                f"<i>Tekzorr Hub · @tekzorr_fpc</i>",
                parse_mode="HTML",
            )


def _render_menu() -> tuple[str, K]:
    pack = _load_saved_pack()
    with_deliv = sum(1 for x in pack if _has_delivery(x))
    pmode = CFG.get("price_mode", "file")
    pmode_s = "из файла" if pmode == "file" else f"фикс {pmode} ₽"
    pack_name = CFG.get("last_pack_name") or "не загружен"

    txt = (
        f"📦 <b>{NAME} v{VERSION}</b>\n\n"
        f"📁 Текущий JSON-пак: <code>{pack_name}</code>\n"
        f"🧩 Лотов в паке: <b>{len(pack)}</b> (с готовой автовыдачей: <b>{with_deliv}</b>)\n\n"
        f"<b>Настройки заливки:</b>\n"
        f"• 💰 Цена: <b>{pmode_s}</b>\n"
        f"• ⏱ Пауза между лотами: <b>{CFG.get('delay_sec', 2.5)} сек</b>\n"
        f"• 🛡 Пропуск дублей: <b>{'🟢 ВКЛ' if CFG.get('skip_duplicates', True) else '🔴 ВЫКЛ'}</b>\n"
        f"• 🧹 Чистка чужих @ссылок: <b>{'🟢 ВКЛ' if CFG.get('clean_foreign_ads', True) else '🔴 ВЫКЛ'}</b>\n"
        f"• 📬 Только с автовыдачей: <b>{'🟢 ДА' if CFG.get('only_with_delivery') else '⚪ ВСЕ'}</b>\n\n"
        f"<i>Нажми «📂 Загрузить .json пак» и отправь любой JSON-файл рублёвок из приваток · @tekzorr_fpc</i>"
    )
    kb = K()
    kb.row(B("📂 Загрузить .json пак", callback_data="tz_rub_load"))
    if pack and not _UPLOAD_RUNNING:
        kb.row(
            B("🚀 Залить 25 шт.", callback_data="tz_rub_go:25"),
            B("🚀 Залить 100 шт.", callback_data="tz_rub_go:100"),
            B(f"🚀 Все ({len(pack)})", callback_data="tz_rub_go:0"),
        )
    elif _UPLOAD_RUNNING:
        kb.row(B("⏹ Остановить текущую заливку", callback_data="tz_rub_stop"))
    kb.row(
        B(f"💰 Цена: {pmode_s}", callback_data="tz_rub_price"),
        B(f"⏱ Пауза: {CFG.get('delay_sec', 2.5)}с", callback_data="tz_rub_delay"),
    )
    kb.row(
        B(f"Дубли: {'Пропуск' if CFG.get('skip_duplicates', True) else 'Лить все'}", callback_data="tz_rub_dup"),
        B(f"Чистка @: {'ВКЛ' if CFG.get('clean_foreign_ads', True) else 'ВЫКЛ'}", callback_data="tz_rub_ads"),
    )
    kb.row(B(f"Фильтр: {'Только с автовыдачей' if CFG.get('only_with_delivery') else 'Все лоты пака'}", callback_data="tz_rub_deliv"))
    return txt, kb


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [("rublevki", "Распаковщик .json паков рублёвок на FunPay", True)])

    @bot.message_handler(commands=["rublevki"])
    def _cmd(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        _WAITING_FILE.discard(m.chat.id)
        txt, kb = _render_menu()
        bot.send_message(m.chat.id, txt, parse_mode="HTML", reply_markup=kb)

    @bot.message_handler(content_types=["document"])
    def _on_doc(m):
        if m.chat.id not in _WAITING_FILE or m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        doc = m.document
        fname = str(getattr(doc, "file_name", "") or "")
        if not fname.lower().endswith(".json"):
            bot.reply_to(m, "❌ Нужен именно <code>.json</code> файл с лотами FunPay.", parse_mode="HTML")
            return
        try:
            finfo = bot.get_file(doc.file_id)
            raw = bot.download_file(finfo.file_path)
            lots = parse_lots_json(raw)
            if not lots:
                bot.reply_to(m, "❌ В этом JSON не найдено лотов формата FunPay Cardinal (<code>node_id</code> + <code>fields[summary][ru]</code>).", parse_mode="HTML")
                return
            with _LOCK:
                PACK_PATH.write_text(json.dumps(lots, ensure_ascii=False), encoding="utf-8")
                CFG["last_pack_name"] = fname
                _save_cfg()
            _WAITING_FILE.discard(m.chat.id)
            txt, kb = _render_menu()
            bot.send_message(m.chat.id, f"✅ Пак <code>{fname}</code> загружен (<b>{len(lots)}</b> лотов)!\n\n" + txt, parse_mode="HTML", reply_markup=kb)
        except Exception as e:
            bot.reply_to(m, f"❌ Ошибка чтения JSON: {e}")

    @bot.callback_query_handler(func=lambda c: str(c.data or "").startswith("tz_rub_"))
    def _cb(c):
        cid = c.message.chat.id
        if cid not in getattr(tg, "authorized_users", {}):
            return
        d = c.data
        if d == "tz_rub_load":
            _WAITING_FILE.add(cid)
            bot.send_message(cid, "📂 Отправь сюда <code>.json</code> файл с рублёвками/лотами (понимает все форматы из приваток: <code>lots.json</code>, <code>Cardinal bot.json</code> и др.):", parse_mode="HTML")
            return
        if d == "tz_rub_stop":
            _STOP_UPLOAD.set()
            bot.answer_callback_query(c.id, "⏹ Останавливаю заливку…")
            return
        if d.startswith("tz_rub_go:"):
            if _UPLOAD_RUNNING:
                bot.answer_callback_query(c.id, "⏳ Заливка уже идёт!", show_alert=True)
                return
            lim = int(d.split(":")[1])
            bot.answer_callback_query(c.id, "🚀 Запускаю распаковку…")
            threading.Thread(target=_run_upload, args=(cardinal, cid, lim), daemon=True).start()
            return
        if d == "tz_rub_price":
            order = ["file", "1", "2", "5"]
            cur = str(CFG.get("price_mode", "file"))
            CFG["price_mode"] = order[(order.index(cur) + 1) % len(order)] if cur in order else "1"
        elif d == "tz_rub_delay":
            order_d = [2.0, 2.5, 4.0, 6.0]
            cur_d = float(CFG.get("delay_sec", 2.5))
            CFG["delay_sec"] = order_d[(order_d.index(cur_d) + 1) % len(order_d)] if cur_d in order_d else 2.5
        elif d == "tz_rub_dup":
            CFG["skip_duplicates"] = not CFG.get("skip_duplicates", True)
        elif d == "tz_rub_ads":
            CFG["clean_foreign_ads"] = not CFG.get("clean_foreign_ads", True)
        elif d == "tz_rub_deliv":
            CFG["only_with_delivery"] = not CFG.get("only_with_delivery", False)
        _save_cfg()
        txt, kb = _render_menu()
        try:
            bot.edit_message_text(txt, cid, c.message.message_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_DELETE = [lambda *a, **kw: _STOP_UPLOAD.set()]
