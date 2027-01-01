"""Extra integration checks for /disk. No external account, file, or network."""
import unittest
import unittest.mock

import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
import test_bot as bot
import test_command_menu as menus
import test_disk_import as disk
import download as dl
import disk_import as di
import disk_request


class Guided(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = menus.Menus.asyncSetUp
    asyncTearDown = menus.Menus.asyncTearDown
    dispatch = menus.Menus.dispatch
    tap = menus.Menus.tap
    ask = menus.Menus.ask
    keys = menus.Menus.keys

    async def test_no_other_recipient(self):
        before = len(self.net.calls)
        with patch.object(disk_request, "options", side_effect=AssertionError):
            _, p = await self.dispatch("/disk " + disk.URL)
        self.assertIn("1 hour", p["text"])
        self.assertFalse(p.get("protect_content"))
        self.assertIn(disk.URL, str(p["reply_markup"]))
        self.assertNotIn("t.me", str(p))
        self.assertEqual(
            [a["chat_id"] for n, a in self.net.calls[before:] if n.startswith("send")], [15]
        )
        mid = self.db.execute("SELECT prompt FROM dw_owner").fetchone()[0]
        reply = {
            **bot.BASE,
            "message_id": mid,
            "text": p["text"],
            "chat": bot.CHAT,
            "from": bot.SELF,
        }
        _, ack = await self.dispatch(video=bot.VIDEO, reply_to_message=reply)
        self.assertIn("Linked", ack["text"])
        name, p = await self.dispatch("/dl " + disk.URL)
        self.assertEqual(name, "sendVideo")
        self.assertNotIn("caption", p)
        self.assertNotIn(disk.URL, str(list(self.db.iterdump())))
        self.assertIn("Unlinked", (await self.dispatch("/dl forget " + disk.URL))[1]["text"])
        self.direct.assert_awaited_once()

    async def test_owner_and_verified_topic(self):
        for uid, topic in [(16, None), (16, 7)]:
            await self.dispatch("/disk " + disk.URL, topic, uid)
        self.net.count = 3
        await self.dispatch("/disk " + disk.URL, 7)
        self.direct.assert_not_called()
        self.net.count = 2
        _, p = await self.dispatch("/disk@search_test_bot", 7)
        self.assertIn("pick:ask:disk", self.keys(p))
        reply = await self.ask("disk", 7)
        _, p = await self.dispatch(disk.URL, 7, reply_to_message=reply)
        self.assertEqual(p["message_thread_id"], 7)
        self.assertIn(di.PROMPT, p["text"])
        self.direct.assert_awaited_once()

    async def test_no_auto_when_explicitly_off(self):
        await self.dispatch("/dl off")
        await self.dispatch("/dl " + disk.URL)
        self.assertFalse(dl.is_download_topic(self.db, 15, 0))
        await self.tap("pick:auto:on")
        self.assertTrue(dl.is_download_topic(self.db, 15, 0))
        await self.tap("pick:auto:off")
        await self.dispatch("/dl " + disk.URL)
        self.assertFalse(dl.is_download_topic(self.db, 15, 0))

    async def test_diagnostics(self):
        for error, code in [
            (dl.TooBig(), "DW-SIZE"),
            (dl.Failed("HTTP 403"), "DW-403"),
            (TimeoutError(), "DW-TIMEOUT"),
            (ValueError(), "DW-URL"),
        ]:
            self.direct.side_effect = error
            _, p = await self.dispatch("/disk " + disk.URL)
            self.assertIn(code, p["text"])
            _, p = await self.dispatch("/errors")
            self.assertIn(code, p["text"])
            self.assertNotIn(disk.URL, p["text"])
        self.media.assert_not_called()

    async def test_noncanonical_and_other_users(self):
        for link in [disk.URL + "?token=a", "https://example.com/app/abc", disk.URL + "/extra"]:
            _, p = await self.dispatch("/disk " + link)
            self.assertIn("24-character", p["text"])
        self.direct.assert_not_called()
        self.assertNotIn("DiskWala", str((await self.dispatch("/dl", uid=16))[1]))
        self.assertIn("Unavailable", str(await self.tap("pick:ask:disk", uid=16)))

    async def test_bounded_same_site_redirects(self):
        import tempfile
        from pathlib import Path

        class R:
            content_disposition = None
            content_type = "video/mp4"
            content_length = 4

            def __init__(self, target=None):
                self.status = 302 if target else 200
                self.headers = {"Location": target}
                self.content = self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def iter_chunked(self, n):
                yield b"demo"

        for link in ["/clip.mp4", "https://example.com/other.mp4", "http://www.diskwala.com/v.mp4"]:
            seen = []

            def get(url, **kw):
                seen.append(url)
                return R(link) if len(seen) == 1 else R()

            with tempfile.TemporaryDirectory() as d, patch.object(dl, "public", return_value=True):
                out = await DIRECT(
                    NS(get=get), "https://www.diskwala.com/start", d, video_only=True
                )
                if link.startswith("/"):
                    self.assertEqual(out.read_bytes(), b"demo")
                    self.assertEqual(len(seen), 2)
                else:
                    self.assertIsNone(out)
                    self.assertEqual(len(seen), 1)


DIRECT = dl.direct


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
