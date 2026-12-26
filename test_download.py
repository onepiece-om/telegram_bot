import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import download


class DownloadTest(unittest.IsolatedAsyncioTestCase):
    async def test_file_deleted_only_when_due(self):
        db = sqlite3.connect(":memory:")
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
            await download.start(SimpleNamespace(), ctx)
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
            ctx.bot_data = {"db": sqlite3.connect(":memory:")}
            update = SimpleNamespace(
                effective_message=SimpleNamespace(text=text, message_thread_id=1),
                effective_chat=SimpleNamespace(id=-100),
            )
            with patch.object(download.reels, "allowed", return_value=True), \
                 patch.object(download, "public", public), \
                 patch.object(download, "job", lambda c, chat, topic, url: url):
                await download.start(update, ctx)
            self.assertEqual(made, ["https://example.com/a?b=1=="], text)

    async def test_pasted_link_only_in_download_topic(self):
        db = sqlite3.connect(":memory:")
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
