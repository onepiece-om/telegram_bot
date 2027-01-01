"""Use a generated silent clip, loopback server, real media tools and fake Telegram."""
import unittest
import unittest.mock

import asyncio
import yt_dlp
import feedback
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import json
import aiohttp.web as web
import imageio_ffmpeg
import download as dl
import test_disk_import as disk

LINK = "https://www.instagram.com/reel/Example_123/"
DESC = "Sample 🌸\nLine 2"
REAL_MEDIA = dl.media
REAL_COMMAND = dl.command


class Pipeline(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = disk.DiskTest.asyncSetUp
    asyncTearDown = disk.DiskTest.asyncTearDown
    dispatch = disk.DiskTest.dispatch

    async def test_video_and_mp3(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        binary = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
        source = root / "sample.mp4"
        await asyncio.to_thread(
            subprocess.run,
            [
                binary,
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=blue:s=160x120:d=1",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=44100:cl=stereo",
                "-shortest",
                "-codec:v",
                "mpeg4",
                "-threads",
                "1",
                "-codec:a",
                "aac",
                source,
            ],
            check=True,
            timeout=30,
        )
        hits = []

        async def get(request):
            hits.append(request.path)
            return web.FileResponse(source)

        app = web.Application()
        app.router.add_get("/sample.mp4", get)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = "http://127.0.0.1:%s/sample.mp4" % runner.addresses[0][1]
        info = root / "fixture.info.json"
        info.write_text(
            json.dumps(
                dict(
                    id="demo",
                    title="Test file",
                    ext="mp4",
                    vcodec="h264",
                    acodec="aac",
                    description=DESC,
                    extractor="Instagram",
                    extractor_key="Instagram",
                    webpage_url=LINK,
                    url=url,
                )
            )
        )

        def command(link, folder, owner, cookies=None, info_path=None):
            self.assertEqual(link, LINK)
            args = REAL_COMMAND(link, folder, owner, None, info_path)
            # The installer can keep packages in a temporary directory.
            # Production deliberately does not pass PYTHONPATH to child processes.
            setup = (
                "import runpy,sys; sys.path.insert(0, sys.argv.pop(1)); "
                "runpy.run_module('yt_dlp',run_name='__main__')"
            )
            lib = Path(yt_dlp.__file__).resolve().parent.parent
            return [
                args[0],
                "-c",
                setup,
                str(lib),
                *args[3:-2],
                "--load-info-json",
                str(info),
            ]

        self.media.side_effect = REAL_MEDIA
        with patch.object(feedback, "DELAY", 0.01), patch.object(dl, "public", return_value=True), patch.object(
            dl, "command", command
        ), patch.object(dl, "COOKIES", None), patch.object(
            dl, "PROXY", None
        ), patch.object(
            dl, "FOLDER", str(root)
        ), patch.object(
            dl, "LOCAL", False
        ):
            for uid, topic, prefix in [
                (15, 7, "/dl "),
                (15, 7, ""),
                (16, None, "/dl "),
            ]:
                before = len(self.net.calls)
                name, p = await self.dispatch(prefix + LINK + "?test=abcd", topic, uid)
                self.assertEqual(name, "sendVideo", str(p)[:200])
                events = [(n, msg) for n, msg in self.net.calls[before:]
                          if msg.get("chat_id") == p["chat_id"] and
                          (n.startswith("send") or n == "deleteMessage")]
                self.assertEqual([n for n, _ in events], ["sendMessage", "sendVideo", "deleteMessage"])
                self.assertTrue(events[0][1]["disable_notification"])
                self.assertEqual(events[0][1].get("message_thread_id"), topic)
                self.assertNotIn("Example_123", events[0][1]["text"])
                self.assertNotEqual(events[-1][1]["message_id"], 31)
                self.assertEqual((p["width"], p["height"]), (160, 120))
                self.assertNotIn("caption", p)
                self.assertEqual(
                    (await self.dispatch("caption", topic, uid))[1]["text"], DESC
                )
                if uid != 15:
                    self.assertIn(
                        "10 min",
                        (await self.dispatch("/dl " + LINK, topic, uid))[1]["text"],
                    )
            audio = []

            async def save(**kw):
                audio.append(kw["audio"].read(3))
                return type("Msg", (), {"message_id": 412})()

            with patch.object(type(self.app.bot), "send_audio", side_effect=save):
                await self.dispatch("/audio " + LINK)
                await self.dispatch("/audio " + LINK, uid=16)
            self.assertEqual(audio, [b"ID3"])
            self.assertEqual(len(hits), 4)
            self.assertFalse(list(root.glob("findbuddy-dl-*")))
            self.assertEqual(
                self.db.execute("select count(*) from dl_expire").fetchone()[0], 4
            )


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
