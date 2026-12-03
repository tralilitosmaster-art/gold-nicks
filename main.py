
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

# ============== НАСТРОЙКИ ==============

BOT_TOKEN = os.getenv("BOT_TOKEN", "ВСТАВЬ_ТОКЕН")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "ВСТАВЬ_GROQ_KEY")
ADMIN_ID = 8533450974

DB_FILE = "users.json"
PROMO_FILE = "promocodes.json"
SETTINGS_FILE = "settings.json"

MODEL = "openai/gpt-oss-20b"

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

bot = telebot.TeleBot(BOT_TOKEN)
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


def load_db():
    db = read_json(DB_FILE, {})
    for uid in db:
        db[uid].setdefault("free_used", False)
        db[uid].setdefault("stars", 0)
        db[uid].setdefault("requests", 0)
        db[uid].setdefault("used_promos", [])
    return db


def save_db(db):
    write_json(DB_FILE, db)


def get_settings():
    settings = read_json(SETTINGS_FILE, {})
    settings.setdefault("prompt", DEFAULT_PROMPT)
    return settings


def get_promos():
    return read_json(PROMO_FILE, {})


def ensure_user(user_id):
    uid = str(user_id)
    db = load_db()

    if uid not in db:
        db[uid] = {
            "free_used": False,
            "stars": 0,
            "requests": 0,
            "used_promos": []
        }
    else:
        db[uid].setdefault("free_used", False)
        db[uid].setdefault("stars", 0)
        db[uid].setdefault("requests", 0)
        db[uid].setdefault("used_promos", [])

    save_db(db)
    return db


def is_admin(user_id):
    return int(user_id) == ADMIN_ID


# ============== ГЕНЕРАТОР НИКОВ ==============

def generate_nick():
    settings = get_settings()
    prompt = settings["prompt"]

    url = "https://api.groq.com/openai/v1/chat/completions"

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }

    try:
        response = requests.post(
            url,
            headers=headers,
            json={
                "model": MODEL,
                "messages": [
                    {
                        "role": "system",
                        "content": prompt
                    },
                    {
                        "role": "user",
                        "content": "Generate one nickname."
                    }
                ],
                "temperature": 0.9,
                "max_tokens": 40
            },
            timeout=20
        )

        response.raise_for_status()

        nick = response.json()["choices"][0]["message"]["content"]
        nick = nick.strip().split()[0]
        nick = re.sub(r"[^a-zA-Z]", "", nick)

        if 6 <= len(nick) <= 10:
            return nick

    except Exception as e:
        print("Groq error:", e)

    return "".join(random.choices(string.ascii_letters, k=8))


# ============== КЛАВИАТУРЫ ==============

def main_keyboard():
    markup = types.InlineKeyboardMarkup()

    markup.add(
        types.InlineKeyboardButton(
            "🎲 Сгенерировать ник",
            callback_data="gen_nick"
        )
    )

    markup.add(
        types.InlineKeyboardButton(
            "💳 Купить запрос (10⭐)",
            callback_data="buy_stars"
        )
    )

    markup.add(
        types.InlineKeyboardButton(
            "🎁 Ввести промокод",
            callback_data="enter_promo"
        )
    )

    markup.add(
        types.InlineKeyboardButton(
            "👤 Мой профиль",
            callback_data="profile"
        )
    )

    markup.add(
        types.InlineKeyboardButton(
            "🆘 Поддержка",
            callback_data="support"
        )
    )

    return markup


def admin_keyboard():
    markup = types.InlineKeyboardMarkup()

    buttons = [
        ("➕ Выдать запросы", "admin_requests"),
        ("⭐ Выдать демо-звёзды", "admin_stars"),
        ("🎟 Создать промокод", "admin_create_promo"),
        ("📝 Системный промпт", "admin_prompt"),
        ("📊 Статистика", "admin_stats"),
        ("🔎 Поиск пользователя", "admin_search"),
        ("📢 Рассылка", "admin_broadcast"),
        ("🔄 Сбросить бесплатный запрос", "admin_reset_free")
    ]

    for text, callback in buttons:
        markup.add(
            types.InlineKeyboardButton(
                text,
                callback_data=callback
            )
        )

    markup.add(
        types.InlineKeyboardButton(
            "🔙 Главное меню",
            callback_data="back"
        )
    )

    return markup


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

    bot.send_message(
        message.chat.id,
        greeting,
        reply_markup=main_keyboard()
    )


