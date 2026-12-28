import sqlite3, unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace as NS
from datetime import timedelta
import alerts, career, chat_safety, job_profile, job_updates, vacancies as v, openings


class Alerts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        chat_safety.create(db)
        job_profile.setup(db)
        job_updates.setup(db)
        alerts.setup(db)
        self.bot = AsyncMock()
        self.bot.id = 22
        self.app = NS(bot=self.bot, bot_data={"db": db})
        self.now = v.datetime.now(v.IST).replace(hour=12)
        self.job = v.Job(
            "Sample",
            "Demo Engineer",
            "Patna",
            apply="https://boards.greenhouse.io/example/112",
            end=v.today() + timedelta(days=1),
        )

    async def test_only_new_jobs_once_a_day_and_off_respected(self):
        db = self.db
        from dataclasses import replace

        self.assertFalse(career.opt(db, 1, "jobs"))
        jobs = [
            self.job,
            replace(self.job, title="expired", end=v.today() - timedelta(days=1)),
            replace(self.job, title="unconfirmed", apply=""),
        ]
        with patch.object(
            career, "current", return_value=[j for j in jobs if openings.active(j)]
        ):
            await career.daily(self.app, self.now)
            self.bot.send_message.assert_not_called()
            db.execute("INSERT INTO fb_opt VALUES(1,'jobs'),(2,'news')")
            await career.daily(self.app, self.now)
            await career.daily(self.app, self.now)
            await career.daily(self.app, self.now + timedelta(days=1))
        self.bot.send_message.assert_awaited_once()
        p = self.bot.send_message.await_args.kwargs
        self.assertEqual(p["chat_id"], 1)
        self.assertIn("Demo Engineer", p["text"])
        self.assertNotIn("expired", p["text"])
        self.assertNotIn("unconfirmed", p["text"])

    async def test_deadlines_and_opt_out(self):
        self.db.execute("INSERT INTO fb_opt VALUES(1,'due'),(2,'due')")
        career.save(self.db, 1, self.job)
        with patch.object(career, "current", return_value=[self.job]):
            await career.daily(self.app, self.now)
            await career.daily(self.app, self.now)
        self.bot.send_message.assert_awaited_once()
        self.assertIn("closing", self.bot.send_message.await_args.kwargs["text"])
        self.assertEqual(
            await alerts.broadcast(
                self.bot, self.db, [1, 2], "news", None, kind="news"
            ),
            0,
        )

    async def test_match(self):
        self.job.fields["Pay"] = "INR 360000 – 720000 annually"
        self.assertTrue(career.accepts(self.job, (25000, "any", "Patna")))
        self.assertFalse(career.accepts(self.job, (31000, "any", "Patna")))
        self.assertFalse(career.accepts(self.job, (0, "fresher", "Patna")))
        self.assertFalse(career.accepts(self.job, (0, "any", "Delhi")))
        self.assertIn("Saved", career.save(self.db, 1, self.job))
        self.job.cached = True
        self.assertNotIn("Saved", career.save(self.db, 1, self.job))
