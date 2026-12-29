"""Exercise the real dispatcher and inline keyboards with a fake Telegram network."""

import unittest
from unittest.mock import patch
from telegram import Update
import bot_final
import channel
import command_menu as cm
import download
import extras
import test_bot as f
import test_disk_import as disk


class Menus(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = disk.DiskTest.asyncSetUp
    asyncTearDown = disk.DiskTest.asyncTearDown
    dispatch = disk.DiskTest.dispatch

    async def tap(self, data, uid=15, topic=None, **kw):
        msg = {
            **f.BASE,
            "chat": disk.GROUP if topic else {**f.CHAT, "id": uid},
            "from": f.SELF,
            "text": "Menu",
            **kw,
        }
        if topic:
            msg.update(is_topic_message=True, message_thread_id=topic)
        q = {
            "id": "a",
            "data": data,
            "from": {**f.USER, "id": uid},
            "chat_instance": "c",
            "message": msg,
        }
        start = len(self.net.calls)
        await self.app.process_update(
            Update.de_json({"update_id": 17, "callback_query": q}, self.app.bot)
        )
        while self.bg:
            await self.bg.pop(0)
        return self.net.calls[start:]

    def keys(self, data):
        rows = data["reply_markup"]["inline_keyboard"]
        self.assertTrue(rows)
        buttons = [b for row in rows for b in row]
        for b in buttons:
            self.assertTrue(b["text"])
            self.assertLessEqual(len(b.get("callback_data", "").encode()), 64)
        return [b.get("callback_data") for b in buttons]

    async def test_public_commands_and_aliases(self):
        for cmd in (
            list(bot_final.COMMANDS)
            + list(bot_final.ALIASES)
            + ["saved", "match", "jobfilters", "alerts", "dl", "commands", "caption"]
        ):
            with self.subTest(cmd=cmd):
                if cmd == "chat":
                    continue
                start = len(self.net.calls)
                _, p = await self.dispatch("/" + cmd, uid=16)
                self.assertGreater(len(self.net.calls), start)
                self.keys(p)
        for cmd in ("chat", "exit"):
            self.keys((await self.dispatch("/" + cmd, uid=16))[1])

    async def test_categories_wait_for_choice(self):
        with patch.object(bot_final, "run_search") as search:
            for k in cm.CAT:
                _, p = await self.dispatch("/" + k + "@search_test_bot")
                kind = "all" if k == "find" else k
                self.assertIn("cat:" + kind, self.keys(p))
                self.assertIn("pick:ask:" + kind, self.keys(p))
            search.assert_not_awaited()
            await self.tap("cat:online")
            self.assertEqual(search.await_args.args[2], "online")
            await self.dispatch("/movie Example")
            self.assertEqual(search.await_args.args[2:], ("movies", "Example"))

    async def test_owner_and_admin_commands(self):
        with patch.object(channel, "ADMINS", {15}):
            for cmd in (*cm.OWNER, *cm.ADMIN, "announce", "testvisit", "support"):
                with self.subTest(cmd=cmd):
                    if cmd == "group":
                        continue  # Group shortcut binding and failure cases have dedicated tests.
                    before = len(self.net.calls)
                    _, p = await self.dispatch("/" + cmd)
                    self.assertGreater(len(self.net.calls), before)
                    self.keys(p)
            _, p = await self.dispatch("/commands")
            self.assertIn("pick:page:admin", self.keys(p))
            self.assertIn("pick:page:owner", self.keys(p))
            self.assertNotIn("preview", self.app.bot_data)
            self.assertFalse(self.db.execute("SELECT * FROM chat_bans").fetchall())

    async def test_roles_and_forged_buttons(self):
        _, p = await self.dispatch("/commands", uid=16)
        self.assertNotIn("owner", str(p))
        self.assertNotIn("admin", str(p))
        for action in (
            "page:owner",
            "page:admin",
            "ask:audio",
            "ask:broadcast",
            "go:backup",
            "go:errors",
            "auto:on",
            "go:ban",
            "go:dashboard",
            "go:dl other",
            "ask:payrefund",
        ):
            calls = await self.tap("pick:" + action, uid=16)
            self.assertEqual(calls[-1][0], "answerCallbackQuery")
            self.assertIn("Unavailable", calls[-1][1]["text"])
        self.assertFalse(download.is_download_topic(self.db, 16, 0))
        calls = await self.tap("pick:go:dashboard", topic=7, uid=16)
        self.assertFalse(any(n == "sendMessage" for n, _ in calls))
        self.assertIn(
            "Unavailable",
            (await self.tap("pick:page:owner", **{"from": f.USER}))[-1][1]["text"],
        )
        _, p = (await self.tap("pick:go:quality"))[-1]
        self.assertIn("pref:quality:720", self.keys(p))
        _, p = (await self.tap("pick:go:jobs", uid=16))[-1]
        self.keys(p)

    async def ask(self, kind, topic=None, uid=15):
        calls = await self.tap("pick:ask:" + kind, uid=uid, topic=topic)
        name, p = calls[-1]
        self.assertEqual(name, "sendMessage")
        self.assertTrue(p["reply_markup"]["force_reply"])
        self.assertEqual(p.get("message_thread_id"), topic)
        return {
            **f.BASE,
            "message_id": 31 + len(self.net.calls),
            "from": f.SELF,
            "text": p["text"],
            "chat": disk.GROUP if topic else {**f.CHAT, "id": uid},
        }

    async def test_topic_video_and_cancel(self):
        self.assertIn(
            "pick:ask:audio", self.keys((await self.dispatch("/audio", 7))[1])
        )
        self.assertIn(
            "pick:ask:hindi", self.keys((await self.dispatch("/summary", 7))[1])
        )
        self.assertIn(
            "pick:ask:lyrics", self.keys((await self.dispatch("/lyrics", 7))[1])
        )
        self.assertIn(
            "pick:ask:reels", self.keys((await self.dispatch("/reels", 7))[1])
        )
        link = "https://example.com/clip.mp4"
        with patch.object(download, "public", return_value=True), patch.object(
            extras, "audio_job"
        ) as job:
            reply = await self.ask("audio", 7)
            await self.dispatch(link, 8, reply_to_message=reply)
            await self.dispatch(link, 7, 16, reply_to_message=reply)
            job.assert_not_awaited()
            await self.dispatch(link, 7, reply_to_message=reply)
            self.assertEqual(job.await_args.args[2], {"message_thread_id": 7})
            await self.dispatch(link, 7, reply_to_message=reply)
            reply = await self.ask("audio", 7)
            await self.dispatch("/cancel", 7)
            await self.dispatch(link, 7, reply_to_message=reply)
            job.assert_awaited_once()

    async def test_selection_and_replies(self):
        with patch.object(bot_final, "run_search") as search:
            prompt = await self.ask("docs", uid=16)
            await self.dispatch("Space", uid=16, reply_to_message=prompt)
            self.assertEqual(search.await_args.args[2:], ("docs", "Space"))
        prompt = await self.ask("broadcast")
        _, p = await self.dispatch("My announcement", reply_to_message=prompt)
        self.assertIn("Preview", p["text"])
        self.assertTrue(self.keys(p)[0].startswith("cast:send:"))
        with patch.object(download, "start") as start:
            prompt = await self.ask("dl", uid=16)
            await self.dispatch("off", uid=16, reply_to_message=prompt)
            start.assert_not_awaited()
            prompt = await self.ask("dl", uid=16)
            await self.dispatch(
                "https://example.com/file.mp4", uid=16, reply_to_message=prompt
            )
            self.assertEqual(start.await_args.args[0].effective_user.id, 16)
            self.assertEqual(
                start.await_args.args[0].message.text,
                "/dl https://example.com/file.mp4",
            )

    async def test_auto_toggle_and_recheck(self):
        _, p = await self.dispatch("/dl", topic=7)
        self.assertIn("pick:auto:on", self.keys(p))
        self.assertFalse(download.is_download_topic(self.db, disk.GROUP["id"], 7))
        _, p = (await self.tap("pick:auto:on", topic=7))[-1]
        self.assertIn("pick:auto:off", self.keys(p))
        self.assertTrue(download.is_download_topic(self.db, disk.GROUP["id"], 7))
        await self.tap("pick:auto:off", topic=7)
        self.assertFalse(download.is_download_topic(self.db, disk.GROUP["id"], 7))
        self.net.count = 3
        await self.tap("pick:auto:on", topic=7)
        self.assertFalse(download.is_download_topic(self.db, disk.GROUP["id"], 7))
