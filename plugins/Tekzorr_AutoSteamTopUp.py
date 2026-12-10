from __future__ import annotations
import json
import traceback
import time
import requests
import uuid
import re
import logging
import threading
from queue import Queue
from typing import TYPE_CHECKING
from os.path import exists
import telebot
from telebot.types import InlineKeyboardMarkup as K, InlineKeyboardButton as B
from FunPayAPI.updater.events import NewMessageEvent
from FunPayAPI.types import OrderStatuses, SubCategoryTypes
import tg_bot
from tg_bot import CBT
from bs4 import BeautifulSoup
import os
import datetime

if TYPE_CHECKING:
    from cardinal import Cardinal

logger = logging.getLogger("FPC.auto_steam_plugin")
LOGGER_PREFIX = "[AUTOSTEAM PLUGIN]"

NAME = 'Tekzorr Steam Top-Up'
VERSION = '4.0.0'
DESCRIPTION = 'Автопополнение баланса Steam (RUB/KZT/UAH/USD) через NSGifts + валидация логина и калькулятор · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot'
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = '7a1e9c20-4b3d-4a7f-bc3e-2d9f8c1e5a02'
SETTINGS_PAGE = False


PLUGIN_DIR = "storage/"
os.makedirs(PLUGIN_DIR, exist_ok=True)

SETTINGS_FILE = os.path.join(PLUGIN_DIR, "settings.json")
ORDERS_FILE = os.path.join(PLUGIN_DIR, "orders.json")

SETTINGS = {
    "lot_currency": {},
    "api_login": "",
    "api_password": "",
    "auto_refund_on_error": True,
    "notification_chats": [],
    "notifications_enabled": True,
    "notification_types": {"success": True, "error": True, "refund": True, "balance": True},
    "confirmation_reminder": True,
    "reminder_time": 2.5,
    "deactivate_lots_on_insufficient_funds": True,
    "balance_threshold": 30.0,
    "low_balance_notified": False,
    "auto_response_on_arbitrage": True,
    "usd_rub_rate": 90.0,
    "auto_update_quantities": True,
    "deactivate_balance_threshold": 10.0
}

TOKEN_DATA = {"token": None, "expiry": 0}
FUNPAY_STATES = {}

USER_ORDER_QUEUES = {}
SUCCESSFUL_ORDERS = {}
previous_balance = None

tg = None
bot = None
cardinal_instance = None

MIN_AMOUNTS = {"RUB": 25, "UAH": 10, "KZT": 70, "USD": 1}

def load_settings():
    global SETTINGS
    if exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            loaded_settings = json.load(f)
            SETTINGS.update(loaded_settings)

def save_settings():
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(SETTINGS, f, indent=4, ensure_ascii=False)

