"""Owner's text-only YouTube song lookup. No audio, video, or transcript requests."""

import asyncio
import json
import re
import secrets
import feedback
import time
import unicodedata
from urllib.parse import parse_qs, urlsplit

import aiohttp
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Keyboard
from telegram.ext import ApplicationHandlerStop

import disk_import
import sources

SEARCH = "https://lrclib.net/api/search"
OEMBED = "https://www.youtube.com/oembed"
ID = re.compile(r"[a-zA-Z0-9_-]{11}")
LIMIT = 2_000_000


def youtube_id(value):
    try:
        value = value.strip()
        u = urlsplit(value if "://" in value else "https://" + value)
        if (
            u.scheme not in ("https", "http")
            or u.username is not None
            or u.port
            or "\\" in value
        ):
            return None
        parts = u.path.strip("/").split("/")
        if u.hostname in ("youtu.be", "www.youtu.be") and len(parts) == 1:
            vid = parts[0]
        elif u.hostname in (
            "www.youtube.com",
            "youtube.com",
            "music.youtube.com",
            "m.youtube.com",
        ):
            if parts == ["watch"]:
                vs = parse_qs(u.query).get("v", [])
                vid = vs[0] if len(vs) == 1 else ""
            elif len(parts) == 2 and parts[0] in ("shorts", "embed", "live"):
                vid = parts[1]
            else:
                return None
        else:
            return None
        return vid if ID.fullmatch(vid) else None
    except ValueError:
        return None


async def read(session, endpoint, **params):
    async with session.get(
        endpoint,
        params=params,
        allow_redirects=False,
        headers={
            "User-Agent": "FindBuddy/1.0 (https://github.com/onepiece-om/telegram_bot)"
        },
        timeout=aiohttp.ClientTimeout(total=6),
    ) as response:
        if response.status != 200:
            raise ValueError("lookup failed")
        buf = bytearray()
        async for part in response.content.iter_chunked(32768):
            buf.extend(part)
            if len(buf) > LIMIT:
                raise ValueError("oversize")
        return json.loads(buf)


async def metadata(session, vid):
    if sources.YOUTUBE_API_KEY:
        try:
            data = await read(
                session,
                sources.YOUTUBE_VIDEOS_URL,
                id=vid,
                part="snippet",
                fields="items(snippet(title,channelTitle))",
                key=sources.YOUTUBE_API_KEY,
            )
            item = data["items"][0]["snippet"]
            if item.get("title"):
                return item["title"], item.get("channelTitle", "")
        except (
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            ValueError,
            aiohttp.ClientError,
            TimeoutError,
        ):
            pass
    data = await read(
        session, OEMBED, url="https://www.youtube.com/watch?v=" + vid, format="json"
    )
    return data["title"], data.get("author_name", "")


def clean(s):
    s = re.sub(
        r"(?i)\b(?:official|full|hd|4k|8k|music|video|song|audio|lyrical|lyrics|visualizer)\b",
        " ",
        s,
    )
    return " ".join(s.strip(" -:|").split())


def norm(s):
    # Preserve vowel signs and combining marks in Indic scripts.
    s = unicodedata.normalize("NFKC", s).casefold()
    return " ".join(
        "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in s).split()
    )


def queries(title):
    base = re.sub(r"\([^)]*\)|\[[^]]*\]|#\S+", " ", title)
    parts = re.split(r"\s*[:|｜•–—]\s*|\s+-\s+", base)
    result = []
    for part in parts:
        piece = clean(part)
        if norm(piece) and piece not in result and len(piece) <= 135:
            result.append(piece)
    return result[:3] or [title[:120]]


def choose(rows, title, author):
    original = " " + norm(title + " " + author) + " "
    wanted = {norm(q) for q in queries(title)}
    found = {}
    for rec in rows:
        if not isinstance(rec, dict) or rec.get("instrumental"):
            continue
        track, artist = rec.get("trackName"), rec.get("artistName")
        text = rec.get("plainLyrics")
        if not all(isinstance(x, str) and x.strip() for x in (track, artist, text)):
            continue
        if len(text) > 24000 or len(artist) > 250 or len(track) > 250:
            continue
        name = norm(track)
        short = norm(re.split(r"(?i)\s*(?:\(|\[|\s-\s|\bfeat\.)", track)[0])
        if not short or not (
            name in wanted or short in wanted or " " + short + " " in original
        ):
            continue
        if any(
            word in name.split() and word not in original.split()
            for word in (
                "remix",
                "cover",
                "karaoke",
                "instrumental",
                "slowed",
                "sped",
                "live",
                "reprise",
                "lofi",
            )
        ):
            continue
        acts = [norm(x) for x in re.split(r"[,;&/]|\s+feat\.?\s+", artist, flags=re.I)]
        singer = any(a and " " + a + " " in original for a in acts)
        album = (
            norm(rec.get("albumName") or "")
            if isinstance(rec.get("albumName"), str)
            else ""
        )
        album_match = bool(
            album and album not in (short, name) and " " + album + " " in original
        )
        score = (
            (6 if name in wanted else 5 if short in wanted else 2)
            + 5 * singer
            + 2 * album_match
        )
        key = (name, norm(artist))
        if key not in found:
            found[key] = (score, track, artist, text.strip())
    return sorted(found.values(), key=lambda r: -r[0])[:5]


