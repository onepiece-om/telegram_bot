"""Downloader: /dl LINK.

The owner: no waiting, any public link, in the support group topic or private chat.
Everyone else: private chat only, a few video sites, one video per 10 minutes.
In the group topic a pasted link is enough after one /dl there.
"""

import asyncio
import ipaddress
import logging
import math
import os
import re
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import aiohttp
from telegram.error import BadRequest, TelegramError
from telegram.ext import ApplicationHandlerStop

import reels

LOG = logging.getLogger(__name__)
# A local Bot API server accepts files up to 2000 MB, the public one only 50 MB.
LOCAL = bool(os.environ.get("BOT_API_URL"))
LIMIT = (1900 if LOCAL else 49) * 1024 * 1024
TIMEOUT = 3600 if LOCAL else 600
FOLDER = os.environ.get("DOWNLOAD_DIR") or None  # must be shared with the local server
BUSY = asyncio.Lock()
KEEP = 600  # The file is removed from the Telegram topic after 10 minutes.
PREFIX = "findbuddy-dl-"
# Limits for people other than the owner.
PUBLIC_LIMIT = min(LIMIT, 200 * 1024 * 1024)
PUBLIC_TIMEOUT = 600
WAIT = 600
SITES = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "instagram.com", "www.instagram.com",
    "facebook.com", "www.facebook.com", "m.facebook.com", "fb.watch",
}
LINK = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


class TooBig(Exception):
    pass


async def public(url):
    """Only http(s) links whose host resolves to public addresses."""
    try:
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username:
            return False
        found = await asyncio.get_running_loop().getaddrinfo(
            u.hostname, u.port or 443, type=socket.SOCK_STREAM
        )
        return bool(found) and all(
            ipaddress.ip_address(x[4][0].split("%")[0]).is_global for x in found
        )
    except (ValueError, OSError):
        return False


async def direct(session, url, folder):
    """Save a plain file link. Returns None for a web page."""
    for _ in range(5):
        if not await public(url):
            raise ValueError("blocked address")
        async with session.get(
            url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=TIMEOUT)
        ) as r:
            if r.status in (301, 302, 303, 307, 308):
                url = urljoin(url, r.headers.get("Location", ""))
                continue
            if r.status != 200 or r.content_type in ("text/html", "application/xhtml+xml"):
                return None
            if (r.content_length or 0) > LIMIT:
                raise TooBig
            name = (r.content_disposition and r.content_disposition.filename) or unquote(
                urlsplit(url).path.rsplit("/", 1)[-1]
            )
            name = re.sub(r"[^\w .()-]", "_", name).strip(" .")[-100:] or "download"
            path = Path(folder) / name
            size = 0
            with path.open("wb") as f:
                async for chunk in r.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > LIMIT:
                        raise TooBig
                    f.write(chunk)
            return path
    raise ValueError("too many redirects")


def allowed_site(url):
    try:
        u = urlsplit(url)
        return (u.scheme == "https" and "\\" not in url and not u.username
                and u.port is None and u.hostname in SITES)
    except ValueError:
        return False


def is_owner(update, ctx):
    owner = ctx.bot_data.get("support_owner")
    return bool(owner) and str(update.effective_user.id) == str(owner)


def wait_left(db, user):
    """Seconds until this user may download again. 0 books the next slot."""
    now = int(time.time())
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS dl_use(user INTEGER PRIMARY KEY, at INTEGER)")
        row = db.execute("SELECT at FROM dl_use WHERE user=?", (user,)).fetchone()
        if row and row[0] + WAIT > now:
            return row[0] + WAIT - now
        db.execute("INSERT OR REPLACE INTO dl_use VALUES(?,?)", (user, now))
    return 0


async def media(url, folder, owner=True):
    """Video or audio from a web page, using yt-dlp without the bot's secrets."""
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "yt_dlp",
        "--ignore-config", "--no-playlist", "--no-progress",
        "--max-filesize", str(LIMIT if owner else PUBLIC_LIMIT),
        # "generic" would follow any redirect, so strangers do not get it.
        *([] if owner else ["--use-extractors", "default,-generic",
                            "--playlist-items", "1", "--match-filters", "!is_live"]),
        "-S", "res:480,ext",
        "--paths", folder, "-o", "%(title).80B.%(ext)s",
        "--", url,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    try:
        async with asyncio.timeout(TIMEOUT if owner else PUBLIC_TIMEOUT):
            _, err = await proc.communicate()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        LOG.warning("yt-dlp: %s", err.decode("utf-8", "replace")[-300:])
        raise ValueError("unsupported")
    files = [p for p in Path(folder).iterdir() if p.suffix not in (".part", ".ytdl")]
    if not files:
        raise TooBig
    return max(files, key=lambda p: p.stat().st_size)


async def upload(ctx, chat, topic, path):
    options = dict(chat_id=chat, filename=path.name, read_timeout=TIMEOUT,
                   write_timeout=TIMEOUT, **topic)
    if LOCAL:
        # The local server reads the file from disk, so it is never held in memory.
        os.chmod(path.parent, 0o755)
        os.chmod(path, 0o644)
        return await ctx.bot.send_document(document=path, **options)
    else:
        with path.open("rb") as f:
            return await ctx.bot.send_document(document=f, **options)


