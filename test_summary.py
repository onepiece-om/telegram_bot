import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp import web

import summary


class SummaryTest(unittest.IsolatedAsyncioTestCase):
    async def test_upload_wait_answer_delete(self):
        seen = []

        async def handle(request):
            seen.append((request.method, request.path))
            await request.read()
            if request.path == "/upload/v1beta/files":
                return web.json_response({}, headers={"X-Goog-Upload-URL": base + "/put"})
            if request.path == "/put":
                return web.json_response({"file": {
                    "name": "files/x", "state": "ACTIVE", "uri": "u"}})
            if request.path.endswith(summary.MODEL + ":generateContent"):
                return web.json_response({}, status=503)  # Busy: use the backup.
            if request.path.endswith(":generateContent"):
                return web.json_response({"candidates": [{"content": {"parts": [
                    {"text": "Steps"}]}}]})
            return web.json_response({})

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", handle)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        base = f"http://127.0.0.1:{runner.addresses[0][1]}"
        old = summary.API, summary.KEY
        summary.API, summary.KEY = base, "test"
        try:
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / "a.mp4"
                path.write_bytes(b"x")
                async with aiohttp.ClientSession() as session:
                    self.assertEqual(await summary.ask(session, path), "Steps")
        finally:
            summary.API, summary.KEY = old
            await runner.cleanup()
        self.assertEqual(seen[-1], ("DELETE", "/v1beta/files/x"))
