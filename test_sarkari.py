"""Offline source, Telegram navigation and job-detail checks."""

import unittest
from datetime import date
from unittest.mock import patch

import job_ui
import sarkari as sr
import test_bot
import vacancies as v

INDEX = """
<h2>All Latest Jobs</h2>
<ul><li><a href="/bpsc-engineer-2099/">BPSC Engineer Online Form 2099</a><span>12 March 2099</span></li>
<li><a href="/bpsc-engineer-2099/">BPSC Engineer Online Form 2099</a>12 March 2099</li>
<li><a href="/past-notice/">Clerk Online Form 2020</a>12 March 2020</li>
<li><a href="/admit-news/">Clerk Recruitment Admit Card</a>12 March 2099</li>
<li><a href="/entrance-2099/">Entrance Test Online Form</a>12 March 2099</li>
<li><a href="/text-yojana/">Cash Yojana Online Form</a>12 March 2099</li>
<li><a href="https://sarkariresult.com.cm.evil.example/wrong/">Other Online Form</a>12 March 2099</li>
<li><a href="/rrb-level-2099/">RRB Group D Online Form 2099</a>Available Soon</li></ul>
"""
DETAIL = """
<p>Advt. No. 32/2099</p>
<table><tr><td>
<h4>Important Dates</h4>
<ul><li>Online Apply Start Date : 02 February 2099</li>
<li>Online Apply Last Date : 12 March 2099</li>
<li>Last Date For Fee Payment : 10 March 2099</li></ul>
</td><td><h4>Application Fee</h4>
<ul><li>General / EWS : ₹ 350/-</li><li>SC / ST : ₹ 75/-</li>
<li>Payment Mode : Online</li></ul></td></tr>
<tr><td><h5>Age Limits As On 01 January 2099</h5>
<ul><li>Minimum Age : 18 Years</li><li>Maximum Age : 35 Years</li><li>Relaxation for SC / ST : 5 Years</li></ul></td>
<td><h5>Total Post</h5><b>55 Posts</b></td></tr></table>
<h6>Vacancy Details</h6><table><tr><th>Post Name</th><th>No. of Posts</th></tr><tr><td>Engineer</td><td>50</td></tr>
<tr><td>Officer</td><td>5</td></tr></table>
<table><tr><th>Post Name</th><th>Eligibility Criteria</th></tr>
<tr><td>Engineer</td><td><ul><li>Diploma in Civil Engineering</li></ul></td></tr>
<tr><td>Officer</td><td>MA with two years of experience</td></tr></table>
<h5>How to apply</h5><p>Click here in the important link section</p>
<h5>Mode of Selection</h5><ul><li>Written exam</li><li>Interview</li></ul>
<h6>Some Useful Important Links</h6>
<table><tr><td><strong>Apply Online</strong></td><td><a href="https://bpsconline.bihar.gov.in/candidate/login">Click Here</a></td></tr></table>
"""


class SarkariTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clock = patch.object(v, "today", return_value=date(2099, 2, 11))
        clock.start()
        self.addCleanup(clock.stop)

    def test_index(self):
        jobs = sr.listings(INDEX)
        self.assertEqual(len(jobs), 2)
        self.assertIsNone(jobs[1].end)
        self.assertFalse(jobs[1].can_apply())
        self.assertEqual(jobs[0].location, "Bihar")
        self.assertEqual(jobs[0].end, date(2099, 3, 12))
        with self.assertRaises(ValueError):
            sr.listings("<h2>Offline</h2>")

    def test_detail(self):
        j = sr.listings(INDEX)[0]
        sr.details(DETAIL, j)
        self.assertTrue(j.can_apply())
        self.assertEqual(j.end, date(2099, 3, 12))
        text = sr.render(j)
        for value in [
            "55 Posts",
            "01 January",
            "35 Years",
            "5 Years",
            "350",
            "75",
            "Civil Engineering",
            "Officer",
            "two years",
            "10 March",
            "Interview",
            "32/2099",
            "Salary\nNot listed",
        ]:
            self.assertIn(value, text)
        self.assertNotIn("Click Here", text)

    def test_untrusted_and_undated(self):
        for change in [
            ("bpsconline.bihar.gov.in", "bpsconline.bihar.gov.in.fake.example"),
            ("02 February 2099", "Notify later"),
            ("12 March 2099", "Available soon"),
            ("12 March 2099", "04 February 2099"),
            ("02 February 2099", "20 February 2099"),
        ]:
            j = sr.listings(INDEX)[0]
            sr.details(DETAIL.replace(*change), j)
            self.assertFalse(j.can_apply())
        with self.assertRaises(ValueError):
            sr.details("<html>unavailable</html>", j)

    async def test_private_menu_and_details(self):
        client = test_bot.TestBot()
        await client.asyncSetUp()
        self.addCleanup(client.doCleanups)
        self.addAsyncCleanup(client.asyncTearDown)

        async def page(session, url):
            return INDEX if url == sr.INDEX else DETAIL

        with patch.object(sr, "page", side_effect=page) as mock:
            _, menu = await client.tap("hub:govt")
            self.assertIn("browse:sr", str(menu))
            _, listing = await client.tap("browse:sr")
            self.assertIn("1 match", listing["text"])
            self.assertNotIn("RRB Group D", listing["text"])
            _, listing = await client.message("/govt sr BPSC")
            self.assertIn("1 match", listing["text"])
            self.assertEqual(mock.await_count, 2)
            self.assertNotIn("url", str(listing["reply_markup"]))
            _, info = await client.tap(client.job_button(listing, "1"))
            self.assertIn("Civil Engineering", info["text"])
            self.assertIn("₹ 75", info["text"])
            self.assertIn("35 Years", info["text"])
            self.assertEqual(
                [
                    b["url"]
                    for row in info["reply_markup"]["inline_keyboard"]
                    for b in row
                    if "url" in b
                ],
                ["https://bpsconline.bihar.gov.in/candidate/login"],
            )
            await client.tap(client.job_button(info, "Results"))
            self.assertEqual(mock.await_count, 2)

    async def test_more_and_unavailable(self):
        hits = sr.listings(INDEX)
        res = job_ui.Results(15, 15, "sr", "", hits, [], 1, 999, "abc")
        with patch.object(sr, "page", side_effect=TimeoutError):
            text, buttons = await res.details(None, 0, 0)
            self.assertIn("unavailable", text)
            self.assertNotIn("url", str(buttons.to_dict()))
        long = DETAIL.replace(
            "Interview",
            ("Interview and document verification. " * 80) + "Final Test Stage",
        )
        with patch.object(sr, "page", return_value=long) as mock:
            texts = []
            for page in range(8):
                text, buttons = await res.details(None, 0, page)
                self.assertLess(len(text.encode("utf-16-le")) // 2, 4096)
                texts.append(text)
                if "Read more" not in str(buttons.to_dict()):
                    break
            self.assertGreater(len(texts), 1)
            self.assertIn("Final Test Stage", " ".join(texts))
            self.assertEqual(mock.await_count, 1)

    def test_fee_is_not_pay(self):
        fields = v.extracts(
            "Age limit: 21 to 40 years · Application fee: ₹ 100 General, Nil ST · Educational qualification: Diploma · Selection process: Written test",
            govt=True,
        )
        self.assertNotIn("Pay", fields)
        self.assertNotIn("Experience", fields)
        self.assertIn("Diploma", fields["Qualifications"])
        self.assertIn("Nil ST", fields["Application fees"])


class RailTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        day = patch.object(v, "today", return_value=date(2026, 12, 25))
        day.start()
        self.addCleanup(day.stop)
        self.index = """
        <a href="/rrb-group-d-2027/">Railway RRB Group D Online Form 2027 (35,600 Posts)</a>Available Soon
        <a href="/ibps-rrb-2026/">IBPS RRB Officer Recruitment 2026</a>30 December 2026
        <a href="/bpsc-aedo-nov26/">BPSC AEDO Online Form 2026</a>31 December 2026"""
        self.detail = """<h1>Railway RRB Group D Recruitment 2027</h1>
        <p>Advt. No. CEN 09/2026</p>
        <h4>Important Dates</h4><li>Online Apply Start Date : Available Soon</li>
        <li>Online Apply Last Date : Available Soon</li>
        <h4>Application Fee</h4><li>General ₹ 500 tentative</li>
        <h5>Age Limits As On 01 January 2027</h5><li>18 to 33 tentative</li>
        <h5>Eligibility Criteria</h5><li>Class 10</li>
        <a href="https://www.rrbapply.gov.in/">Apply Online</a>"""

    def test_queries(self):
        rail, _, aedo = sr.listings(self.index)
        for q in (
            "RRB",
            "Railways",
            "RRB Group-D",
            "railway level-1",
            "रेलवे ग्रुप डी",
            "GroupD",
            "RRB Group D 2027",
            "aedo",
            "BPSC AEDO",
            "Assistant Education Development Officer",
        ):
            self.assertEqual(job_ui.auto_mode(q), "govt")
            keys, *terms = v.filters("govt", q)
            self.assertIn(sr.NAME, keys)
            self.assertTrue(v.matches(aedo if "BPSC" in keys else rail, *terms), q)
        self.assertTrue(
            sr.listings(self.index.replace("Available Soon", ""))[0].title.startswith(
                "Railway"
            )
        )
        self.assertNotIn(sr.NAME, v.filters("private", "railway developer")[0])

    async def test_telegram_rail_and_aedo(self):
        client = test_bot.TestBot()
        await client.asyncSetUp()
        self.addCleanup(client.doCleanups)
        self.addAsyncCleanup(client.asyncTearDown)

        async def page(session, url):
            if "bpsc-aedo" in url:
                return """<h1>BPSC AEDO Online Form 2026</h1>
                <h4>Important Dates</h4><li>Start Date : 10 December 2026</li>
                <li>Last Date : 31 December 2026</li>"""
            return self.index if url == sr.INDEX else self.detail

        with (
            patch("resources.request", side_effect=TimeoutError),
            patch.object(sr, "page", side_effect=page) as seen,
        ):
            for event in (
                lambda: client.tap("browse:rrb"),
                lambda: client.message("/govt RRB"),
                lambda: client.message("RRB Group D"),
            ):
                _, listing = await event()
                self.assertIn("Boards + Sarkari Result", listing["text"])
                self.assertNotIn("RRB Group D Online Form", listing["text"])
                self.assertNotIn("Upcoming", listing["text"])
                self.assertNotIn("IBPS", listing["text"])
                self.assertNotIn(":open:", str(listing["reply_markup"]))
            # The parser still understands notices, but they are not openings.
            job = sr.listings(self.index)[0]
            sr.details(self.detail, job)
            for field in ("18 to 33", "₹ 500", "Class 10", "CEN 09/2026"):
                self.assertIn(field, sr.render(job))
            self.assertFalse(job.can_apply())
            _, listing = await client.message("/govt AEDO")
            self.assertIn("BPSC AEDO", listing["text"])
            self.assertNotIn("RRB Group D", listing["text"])
            self.assertEqual(seen.await_count, 2)

    async def test_index_and_home_failure(self):
        with patch.object(
            sr, "page", side_effect=[TimeoutError, ValueError, self.detail]
        ) as pages:
            hits, failed, _ = await v.search(None, {}, "sr", "RRB", None)
            self.assertEqual(len(hits), 1)
            self.assertFalse(hits[0].cached)
            self.assertTrue(hits[0].upcoming)
            self.assertFalse(hits[0].can_apply())
            self.assertEqual(pages.await_count, 3)
            self.assertEqual(failed, [sr.NAME])

    async def test_home_and_cache(self):
        cache = {}
        with patch.object(sr, "page", side_effect=[TimeoutError, self.index]):
            hits, _, _ = await v.search(None, cache, "sr", "AEDO", None)
            self.assertEqual(len(hits), 1)
        cache.pop(("vacancy", sr.NAME))
        with patch.object(sr, "page", side_effect=TimeoutError):
            hits, _, _ = await v.search(None, cache, "sr", "AEDO", None)
            self.assertTrue(hits[0].cached)
            hits[0].apply = "https://bpsconline.bihar.gov.in/"
            self.assertFalse(hits[0].can_apply())
            with patch.object(v, "today", return_value=date(2027, 1, 1)):
                hits, _, _ = await v.search(None, cache, "sr", "AEDO", None)
                self.assertEqual(hits, [])

    async def test_no_live_data(self):
        with patch.object(sr, "page", side_effect=TimeoutError):
            for query in ("RRB Group D", "AEDO"):
                hits, failed, total = await v.search(None, {}, "sr", query, None)
                res = job_ui.Results(1, 1, "sr", query, hits, failed, total, 999, "abc")
                self.assertNotIn("Offline reference", res.listing(0)[0])
                self.assertNotIn(":open:", str(res.listing(0)[1]))
                info, buttons = await res.details(None, 0, 0)
                self.assertIn("25 Dec 2026", info)
                self.assertNotIn("url", str(buttons.to_dict()))
            hits, _, _ = await v.search(None, {}, "sr", "RRB NTPC", None)
            self.assertFalse(hits)

    async def test_primary_source(self):
        async def fetch(session, url, **kwargs):
            if "indianrailways" in url:
                return '<a href="/level.pdf">CEN 09/2026 recruitment Level-1</a>'
            raise TimeoutError

        with patch.object(sr, "page", side_effect=TimeoutError):
            hits, _, _ = await v.search(None, {}, "govt", "RRB Group D", fetch)
            self.assertEqual([job.employer for job in hits], ["RRB India"])
            self.assertFalse(hits[0].can_apply())


class DetailedNoticeTest(unittest.IsolatedAsyncioTestCase):
    def test_keep_qualification_before_disclaimer(self):
        blocks = sr.collect(
            sr.soup("""
        <h3>Educational qualifications</h3>
        <p>A graduate degree or equivalent is required. For complete details, please check the official notification.</p>
        <h4>Age Limits</h4><li>Minimum 21 years</li>
        <p>Note – Please verify (Last Date, Age Limit, & Education Qualification)</p>
        <h3>Selection process</h3><li>Written test</li>
        <p>Meditate &amp; Get Success | Join Now</p>""")
        )
        self.assertEqual(
            blocks["Qualifications"], "A graduate degree or equivalent is required."
        )
        self.assertEqual(blocks["Selection"], "Written test")
        self.assertEqual(blocks["Age limit"], "Minimum 21 years")

    def test_refund_is_separate(self):
        blocks = sr.collect(
            sr.soup(
                "<h3>Application Fee</h3><li>₹500</li><p>Refund Amount (After CBT)</p><li>₹400</li>"
            )
        )
        self.assertEqual(blocks["Application fees"], "₹500")
        self.assertIn("₹400", blocks["Refund"])

    async def test_tabs_for_dates_and_posts(self):
        client = test_bot.TestBot()
        await client.asyncSetUp()
        self.addCleanup(client.doCleanups)
        self.addAsyncCleanup(client.asyncTearDown)
        with (
            patch.object(v, "today", return_value=date(2099, 2, 5)),
            patch.object(sr, "page", side_effect=[INDEX, DETAIL]) as page,
        ):
            _, listing = await client.message("/govt sr BPSC")
            _, summary = await client.tap(client.job_button(listing, "1"))
            for term in ("35 Years", "₹ 350", "Civil Engineering", "Interview"):
                self.assertIn(term, summary["text"])
            _, dates = await client.tap(client.job_button(summary, "Dates"))
            self.assertIn("Fee Payment", dates["text"])
            _, posts = await client.tap(client.job_button(dates, "Posts & criteria"))
            self.assertIn("Engineer · 50", posts["text"])
            _, back = await client.tap(client.job_button(posts, "Overview"))
            self.assertEqual(summary["text"], back["text"])
            self.assertEqual(page.await_count, 2)
            _, results = await client.tap(client.job_button(back, "Results"))
            self.assertIn("1 match", results["text"])

    async def test_long_post_list_stays_on_tab(self):
        job = sr.listings(INDEX)[0]
        job.sections = {
            "Dates": "Payment day",
            "Vacancy breakdown": "Engineer · 12\n" * 200 + "Final post · 6",
        }
        res = job_ui.Results(15, 15, "sr", "", [job], [], 1, 999, "abc")
        _, keyboard = await res.details(None, 0, 2000)
        data = next(
            b.callback_data
            for row in keyboard.inline_keyboard
            for b in row
            if "Read more" in b.text
        )
        self.assertTrue(data.endswith(":2001"))
        text, _ = await res.details(None, 0, 2001)
        self.assertIn("Final post", text)
        self.assertNotIn("Payment day", text)