def load_orders():
    if exists(ORDERS_FILE):
        with open(ORDERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []

def save_orders(orders):
    with open(ORDERS_FILE, "w", encoding="utf-8") as f:
        json.dump(orders, f, indent=4, ensure_ascii=False)

def load_black_list():
    try:
        if hasattr(cardinal_instance, 'blacklist') and cardinal_instance.blacklist:
            return cardinal_instance.blacklist
        return []
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка загрузки черного списка: {e}")
        return []

def is_user_blacklisted(buyer_username):
    black_list = load_black_list()
    return buyer_username in black_list

def get_balance():
        
    try:
        token = get_token()
        response = requests.post("https://api.ns.gifts/api/v1/check_balance", headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 200:
            data = response.json()
            logger.info(f"{LOGGER_PREFIX} Баланс успешно получен!")
            if isinstance(data, (int, float)):
                return data
            return data.get("balance", 0)
        return 0
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка при получении баланса: {e}")
        return 0

def check_balance_periodically(cardinal):
    global previous_balance
    while True:
        time.sleep(300)
            
        balance = get_balance()
        if balance is not None:
            if balance < SETTINGS["deactivate_balance_threshold"] and SETTINGS["deactivate_lots_on_insufficient_funds"]:
                deactivate_all_lots()
                if SETTINGS["notification_types"]["error"]:
                    send_notification(cardinal, "", "error", {"message": f"<b>🚫 Лоты деактивированы</b>\n\n📉 Причина: <code>Баланс ниже порога деактивации</code>\n💰 Текущий баланс: <code>{balance:.2f}$</code>\n⚖️ Порог: <code>{SETTINGS['deactivate_balance_threshold']}$</code>\n\n🕒 Дата: <code>{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())}</code>"}, parse_mode="HTML")
            
            if previous_balance is not None and balance > previous_balance:
                send_notification(cardinal, "", "balance", {"message": f"<b>💰 Уведомление о пополнении баланса</b>\n\n💳 Новый баланс: <code>{balance:.2f}$</code>\n🕒 Дата: <code>{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())}</code>"}, parse_mode="HTML")
            if balance < SETTINGS["balance_threshold"] and not SETTINGS["low_balance_notified"]:
                send_notification(cardinal, "", "balance", {"message": f"<b>⚠️ Уведомление о низком балансе</b>\n\n💳 Текущий баланс: <code>{balance:.2f}$</code>\n🕒 Дата: <code>{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())}</code>"}, parse_mode="HTML")
                SETTINGS["low_balance_notified"] = True
                save_settings()
            elif balance >= SETTINGS["balance_threshold"] and SETTINGS["low_balance_notified"]:
                SETTINGS["low_balance_notified"] = False
                save_settings()
            previous_balance = balance

def format_amount(amount, currency):
    if currency == "USD":
        return f"${int(amount)}"
    return f"{int(amount)} {currency}"

def get_currency_rates():
        
    try:
        token = get_token()
        response = requests.post("https://api.ns.gifts/api/v1/steam/get_currency_rate", headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        if response.status_code == 200:
            data = response.json()
            data['usd/usd'] = 1.0
            return data
        return None
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка при получении курсов валют: {e}")
        return None

def get_max_amounts():
        
    balance = get_balance()
    if balance is None:
        return {"RUB": 0, "UAH": 0, "KZT": 0, "USD": 0}
    rates = get_currency_rates()
    if rates is None:
        return {"RUB": 0, "UAH": 0, "KZT": 0, "USD": 0}
    max_amounts = {}
    for currency in ["RUB", "UAH", "KZT", "USD"]:
        rate = rates.get(f"{currency.lower()}/usd")
        if rate:
            max_amounts[currency] = float(balance) * float(rate)
        else:
            max_amounts[currency] = 0
    return max_amounts

def extract_currency_from_lot(html: str, title: str = None):
    logger.info(f"{LOGGER_PREFIX} Определение валюты из HTML и title: {title}")
    
    if title:
        title_upper = title.upper()
        if any(x in title_upper for x in ['RUB', 'РУБ', '₽']):
            logger.info(f"{LOGGER_PREFIX} Найдена валюта RUB в title")
            return "RUB"
        elif any(x in title_upper for x in ['UAH', 'ГРИВ', '₴']):
            logger.info(f"{LOGGER_PREFIX} Найдена валюта UAH в title")
            return "UAH"
        elif any(x in title_upper for x in ['KZT', 'ТЕНГЕ', '₸']):
            logger.info(f"{LOGGER_PREFIX} Найдена валюта KZT в title")
            return "KZT"
        elif any(x in title_upper for x in ['USD', 'ДОЛЛАР', '$']):
            logger.info(f"{LOGGER_PREFIX} Найдена валюта USD в title")
            return "USD"

    if not html:
        logger.warning(f"{LOGGER_PREFIX} HTML пуст, возвращаем RUB")
        return "RUB"
        
    try:
        soup = BeautifulSoup(html, 'lxml')
        
        description = soup.find('div', class_='media-user-text')
        if description:
            text = description.get_text().upper()
            logger.info(f"{LOGGER_PREFIX} Текст описания: {text}")
            
            if any(x in text for x in ['RUB', 'РУБ', '₽']):
                logger.info(f"{LOGGER_PREFIX} Найдена валюта RUB в описании")
                return "RUB"
            elif any(x in text for x in ['UAH', 'ГРИВ', '₴']):
                logger.info(f"{LOGGER_PREFIX} Найдена валюта UAH в описании")
                return "UAH"
            elif any(x in text for x in ['KZT', 'ТЕНГЕ', '₸']):
                logger.info(f"{LOGGER_PREFIX} Найдена валюта KZT в описании")
                return "KZT"
            elif any(x in text for x in ['USD', 'ДОЛЛАР', '$']):
                logger.info(f"{LOGGER_PREFIX} Найдена валюта USD в описании")
                return "USD"

        for item in soup.find_all('div', class_='param-item'):
            h5 = item.find('h5')
            if h5 and "валюта" in h5.text.lower():
                bold = item.find('div', class_='text-bold')
                if bold:
                    text = bold.text.strip().upper()
                    logger.info(f"{LOGGER_PREFIX} Текст параметра валюты: {text}")
                    
                    if any(x in text for x in ['RUB', 'РУБ', '₽']):
                        logger.info(f"{LOGGER_PREFIX} Найдена валюта RUB в параметрах")
                        return "RUB"
                    elif any(x in text for x in ['UAH', 'ГРИВ', '₴']):
                        logger.info(f"{LOGGER_PREFIX} Найдена валюта UAH в параметрах")
                        return "UAH"
                    elif any(x in text for x in ['KZT', 'ТЕНГЕ', '₸']):
                        logger.info(f"{LOGGER_PREFIX} Найдена валюта KZT в параметрах")
                        return "KZT"
                    elif any(x in text for x in ['USD', 'ДОЛЛАР', '$']):
                        logger.info(f"{LOGGER_PREFIX} Найдена валюта USD в параметрах")
                        return "USD"

        price_elem = soup.find('div', class_='price')
        if price_elem:
            price_text = price_elem.get_text().upper()
            logger.info(f"{LOGGER_PREFIX} Текст цены: {price_text}")
            
            if '₽' in price_text or 'RUB' in price_text:
                logger.info(f"{LOGGER_PREFIX} Найдена валюта RUB в цене")
                return "RUB"
            elif '₴' in price_text or 'UAH' in price_text:
                logger.info(f"{LOGGER_PREFIX} Найдена валюта UAH в цене")
                return "UAH"
            elif '₸' in price_text or 'KZT' in price_text:
                logger.info(f"{LOGGER_PREFIX} Найдена валюта KZT в цене")
                return "KZT"
            elif '$' in price_text or 'USD' in price_text:
                logger.info(f"{LOGGER_PREFIX} Найдена валюта USD в цене")
                return "USD"

        logger.warning(f"{LOGGER_PREFIX} Валюта не определена, используем RUB по умолчанию")
        return "RUB"
        
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка при определении валюты: {e}")
        return "RUB"

def update_lot_quantities():
    logger.info(f"{LOGGER_PREFIX} === НАЧАЛО update_lot_quantities ===")

    try:
        logger.info(f"{LOGGER_PREFIX} 1. Получаем максимальные суммы...")
        max_amounts = get_max_amounts()
        logger.info(f"{LOGGER_PREFIX} 2. Максимальные суммы: {max_amounts}")

        logger.info(f"{LOGGER_PREFIX} 3. Получаем лоты категории 1086...")
        lots = cardinal_instance.account.get_my_subcategory_lots(1086)
        logger.info(f"{LOGGER_PREFIX} 4. Получено лотов: {len(lots)}")

        if not lots:
            logger.warning(f"{LOGGER_PREFIX} 5. Лоты не найдены!")
            return

        updated_count = 0
        error_count = 0

        for i, lot in enumerate(lots):
            logger.info(f"{LOGGER_PREFIX} 6.{i+1} Обрабатываем лот {lot.id}")
            logger.info(f"{LOGGER_PREFIX} 7.{i+1} Данные лота: ID={lot.id}, Active={lot.active}, Title={getattr(lot, 'title', 'N/A')}")
            
            try:
                logger.info(f"{LOGGER_PREFIX} 8.{i+1} Получаем поля лота с FunPay...")
                
                lot_fields = cardinal_instance.account.get_lot_fields(lot.id)
                
                if not lot_fields:
                    logger.warning(f"{LOGGER_PREFIX} 9.{i+1} Не удалось получить поля лота {lot.id}")
                    error_count += 1
                    continue

                logger.info(f"{LOGGER_PREFIX} 10.{i+1} Поля лота получены успешно")
                logger.info(f"{LOGGER_PREFIX} 11.{i+1} Текущее количество: {getattr(lot_fields, 'amount', 'неизвестно')}")
                logger.info(f"{LOGGER_PREFIX} 12.{i+1} Активен ли лот: {getattr(lot_fields, 'active', 'неизвестно')}")

                logger.info(f"{LOGGER_PREFIX} 13.{i+1} Определяем валюту лота...")
                currency = extract_currency_from_lot(
                    lot_fields.html if hasattr(lot_fields, 'html') else getattr(lot, 'html', ''),
                    getattr(lot, 'title', '')
                )
                logger.info(f"{LOGGER_PREFIX} 14.{i+1} Определенная валюта: {currency}")

                if currency not in max_amounts:
                    logger.warning(f"{LOGGER_PREFIX} 15.{i+1} Валюта {currency} не поддерживается для лота {lot.id}")
                    error_count += 1
                    continue

                max_amount = max_amounts[currency]
                min_amount = MIN_AMOUNTS.get(currency, 1)
                logger.info(f"{LOGGER_PREFIX} 16.{i+1} Макс: {max_amount}, Мин: {min_amount}")

                if max_amount >= min_amount:
                    new_quantity = int(max_amount)
                    current_quantity = getattr(lot_fields, 'amount', 0)
                    
                    logger.info(f"{LOGGER_PREFIX} 17.{i+1} Текущее: {current_quantity}, Новое: {new_quantity}")

                    if current_quantity != new_quantity:
                        logger.info(f"{LOGGER_PREFIX} 18.{i+1} Изменяем количество...")
                        lot_fields.amount = new_quantity
                        
                        logger.info(f"{LOGGER_PREFIX} 19.{i+1} Сохраняем лот на FunPay...")
                        try:
                            cardinal_instance.account.save_lot(lot_fields)
                            logger.info(f"{LOGGER_PREFIX} 20.{i+1} Лот сохранен успешно!")
                            updated_count += 1
                            logger.info(f"{LOGGER_PREFIX} 21.{i+1} Обновлено количество лота {lot.id}: {current_quantity} -> {new_quantity} {currency}")
                        except Exception as save_error:
                            logger.error(f"{LOGGER_PREFIX} 20.{i+1} Ошибка сохранения лота: {save_error}")
                            error_count += 1
                    else:
                        logger.info(f"{LOGGER_PREFIX} 22.{i+1} Количество лота {lot.id} уже актуально: {current_quantity} {currency}")
                else:
                    current_quantity = getattr(lot_fields, 'amount', 0)
                    logger.info(f"{LOGGER_PREFIX} 23.{i+1} Недостаточно средств. Текущее количество: {current_quantity}")

                    if current_quantity != 0:
                        logger.info(f"{LOGGER_PREFIX} 24.{i+1} Устанавливаем количество в 0...")
                        lot_fields.amount = 0
                        try:
                            cardinal_instance.account.save_lot(lot_fields)
                            logger.info(f"{LOGGER_PREFIX} 25.{i+1} Лот установлен в 0")
                            updated_count += 1
                        except Exception as save_error:
                            logger.error(f"{LOGGER_PREFIX} 25.{i+1} Ошибка сохранения лота: {save_error}")
                            error_count += 1
                    else:
                        logger.info(f"{LOGGER_PREFIX} 26.{i+1} Лот {lot.id} уже установлен в 0")
                            
                time.sleep(1)
                
            except Exception as e:
                logger.error(f"{LOGGER_PREFIX} 27.{i+1} Ошибка обновления лота {lot.id}: {e}")
                import traceback
                logger.error(f"{LOGGER_PREFIX} 28.{i+1} Трассировка: {traceback.format_exc()}")
                error_count += 1

        logger.info(f"{LOGGER_PREFIX} === ОБНОВЛЕНИЕ ЗАВЕРШЕНО ===")
        logger.info(f"{LOGGER_PREFIX} Обновлено: {updated_count}, Ошибок: {error_count}")

        if (updated_count > 0 or error_count > 0) and SETTINGS["notifications_enabled"]:
            message = f"<b>🔄 Обновление лотов завершено</b>\n\n✅ Обновлено: <code>{updated_count}</code>\n❌ Ошибок: <code>{error_count}</code>"
            for chat_id in SETTINGS["notification_chats"]:
                try:
                    bot.send_message(chat_id, message, parse_mode="HTML")
                except Exception as e:
                    logger.error(f"{LOGGER_PREFIX} Ошибка отправки уведомления: {e}")

    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} КРИТИЧЕСКАЯ ОШИБКА в update_lot_quantities: {e}")
        import traceback
        logger.error(f"{LOGGER_PREFIX} Трассировка: {traceback.format_exc()}")

def deactivate_all_lots():
        
    try:
        lots = cardinal_instance.account.get_my_subcategory_lots(1086)
        deactivated_count = 0
        
        for lot in lots:
            try:
                lot_fields = cardinal_instance.account.get_lot_fields(lot.id)
                if lot_fields and getattr(lot_fields, 'active', False):
                    lot_fields.active = False
                    lot_fields.renew_fields()
                    cardinal_instance.account.save_lot(lot_fields)
                    deactivated_count += 1
                    logger.info(f"{LOGGER_PREFIX} Лот {lot.id} деактивирован")
                    time.sleep(0.7)
            except Exception as e:
                logger.error(f"{LOGGER_PREFIX} Ошибка деактивации лота {lot.id}: {e}")
                continue
                
        logger.info(f"{LOGGER_PREFIX} Деактивация лотов завершена. Деактивировано: {deactivated_count}")
        return deactivated_count
        
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка деактивации лотов: {e}")
        return 0

def activate_all_lots():
        
    try:
        lots = cardinal_instance.account.get_my_subcategory_lots(1086)
        activated_count = 0
        
        for lot in lots:
            try:
                lot_fields = cardinal_instance.account.get_lot_fields(lot.id)
                if lot_fields and not getattr(lot_fields, 'active', False):
                    lot_fields.active = True
                    lot_fields.renew_fields()
                    cardinal_instance.account.save_lot(lot_fields)
                    activated_count += 1
                    logger.info(f"{LOGGER_PREFIX} Лот {lot.id} активирован")
                    time.sleep(0.7)
            except Exception as e:
                logger.error(f"{LOGGER_PREFIX} Ошибка активации лота {lot.id}: {e}")
                continue
                
        logger.info(f"{LOGGER_PREFIX} Активация лотов завершена. Активировано: {activated_count}")
        return activated_count
        
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка активации лотов: {e}")
        return 0

def steam_command(message):
        
    if message.chat.id not in SETTINGS["notification_chats"]:
        SETTINGS["notification_chats"].append(message.chat.id)
        save_settings()
    open_settings(message)


def open_settings(message = None, call = None):
        
    chat_id = message.chat.id if message else call.message.chat.id
    msg_id = call.message.id if call else None
    
    kb = K()
    kb.row(B("⚙️ API", callback_data="steam_set_api"), B("🚫 ЧС", callback_data="steam_black_list"))
    kb.row(B(f"{'🔔' if SETTINGS['notifications_enabled'] else '🔕'} Уведомления", callback_data="steam_toggle_notifications"), 
           B(f"{'🟢' if SETTINGS['auto_refund_on_error'] else '🔴'} Авто-возврат", callback_data="steam_toggle_auto_refund"))
    kb.row(B("📜 История", callback_data="steam_order_history:1"), B("📊 Статистика", callback_data="steam_statistics"))
    
    kb.row(B("📦 Лоты", callback_data="steam_lot_manager"))
    
    lots = cardinal_instance.account.get_my_subcategory_lots(1086)
    active_lots = sum(1 for lot in lots if lot.active) if lots else 0
    total_lots = len(lots) if lots else 0
    
    balance = get_balance()
    balance_text = f"{balance:.2f}" if balance is not None else "ошибка"
    login = SETTINGS["api_login"] or "Не установлен"
    password = SETTINGS["api_password"] or "Не установлен"
    orders = load_orders()
    total_sales = len(orders)
    black_list = load_black_list()
    black_list_count = len(black_list) if black_list else 0
    currency_rates = get_currency_rates()
    
    rates_text = ""
    if currency_rates:
        rates_text = "💱 <b>Курсы:</b>\n"
        for k, v in currency_rates.items():
            if k.upper() != 'DATE':
                rates_text += f"   {k.upper()}: <code>{v}</code>\n"
    else:
        rates_text = "💱 <b>Курсы:</b> <code>ошибка</code>\n"
        
    funpay_nick = cardinal_instance.account.username if hasattr(cardinal_instance.account, 'username') and cardinal_instance.account.username else "ошибка"
    current_time = datetime.datetime.now().strftime("%H:%M:%S")
    
    active_status = "🟢 Активны" if active_lots > 0 else "🔴 Неактивны"
    
    settings_text = f"""
🚀 <b>Панель управления Steam Top Up</b>
────────────────────────
💰 <b>Баланс:</b> <code>{balance_text}$</code>
📦 <b>Лоты:</b> {active_status}
{rates_text}────────────────────────
🎮 <b>FunPay:</b> <code>{funpay_nick}</code>
📊 <b>Продажи:</b> <code>{total_sales}</code>
🔒 <b>ЧС:</b> <code>{black_list_count}</code>
⚙️ <b>Логин API:</b> <code>{login}</code>
🔑 <b>Пароль API:</b> <tg-spoiler>{password}</tg-spoiler>
🕒 <b>Обновлено:</b> <code>{current_time}</code>
────────────────────────
⚡ Tekzorr Hub · @tekzorr_fpc
    """.strip()

    if call:
        bot.edit_message_text(settings_text, chat_id, msg_id, reply_markup=kb, parse_mode="HTML")
        bot.answer_callback_query(call.id)
    else:
        bot.send_message(chat_id, settings_text, reply_markup=kb, parse_mode="HTML")

def lot_manager_menu(call):
        
    chat_id = call.message.chat.id
    message_id = call.message.id
    
    lots = cardinal_instance.account.get_my_subcategory_lots(1086)
    active_lots = sum(1 for lot in lots if lot.active) if lots else 0
    total_lots = len(lots) if lots else 0
    
    kb = K()
    
    if active_lots == total_lots and total_lots > 0:
        kb.row(B("🔴 Деактивировать все лоты", callback_data="steam_deactivate_all_lots"))
    elif active_lots == 0 and total_lots > 0:
        kb.row(B("🟢 Активировать все лоты", callback_data="steam_activate_all_lots"))
    else:
        kb.row(B("🟢 Активировать все", callback_data="steam_activate_all_lots"), 
               B("🔴 Деактивировать все", callback_data="steam_deactivate_all_lots"))
    
    auto_update_status = "🟢 ВКЛ" if SETTINGS["auto_update_quantities"] else "🔴 ВЫКЛ"
    kb.row(B(f"{auto_update_status} Авто-обновление", callback_data="steam_toggle_auto_update"))
    
    kb.row(B("🔄 Обновить количество", callback_data="steam_update_lots"))
    
    kb.row(B(f"⚖️ Порог деактивации: {SETTINGS['deactivate_balance_threshold']}$", callback_data="steam_set_deactivate_threshold"))
    
    kb.row(B("◀️ Назад", callback_data="steam_back"))
    
    text = f"""
<b>📦 Менеджер лотов</b>

<b>📊 Статистика лотов:</b>
   Всего лотов: <code>{total_lots}</code>
   Активных: <code>{active_lots}</code>
   Неактивных: <code>{total_lots - active_lots}</code>

<b>⚙️ Настройки:</b>
   Авто-обновление: <code>{'Включено' if SETTINGS['auto_update_quantities'] else 'Выключено'}</code>
   Порог деактивации: <code>{SETTINGS['deactivate_balance_threshold']}$</code>
   Деактивация при недостатке: <code>{'Включена' if SETTINGS['deactivate_lots_on_insufficient_funds'] else 'Выключена'}</code>

<b>💡 Функции:</b>
• Активация/деактивация всех лотов
• Автоматическое обновление количеств после заказов
• Ручное обновление количеств
• Деактивация лотов при низком балансе
    """.strip()
    
    bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, parse_mode="HTML")
    bot.answer_callback_query(call.id)

def toggle_auto_update(call):
        
    SETTINGS["auto_update_quantities"] = not SETTINGS["auto_update_quantities"]
    save_settings()
    bot.answer_callback_query(call.id, f"✅ Авто-обновление {'включено' if SETTINGS['auto_update_quantities'] else 'выключено'}")
    lot_manager_menu(call)

def set_deactivate_threshold(call):
        
    kb = K().add(B("❌ Отмена", callback_data="steam_cancel_input"))
    msg = bot.send_message(call.message.chat.id, f"Введите порог деактивации лотов в долларах (текущий: {SETTINGS['deactivate_balance_threshold']}$):", reply_markup=kb)
    tg.set_state(call.message.chat.id, msg.id, call.from_user.id, "steam_set_deactivate_threshold", {"call": call, "msg_id": msg.id})
    bot.answer_callback_query(call.id)

def on_set_deactivate_threshold(message):
        
    state = tg.get_state(message.chat.id, message.from_user.id)
    call, msg_id = state["data"]["call"], state["data"]["msg_id"]
    
    try:
        threshold = float(message.text.strip())
        if threshold < 0:
            raise ValueError("Порог не может быть отрицательным")
            
        SETTINGS["deactivate_balance_threshold"] = threshold
        save_settings()
        
        bot.delete_message(message.chat.id, message.id)
        bot.delete_message(message.chat.id, msg_id)
        bot.answer_callback_query(call.id, f"✅ Порог деактивации установлен: {threshold}$")
        lot_manager_menu(call)
        
    except ValueError as e:
        bot.send_message(message.chat.id, "❌ Неверный формат числа. Введите число (например: 10.5)")
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Ошибка: {str(e)}")
    
    tg.clear_state(message.chat.id, message.from_user.id)

def activate_all_lots_handler(call):
        
    bot.answer_callback_query(call.id, "🔄 Активация лотов...")
    activated_count = activate_all_lots()
    bot.answer_callback_query(call.id, f"✅ Активировано лотов: {activated_count}")
    lot_manager_menu(call)

def deactivate_all_lots_handler(call):
        
    bot.answer_callback_query(call.id, "🔄 Деактивация лотов...")
    deactivated_count = deactivate_all_lots()
    bot.answer_callback_query(call.id, f"✅ Деактивировано лотов: {deactivated_count}")
    lot_manager_menu(call)

def update_lots_handler(call):
    logger.info(f"{LOGGER_PREFIX} === НАЧАЛО ОБНОВЛЕНИЯ ЛОТОВ ===")
    bot.answer_callback_query(call.id, "🔄 Обновление лотов...")

    chat_id = call.message.chat.id
    message_id = call.message.id

    try:
        logger.info(f"{LOGGER_PREFIX} 3. Редактируем сообщение...")
        bot.edit_message_text(
            "🔄 Обновление количеств лотов...",
            chat_id,
            message_id,
            reply_markup=K().add(B("⏳ Обновление...", callback_data="no_action"))
        )
        logger.info(f"{LOGGER_PREFIX} 4. Сообщение отредактировано успешно")
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} 4. Ошибка при редактировании сообщения: {e}")

    def update_and_refresh():
        try:
            logger.info(f"{LOGGER_PREFIX} 5. Запуск update_lot_quantities в отдельном потоке...")
            update_lot_quantities()
            logger.info(f"{LOGGER_PREFIX} 6. update_lot_quantities завершена")
        except Exception as e:
            logger.error(f"{LOGGER_PREFIX} 6. Ошибка в процессе обновления лотов: {e}")

        time.sleep(2)
        try:
            logger.info(f"{LOGGER_PREFIX} 7. Возвращаемся в меню...")
            lot_manager_menu(call)
            logger.info(f"{LOGGER_PREFIX} 8. Меню успешно обновлено")
        except Exception as e:
            logger.error(f"{LOGGER_PREFIX} 8. Ошибка при возврате в меню: {e}")

    threading.Thread(target=update_and_refresh, daemon=True).start()
    logger.info(f"{LOGGER_PREFIX} 9. Поток запущен, обработчик завершает работу")

