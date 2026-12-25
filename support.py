"""Private support. Messages are sent as fresh text, never forwarded."""

import os
import re
import time

from telegram import ForceReply
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop

import chat_safety

PROMPT = "FindBuddy Support · Send your question"
TICKET = "FindBuddy · Support request"
RESPONSE = "FindBuddy · Support reply"
WINDOW = 7 * 86400
LIMIT = 1500
UNAVAILABLE = "Support is temporarily unavailable. Your request was not sent."


def configure(app):
    raw = os.getenv("SUPPORT_USER_ID", "").strip()
    owner = int(raw) if re.fullmatch(r"[1-9][0-9]{0,15}", raw) else 0
    app.bot_data["support_owner"] = owner if owner < 2**52 else 0
    db = app.bot_data["db"]
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS support_routes(
            owner INTEGER, mid INTEGER, requester INTEGER, created INTEGER,
            PRIMARY KEY(owner, mid))""")
        prune(db)


def prune(db):
    db.execute(
        "DELETE FROM support_routes WHERE created<=?", (int(time.time()) - WINDOW,)
    )


async def send(bot, uid, text, **kwargs):
    return await bot.send_message(
        chat_id=uid,
        text=text,
        protect_content=True,
        disable_web_page_preview=True,
        **kwargs,
    )


async def handle(update, ctx):
    msg = update.message
    if (
        not msg
        or not msg.from_user
        or msg.from_user.is_bot
        or msg.successful_payment
        or msg.refunded_payment
    ):
        return
    uid = msg.from_user.id
    if msg.chat_id != uid:
        return
    reply = msg.reply_to_message
    parent = ""
    if reply and reply.from_user and reply.from_user.id == ctx.bot.id:
        parent = reply.text or ""
    text = (msg.text or "").strip()
    command = re.fullmatch(
        r"/support(?:@" + re.escape(ctx.bot.username) + r")?(?:\s+(.*))?",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    ticket = parent.startswith(TICKET + "\n")
    if not (command or ticket or parent.startswith((PROMPT, RESPONSE))):
        return
    # Always consume recognized messages, including delivery errors. Never let them
    # fall through to a search provider or a random-chat partner.
    try:
        await dispatch(ctx, uid, msg, command, ticket, text)
    except TelegramError:
        try:
            await send(
                ctx.bot,
                uid,
                "Delivery could not be confirmed. Please check before retrying.",
            )
        except TelegramError:
            pass
    raise ApplicationHandlerStop


async def dispatch(ctx, uid, msg, command, ticket, text):
    owner = ctx.bot_data["support_owner"]
    db = ctx.bot_data["db"]
    if not owner or owner == ctx.bot.id:
        await send(ctx.bot, uid, UNAVAILABLE)
        return
    if uid in ctx.bot_data["room"].users:
        await send(
            ctx.bot,
            uid,
            "Leave Random Chat with /exit before using /support. Nothing was sent.",
        )
        return
    if command and not command[1]:
        if uid == owner:
            await send(
                ctx.bot,
                uid,
                "Support inbox connected. Use Telegram Reply on a request within 7 days to respond privately.",
            )
        else:
            await send(
                ctx.bot,
                uid,
                PROMPT
                + "\nReply here with a question or privacy request. The operator receives your text and Telegram user ID. Leave out passwords, OTPs and payment details. Use /paysupport for Stars.",
                reply_markup=ForceReply(
                    selective=True, input_field_placeholder="Your question"
                ),
            )
        return
    if command:
        text = command[1].strip()
    if (
        msg.forward_origin
        or msg.via_bot
        or not text
        or len(text) > LIMIT
        or text.startswith("/")
    ):
        await send(
            ctx.bot,
            uid,
            "Use plain text only, up to 1,500 characters. Nothing was sent.",
        )
        return
    now = int(time.time())
    with db:
        prune(db)
    if ticket:
        if uid != owner:
            await send(ctx.bot, uid, "Only the assigned operator can reply.")
            return
        row = db.execute(
            "SELECT requester FROM support_routes WHERE owner=? AND mid=?",
            (uid, msg.reply_to_message.message_id),
        ).fetchone()
        if not row:
            await send(ctx.bot, uid, "This request expired or is unavailable.")
            return
        if chat_safety.restricted(db, row[0]):
            text = chat_safety.plain_text(text, msg.entities, is_support=True)
            if not text:
                await send(
                    ctx.bot,
                    uid,
                    "Restricted account. Reply with plain text only, without links, numbers or contact details.",
                )
                return
        await send(ctx.bot, row[0], RESPONSE + "\n\n" + text)
        await send(ctx.bot, uid, "Reply sent.")
        return
    if uid == owner:
        await send(ctx.bot, uid, "Use Telegram Reply directly on a support request.")
        return
    if chat_safety.restricted(db, uid):
        text = chat_safety.plain_text(text, msg.entities, is_support=True)
        if not text:
            await send(
                ctx.bot,
                uid,
                "Use plain text without links, numbers or contact details. For example, /support Please review my age or /support Delete my data",
            )
            return
    recent = db.execute(
        "SELECT count(*) FROM support_routes WHERE requester=? AND created>?",
        (uid, now - 300),
    ).fetchone()[0]
    if recent >= 3:
        await send(
            ctx.bot, uid, "Please wait 5 minutes before sending another request."
        )
        return
    sent = await send(
        ctx.bot, owner, f"{TICKET}\nUser ID · {uid}\nUse Reply within 7 days.\n\n{text}"
    )
    with db:
        db.execute(
            "INSERT INTO support_routes VALUES(?,?,?,?)",
            (owner, sent.message_id, uid, now),
        )
    await send(
        ctx.bot, uid, "Request sent to FindBuddy Support. Replies will arrive here."
    )
