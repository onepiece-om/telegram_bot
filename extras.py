"""Private media controls, local audio extraction, opt-in history and chat matching."""

import asyncio, contextvars, os, shutil, tempfile
from pathlib import Path
from urllib.parse import urlsplit
import aiohttp, imageio_ffmpeg
import error_report
import feedback
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop


import disk_import, panel, reels, vacancies as v

QUALITY = contextvars.ContextVar("quality", default=480)
OPTIONS = {"360", "480", "720", "1080"}
LANG = (
    "Any",
    "Hindi",
    "English",
    "Hinglish",
    "Bhojpuri",
    "Bengali",
    "Tamil",
    "Telugu",
    "Malayalam",
    "Marathi",
)
TOPIC = (
    "Any",
    "Study",
    "Gaming",
    "Movies",
    "Music",
    "Jobs",
    "Sports",
    "Travel",
    "Tech",
)


def setup(db):
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_choice(uid INTEGER,kind TEXT,val TEXT,PRIMARY KEY(uid,kind))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_history(uid INTEGER,kind TEXT,site TEXT,stamp INTEGER)"
        )
        db.execute("DELETE FROM fb_history WHERE stamp<unixepoch()-604800")


def get(db, uid, k, default="Any"):
    row = db.execute(
        "SELECT val FROM fb_choice WHERE uid=? AND kind=?", (uid, k)
    ).fetchone()
    return row[0] if row else default


def put(db, uid, k, value):
    with db:
        if value == "Any":
            db.execute("DELETE FROM fb_choice WHERE uid=? AND kind=?", (uid, k))
        else:
            db.execute(
                "INSERT OR REPLACE INTO fb_choice VALUES(?,?,?)", (uid, k, value)
            )


def score(p, q):
    return (
        int(p.language == q.language and p.language != "Any") * 4
        + int(p.interest == q.interest and p.interest != "Any") * 2
        + int(q.language == "Any" and p.language != "Any")
    )


def record(ctx, url, kind):
    db = ctx.bot_data["db"]
    uid = ctx.bot_data.get("support_owner")
    if not uid or get(db, uid, "history", "off") != "on":
        return
    host = urlsplit(url).hostname or ""
    site = next(
        (
            s
            for s in (
                "instagram.com",
                "youtube.com",
                "youtu.be",
                "diskwala.com",
                "facebook.com",
            )
            if host == s or host.endswith("." + s)
        ),
        "Other",
    )
    with db:
        db.execute(
            "INSERT INTO fb_history VALUES(?,?,?,unixepoch())", (uid, kind, site)
        )
        db.execute(
            "DELETE FROM fb_history WHERE uid=? AND rowid NOT IN(SELECT rowid FROM fb_history WHERE uid=? ORDER BY rowid DESC LIMIT 20)",
            (uid, uid),
        )


def menu(db, uid, kind):
    rows = []
    if kind == "match":
        text = (
            "Random chat · preferences\n"
            + get(db, uid, "language")
            + " · "
            + get(db, uid, "interest")
            + "\nWe prioritise similar choices within your age pool. Other matches are possible. Preferences stay private. Choose Any to clear."
        )
        for label, values in [("language", LANG), ("interest", TOPIC)]:
            for i in range(0, len(values), 3):
                rows.append(
                    [
                        B(
                            (
                                ("✓ " if get(db, uid, label) == a else "")
                                + (a if a != "Any" else "Any " + label)
                            ),
                            callback_data="pref:" + label + ":" + a,
                        )
                        for a in values[i : i + 3]
                    ]
                )
        rows.append([B("Start chat", callback_data="hub:chat")])
    elif kind == "quality":
        current = get(db, uid, "quality", "480")
        text = (
            f"🎬 Video quality · Owner only\nSelected · {current}p\n"
            "Applies across chats when formats are available. "
            "Direct files keep their original quality."
        )
        buttons = [
            B(("✓ " if n == current else "") + n + "p", callback_data="pref:quality:" + n)
            for n in sorted(OPTIONS, key=int)
        ]
        rows = [buttons[:2], buttons[2:]]
    else:
        state = get(db, uid, "history", "off")
        text = (
            "Download history · "
            + state
            + "\nLast 20 successes, up to 7 days. Site category and time only. Turning off clears history."
        )
        for kind, site, stamp in db.execute(
            "SELECT kind,site,stamp FROM fb_history WHERE uid=? AND stamp>=unixepoch()-604800 ORDER BY rowid DESC",
            (uid,),
        ):
            text += f"\n{v.datetime.fromtimestamp(stamp,v.IST):%d %b %H:%M} · {kind} · {site}"
        rows = [
            [
                B(a.title(), callback_data="pref:history:" + a)
                for a in ("on", "off", "clear")
            ]
        ]
    return text, K(rows)


