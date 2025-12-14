"""
Telegram Accountability Bot
==========================

This is a ready-to-run Telegram bot (Python) that lets you create tasks with deadlines. If a task becomes overdue, the bot will send an "embarrassing" reminder to you and (optionally) to a designated group/chat.

Features
- /start - register user
- /add <deadline ISO> | <task description> - add a task (deadline optional; ISO format: YYYY-MM-DD HH:MM)
- /list - list your active tasks
- /done <task_id> - mark a task done
- /setgroup <chat_id> - set a group chat id where embarrassing messages will be posted
- /config - shows configurable settings
- Overdue checker runs every minute and posts embarrassing messages for missed tasks

Security & Ethics
- Use embarrassing messages only for consenting participants.
- The bot can only message people who have started the bot.
- Do not use this to harass other people. Use responsibly.

Requirements
- Python 3.8+
- pip install python-telegram-bot==13.15 pytz

Setup
1. Create a bot with BotFather and get the BOT_TOKEN.
2. Optionally create a group and add the bot and take the group's chat_id (see below how to get chat_id).
3. Set environment variable BOT_TOKEN or edit the BOT_TOKEN constant in the file.
4. Run: python3 telegram_accountability_bot.py

How to get chat_id (quick):
- Add the bot to a group and send /getgroupid in the group (this bot supports /getgroupid).

Customize embarrassing messages: edit EMBARRASSING_MESSAGES list near the top.


---- CODE ----
"""

import os
import sqlite3
import logging
from datetime import datetime, timedelta
import pytz
from telegram import Update, ParseMode
from telegram.ext import Updater, CommandHandler, MessageHandler, Filters, CallbackContext

# CONFIG
BOT_TOKEN = os.environ.get('BOT_TOKEN') or 'REPLACE_WITH_YOUR_TOKEN'
DB_PATH = 'tasks.db'
CHECK_INTERVAL_SECONDS = 60  # how often to check for overdue tasks
DEFAULT_TZ = 'Asia/Kolkata'  # change if needed
EMBARRASSING_MESSAGES = [
    "Oops — {user} missed: \"{task}\" (due {due}). Time to get to work! 😅",
    "Hey {user}, your task \"{task}\" was due at {due}. The procrastination parade continues… 🎉",
    "Public reminder: {user} didn't submit \"{task}\" by {due}. Let's see it done! 🙃",
]

# Logging
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

# Database helpers
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('''
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            desc TEXT NOT NULL,
            due TEXT,  -- stored in ISO UTC
            created TEXT NOT NULL,
            done INTEGER DEFAULT 0,
            notified INTEGER DEFAULT 0
        )
    ''')
    cur.execute('''
        CREATE TABLE IF NOT EXISTS config (
            user_id INTEGER PRIMARY KEY,
            group_chat_id TEXT
        )
    ''')
    conn.commit()
    conn.close()

def add_task(user_id, username, desc, due_iso_utc=None):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    now = datetime.utcnow().isoformat()
    cur.execute('INSERT INTO tasks (user_id, username, desc, due, created) VALUES (?,?,?,?,?)',
                (user_id, username, desc, due_iso_utc, now))
    conn.commit()
    task_id = cur.lastrowid
    conn.close()
    return task_id

def list_tasks(user_id, only_active=True):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    if only_active:
        cur.execute('SELECT id, desc, due, created, done FROM tasks WHERE user_id=? AND done=0', (user_id,))
    else:
        cur.execute('SELECT id, desc, due, created, done FROM tasks WHERE user_id=?', (user_id,))
    rows = cur.fetchall()
    conn.close()
    return rows

def mark_done(user_id, task_id):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('UPDATE tasks SET done=1 WHERE id=? AND user_id=?', (task_id, user_id))
    conn.commit()
    changed = cur.rowcount
    conn.close()
    return changed

