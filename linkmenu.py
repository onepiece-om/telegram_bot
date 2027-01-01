"""Private chat: paste one link, then choose what to do with it."""
import asyncio
import json
import math
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from telegram.ext import ApplicationHandlerStop

import chat_safety
import disk_import
import error_report
import download as dl
import extras
import feedback
import monitor
import song_text
import summary

LIFE = 600
INFO = ("details", "subs", "thumb")
HEIGHTS = {"q360": 360, "q480": 480, "q720": 720, "q1080": 1080}
# What people other than the owner may use. Summary needs a paid key.
PUBLIC = ("video", "audio", "details", "thumb", "subs", "close")
INFO_GAP = 30  # seconds between a public user's caption, thumbnail or subtitle requests


def enabled(db):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS link_menu(chat INTEGER PRIMARY KEY, off INTEGER)")
    return db.execute("SELECT 1 FROM link_menu WHERE off=1").fetchone() is None


def keyboard(token, url, owner=True):
    def b(label, action):
        return B(label, callback_data=f"lm:{action}:{token}")

    rows = [[b("🎬 Video", "video"), b("🎵 MP3 audio", "audio")],
            [b("📝 Caption & details", "details"), b("🖼 Thumbnail", "thumb")]]
    if song_text.youtube_id(url):
        subs = b("💬 Subtitles", "subs")
        rows.append([b("🎤 Lyrics", "lyrics"), subs] if owner else [subs])
    if owner and summary.KEY:
        rows.append([b("🧠 Summary", "en"), b("🧠 हिंदी सारांश", "hi")])
    rows.append([b("✖ Close", "close")])
    return K(rows)


def quality_keyboard(token):
    def b(label, action):
        return B(label, callback_data=f"lm:{action}:{token}")

    return K([[b("360p", "q360"), b("480p", "q480")],
              [b("720p", "q720"), b("1080p", "q1080")],
              [b("⬅ Back", "back")]])


async def offer(ctx, chat, url, owner=True):
    pending = ctx.bot_data.setdefault("link_menu", {})
    now = time.monotonic()
    for old in list(pending):
        if pending[old][0] <= now or len(pending) >= 200:
            del pending[old]
    token = secrets.token_hex(6)
    pending[token] = (now + LIFE, chat, url)
    await ctx.bot.send_message(chat_id=chat, text="Is link ka kya karein?",
                               reply_markup=keyboard(token, url, owner))


async def fetch(url, folder, action, owner=True):
    """One yt-dlp run without downloading the media, cookies or bot secrets."""
    flags = {
        "details": ["--dump-single-json"],
        "subs": ["--write-subs", "--write-auto-subs", "--sub-langs", "en,hi",
                 "--sub-format", "srt/vtt/best"],
        "thumb": ["--write-thumbnail"],
    }[action]
    if not owner:
        # "generic" would follow any redirect, so strangers do not get it.
        flags += ["--use-extractors", "default,-generic"]
    if dl.PROXY:
        flags += ["--proxy", dl.PROXY]
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist",
        "--skip-download", "--no-warnings", "--socket-timeout", "20",
        "-o", str(Path(folder) / "file.%(ext)s"), *flags, "--", url,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env)
    try:
        async with asyncio.timeout(90):
            out, _ = await proc.communicate()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise ValueError("extractor")
    return out


async def info_job(ctx, chat, url, action, owner=True):
    async def failed(text):
        await ctx.bot.send_message(chat_id=chat, text=text)
        if not owner:
            await error_report.send(ctx, f"Link menu · {action}", text)

    try:
        with tempfile.TemporaryDirectory(prefix=dl.PREFIX, dir=dl.FOLDER) as folder:
            out = await fetch(url, folder, action, owner)
            if action == "details":
                data = json.loads(out)
                text = "\n\n".join(str(data[k]) for k in ("title", "uploader", "description")
                                   if data.get(k))[:8000]
                await song_text.send(ctx, chat, {}, text or "No caption found.")
                return
            files = [p for p in sorted(Path(folder).iterdir())
                     if p.is_file() and not p.is_symlink() and 0 < p.stat().st_size < 10_000_000]
            if not files:
                await failed("Is link par yeh nahi mila.")
                return
            for path in files[:4]:
                with path.open("rb") as stream:
                    await ctx.bot.send_document(chat_id=chat, document=stream.read(),
                                                filename=path.name)
    except (ValueError, TypeError, AttributeError, OSError, TimeoutError):
        await failed("Is link se yeh nahi nikal paya.")


