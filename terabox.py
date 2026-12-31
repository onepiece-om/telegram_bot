"""Single public TeraBox video via the owner's Cloudflare Worker."""
import argparse
import asyncio
import getpass
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit
import warnings

import aiohttp

CONFIG = Path(__file__).resolve().with_name(".env.terabox")
DOMAINS = frozenset("""
terabox.com terabox.app terabox.club teraboxapp.com teraboxlink.com teraboxshare.com
terasharelink.com terasharefile.com terafileshare.com terabox1.com terabox2.com
1024terabox.com 1024tera.com 4funbox.com 4funbox.co mirrobox.com nephobox.com
momerybox.com tibibox.com freeterabox.com gibibox.com box-links.com
""".split())


class Error(Exception):
    """Only safe, locally defined messages go to Telegram."""


class NotFound(Error):
    pass


class MultipleVideos(Error):
    pass


class TooLarge(Error):
    pass


def matches(url):
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        return ".".join(host.split(".")[-2:]) in DOMAINS
    except ValueError:
        return False


def clean(url):
    u = urlsplit(url)
    if (not matches(url) or u.scheme != "https" or u.netloc.lower() != u.hostname
            or not re.fullmatch(r"[a-z0-9.-]+", u.hostname) or len(url) > 2048):
        raise Error("TeraBox · Use a public HTTPS share link.")
    args = parse_qs(u.query, keep_blank_values=True)
    if any(k.lower() in {"pwd", "password", "passcode", "key"} for k in args):
        raise Error("TeraBox · Use a public share without a password.")
    if re.fullmatch(r"/s/[a-zA-Z0-9_-]{1,256}/?", u.path):
        return "https://" + u.hostname + u.path.rstrip("/")
    ids = args.get("surl", [])
    if (u.path.rstrip("/") in {"/sharing/link", "/share/link", "/wap/share/file"}
            and len(ids) == 1 and re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", ids[0])):
        return "https://" + u.hostname + u.path + "?surl=" + ids[0]
    raise Error("TeraBox · Send the public /s/ link for one video.")


def validate(origin, key):
    if not isinstance(origin, str) or not re.fullmatch(
            r"https://[a-z0-9-]{1,63}\.[a-z0-9-]{1,63}\.workers\.dev", origin):
        raise Error("Use your HTTPS workers.dev origin without a path.")
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,512}", key):
        raise Error("Invalid API_KEY format.")
    return origin, key


def credentials():
    try:
        if CONFIG.is_symlink() or CONFIG.stat().st_mode & 0o077:
            raise Error("TeraBox · Check owner-only config permissions.")
        config = json.loads(CONFIG.read_text())
        return validate(config["origin"], config["key"])
    except (KeyError, TypeError, ValueError, OSError):
        raise Error("TeraBox · Run the private setup on Oracle first.") from None


async def payload(response):
    data = bytearray()
    async for chunk in response.content.iter_chunked(65536):
        if len(data) + len(chunk) > 1048576:
            raise Error("TeraBox · Response too large.")
        data.extend(chunk)
    try:
        result = json.loads(data)
        if isinstance(result, dict):
            return result
    except (ValueError, RecursionError):
        pass
    raise Error("TeraBox · Unexpected Worker response.")


def code(obj):
    err = obj.get("error")
    return str(err.get("code")) if isinstance(err, dict) else ""


def errno_note(body):
    """Worker 2.0.4+ says which TeraBox errno it saw. Only integers are shown."""
    err = body.get("error")
    nums = err.get("errnos") if isinstance(err, dict) else None
    if not isinstance(nums, list):
        return ""
    nums = [str(n) for n in nums[:5] if type(n) is int and abs(n) < 10**9]
    return f" (TeraBox errno {', '.join(nums)})" if nums else ""