def statistics(call):
        
    chat_id = call.message.chat.id
    orders = load_orders()
    all_orders = [order for order in orders if order.get("status") == "success"]
    now = time.time()
    
    day_orders = [p for p in all_orders if p.get("timestamp", 0) >= now - 86400]
    day_count = len(day_orders)
    day_revenue = sum(float(p.get("sum", 0)) for p in day_orders)
    
    week_orders = [p for p in all_orders if p.get("timestamp", 0) >= now - 604800]
    week_count = len(week_orders)
    week_revenue = sum(float(p.get("sum", 0)) for p in week_orders)
    
    month_orders = [p for p in all_orders if p.get("timestamp", 0) >= now - 2592000]
    month_count = len(month_orders)
    month_revenue = sum(float(p.get("sum", 0)) for p in month_orders)

    stats_text = f"""
<b>📊 Статистика продаж</b>

<b>📈 За день:</b>
   Продажи: <code>{day_count} шт.</code>
   Выручка: <code>{day_revenue:.2f} ₽</code>

<b>📈 За неделю:</b>
   Продажи: <code>{week_count} шт.</code>
   Выручка: <code>{week_revenue:.2f} ₽</code>

<b>📈 За месяц:</b>
   Продажи: <code>{month_count} шт.</code>
   Выручка: <code>{month_revenue:.2f} ₽</code>
    """.strip()
    
    bot.edit_message_text(stats_text, chat_id, call.message.id, 
                         reply_markup=K().add(B("◀️ Назад", callback_data="steam_back")), 
                         parse_mode="HTML")
    bot.answer_callback_query(call.id)

