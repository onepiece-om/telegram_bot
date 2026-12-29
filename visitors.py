"""One private, anonymous operator alert per user of this installation."""

import asyncio
import hmac
import logging
import secrets
import sqlite3

from telegram.error import RetryAfter, TelegramError

import support

LOG = logging.getLogger(__name__)
ALERT = "👋 FindBuddy · New visitor"


def setup(app):
    db = app.bot_data["db"]
    bot = app.bot.id
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS visitor_key(bot INTEGER PRIMARY KEY, secret BLOB NOT NULL)"
        )
        db.execute(
            "INSERT OR IGNORE INTO visitor_key VALUES (?,?)",
            (bot, secrets.token_bytes(32)),
        )
        db.execute("""CREATE TABLE IF NOT EXISTS visitor_seen(
            bot INTEGER NOT NULL, marker BLOB NOT NULL, pending INTEGER NOT NULL,
            PRIMARY KEY(bot, marker))""")
        db.execute(
            "CREATE INDEX IF NOT EXISTS visitor_pending ON visitor_seen(bot, pending)"
        )
    app.bot_data["visitor_key"] = db.execute(
        "SELECT secret FROM visitor_key WHERE bot=?", (bot,)
    ).fetchone()[0]
    event = app.bot_data["visitor_event"] = asyncio.Event()
    event.set()


async def observe(update, ctx):
    user, chat = update.effective_user, update.effective_chat
    data = ctx.bot_data
    owner = data.get("support_owner")
    if (
        not owner
        or not user
        or user.is_bot
        or user.id == owner
        or not chat
        or chat.type != "private"
        or chat.id != user.id
    ):
        return
    if update.message and (
        update.message.sender_chat
        or getattr(update.message, "business_connection_id", None)
    ):
        return
    try:
        if not support.inbox_id(ctx):
            return
        marker = hmac.digest(data["visitor_key"], str(user.id).encode(), "sha256")
        db = data["db"]
        with db:
            added = db.execute(
                "INSERT OR IGNORE INTO visitor_seen VALUES (?,?,1)",
                (ctx.bot.id, marker),
            ).rowcount
        if added:
            import monitor
            monitor.count(data,"new")
            data["visitor_event"].set()
    except sqlite3.Error:
        LOG.warning("Could not update visitor counter")


async def deliver(app):
    """Verify the private two-member group immediately before delivery."""
    db = app.bot_data["db"]
    bot = app.bot.id
    row = db.execute(
        "SELECT marker FROM visitor_seen WHERE bot=? AND pending=1 ORDER BY rowid LIMIT 1",
        (bot,),
    ).fetchone()
    if not row:
        return None
    chat = support.inbox_id(app)
    if (
        not chat
        or not await support.private_pair(app, chat)
        or support.inbox_id(app) != chat
    ):
        return False
    number = (
        db.execute(
            "SELECT COUNT(*) FROM visitor_seen WHERE bot=? AND pending=0", (bot,)
        ).fetchone()[0]
        + 1
    )
    await support.send(
        app.bot, chat, f"{ALERT}\nFirst interaction recorded · Visitor #{number}"
    )
    with db:
        db.execute(
            "UPDATE visitor_seen SET pending=0 WHERE bot=? AND marker=?", (bot, row[0])
        )
    return True


async def worker(app):
    event = app.bot_data["visitor_event"]
    while True:
        await event.wait()
        event.clear()
        while True:
            try:
                sent = await deliver(app)
                if sent is None:
                    break
                await asyncio.sleep(3.2 if sent else 60)
            except RetryAfter as exc:
                delay = exc.retry_after
                await asyncio.sleep(
                    (
                        delay.total_seconds()
                        if hasattr(delay, "total_seconds")
                        else delay
                    )
                    + 1
                )
            except (TelegramError, sqlite3.Error, OSError, TimeoutError):
                LOG.warning("Visitor alert delayed. Will retry.")
                await asyncio.sleep(60)


async def preview(update, ctx):
    import command_menu as cm
    kb = cm.nav("group", "dashboard")
    msg = update.message
    if (
        not msg
        or msg.chat.type != "private"
        or msg.chat.id != ctx.bot_data.get("support_owner")
        or msg.from_user.id != msg.chat.id
        or msg.forward_origin
        or msg.via_bot
        or msg.sender_chat
    ):
        return
    chat = support.inbox_id(ctx)
    if (
        not chat
        or not await support.private_pair(ctx, chat)
        or support.inbox_id(ctx) != chat
    ):
        await msg.reply_text("Cannot verify the private support group. Check /group.", reply_markup=kb)
        return
    try:
        await support.send(
            ctx.bot, chat, f"{ALERT} · TEST\nTest only. Visitor count unchanged."
        )
    except TelegramError:
        await msg.reply_text("Test delivery failed. Check group permissions.", reply_markup=kb)
        return
    await msg.reply_text("Test alert sent to the private support group.", reply_markup=kb)
