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
import html
import io
import math
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime, timedelta

# ============== НАСТРОЙКИ ==============
# Ключи берутся ТОЛЬКО из переменных окружения (секретов хостинга)
BOT_TOKEN = os.getenv("BOT_TOKEN")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8533450974"))
BOT_USERNAME = "goldnicks_bot" 

DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)

DB_FILE = os.path.join(DATA_DIR, "users.json")
PROMO_FILE = os.path.join(DATA_DIR, "promocodes.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
PAY_FILE = os.path.join(DATA_DIR, "payments.json")

CHANNEL = os.getenv("CHANNEL", "@gold_us_news")
CHANNEL_URL = "https://t.me/gold_us_news"
BONUS_REQUESTS = 15
REF_REWARD = 10

STARS_PER_REQUEST = 2
PRO_PRICE = 89
PRO_REQUESTS = 1000
PRO_DAYS = 30
MAX_BATCH = 500                
ADMIN_MAX_BATCH = 5000         
AI_BATCH = 40                  
PACKS = [1, 5, 10, 25, 50, 100, 250]   

MODEL_FREE = "openai/gpt-oss-20b"
MODEL_PRO = "openai/gpt-oss-120b"

DEFAULT_PROMPT = """
Ты — профессиональный нейминг-специалист. Твоя задача — генерировать уникальные, стильные, запоминающиеся и короткие ники и юзернеймы. 
ПРАВИЛА ГЕНЕРАЦИИ:
1. Используй только английские буквы (a-z, A-Z). Никаких цифр, пробелов и спецсимволов.
2. Длина ника: от 6 до 10 символов. 
3. КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО использовать корни и приставки из прошлых запросов. Каждый раз придумывай абсолютно новые комбинации букв.
4. Стили ников должны чередоваться. Выбирай случайный стиль из списка:
   - Агрессивный (например: Riptide, Havoc, Slayer).
   - Загадочный/Абстрактный (например: Zephyr, Aether, Gloom).
   - Короткий и рубленый (например: Nyx, Jax, Kael).
   - Эпичный (например: Sovereign, Valiant, Zenith).
5. Выдавай только ОДИН ник за раз.
6. Не пиши никаких объяснений, приветствий или лишнего текста. Выводи только сам ник.
"""

KINDS = {
    "classic": {"title": "💎 Классический", "desc": "Редкие, красивые, читаемые ники."},
    "anon": {"title": "🕶 Анонимный", "desc": "Каша из букв, цифр и символов."},
}

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML", threaded=True)
lock = threading.RLock()
busy = set()
esc = html.escape

# ============== ХРАНИЛИЩЕ ==============
def read_json(path, default):
    with lock:
        if not os.path.exists(path): return default
        try:
            with open(path, "r", encoding="utf-8") as f: return json.load(f)
        except: return default

def write_json(path, data):
    with lock:
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(temp, path)

def new_user():
    return {"requests": 0, "stars": 0, "bonus_claimed": False, "used_promos": [], "best_pick": False, "generated": 0, "name": "", "username": "", "referrals": 0, "referred_by": None, "pro_until": 0}

def fill_defaults(u):
    for k, v in new_user().items(): u.setdefault(k, v)

DB, PROMOS, PAY = {}, {}, {"charges": [], "stars": 0}

def init_storage():
    global DB, PROMOS, PAY
    with lock:
        DB = read_json(DB_FILE, {})
        for u in DB.values(): fill_defaults(u)
        PROMOS = read_json(PROMO_FILE, {})
        PAY = read_json(PAY_FILE, {"charges": [], "stars": 0})
        PAY.setdefault("charges", [])
        PAY.setdefault("stars", 0)

def save_db(): write_json(DB_FILE, DB)
def save_promos(): write_json(PROMO_FILE, PROMOS)
def save_pay(): write_json(PAY_FILE, PAY)

def get_settings():
    s = read_json(SETTINGS_FILE, {})
    s.setdefault("prompt", DEFAULT_PROMPT)
    return s

def get_user(user_id, tg_user=None):
    uid = str(user_id)
    with lock:
        changed = False
        u = DB.get(uid)
        if u is None:
            u = new_user()
            DB[uid] = u
            changed = True
        fill_defaults(u)
        if tg_user is not None:
            name = tg_user.first_name or ""
            uname = (tg_user.username or "").lower()
            if u["name"] != name or u["username"] != uname:
                u["name"], u["username"] = name, uname
                changed = True
        if changed: save_db()
        return u

def is_admin(user_id): return int(user_id) == ADMIN_ID
def is_pro(user_id): 
    u = get_user(user_id)
    return u.get("pro_until", 0) > time.time()

def avail(u): return u["requests"] + u["stars"] // STARS_PER_REQUEST

def charge(user_id, n):
    with lock:
        u = get_user(user_id)
        if avail(u) < n: return None
        from_req = min(u["requests"], n)
        from_stars = (n - from_req) * STARS_PER_REQUEST
        u["requests"] -= from_req
        u["stars"] -= from_stars
        save_db()
        return from_req, from_stars

def refund(user_id, from_req, from_stars):
    with lock:
        u = get_user(user_id)
        u["requests"] += from_req
        u["stars"] += from_stars
        save_db()

def stats():
    with lock:
        return {"users": len(DB), "requests": sum(u["requests"] for u in DB.values()), "stars": sum(u["stars"] for u in DB.values()), "generated": sum(u["generated"] for u in DB.values()), "bonus": sum(1 for u in DB.values() if u["bonus_claimed"]), "paid": PAY["stars"], "promos": len(PROMOS)}

# ============== ГЕНЕРАТОРЫ ==============
VOW = "aeiou"; C_COMMON = "bdfgklmnprstvz"; C_RARE = "xqjwh"; CLUSTERS = ["rk", "st", "nd", "lt", "rn", "sk", "xt", "rz", "nk", "lx", "kr", "zr"]; PATTERNS = ["CVCVCV", "VCVCVC", "CVKVC", "CVCVCVC", "KVCVC", "CVCVKV", "CVCVCVCV"]; SYMS = "_-.#$@!*~"

def local_classic():
    pat = random.choice(PATTERNS)
    out = [random.choice(VOW) if ch == "V" else (random.choice(C_COMMON * 3 + C_RARE) if ch == "C" else random.choice(CLUSTERS)) for ch in pat]
    return "".join(out).capitalize()

def local_anon():
    length = random.randint(8, 14); n_sym = random.randint(1, 3); n_dig = random.randint(2, 4); n_let = length - n_sym - n_dig
    chars = [random.choice(string.ascii_letters) for _ in range(n_let)] + [random.choice(string.digits) for _ in range(n_dig)] + [random.choice(SYMS) for _ in range(n_sym)]
    random.shuffle(chars)
    for i, c in enumerate(chars):
        if c not in SYMS: chars[0], chars[i] = chars[i], chars[0]; break
    return "".join(chars)

def clean_ai_line(line):
    line = line.strip(); line = re.sub(r"^\s*(?:\d+[\.\)]|[-*•])\s*", "", line); line = line.strip("`\"'«»* ")
    if not line: return None
    token = line.split()[0]
    if re.fullmatch(r"[\w.\-]{3,24}", token): return token
    return None

def ai_classic_batch(count, uid):
    if not GROQ_API_KEY: return None
    prompt = get_settings()["prompt"]
    model = MODEL_PRO if is_pro(uid) else MODEL_FREE
    
    try:
        r = requests.post("https://api.groq.com/openai/v1/chat/completions", headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}, json={"model": model, "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": f"Generate exactly {count} different nicknames. Output one nickname per line, no numbering, no bullets, no explanations."}], "temperature": 1.0, "max_completion_tokens": 3000}, timeout=45)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"].get("content") or ""
        return [clean_ai_line(line) for line in content.splitlines() if clean_ai_line(line)]
    except Exception as e:
        print("Groq error:", e); return None

