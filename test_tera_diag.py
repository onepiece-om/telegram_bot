"""Offline tests against a fake local Worker. They do not contact TeraBox."""
import contextlib
import io
import unittest

import aiohttp
from aiohttp import web

import tera_diag
import terabox

LINK = "https://terasharefile.com/s/1AbC"


class Diag(unittest.IsolatedAsyncioTestCase):
    async def serve(self, resolve, stream=None):
        app = web.Application()
        app.router.add_get("/health", lambda r: web.json_response({"version": "2.0.4"}))
        app.router.add_post("/api/resolve", resolve)
        if stream:
            app.router.add_get("/stream", stream)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        return f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"

    async def run_diag(self, origin):
        out = io.StringIO()
        async with aiohttp.ClientSession() as session:
            with contextlib.redirect_stdout(out):
                ok = await tera_diag.diagnose(LINK, origin, "SECRETKEY", session)
        self.assertNotIn("SECRETKEY", out.getvalue())
        self.assertNotIn(LINK, out.getvalue())
        return ok, out.getvalue()

    async def test_success(self):
        async def resolve(_):
            return web.json_response({"status": "success", "share": {"strategy": "signed"},
                                      "files": [{"file_name": "a.mp4", "fs_id": "1"}]})

        async def stream(_):
            return web.Response(status=206, body=b"\0\0\0\x20ftypisom" + bytes(20))

        ok, out = await self.run_diag(await self.serve(resolve, stream))
        self.assertTrue(ok)
        self.assertIn("MP4 header OK", out)

    async def test_not_found_shows_errno(self):
        async def resolve(_):
            return web.json_response(
                {"error": {"code": "not_found", "errnos": [105, "<x>"]}}, status=404)

        ok, out = await self.run_diag(await self.serve(resolve))
        self.assertFalse(ok)
        self.assertIn("errno 105", out)
        self.assertNotIn("<x>", out)

    async def test_errno_survives_alternate_link_retries(self):
        async def request(_):
            raise terabox.NotFound("TeraBox · x (TeraBox errno 105)")

        with self.assertRaisesRegex(terabox.Error, r"TB-LIST-404.*errno 105"):
            await terabox.resolve_public(LINK, request)


if __name__ == "__main__":
    unittest.main()
