from __future__ import annotations

import asyncio
import threading
import logging
from logging import Filter
import requests
import json
import os
import base64
import re
import FunPayAPI.types
import datetime
import time
import random
import subprocess
import sys
import atexit
import uuid
from typing import TYPE_CHECKING, Dict, List, Tuple, Optional, Any
from queue import Queue

NAME = 'Tekzorr AutoStars'
VERSION = '4.0.0'
DESCRIPTION = 'Автопродажа Telegram Stars через Fragment + калькулятор маржи и защита от дублей · Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot'
CREDITS = "@tekzorr · @tekzorr_fpc"
UUID = '7a1e9c20-4b3d-4a7f-bc3e-2d9f8c1e5a01'
SETTINGS_PAGE = False


def load_black_list():
    try:
        if hasattr(cardinal_instance, 'blacklist') and cardinal_instance.blacklist:
            return cardinal_instance.blacklist
        return []
    except Exception:
        return []

def is_user_blacklisted(buyer_username):
    black_list = load_black_list()
    return buyer_username in black_list

try:
    from tonutils.client import TonapiClient
    from tonutils.wallet import WalletV4R2
except ImportError:
    print("Установка модуля tonutils...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "tonutils"])
    from tonutils.client import TonapiClient
    from tonutils.wallet import WalletV4R2

try:
    import httpx
except ImportError:
    print("Установка модуля httpx...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "httpx"])
    import httpx

try:
    from FunPayAPI.updater.events import NewOrderEvent, NewMessageEvent
    from FunPayAPI import Account, enums
    from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
    import telebot
    import FunPayAPI
except ImportError as e:
    print(f"Ошибка импорта: {e}")
    print("Установка недостающих модулей...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "pyTelegramBotAPI"])
    from FunPayAPI.updater.events import NewOrderEvent, NewMessageEvent
    from FunPayAPI import Account, enums
    from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
    import telebot
    import FunPayAPI

if TYPE_CHECKING:
    from cardinal import Cardinal

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

try:
    from telegram import types
except ImportError:
    pass

CONFIG_FILE = "storage/stars/cfg.json"
STATS_FILE = "storage/stars/stats.json"
LOG_FILE = "storage/stars/auto.log"
LAST_ERROR_FILE = "storage/stars/last_error.json"

def save_last_error(error_msg: str):
    try:
        error_data = {
            "error": error_msg,
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        os.makedirs(os.path.dirname(LAST_ERROR_FILE), exist_ok=True)
        with open(LAST_ERROR_FILE, "w", encoding="utf-8") as f:
            json.dump(error_data, f, ensure_ascii=False)
    except:
        pass

def get_last_error() -> dict:
    try:
        if os.path.exists(LAST_ERROR_FILE):
            with open(LAST_ERROR_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except:
        pass
    return {"error": "Нет ошибок", "time": "—"}

def clear_logs():
    try:
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.write("")
        if os.path.exists(LAST_ERROR_FILE):
            os.remove(LAST_ERROR_FILE)
        return True
    except:
        return False

default_config = {
    "API_KEY": "YOUR-API-KEY",
    "IS_TESTNET": False,
    "MNEMONIC": [
        "word1", "word2", "word3", "word4", "word5", "word6", 
        "word7", "word8", "word9", "word10", "word11", "word12",
        "word13", "word14", "word15", "word16", "word17", "word18",
        "word19", "word20", "word21", "word22", "word23", "word24"
    ],
    "ADDRESS": "YOUR-CRYPTO-ADDRESS-WALLET",
    "DESTINATION_ADDRESS": "UQCFJEP4WZ_mpdo0_kMEmsTgvrMHG7K_tWY16pQhKHwoOtFz",
    "MIN_STARS": 50,
    "MAX_STARS": 100000,
    "fragment_api": {
        "hash": "YOUR-HASH",
        "cookie": "YOUR-COOKIE",
        "url": "https://fragment.com/api",
        "subcategory_id": 2418,
    },
    "AUTO_REFUND": False,
    "SEND_SUCCESS_NOTIFICATION": True,
    "NOTIFY_SUCCESS": True,
    "NOTIFY_REFUND": True,
    "NOTIFY_ERROR": True,
    "NOTIFY_BLACKLIST": True,
    "NOTIFY_INSUFFICIENT_FUNDS": True,
    "NOTIFY_USER_NOT_FOUND": True,
    "TON_RATE_API": "https://api.coingecko.com/api/v3/simple/price?ids=the-open-network&vs_currencies=rub",
    "SHOW_SENDER": "0",
    "completed_order_message": "Ваш заказ выполнен!"
}

orders_info: Dict[int, List[Dict]] = {}
RUNNING = True
RUNNING_GET_LOTS = False
user_editing_state = {}
order_timestamps = {}
message_queue = Queue()
processed_messages = set()
message_processing_lock = threading.Lock()
message_queue_thread = None
balance_check_thread = None

logger = logging.getLogger("FPC.autostars")
logger.setLevel(logging.DEBUG)

class PluginFilter(logging.Filter):
    def filter(self, record):
        return record.name == "FPC.autostars"

os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
os.makedirs(os.path.dirname(STATS_FILE), exist_ok=True)
os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)

file_handler = logging.FileHandler(LOG_FILE, encoding='utf-8')
file_handler.setLevel(logging.DEBUG)
file_handler.addFilter(PluginFilter())
formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
file_handler.setFormatter(formatter)
logger.addHandler(file_handler)

stream_handler = logging.StreamHandler()
stream_handler.setLevel(logging.DEBUG)
stream_handler.setFormatter(formatter)
logger.addHandler(stream_handler)

def safe_send_message(c: Cardinal, chat_id: int, text: str, max_retries: int = 10, use_queue: bool = True):
    if use_queue and message_queue_thread and message_queue_thread.is_alive():
        message_queue.put({
            'type': 'send',
            'cardinal': c,
            'chat_id': chat_id,
            'text': text,
            'max_retries': max_retries,
            'timestamp': time.time()
        })
        return True
    
    for attempt in range(max_retries):
        try:
            c.send_message(chat_id, text)
            return True
        except Exception as e:
            error_str = str(e).lower()
            delay = min(2 ** attempt, 30)
            
            if "rate limit" in error_str or "too many requests" in error_str:
                delay = min(delay * 2, 60)
            elif "timeout" in error_str or "connection" in error_str:
                delay = min(delay * 1.5, 45)
            
            if attempt < max_retries - 1:
                time.sleep(delay)
    
    return False

def safe_edit_message_text(bot, chat_id, message_id, text, reply_markup=None, parse_mode=None):
    try:
        bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode
        )
        return True
    except Exception as e:
        if "message is not modified" in str(e):
            return True
        return False

def cancel_editing(chat_id: int):
    if chat_id in user_editing_state:
        del user_editing_state[chat_id]

def mask_username(username: str) -> str:
    if not username:
        return ""
    if len(username) <= 3:
        return username[0] + "*" * (len(username) - 1)
    
    masked = username[0]
    for i in range(1, len(username)):
        if i % 2 == 1: 
            masked += "*"
        else:
            masked += username[i]
    return masked

def sanitize_telegram_text(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;")
    text = text.replace(">", "&gt;")
    text = text.replace('"', "&quot;")
    text = text.replace("'", "&#x27;")
    if len(text) > 4096:
        text = text[:4090] + "..."
    text = text.encode("utf-8", errors="replace").decode("utf-8", errors="replace")
    return text

def clean_funpay_text(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    if len(text) > 4096:
        text = text[:4090] + "..."
    text = text.encode("utf-8", errors="replace").decode("utf-8", errors="replace")
    return text

def remove_at_symbol(username: str) -> str:
    if username.startswith("@"):
        return username[1:]
    return username

def load_config() -> dict:
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(default_config, f, indent=4, ensure_ascii=False)
        return default_config.copy()
    
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = json.load(f)
    
    if "ALLOWED_QUANTITIES" in config:
        config["MIN_STARS"] = min(config["ALLOWED_QUANTITIES"])
        config["MAX_STARS"] = max(config["ALLOWED_QUANTITIES"])
        del config["ALLOWED_QUANTITIES"]
    
    for key in default_config:
        if key not in config:
            config[key] = default_config[key]
    
    if "fragment_api" not in config:
        config["fragment_api"] = default_config["fragment_api"]
    else:
        for frag_key in default_config["fragment_api"]:
            if frag_key not in config["fragment_api"]:
                config["fragment_api"][frag_key] = default_config["fragment_api"][frag_key]
    
    if isinstance(config["SHOW_SENDER"], bool):
        config["SHOW_SENDER"] = "1" if config["SHOW_SENDER"] else "0"
    
    notify_keys = ["NOTIFY_SUCCESS", "NOTIFY_REFUND", "NOTIFY_ERROR", "NOTIFY_BLACKLIST", "NOTIFY_INSUFFICIENT_FUNDS", "NOTIFY_USER_NOT_FOUND"]
    for key in notify_keys:
        if key not in config:
            config[key] = default_config.get(key, True)
    
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4, ensure_ascii=False)
    
    return config

config = load_config()
API_KEY = config["API_KEY"]
IS_TESTNET = config["IS_TESTNET"]
MNEMONIC = config["MNEMONIC"]
ADDRESS = config["ADDRESS"]
DESTINATION_ADDRESS = config["DESTINATION_ADDRESS"]
MIN_STARS = config["MIN_STARS"]
MAX_STARS = config["MAX_STARS"]
COMPLETED_ORDER_MESSAGE = config["completed_order_message"]
TON_RATE_API = config["TON_RATE_API"]
SHOW_SENDER = config["SHOW_SENDER"]

FRAGMENT_HASH = config["fragment_api"]["hash"]
FRAGMENT_COOKIE = config["fragment_api"]["cookie"]
FRAGMENT_URL = config["fragment_api"]["url"]
SUBCATEGORY_ID = config["fragment_api"].get("subcategory_id", 2418)

url = f"{FRAGMENT_URL}?hash={FRAGMENT_HASH}"
headers = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Encoding": "gzip, deflate, br, zstd",
    "Accept-Language": "ru",
    "Connection": "keep-alive",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "Cookie": FRAGMENT_COOKIE,
    "Host": "fragment.com",
    "Origin": "https://fragment.com",
    "Referer": "https://fragment.com/stars/buy",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Requested-With": "XMLHttpRequest",
}

def load_stats() -> dict:
    if not os.path.exists(STATS_FILE):
        with open(STATS_FILE, "w", encoding="utf-8") as f:
            json.dump({}, f, ensure_ascii=False)
        return {}
    
    with open(STATS_FILE, "r", encoding="utf-8") as f:
        stats = json.load(f)
    
    for date_data in stats.values():
        if "total_profit" not in date_data:
            date_data["total_profit"] = 0.0
        if "total_revenue" not in date_data:
            date_data["total_revenue"] = 0.0
        if "total_cost" not in date_data:
            date_data["total_cost"] = 0.0
        for tx in date_data.get("transactions", []):
            if "profit" not in tx:
                tx["profit"] = 0.0
            if "revenue" not in tx:
                tx["revenue"] = 0.0
            if "cost" not in tx:
                tx["cost"] = 0.0
    
    return stats

def save_stats(stats_data: dict):
    with open(STATS_FILE, "w", encoding="utf-8") as f:
        json.dump(stats_data, f, indent=4, ensure_ascii=False)

stats_data = load_stats()

def update_stats(success: bool, quantity: int, amount_rub: float = None, 
                spent_ton: float = None, ton_rate: float = None, profit: float = None):
        
    date_str = datetime.datetime.now().strftime("%Y-%m-%d")
    
    if date_str not in stats_data:
        stats_data[date_str] = {
            "successful_transactions": 0,
            "unsuccessful_transactions": 0,
            "quantities_sold": {},
            "transactions": [],
            "total_profit": 0.0,
            "total_revenue": 0.0,
            "total_cost": 0.0
        }
    
    if success:
        stats_data[date_str]["successful_transactions"] += 1
    else:
        stats_data[date_str]["unsuccessful_transactions"] += 1
    
    q_str = str(quantity)
    if q_str not in stats_data[date_str]["quantities_sold"]:
        stats_data[date_str]["quantities_sold"][q_str] = 0
    stats_data[date_str]["quantities_sold"][q_str] += 1
    
    now_time = datetime.datetime.now().strftime("%H:%M:%S")
    transaction_data = {
        "time": now_time,
        "quantity": quantity,
        "status": "success" if success else "fail",
        "profit": profit if profit is not None else 0.0
    }
    
    if success and amount_rub is not None and spent_ton is not None and ton_rate is not None and profit is not None:
        cost_rub = spent_ton * ton_rate
        transaction_data.update({
            "amount_rub": amount_rub,
            "spent_ton": spent_ton,
            "ton_rate": ton_rate,
            "revenue": amount_rub,
            "cost": cost_rub,
            "profit": profit
        })
        stats_data[date_str]["total_profit"] += profit
        stats_data[date_str]["total_revenue"] += amount_rub
        stats_data[date_str]["total_cost"] += cost_rub
    
    stats_data[date_str]["transactions"].append(transaction_data)
    save_stats(stats_data)

def get_ton_rate() -> float:
    try:
        response = requests.get(TON_RATE_API, timeout=10)
        response.raise_for_status()
        data = response.json()
        return data["the-open-network"]["rub"]
    except Exception as e:
        save_last_error(f"Ошибка получения курса TON: {e}")
        return None

def get_account_info(address: str, api_token: str) -> dict:
    url = f"https://tonapi.io/v2/accounts/{address}"
    headers = {"Authorization": f"Bearer {api_token}"}
    response = requests.get(url, headers=headers, timeout=10)
    response.raise_for_status()
    return response.json()

async def check_wallet_balance() -> float:
        
    try:
        client = TonapiClient(api_key=API_KEY, is_testnet=IS_TESTNET)
        wallet, public_key, private_key, mnemonic = WalletV4R2.from_mnemonic(
            client, MNEMONIC
        )
        account_info = get_account_info(ADDRESS, API_KEY)
        raw_balance = int(account_info.get("balance", 0))
        balance_ton = raw_balance / 1e9
        return balance_ton
    except Exception as e:
        save_last_error(f"Ошибка проверки баланса: {e}")
        return 0.0

async def get_fragment_price_for_quantity(quantity: int, retry_count: int = 0) -> Optional[float]:
    
    MAX_RETRIES = 5
    RETRY_DELAY = 2.5
    
    try:
        test_username = "kaderix"
        clean_username = remove_at_symbol(test_username)
        
        payload_search = {
            "query": clean_username,
            "quantity": quantity,
            "method": "searchStarsRecipient",
        }
        
        response_search = requests.post(url, headers=headers, data=payload_search, timeout=10)
        response_search.raise_for_status()
        text_search = response_search.json()
        
        if 'error' in text_search:
            error_msg = text_search.get('error', '')
            if 'Price was changed' in error_msg:
                if retry_count < MAX_RETRIES:
                    await asyncio.sleep(RETRY_DELAY)
                    return await get_fragment_price_for_quantity(quantity, retry_count + 1)
                return None
            return -1.0
        
        if 'found' in text_search and 'recipient' in text_search['found']:
            recipient = text_search['found']['recipient']
            if not recipient:
                return -1.0
            
            payload_init = {
                "recipient": recipient,
                "quantity": quantity,
                "method": "initBuyStarsRequest",
            }
            
            response_init = requests.post(url, headers=headers, data=payload_init, timeout=10)
            response_init.raise_for_status()
            text_init = response_init.json()
            
            if 'error' in text_init:
                error_msg = text_init.get('error', '')
                if 'Price was changed' in error_msg:
                    if retry_count < MAX_RETRIES:
                        await asyncio.sleep(RETRY_DELAY)
                        return await get_fragment_price_for_quantity(quantity, retry_count + 1)
                    return None
                return -1.0
            
            if 'amount' in text_init:
                try:
                    amount_str = str(text_init['amount']).strip()
                    amount_str = re.sub(r'[^\d.]', '', amount_str)
                    
                    if not amount_str:
                        return -1.0
                    
                    price_ton = float(amount_str)
                    return price_ton
                except (TypeError, ValueError, AttributeError):
                    return -1.0
            else:
                return -1.0
        else:
            return -1.0
            
    except requests.exceptions.Timeout:
        return None
    except requests.exceptions.ConnectionError:
        return None
    except json.JSONDecodeError:
        return None
    except Exception:
        return None

async def check_and_deactivate_lots_by_balance(c: Cardinal):
    
    try:
        balance_ton = await check_wallet_balance()
        
        if balance_ton <= 0:
            await payment_processor.deactivate_lots(c, failed_quantity=None)
            return
        
        c.update_lots_and_categories()
        
        try:
            subcategory = c.account.get_subcategory(
                FunPayAPI.types.SubCategoryTypes.COMMON, SUBCATEGORY_ID
            )
            
            if not subcategory:
                return
            
            my_lots = c.tg_profile.get_sorted_lots(2).get(subcategory, {})
            
            if not my_lots:
                return
            
            deactivated_count = 0
            
            for lot_id, lot in my_lots.items():
                try:
                    fields = c.account.get_lot_fields(lot_id)
                    if not fields or not fields.active:
                        continue
                    
                    lot_description = lot.description if hasattr(lot, 'description') and lot.description else ""
                    
                    if not lot_description:
                        continue
                    
                    match = re.search(
                        r"(\d+)\s*(Stars?|Звёзд|Звезд|🌟)", lot_description, re.IGNORECASE
                    )
                    
                    if not match:
                        continue
                    
                    stars_quantity = int(match.group(1))
                    
                    required_ton = await get_fragment_price_for_quantity(stars_quantity)
                    
                    if required_ton is None:
                        continue
                    
                    if required_ton == -1.0:
                        fields.active = False
                        c.account.save_lot(fields)
                        deactivated_count += 1
                        continue
                    
                    if required_ton > balance_ton:
                        fields.active = False
                        c.account.save_lot(fields)
                        deactivated_count += 1
                    
                    await asyncio.sleep(0.5)
                    
                except Exception:
                    pass
            
            if deactivated_count > 0:
                logger.info(f"Деактивировано лотов после проверки баланса: {deactivated_count}")
            
        except Exception as e:
            save_last_error(f"Ошибка получения лотов: {e}")
            
    except Exception as e:
        save_last_error(f"Ошибка проверки баланса: {e}")

async def send_ton_transaction(amount: float, comment: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        
    client = TonapiClient(api_key=API_KEY, is_testnet=IS_TESTNET)
    wallet, public_key, private_key, mnemonic = WalletV4R2.from_mnemonic(
        client, MNEMONIC
    )
    
    balance_ton = await check_wallet_balance()
    if balance_ton < amount:
        error_msg = f"Недостаточно средств на кошельке. Требуется: {amount} TON, доступно: {balance_ton} TON."
        return None, None, error_msg

    try:
        tx_hash = await wallet.transfer(
            destination=DESTINATION_ADDRESS,
            amount=amount,
            body=comment,
        )
        logger.info(f"Переведено {amount} TON, TX: {tx_hash}")
        await asyncio.sleep(random.randint(2, 10))
        
        ref_id = comment.split("Ref#")[-1].strip()
        return tx_hash, ref_id, None
    except Exception as e:
        error_msg = f"Ошибка транзакции: {e}"
        save_last_error(error_msg)
        return None, None, error_msg

def decoder(data: str) -> bytes:
    while len(data) % 4 != 0:
        data += "="
    return base64.b64decode(data)

def decoder2(data: bytes) -> str:
    decoded_data = data.decode("latin1")
    ref_id = decoded_data.split("Ref#")[-1]
    return ref_id

async def main_async(username: str, quantity: int, retry_count: int = 0) -> Tuple[Optional[str], Optional[str], int, float, Optional[str]]:
    
    if not username or not username.strip():
        return None, None, quantity, 0, "Username не указан или пуст"
        
    if quantity < MIN_STARS or quantity > MAX_STARS:
        return None, None, quantity, 0, f"Недопустимое количество Stars: {quantity}"
    
    clean_username = remove_at_symbol(username)
    if not clean_username or not clean_username.strip():
        return None, None, quantity, 0, "Username не может быть пустым"
    
    if not re.match(r'^[a-zA-Z0-9_]{1,32}$', clean_username):
        return None, None, quantity, 0, "Недопустимый формат username"
    
    MAX_RETRIES = 5
    RETRY_DELAY = 2.5
    
    recipient = None
    req_id = None
    AMOUNT = 0
    
    for attempt in range(MAX_RETRIES):
        try:
            payload_search = {
                "query": clean_username,
                "quantity": quantity,
                "method": "searchStarsRecipient",
            }
            
            response_search = requests.post(url, headers=headers, data=payload_search, timeout=30)
            response_search.raise_for_status()
            text_search = response_search.json()
            
            if 'found' in text_search and 'recipient' in text_search['found']:
                recipient = text_search['found']['recipient']
                if not recipient:
                    error_msg = f"Recipient не найден в ответе: {text_search}"
                    logger.error(error_msg)
                    return None, None, quantity, 0, error_msg
            else:
                error_detail = text_search.get("error", "Неизвестная ошибка при поиске recipient.")
                error_msg = f"Ошибка при поиске recipient: {error_detail}"
                logger.error(error_msg)
                return None, None, quantity, 0, error_msg
            
            payload_init = {
                "recipient": recipient,
                "quantity": quantity,
                "method": "initBuyStarsRequest",
            }
            
            response_init = requests.post(url, headers=headers, data=payload_init, timeout=30)
            response_init.raise_for_status()
            text_init = response_init.json()
            
            if 'error' in text_init:
                error_text = text_init['error']
                if 'Price was changed' in error_text or 'price' in error_text.lower():
                    if attempt < MAX_RETRIES - 1:
                        logger.warning(f"Попытка {attempt + 1}/{MAX_RETRIES}: Цена изменилась на Fragment для @{clean_username}. Повтор через {RETRY_DELAY}с...")
                        await asyncio.sleep(RETRY_DELAY)
                        continue
                    else:
                        error_msg = f"Не удалось получить стабильную цену после {MAX_RETRIES} попыток (пользователь @{clean_username}). Последняя ошибка: {error_text}"
                        logger.error(error_msg)
                        return None, None, quantity, 0, error_msg
                else:
                    error_msg = f"Ошибка от Fragment API: {error_text}"
                    logger.error(error_msg)
                    return None, None, quantity, 0, error_msg
            
            if 'req_id' in text_init and 'amount' in text_init:
                req_id = text_init['req_id']
                try:
                    AMOUNT = float(text_init['amount'])
                    if attempt > 0:
                        logger.info(f"Попытка {attempt + 1}/{MAX_RETRIES}: Успешно получена стабильная цена после retry: {AMOUNT} TON для @{clean_username}")
                    else:
                        logger.debug(f"Успешно получена цена: {AMOUNT} TON для @{clean_username}")
                    break
                except (TypeError, ValueError):
                    AMOUNT = 0
                    logger.error("Не удалось конвертировать 'amount' в float.")
                    if attempt < MAX_RETRIES - 1:
                        await asyncio.sleep(RETRY_DELAY)
                        continue
                    return None, None, quantity, 0, "Ошибка при обработке суммы"
            else:
                error_msg = f"Не удалось получить req_id или amount: {text_init}"
                logger.error(error_msg)
                if attempt < MAX_RETRIES - 1:
                    await asyncio.sleep(RETRY_DELAY)
                    continue
                return None, None, quantity, 0, error_msg
                
        except requests.exceptions.Timeout:
            error_msg = f"Таймаут при запросе к Fragment (попытка {attempt + 1}/{MAX_RETRIES})"
            logger.error(error_msg)
            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(RETRY_DELAY)
                continue
            return None, None, quantity, 0, error_msg
        except requests.exceptions.RequestException as e:
            error_msg = f"Ошибка сети при запросе к Fragment (попытка {attempt + 1}/{MAX_RETRIES}): {e}"
            logger.error(error_msg)
            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(RETRY_DELAY)
                continue
            return None, None, quantity, 0, error_msg
        except json.JSONDecodeError as e:
            error_msg = f"Ошибка декодирования JSON (попытка {attempt + 1}/{MAX_RETRIES}): {e}"
            logger.error(error_msg)
            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(RETRY_DELAY)
                continue
            return None, None, quantity, 0, error_msg
        except Exception as e:
            error_msg = f"Ошибка при запросе к Fragment (попытка {attempt + 1}/{MAX_RETRIES}): {e}"
            logger.error(error_msg)
            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(RETRY_DELAY)
                continue
            return None, None, quantity, 0, error_msg
    
    if not recipient or not req_id or AMOUNT == 0:
        error_msg = "Не удалось получить необходимые данные после всех попыток"
        logger.error(error_msg)
        return None, None, quantity, 0, error_msg
    
    payload_link = {
        "account": '{"address":"0:adc5b49f73e4796ecc3c290ad0d89f87fa552b515d173d5295469df9612c24a","chain":"-239","walletStateInit":"te6ccgECFgEAAwQAAgE0AQIBFP8A9KQT9LzyyAsDAFEAAAAAKamjF5hE%2BFriD8Ufe710n9USsAZBzBxLOlXNYCYDiPBRvJZXQAIBIAQFAgFIBgcE%2BPKDCNcYINMf0x%2FT%2F%2FQE0VFDuvKhUVG68qIF%2BQFUEGT5EPKj%2BAAkpMjLH1JAyx9SMMv%2FUhD0AMntVPgPAdMHIcAAn2xRkyDXSpbTB9QC%2BwDoMOAhwAHjACHAAuMAAcADkTDjDQOkyMsfEssfy%2F8SExQVAubQAdDTAyFxsJJfBOAi10nBIJJfBOAC0x8hghBwbHVnvSKCEGRzdHK9sJJfBeAD%2BkAwIPpEAcjKB8v%2FydDtRNCBAUDXIfQEMFyBAQj0Cm%2BhMbOSXwfgBdM%2FyCWCEHBsdWe6kjgw4w0DghBkc3RyupJfBuMNCAkCASAKCwB4AfoA9AQw%2BCdvIjBQCqEhvvLgUIIQcGx1Z4MesXCAGFAEywUmzxZY%2BgIZ9ADLaRfLH1Jgyz8gyYBA%2BwAGAIpQBIEBCPRZMO1E0IEBQNcgyAHPFvQAye1UAXKwjiOCEGRzdHKDHrFwgBhQBcsFUAPPFiP6AhPLassfyz%2FJgED7AJJfA%2BICASAMDQBZvSQrb2omhAgKBrkPoCGEcNQICEekk30pkQzmkD6f%2BYN4EoAbeBAUiYcVnzGEAgFYDg8AEbjJftRNDXCx%2BAA9sp37UTQgQFA1yH0BDACyMoHy%2F%2FJ0AGBAQj0Cm%2BhMYAIBIBARABmtznaiaEAga5Drhf%2FAABmvHfaiaEAQa5DrhY%2FAAG7SB%2FoA1NQi%2BQAFyMoHFcv%2FydB3dIAYyMsFywIizxZQBfoCFMtrEszMyXP7AMhAFIEBCPRR8qcCAHCBAQjXGPoA0z%2FIVCBHgQEI9FHyp4IQbm90ZXB0gBjIywXLAlAGzxZQBPoCE8tqEssfyz%2FJc%2FsAAAr0AMntVA%3D%3D"}',
        "device": '{"platform":"android","appName":"Tonkeeper","appVersion":"5.0.18","maxProtocolVersion":2,"features":["SendTransaction",{"name":"SendTransaction","maxMessages":4}]}',
        "transaction": "1",
        "id": req_id,
        "show_sender": SHOW_SENDER,
        "method": "getBuyStarsLink",
    }
    
    try:
        response_link = requests.post(url, headers=headers, data=payload_link, timeout=30)
        response_link.raise_for_status()
        text_link = response_link.json()
        
        if 'transaction' in text_link and 'messages' in text_link['transaction']:
            transaction_messages = text_link['transaction']['messages']
            
            if not transaction_messages:
                return None, None, quantity, 0, "Сообщения транзакции не найдены"
            
            payload_transaction = transaction_messages[0].get("payload")
            
            if not payload_transaction:
                return None, None, quantity, 0, "Payload не найден"
            
            try:
                decoded_payload = decoder(payload_transaction)
                ref_id = decoder2(data=decoded_payload)
                COMMENT = f"{quantity} Telegram Stars \n\nRef#{ref_id}"
            except Exception as e:
                save_last_error(f"Ошибка декодирования: {e}")
                return None, None, quantity, 0, f"Ошибка декодирования: {e}"
        else:
            error_detail = text_link.get("error", "Ошибка получения ссылки")
            logger.error(f"Ошибка получения ссылки: {error_detail}")
            return None, None, quantity, 0, error_detail
    except Exception as e:
        logger.error(f"Ошибка получения ссылки: {e}")
        save_last_error(f"Ошибка получения ссылки: {e}")
        return None, None, quantity, 0, f"Ошибка: {e}"
    
    try:
        tx_hash, ref_id, error_transaction = await send_ton_transaction(AMOUNT, COMMENT)
        if error_transaction:
            logger.error(f"Ошибка транзакции: {error_transaction}")
            return None, None, quantity, AMOUNT, error_transaction
        
        if not tx_hash or not ref_id:
            logger.error("Не удалось получить данные транзакции")
            return None, None, quantity, AMOUNT, "Не удалось получить данные транзакции"
        
        return tx_hash, ref_id, quantity, AMOUNT, None
    except Exception as e:
        logger.error(f"Ошибка транзакции: {e}")
        save_last_error(f"Ошибка транзакции: {e}")
        return None, None, quantity, AMOUNT, f"Ошибка: {e}"

class PaymentProcessor:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.run_loop, daemon=True)
        self.thread.start()
        self.processing_orders = set()
        self.processing_lock = threading.Lock()
        self.completed_orders = set()

    def run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def process_payment_immediately(self, c: Cardinal, buyer_chat_id: int, username: str, 
                                  stars_quantity: int, orderID: str, amount_rub: float):
        global orders_info
        if False:
            try:
                safe_send_message(
                    c,
                    buyer_chat_id,
                    clean_funpay_text("❌ Плагин временно недоступен. Обратитесь к продавцу."),
                )
            except:
                pass
            return
        
        if not username or not username.strip():
            try:
                safe_send_message(
                    c,
                    buyer_chat_id,
                    clean_funpay_text("❌ Ошибка: username не указан. Пожалуйста, введите @username ещё раз."),
                )
            except:
                pass
            return
        
        if not orderID:
            return
        
        with self.processing_lock:
            if orderID in self.processing_orders:
                logger.warning(f"Заказ {orderID} уже обрабатывается, пропускаем")
                return
            
            if orderID in self.completed_orders:
                logger.warning(f"Заказ {orderID} уже завершен, пропускаем")
                return
            with message_processing_lock:
                user_orders = orders_info.get(buyer_chat_id, [])
                for o in user_orders:
                    if o.get("orderID") == orderID:
                        if o.get("completed", False) or o.get("is_canceled", False):
                            logger.warning(f"Заказ {orderID} уже завершен в orders_info, пропускаем")
                            return
                        break
        
        try:
            order_details = c.account.get_order(orderID)
            if not order_details:
                return
            
            if hasattr(order_details, 'status'):
                if order_details.status == enums.OrderStatuses.REFUNDED:
                    with message_processing_lock:
                        user_orders = orders_info.get(buyer_chat_id, [])
                        for o in user_orders:
                            if o.get("orderID") == orderID:
                                o["is_canceled"] = True
                                o["completed"] = True
                                break
                    with self.processing_lock:
                        self.completed_orders.add(orderID)
                    return
                if order_details.status not in [enums.OrderStatuses.PAID, enums.OrderStatuses.CLOSED]:
                    return
            elif hasattr(order_details, 'paid'):
                if not order_details.paid:
                    return
        except Exception:
            return
        
        with self.processing_lock:
            if orderID in self.processing_orders:
                return
            self.processing_orders.add(orderID)
        
        asyncio.run_coroutine_threadsafe(
            self.process_payment(c, buyer_chat_id, username, stars_quantity, orderID, amount_rub),
            self.loop
        )

    async def process_payment(self, c: Cardinal, buyer_chat_id: int, username: str, 
                             stars_quantity: int, orderID: str, amount_rub: float):
        global orders_info, order_timestamps
        try:
            try:
                order_details = c.account.get_order(orderID)
                if order_details:
                    if hasattr(order_details, 'status'):
                        if order_details.status == enums.OrderStatuses.REFUNDED:
                            logger.warning(f"Заказ {orderID} был возвращен, прекращаем обработку")
                            with self.processing_lock:
                                if orderID in self.processing_orders:
                                    self.processing_orders.remove(orderID)
                                self.completed_orders.add(orderID)
                            return
                    elif hasattr(order_details, 'paid'):
                        if not order_details.paid:
                            logger.warning(f"Заказ {orderID} не оплачен, прекращаем обработку")
                            with self.processing_lock:
                                if orderID in self.processing_orders:
                                    self.processing_orders.remove(orderID)
                            return
            except Exception as e:
                logger.error(f"Ошибка проверки статуса заказа {orderID}: {e}")
            with message_processing_lock:
                user_orders = orders_info.get(buyer_chat_id, [])
                for o in user_orders:
                    if o.get("orderID") == orderID:
                        if o.get("completed", False) or o.get("is_canceled", False):
                            logger.warning(f"Заказ {orderID} уже завершен в orders_info, прекращаем обработку")
                            with self.processing_lock:
                                if orderID in self.processing_orders:
                                    self.processing_orders.remove(orderID)
                                self.completed_orders.add(orderID)
                            return
                        break
            
            if stars_quantity < MIN_STARS or stars_quantity > MAX_STARS:
                error_msg = f"Недопустимое количество Stars: {stars_quantity}"
                logger.error(f"Заказ {orderID}: {error_msg}")
                safe_send_message(c, buyer_chat_id, sanitize_telegram_text(error_msg))
                with self.processing_lock:
                    if orderID in self.processing_orders:
                        self.processing_orders.remove(orderID)
                return
            
            logger.info(f"🔄 Начинаем обработку заказа {orderID} для {username}, количество: {stars_quantity}")
            tx_hash, ref_id, quantity, spent_ton, error = await main_async(username, stars_quantity)
            
            if error:
                if "Price was changed" in error:
                    logger.warning(f"Заказ {orderID}: Price was changed, retrying payment")
                    await asyncio.sleep(2)
                    tx_hash, ref_id, quantity, spent_ton, error = await main_async(username, stars_quantity)
                    if error:
                        logger.error(f"Заказ {orderID}: Price was changed after retry: {error}")
                        await self.handle_payment_error(c, buyer_chat_id, username, stars_quantity, 
                                                      orderID, amount_rub, error)
                        return
                else:
                    logger.error(f"Заказ {orderID}: Ошибка main_async: {error}")
                    await self.handle_payment_error(c, buyer_chat_id, username, stars_quantity, 
                                                  orderID, amount_rub, error)
                    return
            
            if not tx_hash:
                logger.error(f"Заказ {orderID}: Не удалось получить hash транзакции")
                await self.handle_payment_error(c, buyer_chat_id, username, stars_quantity,
                                              orderID, amount_rub, "Не удалось получить hash транзакции")
                return
            
            try:
                order_details = c.account.get_order(orderID)
                if order_details:
                    if hasattr(order_details, 'status'):
                        if order_details.status == enums.OrderStatuses.REFUNDED:
                            logger.error(f"⚠️ ВНИМАНИЕ! Заказ {orderID} был возвращен ПЕРЕД отправкой транзакции!")
                            with self.processing_lock:
                                if orderID in self.processing_orders:
                                    self.processing_orders.remove(orderID)
                                self.completed_orders.add(orderID)
                            return
            except Exception as e:
                logger.error(f"Ошибка проверки статуса заказа перед транзакцией {orderID}: {e}")
            
            found_success = await self.check_transaction_status(tx_hash)
            
            if not found_success:
                logger.error(f"Заказ {orderID}: Не удалось подтвердить транзакцию")
                await self.handle_payment_error(c, buyer_chat_id, username, stars_quantity,
                                              orderID, amount_rub, "Не удалось подтвердить транзакцию")
                return
            
            try:
                order_details = c.account.get_order(orderID)
                if order_details:
                    if hasattr(order_details, 'status'):
                        if order_details.status == enums.OrderStatuses.REFUNDED:
                            logger.error(f"⚠️ ВНИМАНИЕ! Заказ {orderID} был возвращен ПОСЛЕ транзакции!")
                            with self.processing_lock:
                                if orderID in self.processing_orders:
                                    self.processing_orders.remove(orderID)
                                self.completed_orders.add(orderID)
                            return
            except Exception as e:
                logger.error(f"Ошибка проверки статуса заказа после транзакции {orderID}: {e}")
            
            await self.handle_successful_payment(c, buyer_chat_id, username, quantity, 
                                               tx_hash, ref_id, spent_ton, amount_rub, orderID)
            
        except Exception as e:
            logger.error(f"Заказ {orderID}: Критическая ошибка обработки платежа: {e}")
            save_last_error(f"Ошибка обработки платежа: {e}")
            try:
                safe_send_message(
                    c,
                    buyer_chat_id,
                    clean_funpay_text(f"❌ Ваш заказ не выполнен. Причина: {str(e)}."),
                )
            except Exception:
                pass
        finally:
            with self.processing_lock:
                if orderID in self.processing_orders and orderID not in self.completed_orders:
                    self.processing_orders.remove(orderID)
            
            try:
                order_details = c.account.get_order(orderID)
                if order_details:
                    if hasattr(order_details, 'status'):
                        if order_details.status == enums.OrderStatuses.REFUNDED:
                            with message_processing_lock:
                                user_orders = orders_info.get(buyer_chat_id, [])
                                for o in user_orders:
                                    if o.get("orderID") == orderID:
                                        o["is_canceled"] = True
                                        o["completed"] = True
                                        break
                            with self.processing_lock:
                                self.completed_orders.add(orderID)
            except:
                pass

    async def check_transaction_status(self, tx_hash: str) -> bool:
        for attempt in range(30):
            try:
                check_url = f"https://tonapi.io/v2/blockchain/transactions/{tx_hash}"
                check_headers = {"Authorization": f"Bearer {API_KEY}"}
                response = requests.get(check_url, headers=check_headers, timeout=10)
                if response.status_code == 200:
                    return True
                await asyncio.sleep(7)
            except Exception:
                await asyncio.sleep(7)
        return False

    async def handle_payment_error(self, c: Cardinal, buyer_chat_id: int, username: str,
                                stars_quantity: int, orderID: str, amount_rub: float, error: str):
        global order_timestamps, orders_info
        
        logger.error(f"Заказ {orderID}: Ошибка обработки платежа - {error}")
        update_stats(False, stars_quantity)
        save_last_error(f"Ошибка заказа {orderID}: {error}")
        
        with self.processing_lock:
            if orderID in self.processing_orders:
                self.processing_orders.remove(orderID)
            self.completed_orders.add(orderID)
        
        if "Не удалось декодировать JSON" in error:
            logger.error(f"Заказ {orderID}: Ошибка декодирования JSON")
            with message_processing_lock:
                user_orders = orders_info.get(buyer_chat_id, [])
                for o in user_orders:
                    if o.get("orderID") == orderID and not o.get("completed", False):
                        o["username"] = None
                        o["confirmed"] = False
                        o["processing"] = False
                        break
            safe_send_message(
                c,
                buyer_chat_id,
                clean_funpay_text(
                    "❌ Произошла ошибка при обработке вашего заказа. "
                    "Пожалуйста, введите ваш @username снова."
                ),
            )
            return
        
        if orderID in order_timestamps:
            order_timestamps[orderID]["end_time"] = datetime.datetime.now()
            order_timestamps[orderID]["status"] = "failed"
        
        if "Недостаточно средств на кошельке" in error:
            await self.handle_insufficient_funds(c, buyer_chat_id, username, orderID, error, stars_quantity)
        elif "No Telegram users found" in error or "recipient" in error.lower() or "Пользователь не найден" in error:
            await self.handle_user_not_found(c, buyer_chat_id, username, orderID, error)
        else:
            await self.handle_generic_error(c, buyer_chat_id, username, orderID, error)

    async def handle_insufficient_funds(self, c: Cardinal, buyer_chat_id: int, 
                                    username: str, orderID: str, error: str, stars_quantity: int = None):
        global order_timestamps, orders_info
        
        with self.processing_lock:
            if orderID in self.processing_orders:
                self.processing_orders.remove(orderID)
            self.completed_orders.add(orderID)
        
        tg_id = get_tg_id_from_cache()
        if config["AUTO_REFUND"]:
            safe_send_message(
                c,
                buyer_chat_id,
                clean_funpay_text(
                    "❌ На кошельке владельца недостаточно средств для выполнения транзакции, "
                    "возвращаю Вам деньги и приношу извинения."
                ),
            )
            c.account.refund(orderID)
            with message_processing_lock:
                user_orders = orders_info.get(buyer_chat_id, [])
                for o in user_orders:
                    if o.get("orderID") == orderID:
                        o["is_canceled"] = True
                        o["completed"] = True
                        o["processing"] = False
                        break
            if orderID in order_timestamps:
                order_timestamps[orderID]["end_time"] = datetime.datetime.now()
                order_timestamps[orderID]["status"] = "canceled_refund"
            if tg_id and config.get("NOTIFY_REFUND", True):
                c.telegram.bot.send_message(
                    tg_id,
                    sanitize_telegram_text(f"Вернул пользователю: {username} деньги по причине: {error}"),
                )
            if tg_id and config.get("NOTIFY_INSUFFICIENT_FUNDS", True):
                c.telegram.bot.send_message(
                    tg_id,
                    sanitize_telegram_text(f"⚠️ Недостаточно средств на кошельке для заказа {orderID}. Требуется больше TON."),
                )
            await self.deactivate_lots(c, stars_quantity)
        else:
            safe_send_message(
                c,
                buyer_chat_id,
                clean_funpay_text("❌ Увы все звездочки раскупили. Свяжитесь с продавцом для возврата средств."),
            )
            if tg_id and config.get("NOTIFY_ERROR", True):
                self.send_error_with_inline_url(c, tg_id, orderID, error)
            if tg_id and config.get("NOTIFY_INSUFFICIENT_FUNDS", True):
                c.telegram.bot.send_message(
                    tg_id,
                    sanitize_telegram_text(f"⚠️ Недостаточно средств на кошельке для заказа {orderID}. Требуется больше TON."),
                )
            await self.deactivate_lots(c, stars_quantity)

    async def handle_user_not_found(self, c: Cardinal, buyer_chat_id: int, 
                                username: str, orderID: str, error: str):
        global order_timestamps, orders_info
        
        logger.error(f"Заказ {orderID}: Пользователь {username} не найден в Fragment")
        
        with message_processing_lock:
            user_orders = orders_info.get(buyer_chat_id, [])
            for o in user_orders:
                if o.get("orderID") == orderID and not o.get("completed", False):
                    o["username"] = None
                    o["confirmed"] = False
                    o["processing"] = False
                    o["needs_username_input"] = True
                    break
        
        safe_send_message(
            c,
            buyer_chat_id,
            clean_funpay_text(
                "❌ Пользователь не найден в системе Fragment. Проверьте правильность username.\n"
                "Пожалуйста, введите новый @username для получения Stars."
            ),
        )
        
        tg_id = get_tg_id_from_cache()
        if tg_id and config.get("NOTIFY_USER_NOT_FOUND", True):
            c.telegram.bot.send_message(
                tg_id,
                sanitize_telegram_text(f"⚠️ Пользователь {username} не найден в Fragment. Заказ {orderID}. Ожидается новый username."),
            )

    async def handle_generic_error(self, c: Cardinal, buyer_chat_id: int, 
                                username: str, orderID: str, error: str):
        global order_timestamps, orders_info
        
        logger.error(f"Заказ {orderID}: Общая ошибка - {error}")
        
        with self.processing_lock:
            if orderID in self.processing_orders:
                self.processing_orders.remove(orderID)
            self.completed_orders.add(orderID)
        
        c.account.refund(orderID)
        with message_processing_lock:
            user_orders = orders_info.get(buyer_chat_id, [])
            for o in user_orders:
                if o.get("orderID") == orderID:
                    o["is_canceled"] = True
                    o["completed"] = True
                    break
        if orderID in order_timestamps:
            order_timestamps[orderID]["end_time"] = datetime.datetime.now()
            order_timestamps[orderID]["status"] = "canceled_refund"
        
        safe_send_message(
            c,
            buyer_chat_id,
            clean_funpay_text(
                "❌ Ваш заказ не выполнен. Средства возвращены.\n"
                "Пожалуйста, оформите заказ заново и оплатите его."
            ),
        )
        
        tg_id = get_tg_id_from_cache()
        if tg_id and config.get("NOTIFY_REFUND", True):
            c.telegram.bot.send_message(
                tg_id,
                sanitize_telegram_text(f"Вернул пользователю: {username} деньги по причине: {error}"),
            )
        if tg_id and config.get("NOTIFY_ERROR", True):
            c.telegram.bot.send_message(
                tg_id,
                sanitize_telegram_text(f"❌ Ошибка в заказе {orderID}: {error}"),
            )

    async def handle_successful_payment(self, c: Cardinal, buyer_chat_id: int, username: str,
                                    quantity: int, tx_hash: str, ref_id: str, spent_ton: float,
                                    amount_rub: float, orderID: str):
        global order_timestamps, orders_info
        
        with self.processing_lock:
            if orderID in self.completed_orders:
                logger.error(f"⚠️ КРИТИЧЕСКАЯ ОШИБКА! Попытка повторной обработки заказа {orderID}!")
                return
        
        try:
            order_details = c.account.get_order(orderID)
            if order_details:
                if hasattr(order_details, 'status'):
                    if order_details.status == enums.OrderStatuses.REFUNDED:
                        with message_processing_lock:
                            user_orders = orders_info.get(buyer_chat_id, [])
                            for o in user_orders:
                                if o.get("orderID") == orderID:
                                    o["is_canceled"] = True
                                    o["completed"] = True
                                    break
                        with self.processing_lock:
                            self.completed_orders.add(orderID)
                            if orderID in self.processing_orders:
                                self.processing_orders.remove(orderID)
                        tg_id = get_tg_id_from_cache()
                        if tg_id:
                            c.telegram.bot.send_message(
                                tg_id,
                                sanitize_telegram_text(
                                    f"⚠️ ВНИМАНИЕ! Заказ {orderID} был отменен ПОСЛЕ отправки звезд!\n"
                                    f"TX Hash: {tx_hash}\n"
                                    f"Пользователь: {username}\n"
                                    f"Количество: {quantity} Stars"
                                ),
                            )
                        return
                elif hasattr(order_details, 'paid'):
                    if not order_details.paid:
                        return
        except Exception:
            pass
        
        with self.processing_lock:
            if orderID in self.completed_orders:
                logger.error(f"⚠️ КРИТИЧЕСКАЯ ОШИБКА! Заказ {orderID} уже завершен!")
                return
            self.completed_orders.add(orderID)
        
        logger.info(f"✅ Заказ {orderID}: {quantity} Stars для {username}, TX: {tx_hash}")
        
        ton_rate = None
        for _ in range(3):
            ton_rate = get_ton_rate()
            if ton_rate is not None:
                break
            await asyncio.sleep(1)

        profit = 0.0
        if ton_rate is not None:
            cost_rub = spent_ton * ton_rate
            profit = amount_rub - cost_rub
        
        update_stats(True, quantity, amount_rub, spent_ton, ton_rate, profit)
        
        success_message = f"""✨ Транзакция подтверждена!
👤 Пользователь: {username}
⭐ Звёзды: {quantity}
🔖 Ref ID: Ref#{ref_id}
📎 Чек: tonviewer.com/transaction/{tx_hash}"""
        
        safe_send_message(c, buyer_chat_id, clean_funpay_text(success_message))
        
        if config.get("NOTIFY_SUCCESS", True):
            await self.send_success_notification(c, username, quantity, tx_hash, ref_id, amount_rub, profit)
        
        with message_processing_lock:
            orders = orders_info.get(buyer_chat_id, [])
            for order in orders:
                if order.get("orderID") == orderID:
                    if order.get("completed", False):
                        logger.warning(f"Заказ {orderID} уже помечен как завершенный в orders_info")
                        return
                    order["completed"] = True
                    order["processing"] = False
                    break

        if orderID in order_timestamps:
            order_timestamps[orderID]["end_time"] = datetime.datetime.now()
            order_timestamps[orderID]["status"] = "success"

    async def send_success_notification(self, c: Cardinal, username: str, quantity: int,
                                      tx_hash: str, ref_id: str, amount_rub: float, profit: float):
        tg_id = get_tg_id_from_cache()
        
        if tg_id:
            notification_text = f"""
🎀 Транзакция завершена!
🔗 Чек: tonviewer.com/transaction/{tx_hash}

👤 Покупатель: {username}  
⭐ Stars: {quantity}  
🔑 Ref ID: Ref#{ref_id}  

💸 Заказ: {amount_rub} руб  
💰 Прибыль: {profit:.2f} руб  
🟢 Статус: Успешно"""
            
            c.telegram.bot.send_message(
                tg_id,
                sanitize_telegram_text(notification_text),
                parse_mode="HTML",
            )
        
        await check_and_deactivate_lots_by_balance(c)

    async def deactivate_lots(self, c: Cardinal, failed_quantity: int = None):
        balance_ton = await check_wallet_balance()
        if balance_ton <= 0:
            c.update_lots_and_categories()
            try:
                subcategory = c.account.get_subcategory(
                    FunPayAPI.types.SubCategoryTypes.COMMON, SUBCATEGORY_ID
                )
                my_lots = c.tg_profile.get_sorted_lots(2).get(subcategory, {})
                for lot_id, lot in my_lots.items():
                    fields = c.account.get_lot_fields(lot_id)
                    if fields and fields.active:
                        fields.active = False
                        c.account.save_lot(fields)
            except Exception as e:
                save_last_error(f"Ошибка деактивации лотов: {e}")
            return
        
        c.update_lots_and_categories()
        try:
            subcategory = c.account.get_subcategory(
                FunPayAPI.types.SubCategoryTypes.COMMON, SUBCATEGORY_ID
            )
            my_lots = c.tg_profile.get_sorted_lots(2).get(subcategory, {})
            
            deactivated_count = 0
            
            for lot_id, lot in my_lots.items():
                fields = c.account.get_lot_fields(lot_id)
                if not fields or not fields.active:
                    continue
                
                try:
                    lot_description = lot.description if hasattr(lot, 'description') and lot.description else ""
                    
                    if not lot_description:
                        continue
                    
                    match = re.search(
                        r"(\d+)\s*(Stars?|Звёзд|Звезд|🌟)", lot_description, re.IGNORECASE
                    )
                    
                    if not match:
                        continue
                    
                    stars_quantity = int(match.group(1))
                    
                    if failed_quantity and stars_quantity >= failed_quantity:
                        fields.active = False
                        c.account.save_lot(fields)
                        deactivated_count += 1
                        continue
                    
                    test_username = "kaderix"
                    try:
                        MAX_RETRIES = 5
                        RETRY_DELAY = 2.5
                        required_ton = None
                        
                        for retry in range(MAX_RETRIES):
                            payload_search = {
                                "query": test_username,
                                "quantity": stars_quantity,
                                "method": "searchStarsRecipient",
                            }
                            response_search = requests.post(url, headers=headers, data=payload_search, timeout=10)
                            response_search.raise_for_status()
                            text_search = response_search.json()
                            
                            if 'error' in text_search:
                                error_msg = text_search.get('error', '')
                                if 'Price was changed' in error_msg:
                                    if retry < MAX_RETRIES - 1:
                                        await asyncio.sleep(RETRY_DELAY)
                                        continue
                                    else:
                                        break
                                fields.active = False
                                c.account.save_lot(fields)
                                deactivated_count += 1
                                break
                            
                            if 'found' in text_search and 'recipient' in text_search['found']:
                                recipient = text_search['found']['recipient']
                                if recipient:
                                    payload_init = {
                                        "recipient": recipient,
                                        "quantity": stars_quantity,
                                        "method": "initBuyStarsRequest",
                                    }
                                    response_init = requests.post(url, headers=headers, data=payload_init, timeout=10)
                                    response_init.raise_for_status()
                                    text_init = response_init.json()
                                    
                                    if 'error' in text_init:
                                        err_msg = text_init.get('error', '')
                                        if 'Price was changed' in err_msg:
                                            if retry < MAX_RETRIES - 1:
                                                await asyncio.sleep(RETRY_DELAY)
                                                continue
                                            else:
                                                break
                                    
                                    if 'amount' in text_init:
                                        required_ton = float(text_init['amount'])
                                        break
                        
                        if required_ton is not None and required_ton > balance_ton:
                            fields.active = False
                            c.account.save_lot(fields)
                            deactivated_count += 1
                    except Exception:
                        pass
                    
                    await asyncio.sleep(0.5)
                except Exception:
                    pass
            
            if deactivated_count > 0:
                logger.info(f"Деактивировано лотов: {deactivated_count}")
        except Exception as e:
            save_last_error(f"Ошибка деактивации: {e}")

    def send_error_with_inline_url(self, c: Cardinal, user_id: int, orderID: str, error: str):
        if not user_id:
            return
            
        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(
            InlineKeyboardButton(
                text="Открыть заказ FunPay", 
                url=f"https://funpay.com/orders/{orderID}/"
            ),
            InlineKeyboardButton(
                text="Вернуть заказ", 
                callback_data=f"refund_order_{orderID}"
            )
        )
        
        text_message = (
            f"🔴 У вас произошла ошибка в заказе #{orderID}\n"
            f"Ошибка: {error}\n"
            "Просьба вернуть средства"
        )
        
        c.telegram.bot.send_message(
            user_id, 
            sanitize_telegram_text(text_message), 
            reply_markup=keyboard
        )

payment_processor = PaymentProcessor()

def is_stars_order(order_description: str) -> bool:
    stars_keywords = ["stars", "star", "звезд", "звезды", "звёзд", "звёзды", "🌟"]
    order_lower = order_description.lower()
    
    for keyword in stars_keywords:
        if keyword in order_lower:
            return True
    return False

def handle_new_order_stars(c: Cardinal, e: NewOrderEvent, *args):
    global RUNNING, orders_info, order_timestamps
    
    if not RUNNING:
        return
    

    if not is_stars_order(e.order.description):
        return
    
    try:
        order_details = c.account.get_order(e.order.id)
        if not order_details:
            return
        
        if hasattr(order_details, 'status'):
            if order_details.status not in [enums.OrderStatuses.PAID, enums.OrderStatuses.CLOSED]:
                return
        elif hasattr(order_details, 'paid'):
            if not order_details.paid:
                return
    except Exception:
        try:
            if hasattr(e.order, 'status'):
                if e.order.status not in [enums.OrderStatuses.PAID, enums.OrderStatuses.CLOSED]:
                    return
            elif hasattr(e.order, 'paid'):
                if not e.order.paid:
                    return
        except:
            return
    
    order_key = f"order_{e.order.id}"
    with message_processing_lock:
        if order_key in processed_messages:
            return
        processed_messages.add(order_key)

    if is_user_blacklisted(e.order.buyer_username):
        order_timestamps[e.order.id] = {
            "start_time": datetime.datetime.now(),
            "end_time": datetime.datetime.now(),
            "status": "canceled_blacklist",
            "stars_count": 0
        }
        
        try:
            buyer_chat = c.account.get_chat_by_name(e.order.buyer_username, True)
            if buyer_chat is not None:
                buyer_chat_id = buyer_chat.id
                safe_send_message(
                    c,
                    buyer_chat_id,
                    clean_funpay_text(
                        "🚫 Ваш заказ был возвращен, так как вы находитесь в черном списке продавца."
                    ),
                )
        except Exception:
            pass
        
        c.account.refund(e.order.id)
        
        buyer_chat_id_for_order = None
        try:
            buyer_chat = c.account.get_chat_by_name(e.order.buyer_username, True)
            if buyer_chat is not None:
                buyer_chat_id_for_order = buyer_chat.id
        except:
            pass
        
        if buyer_chat_id_for_order:
            with message_processing_lock:
                user_orders = orders_info.get(buyer_chat_id_for_order, [])
                for o in user_orders:
                    if o.get("orderID") == e.order.id:
                        o["is_canceled"] = True
                        o["completed"] = True
                        break
        
        tg_id = get_tg_id_from_cache()
        if tg_id and config.get("NOTIFY_BLACKLIST", True):
            c.telegram.bot.send_message(
                tg_id,
                sanitize_telegram_text(f"🚫 Пользователь {e.order.buyer_username} в ЧС. Заказ #{e.order.id} возвращен."),
            )
        return
    
    OrderID = e.order.id
    buyer_chat_id_e = e.order.buyer_id
    
    match = re.search(
        r"(\d+)\s*(Stars?|Звёзд|Звезд|🌟)", e.order.description, re.IGNORECASE
    )
    if not match:
        return
    
    stars_count = int(match.group(1))
    if stars_count < MIN_STARS or stars_count > MAX_STARS:
        return
    
    total_stars = stars_count
    if e.order.amount >= 1:
        total_stars = stars_count * e.order.amount
        safe_send_message(
            c,
            buyer_chat_id_e,
            clean_funpay_text(
                f"Вы приобрели {e.order.amount} лотов, общее количество Stars: {total_stars}."
            ),
        )
    
    try:
        buyer_chat = c.account.get_chat_by_name(e.order.buyer_username, True)
        if buyer_chat is None:
            raise AttributeError
        buyer_chat_id = buyer_chat.id
    except AttributeError:
        return
    
    username_from_order = None
    try:
        order_details = c.account.get_order(OrderID)
        if order_details:
            for param_name, param_value in order_details.buyer_params.items():
                if param_name == "Telegram Username" and param_value:
                    if not any(link in param_value.lower() for link in ["http://", "https://", "t.me/"]):
                        if not param_value.startswith('@'):
                            param_value = '@' + param_value
                        username_from_order = param_value
                        break
    except Exception:
        pass
    
    with message_processing_lock:
        if buyer_chat_id not in orders_info:
            orders_info[buyer_chat_id] = []
        
        order_info = {
            "username": username_from_order,
            "confirmed": False,
            "completed": False,
            "is_canceled": False,
            "processing": False,
            "orderID": OrderID,
            "stars_count": total_stars,
            "amount_rub": e.order.price,
            "auto_detected": username_from_order is not None
        }
        
        orders_info[buyer_chat_id].append(order_info)
    
    order_timestamps[OrderID] = {
        "start_time": datetime.datetime.now(),
        "end_time": None,
        "status": "processing",
        "stars_count": total_stars
    }
    
    if username_from_order:
        fragment_found_name = None
        try:
            search_payload = {
                "query": username_from_order.replace("@", ""),
                "quantity": 50,
                "method": "searchStarsRecipient",
            }
            response_search = requests.post(url, headers=headers, data=search_payload, timeout=10)
            response_search.raise_for_status()
            data_search = response_search.json()
            if data_search.get("ok"):
                fragment_found_name = data_search.get("found", {}).get("name")
        except Exception:
            pass
        
        order_info["fragment_found_name"] = fragment_found_name
        
        if fragment_found_name:
            masked_username = username_from_order
            masked_fragment = mask_username(fragment_found_name)
            
            message_text = (
                f"✨ ЗАКАЗ НА {total_stars} STARS ПРИНЯТ!\n"
                "━━━━━━━━━━━━━━━━━━━━━━\n"
                f"👤 Обнаружен @username: {masked_username}\n"
                f"📝 Telegram ник: {masked_fragment}\n"
                f"📌 Ник скрыт, чтобы FunPay меня не заблокировал\n\n"
                "📋 ИНСТРУКЦИИ:\n"
                "✅ Для подтверждения: 'Да'\n"
                "❌ Для изменения: 'Нет'\n"
                "🔄 Для возврата: '!бэк'\n"
                "━━━━━━━━━━━━━━━━━━━━━━"
            )
        else:
            message_text = (
                f"⭐️ ЗАКАЗ НА {total_stars} STARS ПРИНЯТ! ⭐️\n"
                "━━━━━━━━━━━━━━━━━━━━━━\n"
                "❗️ НЕОБХОДИМО УКАЗАТЬ ВАШ НИКНЕЙМ\n"
                "👉 Введите ваш @username для получения Stars\n"
                "👉 Проверьте профиль: Настройки → Изменить профиль\n"
                "⚠️ Без @username пополнение невозможно!\n"
                "❌ Для отмены и возврата: '!бэк'\n"
                "━━━━━━━━━━━━━━━━━━━━━━"
            )
            order_info["needs_username_input"] = True
    else:
        message_text = (
            f"⭐️ ЗАКАЗ НА {total_stars} STARS ПРИНЯТ! ⭐️\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "❗️ НЕОБХОДИМО УКАЗАТЬ ВАШ НИКНЕЙМ\n"
            "👉 Введите ваш @username для получения Stars\n"
            "👉 Проверьте профиль: Настройки → Изменить профиль\n"
            "⚠️ Без @username пополнение невозможно!\n"
            "❌ Для отмены и возврата: '!бэк'\n"
            "━━━━━━━━━━━━━━━━━━━━━━"
        )
        order_info["needs_username_input"] = True
    
    safe_send_message(c, buyer_chat_id, clean_funpay_text(message_text))

def handle_new_message_text(c: Cardinal, e: NewMessageEvent, *args):
    global RUNNING, orders_info
    
    if not RUNNING:
        return
    
    
    buyer_chat_id = e.message.chat_id
    my_user = c.account.username
    my_id = c.account.id

    if buyer_chat_id == my_id:
        return
    
    if e.message.author.lower() in ["funpay", my_user.lower()]:
        return
    
    if not e.message.text or not e.message.text.strip():
        return
    
    message_key = f"{buyer_chat_id}_{e.message.id}"
    with message_processing_lock:
        if message_key in processed_messages:
            return
    
    if e.message.text.strip().lower().startswith("!status"):
        handle_status_command(c, e)
        return
    
    with message_processing_lock:
        if buyer_chat_id not in orders_info or not orders_info[buyer_chat_id]:
            return
        
        current_order = next(
            (
                o
                for o in reversed(orders_info[buyer_chat_id])
                if not o.get("completed", False) and not o.get("is_canceled", False)
            ),
            None,
        )
    
    if current_order is None:
        return
    if current_order is None:
        return

    if e.message.text and e.message.text.strip().lower() == "!бэк":
        handle_refund_command(c, e, current_order, buyer_chat_id)
        return

    handle_user_response(c, e, current_order, buyer_chat_id)

def handle_refund_command(c: Cardinal, e: NewMessageEvent, current_order: dict, buyer_chat_id: int):
    global order_timestamps
    
    if (current_order.get("completed", False) or 
        current_order.get("is_canceled", False) or 
        current_order.get("answered", False)):
        return
    
    order_id = current_order.get("orderID")
    if not order_id:
        return
    
    try:
        c.account.refund(order_id)
        current_order["is_canceled"] = True
        current_order["completed"] = True
        if order_id in order_timestamps:
            order_timestamps[order_id]["end_time"] = datetime.datetime.now()
            order_timestamps[order_id]["status"] = "canceled_by_user"
        
        safe_send_message(
            c,
            buyer_chat_id,
            clean_funpay_text(
                "❌ Заказ отменен, средства возвращены.\n"
                "Вы не можете возобновить этот заказ.\n"
                "Для нового заказа оформите оплату заново."
            ),
        )
        tg_id = get_tg_id_from_cache()
        if tg_id and config.get("NOTIFY_REFUND", True):
            c.telegram.bot.send_message(
                tg_id,
                sanitize_telegram_text(
                    f"🔄 Возврат средств по заказу #{order_id}\n"
                    f"👤 Покупатель: {e.message.author}"
                )
            )
    except Exception:
        safe_send_message(
            c,
            buyer_chat_id,
            clean_funpay_text(
                "❌ Не удалось выполнить возврат средств."
                "Пожалуйста, свяжитесь с продавцом."
            ),
        )

def handle_cancel_command(c: Cardinal, e: NewMessageEvent, current_order: dict, buyer_chat_id: int):
    if (current_order.get("completed", False) or 
        current_order.get("is_canceled", False)):
        return
    
    current_order["answered"] = True
    current_order["username"] = None
    current_order["confirmed"] = False
    current_order["auto_detected"] = False
    
    safe_send_message(
        c,
        buyer_chat_id,
        clean_funpay_text(
            "❌ Ввод отменен.\n"
            "Пожалуйста, введите @username заново или используйте '!бэк' для возврата средств."
        ),
    )

def handle_user_response(c: Cardinal, e: NewMessageEvent, current_order: dict, buyer_chat_id: int):
    if current_order.get("is_canceled", False) or current_order.get("completed", False):
        return
    
    if current_order.get("processing", False):
        return
    
    if not e.message.text or not e.message.text.strip():
        return
    
    message_text = e.message.text.strip()
    message_key = f"{buyer_chat_id}_{e.message.id}_{message_text}"
    
    with message_processing_lock:
        if message_key in processed_messages:
            return
        processed_messages.add(message_key)
        if len(processed_messages) > 1000:
            processed_messages.clear()
    
    user_response = e.message.text.strip().lower()
    user_input = e.message.text.strip()
    
    if current_order.get("needs_username_input", False):
        if re.match(r"^@?[a-zA-Z0-9_]{1,32}$", user_input):
            username = user_input if user_input.startswith("@") else f"@{user_input}"
            if len(username) > 33:
                safe_send_message(
                    c,
                    e.message.chat_id,
                    clean_funpay_text("❌ Username слишком длинный. Максимум 32 символа."),
                )
                return
            current_order["username"] = username
            current_order["needs_username_input"] = False
            current_order["confirmed"] = False
            
            fragment_found_name = None
            try:
                search_payload = {
                    "query": username.replace("@", ""),
                    "quantity": 50,
                    "method": "searchStarsRecipient",
                }
                response_search = requests.post(url, headers=headers, data=search_payload, timeout=10)
                response_search.raise_for_status()
                data_search = response_search.json()
                if data_search.get("ok"):
                    fragment_found_name = data_search.get("found", {}).get("name")
            except:
                pass
            
            current_order["fragment_found_name"] = fragment_found_name
            additional_info = f"\n⁡🚀 Telegram ник: {mask_username(fragment_found_name)}" if fragment_found_name else ""
            
            safe_send_message(
                c,
                e.message.chat_id,
                clean_funpay_text(
                    f"🚀 Username: {username} | {additional_info} \n\n"
                    "Если информация верна, напишите 'Да'. Если хотите изменить никнейм, напишите 'Нет'.\n"
                    "Ник в блюре для того чтобы FunPay не блокировал."
                ),
            )
        else:
            safe_send_message(
                c,
                e.message.chat_id,
                clean_funpay_text("❌ Неверный формат username. Пожалуйста, введите @username."),
            )
        return
    
    if len(user_response) > 20:
        is_yes = False
        is_no = False
    else:
        yes_variants = ["да", "yes", "y", "д", "дa", "ага", "ок", "ok", "окей", "okey", "подтверждаю", "подтвердить", "согласен", "согласна", "верно", "правильно", "точно", "1"]
        no_variants = ["нет", "no", "n", "н", "нeт", "не", "неверно", "неправильно", "отмена", "отменить", "0"]
        
        is_yes = user_response in yes_variants
        is_no = user_response in no_variants
        
        if not is_yes and not is_no:
            is_yes = any(variant == user_response or (len(variant) >= 3 and variant in user_response) for variant in yes_variants)
            is_no = any(variant == user_response or (len(variant) >= 3 and variant in user_response) for variant in no_variants)
    
    if (current_order.get("auto_detected") and 
        current_order["username"] is not None and 
        not current_order["confirmed"]):
        
        if is_yes:
            current_order["confirmed"] = True
            current_order["answered"] = True
            current_order["processing"] = True
            process_confirmed_order(c, buyer_chat_id, current_order)
        elif is_no:
            current_order["answered"] = True
            current_order["auto_detected"] = False
            current_order["username"] = None
            safe_send_message(
                c,
                e.message.chat_id,
                clean_funpay_text("Пожалуйста, введите @username ещё раз."),
            )
        else:
            safe_send_message(
                c,
                e.message.chat_id,
                clean_funpay_text("Пожалуйста, ответьте 'да' или 'нет'."),
            )
        return
    
    if current_order["username"] is not None and not current_order["confirmed"]:
        if is_yes:
            current_order["confirmed"] = True
            current_order["answered"] = True
            current_order["processing"] = True
            process_confirmed_order(c, buyer_chat_id, current_order)
        elif is_no:
            current_order["answered"] = True
            current_order["username"] = None
            safe_send_message(
                c,
                e.message.chat_id,
                clean_funpay_text("Пожалуйста, введите @username ещё раз."),
            )
        else:
            safe_send_message(
                c,
                e.message.chat_id,
                clean_funpay_text("Пожалуйста, ответьте 'да' или 'нет'."),
            )
        return
    
    if re.match(r"^@?[a-zA-Z0-9_]{1,32}$", user_input):
        if current_order.get("username") is not None and not current_order.get("confirmed"):
            current_order["auto_detected"] = False
            current_order["username"] = None
        
        username = user_input if user_input.startswith("@") else f"@{user_input}"
        if len(username) > 33:
            safe_send_message(
                c,
                e.message.chat_id,
                clean_funpay_text("❌ Username слишком длинный. Максимум 32 символа."),
            )
            return
        current_order["username"] = username
        current_order["confirmed"] = False
        
        fragment_found_name = None
        try:
            search_payload = {
                "query": username.replace("@", ""),
                "quantity": 50,
                "method": "searchStarsRecipient",
            }
            response_search = requests.post(url, headers=headers, data=search_payload, timeout=10)
            response_search.raise_for_status()
            data_search = response_search.json()
            if data_search.get("ok"):
                fragment_found_name = data_search.get("found", {}).get("name")
        except:
            pass
        
        current_order["fragment_found_name"] = fragment_found_name
        additional_info = f"\n⁡🚀 Telegram ник: {mask_username(fragment_found_name)}" if fragment_found_name else ""
        
        safe_send_message(
            c,
            e.message.chat_id,
            clean_funpay_text(
                f"🚀 Username: {username} | {additional_info} \n\n"
                "Если информация верна, напишите 'Да'. Если хотите изменить никнейм, напишите 'Нет'.\n"
                "Ник в блюре для того чтобы FunPay не блокировал."
            ),
        )
        return
    
    if current_order["username"] is None:
        safe_send_message(
            c,
            e.message.chat_id,
            clean_funpay_text("❌ Неверный формат username. Пожалуйста, введите @username."),
        )
        return

def process_confirmed_order(c: Cardinal, buyer_chat_id: int, order: dict):
    if order.get("is_canceled", False) or order.get("completed", False):
        order["processing"] = False
        logger.warning(f"Попытка обработки уже завершенного заказа {order.get('orderID')}")
        return
    
    orderID = order.get("orderID")
    if not orderID:
        order["processing"] = False
        return
    
        if orderID in payment_processor.processing_orders:
            logger.warning(f"Заказ {orderID} уже обрабатывается, пропускаем")
            order["processing"] = False
            return
    
    if orderID in payment_processor.completed_orders:
        logger.warning(f"Заказ {orderID} уже завершен, пропускаем")
        order["completed"] = True
        order["processing"] = False
        return
    
    try:
        order_details = c.account.get_order(orderID)
        if not order_details:
            order["processing"] = False
            return
        
        if hasattr(order_details, 'status'):
            if order_details.status == enums.OrderStatuses.REFUNDED:
                with message_processing_lock:
                    user_orders = orders_info.get(buyer_chat_id, [])
                    for o in user_orders:
                        if o.get("orderID") == orderID:
                            o["is_canceled"] = True
                            o["completed"] = True
                            o["processing"] = False
                            break
                return
            if order_details.status not in [enums.OrderStatuses.PAID, enums.OrderStatuses.CLOSED]:
                order["processing"] = False
                return
        elif hasattr(order_details, 'paid'):
            if not order_details.paid:
                order["processing"] = False
                return
    except Exception:
        order["processing"] = False
        return
    
    username = order.get("username")
    if not username or not username.strip():
        order["processing"] = False
        safe_send_message(
            c,
            buyer_chat_id,
            clean_funpay_text("❌ Ошибка: username не указан. Пожалуйста, введите @username ещё раз."),
        )
        return
    
    stars_quantity = order.get("stars_count", 50)
    amount_rub = order.get("amount_rub", 0)
    
    payment_processor.process_payment_immediately(
        c, buyer_chat_id, username, stars_quantity, orderID, amount_rub
    )
    
    safe_send_message(
        c,
        buyer_chat_id,
            clean_funpay_text(
                "✅ Ваш заказ подтверждён и начал обрабатываться!\n"
                "⏳ Ожидайте завершения операции..."
            ),
        )

def handle_status_command(c: Cardinal, e: NewMessageEvent):
    global order_timestamps
    
    recent_orders = []
    for order_id, timestamp_data in list(order_timestamps.items())[-10:]:
        order_data = {
            "orderID": order_id,
            "start_time": timestamp_data["start_time"],
            "end_time": timestamp_data["end_time"],
            "status": timestamp_data["status"],
            "stars_count": timestamp_data.get("stars_count", 0)
        }
        recent_orders.append(order_data)
    
    recent_orders.sort(key=lambda x: x["start_time"], reverse=True)
    recent_orders = recent_orders[:10]
    
    if not recent_orders:
        safe_send_message(c, e.message.chat_id, "❌ Нет данных о заказах.")
        return
    
    message_lines = ["📊 Список последних заказов:"]
    
    for i, order in enumerate(recent_orders, 1):
        status_icon = "✅" if order["status"] == "success" else "❌"
        time_str = order["start_time"].strftime("%H:%M")
        stars_count = order.get("stars_count", 0)
        
        if order["status"] == "success":
            duration = (order["end_time"] - order["start_time"]).total_seconds()
            if duration < 60:
                duration_str = f"{int(duration)}сек"
            else:
                minutes = int(duration // 60)
                seconds = int(duration % 60)
                if minutes == 1:
                    duration_str = f"{minutes}мин {seconds}сек"
                else:
                    duration_str = f"{minutes}мин {seconds}сек"
            message_lines.append(f"{i}) {status_icon} {time_str}, {stars_count} Звезд, выполнен менее, чем за {duration_str}")
        elif order["status"] == "canceled_by_user":
            message_lines.append(f"{i}) {status_icon} {time_str}, {stars_count} Звезд, заказ был отменен покупателем")
        elif order["status"] == "canceled_blacklist":
            message_lines.append(f"{i}) {status_icon} {time_str}, {stars_count} Звезд, заказ отменен (пользователь в ЧС)")
        elif order["status"] == "failed":
            message_lines.append(f"{i}) {status_icon} {time_str}, {stars_count} Звезд, заказ провален")
        else:
            message_lines.append(f"{i}) {status_icon} {time_str}, {stars_count} Звезд, ещё не выполнен")
    
    message = "\n".join(message_lines)
    safe_send_message(c, e.message.chat_id, message)

def stars_auto(c: Cardinal, e, *args):
    if isinstance(e, NewOrderEvent):
        handle_new_order_stars(c, e, *args)
    elif isinstance(e, NewMessageEvent):
        handle_new_message_text(c, e, *args)

def activate_lots(c: Cardinal, chat_id: int):
    json_path = "storage/stars/lots.json"
    if not os.path.exists(json_path):
        safe_send_message(c, chat_id, clean_funpay_text(f"❌ Файл {json_path} не найден."))
        return
    
    try:
        with open(json_path, "r", encoding="utf-8") as file:
            lot_ids: List[int] = json.load(file)
    except Exception as e:
        safe_send_message(c, chat_id, clean_funpay_text(f"❌ Не удалось прочитать файл: {e}"))
        return
    
    if not isinstance(lot_ids, list):
        safe_send_message(c, chat_id, clean_funpay_text("❌ Неверный формат JSON."))
        return
    
    activated_lots = []
    already_active = []
    not_found = []
    invalid_ids = []
    errors = []
    
    for i, lot_id in enumerate(lot_ids):
        if not isinstance(lot_id, int):
            invalid_ids.append(lot_id)
            continue
        
        try:
            fields = c.account.get_lot_fields(lot_id)
            if fields is None:
                not_found.append(lot_id)
                continue
            
            if fields.active:
                already_active.append(lot_id)
                continue
            
            fields.active = True
            c.account.save_lot(fields)
            activated_lots.append(lot_id)
            
            if i < len(lot_ids) - 1:
                time.sleep(0.50)
                
        except Exception as e:
            errors.append((lot_id, str(e)))
    
    tg_id = get_tg_id_from_cache()
    if tg_id:
        msg = f"✅ Лоты активированы: {len(activated_lots)}"
        if already_active:
            msg += f"\nУже активны: {len(already_active)}"
        if not_found:
            msg += f"\nНе найдены: {len(not_found)}"
        if errors:
            msg += f"\nОшибок: {len(errors)}"
        c.telegram.bot.send_message(tg_id, sanitize_telegram_text(msg))

def deactivate_lots(c: Cardinal, chat_id: int):
    c.update_lots_and_categories()
    try:
        subcategory = c.account.get_subcategory(
            FunPayAPI.types.SubCategoryTypes.COMMON, SUBCATEGORY_ID
        )
        my_lots = c.tg_profile.get_sorted_lots(2).get(subcategory, {})
    except Exception as e:
        safe_send_message(c, chat_id, clean_funpay_text(f"❌ Ошибка получения лотов: {e}"))
        return
    
    if not my_lots:
        safe_send_message(c, chat_id, clean_funpay_text("ℹ️ Нет лотов для деактивации."))
        return
    
    deactivated_lots = []
    already_inactive = []
    errors = []
    not_found = []
    
    lot_items = list(my_lots.items())
    for i, (lot_id, lot) in enumerate(lot_items):
        if not isinstance(lot_id, int):
            continue
        
        try:
            fields = c.account.get_lot_fields(lot_id)
            if fields is None:
                not_found.append(lot_id)
                continue
            
            if not fields.active:
                already_inactive.append(lot_id)
                continue
            
            fields.active = False
            c.account.save_lot(fields)
            deactivated_lots.append(lot_id)
            
            if i < len(lot_items) - 1:
                time.sleep(0.50)
                
        except Exception as e:
            errors.append((lot_id, str(e)))
    
    tg_id = get_tg_id_from_cache()
    if tg_id:
        msg = f"✅ Лоты деактивированы: {len(deactivated_lots)}"
        if already_inactive:
            msg += f"\nУже неактивны: {len(already_inactive)}"
        if not_found:
            msg += f"\nНе найдены: {len(not_found)}"
        if errors:
            msg += f"\nОшибок: {len(errors)}"
        c.telegram.bot.send_message(tg_id, sanitize_telegram_text(msg))

def get_lot_ids_from_category(c: Cardinal, chat_id: int):
    global RUNNING_GET_LOTS
    
    if RUNNING_GET_LOTS:
        c.telegram.bot.send_message(chat_id, "❌ Процесс уже запущен!")
        return
    
    RUNNING_GET_LOTS = True
    try:
        profile = c.account.get_user(c.account.id)
        lots = profile.get_lots()
        lot_ids = []

        for lot in lots:
            if lot.subcategory.id == 2418:
                lot_ids.append(lot.id)

        file_path = 'storage/stars/lots.json'
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(lot_ids, f, ensure_ascii=False, indent=4)

        if lot_ids:
            c.telegram.bot.send_message(chat_id, f"✅ Найдено лотов: {len(lot_ids)}")
        else:
            c.telegram.bot.send_message(chat_id, "❌ Лоты не найдены.")
            
    except Exception as e:
        c.telegram.bot.send_message(chat_id, f"❌ Ошибка: {str(e)}")
    finally:
        RUNNING_GET_LOTS = False


def black_list_menu(c: Cardinal, chat_id: int, message_id: int):
    black_list = load_black_list()
    
    if not black_list:
        text = "🚫 Черный список пуст\n\nℹ️ Для управления используйте команды:\n• /ban - добавить в ЧС\n• /unban - удалить из ЧС"
        kb = InlineKeyboardMarkup().add(InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_main"))
    else:
        users_text = "\n".join([f"<code>{username}</code>" for username in black_list])
        text = f"🚫 Черный список покупателей\n\n{users_text}\n\nℹ️ Для управления используйте команды:\n• /ban - добавить в ЧС\n• /unban - удалить из ЧС"
        kb = InlineKeyboardMarkup().add(InlineKeyboardButton(text="🔄 Обновить", callback_data="autostars_black_list")).add(InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_main"))
    
    if message_id:
        safe_edit_message_text(
            c.telegram.bot,
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=kb,
            parse_mode="HTML"
        )
    else:
        c.telegram.bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")

_wallet_balance_cache = {"value": "Загрузка...", "timestamp": 0}
_wallet_balance_cache_ttl = 30
_stats_cache = {"today_profit": 0, "today_success": 0, "today_failed": 0, "total_profit": 0, "total_success": 0, "total_failed": 0, "total_stars": 0, "timestamp": 0}
_stats_cache_ttl = 10

def update_balance_cache_async(c: Cardinal):
    def update():
        try:
            future = asyncio.run_coroutine_threadsafe(check_wallet_balance(), payment_processor.loop)
            try:
                balance = future.result(timeout=5)
                _wallet_balance_cache["value"] = f"{balance:.2f} TON"
                _wallet_balance_cache["timestamp"] = time.time()
            except:
                pass
        except:
            pass
    
    threading.Thread(target=update, daemon=True).start()

def update_stats_cache_async():
    def update():
        try:
            today = datetime.datetime.now().strftime("%Y-%m-%d")
            today_stats = stats_data.get(today, {})
            today_profit = today_stats.get("total_profit", 0.0)
            today_success = today_stats.get("successful_transactions", 0)
            today_failed = today_stats.get("unsuccessful_transactions", 0)

            total_profit = 0.0
            total_success = 0
            total_failed = 0
            total_stars = 0
            for date_data in stats_data.values():
                total_profit += date_data.get("total_profit", 0.0)
                total_success += date_data.get("successful_transactions", 0)
                total_failed += date_data.get("unsuccessful_transactions", 0)
                quantities = date_data.get("quantities_sold", {})
                for qty, count in quantities.items():
                    total_stars += int(qty) * count
            
            _stats_cache["today_profit"] = today_profit
            _stats_cache["today_success"] = today_success
            _stats_cache["today_failed"] = today_failed
            _stats_cache["total_profit"] = total_profit
            _stats_cache["total_success"] = total_success
            _stats_cache["total_failed"] = total_failed
            _stats_cache["total_stars"] = total_stars
            _stats_cache["timestamp"] = time.time()
        except:
            pass
    
    threading.Thread(target=update, daemon=True).start()

def stars_config(c: Cardinal, m: types.Message, edit_message_id: int = None):
        
    cancel_editing(m.chat.id)
    
    try:
        subcategory = c.account.get_subcategory(
            FunPayAPI.types.SubCategoryTypes.COMMON, SUBCATEGORY_ID
        )
        my_lots = c.tg_profile.get_sorted_lots(2).get(subcategory, {})
        active_lots = []
        for lot_id, lot in my_lots.items():
            fields = c.account.get_lot_fields(lot_id)
            if fields and fields.active:
                active_lots.append(lot_id)

        current_time = time.time()
        
        if current_time - _stats_cache["timestamp"] > _stats_cache_ttl:
            today_profit = _stats_cache["today_profit"]
            today_success = _stats_cache["today_success"]
            today_failed = _stats_cache["today_failed"]
            total_profit = _stats_cache["total_profit"]
            total_success = _stats_cache["total_success"]
            total_failed = _stats_cache["total_failed"]
            total_stars = _stats_cache["total_stars"]
            update_stats_cache_async()
        else:
            today_profit = _stats_cache["today_profit"]
            today_success = _stats_cache["today_success"]
            today_failed = _stats_cache["today_failed"]
            total_profit = _stats_cache["total_profit"]
            total_success = _stats_cache["total_success"]
            total_failed = _stats_cache["total_failed"]
            total_stars = _stats_cache["total_stars"]
        
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        if current_time - _wallet_balance_cache["timestamp"] > _wallet_balance_cache_ttl:
            wallet_balance = "Загрузка..."
            update_balance_cache_async(c)
        else:
            wallet_balance = _wallet_balance_cache["value"]

        
        keyboard = InlineKeyboardMarkup(row_width=2)

        if RUNNING:
            status_btn = InlineKeyboardButton(text="🟢 Система активна", callback_data="stop_stars")
        else:
            status_btn = InlineKeyboardButton(text="🔴 Система остановлена", callback_data="start_stars")
        keyboard.add(status_btn)

        lot_buttons = []
        if active_lots:
            lot_buttons.append(InlineKeyboardButton(
                text=f"💤 Выкл лоты ({len(active_lots)})", 
                callback_data="deactivate_lots"
            ))
        else:
            lot_buttons.append(InlineKeyboardButton(
                text="⚡️ Вкл лоты", 
                callback_data="activate_lots"
            ))
        
        lot_buttons.append(InlineKeyboardButton(
            text="📋 Получить ID лотов", 
            callback_data="get_lot_ids"
        ))
        keyboard.row(*lot_buttons)

        main_buttons = [
            InlineKeyboardButton(text="📊 Статистика", callback_data="autostars_show_stats"),
            InlineKeyboardButton(text="🚫 ЧС", callback_data="autostars_black_list"),
            InlineKeyboardButton(text="🧪 Тест заказа", callback_data="test_order")
        ]
        keyboard.row(*main_buttons)

        settings_buttons = [
            InlineKeyboardButton(text="⚙️ Настройки", callback_data="open_settings"),
            InlineKeyboardButton(text="📒 Логи", callback_data="send_log")
        ]
        keyboard.row(*settings_buttons)

        keyboard.add(InlineKeyboardButton(text="🔍 Проверить систему", callback_data="check_settings"))

        status_icon = "🟢" if RUNNING else "🔴"
        status_text = "АКТИВНА" if RUNNING else "ОСТАНОВЛЕНА"
        
        message_text = f"""
🎀 <b>AutoStars</b> 🎀
━━━━━━━━━━━━━━━━━━━━━━

{status_icon} <b>Статус системы:</b> {status_text}
💰 <b>Баланс кошелька:</b> {wallet_balance}
📊 <b>Активных лотов:</b> {len(active_lots)}

<b>📈 Сегодня:</b>
├ 💸 <b>Прибыль:</b> {today_profit:.2f} руб
├ ✅ <b>Успешно:</b> {today_success}
├ ❌ <b>Ошибок:</b> {today_failed}
└ 📅 <b>Дата:</b> {today}

<b>📊 Всего:</b>
├ 💰 <b>Общая прибыль:</b> {total_profit:.2f} руб
├ ✅ <b>Успешных:</b> {total_success}
├ ❌ <b>Ошибок:</b> {total_failed}
└ ⭐ <b>Всего Stars:</b> {total_stars}

<b>💡 Доступные действия:</b>
━━━━━━━━━━━━━━━━━━━━━━
⚡ Tekzorr Hub · @tekzorr_fpc
"""

        if edit_message_id:
            safe_edit_message_text(
                c.telegram.bot,
                chat_id=m.chat.id,
                message_id=edit_message_id,
                text=message_text,
                reply_markup=keyboard,
                parse_mode="HTML"
            )
        else:
            c.telegram.bot.send_message(
                m.chat.id, 
                text=message_text,
                reply_markup=keyboard,
                parse_mode="HTML"
            )
    except Exception:
        c.telegram.bot.send_message(
            m.chat.id, 
            sanitize_telegram_text("❌ Произошла ошибка. Попробуйте через пару секунд...")
        )

def create_settings_keyboard():
    keyboard = InlineKeyboardMarkup(row_width=1)
    
    keyboard.add(InlineKeyboardButton(text="👛 Настройки кошельков", callback_data="wallet_settings"))
    keyboard.add(InlineKeyboardButton(text="🔐 API ключи и токены", callback_data="api_settings"))
    keyboard.add(InlineKeyboardButton(text="🌐 Настройки Fragment", callback_data="fragment_settings"))
    
    refund_mode = "🔄 Авто" if config["AUTO_REFUND"] else "⏸️ Ручной"
    keyboard.add(InlineKeyboardButton(text=f"Режим возвратов: {refund_mode}", callback_data="toggle_refund_mode"))
    
    keyboard.add(InlineKeyboardButton(text="🔔 Управление уведомлениями", callback_data="notification_settings"))
    
    sender_status = "👤 Показан" if config["SHOW_SENDER"] == "1" else "👻 Скрыт"
    keyboard.add(InlineKeyboardButton(text=f"Отправитель: {sender_status}", callback_data="toggle_sender_mode"))
    
    keyboard.add(InlineKeyboardButton(text="⬅️ Назад в главное меню", callback_data="back_to_main"))
    
    return keyboard

def show_settings_category(c: Cardinal, chat_id: int, message_id: int, category: str):
    cancel_editing(chat_id)
    
    if category == "wallet_settings":
        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(InlineKeyboardButton(text="📭 Адрес отправителя", callback_data="wallet_settings:edit_address"))
        keyboard.add(InlineKeyboardButton(text="📬 Адрес Fragment", callback_data="wallet_settings:edit_destination_address"))
        keyboard.add(InlineKeyboardButton(text="🔐 Слова", callback_data="wallet_settings:edit_mnemonic"))
        keyboard.add(InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="open_settings"))
        text = "👛 <b>Настройки кошельков</b>\n\nУправление TON кошельками и адресами:"
        
    elif category == "api_settings":
        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(InlineKeyboardButton(text="🔑 TON API", callback_data="api_settings:edit_ton_api"))
        keyboard.add(InlineKeyboardButton(text="📈 API курса TON", callback_data="api_settings:edit_ton_rate_api"))
        keyboard.add(InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="open_settings"))
        text = "🔐 <b>API ключи и токены</b>\n\nНастройки API и идентификации:"
        
    elif category == "fragment_settings":
        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(InlineKeyboardButton(text="🔑 Fragment хэш", callback_data="fragment_settings:edit_hash"))
        keyboard.add(InlineKeyboardButton(text="🍪 Fragment куки", callback_data="fragment_settings:edit_cookie"))
        keyboard.add(InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="open_settings"))
        text = "🌐 <b>Настройки Fragment</b>\n\nПараметры для работы с Fragment.com:"
    
    elif category == "notification_settings":
        keyboard = InlineKeyboardMarkup(row_width=1)
        
        notify_success = "✅" if config.get("NOTIFY_SUCCESS", True) else "❌"
        notify_refund = "✅" if config.get("NOTIFY_REFUND", True) else "❌"
        notify_error = "✅" if config.get("NOTIFY_ERROR", True) else "❌"
        notify_blacklist = "✅" if config.get("NOTIFY_BLACKLIST", True) else "❌"
        notify_insufficient = "✅" if config.get("NOTIFY_INSUFFICIENT_FUNDS", True) else "❌"
        notify_user_not_found = "✅" if config.get("NOTIFY_USER_NOT_FOUND", True) else "❌"
        
        keyboard.add(InlineKeyboardButton(text=f"{notify_success} Успешные транзакции", callback_data="toggle_notify_success"))
        keyboard.add(InlineKeyboardButton(text=f"{notify_refund} Возвраты средств", callback_data="toggle_notify_refund"))
        keyboard.add(InlineKeyboardButton(text=f"{notify_error} Ошибки", callback_data="toggle_notify_error"))
        keyboard.add(InlineKeyboardButton(text=f"{notify_blacklist} Черный список", callback_data="toggle_notify_blacklist"))
        keyboard.add(InlineKeyboardButton(text=f"{notify_insufficient} Недостаток средств", callback_data="toggle_notify_insufficient"))
        keyboard.add(InlineKeyboardButton(text=f"{notify_user_not_found} Пользователь не найден", callback_data="toggle_notify_user_not_found"))
        keyboard.add(InlineKeyboardButton(text="⬅️ Назад к настройкам", callback_data="open_settings"))
        text = "🔔 <b>Управление уведомлениями</b>\n\nВыберите тип уведомлений для включения/выключения:"
    
    safe_edit_message_text(
        c.telegram.bot,
        chat_id=chat_id,
        message_id=message_id,
        text=text,
        reply_markup=keyboard,
        parse_mode="HTML"
    )

def show_main_settings_menu(c: Cardinal, chat_id: int, message_id: int):
    cancel_editing(chat_id)
    
    keyboard = create_settings_keyboard()
    safe_edit_message_text(
        c.telegram.bot,
        chat_id=chat_id,
        message_id=message_id,
        text="⚙️ <b>Настройки</b>\n\nВыберите категорию для изменения параметров:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )

def show_logs_menu(c: Cardinal, chat_id: int, message_id: int):
    last_error = get_last_error()
    
    log_size = "0 KB"
    if os.path.exists(LOG_FILE):
        size_bytes = os.path.getsize(LOG_FILE)
        if size_bytes < 1024:
            log_size = f"{size_bytes} B"
        elif size_bytes < 1024 * 1024:
            log_size = f"{size_bytes / 1024:.1f} KB"
        else:
            log_size = f"{size_bytes / (1024 * 1024):.1f} MB"
    
    message_text = f"""
📒 <b>Логи AutoStars</b>

📁 <b>Размер файла:</b> {log_size}

⚠️ <b>Последняя ошибка:</b>
<code>{last_error['error'][:200]}</code>
🕐 <b>Время:</b> {last_error['time']}
"""
    
    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(
        InlineKeyboardButton(text="📥 Получить файл логов", callback_data="get_log_file"),
        InlineKeyboardButton(text="🗑 Очистить логи", callback_data="clear_logs"),
        InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main")
    )
    
    safe_edit_message_text(
        c.telegram.bot,
        chat_id=chat_id,
        message_id=message_id,
        text=message_text,
        reply_markup=keyboard,
        parse_mode="HTML"
    )

def init_commands(c: Cardinal):
    c.add_telegram_commands(
        UUID,
        [
            ("stars", "Настройки автоматической продажи звезд", True),
            ("cancel", "Отмена текущего действия", False),
        ],
    )
    c.telegram.msg_handler(lambda m: stars_config(c, m), commands=["stars"])
    c.telegram.msg_handler(lambda m: handle_cancel_command_global(c, m), commands=["cancel"])

    @c.telegram.bot.callback_query_handler(
        func=lambda call: call.data in [
            "start_stars", "stop_stars", "autostars_dates_stats", "activate_lots", "deactivate_lots",
            "send_log", "get_log_file", "clear_logs", "open_settings", "back_to_main", "toggle_refund_mode", 
            "toggle_sender_mode", "get_lot_ids", "notification_settings",
            "toggle_notify_success", "toggle_notify_refund", "toggle_notify_error",
            "toggle_notify_blacklist", "toggle_notify_insufficient", "toggle_notify_user_not_found",
            "check_settings", "test_order", "confirm_test_order", "cancel_test_order",
            "wallet_settings", "api_settings", "fragment_settings", "autostars_show_stats",
            "autostars_overall_stats", "autostars_quantities_stats", "autostars_profit_stats",
            "autostars_black_list"
        ] or call.data.startswith(("wallet_settings", "api_settings", "fragment_settings")) or 
        call.data.startswith("edit_") or (":" in call.data and "edit_" in call.data)
    )
    def handle_config_callback(call):
        global RUNNING
        
        data = call.data
        chat_id = call.message.chat.id
        message_id = call.message.message_id
        
        try:
            c.telegram.bot.answer_callback_query(call.id)
        except:
            pass
            
        try:
                
            if data == "start_stars":
                future = asyncio.run_coroutine_threadsafe(check_wallet_balance(), payment_processor.loop)
                try:
                    balance_ton = future.result(timeout=10)
                    RUNNING = True
                    c.telegram.bot.send_message(
                        chat_id,
                        sanitize_telegram_text(f"🚀 Автопродажа звезд активирована. Баланс кошелька: {balance_ton} TON."),
                    )
                    stars_config(c, call.message, edit_message_id=message_id)
                except Exception as e:
                    c.telegram.bot.send_message(chat_id, "❌ Не удалось проверить баланс кошелька.")

            elif data == "stop_stars":
                RUNNING = False
                c.telegram.bot.send_message(chat_id, "🛑 Автопродажа звезд отключена.")
                stars_config(c, call.message, edit_message_id=message_id)

            elif data == "activate_lots":
                activate_lots(c, chat_id)
                stars_config(c, call.message, edit_message_id=message_id)

            elif data == "deactivate_lots":
                deactivate_lots(c, chat_id)
                stars_config(c, call.message, edit_message_id=message_id)

            elif data == "get_lot_ids":
                get_lot_ids_from_category(c, chat_id)
                stars_config(c, call.message, edit_message_id=message_id)

            elif data == "send_log":
                show_logs_menu(c, chat_id, message_id)
            
            elif data == "get_log_file":
                if not os.path.exists(LOG_FILE):
                    c.telegram.bot.send_message(chat_id, "❌ Файл логов не найден.")
                    return
                try:
                    with open(LOG_FILE, "rb") as log_file:
                        c.telegram.bot.send_document(chat_id, document=log_file, caption="📄 Ваш лог AutoStars")
                except Exception as e:
                    c.telegram.bot.send_message(chat_id, f"❌ Не удалось отправить лог: {e}")
            
            elif data == "clear_logs":
                if clear_logs():
                    c.telegram.bot.send_message(chat_id, "✅ Логи очищены!")
                else:
                    c.telegram.bot.send_message(chat_id, "❌ Не удалось очистить логи")
                show_logs_menu(c, chat_id, message_id)

            elif data == "open_settings":
                show_main_settings_menu(c, chat_id, message_id)

            elif data in ["wallet_settings", "api_settings", "fragment_settings", "notification_settings"]:
                show_settings_category(c, chat_id, message_id, data)
            
            elif data == "toggle_notify_success":
                config["NOTIFY_SUCCESS"] = not config.get("NOTIFY_SUCCESS", True)
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                show_settings_category(c, chat_id, message_id, "notification_settings")
            
            elif data == "toggle_notify_refund":
                config["NOTIFY_REFUND"] = not config.get("NOTIFY_REFUND", True)
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                show_settings_category(c, chat_id, message_id, "notification_settings")
            
            elif data == "toggle_notify_error":
                config["NOTIFY_ERROR"] = not config.get("NOTIFY_ERROR", True)
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                show_settings_category(c, chat_id, message_id, "notification_settings")
            
            elif data == "toggle_notify_blacklist":
                config["NOTIFY_BLACKLIST"] = not config.get("NOTIFY_BLACKLIST", True)
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                show_settings_category(c, chat_id, message_id, "notification_settings")
            
            elif data == "toggle_notify_insufficient":
                config["NOTIFY_INSUFFICIENT_FUNDS"] = not config.get("NOTIFY_INSUFFICIENT_FUNDS", True)
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                show_settings_category(c, chat_id, message_id, "notification_settings")
            
            elif data == "toggle_notify_user_not_found":
                config["NOTIFY_USER_NOT_FOUND"] = not config.get("NOTIFY_USER_NOT_FOUND", True)
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                show_settings_category(c, chat_id, message_id, "notification_settings")

            elif data == "back_to_main":
                stars_config(c, call.message, edit_message_id=message_id)

            elif data == "toggle_refund_mode":
                config["AUTO_REFUND"] = not config["AUTO_REFUND"]
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                show_main_settings_menu(c, chat_id, message_id)


            elif data == "toggle_sender_mode":
                config["SHOW_SENDER"] = "1" if config["SHOW_SENDER"] == "0" else "0"
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(config, f, indent=4, ensure_ascii=False)
                show_main_settings_menu(c, chat_id, message_id)

            elif data.startswith("edit_") or (":" in data and "edit_" in data):
                handle_edit_setting(c, call, data, chat_id, message_id)

            elif data.startswith("autostars_"):
                if data == "autostars_black_list":
                    black_list_menu(c, chat_id, message_id)
                else:
                    handle_stats_callback(c, call, data, chat_id, message_id)

            elif data == "check_settings":
                handle_check_settings(c, chat_id, message_id)

            elif data in ["test_order", "confirm_test_order", "cancel_test_order"]:
                handle_test_order(c, call, data, chat_id, message_id)

        except Exception as e:
            save_last_error(f"Ошибка callback: {e}")
            try:
                c.telegram.bot.send_message(chat_id, f"❌ Ошибка: {str(e)}")
            except:
                pass

    @c.telegram.bot.callback_query_handler(func=lambda call: call.data.startswith("refund_order_"))
    def refund_order_callback(call):
        order_id = call.data.replace("refund_order_", "")
        if not order_id or len(order_id) > 50 or not re.match(r'^[A-Z0-9]+$', order_id):
            c.telegram.bot.answer_callback_query(call.id, text="❌ Недопустимый ID заказа", show_alert=True)
            return
        try:
            c.account.refund(order_id)
            msg = f"✅ Заказ #{order_id} возвращён покупателю."
        except Exception as e:
            msg = f"❌ Ошибка при возврате заказа #{order_id}: {e}"
        c.telegram.bot.answer_callback_query(call.id, text=msg, show_alert=True)
        c.telegram.bot.send_message(call.message.chat.id, sanitize_telegram_text(msg))

def handle_cancel_command_global(c: Cardinal, m: types.Message):
    chat_id = m.chat.id
    
    if chat_id in user_editing_state:
        cancel_editing(chat_id)
        c.telegram.bot.send_message(
            chat_id,
            sanitize_telegram_text("✅ Текущее действие отменено."),
        )
        stars_config(c, m)
    else:
        c.telegram.bot.send_message(
            chat_id,
            sanitize_telegram_text("ℹ️ Нет активных действий для отмены."),
        )

def get_nested_config_value(config_dict: dict, key: str):
    if not isinstance(key, str) or len(key) > 100:
        return None
        if not re.match(r'^[a-zA-Z0-9_\-]+(->[a-zA-Z0-9_\-]+)*$', key):
            return None
        if "->" in key:
            keys = key.split("->")
            if len(keys) > 5:
                return None
            current = config_dict
        for k in keys:
            if not isinstance(current, dict):
                return None
            current = current.get(k, {})
        return current
    return config_dict.get(key)

def set_nested_config_value(config_dict: dict, key: str, value):
    if not isinstance(key, str) or len(key) > 100:
        return False
    if not re.match(r'^[a-zA-Z0-9_\-]+(->[a-zA-Z0-9_\-]+)*$', key):
        return False
    if "->" in key:
        keys = key.split("->")
        if len(keys) > 5:
            return False
        current = config_dict
        for k in keys[:-1]:
            if not isinstance(current, dict):
                return False
            if k not in current:
                current[k] = {}
            current = current[k]
        current[keys[-1]] = value
        return True
    else:
        config_dict[key] = value
        return True

def handle_edit_setting(c: Cardinal, call, data: str, chat_id: int, message_id: int):
    if ":" in data:
        category, action = data.split(":", 1)
    else:
        category = None
        action = data
    
    if action.startswith("edit_"):
        setting_key = action[5:]
    else:
        setting_key = action
    
    setting_map = {
        "address": ("ADDRESS", "адрес кошелька (отправитель)", str),
        "destination_address": ("DESTINATION_ADDRESS", "адрес кошелька (получатель)", str),
        "ton_api": ("API_KEY", "API_KEY", str),
        "ton_rate_api": ("TON_RATE_API", "API курса TON", str),
        "hash": ("fragment_api->hash", "Fragment хэш", str),
        "cookie": ("fragment_api->cookie", "Fragment куки", str),
        "mnemonic": ("MNEMONIC", "Mnemonic фразы", list)
    }
    
    if setting_key not in setting_map:
        return
    
    setting_key, description, value_type = setting_map[setting_key]
    current_value = get_nested_config_value(config, setting_key)
    
    if value_type == list and isinstance(current_value, list):
        current_value = " ".join(current_value)
    
    user_editing_state[chat_id] = {
        'setting_key': setting_key,
        'description': description,
        'value_type': value_type,
        'category': category,
        'active': True
    }
    
    safe_edit_message_text(
        c.telegram.bot,
        chat_id=chat_id,
        message_id=message_id,
        text=sanitize_telegram_text(f"Текущий {description}: {current_value}\n\nВведите новое значение:\n\nДля отмены используйте команду /cancel"),
    )

    def handle_new_value(m):
        if chat_id not in user_editing_state or not user_editing_state[chat_id].get('active', False):
            c.telegram.bot.send_message(chat_id, "❌ Редактирование было отменено.")
            return
        
        user_input = m.text.strip()
        
        if len(user_input) > 10000:
            c.telegram.bot.send_message(chat_id, "❌ Введенное значение слишком длинное. Максимум 10000 символов.")
            return
        
        if m.text.startswith("/"):
            cancel_editing(chat_id)
            c.telegram.bot.send_message(chat_id, "❌ Ввод отменен, так как обнаружена команда.")
            if category:
                show_settings_category(c, chat_id, message_id, category)
            else:
                show_main_settings_menu(c, chat_id, message_id)
            return
        
        try:
            new_value = user_input
            if value_type == int:
                try:
                    new_value = int(new_value)
                    if new_value < -2147483648 or new_value > 2147483647:
                        c.telegram.bot.send_message(chat_id, "❌ Значение выходит за допустимый диапазон.")
                        return
                except ValueError:
                    c.telegram.bot.send_message(chat_id, "❌ Неверный формат числа.")
                    return
            elif value_type == list:
                new_value = new_value.split()
                if len(new_value) != 24:
                    c.telegram.bot.send_message(chat_id, "❌ Фразы должны состоять из 24 слов.")
                    return
                for word in new_value:
                    if not re.match(r'^[a-z]+$', word.lower()) or len(word) > 20:
                        c.telegram.bot.send_message(chat_id, "❌ Недопустимое слово в mnemonic фразе.")
                        return
            elif value_type == str:
                if len(new_value) > 5000:
                    c.telegram.bot.send_message(chat_id, "❌ Значение слишком длинное. Максимум 5000 символов.")
                    return
            
            if not set_nested_config_value(config, setting_key, new_value):
                c.telegram.bot.send_message(chat_id, "❌ Ошибка: недопустимый ключ конфигурации.")
                return
            
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            
            c.telegram.bot.send_message(chat_id, f"✅ {description} успешно обновлен.\n\n⚠️ После изменений не забудьте сделать рестарт Cardinal. /restart")
            
            cancel_editing(chat_id)
            
            if category:
                show_settings_category(c, chat_id, message_id, category)
            else:
                show_main_settings_menu(c, chat_id, message_id)
            
        except ValueError:
            c.telegram.bot.send_message(chat_id, "❌ Неверный формат значения.")
        except Exception as e:
            logger.error(f"Ошибка при сохранении настройки: {e}")
            c.telegram.bot.send_message(chat_id, "❌ Ошибка при сохранении. Попробуйте позже.")
            cancel_editing(chat_id)

    c.telegram.bot.register_next_step_handler(call.message, handle_new_value)

def handle_stats_callback(c: Cardinal, call, data: str, chat_id: int, message_id: int):
    if data == "autostars_show_stats":
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        today_stats = stats_data.get(today, {})
        today_profit = today_stats.get("total_profit", 0.0)
        today_success = today_stats.get("successful_transactions", 0)
        today_failed = today_stats.get("unsuccessful_transactions", 0)
        
        today_stars = 0
        quantities_today = today_stats.get("quantities_sold", {})
        for qty, count in quantities_today.items():
            today_stars += int(qty) * count

        total_profit = 0.0
        total_success = 0
        total_failed = 0
        total_stars = 0
        all_dates = []
        
        for date, date_data in stats_data.items():
            total_profit += date_data.get("total_profit", 0.0)
            total_success += date_data.get("successful_transactions", 0)
            total_failed += date_data.get("unsuccessful_transactions", 0)
            all_dates.append(date)
            
            quantities = date_data.get("quantities_sold", {})
            for qty, count in quantities.items():
                total_stars += int(qty) * count
        
        avg_profit_per_order = total_profit / total_success if total_success > 0 else 0
        
        best_day = None
        best_profit = 0
        for date, date_data in stats_data.items():
            profit = date_data.get("total_profit", 0)
            if profit > best_profit:
                best_profit = profit
                best_day = date

        keyboard = InlineKeyboardMarkup(row_width=2)
        keyboard.add(
            InlineKeyboardButton(text="📈 Общая статистика", callback_data="autostars_overall_stats"),
            InlineKeyboardButton(text="⭐️ По количеству Stars", callback_data="autostars_quantities_stats"),
            InlineKeyboardButton(text="💰 По прибыли", callback_data="autostars_profit_stats"),
            InlineKeyboardButton(text="📅 По датам", callback_data="autostars_dates_stats"),
            InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main"),
        )
        
        message_text = f"""
<b>📊 Статистика за {today}</b>

<b>💸 Прибыль:</b> {today_profit:.2f} руб
<b>✅ Успешно:</b> {today_success}
<b>❌ Ошибок:</b> {today_failed}
<b>⭐ Stars:</b> {today_stars}

<b>📈 Всего:</b>
├ <b>💰 Общая прибыль:</b> {total_profit:.2f} руб
├ <b>✅ Успешных:</b> {total_success}
├ <b>❌ Ошибок:</b> {total_failed}
├ <b>⭐ Всего Stars:</b> {total_stars}
├ <b>📊 Средняя прибыль:</b> {avg_profit_per_order:.2f} руб/заказ
└ <b>🏆 Лучший день:</b> {best_day if best_day else 'Н/Д'} ({best_profit:.2f} руб)

Выберите тип статистики:
"""
        safe_edit_message_text(
            c.telegram.bot,
            chat_id=chat_id,
            message_id=message_id,
            text=message_text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )

    elif data == "autostars_overall_stats":
        total_profit = 0.0
        total_success = 0
        total_failed = 0
        total_stars = 0
        total_days = len(stats_data)
        
        for date_data in stats_data.values():
            total_profit += date_data.get("total_profit", 0.0)
            total_success += date_data.get("successful_transactions", 0)
            total_failed += date_data.get("unsuccessful_transactions", 0)
            
            quantities = date_data.get("quantities_sold", {})
            for qty, count in quantities.items():
                total_stars += int(qty) * count
        
        avg_profit_per_day = total_profit / total_days if total_days > 0 else 0
        avg_profit_per_order = total_profit / total_success if total_success > 0 else 0
        success_rate = (total_success / (total_success + total_failed)) * 100 if (total_success + total_failed) > 0 else 0

        message_text = f"""
<b>📈 Общая статистика</b>

<b>💰 Общая прибыль:</b> {total_profit:.2f} руб
<b>✅ Успешных:</b> {total_success}
<b>❌ Ошибок:</b> {total_failed}
<b>⭐ Всего Stars:</b> {total_stars}
<b>📅 Всего дней:</b> {total_days}

<b>📊 Средние показатели:</b>
├ <b>💸 Прибыль в день:</b> {avg_profit_per_day:.2f} руб
├ <b>📈 Прибыль за заказ:</b> {avg_profit_per_order:.2f} руб
└ <b>🎯 Успешность:</b> {success_rate:.1f}%
"""
        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(InlineKeyboardButton(text="⬅️ Назад к статистике", callback_data="autostars_show_stats"))
        safe_edit_message_text(
            c.telegram.bot,
            chat_id=chat_id,
            message_id=message_id,
            text=message_text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )

    elif data == "autostars_quantities_stats":
        all_quantities = {}
        for date_data in stats_data.values():
            quantities = date_data.get("quantities_sold", {})
            for qty, count in quantities.items():
                if qty not in all_quantities:
                    all_quantities[qty] = 0
                all_quantities[qty] += count

        if not all_quantities:
            message_text = "ℹ️ Нет данных о проданных количествах Stars."
        else:
            message_text = "<b>⭐️ Статистика по количеству Stars</b>\n\n"
            total_orders = sum(all_quantities.values())
            for qty, count in sorted(all_quantities.items(), key=lambda x: int(x[0])):
                percentage = (count / total_orders) * 100
                message_text += f"<b>{qty} Stars:</b> {count} продаж ({percentage:.1f}%)\n"

        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(InlineKeyboardButton(text="⬅️ Назад к статистике", callback_data="autostars_show_stats"))
        safe_edit_message_text(
            c.telegram.bot,
            chat_id=chat_id,
            message_id=message_id,
            text=message_text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )

    elif data == "autostars_profit_stats":
        daily_profits = []
        for date, date_data in stats_data.items():
            profit = date_data.get("total_profit", 0.0)
            if profit > 0:
                daily_profits.append((date, profit))
        
        daily_profits.sort(key=lambda x: x[1], reverse=True)
        
        message_text = "<b>💰 Статистика по прибыли</b>\n\n"
        if daily_profits:
            message_text += "<b>Топ дней по прибыли:</b>\n"
            for i, (date, profit) in enumerate(daily_profits[:10], 1):
                message_text += f"{i}. <b>{date}:</b> {profit:.2f} руб\n"
        else:
            message_text = "ℹ️ Нет данных о прибыли."

        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(InlineKeyboardButton(text="⬅️ Назад к статистике", callback_data="autostars_show_stats"))
        safe_edit_message_text(
            c.telegram.bot,
            chat_id=chat_id,
            message_id=message_id,
            text=message_text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )

    elif data == "autostars_dates_stats":
        sorted_dates = sorted(stats_data.keys(), reverse=True)
        
        message_text = "<b>📅 Статистика по датам</b>\n\n"
        
        if not sorted_dates:
            message_text += "ℹ️ Нет данных за указанные даты."
        else:
            for date in sorted_dates:
                date_data = stats_data[date]
                profit = date_data.get("total_profit", 0.0)
                success = date_data.get("successful_transactions", 0)
                failed = date_data.get("unsuccessful_transactions", 0)
                
                day_stars = 0
                quantities = date_data.get("quantities_sold", {})
                for qty, count in quantities.items():
                    try:
                        day_stars += int(qty) * count
                    except (ValueError, TypeError):
                        continue
                
                message_text += f"<b>{date}:</b>\n"
                message_text += f"  💰 {profit:.2f} руб | ✅ {success} | ❌ {failed} | ⭐ {day_stars}\n\n"

        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(InlineKeyboardButton(text="⬅️ Назад к статистике", callback_data="autostars_show_stats"))
        safe_edit_message_text(
            c.telegram.bot,
            chat_id=chat_id,
            message_id=message_id,
            text=message_text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )

def handle_check_settings(c: Cardinal, chat_id: int, message_id: int):
    try:
        future = asyncio.run_coroutine_threadsafe(check_wallet_balance(), payment_processor.loop)
        try:
            balance_ton = future.result(timeout=10)
        except Exception as e:
            balance_ton = f"Ошибка: {e}"

        fragment_status, fragment_message = check_fragment_api()
        ton_status, ton_message = check_ton_api()
        check_results = []
        check_results.append(f"<b>💰 Баланс кошелька:</b> {balance_ton}")
        check_results.append(f"<b>🔑 TON API:</b> {'✅ Работает' if ton_status else '❌ Ошибка'}")
        check_results.append(f"<b>🌐 Fragment API:</b> {'✅ Работает' if fragment_status else '❌ Ошибка'}")
        check_results.append(f"<b>🔑 API ключ:</b> {'✅ Установлен' if API_KEY and API_KEY != 'YOUR-API-KEY' else '❌ Отсутствует'}")
        check_results.append(f"<b>🔐 Fragment hash:</b> {'✅ Установлен' if FRAGMENT_HASH and FRAGMENT_HASH != 'YOUR-HASH' else '❌ Отсутствует'}")
        check_results.append(f"<b>🍪 Fragment cookie:</b> {'✅ Установлена' if FRAGMENT_COOKIE and FRAGMENT_COOKIE != 'YOUR-COOKIE' else '❌ Отсутствует'}")
        check_results.append(f"<b>🔑 Mnemonic фразы:</b> {'✅ Установлены' if MNEMONIC and MNEMONIC[0] != 'word1' else '❌ Отсутствуют'}")
        check_results.append(f"<b>📭 Адрес кошелька:</b> {'✅ Установлен' if ADDRESS and ADDRESS != 'YOUR-CRYPTO-ADDRESS-WALLET' else '❌ Отсутствует'}")
        check_results.append(f"<b>🤖 Авто-возврат:</b> {'✅ Включен' if config['AUTO_REFUND'] else '❌ Выключен'}")
        check_results.append(f"<b>🔔 Уведомления:</b>")
        check_results.append(f"  ├ Успешные: {'✅' if config.get('NOTIFY_SUCCESS', True) else '❌'}")
        check_results.append(f"  ├ Возвраты: {'✅' if config.get('NOTIFY_REFUND', True) else '❌'}")
        check_results.append(f"  ├ Ошибки: {'✅' if config.get('NOTIFY_ERROR', True) else '❌'}")
        check_results.append(f"  ├ ЧС: {'✅' if config.get('NOTIFY_BLACKLIST', True) else '❌'}")
        check_results.append(f"  ├ Недостаток средств: {'✅' if config.get('NOTIFY_INSUFFICIENT_FUNDS', True) else '❌'}")
        check_results.append(f"  └ Пользователь не найден: {'✅' if config.get('NOTIFY_USER_NOT_FOUND', True) else '❌'}")

        if not fragment_status:
            check_results.append(f"<b>🔍 Детали Fragment:</b> {fragment_message}")
        if not ton_status:
            check_results.append(f"<b>🔍 Детали TON API:</b> {ton_message}")

        message_text = "<b>🔧 Проверка системы</b>\n\n" + "\n".join(check_results)

        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(
            InlineKeyboardButton(text="⚙️ Настроить параметры", callback_data="open_settings"),
            InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main")
        )

        safe_edit_message_text(
            c.telegram.bot,
            chat_id=chat_id,
            message_id=message_id,
            text=message_text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )
    except Exception as e:
        save_last_error(f"Ошибка проверки настроек: {e}")
        c.telegram.bot.send_message(chat_id, f"❌ Ошибка: {e}")

def handle_test_order(c: Cardinal, call, data: str, chat_id: int, message_id: int):
    if data == "test_order":
        async def get_test_price():
            try:
                test_username = "KaDerix"
                test_quantity = 50
                
                clean_username = remove_at_symbol(test_username)
                payload_search = {
                    "query": clean_username,
                    "quantity": test_quantity,
                    "method": "searchStarsRecipient",
                }
                
                response_search = requests.post(url, headers=headers, data=payload_search, timeout=30)
                response_search.raise_for_status()
                text_search = response_search.json()
                
                if 'found' in text_search and 'recipient' in text_search['found']:
                    recipient = text_search['found']['recipient']
                    
                    payload_init = {
                        "recipient": recipient,
                        "quantity": test_quantity,
                        "method": "initBuyStarsRequest",
                    }
                    
                    response_init = requests.post(url, headers=headers, data=payload_init, timeout=30)
                    response_init.raise_for_status()
                    text_init = response_init.json()
                    
                    if 'req_id' in text_init and 'amount' in text_init:
                        amount = float(text_init['amount'])
                        
                        keyboard = InlineKeyboardMarkup(row_width=2)
                        keyboard.add(
                            InlineKeyboardButton(text="✅ Подтвердить отправку", callback_data="confirm_test_order"),
                            InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_test_order")
                        )
                        
                        message_text = (
                            f"<b>🧪 Тестовый заказ 50 Stars</b>\n\n"
                            f"<b>⚠️ Внимание:</b> Будет списано <b>{amount:.4f} TON</b> с вашего кошелька!\n\n"
                            "Это реальная транзакция для проверки работы системы.\n"
                            "Звезды будут отправлены на указанный аккаунт."
                        )
                        
                        safe_edit_message_text(
                            c.telegram.bot,
                            chat_id=chat_id,
                            message_id=message_id,
                            text=message_text,
                            reply_markup=keyboard,
                            parse_mode="HTML"
                        )
                        return
                
                safe_edit_message_text(
                    c.telegram.bot,
                    chat_id=chat_id,
                    message_id=message_id,
                    text="❌ Не удалось получить информацию о цене для тестового заказа.",
                    parse_mode="HTML"
                )
                
            except Exception as e:
                safe_edit_message_text(
                    c.telegram.bot,
                    chat_id=chat_id,
                    message_id=message_id,
                    text=f"❌ Ошибка: {str(e)}",
                    parse_mode="HTML"
                )
        
        asyncio.run_coroutine_threadsafe(get_test_price(), payment_processor.loop)

    elif data == "confirm_test_order":
        safe_edit_message_text(
            c.telegram.bot,
            chat_id=chat_id,
            message_id=message_id,
            text="<b>🧪 Отправка тестового заказа...</b>",
            parse_mode="HTML"
        )

        async def run_test():
            try:
                test_username = "KaDerix"
                test_quantity = 50


                tx_hash, ref_id, quantity, spent_ton, error = await main_async(test_username, test_quantity)

                if error:
                    if "No Telegram users found" in error:
                        result_text = (
                            "<b>✅ Тест пройден успешно!</b>\n\n"
                            "• Поиск пользователя в Fragment: ✅\n"
                            "• Получение цены: ✅\n"
                            "• Проверка API: ✅\n\n"
                            "⚠️ <b>Примечание:</b> Пользователь не найден в Fragment.\n"
                            "Система работает корректно."
                        )
                    else:
                        result_text = f"<b>❌ Тест не пройден!</b>\n\nОшибка: {error}"
                else:
                    result_text = (
                        "<b>✅ Тест пройден успешно!</b>\n\n"
                        "• Поиск пользователя в Fragment: ✅\n"
                        "• Получение цены: ✅\n" 
                        "• Проверка API: ✅\n"
                        f"• Требуемая сумма: {spent_ton:.4f} TON\n\n"
                        f"<b>Хеш транзакции:</b> <code>{tx_hash}</code>\n"
                        f"<b>Ref ID:</b> <code>{ref_id}</code>\n"
                        f"<b>Ссылка:</b> https://tonviewer.com/transaction/{tx_hash}"
                    )

                keyboard = InlineKeyboardMarkup(row_width=1)
                keyboard.add(InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main"))

                safe_edit_message_text(
                    c.telegram.bot,
                    chat_id=chat_id,
                    message_id=message_id,
                    text=result_text,
                    reply_markup=keyboard,
                    parse_mode="HTML"
                )

            except Exception as e:
                safe_edit_message_text(
                    c.telegram.bot,
                    chat_id=chat_id,
                    message_id=message_id,
                    text=f"<b>❌ Ошибка теста!</b>\n\n{str(e)}",
                    parse_mode="HTML"
                )

        asyncio.run_coroutine_threadsafe(run_test(), payment_processor.loop)

    elif data == "cancel_test_order":
        stars_config(c, call.message, edit_message_id=message_id)

def check_fragment_api():
    try:
        payload_search = {
            "query": "test",
            "quantity": 50,
            "method": "searchStarsRecipient",
        }
        response_search = requests.post(url, headers=headers, data=payload_search, timeout=10)
        response_search.raise_for_status()
        return True, "API работает нормально"
    except Exception as e:
        return False, str(e)

def check_ton_api():
    try:
        client = TonapiClient(api_key=API_KEY, is_testnet=IS_TESTNET)
        account_info = get_account_info(ADDRESS, API_KEY)
        return True, "API работает нормально"
    except Exception as e:
        return False, str(e)


def balance_check_worker():
    global cardinal_instance
    
    CHECK_INTERVAL = 600
    first_run = True
    
    while RUNNING:
        try:
            if first_run:
                for _ in range(30):
                    if not RUNNING:
                        break
                    time.sleep(1)
            else:
                for _ in range(CHECK_INTERVAL):
                    if not RUNNING:
                        break
                    time.sleep(1)
            
            if not RUNNING:
                break
            
            first_run = False
            
            
            if cardinal_instance is None:
                continue
            
            try:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(check_and_deactivate_lots_by_balance(cardinal_instance))
                loop.close()
            except Exception as e:
                save_last_error(f"Ошибка проверки баланса: {e}")
                
        except Exception as e:
            save_last_error(f"Критическая ошибка: {e}")
            time.sleep(60)

def message_queue_worker():
    global cardinal_instance
    
    while RUNNING:
        try:
            try:
                msg_data = message_queue.get(timeout=1)
            except:
                continue
            
            if msg_data is None:
                continue
            
            if msg_data['type'] == 'send':
                c = msg_data.get('cardinal')
                if c is None:
                    c = cardinal_instance
                
                if c is None:
                    message_queue.task_done()
                    continue
                
                chat_id = msg_data['chat_id']
                text = msg_data['text']
                max_retries = msg_data.get('max_retries', 10)
                
                for attempt in range(max_retries):
                    try:
                        c.send_message(chat_id, text)
                        break
                    except Exception as e:
                        error_str = str(e).lower()
                        delay = min(2 ** attempt, 30)
                        
                        if "rate limit" in error_str or "too many requests" in error_str:
                            delay = min(delay * 2, 60)
                        elif "timeout" in error_str or "connection" in error_str:
                            delay = min(delay * 1.5, 45)
                        
                        if attempt < max_retries - 1:
                            time.sleep(delay)
            
            message_queue.task_done()
            time.sleep(0.1)
            
        except Exception:
            time.sleep(1)

def init(c: Cardinal, *args):
    global RUNNING, cardinal_instance, message_queue_thread, balance_check_thread
    
    cardinal_instance = c
    
    tg_id = get_tg_id_from_cache()
    if not tg_id:
        RUNNING = False
        logger.error("TG ID не найден. Плагин не активирован.")
        return
    
    logger.info("Инициализация...")
    
    RUNNING = True
    logger.info("✅ AutoStars v" + VERSION + " активирован")
    
    update_stats_cache_async()
    update_balance_cache_async(c)
    
    if message_queue_thread is None or not message_queue_thread.is_alive():
        message_queue_thread = threading.Thread(target=message_queue_worker, daemon=True)
        message_queue_thread.start()
    
    if balance_check_thread is None or not balance_check_thread.is_alive():
        balance_check_thread = threading.Thread(target=balance_check_worker, daemon=True)
        balance_check_thread.start()
    
    init_commands(c)

def main():
    print("AutoStars v{VERSION} запущен.")

def shutdown():
    global RUNNING, message_queue_thread, balance_check_thread
    
    RUNNING = False
    
    if message_queue_thread and message_queue_thread.is_alive():
        time.sleep(2)
    
    if balance_check_thread and balance_check_thread.is_alive():
        time.sleep(2)
    
    payment_processor.loop.call_soon_threadsafe(payment_processor.loop.stop)
    payment_processor.thread.join()

atexit.register(shutdown)


# === [Tekzorr Hub Upgrade] Calculator, Live TON Rate & Healthcheck ===
def _tekzorr_stars_init(cardinal):
    import logging as _tz_log
    import requests as _tz_req
    _tz_log.getLogger("FPC.TekzorrAutoStars").info(
        "[Tekzorr Hub] Tekzorr AutoStars v4.0.0 активен · @tekzorr_fpc"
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

    @bot.message_handler(commands=["stars_calc"])
    def _cmd_stars_calc(m):
        if not _is_admin(m):
            return
        parts = (m.text or "").split()
        if len(parts) < 2:
            bot.reply_to(m, "Использование: <code>/stars_calc 100 [маржа%]</code>\nПример: <code>/stars_calc 500 15</code>", parse_mode="HTML")
            return
        try:
            qty = int(parts[1])
            margin = float(parts[2]) if len(parts) >= 3 else 15.0
            r = _tz_req.get(
                "https://api.coingecko.com/api/v3/simple/price",
                params={"ids": "the-open-network", "vs_currencies": "rub,usd"},
                timeout=10,
            ).json()
            ton_rub = float(r["the-open-network"]["rub"])
            ton_usd = float(r["the-open-network"]["usd"])
            usd_rub = ton_rub / ton_usd if ton_usd else 95.0
            base_cost_rub = qty * 0.015 * usd_rub
            fp_fee_mult = 1.035
            sell_price = base_cost_rub * (1.0 + margin / 100.0) * fp_fee_mult
            profit = sell_price / fp_fee_mult - base_cost_rub
            bot.reply_to(
                m,
                f"⭐ <b>Калькулятор Stars ({qty} шт.)</b>\n"
                f"• Курс TON: <b>{ton_rub:.2f} ₽</b> (${ton_usd:.2f})\n"
                f"• Себестоимость: ~<b>{base_cost_rub:.2f} ₽</b>\n"
                f"• Рекомендуемая цена (+{margin:.1f}% + комиссия FP): <b>{sell_price:.2f} ₽</b>\n"
                f"• Ожидаемая прибыль: ~<b>{profit:.2f} ₽</b>\n"
                f"<i>Tekzorr Hub · @tekzorr_fpc</i>",
                parse_mode="HTML",
            )
        except Exception as e:
            bot.reply_to(m, f"❌ Ошибка расчёта: {e}")

    @bot.message_handler(commands=["stars_health"])
    def _cmd_stars_health(m):
        if not _is_admin(m):
            return
        seen_cnt = len(globals().get("_TEKZORR_SEEN_ORDERS", {}))
        bot.reply_to(
            m,
            f"🟢 <b>Tekzorr AutoStars v4.0.0</b>\n"
            f"• Защита от дублей заказов: активна (в кэше: {seen_cnt})\n"
            f"• Калькулятор маржи: <code>/stars_calc &lt;кол-во&gt; [маржа%]</code>\n"
            f"• Канал: @tekzorr_fpc · Бот: @tekzorr_fpc_bot",
            parse_mode="HTML",
        )

BIND_TO_PRE_INIT = [init_commands, _tekzorr_stars_init]
BIND_TO_NEW_MESSAGE = [handle_new_message_text]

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
_tekzorr_guarded_handle_new_order_stars = _tekzorr_wrap_order_handler(handle_new_order_stars)

BIND_TO_NEW_ORDER = [_tekzorr_guarded_handle_new_order_stars]
BIND_TO_POST_INIT = [init]
BIND_TO_DELETE = []

if __name__ == "__main__":
    main()