def get_overdue_and_unnotified(now_utc_iso):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('SELECT id, user_id, username, desc, due FROM tasks WHERE done=0 AND notified=0 AND due IS NOT NULL AND due<?', (now_utc_iso,))
    rows = cur.fetchall()
    conn.close()
    return rows

def set_notified(task_id):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('UPDATE tasks SET notified=1 WHERE id=?', (task_id,))
    conn.commit()
    conn.close()

def set_group_for_user(user_id, group_chat_id):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('INSERT OR REPLACE INTO config (user_id, group_chat_id) VALUES (?,?)', (user_id, str(group_chat_id)))
    conn.commit()
    conn.close()

def get_group_for_user(user_id):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute('SELECT group_chat_id FROM config WHERE user_id=?', (user_id,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else None

# Utilities
local_tz = pytz.timezone(DEFAULT_TZ)

def parse_datetime_local(s):
    """Parse a datetime string in local timezone. Accepts 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM'"
    try:
        if ' ' in s:
            dt = datetime.strptime(s.strip(), '%Y-%m-%d %H:%M')
        else:
            dt = datetime.strptime(s.strip(), '%Y-%m-%d')
            dt = datetime(dt.year, dt.month, dt.day, 23, 59)
        # assume local tz, convert to UTC ISO
        local_dt = local_tz.localize(dt)
        utc_dt = local_dt.astimezone(pytz.utc)
        return utc_dt.isoformat()
    except Exception:
        return None

# Handlers

def start(update: Update, context: CallbackContext):
    user = update.effective_user
    update.message.reply_text(f'Hello {user.first_name}! I\'ll help you keep accountable. Use /add to add tasks.')

def help_cmd(update: Update, context: CallbackContext):
    txt = (
        '/add <YYYY-MM-DD or YYYY-MM-DD HH:MM> | <task description> - add a task with optional deadline\n'
        '/list - list active tasks\n'
        '/done <task_id> - mark task done\n'
        '/setgroup <chat_id> - set a group to post missed tasks to (optional)\n'
        '/getgroupid - reply in a group to get its id (add bot first)\n'
    )
    update.message.reply_text(txt)


def add(update: Update, context: CallbackContext):
    user = update.effective_user
    text = update.message.text
    # expected format: /add 2025-12-13 09:00 | Finish chapter 3
    payload = text[len('/add'):].strip()
    if not payload:
        update.message.reply_text('Usage: /add <YYYY-MM-DD or YYYY-MM-DD HH:MM> | <task description>\nIf you don\'t want a deadline, just send /add | <task>')
        return
    if '|' in payload:
        parts = payload.split('|', 1)
        maybe_date = parts[0].strip()
        desc = parts[1].strip()
        due_iso = None
        if maybe_date:
            parsed = parse_datetime_local(maybe_date)
            if not parsed:
                update.message.reply_text('Could not parse date. Use YYYY-MM-DD or YYYY-MM-DD HH:MM')
                return
            due_iso = parsed
    else:
        # no pipe: treat whole text as description
        desc = payload
        due_iso = None
    task_id = add_task(user.id, user.username or user.first_name, desc, due_iso)
    msg = f'Added task #{task_id}: "{desc}"'
    if due_iso:
        # convert back to local for display
        dt_utc = datetime.fromisoformat(due_iso)
        dt_local = dt_utc.astimezone(local_tz)
        msg += f' (due {dt_local.strftime("%Y-%m-%d %H:%M")})'
    update.message.reply_text(msg)


def list_cmd(update: Update, context: CallbackContext):
    user = update.effective_user
    rows = list_tasks(user.id)
    if not rows:
        update.message.reply_text('No active tasks.')
        return
    lines = []
    for r in rows:
        task_id, desc, due_iso, created, done = r
        line = f'#{task_id} — {desc}'
        if due_iso:
            dt_utc = datetime.fromisoformat(due_iso)
            dt_local = dt_utc.astimezone(local_tz)
            line += f' (due {dt_local.strftime("%Y-%m-%d %H:%M")})'
        lines.append(line)
    update.message.reply_text('\n'.join(lines))


def done_cmd(update: Update, context: CallbackContext):
    user = update.effective_user
    args = context.args
    if not args:
        update.message.reply_text('Usage: /done <task_id>')
        return
    try:
        tid = int(args[0])
    except Exception:
        update.message.reply_text('Task id must be a number')
        return
    changed = mark_done(user.id, tid)
    if changed:
        update.message.reply_text(f'Marked task #{tid} done. Well done! 🎉')
    else:
        update.message.reply_text('Could not find that active task.')


def setgroup(update: Update, context: CallbackContext):
    user = update.effective_user
    args = context.args
    if not args:
        update.message.reply_text('Usage: /setgroup <chat_id> — to find the group id, add the bot to the group and ask the group to run /getgroupid')
        return
    gid = args[0]
    set_group_for_user(user.id, gid)
    update.message.reply_text(f'Set group chat id to {gid}')


def getgroupid(update: Update, context: CallbackContext):
    # works when used in a group — replies with that group's chat id
    chat = update.effective_chat
    update.message.reply_text(f'Chat id: {chat.id}')


def config_cmd(update: Update, context: CallbackContext):
    user = update.effective_user
    gid = get_group_for_user(user.id)
    update.message.reply_text(f'Your configured group: {gid}')

# Periodic check

def check_overdue(context: CallbackContext):
    now_utc_iso = datetime.utcnow().isoformat()
    rows = get_overdue_and_unnotified(now_utc_iso)
    for row in rows:
        task_id, user_id, username, desc, due_iso = row
        # prepare message
        due_display = 'unknown'
        try:
            dt_utc = datetime.fromisoformat(due_iso)
            due_display = dt_utc.astimezone(local_tz).strftime('%Y-%m-%d %H:%M')
        except Exception:
            pass
        # choose message
        import random
        template = random.choice(EMBARRASSING_MESSAGES)
        user_mention = username or str(user_id)
        text = template.format(user=user_mention, task=desc, due=due_display)
        # send to user privately (only if user started the bot)
        try:
            context.bot.send_message(chat_id=user_id, text=text)
        except Exception as e:
            logger.warning('Could not send private message to %s: %s', user_id, e)
        # send to configured group if any
        gid = get_group_for_user(user_id)
        if gid:
            try:
                context.bot.send_message(chat_id=gid, text=text)
            except Exception as e:
                logger.warning('Could not send group message to %s: %s', gid, e)
        # mark notified so we don't spam repeatedly
        set_notified(task_id)


def unknown(update: Update, context: CallbackContext):
    update.message.reply_text("Sorry, I didn't understand that command. Use /help")


def main():
    if BOT_TOKEN == 'REPLACE_WITH_YOUR_TOKEN':
        print('Please set BOT_TOKEN (or edit the file) and restart')
        return
    init_db()
    updater = Updater(BOT_TOKEN, use_context=True)
    dp = updater.dispatcher

    dp.add_handler(CommandHandler('start', start))
    dp.add_handler(CommandHandler('help', help_cmd))
    dp.add_handler(CommandHandler('add', add))
    dp.add_handler(CommandHandler('list', list_cmd))
    dp.add_handler(CommandHandler('done', done_cmd))
    dp.add_handler(CommandHandler('setgroup', setgroup))
    dp.add_handler(CommandHandler('getgroupid', getgroupid))
    dp.add_handler(CommandHandler('config', config_cmd))
    dp.add_handler(CommandHandler('getgroupid', getgroupid))
    dp.add_handler(MessageHandler(Filters.command, unknown))

    # schedule periodic check
    updater.job_queue.run_repeating(check_overdue, interval=CHECK_INTERVAL_SECONDS, first=10)

    updater.start_polling()
    logger.info('Bot started')
    updater.idle()

if __name__ == '__main__':
    main()
