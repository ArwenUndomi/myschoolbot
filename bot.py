# -*- coding: utf-8 -*-
import telebot
from telebot import types
import sqlite3
import threading
import time
from datetime import datetime, timedelta

# ============================================================
# НАСТРОЙКИ
# ============================================================

BOT_TOKEN = "8708843409:AAHmli1QhCVfESy-MSgvi1sDGYl-rvm7rcM"
bot = telebot.TeleBot(BOT_TOKEN)

SUBJECTS = [
    "Русский язык", "Математика", "История", "Биология",
    "География", "Английский язык", "Физика", "Химия",
    "Литература", "Информатика", "Другое",
]

QUICK_TIMES = ["08:00", "12:00", "16:00", "19:00", "21:00"]

db_lock = threading.Lock()

# ============================================================
# БАЗА ДАННЫХ
# ============================================================
conn = sqlite3.connect("cards_bot.db", check_same_thread=False)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    class_name TEXT,
    group_type TEXT,
    created_at TEXT,
    notify_time TEXT DEFAULT '16:00',
    notify_enabled INTEGER DEFAULT 1,
    last_notified_date TEXT DEFAULT ''
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS cards (
    card_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    subject TEXT DEFAULT 'Другое',
    question TEXT,
    answer TEXT,
    interval REAL DEFAULT 1,
    ease REAL DEFAULT 2.5,
    correct INTEGER DEFAULT 0,
    wrong INTEGER DEFAULT 0,
    next_review TEXT,
    last_shown TEXT,
    is_archived INTEGER DEFAULT 0
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS answers_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    card_id INTEGER,
    correct INTEGER,
    answered_at TEXT
)
""")
conn.commit()

for alter in [
    "ALTER TABLE cards ADD COLUMN subject TEXT DEFAULT 'Другое'",
    "ALTER TABLE cards ADD COLUMN topic TEXT DEFAULT ''",
    "ALTER TABLE users ADD COLUMN notify_time TEXT DEFAULT '16:00'",
    "ALTER TABLE users ADD COLUMN notify_enabled INTEGER DEFAULT 1",
    "ALTER TABLE users ADD COLUMN last_notified_date TEXT DEFAULT ''",
]:
    try:
        with db_lock:
            cursor.execute(alter)
            conn.commit()
    except sqlite3.OperationalError:
        pass

# ============================================================
# СОСТОЯНИЯ
# ============================================================
user_state = {}

# ============================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ============================================================
def esc(text):
    """Экранирует спецсимволы Markdown, чтобы бот не падал."""
    if text is None:
        return ""
    text = str(text)
    for ch in ["_", "*", "[", "]", "`"]:
        text = text.replace(ch, "\\" + ch)
    return text


def get_user(user_id):
    with db_lock:
        cursor.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        return cursor.fetchone()


def create_user(user_id, username, class_name, group_type):
    with db_lock:
        cursor.execute(
            "INSERT OR REPLACE INTO users "
            "(user_id, username, class_name, group_type, created_at, notify_time, notify_enabled, last_notified_date) "
            "VALUES (?, ?, ?, ?, ?, '16:00', 1, '')",
            (user_id, username, class_name, group_type, datetime.now().isoformat()),
        )
        conn.commit()


def get_due_cards(user_id, subject=None, limit=1):
    today = datetime.now().date().isoformat()
    with db_lock:
        if subject and subject != "Все предметы":
            cursor.execute("""
                SELECT card_id, subject, question, answer, interval, ease, correct, wrong, next_review
                FROM cards
                WHERE user_id = ? AND is_archived = 0 AND subject = ?
                  AND (next_review IS NULL OR next_review <= ?)
