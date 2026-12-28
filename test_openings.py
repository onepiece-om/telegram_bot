"""Current-only search regressions with local Telegram and website fixtures."""

from dataclasses import replace
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import openings
import sarkari
import test_bot
import vacancies as v


def board():
    return v.Job(
        "SSC",
        "Assistant recruitment",
        govt=True,
        start=v.today(),
        end=v.today(),
        apply="https://ssc.gov.in/apply",
    )


class Windows(unittest.IsolatedAsyncioTestCase):
    def test_boundaries_and_notices(self):
        j = board()
        self.assertTrue(openings.active(j))
        for change in [
            dict(
                title="Combined Graduate Level Examination, 2025: Sample Option-cum-Preference Form"
            ),
            dict(
                title="Combined Graduate Level Examination, 2025: Important Notice regarding Option"
            ),
            dict(title="Clerk answer key"),
            dict(kind="admit"),
            dict(cached=True),
            dict(reference_date=v.today()),
            dict(upcoming=True),
            dict(end=None),
            dict(apply="", pdf="https://ssc.gov.in/notice.pdf"),
            dict(start=v.today() + timedelta(days=1)),
            dict(end=v.today() - timedelta(days=1)),
            dict(closes_at=datetime.now(v.IST) - timedelta(seconds=1)),
        ]:
            with self.subTest(change=change):
                self.assertFalse(openings.active(replace(j, **change)))

    def test_rolling_private_jobs(self):
        url = "https://jobs.lever.co/a/1/apply"
        j = v.Job("Firm", "Analyst", apply=url)
        self.assertTrue(openings.active(j))
        self.assertFalse(openings.active(replace(j, apply="")))
        self.assertFalse(
            openings.active(replace(j, posted=v.today() + timedelta(days=1)))
        )
        self.assertFalse(openings.active(replace(j, title="Future opportunities")))
        rows = v.private_rows(
            "meesho",
            [
                {"text": "Accounts", "descriptionPlain": txt, "applyUrl": url}
                for txt in (
                    "Applications are closed",
                    "Applications open on 31 December 2099",
                    "Apply by 12 October 2000",
                    "Apply now",
                )
            ],
        )
        self.assertEqual([x.body for x in rows if openings.active(x)], ["Apply now"])

    async def test_detail_beats_index_and_keeps_order(self):
        cache = {}
        jobs = [
            v.Job(
                "Sarkari Result",
                "Clerk Online Form",
                govt=True,
                detail_url="https://sarkariresult.com.cm/job-" + s + "/",
                end=v.today(),
            )
            for s in ("first", "later", "failed", "ended", "last")
        ]

        async def page(session, url):
            if "failed" in url:
                raise TimeoutError
            start = v.today() + timedelta(days=1 if "later" in url else -4)
            end = v.today() + timedelta(days=-1 if "ended" in url else 4)
            return f"<h4>Important Dates</h4><li>Start Date: {start:%d %B %Y}</li><li>Last Date: {end:%d %B %Y}</li>"

        with patch.object(sarkari, "page", side_effect=page) as req:
            for _ in range(2):
                kept, incomplete = await openings.current(None, cache, jobs)
                self.assertTrue(incomplete)
                self.assertEqual(
                    [j.detail_url for j in kept],
                    [jobs[0].detail_url, jobs[-1].detail_url],
                )
            self.assertEqual(req.await_count, 5)
        self.assertIsNone(jobs[0].sections)

    async def test_ibps_check_before_listing(self):
        j = v.Job(
            "IBPS", "Bank Clerk", govt=True, apply="https://ibpsreg.ibps.in/application"
        )

        async def read(session, job):
            job.registration_checked = True
            job.end = v.today()

        with patch.object(v, "registration_dates", side_effect=read):
            hits, _ = await openings.current(None, {}, [j])
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0].can_apply())

    async def test_saved_preferences_and_crossing_midnight(self):
        c = test_bot.TestBot()
        await c.asyncSetUp()
        self.addCleanup(c.doCleanups)
        self.addAsyncCleanup(c.asyncTearDown)
        from job_profile import save

        save(c.app.bot_data["db"], 22, 15, ("fresh", "accounts", "com"))
        j = board()
        with patch.object(
            v,
            "search",
            return_value=([replace(j, apply="", title="Old notice"), j], [], 1),
        ):
            for menu in ("hub:jobs", "hub:govt", "hub:private"):
                _, p = await c.tap(menu)
                self.assertNotIn("jobprofile", str(p))
            _, p = await c.tap("browse:allgovt")
            self.assertIn("1 match", p["text"])
            self.assertNotIn("Old notice", p["text"])
            self.assertNotIn("jobprofile", str(p))
            with patch.object(v, "today", return_value=v.today() + timedelta(days=1)):
                _, p = await c.tap(c.job_button(p, "1"))
                self.assertNotIn("Apply on website", str(p))
                self.assertNotIn(j.title, str(p))
                self.assertIn("No match", p["text"])
