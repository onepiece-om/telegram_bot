"""Owner-only operational telemetry. Persist daily aggregates, never media URLs or IDs."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
import datetime as dt
import shutil
import os
import sqlite3
import subprocess
from pathlib import Path
import time
from urllib.parse import urlsplit
import aiohttp
from telegram.error import TelegramError

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CURRENT = ContextVar("video_work", default=None)
MAX = 8
SITES = {
    "YouTube": "https://www.youtube.com/",
    "Instagram": "https://www.instagram.com/",
    "Facebook": "https://www.facebook.com/",
    "DiskWala": "https://www.diskwala.com/",
    "Archive": "https://archive.org/",
}


def today():
    return dt.datetime.now(IST).date()


def revision():
    root = Path(__file__).resolve().parent
    if (root / ".git").exists():
        try:
            return subprocess.check_output(
                ["git", "rev-parse", "--short=12", "HEAD"],
                cwd=root,
                text=True,
                timeout=2,
                stderr=subprocess.DEVNULL,
            ).strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return "no Git metadata"


def setup(data):
    db = data["db"]
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS fb_counts(
          bot INTEGER,day TEXT,kind TEXT,provider TEXT,n INTEGER,
          PRIMARY KEY(bot,day,kind,provider))""")
        db.execute("""CREATE TABLE IF NOT EXISTS fb_sources(
          bot INTEGER,provider TEXT,checked INTEGER,good INTEGER,status TEXT,
          PRIMARY KEY(bot,provider))""")
        db.execute("DELETE FROM fb_counts WHERE day<?", (str(today() - dt.timedelta(days=30)),))
    data["release"] = revision() if data.get("enable_refresh") else "offline"
    data["video_work"] = []
    data["metrics_ready"] = True


def count(data, kind, site=""):
    if not data.get("metrics_ready"):
        return
    try:
        with data["db"] as db:
            if data.get("count_today") != today():
                db.execute(
                    "DELETE FROM fb_counts WHERE day<?", (str(today() - dt.timedelta(days=30)),)
                )
                data["count_today"] = today()
            db.execute(
                """INSERT INTO fb_counts VALUES (?,?,?,?,1)
              ON CONFLICT(bot,day,kind,provider) DO UPDATE SET n=n+1""",
                (data["bot_id"], str(today()), kind, site),
            )
    except sqlite3.Error:
        pass


def stamp(data, source, label, ok):
    if not data.get("metrics_ready"):
        return
    now = int(time.time())
    try:
        with data["db"] as db:
            db.execute(
                """INSERT INTO fb_sources VALUES (?,?,?,?,?)
            ON CONFLICT(bot,provider) DO UPDATE SET
            checked=excluded.checked,good=coalesce(excluded.good,good),status=excluded.status""",
                (data["bot_id"], source, now, now if ok else None, label),
            )
    except sqlite3.Error:
        pass


def site_for(url):
    host = (urlsplit(url).hostname or "").lower()
    for name, domain in (
        ("DiskWala", "diskwala.com"),
        ("Instagram", "instagram.com"),
        ("Facebook", "facebook.com"),
        ("Facebook", "fb.watch"),
        ("YouTube", "youtube.com"),
        ("YouTube", "youtu.be"),
        ("Archive", "archive.org"),
    ):
        if host == domain or host.endswith("." + domain):
            return name
    return "Other"


@dataclass(eq=False)
class Work:
    site: str
    owner: bool
    stage: str = "Waiting"
    size: int = 0
    total: int = 0
    tries: int = 1
    delivered: bool = False
    split: bool = False

    def display(self):
        extra = ""
        if self.stage == "Downloading" and self.size:
            if self.total:
                extra = f" · {min(100,100*self.size//self.total)}%"
            extra += f" · {self.size/1048576:.1f} MiB"
        return f"{self.site} · {self.stage}{extra}" + (" · Retry" if self.tries > 1 else "")


def progress(size, total=None):
    w = CURRENT.get()
    if w:
        w.stage, w.size, w.total = "Downloading", size, total or 0


async def pipes(process):
    # yt-dlp emits a progress line per stream. Keep only a bounded tail of normal output.
    async def read(stream):
        buf = bytearray()
        async for line in stream:
            if line.startswith(b"FB_BYTES "):
                values = line.split()
                if len(values) == 3 and values[1].isdigit() and len(values[1]) < 20:
                    progress(
                        int(values[1]),
                        int(values[2]) if values[2].isdigit() and len(values[2]) < 20 else 0,
                    )
                continue
            buf.extend(line)
            if len(buf) > 131072:
                del buf[:-65536]
        return bytes(buf)

    out, err = await asyncio.gather(read(process.stdout), read(process.stderr))
    await process.wait()
    return out, err


def full(data, owner):
    items = data.get("video_work", [])
    return len(items) >= MAX or (not owner and sum(not i.owner for i in items) >= MAX - 2)