async def check(response):
    if response.status == 200:
        return
    if 300 <= response.status < 400:
        raise Error("TeraBox · Unexpected redirect blocked.")
    body = await payload(response) if response.content_type == "application/json" else {}
    tag = code(body)
    if tag == "not_found" and response.status == 404:
        raise NotFound("TeraBox · Worker couldn't find this share or file. Check the original or try a fresh public link."
                       + errno_note(body))
    message = {
        "unauthorized": "Check the Worker API key.",
        "password_required": "Password-protected share.",
        "verification_required": "TeraBox requires verification.",
        "cookie_invalid": "Renew the TeraBox session in Cloudflare.",
        "rate_limited": "Rate limited. Try again later.",
        "not_found": "Share or file no longer available.",
        "empty_share": "No downloadable file.",
        "unsupported_host": "Unsupported share domain.",
    }.get(tag)
    if not message:
        # Show the Worker's own error code, so the reason is visible in Telegram.
        shown = f" ({tag})" if re.fullmatch(r"[a-z0-9_]{1,40}", tag) else ""
        message = f"Worker returned HTTP {response.status}{shown}."
    raise Error("TeraBox · " + message + errno_note(body))


def choose(obj, limit):
    share, files = obj.get("share", {}), obj.get("files")
    if obj.get("status") != "success" or not isinstance(share, dict) or not isinstance(files, list):
        raise Error("TeraBox · Unexpected share response.")
    if share.get("password_protected"):
        raise Error("TeraBox · Password-protected share.")
    videos = [f for f in files if isinstance(f, dict) and
              (f.get("category") == "video" or str(f.get("mime_type", "")).startswith("video/")
               or str(f.get("file_name", "")).lower().endswith(".mp4"))]
    if not videos:
        raise Error("TeraBox · No video in this share.")
    if len(videos) != 1 or share.get("truncated"):
        raise MultipleVideos("TeraBox · Multiple files. Use Add folder in /explore tera to choose an MP4.")
    video = videos[0]
    ident = str(video.get("fs_id", ""))
    if not re.fullmatch("[0-9]{1,24}", ident):
        raise Error("TeraBox · Missing file ID.")
    size = str(video.get("size_bytes", ""))
    size = int(size) if re.fullmatch("[0-9]{1,20}", size) else 0
    if size > limit:
        raise TooLarge
    return ident, size


async def stream_status(response):
    try:
        await check(response)
    except NotFound:
        raise Error("TB-STREAM-404 · Share listed, but the Worker could not open the video. Retry with a fresh public link.") from None
    except Error as exc:
        raise Error(f"TB-STREAM-{response.status} · {exc}") from None


async def save_stream(response, folder, size, limit, progress):
    await stream_status(response)
    if response.content_type not in {"video/mp4", "application/mp4", "application/octet-stream",
                                     "binary/octet-stream", "video/quicktime", "video/x-m4v"}:
        raise Error("TeraBox · Expected an MP4 video.")
    length = response.content_length
    if length and length > limit:
        raise TooLarge
    if length and size and length != size:
        raise Error("TeraBox · Video length mismatch.")
    path = Path(folder) / "video.mp4"
    count = 0
    total = size or length or 0
    with path.open("xb") as out:
        async for chunk in response.content.iter_chunked(256 * 1024):
            count += len(chunk)
            if count > limit:
                raise TooLarge
            out.write(chunk)
            progress(count, total)
    if not count or (total and total != count):
        raise Error("TeraBox · Incomplete video.")
    with path.open("rb") as src:
        if src.read(12)[4:8] != b"ftyp":
            raise Error("TeraBox · Only MP4 video is supported.")
    return path


def variants(link):
    """Public share aliases. Keep the short ID intact and verify alternate results."""
    u = urlsplit(link)
    if u.path.startswith("/s/"):
        code = u.path.rsplit("/", 1)[1]
        if len(code) < 2 or not code.startswith("1"):
            return
    else:
        code = "1" + parse_qs(u.query)["surl"][0]
        if len(code) > 256:
            return
    if u.hostname in ("terasharefile.com","www.terasharefile.com","terasharelink.com","www.terasharelink.com"):
        yield code, "https://terabox.com/s/" + code
        yield code, "https://1024tera.com/s/" + code
    elif not u.path.startswith("/s/"):
        yield code, "https://terabox.com/s/" + code
    long_form = "https://www.terabox.com/sharing/link?surl=" + code[1:]
    if long_form != link:
        yield code, long_form