# ============== ПРОФИЛЬ ==============

def show_profile(chat_id, user_id):
    db = ensure_user(user_id)
    user = db[str(user_id)]

    free = "Доступен" if not user["free_used"] else "Использован"

    bot.send_message(
        chat_id,
        f"""
👤 <b>ТВОЙ ПРОФИЛЬ</b>

🆔 ID: <code>{user_id}</code>

⭐ Звёзды: <b>{user['stars']}</b>
🎲 Дополнительные запросы: <b>{user['requests']}</b>
🎁 Бесплатный запрос: <b>{free}</b>
""",
        parse_mode="HTML"
    )


# ============== ГЕНЕРАЦИЯ ==============

def send_nick(chat_id, nick):
    bot.send_message(
        chat_id,
        f"✨ <b>ТВОЙ НИК:</b>\n\n👤 <code>{nick}</code>\n\n<i>Проверь его доступность самостоятельно!</i>",
        parse_mode="HTML"
    )


def generate_for_user(chat_id, user_id):
    uid = str(user_id)
    db = ensure_user(user_id)

    if not is_admin(user_id):
        user = db[uid]

        if user["requests"] > 0:
            user["requests"] -= 1

        elif not user["free_used"]:
            user["free_used"] = True

        elif user["stars"] >= 10:
            user["stars"] -= 10

        else:
            bot.send_message(
                chat_id,
                "❌ Недостаточно запросов или звёзд!"
            )
            return

        save_db(db)

    status = bot.send_message(
        chat_id,
        "⏳ Генерируем ник..."
    )

    nick = generate_nick()

    try:
        bot.delete_message(chat_id, status.message_id)
    except Exception:
        pass

    send_nick(chat_id, nick)


# ============== ПРОМОКОДЫ ==============

def activate_promo(message):
    uid = str(message.from_user.id)
    code = message.text.strip().upper()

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

    reward = promo["reward"]
    amount = int(promo["amount"])

    if reward == "requests":
        db[uid]["requests"] += amount
        reward_text = f"{amount} генераций"

    elif reward == "stars":
        db[uid]["stars"] += amount
        reward_text = f"{amount} ⭐"

    else:
        bot.send_message(message.chat.id, "❌ Ошибка промокода.")
        return

    db[uid]["used_promos"].append(code)
    promo["activations"] += 1

    save_db(db)
    write_json(PROMO_FILE, promos)

    bot.send_message(
        message.chat.id,
        f"🎉 Промокод активирован!\n\nПолучено: {reward_text}"
    )


# ============== CALLBACKS ==============

@bot.callback_query_handler(func=lambda call: True)
def callback_inline(call):
    uid = str(call.from_user.id)
    data = call.data

    ensure_user(uid)

    if data == "gen_nick":
        generate_for_user(call.message.chat.id, call.from_user.id)

    elif data == "buy_stars":
        prices = [
            types.LabeledPrice(
                label="1 генерация",
                amount=10
            )
        ]

        bot.send_invoice(
            chat_id=call.message.chat.id,
            title="GOLD NICKS",
            description="1 генерация ника",
            invoice_payload="buy_1_nick",
            provider_token="",
            currency="XTR",
            prices=prices
        )

    elif data == "profile":
        show_profile(call.message.chat.id, call.from_user.id)

    elif data == "enter_promo":
        msg = bot.send_message(
            call.message.chat.id,
            "🎁 Отправь свой промокод:"
        )
        bot.register_next_step_handler(msg, activate_promo)

    elif data == "support":
        msg = bot.send_message(
            call.message.chat.id,
            "🆘 Напиши сообщение для поддержки:"
        )
        bot.register_next_step_handler(msg, process_support)

    elif data == "back":
        bot.send_message(
            call.message.chat.id,
            "Главное меню:",
            reply_markup=main_keyboard()
        )

    elif data == "admin":
        if is_admin(call.from_user.id):
            bot.send_message(
                call.message.chat.id,
                "👑 <b>GOLD NICKS ADMIN</b>",
                parse_mode="HTML",
                reply_markup=admin_keyboard()
            )

    elif data.startswith("admin_"):
        if not is_admin(call.from_user.id):
            bot.answer_callback_query(call.id, "Нет доступа!", show_alert=True)
            return

        admin_action(call)


# ============== АДМИН-ПАНЕЛЬ ==============

