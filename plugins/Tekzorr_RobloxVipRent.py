import threading
import logging
import json
import os
import time
import uuid
import sqlite3
import re
from typing import Dict, List, Optional
import requests
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from FunPayAPI.updater.events import NewMessageEvent, NewOrderEvent
from FunPayAPI.types import MessageTypes, Review

# ========= AUTO-INSTALL =========
try:
    import requests
    from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
    from FunPayAPI.updater.events import NewMessageEvent, NewOrderEvent, MessageEditedEvent
except ImportError as e:
    print(f"Missing dependency: {e}. Installing...")
    import subprocess, sys
    subprocess.check_call([sys.executable, "-m", "pip", "install", "requests", "pyTelegramBotAPI"])
    import requests
    from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
    from FunPayAPI.updater.events import NewMessageEvent, NewOrderEvent

# ========= CONFIG =========
CONFIG_FILE = os.path.join(os.path.dirname(__file__), "roblox_server_config.json")
DB_FILE = os.path.join(os.path.dirname(__file__), "roblox_orders.db")

def load_config() -> dict:
    default = {
        "accounts": [{"cookie": "ROBLOX_COOKIE_1", "proxy": None}],
        "server_ids": ["2596767868"],
        "game_id": "109983668079237",
        "funpay_user_id": 123456,
        "auto_refund": True,
        "post_payment_message": "🎮 Спасибо за покупку!\n\n✅ Ваша ссылка на сервер:\n🔗 {link}\n\n⏰ Время аренды: {hours} час(а/ов)\n📋 Заказ: #{order_id}\n\n💡 Сервер будет активен до окончания времени аренды\n\n⏰ !время - узнать оставшееся время\n🔗 !ссылка - обновить ссылку\n📋 !команды - показать все команды\n\n🎯 Приятной игры!",
        "post_expiration_message": "⏳Время аренды прошло, пожалуйста подтвердите заказ\n🔗https://funpay.com/orders/{order_id}/",
        "review_bonus_enabled": True,
        "review_bonus_hours": 1,
        "review_bonus_message": "⭐ Спасибо за отзыв!\n\n🎁 Бонус: +{bonus_hours} час(а/ов) к вашей аренде!\n📋 Заказ: #{order_id}\n\n⏰ Команда !время - проверить оставшееся время",
        "message_edit_notifications_enabled": True,
        "message_edit_notification_message": "📝 Сообщение было изменено!\n\n👤 Автор: {author_id}\n💬 Чат: {chat_id}\n📅 Время: {edit_time}\n\n📝 Старое сообщение:\n{old_text}\n\n📝 Новое сообщение:\n{new_text}",
        "lot_management_enabled": True,
        "lot_check_interval": 300,
        "lot_management_logging": True
    }
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(default, f, indent=4, ensure_ascii=False)
        return default.copy()
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
    except:
        cfg = default.copy()
    for k, v in default.items():
        if k not in cfg:
            cfg[k] = v
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)
    return cfg

config = load_config()
ACCOUNTS: List[Dict] = config["accounts"]
SERVER_IDS: List[str] = config["server_ids"]
GAME_ID = config["game_id"]
FUNPAY_USER_ID = config.get("funpay_user_id", 123456)
AUTO_REFUND = config.get("auto_refund", False)

# =========== LOGGING ==========
logger = logging.getLogger("VIPRoblox")
logger.setLevel(logging.DEBUG)
log_path = os.path.join(os.path.dirname(__file__), "roblox_server_bot.log")
fh = logging.FileHandler(log_path)
fh.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
logger.addHandler(fh)
ch = logging.StreamHandler()
ch.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
logger.addHandler(ch)

# ========== TIMER MANAGEMENT ==========
# Словарь для хранения активных таймеров
active_timers = {}

# Глобальная переменная для хранения объекта c для проверки лотов
global_c = None

def cancel_order_timers(order_id: str):
    """Отменяет все таймеры для заказа"""
    if order_id in active_timers:
        for timer in active_timers[order_id]:
            timer.cancel()
        del active_timers[order_id]

def add_order_timer(order_id: str, timer):
    """Добавляет таймер для заказа"""
    if order_id not in active_timers:
        active_timers[order_id] = []
    active_timers[order_id].append(timer)

def update_order_timers(order_id: str, c, buyer_id: str, chat_id: str, server_id: str, used_acc: dict):
    """Обновляет таймеры для заказа на основе expires_at из БД"""
    # Отменяем старые таймеры
    cancel_order_timers(order_id)
    
    # Получаем время окончания из базы данных
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute("SELECT expires_at, hours FROM orders WHERE order_id = ?", (order_id,))
        result = cur.fetchone()
        
    if not result:
        logger.error(f"Заказ #{order_id} не найден в БД при обновлении таймеров")
        return
    
    expires_at, total_hours = result
    now = time.time()
    time_left = max(0, expires_at - now)  # ✅ ОСТАВШЕЕСЯ время
    
    if time_left <= 0:
        logger.warning(f"Заказ #{order_id} уже истек, таймеры не создаются")
        return
    
    def warning_timer_func():
        """Уведомление за 15 минут до окончания"""
        try:
            warning_msg = f"⚠️ Внимание!\n\n⏰ До окончания аренды сервера осталось 15 минут\n📋 Заказ: #{order_id}\n\n💡 Подготовьтесь к завершению игры!"
            c.send_message(chat_id, warning_msg)
            logger.info(f"Отправлено предупреждение за 15 минут для заказа #{order_id}")
        except Exception as e:
            logger.error(f"Ошибка при отправке предупреждения: {e}")

    def final_timer_func():
        """Окончание аренды"""
        logger.info(f"Запуск final_timer_func для заказа #{order_id}")
        try:
            # Сначала пытаемся выключить сервер и сменить ссылку
            try:
                shutdown_server(used_acc, server_id)
                time.sleep(10)
                regenerate_link(used_acc, server_id)
                logger.info(f"Сервер {server_id} выключен и ссылка обновлена для заказа #{order_id}")
            except Exception as e:
                logger.error(f"Ошибка при выключении сервера/смене ссылки для заказа #{order_id}: {e}")

            # Отправляем сообщение об истечении аренды В ЛЮБОМ СЛУЧАЕ
            post_expire_template = config.get("post_expiration_message", "").strip()
            try:
                expire_msg = post_expire_template.format(
                    order_id=order_id, 
                    hours=total_hours,
                    buyer_id=buyer_id,
                    server_id=server_id,
                    chat_id=chat_id
                )
            except Exception as e:
                logger.error(f"Ошибка форматирования post_expiration_message: {e}")
                expire_msg = f"⏳ Время аренды для заказа #{order_id} истекло. Пожалуйста, подтвердите заказ."
            
            try:
                c.send_message(chat_id, expire_msg)
                logger.info(f"Отправлено сообщение об истечении аренды для заказа #{order_id}")
            except Exception as e:
                logger.error(f"Не удалось отправить сообщение покупателю об истечении аренды: {e}")

            delete_order(buyer_id)
            
            try:
                check_and_update_lots(c)
            except Exception as e:
                logger.error(f"Ошибка при обновлении лотов: {e}")
            
            try:
                c.telegram.bot.send_message(FUNPAY_USER_ID, f"✅ Заказ #{order_id}: сервер {server_id} выключен.")
            except Exception as e:
                logger.error(f"Не удалось отправить уведомление админу: {e}")
        except Exception as e:
            logger.error(f"Критическая ошибка финального таймера: {e}")

    # ✅ Таймер предупреждения за 15 минут
    if time_left > 15 * 60:  # Если больше 15 минут осталось
        warning_time = time_left - 15 * 60
        warning_timer = threading.Timer(warning_time, warning_timer_func)
        warning_timer.start()
        add_order_timer(order_id, warning_timer)
        logger.info(f"⏰ Таймер предупреждения для #{order_id}: через {warning_time/60:.1f} мин")
    else:
        logger.info(f"⏰ Таймер предупреждения не создан для #{order_id} (осталось {time_left/60:.1f} мин)")
    
    # ✅ Финальный таймер
    final_timer = threading.Timer(time_left, final_timer_func)
    final_timer.start()
    add_order_timer(order_id, final_timer)
    logger.info(f"⏰ Финальный таймер для #{order_id}: через {time_left/3600:.2f} ч")