async def resolve_public(link, request):
    link = clean(link)
    try:
        try:
            return link, await request(link)
        except NotFound as first:
            note = re.search(r" \(TeraBox errno [-0-9, ]+\)$", str(first))
            for expected, alternate in variants(link):
                try:
                    data = await request(alternate)
                except NotFound:
                    continue
                share = data.get("share")
                if not isinstance(share, dict) or share.get("id") != expected:
                    raise Error("TB-ID · Worker did not confirm the same share. Try a fresh public link.")
                if share.get("password_protected"):
                    raise Error("TeraBox · Password-protected share.")
                return alternate, data
            raise Error("TB-LIST-404 · Worker found no share listing. Check access or try a fresh public link."
                        + (note.group() if note else ""))
    except Error as exc:
        if str(exc).startswith("TB-"):
            raise
        raise Error("TB-LIST · " + str(exc)) from None


async def fetch(url, folder, limit, timeout, progress):
    link = clean(url)
    origin, key = credentials()
    # Only the configured origin sees the key. Ignore all URLs in the response.
    opts = dict(headers={"Authorization": "Bearer " + key, "Accept-Encoding": "identity"},
                allow_redirects=False)
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
            timeout=aiohttp.ClientTimeout(total=timeout, sock_connect=15, sock_read=90)) as session:
        async def request(value):
            async with session.post(origin + "/api/resolve", json={"link": value}, **opts) as r:
                await check(r)
                return await payload(r)

        link, data = await resolve_public(link, request)
        ident, size = choose(data, limit)
        params = {"link": link, "fs_id": ident, "download": "1"}
        async with session.get(origin + "/stream", params=params, **opts) as r:
            return await save_stream(r, folder, size, limit, progress)


async def probe(origin, key):
    validate(origin, key)
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=20)) as s:
        async with s.get(origin + "/health", allow_redirects=False) as r:
            await check(r)
            status = await payload(r)
            cfg = status.get("config")
            if (status.get("status") != "ok" or not isinstance(cfg, dict)
                    or cfg.get("auth_required") is not True or not cfg.get("cookies_configured")):
                raise Error("Check Worker authentication and cookie settings.")
        # Empty requests test authentication without looking up any personal link.
        for auth in (False, True):
            headers = {"Authorization": "Bearer " + key} if auth else {}
            async with s.post(origin + "/api/resolve", json={}, headers=headers,
                              allow_redirects=False) as r:
                result = code(await payload(r))
                if not auth and (r.status != 401 or result != "unauthorized"):
                    raise Error("Worker did not reject anonymous access as expected.")
                if auth and (r.status != 400 or result not in ("missing_parameter","invalid_parameter")):
                    raise Error("Could not verify API_KEY. Check the Worker and key.")


async def setup(origin, key):
    await probe(origin, key)
    with tempfile.NamedTemporaryFile(mode="w", dir=CONFIG.parent, prefix=".env.tera-", delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump({"origin": origin, "key": key}, f)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, CONFIG)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup", required=True, metavar="YOUR_WORKER_ORIGIN")
    origin = parser.parse_args().setup.rstrip("/")
    if not sys.stdin.isatty():
        raise SystemExit("Use an interactive terminal on the bot server.")
    warnings.simplefilter("error", getpass.GetPassWarning)
    try:
        validate(origin, "check")
        secret = getpass.getpass("Cloudflare Worker API_KEY (hidden): ")
        asyncio.run(setup(origin, secret))
    except Error as exc:
        raise SystemExit(str(exc)) from None
    except (aiohttp.ClientError, OSError, ValueError, getpass.GetPassWarning):
        raise SystemExit("Setup failed. Check the terminal, Worker and network.") from None
    print("Worker authentication OK. Now test /dl with one public TeraBox MP4.")