def admin_action(call):
    action = call.data
    chat_id = call.message.chat.id

    if action == "admin_requests":
        msg = bot.send_message(
            chat_id,
            "Отправь ID пользователя и количество запросов через пробел.\nПример: 123456789 10"
        )
        bot.register_next_step_handler(msg, give_requests)

    elif action == "admin_stars":
        msg = bot.send_message(
            chat_id,
            "Отправь ID пользователя и количество демо-звёзд.\nПример: 123456789 50"
        )
        bot.register_next_step_handler(msg, give_stars)

    elif action == "admin_create_promo":
        msg = bot.send_message(
            chat_id,
            "Введи данные промокода в формате:\n\nКОД ТИП КОЛИЧЕСТВО ЛИМИТ\n\nПример:\nGOLD2026 requests 5 100\n\nТипы: requests или stars"
        )
        bot.register_next_step_handler(msg, create_promo)

    elif action == "admin_prompt":
        prompt = get_settings()["prompt"]

        markup = types.InlineKeyboardMarkup()
        markup.add(
            types.InlineKeyboardButton(
                "✏️ Изменить промпт",
                callback_data="admin_edit_prompt"
            )
        )
        markup.add(
            types.InlineKeyboardButton(
                "♻️ Сбросить промпт",
                callback_data="admin_reset_prompt"
            )
        )

        bot.send_message(
            chat_id,
            f"📝 ТЕКУЩИЙ ПРОМПТ:\n\n{prompt}",
            reply_markup=markup
        )

    elif action == "admin_edit_prompt":
        msg = bot.send_message(
            chat_id,
            "Отправь новый системный промпт:"
        )
        bot.register_next_step_handler(msg, edit_prompt)

    elif action == "admin_reset_prompt":
        write_json(
            SETTINGS_FILE,
            {"prompt": DEFAULT_PROMPT}
        )
        bot.send_message(chat_id, "✅ Промпт сброшен.")

    elif action == "admin_stats":
        db = load_db()
        users = len(db)
        stars = sum(u["stars"] for u in db.values())
        requests = sum(u["requests"] for u in db.values())

        bot.send_message(
            chat_id,
            f"""
📊 <b>СТАТИСТИКА GOLD NICKS</b>

👥 Пользователей: {users}
⭐ Всего звёзд: {stars}
🎲 Неиспользованных запросов: {requests}
""",
            parse_mode="HTML"
        )

    elif action == "admin_search":
        msg = bot.send_message(
            chat_id,
            "Введи Telegram ID пользователя:"
        )
        bot.register_next_step_handler(msg, search_user)

    elif action == "admin_broadcast":
        msg = bot.send_message(
            chat_id,
            "Отправь текст рассылки:"
        )
        bot.register_next_step_handler(msg, broadcast)

    elif action == "admin_reset_free":
        msg = bot.send_message(
            chat_id,
            "Введи ID пользователя:"
        )
        bot.register_next_step_handler(msg, reset_free)


def give_requests(message):
    try:
        uid, amount = message.text.split()
        amount = int(amount)

        if amount <= 0 or amount > 100000:
            raise ValueError()

        db = ensure_user(uid)
        db[uid]["requests"] += amount
        save_db(db)

        bot.send_message(message.chat.id, "✅ Запросы выданы.")

    except Exception:
        bot.send_message(message.chat.id, "❌ Неверный формат.")


def give_stars(message):
    try:
        uid, amount = message.text.split()
        amount = int(amount)

        if amount <= 0 or amount > 100000:
            raise ValueError()

        db = ensure_user(uid)
        db[uid]["stars"] += amount
        save_db(db)

        bot.send_message(message.chat.id, "✅ Демо-звёзды выданы.")

    except Exception:
        bot.send_message(message.chat.id, "❌ Неверный формат.")


def create_promo(message):
    try:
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

        promos = get_promos()

        if code in promos:
            bot.send_message(message.chat.id, "❌ Такой промокод уже существует.")
            return

        promos[code] = {
            "reward": reward,
            "amount": amount,
            "max_activations": limit,
            "activations": 0
        }

        write_json(PROMO_FILE, promos)

        bot.send_message(
            message.chat.id,
            f"🎉 Промокод создан!\n\nКод: <code>{code}</code>\nНаграда: {amount} {reward}\nЛимит: {limit}",
            parse_mode="HTML"
        )

    except Exception:
        bot.send_message(
            message.chat.id,
            "❌ Ошибка формата.\nПример: GOLD2026 requests 5 100"
        )