def toggle_lots(call):
        
    action = call.data.split('_')[-1]
    try:
        lots = cardinal_instance.account.get_my_subcategory_lots(1086)
        updated = False
        for lot in lots:
            if action == 'deactivate' and lot.active or action == 'activate' and not lot.active:
                lot_fields = cardinal_instance.account.get_lot_fields(lot.id)
                lot_fields.active = action == 'activate'
                lot_fields.renew_fields()
                cardinal_instance.account.save_lot(lot_fields)
                updated = True
                logger.info(f"{LOGGER_PREFIX} Лот {lot.id} успешно {'деактивирован' if action == 'deactivate' else 'активирован'}")
                time.sleep(0.7)
        bot.answer_callback_query(call.id, f"{'✅ Лоты деактивированы' if action == 'deactivate' else '✅ Лоты активированы'}" if updated else f"ℹ️ Лоты уже {'деактивированы' if action == 'deactivate' else 'активны'}")
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка при {'деактивации' if action == 'deactivate' else 'активации'} лотов: {e}")
        bot.answer_callback_query(call.id, f"❌ Ошибка")
    open_settings(call=call)

def refresh_info(call):
        
    balance = get_balance()
    bot.answer_callback_query(call.id, "✅ Обновлено" if balance is not None else "❌ Ошибка")
    open_settings(call=call)

def black_list_menu(call):
        
    black_list = load_black_list()
    
    if not black_list:
        text = "🚫 Черный список пуст\n\nℹ️ Для управления используйте команды:\n• /ban - добавить в ЧС\n• /unban - удалить из ЧС"
        kb = K().add(B("◀️ Назад", callback_data="steam_back"))
    else:
        users_text = "\n".join([f"<code>{username}</code>" for username in black_list])
        text = f"🚫 Черный список покупателей\n\n{users_text}\n\nℹ️ Для управления используйте команды:\n• /ban - добавить в ЧС\n• /unban - удалить из ЧС"
        kb = K().add(B("🔄 Обновить", callback_data="steam_black_list")).add(B("◀️ Назад", callback_data="steam_back"))
    
    bot.edit_message_text(text, call.message.chat.id, call.message.id, reply_markup=kb, parse_mode="HTML")
    bot.answer_callback_query(call.id)

