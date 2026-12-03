import telebot
from telebot import types
import json
import os
import random
import re
import requests
import time
import string
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

# ============== НАСТРОЙКИ ==============
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8533450974"))

# Папка для данных. На Render с Persistent Disk укажи DATA_DIR=/data
DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)

DB_FILE = os.path.join(DATA_DIR, "users.json")
PROMO_FILE = os.path.join(DATA_DIR, "promocodes.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")

MODEL = "openai/gpt-oss-20b"
PRICE_STARS = 10

DEFAULT_PROMPT = """
Придумай один крутой, короткий и стильный ник для геймера.

Требования:
- От 6 до 10 символов.
- Только английские буквы.
- Без цифр.
- Без пробелов.
- Без специальных символов.
- Ник должен быть оригинальным и запоминающимся.
- Выведи только один ник, без объяснений.
"""

bot = telebot.TeleBot(BOT_TOKEN or "0:placeholder", threaded=True)
lock = threading.RLock()

# ============== БАЗА ДАННЫХ ==============

def read_json(path, default):
    with lock:
        if not os.path.exists(path):
            return default
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default


def write_json(path, data):
    with lock:
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        os.replace(temp, path)


def fill_defaults(u):
    u.setdefault("free_used", False)
    u.setdefault("stars", 0)
    u.setdefault("requests", 0)
    u.setdefault("used_promos", [])


def load_db():
    db = read_json(DB_FILE, {})
    for u in db.values():
        fill_defaults(u)
    return db


def save_db(db):
    write_json(DB_FILE, db)


def get_settings():
    s = read_json(SETTINGS_FILE, {})
    s.setdefault("prompt", DEFAULT_PROMPT)
    return s


def get_promos():
    return read_json(PROMO_FILE, {})


def ensure_user(user_id):
    uid = str(user_id)
    with lock:
        db = load_db()
        if uid not in db:
            db[uid] = {}
            fill_defaults(db[uid])
            save_db(db)
        return db


def is_admin(user_id):
    return int(user_id) == ADMIN_ID


# ============== ГЕНЕРАТОР НИКОВ ==============

def random_nick():
    letters = string.ascii_lowercase
    vowels = "aeiou"
    cons = "".join(c for c in letters if c not in vowels)
    n = "".join(
        random.choice(cons if i % 2 == 0 else vowels) for i in range(random.randint(6, 9))
    )
    return n.capitalize()


def generate_nick():
    prompt = get_settings()["prompt"]

    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": MODEL,
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": "Generate one nickname."},
                ],
                "temperature": 0.9,
                # gpt-oss — reasoning-модель: при малом лимите токенов
                # всё уходит в "размышления", и ответ приходит пустым
                "max_completion_tokens": 512,
                "reasoning_effort": "low",
                "include_reasoning": False,
            },
            timeout=25,
        )
        response.raise_for_status()

        content = response.json()["choices"][0]["message"].get("content") or ""
        words = content.strip().split()
        if words:
            nick = re.sub(r"[^a-zA-Z]", "", words[0])
            if 6 <= len(nick) <= 10:
                return nick
    except Exception as e:
        print("Groq error:", e)

    return random_nick()


# ============== КЛАВИАТУРЫ ==============

def main_keyboard():
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("🎲 Сгенерировать ник", callback_data="gen_nick"))
    m.add(types.InlineKeyboardButton(f"💳 Купить запрос ({PRICE_STARS}⭐)", callback_data="buy_stars"))
    m.add(types.InlineKeyboardButton("🎁 Ввести промокод", callback_data="enter_promo"))
    m.add(types.InlineKeyboardButton("👤 Мой профиль", callback_data="profile"))
    m.add(types.InlineKeyboardButton("🆘 Поддержка", callback_data="support"))
    return m


