"""Explicit opt-in only. Never reuse previous automatic enrolment."""

import asyncio, logging
from telegram.error import Forbidden, RetryAfter, TelegramError
import chat_safety, career, panel


def setup(db):
    career.setup(db)
    with db:
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alert_users'"
        ).fetchone():
            # Legacy subscriptions were automatic. Keep them inactive.
            db.execute("UPDATE alert_users SET off=1 WHERE off=0")


async def touch(update, ctx):
    await panel.observe(update, ctx)


async def broadcast(bot, db, users, text, kb, *, kind):
    count = 0
    for uid in users:
        for _ in range(2):
            if not career.opt(db, uid, kind) or chat_safety.restricted(db, uid):
                break
            try:
                await bot.send_message(
                    chat_id=uid,
                    text=text,
                    reply_markup=kb,
                    disable_web_page_preview=True,
                )
                count += 1
            except RetryAfter as err:
                delay = err.retry_after
                await asyncio.sleep(
                    getattr(delay, "total_seconds", lambda: delay)() + 1
                )
                continue
            except Forbidden:
                with db:
                    db.execute("DELETE FROM fb_opt WHERE uid=?", (uid,))
            except TelegramError as e:
                panel.error({"db": db}, bot.id, "Alerts " + type(e).__name__)
            break
        await asyncio.sleep(0.05)
    return count


async def worker(app):
    while True:
        try:
            await career.daily(app)
            with app.bot_data["db"] as db:
                db.execute("DELETE FROM fb_history WHERE stamp<unixepoch()-604800")
        except Exception as err:
            panel.error(app.bot_data, app.bot.id, "Jobs " + type(err).__name__)
            logging.warning("Job alert failed (%s)", type(err).__name__)
        await asyncio.sleep(1800)
