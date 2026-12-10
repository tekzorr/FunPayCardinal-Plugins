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

NAME = "Tekzorr KeywordResponder"
VERSION = "1.1.0"
DESCRIPTION = "Умный автоответчик по ключевым словам с привязкой к конкретным лотам/группам (например тг, steam, all) и кулдауном · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a1006-7e4c-4d8a-9f11-1a2b3c4d5e06"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrKeywordResponder")
DATA_DIR = Path("storage/plugins/tekzorr_keywords")
CFG_PATH = DATA_DIR / "config.json"

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "cooldown_sec": 90,
    "rules": [
        {
            "scope": "all",
            "pattern": r"\b(тут|на месте|онлайн|работаешь)\b",
            "reply": "Да, на месте! Можете оплачивать — заказ будет выполнен в кратчайшие сроки ⚡",
        },
        {
            "scope": "all",
            "pattern": r"\b(гарант\w*|кинешь|обман|скам)\b",
            "reply": "На все товары действует гарантия. Все сделки защищены системой безопасности FunPay 🛡",
        },
        {
            "scope": "тг",
            "pattern": r"\b(как получить|куда придет|куда придёт|инструкц\w*)\b",
            "reply": "После оплаты просто напишите ваш @username в этот чат — выдача по Telegram-услугам проходит автоматически за 1–3 минуты ⚡",
        },
        {
            "scope": "steam",
            "pattern": r"\b(логин|ссылк\w*|куда вводить)\b",
            "reply": "Для Steam нужен именно ЛОГИН входа (не ник профиля и не ссылка). Отправьте его в чат — сразу выполним заказ 🎮",
        },
    ],
}

CFG: dict[str, Any] = {}
_LAST_REPLY: dict[tuple[int, int], float] = {}
_CHAT_LOT_CTX: dict[int, str] = {}  # chat_id -> last order title/description (lowercase)
_LOCK = threading.RLock()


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


def on_new_order(cardinal: "Cardinal", event: Any, *args: Any) -> None:
    """Запоминаем название лота для чата, чтобы правила с привязкой к лоту/группе срабатывали точно."""
    order = getattr(event, "order", None)
    if not order:
        return
    chat_id = getattr(order, "chat_id", None)
    desc = str(getattr(order, "description", "") or "").lower()
    if chat_id and desc:
        with _LOCK:
            _CHAT_LOT_CTX[int(chat_id)] = desc


def _scope_matches(scope: str, chat_id: int, msg_text: str) -> bool:
    sc = (scope or "all").strip().lower()
    if sc in ("", "all", "*", "все"):
        return True
    # Поддержка нескольких ключевых слов группы через запятую, напр.: "тг, stars, telegram"
    tokens = [t.strip() for t in sc.split(",") if t.strip()]
    with _LOCK:
        lot_ctx = _CHAT_LOT_CTX.get(int(chat_id), "")
    combined = f"{lot_ctx} {msg_text.lower()}"
    return any(tok in combined for tok in tokens)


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
    text = str(getattr(msg, "text", "") or "").strip()
    if not text or len(text) > 350:
        return
    chat_id = getattr(msg, "chat_id", None)
    if not chat_id:
        return

    cd = int(CFG.get("cooldown_sec", 90))
    now = time.time()
    rules = CFG.get("rules") or []
    # Сначала проверяем узкие правила (привязанные к конкретному лоту/группе), затем общие (all)
    indexed = sorted(enumerate(rules), key=lambda x: 1 if str(x[1].get("scope", "all")).lower() in ("all", "*", "все", "") else 0)
    for idx, rule in indexed:
        scope = str(rule.get("scope") or "all")
        pat = str(rule.get("pattern") or "")
        rep = str(rule.get("reply") or "")
        if not pat or not rep:
            continue
        if not _scope_matches(scope, int(chat_id), text):
            continue
        try:
            if re.search(pat, text, re.I):
                with _LOCK:
                    last = _LAST_REPLY.get((int(chat_id), idx), 0.0)
                    if now - last < cd:
                        return
                    _LAST_REPLY[(int(chat_id), idx)] = now
                cardinal.send_message(chat_id, rep, str(getattr(msg, "author", "") or ""))
                return
        except re.error:
            continue