def table(db):
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS dl_expire(chat INTEGER, mid INTEGER, due INTEGER)"
        )


def expire_later(db, chat, mid):
    table(db)
    with db:
        db.execute(
            "INSERT INTO dl_expire VALUES(?,?,?)", (chat, mid, int(time.time()) + KEEP)
        )


async def expire(bot, db):
    """Delete sent files that are due. Network errors are retried next round."""
    table(db)
    rows = db.execute(
        "SELECT rowid,chat,mid FROM dl_expire WHERE due<=?", (int(time.time()),)
    ).fetchall()
    for row, chat, mid in rows:
        try:
            await bot.delete_message(chat_id=chat, message_id=mid)
        except BadRequest:
            pass  # Already deleted, or too old to delete.
        except TelegramError:
            continue
        with db:
            db.execute("DELETE FROM dl_expire WHERE rowid=?", (row,))


def first_link(text):
    found = LINK.search(text)
    return found.group(0).rstrip(".,;:!?") if found else ""


def topics(db):
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS dl_topic(chat INTEGER PRIMARY KEY, topic INTEGER)")


def remember(db, chat, topic):
    """The topic where /dl was last used accepts pasted links."""
    topics(db)
    with db:
        db.execute("INSERT OR REPLACE INTO dl_topic VALUES(?,?)", (chat, topic))


def is_download_topic(db, chat, topic):
    topics(db)
    row = db.execute("SELECT topic FROM dl_topic WHERE chat=?", (chat,)).fetchone()
    return topic is not None and row is not None and row[0] == topic


def clean_leftovers():
    """A restart in the middle of a job can leave its folder behind."""
    for path in Path(FOLDER or tempfile.gettempdir()).glob(PREFIX + "*"):
        shutil.rmtree(path, ignore_errors=True)


async def worker(app):
    clean_leftovers()
    while True:
        try:
            await expire(app.bot, app.bot_data["db"])
        except Exception as err:  # noqa: BLE001
            LOG.warning("File cleanup failed (%s)", type(err).__name__)
        await asyncio.sleep(30)


async def job(ctx, chat, topic, url, owner=True):
    limit = LIMIT if owner else PUBLIC_LIMIT
    async def say(text):
        await ctx.bot.send_message(chat_id=chat, text=text, **topic)

    async with BUSY:
        try:
            if FOLDER:
                os.makedirs(FOLDER, exist_ok=True)
            if LOCAL and shutil.disk_usage(FOLDER or tempfile.gettempdir()).free < 2 * limit:
                await say("Not enough free disk space on the server.")
                return
            with tempfile.TemporaryDirectory(prefix=PREFIX, dir=FOLDER) as folder:
                path = await direct(ctx.bot_data["session"], url, folder) if owner else None
                if path is None:
                    path = await media(url, folder, owner)
                if path.stat().st_size > limit:
                    raise TooBig
                sent = await upload(ctx, chat, topic, path)
                expire_later(ctx.bot_data["db"], chat, sent.message_id)
                await say("This file will be deleted from here in 10 minutes. Save or forward it to keep it.")
        except TooBig:
            await say(f"File is over the {limit // 1048576} MB limit.")
        except TelegramError:
            await say("Downloaded, but the upload to Telegram failed.")
        except (ValueError, OSError, TimeoutError, aiohttp.ClientError) as err:
            LOG.warning("Download failed (%s)", type(err).__name__)
            await say("Could not download this link.")


async def start(update, ctx):
    chat = update.effective_chat
    private = chat.type == "private"
    if not private and not reels.allowed(update, ctx):
        return
    owner = not private or is_owner(update, ctx)
    msg = update.effective_message
    topic = {"message_thread_id": msg.message_thread_id}
    if not private and msg.text.startswith("/") and msg.message_thread_id is not None:
        remember(ctx.bot_data["db"], update.effective_chat.id, msg.message_thread_id)
    # Take the first link and ignore any other text pasted with it.
    url = first_link(msg.text)
    if not url:
        text = "Use: /dl https://..."
    elif not owner and not allowed_site(url):
        text = "Send a YouTube, Instagram or Facebook video link (https)."
    elif not await public(url):
        text = "That link is not a public web address."
    elif BUSY.locked():
        text = "One download is already running. Try again when it finishes."
    elif not owner and (left := wait_left(ctx.bot_data["db"], update.effective_user.id)):
        text = f"One video every 10 minutes. Try again in {math.ceil(left / 60)} min."
    else:
        text = "Downloading…"
    await ctx.bot.send_message(chat_id=chat.id, text=text, **topic)
    if text == "Downloading…":
        # Runs in the background so other users are not kept waiting.
        ctx.application.create_task(job(ctx, chat.id, topic, url, owner))


async def pasted(update, ctx):
    """A link without /dl, only in the download topic."""
    msg = update.effective_message
    if not first_link(msg.text) or not is_download_topic(
        ctx.bot_data["db"], update.effective_chat.id, msg.message_thread_id
    ):
        return
    if not reels.allowed(update, ctx):
        return
    await start(update, ctx)
    raise ApplicationHandlerStop  # Keep other handlers away from this link.