def generate_many(kind, n, uid, progress=None):
    seen, nicks = set(), []
    def add(x):
        k = x.lower()
        if k not in seen: seen.add(k); nicks.append(x)
    if kind == "anon":
        while len(nicks) < n: add(local_anon())
        return nicks[:n]
    failures, attempts, max_attempts = 0, 0, math.ceil(n / AI_BATCH) + 3
    while len(nicks) < n and attempts < max_attempts and failures < 2 and GROQ_API_KEY:
        attempts += 1; got = ai_classic_batch(min(AI_BATCH, n - len(nicks)), uid)
        if got is None: failures += 1; continue
        for x in got: add(x)
        if progress: progress(min(len(nicks), n), n)
    guard = 0
    while len(nicks) < n and guard < n * 50: add(local_classic()); guard += 1
    return nicks[:n]

def score_classic(nick):
    s = nick.lower(); L = len(s)
    if L < 2: return -99
    score = {6: 3, 7: 4, 8: 4, 9: 2, 10: 1}.get(L, 0); vow = "aeiouy"
    score += sum(1 for a, b in zip(s, s[1:]) if (a in vow) != (b in vow)) / (L - 1) * 5
    score += min(2, sum(1 for c in s if c in "xzqjkvw") * 0.7)
    for i in range(L - 2):
        a, b, c = s[i], s[i+1], s[i+2]
        if a == b == c: score -= 4
        if all(ch in vow for ch in (a, b, c)): score -= 2
        if all(ch not in vow for ch in (a, b, c)): score -= 2
    return score if s.isalpha() else score - 3

def score_anon(nick):
    s = nick; score = 0.0
    if s[-1] in SYMS: score -= 3
    if s[0] in SYMS: score -= 4
    score -= 2 * sum(1 for a, b in zip(s, s[1:]) if a in SYMS and b in SYMS)
    score -= 3 * sum(1 for a, b in zip(s, s[1:]) if a == b)
    def cls(c): return "s" if c in SYMS else ("d" if c.isdigit() else ("u" if c.isupper() else "l"))
    score += 0.5 * sum(1 for a, b in zip(s, s[1:]) if cls(a) != cls(b))
    if 10 <= len(s) <= 12: score += 3
    return score

def pick_best(kind, nicks):
    scorer = score_classic if kind == "classic" else score_anon
    ranked = sorted(nicks, key=lambda x: -scorer(x))
    return ranked[0]

# ============== ПРОВЕРКА ЮЗЕРНЕЙМА (PRO ПЛАГИН) ==============
def check_username_http(username):
    try:
        r = requests.get(f"https://t.me/{username}", timeout=5)
        if r.status_code == 404:
            return "Свободен ✅"
        elif r.status_code == 200:
            if "tgme_page_title" in r.text:
                return "Занят ❌"
            return "Странный ответ 🤔"
        return f"HTTP {r.status_code}"
    except Exception as e:
        return "Ошибка сети"

# ============== ИНТЕРФЕЙС ==============
def btn(text, data=None, url=None): return types.InlineKeyboardButton(text, callback_data=data, url=url)

def ui(chat_id, text, markup=None, msg=None):
    if msg:
        try: bot.edit_message_text(text, chat_id, msg.message_id, reply_markup=markup); return msg
        except Exception as e:
            if "not modified" in str(e): return msg
    return bot.send_message(chat_id, text, reply_markup=markup)

def bal_text(uid):
    if is_admin(uid): return "👑 <b>Администратор</b> · ♾ безлимит"
    u = get_user(uid)
    pro_status = ""
    if is_pro(uid):
        until = datetime.fromtimestamp(u['pro_until']).strftime('%d.%m.%Y')
        pro_status = f"\n💎 <b>PRO</b> до {until}"
    return f"💎 Запросы: <b>{u['requests']}</b>   ⭐ Звёзды: <b>{u['stars']}</b>\n🎯 Доступно ников: <b>{avail(u)}</b>{pro_status}"

def menu_markup(uid):
    u = get_user(uid)
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(btn("🎲 Генерировать", "gen"), btn("🛒 Магазин", "shop"))
    m.add(btn("🎁 Промокод", "promo"), btn("👤 Профиль", "profile"))
    m.add(btn("🔌 Плагины", "plug"), btn("🆘 Поддержка", "support"))
    if not u["bonus_claimed"] and not is_admin(uid): m.add(btn(f"📢 +{BONUS_REQUESTS} запросов бесплатно", "sub"))
    if is_admin(uid): m.add(btn("👑 Админ-панель", "admin"))
    return m

