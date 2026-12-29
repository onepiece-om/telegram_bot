"""Offline integration tests with the real python-telegram-bot dispatcher."""

import asyncio
import json
import os
import unittest
from unittest.mock import patch

from telegram import Update
from telegram.request import BaseRequest

import bot_final as bot
import channel
import sources as src

CID = -1001234567890
USER = {"id": 15, "first_name": "Guest", "is_bot": False}
SELF = {"id": 22, "first_name": "Search", "is_bot": True, "username": "search_test_bot"}
CHAT = {"id": 15, "type": "private"}
INBOX = {"id": -77889, "type": "group", "title": "FindBuddy Support"}
CHANNEL = {"id": CID, "type": "channel", "title": "Test"}
VIDEO = {
    "file_id": "video",
    "file_unique_id": "vid",
    "width": 100,
    "height": 90,
    "duration": 45,
}
BASE = {"date": 1750000000, "message_id": 31}
POST = {
    **BASE,
    "chat": CHANNEL,
    "video": VIDEO,
    "caption": "Demo Season 1 Episode 2 #shows",
}


class Network(BaseRequest):
    def __init__(self):
        self.calls = []
        self.count = 2
        self.group_public = False
        self.creator = 15
        self.public = True
        self.member = True
        self.protected = False

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **kwargs):
        name = url.split("/")[-1]
        p = request_data.parameters if request_data else {}
        self.calls.append((name, p))
        result = True
        if name == "getMe":
            result = SELF
        elif name == "getChat" and p["chat_id"] == INBOX["id"]:
            result = {**INBOX, "accent_color_id": 1, "max_reaction_count": 3}
            if self.group_public:
                result["username"] = "open_group"
        elif name == "getChatAdministrators":
            result = [
                {
                    "status": "creator",
                    "user": {**USER, "id": self.creator},
                    "is_anonymous": False,
                }
            ]
        elif name == "getChatMemberCount":
            result = self.count
        elif name == "getChatMember" and p["chat_id"] == INBOX["id"]:
            result = {"user": SELF, "status": "member"}
        elif name == "getChat":
            result = {
                **CHANNEL,
                "accent_color_id": 1,
                "max_reaction_count": 3,
                "has_protected_content": self.protected,
            }
            if self.public:
                result["username"] = "test_channel"
        elif name == "getChatMember":
            result = {"user": USER, "status": "member" if self.member else "left"}
        elif name == "copyMessage":
            result = {"message_id": 35}
        elif name in ("sendPhoto", "sendVideo", "sendInvoice"):
            result = {**BASE, "chat": CHAT, "from": SELF}
        elif name in ("sendMessage", "editMessageText"):
            result = {
                **BASE,
                "chat": CHAT,
                "text": p["text"],
                "from": SELF,
                "message_id": p.get("message_id", 31 + len(self.calls)),
            }
        return 200, json.dumps({"ok": True, "result": result}).encode()


async def fake(session, url, **params):
    if url == src.ARCHIVE_SEARCH:
        return {
            "response": {
                "docs": [
                    {"identifier": str(i), "title": f"Clips {i}", "runtime": "0:01:05"}
                    for i in range(8)
                ]
            }
        }
    if url.startswith(src.ARCHIVE_META):
        return {
            "files": [
                {"name": "film #1.mp4", "size": "50000"},
                {"name": "hidden.mp4", "private": True},
            ]
        }
    if url == src.YOUTUBE_SEARCH_URL:
        return {
            "items": [
                {"id": {"videoId": "abc"}, "snippet": {"title": "Demo Episode 2"}}
            ]
        }
    if url.endswith("/watch/providers"):
        return {"results": {"IN": {"free": [{"provider_name": "Test"}]}}}
    if url.endswith(("/search/tv", "/search/multi")):
        return {
            "results": [
                {"name": "Demo", "id": 45, "media_type": "tv"},
                {"id": 7, "media_type": "person"},
            ]
        }
    if url.endswith("/tv/45"):
        return {"seasons": [{"season_number": 1, "episode_count": 2}]}
    if url.endswith("/tv/45/season/1"):
        return {
            "episodes": [
                {"episode_number": i, "name": "Part " + str(i)} for i in [1, 2]
            ]
        }
    return {"results": []}