def toggle_option(call, key, subkey = None):
        
    if subkey:
        SETTINGS[key][subkey] = not SETTINGS[key][subkey]
    else:
        SETTINGS[key] = not SETTINGS[key]
    save_settings()
    open_settings(call=call)

def send_notification(cardinal, order_id, status, details, parse_mode = None):
        
    if not SETTINGS["notifications_enabled"]: return
    
    if status == "balance":
        message = details["message"]
    else:
        order = cardinal.account.get_order(order_id) if order_id else None
        buyer_username = order.buyer_username if order else "Неизвестно"
        buyer_id = order.buyer_id if order else None
        quantity = details.get("quantity", 0)
        currency = details.get("currency", "RUB")
        steam_login = details.get("steam_login", "Не указан")
        timestamp = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(details.get("timestamp", time.time())))
        amount_usd = details.get("amount_usd", 0)
        rate = details.get("rate", 0)
        
        status_text = {
            "success": "успешном пополнении", 
            "error": "ошибке", 
            "refund": "возврате"
        }.get(status, status)
        
        message = f"""
<b>💜 Уведомление о {status_text}</b>

<b>🎮 FunPay:</b>
   ID: <code>#{order_id}</code>
   Покупатель: <code>{buyer_username}</code>
   Сумма: <code>{order.sum if order else 'Неизвестно'} ₽</code>

<b>💳 Steam:</b>
   Логин: <code>{steam_login}</code>
   Сумма: <code>{format_amount(quantity, currency)}</code>
   Валюта: <code>{currency}</code>
        """.strip()
        
        if status == "success":
            message += f"""
   В USD: <code>{amount_usd:.2f}$</code>
   Курс: <code>{rate}</code>
   Баланс: <code>{get_balance():.2f}$</code>
            """.strip()
        
        if "message" in details:
            message += f"\n   Инфо: <code>{details['message']}</code>"
        
        message += f"\n\n🕒 <b>Дата:</b> <code>{timestamp}</code>"

    kb = K(row_width=2).add(
        B("🎮 FunPay", url=f"https://funpay.com/orders/{order_id}/"), 
        B("👤 Покупатель", url=f"https://funpay.com/users/{buyer_id if order else 'Неизвестно'}/")
    )
    
    for chat_id in SETTINGS["notification_chats"]:
        try:
            bot.send_message(chat_id, message, parse_mode="HTML", reply_markup=kb if kb.keyboard else None)
        except Exception as e:
            logger.error(f"{LOGGER_PREFIX} Ошибка уведомления в чат {chat_id}: {e}")

def cancel_input(call):
    state = tg.get_state(call.message.chat.id, call.from_user.id)
    tg.clear_state(call.message.chat.id, call.from_user.id)
    try:
        bot.delete_message(call.message.chat.id, call.message.id)
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка при удалении сообщения: {e}")
    
    try:
        open_settings(call=call)
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка при открытии настроек: {e}")
        try:
            bot.send_message(call.message.chat.id, "Настройки плагина Steam:", 
                            reply_markup=K().add(B("Повторить", callback_data="steam_back")))
        except Exception as e2:
            logger.error(f"{LOGGER_PREFIX} Ошибка при отправке нового сообщения: {e2}")
    
    bot.answer_callback_query(call.id)

def set_api(call):
        
    kb = K().row(
        B("🔑 Логин", callback_data="steam_set_api_login"), 
        B("🔒 Пароль", callback_data="steam_set_api_password")
    )
    kb.add(B("◀️ Назад", callback_data="steam_back"))
    bot.edit_message_text("⚙️ Настройка API", call.message.chat.id, call.message.id, reply_markup=kb)
    bot.answer_callback_query(call.id)

def set_api_field(call, field):
        
    kb = K().add(B("❌ Отмена", callback_data="steam_cancel_input"))
    msg = bot.send_message(call.message.chat.id, f"Введите {field} API:", reply_markup=kb)
    tg.set_state(call.message.chat.id, msg.id, call.from_user.id, f"steam_set_api_{field}", {"call": call, "msg_id": msg.id})
    bot.answer_callback_query(call.id)

def on_api_field(message, field):
        
    state = tg.get_state(message.chat.id, message.from_user.id)
    call, msg_id = state["data"]["call"], state["data"]["msg_id"]
    SETTINGS[f"api_{field}"] = message.text.strip()
    save_settings()
    bot.delete_message(message.chat.id, message.id)
    bot.delete_message(message.chat.id, msg_id)
    bot.answer_callback_query(call.id, f"✅ {field} обновлен")
    open_settings(call=call)
    tg.clear_state(message.chat.id, message.from_user.id)

def handle_new_message(cardinal, event):
        
    message = event.message
    state_key = (message.chat_id, message.author_id)
    state = FUNPAY_STATES.get(state_key)

    if message.author_id == 0 and "оплатил заказ" in message.text.lower():
        match = re.search(r'заказ #(\w+)', message.text)
        if match:
            order_id = match.group(1)
            buyer_id = cardinal.account.get_order(order_id).buyer_id
            USER_ORDER_QUEUES.setdefault(buyer_id, Queue()).put({"order_id": order_id, "chat_id": message.chat_id})
            threading.Thread(target=process_user_orders, args=(cardinal, buyer_id), daemon=True).start()
            return

    if state and state.get("data", {}).get("order_id"):
        order_id = state["data"]["order_id"]
        try:
            order = cardinal.account.get_order(order_id)
            if order.status in [OrderStatuses.CLOSED, OrderStatuses.REFUNDED]:
                FUNPAY_STATES.pop(state_key, None)
                return
        except Exception as e:
            logger.error(f"{LOGGER_PREFIX} Ошибка проверки статуса заказа #{order_id}: {e}")
            FUNPAY_STATES.pop(state_key, None)
            return

    if state and state["state"] == "waiting_for_steam_login":
        steam_login = message.text.strip()
        order_id = state["data"]["order_id"]
        order = cardinal.account.get_order(order_id)
        if order.status in [OrderStatuses.CLOSED, OrderStatuses.REFUNDED]:
            FUNPAY_STATES.pop(state_key, None)
            return
        if re.match(r'^[a-zA-Z0-9]+$', steam_login):
            currency = extract_currency(order.html) or "RUB"
            quantity = extract_quantity(order.html) or 1
            amount_text = format_amount(quantity, currency)
            
            response_text = f"🎮 Подтверждение заказа\n\n💜 Благодарим за покупку!\n\n📋 Проверьте данные:\n└ 🔹 Логин Steam: {steam_login}\n└ 🔹 Сумма пополнения: {amount_text}\n\n✅ Если все верно - отправьте «+»\n🔄 Исправить логин - отправьте новый логин"
            
            cardinal.send_message(message.chat_id, response_text)
            FUNPAY_STATES[state_key] = {
                "state": "confirming_login", 
                "data": {
                    "steam_login": steam_login, 
                    "order_id": order_id, 
                    "currency": currency, 
                    "quantity": quantity
                }
            }
        return

    if state and state["state"] == "confirming_login":
        order_id = state["data"]["order_id"]
        order = cardinal.account.get_order(order_id)
        if order.status in [OrderStatuses.CLOSED, OrderStatuses.REFUNDED]:
            FUNPAY_STATES.pop(state_key, None)
            return
            
        if message.text.strip() == "+" or message.text.strip() == "«+»":
            queue_size = USER_ORDER_QUEUES.get(message.author_id, Queue()).qsize() + 1
            
            currency = state["data"]["currency"]
            
            response_text = f"⏳ Заказ в обработке\n\n💜 Ваш заказ поставлен в очередь на пополнение\n\n📋 Информация:\n└ 🔹 Логин Steam: {state['data']['steam_login']}\n└ 🔹 Сумма: {format_amount(state['data']['quantity'], currency)}\n└ 🔹 Позиция в очереди: {queue_size}\n\n⏰ Примерное время ожидания: 2-5 минут\n\n🔄 Обновляется автоматически"
            
            cardinal.send_message(message.chat_id, response_text)
            perform_top_up(cardinal, state["data"]["order_id"], state["data"]["steam_login"], 
                          state["data"]["currency"], state["data"]["quantity"], 
                          message.chat_id, message.author_id)
        elif re.match(r'^[a-zA-Z0-9]+$', message.text.strip()):
            new_steam_login = message.text.strip()
            currency = extract_currency(order.html) or "RUB"
            quantity = extract_quantity(order.html) or 1
            amount_text = format_amount(quantity, currency)
            
            response_text = f"🎮 Подтверждение заказа\n\n💜 Благодарим за покупку!\n\n📋 Проверьте данные:\n└ 🔹 Логин Steam: {new_steam_login}\n└ 🔹 Сумма пополнения: {amount_text}\n\n✅ Если все верно - отправьте «+»\n🔄 Исправить логин - отправьте новый логин"
            
            cardinal.send_message(message.chat.id, response_text)
            FUNPAY_STATES[state_key] = {
                "state": "confirming_login", 
                "data": {
                    "steam_login": new_steam_login, 
                    "order_id": order_id, 
                    "currency": currency, 
                    "quantity": quantity
                }
            }
        return

    if "оплатил" in message.text.lower() and "заказ" in message.text.lower() or "#" in message.text:
        process_new_order(cardinal, message)

