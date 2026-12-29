"""Short videos from connected channels."""

import logging
import random

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K
from telegram.error import TelegramError

import channel
import sources
import support

MAX_SECONDS = 90


NEXT = K([[B("Next ▶", callback_data="reel:next")]])


def allowed(update, ctx):
    """Only the owner in their DM or a verified owner room."""
    chat, user = update.effective_chat, update.effective_user
    if (chat and chat.type == "private" and user and not user.is_bot
            and chat.id == user.id == ctx.bot_data.get("support_owner")):
        return True
    return bool(
        chat
        and user
        and (update.effective_message.is_topic_message or getattr(ctx,"owner_room",None)==chat.id)
        and user.id == ctx.bot_data.get("support_owner")
        and (chat.id == support.inbox_id(ctx) or getattr(ctx,"owner_room",None) == chat.id)
    )


async def youtube_short(ctx, term):
    """Next unseen YouTube Short. One search fills a queue to save API quota."""
    data = ctx.user_data
    if data.get("short_term") != term or not data.get("shorts"):
        found = await sources.fetch(
            ctx.bot_data["session"],
            sources.YOUTUBE_SEARCH_URL,
            part="snippet",
            q=(term or "Hindi") + " #shorts",
            type="video",
            videoDuration="short",
            videoEmbeddable="true",
            safeSearch="strict",
            regionCode="IN",
            maxResults=25,
            key=sources.YOUTUBE_API_KEY,
        )
        ids = [v.get("id", {}).get("videoId") for v in found.get("items", [])]
        data["shorts"] = [i for i in ids if i]
        data["short_term"] = term
        random.shuffle(data["shorts"])
    return data["shorts"].pop() if data["shorts"] else None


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
                protect_content=(chat.type != "private"),
                **topic,
            )
        except TelegramError:
            continue
        return
    text = "No short videos available yet."
    if not sources.YOUTUBE_API_KEY:
        text += " Add YOUTUBE_API_KEY on the server to get YouTube Shorts."
    else:
        if not update.callback_query:
            ctx.user_data["reel_term"] = " ".join(msg.text.split()[1:])[:80]
        try:
            vid = await youtube_short(ctx, ctx.user_data.get("reel_term", ""))
        except Exception as err:  # noqa: BLE001
            logging.getLogger(__name__).warning("Shorts failed (%s)", type(err).__name__)
            vid, text = None, "YouTube is not responding. Try again later."
        if vid:
            await ctx.bot.send_message(
                chat_id=chat.id,
                text="https://www.youtube.com/shorts/" + vid,
                reply_markup=NEXT,
                **topic,
            )
            return
    await ctx.bot.send_message(chat_id=chat.id, text=text, **topic)


async def callback(update, ctx):
    await update.callback_query.answer()
    await show(update, ctx)