class TestBot(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for p in [
            patch.dict(os.environ, {"DB_PATH": ":memory:", "PORT": ""}),
            patch.object(channel, "CHANNELS", {CID}),
            patch.object(channel, "ADMINS", {15}),
            patch.object(src, "TMDB_API_KEY", "x"),
            patch.object(src, "YOUTUBE_API_KEY", "x"),
            patch.object(src, "fetch", fake),
        ]:
            p.start()
            self.addCleanup(p.stop)
        bot.sessions.clear()
        self.net = Network()
        self.app = bot.build("22:OFFLINE", self.net)
        await self.app.initialize()
        await bot.start(self.app)
        # Existing search tests exercise the saved Skip path. New users have no row.
        bot.prefs.save(self.app.bot_data["db"],SELF["id"],USER["id"],(None,None,None))
        self.errors = []

        async def capture(update, ctx):
            self.errors.append(ctx.error)

        self.app.add_error_handler(capture)

    async def asyncTearDown(self):
        await bot.stop(self.app)
        await self.app.shutdown()
        if self.errors:
            raise self.errors[0]

    async def send(self, **kw):
        u = Update.de_json({"update_id": 5, **kw}, self.app.bot)
        await self.app.process_update(u)
        return self.net.calls[-1]

    async def message(self, text, chat=CHAT):
        m = {**BASE, "chat": chat, "from": USER, "text": text}
        if text.startswith("/"):
            m["entities"] = [
                {"type": "bot_command", "offset": 0, "length": len(text.split()[0])}
            ]
        return await self.send(message=m)

    async def tap(self, data, user=USER):
        return await self.send(
            callback_query={
                "id": "q",
                "chat_instance": "test",
                "data": data,
                "from": user,
                "message": {**BASE, "chat": CHAT, "from": SELF, "text": "Test"},
            }
        )

    def latest(self):
        return next(reversed(bot.sessions))

    async def test_channel(self):
        await self.send(channel_post=POST)
        _, p = await self.message("/episodes Demo S01E02")
        self.assertIn("Channel", str(p["reply_markup"]))
        t = self.latest()
        self.assertEqual(bot.sessions[t]["items"][0]["source"], "Channel")
        self.assertEqual((await self.tap(f"open:{t}:0:both:0"))[0], "copyMessage")
        self.assertEqual(
            (await self.tap(f"open:{t}:0:both:0", {**USER, "id": 18}))[0],
            "answerCallbackQuery",
        )
        self.assertIn("Removed", (await self.message(f"/remove {CID} 31"))[1]["text"])
        self.assertIn("Unavailable", (await self.tap(f"open:{t}:0:both:0"))[1]["text"])

    async def test_private(self):
        self.net.public = False
        await self.send(channel_post=POST)
        await self.message("/channel Demo")
        t = self.latest()
        self.assertIn("original", (await self.tap(f"open:{t}:0:both:0"))[1]["text"])
        self.net.member = False
        self.assertIn("Unavailable", (await self.tap(f"open:{t}:0:both:0"))[1]["text"])
        self.assertIn("No matches", (await self.message("/channel Demo"))[1]["text"])

    async def test_protected(self):
        self.net.protected = True
        await self.send(channel_post=POST)
        await self.message("/channel Demo")
        self.assertEqual(
            (await self.tap(f"open:{self.latest()}:0:both:0"))[0], "sendMessage"
        )
        self.assertNotIn("copyMessage", [n for n, p in self.net.calls])

    async def test_forward(self):
        m = {
            **POST,
            "chat": CHAT,
            "from": USER,
            "forward_origin": {
                "type": "channel",
                "date": 1750000000,
                "chat": CHANNEL,
                "message_id": 48,
            },
        }
        self.assertIn("Indexed", (await self.send(message=m))[1]["text"])
        self.assertIn(
            "No import",
            (await self.send(message={**m, "from": {**USER, "id": 19}}))[1]["text"],
        )

    async def test_edits(self):
        doc = {
            **BASE,
            "chat": CHANNEL,
            "document": {
                "file_id": "d",
                "file_unique_id": "a",
                "file_name": "पटना.mp4",
            },
        }
        await self.send(channel_post=doc)
        self.assertIn(
            "पटना", str((await self.message("/channel पटना"))[1]["reply_markup"])
        )
        await self.send(edited_channel_post={**doc, "caption": "#noindex"})
        self.assertIn("No matches", (await self.message("/channel पटना"))[1]["text"])

    async def test_online(self):
        await self.send(channel_post=POST)
        await self.message("/online Demo")
        items = bot.sessions[self.latest()]["items"]
        self.assertEqual({d["source"] for d in items}, {"Archive", "YouTube", "TMDB"})
        self.assertIn(
            "Clips 3",
            str((await self.tap(f"p:{self.latest()}:online:1"))[1]["reply_markup"]),
        )
        self.assertEqual(len(await src.archive_links(None, "abc")), 1)
        self.assertIn("%231", (await src.archive_links(None, "abc"))[0][1])

    async def test_episodes(self):
        await self.message("/videos")
        await self.message("Demo S01E02")
        t = self.latest()
        self.assertIn("JustWatch", (await self.tap(f"open:{t}:2:both:0"))[1]["text"])
        self.assertIn(
            "Part 2", str((await self.tap(f"target:{t}:2:both:0"))[1]["reply_markup"])
        )
        self.assertEqual(len(bot.sessions[self.latest()]["items"]), 1)
        await self.tap(f"seasons:{t}:2:both:0")
        self.assertIn(
            "Part 1",
            str((await self.tap(f"open:{self.latest()}:0:both:0"))[1]["reply_markup"]),
        )

    async def test_menu(self):
        await self.message("/start")
        for k in src.TYPES:
            self.assertEqual((await self.tap("cat:" + k))[0], "editMessageText")
        self.assertTrue(
            all(
                len(x.callback_data.encode()) <= 64
                for row in bot.menu().inline_keyboard
                for x in row
            )
        )
        self.assertEqual(
            (await self.tap("open:expired:1:both:0"))[0], "answerCallbackQuery"
        )

    async def test_group(self):
        await self.send(channel_post=POST)
        await self.message("/find Demo", {"type":"group","id":-42,"title":"Public"})
        self.assertFalse(bot.sessions)
        await self.bind_support()
        await self.message("/find Demo", INBOX)
        self.assertFalse(
            any(d["source"] == "Channel" for d in bot.sessions[self.latest()]["items"])
        )

    async def test_movies(self):
        self.assertFalse(src.BAD_MOVIE.search("Ghosts of the Lost City"))
        self.assertEqual(await src.archive(None, "movies", ""), [])
        self.assertTrue(await src.archive(None, "episodes", ""))

    async def test_partial_outage(self):
        with patch.object(src, "youtube", side_effect=TimeoutError):
            docs, failed = await src.online(None, "all", "Demo")
        self.assertTrue(docs)
        self.assertEqual(failed, ["YouTube"])

    async def test_inline(self):
        name, _ = await self.send(
            inline_query={"id": "in", "from": USER, "query": "Demo", "offset": ""}
        )
        self.assertEqual(name, "answerInlineQuery")

    async def test_season_folder(self):
        for ep in [2, 1, 3]:
            await self.send(
                channel_post={
                    **POST,
                    "message_id": ep,
                    "caption": f"Demo S01E{ep:02} #shows",
                }
            )
        await self.message("/channel Demo")
        root = self.latest()
        text, markup = bot.page_view(root, "both", 0)
        self.assertNotIn("Episode", text)
        first = markup.inline_keyboard[0][0]
        self.assertIn("Season 1 · 3 episodes", first.text)
        await self.tap(first.callback_data)
        sub = self.latest()
        _, episode_markup = bot.page_view(sub, "both", 0)
        labels = [r[0].text for r in episode_markup.inline_keyboard[:3]]
        self.assertEqual(labels, ["Episode 1", "Episode 2", "Episode 3"])
        name, p = await self.tap(episode_markup.inline_keyboard[0][0].callback_data)
        self.assertEqual(name, "copyMessage")
        self.assertEqual(p["message_id"], 1)
        _, p = await self.tap(episode_markup.inline_keyboard[-2][0].callback_data)
        self.assertIn("Season 1", str(p["reply_markup"]))

    async def test_more_pages(self):
        cats = set()
        for page in range(5):
            for row in bot.menu(page).inline_keyboard:
                for btn in row:
                    if btn.callback_data.startswith("cat:"):
                        cats.add(btn.callback_data[4:])
        self.assertTrue(set(src.TYPES) <= cats)
        self.assertLessEqual(len(bot.menu().inline_keyboard), 4)
        self.assertIn("Browse categories", (await self.tap("more:1"))[1]["text"])

    async def test_duplicate_files(self):
        for n in (1, 2):
            await self.send(
                channel_post={**POST, "message_id": n, "caption": "Demo.mp4"}
            )
        await self.message("/channel Demo")
        text, markup = bot.page_view(self.latest(), "both", 0)
        self.assertNotIn(".mp4", text)
        self.assertIn("2 options", markup.inline_keyboard[0][0].text)
        await self.tap(markup.inline_keyboard[0][0].callback_data)
        self.assertEqual(len(bot.sessions[self.latest()]["items"]), 2)

    async def test_menu_first(self):
        import hub

        for text in ["/start", "hello", "/menu"]:
            _, p = await self.message(text)
            self.assertEqual(p["text"], hub.HOME)
            self.assertIn("Padhai", str(p["reply_markup"]))
            self.assertIn("Videos", str(p["reply_markup"]))
        self.assertFalse(bot.sessions)
        await self.tap("hub:videos")
        await self.message("Demo")
        self.assertTrue(bot.sessions)
        await self.tap("menu")
        self.assertEqual((await self.message("another"))[1]["text"], hub.HOME)

    @staticmethod
    def job_button(p, label):
        return next(
            b["callback_data"]
            for row in p["reply_markup"]["inline_keyboard"]
            for b in row
            if label in b["text"]
        )

    async def test_split_jobs(self):
        import resources

        _, p = await self.tap("hub:jobs")
        self.assertIn("Government Jobs", str(p["reply_markup"]))
        self.assertIn("Private Jobs", str(p["reply_markup"]))
        for key in ["govt", "bihar", "central", "private"]:
            _, p = await self.tap("hub:" + key)
            self.assertNotIn("url", str(p["reply_markup"]))
        await self.tap("hub:jobs")
        with patch.object(resources, "request", return_value={"jobs": []}) as req:
            _, p = await self.message("Accountant")
            self.assertIn("Private", p["text"])
            self.assertTrue(all("gov.in" not in c.args[1] for c in req.await_args_list))
        self.assertFalse(bot.sessions)

    async def test_govt(self):
        import resources
        import vacancies

        doc = '<a href="/abc.pdf">Notice of Combined Graduate Level Examination 2099</a><a href="https://example.com/fake.pdf">Recruitment notice Assistant</a><a href="/result.pdf">Combined Graduate Level Examination result</a>'
        with patch.object(resources, "request", return_value=doc) as req:
            await self.tap("hub:videos")
            _, p = await self.send(
                message={
                    **BASE,
                    "from": USER,
                    "chat": CHAT,
                    "text": "/govt SSC CGL",
                    "entities": [
                        {"type": "pre", "language": "bash", "offset": 0, "length": 13}
                    ],
                }
            )
            self.assertFalse(bot.sessions)
            self.assertEqual(req.await_count, 1)
            self.assertIn("sscer.org", req.await_args.args[1])
            self.assertIn("No match", p["text"])
            self.assertNotIn("https", str(p))
            self.assertNotIn("Notice only", p["text"])
            self.assertNotIn(":open:", str(p))
            self.app.bot_data["feed_cache"].clear()
            req.return_value = """<table><tr><th>Post</th><th>Last Date</th><th>Apply Online</th></tr>
            <tr><td>SSC Combined Graduate Level Examination <a href="/abc.pdf">Notice</a></td>
            <td>31/12/2099</td><td><a href="/apply">Apply</a></td></tr></table>"""
            _, p = await self.message("/govt SSC CGL")
            self.assertIn("1 match ·", p["text"])
            with patch.object(
                vacancies,
                "read_pdf",
                return_value="Vacancies: 1234. Age limit: 18 to 30 years. Application fee: Rs. 100. https://unknown.com",
            ) as pdf:
                _, detail = await self.tap(self.job_button(p, "1"))
                self.assertIn("1234", detail["text"])
                self.assertIn("Pay · Not listed", detail["text"])
                self.assertNotIn("Experience", detail["text"])
                self.assertNotIn("unknown.com", str(detail))
                self.assertIn("https://www.sscer.org/apply", str(detail["reply_markup"]))
                self.assertEqual(
                    pdf.await_args.args[1], "https://www.sscer.org/abc.pdf"
                )
            await self.message("/jobs SSC CGL")
            self.assertEqual(req.await_count, 2)

    async def test_govt_openings(self):
        import resources

        doc = """<table><tr><th>Post</th><th>Vacancies</th><th>Last date</th><th>Apply Online</th></tr>
        <tr><td>Assistant Engineer</td><td>45</td><td>31/12/2099</td><td><a href="https://onlinebpsc.bihar.gov.in/apply">Click</a></td></tr>
        <tr><td>Assistant Engineer Old</td><td>35</td><td>31/12/2000</td><td><a href="/old">Apply</a></td></tr>
        <tr><td>Assistant Engineer</td><td>45</td><td>31/12/2099</td><td><a href="/apply">Apply</a></td></tr>
        <tr><td>Assistant Engineer Test</td><td>65</td><td>31/12/2099</td><td><a href="https://bpsc.bihar.gov.in.evil.example/apply">Apply</a></td></tr></table>"""
        with patch.object(resources, "request", return_value=doc) as req:
            _, p = await self.tap("browse:bpsc")
            self.assertEqual(req.await_count, 1)
            self.assertNotIn("https", str(p))
            self.assertIn("1 match ·", p["text"])
            self.assertNotIn("Old", p["text"])
            item = self.job_button(p, "1")
            _, other = await self.tap(item, {**USER, "id": 32})
            self.assertIn("expired", other["text"])
            _, detail = await self.tap(item)
            self.assertIn("Vacancies · 45", detail["text"])
            self.assertIn("31 Dec 2099", detail["text"])
            self.assertEqual(
                [
                    b["url"]
                    for row in detail["reply_markup"]["inline_keyboard"]
                    for b in row
                    if "url" in b
                ],
                ["https://onlinebpsc.bihar.gov.in/apply"],
            )
            _, p = await self.tap(self.job_button(detail, "Results"))
            self.app.bot_data["feed_cache"].clear()
            await self.tap(self.job_button(p, "Refresh"))
            self.assertEqual(req.await_count, 2)
            next(iter(self.app.bot_data["job_results"].values())).until = 0
            _, expired = await self.tap(item)
            self.assertIn("expired", expired["text"])

    async def test_private_city(self):
        import resources

        async def feed(session, url, **kw):
            if "lever.co" in url:
                return []
            if "groww" not in url:
                return {"jobs": []}
            return {
                "jobs": [
                    {
                        "title": "Accountant " + str(i),
                        "absolute_url": "https://job-boards.greenhouse.io/groww/jobs/"
                        + str(i),
                        "location": {"name": "Patna" if i < 7 else "Delhi"},
                        "content": "&lt;p&gt;Pay INR 40,000 per month. B.Com. 2 years of experience. www.example.com&lt;/p&gt;"
                        + " Work with the team." * 130,
                    }
                    for i in range(9)
                ]
            }

        with patch.object(resources, "request", side_effect=feed) as req:
            await self.tap("hub:private")
            _, p = await self.message("Accountant in Patna")
            self.assertNotIn("Delhi", str(p))
            self.assertIn("7 matches · Page 1/2", p["text"])
            self.assertNotIn("url", str(p["reply_markup"]))
            _, p = await self.tap(self.job_button(p, "Next"))
            self.assertIn("Page 2/2", p["text"])
            _, d = await self.tap(self.job_button(p, "6"))
            self.assertIn("INR 40,000", d["text"])
            self.assertIn("BCom", d["text"])
            self.assertIn("2 years", d["text"])
            self.assertNotIn("example.com", str(d))
            self.assertIn("Apply on website", str(d))
            _, d = await self.tap(self.job_button(d, "Read more"))
            self.assertIn("Details 2/", d["text"])
            _, p = await self.tap(self.job_button(d, "Results"))
            self.assertIn("Page 2/2", p["text"])
            self.assertEqual(req.await_count, 6)
            _, p = await self.message("/private BCom in Patna")
            self.assertIn("7 matches", p["text"])
            _, p = await self.message("/private B.Tech in Patna")
            self.assertIn("No match", p["text"])

    async def test_lever_tags(self):
        import resources

        async def feed(session, url, **kw):
            if "meesho" in url:
                return [
                    {
                        "text": "Sales Intern",
                        "workplaceType": "remote",
                        "categories": {"location": "Patna"},
                        "descriptionPlain": "Freshers welcome",
                        "applyUrl": "https://jobs.lever.co/meesho/1/apply",
                    },
                    {
                        "text": "Sales Manager",
                        "workplaceType": "onsite",
                        "categories": {"location": "Delhi"},
                        "applyUrl": "https://jobs.lever.co/meesho/2/apply",
                    },
                ]
            raise TimeoutError

        with patch.object(resources, "request", side_effect=feed):
            for cmd in [
                "/private Sales in Patna",
                "/private sales WFH",
                "/private internships",
                "/jobs fresher",
            ]:
                _, p = await self.message(cmd)
                self.assertIn("Sales Intern", p["text"])
                self.assertIn("Unavailable", p["text"])
                self.assertNotIn("Manager", p["text"])
                self.assertNotIn("https", str(p))
            _, p = await self.tap("browse:allprivate")
            self.assertIn("2 matches", p["text"])
            _, p = await self.tap(self.job_button(p, "1"))
            self.assertIn(
                "https://jobs.lever.co/meesho/1/apply", str(p["reply_markup"])
            )

    async def test_registration_window(self):
        from unittest.mock import MagicMock

        import vacancies as v

        doc = '<a href="https://ibpsreg.ibps.in/example/">Recruitment of Trainee Registration From 02-Jan-20</a>'
        job = v.government_rows("IBPS", doc)[0]

        async def chunks(size):
            yield b"<table><tr><td>Closure of registration of application</td><td>09/01/2022 05:00 PM</td></tr></table>"

        session = MagicMock()
        response = session.get.return_value.__aenter__.return_value
        response.status = 200
        response.content.iter_chunked = chunks
        await v.registration_dates(session, job)
        self.assertEqual(job.closes_at.hour, 17)
        self.assertFalse(job.can_apply())
        self.assertFalse(v.matches(job, [], "", set()))

    async def test_study_mode(self):
        import resources

        example = {
            "query": {"pages": [{"title": "गणित", "extract": "परीक्षण", "pageid": 55}]}
        }
        with patch.object(resources, "request", return_value=example) as req:
            await self.message("/study")
            await self.tap("hub:hi")
            _, p = await self.message("गणित")
            self.assertIn("परीक्षण", p["text"])
            self.assertIn("hi.wikipedia.org", req.await_args.args[1])
            self.assertIn("lecture", str(p["reply_markup"]))
            await self.tap("hub:papers")
            self.assertIn("UPSC papers", str((await self.message("UPSC"))[1]))
            self.assertFalse(bot.sessions)

    async def test_resources_down(self):
        import resources

        with patch.object(resources, "request", side_effect=TimeoutError):
            for cmd, expected in [
                ("/govt teacher", "Sources unavailable"),
                ("/private Manager", "Sources unavailable"),
                ("/study gravity", "Notes · PDF"),
            ]:
                _, p = await self.message(cmd)
                self.assertIn(expected, str(p))

    async def bind_support(self):
        self.app.bot_data["support_owner"] = 15
        _, ack = await self.say(15, "/bindsupport@search_test_bot", chat=INBOX)
        self.assertIn("Support group connected", ack["text"])

    async def test_support_no_fallback(self):
        self.app.bot_data["support_owner"] = 15
        _, ack = await self.say(16, "/support private request")
        self.assertIn("unavailable", ack["text"])
        self.assertEqual(ack["chat_id"], 16)
        self.assertFalse(any(p.get("chat_id") == 15 for _, p in self.net.calls))
        _, ack = await self.say(15, "/support")
        self.assertIn("/bindsupport", ack["text"])
        await self.say(17, "/bindsupport", chat=INBOX)
        await self.say(15, "/bindsupport", chat=INBOX, via_bot=SELF)
        self.assertIsNone(
            self.room.db.execute("SELECT chat FROM support_inbox").fetchone()
        )
        self.net.creator = 17
        _, ack = await self.say(15, "/bindsupport", chat=INBOX)
        self.assertIn("Could not verify", ack["text"])
        self.net.creator = 15
        self.net.group_public = True
        _, ack = await self.say(15, "/bindsupport", chat=INBOX)
        self.assertIn("Could not verify", ack["text"])
        self.net.group_public = False
        self.net.count = 3
        _, ack = await self.say(15, "/bindsupport", chat=INBOX)
        self.assertIn("Could not verify", ack["text"])
        self.assertIsNone(
            self.room.db.execute("SELECT chat FROM support_inbox").fetchone()
        )

    async def test_group_shortcut_and_rebind(self):
        with patch.dict(INBOX, {"id": -1001234567801, "type": "supergroup"}):
            await self.bind_support()
            db = self.room.db
            first = db.execute("SELECT anchor FROM support_inbox").fetchone()[0]
            self.assertTrue(first)
            _, p = await self.say(15, "/group@search_test_bot")
            self.assertEqual(p["chat_id"], 15)
            self.assertFalse(p.get("protect_content"))
            button = p["reply_markup"]["inline_keyboard"][0][0]
            self.assertEqual(button["url"], f"https://t.me/c/1234567801/{first}")
            await self.bind_support()
            _, p = await self.say(15, "/group")
            self.assertNotIn(button["url"], str(p))
            n = len(self.net.calls)
            await self.say(15, "/group", chat=INBOX)
            sent = [p for method,p in self.net.calls[n:] if method=="sendMessage"]
            self.assertEqual([p["chat_id"] for p in sent], [15])
            self.assertFalse(
                any("invite" in method.lower() for method, _ in self.net.calls)
            )

    async def test_group_shortcut_authorization(self):
        with patch.dict(INBOX, {"id": -1001234567801, "type": "supergroup"}):
            await self.bind_support()
            n = len(self.net.calls)
            with patch.object(channel, "ADMINS", {15, 17}):
                for uid, text, kw in [
                    (17, "/group", {}),
                    (16, "/group 15", {}),
                    (15, "/group", {"via_bot": SELF}),
                    (
                        15,
                        "/group",
                        {
                            "forward_origin": {
                                "type": "user",
                                "date": 1750000000,
                                "sender_user": USER,
                            }
                        },
                    ),
                ]:
                    _, p = await self.say(uid, text, **kw)
                    self.assertIn("denied", p["text"])
                    self.assertEqual(p["chat_id"], uid)
            self.assertTrue(
                all(method == "sendMessage" for method, _ in self.net.calls[n:])
            )
            await self.say(15, "/group 15")
            self.net.count = 3
            await self.say(15, "/group")
            self.net.count = 2
            self.net.group_public = True
            await self.say(15, "/group")
            self.net.group_public = False
            self.net.creator = 17
            await self.say(15, "/group")
            self.assertNotIn("t.me/", str(self.net.calls[n:]))
            self.assertNotIn("reply_markup", str(self.net.calls[n:]))

    async def test_group_basic_or_unset(self):
        self.app.bot_data["support_owner"] = 15
        _, p = await self.say(15, "/group")
        self.assertIn("Cannot verify", p["text"])
        await self.bind_support()
        _, p = await self.say(15, "/group")
        self.assertIn("basic group", p["text"])
        self.assertNotIn("t.me/", str(p))

    async def test_group_previous_install(self):
        import support

        with (
            patch.dict(INBOX, {"id": -1001234567801, "type": "supergroup"}),
            patch.dict(os.environ, {"SUPPORT_USER_ID": "15"}),
        ):
            db = self.room.db
            with db:
                db.execute("DROP TABLE support_inbox")
                db.execute(
                    "CREATE TABLE support_inbox(bot INTEGER PRIMARY KEY,owner INTEGER,chat INTEGER)"
                )
                db.execute("INSERT INTO support_inbox VALUES(22,15,?)", (INBOX["id"],))
            support.configure(self.app)
            _, p = await self.say(15, "/group")
            self.assertIn("t.me/c/1234567801/", str(p))
            support.configure(self.app)
            _, p2 = await self.say(15, "/group")
            self.assertEqual(p["reply_markup"], p2["reply_markup"])
            self.assertEqual(
                sum(
                    method == "sendMessage" and params["chat_id"] == INBOX["id"]
                    for method, params in self.net.calls
                ),
                1,
            )

    async def test_group_recheck(self):
        await self.bind_support()
        n = len(self.net.calls)
        self.net.count = 3
        _, p = await self.say(16, "/support private request")
        self.assertIn("unavailable", p["text"])
        self.net.count = 2
        self.net.group_public = True
        _, p = await self.say(16, "/support private request")
        self.assertIn("unavailable", p["text"])
        self.net.group_public = False
        from telegram.error import TimedOut

        with patch.object(
            type(self.app.bot), "get_chat_member_count", side_effect=TimedOut()
        ):
            _, p = await self.say(16, "/support private request")
        self.assertIn("unavailable", p["text"])
        self.assertFalse(
            any("private request" in str(p) for _, p in self.net.calls[n:])
        )
        self.assertIsNone(
            self.room.db.execute("SELECT ticket FROM support_routes").fetchone()
        )

    async def test_group_auth_and_persistence(self):
        import support

        await self.bind_support()
        with patch.dict(os.environ, {"SUPPORT_USER_ID": "15"}):
            support.configure(self.app)
        await self.say(16, "/support problem")
        sent = self.net.calls[-2][1]
        self.assertEqual(sent["chat_id"], INBOX["id"])
        mid, token = self.room.db.execute(
            "SELECT mid,ticket FROM support_routes"
        ).fetchone()
        ticket = {
            **BASE,
            "message_id": mid,
            "chat": INBOX,
            "from": SELF,
            "text": sent["text"],
        }
        data = "sup:resolve:" + token
        n = len(self.net.calls)
        await self.say(17, "wrong person", chat=INBOX, reply_to_message=ticket)
        await self.say(
            15, "wrong group", chat={**INBOX, "id": -468}, reply_to_message=ticket
        )
        await self.say(15, "private reply", reply_to_message=ticket)
        await self.say(
            15, "test", chat=INBOX, reply_to_message={**ticket, "message_id": mid + 1}
        )
        for uid, chat in [(17, INBOX), (15, CHAT), (15, {**INBOX, "id": -468})]:
            await self.send(
                callback_query={
                    "id": "bad",
                    "chat_instance": "bad",
                    "from": {**USER, "id": uid},
                    "message": {**ticket, "chat": chat},
                    "data": data,
                }
            )
        self.net.count = 3
        await self.say(15, "blocked", chat=INBOX, reply_to_message=ticket)
        await self.send(
            callback_query={
                "id": "bad",
                "chat_instance": "bad",
                "from": USER,
                "message": ticket,
                "data": data,
            }
        )
        self.assertFalse(any(p.get("chat_id") == 16 for _, p in self.net.calls[n:]))
        self.assertEqual(
            self.room.db.execute("SELECT state FROM support_routes").fetchone(),
            ("Open",),
        )
        self.net.count = 2
        _, p = await self.say(15, "/support@search_test_bot", chat=INBOX)
        self.assertIn("Open 1", p["text"])
        self.assertEqual(p["chat_id"], INBOX["id"])

    async def choose_support(self, uid, action="name"):
        _, p = await self.say(uid, "/support")
        key = next(
            b["callback_data"]
            for row in p["reply_markup"]["inline_keyboard"]
            for b in row
            if b["callback_data"].startswith("sup:" + action + ":")
        )
        _, msg = await self.send(
            callback_query={
                "id": "support",
                "chat_instance": "test",
                "data": key,
                "from": {**USER, "id": uid},
                "message": {
                    **BASE,
                    "chat": {**CHAT, "id": uid},
                    "from": SELF,
                    "text": p["text"],
                },
            }
        )
        return msg

    async def test_support_named_flow(self):
        await self.bind_support()
        await self.choose_support(16)
        _, ack = await self.say(16, "Jobs in Patna not loading")
        sent = self.net.calls[-2][1]
        db = self.room.db
        mid, token = db.execute("SELECT mid,ticket FROM support_routes").fetchone()
        self.assertIn(token, ack["text"])
        self.assertIn(token, sent["text"])
        self.assertIn("Name · Guest", sent["text"])
        self.assertIn("· Jobs", sent["text"])
        self.assertIn("IST", sent["text"])
        self.assertEqual(sent["chat_id"], INBOX["id"])
        ticket = {
            **BASE,
            "message_id": mid,
            "chat": INBOX,
            "from": SELF,
            "text": sent["text"],
        }
        await self.say(15, "Try again please", chat=INBOX, reply_to_message=ticket)
        answer = self.net.calls[-2][1]
        self.assertEqual(answer["chat_id"], 16)
        self.assertIn(token, answer["text"])
        self.assertIn("Answered 1", (await self.say(15, "/support"))[1]["text"])
        user_reply = {
            **BASE,
            "chat": {**CHAT, "id": 16},
            "from": SELF,
            "text": answer["text"],
        }
        await self.say(16, "Same problem", reply_to_message=user_reply)
        self.assertIn(token, self.net.calls[-2][1]["text"])
        self.assertIn("Open 1", (await self.say(15, "/support"))[1]["text"])
        act = sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        await self.send(
            callback_query={
                "id": "fake",
                "chat_instance": "test",
                "data": act,
                "from": {**USER, "id": 16},
                "message": {**ticket, "chat": {**CHAT, "id": 16}},
            }
        )
        self.assertEqual(
            db.execute("SELECT state FROM support_routes").fetchone()[0], "Open"
        )
        _, closed = await self.send(
            callback_query={
                "id": "real",
                "chat_instance": "test",
                "data": act,
                "from": USER,
                "message": ticket,
            }
        )
        self.assertIn("Resolved", closed["text"])
        self.assertEqual(closed["chat_id"], 16)
        self.assertIn("Resolved 1", (await self.say(15, "/support"))[1]["text"])
        self.assertIn(
            "resolved",
            (await self.say(15, "retry", chat=INBOX, reply_to_message=ticket))[1][
                "text"
            ],
        )
        self.assertIn(
            "closed",
            (await self.say(16, "again", reply_to_message=user_reply))[1]["text"],
        )
        self.assertNotIn(
            "Guest", str(db.execute("SELECT * FROM support_routes").fetchall())
        )

    async def test_support_hidden_and_cancel(self):
        await self.bind_support()
        await self.choose_support(16, "hide")
        await self.say(16, "Video not loading")
        self.assertIn("Name · Not shared", self.net.calls[-2][1]["text"])
        self.assertNotIn("Guest", self.net.calls[-2][1]["text"])
        msg = await self.choose_support(16, "cancel")
        self.assertIn("cancelled", msg["text"])
        await self.youth(62, 13)
        await self.say(62, "/exit")
        _, p = await self.say(62, "/support")
        self.assertIn("Name hidden", p["text"])
        await self.say(62, "Please help with study")
        self.assertNotIn("Guest", self.net.calls[-2][1]["text"])
        self.assertIn("Not shared", self.net.calls[-2][1]["text"])

    async def test_support_migration(self):
        import time

        import support

        db = self.room.db
        with db:
            db.execute("DROP TABLE support_routes")
            db.execute(
                "CREATE TABLE support_routes(owner INTEGER,mid INTEGER,requester INTEGER,created INTEGER, PRIMARY KEY(owner,mid))"
            )
            db.execute(
                "INSERT INTO support_routes VALUES (15,11,16,?)", (int(time.time()),)
            )
        support.configure(self.app)
        support.configure(self.app)
        self.assertEqual(
            db.execute("SELECT ticket,state FROM support_routes").fetchone(),
            ("OLD11", "Open"),
        )

    async def test_support_disabled(self):
        self.app.bot_data["support_owner"] = 0
        _, p = await self.say(16, "/support hello")
        self.assertIn("unavailable", p["text"])
        self.assertEqual(p["chat_id"], 16)

    async def test_support_private_reply(self):
        await self.bind_support()
        p = await self.choose_support(16, "hide")
        self.assertIn("force_reply", str(p["reply_markup"]))
        parent = {
            **BASE,
            "message_id": self.app.user_data[16]["flow"]["prompt"],
            "chat": {**CHAT, "id": 16},
            "from": SELF,
            "text": p["text"],
        }
        _, p = await self.say(16, "Please delete my data", reply_to_message=parent)
        self.assertIn("Request sent", p["text"])
        sent = self.net.calls[-2][1]
        self.assertEqual(sent["chat_id"], INBOX["id"])
        self.assertIn("Please delete my data", sent["text"])
        db = self.app.bot_data["db"]
        mid = db.execute(
            "SELECT mid FROM support_routes WHERE requester=16"
        ).fetchone()[0]
        self.assertNotIn(
            "Please delete", str(db.execute("SELECT * FROM support_routes").fetchall())
        )
        ticket = {
            **BASE,
            "message_id": mid,
            "chat": INBOX,
            "from": SELF,
            "text": sent["text"],
        }
        _, p = await self.say(17, "fake", reply_to_message=ticket)
        self.assertIn("Only the assigned", p["text"])
        _, p = await self.say(
            15, "Request received", chat=INBOX, reply_to_message=ticket
        )
        self.assertIn("Reply sent", p["text"])
        result = self.net.calls[-2][1]
        self.assertEqual(result["chat_id"], 16)
        self.assertIn("Request received", result["text"])
        self.assertNotIn("User ID · 15", result["text"])
        db.execute("UPDATE support_routes SET created=0")
        _, p = await self.say(15, "retry", chat=INBOX, reply_to_message=ticket)
        self.assertIn("expired", p["text"])

    async def test_support_chat_isolation(self):
        await self.bind_support()
        await self.say(16, "/chat")
        _, p = await self.say(16, "/support secret")
        self.assertIn("/exit", p["text"])
        self.assertNotIn("secret", p["text"])
        self.assertEqual(p["chat_id"], 16)
        self.assertFalse(bot.sessions)

    async def test_support_limit_and_menu(self):
        await self.bind_support()
        _, p = await self.say(15, "/support")
        self.assertIn("inbox connected", p["text"])
        for _ in range(3):
            _, p = await self.say(16, "/support test")
            self.assertIn("Request sent", p["text"])
        _, p = await self.say(16, "/support test")
        self.assertIn("wait 5", p["text"])
        _, p = await self.say(16, "/privacy")
        self.assertIn("/support", p["text"])

    async def test_user_isolation(self):
        import hub

        await self.tap("hub:private")
        _, p = await self.send(
            message={
                **BASE,
                "chat": {**CHAT, "id": 25},
                "from": {**USER, "id": 25},
                "text": "Hi",
            }
        )
        self.assertEqual(p["text"], hub.HOME)

    @property
    def room(self):
        return self.app.bot_data["room"]

    async def say(self, uid, text="", **kw):
        m = {
            **BASE,
            "message_id": 1000 + len(self.net.calls),
            "chat": {**CHAT, "id": uid},
            "from": {**USER, "id": uid},
            **kw,
        }
        if text:
            m["text"] = text
            if text.startswith("/"):
                m["entities"] = [
                    {"type": "bot_command", "offset": 0, "length": len(text.split()[0])}
                ]
        return await self.send(message=m)

    async def press(self, uid, act, sid=None):
        if sid is None:
            sid = self.room.users[uid].sid
        response=await self.send(
            callback_query={
                "id": "abc",
                "from": {**USER, "id": uid},
                "chat_instance": "test",
                "message": {
                    **BASE,
                    "chat": {**CHAT, "id": uid},
                    "from": SELF,
                    "text": "Bot",
                },
                "data": f"rc:{act}:{sid}",
            }
        )

        p=self.room.users.get(uid)
        if act=="join" and p and p.phase=="year":
            import vacancies
            return await self.say(uid,str(vacancies.today().year-p.age))
        return response

    async def register(self, uid, gender="male", location="Patna, Bihar, India"):
        await self.say(uid, "/chat")
        await self.say(uid, "24")
        await self.say(uid, "Aman" if uid == 16 else "Sky")
        await self.press(uid, gender)
        await self.say(uid, location)
        self.assertEqual(self.room.users[uid].phase, "confirm")
        await self.press(uid, "join")

    async def pair(self):
        await self.register(16)
        self.assertEqual(self.room.users[16].phase, "wait")
        await self.register(17, "skip")
        self.assertEqual(self.room.users[16].peer, 17)
        self.assertEqual(self.room.users[17].peer, 16)

    async def test_worldwide_chat(self):
        await self.register(16, location="St. John’s, Canada")
        await self.register(17, location="دبي، الإمارات")
        profiles = {
            p["chat_id"]: p["text"]
            for m, p in self.net.calls
            if m == "sendMessage" and "Connected with" in p["text"]
        }
        self.assertIn("دبي، الإمارات", profiles[16])
        self.assertIn("St. John’s, Canada", profiles[17])
        self.assertNotIn("India", str(profiles))
        self.assertEqual((await self.say(17, "Hey!"))[1]["text"], "Hey!")

    def test_location_formats(self):
        from random_chat import scrub, valid_label

        for place in (
            "Dubai, UAE",
            "東京、日本",
            "São Paulo, Brazil",
            "Lagos",
            "Washington, D.C., USA",
            "St. Louis, Missouri, USA",
            "पटना, बिहार, भारत",
            "Zürich, Switzerland",
            "Y, France",
        ):
            self.assertTrue(valid_label(scrub(place), city=True), place)
        for bad in (
            "Delhi,,India",
            "London, UK, A, B",
            "example.org",
            "t.me",
            "123 Street",
            "Dubai, --",
            "name@example.com",
            "London...",
            "x" * 66,
        ):
            self.assertFalse(valid_label(scrub(bad), city=True), bad)
        self.assertFalse(valid_label("St. Louis"))

    async def test_live_chat(self):
        await self.pair()
        cards = [
            p
            for m, p in self.net.calls
            if m == "sendMessage" and "<b>Connected" in p.get("text", "")
        ]
        self.assertEqual(len(cards), 2)
        self.assertIn("Not shared", cards[0]["text"])
        self.assertIn("Connected with Aman", cards[1]["text"])
        self.assertIn("24 · Male", cards[1]["text"])
        self.assertIn("Patna, Bihar, India", cards[1]["text"])
        self.assertIn("/exit", str(cards[1]["reply_markup"]))
        for a, b in ((16, 17), (17, 16)):
            for message in ("Hello stranger", "Kaise ho?", "मैं ठीक हूँ 🙂"):
                m, p = await self.say(a, message)
                self.assertEqual((m, p["chat_id"]), ("sendMessage", b))
                self.assertEqual(p["text"], message)
                self.assertTrue(p["protect_content"])
        self.assertFalse(bot.sessions)
        await self.press(16, "exit")
        self.assertFalse(self.room.users)
        for act, p in self.net.calls[-2:]:
            self.assertEqual(act, "sendMessage")
            self.assertIn("Chat ended", p["text"])
            self.assertRegex(p["text"], r"· \d+:\d+")
        self.assertEqual((await self.say(17, "old match message"))[1]["chat_id"], 17)

    async def youth(self, uid, age, button=False, gender="skip", city=""):
        await self.say(uid, "/chat")
        if button:
            await self.press(uid, "age" + str(age))
        else:
            await self.say(uid, str(age))
        self.assertEqual(self.room.users[uid].phase, "gender")
        await self.press(uid, gender)
        self.assertEqual(self.room.users[uid].phase, "city")
        if city:
            await self.say(uid, city)
        else:
            await self.press(uid, "hidecity")
        self.assertEqual(self.room.users[uid].phase, "confirm")
        await self.press(uid, "join")

    async def test_youth_cross_age_profile(self):
        await self.youth(61, 10, gender="female", city="पटना")
        await self.register(80)
        self.assertEqual(self.room.users[80].phase, "wait")
        await self.youth(62, 17, gender="male", city="Dubai")
        self.assertEqual(self.room.users[61].peer, 62)
        self.assertEqual(self.room.users[62].peer, 61)
        self.assertEqual(self.room.users[80].phase, "wait")
        cards = {
            p["chat_id"]: p
            for m, p in self.net.calls
            if m == "sendMessage" and "Connected with" in p["text"]
        }
        self.assertEqual(set(cards), {61, 62})
        for uid, info in ((61, "Male · Dubai"), (62, "Female · Patna")):
            self.assertIn(info, cards[uid]["text"])
            self.assertNotIn("Media", str(cards[uid]["reply_markup"]))
            self.assertIn("10–17", cards[uid]["text"])
        _, p = await self.say(62, "Kaise ho?")
        self.assertEqual(p["chat_id"], 61)
        self.assertEqual(p["text"], "Kaise ho?")
        _, p = await self.say(61, "https://example.com")
        self.assertEqual(p["chat_id"], 61)
        self.assertFalse(self.room.users[61].offer)

    async def test_youth_profile_edit_and_skip(self):
        await self.say(61, "/chat")
        await self.press(61, "age12")
        await self.press(61, "female")
        _, preview = await self.say(61, "Patna")
        self.assertIn("Female · Patna", preview["text"])
        sid = self.room.users[61].sid
        await self.press(61, "edit")
        await self.press(61, "join", sid)
        self.assertEqual(self.room.users[61].phase, "gender")
        await self.press(61, "skip")
        _, p = await self.press(61, "hidecity")
        self.assertIn("City and gender hidden", p["text"])
        await self.press(61, "join")
        await self.youth(62, 16, gender="other")
        cards = {
            p["chat_id"]: p["text"]
            for m, p in self.net.calls
            if m == "sendMessage" and "Connected with" in p["text"]
        }
        self.assertNotIn("Female", cards[62])
        self.assertNotIn("Patna", cards[62])
        self.assertIn("Non-binary", cards[61])
        self.assertIn("City and gender hidden", cards[62])

    async def test_youth_city_validation(self):
        await self.say(61, "/chat")
        await self.say(61, "15")
        await self.press(61, "skip")
        for raw in (
            "my school",
            "https://example.com",
            "Patna 800001",
            "Patna, Bihar",
            "@FindBuddy",
            "Gandhi Road",
            "DM me",
            "t.me",
            "Aman phone",
            "Drop pin",
        ):
            await self.say(61, raw)
            self.assertEqual(self.room.users[61].phase, "city")
        await self.say(61, location={"latitude": 25.5, "longitude": 85.1})
        await self.say(
            61,
            "Patna",
            entities=[
                {
                    "type": "text_link",
                    "url": "https://example.com",
                    "offset": 0,
                    "length": 5,
                }
            ],
        )
        self.assertEqual(self.room.users[61].phase, "city")
        _, p = await self.say(61, "sao paulo")
        self.assertIn("São Paulo", p["text"])
        self.assertNotIn("Not shared", p["text"])
        self.assertEqual(self.room.users[61].phase, "confirm")

    def test_age_pools_all_pairs(self):
        import chat_safety as safety
        from random_chat import Entry

        for a in range(9, 20):
            for b in range(9, 20):
                self.assertEqual(
                    safety.compatible(Entry(1, age=a), Entry(2, age=b)),
                    (10 <= a < 18 and 10 <= b < 18) or (a >= 18 and b >= 18),
                )

    async def test_age_minimum(self):
        await self.say(16, "/chat")
        await self.say(16, "9")
        self.assertNotIn(16, self.room.users)
        self.assertTrue(self.room.banned(16))
        await self.say(16, "/chat")
        self.assertNotIn(16, self.room.users)
        self.assertIn("Government Jobs", str((await self.say(16, "/jobs"))[1]))

    async def test_age_matching_and_adult_boundary(self):
        await self.youth(61, 10, True)
        await self.youth(62, 17)
        await self.register(63)
        await self.say(64, "/chat")
        await self.say(64, "18")
        await self.say(64, "Aman")
        await self.press(64, "male")
        await self.say(64, "Patna")
        await self.press(64, "join")
        self.assertEqual(self.room.users[63].peer, 64)
        self.assertTrue(self.room.adult_pair(self.room.users[64]))
        await self.youth(65, 10)
        await self.youth(66, 17, True)
        self.assertEqual(self.room.users[61].peer, 62)
        self.assertEqual(self.room.users[65].peer, 66)
        self.assertFalse(self.room.adult_pair(self.room.users[61]))

    async def test_age_change_restart(self):
        import random_chat

        await self.youth(61, 15)
        await self.say(61, "/exit")
        second = random_chat.Room(self.room.bot, self.room.db)
        await second.begin(61)
        await second.setup(second.users[61], "18")
        self.assertNotIn(61, second.users)
        await self.register(15)
        await self.say(15, "/exit")
        await self.say(15, "/chat")
        await self.say(15, "15")
        self.assertNotIn(15, self.room.users)

    async def test_under18_media_and_links(self):
        await self.youth(61, 10)
        await self.youth(62, 17)
        for p in self.room.users.values():
            p.started -= 1800
            p.allow = True
        photo = [
            {"file_id": "big", "file_unique_id": "foo", "width": 123, "height": 123}
        ]
        for uid in (61, 62):
            p = self.room.users[uid]
            n = len(self.net.calls)
            await self.say(uid, photo=photo)
            await self.say(uid, video=VIDEO)
            await self.say(uid, "https://example.com")
            await self.say(uid, "example.com")
            await self.say(uid, "t . me / hello")
            await self.say(
                uid,
                "Hi",
                entities=[
                    {
                        "type": "text_link",
                        "offset": 0,
                        "length": 2,
                        "url": "https://example.com",
                    }
                ],
            )
            await self.say(uid, "/media")
            await self.press(uid, "media")
            await self.press(uid, "allow")
            await self.room.links.offer(p, "https://example.com")
            for method, payload in self.net.calls[n:]:
                self.assertNotIn(method, ("sendPhoto", "sendVideo", "sendInvoice"))
                self.assertNotEqual(payload.get("chat_id"), p.peer)
                self.assertNotIn("Allow media", str(payload))
            self.assertFalse(p.offer)
            self.assertFalse(p.timer_task)
        self.assertFalse(await self.checkout_link("link1_fake", uid=61))

    async def test_no_stale_minor_payment(self):
        import time

        import link_payments

        await self.youth(61, 12)
        await self.youth(62, 12)
        p = self.room.users[61]
        p.offer = link_payments.Offer(
            "link1_test",
            p.sid,
            p.peer,
            "https://example.com",
            time.monotonic() + 100,
            "old",
        )
        self.assertFalse(await self.checkout_link("link1_test", uid=61, qid="old"))
        before = len(self.net.calls)
        await self.pay_link("link1_test", uid=61)
        self.assertTrue(
            any(m == "refundStarPayment" for m, _ in self.net.calls[before:])
        )
        self.assertFalse(
            any(args.get("chat_id") == 62 for _, args in self.net.calls[before:])
        )

    async def test_minor_chat_controls(self):
        await self.youth(61, 11)
        await self.youth(62, 11)
        old = self.room.users[61].sid
        _, p = await self.press(61, "quick1")
        self.assertEqual(p["chat_id"], 62)
        self.assertEqual(p["text"], "How are you?")
        self.assertNotIn("Media", str((await self.say(61, "/chat"))[1]["reply_markup"]))
        await self.say(61, "/report")
        self.assertTrue(self.room.blocked(61, 62))
        self.assertFalse(self.room.users)
        await self.youth(61, 11)
        await self.youth(63, 11)
        _, p = await self.press(61, "quick1", old)
        self.assertNotEqual(p.get("chat_id"), 63)
        await self.say(61, "/exit")
        self.assertFalse(self.room.users)

    async def test_youth_typed_languages(self):
        await self.youth(61, 10, True)
        await self.youth(62, 10)
        for a, b in [(61, 62), (62, 61)]:
            for msg in (
                "Hey! How are you?",
                "Kaise ho bhai?",
                "मैं ठीक हूँ 🙂",
                "I like cricket.",
            ):
                method, response = await self.say(a, msg)
                self.assertEqual(
                    (method, response["chat_id"], response["text"]),
                    ("sendMessage", b, msg),
                )
                self.assertTrue(response["protect_content"])
                self.assertTrue(response["link_preview_options"]["is_disabled"])
        self.assertFalse(self.room.users[61].allow)
        self.assertFalse(self.room.users[62].offer)

    async def test_youth_typed_filters(self):
        from chat_safety import plain_text

        for sample in (
            "https://example.com",
            "user@site.com",
            "telegram.me/test",
            "example。org",
            "examp\u200ble.com",
            "t dot me",
            "WWW EXAMPLE COM",
            "https：／／example．org",
            "my school name is",
            "मेरा घर",
            "mera naam",
            "my address is",
            "send your pic",
            "send me your address",
            "@someone",
            "photo bhejo",
            "अपना नंबर भेजो",
            "what is your phone number",
            "let's meet",
            "nine eight seven six",
            "call me",
            "123 456",
            "१२३४५६७८९०",
            "i n s t a",
            "ig:profile",
            "x" * 501,
        ):
            self.assertIsNone(plain_text(sample), sample)
        await self.youth(61, 13)
        await self.youth(62, 13)
        for sample in (
            "hello@example.org",
            "send your photo",
            "https://example.com",
            "@test",
            "WhatsApp",
            "my school name is hello",
        ):
            method, response = await self.say(61, sample)
            self.assertEqual((method, response["chat_id"]), ("sendMessage", 61))
        self.assertFalse(self.room.users[61].offer)
        self.assertFalse(bot.sessions)

    async def test_youth_support(self):
        await self.bind_support()
        await self.youth(61, 16)
        await self.say(61, "/exit")
        n = len(self.net.calls)
        await self.say(61, "/support example.org")
        self.assertFalse(
            any(p.get("chat_id") in (15, INBOX["id"]) for _, p in self.net.calls[n:])
        )
        _, p = await self.say(61, "/support Delete my data")
        self.assertIn("Request sent", p["text"])
        mid = self.room.db.execute(
            "SELECT mid FROM support_routes WHERE requester=61"
        ).fetchone()[0]
        ticket = {
            **BASE,
            "message_id": mid,
            "chat": INBOX,
            "from": SELF,
            "text": self.net.calls[-2][1]["text"],
        }
        _, p = await self.say(
            15, "https://example.org", chat=INBOX, reply_to_message=ticket
        )
        self.assertEqual(p["chat_id"], INBOX["id"])
        self.assertIn("Restricted", p["text"])

    async def test_age_explicit_boundary(self):
        import chat_safety

        db = self.room.db
        self.assertTrue(chat_safety.record(db, 61, 17))
        self.assertFalse(chat_safety.record(db, 61, 18))
        self.assertTrue(chat_safety.restricted(db, 61))
        db.execute(
            "UPDATE chat_age_band SET entered=entered-? WHERE uid=61",
            (chat_safety.YEAR,),
        )
        self.assertTrue(chat_safety.record(db, 61, 18))
        self.assertFalse(chat_safety.restricted(db, 61))
        self.assertFalse(chat_safety.record(db, 61, 13))
        self.assertFalse(chat_safety.record(db, 61, 18))

    async def test_under18_all_attachments(self):
        await self.youth(61, 14)
        await self.youth(62, 14)
        file = {"file_id": "file", "file_unique_id": "uid"}
        payloads = [
            {"document": dict(file, file_name="photo.jpg")},
            {"animation": dict(file, duration=2, width=90, height=90)},
            {"contact": {"phone_number": "12345678", "first_name": "Test"}},
            {"location": {"latitude": 1.2, "longitude": 3.4}},
            {"voice": dict(file, duration=2)},
            {"video_note": dict(file, duration=2, length=60)},
            {
                "photo": [dict(file, width=45, height=55)],
                "caption": "https://example.com",
            },
            {"video": VIDEO, "caption": "Hi"},
        ]
        for payload in payloads:
            method, p = await self.say(61, **payload)
            self.assertEqual((method, p["chat_id"]), ("sendMessage", 61))
        self.assertFalse(self.room.users[61].timer_task)

    async def test_no_early_join(self):
        await self.say(16, "/chat")
        await self.press(16, "join")
        self.assertEqual(self.room.users[16].phase, "age")
        await self.say(16, "@realuser")
        self.assertEqual(self.room.users[16].phase, "age")
        await self.say(16, "24")
        await self.say(16, "Aman")
        await self.press(16, "female")
        await self.say(16, "12 Example Street")
        self.assertEqual(self.room.users[16].phase, "city")
        await self.say(16, "/exit")
        self.assertNotIn(16, self.room.users)

    def test_countdown_rounding_at_second_boundaries(self):
        import random_chat as rc

        p = rc.Entry(16, started=86.642707087)
        for elapsed in range(61):
            with patch("random_chat.now", return_value=p.started + elapsed):
                self.assertEqual(rc.seconds_left(p), 60 - elapsed)
        with patch("random_chat.now", return_value=p.started + 59.9999999):
            self.assertEqual(rc.seconds_left(p), 1)

    async def test_early_media_timer(self):
        await self.pair()
        a, b = self.room.users[16], self.room.users[17]
        photo = [
            {"file_id": "big", "file_unique_id": "foo", "width": 123, "height": 123}
        ]
        before = len(self.net.calls)
        with patch("random_chat.now", return_value=a.started + 40):
            await self.say(16, photo=photo)
            task = a.timer_task
            self.assertIsNotNone(task)
            self.assertNotEqual(a.floor, a.timer_id)
            await self.say(16, video=VIDEO)
            await self.say(16, "/media")
            self.assertIs(a.timer_task, task)
            self.assertIsNone(b.timer_task)
            notices = [p for m, p in self.net.calls[before:] if m == "sendMessage"]
            self.assertEqual(len(notices), 1)
            self.assertEqual(notices[0]["chat_id"], 16)
            self.assertIn("00:20", notices[0]["text"])
            self.assertNotIn("Allow media", str(notices))
            self.assertFalse(
                any(m in ("sendPhoto", "sendVideo") for m, _ in self.net.calls[before:])
            )
            await self.say(17, video=VIDEO)
            other_task = b.timer_task
            self.assertIsNotNone(other_task)
            self.assertNotEqual(task, other_task)
            self.assertEqual((await self.say(17, "still here"))[1]["chat_id"], 16)
            await self.say(17, "/exit")
            self.assertTrue(task.done() and other_task.done())
            self.assertEqual((a.timer_id, b.timer_id), (0, 0))
            self.assertFalse(self.room.users)

    async def test_live_timer_ticks_and_resend(self):
        import random_chat as rc

        await self.pair()
        a, b = self.room.users[16], self.room.users[17]
        clock = [a.started + 56.25]

        async def advance(seconds):
            clock[0] += seconds

        before = len(self.net.calls)
        with (
            patch("random_chat.now", side_effect=lambda: clock[0]),
            patch("random_chat.asyncio", wraps=asyncio) as loop,
        ):
            loop.sleep = advance
            await self.say(16, video=VIDEO)
            timer_id = a.timer_id
            await asyncio.wait_for(a.timer_task, timeout=2)
            updates = [
                p
                for m, p in self.net.calls[before:]
                if m == "editMessageText" and p["message_id"] == timer_id
            ]
            self.assertEqual(
                [p["text"] for p in updates], [rc.timer_text(i) for i in (3, 2, 1, 0)]
            )
            self.assertTrue(all(p["chat_id"] == 16 for p in updates))
            self.assertTrue(all("Allow media" not in str(p) for p in updates[:-1]))
            self.assertIn("Allow media", str(updates[-1]))
            self.assertFalse(a.allow or b.allow)
            await self.press(16, "allow")
            self.assertFalse(b.allow)
            await self.press(17, "allow")
            self.assertTrue(a.allow and b.allow)
            self.assertFalse(any(m == "sendVideo" for m, _ in self.net.calls[before:]))
            self.assertEqual((await self.say(16, video=VIDEO))[0], "sendVideo")

    async def test_timer_retry_after_skips_missed_seconds(self):
        from telegram.error import RetryAfter

        await self.pair()
        a = self.room.users[16]
        a.timer_id = 701
        values = [a.started + 56]

        async def advance(delay):
            values[0] += delay

        with (
            patch("random_chat.now", side_effect=lambda: values[0]),
            patch("random_chat.asyncio", wraps=asyncio) as loop,
            patch.object(
                type(self.room.bot),
                "edit_message_text",
                side_effect=[RetryAfter(2), True, True],
            ) as edit,
        ):
            loop.sleep = advance
            await self.room.run_timer(a, a.sid, 701, 4)
            self.assertEqual(edit.await_count, 3)
            self.assertIn("00:01", edit.await_args_list[1].kwargs["text"])
            self.assertIn("00:00", edit.await_args_list[2].kwargs["text"])
            self.assertFalse(a.allow)

    async def test_double_consent(self):
        await self.pair()
        await self.press(16, "allow")
        self.assertFalse(self.room.users[16].allow)
        self.assertIn("locked", (await self.say(17, video=VIDEO))[1]["text"])
        for p in self.room.users.values():
            p.started -= 61
        await self.press(16, "allow")
        self.assertNotEqual((await self.say(17, video=VIDEO))[0], "sendVideo")
        await self.press(17, "allow")
        method, p = await self.say(17, video=VIDEO)
        self.assertEqual((method, p["chat_id"]), ("sendVideo", 16))
        self.assertTrue(p["has_spoiler"])
        photo = [
            {"file_id": "big", "file_unique_id": "foo", "width": 123, "height": 123}
        ]
        self.assertEqual((await self.say(16, photo=photo))[0], "sendPhoto")
        await self.press(16, "deny")
        self.assertFalse(self.room.users[17].allow)
        self.assertNotEqual((await self.say(16, photo=photo))[0], "sendPhoto")

    async def test_edit_before_matching(self):
        await self.say(16, "/chat")
        await self.say(16, "24")
        await self.say(16, "Aman")
        await self.press(16, "male")
        await self.say(16, "Patna")
        sid = self.room.users[16].sid
        await self.press(16, "edit")
        self.assertEqual(self.room.users[16].phase, "name")
        self.assertNotEqual(self.room.users[16].sid, sid)
        await self.press(16, "join", sid)
        self.assertEqual(self.room.users[16].phase, "name")
        await self.say(16, "Sky")
        self.assertEqual(self.room.users[16].name, "Sky")

    async def test_exit_before_new_chat(self):
        await self.pair()
        sid = self.room.users[16].sid
        await self.register(18)
        self.assertNotIn("next", bot.COMMANDS)
        for command in ("/next", "/chat", "/menu", "/start", "/next@search_test_bot"):
            _, result = await self.say(16, command)
            self.assertIn("/exit", result["text"])
            self.assertNotIn("New chat", str(result))
            self.assertEqual(self.room.users[16].sid, sid)
            self.assertEqual(self.room.users[17].peer, 16)
            self.assertEqual(self.room.users[18].phase, "wait")
        for action in ("next", "join", "edit"):
            await self.press(16, action, sid)
        for payload in ("hub:chat", "hub:home", "menu", "hub:videos"):
            await self.send(
                callback_query={
                    "id": "old",
                    "from": {**USER, "id": 16},
                    "chat_instance": "test",
                    "message": {
                        **BASE,
                        "chat": {**CHAT, "id": 16},
                        "from": SELF,
                        "text": "old menu",
                    },
                    "data": payload,
                }
            )
        await self.room.join(self.room.users[16])
        await self.room.begin(16)
        self.assertEqual(self.room.users[16].peer, 17)
        self.assertEqual(self.room.users[17].peer, 16)
        self.assertEqual(self.room.users[18].phase, "wait")
        self.assertEqual((await self.say(16, "same partner"))[1]["chat_id"], 17)
        await self.say(16, "/exit")
        self.assertNotIn(16, self.room.users)
        self.assertNotIn(17, self.room.users)
        self.assertEqual(self.room.users[18].phase, "wait")
        self.assertIn("New chat", str(self.net.calls[-1][1]["reply_markup"]))
        await self.register(16)
        self.assertTrue(
            any(
                a == "editMessageReplyMarkup" and "New chat" not in str(p)
                for a, p in self.net.calls
            )
        )
        self.assertEqual(self.room.users[16].peer, 18)
        self.assertFalse(self.room.users[16].allow)
        await self.press(16, "exit", sid)
        self.assertEqual(self.room.users[16].peer, 18)
        self.assertIn(
            "skipped", (await self.say(16, "previous", message_id=30))[1]["text"]
        )
        self.assertEqual((await self.say(16, "new message"))[1]["chat_id"], 18)
        await self.say(16, "/stop")
        self.assertFalse(self.room.users)

    async def test_active_safety_exit(self):
        await self.pair()
        await self.register(18)
        await self.say(16, "/report")
        self.assertTrue(self.room.blocked(16, 17))
        self.assertEqual(set(self.room.users), {18})
        self.assertEqual(self.room.users[18].phase, "wait")

    async def test_moderation(self):
        await self.pair()
        sid = self.room.users[16].sid
        await self.say(17, "/exit")
        await self.press(16, "report", sid)
        self.assertTrue(self.room.blocked(17, 16))
        await self.press(16, "abuse", sid)
        self.assertIn("abuse", (await self.say(15, "/reports"))[1]["text"])
        self.assertIn("Admin access", (await self.say(16, "/reports"))[1]["text"])
        await self.say(15, "/ban 17")
        self.assertTrue(self.room.banned(17))
        await self.say(15, "/unban 17")
        self.assertFalse(self.room.banned(17))
        await self.say(15, "/resolve 1")
        self.assertIn("No open", (await self.say(15, "/reports"))[1]["text"])
        self.room.last.clear()
        await self.register(16)
        await self.register(17)
        self.assertTrue(all(p.phase == "wait" for p in self.room.users.values()))

    async def test_guard(self):
        await self.pair()
        for t in [
            "go to https://example.com",
            "@somebody",
            "/find abc",
            "123 456 7890",
        ]:
            self.assertEqual((await self.say(16, t))[1]["chat_id"], 16)
        _, p = await self.say(16, location={"latitude": 0.0, "longitude": 0.0})
        self.assertEqual(p["chat_id"], 16)
        await self.say(
            16,
            "hello",
            forward_origin={
                "type": "channel",
                "date": 1750000000,
                "chat": CHANNEL,
                "message_id": 48,
            },
        )
        self.assertIn("original", self.net.calls[-1][1]["text"])
        self.assertFalse(bot.sessions)
        for p in self.room.users.values():
            p.seen -= 1300
        await self.room.expire()
        self.assertFalse(self.room.users)

    async def test_timeout_wait(self):
        await self.register(16)
        self.room.users[16].seen -= 7200
        await self.room.expire()
        self.assertEqual(self.room.users[16].phase, "wait")
        await self.register(17)
        self.assertEqual(self.room.users[16].peer, 17)

    async def test_native_messages(self):
        await self.pair()
        status = [
            p
            for m, p in self.net.calls
            if m == "sendMessage" and "Connected with" in p["text"]
        ]
        self.assertEqual(len(status), 2)
        for p in status:
            self.assertTrue(p["protect_content"])
            self.assertIn("Media in 60s", p["text"])
            keyboard = p["reply_markup"]["inline_keyboard"]
            self.assertEqual(
                [[item["text"] for item in row] for row in keyboard],
                [["Media", "Block", "Report", "/exit"]],
            )
        await self.say(16, "/exit")
        for method, p in self.net.calls[-2:]:
            self.assertEqual(method, "sendMessage")
            self.assertIn("New chat", str(p["reply_markup"]))
        self.assertFalse(any(m == "sendPhoto" for m, _ in self.net.calls))

    async def test_countdown_and_consent(self):
        await self.pair()
        a, b = self.room.users[16], self.room.users[17]
        start = a.started
        with patch("random_chat.now", return_value=start + 2):
            await self.press(16, "media")
            self.assertEqual(self.net.calls[-1][0], "answerCallbackQuery")
            self.assertIn("58s", self.net.calls[-1][1]["text"])
        for second, expected in [
            (15, "45s"),
            (30, "30s"),
            (45, "15s"),
            (60, "Both must agree"),
        ]:
            with patch("random_chat.now", return_value=start + second):
                before = len(self.net.calls)
                await self.room.refresh_countdowns()
                await self.room.refresh_countdowns()
                self.assertEqual(len(self.net.calls), before + 2)
                for method, p in self.net.calls[-2:]:
                    self.assertEqual(method, "editMessageText")
                    self.assertEqual(
                        p["message_id"], self.room.users[p["chat_id"]].floor
                    )
                    self.assertIn(expected, p["text"])
                    self.assertNotIn("New chat", str(p))
        self.assertFalse(a.allow or b.allow)
        with patch("random_chat.now", return_value=start + 61):
            await self.press(16, "allow")
            self.assertEqual(b.status, "Media request received")
            await self.press(17, "allow")
            self.assertEqual(a.status, b.status)
            self.assertEqual(b.status, "Media on")
            await self.press(16, "deny")
            self.assertFalse(a.allow or b.allow)
            self.assertIn("Both must agree", a.status)
            await self.say(16, "/exit")
            before = len(self.net.calls)
            await self.room.refresh_status(a)
            await self.room.refresh_countdowns()
            self.assertEqual(len(self.net.calls), before)

    async def test_native_script_support(self):
        from random_chat import Entry, join_text

        p = Entry(1, name="अमन", city="पटना, बिहार, भारत", age=24)
        self.assertIn("अमन", join_text(p, "Media on"))
        p.name = "李明"
        self.assertIn("李明", join_text(p, "Media on"))

    async def test_failed_status_edit(self):
        from telegram.error import BadRequest

        await self.pair()
        a = self.room.users[16]
        a.started -= 31
        with patch.object(
            type(self.room.bot),
            "edit_message_text",
            side_effect=BadRequest("unavailable"),
        ):
            await self.room.refresh_countdowns()
            await self.press(16, "allow")
            self.assertFalse(a.allow)
            self.assertEqual(a.peer, 17)
            await self.say(17, "/exit")
            self.assertFalse(self.room.users)

    async def checkout_link(self, payload, uid=16, amount=1, currency="XTR", qid="pc1"):
        method, body = await self.send(
            pre_checkout_query={
                "id": qid,
                "from": {**USER, "id": uid},
                "currency": currency,
                "total_amount": amount,
                "invoice_payload": payload,
            }
        )
        self.assertEqual(method, "answerPreCheckoutQuery")
        return body["ok"]

    async def pay_link(self, payload, uid=16, charge="test-star-1", amount=1):
        return await self.say(
            uid,
            successful_payment={
                "currency": "XTR",
                "total_amount": amount,
                "invoice_payload": payload,
                "telegram_payment_charge_id": charge,
                "provider_payment_charge_id": "",
            },
        )

    async def link_invoice(self, url="https://example.com/video?a=1&b=2"):
        method, p = await self.say(
            16, url, entities=[{"type": "url", "offset": 0, "length": len(url)}]
        )
        self.assertEqual(method, "sendInvoice")
        self.assertEqual(p["chat_id"], 16)
        self.assertEqual(p["currency"], "XTR")
        self.assertEqual([item["amount"] for item in p["prices"]], [1])
        self.assertNotIn(url, p["payload"])
        return p["payload"]

    async def test_one_star_one_link(self):
        await self.pair()
        n = len(self.net.calls)
        url = "https://example.com/video?a=1&b=2"
        payload = await self.link_invoice(url)
        self.assertFalse(await self.checkout_link(payload, uid=17))
        self.assertFalse(await self.checkout_link(payload, amount=2))
        self.assertFalse(await self.checkout_link(payload, currency="INR"))
        self.assertTrue(await self.checkout_link(payload))
        self.assertFalse(await self.checkout_link(payload, qid="another"))
        self.assertFalse(any(p.get("chat_id") == 17 for m, p in self.net.calls[n:]))
        await self.pay_link(payload)
        await self.pay_link(payload)
        sent = [
            p
            for m, p in self.net.calls[n:]
            if m == "sendMessage" and p["chat_id"] == 17
        ]
        self.assertEqual([p["text"] for p in sent], [url])
        self.assertTrue(sent[0]["protect_content"])
        self.assertFalse(await self.checkout_link(payload))
        other = await self.link_invoice(url)
        self.assertNotEqual(payload, other)
        self.assertEqual((await self.say(16, "Hi again"))[1]["chat_id"], 17)
        self.assertNotIn(
            url, str(self.room.db.execute("SELECT * FROM link_receipts").fetchall())
        )

    async def test_new_match_does_not_receive_paid_link(self):
        await self.pair()
        payload = await self.link_invoice()
        self.assertTrue(await self.checkout_link(payload))
        await self.say(16, "/exit")
        await self.register(18)
        await self.register(16)
        n = len(self.net.calls)
        await self.pay_link(payload)
        await self.pay_link(payload)
        self.assertEqual(
            [p["user_id"] for m, p in self.net.calls[n:] if m == "refundStarPayment"],
            [16],
        )
        self.assertFalse(any(p.get("chat_id") == 18 for _, p in self.net.calls[n:]))
        self.assertIn("refunded", (await self.say(16, "/paysupport"))[1]["text"])

    async def test_link_restrictions(self):
        await self.pair()
        for t in (
            "https://t.me/person",
            "@somebody",
            "https://one.org https://two.org",
            "user@example.com",
            "www.example.com@other.com",
            "1234567890",
        ):
            method, p = await self.say(16, t)
            self.assertEqual((method, p["chat_id"]), ("sendMessage", 16))
        self.assertEqual(
            (
                await self.say(
                    16,
                    "here",
                    entities=[
                        {
                            "type": "text_link",
                            "offset": 0,
                            "length": 4,
                            "url": "https://example.com",
                        }
                    ],
                )
            )[1]["chat_id"],
            16,
        )

    async def test_link_expiry_and_replacement(self):
        await self.pair()
        original = await self.link_invoice()
        newer = await self.link_invoice("www.example.org")
        self.assertFalse(await self.checkout_link(original))
        self.room.users[16].offer.expires -= 301
        self.assertFalse(await self.checkout_link(newer))
        self.assertIn("1 Telegram Star", (await self.say(16, "/terms"))[1]["text"])

    async def test_payment_support_and_refund(self):
        await self.pair()
        payload = await self.link_invoice()
        await self.checkout_link(payload)
        await self.pay_link(payload)
        self.assertIn("not found", (await self.say(17, "/paysupport 1"))[1]["text"])
        self.assertIn("saved", (await self.say(16, "/paysupport 1"))[1]["text"])
        self.assertIn("Admin access", (await self.say(16, "/payrefund 1"))[1]["text"])
        self.assertIn("user 16", (await self.say(15, "/payissues"))[1]["text"])
        await self.say(15, "/payrefund 1")
        await self.say(15, "/payrefund 1")
        self.assertEqual(
            len([1 for m, p in self.net.calls if m == "refundStarPayment"]), 1
        )
        self.assertIn("refunded", (await self.say(16, "/paysupport"))[1]["text"])

    async def test_paid_link_failed_delivery(self):
        from telegram.error import Forbidden

        await self.pair()
        payload = await self.link_invoice()
        await self.checkout_link(payload)
        send = self.room.say

        async def fail(uid, *args):
            if uid == 17:
                raise Forbidden("Blocked")
            return await send(uid, *args)

        with patch.object(self.room, "say", side_effect=fail):
            await self.pay_link(payload)
        self.assertEqual([m for m, _ in self.net.calls].count("refundStarPayment"), 1)
        self.assertIsNone(self.room.users[16].offer)

    async def test_missing_checkout_or_wrong_receipt(self):
        await self.pair()
        payload = await self.link_invoice()
        n = len(self.net.calls)
        await self.pay_link(payload)
        self.assertTrue(await self.checkout_link(payload))
        await self.pay_link(payload, charge="wrong-price", amount=2)
        self.assertFalse(any(p.get("chat_id") == 17 for _, p in self.net.calls[n:]))
        self.assertEqual([m for m, _ in self.net.calls].count("refundStarPayment"), 2)

    async def test_failed_refund_requires_admin(self):
        from telegram.error import TelegramError

        await self.pair()
        payload = await self.link_invoice()
        await self.checkout_link(payload)
        await self.say(16, "/exit")
        with patch.object(
            type(self.room.bot),
            "refund_star_payment",
            side_effect=TelegramError("offline"),
        ):
            await self.pay_link(payload)
        self.assertIn("refund_pending", (await self.say(15, "/payissues"))[1]["text"])
        await self.say(15, "/payrefund 1")
        self.assertIn("refunded", (await self.say(16, "/paysupport"))[1]["text"])
        self.assertIn("No open", (await self.say(15, "/payissues"))[1]["text"])

    async def test_chat_text_stays_free_after_link(self):
        await self.pair()
        await self.link_invoice()
        method, body = await self.say(16, "Hello")
        self.assertEqual(
            (method, body["chat_id"], body["text"]), ("sendMessage", 17, "Hello")
        )
        self.assertFalse(self.room.users[16].allow)
