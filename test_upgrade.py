import sqlite3, tempfile, unittest, subprocess, shutil
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
import test_bot as f
import test_disk_import as fixtures
from telegram import Update
import career, extras, panel, download as dl, random_chat, summary, vacancies as v


class Upgrade(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.DiskTest.asyncSetUp
    asyncTearDown = fixtures.DiskTest.asyncTearDown
    dispatch = fixtures.DiskTest.dispatch

    async def tap(self, data, user=15):
        query = {
            "id": "c",
            "chat_instance": "c",
            "data": data,
            "from": {**f.USER, "id": user},
            "message": {
                **f.BASE,
                "chat": {**f.CHAT, "id": user},
                "from": f.SELF,
                "text": "Test",
            },
        }
        await self.app.process_update(
            Update.de_json({"update_id": 2, "callback_query": query}, self.app.bot)
        )
        while self.bg:
            await self.bg.pop(0)
        return self.net.calls[-1]

    async def test_owner(self):
        for c in (*panel.NAMES, "quality", "history", "audio"):
            await self.dispatch("/" + c, uid=16)
        self.assertFalse(
            [
                x
                for x in self.net.calls
                if x[0] == "sendMessage" and x[1]["chat_id"] == 16
            ]
        )
        await self.dispatch("/dashboard", topic=7, uid=16)
        await self.dispatch("/dashboard", via_bot=f.SELF)
        self.assertNotIn("Active 24h", str(self.net.calls))
        for cmd, word in [
            ("dashboard", "Active 24h"),
            ("health", "RAM"),
            ("stats", "Owner excluded"),
            ("errors", "errors"),
            ("backup", "unavailable"),
        ]:
            _, p = await self.dispatch("/" + cmd)
            self.assertIn(word, p["text"])
            self.assertNotIn("22:OFFLINE", p["text"])

    async def test_announcement(self):
        await self.dispatch("/start", uid=16)
        self.assertFalse(career.opt(self.db, 16, "news"))
        await self.tap("career:news:on", 16)
        self.assertTrue(career.opt(self.db, 16, "news"))
        _, p = await self.dispatch("/broadcast Demo update")
        self.assertIn("1 opted-in", p["text"])
        k = p["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        await self.tap(k, 16)
        await self.tap(k)
        await self.tap(k)
        self.assertEqual(
            len(
                [
                    x
                    for x in self.net.calls
                    if x[0] == "sendMessage"
                    and x[1]["chat_id"] == 16
                    and "Demo update" in x[1]["text"]
                ]
            ),
            1,
        )
        await self.tap("career:news:off", 16)
        self.assertFalse(career.opt(self.db, 16, "news"))

    async def test_settings(self):
        await self.dispatch("/quality 720")
        self.assertEqual(extras.get(self.db, 15, "quality"), "720")
        await self.dispatch("/history on")
        extras.record(
            self.ctx, "https://instagram.com/reel/private-data?token=danger", "Video"
        )
        _, p = await self.dispatch("/history")
        self.assertNotIn("private-data", p["text"])
        self.assertIn("instagram.com", p["text"])
        await self.dispatch("/history off")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM fb_history").fetchone()[0], 0
        )
        await self.dispatch("/jobfilters 25000 fresher Patna", uid=16)
        self.assertEqual(career.filters(self.db, 16), (25000, "fresher", "Patna"))
        await self.tap("career:reset", 16)
        self.assertEqual(career.filters(self.db, 16), (0, "any", ""))
        await self.tap("pref:language:Hindi", 16)
        await self.tap("pref:interest:Tech", 16)
        await self.dispatch("/chat", uid=16)
        p = self.app.bot_data["room"].users[16]
        self.assertEqual((p.language, p.interest), ("Hindi", "Tech"))
        self.assertGreater(
            extras.score(p, random_chat.Entry(18, language="Hindi")),
            extras.score(p, random_chat.Entry(17)),
        )

    async def test_age(self):
        await self.dispatch("/chat", uid=16)
        room = self.app.bot_data["room"]
        p = room.users[16]
        await room.setup(p, "16")
        p.move("confirm")
        await room.join(p)
        self.assertEqual(p.phase, "year")
        await self.dispatch("1950", uid=16)
        self.assertFalse(p.checked)
        await self.dispatch(str(v.today().year - 16), uid=16)
        self.assertTrue(p.checked)
        self.assertEqual(p.phase, "wait")

    async def test_summary(self):
        with patch.object(summary, "KEY", "stub"), patch.object(
            dl, "public", return_value=True
        ), patch.object(summary, "job", new_callable=AsyncMock) as job:
            await self.dispatch("/summary hi https://example.com/movie.mp4")
            self.assertEqual(job.await_args.args[-1], "hi")

    async def test_audio(self):
        bot = AsyncMock()
        bot.send_audio.return_value = NS(message_id=91)
        uid = 15
        ctx = NS(bot=bot, bot_data=self.app.bot_data)
        import imageio_ffmpeg

        bin = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()

        async def direct(session, url, folder, hint):
            video = Path(folder) / "sample.mp4"
            subprocess.run(
                [
                    bin,
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=size=80x80:rate=5",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=44100:cl=mono",
                    "-t",
                    "0.5",
                    "-c:v",
                    "mpeg4",
                    "-c:a",
                    "aac",
                    str(video),
                ],
                check=True,
            )
            return video

        self.direct.side_effect = direct

        async def sent(**params):
            raw = params["audio"].read()
            self.assertTrue(raw.startswith(b"ID3") or raw[0] == 255)
            self.assertGreater(len(raw), 1000)
            self.assertNotIn("caption", params)
            return NS(message_id=91)

        bot.send_audio.side_effect = sent
        with patch.object(dl, "LOCAL", False):
            await extras.audio_job(ctx, uid, {}, "https://example.com/clip.mp4")
        bot.send_audio.assert_awaited_once()
        bot.send_message.assert_not_called()
        self.assertEqual(self.db.execute("SELECT mid FROM dl_expire").fetchone()[0], 91)

    async def test_audio_topic(self):
        with patch.object(dl, "public", return_value=True), patch.object(
            extras, "audio_job", new_callable=AsyncMock
        ) as job:
            await self.dispatch("/audio https://example.com/video", topic=7)
            self.assertEqual(job.await_args.args[2]["message_thread_id"], 7)
            await self.dispatch("/audio https://example.com/video", topic=7, uid=16)
            job.assert_awaited_once()
        self.media.assert_not_called()

    def test_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "db.sqlite3"
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE demo(id INTEGER)")
            conn.close()
            for _ in range(4):
                name = panel.snapshot(path, root / "backups")
            self.assertEqual(len(list((root / "backups").iterdir())), 3)
            file = root / "backups" / name
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            conn = sqlite3.connect(file)
            self.assertEqual(conn.execute("pragma quick_check").fetchone()[0], "ok")
            conn.close()

    async def test_stats_and_errors(self):
        await self.dispatch("/start", uid=17)
        _, p = await self.dispatch("/stats")
        self.assertIn("Menu · 1", p["text"])
        panel.error(self.ctx.bot_data, 22, "TimeoutError")
        _, p = await self.dispatch("/errors")
        self.assertIn("TimeoutError", p["text"])
        _, p = await self.dispatch("/dashboard")
        self.assertIn("Active 24h · 1", p["text"])

    async def test_saved_ownership(self):
        import job_ui

        j = v.Job(
            "Demo", "Demo Analyst", apply="https://boards.greenhouse.io/example/112"
        )
        res = job_ui.Results(15, 15, "private", "", [j], [], 1, 99999999999, "ak")
        self.ctx.bot_data["job_results"] = {"ak": res}
        await self.tap("job:ak:save:0:0", 16)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM fb_saved").fetchone()[0], 0
        )
        await self.tap("job:ak:save:0:0")
        _, p = await self.dispatch("/saved")
        self.assertIn("Demo Analyst", str(p))
        with patch.object(career, "all_jobs", return_value={}):
            _, p = await self.tap("career:view:" + career.signature(j))
            self.assertIn("not confirmed", p["text"])
            self.assertNotIn("https", str(p))
        await self.tap("career:remove:" + career.signature(j))
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM fb_saved").fetchone()[0], 0
        )

    async def test_legacy_alerts_not_consent(self):
        import alerts

        self.db.execute("CREATE TABLE alert_users(uid INTEGER PRIMARY KEY,off INTEGER)")
        self.db.execute("INSERT INTO alert_users VALUES(19,0)")
        alerts.setup(self.db)
        self.assertFalse(career.opt(self.db, 19, "news"))
        self.assertFalse(career.opt(self.db, 19, "jobs"))
        await self.dispatch("/alerts", uid=19)
        self.assertFalse(career.opt(self.db, 19, "jobs"))
