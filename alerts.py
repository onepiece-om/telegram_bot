"""Alerts for new job notices and owner announcements. Users can turn them off."""

import asyncio
import logging
import time

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K
from telegram.error import Forbidden, RetryAfter, TelegramError

import chat_safety

DAY = 86400
LOG = logging.getLogger(__name__)
OFF = [B("🔕 Turn off alerts", callback_data="alert:off")]


def setup(db):
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS alert_users(uid INTEGER PRIMARY KEY, off INTEGER DEFAULT 0)"
        )
        db.execute("CREATE TABLE IF NOT EXISTS alert_sent(url TEXT PRIMARY KEY)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS alert_state(name TEXT PRIMARY KEY, value INTEGER)"
        )


async def touch(update, ctx):
    user, chat = update.effective_user, update.effective_chat
    if user and not user.is_bot and chat and chat.type == "private":
        with ctx.bot_data["db"] as db:
            db.execute("INSERT OR IGNORE INTO alert_users(uid) VALUES (?)", (user.id,))


def recipients(db):
    return [r[0] for r in db.execute("SELECT uid FROM alert_users WHERE off=0")]


async def broadcast(bot, db, users, text, kb):
    count = 0
    for uid in users:
        for _ in range(2):
            try:
                await bot.send_message(chat_id=uid, text=text, reply_markup=kb)
                count += 1
            except RetryAfter as err:
                delay = err.retry_after
                await asyncio.sleep(getattr(delay, "total_seconds", lambda: delay)() + 1)
                continue
            except Forbidden:  # user blocked the bot
                with db:
                    db.execute("DELETE FROM alert_users WHERE uid=?", (uid,))
            except TelegramError:
                LOG.warning("Alert not delivered")
            break
        await asyncio.sleep(0.05)
    return count


async def new_jobs(bot, db, now=None):
    """At most one digest a day, 10 AM to 8 PM India time."""
    now = int(now or time.time())
    if not 10 <= (now + 19800) % DAY // 3600 < 20:
        return
    rows = db.execute(
        "SELECT url,title FROM fb_notices WHERE kind='job' AND url NOT IN "
        "(SELECT url FROM alert_sent) ORDER BY seen DESC,rowid DESC"
    ).fetchall()
    if not rows:
        return
    state = dict(db.execute("SELECT name,value FROM alert_state"))
    first = "started" not in state  # never blast the existing backlog
    if not first and now - state.get("jobs", 0) < DAY:
        return
    with db:
        db.executemany("INSERT OR IGNORE INTO alert_sent VALUES (?)", [(u,) for u, _ in rows])
        db.execute("INSERT OR REPLACE INTO alert_state VALUES ('started',1)")
        if not first:
            db.execute("INSERT OR REPLACE INTO alert_state VALUES ('jobs',?)", (now,))
    if first:
        return
    titles = list(dict.fromkeys(t for _, t in rows))
    text = f"🔔 New job notices: {len(titles)}\n\n" + "\n".join(
        "• " + t[:120] for t in titles[:5]
    )
    users = [u for u in recipients(db) if not chat_safety.restricted(db, u)]
    kb = K([[B("View jobs", callback_data="hub:jobs")], OFF])
    await broadcast(bot, db, users, text, kb)


async def worker(app):
    while True:
        try:
            await new_jobs(app.bot, app.bot_data["db"])
        except Exception as err:  # noqa: BLE001
            LOG.warning("Job alert failed (%s)", type(err).__name__)
        await asyncio.sleep(1800)


async def announce(update, ctx):
    msg = update.message
    if (
        msg.chat.type != "private"
        or msg.from_user.id != ctx.bot_data.get("support_owner")
        or msg.forward_origin
    ):
        return
    text = msg.text.partition(" ")[2].strip()
    if not text or len(text) > 1000:
        await msg.reply_text("Use: /announce your update (up to 1,000 characters)")
        return
    db = ctx.bot_data["db"]
    users = [u for u in recipients(db) if u != msg.from_user.id]

    async def send():
        count = await broadcast(ctx.bot, db, users, "📢 " + text, K([OFF]))
        await msg.reply_text(f"Sent to {count} users.")

    ctx.application.create_task(send())


async def toggle(update, ctx):
    if update.effective_chat.type != "private":
        return
    db = ctx.bot_data["db"]
    uid = update.effective_user.id
    q = update.callback_query
    with db:
        db.execute("INSERT OR IGNORE INTO alert_users(uid) VALUES (?)", (uid,))
        if q:
            db.execute("UPDATE alert_users SET off=1 WHERE uid=?", (uid,))
        else:
            db.execute("UPDATE alert_users SET off=1-off WHERE uid=?", (uid,))
    off = db.execute("SELECT off FROM alert_users WHERE uid=?", (uid,)).fetchone()[0]
    text = "Alerts off. Send /alerts to turn them on." if off else "Alerts on. Send /alerts to turn them off."
    if q:
        await q.answer()
    await ctx.bot.send_message(chat_id=uid, text=text)