def admin_keyboard():
    m = types.InlineKeyboardMarkup()
    buttons = [
        ("➕ Выдать запросы", "admin_requests"),
        ("⭐ Выдать демо-звёзды", "admin_stars"),
        ("🎟 Создать промокод", "admin_create_promo"),
        ("📝 Системный промпт", "admin_prompt"),
        ("📊 Статистика", "admin_stats"),
        ("🔎 Поиск пользователя", "admin_search"),
        ("📢 Рассылка", "admin_broadcast"),
        ("🔄 Сбросить бесплатный запрос", "admin_reset_free"),
    ]
    for text, cb in buttons:
        m.add(types.InlineKeyboardButton(text, callback_data=cb))
    m.add(types.InlineKeyboardButton("🔙 Главное меню", callback_data="back"))
    return m


# ============== СТАРТ ==============

@bot.message_handler(commands=["start"])
def cmd_start(message):
    db = ensure_user(message.from_user.id)
    uid = str(message.from_user.id)

    if is_admin(message.from_user.id):
        greeting = "👑 Добро пожаловать, администратор GOLD NICKS!"
    elif not db[uid]["free_used"]:
        greeting = "💎 Добро пожаловать в GOLD NICKS!\nУ тебя есть 1 бесплатная генерация."
    else:
        greeting = "💎 С возвращением в GOLD NICKS!"

    bot.send_message(message.chat.id, greeting, reply_markup=main_keyboard())


# ============== ПРОФИЛЬ ==============

def show_profile(chat_id, user_id):
    db = ensure_user(user_id)
    user = db[str(user_id)]
    free = "Доступен" if not user["free_used"] else "Использован"

    bot.send_message(
        chat_id,
        f"👤 <b>ТВОЙ ПРОФИЛЬ</b>\n\n"
        f"🆔 ID: <code>{user_id}</code>\n\n"
        f"⭐ Звёзды: <b>{user['stars']}</b>\n"
        f"🎲 Дополнительные запросы: <b>{user['requests']}</b>\n"
        f"🎁 Бесплатный запрос: <b>{free}</b>",
        parse_mode="HTML",
    )


# ============== ГЕНЕРАЦИЯ ==============

def send_nick(chat_id, nick):
    bot.send_message(
        chat_id,
        f"✨ <b>ТВОЙ НИК:</b>\n\n👤 <code>{nick}</code>\n\n<i>Проверь его доступность самостоятельно!</i>",
        parse_mode="HTML",
    )


def charge_user(user_id):
    """Списывает попытку. Возвращает способ списания или None."""
    uid = str(user_id)
    with lock:
        db = ensure_user(user_id)
        u = db[uid]

        if u["requests"] > 0:
            u["requests"] -= 1
            method = "requests"
        elif not u["free_used"]:
            u["free_used"] = True
            method = "free"
        elif u["stars"] >= PRICE_STARS:
            u["stars"] -= PRICE_STARS
            method = "stars"
        else:
            return None

        save_db(db)
        return method


def refund_user(user_id, method):
    uid = str(user_id)
    with lock:
        db = ensure_user(user_id)
        u = db[uid]
        if method == "requests":
            u["requests"] += 1
        elif method == "free":
            u["free_used"] = False
        elif method == "stars":
            u["stars"] += PRICE_STARS
        save_db(db)


def generate_for_user(chat_id, user_id):
    method = "admin"

    if not is_admin(user_id):
        method = charge_user(user_id)
        if method is None:
            bot.send_message(
                chat_id,
                "❌ Недостаточно запросов или звёзд!\nКупи запрос или введи промокод.",
                reply_markup=main_keyboard(),
            )
            return

    status = bot.send_message(chat_id, "⏳ Генерируем ник...")

    try:
        nick = generate_nick()
    except Exception as e:
        print("Generate error:", e)
        if method != "admin":
            refund_user(user_id, method)
        bot.send_message(chat_id, "❌ Ошибка генерации, запрос возвращён.")
        return

    try:
        bot.delete_message(chat_id, status.message_id)
    except Exception:
        pass

    send_nick(chat_id, nick)


# ============== ПРОМОКОДЫ ==============

