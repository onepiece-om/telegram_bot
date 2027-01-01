"""Downloader: /dl LINK.

The owner: no waiting, any public link, in the support group topic or private chat.
Everyone else: private chat only, supported social video links by default, one request per 10 minutes.
In the group topic, and in the owner's private chat, a pasted link is enough
after one /dl there. /dl off stops that.
"""

import monitor
import feedback
import large_video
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
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import aiohttp
from bs4 import BeautifulSoup
import imageio_ffmpeg
from telegram.error import BadRequest, TelegramError
from telegram.ext import ApplicationHandlerStop

import reels
import chat_safety
import extras
import panel
import reel_text
import ig_public
import error_report
import disk_import
import disk_request
import terabox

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


# Optional, from the server's environment. YouTube, Instagram and Facebook often
# refuse cloud servers until they get a login (cookies) or another address (proxy).
COOKIES = os.environ.get("YTDLP_COOKIES")  # cookies.txt, used for the owner only
PROXY = os.environ.get("YTDLP_PROXY")
# Text in a yt-dlp error, and what to tell the user. The first match wins.
REASONS = (
    ("not a bot", "The site is blocking this server as a bot."),
    ("private", "This video is private."),
    ("login required", "The site asks for a login for this video."),
    ("log in", "The site asks for a login for this video."),
    ("sign in", "The site asks for a login for this video."),
    ("confirm your age", "This video is age restricted."),
    ("in your country", "This video is blocked in the server's country."),
    ("geo restrict", "This video is blocked in the server's country."),
    ("drm", "This video is copy protected (DRM)."),
    ("unsupported url", "No downloadable video was found on this page."),
    ("429", "The site is limiting this server. Try again later."),
)
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                         "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"}


class NoPlayer(ValueError):
    """No supported player on the outer page."""


def diskwala(url):
    try:
        u = urlsplit(url)
        return (u.scheme == "https" and u.netloc.lower() in {"diskwala.com", "www.diskwala.com"}
                and "\\" not in url)
    except ValueError:
        return False


DISK_PAGE = (
    "DiskWala share page opened, but no public download was found. "
    "Open the original link in DiskWala. If it provides a direct file link, "
    "send that link here."
)


def published_mp4(base, doc):
    for obj in ig_public.published_videos(doc):
        target = same_site(base, obj["contentUrl"])
        if target and urlsplit(target).path.lower().endswith(".mp4"):
            yield target


def public_video_link(base, doc, *, player_only=False):
    """Only one explicit, visible same-origin download link. Never guess API URLs."""
    if not diskwala(base) or doc.find("base", href=True):
        return None
    choices = set() if player_only else set(published_mp4(base, doc))
    # Some servers publish only a standard Open Graph video or a rel=enclosure.
    # Ignore embeds, JS variables, thumbnails and promotional players.
    metadata = () if player_only else doc.select('meta[property][content], link[rel~="enclosure"][href]')
    for tag in metadata:
        if tag.name=="meta" and tag.get("property","").lower() not in (
            "og:video","og:video:url","og:video:secure_url"
        ):
            continue
        target = same_site(base, tag.get("content") or tag.get("href"))
        if target and urlsplit(target).path.lower().endswith((".mp4",".mov",".webm",".m4v",".mkv")):
            choices.add(target)
    elements = ([doc, *doc.select("source[src]")] if player_only
                else doc.select("a[href], video[src], video source[src]"))
    for el in elements:
        if el.find_parent(["template", "noscript"]) or el.has_attr("hidden") or el.has_attr("disabled"):
            continue
        if el.find_parent(attrs={"hidden":True}) or el.find_parent(attrs={"aria-hidden":"true"}) or el.find_parent(attrs={"aria-disabled":"true"}):
            continue
        if el.get("aria-disabled")=="true" or el.get("aria-hidden")=="true":
            continue
        label=" ".join(el.stripped_strings).strip().casefold()
        if el.name == "a" and not el.has_attr("download") and label not in {
            "download", "download video", "download file", "download mp4"
        }:
            continue
        target = same_site(base, el.get("href") or el.get("src"))
        if not target:
            continue
        ext = urlsplit(target).path.lower()
        # A visible download action may point to a URL with no filename.
        # The response still has to identify a video and pass the media check.
        mime = el.get("type","").partition(";")[0].strip().lower()
        explicit = (
            (el.name == "a" and label in ("download video", "download mp4"))
            or (el.name in ("video","source") and mime in ("","video/mp4"))
        )
        if ext.endswith((".mp4", ".webm", ".m4v", ".mov", ".mkv")) or (
            el.has_attr("download") and not ext.endswith((".apk", ".exe", ".zip", ".html"))
        ) or (explicit and not Path(ext).suffix and ext.strip("/")):
            choices.add(target)
    return choices.pop() if len(choices) == 1 else None


def same_site(base, value):
    """Only public paths on the exact same origin. Do not forward credentials."""
    if not value or not isinstance(value, str) or any(c in value for c in "\\\r\n\t"):
        return None
    try:
        url = urljoin(base, value.strip())
        a, b = urlsplit(base), urlsplit(url)
        if (a.scheme not in ("http", "https") or a.scheme != b.scheme or
                b.netloc.lower() != a.netloc.lower() or b.username is not None
                or b.password is not None or url.split("#")[0] == base.split("#")[0]):
            return None
        return url.split("#")[0]
    except ValueError:
        return None


