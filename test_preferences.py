"""Telegram preference prompts, private storage, search and ranking."""

import unittest
import sqlite3
from unittest.mock import patch
import test_bot as t
import job_profile as prefs
import vacancies as v
import job_updates as ju


def make_open(jobs):
    for job in jobs:
        job.apply = "https://ssc.gov.in/apply" if job.govt else "https://jobs.lever.co/company/apply"
        if job.govt:
            job.end = v.today()
    return jobs


class JobChoices(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.c = t.TestBot()
        await self.c.asyncSetUp()
        self.addCleanup(self.c.doCleanups)
        self.addAsyncCleanup(self.c.asyncTearDown)
        self.db = self.c.app.bot_data["db"]
        prefs.save(self.db, 22, 15, None)

    def stored(self, uid=15):
        return self.db.execute(
            "SELECT status,field,edu FROM job_preferences WHERE bot=22 AND uid=?",
            (uid,),
        ).fetchone()

    async def select(self, p, *labels):
        for label in labels:
            _, p = await self.c.tap(self.c.job_button(p, label))
        return p

    async def test_pending_private_query_then_government(self):
        private = [
            v.Job("Store", "Sales Manager", "Patna"),
            v.Job(
                "ABC", "Accountant Trainee", "Patna", body="B.Com. Freshers welcome."
            ),
        ]
        govt = [
            v.Job("Railways", "Technician", govt=True),
            v.Job(
                "BPSC",
                "Assistant Audit Officer",
                govt=True,
                fields={"Qualifications": "B.Com"},
            ),
        ]
        with patch.object(
            v, "search", side_effect=[(make_open(private), [], 1), (make_open(govt), [], 1)]
        ) as req:
            _, intro = await self.c.message("/private Accountant in Patna")
            self.assertIn("permission", intro["text"])
            self.assertIsNone(self.stored())
            review = await self.select(intro, "Haan", "Fresher", "Accounts", "BCom")
            self.assertIn("BCom", review["text"])
            req.assert_not_awaited()
            self.assertIsNone(self.stored())
            p = await self.select(review, "Save")
            self.assertEqual(
                req.await_args.args[2:4], ("private", "Accountant in Patna")
            )
            self.assertEqual(self.stored(), ("fresh", "accounts", "com"))
            self.assertIn("1. Accountant Trainee", p["text"])
            self.assertIn("2. Sales Manager", p["text"])
            self.assertIn("Qualification", p["text"])
            _, p = await self.c.tap("browse:allgovt")
            self.assertIn("1. Assistant Audit Officer", p["text"])
            self.assertIn("2. Technician", p["text"])
            self.assertEqual(req.await_args.args[2:4], ("govt", ""))
            self.assertEqual(req.await_count, 2)
            self.assertEqual(private[0].title, "Sales Manager")

    async def test_browse_skip_and_normal_order(self):
        jobs = [
            v.Job("X", "Clerk", govt=True),
            v.Job("Y", "Finance Officer", govt=True),
        ]
        with patch.object(v, "search", return_value=(make_open(jobs), [], 1)) as req:
            _, intro = await self.c.tap("browse:imports")
            req.assert_not_awaited()
            p = await self.select(intro, "Skip")
            self.assertEqual(req.await_args.args[2:4], ("sr", ""))
            self.assertIn("1. Clerk", p["text"])
            self.assertNotIn("★", p["text"])
            self.assertEqual(self.stored(), (None, None, None))
            _, p = await self.c.message("/private Clerk")
            self.assertEqual(req.await_count, 2)
            _, p = await self.c.message("/jobprofile")
            await self.select(p, "Forget", "Haan")
            self.assertIsNone(self.stored())

    async def test_both_menus_and_delete(self):
        _, p = await self.c.tap("hub:jobs")
        p = await self.select(p, "Haan", "Student", "IT & Software", "BCA", "Save")
        self.assertIn("Government Jobs", str(p))
        self.assertIn("Private Jobs", str(p))
        self.assertNotIn("hub:jobprofile", str(p))
        _, p = await self.c.message("/jobprofile")
        self.assertIn("BCA", p["text"])
        await self.select(p, "Edit", "Haan", "Fresher", "Teaching", "BEd", "Save")
        self.assertEqual(self.stored(), ("fresh", "teach", "bed"))
        _, p = await self.c.tap("hub:jobprofile")
        self.assertNotIn("Edit profile", str(p))
        _, p = await self.c.message("/jobprofile")
        await self.select(p, "Delete", "Haan")
        self.assertIsNone(self.stored())
        _, p = await self.c.message("/govt")
        self.assertIn("permission", p["text"])
        p = await self.select(p, "Skip")
        self.assertIn("browse:sr", str(p))

    async def test_no_answer_reuse_or_cross_user(self):
        _, p = await self.c.message("/jobs")
        first = self.c.job_button(p, "Haan")
        _, foreign = await self.c.tap(first, {**t.USER, "id": 16})
        self.assertIn("expired", foreign["text"])
        self.assertIsNone(self.stored(16))
        _, step = await self.c.tap(first)
        _, expired = await self.c.tap(first)
        self.assertIn("expired", expired["text"])
        _, q = await self.c.message("Private data typed accidentally")
        self.assertIn("buttons", q["text"])
        await self.select(
            step, "Student", "IT & Software", "Back", "Teaching", "Cancel"
        )
        self.assertIsNone(self.stored())
        start = len(self.c.net.calls)
        await self.c.message("/jobprofile", chat=t.INBOX)
        self.assertFalse(any(m=="sendMessage" for m,p in self.c.net.calls[start:]))

    async def test_user_isolation_and_restart(self):
        prefs.save(self.db, 22, 15, ("student", "tech", "bca"))
        _, p = await self.c.say(16, "/jobs")
        self.assertIn("permission", p["text"])
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.db.backup(db)
        prefs.setup(db)
        self.assertEqual(
            db.execute("SELECT uid,field FROM job_preferences").fetchall(),
            [(15, "tech")],
        )

    async def test_resume_actual_location_filter(self):
        import resources

        async def fetch(session, url, **kwargs):
            if "meesho" in url:
                return [
                    {
                        "text": "Sales Intern",
                        "categories": {"location": city},
                        "descriptionPlain": "Fresher",
                        "applyUrl": "https://jobs.lever.co/meesho/" + i + "/apply",
                    }
                    for city, i in (("Patna", "1"), ("Delhi", "2"))
                ]
            raise TimeoutError

        with patch.object(resources, "request", side_effect=fetch) as req:
            _, intro = await self.c.message("/private Sales in Patna")
            req.assert_not_awaited()
            p = await self.select(intro, "Haan", "Student", "Sales", "BBA", "Save")
            self.assertIn("1 match", p["text"])
            self.assertIn("Patna", p["text"])
            self.assertNotIn("Delhi", p["text"])
            self.assertIn("Qualification", p["text"])
            self.assertNotIn("BBA", str(req.await_args_list))
            d = await self.select(p, "1")
            self.assertIn("Apply on website", str(d))

    async def test_cached_qualifications_and_stable_order(self):
        rich = v.Job(
            "Board",
            "Officer",
            detail_url="https://sarkariresult.com.cm/new-job/",
            sections={"Qualifications": "B.Tech"},
        )
        ju.remember(self.db, rich)
        rich.sections = None
        jobs = [v.Job("A", "Other"), v.Job("B", "Other"), rich]
        ranked, reasons = prefs.rank(self.db, jobs, ("any", "any", "tech"))
        self.assertEqual(ranked, [rich, *jobs[:2]])
        self.assertEqual(reasons[0], "Education")
        self.assertIsNone(rich.sections)
        self.assertFalse(rich.can_apply())
        rich.cached = True
        self.assertEqual(prefs.rank(self.db, jobs, ("any", "any", "tech"))[0], jobs)

    async def test_date_of_birth_and_matches(self):
        from datetime import date

        born = prefs.parse_dob("15-08-2000")
        self.assertEqual(born, date(2000, 8, 15))
        self.assertIsNone(prefs.parse_dob("31-02-2000"))
        job = v.Job(
            "Board", "Officer", govt=True, detail_url="x",
            sections={
                "Qualifications": "Bachelor degree in any stream",
                "Age limit": "Minimum 21, Maximum 30 years as on 01/08/2026",
            },
        )
        lines = prefs.checks(job, ("fresh", "any", "com"), born)
        self.assertTrue(all(line.startswith("✅") for line in lines), lines)
        old = prefs.checks(job, ("fresh", "any", "ten"), date(1980, 1, 1))
        self.assertTrue(old[0].startswith("❌"), old)
        self.assertIn("limit 21-30", old[1])
        prefs.save(self.db, 22, 15, ("fresh", "any", "com"))
        prefs.save_dob(self.db, 22, 15, born)
        prefs.save(self.db, 22, 15, None)
        self.assertIsNone(prefs.get_dob(self.db, 22, 15))

    async def test_date_of_birth_typed_in_chat(self):
        prefs.save(self.db, 22, 15, ("fresh", "tech", "com"))
        _, p = await self.c.message("/jobprofile")
        p = await self.select(p, "🎂 Date of birth")
        _, p = await self.c.message("15-08-2000")
        self.assertIn("15-08-2000", p["text"])
        self.assertIsNotNone(prefs.get_dob(self.db, 22, 15))

    async def test_location_first_and_misfits_last(self):
        from datetime import timedelta

        end = v.today() + timedelta(5)

        def job(title, need):
            return v.Job(
                "Board", title, govt=True, end=end, detail_url=title,
                sections={"Qualifications": need},
            )

        jobs = [
            job("Apprentice", "ITI"),
            job("UP Police SI", "Graduate"),
            job("BPSC AEDO", "Graduate"),
        ]
        place = prefs.parse_place("patna, bihar")
        self.assertEqual(place, ("Patna", "Bihar"))
        self.assertIsNone(prefs.parse_place("Narnia"))
        ranked, _ = prefs.rank(self.db, jobs, ("fresh", "any", "com"), None, place)
        self.assertIn("state ki job", prefs.area_line(jobs[2], place)[0])
        self.assertEqual(
            [j.title for j in ranked], ["BPSC AEDO", "UP Police SI", "Apprentice"]
        )

    async def test_location_typed_and_deleted(self):
        prefs.save(self.db, 22, 15, ("fresh", "tech", "com"))
        _, p = await self.c.message("/jobprofile")
        p = await self.select(p, "📍 Location")
        _, p = await self.c.message("Patna, Bihar")
        self.assertIn("Patna, Bihar", p["text"])
        prefs.save(self.db, 22, 15, None)
        self.assertIsNone(prefs.get_place(self.db, 22, 15))

    async def test_documents_checklist(self):
        job = v.Job(
            "Board", "Officer", govt=True, detail_url="x",
            sections={"Qualifications": "A graduate degree"},
        )
        self.assertIn("Graduation", prefs.documents(job))
        self.assertNotIn("ITI", prefs.documents(job))
        with patch.object(v, "search", return_value=(make_open([v.Job("A", "Clerk")]), [], 1)):
            prefs.save(self.db, 22, 15, (None, None, None))
            _, p = await self.c.tap("browse:allprivate")
            p = await self.select(p, "1")
            p = await self.select(p, "Documents")
            self.assertIn("official notification", p["text"])
            p = await self.select(p, "Job details")
            self.assertIn("Clerk", p["text"])

    async def test_search_notice_unchanged(self):
        with patch.object(ju, "sync", return_value=0):
            _, p = await self.c.tap("browse:admit")
            self.assertNotIn("permission", p["text"])
            self.assertIsNone(self.stored())

    async def test_pagination_profile_and_refresh(self):
        rows = [v.Job("A", "Clerk " + str(i)) for i in range(6)] + [
            v.Job("B", "Software Engineer")
        ]
        prefs.save(self.db, 22, 15, ("fresh", "tech", "tech"))
        with patch.object(v, "search", return_value=(make_open(rows), [], 1)):
            _, p = await self.c.tap("browse:allprivate")
            self.assertIn("1. Software Engineer", p["text"])
            p = await self.select(p, "Next")
            self.assertIn("6. Clerk 4", p["text"])
            p = await self.select(p, "Refresh")
            self.assertIn("1. Software Engineer", p["text"])
            old = self.c.job_button(p, "Next")
            _, p = await self.c.message("/jobprofile")
            await self.select(p, "Delete", "Haan")
            _, gone = await self.c.tap(old)
            self.assertIn("expired", gone["text"])