def edit_prompt(message):
    if not message.text:
        bot.send_message(message.chat.id, "❌ Отправь текстовый промпт.")
        return

    if len(message.text) > 4000:
        bot.send_message(message.chat.id, "❌ Максимум 4000 символов.")
        return

    write_json(
        SETTINGS_FILE,
        {"prompt": message.text}
    )

    bot.send_message(message.chat.id, "✅ Системный промпт обновлён.")


def search_user(message):
    uid = message.text.strip()
    db = load_db()

    if uid not in db:
        bot.send_message(message.chat.id, "❌ Пользователь не найден.")
        return

    user = db[uid]

    bot.send_message(
        message.chat.id,
        f"""
👤 Пользователь: {uid}

⭐ Звёзды: {user['stars']}
🎲 Запросы: {user['requests']}
🎁 Бесплатный использован: {user['free_used']}
"""
    )


def reset_free(message):
    uid = message.text.strip()
    db = ensure_user(uid)

    db[uid]["free_used"] = False
    save_db(db)

    bot.send_message(message.chat.id, "✅ Бесплатный запрос восстановлен.")


def broadcast(message):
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

    bot.send_message(
        message.chat.id,
        f"📢 Рассылка завершена.\nДоставлено: {success}"
    )


# ============== ПОДДЕРЖКА ==============

def process_support(message):
    if not message.text:
        return

    if message.text.startswith("/"):
        bot.send_message(message.chat.id, "Диалог отменён.")
        return

    user = message.from_user
    username = user.username or str(user.id)

    try:
        bot.send_message(
            ADMIN_ID,
            f"🆘 Поддержка от @{username}\nID: {user.id}\n\n{message.text}"
        )

        bot.send_message(
            message.chat.id,
            "✅ Сообщение отправлено администратору."
        )

    except Exception:
        bot.send_message(message.chat.id, "❌ Ошибка отправки.")


# ============== ОПЛАТА ==============

@bot.pre_checkout_query_handler(func=lambda query: True)
def checkout(query):
    if query.invoice_payload != "buy_1_nick":
        bot.answer_pre_checkout_query(
            query.id,
            ok=False,
            error_message="Неизвестный товар."
        )
        return

    bot.answer_pre_checkout_query(query.id, ok=True)


@bot.message_handler(content_types=["successful_payment"])
def got_payment(message):
    payment = message.successful_payment

    if payment.invoice_payload != "buy_1_nick":
        return

    if payment.currency != "XTR" or payment.total_amount != 10:
        return

    db = ensure_user(message.from_user.id)
    uid = str(message.from_user.id)

    db[uid]["requests"] += 1
    save_db(db)

    bot.send_message(
        message.chat.id,
        "✅ Оплата прошла!\nТебе начислен 1 запрос."
    )


# ============== КОМАНДЫ АДМИНА ==============

@bot.message_handler(commands=["admin"])
def cmd_admin(message):
    if not is_admin(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ Доступ запрещён.")
        return

    bot.send_message(
        message.chat.id,
        "👑 GOLD NICKS ADMIN PANEL",
        reply_markup=admin_keyboard()
    )


@bot.message_handler(commands=["cancel"])
def cmd_cancel(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    bot.send_message(
        message.chat.id,
        "Действие отменено.",
        reply_markup=main_keyboard()
    )


# ============== ЗАПУСК ==============

if __name__ == "__main__":
    if not BOT_TOKEN or not GROQ_API_KEY:
        raise RuntimeError("Не настроены BOT_TOKEN или GROQ_API_KEY")

    print("[!] GOLD NICKS запущен!")

    while True:
        try:
            bot.infinity_polling(
                timeout=60,
                long_polling_timeout=60
            )

        except Exception as e:
            print("Polling error:", e)
            time.sleep(5)

# ============== RENDER WEB SERVICE ==============

from flask import Flask
from threading import Thread

app = Flask(__name__)

@app.route("/")
def home():
    return "GOLD NICKS is running! 💎", 200

@app.route("/health")
def health():
    return {"status": "ok", "bot": "GOLD NICKS"}, 200


def run_web():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)


if __name__ == "__main__":
    Thread(target=run_web, daemon=True).start()

    print("[!] GOLD NICKS started on Render!")

    while True:
        try:
            bot.infinity_polling(
                timeout=60,
                long_polling_timeout=60
            )
        except Exception as e:
            print(f"Polling error: {e}")
            time.sleep(5)
