"""Mocked Telegram updates and SQLite persistence for private visitor alerts."""

import asyncio
import os
import sqlite3
import unittest
from unittest.mock import patch

import test_bot as t
import visitors


class VisitorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = t.TestBot()
        with patch.dict(os.environ, {"SUPPORT_USER_ID": ""}):
            await self.client.asyncSetUp()
        self.addCleanup(self.client.doCleanups)
        self.addAsyncCleanup(self.client.asyncTearDown)
        self.app = self.client.app
        self.db = self.app.bot_data["db"]
        await self.client.bind_support()

    def alerts(self):
        return [
            p
            for method, p in self.client.net.calls
            if method == "sendMessage" and p["text"].startswith(visitors.ALERT)
        ]

    async def test_start_repeat_and_owner(self):
        await self.client.say(15, "/start")
        await self.client.say(18, "/start", chat=t.INBOX)
        self.assertIsNone(await visitors.deliver(self.app))
        await self.client.say(12345678, "/start")
        await self.client.say(12345678, "private search text")
        self.assertTrue(await visitors.deliver(self.app))
        self.assertIsNone(await visitors.deliver(self.app))
        (alert,) = self.alerts()
        self.assertEqual(alert["chat_id"], t.INBOX["id"])
        self.assertTrue(alert["protect_content"])
        for value in ["12345678", "Guest", "private search text"]:
            self.assertNotIn(value, str(alert))
        self.assertIn("#1", alert["text"])

    async def test_reopen_and_second_visitor(self):
        await self.client.say(16, "/start")
        self.assertTrue(await visitors.deliver(self.app))
        db2 = sqlite3.connect(":memory:")
        self.db.backup(db2)
        self.app.bot_data["db"] = db2
        try:
            visitors.setup(self.app)
            await self.client.say(16, "/start")
            self.assertIsNone(await visitors.deliver(self.app))
            await self.client.say(17, "hello")
            self.assertTrue(await visitors.deliver(self.app))
            self.assertIn("#2", self.alerts()[-1]["text"])
        finally:
            self.app.bot_data["db"] = self.db
            db2.close()

    async def test_private_button_and_group_checks(self):
        await self.client.press(18, "hub:videos", sid="test")
        self.client.net.group_public = True
        self.assertFalse(await visitors.deliver(self.app))
        self.client.net.group_public = False
        self.client.net.count = 3
        self.assertFalse(await visitors.deliver(self.app))
        self.assertFalse(self.alerts())
        self.client.net.count = 2
        self.assertTrue(await visitors.deliver(self.app))

    async def test_worker(self):
        event = asyncio.Event()
        send = visitors.support.send

        async def watch(*args, **kwargs):
            result = await send(*args, **kwargs)
            event.set()
            return result

        with patch.object(visitors.support, "send", side_effect=watch):
            task = asyncio.create_task(visitors.worker(self.app))
            try:
                await self.client.say(28, "/start")
                await asyncio.wait_for(event.wait(), 2)
                self.assertEqual(len(self.alerts()), 1)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_owner_preview(self):
        _, ack = await self.client.say(15, "/testvisit")
        self.assertIn("Test alert sent", ack["text"])
        self.assertIn("TEST", self.alerts()[0]["text"])
        self.assertIsNone(await visitors.deliver(self.app))
        await self.client.say(16, "/testvisit")
        self.assertEqual(len(self.alerts()), 1)
        self.client.net.group_public = True
        _, ack = await self.client.say(15, "/testvisit")
        self.assertIn("Cannot verify", ack["text"])
        self.assertEqual(len(self.alerts()), 1)
