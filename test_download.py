import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import download


class DownloadTest(unittest.IsolatedAsyncioTestCase):
    def database(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        return db

    async def test_file_deleted_only_when_due(self):
        db = self.database()
        bot = SimpleNamespace(delete_message=AsyncMock())
        download.expire_later(db, -100, 7)
        await download.expire(bot, db)
        bot.delete_message.assert_not_called()
        with db:
            db.execute("UPDATE dl_expire SET due=0")
        await download.expire(bot, db)
        bot.delete_message.assert_awaited_once_with(chat_id=-100, message_id=7)
        self.assertEqual(db.execute("SELECT count(*) FROM dl_expire").fetchone()[0], 0)

    async def test_private_addresses_blocked(self):
        for url in (
            "http://127.0.0.1/", "http://169.254.169.254/opc/v2/", "http://10.0.0.1/a",
            "http://[::1]/", "file:///etc/passwd", "ftp://example.com/a",
        ):
            self.assertFalse(await download.public(url), url)
        self.assertTrue(await download.public("https://93.184.216.34/a"))

    async def test_only_owner_topic(self):
        ctx = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        with patch.object(download.reels, "allowed", return_value=False):
            group = SimpleNamespace(effective_chat=SimpleNamespace(type="supergroup"))
            await download.start(group, ctx)
        ctx.bot.send_message.assert_not_called()

    async def test_link_found_in_pasted_text(self):
        async def public(url):
            return True

        for text in (
            "/dl https://example.com/a?b=1==\n\nLogin page",
            "/dl look at this: https://example.com/a?b=1==.",
            "/dl\nhttps://example.com/a?b=1== https://example.com/second",
        ):
            made = []
            ctx = SimpleNamespace(
                bot=SimpleNamespace(send_message=AsyncMock()),
                application=SimpleNamespace(create_task=made.append),
            )
            ctx.bot_data = {"db": self.database()}
            update = SimpleNamespace(
                effective_message=SimpleNamespace(text=text, message_thread_id=1),
                effective_chat=SimpleNamespace(id=-100, type="supergroup"),
            )
            with patch.object(download.reels, "allowed", return_value=True), \
                 patch.object(download, "public", public), \
                 patch.object(download, "job", lambda *a: a[3]):
                await download.start(update, ctx)
            self.assertEqual(made, ["https://example.com/a?b=1=="], text)

    async def test_pasted_link_only_in_download_topic(self):
        db = self.database()
        download.remember(db, -100, 5)
        ctx = SimpleNamespace(bot_data={"db": db})

        def update(text, topic):
            return SimpleNamespace(
                effective_message=SimpleNamespace(text=text, message_thread_id=topic),
                effective_chat=SimpleNamespace(id=-100),
            )

        with patch.object(download.reels, "allowed", return_value=True), \
             patch.object(download, "start", AsyncMock()) as start:
            await download.pasted(update("https://example.com/a", 6), ctx)
            await download.pasted(update("https://example.com/a", None), ctx)
            await download.pasted(update("hello", 5), ctx)
            start.assert_not_called()
            with self.assertRaises(download.ApplicationHandlerStop):
                await download.pasted(update("look https://example.com/a", 5), ctx)
            start.assert_awaited_once()

    async def test_others_limited_owner_not(self):
        async def public(url):
            return True

        made = []
        send = AsyncMock()
        ctx = SimpleNamespace(
            bot=SimpleNamespace(send_message=send),
            application=SimpleNamespace(create_task=made.append),
            bot_data={"db": self.database(), "support_owner": 1},
        )

        def update(user, url):
            return SimpleNamespace(
                effective_message=SimpleNamespace(text="/dl " + url, message_thread_id=None),
                effective_chat=SimpleNamespace(id=user, type="private"),
                effective_user=SimpleNamespace(id=user),
            )

        video = "https://youtu.be/abc"
        with patch.object(download, "public", public), \
             patch.object(download, "job", lambda *a: (a[1], a[4])):
            for user, url in ((2, video), (2, video), (3, "https://example.com/a.zip"),
                              (1, "https://example.com/a.zip"), (1, video)):
                await download.start(update(user, url), ctx)
        self.assertEqual(made, [(2, False), (1, True), (1, True)])
        self.assertIn("10 min", send.await_args_list[0].kwargs["text"])

    def test_only_listed_sites(self):
        self.assertTrue(download.allowed_site("https://www.instagram.com/reel/x/"))
        for url in ("http://youtube.com/a", "https://l.facebook.com/l.php?u=x",
                    "https://youtube.com.evil.com/a", "https://youtube.com:8081/a",
                    "https://evil.com\\@youtube.com/a"):
            self.assertFalse(download.allowed_site(url), url)

    async def test_redirect_to_private_address_blocked(self):
        class Reply:
            status = 302
            headers = {"Location": "http://127.0.0.1/secret"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        session = SimpleNamespace(get=lambda *a, **k: Reply())
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            await download.direct(session, "https://93.184.216.34/a", d)

    async def test_share_link_resolved_only_to_listed_sites(self):
        def session(location):
            class Reply:
                status = 302
                headers = {"Location": location}

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *a):
                    return False

            return SimpleNamespace(get=lambda *a, **k: Reply())

        reel = "https://www.facebook.com/reel/1"
        self.assertEqual(await download.resolve(session(reel), "https://fb.watch/x/"), reel)
        wall = "/login/?next=https%3A%2F%2Fwww.facebook.com%2Freel%2F1"
        self.assertEqual(await download.resolve(
            session(wall), "https://www.facebook.com/share/r/x/"), reel)
        with self.assertRaises(download.Failed):
            await download.resolve(session("http://127.0.0.1/"), "https://fb.watch/x/")

    async def test_stream_playlist_left_to_ytdlp(self):
        class Reply:
            status = 200
            content_type = "application/vnd.apple.mpegurl"

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        session = SimpleNamespace(get=lambda *a, **k: Reply())
        with tempfile.TemporaryDirectory() as d:
            url = "https://93.184.216.34/a.m3u8"
            self.assertIsNone(await download.direct(session, url, d))

    def test_cookies_and_generic_only_for_owner(self):
        owner = download.command("https://youtu.be/a", "d", True, "c.txt")
        other = download.command("https://youtu.be/a", "d", False)
        self.assertIn("--cookies", owner)
        self.assertNotIn("--cookies", other)
        self.assertIn("default,-generic", other)

    def test_error_reason_shown(self):
        self.assertIn("bot", download.reason("ERROR: Sign in to confirm you\u2019re not a bot"))
        self.assertEqual(download.reason("ERROR: odd"), "Could not download this link.")

    async def test_mp4_sent_as_video_other_files_as_document(self):
        bot = SimpleNamespace(send_video=AsyncMock(), send_document=AsyncMock())
        ctx = SimpleNamespace(bot=bot)
        shape = {"width": 640, "height": 360, "duration": 2}
        with tempfile.TemporaryDirectory() as d, \
             patch.object(download, "details", AsyncMock(return_value=shape)):
            for name in ("a.mp4", "a.zip"):
                path = download.Path(d) / name
                path.write_bytes(b"x")
                await download.upload(ctx, 1, {}, path)
        self.assertEqual(bot.send_video.await_args.kwargs["width"], 640)
        self.assertEqual(bot.send_video.await_count, 1)
        self.assertEqual(bot.send_document.await_count, 1)

    async def test_owner_private_links_after_dl(self):
        db = self.database()
        bot = SimpleNamespace(send_message=AsyncMock())
        app = SimpleNamespace(create_task=lambda c: c.close())
        ctx = SimpleNamespace(bot=bot, application=app,
                              bot_data={"db": db, "support_owner": 7})

        def update(text, user=7):
            return SimpleNamespace(
                effective_chat=SimpleNamespace(id=user, type="private"),
                effective_user=SimpleNamespace(id=user),
                effective_message=SimpleNamespace(text=text, message_thread_id=None))

        link = "https://93.184.216.34/a.mp4"
        self.assertFalse(await download.pasted_private(update(link), ctx))
        await download.start(update("/dl"), ctx)
        self.assertTrue(await download.pasted_private(update(link), ctx))
        self.assertFalse(await download.pasted_private(update("hello"), ctx))
        await download.start(update("/dl", 8), ctx)
        self.assertFalse(await download.pasted_private(update(link, 8), ctx))
        await download.start(update("/dl off"), ctx)
        self.assertFalse(await download.pasted_private(update(link), ctx))
