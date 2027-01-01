"""Use real update parsing and dispatch, with a local Telegram transport."""
import unittest
import unittest.mock

import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from telegram import Update
import bot_final
import test_bot as fixtures
import disk_import as di
import download as dl

URL = "https://www.diskwala.com/app/" + "a" * 24
GROUP = {**fixtures.INBOX, "type": "supergroup", "is_forum": True}


class DiskTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        env = patch.dict(
            os.environ, {"DB_PATH": ":memory:", "PORT": "", "SUPPORT_USER_ID": "15"}
        )
        env.start()
        self.addCleanup(env.stop)
        self.net = fixtures.Network()
        self.app = bot_final.build("22:OFFLINE", self.net)
        await self.app.initialize()
        await bot_final.start(self.app)
        self.db = self.app.bot_data["db"]
        self.db.execute(
            "INSERT INTO support_inbox(bot,owner,chat) VALUES(22,15,?)", (GROUP["id"],)
        )
        self.db.commit()
        self.ctx = NS(bot=self.app.bot, bot_data=self.app.bot_data)
        self.errors = []

        async def capture(update, ctx):
            self.errors.append(ctx.error)

        self.app.add_error_handler(capture)
        self.bg = []
        for target, attr, value in [(dl, "direct", None), (dl, "media", None)]:
            mock = patch.object(target, attr, return_value=value)
            setattr(self, attr, mock.start())
            self.addCleanup(mock.stop)
        stub = patch.object(type(self.app), "create_task", side_effect=self.bg.append)
        stub.start()
        self.addCleanup(stub.stop)

    async def asyncTearDown(self):
        await bot_final.stop(self.app)
        await self.app.shutdown()
        if self.errors:
            raise self.errors[0]

    async def dispatch(self, text="", topic=None, uid=15, **kw):
        data = {
            **fixtures.BASE,
            "chat": GROUP if topic else {**fixtures.CHAT, "id": uid},
            "from": {**fixtures.USER, "id": uid},
            **kw,
        }
        if topic:
            data.update(is_topic_message=True, message_thread_id=topic)
        if text:
            data["text"] = text
            if text.startswith("/"):
                data["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        update = Update.de_json({"update_id": 15, "message": data}, self.app.bot)
        await self.app.process_update(update)
        while self.bg:
            await self.bg.pop(0)
        # The final API call may remove a temporary status after the result.
        return next((c for c in reversed(self.net.calls) if c[0] != "deleteMessage"), (None, {}))

    async def prompt(self, topic=None):
        before = len(self.net.calls)
        await self.dispatch("/dl " + URL, topic)
        self.assertFalse(any(n.startswith("send") for n, _ in self.net.calls[before:]))
        # Simulate an existing prompt from before the video-only upgrade.
        await di.prompt(self.ctx, GROUP["id"] if topic else 15, {"message_thread_id":topic}, URL)
        _, args = self.net.calls[-1]
        self.assertTrue(args["text"].startswith(di.PROMPT), args)
        self.assertEqual(args["reply_markup"]["inline_keyboard"][0][0]["url"], URL)
        ref = self.db.execute(
            "SELECT prompt FROM dw_owner WHERE topic=?", (topic or 0,)
        ).fetchone()[0]
        return {
            **fixtures.BASE,
            "from": fixtures.SELF,
            "message_id": ref,
            "chat": GROUP if topic else fixtures.CHAT,
            "text": args["text"],
        }

    async def test_app_reply_and_same_url(self):
        prompt = await self.prompt()
        _, ack = await self.dispatch(reply_to_message=prompt, video=fixtures.VIDEO)
        self.assertIn("Linked", ack["text"])
        method, p = await self.dispatch(URL)
        self.assertEqual((method, p["video"], p["chat_id"]), ("sendVideo", "video", 15))
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM dl_expire").fetchone()[0], 1
        )
        self.direct.assert_awaited_once()
        self.media.assert_not_called()
        self.assertNotIn("a" * 24, "".join(self.db.iterdump()))
        _, forgot = await self.dispatch("/dl forget " + URL)
        self.assertIn("Unlinked", forgot["text"])
        self.assertFalse(self.db.execute("SELECT * FROM dw_owner").fetchall())

    async def test_group_and_topic_isolation(self):
        q = await self.prompt(7)
        for user, topic in [(16, 7), (15, 8)]:
            await self.dispatch(
                topic=topic, uid=user, reply_to_message=q, video=fixtures.VIDEO
            )
            self.assertIsNone(self.db.execute("SELECT fid FROM dw_owner").fetchone()[0])
        await self.dispatch(topic=7, reply_to_message=q, video=fixtures.VIDEO)
        method, p = await self.dispatch("/dl " + URL, 7)
        self.assertEqual(
            (method, p["message_thread_id"], p["chat_id"]),
            ("sendVideo", 7, GROUP["id"]),
        )
        self.net.count = 3
        before = len(self.net.calls)
        await self.dispatch("/dl " + URL, 7)
        self.assertFalse(any(n.startswith("send") for n, _ in self.net.calls[before:]))
        await self.prompt()
        self.assertEqual(sum(name == "sendVideo" for name, _ in self.net.calls), 1)

    async def test_only_owner(self):
        _, status = await self.dispatch("/dl " + URL, uid=99)
        self.assertIn("YouTube", status["text"])
        self.direct.assert_not_called()

    async def test_expiry_and_nonvideo(self):
        q = await self.prompt()
        _, msg = await self.dispatch(
            reply_to_message=q,
            document={
                "file_id": "z",
                "file_unique_id": "z",
                "mime_type": "application/zip",
            },
        )
        self.assertIn("single", msg["text"])
        await self.dispatch(
            reply_to_message=q, video=fixtures.VIDEO, has_protected_content=True
        )
        self.assertIsNone(self.db.execute("SELECT fid FROM dw_owner").fetchone()[0])
        self.db.execute("UPDATE dw_owner SET until=1")
        _, msg = await self.dispatch(reply_to_message=q, video=fixtures.VIDEO)
        self.assertIn("expired", msg["text"])
        self.assertFalse(self.db.execute("SELECT * FROM dw_owner").fetchall())

    async def test_attachment_type_and_expiry(self):
        q = await self.prompt()
        await self.dispatch(
            reply_to_message=q,
            document={"file_id": "z", "file_unique_id": "z", "mime_type": "video/mp4"},
        )
        kind, fid = self.db.execute("SELECT kind,fid FROM dw_owner").fetchone()
        self.assertEqual((kind, fid), ("document", "z"))
        await self.dispatch(reply_to_message=q, video=fixtures.VIDEO)
        self.assertEqual(self.db.execute("SELECT fid FROM dw_owner").fetchone()[0], "z")
        self.db.execute("UPDATE dw_owner SET until=1")
        await self.prompt()
        self.direct.assert_awaited()
        self.assertEqual(self.direct.await_count, 2)

    def test_scope(self):
        self.assertEqual(di.digest(URL), di.digest(URL.replace("www.", "") + "/"))
        for invalid in (
            URL + "?token=whatever",
            URL.replace("com/", "com.evil/"),
            URL.replace("https:", "http:"),
            URL + "/more",
        ):
            self.assertIsNone(di.digest(invalid))