def refund_and_cleanup(cardinal, order_id, chat_id, author_id, steam_login = "Не указан"):
        
    try:
        order = cardinal.account.get_order(order_id)
        if order.status != OrderStatuses.REFUNDED:
            cardinal.account.refund(order_id)
            cardinal.send_message(chat_id, "💔 Возврат средств\n\n⚠️ Пополнение не удалось\n\n📋 Причина:\n└ 🔹 Техническая ошибка\n\n💳 Деньги возвращены на ваш баланс\n\n🔄 Для повторной попытки - создайте новый заказ")
            if SETTINGS["notification_types"]["refund"]:
                send_notification(cardinal, order_id, "refund", {
                    "steam_login": steam_login, 
                    "quantity": extract_quantity(order.html) or 1, 
                    "currency": extract_currency(order.html) or "RUB", 
                    "timestamp": time.time()
                })
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка возврата: {e}")
        if SETTINGS["notification_types"]["error"]:
            send_notification(cardinal, order_id, "error", {
                "steam_login": steam_login, 
                "quantity": extract_quantity(order.html) or 1, 
                "currency": extract_currency(order.html) or "RUB", 
                "timestamp": time.time(), 
                "message": f"Ошибка при возврате: {e}"
            })
    finally:
        FUNPAY_STATES.pop((chat_id, author_id), None)

def process_order(cardinal, order_id, chat_id, buyer_id):
        
    time.sleep(3)
    try:
        order = cardinal.account.get_order(order_id)
        if order.status in [OrderStatuses.CLOSED, OrderStatuses.REFUNDED]:
            FUNPAY_STATES.pop((chat_id, buyer_id), None)
            return
        if order.subcategory.id != 1086:
            return
            
        if is_user_blacklisted(order.buyer_username):
            cardinal.account.refund(order_id)
            cardinal.send_message(chat_id, "❌ Ваш аккаунт в ЧС. Средства возвращены.")
            if SETTINGS["notification_types"]["refund"]:
                send_notification(cardinal, order_id, "refund", {
                    "steam_login": "Не указан", 
                    "quantity": extract_quantity(order.html) or 1, 
                    "currency": extract_currency(order.html) or "RUB", 
                    "timestamp": time.time(),
                    "message": "Покупатель в ЧС"
                })
            FUNPAY_STATES.pop((chat_id, buyer_id), None)
            return
            
        quantity, currency = extract_quantity(order.html) or 1, extract_currency(order.html) or "RUB"
        min_amount = MIN_AMOUNTS.get(currency, 0)
        max_amounts = get_max_amounts()
        max_amount = max_amounts.get(currency, 0)
        
        if not (min_amount <= float(quantity) <= max_amount):
            cardinal.account.refund(order_id)
            cardinal.send_message(chat_id, f"❌ Сумма {format_amount(quantity, currency)} вне лимитов ({min_amount} - {max_amount}). Средства возвращены.")
            if SETTINGS["notification_types"]["refund"]:
                send_notification(cardinal, order_id, "refund", {
                    "steam_login": "Не указан", 
                    "quantity": quantity, 
                    "currency": currency, 
                    "timestamp": time.time()
                })
            FUNPAY_STATES.pop((chat_id, buyer_id), None)
            return
            
        steam_login = extract_steam_login(order.html)
        if steam_login:
            if order.status in [OrderStatuses.CLOSED, OrderStatuses.REFUNDED]:
                FUNPAY_STATES.pop((chat_id, buyer_id), None)
                return
                
            amount_text = format_amount(quantity, currency)
            response_text = f"🎮 Подтверждение заказа\n\n💜 Благодарим за покупку!\n\n📋 Проверьте данные:\n└ 🔹 Логин Steam: {steam_login}\n└ 🔹 Сумма пополнения: {amount_text}\n\n✅ Если все верно - отправьте «+»\n🔄 Исправить логин - отправьте новый логин"
            
            cardinal.send_message(chat_id, response_text)
            FUNPAY_STATES[(chat_id, buyer_id)] = {
                "state": "confirming_login", 
                "data": {
                    "steam_login": steam_login, 
                    "order_id": order_id, 
                    "currency": currency, 
                    "quantity": float(quantity)
                }
            }
    except Exception as e:
        logger.error(f"{LOGGER_PREFIX} Ошибка обработки заказа #{order_id}: {e}")
        FUNPAY_STATES.pop((chat_id, buyer_id), None)

def extract_field(html, field):
    soup = BeautifulSoup(html, 'lxml')
    for item in soup.find_all('div', class_='param-item'):
        h5 = item.find('h5')
        if h5 and field in h5.text:
            bold = item.find('div', class_='text-bold')
            if bold:
                text = bold.text.strip()
                if field == "Количество":
                    return float(re.sub(r'[^\d.]', '', text)) if re.sub(r'[^\d.]', '', text) else None
                return text
    return None

extract_steam_login = lambda html: extract_field(html, "Логин Steam")

def extract_currency(html):
    raw = extract_field(html, "Тип валюты")
    if not raw:
        return None
    currency = ''.join(filter(str.isalpha, raw)).upper()
    return currency if currency in ["RUB", "UAH", "KZT", "USD"] else None

extract_quantity = lambda html: extract_field(html, "Количество")

def get_token():
        
    if time.time() < TOKEN_DATA["expiry"]:
        return TOKEN_DATA["token"]
    payload = {"email": SETTINGS["api_login"], "password": SETTINGS["api_password"]}
    response = requests.post("https://api.ns.gifts/api/v1/get_token", json=payload)
    if response.status_code == 200:
        data = response.json()
        TOKEN_DATA["token"] = data.get("token") or data.get("access_token") or data["data"]["token"]
        TOKEN_DATA["expiry"] = data.get("valid_thru", time.time() + 7200)
        return TOKEN_DATA["token"]
    raise Exception(f"Не удалось получить токен: {response.status_code}")

def get_steam_amount(amount, currency = "RUB"):
        
    token = get_token()
    response = requests.post("https://api.ns.gifts/api/v1/steam/get_amount", 
                           json={"amount": round(amount, 2), "currency": currency}, 
                           headers={"Authorization": f"Bearer {token}"})
    if response.status_code == 200:
        return float(response.json().get("usd_price", 0))
    logger.error(f"{LOGGER_PREFIX} Ошибка при получении курса: {response.status_code} - {response.text}")
    raise Exception(f"Ошибка API NSGifts: {response.status_code}")

