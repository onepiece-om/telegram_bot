"""Small, temporary Instagram caption cache for explicit requests only."""

import time
from urllib.parse import urlsplit

from telegram.ext import ApplicationHandlerStop

import disk_import
import reels
import song_text

QUERY = r"(?i)^\s*/?(?:(?:summary|caption)(?:@\w+)?|lyrics(?:@\w+)?(?:\s+.+)?)\s*$"
KEY = "_instagram_captions"


def instagram(url):
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        return host == "instagram.com" or host.endswith(".instagram.com")
    except ValueError:
        return False


def prune(data):
    cache = data.setdefault(KEY, {})
    now = time.monotonic()
    for key, (until, _) in list(cache.items()):
        if until <= now:
            del cache[key]
    return cache


def save(data, chat, topic, mid, text, lifetime):
    cache = prune(data)
    key = (chat, topic.get("message_thread_id") or 0, mid)
    cache.pop(key, None)
    cache[key] = (time.monotonic() + lifetime, (text or "").strip()[:8000])
    while len(cache) > 128:
        del cache[next(iter(cache))]


async def request(update, ctx):
    msg, user, chat = update.message, update.effective_user, update.effective_chat
    if not user or user.is_bot or msg.sender_chat or msg.via_bot or msg.forward_origin:
        return
    parts = msg.text.strip().split(maxsplit=1)
    cmd, _, target = parts[0].lower().partition("@")
    if target and target != ctx.bot.username.lower():
        return
    topic = {"message_thread_id": msg.message_thread_id}
    if chat.type == "private":
        if user.id != chat.id:
            return
    elif not reels.allowed(update, ctx) or not await disk_import.safe(
        ctx, chat.id, topic
    ):
        raise ApplicationHandlerStop
    reply = msg.reply_to_message
    # Telegram sometimes supplies the topic's creation message as a reply.
    if reply and reply.forum_topic_created:
        reply = None
    if cmd.lstrip("/") == "lyrics":
        link = parts[1].strip() if len(parts) > 1 else ""
        if not link and reply:
            import download

            candidate = download.first_link(reply.text or "")
            if song_text.youtube_id(candidate):
                link = candidate
        if link:
            await song_text.start(ctx, chat.id, topic, link)
            raise ApplicationHandlerStop
    if cmd == "/summary" and reply:
        import download
        import summary

        if download.first_link(reply.text or reply.caption or ""):
            await summary.start(update, ctx)
            raise ApplicationHandlerStop

    cache = prune(ctx.bot_data)
    scope = (chat.id, msg.message_thread_id or 0)
    if reply:
        key = (*scope, reply.message_id)
    else:
        key = next((k for k in reversed(cache) if k[:2] == scope), None)
    if key in cache:
        text = cache[key][1] or "Instagram ne is reel ka caption nahi diya."
    else:
        text = "Is chat mein recent Instagram caption nahi mila."
    # Plain text only, including when a caption contains HTML or a URL.
    kb = None
    if cmd.startswith("/") and not reply and len(parts) == 1:
        import command_menu as cm
        owner = user.id == ctx.bot_data.get("support_owner")
        kind = cmd[1:]
        kb = cm.media_keys(kind, owner)
        if key not in cache:
            text = {"lyrics": "Lyrics · Choose a source", "summary": "Summary · Choose a source"}.get(kind, text) if owner else text
    for pos in range(0, len(text), 1900):
        await ctx.bot.send_message(
            chat_id=chat.id,
            text=text[pos : pos + 1900],
            disable_web_page_preview=True,
            reply_markup=kb if pos+1900 >= len(text) else None,
            **topic
        )
    raise ApplicationHandlerStop