def menu_text(uid):
    u = get_user(uid)
    text = f"💎 <b>GOLD NICKS</b>\n<i>Генератор крутых ников и юзернеймов</i>\n\n{bal_text(uid)}\n\n1 ник = 1 запрос = {STARS_PER_REQUEST}⭐"
    if not u["bonus_claimed"] and not is_admin(uid): text += f"\n\n🎁 Подпишись на канал и получи <b>{BONUS_REQUESTS} запросов</b> бесплатно!"
    return text

def show_menu(chat_id, uid, msg=None): ui(chat_id, menu_text(uid), menu_markup(uid), msg)

def show_types(chat_id, uid, msg=None):
    m = types.InlineKeyboardMarkup()
    for k, v in KINDS.items(): m.add(btn(v["title"], f"type:{k}"))
    m.add(btn("🔙 Назад", "menu"))
    text = f"🎲 <b>Выбери тип ника</b>\n\n{KINDS['classic']['title']} — {KINDS['classic']['desc']}\n{KINDS['anon']['title']} — {KINDS['anon']['desc']}\n\n{bal_text(uid)}"
    ui(chat_id, text, m, msg)

def show_qty(chat_id, uid, kind, msg=None):
    u = get_user(uid); limit = ADMIN_MAX_BATCH if is_admin(uid) else MAX_BATCH
    best = "включён ✅" if u["best_pick"] else "выключен ⬜"
    m = types.InlineKeyboardMarkup(row_width=4)
    m.add(*[btn(str(n), f"go:{kind}:{n}") for n in (1, 5, 10, 25)])
    m.add(*[btn(str(n), f"go:{kind}:{n}") for n in (50, 100, 250, 500)])
    m.add(btn("✏️ Своё число", f"qty:{kind}"))
    m.add(btn(f"🏆 Лучший ник: {'вкл' if u['best_pick'] else 'выкл'}", f"tg_best:{kind}"))
    m.add(btn("🔙 Назад", "gen"))
    text = f"{KINDS[kind]['title']} <b>ник</b>\n<i>{KINDS[kind]['desc']}</i>\n\n{bal_text(uid)}\n\n🏆 Плагин «Лучший ник»: {best}\n\n<b>Сколько ников сгенерировать?</b> (до {limit})"
    ui(chat_id, text, m, msg)

def custom_qty(message, kind):
    uid = message.from_user.id
    if not message.text or message.text.startswith("/"): bot.send_message(message.chat.id, "Отменено."); return
    limit = ADMIN_MAX_BATCH if is_admin(uid) else MAX_BATCH
    try:
        n = int(message.text.strip())
        if not 1 <= n <= limit: raise ValueError()
    except: 
        msg = bot.send_message(message.chat.id, f"❌ Нужно целое число от 1 до {limit}. Попробуй ещё раз (или /cancel):")
        bot.register_next_step_handler(msg, custom_qty, kind); return
    start_generation(message.chat.id, uid, kind, n)

def start_generation(chat_id, uid, kind, n, msg=None):
    limit = ADMIN_MAX_BATCH if is_admin(uid) else MAX_BATCH; n = max(1, min(int(n), limit))
    with lock:
        if uid in busy: return False
        busy.add(uid)
    threading.Thread(target=generation_job, args=(chat_id, uid, kind, n, msg), daemon=True).start(); return True

def bar(done, total, width=10): return "▰" * int(width * done / max(total, 1)) + "▱" * (width - int(width * done / max(total, 1)))

def show_not_enough(chat_id, uid, kind, n, msg):
    u = get_user(uid); a = avail(u)
    m = types.InlineKeyboardMarkup()
    if a > 0: m.add(btn(f"🎲 Сгенерировать {a} шт.", f"go:{kind}:{a}"))
    m.add(btn("🛒 Купить", "shop"), btn("🎁 Промокод", "promo"))
    if not u["bonus_claimed"]: m.add(btn(f"📢 +{BONUS_REQUESTS} бесплатно", "sub"))
    m.add(btn("🏠 Главное меню", "menu"))
    ui(chat_id, f"❌ <b>Не хватает запросов</b>\n\nНужно: <b>{n}</b>, доступно: <b>{a}</b>\n\n{bal_text(uid)}", m, msg)

def generation_job(chat_id, uid, kind, n, msg):
    paid = None; status = msg
    try:
        if not is_admin(uid):
            paid = charge(uid, n)
            if paid is None: show_not_enough(chat_id, uid, kind, n, msg); return
        status = ui(chat_id, f"⏳ <b>Генерирую {n} ников…</b>\n{bar(0, n)}", None, msg)
        last = [0.0]
        def progress(done, total):
            if time.time() - last[0] < 1.5: return
            last[0] = time.time()
            try: bot.edit_message_text(f"⏳ <b>Генерирую {total} ников…</b>\n{bar(done, total)} {done}/{total}", chat_id, status.message_id)
            except: pass
        nicks = generate_many(kind, n, uid, progress)
        best = None; u = get_user(uid)
        if n > 1 and u["best_pick"]:
            try: bot.edit_message_text("🏆 <b>Выбираю самый красивый…</b>", chat_id, status.message_id)
            except: pass
            best = pick_best(kind, nicks)
        with lock: u["generated"] += len(nicks); save_db()
    except Exception as e:
        print("Generation error:", e)
        if paid: refund(uid, *paid)
        try: bot.send_message(chat_id, "❌ Ошибка генерации. Запросы возвращены.")
        except: pass
        busy.discard(uid); return
    try: send_results(chat_id, uid, kind, nicks, best, status)
    except Exception as e: print("Send results error:", e)
    finally: busy.discard(uid)

