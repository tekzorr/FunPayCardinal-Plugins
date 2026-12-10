from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cardinal import Cardinal

NAME = "Tekzorr MultiAccountHub"
VERSION = "1.0.0"
DESCRIPTION = "Единая сводка по всем вашим аккаунтам/твинкам FunPay (балансы, заказы, онлайн) · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot"
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = "9b2a2011-7e4c-4d8a-9f11-2a2b3c4d5e11"
SETTINGS_PAGE = False

LOG = logging.getLogger("FPC.TekzorrMultiAccountHub")
DATA_DIR = Path("storage/plugins/tekzorr_multi_hub")
CFG_PATH = DATA_DIR / "accounts.json"

CFG: dict[str, str] = {}  # {"label": "golden_key"}


def _save_cfg() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CFG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(CFG, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, CFG_PATH)
    try:
        os.chmod(CFG_PATH, 0o600)
    except Exception:
        pass


def _load_cfg() -> None:
    global CFG
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if CFG_PATH.is_file():
        try:
            CFG = json.loads(CFG_PATH.read_text(encoding="utf-8"))
            return
        except Exception:
            pass
    CFG = {}


def init_plugin(cardinal: "Cardinal") -> None:
    _load_cfg()
    LOG.info(f"[Tekzorr Hub] {NAME} v{VERSION} загружен · @tekzorr_fpc")
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot
    cardinal.add_telegram_commands(UUID, [
        ("accounts_hub", "Сводка по всем аккаунтам FunPay (баланс/заказы)", True),
        ("acc_add", "Добавить твинк: /acc_add имя golden_key", True),
        ("acc_del", "Удалить твинк: /acc_del имя", True),
    ])

    @bot.message_handler(commands=["accounts_hub"])
    def _cmd_hub(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        lines = [f"🛡 <b>{NAME} v{VERSION}</b>\n"]
        # Main account
        try:
            main_acc = cardinal.account
            bal = main_acc.get_balance()
            lines.append(
                f"👑 <b>Основной ({getattr(main_acc, 'username', '?')}):</b> "
                f"<b>{getattr(bal, 'total_rub', 0):.0f} ₽</b> / ${getattr(bal, 'total_usd', 0):.2f} · "
                f"Активных продаж: <b>{getattr(main_acc, 'active_sales', '?')}</b>"
            )
        except Exception as e:
            lines.append(f"👑 Основной: ошибка ({e})")

        # Extra accounts
        for label, gkey in list(CFG.items()):
            try:
                from FunPayAPI import Account
                acc = Account(gkey).get()
                bal = acc.get_balance()
                lines.append(
                    f"• <b>{label} ({acc.username}):</b> "
                    f"<b>{bal.total_rub:.0f} ₽</b> / ${bal.total_usd:.2f} · "
                    f"Продаж: <b>{acc.active_sales}</b>"
                )
            except Exception as e:
                lines.append(f"• ❌ <b>{label}:</b> ошибка подключения ({type(e).__name__})")

        lines.append("\nДобавить твинк: <code>/acc_add имя golden_key</code>\n<i>Ключи хранятся только локально (chmod 600) · @tekzorr_fpc</i>")
        bot.reply_to(m, "\n".join(lines), parse_mode="HTML")

    @bot.message_handler(commands=["acc_add"])
    def _cmd_add(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=2)
        if len(parts) < 3:
            bot.reply_to(m, "Формат: <code>/acc_add tvink1 ваш_golden_key</code>", parse_mode="HTML")
            return
        label, gkey = parts[1].strip(), parts[2].strip()
        CFG[label] = gkey
        _save_cfg()
        try:
            bot.delete_message(m.chat.id, m.message_id)
        except Exception:
            pass
        bot.send_message(m.chat.id, f"✅ Аккаунт <b>{label}</b> добавлен (сообщение с ключом удалено из чата).", parse_mode="HTML")

    @bot.message_handler(commands=["acc_del"])
    def _cmd_del(m):
        if m.chat.id not in getattr(tg, "authorized_users", {}):
            return
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            return
        if CFG.pop(parts[1].strip(), None):
            _save_cfg()
            bot.reply_to(m, "✅ Аккаунт удалён.")
        else:
            bot.reply_to(m, "❌ Аккаунт не найден.")


BIND_TO_PRE_INIT = [init_plugin]
BIND_TO_DELETE = []