def _render_menu() -> tuple[str, K]:
    en = CFG.get("enabled", True)
    rules = CFG.get("rules") or []
    lines = [
        f"💬 <b>{NAME} v{VERSION}</b>\n",
        f"Статус: <b>{'🟢 ВКЛ' if en else '🔴 ВЫКЛ'}</b> · Кулдаун: <b>{CFG.get('cooldown_sec')}с</b> · Правил: <b>{len(rules)}</b>\n",
    ]
    for i, r in enumerate(rules[:12], 1):
        sc = r.get("scope", "all")
        lines.append(f"{i}. [<b>{sc}</b>] <code>{r['pattern'][:40]}</code>\n   ↳ {r['reply'][:70]}")
    lines.append(
        "\n<b>Добавить правило:</b>\n"
        "<code>/kw_add группа/лот | ключевое слово | ответ</code>\n"
        "Пример для группы: <code>/kw_add тг,stars | сколько ждать | Выдача 1-3 мин!</code>\n"
        "Пример для всех: <code>/kw_add all | скидка | Цены минимальные!</code>\n"
        "Удалить: <code>/kw_del 1</code> · <i>@tekzorr_fpc</i>"
    )
    kb = K()
    kb.row(
        B(f"{'🟢 Автоответчик ВКЛ' if en else '🔴 Автоответчик ВЫКЛ'}", callback_data="tz_kw_tgl"),
        B("Кулдаун 60с", callback_data="tz_kw_cd:60"),
        B("Кулдаун 180с", callback_data="tz_kw_cd:180"),
    )
    return "\n".join(lines), kb


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("kw_list", "Меню автоответчика и правила по лотам/группам", True),
        ("kw_add", "Добавить: /kw_add группа/all | слово | ответ", True),
        ("kw_del", "Удалить правило: /kw_del номер", True),
    ])

    @bot.message_handler(commands=["kw_list"])
    def _cmd_list(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        txt, kb = _render_menu()
        bot.send_message(m.chat.id, txt, parse_mode="HTML", reply_markup=kb)

    @bot.message_handler(commands=["kw_add"])
    def _cmd_add(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        body = (m.text or "").split(maxsplit=1)
        if len(body) < 2 or "|" not in body[1]:
            bot.reply_to(
                m,
                "Формат: <code>/kw_add группа/all | слово | текст ответа</code>\n"
                "Или: <code>/kw_add слово | текст ответа</code> (для всех лотов)",
                parse_mode="HTML",
            )
            return
        parts = [x.strip() for x in body[1].split("|")]
        if len(parts) >= 3:
            scope, pat, rep = parts[0] or "all", parts[1], "|".join(parts[2:]).strip()
        else:
            scope, pat, rep = "all", parts[0], parts[1]
        CFG.setdefault("rules", []).append({"scope": scope, "pattern": pat, "reply": rep})
        _save_cfg()
        bot.reply_to(m, f"✅ Правило #{len(CFG['rules'])} добавлено (область: <b>{scope}</b>).", parse_mode="HTML")

    @bot.message_handler(commands=["kw_del"])
    def _cmd_del(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split()
        if len(parts) < 2 or not parts[1].isdigit():
            bot.reply_to(m, "Формат: <code>/kw_del 1</code>", parse_mode="HTML")
            return
        idx = int(parts[1]) - 1
        rules = CFG.get("rules") or []
        if 0 <= idx < len(rules):
            rules.pop(idx)
            _save_cfg()
            bot.reply_to(m, "✅ Правило удалено.")
        else:
            bot.reply_to(m, "❌ Неверный номер правила.")

    @bot.callback_query_handler(func=lambda c: str(c.data or "").startswith("tz_kw_"))
    def _cb(c):
        if c.message.chat.id not in getattr(tg, "authorized_users", {}):
            return
        d = c.data
        if d == "tz_kw_tgl":
            CFG["enabled"] = not CFG.get("enabled", True)
        elif d.startswith("tz_kw_cd:"):
            CFG["cooldown_sec"] = int(d.split(":")[1])
        _save_cfg()
        txt, kb = _render_menu()
        try:
            bot.edit_message_text(txt, c.message.chat.id, c.message.message_id, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_NEW_ORDER = [on_new_order]
BIND_TO_NEW_MESSAGE = [on_new_message]
BIND_TO_DELETE = []