def create_order(service_id, quantity, data):
        
    token = get_token()
    custom_id = str(uuid.uuid4())
    response = requests.post("https://api.ns.gifts/api/v1/create_order", 
                           json={"service_id": service_id, "quantity": quantity, "custom_id": custom_id, "data": data}, 
                           headers={"Authorization": f"Bearer {token}"})
    if response.status_code == 200:
        return response.json().get("custom_id")
    error_text = response.text
    if response.status_code == 400 and "There is no such login" in error_text:
        raise Exception("InvalidLogin")
    raise Exception(f"Не удалось создать заказ: {response.status_code} - {error_text}")

def pay_order(custom_id):
        
    token = get_token()
    response = requests.post("https://api.ns.gifts/api/v1/pay_order", 
                           json={"custom_id": custom_id}, 
                           headers={"Authorization": f"Bearer {token}"})
    if response.status_code == 200:
        return True
    error_message = response.json().get("detail", "Неизвестная ошибка")
    if "Недостаточно средств" in error_message:
        raise Exception("InsufficientFunds")
    raise Exception(f"Не удалось оплатить: {response.status_code} - {error_message}")

def perform_top_up(cardinal, order_id, steam_login, currency, quantity, chat_id, author_id):
        
    state_key = (chat_id, author_id)
        
    try:
        order = cardinal.account.get_order(order_id)
        buyer_username = order.buyer_username
        
        if is_user_blacklisted(buyer_username):
            cardinal.send_message(chat_id, "❌ Ваш аккаунт в ЧС. Ожидайте продавца.")
            send_notification(cardinal, order_id, "error", {
                "message": f"Покупатель в ЧС",
                "steam_login": steam_login,
                "buyer_username": buyer_username
            })
            FUNPAY_STATES.pop(state_key, None)
            return
            
        if order.status in [OrderStatuses.CLOSED, OrderStatuses.REFUNDED]:
            FUNPAY_STATES.pop(state_key, None)
            return
            
        rates = get_currency_rates()
        rate = rates.get(f"{currency.lower()}/usd", 0)
        
        if currency == "USD":
            amount_usd = float(quantity)
        else:
            amount_usd = round(float(quantity) / float(rate), 2) if rate != 0 else 0.22
        
        custom_id = create_order(1, f"{amount_usd:.2f}", steam_login)
        pay_order(custom_id)
        
        current_time = time.strftime('%H:%M:%S | %Y-%m-%d')
        amount_text = format_amount(quantity, currency)
        
        success_text = f"🎉 Пополнение успешно!\n\n💜 Средства отправлены на аккаунт\n\n📊 Детали операции:\n└ 🔹 Логин Steam: {steam_login}\n└ 🔹 Сумма: {amount_text}\n└ 🔹 Время: {current_time}\n\n✅ Подтвердите получение:\nhttps://funpay.com/chat/?node={order_id}"
        
        cardinal.send_message(chat_id, success_text)
        
        if SETTINGS["notification_types"]["success"]:
            send_notification(cardinal, order_id, "success", {
                "steam_login": steam_login, 
                "quantity": float(quantity), 
                "currency": currency, 
                "timestamp": time.time(), 
                "amount_usd": amount_usd, 
                "rate": rate
            })
            
        order_info = {
            "order_id": order_id,
            "buyer_username": order.buyer_username,
            "buyer_id": order.buyer_id,
            "sum": order.sum,
            "currency": currency,
            "quantity": float(quantity),
            "steam_login": steam_login,
            "status": "success",
            "timestamp": time.time(),
            "amount_usd": amount_usd,
            "rate": rate
        }
        
        orders = load_orders()
        orders.append(order_info)
        save_orders(orders)
        FUNPAY_STATES.pop(state_key, None)
        
        if SETTINGS["auto_update_quantities"]:
            threading.Thread(target=update_lot_quantities, daemon=True).start()
        
    except Exception as e:
        error_msg = str(e)
        if error_msg == "InvalidLogin":
            cardinal.send_message(chat_id, "❌ Логин не существует. Введите правильный логин.")
            FUNPAY_STATES[state_key] = {"state": "waiting_for_steam_login", "data": {"order_id": order_id}}
        else:
            cardinal.send_message(chat_id, "❌ Ошибка при выполнении заказа")
            if SETTINGS["notification_types"]["error"]:
                send_notification(cardinal, order_id, "error", {
                    "steam_login": steam_login, 
                    "quantity": float(quantity), 
                    "currency": currency, 
                    "timestamp": time.time(), 
                    "message": f"Ошибка: {error_msg}"
                })
            if error_msg == "InsufficientFunds":
                deactivate_all_lots()
            if SETTINGS["auto_refund_on_error"]:
                refund_and_cleanup(cardinal, order_id, chat_id, author_id, steam_login)

def check_order_confirmation(cardinal, order_id, chat_id, author_id):
        
    time.sleep(2 * 60)
    order = cardinal.account.get_order(order_id)
    if order.status not in [OrderStatuses.CLOSED, OrderStatuses.REFUNDED]:
        reminder_text = f"⏰ Напоминание\n\n💜 Не забудьте подтвердить получение товара!\n\n📋 Детали заказа:\n└ 🔹 Логин Steam: {extract_steam_login(order.html) or 'Неизвестно'}\n└ 🔹 Сумма: {format_amount(extract_quantity(order.html) or 1, extract_currency(order.html) or 'RUB')}\n\n✅ Подтвердите получение:\nhttps://funpay.com/chat/?node={order_id}"
        cardinal.send_message(chat_id, reminder_text)

def order_history(call):
        
    chat_id, page = call.message.chat.id, int(call.data.split(":")[1]) if len(call.data.split(":")) > 1 else 1
    orders = sorted(load_orders(), key=lambda x: x.get("timestamp", 0), reverse=True)
    
    if not orders:
        bot.edit_message_text("📜 История заказов пуста", chat_id, call.message.id, 
                             reply_markup=K().add(B("◀️ Назад", callback_data="steam_back")), 
                             parse_mode="HTML")
        bot.answer_callback_query(call.id)
        return
        
    items_per_page, total_items = 10, len(orders)
    total_pages = (total_items + items_per_page - 1) // items_per_page
    page = max(1, min(page, total_pages))
    start_idx = (page - 1) * items_per_page
    page_orders = orders[start_idx:start_idx + items_per_page]
    
    markup = K(row_width=1)
    for order in page_orders:
        btn_text = f"💜 #{order.get('order_id')} | {order.get('buyer_username')} | {order.get('sum')}₽"
        markup.add(B(btn_text, callback_data=f"steam_order_details:{order.get('order_id')}:{start_idx}"))
        
    if total_pages > 1:
        buttons = []
        if page > 1:
            buttons.append(B("⏪", callback_data=f"steam_order_history:1"))
            buttons.append(B("◀️", callback_data=f"steam_order_history:{page-1}"))
        buttons.append(B(f"{page}/{total_pages}", callback_data="no_action"))
        if page < total_pages:
            buttons.append(B("▶️", callback_data=f"steam_order_history:{page+1}"))
            buttons.append(B("⏩", callback_data=f"steam_order_history:{total_pages}"))
        markup.row(*buttons)
        
    markup.add(B("◀️ Назад", callback_data="steam_back"))
    
    bot.edit_message_text(f"📜 История заказов\n\nВсего: <code>{total_items}</code>", 
                         chat_id, call.message.id, reply_markup=markup, parse_mode="HTML")
    bot.answer_callback_query(call.id)

