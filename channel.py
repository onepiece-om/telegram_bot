"""Only explicitly configured channels may populate this index."""

import logging
import os
import sqlite3
from pathlib import Path

from telegram import MessageOriginChannel
from telegram.error import TelegramError

from sources import item, matches_type, normalize, movie_ok, runtime_seconds


def ids(key):
    return {int(x) for x in os.getenv(key, "").split(",") if x.strip()}


CHANNELS = ids("CHANNEL_IDS")
ADMINS = ids("ADMIN_IDS")
if any(not str(x).startswith("-100") for x in CHANNELS):
    raise ValueError("Use numeric -100… channel IDs in CHANNEL_IDS")
EXT = (
    ".mp4",
    ".mkv",
    ".m4v",
    ".webm",
    ".mov",
    ".avi",
    ".flv",
    ".mpeg",
    ".mpg",
    ".wmv",
    ".3gp",
    ".ogv",
    ".ts",
    ".m2ts",
    ".gif",
)


def media_duration(media):
    # Indexed videos already store total minutes and seconds, including older posts.
    return runtime_seconds((media or "").partition(" · ")[2])


def database():
    path = Path(os.environ.get("DB_PATH", "data/videos.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS videos(
        channel INTEGER, post INTEGER, title TEXT, keywords TEXT, media TEXT,
        PRIMARY KEY(channel,post))""")
    db.create_function("category", 2, matches_type)
    db.create_function(
        "feature_length",
        2,
        lambda title, media: movie_ok(
            {"title": title, "seconds": media_duration(media)}
        ),
    )
    return db


def forget(db, channel, post):
    with db:
        cur = db.execute(
            "DELETE FROM videos WHERE channel=? AND post=?", (channel, post)
        )
    return cur.rowcount


def index(db, msg, channel, post):
    if channel not in CHANNELS:
        return False
    media = msg.video or msg.animation or msg.video_note
    if not media and msg.document:
        doc = msg.document
        if (doc.mime_type or "").startswith("video/") or (
            doc.file_name or ""
        ).lower().endswith(EXT):
            media = doc
    caption = msg.caption or ""
    if not media or "#noindex" in caption.casefold():
        forget(db, channel, post)
        return False
    filename = getattr(media, "file_name", "") or ""
    title = (caption.strip().splitlines() or [filename or f"Video {post}"])[0]
    duration = getattr(media, "duration", 0) or 0
    if hasattr(duration, "total_seconds"):
        duration = int(duration.total_seconds())
    fmt = (
        "Video note"
        if msg.video_note
        else "Animation" if msg.animation else "File" if msg.document else "Video"
    )
    if duration:
        fmt += f" · {duration // 60}:{duration % 60:02}"
    with db:
        db.execute(
            "INSERT OR REPLACE INTO videos VALUES(?,?,?,?,?)",
            (
                channel,
                post,
                title[:150],
                normalize(caption + " " + filename + " " + title)[:2200],
                fmt,
            ),
        )
    return True


async def access(bot, channel, user):
    if channel not in CHANNELS:
        return None
    try:
        chat = await bot.get_chat(channel)
        if chat.username:
            return chat
        member = await bot.get_chat_member(channel, user)
        if member.status in ("creator", "administrator", "member") or getattr(
            member, "is_member", False
        ):
            return chat
    except TelegramError as err:
        logging.getLogger(__name__).warning(
            "Channel access unavailable (%s)", type(err).__name__
        )
    return None


async def search(db, bot, user, key, term):
    words = normalize(term).split()[:20]
    found = []
    for cid in sorted(CHANNELS):
        chat = await access(bot, cid, user)
        if not chat:
            continue
        where = " AND instr(keywords,?)>0" * len(words)
        if key == "movies":
            where += " AND feature_length(title,media)"
        rows = db.execute(
            "SELECT post,title,media FROM videos WHERE channel=? AND category(keywords,?)"
            + where
            + " ORDER BY post DESC LIMIT 50",
            (cid, key, *words),
        )
        for post, title, media in rows:
            found.append(
                item(
                    "Channel",
                    f"{cid}/{post}",
                    title,
                    channel=cid,
                    post=post,
                    info=media,
                    seconds=media_duration(media) if key == "movies" else None,
                )
            )
    return found


async def on_post(update, ctx):
    m = update.effective_message
    if m.chat_id not in CHANNELS:
        logging.getLogger(__name__).info(
            "Unconfigured channel ID %s (ignored)", m.chat_id
        )
        return
    index(ctx.bot_data["db"], m, m.chat_id, m.message_id)


async def on_forward(update, ctx):
    m = update.message
    origin = m.forward_origin
    if not isinstance(origin, MessageOriginChannel):
        return
    cid = origin.chat.id
    if update.effective_user.id not in ADMINS or cid not in CHANNELS:
        await m.reply_text(
            f"Channel ID: {cid}\nNo import. Only a configured admin can import from a configured channel."
        )
        return
    if m.has_protected_content or not await access(
        ctx.bot, cid, update.effective_user.id
    ):
        await m.reply_text("Import unavailable.")
        return
    ok = index(ctx.bot_data["db"], m, cid, origin.message_id)
    await m.reply_text(
        f"Indexed channel post {origin.message_id}."
        if ok
        else "Skipped. Send a forwarded channel video with its original caption."
    )


async def remove(update, ctx):
    if (
        update.effective_chat.type != "private"
        or update.effective_user.id not in ADMINS
    ):
        return
    try:
        cid, pid = map(int, ctx.args)
    except ValueError:
        import command_menu as cm
        await update.message.reply_text("Use /remove -1001234567890 42",reply_markup=cm.nav("videos","reports"))
        return
    removed = forget(ctx.bot_data["db"], cid, pid)
    await update.message.reply_text(
        "Removed from search." if removed else "Post not indexed."
    )
