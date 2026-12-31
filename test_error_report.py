import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from telegram.error import TelegramError

import error_report


class Report(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(bot=SimpleNamespace(id=1, send_message=AsyncMock()),
                                   bot_data={"db": sqlite3.connect(":memory:")})

    async def test_silent_until_bound_and_after_off(self):
        await error_report.send(self.ctx, "YouTube", "x")
        error_report.bind(self.ctx.bot_data, 1, -100)
        error_report.bind(self.ctx.bot_data, 1, None)
        await error_report.send(self.ctx, "YouTube", "x")
        self.ctx.bot.send_message.assert_not_awaited()

    async def test_hides_links_and_skips_repeats(self):
        error_report.bind(self.ctx.bot_data, 1, -100)
        for _ in range(3):
            await error_report.send(self.ctx, "YouTube", "failed https://youtu.be/secret")
        self.ctx.bot.send_message.assert_awaited_once()
        sent = self.ctx.bot.send_message.await_args.kwargs
        self.assertEqual(sent["chat_id"], -100)
        self.assertNotIn("secret", sent["text"])

    async def test_hourly_cap_and_telegram_failure(self):
        error_report.bind(self.ctx.bot_data, 1, -100)
        self.ctx.bot.send_message.side_effect = TelegramError("no")
        for i in range(30):
            await error_report.send(self.ctx, "YouTube", f"error {i}")
        self.assertEqual(self.ctx.bot.send_message.await_count, error_report.HOURLY)
