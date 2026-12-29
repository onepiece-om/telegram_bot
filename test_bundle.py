"""Integration tests for the combined release. Offline Telegram transport and local media."""

import asyncio, sqlite3, subprocess, tempfile, unittest, shutil
from contextlib import closing
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
from pathlib import Path
from telegram.error import TelegramError
import imageio_ffmpeg
import chat_safety, panel, monitor, download as dl, extras, large_video, vacancies
import test_command_menu as m, test_disk_import as disk


class Release(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = m.Menus.asyncSetUp
    asyncTearDown = m.Menus.asyncTearDown
    dispatch = m.Menus.dispatch
    tap = m.Menus.tap

    async def test_language_private_isolated(self):
        await self.tap("pick:ui:hi", 16)
        self.assertIn("नौकरियाँ", str((await self.dispatch("/start", uid=16))[1]))
        self.assertIn("Jobs", str((await self.dispatch("/start", uid=17))[1]))
        self.assertIn("संबंधित", str((await self.dispatch("/jobs", uid=16))[1]))
        await self.dispatch("/language en", uid=16)
        self.assertIn("What would", str((await self.dispatch("/start", uid=16))[1]))
        await self.tap("pick:ui:default", 16)
        self.assertIn("Aap kya", str((await self.dispatch("/start", uid=16))[1]))

    async def test_restricted_actions(self):
        for action in (
            "make:check",
            "make:split",
            "make:show",
            "go:queue",
            "go:sources",
            "go:growth",
        ):
            calls = await self.tap("pick:" + action, uid=16)
            self.assertEqual(calls[-1][0], "answerCallbackQuery")
            self.assertNotIn("sendMessage", [i for i, j in calls])
        self.assertNotIn("live_probe", self.app.bot_data)
        self.assertEqual(extras.get(self.db, 16, "large"), "Any")
        self.assertEqual(extras.get(self.db, 16, "progress"), "Any")

    async def test_owner_controls(self):
        await self.tap("pick:make:show")
        self.assertEqual(extras.get(self.db, 15, "progress"), "on")
        await self.tap("pick:make:hide")
        await self.tap("pick:make:split")
        self.assertEqual(extras.get(self.db, 15, "large"), "on")
        self.assertEqual(extras.get(self.db, 15, "progress"), "off")
        await self.tap("pick:make:single")
        self.assertEqual(extras.get(self.db, 15, "large"), "off")
        for k in ("large", "growth", "progress", "sources", "queue", "disk"):
            self.assertIn("sendMessage", [n for n, p in await self.tap("pick:go:" + k)])

    async def test_counts(self):
        for uid in (15, 17, 18, 17):
            await self.dispatch("/start", uid=uid)
        self.assertEqual(
            self.db.execute("SELECT sum(n) FROM fb_counts WHERE kind='new'").fetchone(), (2,)
        )
        await self.dispatch("/dl " + disk.URL)
        text = (await self.dispatch("/growth"))[1]["text"]
        self.assertIn("Failed 1", text)
        self.assertIn("▮", text)
        self.assertNotIn(disk.URL, text)
        self.assertIn("Queue 0/", (await self.dispatch("/dashboard"))[1]["text"])

    async def test_source_freshness(self):
        data = self.app.bot_data
        with patch.object(vacancies, "_load_feed", side_effect=TimeoutError):
            monitor.stamp(data, "SSC", "2 rows", True)
            with self.assertRaises(TimeoutError):
                await vacancies.feed(None, data["feed_cache"], "SSC", None)
        row = self.db.execute("SELECT good,status FROM fb_sources WHERE provider='SSC'").fetchone()
        self.assertTrue(row[0])
        self.assertEqual(row[1], "TimeoutError")
        self.assertIn("SSC", (await self.dispatch("/sources"))[1]["text"])

    async def test_sources_cooldown(self):
        with patch.object(monitor, "probe", new_callable=AsyncMock) as run:
            await self.tap("pick:make:check")
            await self.app.bot_data["live_probe"]
            await self.dispatch("/sources check")
            run.assert_awaited_once()

    async def test_probe_isolation(self):
        class Page:
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

        d = self.app.bot_data
        with patch.object(monitor.aiohttp, "ClientSession") as factory, patch.object(
            vacancies, "feed", side_effect=TimeoutError
        ):
            factory.return_value.__aenter__.return_value = NS(get=lambda *a, **kw: Page())
            await monitor.probe(d)
        self.assertIn("DiskWala · HTTP 200", monitor.sources(d))
        self.assertIn("SSC · TimeoutError", monitor.sources(d))

    async def test_retry_once(self):
        f = Path(self.enterContext(tempfile.TemporaryDirectory())) / "video.mp4"
        f.write_bytes(b"clip")
        self.direct.side_effect = [TimeoutError(), f]
        with patch.object(dl, "upload", return_value=NS(message_id=433)) as up:
            await self.dispatch("/dl " + disk.URL)
            up.assert_awaited_once()
        self.assertEqual(self.direct.await_count, 2)
        self.assertIn("Sent 1 · Failed 0 · Retries 1", monitor.summary(self.app.bot_data))

    async def test_no_retry_denied_or_upload(self):
        self.direct.side_effect = dl.Failed("HTTP 403")
        await self.dispatch("/dl " + disk.URL)
        self.direct.assert_awaited_once()
        f = Path(self.enterContext(tempfile.TemporaryDirectory())) / "video.mp4"
        f.write_bytes(b"clip")
        self.direct.side_effect = [f]
        with patch.object(dl, "upload", side_effect=TelegramError("failed")) as up:
            await self.dispatch("/dl " + disk.URL)
            up.assert_awaited_once()
        self.assertIn("Failed 2 · Retries 0", monitor.summary(self.app.bot_data))

    async def test_bounded_fifo_and_cleanup(self):
        calls = []

        async def attempt(ctx, chat, topic, url, *a):
            calls.append(chat)
            await asyncio.sleep(0.001)

        data = self.app.bot_data
        with patch.object(dl, "BUSY", asyncio.Lock()), patch.object(dl, "attempt_video", attempt):
            batch = [dl.job(self.ctx, k, {}, disk.URL, k > 5) for k in range(8)]
            self.assertTrue(monitor.full(data, True))
            self.assertNotIn(disk.URL, monitor.queue(data))
            await dl.job(self.ctx, 15, {}, disk.URL)
            self.assertIn("queue full", self.net.calls[-1][1]["text"])
            await asyncio.gather(*batch)
            self.assertEqual(calls, list(range(8)))
            self.assertEqual(data["video_work"], [])

    async def test_stream_progress(self):
        w = monitor.Work("Test", True)
        t = monitor.CURRENT.set(w)
        try:
            stream = asyncio.StreamReader()
            stream.feed_data(b"FB_BYTES 25 100\nreal output\n")
            stream.feed_eof()
            err = asyncio.StreamReader()
            err.feed_eof()
            p = NS(stdout=stream, stderr=err, wait=AsyncMock())
            self.assertEqual((await monitor.pipes(p))[0], b"real output\n")
            self.assertIn("25%", w.display())
            monitor.progress(123, None)
            self.assertNotIn("%", w.display())
        finally:
            monitor.CURRENT.reset(t)

    async def test_safety(self):
        for s in ("Kaise ho bhai?", "मैं ठीक हूँ", "Music and cricket"):
            self.assertEqual(chat_safety.plain_text(s), s)
        self.assertIsNone(chat_safety.plain_text("instаgram"))  # Cyrillic a
        self.assertTrue(chat_safety.split_contact("tele", "gram"))
        self.assertTrue(chat_safety.split_contact("one two", "three"))
        self.assertTrue(chat_safety.split_contact("फोटो", "भेज"))
        self.assertFalse(chat_safety.split_contact("Hi", "how are you?"))

    async def test_file_restore(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = folder / "demo.db"
        with closing(sqlite3.connect(source)) as db:
            monitor.setup({"db": db})
            db.execute("INSERT INTO fb_counts VALUES (1, '2026-12-23','ok','Test',5)")
            db.commit()
        name = panel.snapshot(source, folder / "backup")
        with closing(sqlite3.connect(folder / "backup" / name)) as db:
            self.assertEqual(db.execute("SELECT n FROM fb_counts").fetchone(), (5,))

    async def test_large_default_and_scoped(self):
        with patch.object(dl, "LOCAL", False):
            w = monitor.Work("Test", True, split=True)
            t = monitor.CURRENT.set(w)
            try:
                self.assertEqual(dl.fetch_limit(True), 450 * 1048576)
                self.assertEqual(dl.fetch_limit(False), dl.PUBLIC_LIMIT)
            finally:
                monitor.CURRENT.reset(t)
            self.assertEqual(dl.fetch_limit(), dl.LIMIT)

    async def test_mp4_segments(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "test.mp4"
        tool = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
        await asyncio.to_thread(
            subprocess.run,
            [
                tool,
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=240x160:rate=20:duration=6",
                "-c:v",
                "mpeg4",
                "-threads",
                "1",
                "-g",
                "5",
                "-q:v",
                "4",
                str(path),
            ],
            check=True,
        )
        limit = path.stat().st_size // 3
        parts = await large_video.split(path, limit, dl.details)
        self.assertGreater(len(parts), 2)
        self.assertTrue(all(p.stat().st_size <= limit for p in parts))
        self.direct.return_value = path
        await self.dispatch("/large on")
        with patch.object(dl, "LIMIT", limit), patch.object(
            dl, "upload", return_value=NS(message_id=5)
        ) as up, patch.object(large_video, "split", return_value=parts[:2]):
            await self.dispatch("/dl " + disk.URL)
            self.assertEqual(up.await_count, 2)
        self.assertIn("Sent 1 · Failed 0", monitor.summary(self.app.bot_data))

    async def test_local_api_mode(self):
        with patch.object(dl, "LOCAL", True), patch.object(dl, "LIMIT", 1900 * 1048576):
            self.assertIn("1900 MiB", (await self.dispatch("/large"))[1]["text"])
            await self.tap("pick:make:split")
            self.assertEqual(extras.get(self.db, 15, "large"), "Any")
            self.assertEqual(dl.fetch_limit(), 1900 * 1048576)

    async def test_progress_cleanup(self):
        import feedback
        bot = NS(send_message=AsyncMock(return_value=NS(message_id=45)), delete_message=AsyncMock())
        w = monitor.Work("Test", True, stage="Downloading", size=3, total=4)
        status = feedback.Status(bot, 15, None, 1)
        status.label = lambda: monitor.video_label({"video_work": [w]}, w, True)
        status.launch()
        await asyncio.sleep(0)
        await status.finish()
        self.assertIn("75%", bot.send_message.await_args.kwargs["text"])
        bot.delete_message.assert_awaited_once_with(chat_id=15, message_id=45)
