"""Instagram reel helpers. No login, third-party resolver, or arbitrary redirects."""

import asyncio
from pathlib import Path
import re
from urllib.parse import urlsplit
import aiohttp
from bs4 import BeautifulSoup


def reel(url):
    try:
        u = urlsplit(url)
    except ValueError:
        return None
    if (
        u.scheme != "https"
        or u.netloc.lower() not in ("instagram.com", "www.instagram.com")
        or "\\" in url
    ):
        return None
    m = re.fullmatch(
        r"/(?:[A-Za-z0-9._]{1,30}/)?reels?/([a-zA-Z0-9_-]{1,28})/?", u.path
    )
    if m and not u.path.startswith("/share/"):
        return "https://www.instagram.com/reel/" + m[1] + "/"


def identity(url):
    try:
        u = urlsplit(url)
    except ValueError:
        return None
    if u.scheme == "https" and u.netloc.lower() in (
        "instagram.com",
        "www.instagram.com",
    ):
        m = re.fullmatch(
            r"/(?:[A-Za-z0-9._]{1,30}/)?(?:reels?|p)/([a-zA-Z0-9_-]{1,28})/?", u.path
        )
        if m:
            return m[1]


def preview(html, url):
    # A single explicit public video, bound to this exact Instagram shortcode.
    doc = BeautifulSoup(html, "html.parser")
    if doc.find("input", type="password") or doc.find("base", href=True):
        return None
    refs = [
        e.get("content") or e.get("href")
        for e in doc.select(
            'meta[property="og:url"][content],link[rel~="canonical"][href]'
        )
    ]
    code = identity(url)
    if not code or not refs or any(identity(x) != code for x in refs):
        return None
    links = {
        e["content"].strip()
        for e in doc.select("meta[property][content]")
        if e["property"].lower() in ("og:video", "og:video:url", "og:video:secure_url")
    }
    if len(links) != 1:
        return None
    target = links.pop()
    if re.search(r"[\s\\\x00-\x1f\x7f]", target):
        return None
    try:
        t = urlsplit(target)
    except ValueError:
        return None
    if t.scheme != "https" or not re.fullmatch(
        r"(?:[A-Za-z0-9-]+\.)+(?:cdninstagram\.com|fbcdn\.net)", t.netloc.lower()
    ):
        return None
    if not t.path.lower().endswith(".mp4"):
        return None
    return target


# Only stable messages may enter Telegram, logs and the owner's /errors list.
MESSAGES = {
    "LIMIT": "Instagram is limiting requests. Try later.",
    "LOGIN": "Instagram requires login or access to this reel.",
    "BLOCK": "Instagram refused access to this reel.",
    "GONE": "Instagram says this reel is unavailable.",
    "EMPTY": "Instagram returned no video for this reel.",
    "FORMAT": "No compatible MP4 was available.",
    "NET": "Could not reach Instagram. Try later.",
    "TOOL": "The server needs its media tools checked.",
    "PARSE": "Could not read this Instagram reel.",
    "DATA": "Instagram did not return a complete MP4.",
    "OTHER": "Instagram download failed.",
}


class Problem(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(f"{MESSAGES[code]} (IG-{code})")


def diagnose(stderr, status):
    s = re.sub(r"https?://\S+", "", stderr.lower())
    # The empty-response message includes login advice even for public posts.
    main = "\n".join(
        line.partition("check if this post is accessible")[0] for line in s.splitlines()
    )
    for code, words in (
        (
            "LIMIT",
            (
                "http error 429",
                "too many requests",
                "rate-limit",
                "rate limit",
                "wait a few minutes",
                "try again later",
            ),
        ),
        (
            "BLOCK",
            (
                "http error 403",
                "forbidden",
                "drm",
                "restricted video",
                "age-restricted",
                "age verification",
                "access denied",
                "not granting access",
                "blocked",
                "challenge_required",
                "checkpoint_required",
                "not a bot",
            ),
        ),
        (
            "LOGIN",
            (
                "login",
                "log in",
                "sign in",
                "private",
                "logged-in",
                "registered users",
                "http error 401",
                "cookies are no longer valid",
                "only available to",
            ),
        ),
        (
            "GONE",
            (
                "http error 404",
                "http error 410",
                "no video in this post",
                "not available in your country",
                "unavailable",
                "has been removed",
            ),
        ),
        (
            "TOOL",
            (
                "no module named",
                "no space left",
                "ffmpeg not found",
                "ffmpeg is not installed",
                "no such option",
                "invalid output template",
                "postprocessing:",
                "permission denied",
            ),
        ),
        (
            "NET",
            (
                "timed out",
                "certificate verify failed",
                "name resolution",
                "name or service not known",
                "connection reset",
                "network is unreachable",
                "http error 50",
            ),
        ),
        (
            "EMPTY",
            (
                "empty media response",
                "no video formats found",
                "no video formats available",
            ),
        ),
        ("FORMAT", ("requested format is not available",)),
        (
            "PARSE",
            (
                "unable to extract",
                "unable to parse",
                "unsupported url",
                "unable to decode",
            ),
        ),
    ):
        if any(t in main for t in words):
            return code
    return "TOOL" if status == 2 or status < 0 else "OTHER"


def gate(r):
    if 500 <= r.status <= 599:
        raise Problem("NET")
    if r.status == 429:
        raise Problem("LIMIT")
    if r.status in (401, 403, 404, 410):
        raise Problem({401: "LOGIN", 403: "BLOCK", 404: "GONE", 410: "GONE"}[r.status])
    if (
        r.status in (301, 302, 303, 307, 308)
        and "login" in r.headers.get("Location", "").lower()
    ):
        raise Problem("LOGIN")
    return r.status == 200


async def fallback(url, folder, limit, public, too_big):
    if not reel(url) or not await public(url):
        return None
    # Always use a new cookie-free session. Reject redirects, including CDN hops.
    async with aiohttp.ClientSession(
        cookie_jar=aiohttp.DummyCookieJar(),
        timeout=aiohttp.ClientTimeout(total=60, sock_read=15),
    ) as session:
        async with session.get(
            url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=12)
        ) as r:
            if not gate(r) or r.content_type != "text/html":
                return None
            head = bytearray()
            async for chunk in r.content.iter_chunked(32768):
                head.extend(chunk)
                if len(head) > 750000:
                    return None
                if b"</head>" in head[-len(chunk) - 10 :].lower():
                    break
        html = re.split(
            "</head>", head.decode("utf8", "replace"), maxsplit=1, flags=re.I
        )[0]
        target = await asyncio.to_thread(preview, html, url)
        if not target or not await public(target):
            return None
        async with session.get(
            target, allow_redirects=False, auto_decompress=False
        ) as r:
            if not gate(r) or r.content_type != "video/mp4":
                return None
            if (r.content_length or 0) > limit:
                raise too_big()
            path = Path(folder) / "findbuddy-ig-direct.mp4"
            if path.exists() or path.is_symlink():
                return None
            size = 0
            with path.open("xb") as f:
                async for chunk in r.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > limit:
                        raise too_big()
                    f.write(chunk)
            with path.open("rb") as f:
                if f.read(12)[4:8] != b"ftyp":
                    raise Problem("DATA")
            return path
