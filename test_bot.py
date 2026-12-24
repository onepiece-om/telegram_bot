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
        await self.message(
            "/find Demo", {"type": "group", "id": -42, "title": "Public"}
        )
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

    async def test_split_jobs(self):
        _, p = await self.tap("hub:jobs")
        self.assertIn("Government Jobs", str(p["reply_markup"]))
        self.assertIn("Private Jobs", str(p["reply_markup"]))
        _, p = await self.message("Accountant")
        self.assertIn("Kis type", p["text"])
        self.assertFalse(bot.sessions)

    async def test_govt(self):
        import resources

        doc = '<a href="/abc.pdf">Recruitment notice Assistant Engineer</a><a href="https://example.com/fake.pdf">Recruitment notice Assistant</a>'
        with patch.object(resources, "request", return_value=doc) as req:
            await self.tap("hub:govt")
            await self.tap("hub:bihar")
            _, p = await self.message("Assistant")
            self.assertEqual(req.await_count, 3)
            for call in req.await_args_list:
                self.assertIn("bihar.gov.in", call.args[1])
            self.assertIn("abc.pdf", str(p))
            self.assertNotIn("fake.pdf", str(p))
            self.assertNotIn("Indeed", str(p))
            self.assertNotIn("linkedin", str(p))
            await self.message("/govt SSC CGL")
            self.assertEqual(req.await_count, 3)

    async def test_private_city(self):
        import resources

        jobs = {
            "jobs": [
                {
                    "absolute_url": "https://example.com/local",
                    "title": "Accountant",
                    "location": {"name": "Patna"},
                },
                {
                    "absolute_url": "https://example.com/elsewhere",
                    "title": "Accountant",
                    "location": {"name": "Delhi"},
                },
            ]
        }
        with patch.object(resources, "request", return_value=jobs) as req:
            await self.tap("hub:private")
            _, p = await self.message("Accountant in Patna")
            self.assertIn("https://example.com/local", str(p))
            self.assertNotIn("elsewhere", str(p))
            self.assertIn("location=Patna", str(p))
            self.assertNotIn("BPSC", str(p))
            self.assertTrue(
                all("greenhouse.io" in c.args[1] for c in req.await_args_list)
            )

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
                ("/govt teacher", "Search official sites"),
                ("/private Manager", "Indeed"),
                ("/study gravity", "Notes · PDF"),
            ]:
                _, p = await self.message(cmd)
                self.assertIn(expected, str(p["reply_markup"]))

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
        return await self.send(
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

    async def register(self, uid, gender="male", location="Patna, Bihar, India"):
        await self.say(uid, "/chat")
        await self.say(uid, "Aman" if uid == 16 else "Sky")
        await self.say(uid, "24")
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

    async def test_only_adults(self):
        await self.say(16, "/chat")
        await self.say(16, "Aman")
        await self.say(16, "16")
        self.assertNotIn(16, self.room.users)
        self.assertTrue(self.room.banned(16))
        await self.say(16, "/chat")
        self.assertNotIn(16, self.room.users)
        self.assertIn("Government Jobs", str((await self.say(16, "/jobs"))[1]))

    async def test_no_early_join(self):
        await self.say(16, "/chat")
        await self.press(16, "join")
        self.assertEqual(self.room.users[16].phase, "name")
        await self.say(16, "@realuser")
        self.assertEqual(self.room.users[16].phase, "name")
        await self.say(16, "Aman")
        await self.say(16, "24")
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
        await self.say(16, "Aman")
        await self.say(16, "24")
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
        self.room.users[16].seen -= 601
        await self.register(17)
        self.assertNotIn(16, self.room.users)
        self.assertEqual(self.room.users[17].phase, "wait")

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