def embedded_url(base, body, inside, hint=None):
    """Support a single ordinary same-origin video player, never script URLs."""
    doc = BeautifulSoup(body, "html.parser")
    if doc.find("input", type="password") or doc.find("base", href=True):
        if hint is not None and diskwala(base):
            hint["reason"] = "DW-LOGIN" if doc.find("input",type="password") else "DW-PAGE"
        return None
    if hint is not None and diskwala(base):
        hint["download"] = public_video_link(base, doc)
        if not hint["download"]:
            hint["reason"] = "DW-PLAYER" if doc.select_one("video, iframe[src], a[download]") else "DW-PAGE"
    if inside:
        videos = doc.select("video")
        if len(videos) != 1:
            return None
        video = videos[0]
        if diskwala(base):
            # Apply the same visible MP4 rules to the player, without scanning
            # unrelated links or ad metadata around the video.
            return public_video_link(base, video, player_only=True)
        for item in [video, *video.select("source[src]")]:
            link = same_site(base, item.get("src"))
            if link and urlsplit(link).path.lower().endswith((".mp4", ".webm", ".mov", ".m4v")):
                return link
        return None
    frames = doc.select("iframe[src]")
    if len(frames) != 1:
        return None
    frame = frames[0]
    label = " ".join(str(frame.get(k, "")) for k in ("src", "id", "title", "class"))
    # A bare wrapper may consist solely of one unlabelled iframe.
    bare = doc.body and [el.name for el in doc.body.find_all(True, recursive=False)] == ["iframe"]
    if not (bare or frame.has_attr("allowfullscreen") or re.search(r"player|embed|video", label, re.I)):
        return None
    return same_site(base, frame["src"])


async def html_hint(r, url, inside, hint=None):
    # Bounded read of plain HTML, no JavaScript or navigation to other sites.
    buf = bytearray()
    async for chunk in r.content.iter_chunked(32768):
        buf.extend(chunk)
        if len(buf) > 750_000:
            if hint is not None:
                hint["reason"]="DW-PAGE-LIMIT"
            return None
    return await asyncio.to_thread(embedded_url, url, buf.decode("utf-8", "replace"), inside, hint)


async def embedded_file(session, frame, folder):
    if not await public(frame):
        return None
    async with session.get(frame, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=15)) as r:
        if r.status != 200 or r.content_type not in ("text/html", "application/xhtml+xml"):
            return None
        video = await html_hint(r, frame, True)
    if not video:
        return None
    return await direct(session, video, folder, video_only=True)


class TooBig(Exception):
    pass


class Failed(ValueError):
    """A download failure with a reason that can be shown to the user."""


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
    except socket.gaierror:
        if diskwala(url) and monitor.CURRENT.get() is not None:
            raise Temporary("DiskWala DNS lookup failed. Check /sources.")
        return False
    except (ValueError, OSError):
        return False


PARTS = 4  # Connections for one big direct file.
PARALLEL_FROM = 20 * 1024 * 1024


async def parallel(session, url, path, total):
    """Fetch one file in ranges. False means use the normal single connection."""
    done = 0

    async def piece(f, start, end):
        nonlocal done
        headers = {"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
        async with session.get(
            url, headers=headers, allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=TIMEOUT, sock_read=60),
        ) as r:
            if r.status != 206 or r.headers.get("Content-Range") != f"bytes {start}-{end}/{total}":
                raise ValueError("range refused")
            at = start
            async for chunk in r.content.iter_chunked(262144):
                if at + len(chunk) > end + 1:
                    raise ValueError("range too long")
                f.seek(at)  # No await between seek and write.
                f.write(chunk)
                at += len(chunk)
                done += len(chunk)
                monitor.progress(done, total)
            if at != end + 1:
                raise ValueError("range too short")

    step = -(-total // PARTS)
    complete = True
    try:
        with path.open("wb") as f:
            async with asyncio.TaskGroup() as group:
                for start in range(0, total, step):
                    group.create_task(piece(f, start, min(start + step, total) - 1))
    except* (ValueError, aiohttp.ClientError, TimeoutError):
        LOG.info("Parallel download not possible; using one connection")
        complete = False
    return complete


async def direct(session, url, folder, hint=None, *, video_only=False):
    """Save a plain file link. Returns None for a web page."""
    disk = diskwala(url)
    app_share = disk_import.digest(url) is not None
    for _ in range(5):
        if not await public(url):
            raise ValueError("blocked address")
        async with session.get(
            url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=TIMEOUT)
        ) as r:
            if r.status in (301, 302, 303, 307, 308):
                target = urljoin(url, r.headers.get("Location", ""))
                if app_share and not diskwala(target):
                    if hint is not None:
                        hint["reason"] = "DW-REDIRECT"
                    return None
                if video_only and not app_share:
                    # Accept only a public HTTPS file redirect on this DiskWala origin.
                    if not disk or not same_site(url, target):
                        return None
                url = target
                continue
            if r.status != 200:
                if disk and r.status in (500,502,503,504):
                    raise Temporary("DiskWala service temporarily unavailable.")
                if disk and r.status in (401, 403, 404, 410, 429):
                    raise Failed("DiskWala · " + owner_reason(f"HTTP Error {r.status}"))
                return None
            if r.content_type in ("text/html", "application/xhtml+xml"):
                if hint is not None:
                    async with asyncio.timeout(5):
                        hint["frame"] = await html_hint(r, url, False, hint)
                return None
            if disk and r.content_type in ("text/plain", "application/json", "application/problem+json"):
                raise Failed("DiskWala returned a message instead of a file. Check the original share link.")
            attachment_name = getattr(getattr(r,"content_disposition",None),"filename",None) or ""
            if (video_only or app_share) and not (r.content_type.startswith("video/") or (
                r.content_type == "application/octet-stream" and (
                    urlsplit(url).path.lower().endswith((".mp4",".webm",".mov",".mkv",".m4v"))
                    or (disk and attachment_name.lower().endswith(".mp4"))
                )
            )):
                return None
            # A stream playlist is a list of parts, not the video. yt-dlp joins them.
            if ("mpegurl" in r.content_type or r.content_type == "application/dash+xml"
                    or urlsplit(url).path.lower().endswith((".m3u8", ".mpd"))):
                return None
            if (r.content_length or 0) > fetch_limit():
                raise TooBig
            name = (r.content_disposition and r.content_disposition.filename) or unquote(
                urlsplit(url).path.rsplit("/", 1)[-1]
            )
            name = re.sub(r"[^\w .()-]", "_", name).strip(" .")[-100:] or "download"
            if r.content_type == "video/mp4" and not name.lower().endswith(".mp4"):
                name += ".mp4"
            path = Path(folder) / name
            total = r.content_length or 0
            headers = getattr(r, "headers", {})
            if (total >= PARALLEL_FROM and headers.get("Accept-Ranges") == "bytes"
                    and not headers.get("Content-Encoding")
                    and await parallel(session, url, path, total)):
                return path
            size = 0
            with path.open("wb") as f:
                async for chunk in r.content.iter_chunked(65536):
                    size += len(chunk)
                    monitor.progress(size,getattr(r,"content_length",None))
                    if size > fetch_limit():
                        raise TooBig
                    f.write(chunk)
            if not size:
                path.unlink()
                return None
            return path
    raise Failed("Too many redirects. Send the original media page.")


