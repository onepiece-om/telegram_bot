"""Local fixtures only. No user pages, login data or Telegram requests."""

import unittest
import unittest.mock
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from pathlib import Path

import download as d


class OwnerPlayer(unittest.IsolatedAsyncioTestCase):
    def test_exact_origin(self):
        root = "https://media.example/watch"
        for link in (
            "//other.example/embed",
            "http://media.example/embed",
            "https://media.example:444/embed",
            "//user@media.example/embed",
            "javascript:play()",
            "https://localhost/embed",
            "/watch#part",
            r"\evil",
        ):
            self.assertIsNone(d.same_site(root, link), link)
        self.assertEqual(d.same_site(root, "/embed/1"), "https://media.example/embed/1")

    def test_no_scripts_or_ambiguous_players(self):
        root = "https://media.example/watch"
        for frame in (
            '<iframe src="https://other.example/embed"></iframe>',
            '<iframe src="/embed"></iframe>' * 2,
            '<input type="password"><iframe src="/player"></iframe>',
            '<script>play("/movie.mp4")</script>',
        ):
            self.assertIsNone(d.embedded_url(root, frame, False))
        self.assertIsNone(
            d.embedded_url(
                root, '<video src="https://other.example/x.mp4"></video>', True
            )
        )
        self.assertEqual(
            d.embedded_url(root, '<video><source src="/a.mp4?token=77"></video>', True),
            "https://media.example/a.mp4?token=77",
        )

    def test_error_mapping(self):
        for error, label in [
            ("HTTP Error 403: Forbidden", "403"),
            ("HTTP Error 404", "404"),
            ("No module named yt_dlp", "yt-dlp"),
            ("confirm your age", "age"),
            ("DRM", "DRM"),
            ("timed out", "timed out"),
            ("Unsupported URL", "player"),
            ("other", "DL-EXTRACT"),
        ]:
            answer = d.owner_reason(
                "ERROR: " + error + " https://secret.example/abc?token=123"
            )
            self.assertIn(label, answer)
            self.assertNotIn("secret", answer)
            self.assertNotIn("123", answer)

    async def test_no_link_in_log(self):
        proc = SimpleNamespace(
            returncode=1,
            communicate=AsyncMock(
                return_value=(
                    b"",
                    b"ERROR: HTTP Error 403 https://hidden.example/token",
                )
            ),
        )
        with tempfile.TemporaryDirectory() as folder, patch.object(
            d, "COOKIES", None
        ), patch.object(
            d.asyncio, "create_subprocess_exec", return_value=proc
        ), self.assertLogs(
            d.LOG, level="WARNING"
        ) as logs, self.assertRaisesRegex(
            d.Failed, "403"
        ):
            await d.media("https://hidden.example/token", folder)
        self.assertNotIn("hidden.example", str(logs.output))

    async def test_restricted_or_public_no_second_attempt(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        ctx = SimpleNamespace(bot=AsyncMock(), bot_data={"db": db, "session": None})

        async def hint(session, url, folder, note):
            note["frame"] = "https://video.example/player"

        with patch.object(d, "direct", side_effect=hint) as direct, patch.object(
            d, "media", side_effect=d.Failed("The site requires age verification.")
        ), patch.object(d, "embedded_file") as second, patch.object(
            d, "resolve", return_value="https://youtu.be/x"
        ):
            for owner in (True, False):
                await d.job(ctx, 1, {}, "https://youtu.be/x", owner)
            second.assert_not_called()
            self.assertEqual(direct.await_count, 1)

    async def test_single_embedded_player(self):
        class Reply:
            status = 200
            content_disposition = None
            content_length = None

            def __init__(self, typ, body):
                self.content_type, self.body, self.content = typ, body, self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def iter_chunked(self, n):
                yield self.body

        pages = {
            "https://media.example/page": Reply(
                "text/html", b'<iframe src="/embed"></iframe>'
            ),
            "https://media.example/embed": Reply(
                "text/html", b'<video src="/a.mp4"></video>'
            ),
            "https://media.example/a.mp4": Reply("video/mp4", b"example"),
        }
        session = SimpleNamespace(get=lambda url, **kw: pages[url])
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        ctx = SimpleNamespace(bot=AsyncMock(), bot_data={"db": db, "session": session})

        async def send(ctx, chat, topic, path, caption):
            self.assertEqual(Path(path).read_bytes(), b"example")
            return SimpleNamespace(message_id=5)

        with patch.object(d, "public", return_value=True), patch.object(
            d, "upload", side_effect=send
        ) as upload, patch.object(d, "media", side_effect=d.NoPlayer("No player")):
            await d.job(ctx, 1, {}, "https://media.example/page", True)
            upload.assert_awaited_once()
        self.assertFalse(Path(upload.await_args.args[3]).exists())

    def test_diskwala_download_link(self):
        base = "https://www.diskwala.com/share/example"

        def link(html):
            hints = {}
            d.embedded_url(base, html, False, hints)
            return hints.get("download")

        self.assertEqual(
            link('<a href="/media/example.mp4?x=123">Download video</a>'),
            "https://www.diskwala.com/media/example.mp4?x=123",
        )
        self.assertIsNone(link('<a href="/setup.apk">Download</a>'))
        self.assertIsNone(
            link('<a download href="https://third.example/file.mp4">Get</a>')
        )
        self.assertIsNone(link('<input type=password><video src="/a.mp4"></video>'))
        self.assertIsNone(
            link('<video src="/a.mp4"></video><video src="/b.mp4"></video>')
        )
        self.assertFalse(d.diskwala("https://diskwala.com.example.org/share/test"))
        self.assertFalse(d.diskwala("https://diskwala.com@other.example/share/test"))

    async def test_diskwala_errors_and_direct_file(self):
        class Reply:
            content_length = None
            content_disposition = None

            def __init__(self, typ, body, status):
                self.content_type, self.body, self.content, self.status = (
                    typ,
                    body,
                    self,
                    status,
                )

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def iter_chunked(self, n):
                yield self.body

        root = "https://diskwala.com/"
        pages = {
            root
            + "public": Reply(
                "text/html", b'<a href="/a.mp4" download>Download</a>', 200
            ),
            root + "a.mp4": Reply("video/mp4", b"example", 200),
            root + "app": Reply("text/html", b'<a href="/setup.apk">Download</a>', 200),
            root + "denied": Reply("text/html", b"denied", 403),
            root + "message": Reply("application/json", b'{"error":"private"}', 200),
        }
        session = SimpleNamespace(get=lambda url, **kw: pages[url])
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        ctx = SimpleNamespace(bot=AsyncMock(), bot_data={"db": db, "session": session})
        with patch.object(d, "public", return_value=True), patch.object(
            d, "upload", return_value=SimpleNamespace(message_id=11)
        ) as send, patch.object(
            d, "media", side_effect=d.NoPlayer("no player")
        ) as extract:
            for slug in ("public", "app", "denied", "message"):
                await d.job(ctx, 1, {}, root + slug, True)
            ctx.bot.send_message.assert_not_called()
            self.assertEqual(send.await_count, 1)
            self.assertIsNone(send.await_args.args[4])
            self.assertTrue(send.await_args.kwargs["video_only"])
            extract.assert_not_called()


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
