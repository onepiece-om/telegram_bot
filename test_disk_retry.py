import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
from urllib.parse import parse_qs, urlsplit
from telegram import Update
from telegram.error import Forbidden
import test_disk_import as old
import test_bot as f
import disk_request as req
import disk_import as di
import download as dl


class Retry(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = old.DiskTest.asyncSetUp
    asyncTearDown = old.DiskTest.asyncTearDown
    dispatch = old.DiskTest.dispatch
    prompt = old.DiskTest.prompt

    async def test_no_send_on_paste_and_repeat(self):
        p = await self.prompt(7)
        link = self.net.calls[-1][1]["reply_markup"]["inline_keyboard"][1][0]["url"]
        self.assertEqual(parse_qs(urlsplit(link).query)["text"], [old.URL])
        before = len(self.net.calls)
        await self.dispatch(old.URL, topic=7)
        self.assertEqual(self.net.calls[-1][0], "editMessageText")
        self.assertEqual(self.net.calls[-1][1]["message_id"], p["message_id"])
        self.assertFalse(
            any(name == "sendMessage" for name, _ in self.net.calls[before:])
        )
        self.assertFalse(
            any(args.get("chat_id") == "@" + req.TARGET for _, args in self.net.calls)
        )
        _, ack = await self.dispatch(topic=7, reply_to_message=p, video=f.VIDEO)
        self.assertIn("Linked", ack["text"])

    async def test_previous_install(self):
        p = await self.prompt()
        p["text"] = di.LEGACY_PROMPT + "\nNo direct video found."
        await self.dispatch(old.URL)
        _, ack = await self.dispatch(reply_to_message=p, video=f.VIDEO)
        self.assertIn("Linked", ack["text"])

    async def click(self, p, user=15):
        q = {
            "id": "q",
            "chat_instance": "x",
            "data": req.BUTTON,
            "from": {**f.USER, "id": user},
            "message": p,
        }
        await self.app.process_update(
            Update.de_json({"update_id": 9, "callback_query": q}, self.app.bot)
        )

    async def test_owner_only_once_and_matching_reply(self):
        actor = {"id": 77, "username": req.TARGET, "first_name": "Stub", "is_bot": True}
        chat = {"id": 77, "type": "private", "username": req.TARGET}
        with patch.object(req, "enabled", return_value=True):
            p = await self.prompt()
            p["reply_markup"] = self.net.calls[-1][1]["reply_markup"]
            with patch.object(
                type(self.app.bot), "send_message", new_callable=AsyncMock
            ) as ask:
                ask.return_value = NS(message_id=56, chat=NS(**chat))
                await self.click(p, 88)
                ask.assert_not_called()
                await self.click(p)
                await self.click(p)
                ask.assert_awaited_once()
                self.assertEqual(ask.await_args.kwargs["chat_id"], "@" + req.TARGET)
                self.assertEqual(ask.await_args.kwargs["text"], old.URL)
            reply = {
                **f.BASE,
                "from": f.SELF,
                "text": old.URL,
                "chat": chat,
                "message_id": 56,
            }
            item = {
                **f.BASE,
                "from": actor,
                "chat": chat,
                "reply_to_message": reply,
                "video": f.VIDEO,
                "caption": "untrusted",
            }
            for fields in [
                {"from": {**actor, "id": 75}},
                {"reply_to_message": {**reply, "message_id": 57}},
                {"has_protected_content": True},
                {"reply_to_message": None},
                {},
                {},
            ]:
                await self.app.process_update(
                    Update.de_json(
                        {"update_id": 10, "message": {**item, **fields}}, self.app.bot
                    )
                )
                if fields:
                    self.assertIn("dw_wait", self.ctx.bot_data)
            delivered = [args for name, args in self.net.calls if name == "sendVideo"]
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["chat_id"], 15)
            self.assertNotIn("untrusted", str(delivered))
            self.assertNotIn("dw_wait", self.ctx.bot_data)
            self.assertEqual(
                self.db.execute("SELECT count(*) FROM dl_expire").fetchone()[0], 1
            )

    async def test_rejected_once_no_retry(self):
        with patch.object(req, "enabled", return_value=True):
            p = await self.prompt()
            p["reply_markup"] = self.net.calls[-1][1]["reply_markup"]
            with patch.object(
                type(self.app.bot), "send_message", new_callable=AsyncMock
            ) as ask:
                ask.side_effect = Forbidden("no")
                await self.click(p)
                self.assertTrue(
                    any(
                        n == "editMessageText" and "No automatic retry" in a["text"]
                        for n, a in self.net.calls
                    )
                )
                await self.click(p)
                ask.assert_awaited_once()

    async def test_expired(self):
        p = await self.prompt()
        record = (15, {}, p["message_id"], di.digest(old.URL), old.URL, 15)
        self.ctx.bot_data["dw_wait"] = (77, 33, 0, record)
        await req.timeout(self.ctx)
        self.assertNotIn("dw_wait", self.ctx.bot_data)
        self.assertIn("No matching", self.net.calls[-1][1]["text"])

    def test_media_metadata(self):
        def detect(markup):
            hints = {}
            dl.embedded_url(old.URL, markup, False, hints)
            return hints.get("download")

        tag = '<meta property="og:video" content="/film.mp4">'
        self.assertEqual(detect(tag), "https://www.diskwala.com/film.mp4")
        self.assertIsNone(detect(tag + '<link rel="enclosure" href="/another.mp4">'))
        self.assertIsNone(
            detect('<meta property="og:video" content="https://tracker.invalid/a.mp4">')
        )
        self.assertIsNone(
            detect('<iframe src="https://youtube.com/embed/tutorial"></iframe>')
        )