def allowed_site(url):
    """Allow individual public social videos, never arbitrary or redirector pages."""
    try:
        if not url or re.search(r"[\s\\\x00-\x1f\x7f]", url):
            return False
        u = urlsplit(url)
        if u.scheme != "https" or u.netloc.lower() not in SITES:
            return False
        host, path = u.hostname, u.path
        if any(part in (".", "..") for part in path.split("/")):
            return False
        if host in ("youtu.be", "fb.watch"):
            return bool(re.fullmatch(r"/[\w-]+/?", path, re.ASCII))
        if host.endswith("youtube.com"):
            return bool(re.fullmatch(r"/(?:shorts|live|embed)/[\w-]+/?", path, re.ASCII)
                        or (path.rstrip("/") == "/watch" and
                            re.fullmatch(r"[\w-]+", parse_qs(u.query).get("v", [""])[0], re.ASCII)))
        if host.endswith("instagram.com"):
            return bool(re.fullmatch(
                r"/(?:(?:[\w.]{1,30}/)?(?:reels?|p|tv)|share(?:/reel)?)/[\w-]+/?", path, re.ASCII))
        return bool(re.fullmatch(
            r"/(?:reels?|share(?:/[rv])?|(?:[\w.-]+/)?videos(?:/[\w.-]+)?)/[\w-]+/?", path, re.ASCII)
            or (path.rstrip("/") in ("/watch","/video.php") and parse_qs(u.query).get("v")))
    except ValueError:
        return False


