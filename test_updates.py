"""No real network, user data or bot credentials."""

import sqlite3
import unittest
from datetime import date, datetime
from unittest.mock import patch

import job_ui
import job_updates as ju
import sarkari as sr
import test_bot as t
import vacancies as v

SAMPLE = """🔥 MPPSC Pre Recruitment 2027
Start date : 20 December 2026
Last date : 15 January 2027
Total : 397 Posts
Join us on Instagram
https://sarkariresult.com.cm/mppsc-pre-2027/
https://www.instagram.com/ad/"""
TODAY = date(2026, 12, 25)
CHANNEL = {**t.CHANNEL, "username": ju.HANDLE}
NOW = int(datetime(2026, 12, 25, 12, tzinfo=v.IST).timestamp())
JOB = (
    '<li><a href="/mppsc-pre-2027/">MPPSC Pre Online Form 2027</a>15 January 2027</li>'
)
HOME = """<a href="/bpsc-exam-2026/">BPSC Exam Date 2026</a>
<a href="/rrb-result-2026/">RRB Group D Result 2026</a>
<a href="/rrb-key-2026/">RRB Group D Answer Key 2026</a>
<a href="/rrb-admit-2026/">Railway RRB Group D Admit Card 2026</a>
<a href="https://example.org/rrb-result-2026/">Other exam result 2026</a>"""
INFO = """<h1>MPPSC Pre Recruitment 2027</h1>
<h3>Important Dates</h3><li>Start date: 20 December 2026</li><li>Last date: 15 January 2027</li>
<h4>Age limit</h4><p>21 years</p><h4>Application fee</h4><p>Test fee</p>
<h4>Eligibility criteria</h4><p>Test qualification</p><h4>Mode of Selection</h4><p>Test stages</p>
<a href="https://www.mponline.gov.in/">Apply online</a>"""


class FeedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        today = patch.object(v, "today", return_value=TODAY)
        today.start()
        self.addCleanup(today.stop)
        self.client = t.TestBot()
        await self.client.asyncSetUp()
        self.addCleanup(self.client.doCleanups)
        self.addAsyncCleanup(self.client.asyncTearDown)
        self.data = self.client.app.bot_data
        self.data["support_owner"] = t.USER["id"]
        self.db = self.data["db"]

    async def forward(self, uid=15):
        _, r = await self.client.send(
            message={
                **t.BASE,
                "from": {**t.USER, "id": uid},
                "chat": {**t.CHAT, "id": uid},
                "text": SAMPLE,
                "forward_origin": {
                    "type": "channel",
                    "date": NOW,
                    "chat": CHANNEL,
                    "message_id": 91,
                },
            }
        )
        return r["text"]

    async def test_owner_import_and_website_failure(self):
        self.assertIn("Only the owner", await self.forward(16))
        self.assertFalse(ju.stored(self.db, "job"))
        self.assertIn("Updated", await self.forward())
        await self.forward()
        self.assertEqual(len(ju.stored(self.db, "job")), 1)
        with patch.object(sr, "page", side_effect=TimeoutError):
            _, p = await self.client.message("/govt MPPSC")
            self.assertIn("1 match", p["text"])
            _, detail = await self.client.tap(self.client.job_button(p, "1"))
            self.assertIn("397", detail["text"])
            self.assertIn("15 Jan 2027", detail["text"])
            self.assertNotIn("Instagram", str(detail))
            self.assertNotIn("url", str(detail["reply_markup"]))
            self.assertIn("Try again", str(detail))

    async def test_edited_channel_caption(self):
        m = {**t.POST, "date": NOW, "chat": CHANNEL, "caption": SAMPLE}
        await self.client.send(channel_post=m)
        await self.client.send(
            edited_channel_post={
                **m,
                "caption": SAMPLE.replace("397", "398"),
                "edit_date": NOW + 60,
            }
        )
        rows = ju.stored(self.db, "job")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].fields["Total posts"], "398")
        with patch.object(sr, "page", side_effect=TimeoutError):
            _, p = await self.client.tap("browse:imports")
        self.assertIn("MPPSC", p["text"])

    async def test_categories_and_duplicate_urls(self):
        await self.forward()

        async def page(session, url):
            return {sr.HOME: HOME, sr.INDEX: JOB}.get(
                url, "<h2>Important Dates</h2><li>Exam date 12 December 2026</li>"
            )

        with patch.object(sr, "page", side_effect=page):
            self.assertEqual(await ju.sync(None, self.db, self.data["feed_cache"]), 5)
            for name, phrase in (
                ("keys", "Answer Key"),
                ("admit", "Admit Card"),
                ("results", "Result 2026"),
                ("exams", "Exam Date"),
            ):
                _, p = await self.client.tap("browse:" + name)
                self.assertIn(phrase, p["text"])
                self.assertIn("1 match", p["text"])
                _, info = await self.client.tap(self.client.job_button(p, "1"))
                self.assertNotIn("Apply on website", str(info))
            _, p = await self.client.message("/govt result RRB")
            self.assertIn("RRB Group D Result", p["text"])
            _, p = await self.client.message("/jobs MPPSC")
            self.assertIn("1 match", p["text"])
            self.assertNotIn("Admit Card", p["text"])

    async def test_cached_detail_after_restart(self):
        j = ju.post(SAMPLE, [], TODAY)
        ju.save(self.db, [j])
        result = job_ui.Results(15, 15, "govt", "MPPSC", [j], [], 1, 100, "abc")
        with patch.object(sr, "page", return_value=INFO):
            txt, buttons = await result.details(None, 0, 0, self.db)
            self.assertIn("Test qualification", txt)
            self.assertIn("mponline.gov.in", str(buttons))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.db.backup(db)
        ju.setup(db)
        result.hits = ju.stored(db, "job")
        with patch.object(sr, "page", side_effect=TimeoutError):
            txt, buttons = await result.details(None, 0, 0, db)
            self.assertIn("Cached", txt)
            self.assertIn("Test qualification", txt)
            self.assertNotIn("Apply on website", str(buttons))
        with patch.object(ju.time, "time", return_value=ju.time.time() + 86420):
            self.assertFalse(ju.restore(db, ju.post(SAMPLE, [], TODAY)))

    def test_expiry_and_host_restrictions(self):
        self.assertIsNone(
            ju.post(SAMPLE.replace("com.cm/", "com.cm.evil.example/"), [], TODAY)
        )
        self.assertIsNone(
            ju.post("Enter this giveaway\n" + sr.HOME + "lottery/", [], TODAY)
        )
        j = ju.post(SAMPLE, [], TODAY)
        j.end = date(2026, 12, 21)
        ju.save(self.db, [j])
        self.assertFalse(ju.augment(self.db, "govt", "MPPSC", [], [], 1)[0])
        for source in [
            INFO.replace("20 December 2026", "Soon"),
            INFO.replace("www.mponline.gov.in", "evil.example"),
            INFO.replace("15 January 2027", "21 December 2026"),
        ]:
            item = ju.post(SAMPLE, [], TODAY)
            sr.details(source, item)
            self.assertFalse(item.can_apply())

    def test_wrong_article(self):
        with self.assertRaises(ValueError):
            sr.details(
                INFO.replace("MPPSC Pre Recruitment 2027", "MPPSC Pre Result 2027"),
                ju.post(SAMPLE, [], TODAY),
            )

    async def test_reject_stale_posts(self):
        await self.client.send(
            channel_post={
                **t.POST,
                "date": NOW - 20 * 86400,
                "chat": CHANNEL,
                "caption": SAMPLE,
            }
        )
        self.assertFalse(ju.stored(self.db, "job"))

    def test_exclude_promotions_and_non_jobs(self):
        for text in [
            "CM Kamal Yojana 2026\nApply Online today",
            "UPESSC UP TET online form 2027",
            "Bihar DElEd Online Form 2027",
            "Apply Online Link",
        ]:
            self.assertIsNone(ju.post(text, [sr.HOME + "some-article/"], TODAY))
        self.assertEqual(ju.choose("govt", "RRB answer key"), ("keys", "RRB"))
        self.assertEqual(ju.choose("govt", "admit card SSC"), ("admit", "SSC"))

    def test_article_for_wrong_board(self):
        with self.assertRaises(ValueError):
            sr.details(
                INFO.replace("MPPSC Pre Recruitment", "UPSC Pre Recruitment"),
                ju.post(SAMPLE, [], TODAY),
            )

    async def test_channel_to_details(self):
        _, p = await self.client.send(
            message={
                **t.BASE,
                "from": t.USER,
                "chat": t.CHAT,
                "text": SAMPLE,
                "forward_origin": {
                    "type": "channel",
                    "date": NOW,
                    "chat": CHANNEL,
                    "message_id": 97,
                },
            }
        )
        self.assertIn("397", p["text"])
        with patch.object(sr, "page", return_value=INFO) as page:
            _, detail = await self.client.tap(
                self.client.job_button(p, "View full details")
            )
            self.assertIn("Test qualification", detail["text"])
            self.assertIn("Application fees", detail["text"])
            self.assertIn("mponline.gov.in", str(detail["reply_markup"]))
            self.assertTrue(detail.get("entities"))
            _, dates = await self.client.tap(self.client.job_button(detail, "Dates"))
            self.assertIn("15 January", dates["text"])
            self.assertEqual(page.await_count, 1)

    async def test_channel_fallback(self):
        j = ju.post(
            SAMPLE + """
➡️ Eligibility : Graduate
🎂 Age Limit : 21 to 35 years
Fees (SC/ST) : ₹0
Fees (General) : ₹250
Selection Process : Interview
Salary : Click here https://spam.example/
Last Date For Fee Payment : 22 January 2027""",
            [],
            TODAY,
        )
        self.assertEqual(j.end, date(2027, 1, 15))
        self.assertNotIn("Salary", j.fields)
        res = job_ui.Results(15, 15, "imports", "", [j], [], 1, 999, "test")
        with patch.object(sr, "page", side_effect=TimeoutError):
            txt, kb = await res.details(None, 0, 0)
        for term in (
            "Graduate",
            "21 to 35",
            "SC/ST",
            "General",
            "₹250",
            "Interview",
            "unavailable",
        ):
            self.assertIn(term, txt)
        self.assertNotIn("url", str(kb.to_dict()))
        self.assertNotIn("spam", txt)

    async def test_sarkariexam_alias_and_merge(self):
        await self.forward()
        with patch.object(sr, "page", return_value=JOB):
            _, p = await self.client.message("/govt SarkariExam MPPSC")
            self.assertIn("1 match", p["text"])
            self.assertIn("397", p["text"])
            self.assertIn("SarkariExam", p["text"])

    def test_source_priority(self):
        j = ju.post(SAMPLE + "\nEligibility : Incomplete\nSalary : Level 2", [], TODAY)
        sr.details(INFO, j)
        self.assertEqual(j.sections["Salary"], "Level 2")
        self.assertEqual(j.sections["Qualifications"], "Test qualification")
        with self.assertRaises(ValueError):
            sr.details(INFO.replace("Recruitment 2027", "Recruitment 2024"), j)

    def test_railway_layout_and_apply(self):
        j = v.Job(
            sr.NAME,
            "Railway RRC WR Apprentice Online Form 2027",
            govt=True,
            detail_url=sr.HOME + "apprentice-2027/",
        )
        sr.details(
            """<h1>Railway RRC WR Apprentice Recruitment 2027</h1>
        <h3>Important Dates</h3><p>Start date : 24 December 2026</p><p>Last date : 23 January 2027</p>
        <h4>Application fee</h4><li>For General/ OBC/ EWS : ₹ 100/-</li><li>For SC/ ST/ PwBD/ Women : ₹ 00/-</li>
        <h4>Age limits as on 23 January 2027</h4><li>Minimum Age : 15 Year</li><li>Maximum Age : 24 Year</li>
        <h4>Total post</h4><p>6473 Posts</p>
        <table><tr><th>Category</th><th>No. of Post</th></tr><tr><td>General</td><td>2631</td></tr></table>
        <h4>Eligibility criteria</h4><p>Class 10 with 50% and relevant ITI</p>
        <h4>Required documents</h4><li>ITI certificate</li>
        <h4>Selection process</h4><li>Merit</li><h5>Some Useful Important Links</h5>
        <a href="https://rrc-wr.com/TradeApp/Registration/Index">Registration</a>""",
            j,
        )
        res = job_ui.Results(15, 15, "sr", "", [j], [], 1, 999, "test")
        text, kb = res.notice(j, 0, 0)
        for term in (
            "6,473",
            "15 years",
            "24 years",
            "General/OBC/EWS",
            "₹0",
            "Merit",
            "Class 10",
            "23 Jan 2027",
        ):
            self.assertIn(term, text)
        self.assertEqual(
            [b.url for row in kb.inline_keyboard for b in row if b.url],
            ["https://rrc-wr.com/TradeApp/Registration/Index"],
        )
        breakdown = res.notice(j, 0, 2000)[0]
        self.assertIn("General · 2,631", breakdown)
        self.assertIn("ITI certificate", breakdown)
        raw = text.encode("utf-16-le")
        titles = [
            raw[2 * e.offset : 2 * (e.offset + e.length)].decode("utf-16-le")
            for e in text.bold()
        ]
        self.assertIn("🎓 Qualifications", titles)
        self.assertIn("💳 Application fees", titles)

    async def test_old_imports_button_without_any_forwards(self):
        self.assertFalse(ju.stored(self.db, "job"))
        with patch.object(sr, "page", side_effect=[JOB, INFO]) as req:
            _, listing = await self.client.tap("browse:imports")
            self.assertIn("MPPSC", listing["text"])
            self.assertIn("1 match", listing["text"])
            _, detail = await self.client.tap(self.client.job_button(listing, "1"))
            self.assertIn("Test qualification", detail["text"])
            self.assertEqual(req.await_count, 2)
            _, typed = await self.client.message("MPPSC")
            self.assertIn("1 match", typed["text"])

    async def test_single_jobs_button_and_merged_feed(self):
        _, menu = await self.client.message("/govt")
        keys = [
            b["callback_data"]
            for row in menu["reply_markup"]["inline_keyboard"]
            for b in row
        ]
        self.assertEqual(keys.count("browse:sr"), 1)
        self.assertNotIn("browse:imports", keys)
        await self.forward()
        with patch.object(
            sr,
            "page",
            side_effect=[
                JOB + '<li><a href="/rrc-wr-2027/">RRC WR Apprentice Online Form 2027</a>23 January 2027</li>',
                INFO.replace("MPPSC Pre", "RRC WR Apprentice").replace("15 January", "23 January"),
            ],
        ):
            for key in ("browse:sr", "browse:imports"):
                _, p = await self.client.tap(key)
                self.assertIn("2 matches", p["text"])
                self.assertIn("397", p["text"])
                self.assertIn("RRC WR", p["text"])
