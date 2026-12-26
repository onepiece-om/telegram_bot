"""Short videos from connected channels."""

import random

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K
from telegram.error import TelegramError

import channel
import support

MAX_SECONDS = 90


NEXT = K([[B("Next ▶", callback_data="reel:next")]])


def allowed(update, ctx):
    """Only the owner, in a separate topic of the bound support group."""
    chat, user = update.effective_chat, update.effective_user
    return bool(
        chat
        and user
        and update.effective_message.is_topic_message
        and user.id == ctx.bot_data.get("support_owner")
        and chat.id == support.inbox_id(ctx)
    )


async def show(update, ctx):
    if not allowed(update, ctx):
        return
    db = ctx.bot_data["db"]
    uid = update.effective_user.id
    chat = update.effective_chat
    msg = update.effective_message
    topic = (
        {"message_thread_id": msg.message_thread_id}
        if msg and msg.is_topic_message
        else {}
    )
    items = [
        d
        for d in await channel.search(db, ctx.bot, uid, "all", "")
        if 0 < channel.media_duration(d.get("info")) <= MAX_SECONDS
    ]
    seen = ctx.user_data.setdefault("reels_seen", [])
    fresh = [d for d in items if (d["channel"], d["post"]) not in seen]
    if items and not fresh:
        seen.clear()
        fresh = items
    random.shuffle(fresh)
    for d in fresh[:5]:
        seen.append((d["channel"], d["post"]))
        try:
            await ctx.bot.copy_message(
                chat_id=chat.id,
                from_chat_id=d["channel"],
                message_id=d["post"],
                reply_markup=NEXT,
                protect_content=True,
                **topic,
            )
        except TelegramError:
            continue
        return
    await ctx.bot.send_message(chat_id=chat.id, text="No short videos available yet.", **topic)


async def callback(update, ctx):
    await update.callback_query.answer()
    await show(update, ctx)