def send_results(chat_id, uid, kind, nicks, best, status):
    n = len(nicks); u = get_user(uid)
    lines = [f"✨ <b>{KINDS[kind]['title']} · {n} шт.</b>\n"]
    if best: lines.append(f"🏆 <b>Лучший ник:</b>\n<code>{esc(best)}</code>\n")
    if n == 1: lines.append(f"<code>{esc(nicks[0])}</code>")
    elif n <= 20: lines.append("\n".join(f"{i}. <code>{esc(x)}</code>" for i, x in enumerate(nicks, 1)))
    else:
        lines.append("\n".join(f"{i}. <code>{esc(x)}</code>" for i, x in enumerate(nicks[:10], 1)))
        lines.append(f"…и ещё {n - 10} — полный список в файле 📎")
    lines.append(f"\n{bal_text(uid)}\n<i>Проверь доступность ника или юзернейма самостоятельно.</i>")
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(btn(f"🔁 Ещё {n}", f"go:{kind}:{n}"), btn("🎭 Другой тип", "gen"))
    m.add(btn(f"🏆 Лучший: {'вкл' if u['best_pick'] else 'выкл'}", f"tg_best:{kind}"))
    m.add(btn("🏠 Главное меню", "menu"))
    ui(chat_id, "\n".join(lines), m, status)
    if n > 20:
        text = "\n".join(nicks)
        if best: text = f"# Лучший: {best}\n" + text
        bio = io.BytesIO(text.encode("utf-8")); bio.name = f"nicks_{kind}_{n}.txt"
        bot.send_document(chat_id, bio, caption=f"📎 {n} ников ({KINDS[kind]['title']})")

def show_shop(chat_id, uid, msg=None):
    m = types.InlineKeyboardMarkup(row_width=2)
    # PRO подписка
    m.add(btn(f"👑 PRO подписка ({PRO_PRICE}⭐)", "buy_pro"))
    # Пакеты запросов
    m.add(*[btn(f"{n} зап. — {n * STARS_PER_REQUEST}⭐", f"buy:{n}") for n in PACKS])
    m.add(btn("🔙 Назад", "menu"))
    text = f"🛒 <b>Магазин</b>\n\n1 запрос = 1 ник = <b>{STARS_PER_REQUEST}⭐</b>\n\n👑 <b>PRO подписка</b> — {PRO_PRICE}⭐/мес\nДает доступ к более умной модели, +{PRO_REQUESTS} запросов и PRO-плагины.\n\n{bal_text(uid)}"
    ui(chat_id, text, m, msg)

def show_buy_options(chat_id, uid, item_type, value, msg=None):
    u = get_user(uid)
    m = types.InlineKeyboardMarkup(row_width=1)
    
    if item_type == "pro":
        price = PRO_PRICE
        title = "PRO подписка"
    else:
        price = value * STARS_PER_REQUEST
        title = f"{value} запросов"

    # Оплата демо-звездами
    if u["stars"] >= price:
        m.add(btn(f"💳 Оплатить {price} демо-⭐", f"pay_demo_{item_type}_{value}"))
    
    # Оплата TG Stars
    m.add(btn(f"⭐ Оплатить {price} Telegram Stars", f"pay_tg_{item_type}_{value}"))
    m.add(btn("🔙 Назад", "shop"))
    
    ui(chat_id, f"Выбери способ оплаты для <b>{title}</b>:\n\n{bal_text(uid)}", m, msg)

def show_profile(chat_id, uid, msg=None):
    u = get_user(uid)
    bonus = "получен ✅" if u["bonus_claimed"] else "не получен ⬜"
    best = "вкл ✅" if u["best_pick"] else "выкл ⬜"
    ref_link = f"https://t.me/{BOT_USERNAME}?start=ref_{uid}"
    
    pro_info = "Нет"
    if is_pro(uid):
        until = datetime.fromtimestamp(u['pro_until']).strftime('%d.%m.%Y %H:%M')
        pro_info = f"Активна до {until}"

    text = f"👤 <b>Профиль</b>\n\n🆔 ID: <code>{uid}</code>\n\n{bal_text(uid)}\n\n🎲 Сгенерировано: <b>{u['generated']}</b>\n🎁 Бонус за подписку: <b>{bonus}</b>\n🏆 Плагин «Лучший ник»: <b>{best}</b>\n👑 PRO: <b>{pro_info}</b>\n🎟 Промокодов: <b>{len(u['used_promos'])}</b>\n\n🤝 <b>Реферальная система</b>\nПриглашено: <b>{u['referrals']}</b>\nЗа друга: <b>+{REF_REWARD} запросов</b>\n<code>{ref_link}</code>"
    ui(chat_id, text, back_menu(), msg)

def back_menu():
    m = types.InlineKeyboardMarkup(); m.add(btn("🏠 Главное меню", "menu")); return m

def show_plugins(chat_id, uid, msg=None):
    u = get_user(uid)
    m = types.InlineKeyboardMarkup()
    m.add(btn(f"🏆 Лучший ник: {'ВКЛ ✅' if u['best_pick'] else 'ВЫКЛ ⬜'}", "tg_best:"))
    if is_pro(uid):
        m.add(btn("🔍 Проверить юзернейм (PRO)", "check_username"))
    else:
        m.add(btn("🔒 Проверка юзернейма (PRO)", "need_pro"))
    m.add(btn("🔙 Назад", "menu"))
    text = "🔌 <b>Плагины</b>\n\n🏆 <b>Лучший ник</b> — выбирает самый красивый ник из пачки.\n\n🔍 <b>Проверка юзернейма</b> (только для PRO) — проверяет, свободен ли ник в Telegram."
    ui(chat_id, text, m, msg)

def process_check_username(message):
    if not message.text or message.text.startswith("/"): 
        bot.send_message(message.chat.id, "Отменено.", reply_markup=back_menu()); return
    uid = message.from_user.id
    if not is_pro(uid):
        bot.send_message(message.chat.id, "❌ Требуется PRO подписка.", reply_markup=back_menu()); return
    
    uname = message.text.strip().replace("@", "")
    bot.send_message(message.chat.id, f"⏳ Проверяю <code>{esc(uname)}</code>...")
    res = check_username_http(uname)
    
    m = types.InlineKeyboardMarkup()
    m.add(btn("🔍 Проверить еще", "check_username"))
    m.add(btn("🏠 Меню", "menu"))
    bot.send_message(message.chat.id, f"Юзернейм <code>@{esc(uname)}</code>: <b>{res}</b>", reply_markup=m)

