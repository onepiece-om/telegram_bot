"""Offline integration tests. Real dispatcher, SQLite, loopback HTTP and a silent MP4."""
import unittest
import unittest.mock

import asyncio
import hmac
import json
from pathlib import Path
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, AsyncMock, patch
from urllib.parse import urlencode
from aiohttp.test_utils import TestClient, TestServer
from telegram import Update
import channel
import explore_feed as xp
import explore_web as web
import test_bot as f
import test_command_menu as menu
import test_disk_import as fixture
import test_freelink as media
import test_terabox as tera


class Explore(unittest.IsolatedAsyncioTestCase):
    dispatch = fixture.DiskTest.dispatch
    tap = menu.Menus.tap
    asyncTearDown = fixture.DiskTest.asyncTearDown

    @classmethod
    def setUpClass(cls):
        media.FreeLink.setUpClass.__func__(cls)

    async def asyncSetUp(self):
        self.enterContext(patch.object(channel, "CHANNELS", set()))
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(xp.dl, "FOLDER", self.tmp))
        self.enterContext(
            patch.object(xp.tb, "credentials", return_value=(tera.ORIGIN, tera.SECRET))
        )
        await fixture.DiskTest.asyncSetUp(self)
        self.feed = self.app.bot_data["explore"]
        self.mock = self.feed.session = MagicMock()
        self.mock.close = AsyncMock()
        self.mock.get.return_value = media.Page(self.clip, "video/mp4")
        self.mock.request.return_value = tera.resolution(len(self.clip))

    def folder(self):
        sid = self.feed.add("folder", tera.LINK, "Folder")
        return sid, "folder", tera.LINK, 0

    async def fill(self):
        await self.feed.sync_one(*self.folder())
        return self.feed.items()[0]["id"]

    async def post(self, edited=False, **data):
        key = "edited_channel_post" if edited else "channel_post"
        await self.app.process_update(
            Update.de_json({"update_id": 55, key: {**f.POST, **data}}, self.app.bot)
        )

    async def test_dm_and_group(self):
        for topic in (None, 7):
            name, args = await self.dispatch("/explore", topic)
            self.assertEqual(name, "sendMessage")
            self.assertEqual(args["chat_id"], 15)
            self.assertIn("Explore", args["text"])

    async def test_nonowner(self):
        await self.dispatch("/explore folder " + tera.LINK, uid=16)
        self.assertEqual(
            self.feed.sql("SELECT count(*) FROM xp_source WHERE scope=?").fetchone()[0],
            1,
        )
        vid = await self.fill()
        calls = await self.tap("xp:send:all:" + vid, 16)
        self.assertIsNone(self.feed.delivery)
        self.assertFalse(any(n == "sendVideo" for n, _ in calls))

    async def test_menu(self):
        await self.dispatch("/explore folder " + tera.LINK)
        self.assertEqual(
            self.feed.sql("SELECT count(*) FROM xp_source WHERE scope=?").fetchone()[0],
            2,
        )
        vid = await self.fill()
        self.assertIn("sample.mp4", str(await self.dispatch("/explore search sample")))
        self.assertNotIn(
            "sample.mp4", str(await self.dispatch("/explore search missing"))
        )
        self.assertIn("sample.mp4", str(await self.tap("xp:all")))
        for action in ("saved", "liked"):
            await self.tap("xp:" + action + ":all:" + vid)
            self.assertEqual(len(self.feed.items(action)), 1)
        self.assertNotIn(tera.LINK, str(await self.dispatch("/explore")))

    async def test_channel(self):
        await self.post()
        self.assertFalse(self.feed.items())
        await self.dispatch("/explore channel @test_channel")
        await self.post(caption="new " + tera.LINK)
        self.assertEqual(len(self.feed.items("channel")), 1)
        link = self.feed.sql(
            "SELECT id,kind,ref,parent FROM xp_source WHERE scope=? AND kind='link'"
        ).fetchone()
        await self.feed.sync_one(*link)
        self.assertEqual(len(self.feed.items("channel")), 2)
        await self.post(True, caption="#noindex")
        self.assertFalse(self.feed.items())
        await self.feed.sync_one(*link)
        self.assertFalse(self.feed.items())

    async def test_protected(self):
        self.net.protected = True
        await self.dispatch("/explore channel @test_channel")
        await self.post()
        self.assertFalse(self.feed.items())
        self.net.protected = False
        await self.dispatch("/explore channel @test_channel")
        await self.post(has_protected_content=True)
        self.assertFalse(self.feed.items())

    async def test_revoke(self):
        await self.dispatch("/explore channel @test_channel")
        await self.post()
        vid = self.feed.items()[0]["id"]
        self.net.member = False
        await self.feed.deliver(vid)
        self.assertFalse(any(n == "copyMessage" for n, _ in self.net.calls))
        self.net.member = True
        await self.feed.deliver(vid)
        self.assertTrue(any(n == "copyMessage" for n, _ in self.net.calls))

    async def test_delivery(self):
        vid = await self.fill()
        await self.tap("xp:send:all:" + vid)
        self.assertIsNotNone(self.feed.delivery)
        await self.feed.delivery
        sent = [p for n, p in self.net.calls if n == "sendVideo"]
        self.assertEqual(len(sent), 1)
        self.assertNotIn("caption", sent[0])
        self.assertEqual(self.feed.items("history")[0]["views"], 1)
        self.assertEqual(list(Path(self.tmp).iterdir()), [])
        req = self.mock.get.call_args
        self.assertEqual(req.args[0], tera.ORIGIN + "/stream")
        self.assertFalse(req.kwargs["allow_redirects"])
        self.assertEqual(req.kwargs["params"]["fs_id"], "987")
        self.assertNotIn(tera.SECRET, str(self.net.calls))

    async def test_incomplete_cleanup(self):
        vid = await self.fill()
        self.mock.get.return_value = media.Page(b"partial", "video/mp4")
        await self.feed.deliver(vid)
        self.assertFalse(any(n == "sendVideo" for n, _ in self.net.calls))
        self.assertEqual(list(Path(self.tmp).iterdir()), [])

    async def test_remove_during_refresh(self):
        row = self.folder()
        await self.dispatch("/explore remove " + str(row[0]))
        await self.feed.sync_one(*row)
        self.assertFalse(self.feed.items())

    async def test_folder_multi(self):
        files = [{"file_name": "demo.mp4", "fs_id": x} for x in ["1", "2", "1", "oops"]]
        files += [
            {"file_name": "x.exe", "fs_id": "3"},
            {"file_name": "big.mp4", "fs_id": "4", "size_bytes": 10**11},
        ]
        self.mock.request.return_value = tera.obj({"status": "success", "files": files})
        row = self.folder()
        for _ in range(2):
            await self.feed.sync_one(*row)
            self.assertEqual(len(self.feed.items("tera")), 2)
        self.mock.request.return_value = tera.obj({"status": "success", "files": []})
        await self.feed.sync_one(*row)
        self.assertFalse(self.feed.items())

    async def test_nasa(self):
        self.mock.request.return_value = tera.obj(
            {
                "collection": {
                    "items": [{"data": [{"title": "Earth", "nasa_id": "a_1"}]}]
                }
            }
        )
        await self.feed.sync_one(1, "nasa", "@daily", 0)
        vid = self.feed.items("nasa")[0]["id"]
        self.mock.request.return_value = tera.obj(
            {
                "collection": {
                    "items": [
                        {"href": "https://bad.invalid/clip.mp4"},
                        {
                            "href": "http://images-assets.nasa.gov/video/a_1/a_1~small.mp4"
                        },
                    ]
                }
            }
        )
        await self.feed.deliver(vid)
        self.assertEqual(
            self.mock.get.call_args.args[0],
            "https://images-assets.nasa.gov/video/a_1/a_1~small.mp4",
        )
        self.assertNotIn("Authorization", self.mock.get.call_args.kwargs["headers"])
        self.assertTrue(any(n == "sendVideo" for n, _ in self.net.calls))

    async def test_bad_link(self):
        for link in (
            "http://terabox.com/s/test",
            "https://terabox.com/s/test?pwd=123",
            "https://example.net/s/x",
        ):
            await self.dispatch("/explore folder " + link)
        self.assertIsNone(
            self.feed.sql(
                "SELECT id FROM xp_source WHERE scope=? AND kind='folder'"
            ).fetchone()
        )

    async def test_isolation(self):
        await self.fill()
        self.app.bot_data["support_owner"] = 17
        other = xp.Feed(self.app)
        self.assertFalse(other.items())

    async def test_cloud(self):
        with patch.dict(os.environ, EXPLORE_URL="https://explore.example.org"):
            self.feed.runner = AsyncMock()
            self.assertIn(
                "https://explore.example.org", str(await self.dispatch("/explore"))
            )
            os.environ["EXPLORE_URL"] = "http://bad.invalid"
            self.assertFalse(xp.app_url())

    def auth(self, uid=15, age=0):
        data = {
            "auth_date": str(int(time.time()) - age),
            "user": json.dumps({"id": uid}),
            "query_id": "A",
        }
        key = hmac.digest(b"WebAppData", self.app.bot.token.encode(), "sha256")
        data["hash"] = hmac.digest(
            key,
            "\n".join(f"{k}={v}" for k, v in sorted(data.items())).encode(),
            "sha256",
        ).hex()
        return urlencode(data)

    async def test_auth(self):
        raw = self.auth()
        for value in (
            raw + "x",
            raw + "&user=fake",
            "",
            self.auth(16),
            self.auth(age=3700),
        ):
            self.assertFalse(web.signed(value, self.app.bot.token, 15))
        self.assertTrue(web.signed(raw, self.app.bot.token, 15))

    async def test_mini(self):
        vid = await self.fill()
        async with TestClient(TestServer(web.build(self.feed))) as client:
            self.assertIn("FindBuddy", await (await client.get("/")).text())
            self.assertEqual(
                (await client.post("/api", json={"action": "feed"})).status, 403
            )
            headers = {"X-Telegram-Init-Data": self.auth()}

            async def api(action):
                response = await client.post(
                    "/api", headers=headers, json={"id": vid, "action": action}
                )
                content = await response.json()
                for secret in (tera.SECRET, tera.LINK, self.app.bot.token):
                    self.assertNotIn(secret, str(content))
                return content

            self.assertEqual(len((await api("feed"))["items"]), 1)
            await api("saved")
            self.assertEqual(len(self.feed.items("saved")), 1)
            src = (await api("watch"))["src"]
            self.assertEqual((await client.get(src + "x")).status, 403)
            self.assertEqual(
                (await client.get(src, headers={"Range": "bad"})).status, 416
            )
            page = media.Page(self.clip[:10], "video/mp4", 206)
            page.headers["Content-Range"] = f"bytes 0-9/{len(self.clip)}"
            self.mock.get.return_value = page
            response = await client.get(src, headers={"Range": "bytes=0-9"})
            self.assertEqual(response.status, 206)
            self.assertEqual(await response.read(), self.clip[:10])
            self.assertEqual(
                self.mock.get.call_args.kwargs["headers"]["Range"], "bytes=0-9"
            )

    async def test_refresh_bookkeeping(self):
        vid = await self.fill()
        state, due = self.feed.sql(
            "SELECT state,due FROM xp_source WHERE scope=? AND kind='folder'"
        ).fetchone()
        self.assertEqual(state, "1 clips")
        self.assertGreater(due, time.time() + 1700)
        await self.dispatch("/explore sync")
        self.assertEqual(
            self.feed.sql("SELECT max(due) FROM xp_source WHERE scope=?").fetchone()[0],
            0,
        )
        self.feed.prune()
        self.assertEqual(self.feed.items()[0]["id"], vid)

    async def test_restart(self):
        vid = await self.fill()
        self.feed.mark(vid, "saved")
        await self.dispatch("/explore remove 1")
        second = xp.Feed(self.app)
        self.assertEqual(second.items("saved")[0]["id"], vid)
        self.assertEqual(
            second.sql("SELECT count(*) FROM xp_source WHERE scope=?").fetchone()[0], 1
        )

    async def test_legacy(self):
        self.app.bot_data["support_owner"] = 92
        channel.CHANNELS.add(f.CID)
        with self.db:
            self.db.execute(
                "INSERT INTO videos VALUES(?,?,?,?,?)",
                (f.CID, 345, "Old clip", "clip", "Video"),
            )
        second = xp.Feed(self.app)
        self.assertEqual(second.items("channel")[0]["title"], "Old clip")
        second.prune()
        self.assertEqual(len(second.items("channel")), 1)

    async def hold_transfer(self):
        from contextlib import asynccontextmanager

        started = asyncio.Event()
        release = asyncio.Event()
        vid = await self.fill()

        @asynccontextmanager
        async def paused(*args):
            started.set()
            await release.wait()
            yield media.Page(self.clip, "video/mp4"), len(self.clip)

        self.enterContext(patch.object(self.feed, "stream", paused))
        self.feed.send(vid)
        await asyncio.wait_for(started.wait(), 2)
        return release

    async def test_audio_summary_while_explore_is_slow(self):
        import summary, extras

        release = await self.hold_transfer()
        link = " https://example.org/clip.mp4"
        with patch.object(xp.dl, "public", return_value=True), patch.object(
            summary, "KEY", "offline"
        ), patch.object(summary, "job") as job, patch.object(
            extras, "audio_job"
        ) as audio:
            await self.dispatch("/audio" + link)
            await self.dispatch("/summary" + link)
            audio.assert_awaited_once()
            job.assert_awaited_once()
        release.set()
        await self.feed.delivery
        self.assertFalse(xp.dl.BUSY.locked())

    async def test_public_video_and_quality_during_explore(self):
        import extras
        import test_public_downloads as public

        release = await self.hold_transfer()

        async def file(url, folder, *args, **kwargs):
            path = Path(folder) / "demo.mp4"
            path.write_bytes(self.clip)
            return path

        self.media.side_effect = file
        with patch.object(xp.dl, "public", return_value=True):
            name, msg = await asyncio.wait_for(
                self.dispatch("/dl " + public.IG, uid=18), 6
            )
            self.assertEqual((name, msg["chat_id"]), ("sendVideo", 18))
        await self.dispatch("/quality 720", topic=7)
        self.assertEqual(extras.get(self.db, 15, "quality"), "720")
        self.assertFalse(self.feed.delivery.done())
        self.assertEqual(self.app.bot_data["video_work"], [])
        release.set()
        await self.feed.delivery
        self.assertEqual(
            [p["chat_id"] for n, p in self.net.calls if n == "sendVideo"], [18, 15]
        )

    async def test_channel_index_survives_explore_error(self):
        channel.CHANNELS.add(f.CID)
        with patch.object(self.feed, "ingest", side_effect=RuntimeError):
            await self.post()
            row = self.db.execute(
                "SELECT title FROM videos WHERE channel=? AND post=?",
                (f.CID, f.POST["message_id"]),
            ).fetchone()
            self.assertEqual(row[0], f.POST["caption"])
            await self.post(True, caption="#noindex")
            self.assertFalse(self.db.execute("SELECT 1 FROM videos").fetchone())

    async def test_job_posts_stay_in_job_handler(self):
        import test_updates as jobs

        self.feed.add("channel", str(f.CID), "Jobs")
        with patch.object(jobs.v, "today", return_value=jobs.TODAY):
            await self.post(chat=jobs.CHANNEL, date=jobs.NOW, caption=jobs.SAMPLE)
            await self.post(
                True,
                chat=jobs.CHANNEL,
                date=jobs.NOW,
                caption=jobs.SAMPLE.replace("397", "398"),
                edit_date=jobs.NOW + 60,
            )
            notices = jobs.ju.stored(self.db, "job")
            self.assertEqual(len(notices), 1)
            self.assertIn("398", str(notices[0].fields))
        self.assertFalse(self.feed.items("channel"))

    async def test_existing_data_unchanged_by_sync_and_prune(self):
        import extras, job_profile

        extras.put(self.db, 15, "quality", "720")
        job_profile.save(self.db, 22, 15, ("work", "sales", "MBA"))
        xp.dl.forget(self.db, 33)
        xp.dl.remember(self.db, fixture.GROUP["id"], 7)
        xp.dl.expire_later(self.db, 15, 88)

        def snapshot():
            tables = self.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'xp_*' AND name NOT LIKE 'sqlite_%'"
            )
            return {
                n: self.db.execute('SELECT * FROM "' + n + '"').fetchall()
                for n, in tables
            }

        before = snapshot()
        vid = await self.fill()
        self.feed.mark(vid, "play")
        self.feed.mark(vid, "saved")
        self.feed.prune()
        xp.Feed(self.app)
        self.assertEqual(snapshot(), before)
        self.assertEqual(self.db.execute("pragma integrity_check").fetchone()[0], "ok")

    async def test_port_conflict_does_not_break_health(self):
        await xp.stop(self.app)
        self.app.bot_data["enable_refresh"] = True
        with patch.dict(os.environ, PORT="8791"), patch.object(
            web, "serve"
        ) as serve, patch.object(xp.Feed, "loop", new_callable=AsyncMock):
            await xp.start(self.app)
            serve.assert_not_awaited()
            self.assertIn(
                "FindBuddy online", (await self.dispatch("/health"))[1]["text"]
            )
            self.assertIn("Explore", (await self.dispatch("/explore"))[1]["text"])

    async def test_failed_session_leaves_old_menu(self):
        await xp.stop(self.app)
        self.app.bot_data["enable_refresh"] = True
        with patch.object(xp.aiohttp, "ClientSession", side_effect=OSError):
            await xp.start(self.app)
        self.assertNotIn("explore", self.app.bot_data)
        msg = (await self.dispatch("/dl"))[1]
        self.assertIn("pick:go:quality", str(msg))
        self.assertNotIn("xp:", str(msg))
        self.assertIn("FindBuddy online", (await self.dispatch("/health"))[1]["text"])

    async def test_disable_explore_and_shutdown_errors(self):
        self.feed.runner = AsyncMock()
        self.feed.runner.cleanup.side_effect = OSError()
        await xp.stop(self.app)
        self.mock.close.assert_awaited_once()
        with patch.dict(os.environ, FINDBUDDY_EXPLORE="0"):
            await xp.start(self.app)
        self.assertNotIn("explore", self.app.bot_data)
        self.assertNotIn("xp:", str(await self.dispatch("/dl")))
        self.assertIn("hub:jobs", str(await self.dispatch("/start", uid=19)))

    async def test_disk_reserve_and_cleanup(self):
        from types import SimpleNamespace

        vid = await self.fill()
        with patch.object(
            xp.shutil,
            "disk_usage",
            return_value=SimpleNamespace(free=2 * xp.dl.LIMIT + 512 * 1048576),
        ):
            await self.feed.deliver(vid)
        self.mock.get.assert_not_called()
        self.assertIn("Low disk space", str(self.net.calls))
        self.assertEqual(list(Path(self.tmp).iterdir()), [])

    async def test_empty_tabs_are_distinct(self):
        views = [xp.screen(self.feed, k) for k in xp.FILTERS]
        self.assertEqual(len(set(t for t, _ in views)), len(views))
        self.assertEqual(len(set(str(k.to_dict()) for _, k in views)), len(views))
        for _ in range(2):
            events = await self.tap("xp:tera")
            self.assertTrue(
                any(
                    n == "answerCallbackQuery" and d["text"] == "TeraBox"
                    for n, d in events
                )
            )
            name, data = events[-1]
            self.assertEqual(name, "editMessageText")
            self.assertIn("No TeraBox shares", data["text"])
            self.assertIn("✓ TeraBox", str(data))
            self.assertIn("pick:ask:xp_folder", str(data))
        self.assertIn("Add folder", str(await self.tap("xp:refresh:tera")))
        self.mock.request.assert_not_called()

    async def test_add_folder_prompt_to_send(self):
        parent = await menu.Menus.ask(self, "xp_folder")
        self.assertIn("remember", parent["text"])
        name, data = await self.dispatch(tera.LINK, reply_to_message=parent)
        self.assertEqual(name, "editMessageText")
        self.assertIn("sample.mp4", data["text"])
        self.assertIn("xp:send:tera:", str(data))
        self.assertNotIn(tera.LINK, str(data))
        self.assertEqual(self.mock.request.call_count, 1)
        vid = self.feed.items("tera")[0]["id"]
        await self.tap("xp:send:tera:" + vid)
        await self.feed.delivery
        self.assertTrue(any(n == "sendVideo" for n, d in self.net.calls))
        await self.dispatch(tera.LINK, reply_to_message=parent)
        self.assertEqual(self.mock.request.call_count, 1)

    async def test_tera_refresh_preserves_mode_and_bookmark(self):
        vid = await self.fill()
        self.feed.mark(vid, "saved")
        calls = await self.tap("xp:refresh:tera")
        self.assertIn("Checking TeraBox", str(calls))
        self.assertIn("✓ TeraBox", str(calls))
        self.assertIn("sample.mp4", str(calls))
        self.assertEqual(self.mock.request.call_count, 2)
        self.assertEqual(self.feed.items("saved")[0]["id"], vid)
        self.assertFalse(self.feed.refreshing)

    async def test_authorized_channel_prompt(self):
        parent = await menu.Menus.ask(self, "xp_channel")
        await self.dispatch("@test_channel", reply_to_message=parent)
        await self.post(caption="channel " + tera.LINK)
        row = self.feed.sql(
            "SELECT id,kind,ref,parent FROM xp_source WHERE scope=? AND kind='link'"
        ).fetchone()
        await self.feed.sync_one(*row)
        self.assertIn("sample.mp4", str(await self.tap("xp:tera")))

    async def test_unauthorized_actions(self):
        with patch.object(xp.tb, "probe", new_callable=AsyncMock) as probe:
            for action in (
                "xp:check",
                "xp:refresh:tera",
                "pick:ask:xp_channel",
                "pick:ask:xp_folder",
                "pick:ask:xp_video",
            ):
                for uid, topic in ((16, None), (15, 7)):
                    events = await self.tap(action, uid, topic)
                    self.assertFalse(any(n == "sendMessage" for n, d in events), action)
            probe.assert_not_awaited()
            self.mock.request.assert_not_called()

    async def test_get_video_prompt_is_one_time(self):
        parent = await menu.Menus.ask(self, "xp_video")
        with patch.object(xp.tb.aiohttp, "ClientSession") as client:
            session = client.return_value.__aenter__.return_value = MagicMock()
            session.post.return_value = tera.resolution(len(self.clip))
            session.get.return_value = media.Page(self.clip, "video/mp4")
            method, _ = await self.dispatch(tera.LINK, reply_to_message=parent)
            self.assertEqual(method, "sendVideo")
        self.assertNotIn("1TestLink", "".join(self.db.iterdump()))

    async def test_reject_unsafe_source_prompt(self):
        for bad in (
            tera.LINK + "?pwd=123",
            "https://example.com/s/123",
            tera.LINK + " more",
        ):
            parent = await menu.Menus.ask(self, "xp_folder")
            _, data = await self.dispatch(bad, reply_to_message=parent)
            self.assertIn("without a password", data["text"])
        self.mock.request.assert_not_called()

    async def test_probe_redaction(self):
        with patch.object(xp.tb, "probe", new_callable=AsyncMock) as probe:
            self.assertIn("key accepted", str(await self.tap("xp:check")))
            probe.assert_awaited_once_with(tera.ORIGIN, tera.SECRET)
            probe.side_effect = OSError(tera.SECRET)
            calls = await self.tap("xp:check")
            self.assertIn("check failed", str(calls))
            self.assertNotIn(tera.SECRET, str(calls))
            self.assertFalse(self.feed.checking)

    async def test_fallback_stable_identity(self):
        vid = await self.fill()
        self.mock.request.side_effect = [
            tera.failure("not_found", 404),
            tera.obj(
                {
                    "status": "success",
                    "share": {"id": "1TestLink"},
                    "files": [{"fs_id": "987", "file_name": "example.mp4"}],
                }
            ),
        ]
        await self.feed.sync_one(*self.folder())
        self.assertEqual(self.feed.items("tera")[0]["id"], vid)
        self.assertEqual(
            self.feed.find(vid)[1], "https://www.terabox.com/sharing/link?surl=TestLink"
        )
        self.assertIn("example.mp4", str(await self.tap("xp:tera")))

    async def test_wrong_identity_and_protected(self):
        self.mock.request.side_effect = [
            tera.failure("not_found", 404),
            tera.obj(
                {
                    "status": "success",
                    "share": {"id": "1Other"},
                    "files": [{"fs_id": "987", "file_name": "other.mp4"}],
                }
            ),
            tera.failure("verification_required", 503),
        ]
        _, msg = await self.dispatch("/explore folder " + tera.LINK)
        self.assertIn("fresh public link", msg["text"])
        self.assertNotIn("secret-message", str(msg))
        self.assertIn("verification", str(await self.tap("xp:refresh:tera")))
        self.assertEqual(self.mock.request.call_count, 3)
        self.assertFalse(self.feed.items("tera"))

    async def test_miniapp_empty_tera(self):
        async with TestClient(TestServer(web.build(self.feed))) as client:
            response = await client.post(
                "/api",
                headers={"X-Telegram-Init-Data": self.auth()},
                json={"action": "feed", "mode": "tera"},
            )
            data = await response.json()
            self.assertEqual(data["items"], [])
            self.assertIn("Add folder", data["empty"])

    async def test_community_post_help(self):
        _, result = await self.dispatch(
            "/dl https://www.youtube.com/post/Ugexample?si=test"
        )
        self.assertIn("community post", result["text"])
        self.media.assert_not_called()

    async def test_retry_only_resolver_not_stream(self):
        with patch.object(xp.tb.aiohttp, "ClientSession") as client:
            session = client.return_value.__aenter__.return_value = MagicMock()
            session.post.side_effect = [
                tera.failure("not_found", 404),
                tera.obj(
                    {
                        "status": "success",
                        "share": {"id": "1TestLink"},
                        "files": [
                            {
                                "fs_id": "987",
                                "file_name": "good.mp4",
                                "size_bytes": len(self.clip),
                            }
                        ],
                    }
                ),
            ]
            session.get.return_value = media.Page(self.clip, "video/mp4")
            method, _ = await self.dispatch("/dl " + tera.LINK)
            self.assertEqual(method, "sendVideo")
            self.assertEqual(
                session.get.call_args.kwargs["params"]["link"],
                "https://www.terabox.com/sharing/link?surl=TestLink",
            )
            session.post.side_effect = None
            session.post.return_value = tera.resolution(len(self.clip))
            session.get.return_value = tera.failure("not_found", 404)
            method, res = await self.dispatch("/dl " + tera.LINK)
            self.assertEqual(session.post.call_count, 3)
            self.assertEqual(session.get.call_count, 2)
            self.assertIn("fresh public link", res["text"])

    async def test_alias_lookup_owner_video(self):
        link = "https://terasharefile.com/s/1TestLink"
        with patch.object(xp.tb.aiohttp, "ClientSession") as client:
            session = client.return_value.__aenter__.return_value = MagicMock()
            session.post.side_effect = [
                tera.failure("not_found", 404),
                tera.obj(
                    {
                        "status": "success",
                        "share": {"id": "1TestLink"},
                        "files": [
                            {
                                "fs_id": "987",
                                "file_name": "test.mp4",
                                "size_bytes": len(self.clip),
                            }
                        ],
                    }
                ),
            ]
            session.get.return_value = media.Page(self.clip, "video/mp4")
            parent = await menu.Menus.ask(self, "xp_video")
            name, _ = await self.dispatch(link, reply_to_message=parent)
            self.assertEqual(name, "sendVideo")
            self.assertEqual(
                session.get.call_args.kwargs["params"]["link"],
                "https://terabox.com/s/1TestLink",
            )
            self.assertNotIn("1TestLink", "".join(self.db.iterdump()))

    async def test_alias_exhaustion(self):
        link = "https://terasharefile.com/s/1TestLink"
        self.mock.request.side_effect = lambda *a, **kw: tera.failure("not_found", 404)
        _, data = await self.dispatch("/explore test " + link)
        self.assertIn("TB-LIST-404", data["text"])
        self.assertNotIn(tera.SECRET, str(data))
        self.assertNotIn(link, str(data))
        self.assertEqual(self.mock.request.call_count, 4)
        self.mock.get.assert_not_called()

    async def test_preview_domain_same_id(self):
        link = "https://terasharefile.com/s/1TestLink"
        self.mock.request.side_effect = [
            tera.failure("not_found", 404),
            tera.failure("not_found", 404),
            tera.obj(
                {
                    "status": "success",
                    "share": {"id": "1TestLink"},
                    "files": [{"file_name": "a.mp4", "fs_id": "12"}],
                }
            ),
        ]
        _, data = await self.dispatch("/explore folder " + link)
        self.assertIn("a.mp4", data["text"])
        self.assertEqual(
            self.mock.request.call_args.kwargs["json"]["link"],
            "https://1024tera.com/s/1TestLink",
        )

    async def test_alias_stop_on_verification(self):
        self.mock.request.side_effect = [
            tera.failure("not_found", 404),
            tera.failure("verification_required", 503),
        ]
        _, data = await self.dispatch(
            "/explore test https://terasharefile.com/s/1TestLink"
        )
        self.assertIn("verification", data["text"])
        self.assertEqual(self.mock.request.call_count, 2)
        self.mock.get.assert_not_called()

    async def test_link_check_stream_error(self):
        self.mock.get.return_value = tera.failure("not_found", 404)
        parent = await menu.Menus.ask(self, "xp_test")
        _, data = await self.dispatch(tera.LINK, reply_to_message=parent)
        self.assertIn("TB-STREAM-404", data["text"])
        self.assertNotIn("secret-message", str(data))
        self.assertNotIn(tera.SECRET, str(data))
        self.assertFalse(self.feed.checking)

    async def test_link_check_range_and_privacy(self):
        page = media.Page(self.clip[:32], "video/mp4", 206)
        page.headers["Content-Range"] = f"bytes 0-31/{len(self.clip)}"
        self.mock.get.return_value = page
        _, data = await self.dispatch("/explore test " + tera.LINK)
        self.assertIn("TB-OK", data["text"])
        self.assertEqual(
            self.mock.get.call_args.kwargs["headers"]["Range"], "bytes=0-31"
        )
        self.assertNotIn("1TestLink", "".join(self.db.iterdump()))
        self.assertFalse(any(n == "sendVideo" for n, _ in self.net.calls))

    async def test_bad_header(self):
        self.mock.get.return_value = media.Page(b"<html>Login</html>", "text/html")
        _, data = await self.dispatch("/explore test " + tera.LINK)
        self.assertIn("TB-FORMAT", data["text"])
        self.assertNotIn("TB-OK", data["text"])

    async def test_multiple_offer_consent(self):
        listing = {
            "status": "success",
            "files": [
                {"file_name": str(i) + ".mp4", "fs_id": str(i)} for i in (17, 18)
            ],
        }
        with patch.object(xp.tb.aiohttp, "ClientSession") as client:
            session = client.return_value.__aenter__.return_value = MagicMock()
            session.post.return_value = tera.obj(listing)
            _, data = await self.dispatch("/dl " + tera.LINK)
            self.assertIn("Add to Explore", str(data))
            self.assertNotIn(tera.LINK, str(data))
            self.assertNotIn("1TestLink", "".join(self.db.iterdump()))
            action = data["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
            await self.tap(action, uid=16)
            self.assertFalse(self.feed.items("tera"))
            self.mock.request.return_value = tera.obj(listing)
            calls = await self.tap(action)
            self.assertEqual(len(self.feed.items("tera")), 2)
            self.assertIn("17.mp4", str(calls))
            self.assertIn("Expired", str(await self.tap(action)))
            self.assertIsNone(self.feed.pending_folder)

    async def test_no_cross_source_on_failed_add(self):
        await self.fill()
        self.mock.request.return_value = tera.failure("cookie_invalid", 502)
        _, data = await self.dispatch("/explore folder " + tera.LINK + "New")
        self.assertIn("Renew", data["text"])
        self.assertNotIn("sample.mp4", data["text"])
        self.assertNotIn("xp:send:", str(data))
        self.assertEqual(len(self.feed.items("tera")), 1)

    async def test_private_check_only(self):
        await self.dispatch("/explore test " + tera.LINK, uid=16)
        await self.tap("pick:ask:xp_test", uid=16)
        self.mock.request.assert_not_called()
        self.mock.get.assert_not_called()

    async def test_expired_offer(self):
        await self.feed.offer_folder(tera.LINK)
        token, _, link = self.feed.pending_folder
        self.feed.pending_folder = (token, 0, link)
        self.assertIn("Expired", str(await self.tap("xp:add:" + token)))
        self.mock.request.assert_not_called()


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