async def quality(update, ctx):
    """One owner preference across chats. Never pass controls to chat relays."""
    q = update.callback_query
    user, chat, msg = update.effective_user, update.effective_chat, update.effective_message
    if not (
        user and not user.is_bot and user.id == ctx.bot_data.get("support_owner")
        and chat and chat.type in ("private", "group", "supergroup")
        and (chat.type != "private" or chat.id == user.id)
        and msg and msg.is_accessible and msg.from_user
        and msg.from_user.id == (ctx.bot.id if q else user.id)
        and not msg.sender_chat and not msg.via_bot and not msg.forward_origin
        and not getattr(msg, "business_connection_id", None)
    ):
        if q:
            await q.answer("Only the owner can change video quality.")
        raise ApplicationHandlerStop

    db = ctx.bot_data["db"]
    if q:
        value = q.data.removeprefix("pref:quality:")
        if value not in OPTIONS:
            await q.answer("Open /quality again.")
            raise ApplicationHandlerStop
    else:
        args = ctx.args or []
        value = args[0].lower().removesuffix("p") if len(args) == 1 else ""
    if value in OPTIONS:
        put(db, user.id, "quality", value)
    text, kb = menu(db, user.id, "quality")
    if q:
        from bot_final import edit

        await q.answer(f"{value}p saved")
        await edit(msg, text, kb)
    else:
        topic = {}
        if msg.is_topic_message and msg.message_thread_id:
            topic["message_thread_id"] = msg.message_thread_id
        await ctx.bot.send_message(
            chat_id=chat.id, text=text, reply_markup=kb, **topic
        )
    raise ApplicationHandlerStop


async def settings(update, ctx):
    q = update.callback_query
    if not panel.private(update):
        return
    uid = update.effective_user.id
    db = ctx.bot_data["db"]
    if q:
        _, key, arg = q.data.split(":")
        kind = "match" if key in ("language", "interest", "match") else key
    else:
        head, *args = update.message.text.strip().split()
        kind = key = head.split("@")[0][1:].lower()
        arg = args[0].lower().removesuffix("p") if args else ""
    if kind != "match" and not panel.owner(update, ctx):
        if q:
            await q.answer("Unavailable")
        return
    if q:
        await q.answer()
    if arg in {
        "history": ("on", "off", "clear"),
        "interest": TOPIC,
        "language": LANG,
    }.get(key, ()):
        if key == "history" and arg != "on":
            with db:
                db.execute("DELETE FROM fb_history WHERE uid=?", (uid,))
        if arg != "clear":
            put(db, uid, key, arg)
    text, kb = menu(db, uid, kind)
    if q and key != "match":
        from bot_final import edit

        return await edit(q.message, text, kb)
    await ctx.bot.send_message(
        chat_id=uid, text=text, reply_markup=kb, protect_content=(kind == "match")
    )