ORDER BY
                    CASE WHEN wrong > correct THEN 0 ELSE 1 END,
                    (CAST(wrong AS FLOAT) / (correct + wrong + 1)) DESC,
                    next_review ASC
                LIMIT ?
            """, (user_id, subject, today, limit))
        else:
            cursor.execute("""
                SELECT card_id, subject, question, answer, interval, ease, correct, wrong, next_review
                FROM cards
                WHERE user_id = ? AND is_archived = 0
                  AND (next_review IS NULL OR next_review <= ?)
                ORDER BY
                    CASE WHEN wrong > correct THEN 0 ELSE 1 END,
                    (CAST(wrong AS FLOAT) / (correct + wrong + 1)) DESC,
                    next_review ASC
                LIMIT ?
            """, (user_id, today, limit))
        return cursor.fetchall()


def count_due(user_id, subject=None):
    today = datetime.now().date().isoformat()
    with db_lock:
        if subject and subject != "Все предметы":
            cursor.execute("""
                SELECT COUNT(*) FROM cards
                WHERE user_id = ? AND is_archived = 0 AND subject = ?
                  AND (next_review IS NULL OR next_review <= ?)
            """, (user_id, subject, today))
        else:
            cursor.execute("""
                SELECT COUNT(*) FROM cards
                WHERE user_id = ? AND is_archived = 0
                  AND (next_review IS NULL OR next_review <= ?)
            """, (user_id, today))
        return cursor.fetchone()[0]


def count_all(user_id, subject=None):
    with db_lock:
        if subject and subject != "Все предметы":
            cursor.execute(
                "SELECT COUNT(*) FROM cards WHERE user_id = ? AND is_archived = 0 AND subject = ?",
                (user_id, subject))
        else:
            cursor.execute(
                "SELECT COUNT(*) FROM cards WHERE user_id = ? AND is_archived = 0",
                (user_id,))
        return cursor.fetchone()[0]


def list_user_subjects(user_id):
    with db_lock:
        cursor.execute("""
            SELECT subject, COUNT(*) FROM cards
            WHERE user_id = ? AND is_archived = 0
            GROUP BY subject ORDER BY subject
        """, (user_id,))
        return cursor.fetchall()


def subjects_due_breakdown(user_id):
    today = datetime.now().date().isoformat()
    with db_lock:
        cursor.execute("""
            SELECT subject, COUNT(*) FROM cards
            WHERE user_id = ? AND is_archived = 0
              AND (next_review IS NULL OR next_review <= ?)
            GROUP BY subject
            ORDER BY COUNT(*) DESC
        """, (user_id, today))
        return cursor.fetchall()


def update_card_after_answer(card_id, correct, user_id, group_type):
    with db_lock:
        cursor.execute(
            "SELECT interval, ease, correct, wrong FROM cards WHERE card_id = ?",
            (card_id,))
        interval, ease, c_count, w_count = cursor.fetchone()
        today = datetime.now()

        if correct:
            if c_count == 0:
                new_interval = 1
            elif c_count == 1:
                new_interval = 3
            else:
                new_interval = max(1, round(interval * ease))
            new_ease = min(2.5, ease + 0.1)
            c_count += 1
        else:
            new_interval = 1
            new_ease = max(1.3, ease - 0.2)
            w_count += 1

        if group_type == "adaptive" and w_count > 0:
            ratio = w_count / (c_count + w_count)
            if ratio > 0.4:
                new_interval = max(1, round(new_interval * 0.5))

        next_review = (today + timedelta(days=new_interval)).date().isoformat()

        cursor.execute("""
            UPDATE cards
            SET interval = ?, ease = ?, correct = ?, wrong = ?, next_review = ?, last_shown = ?
            WHERE card_id = ?
        """, (new_interval, new_ease, c_count, w_count, next_review, today.isoformat(), card_id))
        cursor.execute("""
            INSERT INTO answers_log (user_id, card_id, correct, answered_at)
            VALUES (?, ?, ?, ?)
        """, (user_id, card_id, int(correct), today.isoformat()))
        conn.commit()

        if c_count >= 5 and new_interval >= 30:
            cursor.execute("UPDATE cards SET is_archived = 1 WHERE card_id = ?", (card_id,))
            conn.commit()
            return True
        return False


# ============================================================
# ФОНОВЫЙ ПОТОК УВЕДОМЛЕНИЙ
# ============================================================
def notification_loop():
    """Каждую минуту проверяем, кому пора отправить уведомление."""
    print("Поток уведомлений запущен.")
    while True:
        try:
            now = datetime.now() + timedelta(hours=4)
            current_hm = now.strftime("%H:%M")
            today = now.date().isoformat()

            with db_lock:
                cursor.execute("""
                    SELECT user_id, notify_time, notify_enabled, last_notified_date
                    FROM users WHERE notify_enabled = 1
                """)
                users = cursor.fetchall()

            for user_id, ntime, enabled, last_date in users:
                if ntime <= current_hm and last_date != today:
                    due = count_due(user_id)
                    if due > 0:
                        send_reminder(user_id, due)
                    with db_lock:
                        cursor.execute(
                            "UPDATE users SET last_notified_date = ? WHERE user_id = ?",
                            (today, user_id),
                        )
                        conn.commit()

            time.sleep(60)
        except Exception as e:
            print("Ошибка в потоке уведомлений:", e)
            time.sleep(60)


def send_reminder(user_id, due):
    breakdown = subjects_due_breakdown(user_id)
    lines = "\n".join([f"• {esc(subj)}: {cnt}" for subj, cnt in breakdown[:6]])

    text = (
        f"🔔 *Пора повторить карточки!*\n\n"
        f"Сегодня к повторению: *{due}* шт.\n\n"
        f"По предметам:\n{lines}\n\n"
        f"Нажми «Учить», чтобы начать."
    )

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton(text="Учить сейчас", callback_data="notify_study"))

    try:
        bot.send_message(user_id, text, parse_mode="Markdown", reply_markup=kb)
    except Exception as e:
        print(f"Не удалось отправить уведомление {user_id}: {e}")


@bot.callback_query_handler(func=lambda call: call.data == "notify_study")
def notify_study_button(call):
    bot.answer_callback_query(call.id, "Открываю...")
    user_id = call.from_user.id
    if count_all(user_id) == 0:
        bot.send_message(user_id, "У тебя нет карточек. Добавь первую")
        return
    kb = study_subjects_keyboard(user_id)
    if not kb:
        bot.send_message(user_id, "Пока нечего учить.")
        return
    user_state[user_id] = {"state": "choosing_study_subject"}
    bot.send_message(user_id, "*Какой предмет будем учить?*",
                     parse_mode="Markdown", reply_markup=kb)


# ============================================================
# КЛАВИАТУРЫ
# ============================================================
def main_menu():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("Добавить карточку", "Учить")
    kb.row("Моя статистика", "Мои карточки")
    kb.row("Уведомления", "Удаление карточки")
    kb.row("Помощь")
    return kb


def subjects_keyboard(prefix):
    kb = types.InlineKeyboardMarkup(row_width=2)
    buttons = [
        types.InlineKeyboardButton(text=s, callback_data=f"{prefix}|{s}")
        for s in SUBJECTS
    ]
    kb.add(*buttons)
    return kb

def study_subjects_keyboard(user_id):
    subjects = list_user_subjects(user_id)
    if not subjects:
        return None
    kb = types.InlineKeyboardMarkup(row_width=2)
    for subj, cnt in subjects:
        kb.add(types.InlineKeyboardButton(
            text=f"{subj} ({cnt})", callback_data=f"study|{subj}"))
    kb.add(types.InlineKeyboardButton(text="Все предметы", callback_data="study|Все предметы"))
    return kb
def answer_keyboard():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("Знаю", callback_data="ans|1"),
        types.InlineKeyboardButton("Не знаю", callback_data="ans|0"),
    )
    return kb


def notifications_keyboard(user):
    _, _, _, _, _, ntime, enabled, _ = user
    kb = types.InlineKeyboardMarkup(row_width=2)

    toggle_text = "Выключить уведомления" if enabled else "🔔 Включить уведомления"
    kb.add(types.InlineKeyboardButton(text=toggle_text, callback_data="notif|toggle"))

    for t in QUICK_TIMES:
        mark = " (выбрано)" if t == ntime else ""
        kb.add(types.InlineKeyboardButton(text=f"{t}{mark}", callback_data=f"notif|set|{t}"))

    kb.add(types.InlineKeyboardButton(text="Своё время", callback_data="notif|manual"))
    return kb


# ============================================================
# КОМАНДЫ
# ============================================================
@bot.message_handler(commands=["start"])
def cmd_start(message):
    user_id = message.from_user.id
    if get_user(user_id):
        bot.send_message(user_id, "С возвращением! Выбирай действие:", reply_markup=main_menu())
        return

    bot.send_message(
        user_id,
        "Привет! Я — *Telegram-бот для запоминания школьных тем. Школьный проект*.\n\n"
        "Помогаю учить темы с помощью карточек. Ты можешь добавлять свои вопросы и ответы,"
        "а я сам буду напоминать, когда пора повторить.\n\n"
        "Как тебя зовут и в каком ты классе? Напиши так:\nИмя, 8А",
        parse_mode="Markdown",
    )
    user_state[user_id] = "waiting_name"


@bot.message_handler(func=lambda m: user_state.get(m.from_user.id) == "waiting_name")
def got_name(message):
    user_id = message.from_user.id
    text = message.text.strip()
    if "," not in text:
        bot.send_message(user_id, "Формат: Имя, 8А", parse_mode="Markdown")
        return

    username, class_name = [x.strip() for x in text.split(",", 1)]
    group_type = "adaptive" if class_name[0].upper() < "N" else "cram"

    create_user(user_id, username, class_name, group_type)
    user_state[user_id] = None

    bot.send_message(
        user_id,
        f"Отлично, {esc(username)} из {esc(class_name)}! \n\n"
        "Я буду присылать напоминание в *16:00*, если есть что повторить.\n"
        "Изменить время можно в меню «🔔 Уведомления».",
        parse_mode="Markdown",
        reply_markup=main_menu(),
    )


@bot.message_handler(func=lambda m: m.text == "Помощь")
def help_cmd(message):
    help_text = (
        "*Инструкция по работе с ботом*\n\n"
        "Этот бот помогает запоминать школьные темы с помощью карточек и метода интервального повторения.\n\n"
        "*1. Как начать?*\n"
        "При первом запуске напишите боту ваше имя и класс (например: Саша, 8А).\n\n"
        "*2. Как добавить карточку?*\n"
        "Нажмите «Добавить карточку» -> выберите предмет -> укажите тему (или поставьте -, если не хотите делить на темы) -> напишите вопрос -> напишите ответ.\n\n"
        "*3. Как учить?*\n"
        "Нажмите «Учить» -> выберите предмет. Бот покажет вопрос. Вспомните ответ в уме и нажмите «Знаю» или «Не знаю».\n"
        "Как это работает: если вы ответили «Не знаю», карточка вернется быстрее. Если «Знаю» - бот покажет ее позже (через 3, 7, 14 дней). Так вы не забудете материал.\n\n"
        "*4. Мои карточки*\n"
        "Здесь можно посмотреть все ваши активные карточки по предметам.\n\n"
        "*5. Моя статистика*\n"
        "Показывает, сколько карточек вы создали, сколько выучили (ушло в архив) и вашу точность ответов.\n\n"
        "*6. Уведомления*\n"
        "Нажмите «Уведомления», чтобы настроить время напоминаний. Бот будет присылать сообщение, только если есть карточки, которые пора повторить.\n\n"
        "*7. Удаление карточки*\n"
        "Если вы ошиблись при вводе, нажмите эту кнопку и выберите ненужную карточку из списка последних 10.\n\n"
        "Совет: Занимайтесь по 5-10 минут каждый день, и через неделю вы удивитесь, как много запомнили!"
    )

    bot.send_message(message.chat.id, help_text, parse_mode="Markdown")


# ============================================================
# УВЕДОМЛЕНИЯ — НАСТРОЙКИ
# ============================================================
@bot.message_handler(func=lambda m: m.text == "Уведомления")
def notifications_menu(message):
    user_id = message.from_user.id
    user = get_user(user_id)
    if not user:
        bot.send_message(user_id, "Сначала /start")
        return

    _, _, _, _, _, ntime, enabled, _ = user
    status = "включены" if enabled else "выключены"
    bot.send_message(
        user_id,
        f"🔔 *Уведомления:* {status}\n"
        f"Время напоминания: *{esc(ntime)}*\n\n"
        f"Бот пришлёт сообщение, только если есть карточки к повторению.",
        parse_mode="Markdown",
        reply_markup=notifications_keyboard(user),
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("notif|"))
def notif_handler(call):
    user_id = call.from_user.id
    parts = call.data.split("|")

    user = get_user(user_id)
    if not user:
        bot.answer_callback_query(call.id, "Напиши /start")
        return

    if parts[1] == "toggle":
        new_val = 0 if user[6] else 1
        with db_lock:
            cursor.execute("UPDATE users SET notify_enabled = ? WHERE user_id = ?", (new_val, user_id))
            conn.commit()
        bot.answer_callback_query(call.id, "Готово!")

    elif parts[1] == "set":
        new_time = parts[2]
        with db_lock:
            cursor.execute("UPDATE users SET notify_time = ? WHERE user_id = ?", (new_time, user_id))
            conn.commit()
        bot.answer_callback_query(call.id, f"Время: {new_time}")

    elif parts[1] == "manual":
        user_state[user_id] = "waiting_notify_time"
        bot.answer_callback_query(call.id)
        bot.send_message(
            user_id,
            "Напиши время в формате ЧЧ:ММ (например, 17:30).",
            parse_mode="Markdown",
        )
        return

    user = get_user(user_id)
    _, _, _, _, _, ntime, enabled, _ = user
    status = "включены" if enabled else "выключены 🔕"

    try:
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text=f"🔔 *Уведомления:* {status}\n Время напоминания: *{esc(ntime)}*",
            parse_mode="Markdown",
            reply_markup=notifications_keyboard(user),
        )
    except Exception as e:
        print("Не удалось обновить сообщение настроек:", e)


@bot.message_handler(func=lambda m: user_state.get(m.from_user.id) == "waiting_notify_time")
def got_notify_time(message):
    user_id = message.from_user.id
    text = message.text.strip()

    try:
        hh, mm = text.split(":")
        hh, mm = int(hh), int(mm)
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError
        new_time = f"{hh:02d}:{mm:02d}"
    except Exception:
        bot.send_message(user_id, "Неверный формат. Напиши так: 17:30", parse_mode="Markdown")
        return

    with db_lock:
        cursor.execute("UPDATE users SET notify_time = ? WHERE user_id = ?", (new_time, user_id))
        conn.commit()
    user_state[user_id] = None

    bot.send_message(user_id, f"Время уведомлений сохранено: *{new_time}*",
                     parse_mode="Markdown", reply_markup=main_menu())


# ============================================================
# ДОБАВЛЕНИЕ КАРТОЧКИ
# ============================================================
@bot.message_handler(func=lambda m: m.text == "Добавить карточку")
def add_card(message):
    user_id = message.from_user.id
    if not get_user(user_id):
        bot.send_message(user_id, "Сначала напиши /start")
        return
    user_state[user_id] = {"state": "adding_subject"}
    bot.send_message(user_id, "*Выбери предмет для карточки:*",
                     parse_mode="Markdown", reply_markup=subjects_keyboard("add"))


@bot.callback_query_handler(func=lambda call: call.data.startswith("add|"))
def chose_subject_for_card(call):
    user_id = call.from_user.id
    subject = call.data.split("|", 1)[1]
    user_state[user_id] = {"state": "adding_topic", "subject": subject}
    bot.edit_message_text(
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        text=f"📚 Предмет: *{esc(subject)}*\n\nНапиши *тему* (например: 'Война 1812').\nЕсли не хочешь делить на темы, напиши: -",
        parse_mode="Markdown",
    )
    bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda m: isinstance(user_state.get(m.from_user.id), dict)
                     and user_state[m.from_user.id].get("state") == "adding_topic")
def got_topic(message):
    user_id = message.from_user.id
    data = user_state[user_id]
    data["state"] = "adding_question"
    data["topic"] = message.text.strip() if message.text.strip() != "-" else ""
    user_state[user_id] = data
    bot.send_message(user_id, "Теперь напиши *вопрос* карточки:", parse_mode="Markdown")


@bot.message_handler(func=lambda m: isinstance(user_state.get(m.from_user.id), dict)
                     and user_state[m.from_user.id].get("state") == "adding_question")
def got_question(message):
    user_id = message.from_user.id
    data = user_state[user_id]
    data["state"] = "adding_answer"
    data["question"] = message.text
    user_state[user_id] = data
    bot.send_message(user_id, "Теперь напиши *ответ*:", parse_mode="Markdown")


@bot.message_handler(func=lambda m: isinstance(user_state.get(m.from_user.id), dict)
                     and user_state[m.from_user.id].get("state") == "adding_answer")
def got_answer(message):
    user_id = message.from_user.id
    data = user_state[user_id]
    subject = data["subject"]
    question = data["question"]
    answer = message.text

    with db_lock:
        cursor.execute("""
        INSERT INTO cards (user_id, subject, topic, question, answer, interval, ease, next_review)
        VALUES (?, ?, ?, ?, ?, 1, 2.5, ?)
    """, (user_id, subject, data.get("topic", ""), question, answer, datetime.now().date().isoformat()))
    conn.commit()

    user_state[user_id] = None
    bot.send_message(
        user_id,
        f"Карточка добавлена в предмет *{esc(subject)}*!\n"
        f"Вопрос: {esc(question)}\n\nНапоминание придёт в назначенное время.",
        parse_mode="Markdown",
        reply_markup=main_menu(),
    )


# ============================================================
# УЧЁБА
# ============================================================
@bot.message_handler(func=lambda m: m.text == "Учить")
def study_start(message):
    user_id = message.from_user.id
    if not get_user(user_id):
        bot.send_message(user_id, "Сначала /start")
        return
    if count_all(user_id) == 0:
        bot.send_message(user_id, "У тебя нет карточек. Добавь хотя бы одну")
        return
    kb = study_subjects_keyboard(user_id)
    if kb is None:
        bot.send_message(user_id, "У тебя нет активных карточек.")
        return
    user_state[user_id] = {"state": "choosing_study_subject"}
    bot.send_message(user_id, "*Какой предмет будем учить?*",
                     parse_mode="Markdown", reply_markup=kb)


@bot.callback_query_handler(func=lambda call: call.data.startswith("study|"))
def chose_study_subject(call):
    user_id = call.from_user.id
    subject = call.data.split("|", 1)[1]

    due = count_due(user_id, subject)
    if due == 0:
        bot.answer_callback_query(call.id, "По этому предмету пока нечего повторять.")
        bot.send_message(user_id, f"По предмету *{esc(subject)}* на сегодня всё повторено",
                         parse_mode="Markdown")
        return

    user_state[user_id] = {"state": "studying", "subject": subject}
    try:
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text=f" Предмет: *{esc(subject)}*\nК повторению: *{due}* карточек.",
            parse_mode="Markdown",
        )
    except Exception as e:
        print("Не удалось обновить сообщение:", e)
    bot.answer_callback_query(call.id)
    show_next_card(user_id)


def show_next_card(user_id):
    state = user_state.get(user_id)
    if not isinstance(state, dict) or state.get("state") != "studying":
        return
    subject = state.get("subject", "Все предметы")
    cards = get_due_cards(user_id, subject, limit=1)
    if not cards:
        user_state[user_id] = None
        bot.send_message(user_id, f" По предмету *{esc(subject)}* на сегодня всё!",
                         parse_mode="Markdown", reply_markup=main_menu())
        return

    card_id = cards[0][0]
    subj = cards[0][1]
    q = cards[0][2]
    a = cards[0][3]

    state["current_card"] = card_id
    state["answer"] = a
    state["card_subject"] = subj
    user_state[user_id] = state

    text = f"📚 *{esc(subj)}*\n\n❓ *Вопрос:*\n{esc(q)}\n\n_Вспомни ответ и нажми кнопку ниже._"
    bot.send_message(user_id, text, parse_mode="Markdown", reply_markup=answer_keyboard())


@bot.callback_query_handler(func=lambda call: call.data.startswith("ans|"))
def handle_answer(call):
    user_id = call.from_user.id
    state = user_state.get(user_id)
    if not isinstance(state, dict) or state.get("state") != "studying":
        bot.answer_callback_query(call.id, "Сессия устарела. Нажми «Учить».")
        return

    correct = call.data.split("|")[1] == "1"
    card_id = state["current_card"]
    right_answer = state["answer"]
    user = get_user(user_id)
    group_type = user[3] if user else "adaptive"

    archived = update_card_after_answer(card_id, correct, user_id, group_type)
    result_text = "Верно!" if correct else "Ошибка."
    full_text = f"{result_text}\n\n *Правильный ответ:*\n{esc(right_answer)}"
    if archived:
        full_text += "\n\n Карточка ушла в архив — ты выучил(а) её!"

    try:
        bot.edit_message_text(chat_id=call.message.chat.id, message_id=call.message.message_id,
                              text=full_text, parse_mode="Markdown")
    except Exception as e:
        print("Не удалось обновить сообщение с ответом:", e)
    bot.answer_callback_query(call.id)
    show_next_card(user_id)


# ============================================================
# СТАТИСТИКА И СПИСОК
# ============================================================
@bot.message_handler(func=lambda m: m.text == "Моя статистика")
def stats(message):
    user_id = message.from_user.id
    user = get_user(user_id)
    if not user:
        bot.send_message(user_id, "Напиши /start")
        return

    total = count_all(user_id)

    with db_lock:
        cursor.execute("SELECT COUNT(*) FROM cards WHERE user_id = ? AND is_archived = 1", (user_id,))
        archived = cursor.fetchone()[0]
        cursor.execute("SELECT SUM(correct), SUM(wrong) FROM cards WHERE user_id = ?", (user_id,))
        c, w = cursor.fetchone()

    c = c or 0
    w = w or 0
    due = count_due(user_id)
    accuracy = round(c / (c + w) * 100) if (c + w) else 0

    with db_lock:
        cursor.execute("""
            SELECT subject, COUNT(*), SUM(correct), SUM(wrong)
            FROM cards WHERE user_id = ? GROUP BY subject ORDER BY subject
        """, (user_id,))
        rows = cursor.fetchall()

    per_subject = "\n*По предметам:*\n"
    if rows:
        for subj, cnt, cc, ww in rows:
            cc = cc or 0
            ww = ww or 0
            acc = round(cc / (cc + ww) * 100) if (cc + ww) else 0
            per_subject += f"• {esc(subj)}: {cnt} карт., точность {acc}%\n"
    else:
        per_subject += "_пока нет карточек_\n"

    text = (
        f"*Твоя статистика:*\n\n"
        f"Активных карточек: {total}\n"
        f"В архиве: {archived}\n"
        f"К повторению сегодня: {due}\n\n"
        f"Правильных: {c}\n"
        f"Ошибок: {w}\n"
        f"Точность: {accuracy}%\n"
        f"{per_subject}"
    )
    bot.send_message(user_id, text, parse_mode="Markdown")


@bot.message_handler(func=lambda m: m.text == "Мои карточки")
def list_cards(message):
    user_id = message.from_user.id
    subjects = list_user_subjects(user_id)
    if not subjects:
        bot.send_message(user_id, "Пока нет карточек. Добавь первую!")
        return
    kb = types.InlineKeyboardMarkup(row_width=2)
    for subj, cnt in subjects:
        kb.add(types.InlineKeyboardButton(text=f"{subj} ({cnt})", callback_data=f"list|{subj}"))
    kb.add(types.InlineKeyboardButton(text="Все карточки", callback_data="list|all"))
    bot.send_message(user_id, "*Выбери предмет:*", parse_mode="Markdown", reply_markup=kb)


@bot.callback_query_handler(func=lambda call: call.data.startswith("list|"))
def show_list(call):
    user_id = call.from_user.id
    subject = call.data.split("|", 1)[1]
    with db_lock:
        if subject == "all":
            cursor.execute("""
                SELECT card_id, subject, question, correct, wrong FROM cards
                WHERE user_id = ? AND is_archived = 0
                ORDER BY subject, card_id DESC LIMIT 40
            """, (user_id,))
        else:
            cursor.execute("""
                SELECT card_id, subject, question, correct, wrong FROM cards
                WHERE user_id = ? AND is_archived = 0 AND subject = ?
                ORDER BY card_id DESC LIMIT 40
            """, (user_id, subject))
        rows = cursor.fetchall()

    if not rows:
        bot.answer_callback_query(call.id, "Пусто.")
        return

    text = f"*Карточки ({esc(subject)}):*\n\n"
    for cid, subj, q, c, w in rows:
        mark = "🟢" if c > w else ("🔴" if w > c else "⚪")
        q_short = q[:35] + ('...' if len(q) > 35 else '')
        text += f"{mark} [{esc(subj)}] {esc(q_short)}\n"

    try:
        bot.edit_message_text(chat_id=call.message.chat.id, message_id=call.message.message_id,
                              text=text, parse_mode="Markdown")
    except Exception as e:
        print("Не удалось обновить список:", e)
    bot.answer_callback_query(call.id)

# ============================================================
# УДАЛЕНИЕ КАРТОЧЕК
# ============================================================
@bot.message_handler(func=lambda m: m.text == "Удаление карточки")
def delete_card_menu(message):
    user_id = message.from_user.id
    if count_all(user_id) == 0:
        bot.send_message(user_id, "У вас нет карточек для удаления.")
        return

    with db_lock:
        cursor.execute("""
            SELECT card_id, subject, question FROM cards
            WHERE user_id = ? AND is_archived = 0
            ORDER BY card_id DESC LIMIT 10
        """, (user_id,))
        cards = cursor.fetchall()

    if not cards:
        bot.send_message(user_id, "Нет активных карточек для удаления.")
        return

    kb = types.InlineKeyboardMarkup(row_width=1)
    for cid, subj, q in cards:
        q_short = q[:20] + "..." if len(q) > 20 else q
        kb.add(types.InlineKeyboardButton(text=f"X  [{subj}] {q_short}", callback_data=f"del|{cid}"))

    bot.send_message(
        user_id,
        "Выберите карточку для удаления (показаны 10 последних):",
        reply_markup=kb
    )

@bot.callback_query_handler(func=lambda call: call.data.startswith("del|"))
def delete_card_execute(call):
    user_id = call.from_user.id
    card_id = int(call.data.split("|")[1])

    with db_lock:
        cursor.execute("SELECT question FROM cards WHERE card_id = ? AND user_id = ?", (card_id, user_id))
        card = cursor.fetchone()

        if card:
            cursor.execute("DELETE FROM cards WHERE card_id = ?", (card_id,))
            cursor.execute("DELETE FROM answers_log WHERE card_id = ?", (card_id,))
            conn.commit()

            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=f"Карточка «{esc(card[0])}» успешно удалена."
            )
        else:
            bot.answer_callback_query(call.id, "Карточка не найдена.")

@bot.message_handler(commands=['test_notify'])
def test_notify(message):
    user_id = message.from_user.id
    with db_lock:
        cursor.execute("UPDATE users SET last_notified_date = '' WHERE user_id = ?", (user_id,))
        conn.commit()
    bot.send_message(user_id, "Дата уведомлений сброшена. Теперь бот снова может прислать напоминание.")

# ============================================================
# ФОЛБЭК
# ============================================================
@bot.message_handler(func=lambda m: True)
def fallback(message):
    bot.send_message(message.chat.id, "Выбери действие", reply_markup=main_menu())

# ============================================================
# ЗАПУСК
# ============================================================
if __name__ == "__main__":
    threading.Thread(target=notification_loop, daemon=True).start()
    print("Бот запущен...")
    while True:
        try:
            bot.polling(none_stop=True, interval=0, timeout=20)
        except Exception as e:
            print(f"Ошибка: {e}. Перезапуск через 5 секунд...")
            time.sleep(5)