def extend_rental(buyer_id: str, additional_hours: int, c) -> dict:
    """Продлевает аренду для активного пользователя"""
    try:
        # Проверяем, есть ли активная аренда (только со статусом 'active' и не истекшую)
        now = time.time()
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT order_id, status, expires_at FROM orders WHERE buyer_id = ? AND status = 'active' AND expires_at > ?", (buyer_id, now))
            active_order = cur.fetchone()
            
        if not active_order:
            return {'success': False, 'error': 'Нет активной аренды'}
        
        order_id = active_order[0]
        
        # Получаем текущие данные заказа
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT server_id, expires_at, hours FROM orders WHERE buyer_id = ?", (buyer_id,))
            result = cur.fetchone()
            if not result:
                return {'success': False, 'error': 'Заказ не найден'}
            
            server_id, current_expires_at, current_hours = result
            
            # Вычисляем новое время окончания
            new_expires_at = current_expires_at + (additional_hours * 3600)
            new_total_hours = current_hours + additional_hours
            
            # Обновляем заказ в базе данных
            conn.execute("UPDATE orders SET expires_at = ?, hours = ? WHERE buyer_id = ?", 
                        (new_expires_at, new_total_hours, buyer_id))
            conn.commit()
        
        # Находим аккаунт для сервера
        used_acc = None
        for acc in ACCOUNTS:
            # Проверяем, может ли аккаунт работать с этим сервером
            if regenerate_link(acc, server_id):
                used_acc = acc
                break
        
        if not used_acc:
            return {'success': False, 'error': 'Не найден рабочий аккаунт'}
        
        # Получаем chat_id из базы данных
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT chat_id FROM orders WHERE buyer_id = ?", (buyer_id,))
            result = cur.fetchone()
            chat_id = result[0] if result else buyer_id
        
        # Обновляем таймеры для заказа
        update_order_timers(order_id, c, buyer_id, chat_id, server_id, used_acc)
        
        # Вычисляем оставшееся время
        now = time.time()
        time_left = max(0, new_expires_at - now)
        
        if time_left > 0:
            hours_left = int(time_left // 3600)
            minutes_left = int((time_left % 3600) // 60)
            
            if hours_left > 0:
                time_text = f"{hours_left}ч {minutes_left}м"
            else:
                time_text = f"{minutes_left}м"
        else:
            time_text = "Истекло"
        
        return {
            'success': True,
            'order_id': order_id,
            'additional_hours': additional_hours,
            'total_hours': new_total_hours,
            'time_left': time_text,
            'server_id': server_id
        }
        
    except Exception as e:
        logger.error(f"Ошибка при продлении аренды: {e}")
        return {'success': False, 'error': str(e)}

def update_server_link(buyer_id: str, c) -> dict:
    """Обновляет ссылку на сервер для активной аренды"""
    try:
        # Проверяем, есть ли активная аренда (только со статусом 'active' и не истекшую)
        now = time.time()
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT order_id, status, expires_at FROM orders WHERE buyer_id = ? AND status = 'active' AND expires_at > ?", (buyer_id, now))
            active_order = cur.fetchone()
            
        if not active_order:
            return {'success': False, 'error': 'Нет активной аренды'}
        
        order_id = active_order[0]
        
        # Получаем server_id из базы данных
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT server_id FROM orders WHERE buyer_id = ?", (buyer_id,))
            result = cur.fetchone()
            if not result:
                return {'success': False, 'error': 'Сервер не найден'}
            server_id = result[0]
        
        # Находим аккаунт для сервера
        used_acc = None
        for acc in ACCOUNTS:
            # Проверяем, может ли аккаунт работать с этим сервером
            if regenerate_link(acc, server_id):
                used_acc = acc
                break
        
        if not used_acc:
            return {'success': False, 'error': 'Не найден рабочий аккаунт'}
        
        # Отправляем уведомление о начале обновления
        try:
            chat_id = order.get('chat_id', buyer_id)
            c.send_message(chat_id, "🔄 Обновляю ссылку на сервер...\n\n⏳ Пожалуйста, подождите")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления об обновлении ссылки: {e}")
        
        # Генерируем новую ссылку
        new_link = regenerate_link(used_acc, server_id)
        if not new_link:
            try:
                chat_id = order.get('chat_id', buyer_id)
                c.send_message(chat_id, "❌ Ошибка: не удалось обновить ссылку\n\n🔄 Попробуйте позже")
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения об ошибке: {e}")
            return {'success': False, 'error': 'Не удалось сгенерировать новую ссылку'}
        
        # Обновляем ссылку в базе данных
        with sqlite3.connect(DB_FILE) as conn:
            conn.execute("UPDATE orders SET link = ? WHERE buyer_id = ?", (new_link, buyer_id))
            conn.commit()
        
        # Получаем оставшееся время
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT expires_at, hours FROM orders WHERE buyer_id = ?", (buyer_id,))
            result = cur.fetchone()
            if result:
                expires_at, total_hours = result
                now = time.time()
                time_left = max(0, expires_at - now)
                
                if time_left > 0:
                    hours_left = int(time_left // 3600)
                    minutes_left = int((time_left % 3600) // 60)
                    
                    if hours_left > 0:
                        time_text = f"{hours_left}ч {minutes_left}м"
                    else:
                        time_text = f"{minutes_left}м"
                else:
                    time_text = "Истекло"
            else:
                time_text = "Неизвестно"
        
        return {
            'success': True, 
            'new_link': new_link, 
            'order_id': order_id,
            'time_left': time_text,
            'total_hours': total_hours
        }
        
    except Exception as e:
        logger.error(f"Ошибка при обновлении ссылки: {e}")
        return {'success': False, 'error': str(e)}

# ========== LOT MANAGEMENT ==========
def get_funpay_lots(c):
    """Получает список лотов с FunPay"""
    try:
        if hasattr(c, 'account') and c.account.id:
            lots = c.account.get_user(c.account.id).get_lots()
            return lots
        else:
            # Тихо возвращаем пустой список, если API недоступен
            return []
    except Exception as e:
        # Тихо обрабатываем ошибки без логирования
        return []

def toggle_lot_status(c, lot_id: str, enabled: bool):
    """Включает или отключает лот на FunPay"""
    try:
        if hasattr(c, 'account'):
            fields = c.account.get_lot_fields(int(lot_id))
            fields.active = enabled
            c.account.save_lot(fields)
            return True
        else:
            # Тихо возвращаем False, если API недоступен
            return False
    except Exception as e:
        # Тихо обрабатываем ошибки без логирования
        return False

def check_and_update_lots(c):
    """Проверяет доступность серверов и обновляет статус лотов"""
    try:
        # Проверяем глобальную настройку управления лотами
        if not config.get("lot_management_enabled", True):
            return

        # Проверяем настройку авто-отключения лотов при нехватке серверов
        if not config.get("auto_disable_lots", True):
            return

        # Получаем информацию о серверах
        pool_info = get_server_pool_info()
        free_servers = pool_info['free']
        
        # Получаем лоты с FunPay
        lots = get_funpay_lots(c)
        if not lots:
            # Тихо выходим, если лоты недоступны
            return
        
        # Обновляем статус лотов
        for lot in lots:
            lot_id = getattr(lot, 'id', None)
            if not lot_id:
                continue
                
            # Проверяем, является ли лот VIP-лотом (содержит vip: в описании или названии)
            description = getattr(lot, 'description', '') or ''
            # Некоторые объекты лотов могут иметь title вместо description или вместе с ним
            title = getattr(lot, 'title', '') or ''
            full_text = (description + ' ' + title).lower()
            
            if "vip:" not in full_text:
                continue
            
            # Проверяем, нужно ли обновить статус лота
            should_be_enabled = free_servers > 0
            
            # Получаем текущий статус (с учетом разных возможных полей)
            current_status = getattr(lot, 'active', getattr(lot, 'enabled', True))
            
            if current_status != should_be_enabled:
                success = toggle_lot_status(c, lot_id, should_be_enabled)
                if success and config.get("lot_management_logging", True):
                    action = 'включен' if should_be_enabled else 'отключен'
                    logger.info(f"VIP Лот {lot_id} {action} (Свободно серверов: {free_servers})")
                
    except Exception as e:
        # Тихо обрабатываем ошибки без логирования
        pass

def periodic_lot_check():
    """Периодическая проверка и обновление лотов"""
    global global_c
    if global_c:
        try:
            # Проверяем, включена ли система управления лотами
            if config.get("lot_management_enabled", True):
                check_and_update_lots(global_c)
        except Exception as e:
            # Тихо обрабатываем ошибки без логирования
            pass
    
    # Запускаем следующую проверку через интервал из конфигурации
    interval = config.get("lot_check_interval", 300)  # По умолчанию 5 минут
    threading.Timer(interval, periodic_lot_check).start()

# ========== DATABASE ==========
def init_db():
    with sqlite3.connect(DB_FILE) as conn:
        # Создаем таблицу orders
        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                buyer_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL,
                server_id TEXT NOT NULL,
                hours INTEGER NOT NULL,
                chat_id TEXT NOT NULL,
                link TEXT,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL
            )
        """)
        
        # Добавляем новые колонки к существующей таблице orders, если их нет
        try:
            conn.execute("ALTER TABLE orders ADD COLUMN price REAL DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # Колонка уже существует
        
        try:
            conn.execute("ALTER TABLE orders ADD COLUMN status TEXT DEFAULT 'active'")
        except sqlite3.OperationalError:
            pass  # Колонка уже существует
        
        # Создаем таблицу stats
        conn.execute("""
            CREATE TABLE IF NOT EXISTS stats (
                total_hours INTEGER NOT NULL
            )
        """)
        
        # Добавляем новые колонки к существующей таблице stats, если их нет
        try:
            conn.execute("ALTER TABLE stats ADD COLUMN total_earnings REAL DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # Колонка уже существует
        
        try:
            conn.execute("ALTER TABLE stats ADD COLUMN total_orders INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # Колонка уже существует
        
        # Создаем таблицу daily_stats
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_stats (
                date TEXT PRIMARY KEY,
                hours INTEGER DEFAULT 0,
                earnings REAL DEFAULT 0,
                orders INTEGER DEFAULT 0
            )
        """)
        
        # Создаем таблицу reviews для отслеживания отзывов
        conn.execute("""
            CREATE TABLE IF NOT EXISTS reviews (
                order_id TEXT PRIMARY KEY,
                buyer_id TEXT NOT NULL,
                review_given BOOLEAN DEFAULT FALSE,
                bonus_given BOOLEAN DEFAULT FALSE,
                created_at REAL NOT NULL
            )
        """)
        
        # Создаем таблицу refunds для отслеживания возвратов
        conn.execute("""
            CREATE TABLE IF NOT EXISTS refunds (
                order_id TEXT PRIMARY KEY,
                buyer_id TEXT NOT NULL,
                amount REAL NOT NULL,
                reason TEXT NOT NULL,
                created_at REAL NOT NULL
            )
        """)
        
        # Проверяем, есть ли данные в stats
        cur = conn.execute("SELECT COUNT(*) FROM stats")
        if cur.fetchone()[0] == 0:
            conn.execute("INSERT INTO stats (total_hours, total_earnings, total_orders) VALUES (0, 0, 0)")
        else:
            # Обновляем существующие записи, добавляя значения по умолчанию для новых колонок
            conn.execute("UPDATE stats SET total_earnings = 0 WHERE total_earnings IS NULL")
            conn.execute("UPDATE stats SET total_orders = 0 WHERE total_orders IS NULL")
        
        conn.commit()

def save_review_tracking(order_id: str, buyer_id: str):
    """Сохраняет информацию о заказе для отслеживания отзывов"""
    now = time.time()
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute("""
            INSERT OR REPLACE INTO reviews (order_id, buyer_id, review_given, bonus_given, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (order_id, buyer_id, False, False, now))
        conn.commit()

def save_refund_tracking(order_id: str, buyer_id: str, amount: float, reason: str):
    """Сохраняет информацию о возврате"""
    now = time.time()
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute("""
            INSERT OR REPLACE INTO refunds (order_id, buyer_id, amount, reason, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (order_id, buyer_id, amount, reason, now))
        conn.commit()

def check_review_bonus_eligibility(order_id: str) -> bool:
    """Проверяет, может ли заказ получить бонус за отзыв"""
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute("SELECT review_given, bonus_given FROM reviews WHERE order_id = ?", (order_id,))
        result = cur.fetchone()
        if result:
            review_given, bonus_given = result
            # Бонус можно получить, если он еще не был выдан И пользователь еще не запрашивал его
            return not bonus_given and not review_given
    return False

def mark_review_bonus_given(order_id: str):
    """Отмечает, что бонус за отзыв был выдан"""
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute("UPDATE reviews SET bonus_given = TRUE WHERE order_id = ?", (order_id,))
        conn.commit()

def add_bonus_time_to_order(order_id: str, bonus_hours: int, c=None, buyer_id: str = None, chat_id: str = None, server_id: str = None, used_acc: dict = None):
    """Добавляет бонусное время к существующему заказу"""
    with sqlite3.connect(DB_FILE) as conn:
        # Получаем текущую информацию о заказе
        cur = conn.execute("SELECT expires_at, hours FROM orders WHERE order_id = ?", (order_id,))
        result = cur.fetchone()
        if result:
            current_expires_at, current_hours = result
            new_expires_at = current_expires_at + (bonus_hours * 3600)
            new_total_hours = current_hours + bonus_hours
            
            # Обновляем время окончания и общее количество часов
            conn.execute("UPDATE orders SET expires_at = ?, hours = ? WHERE order_id = ?", (new_expires_at, new_total_hours, order_id))
            conn.commit()
            
            # Если переданы параметры для обновления таймеров, обновляем их
            if c and buyer_id and chat_id and server_id and used_acc:
              update_order_timers(order_id, c, buyer_id, chat_id, server_id, used_acc)  # Убрали new_total_hours
              logger.info(f"Обновлены таймеры для заказа #{order_id} после добавления {bonus_hours} часов бонуса")
            
            return True
    return False

def check_purchase_bonus(hours: int) -> dict:
    """Проверяет, срабатывает ли бонус за покупку"""
    bonus_settings = config.get("bonus_settings", {"enabled": True, "rules": []})
    
    if not bonus_settings.get("enabled", True):
        return {"bonus": False, "bonus_hours": 0, "description": ""}
    
    rules = bonus_settings.get("rules", [])
    
    # Ищем подходящее правило (фиксированный бонус, не зависящий от количества)
    for rule in rules:
        if hours >= rule["buy"]:
            # Фиксированный бонус - не умножаем на количество
            bonus_hours = rule["get"]
            
            if bonus_hours > 0:
                return {
                    "bonus": True,
                    "bonus_hours": bonus_hours,
                    "description": f"🎁 Бонус за покупку {hours} час(а/ов): +{bonus_hours} час(а/ов) в подарок!"
                }
    
    return {"bonus": False, "bonus_hours": 0, "description": ""}


def check_review_via_api(order_id: str, c=None) -> bool:
    """Проверяет, оставлен ли отзыв через FunPay API"""
    try:
        logger.info(f"Проверяем отзыв для заказа {order_id} через FunPay API")
        
        if not c:
            logger.warning(f"Объект c недоступен для проверки отзыва заказа {order_id}")
            return False
        
        # Проверяем разные способы доступа к API
        api = None
        
        # Способ 1: c.api
        if hasattr(c, 'api'):
            api = c.api
            logger.info(f"Найден API через c.api: {type(api)}")
        
        # Способ 2: c.account.api
        elif hasattr(c, 'account') and hasattr(c.account, 'api'):
            api = c.account.api
            logger.info(f"Найден API через c.account.api: {type(api)}")
        
        # Способ 3: c.get_api()
        elif hasattr(c, 'get_api'):
            api = c.get_api()
            logger.info(f"Найден API через c.get_api(): {type(api)}")
        
        # Способ 4: c.account (может быть сам API)
        elif hasattr(c, 'account'):
            account = c.account
            if hasattr(account, 'get_order'):
                api = account
                logger.info(f"Найден API через c.account (прямой): {type(api)}")
        
        # Способ 5: c сам может быть API
        elif hasattr(c, 'get_order'):
            api = c
            logger.info(f"Найден API через c (прямой): {type(api)}")
        
        if not api:
            logger.warning(f"FunPay API недоступен для проверки отзыва заказа {order_id}")
            logger.warning(f"Тип объекта c: {type(c)}")
            logger.warning(f"Доступные атрибуты c: {[attr for attr in dir(c) if not attr.startswith('_')] if c else 'None'}")
            
            # Попробуем найти API другими способами
            if hasattr(c, 'account'):
                logger.warning(f"Тип c.account: {type(c.account)}")
                logger.warning(f"Доступные атрибуты c.account: {[attr for attr in dir(c.account) if not attr.startswith('_')] if hasattr(c, 'account') else 'None'}")
            
            return False
        
        # Получаем заказ через API
        try:
            order_info = api.get_order(order_id)
            logger.info(f"Получен заказ через API: {order_info}")
        except Exception as e:
            logger.error(f"Ошибка получения заказа через API: {e}")
            return False
        
        if not order_info:
            logger.warning(f"Заказ {order_id} не найден через API")
            return False
        
        # Проверяем отзыв согласно документации FunPayAPI.types.Review
        if hasattr(order_info, 'review'):
            review_obj = order_info.review
            logger.info(f"Найден объект review: {review_obj}, тип: {type(review_obj)}")
            
            if review_obj is not None:
                # Проверяем, является ли это объектом Review
                if isinstance(review_obj, Review):
                    logger.info(f"Объект review является экземпляром Review")
                    logger.info(f"stars: {review_obj.stars}")
                    logger.info(f"text: {review_obj.text}")
                    logger.info(f"html: {review_obj.html}")
                    logger.info(f"order_id: {review_obj.order_id}")
                    logger.info(f"author: {review_obj.author}")
                    logger.info(f"author_id: {review_obj.author_id}")
                    
                    # Проверяем наличие отзыва по документации
                    if review_obj.stars is not None or (review_obj.text is not None and review_obj.text.strip()):
                        logger.info(f"Отзыв найден для заказа {order_id}")
                        return True
                    else:
                        logger.info(f"Отзыв не найден для заказа {order_id} (пустые stars и text)")
                        return False
                else:
                    logger.warning(f"Объект review не является экземпляром Review: {type(review_obj)}")
                    return False
            else:
                logger.info(f"Объект review равен None для заказа {order_id}")
                return False
        else:
            logger.info(f"У заказа {order_id} нет атрибута review")
            return False
            
    except Exception as e:
        logger.error(f"Ошибка при проверке отзыва через API: {e}")
        return False

def save_order(buyer_id: str, order_id: str, server_id: str, hours: int, chat_id: str, link: str = None, price: float = 0):
    now = time.time()
    today = time.strftime("%Y-%m-%d")
    
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute("""
            INSERT OR REPLACE INTO orders (buyer_id, order_id, server_id, hours, chat_id, link, created_at, expires_at, price, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (buyer_id, order_id, server_id, hours, chat_id, link, now, now + hours * 3600, price, 'active'))
        
        # Обновляем общую статистику
        conn.execute("UPDATE stats SET total_hours = total_hours + ?, total_earnings = total_earnings + ?, total_orders = total_orders + 1", (hours, price,))
        
        # Обновляем дневную статистику
        conn.execute("""
            INSERT OR REPLACE INTO daily_stats (date, hours, earnings, orders)
            VALUES (?, COALESCE((SELECT hours FROM daily_stats WHERE date = ?), 0) + ?, 
                   COALESCE((SELECT earnings FROM daily_stats WHERE date = ?), 0) + ?,
                   COALESCE((SELECT orders FROM daily_stats WHERE date = ?), 0) + 1)
        """, (today, today, hours, today, price, today))
        
        conn.commit()

def get_order(buyer_id: str) -> Optional[dict]:
    now = time.time()
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute("SELECT buyer_id, order_id, server_id, hours, chat_id, link FROM orders WHERE buyer_id = ? AND status = 'active' AND expires_at > ?", (buyer_id, now))
        row = cur.fetchone()
        if row:
            return {
                "buyer_id": row[0],
                "order_id": row[1],
                "server_id": row[2],
                "hours": row[3],
                "chat_id": row[4],
                "link": row[5]
            }
    return None

def delete_order(buyer_id: str):
    with sqlite3.connect(DB_FILE) as conn:
        # Получаем order_id перед удалением
        cur = conn.execute("SELECT order_id FROM orders WHERE buyer_id = ?", (buyer_id,))
        result = cur.fetchone()
        if result:
            order_id = result[0]
            # Отменяем таймеры для этого заказа
            cancel_order_timers(order_id)
        
        # Полностью удаляем заказ из базы данных
        conn.execute("DELETE FROM orders WHERE buyer_id = ?", (buyer_id,))
        conn.commit()

def get_free_servers() -> List[str]:
    """Возвращает список свободных server_id."""
    now = time.time()
    with sqlite3.connect(DB_FILE) as conn:
        # Удаляем истекшие заказы
        conn.execute("DELETE FROM orders WHERE expires_at <= ?", (now,))
        # Получаем занятые серверы (только активные заказы)
        cur = conn.execute("SELECT server_id FROM orders WHERE expires_at > ? AND status = 'active'", (now,))
        occupied = {row[0] for row in cur.fetchall()}
    return [sid for sid in SERVER_IDS if sid not in occupied]

def get_all_orders():
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute("SELECT server_id, expires_at FROM orders")
        return cur.fetchall()

def get_total_hours():
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute("SELECT total_hours FROM stats")
        return cur.fetchone()[0]

def get_server_status():
    """Возвращает статус всех серверов"""
    now = time.time()
    with sqlite3.connect(DB_FILE) as conn:
        # Удаляем истекшие заказы
        conn.execute("DELETE FROM orders WHERE expires_at <= ?", (now,))
        
        # Получаем активные заказы (только со статусом 'active')
        cur = conn.execute("SELECT server_id, expires_at, buyer_id, order_id FROM orders WHERE expires_at > ? AND status = 'active'", (now,))
        active_orders = {row[0]: {'expires_at': row[1], 'buyer_id': row[2], 'order_id': row[3]} for row in cur.fetchall()}
    
    servers_status = []
    for server_id in SERVER_IDS:
        if server_id in active_orders:
            order = active_orders[server_id]
            time_left = max(0, order['expires_at'] - now)
            hours_left = int(time_left // 3600)
            minutes_left = int((time_left % 3600) // 60)
            servers_status.append({
                'server_id': server_id,
                'status': 'occupied',
                'time_left': f"{hours_left}ч {minutes_left}м",
                'buyer_id': order['buyer_id'],
                'order_id': order['order_id']
            })
        else:
            servers_status.append({
                'server_id': server_id,
                'status': 'free',
                'time_left': None,
                'buyer_id': None,
                'order_id': None
            })
    
    return servers_status

def get_server_pool_info():
    """Возвращает информацию о пуле серверов"""
    status = get_server_status()
    total = len(SERVER_IDS)
    occupied = len([s for s in status if s['status'] == 'occupied'])
    free = total - occupied
    return {'total': total, 'occupied': occupied, 'free': free}

def get_statistics():
    """Возвращает статистику"""
    with sqlite3.connect(DB_FILE) as conn:
        # Общая статистика
        cur = conn.execute("SELECT total_hours, total_earnings, total_orders FROM stats")
        total_stats = cur.fetchone()
        
        # Статистика за сегодня
        today = time.strftime("%Y-%m-%d")
        cur = conn.execute("SELECT hours, earnings, orders FROM daily_stats WHERE date = ?", (today,))
        daily_stats = cur.fetchone()
        
        # Статистика за последние 7 дней
        cur = conn.execute("""
            SELECT SUM(hours), SUM(earnings), SUM(orders) 
            FROM daily_stats 
            WHERE date >= date('now', '-7 days')
        """)
        week_stats = cur.fetchone()
    
    return {
        'total': {
            'hours': total_stats[0] if total_stats else 0,
            'earnings': total_stats[1] if total_stats else 0,
            'orders': total_stats[2] if total_stats else 0
        },
        'today': {
            'hours': daily_stats[0] if daily_stats else 0,
            'earnings': daily_stats[1] if daily_stats else 0,
            'orders': daily_stats[2] if daily_stats else 0
        },
        'week': {
            'hours': week_stats[0] if week_stats[0] else 0,
            'earnings': week_stats[1] if week_stats[1] else 0,
            'orders': week_stats[2] if week_stats[2] else 0
        }
    }

def end_rental_early(server_id: str, c=None, refund=False):
    """Досрочно завершает аренду сервера с выбором возврата средств"""
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute("SELECT buyer_id, order_id, chat_id, price FROM orders WHERE server_id = ? AND status = 'active'", (server_id,))
        order = cur.fetchone()
        
        if order:
            buyer_id, order_id, chat_id, price = order
            
            # Находим аккаунт для сервера
            used_acc = None
            for acc in ACCOUNTS:
                # Проверяем, может ли аккаунт работать с этим сервером
                if regenerate_link(acc, server_id):
                    used_acc = acc
                    break
            
            if not used_acc:
                logger.error(f"Не найден рабочий аккаунт для сервера {server_id}")
                return {'success': False, 'error': 'Не найден рабочий аккаунт'}
            
            try:
                # Выключаем сервер
                logger.info(f"Выключаем сервер {server_id} досрочно")
                shutdown_server(used_acc, server_id)
                time.sleep(10)  # Ждем завершения выключения
                
                # Обновляем ссылку
                logger.info(f"Обновляем ссылку для сервера {server_id}")
                regenerate_link(used_acc, server_id)
                
                # Отменяем таймеры для этого заказа
                cancel_order_timers(order_id)
                
                # Полностью удаляем заказ из базы данных (освобождаем сервер)
                conn.execute("DELETE FROM orders WHERE server_id = ?", (server_id,))
                conn.commit()
                
                # Отправляем сообщение покупателю
                if c:
                    try:
                        if refund:
                            # Пытаемся сделать возврат
                            try:
                                c.account.refund(order_id)
                                message = f"⏹️ Аренда сервера была досрочно завершена администратором.\n\n🔧 Сервер выключен и ссылка обновлена.\n💰 Средства возвращены.\n📋 Заказ: #{order_id}"
                                logger.info(f"Возврат средств выполнен для заказа {order_id}")
                            except Exception as refund_error:
                                logger.error(f"Ошибка возврата средств для заказа {order_id}: {refund_error}")
                                message = f"⏹️ Аренда сервера была досрочно завершена администратором.\n\n🔧 Сервер выключен и ссылка обновлена.\n⚠️ Ошибка возврата средств - обратитесь в поддержку.\n📋 Заказ: #{order_id}"
                        else:
                            message = f"⏹️ Аренда сервера была досрочно завершена администратором.\n\n🔧 Сервер выключен и ссылка обновлена.\n📋 Заказ: #{order_id}"
                        
                        c.send_message(chat_id, message)
                    except Exception as e:
                        logger.error(f"Не удалось отправить уведомление покупателю: {e}")
                
                # Проверяем и обновляем статус лотов после досрочного завершения аренды
                if c:
                    try:
                        check_and_update_lots(c)
                    except Exception as e:
                        logger.error(f"Ошибка при обновлении лотов после досрочного завершения аренды: {e}")
                
                logger.info(f"Досрочное завершение аренды сервера {server_id} выполнено успешно (возврат: {refund})")
                return {'success': True, 'buyer_id': buyer_id, 'order_id': order_id, 'chat_id': chat_id, 'refund': refund}
                
            except Exception as e:
                logger.error(f"Ошибка при досрочном завершении аренды сервера {server_id}: {e}")
                return {'success': False, 'error': str(e)}
    
    return {'success': False, 'error': 'Заказ не найден'}

# ========== UTILS ==========
# ===== HELPER FUNCTIONS =====
def prepare_roblox_request(account: dict) -> tuple[dict, dict]:
    """Подготавливает заголовки и прокси для запроса к Roblox"""
    raw = account.get("cookie", "").strip()
    # Убираем лишние предупреждения, если пользователь скопировал их
    if "_|WARNING:-DO-NOT-SHARE" in raw:
        try:
            parts = raw.split("_|WARNING:-DO-NOT-SHARE")
            raw = parts[0] + "_|WARNING:-DO-NOT-SHARE" + parts[1]
        except:
            pass # Если сплит не сработал, оставляем как есть
            
    cookie_header = raw if raw.startswith(".ROBLOSECURITY=") else f".ROBLOSECURITY={raw}"
    
    headers = {
        "Cookie": cookie_header,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Origin": "https://www.roblox.com",
        "Referer": "https://www.roblox.com/",
        "Content-Type": "application/json"
    }
    
    proxy = account.get("proxy")
    proxies = {"http": proxy, "https": proxy} if proxy else None
    
    return headers, proxies

def shutdown_server(account: dict, server_id: str) -> bool:
    headers, proxies = prepare_roblox_request(account)
    url = "https://apis.roblox.com/matchmaking-api/v1/game-instances/shutdown"

    # Попытка выполнения запроса с повторными попытками
    for attempt in range(3):
        try:
            game_id = str(uuid.uuid4())
            payload = {
                "placeId": int(GAME_ID),
                "privateServerId": int(server_id),
                "gameId": game_id
            }
            
            r = requests.post(
                url,
                headers=headers,
                json=payload,
                proxies=proxies,
                timeout=(10, 30)
            )
            
            if r.status_code == 403 and "x-csrf-token" in r.headers:
                headers["x-csrf-token"] = r.headers["x-csrf-token"]
                logger.info(f"[Shutdown] Получен новый CSRF токен, повторяем запрос (попытка {attempt+1})")
                
                r = requests.post(
                    url,
                    headers=headers,
                    json=payload,
                    proxies=proxies,
                    timeout=(10, 30)
                )
            
            if r.status_code == 200:
                return True
            elif r.status_code == 400:
                logger.warning(f"[Shutdown] Ошибка 400 (попытка {attempt+1}): {r.text}")
                time.sleep(1)
                continue
            else:
                logger.error(f"[Shutdown] Неожиданный статус {r.status_code}: {r.text}")
                
        except Exception as e:
            logger.error(f"[Shutdown] Исключение (попытка {attempt+1}): {e}")
            time.sleep(1)
            
    return False

def regenerate_link(account: dict, server_id: str) -> str | None:
    headers, proxies = prepare_roblox_request(account)
    url = f"https://games.roblox.com/v1/vip-servers/{server_id}"

    # Попытка выполнения запроса с повторными попытками
    for attempt in range(3):
        try:
            r = requests.patch(
                url,
                headers=headers,
                json={"newJoinCode": True},
                proxies=proxies,
                timeout=(10, 30)
            )
            
            if r.status_code == 403 and "x-csrf-token" in r.headers:
                headers["x-csrf-token"] = r.headers["x-csrf-token"]
                logger.info(f"[Regen] Получен новый CSRF токен, повторяем запрос (попытка {attempt+1})")
                
                r = requests.patch(
                    url,
                    headers=headers,
                    json={"newJoinCode": True},
                    proxies=proxies,
                    timeout=(10, 30)
                )
            
            if r.status_code == 200:
                return r.json().get("link")
            elif r.status_code == 400:
                logger.warning(f"[Regen] Ошибка 400 (попытка {attempt+1}): {r.text}")
                time.sleep(1)
                continue 
            elif r.status_code == 403:
                 logger.error(f"[Regen] Ошибка 403 (попытка {attempt+1}) - возможно, невалидный cookie или нет прав: {r.text}")
                 return None
            else:
                logger.error(f"[Regen] Неожиданный статус {r.status_code}: {r.text}")
                return None
                
        except Exception as e:
            logger.error(f"[Regen] Исключение (попытка {attempt+1}): {e}")
            time.sleep(1)
            
    return None

# ======== PROCESSOR =========
class PaymentProcessor:
    def __init__(self):
        self.queue = []
        threading.Thread(target=self._worker, daemon=True).start()

    def enqueue(self, c, buyer_id: str, order: dict):
        logger.info(f"Добавляем заказ #{order['order_id']} в очередь обработки")
        self.queue.append((c, buyer_id, order))

    def _worker(self):
        while True:
            if self.queue:
                c, buyer_id, order = self.queue.pop(0)
                try:
                    self._handle_order(c, buyer_id, order)
                except Exception as e:
                    logger.error(f"Ошибка обработки заказа: {e}")
            else:
                time.sleep(1)

    def _handle_order(self, c, buyer_id: str, order: dict):
        order_id = order["order_id"]
        hours = order["hours"]
        chat_id = order["chat_id"]
        price = order.get("price", 0)
        
        logger.info(f"Начинаем обработку заказа #{order_id} на {hours} часов для покупателя {buyer_id}")

        # Проверяем, есть ли у пользователя активная аренда (только со статусом 'active' и не истекшую)
        now = time.time()
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT order_id, status, expires_at FROM orders WHERE buyer_id = ? AND status = 'active' AND expires_at > ?", (buyer_id, now))
            active_order = cur.fetchone()
            
        if active_order:
            logger.info(f"У пользователя {buyer_id} уже есть активная аренда, продлеваем на {hours} часов")
            
            # Продлеваем аренду
            result = extend_rental(buyer_id, hours, c)
            if result['success']:
                # Отправляем сообщение о продлении
                try:
                    message = f"🔄 Аренда продлена!\n\n⏰ Добавлено: {hours} час(а/ов)\n⏳ Общее время: {result['total_hours']} час(а/ов)\n⏰ Осталось: {result['time_left']}\n📋 Заказ: #{result['order_id']}"
                    c.send_message(chat_id, message)
                    logger.info(f"Аренда успешно продлена для пользователя {buyer_id} на {hours} часов")
                except Exception as e:
                    logger.error(f"Ошибка отправки сообщения о продлении: {e}")
            else:
                # Если продление не удалось, отправляем ошибку
                try:
                    error_msg = result.get('error', 'Неизвестная ошибка')
                    c.send_message(chat_id, f"❌ Ошибка продления аренды: {error_msg}")
                except Exception as e:
                    logger.error(f"Ошибка отправки сообщения об ошибке продления: {e}")
            return
        
        # Проверяем, есть ли у пользователя любая аренда (включая неактивную)
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT server_id FROM orders WHERE buyer_id = ?", (buyer_id,))
            user_server = cur.fetchone()
            
        if user_server:
            # У пользователя есть аренда, но она неактивна - освобождаем сервер и выдаем новый
            logger.info(f"У пользователя {buyer_id} есть неактивная аренда, освобождаем сервер и выдаем новый")
            
            # Удаляем старую аренду
            with sqlite3.connect(DB_FILE) as conn:
                conn.execute("DELETE FROM orders WHERE buyer_id = ?", (buyer_id,))
                conn.commit()
            
            # Отправляем сообщение о том, что старая аренда завершена
            try:
                c.send_message(chat_id, f"🔄 Ваша предыдущая аренда завершена. Выдаю новый сервер...")
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения о завершении старой аренды: {e}")

        free_servers = get_free_servers()
        if not free_servers:
            logger.error(f"Нет свободных серверов при обработке заказа {order_id} — это не должно происходить!")
            try:
                c.send_message(chat_id, "❌ Ошибка обработки заказа\n\n🚫 Нет доступных серверов")
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения об ошибке: {e}")
            return

        server_id = free_servers[0]
        link = None
        used_acc = None
        
        for acc in ACCOUNTS:
            link = regenerate_link(acc, server_id)
            if link:
                used_acc = acc
                break

        if not link:
            logger.error(f"Не удалось сгенерировать ссылку для заказа {order_id} на сервере {server_id}")
            try:
                c.send_message(chat_id, "❌ Ошибка генерации ссылки\n\n🚫 Не удалось создать ссылку на сервер")
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения об ошибке генерации ссылки: {e}")
            return

        # Перезагружаем конфиг, чтобы получить актуальные настройки
        global config
        config = load_config()
        
        # Проверяем бонусы за покупку
        bonus_info = check_purchase_bonus(hours)
        total_hours = hours + bonus_info["bonus_hours"]
        
        post_payment_template = config.get("post_payment_message", "").strip()
        logger.info(f"Шаблон сообщения после покупки: {post_payment_template}")
        
        # Добавляем информацию о бонусе в сообщение
        bonus_text = ""
        if bonus_info["bonus"]:
            bonus_text = f"\n\n{bonus_info['description']}"
            logger.info(f"Сработал бонус: +{bonus_info['bonus_hours']} час(а/ов) за покупку {hours} час(а/ов)")
        
        try:
            msg = post_payment_template.format(
                hours=total_hours,  # Используем общее время с бонусом
                link=link, 
                order_id=order_id,
                price=price,
                buyer_id=buyer_id,
                server_id=server_id,
                chat_id=chat_id
            ) + bonus_text  # Добавляем текст о бонусе
            logger.info(f"Сообщение успешно отформатировано: {msg}")
        except Exception as e:
            logger.error(f"Ошибка форматирования post_payment_message: {e}")
            logger.error(f"Шаблон: {post_payment_template}")
            logger.error(f"Переменные: hours={total_hours}, link={link}, order_id={order_id}, price={price}")
            msg = f"✅ Заказ #{order_id} принят!\nСсылка: {link}\nАктивна {total_hours} час(а/ов)." + bonus_text

        c.send_message(chat_id, msg)
        try:
            c.telegram.bot.send_message(FUNPAY_USER_ID, f"Заказ #{order_id}: {link}")
        except Exception as e:
            logger.error(f"Не удалось отправить уведомление админу: {e}")

        # Получаем цену заказа (если доступна)
        price = order.get('price', 0) or 0
        save_order(buyer_id, order_id, server_id, total_hours, chat_id, link, price)  # Сохраняем общее время с бонусом
        
        # Сохраняем информацию о заказе для отслеживания отзывов
        save_review_tracking(order_id, buyer_id)

        # Используем новую систему таймеров
        update_order_timers(order_id, c, buyer_id, chat_id, server_id, used_acc)
        
        # Проверяем и обновляем статус лотов после создания заказа
        try:
            check_and_update_lots(c)
        except Exception as e:
            logger.error(f"Ошибка при обновлении лотов после создания заказа: {e}")

processor = PaymentProcessor()

# ========= HANDLERS =========
def handle_new_order(c, e, *args):
    logger.info("=== ВЫЗВАНА ФУНКЦИЯ handle_new_order ===")
    order = e.order
    logger.info(f"Получен новый заказ #{order.id}, описание: '{order.description}'")
    
    if not order.description:
        logger.warning(f"Заказ #{order.id} без описания - игнорируем")
        return
    
    # Ищем тег vip: с количеством часов
    desc = order.description or ""
    logger.info(f"Ищем тег vip: в описании: '{desc}'")
    vip_match = re.search(r'vip:\s*(\d+)', desc, re.IGNORECASE)
    if not vip_match:
        logger.warning(f"Тег vip: не найден в заказе #{order.id} - игнорируем")
        return  # Если нет тега vip:, игнорируем заказ
    
    # Получаем количество часов из тега
    hours_per_item = int(vip_match.group(1))
    logger.info(f"Найден тег vip:{hours_per_item}")
    if hours_per_item < 1:
        hours_per_item = 1
    
    # Получаем количество товара в заказе
    quantity = getattr(order, 'count', None)
    logger.info(f"Количество товара из order.count: {quantity}")
    if quantity is None or not isinstance(quantity, int) or quantity <= 0:
        # Если количество не указано, ищем в описании
        quantity_match = re.search(r'(\d+)\s*шт\.?', desc, re.IGNORECASE)
        if quantity_match:
            quantity = int(quantity_match.group(1))
            logger.info(f"Количество найдено в описании: {quantity} шт")
        else:
            quantity = 1  # По умолчанию 1 штука
            logger.info("Количество не найдено, используем по умолчанию: 1 шт")
    
    # Общее количество часов = часы за штуку × количество штук
    total_hours = hours_per_item * quantity
    logger.info(f"Итого часов: {total_hours} ({quantity} × {hours_per_item})")

    buyer_id = str(order.buyer_id)
    chat_id = getattr(e, "chat_id", None) or getattr(order, "chat_id", None) or buyer_id
    logger.info(f"Order {order.id} for {total_hours} hours ({quantity} × {hours_per_item} hours per item)")

    free_servers = get_free_servers()

    if not free_servers:
        # Все серверы заняты → возврат
        now = time.time()
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT MIN(expires_at) FROM orders")
            result = cur.fetchone()[0]
        if result:
            diff = max(0, result - now)
            h = int(diff // 3600)
            m = int((diff % 3600) // 60)
        else:
            h, m = 0, 0

        msg = f"Привет, на данный момент все сервера заняты, ближайший сервер освободится через {h} ч {m} мин. Для точной информации пиши команду !бронь."
        c.send_message(chat_id, msg)

        if AUTO_REFUND:
            try:
                c.account.refund(order.id)
                # Сохраняем информацию о возврате
                price = getattr(order, 'price', 0) or 0
                save_refund_tracking(order.id, buyer_id, price, "Нет свободных серверов")
                logger.info(f"Автовозврат выполнен для заказа {order.id}")
            except Exception as ex:
                logger.error(f"Ошибка автовозврата для заказа {order.id}: {ex}")
        return

    # Получаем цену заказа
    price = getattr(order, 'price', 0) or 0
    processor.enqueue(c, buyer_id, {"order_id": order.id, "hours": total_hours, "chat_id": chat_id, "price": price})

def handle_new_message(c, e, *args):
    try:
        msg = e.message
        # Пытаемся получить chat_id из разных атрибутов
        chat_id = str(getattr(msg, "chat_id", "") or getattr(msg, "node_id", "") or getattr(msg, "chatId", ""))
        text = (getattr(msg, "text", "") or "").strip()
        # Пытаемся получить author_id из разных атрибутов
        author_id = str(getattr(msg, "author_id", "") or getattr(msg, "from_id", "") or getattr(msg, "from_user_id", "") or getattr(msg, "authorId", ""))
        
        # DEBUG PRINT (виден в консоли)
        print(f"[RobloxBot DEBUG] Msg: {text[:20]}... | Chat: {chat_id} | Auth: {author_id}")
        
        if not chat_id or not text or not author_id:
            # Логируем, если сообщение пришло, но данные неполные
            # logger.debug(f"Пропущено сообщение: chat_id={chat_id}, text={bool(text)}, author_id={author_id}")
            return
        
        # Приводим текст к нижнему регистру для команд
        text_lower = text.lower()
        
        # Логируем команды для проверки
        if text.startswith("!") or any(x in text_lower for x in ["купить", "бронь", "ссылка"]):
            logger.info(f"Обработка команды: '{text}' от {author_id}")
            print(f"[RobloxBot DEBUG] Command detected: {text}")

    except Exception as e:
        logger.error(f"Ошибка при обработке входящего сообщения: {e}")
        print(f"[RobloxBot ERROR] {e}")
        return

    # Проверяем, является ли сообщение уведомлением об отзыве
    review_keywords = ["написал отзыв", "отзыв к заказу", "оставил отзыв", "отзыв оставлен"]
    is_review_notification = any(keyword in text for keyword in review_keywords) and "#" in text
    
    if is_review_notification:
        try:
            # Извлекаем номер заказа из уведомления
            import re
            order_match = re.search(r'#([A-Z0-9]+)', text)
            if order_match:
                order_id = order_match.group(1)
                logger.info(f"Обнаружено уведомление об отзыве для заказа #{order_id}")
                
                # Отмечаем, что отзыв оставлен
                with sqlite3.connect(DB_FILE) as conn:
                    conn.execute("UPDATE reviews SET review_given = TRUE WHERE order_id = ?", (order_id,))
                    conn.commit()
                logger.info(f"Отзыв для заказа #{order_id} отмечен как оставленный")
            else:
                logger.warning(f"Не удалось извлечь номер заказа из уведомления: '{text}'")
        except Exception as ex:
            logger.error(f"Ошибка при обработке уведомления об отзыве: {ex}")
    elif "отзыв" in text.lower() and "#" in text:
        logger.info(f"Сообщение содержит 'отзыв' и '#', но не распознано как уведомление: '{text}'")
    
    # Приводим текст к нижнему регистру для команд
    text_lower = text.lower()
    
    # Списки синонимов для команд
    cmd_reserve = ["!бронь", "бронь", "забронировать", "места", "место"]
    cmd_confirm = ["подтвердить", "confirm", "подтверждаю", "готово", "все"]
    cmd_time = ["!время", "время", "таймер", "осталось", "сколько"]
    cmd_link = ["!ссылка", "ссылка", "ссылку", "сылка", "линк", "link", "url", "обновить", "новая"]
    cmd_help = ["!команды", "команды", "помощь", "help", "menu", "меню"]

    if text_lower in cmd_reserve:
        try:
            active = get_all_orders()
            total = len(SERVER_IDS)
            occupied = len(active)
            if occupied < total:
                c.send_message(chat_id, f"Сейчас занято {occupied}/{total} сервера.\n✅ Можно покупать!")
            else:
                now = time.time()
                nearest = min(active, key=lambda x: x[1])
                diff = max(0, nearest[1] - now)
                hours = int(diff // 3600)
                minutes = int((diff % 3600) // 60)
                c.send_message(chat_id, f"Сейчас занято {occupied}/{total} сервера.\n❌ Нельзя покупать, 1 из серверов освободится через: {hours} ч {minutes} мин")
        except Exception as ex:
            logger.error(f"Ошибка в !бронь: {ex}", exc_info=True)
            c.send_message(chat_id, "❌ Сервер временно недоступен. Попробуйте позже.")
    elif text_lower in cmd_confirm:
        order = get_order(author_id)
        if order:
            c.send_message(chat_id, "✅ Аренда подтверждена!")
            try:
                c.telegram.bot.send_message(FUNPAY_USER_ID, f"✅ Заказ #{order['order_id']} подтверждён.")
            except Exception as e:
                logger.error(f"Не удалось отправить подтверждение админу: {e}")
            delete_order(author_id)
    elif text_lower in cmd_time:
        order = get_order(author_id)
        if order:
            # Получаем время окончания из базы данных
            with sqlite3.connect(DB_FILE) as conn:
                cur = conn.execute("SELECT expires_at FROM orders WHERE buyer_id = ?", (author_id,))
                result = cur.fetchone()
                if result:
                    expires_at = result[0]
                    now = time.time()
                    time_left = max(0, expires_at - now)
                    
                    if time_left > 0:
                        hours_left = int(time_left // 3600)
                        minutes_left = int((time_left % 3600) // 60)
                        
                        if hours_left > 0:
                            time_text = f"{hours_left}ч {minutes_left}м"
                        else:
                            time_text = f"{minutes_left}м"
                        
                        c.send_message(chat_id, f"⏰ Оставшееся время аренды: {time_text}\n📋 Заказ: #{order['order_id']}")
                    else:
                        c.send_message(chat_id, "⏳ Время аренды истекло. Пожалуйста, подтвердите заказ.")
                else:
                    c.send_message(chat_id, "❌ Заказ не найден в базе данных.")
        else:
            c.send_message(chat_id, "❌ У вас нет активной аренды сервера.")
    elif text_lower in cmd_link:
        # Обработка команды обновления ссылки
        try:
            c.send_message(chat_id, "🔄 Обновляю ссылку...\n\n⏳ Пожалуйста, подождите")
            
            result = update_server_link(author_id, c)
            
            if result['success']:
                # Отправляем новую ссылку с информацией о времени
                message = f"🔗 Ссылка обновлена!\n\n"
                message += f"🎮 Новая ссылка:\n{result['new_link']}\n\n"
                message += f"⏰ Оставшееся время: {result['time_left']}\n"
                message += f"📋 Заказ: #{result['order_id']}\n"
                message += f"⏳ Общее время аренды: {result['total_hours']} час(а/ов)\n\n"
                message += f"💡 Команды:\n"
                message += f"• !время - проверить оставшееся время\n"
                message += f"• !ссылка - обновить ссылку"
                
                c.send_message(chat_id, message)
                logger.info(f"Ссылка обновлена для заказа #{result['order_id']} пользователем {author_id}")
            else:
                error_msg = result.get('error', 'Неизвестная ошибка')
                c.send_message(chat_id, f"❌ Ошибка обновления ссылки\n\n🚫 {error_msg}")
                logger.error(f"Ошибка обновления ссылки для пользователя {author_id}: {error_msg}")
                
        except Exception as e:
            logger.error(f"Ошибка при обработке команды !ссылка: {e}")
            c.send_message(chat_id, "❌ Ошибка обработки команды\n\n🚫 Попробуйте позже")
    elif any(phrase in text_lower for phrase in ["можно купить", "купить можно", "свободен", "места есть", "хочу купить"]):
        # Проверяем, не отвечали ли мы этому пользователю недавно (анти-спам)
        now = time.time()
        last_response = user_last_response_time.get(chat_id, 0)
        if now - last_response < 10:  # Если прошло меньше 10 секунд
            logger.info(f"Пропускаем авто-ответ для {chat_id}: анти-спам")
            return

        try:
            active = get_all_orders()
            total = len(SERVER_IDS)
            occupied = len(active)
            
            if occupied < total:
                c.send_message(chat_id, "Да, конечно можно! ✅\nСервер свободен, можете оформлять заказ прямо сейчас. 🚀")
            else:
                now = time.time()
                nearest = min(active, key=lambda x: x[1])
                diff = max(0, nearest[1] - now)
                hours = int(diff // 3600)
                minutes = int((diff % 3600) // 60)
                
                if hours > 0:
                    time_str = f"{hours} ч {minutes} мин"
                else:
                    time_str = f"{minutes} мин"
                    
                c.send_message(chat_id, f"К сожалению, сейчас нельзя 😔\nВсе сервера заняты. Ближайший освободится через: {time_str}.\n\nВы можете написать !бронь, чтобы проверить статус позже.")
            
            # Обновляем время последнего ответа
            user_last_response_time[chat_id] = time.time()
            
        except Exception as ex:
            logger.error(f"Ошибка в авто-ответе на покупку: {ex}")
            try:
                c.send_message(chat_id, "⚠️ Произошла ошибка при проверке статуса серверов. Попробуйте позже.")
            except:
                pass
    elif text_lower in cmd_help:
        # Показываем список всех доступных команд
        commands_text = "📋 Доступные команды:\n\n"
        commands_text += "🔄 !бронь - проверить доступность серверов\n"
        commands_text += "⏰ !время - узнать оставшееся время аренды\n"
        commands_text += "🔗 !ссылка - обновить ссылку на сервер\n"
        commands_text += "📋 !команды - показать этот список команд\n\n"
        commands_text += "💡 Бонус за отзыв:\n"
        commands_text += "Оставьте отзыв 5 звезд, и вы автоматически получите бонус +1 час к аренде!\n"
        commands_text += "🎯 Приятной игры!"
        
        c.send_message(chat_id, commands_text)

# ===== ADMIN PANEL =====
def get_username_sync(account: dict) -> str:
    try:
        raw = account.get("cookie", "").strip()
        # Убираем лишние предупреждения, если пользователь скопировал их
        if "_|WARNING:-DO-NOT-SHARE" in raw:
            raw = raw.split("_|WARNING:-DO-NOT-SHARE")[0] + "_|WARNING:-DO-NOT-SHARE" + raw.split("_|WARNING:-DO-NOT-SHARE")[1]
            
        cookie_header = raw if raw.startswith(".ROBLOSECURITY=") else f".ROBLOSECURITY={raw}"
        headers = {
            "Cookie": cookie_header, 
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json"
        }
        proxy = account.get("proxy")
        proxies = {"http": proxy, "https": proxy} if proxy else None
        
        r = requests.get(
            "https://users.roblox.com/v1/users/authenticated",
            headers=headers,
            proxies=proxies,
            timeout=(10, 10)
        )
        
        if r.status_code != 200:
            logger.warning(f"[RobloxAuth] Ошибка получения имени: {r.status_code} {r.text[:100]}")
            return "Invalid Cookie"
            
        data = r.json()
        name = data.get("name") or data.get("displayName")
        
        if not name:
            logger.warning(f"[RobloxAuth] Не удалось получить имя из ответа: {data}")
            return "Unknown"
            
        return name
    except Exception as e:
        logger.error(f"[RobloxAuth] Ошибка: {e}")
        return "Error"

def get_game_name(game_id: str) -> str:
    if game_id == "109983668079237":
        return "Steal a Brainrot"
    return game_id

def roblox_server_config_panel(c, m, status_message=""):
    lines = [get_username_sync(acc) for acc in ACCOUNTS]
    accounts_text = "\n".join(lines) if lines else "Нет аккаунтов"
    game_name = get_game_name(GAME_ID)
    servers_text = ", ".join(SERVER_IDS) if SERVER_IDS else "Нет серверов"
    
    # Получаем информацию о пуле серверов
    pool_info = get_server_pool_info()
    pool_text = f"🖥️ <b>Пул серверов:</b>\n"
    pool_text += f"   📊 Всего серверов: {pool_info['total']}\n"
    pool_text += f"   🟢 Свободно: {pool_info['free']}\n"
    pool_text += f"   🔴 Занято: {pool_info['occupied']}"
    
    # Получаем статистику
    stats = get_statistics()
    stats_text = f"📊 Статистика: {stats['total']['hours']}ч сдано, {stats['total']['earnings']:.2f}₽ заработано"
    
    panel_text = (
        f"🎮 <b>VIPRoblox v5.0.0</b>\n"
        f"👨‍💻 Автор: @tekzorr_fpc & @tekzorr_fpc\n"
        f"🕹️ Игра: {game_name}\n"
        f"🕹 Серверы: {servers_text}\n"
        f"👨‍🦲 Аккаунты:\n{accounts_text}\n\n"
        f"{pool_text}\n\n"
        f"{stats_text}\n\n"
        f"⚙️ Выберите действие ниже:"
    )
    
    # Добавляем статусное сообщение если есть
    if status_message:
        panel_text += f"\n\n{status_message}"
    
    # Создаем клавиатуру в стиле изображения
    kb = InlineKeyboardMarkup()
    prefix = "vip_"
    
    # Первый ряд: Сервера и Аккаунты
    kb.row(
        InlineKeyboardButton("🖥️ Сервера", callback_data=prefix + "servers_menu"),
        InlineKeyboardButton("👤 Аккаунты", callback_data=prefix + "accounts_menu")
    )
    
    # Второй ряд: Авто-возврат (переключатель)
    auto_refund_status = "🟢" if config.get("auto_refund") else "🔴"
    kb.row(InlineKeyboardButton(f"{auto_refund_status} Авто-возврат", callback_data=prefix + "toggle_auto_refund"))
    
    # Третий ряд: История заказов и Статистика
    kb.row(
        InlineKeyboardButton("📜 История заказов", callback_data=prefix + "orders_history"),
        InlineKeyboardButton("📊 Статистика", callback_data=prefix + "statistics_menu")
    )
    
    # Четвертый ряд: Активировать лоты (переключатель)
    lots_enabled = config.get("lot_management_enabled", True)
    lots_status = "🟢" if lots_enabled else "🔴"
    kb.row(InlineKeyboardButton(f"{lots_status} Активировать лоты", callback_data=prefix + "toggle_lots"))
    
    # Пятый ряд: Логи и Шаблон сообщений
    kb.row(
        InlineKeyboardButton("📋 Логи", callback_data=prefix + "send_logs"),
        InlineKeyboardButton("📝 Шаблон сообщений", callback_data=prefix + "messages_menu")
    )
    
    # Шестой ряд: Настройки
    kb.row(InlineKeyboardButton("⚙️ Настройки", callback_data=prefix + "settings_menu"))
    
    # Кнопка обновить внизу
    kb.row(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "vip_panel"))
    
    # Кнопка "Нашли баг?" с ссылкой
    kb.row(InlineKeyboardButton("🐞 Нашли баг?", url="https://t.me/tekzorr_fpc"))
    
    c.telegram.bot.send_message(m.chat.id, panel_text, reply_markup=kb, parse_mode="HTML")

def show_settings_menu(c, m):
    """Показывает меню настроек"""
    # Получаем текущие настройки
    auto_refund_status = "Включен" if config.get("auto_refund", False) else "Отключен"
    lots_status = "Включено" if config.get("lot_management_enabled", True) else "Отключено"
    bonus_enabled = "Включена" if config.get("bonus_settings", {}).get("enabled", True) else "Отключена"
    review_bonus_enabled = "Включен" if config.get("review_bonus_enabled", True) else "Отключен"
    
    text = "⚙️ <b>Настройки</b>\n\n"
    text += "🔧 <b>Текущие настройки:</b>\n"
    text += f"• 💰 Авто-возврат: {auto_refund_status}\n"
    text += f"• 🎯 Управление лотами: {lots_status}\n"
    text += f"• 🎁 Система бонусов: {bonus_enabled}\n"
    text += f"• ⭐ Бонусы за отзывы: {review_bonus_enabled}\n\n"
    text += "💡 <b>Выберите настройку для изменения:</b>"
    
    kb = InlineKeyboardMarkup(row_width=2)
    prefix = "vip_"
    
    # Первый ряд: Авто-возврат и Управление лотами
    kb.row(
        InlineKeyboardButton("💰 Авто-возврат", callback_data=prefix + "auto_refund_menu"),
        InlineKeyboardButton("🎯 Управление лотами", callback_data=prefix + "lots_menu")
    )
    
    # Второй ряд: Бонусы и Отзывы
    kb.row(
        InlineKeyboardButton("🎁 Бонусы", callback_data=prefix + "bonuses_menu"),
        InlineKeyboardButton("⭐ Отзывы", callback_data=prefix + "reviews_menu")
    )
    
    # Третий ряд: Сообщения и Логи
    kb.row(
        InlineKeyboardButton("💬 Сообщения", callback_data=prefix + "messages_menu"),
        InlineKeyboardButton("📋 Логи", callback_data=prefix + "send_logs")
    )
    
    # Кнопки управления
    kb.row(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "settings_menu"))
    kb.row(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "vip_panel"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_auto_refund_menu(c, m):
    """Показывает меню управления авто-возвратом"""
    auto_refund_enabled = config.get("auto_refund", False)
    status_text = "Включен" if auto_refund_enabled else "Отключен"
    status_emoji = "✅" if auto_refund_enabled else "❌"
    
    text = f"💰 <b>Управление авто-возвратом</b>\n\n"
    text += f"🔄 <b>Текущий статус:</b> {status_emoji} {status_text}\n\n"
    text += f"💡 <b>Что такое авто-возврат:</b>\n"
    text += f"• При отсутствии свободных серверов\n"
    text += f"• Автоматически возвращает средства покупателю\n"
    text += f"• Предотвращает недовольство клиентов\n\n"
    text += f"⚠️ <b>Важно:</b>\n"
    text += f"• Возврат происходит только при полной занятости серверов\n"
    text += f"• Средства возвращаются на баланс FunPay\n"
    text += f"• Покупатель получает уведомление о возврате"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton(f"🔄 {'Отключить' if auto_refund_enabled else 'Включить'} авто-возврат", callback_data=prefix + "toggle_auto_refund"))
    kb.add(InlineKeyboardButton("📊 Статистика возвратов", callback_data=prefix + "refund_stats"))
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "auto_refund_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "settings_menu"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_bonuses_menu(c, m):
    """Показывает меню управления бонусами"""
    # Получаем текущие настройки бонусов
    bonus_settings = config.get("bonus_settings", {
        "enabled": True,
        "rules": [
            {"buy": 5, "get": 1, "description": "Купи 5 часов - получи 1 час в подарок"}
        ]
    })
    
    enabled_text = "Включена" if bonus_settings.get("enabled", True) else "Отключена"
    
    text = f"🎁 <b>Управление бонусами</b>\n\n"
    text += f"🔄 <b>Система бонусов:</b> {enabled_text}\n\n"
    text += f"📋 <b>Текущие правила:</b>\n"
    
    rules = bonus_settings.get("rules", [])
    if rules:
        for i, rule in enumerate(rules, 1):
            text += f"{i}. Купи {rule['buy']} час(а/ов) → получи {rule['get']} час(а/ов)\n"
    else:
        text += "Правила не настроены\n"
    
    text += f"\n💡 <b>Как это работает:</b>\n"
    text += f"• Покупатель заказывает несколько товаров\n"
    text += f"• Система проверяет правила бонусов\n"
    text += f"• Автоматически добавляет бонусное время\n"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("🔄 Включить/Выключить бонусы", callback_data=prefix + "toggle_bonuses"))
    kb.add(InlineKeyboardButton("➕ Добавить правило", callback_data=prefix + "add_bonus_rule"))
    kb.add(InlineKeyboardButton("✏️ Редактировать правила", callback_data=prefix + "edit_bonus_rules"))
    kb.add(InlineKeyboardButton("🗑️ Удалить правило", callback_data=prefix + "delete_bonus_rule"))
    kb.add(InlineKeyboardButton("🎁 Выдать бонус вручную", callback_data=prefix + "give_manual_bonus"))
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "bonuses_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "settings_menu"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def find_vip_lots(c):
    """Находит все лоты с тегом vip: на FunPay"""
    try:
        logger.info("Поиск лотов с тегом vip: на FunPay...")
        
        # Получаем все лоты пользователя (активные и неактивные) через перебор категорий
        all_lots = []
        scanned_subcats = set()
        
        if hasattr(c, 'account') and c.account.id:
            # 1. Собираем ID категорий для сканирования
            
            # А) Из публичного профиля (только активные категории)
            try:
                user = c.account.get_user(c.account.id)
                profile_subcats = user.get_sorted_lots(2).keys()
                for sub in profile_subcats:
                    scanned_subcats.add(sub.id)
            except Exception as e:
                logger.error(f"Ошибка доступа к профилю: {e}")
            
            # Б) Из игры Roblox (ID 356) - для поиска скрытых/неактивных лотов
            try:
                roblox_cat = c.account.get_category(356)
                if roblox_cat:
                    # Берем все подкатегории, кроме валюты (chips)
                    # Проверяем тип по наличию 'chips' в ссылке, так как нет прямого доступа к Enum
                    for sub in roblox_cat.get_subcategories():
                        if "chips" not in sub.public_link:
                            scanned_subcats.add(sub.id)
            except Exception as e:
                logger.error(f"Ошибка получения категорий Roblox: {e}")

            # 2. Получаем лоты из всех уникальных категорий
            for sub_id in scanned_subcats:
                try:
                    cat_lots = c.account.get_my_subcategory_lots(sub_id)
                    all_lots.extend(cat_lots)
                    time.sleep(0.2) # Небольшая задержка
                except Exception as e:
                    # Логируем только если это не ошибка "нет лотов"
                    logger.debug(f"Не удалось получить лоты подкатегории {sub_id}: {e}")
        
        vip_lots = []
        import re
        
        for lot in all_lots:
            # Проверяем, содержит ли описание лота тег vip:
            if lot.description and "vip:" in lot.description.lower():
                # Извлекаем количество часов из тега
                vip_match = re.search(r'vip:(\d+)', lot.description.lower())
                if vip_match:
                    hours = int(vip_match.group(1))
                    vip_lots.append({
                        'id': lot.id,
                        'name': lot.title,
                        'description': lot.description,
                        'hours': hours,
                        'price': lot.price,
                        'active': lot.active
                    })
                    logger.info(f"Найден VIP лот: {lot.title} - {hours} часов (ID: {lot.id}, Активен: {lot.active})")
        
        logger.info(f"Найдено {len(vip_lots)} VIP лотов")
        return vip_lots
        
    except Exception as e:
        logger.error(f"Ошибка при поиске VIP лотов: {e}")
        return []

def toggle_vip_lots(c, activate=True):
    """Активирует или деактивирует все VIP лоты"""
    try:
        vip_lots = find_vip_lots(c)
        if not vip_lots:
            return {'success': False, 'error': 'VIP лоты не найдены'}
        
        success_count = 0
        errors = []
        
        for lot in vip_lots:
            try:
                # Используем get_lot_fields и save_lot вместо несуществующих методов
                fields = c.account.get_lot_fields(int(lot['id']))
                fields.active = activate
                c.account.save_lot(fields)
                
                action = "Активирован" if activate else "Деактивирован"
                logger.info(f"{action} лот: {lot['name']} (ID: {lot['id']})")
                success_count += 1
            except Exception as e:
                error_msg = f"Ошибка для лота {lot['name']}: {str(e)}"
                errors.append(error_msg)
                logger.error(error_msg)
        
        if success_count > 0:
            action = "активированы" if activate else "деактивированы"
            result = {'success': True, 'message': f"✅ {success_count} лотов {action}"}
            if errors:
                result['warnings'] = errors
            return result
        else:
            return {'success': False, 'error': 'Не удалось изменить статус ни одного лота'}
            
    except Exception as e:
        logger.error(f"Ошибка при изменении статуса VIP лотов: {e}")
        return {'success': False, 'error': str(e)}

def show_lots_menu(c, m, status_message=""):
    """Показывает меню управления лотами"""
    # Получаем VIP лоты с FunPay
    vip_lots = find_vip_lots(c)
    
    text = "🎯 <b>Управление VIP лотами</b>\n\n"
    
    if vip_lots:
        active_count = len([lot for lot in vip_lots if lot['active']])
        text += f"📊 <b>Статус лотов:</b> {active_count}/{len(vip_lots)} активны\n\n"
        text += "📋 <b>Найденные VIP лоты на FunPay:</b>\n\n"
        for lot in vip_lots:
            status_emoji = "🟢" if lot['active'] else "🔴"
            text += f"{status_emoji} <b>{lot['name']}</b>\n"
            text += f"   ⏰ Часов: {lot['hours']}\n"
            text += f"   💰 Цена: {lot['price']}₽\n"
            text += f"   📝 ID: {lot['id']}\n\n"
    else:
        text += "❌ <b>VIP лоты не найдены</b>\n\n"
        text += "💡 <b>Как добавить VIP лоты:</b>\n"
        text += "• Создайте лоты на FunPay\n"
        text += "• Добавьте тег <code>vip:количество_часов</code> в название\n"
        text += "• Например: <code>vip:1</code> для 1 часа\n\n"
    
    text += "🔧 <b>Доступные действия:</b>\n"
    text += "• Активировать все VIP лоты\n"
    text += "• Деактивировать все VIP лоты\n"
    text += "• Обновить список лотов"
    
    # Добавляем статусное сообщение если есть
    if status_message:
        text += f"\n\n{status_message}"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    
    if vip_lots:
        # Проверяем, есть ли активные лоты
        active_lots = [lot for lot in vip_lots if lot['active']]
        inactive_lots = [lot for lot in vip_lots if not lot['active']]
        
        if active_lots:
            kb.add(InlineKeyboardButton("🔴 Деактивировать все VIP лоты", callback_data=prefix + "deactivate_vip_lots"))
        if inactive_lots:
            kb.add(InlineKeyboardButton("🟢 Активировать все VIP лоты", callback_data=prefix + "activate_vip_lots"))
    
    # Кнопка авто-скрытия лотов
    auto_disable_btn = "🟢 Авто-скрытие лотов" if config.get("auto_disable_lots", True) else "🔴 Авто-скрытие лотов"
    kb.add(InlineKeyboardButton(auto_disable_btn, callback_data=prefix + "toggle_auto_disable_lots"))

    kb.add(InlineKeyboardButton("🔄 Обновить список", callback_data=prefix + "lots_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "settings_menu"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_lot_details(c, m, hours):
    """Показывает детальную информацию о лоте"""
    # Получаем статистику лота
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute("""
            SELECT COUNT(*) as total_orders, 
                   SUM(hours) as total_hours,
                   SUM(price) as total_earnings,
                   AVG(price) as avg_price
            FROM orders WHERE hours = ?
        """, (hours,))
        result = cur.fetchone()
        
        if result:
            total_orders, total_hours, total_earnings, avg_price = result
        else:
            total_orders = total_hours = total_earnings = avg_price = 0
        
        # Получаем последние заказы этого лота
        cur = conn.execute("""
            SELECT order_id, buyer_id, price, created_at 
            FROM orders 
            WHERE hours = ? 
            ORDER BY created_at DESC 
            LIMIT 5
        """, (hours,))
        recent_orders = cur.fetchall()
    
    # Получаем настройки лота
    lot_settings = config.get("lot_settings", {}).get(str(hours), {
        "bonus_enabled": True,
        "bonus_hours": 0,
        "review_bonus_enabled": True,
        "review_bonus_hours": 1
    })
    
    text = f"🎯 <b>Лот: {hours} час(а/ов)</b>\n\n"
    text += f"📊 <b>Статистика:</b>\n"
    text += f"   📦 Всего заказов: {total_orders}\n"
    text += f"   ⏰ Всего часов: {total_hours}\n"
    text += f"   💰 Заработано: {total_earnings:.2f}₽\n"
    text += f"   💵 Средняя цена: {avg_price:.2f}₽\n\n"
    
    text += f"⚙️ <b>Настройки лота:</b>\n"
    text += f"   🎁 Бонус за покупку: {'Включен' if lot_settings.get('bonus_enabled') else 'Отключен'}\n"
    if lot_settings.get('bonus_enabled'):
        text += f"   ⏰ Бонусные часы: {lot_settings.get('bonus_hours', 0)}\n"
    text += f"   ⭐ Бонус за отзыв: {'Включен' if lot_settings.get('review_bonus_enabled') else 'Отключен'}\n"
    if lot_settings.get('review_bonus_enabled'):
        text += f"   ⏰ Бонус за отзыв: {lot_settings.get('review_bonus_hours', 1)} час(а/ов)\n\n"
    
    if recent_orders:
        text += f"📋 <b>Последние заказы:</b>\n"
        for order in recent_orders:
            order_id, buyer_id, price, created_at = order
            date_str = time.strftime("%d.%m %H:%M", time.localtime(created_at))
            text += f"   #{order_id} - {price:.2f}₽ ({date_str})\n"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("🎁 Настройки бонусов", callback_data=prefix + f"lot_bonus_{hours}"))
    kb.add(InlineKeyboardButton("⭐ Настройки отзывов", callback_data=prefix + f"lot_review_{hours}"))
    kb.add(InlineKeyboardButton("📊 Подробная статистика", callback_data=prefix + f"lot_stats_{hours}"))
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + f"lot_details_{hours}"))
    kb.add(InlineKeyboardButton("⬅️ Назад к лотам", callback_data=prefix + "lots_menu"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_servers_menu(c, m):
    """Показывает меню серверов с их статусом"""
    servers_status = get_server_status()
    
    text = "🖥️ <b>Статус серверов</b>\n\n"
    for server in servers_status:
        if server['status'] == 'occupied':
            text += f"🔴 Сервер {server['server_id']}\n"
            text += f"   ⏰ Осталось: {server['time_left']}\n"
            text += f"   📋 Заказ: #{server['order_id']}\n\n"
        else:
            text += f"🟢 Сервер {server['server_id']} - Свободен\n\n"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    
    # Добавляем кнопки для завершения аренды занятых серверов
    for server in servers_status:
        if server['status'] == 'occupied':
            kb.add(InlineKeyboardButton(
                f"⏹️ Завершить аренду сервера {server['server_id']}", 
                callback_data=prefix + f"end_rental_{server['server_id']}"
            ))
    
    kb.add(InlineKeyboardButton("➕ Добавить сервер", callback_data=prefix + "add_server"))
    kb.add(InlineKeyboardButton("🗑️ Удалить сервер", callback_data=prefix + "del_server_menu"))
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "servers_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "vip_panel"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_accounts_menu(c, m):
    """Показывает меню аккаунтов"""
    accounts_text = ""
    for i, acc in enumerate(ACCOUNTS):
        username = get_username_sync(acc)
        accounts_text += f"👤 Аккаунт #{i+1}: {username}\n"
    
    if not accounts_text:
        accounts_text = "Нет аккаунтов"
    
    text = f"👤 <b>Управление аккаунтами</b>\n\n{accounts_text}"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("➕ Добавить аккаунт", callback_data=prefix + "add_account"))
    kb.add(InlineKeyboardButton("🗑️ Удалить аккаунт", callback_data=prefix + "del_account_menu"))
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "accounts_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "vip_panel"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_statistics_menu(c, m):
    """Показывает меню статистики"""
    stats = get_statistics()
    
    text = "📊 <b>Статистика VIP серверов</b>\n\n"
    text += "📈 <b>Общая статистика:</b>\n"
    text += f"   ⏰ Часов сдано: {stats['total']['hours']}\n"
    text += f"   💰 Заработано: {stats['total']['earnings']:.2f}₽\n"
    text += f"   📦 Заказов: {stats['total']['orders']}\n\n"
    
    text += "📅 <b>За сегодня:</b>\n"
    text += f"   ⏰ Часов: {stats['today']['hours']}\n"
    text += f"   💰 Заработано: {stats['today']['earnings']:.2f}₽\n"
    text += f"   📦 Заказов: {stats['today']['orders']}\n\n"
    
    text += "📆 <b>За последние 7 дней:</b>\n"
    text += f"   ⏰ Часов: {stats['week']['hours']}\n"
    text += f"   💰 Заработано: {stats['week']['earnings']:.2f}₽\n"
    text += f"   📦 Заказов: {stats['week']['orders']}\n"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "statistics_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "vip_panel"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_orders_history(c, m):
    """Показывает историю заказов"""
    with sqlite3.connect(DB_FILE) as conn:
        # Получаем последние 10 заказов
        cur = conn.execute("""
            SELECT order_id, buyer_id, hours, price, created_at, status
            FROM orders 
            ORDER BY created_at DESC 
            LIMIT 10
        """)
        orders = cur.fetchall()
        
        # Получаем общую статистику
        cur = conn.execute("SELECT COUNT(*) FROM orders")
        total_orders = cur.fetchone()[0]
        
        cur = conn.execute("SELECT SUM(price) FROM orders")
        total_earnings = cur.fetchone()[0] or 0
    
    text = "📜 <b>История заказов</b>\n\n"
    text += f"📊 <b>Общая статистика:</b>\n"
    text += f"   📦 Всего заказов: {total_orders}\n"
    text += f"   💰 Общая сумма: {total_earnings:.2f}₽\n\n"
    
    if orders:
        text += "📋 <b>Последние заказы:</b>\n"
        for order in orders:
            order_id, buyer_id, hours, price, created_at, status = order
            date_str = time.strftime("%d.%m %H:%M", time.localtime(created_at))
            status_emoji = "✅" if status == "completed" else "⏳" if status == "active" else "❌"
            text += f"   {status_emoji} #{order_id} - {hours}ч - {price:.2f}₽ ({date_str})\n"
    else:
        text += "📭 Заказов пока нет\n"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "orders_history"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "vip_panel"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_reviews_menu(c, m):
    """Показывает меню управления отзывами"""
    # Получаем статистику отзывов
    with sqlite3.connect(DB_FILE) as conn:
        cur = conn.execute("SELECT COUNT(*) FROM reviews WHERE review_given = TRUE")
        total_reviews = cur.fetchone()[0]
        
        cur = conn.execute("SELECT COUNT(*) FROM reviews WHERE bonus_given = TRUE")
        bonuses_given = cur.fetchone()[0]
    
    # Настройки бонусов
    bonus_enabled = "Вкл" if config.get("review_bonus_enabled", True) else "Выкл"
    bonus_hours = config.get("review_bonus_hours", 1)
    
    text = f"⭐ <b>Управление отзывами</b>\n\n"
    text += f"📊 <b>Статистика:</b>\n"
    text += f"   📝 Всего отзывов: {total_reviews}\n"
    text += f"   🎁 Бонусов выдано: {bonuses_given}\n\n"
    text += f"⚙️ <b>Настройки:</b>\n"
    text += f"   🔄 Система бонусов: {bonus_enabled}\n"
    text += f"   ⏰ Бонус за отзыв: {bonus_hours} час(а/ов)\n\n"
    text += f"💡 <b>Как работает:</b>\n"
    text += f"   • Покупатель оставляет отзыв на FunPay\n"
    text += f"   • Пишет команду !отзыв в чат\n"
    text += f"   • Получает +{bonus_hours} час(а/ов) к аренде\n"
    text += f"   • Бонус можно получить только один раз за заказ"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("⚙️ Настройки бонусов", callback_data=prefix + "review_settings"))
    kb.add(InlineKeyboardButton("📊 Статистика отзывов", callback_data=prefix + "review_stats"))
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "reviews_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "vip_panel"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_messages_menu(c, m):
    """Показывает меню управления сообщениями"""
    # Получаем текущие сообщения
    post_payment = config.get("post_payment_message", "")
    post_expire = config.get("post_expiration_message", "")
    review_bonus = config.get("review_bonus_message", "")
    
    # Обрезаем длинные сообщения для предварительного просмотра
    def truncate_text(text, max_len=50):
        return text[:max_len] + "..." if len(text) > max_len else text
    
    text = f"💬 <b>Управление Сообщениями</b>\n\n"
    text += f"📝 <b>Доступные сообщения:</b>\n\n"
    text += f"🎮 <b>После покупки:</b>\n"
    text += f"   {truncate_text(post_payment)}\n\n"
    text += f"⏳ <b>После окончания аренды:</b>\n"
    text += f"   {truncate_text(post_expire)}\n\n"
    text += f"⭐ <b>Бонус за отзыв:</b>\n"
    text += f"   {truncate_text(review_bonus)}\n\n"
    text += f"💡 <b>Выберите сообщение для редактирования:</b>"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("🎮 Сообщение после покупки", callback_data=prefix + "edit_post_payment"))
    kb.add(InlineKeyboardButton("⏳ Сообщение после окончания", callback_data=prefix + "edit_post_expire"))
    kb.add(InlineKeyboardButton("⭐ Сообщение бонуса за отзыв", callback_data=prefix + "edit_review_bonus"))
    kb.add(InlineKeyboardButton("📋 Просмотр всех сообщений", callback_data=prefix + "view_all_messages"))
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "messages_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "vip_panel"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_all_messages(c, m):
    """Показывает все сообщения полностью"""
    post_payment = config.get("post_payment_message", "")
    post_expire = config.get("post_expiration_message", "")
    review_bonus = config.get("review_bonus_message", "")
    
    text = f"📋 <b>Все сообщения бота</b>\n\n"
    text += f"🎮 <b>Сообщение после покупки:</b>\n"
    text += f"<code>{post_payment}</code>\n\n"
    text += f"⏳ <b>Сообщение после окончания аренды:</b>\n"
    text += f"<code>{post_expire}</code>\n\n"
    text += f"⭐ <b>Сообщение бонуса за отзыв:</b>\n"
    text += f"<code>{review_bonus}</code>"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("⬅️ Назад к управлению", callback_data=prefix + "messages_menu"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_edit_notifications_menu(c, m):
    """Показывает меню управления уведомлениями об изменении сообщений"""
    # Получаем текущие настройки
    notifications_enabled = config.get("message_edit_notifications_enabled", True)
    notification_message = config.get("message_edit_notification_message", "")
    
    # Обрезаем длинное сообщение для предварительного просмотра
    def truncate_text(text, max_len=100):
        return text[:max_len] + "..." if len(text) > max_len else text
    
    text = f"📝 <b>Уведомления об изменении сообщений</b>\n\n"
    text += f"⚠️ <b>Важно:</b> Автоматическое отслеживание изменений сообщений недоступно в текущей версии FunPayAPI.\n\n"
    text += f"⚙️ <b>Настройки:</b>\n"
    text += f"   🔄 Уведомления: Всегда включены\n\n"
    text += f"💬 <b>Шаблон уведомления:</b>\n"
    text += f"   {truncate_text(notification_message)}\n\n"
    text += f"💡 <b>Доступные переменные:</b>\n"
    text += f"   • {{author_id}} - ID автора сообщения\n"
    text += f"   • {{chat_id}} - ID чата\n"
    text += f"   • {{edit_time}} - время изменения\n"
    text += f"   • {{old_text}} - старое сообщение\n"
    text += f"   • {{new_text}} - новое сообщение\n\n"
    text += f"📋 <b>Выберите действие:</b>"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("✏️ Изменить шаблон уведомления", callback_data=prefix + "edit_notification_template"))
    kb.add(InlineKeyboardButton("📋 Просмотр полного шаблона", callback_data=prefix + "view_notification_template"))
    kb.add(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "edit_notifications_menu"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "vip_panel"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

def show_notification_template(c, m):
    """Показывает полный шаблон уведомления"""
    notification_message = config.get("message_edit_notification_message", "")
    
    text = f"📋 <b>Полный шаблон уведомления об изменении</b>\n\n"
    text += f"<code>{notification_message}</code>\n\n"
    text += f"💡 <b>Доступные переменные:</b>\n"
    text += f"   • {{author_id}} - ID автора сообщения\n"
    text += f"   • {{chat_id}} - ID чата\n"
    text += f"   • {{edit_time}} - время изменения\n"
    text += f"   • {{old_text}} - старое сообщение\n"
    text += f"   • {{new_text}} - новое сообщение"
    
    kb = InlineKeyboardMarkup(row_width=1)
    prefix = "vip_"
    kb.add(InlineKeyboardButton("⬅️ Назад к управлению", callback_data=prefix + "edit_notifications_menu"))
    
    c.telegram.bot.send_message(m.chat.id, text, reply_markup=kb, parse_mode="HTML")

# ===== INIT =====
def init_commands(c):
    if not c.telegram:
        logger.error("Telegram не инициализирован!")
        return
    bot = c.telegram.bot
    logger.info("VIPRoblox v3.5 initialized")
    logger.info(f"Telegram bot: {bot}")
    init_db()
    
    # Инициализируем систему управления лотами
    global global_c
    global_c = c
    
    # Восстанавливаем таймеры для активных заказов
    try:
        logger.info("Восстановление таймеров для активных заказов...")
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT order_id, buyer_id, chat_id, server_id, expires_at FROM orders WHERE status = 'active'")
            active_orders = cur.fetchall()
            
        now = time.time()
        restored_count = 0
        
        for order in active_orders:
            order_id, buyer_id, chat_id, server_id, expires_at = order
            
            if expires_at > now:
                # Находим подходящий аккаунт
                used_acc = None
                for acc in ACCOUNTS:
                    # Просто берем первый попавшийся аккаунт, так как мы не сохраняем использованный аккаунт в БД
                    # В большинстве случаев любой аккаунт может управлять сервером
                    used_acc = acc
                    break
                
                if used_acc:
                    update_order_timers(order_id, c, buyer_id, chat_id, server_id, used_acc)
                    restored_count += 1
                    logger.info(f"Восстановлен таймер для заказа #{order_id}")
                else:
                    logger.error(f"Не удалось найти аккаунт для восстановления таймера заказа #{order_id}")
        
        logger.info(f"Всего восстановлено таймеров: {restored_count}")
            
    except Exception as e:
        logger.error(f"Ошибка при восстановлении таймеров: {e}")

    # Запускаем периодическую проверку лотов
    try:
        periodic_lot_check()
        logger.info("Запущена периодическая проверка лотов")
    except Exception as e:
        logger.error(f"Ошибка запуска периодической проверки лотов: {e}")
    
    # Отправляем приветственное сообщение
    try:
        welcome_message = """✅ VIPRoblox инициализирован!

ℹ️ Версия: 5.0.0
⚙️ Настройки /vip_config

ℹ️ VIPRoblox by @tekzorr_fpc & @tekzorr_fpc"""
        c.telegram.bot.send_message(FUNPAY_USER_ID, welcome_message)
        logger.info("Приветственное сообщение отправлено")
    except Exception as e:
        logger.error(f"Ошибка отправки приветственного сообщения: {e}")

    @bot.message_handler(commands=["vip_config"])
    def _cmd(m):
        logger.info(f"Команда /vip_config получена от пользователя {m.from_user.id}")
        try:
            roblox_server_config_panel(c, m)
        except Exception as e:
            logger.error(f"Ошибка в roblox_server_config_panel: {e}")
            bot.send_message(m.chat.id, f"❌ Ошибка: {e}")
    
    # Отладочный обработчик для всех сообщений
    @bot.message_handler(func=lambda m: True)
    def _debug_handler(m):
        if m.text and m.text.startswith('/'):
            logger.info(f"Получена команда: {m.text} от пользователя {m.from_user.id}")

    @bot.callback_query_handler(func=lambda call: call.data.startswith("vip_"))
    def _cb(call):
        chat_id = call.message.chat.id
        data = call.data
        bot.answer_callback_query(call.id)
        prefix = "vip_"
        action = data[len(prefix):]

        if action == "add_server":
            bot.send_message(chat_id, "Введите Server ID:")
            bot.register_next_step_handler(call.message, lambda m: handle_add_server(m, bot, c))
        elif action == "del_server_menu":
            if not SERVER_IDS:
                bot.send_message(chat_id, "Нет серверов")
                return
            kb = InlineKeyboardMarkup(row_width=1)
            for i, sid in enumerate(SERVER_IDS):
                kb.add(InlineKeyboardButton(f"Сервер {sid}", callback_data=f"vip_del_server_{i}"))
            kb.add(InlineKeyboardButton("❌ Назад", callback_data="vip_vip_panel"))
            bot.send_message(chat_id, "Выберите сервер:", reply_markup=kb)
        elif action.startswith("del_server_"):
            try:
                idx = int(action.split("_")[-1])
                if idx < 0 or idx >= len(SERVER_IDS):
                    bot.send_message(chat_id, "❌ Неверный индекс сервера")
                    return
                    
                deleted_server = SERVER_IDS.pop(idx)
                config["server_ids"] = SERVER_IDS
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                
                logger.info(f"Администратор удалил сервер: {deleted_server}")
                
                # Отправляем уведомление в админ-панель
                try:
                    kb = InlineKeyboardMarkup(row_width=1)
                    kb.add(InlineKeyboardButton("🔄 Обновить панель", callback_data="vip_vip_panel"))
                    bot.send_message(chat_id, f"🗑️ <b>Сервер удален</b>\n\n📋 Server ID: <code>{deleted_server}</code>\n📊 Осталось серверов: {len(SERVER_IDS)}", 
                                   reply_markup=kb, parse_mode="HTML")
                except Exception as e:
                    logger.error(f"Ошибка отправки уведомления об удалении сервера: {e}")
                    
                roblox_server_config_panel(c, call.message)
            except Exception as e:
                logger.error(f"Ошибка при удалении сервера: {e}")
                bot.send_message(chat_id, f"❌ Ошибка при удалении сервера: {e}")
        elif action == "add_account":
            bot.send_message(chat_id, "Отправьте .ROBLOSECURITY cookie:")
            bot.register_next_step_handler(call.message, handle_add_account)
        elif action == "del_account_menu":
            if not ACCOUNTS:
                bot.send_message(chat_id, "Нет аккаунтов")
                return
            kb = InlineKeyboardMarkup(row_width=1)
            for i in range(len(ACCOUNTS)):
                kb.add(InlineKeyboardButton(f"Акк #{i+1}", callback_data=f"vip_del_acc_{i}"))
            kb.add(InlineKeyboardButton("❌ Назад", callback_data="vip_vip_panel"))
            bot.send_message(chat_id, "Выберите аккаунт:", reply_markup=kb)
        elif action.startswith("del_acc_"):
            try:
                idx = int(action.split("_")[-1])
                if idx < 0 or idx >= len(ACCOUNTS):
                    bot.send_message(chat_id, "❌ Неверный индекс аккаунта")
                    return
                    
                deleted_account = ACCOUNTS.pop(idx)
                config["accounts"] = ACCOUNTS
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                
                bot.send_message(chat_id, f"✅ Аккаунт #{idx+1} успешно удален!")
                logger.info(f"Администратор удалил аккаунт #{idx+1}")
                
                # Отправляем уведомление в админ-панель
                try:
                    kb = InlineKeyboardMarkup(row_width=1)
                    kb.add(InlineKeyboardButton("🔄 Обновить панель", callback_data="vip_vip_panel"))
                    bot.send_message(chat_id, f"🗑️ <b>Аккаунт удален</b>\n\n📋 Номер аккаунта: #{idx+1}\n📊 Осталось аккаунтов: {len(ACCOUNTS)}", 
                                   reply_markup=kb, parse_mode="HTML")
                except Exception as e:
                    logger.error(f"Ошибка отправки уведомления об удалении аккаунта: {e}")
                    
                roblox_server_config_panel(c, call.message)
            except Exception as e:
                logger.error(f"Ошибка при удалении аккаунта: {e}")
                bot.send_message(chat_id, f"❌ Ошибка при удалении аккаунта: {e}")
        elif action == "send_logs":
            if os.path.exists(log_path):
                # Получаем информацию о файле
                file_size = os.path.getsize(log_path)
                file_size_mb = file_size / (1024 * 1024)
                
                # Читаем последние 10 строк лога
                try:
                    with open(log_path, "r", encoding="utf-8") as f:
                        lines = f.readlines()
                        last_lines = lines[-10:] if len(lines) > 10 else lines
                        # Экранируем HTML теги, чтобы не ломать разметку
                        last_logs = "".join(last_lines).strip().replace("<", "&lt;").replace(">", "&gt;")
                except Exception as e:
                    last_logs = f"Не удалось прочитать последние записи: {e}"
                
                # Отправляем информацию о логе
                info_text = f"📋 <b>Информация о логах</b>\n\n"
                info_text += f"📁 Размер файла: {file_size_mb:.2f} MB\n"
                info_text += f"📄 Всего записей: {len(lines) if 'lines' in locals() else 'Неизвестно'}\n\n"
                info_text += f"📝 <b>Последние записи:</b>\n"
                info_text += f"<code>{last_logs}</code>"
                
                try:
                    bot.send_message(chat_id, info_text, parse_mode="HTML")
                except Exception as e:
                    bot.send_message(chat_id, f"❌ Ошибка отправки логов (HTML parse error?): {e}")
                    # Попытка отправить без HTML
                    bot.send_message(chat_id, f"📋 Логи (plain text):\n\n{last_logs}")
                
                # Создаем клавиатуру с дополнительными действиями
                kb = InlineKeyboardMarkup(row_width=1)
                kb.add(InlineKeyboardButton("📥 Скачать полный лог", callback_data="vip_download_logs"))
                kb.add(InlineKeyboardButton("🗑️ Очистить логи", callback_data="vip_clear_logs"))
                kb.add(InlineKeyboardButton("🔄 Обновить", callback_data="vip_send_logs"))
                kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="vip_vip_panel"))
                
                bot.send_message(chat_id, "Выберите действие:", reply_markup=kb)
            else:
                bot.send_message(chat_id, "❌ Файл логов не найден")
        elif action == "toggle_refund":
            config["auto_refund"] = not config.get("auto_refund", False)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            bot.send_message(chat_id, f"Авто-возврат: {'Вкл' if config['auto_refund'] else 'Выкл'}")
            roblox_server_config_panel(c, call.message)
        elif action == "vip_panel":
            roblox_server_config_panel(c, call.message)
        elif action == "settings_menu":
            show_settings_menu(c, call.message)
        elif action == "auto_refund_menu":
            show_auto_refund_menu(c, call.message)
        elif action == "toggle_auto_disable_lots":
            config["auto_disable_lots"] = not config.get("auto_disable_lots", True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            
            status = "включено" if config["auto_disable_lots"] else "отключено"
            bot.send_message(chat_id, f"✅ Авто-скрытие лотов при нехватке серверов {status}")
            show_lots_menu(c, call.message)
        elif action == "toggle_auto_refund":
            config["auto_refund"] = not config.get("auto_refund", False)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            status = "включен" if config["auto_refund"] else "отключен"
            status_emoji = "🟢" if config["auto_refund"] else "🔴"
            status_message = f"✅ <b>Авто-возврат {status_emoji} {status.upper()}</b>\n\n⚙️ Выберите действие ниже:"
            
            # Обновляем существующее сообщение вместо создания нового
            try:
                # Создаем новое меню с обновленным текстом
                lines = [get_username_sync(acc) for acc in ACCOUNTS]
                accounts_text = "\n".join(lines) if lines else "Нет аккаунтов"
                game_name = get_game_name(GAME_ID)
                servers_text = ", ".join(SERVER_IDS) if SERVER_IDS else "Нет серверов"
                
                # Получаем информацию о пуле серверов
                pool_info = get_server_pool_info()
                pool_text = f"🖥️ <b>Пул серверов:</b>\n"
                pool_text += f"   📊 Всего серверов: {pool_info['total']}\n"
                pool_text += f"   🟢 Свободно: {pool_info['free']}\n"
                pool_text += f"   🔴 Занято: {pool_info['occupied']}"
                
                # Получаем статистику
                stats = get_statistics()
                stats_text = f"📊 Статистика: {stats['total']['hours']}ч сдано, {stats['total']['earnings']:.2f}₽ заработано"
                
                panel_text = (
                    f"🎮 <b>VIPRoblox v5.0.0</b>\n"
                    f"👨‍💻 Автор: @tekzorr_fpc & @tekzorr_fpc\n"
                    f"🕹️ Игра: {game_name}\n"
                    f"🕹 Серверы: {servers_text}\n"
                    f"👨‍🦲 Аккаунты:\n{accounts_text}\n\n"
                    f"{pool_text}\n\n"
                    f"{stats_text}\n\n"
                    f"⚙️ Выберите действие ниже:"
                )
                
                # Добавляем статусное сообщение
                panel_text += f"\n\n{status_message}"
                
                # Создаем клавиатуру
                kb = InlineKeyboardMarkup()
                prefix = "vip_"
                
                # Первый ряд: Сервера и Аккаунты
                kb.row(
                    InlineKeyboardButton("🖥️ Сервера", callback_data=prefix + "servers_menu"),
                    InlineKeyboardButton("👤 Аккаунты", callback_data=prefix + "accounts_menu")
                )
                
                # Второй ряд: Авто-возврат (переключатель)
                auto_refund_status = "🟢" if config.get("auto_refund") else "🔴"
                kb.row(InlineKeyboardButton(f"{auto_refund_status} Авто-возврат", callback_data=prefix + "toggle_auto_refund"))
                
                # Третий ряд: История заказов и Статистика
                kb.row(
                    InlineKeyboardButton("📜 История заказов", callback_data=prefix + "orders_history"),
                    InlineKeyboardButton("📊 Статистика", callback_data=prefix + "statistics_menu")
                )
                
                # Четвертый ряд: Активировать лоты (переключатель)
                lots_enabled = config.get("lot_management_enabled", True)
                lots_status_btn = "🟢" if lots_enabled else "🔴"
                kb.row(InlineKeyboardButton(f"{lots_status_btn} Активировать лоты", callback_data=prefix + "toggle_lots"))
                
                # Пятый ряд: Логи и Шаблон сообщений
                kb.row(
                    InlineKeyboardButton("📋 Логи", callback_data=prefix + "send_logs"),
                    InlineKeyboardButton("📝 Шаблон сообщений", callback_data=prefix + "messages_menu")
                )
                
                # Шестой ряд: Настройки
                kb.row(InlineKeyboardButton("⚙️ Настройки", callback_data=prefix + "settings_menu"))
                
                # Кнопка обновить внизу
                kb.row(InlineKeyboardButton("🔄 Обновить", callback_data=prefix + "vip_panel"))
                
                # Обновляем сообщение
                c.telegram.bot.edit_message_text(
                    chat_id=call.message.chat.id,
                    message_id=call.message.message_id,
                    text=panel_text,
                    reply_markup=kb,
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.error(f"Ошибка обновления сообщения: {e}")
                roblox_server_config_panel(c, call.message, status_message)
        elif action == "refund_stats":
            # Показываем статистику возвратов
            with sqlite3.connect(DB_FILE) as conn:
                cur = conn.execute("SELECT COUNT(*) FROM refunds")
                refunded_orders = cur.fetchone()[0]
                
                cur = conn.execute("SELECT COUNT(*) FROM orders")
                total_orders = cur.fetchone()[0]
                
                # Получаем общую сумму возвратов
                cur = conn.execute("SELECT SUM(amount) FROM refunds")
                total_refunded = cur.fetchone()[0] or 0
                
                refund_rate = (refunded_orders / total_orders * 100) if total_orders > 0 else 0
            
            text = f"📊 <b>Статистика возвратов</b>\n\n"
            text += f"💰 <b>Всего возвратов:</b> {refunded_orders}\n"
            text += f"📦 <b>Всего заказов:</b> {total_orders}\n"
            text += f"📈 <b>Процент возвратов:</b> {refund_rate:.1f}%\n"
            text += f"💵 <b>Сумма возвратов:</b> {total_refunded:.2f}₽\n\n"
            text += f"💡 <b>Информация:</b>\n"
            text += f"• Возвраты происходят при отсутствии серверов\n"
            text += f"• Средства возвращаются на баланс FunPay\n"
            text += f"• Покупатели получают уведомления"
            
            kb = InlineKeyboardMarkup(row_width=1)
            kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="vip_auto_refund_menu"))
            bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
        elif action == "bonuses_menu":
            show_bonuses_menu(c, call.message)
        elif action == "lots_menu":
            show_lots_menu(c, call.message)
        elif action.startswith("lot_details_"):
            hours = int(action.split("_")[-1])
            show_lot_details(c, call.message, hours)
        elif action == "servers_menu":
            show_servers_menu(c, call.message)
        elif action == "accounts_menu":
            show_accounts_menu(c, call.message)
        elif action == "statistics_menu":
            show_statistics_menu(c, call.message)
        elif action == "reviews_menu":
            show_reviews_menu(c, call.message)
        elif action == "messages_menu":
            show_messages_menu(c, call.message)
        elif action == "view_all_messages":
            show_all_messages(c, call.message)
        elif action == "edit_notifications_menu":
            show_edit_notifications_menu(c, call.message)
        elif action == "view_notification_template":
            show_notification_template(c, call.message)
        elif action == "edit_notification_template":
            bot.send_message(chat_id, "Введите новый шаблон уведомления об изменении сообщения:\n\n💡 Доступные переменные:\n{author_id} - ID автора сообщения\n{chat_id} - ID чата\n{edit_time} - время изменения\n{old_text} - старое сообщение\n{new_text} - новое сообщение")
            bot.register_next_step_handler(call.message, handle_set_edit_notification_template)
        elif action == "edit_post_payment":
            bot.send_message(chat_id, "Введите новое сообщение после покупки:\n\n💡 Доступные переменные:\n{link} - ссылка на сервер\n{hours} - количество часов аренды\n{order_id} - номер заказа\n{price} - цена заказа\n{buyer_id} - ID покупателя\n{server_id} - ID сервера\n{chat_id} - ID чата")
            bot.register_next_step_handler(call.message, handle_set_post_payment_msg)
        elif action == "edit_post_expire":
            bot.send_message(chat_id, "Введите новое сообщение после окончания аренды:\n\n💡 Доступные переменные:\n{order_id} - номер заказа\n{hours} - количество часов аренды\n{buyer_id} - ID покупателя\n{server_id} - ID сервера\n{chat_id} - ID чата")
            bot.register_next_step_handler(call.message, handle_set_post_expire_msg)
        elif action == "edit_review_bonus":
            bot.send_message(chat_id, "Введите новое сообщение бонуса за отзыв:\n\n💡 Доступные переменные:\n{bonus_hours} - количество часов бонуса\n{order_id} - номер заказа\n{buyer_id} - ID покупателя\n{chat_id} - ID чата")
            bot.register_next_step_handler(call.message, handle_set_review_bonus_msg)
        elif action == "review_settings":
            # Показываем настройки бонусов за отзывы
            bonus_enabled = config.get("review_bonus_enabled", True)
            bonus_hours = config.get("review_bonus_hours", 1)
            
            text = f"⚙️ <b>Настройки бонусов за отзывы</b>\n\n"
            text += f"🔄 <b>Система бонусов:</b> {'Включена' if bonus_enabled else 'Отключена'}\n"
            text += f"⏰ <b>Бонус за отзыв:</b> {bonus_hours} час(а/ов)\n\n"
            text += f"💡 <b>Как изменить:</b>\n"
            text += f"• Включить/выключить систему бонусов\n"
            text += f"• Изменить количество часов бонуса"
            
            kb = InlineKeyboardMarkup(row_width=1)
            prefix = "vip_"
            kb.add(InlineKeyboardButton(f"🔄 {'Выключить' if bonus_enabled else 'Включить'} бонусы", callback_data=prefix + "toggle_review_bonus"))
            kb.add(InlineKeyboardButton("⏰ Изменить часы бонуса", callback_data=prefix + "change_bonus_hours"))
            kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "reviews_menu"))
            
            bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
        elif action == "toggle_review_bonus":
            config["review_bonus_enabled"] = not config.get("review_bonus_enabled", True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            bot.send_message(chat_id, f"✅ Система бонусов за отзывы: {'включена' if config['review_bonus_enabled'] else 'отключена'}")
            show_reviews_menu(c, call.message)
        elif action == "change_bonus_hours":
            bot.send_message(chat_id, "Введите количество часов бонуса за отзыв:")
            bot.register_next_step_handler(call.message, handle_change_bonus_hours)
        elif action.startswith("end_rental_"):
            server_id = action.split("_")[-1]
            
            # Показываем выбор типа остановки
            text = f"⏹️ <b>Досрочная остановка сервера {server_id}</b>\n\n"
            text += f"🔧 <b>Что произойдет:</b>\n"
            text += f"• Сервер будет выключен\n"
            text += f"• Ссылка будет обновлена\n"
            text += f"• Таймеры будут отменены\n\n"
            text += f"💰 <b>Выберите тип остановки:</b>"
            
            kb = InlineKeyboardMarkup(row_width=1)
            kb.add(InlineKeyboardButton("💰 С возвратом средств", callback_data=f"vip_stop_with_refund_{server_id}"))
            kb.add(InlineKeyboardButton("🚫 Без возврата средств", callback_data=f"vip_stop_without_refund_{server_id}"))
            kb.add(InlineKeyboardButton("❌ Отмена", callback_data="vip_servers_menu"))
            
            bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
        elif action.startswith("stop_with_refund_"):
            server_id = action.split("_")[-1]
            result = end_rental_early(server_id, c, refund=True)
            if result['success']:
                # Уведомляем админа
                try:
                    c.telegram.bot.send_message(FUNPAY_USER_ID, f"✅ Аренда сервера {server_id} (заказ #{result['order_id']}) досрочно завершена с возвратом средств.\n\n🔧 Сервер выключен и ссылка обновлена.\n💰 Средства возвращены.")
                except Exception as e:
                    logger.error(f"Не удалось отправить уведомление админу: {e}")
                
                bot.send_message(chat_id, f"✅ Аренда сервера {server_id} досрочно завершена с возвратом средств\n\n🔧 Сервер выключен и ссылка обновлена\n💰 Средства возвращены")
                show_servers_menu(c, call.message)
            else:
                error_msg = result.get('error', 'Неизвестная ошибка')
                bot.send_message(chat_id, f"❌ Не удалось завершить аренду сервера {server_id}\n\nОшибка: {error_msg}")
        elif action.startswith("stop_without_refund_"):
            server_id = action.split("_")[-1]
            result = end_rental_early(server_id, c, refund=False)
            if result['success']:
                # Уведомляем админа
                try:
                    c.telegram.bot.send_message(FUNPAY_USER_ID, f"✅ Аренда сервера {server_id} (заказ #{result['order_id']}) досрочно завершена без возврата средств.\n\n🔧 Сервер выключен и ссылка обновлена.")
                except Exception as e:
                    logger.error(f"Не удалось отправить уведомление админу: {e}")
                
                bot.send_message(chat_id, f"✅ Аренда сервера {server_id} досрочно завершена без возврата средств\n\n🔧 Сервер выключен и ссылка обновлена")
                show_servers_menu(c, call.message)
            else:
                error_msg = result.get('error', 'Неизвестная ошибка')
                bot.send_message(chat_id, f"❌ Не удалось завершить аренду сервера {server_id}\n\nОшибка: {error_msg}")
        elif action == "download_logs":
            if os.path.exists(log_path):
                with open(log_path, "rb") as f:
                    bot.send_document(chat_id, f, caption="📋 Полный файл логов")
            else:
                bot.send_message(chat_id, "❌ Файл логов не найден")
        elif action == "clear_logs":
            try:
                # Очищаем файл логов
                with open(log_path, "w", encoding="utf-8") as f:
                    f.write("")
                logger.info("Логи очищены администратором")
                bot.send_message(chat_id, "✅ Логи успешно очищены")
            except Exception as e:
                logger.error(f"Ошибка при очистке логов: {e}")
                bot.send_message(chat_id, f"❌ Ошибка при очистке логов: {e}")
        elif action == "toggle_bonuses":
            # Переключаем систему бонусов
            bonus_settings = config.get("bonus_settings", {"enabled": True, "rules": []})
            bonus_settings["enabled"] = not bonus_settings.get("enabled", True)
            config["bonus_settings"] = bonus_settings
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            status = "включена" if bonus_settings["enabled"] else "отключена"
            bot.send_message(chat_id, f"✅ Система бонусов {status}")
            show_bonuses_menu(c, call.message)
        elif action == "add_bonus_rule":
            bot.send_message(chat_id, "Введите правило бонуса в формате:\n\n<code>купить_часов:получить_часов</code>\n\nНапример: <code>5:1</code> (купи 5 часов - получи 1 час в подарок)")
            bot.register_next_step_handler(call.message, lambda m: handle_add_bonus_rule(m, bot, c))
        elif action == "give_manual_bonus":
            bot.send_message(chat_id, "🎁 Введите номер заказа (без #), которому нужно выдать бонус:\n\n💡 Например: <code>AD234F56</code>")
            bot.register_next_step_handler(call.message, lambda m: handle_give_manual_bonus(m, bot, c))
        elif action == "edit_bonus_rules":
            # Показываем список правил для редактирования
            bonus_settings = config.get("bonus_settings", {"enabled": True, "rules": []})
            rules = bonus_settings.get("rules", [])
            
            if not rules:
                bot.send_message(chat_id, "❌ Нет правил для редактирования")
                return
            
            text = "✏️ <b>Выберите правило для редактирования:</b>\n\n"
            kb = InlineKeyboardMarkup(row_width=1)
            prefix = "vip_"
            
            for i, rule in enumerate(rules):
                text += f"{i+1}. Купи {rule['buy']} час(а/ов) → получи {rule['get']} час(а/ов)\n"
                kb.add(InlineKeyboardButton(
                    f"✏️ {rule['buy']}ч → {rule['get']}ч", 
                    callback_data=prefix + f"edit_rule_{i}"
                ))
            
            kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "bonuses_menu"))
            bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
        elif action == "delete_bonus_rule":
            # Показываем список правил для удаления
            bonus_settings = config.get("bonus_settings", {"enabled": True, "rules": []})
            rules = bonus_settings.get("rules", [])
            
            if not rules:
                bot.send_message(chat_id, "❌ Нет правил для удаления")
                return
            
            text = "🗑️ <b>Выберите правило для удаления:</b>\n\n"
            kb = InlineKeyboardMarkup(row_width=1)
            prefix = "vip_"
            
            for i, rule in enumerate(rules):
                text += f"{i+1}. Купи {rule['buy']} час(а/ов) → получи {rule['get']} час(а/ов)\n"
                kb.add(InlineKeyboardButton(
                    f"🗑️ {rule['buy']}ч → {rule['get']}ч", 
                    callback_data=prefix + f"delete_rule_{i}"
                ))
            
            kb.add(InlineKeyboardButton("⬅️ Назад", callback_data=prefix + "bonuses_menu"))
            bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
        elif action.startswith("edit_rule_"):
            # Редактирование правила
            rule_index = int(action.split("_")[-1])
            bonus_settings = config.get("bonus_settings", {"enabled": True, "rules": []})
            rules = bonus_settings.get("rules", [])
            
            if rule_index >= len(rules):
                bot.send_message(chat_id, "❌ Неверный индекс правила")
                return
            
            rule = rules[rule_index]
            bot.send_message(chat_id, f"Редактируем правило: Купи {rule['buy']} час(а/ов) → получи {rule['get']} час(а/ов)\n\nВведите новое правило в формате:\n\n<code>купить_часов:получить_часов</code>")
            bot.register_next_step_handler(call.message, lambda m: handle_edit_bonus_rule(m, bot, c, rule_index))
        elif action.startswith("delete_rule_"):
            # Удаление правила
            rule_index = int(action.split("_")[-1])
            bonus_settings = config.get("bonus_settings", {"enabled": True, "rules": []})
            rules = bonus_settings.get("rules", [])
            
            if rule_index >= len(rules):
                bot.send_message(chat_id, "❌ Неверный индекс правила")
                return
            
            deleted_rule = rules.pop(rule_index)
            bonus_settings["rules"] = rules
            config["bonus_settings"] = bonus_settings
            
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            
            bot.send_message(chat_id, f"✅ Правило удалено!\n\n📋 Было: Купи {deleted_rule['buy']} час(а/ов) → получи {deleted_rule['get']} час(а/ов)")
            show_bonuses_menu(c, call.message)
        elif action == "orders_history":
            show_orders_history(c, call.message)
        elif action == "toggle_lots":
            # Переключаем VIP лоты на FunPay
            try:
                # Сначала проверяем, есть ли VIP лоты
                vip_lots = find_vip_lots(c)
                if not vip_lots:
                    status_message = "❌ <b>VIP лоты не найдены!</b>\n\n💡 Создайте лоты на FunPay с тегом <code>vip:количество_часов</code> в названии"
                    roblox_server_config_panel(c, call.message, status_message)
                    return
                
                # Определяем, нужно ли активировать или деактивировать
                active_lots = [lot for lot in vip_lots if lot['active']]
                activate = len(active_lots) == 0  # Если нет активных, то активируем
                
                # Выполняем действие
                result = toggle_vip_lots(c, activate)
                
                if result['success']:
                    action_text = "АКТИВИРОВАНЫ" if activate else "ДЕАКТИВИРОВАНЫ"
                    status_emoji = "🟢" if activate else "🔴"
                    status_message = f"✅ <b>VIP лоты {status_emoji} {action_text}</b>\n\n{result['message']}"
                    
                    if 'warnings' in result:
                        warnings_text = "\n".join([f"⚠️ {warning}" for warning in result['warnings']])
                        status_message += f"\n\n{warnings_text}"
                else:
                    status_message = f"❌ <b>Ошибка работы с лотами</b>\n\n{result['error']}"
                
                roblox_server_config_panel(c, call.message, status_message)
                
            except Exception as e:
                logger.error(f"Ошибка при переключении VIP лотов: {e}")
                status_message = f"❌ <b>Ошибка работы с лотами</b>\n\n{str(e)}"
                roblox_server_config_panel(c, call.message, status_message)
        elif action == "activate_vip_lots":
            # Активируем все VIP лоты
            try:
                result = toggle_vip_lots(c, activate=True)
                if result['success']:
                    status_message = f"✅ <b>VIP лоты 🟢 АКТИВИРОВАНЫ</b>\n\n{result['message']}"
                    if 'warnings' in result:
                        warnings_text = "\n".join([f"⚠️ {warning}" for warning in result['warnings']])
                        status_message += f"\n\n{warnings_text}"
                else:
                    status_message = f"❌ <b>Ошибка активации лотов</b>\n\n{result['error']}"
                show_lots_menu(c, call.message, status_message)
            except Exception as e:
                logger.error(f"Ошибка при активации VIP лотов: {e}")
                status_message = f"❌ <b>Ошибка активации лотов</b>\n\n{str(e)}"
                show_lots_menu(c, call.message, status_message)
        elif action == "deactivate_vip_lots":
            # Деактивируем все VIP лоты
            try:
                result = toggle_vip_lots(c, activate=False)
                if result['success']:
                    status_message = f"✅ <b>VIP лоты 🔴 ДЕАКТИВИРОВАНЫ</b>\n\n{result['message']}"
                    if 'warnings' in result:
                        warnings_text = "\n".join([f"⚠️ {warning}" for warning in result['warnings']])
                        status_message += f"\n\n{warnings_text}"
                else:
                    status_message = f"❌ <b>Ошибка деактивации лотов</b>\n\n{result['error']}"
                show_lots_menu(c, call.message, status_message)
            except Exception as e:
                logger.error(f"Ошибка при деактивации VIP лотов: {e}")
                status_message = f"❌ <b>Ошибка деактивации лотов</b>\n\n{str(e)}"
                show_lots_menu(c, call.message, status_message)

    c.add_telegram_commands(UUID, [("vip_config", "Панель VIP-сервера", True)])

def handle_edit_bonus_rule(m, bot, c, rule_index):
    """Обработчик редактирования правила бонуса"""
    try:
        text = m.text.strip()
        logger.info(f"Редактируем правило бонуса #{rule_index}: '{text}'")
        
        # Парсим формат "купить:получить"
        if ":" not in text:
            bot.send_message(m.chat.id, "❌ Неверный формат! Используйте: <code>купить_часов:получить_часов</code>", parse_mode="HTML")
            return
        
        try:
            buy_hours, get_hours = text.split(":")
            buy_hours = int(buy_hours.strip())
            get_hours = int(get_hours.strip())
            
            if buy_hours <= 0 or get_hours <= 0:
                bot.send_message(m.chat.id, "❌ Количество часов должно быть больше 0")
                return
                
            if get_hours >= buy_hours:
                bot.send_message(m.chat.id, "❌ Бонусные часы должны быть меньше покупаемых")
                return
                
        except ValueError:
            bot.send_message(m.chat.id, "❌ Неверный формат чисел! Используйте только цифры")
            return
        
        # Обновляем правило
        bonus_settings = config.get("bonus_settings", {"enabled": True, "rules": []})
        rules = bonus_settings.get("rules", [])
        
        if rule_index >= len(rules):
            bot.send_message(m.chat.id, "❌ Неверный индекс правила")
            return
        
        # Проверяем, не существует ли уже такое правило (кроме текущего)
        for i, rule in enumerate(rules):
            if i != rule_index and rule["buy"] == buy_hours:
                bot.send_message(m.chat.id, f"❌ Правило для {buy_hours} часов уже существует")
                return
        
        # Обновляем правило
        old_rule = rules[rule_index]
        rules[rule_index] = {
            "buy": buy_hours,
            "get": get_hours,
            "description": f"Купи {buy_hours} час(а/ов) - получи {get_hours} час(а/ов) в подарок"
        }
        
        bonus_settings["rules"] = rules
        config["bonus_settings"] = bonus_settings
        
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        
        bot.send_message(m.chat.id, f"✅ Правило обновлено!\n\n📋 Было: Купи {old_rule['buy']} час(а/ов) → получи {old_rule['get']} час(а/ов)\n📋 Стало: Купи {buy_hours} час(а/ов) → получи {get_hours} час(а/ов)")
        show_bonuses_menu(c, m)
        
    except Exception as e:
        logger.error(f"Ошибка при редактировании правила бонуса: {e}")
        bot.send_message(m.chat.id, f"❌ Ошибка при редактировании правила: {e}")

def handle_add_bonus_rule(m, bot, c):
    """Обработчик добавления правила бонуса"""
    try:
        text = m.text.strip()
        logger.info(f"Добавляем правило бонуса: '{text}'")
        
        # Парсим формат "купить:получить"
        if ":" not in text:
            bot.send_message(m.chat.id, "❌ Неверный формат! Используйте: <code>купить_часов:получить_часов</code>", parse_mode="HTML")
            return
        
        try:
            buy_hours, get_hours = text.split(":")
            buy_hours = int(buy_hours.strip())
            get_hours = int(get_hours.strip())
            
            if buy_hours <= 0 or get_hours <= 0:
                bot.send_message(m.chat.id, "❌ Количество часов должно быть больше 0")
                return
                
            if get_hours >= buy_hours:
                bot.send_message(m.chat.id, "❌ Бонусные часы должны быть меньше покупаемых")
                return
                
        except ValueError:
            bot.send_message(m.chat.id, "❌ Неверный формат чисел! Используйте только цифры")
            return
        
        # Добавляем правило
        bonus_settings = config.get("bonus_settings", {"enabled": True, "rules": []})
        if "rules" not in bonus_settings:
            bonus_settings["rules"] = []
            
        # Проверяем, не существует ли уже такое правило
        for rule in bonus_settings["rules"]:
            if rule["buy"] == buy_hours:
                bot.send_message(m.chat.id, f"❌ Правило для {buy_hours} часов уже существует")
                return
        
        new_rule = {
            "buy": buy_hours,
            "get": get_hours,
            "description": f"Купи {buy_hours} час(а/ов) - получи {get_hours} час(а/ов) в подарок"
        }
        
        bonus_settings["rules"].append(new_rule)
        config["bonus_settings"] = bonus_settings
        
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        
        bot.send_message(m.chat.id, f"✅ Правило добавлено!\n\n📋 Купи {buy_hours} час(а/ов) → получи {get_hours} час(а/ов)")
        show_bonuses_menu(c, m)
        
    except Exception as e:
        logger.error(f"Ошибка при добавлении правила бонуса: {e}")
        bot.send_message(m.chat.id, f"❌ Ошибка при добавлении правила: {e}")

def handle_give_manual_bonus(m, bot, c):
    """Обработчик ручной выдачи бонуса"""
    try:
        order_id = m.text.strip().replace("#", "")
        if not order_id:
            bot.send_message(m.chat.id, "❌ Номер заказа не может быть пустым")
            return
            
        # Ищем заказ в БД
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT buyer_id, chat_id, server_id FROM orders WHERE order_id = ?", (order_id,))
            result = cur.fetchone()
            
        if not result:
            bot.send_message(m.chat.id, f"❌ Заказ #{order_id} не найден в базе данных")
            return
            
        buyer_id, chat_id, server_id = result
        
        # Спрашиваем количество часов
        msg = bot.send_message(m.chat.id, f"✅ Заказ #{order_id} найден!\n\nВведите количество часов бонуса (например: 1):")
        bot.register_next_step_handler(msg, lambda m2: process_manual_bonus_hours(m2, bot, c, order_id, buyer_id, chat_id, server_id))
            
    except Exception as e:
        logger.error(f"Ошибка при ручной выдаче бонуса: {e}")
        bot.send_message(m.chat.id, f"❌ Ошибка: {e}")

def process_manual_bonus_hours(m, bot, c, order_id, buyer_id, chat_id, server_id):
    try:
        try:
            bonus_hours = int(m.text.strip())
        except ValueError:
             bot.send_message(m.chat.id, "❌ Введите корректное число")
             return

        if bonus_hours <= 0:
             bot.send_message(m.chat.id, "❌ Количество часов должно быть больше 0")
             return

        # Находим аккаунт для сервера
        used_acc = None
        for acc in ACCOUNTS:
            if regenerate_link(acc, server_id):
                used_acc = acc
                break
        
        if not used_acc:
            bot.send_message(m.chat.id, "❌ Не найден рабочий аккаунт для этого сервера")
            return

        # Выдаем бонус
        if add_bonus_time_to_order(order_id, bonus_hours, c, buyer_id, chat_id, server_id, used_acc):
            # Отмечаем, что бонус выдан
            mark_review_bonus_given(order_id)
            
            # Отправляем сообщение покупателю
            c.send_message(chat_id, f"🎁 Вам начислен бонус: +{bonus_hours} час(а/ов) к аренде!\n📋 Заказ: #{order_id}")
            
            bot.send_message(m.chat.id, f"✅ Бонус успешно выдан!\n\n🎁 Заказ: #{order_id}\n⏰ Добавлено: {bonus_hours} ч.")
        else:
            bot.send_message(m.chat.id, "❌ Не удалось выдать бонус (возможно заказ уже истек или произошла ошибка)")

    except Exception as e:
        logger.error(f"Ошибка при обработке часов бонуса: {e}")
        bot.send_message(m.chat.id, f"❌ Ошибка: {e}")

def handle_add_server(m, bot, c):
    logger.info(f"=== ВЫЗВАНА ФУНКЦИЯ handle_add_server ===")
    logger.info(f"Получен текст: '{m.text}' от пользователя {m.from_user.id}")
    
    try:
        sid = m.text.strip()
        logger.info(f"Обрабатываем Server ID: '{sid}'")
        
        if not sid:
            logger.info("Server ID пустой, отправляем ошибку")
            bot.send_message(m.chat.id, "❌ Server ID не может быть пустым")
            return
            
        if sid in SERVER_IDS:
            logger.info(f"Сервер {sid} уже существует")
            bot.send_message(m.chat.id, f"❌ Сервер {sid} уже существует в списке")
            return
            
        logger.info(f"Добавляем сервер {sid} в список")
        SERVER_IDS.append(sid)
        config["server_ids"] = SERVER_IDS
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        
        logger.info(f"Администратор добавил сервер: {sid}")
        
        # Отправляем простое уведомление
        logger.info("Пытаемся отправить уведомление...")
        try:
            bot.send_message(m.chat.id, f"✅ Сервер {sid} добавлен! Всего серверов: {len(SERVER_IDS)}")
            logger.info(f"✅ Уведомление о добавлении сервера {sid} отправлено успешно")
            
            # Открываем главное меню
            try:
                roblox_server_config_panel(c, m)
                logger.info("Главное меню открыто после добавления сервера")
            except Exception as e2:
                logger.error(f"Ошибка открытия главного меню: {e2}")
                
        except Exception as e:
            logger.error(f"❌ Ошибка отправки уведомления о добавлении сервера: {e}")
            
    except Exception as e:
        logger.error(f"❌ Ошибка при добавлении сервера: {e}")
        try:
            bot.send_message(m.chat.id, f"❌ Ошибка при добавлении сервера: {e}")
        except Exception as e2:
            logger.error(f"❌ Не удалось отправить сообщение об ошибке: {e2}")

def handle_set_post_payment_msg(m):
    try:
        new_message = m.text.strip()
        if not new_message:
            m.reply("❌ Сообщение не может быть пустым")
            return
            
        config["post_payment_message"] = new_message
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        
        m.reply("✅ Сообщение после покупки успешно обновлено!")
        logger.info("Администратор обновил сообщение после покупки")
        
        # Отправляем уведомление в админ-панель
        try:
            from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
            kb = InlineKeyboardMarkup(row_width=1)
            kb.add(InlineKeyboardButton("🔄 Обновить панель", callback_data="vip_messages_menu"))
            m.bot.send_message(m.chat.id, f"💬 <b>Сообщение обновлено</b>\n\n🎮 Сообщение после покупки изменено\n📝 Длина: {len(new_message)} символов", 
                             reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления об обновлении сообщения: {e}")
            
    except Exception as e:
        logger.error(f"Ошибка при обновлении сообщения после покупки: {e}")
        m.reply(f"❌ Ошибка при обновлении сообщения: {e}")

def handle_set_post_expire_msg(m):
    try:
        new_message = m.text.strip()
        if not new_message:
            m.reply("❌ Сообщение не может быть пустым")
            return
            
        config["post_expiration_message"] = new_message
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        
        m.reply("✅ Сообщение после окончания аренды успешно обновлено!")
        logger.info("Администратор обновил сообщение после окончания аренды")
        
        # Отправляем уведомление в админ-панель
        try:
            from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
            kb = InlineKeyboardMarkup(row_width=1)
            kb.add(InlineKeyboardButton("🔄 Обновить панель", callback_data="vip_messages_menu"))
            m.bot.send_message(m.chat.id, f"💬 <b>Сообщение обновлено</b>\n\n⏳ Сообщение после окончания аренды изменено\n📝 Длина: {len(new_message)} символов", 
                             reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления об обновлении сообщения: {e}")
            
    except Exception as e:
        logger.error(f"Ошибка при обновлении сообщения после окончания: {e}")
        m.reply(f"❌ Ошибка при обновлении сообщения: {e}")

def handle_set_review_bonus_msg(m):
    try:
        new_message = m.text.strip()
        if not new_message:
            m.reply("❌ Сообщение не может быть пустым")
            return
            
        config["review_bonus_message"] = new_message
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        
        m.reply("✅ Сообщение бонуса за отзыв успешно обновлено!")
        logger.info("Администратор обновил сообщение бонуса за отзыв")
        
        # Отправляем уведомление в админ-панель
        try:
            from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
            kb = InlineKeyboardMarkup(row_width=1)
            kb.add(InlineKeyboardButton("🔄 Обновить панель", callback_data="vip_messages_menu"))
            m.bot.send_message(m.chat.id, f"💬 <b>Сообщение обновлено</b>\n\n⭐ Сообщение бонуса за отзыв изменено\n📝 Длина: {len(new_message)} символов", 
                             reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления об обновлении сообщения: {e}")
            
    except Exception as e:
        logger.error(f"Ошибка при обновлении сообщения бонуса за отзыв: {e}")
        m.reply(f"❌ Ошибка при обновлении сообщения: {e}")

def handle_add_account(m):
    try:
        cookie = m.text.strip()
        if not cookie:
            m.reply("❌ Cookie не может быть пустым")
            return
            
        if not cookie.startswith(".ROBLOSECURITY="):
            cookie = f".ROBLOSECURITY={cookie}"
            
        # Проверяем, не существует ли уже такой аккаунт
        for acc in ACCOUNTS:
            if acc.get("cookie", "").strip() == cookie.strip():
                m.reply("❌ Такой аккаунт уже существует")
                return
        
        ACCOUNTS.append({"cookie": cookie, "proxy": None})
        config["accounts"] = ACCOUNTS
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        
        m.reply(f"✅ Аккаунт #{len(ACCOUNTS)} успешно добавлен!")
        logger.info(f"Администратор добавил аккаунт #{len(ACCOUNTS)}")
        
        # Отправляем уведомление в админ-панель
        try:
            from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
            kb = InlineKeyboardMarkup(row_width=1)
            kb.add(InlineKeyboardButton("🔄 Обновить панель", callback_data="vip_vip_panel"))
            m.bot.send_message(m.chat.id, f"👤 <b>Аккаунт добавлен</b>\n\n📋 Номер аккаунта: #{len(ACCOUNTS)}\n📊 Всего аккаунтов: {len(ACCOUNTS)}", 
                             reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления о добавлении аккаунта: {e}")
            
    except Exception as e:
        logger.error(f"Ошибка при добавлении аккаунта: {e}")
        m.reply(f"❌ Ошибка при добавлении аккаунта: {e}")

def handle_change_bonus_hours(m):
    try:
        hours = int(m.text.strip())
        if hours < 0:
            m.reply("❌ Количество часов не может быть отрицательным")
            return
        if hours > 24:
            m.reply("❌ Количество часов не может быть больше 24")
            return
        
        config["review_bonus_hours"] = hours
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        m.reply(f"✅ Бонус за отзыв изменен на {hours} час(а/ов)")
    except ValueError:
        m.reply("❌ Введите корректное число")

def handle_set_edit_notification_template(m):
    """Обработчик для установки нового шаблона уведомления об изменении сообщения"""
    try:
        new_template = m.text.strip()
        if not new_template:
            m.reply("❌ Шаблон не может быть пустым")
            return
        
        # Проверяем, что шаблон содержит необходимые переменные
        required_vars = ["{author_id}", "{chat_id}", "{edit_time}", "{old_text}", "{new_text}"]
        missing_vars = [var for var in required_vars if var not in new_template]
        
        if missing_vars:
            m.reply(f"❌ В шаблоне отсутствуют обязательные переменные: {', '.join(missing_vars)}")
            return
        
        config["message_edit_notification_message"] = new_template
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4, ensure_ascii=False)
        
        m.reply("✅ Шаблон уведомления об изменении сообщения успешно обновлен!")
        logger.info("Администратор обновил шаблон уведомления об изменении сообщений")
        
        # Отправляем уведомление в админ-панель
        try:
            from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
            kb = InlineKeyboardMarkup(row_width=1)
            kb.add(InlineKeyboardButton("🔄 Обновить панель", callback_data="vip_edit_notifications_menu"))
            m.bot.send_message(m.chat.id, f"📝 <b>Шаблон обновлен</b>\n\n💬 Шаблон уведомления об изменении сообщений изменен\n📝 Длина: {len(new_template)} символов", 
                             reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления об обновлении шаблона: {e}")
            
    except Exception as e:
        logger.error(f"Ошибка при установке шаблона уведомления: {e}")
        m.reply(f"❌ Ошибка при обновлении шаблона: {e}")

# ===== METADATA =====
NAME = 'Tekzorr Roblox VIP Rent'
VERSION = '5.1.0'
DESCRIPTION = 'Автоаренда VIP-серверов Roblox с авто-киком, проверкой кук и защитой от дублей · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot'
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = '7a1e9c20-4b3d-4a7f-bc3e-2d9f8c1e5a03'
SETTINGS_PAGE = True
def handle_new_feedback(c, e: NewMessageEvent):
    """Обработчик новых отзывов для автоматической выдачи бонуса"""
    if e.message.type != MessageTypes.NEW_FEEDBACK:
        return
        
    try:
        # Проверяем, включена ли система бонусов
        if not config.get("review_bonus_enabled", True):
            return

        order = c.get_order_from_object(e.message)
        if not order or not order.review:
            return
            
        # Проверяем оценку (только 5 звезд)
        if order.review.stars != 5:
            logger.info(f"Отзыв для заказа #{order.id} имеет оценку {order.review.stars}, бонус не выдается")
            return
            
        order_id = order.id
        chat_id = order.chat_id
        buyer_id = order.buyer_id
        
        # Проверяем, не был ли уже выдан бонус
        if not check_review_bonus_eligibility(order_id):
            logger.info(f"Бонус для заказа #{order_id} уже был выдан или недоступен")
            return
            
        logger.info(f"Обнаружен новый отзыв 5 звезд для заказа #{order_id}")
        
        # Получаем server_id
        with sqlite3.connect(DB_FILE) as conn:
            cur = conn.execute("SELECT server_id FROM orders WHERE order_id = ?", (order_id,))
            result = cur.fetchone()
            if not result:
                logger.error(f"Сервер не найден для заказа #{order_id}")
                return
            server_id = result[0]
            
        # Находим аккаунт
        used_acc = None
        for acc in ACCOUNTS:
            if regenerate_link(acc, server_id):
                used_acc = acc
                break
                
        if not used_acc:
            logger.error(f"Не найден аккаунт для заказа #{order_id}")
            return
            
        # Выдаем бонус
        bonus_hours = config.get("review_bonus_hours", 1)
        
        if add_bonus_time_to_order(order_id, bonus_hours, c, buyer_id, chat_id, server_id, used_acc):
            mark_review_bonus_given(order_id)
            
            # Отправляем автоматическое сообщение бонуса
            logger.info(f"Автоматически выдан бонус за 5-звездочный отзыв заказу #{order_id}")
            
            bonus_template = config.get("review_bonus_message", "").strip()
            try:
                bonus_msg = bonus_template.format(
                    bonus_hours=bonus_hours, 
                    order_id=order_id,
                    buyer_id=buyer_id,
                    chat_id=chat_id
                )
                c.send_message(chat_id, bonus_msg)
            except:
                 c.send_message(chat_id, f"🎁 Бонус: +{bonus_hours} час(а/ов) к вашей аренде!")

    except Exception as ex:
        logger.error(f"Ошибка в handle_new_feedback: {ex}", exc_info=True)


# === [Tekzorr Hub Upgrade] Roblox Cookie Healthcheck & Status ===
def _tekzorr_vip_init(cardinal):
    import logging as _tz_log
    import requests as _tz_req
    _tz_log.getLogger("FPC.TekzorrRobloxVip").info(
        "[Tekzorr Hub] Tekzorr Roblox VIP Rent v5.1.0 активен · @tekzorr_fpc"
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

    @bot.message_handler(commands=["vip_health"])
    def _cmd_vip_health(m):
        if not _is_admin(m):
            return
        cookies_to_check = []
        cfg = globals().get("CONFIG") or globals().get("config") or {}
        if isinstance(cfg, dict):
            for k in ("cookie", "roblosecurity", "ROBLOSECURITY"):
                if cfg.get(k):
                    cookies_to_check.append(("main", cfg[k]))
            for idx, acc in enumerate(cfg.get("accounts", []) or [], 1):
                if isinstance(acc, dict) and acc.get("cookie"):
                    cookies_to_check.append((f"acc#{idx}", acc["cookie"]))
        if not cookies_to_check:
            bot.reply_to(
                m,
                "🟢 <b>Tekzorr Roblox VIP Rent v5.1.0</b>\n"
                "• Защита от дублей заказов активна\n"
                "• Куки в конфиге пока не найдены — добавьте их в настройках плагина.\n"
                "<i>Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot</i>",
                parse_mode="HTML",
            )
            return
        lines = ["🟢 <b>Проверка Roblox-аккаунтов (VIP Rent):</b>"]
        for label, ck in cookies_to_check[:10]:
            try:
                r = _tz_req.get(
                    "https://users.roblox.com/v1/users/authenticated",
                    cookies={".ROBLOSECURITY": ck},
                    timeout=10,
                )
                if r.status_code == 200:
                    u = r.json()
                    lines.append(f"• ✅ {label}: <b>{u.get('name')}</b> (ID {u.get('id')})")
                else:
                    lines.append(f"• ❌ {label}: куки невалидны (HTTP {r.status_code})")
            except Exception as e:
                lines.append(f"• ⚠️ {label}: ошибка сети ({e})")
        lines.append("<i>Tekzorr Hub · @tekzorr_fpc</i>")
        bot.reply_to(m, "\n".join(lines), parse_mode="HTML")

BIND_TO_PRE_INIT = [init_commands, _tekzorr_vip_init]

# === [Tekzorr Hub] Anti-Duplicate Order Guard ===
import threading as _tz_threading
import time as _tz_time
_TEKZORR_ORDER_LOCK = _tz_threading.Lock()
_TEKZORR_SEEN_ORDERS = {}

def _tekzorr_wrap_order_handler(fn):
    def _wrapped(cardinal, event, *args, **kwargs):
        order = getattr(event, "order", None)
        oid = getattr(order, "id", None) if order is not None else None
        if oid is not None:
            now = _tz_time.time()
            with _TEKZORR_ORDER_LOCK:
                # Prune entries older than 6 hours
                expired = [k for k, ts in _TEKZORR_SEEN_ORDERS.items() if now - ts > 21600]
                for k in expired:
                    _TEKZORR_SEEN_ORDERS.pop(k, None)
                if oid in _TEKZORR_SEEN_ORDERS:
                    return
                _TEKZORR_SEEN_ORDERS[oid] = now
        return fn(cardinal, event, *args, **kwargs)
    return _wrapped
_tekzorr_guarded_handle_new_order = _tekzorr_wrap_order_handler(handle_new_order)

BIND_TO_NEW_ORDER = [_tekzorr_guarded_handle_new_order]
BIND_TO_NEW_MESSAGE = [handle_new_message, handle_new_feedback]
BIND_TO_DELETE = []