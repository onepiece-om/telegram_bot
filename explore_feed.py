"""Private Explore catalogue. Only metadata, source references and preferences persist."""

import asyncio
from contextlib import asynccontextmanager
import hashlib
import logging
import random
import secrets
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

import aiohttp
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K, WebAppInfo
from telegram.error import TelegramError, BadRequest

import channel
import download as dl
import panel
import terabox as tb

LOG = logging.getLogger(__name__)
NASA = "https://images-api.nasa.gov"
FILTERS = ("all", "tera", "channel", "nasa", "saved", "liked", "history", "popular")
LABEL = {"tera": "TeraBox", "channel": "Telegram", "nasa": "NASA"}
HELP = """Explore · Private sources

/explore channel @channelname
/explore channel -1001234567890
/explore folder SHARE_URL
/explore discover moon
/explore sources
/explore remove ID
/explore search words
/explore sync

Add FindBuddy to your channel first. Only new or edited posts are delivered. Use #noindex to skip a post. Choose a public TeraBox share you may access. NASA discovery works independently."""


def title(value):
    return (
        " ".join(re.sub(r"https?://\S+", "", str(value), flags=re.I).split())[:130]
        or "Video"
    )


def ident(kind, *parts):
    return hashlib.sha256("\0".join((kind, *parts)).encode()).hexdigest()[:24]


def nasa_asset(href):
    if not isinstance(href, str) or not re.fullmatch(
        r"https?://images-assets\.nasa\.gov/video/[^?#\s]+\.mp4", href, re.I
    ):
        return None
    return "https://" + href.split("://", 1)[1]