async def lookup(session, vid):
    title, author = await metadata(session, vid)
    if not isinstance(title, str) or not title:
        raise ValueError("missing title")
    rows = []
    results = []
    terms = queries(title)
    if len(terms) >= 2 and norm(terms[0]) in norm(author or ""):
        terms[0], terms[1] = terms[1], terms[0]
    for query in terms[:2]:
        try:
            batch = await read(session, SEARCH, track_name=query)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            if results:
                break
            raise
        if not isinstance(batch, list):
            raise ValueError("invalid search")
        rows.extend(batch)
        results = choose(rows, title, author or "")
        if results and results[0][0] >= 8:
            break
    return results


async def send(ctx, chat, topic, text):
    while text:
        end = len(text)
        if end > 1900:
            end = text.rfind("\n", 0, 1900) + 1 or 1900
        part, text = text[:end], text[end:]
        if part.strip():
            await ctx.bot.send_message(
                chat_id=chat, text=part, disable_web_page_preview=True, **topic
            )


def scope(ctx, chat, topic):
    return (ctx.bot.id, chat, topic.get("message_thread_id") or 0)


async def deliver(ctx, chat, topic, vid):
    try:
        async with asyncio.timeout(20):
            choices = await lookup(ctx.bot_data["session"], vid)
    except (
        aiohttp.ClientError,
        TimeoutError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
    ):
        choices = None
    if not await disk_import.safe(ctx, chat, topic):
        return
    if choices is None:
        return await send(
            ctx,
            chat,
            topic,
            "Lyrics lookup abhi nahi ho paya. Thodi der baad try karo.",
        )
    if not choices:
        return await send(ctx, chat, topic, "Is gaane ke lyrics nahi mile.")
    if len(choices) == 1 or choices[0][0] >= choices[1][0] + 3:
        return await send(ctx, chat, topic, choices[0][3])
    # Never silently pick between close versions.
    token = secrets.token_hex(6)
    data = ctx.bot_data.setdefault("song_choices", {})
    for old in list(data):
        if data[old][0] <= time.monotonic() or len(data) >= 8:
            del data[old]
    data[token] = (time.monotonic() + 180, scope(ctx, chat, topic), choices)
    buttons = [
        [Button((track[:32] + " · " + artist[:28]), callback_data=f"song:{token}:{i}")]
        for i, (_, track, artist, _) in enumerate(choices)
    ]
    await ctx.bot.send_message(
        chat_id=chat, text="Kaunsa version?", reply_markup=Keyboard(buttons), **topic
    )


async def start(ctx, chat, topic, link):
    if not await disk_import.safe(ctx, chat, topic):
        return
    vid = youtube_id(link)
    if not vid:
        return await send(
            ctx, chat, topic, "Use /lyrics followed by one YouTube song link."
        )
    if ctx.bot_data.get("song_busy"):
        return await send(
            ctx,
            chat,
            topic,
            "Pehle gaane ka lookup chal raha hai. Thodi der baad try karo.",
        )
    ctx.bot_data["song_busy"] = True

    async def work():
        try:
            await deliver(ctx, chat, topic, vid)
        finally:
            ctx.bot_data.pop("song_busy", None)

    feedback.schedule(ctx, work(), "Looking up lyrics…")


async def select(update, ctx):
    q = update.callback_query
    msg = q.message
    _, token, index = q.data.split(":")
    entry = ctx.bot_data.get("song_choices", {}).get(token)
    topic = {"message_thread_id": getattr(msg, "message_thread_id", None)}
    if (
        not msg
        or not entry
        or entry[0] <= time.monotonic()
        or q.from_user.id != ctx.bot_data.get("support_owner")
        or scope(ctx, msg.chat_id, topic) != entry[1]
        or int(index) >= len(entry[2])
        or not await disk_import.safe(ctx, msg.chat_id, topic)
    ):
        await q.answer("Unavailable")
        raise ApplicationHandlerStop
    ctx.bot_data["song_choices"].pop(token, None)
    await q.answer()
    await send(ctx, msg.chat_id, topic, entry[2][int(index)][3])
    raise ApplicationHandlerStop