def order_details(call):
        
    order_id, start_idx = call.data.split(":")[1], int(call.data.split(":")[2])
    chat_id = call.message.chat.id
    order = next((order for order in load_orders() if order.get("order_id") == order_id), None)
    
    if not order:
        bot.edit_message_text(f"❌ Заказ #{order_id} не найден", chat_id, call.message.id, 
                             reply_markup=K().add(B("◀️ Назад", callback_data="steam_order_history:1")), 
                             parse_mode="HTML")
        bot.answer_callback_query(call.id)
        return
        
    details_text = f"""
<b>💜 Детали заказа #{order_id}</b>

<b>🎮 FunPay:</b>
   Статус: <code>Успешно</code>
   Покупатель: <code>{order.get('buyer_username', 'Неизвестно')}</code>
   Сумма: <code>{order.get('sum', 'Неизвестно')}₽</code>

<b>💳 Steam:</b>
   Логин: <code>{order.get('steam_login', 'Неизвестно')}</code>
   Сумма: <code>{format_amount(order.get('quantity', 0), order.get('currency', 'RUB'))}</code>

<b>🕒 Дата:</b> <code>{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(order.get('timestamp', 0)))}</code>
    """.strip()
    
    page = (start_idx // 10) + 1
    markup = K(row_width=2).add(
        B("🎮 FunPay", url=f"https://funpay.com/orders/{order_id}/"), 
        B("👤 Покупатель", url=f"https://funpay.com/users/{order.get('buyer_id')}/")
    )
    markup.add(B("◀️ Назад", callback_data=f"steam_order_history:{page}"))
    
    bot.edit_message_text(details_text, chat_id, call.message.id, reply_markup=markup, parse_mode="HTML")
    bot.answer_callback_query(call.id)

def process_new_order(cardinal, message):
        
    match = re.search(r'заказ #(\w+)', message.text)
    if match:
        order_id = match.group(1)
        buyer_id = cardinal.account.get_order(order_id).buyer_id
        USER_ORDER_QUEUES.setdefault(buyer_id, Queue()).put({"order_id": order_id, "chat_id": message.chat_id})
        threading.Thread(target=process_user_orders, args=(cardinal, buyer_id), daemon=True).start()

def process_user_orders(cardinal, buyer_id):
        
    if buyer_id not in USER_ORDER_QUEUES: return
    queue = USER_ORDER_QUEUES[buyer_id]
    while not queue.empty():
        order_data = queue.get()
        process_order(cardinal, order_data["order_id"], order_data["chat_id"], buyer_id)
        queue.task_done()
    del USER_ORDER_QUEUES[buyer_id]

def init(cardinal):
    global tg, bot, cardinal_instance, previous_balance
    tg, bot, cardinal_instance = cardinal.telegram, cardinal.telegram.bot, cardinal
    load_settings()


    cardinal.add_telegram_commands(
        UUID,
        [
            ("steam", "Управление автопополнением Steam", True),
        ]
    )

    threading.Thread(target=check_balance_periodically, args=(cardinal,), daemon=True).start()
    
    @bot.message_handler(commands=['steam'])
    def handle_steam_command(message):
        steam_command(message)
    
    handlers = [
        (lambda c: open_settings(call=c), lambda c: c.data == "steam_back"),
        (lambda c: set_api(c), lambda c: c.data == "steam_set_api"),
        (lambda c: set_api_field(c, "login"), lambda c: c.data == "steam_set_api_login"),
        (lambda c: set_api_field(c, "password"), lambda c: c.data == "steam_set_api_password"),
        (lambda c: toggle_lots(c), lambda c: c.data.startswith("steam_toggle_lots_")),
        (lambda c: black_list_menu(c), lambda c: c.data == "steam_black_list"),
        (lambda c: toggle_option(c, "auto_refund_on_error"), lambda c: c.data == "steam_toggle_auto_refund"),
        (lambda c: toggle_option(c, "notifications_enabled"), lambda c: c.data == "steam_toggle_notifications"),
        (lambda c: refresh_info(c), lambda c: c.data == "steam_refresh_info"),
        (lambda c: order_history(c), lambda c: c.data.startswith("steam_order_history:")),
        (lambda c: order_details(c), lambda c: c.data.startswith("steam_order_details:")),
        (lambda c: statistics(c), lambda c: c.data == "steam_statistics"),
        (lambda c: cancel_input(c), lambda c: c.data == "steam_cancel_input"),
        (lambda c: lot_manager_menu(c), lambda c: c.data == "steam_lot_manager"),
        (lambda c: toggle_auto_update(c), lambda c: c.data == "steam_toggle_auto_update"),
        (lambda c: set_deactivate_threshold(c), lambda c: c.data == "steam_set_deactivate_threshold"),
        (lambda c: activate_all_lots_handler(c), lambda c: c.data == "steam_activate_all_lots"),
        (lambda c: deactivate_all_lots_handler(c), lambda c: c.data == "steam_deactivate_all_lots"),
        (lambda c: update_lots_handler(c), lambda c: c.data == "steam_update_lots"),
        (lambda c: bot.answer_callback_query(c.id, "⏳ Обновление..."), lambda c: c.data == "no_action"),
    ]

    msg_handlers = [
        (lambda m: on_api_field(m, "login"), lambda m: tg.check_state(m.chat.id, m.from_user.id, "steam_set_api_login")),
        (lambda m: on_api_field(m, "password"), lambda m: tg.check_state(m.chat.id, m.from_user.id, "steam_set_api_password")),
        (on_set_deactivate_threshold, lambda m: tg.check_state(m.chat.id, m.from_user.id, "steam_set_deactivate_threshold")),
    ]
    
    for handler, condition in handlers:
        tg.cbq_handler(handler, condition)
        
    for handler, condition in msg_handlers:
        tg.msg_handler(handler, func=condition)

    handle_new_message.plugin_uuid = UUID
    if handle_new_message not in cardinal.new_message_handlers:
        cardinal.new_message_handlers.append(handle_new_message)


# === [Tekzorr Hub Upgrade] Login Validator, Price Calculator & Healthcheck ===
def _tekzorr_validate_steam_login(raw: str):
    import re as _tz_re
    s = (raw or "").strip()
    if not s or "steamcommunity.com" in s.lower() or "http" in s.lower() or "@" in s:
        return False, "Нужен именно ЛОГИН аккаунта Steam (для входа), а не ссылка на профиль или почта."
    if not _tz_re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", s):
        return False, "Логин Steam может содержать только латинские буквы, цифры и символы _ . -"
    return True, s

def _tekzorr_steam_init(cardinal):
    import logging as _tz_log
    _tz_log.getLogger("FPC.TekzorrSteamTopUp").info(
        "[Tekzorr Hub] Tekzorr Steam Top-Up v4.0.0 активен · @tekzorr_fpc"
    )
    tg = getattr(cardinal, "telegram", None)
    if not tg or not getattr(tg, "bot", None):
        return
    bot = tg.bot

    def _is_admin(m):
        try:
            return m.chat.id in getattr(tg, "authorized_users", {})
        except Exception:
            return True

    @bot.message_handler(commands=["steam_calc"])
    def _cmd_steam_calc(m):
        if not _is_admin(m):
            return
        parts = (m.text or "").split()
        if len(parts) < 2:
            bot.reply_to(m, "Использование: <code>/steam_calc 500 [маржа%]</code>", parse_mode="HTML")
            return
        try:
            amount = float(parts[1])
            margin = float(parts[2]) if len(parts) >= 3 else 10.0
            gateway_fee = 1.05
            fp_fee = 1.035
            cost = amount * gateway_fee
            sell = cost * (1.0 + margin / 100.0) * fp_fee
            bot.reply_to(
                m,
                f"🎮 <b>Калькулятор пополнения Steam ({amount:.0f} ₽)</b>\n"
                f"• Оценка себестоимости (+5% шлюз): ~<b>{cost:.2f} ₽</b>\n"
                f"• Рекомендуемая цена (+{margin:.1f}% + комиссия FP): <b>{sell:.2f} ₽</b>\n"
                f"<i>Tekzorr Hub · @tekzorr_fpc</i>",
                parse_mode="HTML",
            )
        except Exception as e:
            bot.reply_to(m, f"❌ Ошибка: {e}")

    @bot.message_handler(commands=["steam_check_login"])
    def _cmd_check_login(m):
        if not _is_admin(m):
            return
        parts = (m.text or "").split(maxsplit=1)
        if len(parts) < 2:
            bot.reply_to(m, "Использование: <code>/steam_check_login my_login</code>", parse_mode="HTML")
            return
        ok, info = _tekzorr_validate_steam_login(parts[1])
        bot.reply_to(m, f"{'✅ Валидный логин: ' + info if ok else '❌ ' + info}")

BIND_TO_PRE_INIT = [init, _tekzorr_steam_init]
BIND_TO_DELETE = None