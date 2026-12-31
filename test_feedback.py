"""Exercise status sends, edits and cleanup against the offline Telegram transport."""
import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import unittest
from telegram.error import TelegramError

import bot_final
import download as dl
import extras
import feedback
import monitor
import owner_access
import song_text
import summary
import test_command_menu as menus
import test_disk_import as disk

LINK = "https://youtu.be/YtTestId012"


class Feedback(unittest.IsolatedAsyncioTestCase):
    dispatch = menus.Menus.dispatch
    tap = menus.Menus.tap
    keys = menus.Menus.keys
    ask = menus.Menus.ask
    asyncTearDown = menus.Menus.asyncTearDown

    async def asyncSetUp(self):
        await menus.Menus.asyncSetUp(self)
        self.enterContext(patch.object(feedback, "DELAY", .012))
        self.enterContext(patch.object(feedback, "INTERVAL", .015))
        self.enterContext(patch.object(dl, "public", return_value=True))
        self.net.calls.clear()

    def notices(self):
        return [p for n, p in self.net.calls if n == "sendMessage"
                and p["text"].startswith("⏳ ")]

    def check(self, expected, chat=15, topic=None):
        self.assertEqual(len(self.notices()), 1, self.net.calls)
        p = self.notices()[0]
        self.assertIn(expected, p["text"])
        self.assertTrue(p["disable_notification"])
        self.assertEqual((p["chat_id"], p.get("message_thread_id")), (chat, topic))
        self.assertNotIn(LINK, p["text"])
        deleted = [v for name, v in self.net.calls if name == "deleteMessage"]
        self.assertEqual(len(deleted), 1)
        self.assertEqual(deleted[0]["chat_id"], chat)
        self.assertNotEqual(deleted[0]["message_id"], 31)

    async def test_fast_owner_and_public(self):
        with patch.object(feedback, "DELAY", 1):
            for uid in (15, 17):
                for command in ("/start", "/help", "/commands", "/dl", "/jobs"):
                    await self.dispatch(command, uid=uid)
            await self.dispatch("/health")
            await self.dispatch("/audio invalid")
        self.assertFalse(self.notices())

    async def test_music_shortcut(self):
        for topic in (None, 7):
            _, p = await self.dispatch("/music "+LINK, topic)
            self.assertTrue({"pick:go:audio", "pick:go:dl", "pick:go:lyrics"} <= set(self.keys(p)))
            self.assertNotIn(LINK, str(p))
        self.net.calls.clear()
        await self.dispatch("/music", uid=16)
        self.assertNotIn("pick:go:audio", str(self.net.calls))
        self.media.assert_not_called()

    async def test_generic_command(self):
        async def slow(update, ctx, *args):
            await asyncio.sleep(.06)
            await update.effective_message.reply_text("Finished")
        with patch.object(bot_final, "run_search", slow):
            _, p = await self.dispatch("/movies title", uid=16)
            self.assertEqual(p["text"], "Finished")
        self.check("Working on it", 16)

    async def test_button_to_command_one_status(self):
        async def slow(update, ctx, *args):
            await asyncio.sleep(.06)
            await update.reply_text("Finished")
        with patch.object(owner_access, "screen", slow):
            await self.tap("pick:go:screen")
        self.check("Working on it")

    async def test_job_search_existing_response(self):
        async def search(update, ctx, *args, **kw):
            await update.effective_message.reply_text("Finding jobs…")
            await asyncio.sleep(.06)
        with patch.object(bot_final.job_ui, "run", search):
            await self.dispatch("/govt sample")
        self.assertIn("Finding jobs…", str(self.net.calls))
        self.assertFalse(self.notices())

    async def test_audio_prompt_in_owner_topic(self):
        prompt = await self.ask("audio", 7)
        self.net.calls.clear()
        async def slow(*args):
            await asyncio.sleep(.06)
            raise dl.Failed("bad file")
        self.direct.side_effect = slow
        _, p = await self.dispatch(LINK, topic=7, reply_to_message=prompt)
        self.assertIn("Could not extract audio", p["text"])
        self.check("Preparing audio", disk.GROUP["id"], 7)

    async def test_lyrics(self):
        async def slow(*args):
            await asyncio.sleep(.06)
            return [(10, "Demo", "Artist", "Fixture text")]
        with patch.object(song_text, "lookup", slow):
            _, p = await self.dispatch("/lyrics "+LINK)
        self.assertEqual(p["text"], "Fixture text")
        self.check("Looking up lyrics")

    async def test_summary_same_message(self):
        async def direct(session, url, folder):
            await asyncio.sleep(.06)
            out = Path(folder) / "demo.mp4"
            out.write_bytes(b"demo")
            return out
        async def summarize(session, path, change, lang):
            await change("Writing summary…")
            await asyncio.sleep(.06)
            return "Done"
        self.direct.side_effect = direct
        with patch.object(summary, "KEY", "offline"), patch.object(summary, "ask", summarize):
            _, p = await self.dispatch("/summary "+LINK)
        self.check("Preparing summary")
        self.assertEqual(p["text"], "Done")
        edits = [p for n,p in self.net.calls if n=="editMessageText"]
        self.assertEqual([p["text"] for p in edits], ["⏳ Writing summary…"])
        self.assertEqual(edits[0]["message_id"], self.net.calls[-1][1]["message_id"])

    async def test_queued_video_public(self):
        async def failed(*args):
            await asyncio.sleep(.06)
            raise dl.Failed("offline")
        self.media.side_effect = failed
        lock = asyncio.Lock()
        await lock.acquire()
        with patch.object(dl, "BUSY", lock), patch.object(dl, "resolve", return_value=LINK):
            asyncio.get_running_loop().call_later(.07, lock.release)
            await self.dispatch("/dl " + LINK, uid=18)
        self.check("queued", 18)
        edits = [p["text"] for n,p in self.net.calls if n=="editMessageText"]
        self.assertEqual(edits, ["⏳ Downloading video…"])
        self.assertEqual(self.app.bot_data["video_work"], [])

    async def test_detailed_video(self):
        async def attempt(*args):
            monitor.progress(33, 100)
            await asyncio.sleep(.06)
        extras.put(self.db,15,"progress","on")
        with patch.object(dl, "attempt_video", attempt):
            await self.dispatch("/dl "+LINK)
        self.check("33%")
        self.assertIn("YouTube",self.notices()[0]["text"])

    async def test_blocked_group(self):
        with patch.object(feedback, "DELAY", 0):
            await self.dispatch("/audio "+LINK, topic=7, uid=19)
            await self.tap("pick:go:health", topic=7, uid=19)
        self.assertFalse(self.notices())
        self.direct.assert_not_called()

    async def test_failed_notification_does_not_block(self):
        async def get(*args):
            await asyncio.sleep(.06)
            return []
        real = self.net.do_request
        async def fail(url, method, request_data=None, **kw):
            if url.endswith("/sendMessage") and request_data.parameters["text"].startswith("⏳"):
                raise TelegramError("status failed")
            return await real(url, method, request_data, **kw)
        with patch.object(song_text, "lookup", get), patch.object(self.net, "do_request", fail):
            _, p = await self.dispatch("/lyrics "+LINK)
        self.assertIn("nahi mile", p["text"])

    async def test_in_flight_cleanup(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def sending(**kw):
            entered.set()
            await release.wait()
            return NS(message_id=125)
        bot = NS(send_message=sending, delete_message=AsyncMock())
        state = feedback.Status(bot, 15, None, 1)
        state.launch()
        await asyncio.wait_for(entered.wait(), 1)
        release.set()
        await state.finish()
        bot.delete_message.assert_awaited_once_with(chat_id=15,message_id=125)

    async def test_cancelled_job(self):
        async def stop(*args):
            await asyncio.sleep(.06)
            raise asyncio.CancelledError
        with patch.object(song_text, "lookup", stop), self.assertRaises(asyncio.CancelledError):
            await self.dispatch("/lyrics "+LINK)
        self.assertFalse(self.app.bot_data.get("song_busy"))
        self.check("Looking up lyrics")