class Resolver(unittest.IsolatedAsyncioTestCase):
    async def test_first_use_download_and_app_only(self):
        from unittest.mock import AsyncMock
        from sqlite3 import connect

        class Reply:
            content_disposition = None
            content_length = None
            status = 200

            def __init__(self, kind, body):
                self.content_type, self.body, self.content = kind, body, self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def iter_chunked(self, n):
                yield self.body

        db = connect(":memory:")
        self.addCleanup(db.close)
        pages = {
            URL: Reply("text/html", b'<a download href="/clip.mp4">Download</a>'),
            "https://www.diskwala.com/clip.mp4": Reply("video/mp4", b"sample"),
        }
        bot = AsyncMock()
        bot.id = 22
        bot.send_message.return_value.message_id = 1
        ctx = NS(
            bot=bot,
            bot_data={
                "db": db,
                "session": NS(get=lambda link, **kw: pages[link]),
                "support_owner": 15,
            },
        )

        async def send(ctx, chat, topic, path, caption, *, video_only):
            self.assertIsNone(caption)
            self.assertTrue(video_only)
            self.assertEqual(path.read_bytes(), b"sample")
            return NS(message_id=25)

        with patch.object(dl, "public", return_value=True), patch.object(
            dl, "upload", side_effect=send
        ) as upload, patch.object(dl, "media") as generic:
            await dl.job(ctx, 15, {}, URL, True)
            pages[URL] = Reply(
                "text/html",
                b'<button>View in App</button><iframe src="https://youtube.com/embed/tutorial"></iframe>',
            )
            await dl.job(ctx, 15, {}, URL, True)
            upload.assert_awaited_once()
            generic.assert_not_called()
            bot.send_message.assert_not_called()


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
