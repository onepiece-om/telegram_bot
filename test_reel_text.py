"""Exercise Telegram routing and media output without contacting any service."""

import unittest
import unittest.mock
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock
import test_bot as f
import test_disk_import as fixtures
import download as dl
import reel_text as rt
import summary

LINK = "https://www.instagram.com/reel/demo/"


class ReelText(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.DiskTest.asyncSetUp
    asyncTearDown = fixtures.DiskTest.asyncTearDown
    dispatch = fixtures.DiskTest.dispatch

    def sent(self):
        return [(n, p) for n, p in self.net.calls if n.startswith("send")]

    async def video(self, caption="Demo 🌸", topic=7, pasted=False):
        async def media(url, folder, owner, note):
            note["caption"] = caption
            path = Path(folder) / "clip.mp4"
            path.write_bytes(b"stub")
            return path

        self.media.side_effect = media
        self.net.calls.clear()
        with patch.object(dl, "public", return_value=True), patch.object(
            dl, "details", return_value={"width": 120, "height": 90}
        ):
            await self.dispatch(("" if pasted else "/dl ") + LINK, topic)
        self.assertEqual([n for n, _ in self.sent()], ["sendVideo"])
        p = self.sent()[0][1]
        self.assertNotIn("caption", p)
        self.assertNotIn("reply_markup", p)
        self.assertTrue(p["supports_streaming"])
        self.assertEqual(p.get("message_thread_id"), topic)

    async def test_only_video_and_on_demand(self):
        await self.video()
        for cmd in (
            "summary",
            "LYRICS",
            "/summary",
            "/lyrics@search_test_bot",
            "caption",
        ):
            name, p = await self.dispatch(cmd, 7)
            self.assertEqual(
                (name, p.get("text"), p.get("message_thread_id")),
                ("sendMessage", "Demo 🌸", 7),
            )
        self.assertEqual(self.media.await_count, 1)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM dl_expire").fetchone()[0], 1
        )
        self.assertNotIn("Demo 🌸", "".join(self.db.iterdump()))

    async def test_reply_selects_exact_reel(self):
        await self.video()
        rt.save(
            self.app.bot_data,
            fixtures.GROUP["id"],
            {"message_thread_id": 7},
            32,
            "Newer",
            600,
        )
        reply = {**f.BASE, "from": f.SELF, "chat": fixtures.GROUP, "video": f.VIDEO}
        self.assertEqual(
            (await self.dispatch("lyrics", 7, reply_to_message=reply))[1]["text"],
            "Demo 🌸",
        )
        self.assertEqual((await self.dispatch("summary", 7))[1]["text"], "Newer")
        reply["message_id"] = 99
        self.assertIn(
            "nahi mila",
            (await self.dispatch("lyrics", 7, reply_to_message=reply))[1]["text"],
        )

    async def test_private_paste_and_empty(self):
        await self.video(topic=None)
        self.assertEqual((await self.dispatch("summary"))[1]["text"], "Demo 🌸")
        # Direct paste-download is what /ask off selects.
        import linkmenu
        linkmenu.enabled(self.ctx.bot_data["db"])
        with self.ctx.bot_data["db"] as db:
            db.execute("INSERT OR REPLACE INTO link_menu VALUES(15,1)")
        await self.video("", None, True)
        self.assertIn("nahi diya", (await self.dispatch("/lyrics"))[1]["text"])

    async def test_pasted_in_topic(self):
        await self.video()
        await self.video("Fresh", pasted=True)
        self.assertEqual((await self.dispatch("lyrics", 7))[1]["text"], "Fresh")

    async def test_isolation(self):
        await self.video()
        for topic, uid in [(8, 15), (7, 16), (None, 15), (None, 16)]:
            await self.dispatch("summary", topic, uid)
        self.net.count = 3
        await self.dispatch("lyrics", 7)
        self.assertNotIn("Demo 🌸", str(self.sent()))

    async def test_expiry(self):
        rt.save(self.ctx.bot_data, 15, {}, 73, "Old caption", -1)
        self.assertIn("nahi mila", (await self.dispatch("lyrics"))[1]["text"])
        self.assertFalse(self.ctx.bot_data[rt.KEY])

    async def test_long_caption(self):
        text = "🌸" * 2100 + " <b> #tag"
        await self.video(text)
        await self.dispatch("lyrics", 7)
        self.assertEqual(
            "".join(p["text"] for n, p in self.sent() if n == "sendMessage"), text
        )

    async def test_summary_still_accepts_link(self):
        with patch.object(summary, "start", new_callable=AsyncMock) as call:
            await self.dispatch(
                "/summary",
                7,
                reply_to_message={
                    **f.BASE,
                    "from": f.USER,
                    "chat": fixtures.GROUP,
                    "text": LINK,
                },
            )
            call.assert_awaited_once()

    def test_description_only(self):
        args = dl.command(LINK, "tmp", True, info="info.txt")
        self.assertEqual(
            args[args.index("--print-to-file") + 1], "after_move:%(description|)s"
        )
        self.assertFalse(rt.instagram("https://instagram.com.evil.example/x"))


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