def activate_promo(message):
    if not message.text or message.text.startswith("/"):
        bot.send_message(message.chat.id, "Ввод промокода отменён.")
        return

    uid = str(message.from_user.id)
    code = message.text.strip().upper()

    with lock:
        db = ensure_user(uid)
        promos = get_promos()

        if code not in promos:
            bot.send_message(message.chat.id, "❌ Промокод не найден.")
            return

        promo = promos[code]

        if code in db[uid]["used_promos"]:
            bot.send_message(message.chat.id, "❌ Ты уже использовал этот промокод.")
            return

        if promo["activations"] >= promo["max_activations"]:
            bot.send_message(message.chat.id, "❌ Лимит активаций исчерпан.")
            return

        amount = int(promo["amount"])

        if promo["reward"] == "requests":
            db[uid]["requests"] += amount
            reward_text = f"{amount} генераций"
        elif promo["reward"] == "stars":
            db[uid]["stars"] += amount
            reward_text = f"{amount} ⭐"
        else:
            bot.send_message(message.chat.id, "❌ Ошибка промокода.")
            return

        db[uid]["used_promos"].append(code)
        promo["activations"] += 1

        save_db(db)
        write_json(PROMO_FILE, promos)

    bot.send_message(message.chat.id, f"🎉 Промокод активирован!\n\nПолучено: {reward_text}")


# ============== CALLBACKS ==============

@bot.callback_query_handler(func=lambda call: True)
def callback_inline(call):
    data = call.data
    chat_id = call.message.chat.id

    # убираем «часики» на кнопке
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    ensure_user(call.from_user.id)

    if data == "gen_nick":
        # в отдельном потоке, чтобы не блокировать обработку других кнопок
        threading.Thread(
            target=generate_for_user, args=(chat_id, call.from_user.id), daemon=True
        ).start()

    elif data == "buy_stars":
        bot.send_invoice(
            chat_id=chat_id,
            title="GOLD NICKS",
            description="1 генерация ника",
            invoice_payload="buy_1_nick",
            provider_token="",
            currency="XTR",
            prices=[types.LabeledPrice(label="1 генерация", amount=PRICE_STARS)],
        )

    elif data == "profile":
        show_profile(chat_id, call.from_user.id)

    elif data == "enter_promo":
        msg = bot.send_message(chat_id, "🎁 Отправь свой промокод (или /cancel):")
        bot.register_next_step_handler(msg, activate_promo)

    elif data == "support":
        msg = bot.send_message(chat_id, "🆘 Напиши сообщение для поддержки (или /cancel):")
        bot.register_next_step_handler(msg, process_support)

    elif data == "back":
        bot.send_message(chat_id, "Главное меню:", reply_markup=main_keyboard())

    elif data.startswith("admin"):
        if not is_admin(call.from_user.id):
            bot.answer_callback_query(call.id, "Нет доступа!", show_alert=True)
            return
        if data == "admin":
            bot.send_message(
                chat_id, "👑 <b>GOLD NICKS ADMIN</b>",
                parse_mode="HTML", reply_markup=admin_keyboard(),
            )
        else:
            admin_action(call)


# ============== АДМИН-ПАНЕЛЬ ==============

