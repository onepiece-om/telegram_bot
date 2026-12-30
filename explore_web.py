"""Loopback-only Telegram Mini App. Never send provider URLs or keys to the client."""

import hmac
import json
from pathlib import Path
import re
import secrets
import time
from urllib.parse import parse_qsl

from aiohttp import web
from explore_feed import FILTERS, tb, empty_text

HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def signed(raw, bot_token, owner):
    try:
        pairs = parse_qsl(
            raw, keep_blank_values=True, strict_parsing=True, max_num_fields=32
        )
        fields = dict(pairs)
        if len(pairs) != len(fields) or not owner:
            return False
        received = fields.pop("hash")
        data = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
        key = hmac.digest(b"WebAppData", bot_token.encode(), "sha256")
        expected = hmac.digest(key, data.encode(), "sha256").hex()
        return (
            hmac.compare_digest(received, expected)
            and -30 <= time.time() - int(fields["auth_date"]) <= 3600
            and json.loads(fields["user"])["id"] == owner
        )
    except (KeyError, ValueError, TypeError, RecursionError):
        return False


def build(feed):
    site = web.Application(client_max_size=4096)
    tickets = {}
    html = Path(__file__).with_name("explore.html").read_text(encoding="utf8")

    async def index(req):
        return web.Response(
            text=html,
            content_type="text/html",
            headers={
                **HEADERS,
                "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'self' https://web.telegram.org https://*.telegram.org",
            },
        )

    async def api(req):
        if not signed(
            req.headers.get("X-Telegram-Init-Data", ""), feed.bot.token, feed.owner
        ):
            raise web.HTTPForbidden()
        if req.content_type != "application/json":
            raise web.HTTPBadRequest()
        try:
            body = await req.json()
            action = body["action"]
            vid = body.get("id", "")
            if not isinstance(vid, str) or len(vid) > 24:
                raise ValueError
            if action == "feed":
                mode = body.get("mode", "all")
                if mode not in FILTERS:
                    raise ValueError
                reply = {"items": feed.items(mode, str(body.get("query", "")))}
                if not reply["items"]:
                    reply["empty"] = empty_text(feed, mode)
            elif action in ("liked", "saved", "play"):
                feed.mark(vid, action)
                reply = {"ok": True}
            elif action == "send":
                reply = {"message": feed.send(vid)}
            elif action == "watch":
                if feed.find(vid)[0] == "channel":
                    raise tb.Error("Use Send to Telegram for channel posts.")
                now = time.monotonic()
                for key in list(tickets):
                    if tickets[key][0] <= now:
                        del tickets[key]
                if len(tickets) >= 100:
                    del tickets[next(iter(tickets))]
                key = secrets.token_urlsafe(30)
                tickets[key] = (now + 300, vid)
                reply = {"src": "/video/" + key}
            else:
                raise ValueError
        except tb.Error as e:
            reply = {"message": str(e)}
        except (ValueError, TypeError, KeyError, RecursionError):
            raise web.HTTPBadRequest() from None
        return web.json_response(reply, headers=HEADERS)

    async def video(req):
        expires, vid = tickets.get(req.match_info["ticket"], (0, ""))
        if expires <= time.monotonic():
            raise web.HTTPForbidden()
        byte_range = req.headers.get("Range")
        if byte_range and not re.fullmatch(
            r"bytes=(?:\d{1,18}-\d{0,18}|-\d{1,18})", byte_range
        ):
            raise web.HTTPRequestRangeNotSatisfiable()
        if feed.streams.locked():
            raise web.HTTPTooManyRequests()
        res = None
        try:
            async with feed.streams, feed.stream(vid, byte_range) as (r, _):
                if r.status not in (200, 206) or r.content_type not in (
                    "video/mp4",
                    "application/mp4",
                    "application/octet-stream",
                    "binary/octet-stream",
                ):
                    raise web.HTTPBadGateway()
                headers = {
                    **HEADERS,
                    "Content-Type": "video/mp4",
                    "Cross-Origin-Resource-Policy": "same-origin",
                }
                if r.status == 206:
                    if not re.fullmatch(
                        r"bytes \d+-\d+/(?:\d+|\*)", r.headers.get("Content-Range", "")
                    ):
                        raise web.HTTPBadGateway()
                    headers["Content-Range"] = r.headers["Content-Range"]
                if r.status == 206 or r.headers.get("Accept-Ranges") == "bytes":
                    headers["Accept-Ranges"] = "bytes"
                if r.content_length is not None:
                    headers["Content-Length"] = str(r.content_length)
                res = web.StreamResponse(status=r.status, headers=headers)
                await res.prepare(req)
                if req.method != "HEAD":
                    async for chunk in r.content.iter_chunked(131072):
                        await res.write(chunk)
                return res
        except web.HTTPException:
            raise
        except Exception:
            if res is not None and res.prepared:
                res.force_close()
                return res
            raise web.HTTPBadGateway() from None

    site.router.add_get("/", index)
    site.router.add_post("/api", api)
    site.router.add_get("/video/{ticket}", video)
    return site


async def serve(feed):
    runner = web.AppRunner(build(feed), access_log=None, shutdown_timeout=3)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 8791).start()
    except Exception:
        await runner.cleanup()
        raise
    return runner