async def convert(path, output, limit):
    """Use a single local media input, no playlists, network URLs or attached art."""
    import download as dl

    binary = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    proc = await asyncio.create_subprocess_exec(
        binary,
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        "mov,matroska,webm,avi,flv,mpeg,mpegts,ogg,asf,mp3,wav,aac",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-map_metadata",
        "-1",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "160k",
        "-fs",
        str(limit + 65536),
        "-n",
        str(output),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(dl.TIMEOUT):
            await proc.wait()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode or not output.is_file() or output.stat().st_size < 100:
        raise dl.Failed("No readable audio track found.")
    if output.stat().st_size >= limit:
        raise dl.TooBig


async def audio_job(ctx, chat, topic, url, owner=True):
    import download as dl

    limit = dl.LIMIT if owner else dl.PUBLIC_LIMIT

    async with dl.BUSY:
        try:
            if dl.FOLDER:
                os.makedirs(dl.FOLDER, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=dl.PREFIX, dir=dl.FOLDER) as folder:
                session = ctx.bot_data["session"]
                hint = {}
                path = None
                if owner:  # Strangers only get the supported video sites.
                    try:
                        path = await dl.direct(session, url, folder, hint)
                    except (aiohttp.ClientError, TimeoutError):
                        pass
                if path is None and dl.diskwala(url):
                    if hint.get("download"):
                        path = await dl.direct(
                            session, hint["download"], folder, video_only=True
                        )
                    if path is None:
                        raise dl.Failed("Direct video unavailable.")
                if path is None:
                    path = await dl.media(url, folder, owner)
                if path.stat().st_size > limit:
                    raise dl.TooBig
                out = Path(folder) / "FindBuddy-audio.mp3"
                if path == out:
                    out = Path(folder) / "FindBuddy-converted.mp3"
                feedback.stage("Converting to MP3…")
                await convert(path, out, limit)
                if owner and not await disk_import.safe(ctx, chat, topic):
                    return
                if dl.LOCAL:
                    os.chmod(folder, 0o755)
                    os.chmod(out, 0o644)
                feedback.stage("Sending audio…")
                with out.open("rb") as stream:
                    sent = await ctx.bot.send_audio(
                        chat_id=chat,
                        audio=out if dl.LOCAL else stream,
                        filename="audio.mp3",
                        read_timeout=dl.TIMEOUT,
                        write_timeout=dl.TIMEOUT,
                        **topic,
                    )
                dl.expire_later(ctx.bot_data["db"], chat, sent.message_id)
                if owner:
                    record(ctx, url, "MP3")
                return
        except (
            OSError,
            ValueError,
            dl.TooBig,
            TelegramError,
            aiohttp.ClientError,
            TimeoutError,
            dl.ReelFailure,
        ) as e:
            panel.error(ctx.bot_data, ctx.bot.id, "Audio " + type(e).__name__)
            error = (
                "File too large."
                if isinstance(e, dl.TooBig)
                else "Could not extract audio. Use a supported video with an audio track."
            )
        if not owner:
            await error_report.send(ctx, "Audio", error)
        if not owner or await disk_import.safe(ctx, chat, topic):
            await ctx.bot.send_message(chat_id=chat, text=error, **topic)


async def audio(update, ctx):
    import download as dl

    m = update.message
    if (
        not dl.is_owner(update, ctx)
        or m.sender_chat
        or m.forward_origin
        or m.via_bot
        or m.from_user.is_bot
        or getattr(m, "business_connection_id", None)
    ):
        return
    topic = {"message_thread_id": m.message_thread_id}
    if m.chat.type != "private" and not reels.allowed(update, ctx):
        return
    if not await disk_import.safe(ctx, m.chat_id, topic):
        return
    link = dl.first_link(m.text) or dl.first_link(
        m.reply_to_message.text or "" if m.reply_to_message else ""
    )
    if not link or not await dl.public(link):
        text = "Use /audio with a public video you have permission to convert."
    elif dl.BUSY.locked():
        text = "Another download is running. Try again after it finishes."
    else:
        feedback.schedule(ctx, audio_job(ctx, m.chat_id, topic, link), "Preparing audio…")
        return
    await ctx.bot.send_message(chat_id=m.chat_id, text=text, **topic)