def admin_action(call):
    action = call.data
    chat_id = call.message.chat.id

    if action == "admin_requests":
        msg = bot.send_message(chat_id, "Отправь ID пользователя и количество запросов через пробел.\nПример: 123456789 10")
        bot.register_next_step_handler(msg, give_requests)

    elif action == "admin_stars":
        msg = bot.send_message(chat_id, "Отправь ID пользователя и количество демо-звёзд.\nПример: 123456789 50")
        bot.register_next_step_handler(msg, give_stars)

    elif action == "admin_create_promo":
        msg = bot.send_message(
            chat_id,
            "Введи данные промокода в формате:\n\nКОД ТИП КОЛИЧЕСТВО ЛИМИТ\n\nПример:\nGOLD2026 requests 5 100\n\nТипы: requests или stars",
        )
        bot.register_next_step_handler(msg, create_promo)

    elif action == "admin_prompt":
        prompt = get_settings()["prompt"]
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("✏️ Изменить промпт", callback_data="admin_edit_prompt"))
        markup.add(types.InlineKeyboardButton("♻️ Сбросить промпт", callback_data="admin_reset_prompt"))
        bot.send_message(chat_id, f"📝 ТЕКУЩИЙ ПРОМПТ:\n\n{prompt}", reply_markup=markup)

    elif action == "admin_edit_prompt":
        msg = bot.send_message(chat_id, "Отправь новый системный промпт:")
        bot.register_next_step_handler(msg, edit_prompt)

    elif action == "admin_reset_prompt":
        write_json(SETTINGS_FILE, {"prompt": DEFAULT_PROMPT})
        bot.send_message(chat_id, "✅ Промпт сброшен.")

    elif action == "admin_stats":
        db = load_db()
        total_stars = sum(u["stars"] for u in db.values())
        total_reqs = sum(u["requests"] for u in db.values())
        bot.send_message(
            chat_id,
            f"📊 <b>СТАТИСТИКА GOLD NICKS</b>\n\n"
            f"👥 Пользователей: {len(db)}\n"
            f"⭐ Всего звёзд: {total_stars}\n"
            f"🎲 Неиспользованных запросов: {total_reqs}",
            parse_mode="HTML",
        )

    elif action == "admin_search":
        msg = bot.send_message(chat_id, "Введи Telegram ID пользователя:")
        bot.register_next_step_handler(msg, search_user)

    elif action == "admin_broadcast":
        msg = bot.send_message(chat_id, "Отправь текст рассылки:")
        bot.register_next_step_handler(msg, broadcast)

    elif action == "admin_reset_free":
        msg = bot.send_message(chat_id, "Введи ID пользователя:")
        bot.register_next_step_handler(msg, reset_free)


def parse_id_amount(message):
    if not message.text:
        raise ValueError()
    uid, amount = message.text.split()
    if not uid.isdigit():
        raise ValueError()
    amount = int(amount)
    if amount <= 0 or amount > 100000:
        raise ValueError()
    return uid, amount


def give_requests(message):
    if not is_admin(message.from_user.id):
        return
    try:
        uid, amount = parse_id_amount(message)
        with lock:
            db = ensure_user(uid)
            db[uid]["requests"] += amount
            save_db(db)
        bot.send_message(message.chat.id, "✅ Запросы выданы.")
    except Exception:
        bot.send_message(message.chat.id, "❌ Неверный формат.")


def give_stars(message):
    if not is_admin(message.from_user.id):
        return
    try:
        uid, amount = parse_id_amount(message)
        with lock:
            db = ensure_user(uid)
            db[uid]["stars"] += amount
            save_db(db)
        bot.send_message(message.chat.id, "✅ Демо-звёзды выданы.")
    except Exception:
        bot.send_message(message.chat.id, "❌ Неверный формат.")


def create_promo(message):
    if not is_admin(message.from_user.id):
        return
    try:
        if not message.text:
            raise ValueError()
        code, reward, amount, limit = message.text.split()
        code = code.upper()
        reward = reward.lower()
        amount = int(amount)
        limit = int(limit)

        if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
            raise ValueError()
        if reward not in ("requests", "stars"):
            raise ValueError()
        if not (1 <= amount <= 100000 and 1 <= limit <= 100000):
            raise ValueError()

        with lock:
            promos = get_promos()
            if code in promos:
                bot.send_message(message.chat.id, "❌ Такой промокод уже существует.")
                return
            promos[code] = {
                "reward": reward,
                "amount": amount,
                "max_activations": limit,
                "activations": 0,
            }
            write_json(PROMO_FILE, promos)

        bot.send_message(
            message.chat.id,
            f"🎉 Промокод создан!\n\nКод: <code>{code}</code>\nНаграда: {amount} {reward}\nЛимит: {limit}",
            parse_mode="HTML",
        )
    except Exception:
        bot.send_message(message.chat.id, "❌ Ошибка формата.\nПример: GOLD2026 requests 5 100")


def edit_prompt(message):
    if not is_admin(message.from_user.id):
        return
    if not message.text:
        bot.send_message(message.chat.id, "❌ Отправь текстовый промпт.")
        return
    if len(message.text) > 4000:
        bot.send_message(message.chat.id, "❌ Максимум 4000 символов.")
        return
    write_json(SETTINGS_FILE, {"prompt": message.text})
    bot.send_message(message.chat.id, "✅ Системный промпт обновлён.")


