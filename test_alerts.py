import sqlite3
import unittest
from unittest.mock import AsyncMock

import alerts
import chat_safety

NOON = 1_800_000_000 - (1_800_000_000 % 86400) + 23400  # 12:00 IST


class Alerts(unittest.IsolatedAsyncioTestCase):
    def add(self, url):
        self.db.execute(
            "INSERT INTO fb_notices(provider,kind,url,title,seen) VALUES ('x','job',?,?,1)",
            (url, "Job " + url),
        )

    async def test_only_new_jobs_once_a_day_and_off_respected(self):
        self.db = sqlite3.connect(":memory:")
        chat_safety.create(self.db)
        alerts.setup(self.db)
        with self.db:
            self.db.execute(
                "CREATE TABLE fb_notices(provider,kind,url,title,region,opened,deadline,posted,facts,seen)"
            )
        self.db.execute("INSERT INTO alert_users VALUES (1,0),(2,1)")
        bot = AsyncMock()
        self.add("old")
        await alerts.new_jobs(bot, self.db, NOON)
        bot.send_message.assert_not_awaited()
        self.add("new")
        await alerts.new_jobs(bot, self.db, NOON + 1800)
        self.assertEqual(bot.send_message.await_count, 1)
        self.assertIn("Job new", bot.send_message.await_args.kwargs["text"])
        self.add("later")
        await alerts.new_jobs(bot, self.db, NOON + 3600)
        self.assertEqual(bot.send_message.await_count, 1)


if __name__ == "__main__":
    unittest.main()