async def resolve(session, url):
    """Turn a share link into the video link, without leaving the listed sites.

    yt-dlp only follows these with its "generic" extractor, which strangers do not get.
    """
    for _ in range(5):
        if not allowed_site(url):
            raise Failed("Send a supported video link.")
        u = urlsplit(url)
        if u.hostname != "fb.watch" and not u.path.startswith("/share/"):
            return url
        async with session.get(
            url, allow_redirects=False, headers=BROWSER,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as r:
            if r.status not in (301, 302, 303, 307, 308):
                return url
            url = urljoin(url, r.headers.get("Location", ""))
        u = urlsplit(url)
        if u.scheme != "https" or u.netloc.lower() not in SITES:
            raise Failed("This share link leaves the supported sites.")
        if u.path.startswith(("/login", "/accounts/login")):
            url = urljoin(url, parse_qs(u.query).get("next", [url])[0])
        if not allowed_site(url):
            raise Failed("This share link could not be opened. Send the video's own link.")
    raise Failed("Too many redirects. Send the video link directly.")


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


def fetch_limit(owner=True):
    w=monitor.CURRENT.get()
    if owner and w and w.owner and w.split and not LOCAL:
        return large_video.CLOUD_MAX
    return LIMIT if owner else PUBLIC_LIMIT


def command(url, folder, owner, cookies=None, info=None):
    """The yt-dlp command line for one download."""
    limit = fetch_limit(owner)
    # Choose a quality that fits the limit. "<?" keeps formats of unknown size.
    video, audio, whole = (
        f"[filesize<?{int(limit * share)}][filesize_approx<?{int(limit * share)}]"
        for share in (0.85, 0.12, 1)
    )
    args = [
        sys.executable, "-m", "yt_dlp",
        "--ignore-config", "--no-playlist", "--no-progress", "--encoding", "utf-8",
        "--max-filesize", str(limit), "--socket-timeout", "30",
        "--concurrent-fragments", "8", "--http-chunk-size", "10M",
        "-f", f"bv*{video}+ba{audio}/b{whole}/wv*+wa/w",
        "-S", f"res:{extras.QUALITY.get()},vcodec:h264,acodec:aac",
        "--merge-output-format", "mp4", "--remux-video", "mkv>mp4/mov>mp4",
        # Prints the finished file's path, and keeps the notice about skipped files.
        "--print", "after_move:filepath", "--no-quiet",
        "--paths", folder, "-o", "%(title).80B.%(ext)s",
    ]
    if not shutil.which("ffmpeg"):
        args += ["--ffmpeg-location", imageio_ffmpeg.get_ffmpeg_exe()]
    if owner:
        # Lets pages behind a bot check load like in a real browser.
        args += ["--extractor-args", "generic:impersonate"]
    else:
        # "generic" would follow any redirect, so strangers do not get it.
        args += ["--use-extractors", "default,-generic",
                 "--playlist-items", "1", "--match-filters", "!is_live"]
    if PROXY:
        args += ["--proxy", PROXY]
    if owner and cookies:
        args += ["--cookies", cookies]
    if info:
        # Instagram supplies its original post caption in the description.
        args += ["--print-to-file", "after_move:%(description|)s", info]
    if monitor.CURRENT.get():
        args.remove("--no-progress")
        args += ["--progress","--newline","--progress-delta","2",
                 "--progress-template","download:FB_BYTES %(progress.downloaded_bytes)s %(progress.total_bytes,progress.total_bytes_estimate|0)s"]
    return args + ["--", url]


def owner_reason(error):
    # Match known conditions only. Raw messages can include signed links.
    cleaned = re.sub(r"https?://[^\s]+", "[url]", error, flags=re.I).lower()
    for token, label in (
        ("no module named yt_dlp", "The server is missing yt-dlp."),
        ("no space left", "The server is out of disk space."),
        ("ffmpeg not found", "FFmpeg is missing on the server."),
        ("ffmpeg is not installed", "FFmpeg is missing on the server."),
        ("postprocessing:", "Download finished but media conversion failed."),
        ("temporary failure in name resolution", "DNS lookup failed on the server."),
        ("name or service not known", "DNS lookup failed on the server."),
        ("certificate verify failed", "The site's HTTPS certificate could not be verified."),
        ("timed out", "The video site timed out."),
        ("not a bot", "The site blocked this server as a bot."),
        ("confirm your age", "The site requires age verification."),
        ("age-restricted", "The site requires age verification."),
        ("drm", "This video is copy protected (DRM)."),
        ("http error 401", "The site requires authentication (HTTP 401)."),
        ("http error 403", "The site refused access (HTTP 403)."),
        ("http error 404", "The page or file was not found (HTTP 404)."),
        ("http error 410", "The link has expired or was removed (HTTP 410)."),
        ("http error 429", "Too many requests (HTTP 429). Try later."),
        ("requested format is not available", "No compatible video format was available."),
        ("no video formats", "The page did not provide a downloadable video format."),
        ("unsupported url", "No supported public video player was found on this page."),
        ("unable to extract", "The player could not be read by the downloader."),
        ("unable to download webpage", "The source webpage could not be loaded."),
    ):
        if token in cleaned:
            return label
    friendly = reason(cleaned)
    if friendly != "Could not download this link.":
        return friendly
    return "The media extractor failed (DL-EXTRACT). No file was received."


def reason(error):
    text = error.lower()
    return next((say for key, say in REASONS if key in text), "Could not download this link.")


class Temporary(Failed):
    pass


class ReelFailure(Failed):
    def __init__(self, problem):
        self.label = ("IG-" + problem.code + " " + problem.trace).strip()[:60]
        super().__init__(str(problem))


async def media(url, folder, owner=True, note=None):
    canonical = ig_public.reel(url)
    if not canonical:
        return await _extract(url, folder, owner, note)
    try:
        try:
            return await _extract(canonical, folder, owner, note)
        except (TimeoutError, aiohttp.ClientError):
            raise ig_public.Problem("NET") from None
        except FileNotFoundError:
            raise ig_public.Problem("TOOL") from None
        except ig_public.Problem as problem:
            # Only if the extractor could not interpret the public page.
            # Never retry access denials, rate limits or private content.
            if problem.code not in ("EMPTY", "FORMAT", "PARSE"):
                # One anonymous public-page check on an unclassified owner failure.
                # Never retry denied requests, reuse credentials, or retry in a loop.
                if problem.code != "OTHER" or not owner or not problem.trace:
                    raise
            origin = (problem.code + " " + problem.trace).strip()
            try:
                path = await ig_public.fallback(
                    canonical, folder, fetch_limit(owner), public, TooBig
                )
            except ig_public.Problem as second:
                second.trace = "public-check after " + origin
                raise
            except (TimeoutError, aiohttp.ClientError):
                raise ig_public.Problem("NET","public-check after " + origin) from None
            if not path:
                problem.trace = "no-mp4 " + problem.trace
                raise
            if note is not None:
                note.pop("caption", None)
            return path
    except ig_public.Problem as problem:
        LOG.warning("Instagram download failed (IG-%s)", problem.code)
        raise ReelFailure(problem) from None


async def _extract(url, folder, owner=True, note=None):
    """Video or audio from a web page, using yt-dlp without the bot's secrets."""
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    with tempfile.TemporaryDirectory(prefix=PREFIX) as private:
        cookies = None
        # yt-dlp writes to the cookie file, so it gets a copy.
        if owner and COOKIES and os.path.isfile(COOKIES):
            cookies = shutil.copy(COOKIES, Path(private) / "cookies.txt")
        info = Path(private) / "info.txt"
        proc = await asyncio.create_subprocess_exec(
            *command(url, folder, owner, cookies, str(info) if note is not None and reel_text.instagram(url) else None),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            async with asyncio.timeout(TIMEOUT if owner else PUBLIC_TIMEOUT):
                if monitor.CURRENT.get() and isinstance(proc,asyncio.subprocess.Process):
                    out, err = await monitor.pipes(proc)
                else:
                    out, err = await proc.communicate()
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if note is not None and info.is_file():
            with info.open("r", encoding="utf-8", errors="replace") as caption:
                note["caption"] = caption.read(8000).strip()
    if proc.returncode:
        lines = err.decode("utf-8", "replace").splitlines()
        error = "\n".join(x for x in lines if x.startswith("ERROR")) or "\n".join(lines[-3:])
        if "larger than max-filesize" in (out + err).decode("utf-8", "replace").lower():
            raise TooBig
        if ig_public.reel(url):
            raise ig_public.process_problem(out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), proc.returncode)
        if owner and not re.search(r"(?i)HTTP error|restricted|sign in|login required|DRM",error) and re.search(r"(?im)^ERROR: (?:\[generic\] )?Unsupported URL:", error):
            raise NoPlayer(owner_reason(error))
        if (not re.search(r"(?i)login|restricted|private|HTTP Error 4|DRM|certificate|denied",error)
                and re.search(r"(?i)timed out|connection reset|HTTP Error (?:500|502|503|504)\b",error)):
            raise Temporary("Video source temporarily unavailable.")
        message = owner_reason(error) if owner else reason(error)
        LOG.warning("Media extractor failed (code %s)", proc.returncode)
        raise Failed(message)
    out = out.decode("utf-8", "replace")
    # A skipped video stream can still leave the audio alone behind.
    if "larger than max-filesize" in out.lower() or b"larger than max-filesize" in err.lower():
        raise TooBig
    for line in reversed(out.splitlines()):
        path = Path(line.strip())
        if (path.parent.resolve() == Path(folder).resolve() and not path.is_symlink()
                and path.is_file() and path.stat().st_size):
            return path
    if ig_public.reel(url):
        # Some extractor skips leave no output path despite a successful exit.
        raise ig_public.process_problem(out, err.decode("utf-8", "replace"), proc.returncode)
    if not owner:
        raise Failed(f"File is over the {PUBLIC_LIMIT // 1048576} MB limit, or it is a live stream.")
    raise Failed("No complete media file was produced (DL-EMPTY).")


async def details(path):
    """Size and length of a video, so Telegram shows it in the right shape."""
    tool = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    proc = await asyncio.create_subprocess_exec(
        tool, "-hide_banner", "-i", str(path),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(60):
            info = (await proc.communicate())[1].decode("utf-8", "replace")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    size = re.search(r"Video: .*?, (\d{2,5})x(\d{2,5})", info)
    if not size:
        return None  # Audio only, or not a readable video.
    width, height = int(size[1]), int(size[2])
    if re.search(r"rotation of -?(90|270)\.", info):
        width, height = height, width
    found = {"width": width, "height": height}
    if length := re.search(r"Duration: (\d+):(\d\d):(\d\d)", info):
        found["duration"] = int(length[1]) * 3600 + int(length[2]) * 60 + int(length[3])
    return found


async def upload(ctx, chat, topic, path, text=None, *, video_only=False):
    options = dict(chat_id=chat, filename=path.name, read_timeout=TIMEOUT,
                   write_timeout=TIMEOUT, **topic)
    if video_only:
        options["filename"] = path.name if re.fullmatch(r"part-[0-9]{3}\.mp4",path.name) else "video.mp4"
    elif text:
        options["caption"] = text
    video = await details(path) if path.suffix.lower() == ".mp4" else None
    if LOCAL:
        # The local server reads the file from disk, so it is never held in memory.
        os.chmod(path.parent, 0o755)
        os.chmod(path, 0o644)
    if video:
        try:
            with path.open("rb") as f:
                return await ctx.bot.send_video(
                    video=path if LOCAL else f, supports_streaming=True, **video, **options
                )
        except BadRequest:
            if video_only:
                raise
    if video_only:
        raise Failed("No playable MP4 video was found.")
    if LOCAL:
        return await ctx.bot.send_document(document=path, **options)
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


def public_auto(db, uid):
    """Public DMs start enabled. An explicit opt-out persists across restarts."""
    topics(db)
    row = db.execute("SELECT topic FROM dl_topic WHERE chat=?", (uid,)).fetchone()
    return row is None or row[0] == 0


def forget(db, chat):
    topics(db)
    # A negative topic is an explicit opt-out, distinct from first use.
    remember(db, chat, -1)


def remember_first_use(db, chat, topic):
    topics(db)
    with db:
        db.execute("INSERT OR IGNORE INTO dl_topic VALUES(?,?)", (chat, topic))


def clean_leftovers():
    """A restart in the middle of a job can leave its folder behind."""
    for path in Path(FOLDER or tempfile.gettempdir()).glob(PREFIX + "*"):
        shutil.rmtree(path, ignore_errors=True)


async def worker(app):
    clean_leftovers()
    while True:
        try:
            await expire(app.bot, app.bot_data["db"])
            disk_import.prune(app.bot_data["db"])
            reel_text.prune(app.bot_data)
            await disk_request.timeout(app)
        except Exception as err:  # noqa: BLE001
            LOG.warning("File cleanup failed (%s)", type(err).__name__)
        await asyncio.sleep(30)


def job(ctx, chat, topic, url, owner=True, *, guided=False):
    # Reserve synchronously before handing the task to PTB. No URLs in queue metadata.
    data=ctx.bot_data
    if monitor.full(data,owner):
        return ctx.bot.send_message(chat_id=chat,text="Download queue full. Try later.",**topic)
    w=monitor.Work(monitor.site_for(url),owner)
    if data.get("metrics_ready") and owner and not LOCAL:
        w.split=extras.get(data["db"],data.get("support_owner"),"large")=="on"
    data.setdefault("video_work",[]).append(w)
    return run_video(ctx,chat,topic,url,owner,guided,w)


async def run_video(ctx,chat,topic,url,owner,guided,w):
    data=ctx.bot_data
    token=monitor.CURRENT.set(w)
    try:
        detailed = (owner and chat > 0 and data.get("metrics_ready")
                    and extras.get(data["db"], chat, "progress") == "on")
        feedback.stage(lambda: monitor.video_label(data, w, detailed))
        async with BUSY:
            for attempt in (1,2):
                w.stage="Checking"
                w.tries=attempt
                w.total=w.size=0
                if await attempt_video(ctx,chat,topic,url,owner,guided,w)!="retry":
                    break
                monitor.count(data,"retry",w.site)
                w.stage="Waiting to retry"
                await asyncio.sleep(1)
    finally:
        monitor.CURRENT.reset(token)
        data["video_work"].remove(w)
        monitor.count(data,"ok" if w.delivered else "fail",w.site)
        monitor.stamp(data,"Video · "+w.site,"Sent" if w.delivered else "Failed",w.delivered)
        if not owner and not w.delivered and w.problem:
            await error_report.send(ctx, f"{w.site} · {w.stage}", w.problem)


async def done_notice(ctx, chat, topic):
    """A separate message, so the person knows the whole job has finished."""
    try:
        note = await ctx.bot.send_message(chat_id=chat, text="✅ Download complete.", **topic)
        expire_later(ctx.bot_data["db"], chat, note.message_id)
    except Exception as err:  # noqa: BLE001 - the file is already delivered
        LOG.warning("Completion notice failed (%s)", type(err).__name__)


async def attempt_video(ctx, chat, topic, url, owner, guided, w):
    limit = fetch_limit(owner)
    tera = terabox.matches(url)
    disk = owner and diskwala(url)
    ig = reel_text.instagram(url)
    async def say(text):
        w.problem = text
        if disk:
            # Store a short diagnostic, never the URL or raw extractor errors.
            code = "DW-FAILED"
            for marker, value in (
                ("service temporarily unavailable", "DW-SERVICE"),
                ("DNS lookup","DW-DNS"), ("HTTP 401", "DW-401"), ("HTTP 403", "DW-403"),
                ("HTTP 404", "DW-404"), ("HTTP 410", "DW-410"),
                ("HTTP 429", "DW-429"), ("File is over", "DW-SIZE"),
                ("Could not split","DW-SPLIT"), ("No playable MP4", "DW-FORMAT"), ("Telegram", "DW-UPLOAD"),
                ("DL-TIMEOUT", "DW-TIMEOUT"), ("DL-NETWORK", "DW-NET"),
                ("DL-URL", "DW-URL"), ("DL-IO", "DW-IO"),
                ("Not enough free", "DW-STORAGE"), ("private topic", "DW-SCOPE"),
            ):
                if marker in text:
                    code = value
                    break
            panel.error(ctx.bot_data, ctx.bot.id, "DiskWala " + code)
            if guided and await disk_import.safe(ctx, chat, topic):
                await ctx.bot.send_message(chat_id=chat, text=code+" · "+text,
                                           **topic)
            return
        if "boot" in ctx.bot_data:panel.error(ctx.bot_data,ctx.bot.id,"Media download failed")
        await ctx.bot.send_message(chat_id=chat, text=text, **topic)

    try:
        if tera and (not owner or not await disk_import.safe(ctx, chat, topic)):
            return
        share = disk_import.digest(url) if owner else None
        if share:
            if not await disk_import.safe(ctx, chat, topic):
                await say("Use your private bot chat. Could not verify the private topic.")
                return
            w.stage="Checking saved copy"
            sent = await disk_import.replay(ctx, chat, topic, share)
            if sent:
                w.delivered=True
                expire_later(ctx.bot_data["db"], chat, sent.message_id)
                await done_notice(ctx, chat, topic)
                return
        w.stage="Downloading"
        started = time.monotonic()
        if FOLDER:
            os.makedirs(FOLDER, exist_ok=True)
        if (w.split or LOCAL) and shutil.disk_usage(FOLDER or tempfile.gettempdir()).free < 2 * limit+128*1048576:
            await say("Not enough free disk space on the server.")
            return
        with tempfile.TemporaryDirectory(prefix=PREFIX, dir=FOLDER) as folder:
            session = ctx.bot_data["session"]
            path = None
            note = {}
            hint = {}
            clean_reel = ig_public.reel(url)
            if tera:
                try:
                    path = await terabox.fetch(url, folder, limit, TIMEOUT, monitor.progress)
                except terabox.MultipleVideos as exc:
                    feed = ctx.bot_data.get("explore")
                    if feed and chat == feed.owner and owner:
                        await feed.offer_folder(url)
                        return
                    raise Failed(str(exc)) from None
                except terabox.TooLarge:
                    raise TooBig from None
                except terabox.Error as exc:
                    raise Failed(str(exc)) from None
            elif clean_reel:
                url = clean_reel
            elif owner:
                try:
                    path = await direct(session, url, folder, hint)
                except (aiohttp.ClientError, TimeoutError):
                    if disk:
                        raise
                    pass  # yt-dlp may still manage other providers.
            else:
                url = await resolve(session, url)
            if share and path is None and hint.get("frame") and not hint.get("download"):
                path = await embedded_file(session, hint["frame"], folder)
            if owner and path is None and diskwala(url) and hint.get("download"):
                path = await direct(session, hint["download"], folder, video_only=True)
            if disk and path is None:
                # The official app page can embed an unrelated tutorial or ad.
                # Never give that page to a generic video extractor.
                issue = ("DW-RESPONSE" if hint.get("download") else
                         "DW-PLAYER" if hint.get("frame") else hint.get("reason","DW-NOFILE"))
                panel.error(ctx.bot_data,ctx.bot.id,"DiskWala "+issue)
                LOG.info("DiskWala did not supply a public video")
                if guided and share:
                    await disk_import.prompt(ctx, chat, topic, url, local_only=True, issue=issue)
                return
            if path is None:
                try:
                    quality=ctx.bot_data.get("quality",480) if owner else 480
                    token=extras.QUALITY.set(quality)
                    try:
                        path = await media(url, folder, owner, note)
                    finally:
                        extras.QUALITY.reset(token)
                except NoPlayer as exc:
                    if owner and hint.get("frame"):
                        path = await embedded_file(session, hint["frame"], folder)
                    if not path:
                        raise Failed(DISK_PAGE if diskwala(url) else str(exc)) from None
            if path.stat().st_size > limit:
                raise TooBig
            # The topic may have gained a member while the file was downloading.
            if (share or (owner and chat < 0)) and not await disk_import.safe(ctx, chat, topic):
                return
            w.stage="Uploading"
            size_mb = path.stat().st_size / 1048576
            fetched = time.monotonic()
            took = max(fetched - started, 0.001)
            LOG.warning("TIMING %s download: %.1f MB in %.0f s (%.2f MB/s)",
                        w.site, size_mb, took, size_mb / took)
            if path.stat().st_size>LIMIT:
                if not w.split:
                    raise TooBig
                w.stage="Splitting"
                try:
                    parts=await large_video.split(path,LIMIT,details)
                except large_video.CannotSplit:
                    raise Failed("Could not split this MP4 safely. Try lower quality or Local API.")
                for i,part in enumerate(parts,1):
                    if chat<0 and not await disk_import.safe(ctx,chat,topic):
                        return
                    w.stage=f"Uploading {i}/{len(parts)}"
                    sent=await upload(ctx,chat,topic,part,None,video_only=True)
                    expire_later(ctx.bot_data["db"],chat,sent.message_id)
                    if i<len(parts):
                        await asyncio.sleep(1.1)
            elif ig or disk or tera:
                sent = await upload(ctx, chat, topic, path, None, video_only=True)
            else:
                sent = await upload(ctx, chat, topic, path, None)
            w.delivered=True
            took = max(time.monotonic() - fetched, 0.001)
            LOG.warning("TIMING %s upload+split: %.1f MB in %.0f s (%.2f MB/s)",
                        w.site, size_mb, took, size_mb / took)
            if owner and ctx.bot_data.get("support_owner") and "boot" in ctx.bot_data:
                extras.record(ctx,url,"Video")
            if ig:
                reel_text.save(ctx.bot_data, chat, topic, sent.message_id, note.get("caption"), KEEP)
            if path.stat().st_size<=LIMIT:
                expire_later(ctx.bot_data["db"], chat, sent.message_id)
            await done_notice(ctx, chat, topic)
    except ReelFailure as err:
        if w.stage=="Downloading" and w.tries==1 and err.label.split()[0]=="IG-NET":
            return "retry"
        w.problem = err.label
        panel.error(ctx.bot_data, ctx.bot.id, err.label)
        await ctx.bot.send_message(chat_id=chat, text=str(err), **topic)
    except Failed as err:
        if isinstance(err,Temporary) and w.stage=="Downloading" and w.tries==1:
            return "retry"
        msg = str(err)
        if owner and diskwala(url) and not msg.startswith("DiskWala"):
            msg = "DiskWala · " + msg
        await say(msg)
    except TooBig:
        await say(f"File is over the {limit // 1048576} MB limit.")
    except TelegramError:
        await say("Telegram could not complete this request." if share else "Downloaded, but the upload to Telegram failed.")
    except (ValueError, OSError, TimeoutError, aiohttp.ClientError) as err:
        if (w.stage=="Downloading" and w.tries==1
                and isinstance(err,(TimeoutError,aiohttp.ClientConnectionError,aiohttp.ClientPayloadError))
                and not isinstance(err,(aiohttp.ClientSSLError,aiohttp.ServerFingerprintMismatch))):
            return "retry"
        LOG.warning("Download failed (%s)", type(err).__name__)
        message = "Could not download this link."
        if owner:
            if isinstance(err, TimeoutError):
                message = "Download timed out (DL-TIMEOUT)."
            elif isinstance(err, aiohttp.ClientError):
                message = "The server could not read the media response (DL-NETWORK)."
            elif isinstance(err, OSError):
                message = "Server file or tool error (DL-IO)."
            else:
                message = "Invalid URL or blocked redirect (DL-URL)."
        await say(message)


async def start(update, ctx):
    chat = update.effective_chat
    private = chat.type == "private"
    if not private and not reels.allowed(update, ctx):
        return
    owner = not private or is_owner(update, ctx)
    msg = update.effective_message
    topic = {"message_thread_id": msg.message_thread_id}
    words = msg.text.split()
    command_used = words[0].startswith("/")
    # Public switches operate only on the sender’s own private chat.
    place = msg.message_thread_id if not private else 0
    if not owner:
        if not private or chat.id != update.effective_user.id:
            return
        if "room" not in ctx.bot_data:
            # A standalone downloader can start before the chat module.
            chat_safety.create(ctx.bot_data["db"])
    if command_used and words[1:] and words[1].lower() == "off":
        if place is not None:
            forget(ctx.bot_data["db"], chat.id)
        await ctx.bot.send_message(chat_id=chat.id, text="Auto download is off.", **topic)
        return
    if command_used and place is not None and len(words) == 2 and words[1].lower() == "on":
        remember(ctx.bot_data["db"], chat.id, place)
        await ctx.bot.send_message(chat_id=chat.id, text="Auto download is on.", **topic)
        return
    if owner and command_used and words[1:2] == ["forget"]:
        ref = disk_import.digest(words[2]) if len(words) == 3 else None
        if not ref:
            text = "Use /dl forget followed by the original DiskWala app link."
        elif not await disk_import.safe(ctx, chat.id, topic):
            return
        elif disk_import.remove(ctx, chat.id, topic, ref):
            text = "Unlinked. Telegram messages are unchanged."
        else:
            text = "No saved copy here."
        await ctx.bot.send_message(chat_id=chat.id, text=text, **topic)
        return
    if owner and command_used and place is not None:
        remember_first_use(ctx.bot_data["db"], chat.id, place)
    # Take the first link and ignore any other text pasted with it.
    url = first_link(msg.text)
    if not url:
        text = "Use: /dl https://..."
        if private and owner:
            text = "Auto download is on. Just paste a link. Send /dl off to stop."
    elif re.match(r"^https?://(?:(?:www|m)\.)?youtube\.com/post/", url, re.I):
        text = "This is a YouTube community post. Open the video and send its Watch or Shorts link."
    elif not owner and (not allowed_site(url) or len(LINK.findall(msg.text)) != 1):
        text = "Send a YouTube, Instagram or Facebook video link (https)."
    elif not owner and chat_safety.restricted(ctx.bot_data["db"], chat.id):
        text = "Video downloads are unavailable for this profile."
    elif not (owner and (disk_import.digest(url) or terabox.matches(url))) and not await public(url):
        text = "That link is not a public web address."
    elif monitor.full(ctx.bot_data,owner):
        text = "Download queue full. Try again shortly."
    elif not owner and (left := wait_left(ctx.bot_data["db"], update.effective_user.id)):
        text = f"One video every 10 minutes. Try again in {math.ceil(left / 60)} min."
    else:
        if owner and "boot" in ctx.bot_data:
            ctx.bot_data["quality"]=int(extras.get(ctx.bot_data["db"],ctx.bot_data["support_owner"],"quality","480"))
        feedback.schedule(ctx, job(ctx, chat.id, topic, url, owner), "Preparing video…")
        return
    if owner and diskwala(url):
        panel.error(ctx.bot_data, ctx.bot.id, "DiskWala " + ("DW-BUSY" if monitor.full(ctx.bot_data,owner) else "DW-URL"))
    else:
        await ctx.bot.send_message(chat_id=chat.id, text=text, **topic)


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


async def pasted_private(update, ctx):
    """Handle a single pasted link without changing any active conversation."""
    chat, msg = update.effective_chat, update.effective_message
    if chat.type != "private" or chat.id != update.effective_user.id:
        return False
    text = (msg.text or "").strip()
    url = first_link(text)
    if not url:
        return False
    db = ctx.bot_data["db"]
    if is_owner(update, ctx):
        if not is_download_topic(db, chat.id, 0):
            return False
        import linkmenu  # imports this module
        # TeraBox and DiskWala have one job each, so they download at once.
        if (LINK.fullmatch(text) and linkmenu.enabled(db)
                and not (terabox.matches(url) or diskwala(url))):
            await linkmenu.offer(ctx, chat.id, url)
            return True
    else:
        if not LINK.fullmatch(text):
            return False
        # Do not forward a DiskWala URL into search or an external resolver.
        if terabox.matches(url):
            await ctx.bot.send_message(chat_id=chat.id, text="TeraBox is owner-only.")
            return True
        if diskwala(url):
            await ctx.bot.send_message(chat_id=chat.id, text="DiskWala is owner-only.")
            return True
        if not allowed_site(url):
            return False
        if any(getattr(msg, field, None) for field in (
                "forward_origin", "via_bot", "sender_chat", "business_connection_id",
                "has_protected_content", "reply_to_message")):
            return True
        if not public_auto(db, chat.id):
            await ctx.bot.send_message(chat_id=chat.id, text="Auto download is off. Use /dl LINK or /dl on.")
            return True
        if "room" not in ctx.bot_data:
            chat_safety.create(db)
        if not chat_safety.restricted(db, chat.id):
            import linkmenu  # imports this module
            await linkmenu.offer(ctx, chat.id, url, owner=False)
            return True
    await start(update, ctx)
    return True