def search_user(message):
    if not is_admin(message.from_user.id) or not message.text:
        return
    uid = message.text.strip()
    db = load_db()

    if uid not in db:
        bot.send_message(message.chat.id, "❌ Пользователь не найден.")
        return

    u = db[uid]
    bot.send_message(
        message.chat.id,
        f"👤 Пользователь: {uid}\n\n"
        f"⭐ Звёзды: {u['stars']}\n"
        f"🎲 Запросы: {u['requests']}\n"
        f"🎁 Бесплатный использован: {u['free_used']}",
    )


def reset_free(message):
    if not is_admin(message.from_user.id) or not message.text:
        return
    uid = message.text.strip()
    if not uid.isdigit():
        bot.send_message(message.chat.id, "❌ Неверный ID.")
        return
    with lock:
        db = ensure_user(uid)
        db[uid]["free_used"] = False
        save_db(db)
    bot.send_message(message.chat.id, "✅ Бесплатный запрос восстановлен.")


def broadcast(message):
    if not is_admin(message.from_user.id):
        return
    if not message.text:
        bot.send_message(message.chat.id, "❌ Нужен текст.")
        return

    db = load_db()
    success = 0

    for uid in db:
        try:
            bot.send_message(int(uid), message.text)
            success += 1
            time.sleep(0.05)
        except Exception:
            pass

    bot.send_message(message.chat.id, f"📢 Рассылка завершена.\nДоставлено: {success}")


# ============== ПОДДЕРЖКА ==============

def process_support(message):
    if not message.text:
        return

    if message.text.startswith("/"):
        bot.send_message(message.chat.id, "Диалог отменён.")
        return

    user = message.from_user
    username = f"@{user.username}" if user.username else "без username"

    try:
        bot.send_message(
            ADMIN_ID,
            f"🆘 Поддержка от {username}\nID: {user.id}\n\n{message.text}",
        )
        bot.send_message(message.chat.id, "✅ Сообщение отправлено администратору.")
    except Exception:
        bot.send_message(message.chat.id, "❌ Ошибка отправки.")


# ============== ОПЛАТА ==============

@bot.pre_checkout_query_handler(func=lambda query: True)
def checkout(query):
    if query.invoice_payload != "buy_1_nick":
        bot.answer_pre_checkout_query(query.id, ok=False, error_message="Неизвестный товар.")
        return
    bot.answer_pre_checkout_query(query.id, ok=True)


@bot.message_handler(content_types=["successful_payment"])
def got_payment(message):
    payment = message.successful_payment

    if payment.invoice_payload != "buy_1_nick":
        return
    if payment.currency != "XTR" or payment.total_amount != PRICE_STARS:
        return

    uid = str(message.from_user.id)
    with lock:
        db = ensure_user(uid)
        db[uid]["requests"] += 1
        save_db(db)

    bot.send_message(message.chat.id, "✅ Оплата прошла!\nТебе начислен 1 запрос.")


# ============== КОМАНДЫ ==============

@bot.message_handler(commands=["admin"])
def cmd_admin(message):
    if not is_admin(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ Доступ запрещён.")
        return
    bot.send_message(message.chat.id, "👑 GOLD NICKS ADMIN PANEL", reply_markup=admin_keyboard())


@bot.message_handler(commands=["cancel"])
def cmd_cancel(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    bot.send_message(message.chat.id, "Действие отменено.", reply_markup=main_keyboard())


# ============== ВЕБ-СЕРВЕР ДЛЯ RENDER ==============

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"GOLD NICKS bot is running")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def start_health_server():
    port = int(os.getenv("PORT", "10000"))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"[!] Health server on port {port}")


# ============== ЗАПУСК ==============

if __name__ == "__main__":
    if not BOT_TOKEN or not GROQ_API_KEY:
        raise SystemExit("Не заданы BOT_TOKEN или GROQ_API_KEY")

    start_health_server()
    print("[!] GOLD NICKS запущен!")

    while True:
        try:
            bot.infinity_polling(timeout=60, long_polling_timeout=60, skip_pending=True)
        except Exception as e:
            print("Polling error:", e)
            time.sleep(5)