async def ticker(ctx, chat, topic, w):
    # Send only for an opted-in owner in a private DM. No live URLs.
    message = None
    previous = None
    try:
        while True:
            queue = ctx.bot_data["video_work"]
            label = w.display()
            if w in queue and w.stage == "Waiting":
                label += f" · #{queue.index(w)+1}"
            if previous != label:
                if message is None:
                    message = await ctx.bot.send_message(
                        chat_id=chat, text=label, protect_content=True, **topic
                    )
                else:
                    await message.edit_text(label)
                previous = label
            await asyncio.sleep(3)
    except TelegramError:
        pass
    finally:
        if message:
            try:
                await message.delete()
            except TelegramError:
                pass


def summary(data, detailed=False):
    day = today()
    rows = (
        data["db"]
        .execute(
            """SELECT day,kind,provider,n FROM fb_counts
     WHERE bot=? AND day BETWEEN ? AND ?""",
            (data["bot_id"], str(day - dt.timedelta(days=6)), str(day)),
        )
        .fetchall()
    )

    def total(kind, site=None):
        return sum(n for _, k, p, n in rows if k == kind and (site is None or p == site))

    q = data["video_work"]
    text = f"Video · 7 days IST\nSent {total('ok')} · Failed {total('fail')} · Retries {total('retry')}\nQueue {len(q)}/{MAX} incl. active"
    if detailed:
        for site in sorted({p for _, _, p, _ in rows if p}):
            text += f"\n{site} · {total('ok',site)} sent · {total('fail',site)} failed"
        text += "\n\nNew visitors · daily IST"
        days = [str(day - dt.timedelta(days=d)) for d in range(6, -1, -1)]
        vals = [sum(n for date, k, _, n in rows if date == d and k == "new") for d in days]
        for d, n in zip(days, vals):
            text += (
                f"\n{d[5:]}  " + ("▮" * max(1, round(n * 12 / max(vals))) if n else "·") + f" {n}"
            )
        text += "\nCounts start when this update is installed."
    return text


def capacity():
    import download as dl

    root = dl.FOLDER or __import__("tempfile").gettempdir()
    try:
        free = shutil.disk_usage(root).free
        state = f"{free/2**30:.1f} GiB free"
        if not os.access(root, os.W_OK | os.X_OK):
            state += " · no write access"
        elif free < 2 * dl.LIMIT:
            state += " · low disk"
    except OSError:
        state = "check DOWNLOAD_DIR"
    mode = "Local" if dl.LOCAL else "Cloud"
    return f"{mode} API · owner limit {dl.LIMIT//1048576} MiB\n{state}"


def queue(data):
    labels = [f"{i}. {w.display()}" for i, w in enumerate(data["video_work"], 1)]
    return "Video queue · active + waiting\n" + ("\n".join(labels) or "Empty") + "\n\n" + capacity()


def sources(data):
    def date(ts):
        return dt.datetime.fromtimestamp(ts, IST).strftime("%d %b %H:%M") if ts else "—"

    rows = (
        data["db"]
        .execute(
            "SELECT provider,status,checked,good FROM fb_sources WHERE bot=? ORDER BY provider",
            (data["bot_id"],),
        )
        .fetchall()
    )
    text = "Sources · IST\nLast check / Last success\nHomepage checks do not test individual downloads."
    if not rows:
        return text + "\nNo checks yet. Tap Check now."
    return (
        text
        + "\n\n"
        + "\n".join(
            f"{key} · {status}\n{date(at)} / {date(good)}" for key, status, at, good in rows
        )
    )


async def probe(data, include_jobs=True):
    import vacancies as v, resources, sarkari

    sem = asyncio.Semaphore(3)

    async def one(name):
        async with sem:
            try:
                async with asyncio.timeout(14):
                    if name in SITES:
                        async with clean.get(
                            SITES[name],
                            allow_redirects=False,
                            headers={"User-Agent": "FindBuddy status check"},
                        ) as r:
                            stamp(data, name, f"HTTP {r.status}", 200 <= r.status < 300)
                    else:
                        rows = await v.feed(clean, {}, name, resources.request)
                        stamp(data, name, f"{len(rows)} rows", bool(rows))
            except Exception as exc:
                stamp(data, name, type(exc).__name__[:32], False)

    keys = list(SITES)
    if include_jobs:
        keys.extend([sarkari.NAME, *v.GOV, *v.BOARDS, *v.LEVER])
    # Keep website probes separate from the download session and its cookies.
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as clean:
        await asyncio.gather(*(one(k) for k in keys))


async def periodic(data):
    await asyncio.sleep(45)
    while True:
        if not data.get("probe_busy") and time.monotonic() >= data.get("probe_after", 0):
            data["probe_busy"] = True
            try:
                await probe(data)
            except Exception:
                stamp(data, "Checks", "Interrupted", False)
            finally:
                data["probe_busy"] = False
        await asyncio.sleep(3600)