def check_sub(user_id):
    try:
        member = bot.get_chat_member(CHANNEL, user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception as e:
        print("Sub check error:", e); return None

def show_sub(chat_id, uid, msg=None):
    u = get_user(uid); m = types.InlineKeyboardMarkup()
    if u["bonus_claimed"]: text = "✅ Ты уже получил бонус за подписку."
    else:
        m.add(btn("📢 Подписаться на канал", url=CHANNEL_URL)); m.add(btn("✅ Я подписался — проверить", "sub_check"))
        text = f"📢 <b>Бонус за подписку</b>\n\nПодпишись на канал и получи <b>{BONUS_REQUESTS} запросов</b> бесплатно!"
    m.add(btn("🏠 Главное меню", "menu")); ui(chat_id, text, m, msg)

def claim_bonus(chat_id, uid, msg):
    u = get_user(uid)
    if u["bonus_claimed"]: show_sub(chat_id, uid, msg); return None, False
    res = check_sub(uid)
    if res is None: return "Не удалось проверить подписку. Попробуй позже.", True
    if not res: return "Подписка не найдена.", True
    with lock: u["requests"] += BONUS_REQUESTS; u["bonus_claimed"] = True; save_db()
    m = types.InlineKeyboardMarkup(); m.add(btn("🎲 Генерировать", "gen")); m.add(btn("🏠 Меню", "menu"))
    ui(chat_id, f"🎉 <b>Спасибо за подписку!</b>\nНачислено <b>{BONUS_REQUESTS}</b> запросов.\n\n{bal_text(uid)}", m, msg)
    return None, False

def activate_promo(message):
    if not message.text or message.text.startswith("/"): bot.send_message(message.chat.id, "Отменено.", reply_markup=back_menu()); return
    uid = message.from_user.id; code = message.text.strip().upper()
    with lock:
        u = get_user(uid, message.from_user); promo = PROMOS.get(code)
        if promo is None: bot.send_message(message.chat.id, "❌ Промокод не найден.", reply_markup=back_menu()); return
        if code in u["used_promos"]: bot.send_message(message.chat.id, "❌ Ты уже использовал этот промокод.", reply_markup=back_menu()); return
        limit = int(promo["max_activations"])
        if limit > 0 and promo["activations"] >= limit: bot.send_message(message.chat.id, "❌ Лимит активаций исчерпан.", reply_markup=back_menu()); return
        amount = int(promo["amount"])
        if promo["reward"] == "requests": u["requests"] += amount; reward_text = f"{amount} запросов"
        elif promo["reward"] == "stars": u["stars"] += amount; reward_text = f"{amount} ⭐"
        else: bot.send_message(message.chat.id, "❌ Ошибка промокода.", reply_markup=back_menu()); return
        u["used_promos"].append(code); promo["activations"] += 1; save_db(); save_promos()
    bot.send_message(message.chat.id, f"🎉 <b>Промокод активирован!</b>\nПолучено: {reward_text}\n\n{bal_text(uid)}", reply_markup=main_after_pay())

def process_support(message):
    if not message.text or message.text.startswith("/"): bot.send_message(message.chat.id, "Отменено.", reply_markup=back_menu()); return
    user = message.from_user; uname = f"@{esc(user.username)}" if user.username else "без username"
    m = types.InlineKeyboardMarkup(); m.add(btn("↩️ Ответить", f"reply:{user.id}"))
    try:
        bot.send_message(ADMIN_ID, f"🆘 <b>Поддержка</b> от {uname}\nID: <code>{user.id}</code>\n\n{esc(message.text)}", reply_markup=m)
        bot.send_message(message.chat.id, "✅ Сообщение отправлено.", reply_markup=back_menu())
    except: bot.send_message(message.chat.id, "❌ Ошибка отправки.", reply_markup=back_menu())

def admin_reply(message, target):
    if not is_admin(message.from_user.id) or not message.text or message.text.startswith("/"): bot.send_message(message.chat.id, "Отменено."); return
    try:
        bot.send_message(int(target), f"💬 <b>Ответ поддержки:</b>\n\n{esc(message.text)}"); bot.send_message(message.chat.id, "✅ Отправлено.")
    except: bot.send_message(message.chat.id, "❌ Не удалось отправить.")

def main_after_pay():
    m = types.InlineKeyboardMarkup(); m.add(btn("🎲 Генерировать", "gen")); m.add(btn("🏠 Меню", "menu")); return m

# ============== АДМИН-ПАНЕЛЬ ==============
def admin_markup():
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(btn("➕ Запросы", "admin_requests"), btn("⭐ Звёзды", "admin_stars"))
    m.add(btn("👑 Выдать PRO", "admin_pro"), btn("🎟 Новый промокод", "admin_promo_new"))
    m.add(btn("📋 Промокоды", "admin_promos"), btn("📝 Промпт ИИ", "admin_prompt"))
    m.add(btn("🔎 Найти юзера", "admin_search"), btn("📢 Рассылка", "admin_broadcast"))
    m.add(btn("🔄 Сброс бонуса", "admin_reset_bonus"))
    m.add(btn("🏠 Главное меню", "menu")); return m

def admin_text():
    s = stats()
    return f"👑 <b>GOLD NICKS · Админ-панель</b>\n\n👥 Юзеров: <b>{s['users']}</b>\n💎 Запросов: <b>{s['requests']}</b>\n⭐ Звёзд: <b>{s['stars']}</b>\n🎲 Сгенерировано: <b>{s['generated']}</b>\n📢 Бонусов: <b>{s['bonus']}</b>\n💰 Оплачено Stars: <b>{s['paid']}</b>\n🎟 Промокодов: <b>{s['promos']}</b>\n\n<i>Для админа нет лимитов.</i>"

def find_uid(token):
    token = token.strip()
    if token.isdigit(): return token
    if token.startswith("@"):
        name = token[1:].lower()
        with lock:
            for uid, u in DB.items():
                if u.get("username") == name: return uid
    return None

def admin_action(call):
    cmd = call.data.split(":")[0]; chat_id = call.message.chat.id; msg = call.message
    
    if cmd == "admin": ui(chat_id, admin_text(), admin_markup(), msg)
    elif cmd in ("admin_requests", "admin_stars"):
        field = "requests" if cmd == "admin_requests" else "stars"; label = "запросов" if field == "requests" else "звёзд"
        m = bot.send_message(chat_id, f"Отправь <b>ID</b> и количество {label} через пробел.\nПример: <code>123456789 500</code>")
        bot.register_next_step_handler(m, give_balance, field)
    elif cmd == "admin_pro":
        m = bot.send_message(chat_id, "Отправь <b>ID</b> (или @username) и количество <b>дней</b> через пробел.\nПример: <code>123456789 30</code>")
        bot.register_next_step_handler(m, give_pro)
    elif cmd == "admin_promo_new":
        m = bot.send_message(chat_id, "Формат: <code>КОД ТИП КОЛИЧЕСТВО ЛИМИТ</code>\nТип: <code>requests</code> или <code>stars</code>\nЛимит <code>0</code> = безлимит.\nПример: <code>GOLD2026 requests 50 0</code>")
        bot.register_next_step_handler(m, create_promo)
    elif cmd == "admin_promos":
        with lock: items = list(PROMOS.items())[:40]
        mk = types.InlineKeyboardMarkup(); lines = ["📋 <b>Промокоды</b>\n"]
        if not items: lines.append("Пусто.")
        for code, p in items:
            lim = "∞" if int(p["max_activations"]) == 0 else p["max_activations"]; lines.append(f"<code>{esc(code)}</code> — {p['amount']} {p['reward']} · {p['activations']}/{lim}")
            mk.add(btn(f"🗑 Удалить {code}", f"admin_delpromo:{code}"))
        mk.add(btn("🔙 Назад", "admin")); ui(chat_id, "\n".join(lines), mk, msg)
    elif cmd == "admin_delpromo":
        code = call.data.split(":", 1)[1]
        with lock: PROMOS.pop(code, None); save_promos()
        call.data = "admin_promos"; admin_action(call); return "Удалено", False
    elif cmd == "admin_prompt":
        prompt = get_settings()["prompt"]; mk = types.InlineKeyboardMarkup()
        mk.add(btn("✏️ Изменить", "admin_edit_prompt"), btn("♻️ Сбросить", "admin_reset_prompt")); mk.add(btn("🔙 Назад", "admin"))
        ui(chat_id, f"📝 <b>Промпт ИИ</b>\n\n<pre>{esc(prompt[:3500])}</pre>", mk, msg)
    elif cmd == "admin_edit_prompt":
        m = bot.send_message(chat_id, "Отправь новый системный промпт:"); bot.register_next_step_handler(m, edit_prompt)
    elif cmd == "admin_reset_prompt":
        write_json(SETTINGS_FILE, {"prompt": DEFAULT_PROMPT}); return "Промпт сброшен", False
    elif cmd == "admin_search":
        m = bot.send_message(chat_id, "Введи ID или @username:"); bot.register_next_step_handler(m, search_user)
    elif cmd == "admin_broadcast":
        m = bot.send_message(chat_id, "Отправь текст рассылки:"); bot.register_next_step_handler(m, broadcast)
    elif cmd == "admin_reset_bonus":
        m = bot.send_message(chat_id, "Введи ID или @username для сброса бонуса:"); bot.register_next_step_handler(m, reset_bonus)
    elif cmd == "reply":
        target = call.data.split(":")[1]; m = bot.send_message(chat_id, f"Ответ для <code>{esc(target)}</code>:"); bot.register_next_step_handler(m, admin_reply, target)
    return None

def give_balance(message, field):
    if not is_admin(message.from_user.id) or not message.text: return
    try:
        who, amount = message.text.split(); amount = int(amount); uid = find_uid(who)
        if uid is None: bot.send_message(message.chat.id, "❌ Юзер не найден."); return
        with lock: u = get_user(uid); u[field] = max(0, u[field] + amount); save_db(); new_val = u[field]
        bot.send_message(message.chat.id, f"✅ Баланс ({field}) у <code>{uid}</code>: <b>{new_val}</b>")
        if amount > 0:
            try: bot.send_message(int(uid), f"🎁 Админ начислил <b>{amount}</b> {'запросов' if field == 'requests' else '⭐'}.\n\n{bal_text(uid)}")
            except: pass
    except: bot.send_message(message.chat.id, "❌ Ошибка. Пример: <code>123456789 500</code>")

def give_pro(message):
    if not is_admin(message.from_user.id) or not message.text: return
    try:
        who, days = message.text.split(); days = int(days); uid = find_uid(who)
        if uid is None: bot.send_message(message.chat.id, "❌ Юзер не найден."); return
        with lock:
            u = get_user(uid)
            now = time.time()
            if u["pro_until"] > now:
                u["pro_until"] += days * 86400
            else:
                u["pro_until"] = now + days * 86400
                u["requests"] += PRO_REQUESTS # Начисляем запросы при первой выдаче
            save_db()
            until_str = datetime.fromtimestamp(u['pro_until']).strftime('%d.%m.%Y')
        bot.send_message(message.chat.id, f"✅ PRO выдан юзеру <code>{uid}</code> на {days} дней (до {until_str}).")
        try: bot.send_message(int(uid), f"🎉 Админ выдал тебе <b>PRO подписку</b> на {days} дней!\n\n{bal_text(uid)}")
        except: pass
    except: bot.send_message(message.chat.id, "❌ Ошибка. Пример: <code>123456789 30</code>")

def create_promo(message):
    if not is_admin(message.from_user.id) or not message.text: return
    try:
        code, reward, amount, limit = message.text.split(); code = code.upper(); reward = reward.lower(); amount = int(amount); limit = int(limit)
        if reward not in ("requests", "stars") or amount < 1 or limit < 0 or len(code) > 40: raise ValueError()
        with lock:
            if code in PROMOS: bot.send_message(message.chat.id, "❌ Уже существует."); return
            PROMOS[code] = {"reward": reward, "amount": amount, "max_activations": limit, "activations": 0}; save_promos()
        lim = "∞" if limit == 0 else limit; bot.send_message(message.chat.id, f"🎉 Создан: <code>{esc(code)}</code> — {amount} {reward} (лимит {lim})")
    except: bot.send_message(message.chat.id, "❌ Ошибка. Пример: <code>GOLD2026 requests 50 0</code>")

def edit_prompt(message):
    if not is_admin(message.from_user.id): return
    if not message.text: bot.send_message(message.chat.id, "❌ Нужен текст."); return
    write_json(SETTINGS_FILE, {"prompt": message.text}); bot.send_message(message.chat.id, "✅ Промпт обновлён.")

def search_user(message):
    if not is_admin(message.from_user.id) or not message.text: return
    uid = find_uid(message.text)
    with lock:
        u = DB.get(uid) if uid else None
        if u is None: bot.send_message(message.chat.id, "❌ Не найден."); return
        uname = f"@{esc(u['username'])}" if u["username"] else "—"
        pro = "Нет"
        if u.get("pro_until", 0) > time.time():
            pro = datetime.fromtimestamp(u['pro_until']).strftime('%d.%m.%Y')
        bot.send_message(message.chat.id, f"👤 <b>{esc(u['name'] or '—')}</b> {uname}\n🆔 <code>{uid}</code>\n\n💎 Запросы: <b>{u['requests']}</b>\n⭐ Звёзды: <b>{u['stars']}</b>\n👑 PRO до: <b>{pro}</b>\n🎲 Сгенерировано: <b>{u['generated']}</b>\n📢 Бонус: <b>{'Да' if u['bonus_claimed'] else 'Нет'}</b>\n🎟 Промокодов: <b>{len(u['used_promos'])}</b>\n🤝 Рефералов: <b>{u['referrals']}</b>")

def reset_bonus(message):
    if not is_admin(message.from_user.id) or not message.text: return
    uid = find_uid(message.text)
    if uid is None: bot.send_message(message.chat.id, "❌ Не найден."); return
    with lock: get_user(uid)["bonus_claimed"] = False; save_db()
    bot.send_message(message.chat.id, "✅ Бонус сброшен.")

def broadcast(message):
    if not is_admin(message.from_user.id): return
    if not message.text: bot.send_message(message.chat.id, "❌ Нужен текст."); return
    try: bot.send_message(message.chat.id, message.text)
    except Exception as e: bot.send_message(message.chat.id, f"❌ Ошибка HTML: {esc(str(e))[:200]}"); return
    text = message.text
    with lock: ids = list(DB.keys())
    def job():
        ok = 0
        for uid in ids:
            try: bot.send_message(int(uid), text); ok += 1
            except: pass
            time.sleep(0.05)
        bot.send_message(ADMIN_ID, f"📢 Рассылка завершена.\nДоставлено: <b>{ok}</b> из {len(ids)}")
    threading.Thread(target=job, daemon=True).start(); bot.send_message(message.chat.id, f"📢 Запущена ({len(ids)} юзеров).")

# ============== CALLBACK-РОУТЕР ==============
def route(call):
    uid = call.from_user.id; chat_id = call.message.chat.id; msg = call.message
    get_user(uid, call.from_user); p = call.data.split(":"); cmd = p[0]
    
    if cmd == "admin" or cmd.startswith("admin_") or cmd == "reply":
        if not is_admin(uid): return "Нет доступа!", True
        return admin_action(call)
        
    if cmd == "menu": show_menu(chat_id, uid, msg)
    elif cmd == "gen": show_types(chat_id, uid, msg)
    elif cmd == "type": show_qty(chat_id, uid, p[1], msg)
    elif cmd == "qty":
        limit = ADMIN_MAX_BATCH if is_admin(uid) else MAX_BATCH
        m = bot.send_message(chat_id, f"✏️ Отправь количество ников (1–{limit}) или /cancel:"); bot.register_next_step_handler(m, custom_qty, p[1])
    elif cmd == "go":
        kind, n = p[1], int(p[2])
        if kind not in KINDS: return None
        if not start_generation(chat_id, uid, kind, n, msg): return "⏳ Подожди, генерация идёт", True
    elif cmd == "tg_best":
        u = get_user(uid)
        with lock: u["best_pick"] = not u["best_pick"]; save_db()
        kind = p[1] if len(p) > 1 else ""
        if kind in KINDS and "Сколько ников" in (msg.text or ""): show_qty(chat_id, uid, kind, msg)
        elif kind == "": show_plugins(chat_id, uid, msg)
        elif "Сколько ников" in (msg.text or ""): show_qty(chat_id, uid, kind, msg)
        else:
            try:
                mk = msg.reply_markup
                for row in mk.keyboard:
                    for b in row:
                        if b.callback_data and b.callback_data.startswith("tg_best:"): b.text = f"🏆 Лучший: {'вкл' if u['best_pick'] else 'выкл'}"
                bot.edit_message_reply_markup(chat_id, msg.message_id, reply_markup=mk)
            except: pass
        return f"Плагин «Лучший ник»: {'вкл' if u['best_pick'] else 'выкл'}", False
    elif cmd == "plug": show_plugins(chat_id, uid, msg)
    elif cmd == "check_username":
        if not is_pro(uid): return "❌ Требуется PRO", True
        m = bot.send_message(chat_id, "🔍 Отправь юзернейм для проверки (без @):"); bot.register_next_step_handler(m, process_check_username)
    elif cmd == "need_pro":
        return "❌ Эта функция доступна только с PRO-подпиской!", True
    elif cmd == "shop": show_shop(chat_id, uid, msg)
    elif cmd == "buy_pro" or cmd == "buy":
        if cmd == "buy_pro":
            show_buy_options(chat_id, uid, "pro", 1, msg)
        else:
            n = int(p[1])
            if n not in PACKS: return None
            show_buy_options(chat_id, uid, "pack", n, msg)
            
    elif cmd == "pay_demo":
        item_type = p[1]; value = int(p[2]); u = get_user(uid)
        price = PRO_PRICE if item_type == "pro" else value * STARS_PER_REQUEST
        
        if u["stars"] < price: return "❌ Недостаточно демо-звезд!", True
        
        with lock: u["stars"] -= price
        if item_type == "pro":
            now = time.time()
            if u["pro_until"] > now: u["pro_until"] += PRO_DAYS * 86400
            else: u["pro_until"] = now + PRO_DAYS * 86400; u["requests"] += PRO_REQUESTS
            text = f"🎉 <b>PRO подписка активирована!</b>\nСписано {price} демо-⭐."
        else:
            u["requests"] += value
            text = f"🎉 <b>Куплено {value} запросов!</b>\nСписано {price} демо-⭐."
        save_db()
        ui(chat_id, f"{text}\n\n{bal_text(uid)}", main_after_pay(), msg)
        
    elif cmd == "pay_tg":
        item_type = p[1]; value = int(p[2])
        price = PRO_PRICE if item_type == "pro" else value * STARS_PER_REQUEST
        title = "PRO подписка" if item_type == "pro" else f"{value} запросов"
        bot.send_invoice(
            chat_id=chat_id, title=title, description=title,
            invoice_payload=f"tgpay_{item_type}_{value}", provider_token="", currency="XTR",
            prices=[types.LabeledPrice(label=title, amount=price)]
        )
        
    elif cmd == "profile": show_profile(chat_id, uid, msg)
    elif cmd == "promo":
        m = bot.send_message(chat_id, "🎁 Отправь промокод (или /cancel):"); bot.register_next_step_handler(m, activate_promo)
    elif cmd == "support":
        m = bot.send_message(chat_id, "🆘 Напиши сообщение для поддержки (или /cancel):"); bot.register_next_step_handler(m, process_support)
    elif cmd == "sub": show_sub(chat_id, uid, msg)
    elif cmd == "sub_check": return claim_bonus(chat_id, uid, msg)
    return None

@bot.callback_query_handler(func=lambda c: True)
def on_callback(call):
    toast, alert = None, False
    try:
        res = route(call)
        if res: toast, alert = res
    except Exception as e: print("Callback error:", repr(e), call.data)
    finally:
        try: bot.answer_callback_query(call.id, toast, show_alert=alert)
        except: pass

@bot.pre_checkout_query_handler(func=lambda q: True)
def checkout(query):
    try:
        parts = query.invoice_payload.split("_")
        if parts[0] == "tgpay" and parts[1] in ("pro", "pack"):
            bot.answer_pre_checkout_query(query.id, ok=True)
        else:
            bot.answer_pre_checkout_query(query.id, ok=False, error_message="Ошибка товара.")
    except:
        bot.answer_pre_checkout_query(query.id, ok=False, error_message="Ошибка.")

@bot.message_handler(content_types=["successful_payment"])
def got_payment(message):
    p = message.successful_payment
    parts = p.invoice_payload.split("_")
    if len(parts) != 3 or parts[0] != "tgpay": return
    
    item_type, value = parts[1], int(parts[2])
    expected_price = PRO_PRICE if item_type == "pro" else value * STARS_PER_REQUEST
    
    if p.currency != "XTR" or p.total_amount != expected_price: return

    uid = message.from_user.id
    with lock:
        cid = p.telegram_payment_charge_id
        if cid in PAY["charges"]: return
        PAY["charges"].append(cid); PAY["stars"] += p.total_amount; save_pay()
        u = get_user(uid, message.from_user)
        
        if item_type == "pro":
            now = time.time()
            if u["pro_until"] > now: u["pro_until"] += PRO_DAYS * 86400
            else: u["pro_until"] = now + PRO_DAYS * 86400; u["requests"] += PRO_REQUESTS
            text = f"✅ <b>PRO подписка оплачена!</b>"
        else:
            u["requests"] += value
            text = f"✅ <b>Оплачено {value} запросов!</b>"
        save_db()

    bot.send_message(message.chat.id, f"{text}\n\n{bal_text(uid)}", reply_markup=main_after_pay())
    try: bot.send_message(ADMIN_ID, f"💰 Оплата TG Stars: {expected_price}⭐ ({item_type}) от <code>{uid}</code>")
    except: pass

# ============== КОМАНДЫ ==============
@bot.message_handler(commands=["start", "menu"])
def cmd_start(message):
    get_user(message.from_user.id, message.from_user)
    bot.clear_step_handler_by_chat_id(message.chat.id)
    
    if len(message.text.split()) > 1:
        arg = message.text.split()[1]
        if arg.startswith("ref_"):
            referrer_id = arg.split("_")[1]
            uid = str(message.from_user.id)
            with lock:
                u = get_user(uid, message.from_user)
                if u.get("referred_by") is None and referrer_id != uid:
                    ref_u = DB.get(referrer_id)
                    if ref_u:
                        u["referred_by"] = referrer_id
                        u["requests"] += REF_REWARD
                        ref_u["requests"] += REF_REWARD
                        ref_u["referrals"] += 1
                        save_db()
                        try: bot.send_message(int(referrer_id), f"🎉 По твоей ссылке пришел друг! Тебе начислено <b>{REF_REWARD}</b> запросов.")
                        except: pass
    show_menu(message.chat.id, message.from_user.id)

@bot.message_handler(commands=["admin"])
def cmd_admin(message):
    if not is_admin(message.from_user.id): bot.send_message(message.chat.id, "⛔ Доступ запрещён."); return
    bot.send_message(message.chat.id, admin_text(), reply_markup=admin_markup())

@bot.message_handler(commands=["cancel"])
def cmd_cancel(message):
    bot.clear_step_handler_by_chat_id(message.chat.id); bot.send_message(message.chat.id, "Действие отменено.", reply_markup=back_menu())

@bot.message_handler(func=lambda m: True, content_types=["text"])
def fallback(message):
    get_user(message.from_user.id, message.from_user); show_menu(message.chat.id, message.from_user.id)

# ============== ВЕБ-СЕРВЕР ДЛЯ RENDER ==============
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers(); self.wfile.write(b"GOLD NICKS bot is running")
    def do_HEAD(self): self.send_response(200); self.end_headers()
    def log_message(self, *args): pass

def start_health_server():
    port = int(os.getenv("PORT", "10000")); server = HTTPServer(("0.0.0.0", port), HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start(); print(f"[!] Health server on port {port}")

# ============== ЗАПУСК ==============
if __name__ == "__main__":
    if not BOT_TOKEN or not GROQ_API_KEY: raise SystemExit("Не заданы BOT_TOKEN или GROQ_API_KEY")
    init_storage(); start_health_server(); print("[!] GOLD NICKS запущен!")
    while True:
        try: bot.infinity_polling(timeout=60, long_polling_timeout=60, skip_pending=True)
        except Exception as e: print("Polling error:", e); time.sleep(5)