class Feed:
    def __init__(self, app):
        self.app, self.bot, self.db = app, app.bot, app.bot_data["db"]
        self.owner = app.bot_data["support_owner"]
        self.scope = f"{self.bot.id}.{self.owner}"
        self.wake = asyncio.Event()
        self.worker = self.delivery = self.runner = self.session = None
        self.streams = asyncio.Semaphore(2)
        # Keep the legacy /dl, /audio and /summary queue free even during a long transfer.
        self.transfer = asyncio.Lock()
        self.search = ""
        self.sync_lock = asyncio.Lock()
        self.checking = False
        self.pending_folder = None
        self.refreshing = False
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS xp_source(
          id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, kind TEXT, ref TEXT, label TEXT,
          parent INTEGER DEFAULT 0, post INTEGER DEFAULT 0, due INTEGER DEFAULT 0,
          state TEXT DEFAULT 'Waiting', UNIQUE(scope,kind,ref,parent,post));
        CREATE TABLE IF NOT EXISTS xp_video(
          seq INTEGER PRIMARY KEY, scope TEXT, sid INTEGER, post INTEGER,
          vid TEXT, kind TEXT, title TEXT, ref TEXT, fid TEXT, size INTEGER,
          UNIQUE(scope,sid,post,vid));
        CREATE INDEX IF NOT EXISTS xp_lookup ON xp_video(scope,vid);
        CREATE TABLE IF NOT EXISTS xp_mark(
          scope TEXT, vid TEXT, saved INTEGER DEFAULT 0, liked INTEGER DEFAULT 0,
          played INTEGER DEFAULT 0, views INTEGER DEFAULT 0, PRIMARY KEY(scope,vid));
        CREATE TABLE IF NOT EXISTS xp_init(scope TEXT PRIMARY KEY);
        """)
        first = self.sql("INSERT OR IGNORE INTO xp_init VALUES(?)").rowcount
        if first:
            self.add("nasa", "@daily", "NASA · Daily picks")
        self.db.commit()
        for cid in channel.CHANNELS if first else ():
            sid = self.add("channel", str(cid), str(cid))
            self.backfill(sid, cid)

    def sql(self, query, *args):
        return self.db.execute(query, (self.scope, *args))

    def add(self, kind, ref, label, parent=0, post=0):
        with self.db:
            self.sql(
                """INSERT OR IGNORE INTO xp_source(scope,kind,ref,label,parent,post,due)
                VALUES(?,?,?,?,?,?,?)""",
                kind,
                ref,
                label,
                parent,
                post,
                2**40 if kind == "channel" else 0,
            )
            sid = self.sql(
                """SELECT id FROM xp_source WHERE scope=? AND kind=? AND ref=?
                AND parent=? AND post=?""",
                kind,
                ref,
                parent,
                post,
            ).fetchone()[0]
        self.wake.set()
        return sid

    async def offer_folder(self, link):
        token = secrets.token_hex(10)
        self.pending_folder = (token, time.monotonic() + 300, tb.clean(link))
        asyncio.get_running_loop().call_later(300, self.forget_offer, token)
        await self.bot.send_message(
            self.owner,
            "TeraBox · Multiple files. Add this share to your private Explore to select a video. The button expires in 5 minutes.",
            reply_markup=K([[button("Add to Explore", "add:" + token)]]),
        )

    def forget_offer(self, token):
        if self.pending_folder and self.pending_folder[0] == token:
            self.pending_folder = None

    def backfill(self, sid, cid):
        if cid not in channel.CHANNELS:
            return
        with self.db:
            rows = self.db.execute(
                """SELECT post,title FROM videos WHERE channel=? AND
                (media='Video' OR media LIKE 'Video · %') ORDER BY post DESC LIMIT 100""",
                (cid,),
            )
            for post, name in reversed(rows.fetchall()):
                self.put(
                    sid, "channel", name, str(post), post=post, unique=f"{cid}.{post}"
                )

    def drop(self, sid, post=None):
        if post is None:
            self.sql(
                """DELETE FROM xp_video WHERE scope=? AND (sid=? OR sid IN
                (SELECT id FROM xp_source WHERE parent=?))""",
                sid,
                sid,
            )
            self.sql(
                "DELETE FROM xp_source WHERE scope=? AND (id=? OR parent=?)", sid, sid
            )
        else:
            self.sql(
                """DELETE FROM xp_video WHERE scope=? AND ((sid=? AND post=?) OR sid IN
                (SELECT id FROM xp_source WHERE parent=? AND post=?))""",
                sid,
                post,
                sid,
                post,
            )
            self.sql(
                "DELETE FROM xp_source WHERE scope=? AND parent=? AND post=?", sid, post
            )

    def put(self, sid, kind, name, ref, fid="", size=0, post=0, unique=""):
        vid = ident(kind, unique or ref, fid)
        self.sql(
            """INSERT INTO xp_video(scope,sid,post,vid,kind,title,ref,fid,size)
            VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(scope,sid,post,vid) DO UPDATE SET
            title=excluded.title,ref=excluded.ref,size=excluded.size""",
            sid,
            post,
            vid,
            kind,
            title(name),
            ref,
            fid,
            size,
        )
        return vid

    def ingest(self, msg):
        row = self.sql(
            "SELECT id FROM xp_source WHERE scope=? AND kind='channel' AND ref=?",
            str(msg.chat_id),
        ).fetchone()
        if not row:
            return
        sid, post = row[0], msg.message_id
        text = msg.caption or msg.text or ""
        with self.db:
            self.drop(sid, post)
            if (
                msg.has_protected_content
                or getattr(msg.chat, "has_protected_content", False)
                or "#noindex" in text.lower()
                or getattr(msg, "paid_media", None)
            ):
                return
            video = msg.video or msg.document
            if video and (msg.video or video.mime_type == "video/mp4"):
                self.put(
                    sid,
                    "channel",
                    text or video.file_name or "Channel video",
                    str(post),
                    size=video.file_size or 0,
                    post=post,
                    unique=video.file_unique_id,
                )
            urls = re.findall(r"https://[^\s<>]+", text)
            urls += [e.url for e in (*msg.entities, *msg.caption_entities) if e.url]
            if msg.reply_markup:
                urls += [
                    b.url
                    for line in msg.reply_markup.inline_keyboard
                    for b in line
                    if b.url
                ]
            links = set()
            for raw in urls:
                try:
                    links.add(tb.clean(raw.rstrip(".,!?)];")))
                except (ValueError, tb.Error):
                    continue
                if len(links) >= 6:
                    break
            for link in links:
                self.add("link", link, "Channel share", sid, post)

    def items(self, mode="all", query=""):
        condition = {
            "saved": "saved=1",
            "liked": "liked=1",
            "history": "played>0",
            "channel": "(s.kind='channel' OR s.parent>0)",
            "nasa": "v.kind='nasa'",
            "tera": "v.kind='tera'",
        }.get(mode, "1")
        order = {"history": "played DESC,", "popular": "views DESC,"}.get(mode, "")
        rows = self.sql(
            f"""SELECT v.vid,v.kind,v.title,coalesce(m.saved,0),coalesce(m.liked,0),
            coalesce(m.views,0),max(v.seq) FROM xp_video v JOIN xp_source s ON s.id=v.sid
            LEFT JOIN xp_mark m ON m.vid=v.vid AND m.scope=v.scope
            WHERE v.scope=? AND {condition} AND instr(lower(v.title),lower(?))>0
            GROUP BY v.vid ORDER BY {order} max(v.seq) DESC LIMIT 500""",
            query[:80],
        ).fetchall()
        if mode == "all":
            # Give each available provider a turn even after a large import.
            batches = [[r for r in rows if r[1] == kind] for kind in LABEL]
            rows = [
                r
                for i in range(max(map(len, batches)))
                for b in batches
                for r in b[i : i + 1]
            ]
        return [
            dict(id=v, kind=k, title=t, saved=bool(s), liked=bool(l), views=n)
            for v, k, t, s, l, n, _ in rows
        ]

    def find(self, vid):
        row = self.sql(
            """SELECT v.kind,v.ref,v.fid,v.size,
            CASE WHEN s.kind='channel' THEN s.ref ELSE p.ref END
            FROM xp_video v JOIN xp_source s ON s.id=v.sid LEFT JOIN xp_source p ON p.id=s.parent
            WHERE v.scope=? AND v.vid=? ORDER BY v.seq DESC LIMIT 1""",
            vid,
        ).fetchone()
        if not row:
            raise tb.Error("Video unavailable. Refresh Explore.")
        return row

    def mark(self, vid, action):
        self.find(vid)
        with self.db:
            self.sql("INSERT OR IGNORE INTO xp_mark(scope,vid) VALUES(?,?)", vid)
            if action in ("saved", "liked"):
                self.sql(
                    f"UPDATE xp_mark SET {action}=1-{action} WHERE scope=? AND vid=?",
                    vid,
                )
            elif action == "play":
                self.sql(
                    "UPDATE xp_mark SET played=?2,views=views+1 WHERE scope=?1 AND vid=?3",
                    time.time_ns(),
                    vid,
                )

    async def access(self, cid):
        chat = await self.bot.get_chat(int(cid) if str(cid).startswith("-") else cid)
        if chat.type != "channel" or chat.has_protected_content:
            raise tb.Error("Choose a channel with saving enabled.")
        for uid in (self.owner, self.bot.id):
            member = await self.bot.get_chat_member(chat.id, uid)
            if member.status not in ("creator", "administrator", "member"):
                raise tb.Error("Both you and FindBuddy need channel access.")
        return chat

    async def request(self, path, **kwargs):
        kwargs.setdefault("headers", {})["Accept-Encoding"] = "identity"
        async with self.session.request(
            "POST" if "json" in kwargs else "GET",
            path,
            timeout=aiohttp.ClientTimeout(total=18),
            allow_redirects=False,
            **kwargs,
        ) as r:
            if path.startswith(NASA + "/") and r.status != 200:
                raise tb.Error(f"NASA returned HTTP {r.status}.")
            await tb.check(r)
            return await tb.payload(r)

    async def resolve(self, kind, ref):
        if kind == "nasa":
            if ref == "@daily":
                themes = (
                    "earth",
                    "moon",
                    "aurora",
                    "mars",
                    "ocean",
                    "sun",
                    "jupiter",
                    "saturn",
                    "nebula",
                )
                ref = themes[int(time.time() // 86400) % len(themes)]
            data = await self.request(
                NASA + "/search",
                params={"q": ref, "media_type": "video", "page_size": "30"},
            )
            clips = []
            for hit in data["collection"]["items"]:
                d = hit["data"][0]
                name = d.get("title") or "NASA"
                code = d.get("nasa_id", "")
                if (
                    re.fullmatch(r"[A-Za-z0-9_. -]{1,150}", code)
                    and code not in (".", "..")
                    and not re.search(r"music|song|concert", name, re.I)
                ):
                    clips.append(("nasa", name, code, "", 0))
            return clips
        return await self.tera_clips(ref)

    async def tera_clips(self, ref):
        origin, key = tb.credentials()

        async def request(link):
            return await self.request(
                origin + "/api/resolve",
                headers={"Authorization": "Bearer " + key},
                json={"link": link},
            )

        ref, data = await tb.resolve_public(tb.clean(ref), request)
        if (
            data.get("status") != "success"
            or not isinstance(data.get("share", {}), dict)
            or data.get("share", {}).get("password_protected")
            or not isinstance(data.get("files"), list)
        ):
            raise tb.Error("Unavailable or protected share.")
        clips = []
        for file in data["files"][:200]:
            if not isinstance(file, dict):
                continue
            name = str(file.get("file_name") or "TeraBox video")
            fid = str(file.get("fs_id", ""))
            size = str(file.get("size_bytes", 0))
            if re.fullmatch(r"[0-9]{1,24}", fid) and (
                name.strip().lower().endswith(".mp4")
                or str(file.get("mime_type")).lower().partition(";")[0].strip()
                == "video/mp4"
                or (
                    file.get("category") == "video"
                    and "." not in name
                    and file.get("mime_type") in (None, "", "application/octet-stream")
                )
            ):
                clips.append(
                    (
                        "tera",
                        name,
                        ref,
                        fid,
                        int(size) if re.fullmatch("[0-9]{1,18}", size) else 0,
                    )
                )
        return [c for c in clips if c[4] <= dl.LIMIT]

    async def sync_one(self, sid, kind, ref, parent, *, scheduled=False):
        async with self.sync_lock:
            current = self.sql(
                "SELECT due FROM xp_source WHERE scope=? AND id=?", sid
            ).fetchone()
            if not current or (scheduled and current[0] > time.time()):
                return
            await self._sync_one(sid, kind, ref, parent)

    async def _sync_one(self, sid, kind, ref, parent):
        try:
            if parent:
                src = self.sql(
                    "SELECT ref FROM xp_source WHERE scope=? AND id=?", parent
                ).fetchone()
                if not src:
                    return
                await self.access(src[0])
            clips = await self.resolve(kind, ref)
            with self.db:
                if not self.sql(
                    "SELECT 1 FROM xp_source WHERE scope=? AND id=? AND ref=? AND kind=? AND parent=?",
                    sid,
                    ref,
                    kind,
                    parent,
                ).fetchone():
                    return
                keep = [
                    self.put(
                        sid, *clip, unique=ref if kind in ("folder", "link") else ""
                    )
                    for clip in reversed(clips)
                ]
                self.sql(
                    "DELETE FROM xp_video WHERE scope=? AND sid=? AND vid NOT IN ("
                    + ",".join("?" for _ in keep)
                    + ")",
                    sid,
                    *keep,
                )
            note = f"{len(set(keep))} clips" if keep else "No supported clips"
        except tb.Error as exc:
            note = str(exc)[:160]
        except Exception as exc:
            note = "Retry later · " + type(exc).__name__
        with self.db:
            self.sql(
                "UPDATE xp_source SET state=?2,due=?3 WHERE scope=?1 AND id=?4",
                note,
                int(time.time()) + (86400 if kind == "link" else 1800),
                sid,
            )

    def prune(self):
        with self.db:
            self.sql(
                """DELETE FROM xp_source WHERE scope=? AND id IN
                (SELECT id FROM xp_source WHERE scope=? AND parent>0 ORDER BY id DESC LIMIT -1 OFFSET 300)""",
                self.scope,
            )
            self.sql(
                """DELETE FROM xp_video WHERE scope=? AND (sid NOT IN (SELECT id FROM xp_source)
                OR seq IN (SELECT seq FROM xp_video WHERE scope=? ORDER BY seq DESC LIMIT -1 OFFSET 3000))""",
                self.scope,
            )
            self.sql(
                "DELETE FROM xp_mark WHERE scope=? AND vid NOT IN (SELECT vid FROM xp_video WHERE scope=?)",
                self.scope,
            )

    async def loop(self):
        while True:
            self.wake.clear()
            try:
                self.prune()
                rows = self.sql(
                    """SELECT id,kind,ref,parent FROM xp_source WHERE scope=? AND due<=?
                    ORDER BY due,id LIMIT 10""",
                    int(time.time()),
                ).fetchall()
                for row in rows:
                    await self.sync_one(*row, scheduled=True)
                    await asyncio.sleep(3)
                await asyncio.wait_for(self.wake.wait(), 5 if len(rows) == 10 else 30)
            except TimeoutError:
                pass
            except Exception as e:
                LOG.warning("Explore refresh paused (%s)", type(e).__name__)
                await asyncio.sleep(30)

    @asynccontextmanager
    async def stream(self, vid, byte_range=None):
        kind, ref, fid, size, channel_id = self.find(vid)
        if channel_id:
            await self.access(channel_id)
        headers = {"Accept-Encoding": "identity"}
        if byte_range:
            headers["Range"] = byte_range
        params = {}
        if kind == "tera":
            origin, key = tb.credentials()
            url = origin + "/stream"
            headers["Authorization"] = "Bearer " + key
            params = {"link": tb.clean(ref), "fs_id": fid, "download": "1"}
        elif kind == "nasa":
            data = await self.request(NASA + "/asset/" + quote(ref, safe=""))
            urls = [
                u
                for d in data["collection"]["items"]
                if (u := nasa_asset(d.get("href")))
            ]
            if not urls:
                raise tb.Error("No MP4 rendition. Try Next.")
            url = min(
                urls,
                key=lambda u: next(
                    (
                        i
                        for i, suffix in enumerate(
                            ("~small.mp4", "~mobile.mp4", "~medium.mp4", "~large.mp4")
                        )
                        if u.endswith(suffix)
                    ),
                    4,
                ),
            )
        else:
            raise tb.Error("Open this channel video in Telegram.")
        self.find(vid)
        async with self.session.get(
            url,
            params=params,
            headers=headers,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(
                total=dl.TIMEOUT, sock_connect=15, sock_read=90
            ),
        ) as r:
            yield r, size

    def send(self, vid):
        self.find(vid)
        if self.delivery and not self.delivery.done():
            return "Already sending a video. Please wait."
        self.delivery = asyncio.create_task(self.deliver(vid))
        return "Sending video to your private chat…"

    async def deliver(self, vid):
        try:
            kind, ref, _, _, cid = self.find(vid)
            if kind == "channel":
                await self.access(cid)
                self.find(vid)
                sent = await self.bot.copy_message(
                    self.owner, int(cid), int(ref), caption=""
                )
            else:
                async with self.transfer:
                    if dl.FOLDER:
                        Path(dl.FOLDER).mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryDirectory(
                        dir=dl.FOLDER, prefix=dl.PREFIX
                    ) as folder:
                        # Leave room for a normal download plus processing and OS headroom.
                        reserve = 2 * dl.LIMIT + 512 * 1048576
                        limit = min(dl.LIMIT, shutil.disk_usage(folder).free - reserve)
                        if limit <= 0:
                            raise tb.Error("Low disk space. Download paused.")
                        async with self.stream(vid) as (r, size):
                            if size > limit:
                                raise tb.TooLarge
                            path = await tb.save_stream(
                                r, folder, size, limit, lambda *_: None
                            )
                        self.find(vid)
                        sent = await dl.upload(
                            self.app, self.owner, {}, path, video_only=True
                        )
            dl.expire_later(self.db, self.owner, sent.message_id)
            self.mark(vid, "play")
            return
        except tb.TooLarge:
            note = "Video too large for the current free space or upload limit."
        except tb.Error as exc:
            note = str(exc)
        except Exception as exc:
            note = "Video unavailable. Try Next."
            LOG.warning("Explore delivery failed (%s)", type(exc).__name__)
        try:
            await self.bot.send_message(self.owner, note)
        except TelegramError:
            pass


def ingest(update, ctx):
    if feed := ctx.bot_data.get("explore"):
        try:
            feed.ingest(update.effective_message)
        except Exception as e:
            LOG.warning("Explore skipped post (%s)", type(e).__name__)


async def start(app):
    if (
        not app.bot_data.get("support_owner")
        or os.getenv("FINDBUDDY_EXPLORE", "1") == "0"
    ):
        return
    try:
        feed = app.bot_data["explore"] = Feed(app)
        if not app.bot_data.get("enable_refresh"):
            return
        feed.session = aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False
        )
        feed.worker = asyncio.create_task(feed.loop())
    except Exception as exc:
        LOG.warning("Explore startup failed (%s)", type(exc).__name__)
        await stop(app)
        return
    try:
        import explore_web

        if int(os.environ.get("PORT") or "0") == 8791:
            LOG.warning("Explore chat mode only (port reserved for health)")
            return
        feed.runner = await explore_web.serve(feed)
    except Exception as exc:
        LOG.warning("Explore chat mode only (%s)", type(exc).__name__)


async def stop(app):
    feed = app.bot_data.pop("explore", None)
    if not feed:
        return
    if feed.runner:
        try:
            await feed.runner.cleanup()
        except Exception as exc:
            LOG.warning("Explore web cleanup failed (%s)", type(exc).__name__)
    tasks = [task for task in (feed.worker, feed.delivery) if task]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    if feed.session:
        try:
            await feed.session.close()
        except Exception as exc:
            LOG.warning("Explore session cleanup failed (%s)", type(exc).__name__)


def app_url():
    url = os.getenv("EXPLORE_URL", "").strip().rstrip("/")
    if not url:
        try:
            url = (
                Path(__file__).with_name(".env.explore").read_text().strip().rstrip("/")
            )
        except OSError:
            return ""
    return url if re.fullmatch(r"https://[a-z0-9.-]+\.[a-z]{2,}", url) else ""


def button(label, action):
    return B(label, callback_data="xp:" + action)


TABS = dict(
    all="All",
    tera="TeraBox",
    channel="Channels",
    nasa="NASA",
    saved="Saved",
    liked="Liked",
    history="History",
    popular="Most played",
    search="Search",
    sources="Sources",
)


def empty_text(feed, mode):
    if mode == "tera":
        row = feed.sql(
            """SELECT state FROM xp_source WHERE scope=? AND kind IN ('folder','link')
            ORDER BY id DESC LIMIT 1"""
        ).fetchone()
        if not row:
            return (
                "No TeraBox shares connected yet. In /explore choose Add folder once, or Add channel to pick up new share links automatically. "
                "Your TeraBox login alone does not load a feed."
            )
        state = row[0]
        if state == "No supported clips":
            state = "No MP4 within the bot's size limit was listed. Try a share with MP4s at the top level."
        if state in ("Waiting", "Checking…"):
            state = "Checking the share. Tap Refresh in a moment."
        return (
            "No TeraBox videos yet. Latest share · "
            + state
            + "\nSee Sources for details."
        )
    if mode == "nasa":
        row = feed.sql(
            "SELECT state FROM xp_source WHERE scope=? AND kind='nasa' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return (
            "NASA · "
            + (row[0] if row else "No topics")
            + "\nTry /explore discover moon."
        )
    if mode == "channel":
        if feed.sql(
            "SELECT 1 FROM xp_source WHERE scope=? AND kind='channel'"
        ).fetchone():
            return "Waiting for new channel posts with videos or TeraBox links."
        return "In /explore choose Add channel to follow new videos and public TeraBox shares."
    return {
        "saved": "Tap Save on a video to see it here.",
        "liked": "Tap Like on a video to see it here.",
        "history": "Videos you play or receive from Explore will appear here.",
        "popular": "No videos to rank yet. Choose Sources to get started.",
        "search": "No matching videos. Try another title.",
    }.get(
        mode,
        "No videos yet. Choose TeraBox to connect a folder, or Channels to follow new posts.",
    )


def source_buttons():
    return [
        [
            B("Get video", callback_data="pick:ask:xp_video"),
            B("Add folder", callback_data="pick:ask:xp_folder"),
        ],
        [
            B("Add channel", callback_data="pick:ask:xp_channel"),
            button("Check Worker", "check"),
        ],
        [B("Test link", callback_data="pick:ask:xp_test")],
    ]


async def test_share(feed, ref, msg):
    stage = "LIST"
    try:
        async with asyncio.timeout(80):
            clips = await feed.tera_clips(ref)
            if not clips:
                raise tb.Error(
                    "TB-FILES · Share opened, but no supported MP4 fits the upload limit."
                )
            _, _, link, fid, size = clips[0]
            stage = "STREAM"
            origin, key = tb.credentials()
            async with feed.session.get(
                origin + "/stream",
                headers={
                    "Authorization": "Bearer " + key,
                    "Range": "bytes=0-31",
                    "Accept-Encoding": "identity",
                },
                params={"link": link, "fs_id": fid, "download": "1"},
                timeout=aiohttp.ClientTimeout(total=20),
                allow_redirects=False,
            ) as r:
                if r.status not in (200, 206):
                    await tb.stream_status(r)
                if r.status == 206 and not r.headers.get(
                    "Content-Range", ""
                ).lower().startswith("bytes 0-"):
                    raise tb.Error(
                        "TB-RANGE · Worker did not return the start of the video."
                    )
                if r.content_type not in {
                    "video/mp4",
                    "application/mp4",
                    "application/octet-stream",
                    "binary/octet-stream",
                    "video/quicktime",
                    "video/x-m4v",
                }:
                    raise tb.Error("TB-FORMAT · Worker did not return an MP4 response.")
                head = bytearray()
                async for chunk in r.content.iter_chunked(32):
                    head.extend(chunk[: 32 - len(head)])
                    if len(head) >= 12:
                        break
                if len(head) < 12 or head[4:8] != b"ftyp":
                    raise tb.Error("TB-FORMAT · MP4 header missing or incomplete.")
            result = f"TB-OK · {len(clips)} video candidate(s). The first MP4 header opened. Full download and Telegram delivery still need a test."
    except tb.Error as exc:
        result = str(exc)
    except TimeoutError:
        result = f"TB-{stage}-TIMEOUT · Worker timed out."
    except Exception:
        result = f"TB-{stage}-ERROR · Worker connection or response failed."
    finally:
        feed.checking = False
    try:
        await msg.edit_text(result, reply_markup=K(source_buttons()))
    except TelegramError:
        await feed.bot.send_message(
            feed.owner, result, reply_markup=K(source_buttons())
        )


async def worker_status(feed):
    try:
        try:
            await asyncio.wait_for(tb.probe(*tb.credentials()), 25)
            result = "Worker key accepted. A session is configured. Use Test link to check a real share."
        except tb.Error as exc:
            result = str(exc)
        except Exception:
            result = "Worker check failed. Check connectivity and try again."
        await feed.bot.send_message(feed.owner, "Explore · TeraBox\n" + result)
    finally:
        feed.checking = False


async def report_sync(feed, row, msg):
    try:
        await feed.sync_one(*row)
        info = feed.sql(
            "SELECT state FROM xp_source WHERE scope=? AND id=?", row[0]
        ).fetchone()
        state = info[0] if info else "Source removed."
        note = f"Source {row[0]} · {state}"
        selected = feed.sql(
            "SELECT vid FROM xp_video WHERE scope=? AND sid=? ORDER BY seq DESC LIMIT 1",
            row[0],
        ).fetchone()
        if selected and state.endswith(" clips"):
            text, keys = screen(feed, "tera", vid=selected[0], note=note)
        else:
            text = "Explore · TeraBox\n" + note
            keys = K(
                source_buttons()
                + [[button("Sources", "sources"), button("Back", "tera")]]
            )
        try:
            await msg.edit_text(text, reply_markup=keys, disable_web_page_preview=True)
        except TelegramError:
            await feed.bot.send_message(
                feed.owner, text, reply_markup=keys, disable_web_page_preview=True
            )
    finally:
        feed.refreshing = False


async def check_source(feed, ctx, row):
    if feed.refreshing:
        return await feed.bot.send_message(
            feed.owner, "TeraBox sync in progress. Check Sources shortly."
        )
    feed.refreshing = True
    try:
        with feed.db:
            feed.sql(
                "UPDATE xp_source SET due=?2, state='Checking…' WHERE scope=?1 AND id=?3",
                int(time.time()) + 90,
                row[0],
            )
        msg = await feed.bot.send_message(feed.owner, "Checking TeraBox share…")
        ctx.application.create_task(report_sync(feed, row, msg))
    except BaseException:
        feed.refreshing = False
        raise


def screen(feed, mode="all", vid="", delta=0, note=""):
    def tab(name):
        return button(("✓ " if name == mode else "") + TABS[name], name)

    buttons = []
    if feed.runner and (url := app_url()):
        buttons.append([B("Open swipe feed ↗", web_app=WebAppInfo(url=url))])
    if mode == "sources":
        text = "Explore · Sources\n"
        rows = feed.sql(
            """SELECT id,kind,label,state,(SELECT count(*) FROM xp_video v
            JOIN xp_source z ON v.sid=z.id WHERE z.id=s.id OR z.parent=s.id)
            FROM xp_source s WHERE scope=? AND parent=0 ORDER BY id DESC LIMIT 25"""
        ).fetchall()
        for sid, kind, label, state, count in rows:
            status = "New posts" if kind == "channel" else state
            text += f"\n{sid} · {label[:43]} · {count} videos · {status[:38]}"
        issues = feed.sql("""SELECT state FROM xp_source WHERE scope=? AND parent>0
            AND state NOT LIKE '% clips' ORDER BY id DESC LIMIT 1""").fetchone()
        if issues:
            text += "\nLatest channel share · " + issues[0]
        text += "\n\n" + HELP
        buttons += source_buttons()
        buttons.append([button("Sync now", "sync"), button("Back", "all")])
    else:
        rows = feed.items(mode, feed.search if mode == "search" else "")
        if rows:
            i = next((i for i, r in enumerate(rows) if r["id"] == vid), 0)
            i = (i + delta) % len(rows)
            if mode == "shuffle":
                i = random.randrange(len(rows))
                mode = "all"
            item = rows[i]
            key = mode + ":" + item["id"]
            text = f"Explore · {LABEL[item['kind']]} · {i+1}/{len(rows)}\n\n{item['title']}"
            buttons += [
                [button("▶ Send video here", "send:" + key)],
                [
                    button("‹ Prev", "prev:" + key),
                    button("Shuffle", "shuffle"),
                    button("Next ›", "next:" + key),
                ],
                [
                    button("♥ Liked" if item["liked"] else "♡ Like", "liked:" + key),
                    button("✓ Saved" if item["saved"] else "Save", "saved:" + key),
                ],
            ]
        else:
            text = f"Explore · {TABS.get(mode,'All')}\n\n" + empty_text(feed, mode)
        if mode == "tera":
            buttons += source_buttons()
            if feed.pending_folder and feed.pending_folder[1] > time.monotonic():
                buttons.insert(
                    0,
                    [
                        button(
                            "Add last multi-file share to Explore",
                            "add:" + feed.pending_folder[0],
                        )
                    ],
                )
        elif mode == "channel":
            buttons.append([B("Add channel", callback_data="pick:ask:xp_channel")])
        buttons += [
            [
                tab("all"),
                tab("tera"),
                tab("channel"),
                tab("nasa"),
            ],
            [
                tab("saved"),
                tab("liked"),
                tab("history"),
            ],
            [
                tab("popular"),
                button("Sources", "sources"),
                button("Refresh", "refresh:" + ("all" if mode == "shuffle" else mode)),
            ],
        ]
        text += "\n\n/explore search words"
    return (note + "\n\n" if note else "") + text, K(buttons)


async def command(update, ctx):
    if not panel.owner(update, ctx) or not (feed := ctx.bot_data.get("explore")):
        return
    args = ctx.args
    name = args[0].lower() if args else "all"
    arg = " ".join(args[1:]).strip()
    mode, note = "sources", ""
    try:
        if name == "test" and arg:
            if feed.checking:
                return await update.message.reply_text("Already checking TeraBox…")
            ref = tb.clean(arg)
            msg = await update.message.reply_text(
                "Checking the share and first MP4 header…"
            )
            feed.checking = True
            ctx.application.create_task(test_share(feed, ref, msg))
            return
        if name in FILTERS and not arg:
            mode = name
        elif name == "search":
            feed.search = arg[:80]
            mode = "search"
        elif name == "sync":
            sync(feed)
            note = "Refresh queued. Check Sources in a moment."
        elif name == "remove" and re.fullmatch("[0-9]{1,16}", arg):
            with feed.db:
                feed.drop(int(arg))
            note = "Source list updated."
        elif name in ("folder", "channel", "discover") and arg:
            if (
                feed.sql(
                    "SELECT count(*) FROM xp_source WHERE scope=? AND parent=0"
                ).fetchone()[0]
                >= 25
            ):
                raise tb.Error("Remove a source before adding another.")
            if name == "channel":
                if not re.fullmatch(r"(?:-100\d{4,13}|@[A-Za-z0-9_]{4,32})", arg):
                    raise tb.Error("Use @channelname or a -100 channel ID.")
                chat = await feed.access(arg)
                sid = feed.add("channel", str(chat.id), title(chat.title))
                if not feed.sql(
                    "SELECT 1 FROM xp_video WHERE scope=? AND sid=?", sid
                ).fetchone():
                    feed.backfill(sid, chat.id)
                note = "Channel connected. Listening for new posts."
            elif name == "folder":
                ref = tb.clean(arg)
                sid = feed.add("folder", ref, "TeraBox folder")
                return await check_source(feed, ctx, (sid, "folder", ref, 0))
            else:
                if not re.fullmatch(r"[\w -]{1,50}", arg):
                    raise tb.Error("Enter a short public NASA topic.")
                feed.add("nasa", arg, "NASA · " + arg)
                note = "Discovery queued."
    except (TelegramError, ValueError):
        note = "Check the source. For channels, add FindBuddy as admin and confirm your access."
    except tb.Error as exc:
        note = str(exc)
    text, keys = screen(feed, mode, note=note)
    await update.message.reply_text(
        text, reply_markup=keys, disable_web_page_preview=True
    )


def sync(feed):
    with feed.db:
        feed.sql("UPDATE xp_source SET due=0 WHERE scope=? AND kind!='channel'")
    feed.wake.set()


async def tap(update, ctx):
    q = update.callback_query
    if not panel.owner(update, ctx) or not (feed := ctx.bot_data.get("explore")):
        return await q.answer("Unavailable")
    parts = q.data.split(":")[1:]
    if len(parts) == 2 and parts[0] == "add":
        current = feed.pending_folder
        if not current or current[0] != parts[1] or current[1] <= time.monotonic():
            return await q.answer("Expired. Use Add folder.", show_alert=True)
        if (
            feed.sql(
                "SELECT count(*) FROM xp_source WHERE scope=? AND parent=0"
            ).fetchone()[0]
            >= 25
        ):
            return await q.answer("Remove a source first.", show_alert=True)
        feed.forget_offer(parts[1])
        ref = current[2]
        sid = feed.add("folder", ref, "TeraBox folder")
        await q.answer("Adding to Explore…")
        return await check_source(feed, ctx, (sid, "folder", ref, 0))
    if parts == ["check"]:
        if feed.checking:
            return await q.answer("Worker check in progress…")
        await q.answer("Checking Worker…")
        feed.checking = True
        ctx.application.create_task(worker_status(feed))
        return
    note = ""
    if len(parts) == 2 and parts[0] == "refresh" and parts[1] in (*FILTERS, "search"):
        mode, vid, delta = parts[1], "", 0
        if mode == "tera":
            row = feed.sql(
                """SELECT id,kind,ref,parent FROM xp_source WHERE scope=? AND kind IN ('folder','link')
              ORDER BY id DESC LIMIT 1"""
            ).fetchone()
            if row:
                if feed.refreshing:
                    return await q.answer("Already checking TeraBox…")
                await q.answer("Refreshing the latest share…")
                return await check_source(feed, ctx, row)
            note = "Choose Add folder or Add channel to start."
        elif mode in ("all", "nasa"):
            with feed.db:
                feed.sql("UPDATE xp_source SET due=0 WHERE scope=? AND kind='nasa'")
            feed.wake.set()
            note = "NASA refresh queued. Check Sources shortly."
    elif len(parts) == 1 and parts[0] in (*FILTERS, "sources", "shuffle", "sync"):
        mode, vid, delta = parts[0], "", 0
        if mode == "sync":
            sync(feed)
            mode = "sources"
    elif (
        len(parts) == 3
        and parts[0] in ("next", "prev", "saved", "liked", "send")
        and parts[1] in (*FILTERS, "search")
        and re.fullmatch("[0-9a-f]{24}", parts[2])
    ):
        action, mode, vid = parts
        delta = {"prev": -1, "next": 1}.get(action, 0)
        try:
            if action == "send":
                return await q.answer(feed.send(vid))
            if not delta:
                feed.mark(vid, action)
        except tb.Error:
            return await q.answer("Expired. Open /explore again.")
    else:
        return await q.answer("Unavailable")
    toast = {
        "sync": "Refresh queued",
        "refresh": "Refreshing…",
        "next": "Next video",
        "prev": "Previous video",
        "shuffle": "Shuffle",
    }
    await q.answer(toast.get(parts[0], TABS.get(parts[0], "Explore")))
    text, keys = screen(feed, mode, vid, delta, note)
    try:
        await q.edit_message_text(
            text, reply_markup=keys, disable_web_page_preview=True
        )
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise
