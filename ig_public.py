"""Instagram reel helpers. No login, third-party resolver, or arbitrary redirects."""

import asyncio
import json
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


def published_videos(doc):
    """Read only public VideoObject file metadata on the share page itself."""
    tags = doc.find_all("script", type="application/ld+json", limit=17)
    if len(tags) > 16:
        return
    for tag in tags:
        raw = tag.string
        if not raw or len(raw) > 65536 or tag.has_attr("src") or tag.has_attr("hidden"):
            continue
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if isinstance(payload, dict) and "@graph" in payload:
            payload = payload["@graph"]
        for obj in payload if isinstance(payload, list) else [payload]:
            if not isinstance(obj, dict) or obj.get("@type") != "VideoObject":
                continue
            if (str(obj.get("isAccessibleForFree", True)).lower() != "true"
                    or obj.get("requiresSubscription") or obj.get("offers")
                    or obj.get("encodingFormat", "video/mp4") != "video/mp4"):
                continue
            if isinstance(obj.get("contentUrl"), str):
                yield obj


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
    # Some publishers provide an explicit video enclosure rather than og:video.
    if not links:
        links = {
            e["href"].strip()
            for e in doc.select('link[rel~="enclosure"][type="video/mp4"][href]')
        }
    if not links:
        # Verify the structured video's own identity as well as the document.
        links = {obj["contentUrl"].strip() for obj in published_videos(doc)
                 if isinstance(obj.get("url"), str) and identity(obj["url"]) == code}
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
    "HTTP": "Instagram did not accept the request.",
    "OTHER": "Could not retrieve this reel.",
}


class Problem(Exception):
    def __init__(self, code, trace=""):
        self.code = code
        self.trace = trace
        super().__init__(f"{MESSAGES[code]} (IG-{code})")


def process_problem(out, err, status):
    # Keep only fixed error markers from stdout; private file names can occur there.
    clean = re.sub(r"\x1b\[[0-9;]*m", "", out)
    extra = "\n".join(
        line
        for line in clean.splitlines()
        if line.lstrip().lower().startswith(("error:", "warning:"))
    )
    diagnostic = err + "\n" + extra
    code = diagnose(diagnostic, status)
    if status == 0 and not out.strip() and not err.strip():
        code = "EMPTY"
    stage = "start"
    for line in clean.lower().splitlines():
        if line.startswith("[instagram]"):
            stage = next(
                (
                    label
                    for key, label in (
                        ("setting up session", "session"),
                        ("checking post accessibility", "check"),
                        ("graphql", "metadata"),
                        ("downloading webpage", "page"),
                        ("downloading video info", "metadata"),
                    )
                    if key in line
                ),
                "extract",
            )
        elif line.startswith("[info]") and "downloading" in line:
            stage = "select"
        elif line.startswith("[download]"):
            stage = "transfer"
        elif line.startswith(("[merger]", "[videoremuxer]", "[fixup")):
            stage = "merge"
    trace = f"{stage} exit={status}"
    # Only allowlisted fields, never a raw URL, username, file path or exception string.
    safe = re.sub(r"https?://\S+", "", diagnostic.lower())
    http = re.search(
        r"\b(?:http(?: error)?|status(?: code)?)\s*[:=]?\s*([45][0-9]{2})\b", safe
    )
    curl = re.search(r"\bcurl:\s*\(([0-9]{1,3})\)", safe)
    if http:
        trace += " http=" + http[1]
    elif curl:
        trace += " curl=" + curl[1]
    elif not diagnostic.strip():
        trace += " no-stderr"
    else:
        for token in (
            "keyerror",
            "typeerror",
            "valueerror",
            "indexerror",
            "attributeerror",
            "jsondecodeerror",
            "unicodeencodeerror",
            "sslerror",
            "oserror",
            "traceback",
        ):
            if token in safe:
                trace += " " + token
                break
    return Problem(code, trace)


def diagnose(stderr, status):
    s = re.sub(r"https?://\S+", "", stderr.lower())
    # The empty-response message includes login advice even for public posts.
    main = "\n".join(
        line.partition("check if this post is accessible")[0] for line in s.splitlines()
    )
    main = re.sub(
        r"\b(?:http(?: error)?|status(?: code)?)\s*[:=]?\s*([45][0-9]{2})\b",
        r"http error \1",
        main,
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
                "restricted",
                "age gate",
                "not permitted",
                "captcha",
                "consent required",
                "access is denied",
                "challenge required",
                "not authorized",
                "disabled",
                "permission required",
                "not allowed",
                "try again in",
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
                "account required",
                "followers only",
                "authentication required",
                "unauthorized",
                "logged in",
                "sign up",
                "login_required",
                "follow this account",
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
                "no longer available",
                "isn't available",
                "isn’t available",
                "is not available in your",
                "not found on instagram",
                "does not exist",
                "has been deleted",
                "geo-restricted",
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
                "read-only file system",
                "file name too long",
                "invalid argument:",
                "cannot open shared object file",
                "modulenotfounderror",
                "importerror:",
                "failed to load shared library",
                "requires python",
                "is not supported by this version",
                "not a valid netscape",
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
                "http error 5",
                "failed to resolve",
                "could not resolve",
                "connection refused",
                "connection aborted",
                "connection closed",
                "connection broken",
                "remote end closed",
                "unable to connect",
                "proxyerror",
                "sslerror",
                "ssl certificate",
                "curl: (6)",
                "curl: (7)",
                "curl: (28)",
                "curl: (35)",
                "curl: (60)",
            ),
        ),
        ("HTTP", ("http error 4",)),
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
                "failed to extract",
                "invalid json",
                "jsondecodeerror",
                "unexpected response",
                "unable to find video",
                "failed to parse",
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
    if 400 <= r.status < 500:
        raise Problem("HTTP")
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
                    import monitor
                    monitor.progress(size,getattr(r,'content_length',None))
                    if size > limit:
                        raise too_big()
                    f.write(chunk)
            with path.open("rb") as f:
                if f.read(12)[4:8] != b"ftyp":
                    raise Problem("DATA")
            return path
