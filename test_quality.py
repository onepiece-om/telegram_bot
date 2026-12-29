"""Owner quality selection through Telegram's actual routing, with local fixtures."""

import unittest
from pathlib import Path
from unittest.mock import patch
from telegram import Update
from telegram.error import BadRequest

import download
import extras
import test_bot as f
import test_disk_import as disk

GROUP = {"id": -92345, "type": "group", "title": "Regular group"}


class QualityTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = disk.DiskTest.asyncSetUp
    asyncTearDown = disk.DiskTest.asyncTearDown
    dispatch = disk.DiskTest.dispatch

    async def tap(self, value, uid=15, chat=disk.GROUP, **changes):
        msg = {
            **f.BASE,
            "chat": chat,
            "from": f.SELF,
            "text": "Video quality",
            **changes,
        }
        if chat.get("is_forum"):
            msg.update(is_topic_message=True, message_thread_id=7)
        query = {
            "id": "selection",
            "chat_instance": "instance",
            "from": {**f.USER, "id": uid},
            "message": msg,
            "data": "pref:quality:" + value,
        }
        start = len(self.net.calls)
        await self.app.process_update(
            Update.de_json({"update_id": 16, "callback_query": query}, self.app.bot)
        )
        return [(n,p) for n,p in self.net.calls[start:] if not n.startswith("getChat")]

    def selected(self, data, value):
        rows = data["reply_markup"]["inline_keyboard"]
        self.assertEqual([len(row) for row in rows], [2, 2])
        buttons = [b for row in rows for b in row]
        self.assertEqual(
            [b["callback_data"] for b in buttons],
            ["pref:quality:" + s for s in ("360", "480", "720", "1080")],
        )
        self.assertEqual(
            [b["text"] for b in buttons if "✓" in b["text"]], ["✓ " + value + "p"]
        )

    async def test_all_chats_and_topics(self):
        for chat, topic in [
            (f.CHAT, None),

            (disk.GROUP, None),
            (disk.GROUP, 7),
            (disk.GROUP, 405),
        ]:
            for cmd in ["/quality", "/quality@search_test_bot"]:
                start = len(self.net.calls)
                name, data = await self.dispatch(cmd, topic=topic, chat=chat)
                self.assertEqual(sum(n=="sendMessage" for n,_ in self.net.calls[start:]),1)
                self.assertEqual(name, "sendMessage")
                self.assertEqual(data["chat_id"], chat["id"])
                self.assertEqual(data.get("message_thread_id"), topic)
                self.assertFalse(data.get("protect_content"))
                self.selected(data, "480")

    async def test_save_across_chats(self):
        for chat, value in [
            (disk.GROUP, "720"),
            (disk.GROUP, "360"),
            (f.CHAT, "1080"),
            (disk.GROUP, "480"),
        ]:
            calls = await self.tap(value, chat=chat)
            self.assertEqual(
                [n for n, _ in calls], ["answerCallbackQuery", "editMessageText"]
            )
            self.assertIn(value + "p saved", calls[0][1]["text"])
            self.assertEqual(calls[1][1]["chat_id"], chat["id"])
            self.selected(calls[1][1], value)
            self.selected((await self.dispatch("/quality"))[1], value)
            self.selected((await self.dispatch("/quality", topic=8))[1], value)

    async def test_owner_only(self):
        for kwargs in (
            {"uid": 16},
            {"uid": 16, "topic": 7},
            {"sender_chat": GROUP, "topic": 7},
            {"via_bot": f.SELF},
            {"business_connection_id": "b"},
            {
                "forward_origin": {
                    "type": "user",
                    "sender_user": f.USER,
                    "date": 1750000000,
                }
            },
        ):
            start = len(self.net.calls)
            await self.dispatch("/quality 720", **kwargs)
            self.assertFalse([n for n,p in self.net.calls[start:] if not n.startswith("getChat")])
        for kwargs in (
            {"uid": 16},
            {"chat": {**f.CHAT, "id": 16}},
            {"from": f.USER},
            {"date": 0},
        ):
            calls = await self.tap("720", **kwargs)
            self.assertEqual([n for n, _ in calls], ["answerCallbackQuery"], kwargs)
        self.assertEqual(
            self.db.execute(
                "SELECT COUNT(*) FROM fb_choice WHERE kind='quality'"
            ).fetchone()[0],
            0,
        )

    async def test_bad_values_and_repeated_click(self):
        await self.dispatch("/quality@search_test_bot 1080p", topic=7)
        for cmd in ("/quality 2160", "/quality 360 480", "/quality 720pp"):
            self.selected((await self.dispatch(cmd))[1], "1080")
        self.assertEqual(len(await self.tap("240")), 1)
        with patch.object(
            type(self.app.bot),
            "edit_message_text",
            side_effect=BadRequest("Message is not modified"),
        ):
            calls = await self.tap("1080")
            self.assertIn("1080p saved", calls[0][1]["text"])
        self.assertEqual(extras.get(self.db, 15, "quality"), "1080")

    async def test_unrelated_controls_stay_private(self):
        await self.dispatch("/history on", topic=7)
        await self.dispatch("/match", topic=7)
        await self.dispatch("/quality@AnotherBot 720", topic=7)
        results = [p for n,p in self.net.calls if n=="sendMessage"]
        self.assertTrue(results)
        self.assertTrue(all(p["chat_id"]==15 for p in results))
        self.assertEqual(extras.get(self.db, 15, "history"), "on")
        self.assertEqual(extras.get(self.db, 15, "quality"), "Any")

    async def test_downloader_uses_selection_across_chats_and_keeps_public_default(
        self,
    ):
        seen = []

        async def capture(url, folder, owner, note):
            args = download.command(url, folder, owner)
            seen.append((owner, args[args.index("-S") + 1].split(",")[0]))
            path = Path(folder) / "clip.mp4"
            path.write_bytes(b"local fixture")
            return path

        self.media.side_effect = capture
        cmd = "/dl https://www.instagram.com/reel/ExampleClip/"
        with patch.object(download, "public", return_value=True), patch.object(
            download,
            "details",
            return_value={"width": 100, "height": 100, "duration": 1},
        ):
            await self.tap("720")
            await self.dispatch(cmd)
            await self.dispatch("/quality 360")
            await self.dispatch(cmd, topic=7)
            await self.dispatch(cmd[4:], topic=7)
            await self.dispatch(cmd, uid=16)
        self.assertEqual(
            seen,
            [
                (True, "res:720"),
                (True, "res:360"),
                (True, "res:360"),
                (False, "res:480"),
            ],
        )
        self.assertEqual(extras.QUALITY.get(), 480)