async def tap(update, ctx):
    q = update.callback_query
    _, action, token = q.data.split(":")
    entry = ctx.bot_data.get("link_menu", {}).get(token)
    chat = q.message.chat_id if q.message else 0
    owner = dl.is_owner(update, ctx)
    if (not entry or entry[0] <= time.monotonic() or (not owner and action not in PUBLIC)
            or chat != q.from_user.id or chat != entry[1]):
        await q.answer("Expired. Link dobara bhejo.", show_alert=True)
        raise ApplicationHandlerStop
    url = entry[2]
    await q.answer()
    if action == "close":
        ctx.bot_data["link_menu"].pop(token, None)
        await q.edit_message_reply_markup(None)
    elif owner and action == "video":
        await q.edit_message_reply_markup(quality_keyboard(token))
    elif owner and action == "back":
        await q.edit_message_reply_markup(keyboard(token, url))
    elif owner and action in HEIGHTS:
        await q.edit_message_reply_markup(keyboard(token, url))
        await run(ctx, chat, url, "video", HEIGHTS[action])
    elif owner:
        await run(ctx, chat, url, action)
    else:
        await run_public(ctx, chat, url, action)
    raise ApplicationHandlerStop


async def run(ctx, chat, url, action, height=None):
    async def say(text):
        await ctx.bot.send_message(chat_id=chat, text=text)

    if not await dl.public(url):
        return await say("That link is not a public web address.")
    if action == "video":
        if monitor.full(ctx.bot_data, True):
            return await say("Download queue full. Try again shortly.")
        feedback.schedule(ctx, dl.job(ctx, chat, {}, url, True, height=height),
                          "Preparing video…")
    elif action == "lyrics":
        await song_text.start(ctx, chat, {}, url)
    elif action in ("audio", "en", "hi"):
        if dl.BUSY.locked():
            return await say("Ek download chal raha hai. Khatam hone ke baad try karo.")
        if action == "audio":
            feedback.schedule(ctx, extras.audio_job(ctx, chat, {}, url), "Preparing audio…")
        elif summary.KEY:
            feedback.schedule(ctx, summary.job(ctx, chat, {}, url, action), "Preparing summary…")
    elif action in INFO:
        feedback.schedule(ctx, info_job(ctx, chat, url, action), "Fetching…")


async def run_public(ctx, user, url, action):
    """Same limits as a public paste. The private chat ID is the user ID."""
    async def say(text):
        await ctx.bot.send_message(chat_id=user, text=text)

    db = ctx.bot_data["db"]
    if action not in PUBLIC or not dl.allowed_site(url) or not await dl.public(url):
        return await say("Send a YouTube, Instagram or Facebook video link (https).")
    if "room" not in ctx.bot_data:
        chat_safety.create(db)
    if chat_safety.restricted(db, user):
        return await say("Video downloads are unavailable for this profile.")
    if action in INFO:
        now = time.monotonic()
        last = ctx.bot_data.setdefault("link_info", {})
        for key in [k for k, at in last.items() if now - at >= INFO_GAP]:
            del last[key]
        if user in last:
            return await say("Thoda ruko, phir try karo.")
        last[user] = now
        return feedback.schedule(ctx, info_job(ctx, user, url, action, False), "Fetching…")
    # Check for a free slot first, so a refusal does not use up the turn.
    if action == "video" and monitor.full(ctx.bot_data, False):
        return await say("Download queue full. Try again shortly.")
    if action == "audio" and dl.BUSY.locked():
        return await say("Ek download chal raha hai. Khatam hone ke baad try karo.")
    left = dl.wait_left(db, user)
    if left:
        return await say(f"One download every 10 minutes. Try again in {math.ceil(left / 60)} min.")
    if action == "video":
        feedback.schedule(ctx, dl.job(ctx, user, {}, url, False), "Preparing video…")
    else:
        feedback.schedule(ctx, extras.audio_job(ctx, user, {}, url, False), "Preparing audio…")


async def command(update, ctx):
    """/ask toggles between the menu and immediate download."""
    if not dl.is_owner(update, ctx) or update.effective_chat.type != "private":
        return
    db = ctx.bot_data["db"]
    off = enabled(db)
    with db:
        db.execute("INSERT OR REPLACE INTO link_menu VALUES(?,?)",
                   (update.effective_chat.id, int(off)))
    await update.message.reply_text(
        "Link menu off. Link bhejte hi video download hoga." if off
        else "Link menu on. Har link par options aayenge.")
