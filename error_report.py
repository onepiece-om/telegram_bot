"""Tell the owner's report group when a public user hits an error. No user IDs or links."""
import datetime as dt
import logging
import re
import sqlite3
import time

from telegram.error import TelegramError

LOG = logging.getLogger(__name__)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SAME_GAP = 600  # seconds before the same error is reported again
HOURLY = 20


def table(db):
    db.execute("CREATE TABLE IF NOT EXISTS fb_report(bot INTEGER PRIMARY KEY, chat INTEGER)")


def bind(data, bot, chat):
    """Save the report group, or clear it when chat is None."""
    with data["db"] as db:
        table(db)
        if chat is None:
            db.execute("DELETE FROM fb_report WHERE bot=?", (bot,))
        else:
            db.execute("INSERT OR REPLACE INTO fb_report VALUES(?,?)", (bot, chat))


async def send(ctx, where, problem):
    """Best effort. A failed report must never break the user's request."""
    data = ctx.bot_data
    try:
        with data["db"] as db:
            table(db)
            row = db.execute("SELECT chat FROM fb_report WHERE bot=?", (ctx.bot.id,)).fetchone()
        if not row:
            return
        where = str(where)[:60]
        problem = re.sub(r"(https?://|www\.)\S+", "[link]", str(problem))[:300]
        now = time.monotonic()
        sent = data.setdefault("report_sent", {})
        for key, at in list(sent.items()):
            if now - at >= 3600:
                del sent[key]
        last = sent.get((where, problem))
        if (last is not None and now - last < SAME_GAP) or len(sent) >= HOURLY:
            return
        sent[(where, problem)] = now
        stamp = dt.datetime.now(IST).strftime("%d %b %H:%M")
        await ctx.bot.send_message(
            chat_id=row[0],
            text=f"FindBuddy · Public user error\nWhere · {where}\nError · {problem}\n{stamp} IST",
        )
    except (KeyError, sqlite3.Error, TelegramError) as exc:
        LOG.warning("Error report not sent (%s)", type(exc).__name__)
