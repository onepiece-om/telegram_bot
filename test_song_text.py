"""Offline dispatcher tests. Placeholder text and synthetic video IDs only."""

import unittest
from unittest.mock import patch
from telegram import Update
import test_bot as f
import test_disk_import as fixtures
import song_text as s

VID = "YtTestId012"
LINK = "https://youtu.be/" + VID + "?si=X"
ROW = dict(
    trackName="Gulabi Kagaz",
    artistName="Demo Artist",
    plainLyrics="First demo line\nSecond demo line",
)


class Songs(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.DiskTest.asyncSetUp
    asyncTearDown = fixtures.DiskTest.asyncTearDown
    dispatch = fixtures.DiskTest.dispatch

    async def test_formats(self):
        for url in [
            LINK,
            "https://music.youtube.com/watch?v=" + VID + "&list=abc",
            "https://youtube.com/shorts/" + VID,
            "www.youtube.com/watch?v=" + VID,
            "https://m.youtube.com/watch?v=" + VID,
        ]:
            self.assertEqual(s.youtube_id(url), VID)
        for url in [
            "https://youtu.be.evil/" + VID,
            "https://youtube.com@evil.org/watch?v=" + VID,
            "https://youtu.be/abc",
            "https://youtube.com/watch?v=" + VID + "&v=" + VID,
            "http://127.0.0.1/" + VID,
        ]:
            self.assertIsNone(s.youtube_id(url))

    async def test_direct(self):
        with patch.object(s.sources, "YOUTUBE_API_KEY", ""), patch.object(
            s,
            "read",
            side_effect=[
                {
                    "title": "Gulabi Kagaz (Official Video) | Demo Artist",
                    "author_name": "Demo",
                },
                [ROW],
            ],
        ) as read:
            n, p = await self.dispatch("/lyrics " + LINK, topic=7)
        self.assertEqual(
            (n, p["text"], p["message_thread_id"]),
            ("sendMessage", ROW["plainLyrics"], 7),
        )
        self.assertEqual(read.await_count, 2)
        self.assertEqual(read.await_args_list[1].kwargs, {"track_name": "Gulabi Kagaz"})
        self.assertNotIn("?si", str(read.await_args_list))
        self.assertEqual(
            [k for k, _ in self.net.calls if k.startswith("send")], ["sendMessage"]
        )
        self.direct.assert_not_called()
        self.media.assert_not_called()

    async def test_reply_and_private(self):
        with patch.object(
            s, "lookup", return_value=[(10, "Song", "Artist", "Text only")]
        ) as fetch:
            for cmd in [
                "lyrics " + LINK,
                "/lyrics@search_test_bot " + LINK,
                "/lyrics",
                "LYRICS",
            ]:
                reply = (
                    {}
                    if " " in cmd
                    else {
                        "reply_to_message": {
                            **f.BASE,
                            "from": f.USER,
                            "chat": f.CHAT,
                            "text": LINK,
                        }
                    }
                )
                n, p = await self.dispatch(cmd, **reply)
                self.assertEqual(p.get("text"), "Text only")
                self.assertEqual(fetch.await_args.args[1], VID)
        self.media.assert_not_called()

    async def test_invalid(self):
        with patch.object(s, "lookup") as fetch:
            _, p = await self.dispatch("/lyrics https://example.com/invalid", 7)
            self.assertIn("YouTube", p["text"])
            fetch.assert_not_called()
            self.media.assert_not_called()

    async def test_owner_only(self):
        with patch.object(s, "lookup") as fetch:
            await self.dispatch("/lyrics " + LINK, uid=16)
            await self.dispatch("/lyrics " + LINK, topic=7, uid=16)
            self.net.count = 3
            await self.dispatch("/lyrics " + LINK, topic=7)
            fetch.assert_not_called()

    async def test_ambiguity(self):
        with patch.object(
            s,
            "lookup",
            return_value=[
                (6, "Gulabi Kagaz", "Artist A", "Version A"),
                (6, "Gulabi Kagaz", "Artist B", "Version B"),
            ],
        ):
            _, p = await self.dispatch("/lyrics " + LINK, 7)
        data = p["reply_markup"]["inline_keyboard"][1][0]["callback_data"]
        q = {
            "id": "q",
            "chat_instance": "x",
            "data": data,
            "from": f.USER,
            "message": {
                **f.BASE,
                "from": f.SELF,
                "chat": fixtures.GROUP,
                "text": p["text"],
                "is_topic_message": True,
                "message_thread_id": 7,
            },
        }
        for uid in [16, 15, 15]:
            q["from"] = {**f.USER, "id": uid}
            await self.app.process_update(
                Update.de_json({"update_id": 18, "callback_query": q}, self.app.bot)
            )
            if uid == 16:
                self.assertNotIn("Version B", str(self.net.calls))
        self.assertEqual(
            [p["text"] for n, p in self.net.calls if n == "sendMessage"],
            ["Kaunsa version?", "Version B"],
        )

    async def test_matching(self):
        self.assertEqual(
            s.queries("गुलाबी कागज़ (Full Video) | Demo")[0], "गुलाबी कागज़"
        )
        self.assertNotEqual(s.norm("गीत"), s.norm("गत"))
        self.assertEqual(s.choose([ROW], "Different Title", "Demo Artist"), [])
        self.assertEqual(
            s.choose([dict(ROW, instrumental=True)], "Gulabi Kagaz", "Demo Artist"), []
        )
        self.assertEqual(
            s.choose(
                [dict(ROW, artistName="Person B"), ROW],
                "Gulabi Kagaz",
                "Demo Artist - Topic",
            )[0][2],
            "Demo Artist",
        )
        self.assertFalse(
            s.choose(
                [dict(ROW, trackName="Gulabi Kagaz (Remix)")],
                "Gulabi Kagaz",
                "Demo Artist",
            )
        )

    async def test_fallback(self):
        with patch.object(s.sources, "YOUTUBE_API_KEY", "stub"), patch.object(
            s,
            "read",
            side_effect=[
                ValueError(),
                {"title": "Demo Artist - Gulabi Kagaz"},
                [],
                [ROW],
            ],
        ):
            n, p = await self.dispatch("/lyrics " + LINK)
        self.assertEqual(p["text"], ROW["plainLyrics"])

    async def test_unavailable(self):
        with patch.object(s, "lookup", side_effect=[TimeoutError(), []]):
            _, p = await self.dispatch("/lyrics " + LINK, 7)
            self.assertIn("try", p["text"])
            _, p = await self.dispatch("/lyrics " + LINK, 7)
            self.assertIn("nahi mile", p["text"])

    async def test_splitting(self):
        text = "🌸 demo\n" * 900
        with patch.object(s, "lookup", return_value=[(11, "Demo", "Singer", text)]):
            await self.dispatch("/lyrics " + LINK, 7)
        parts = [p["text"] for n, p in self.net.calls if n == "sendMessage"]
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(len(t.encode("utf-16-le")) <= 8192 for t in parts))

    async def test_local_http(self):
        from aiohttp import web, ClientSession

        async def endpoint(r):
            if r.path == "/meta":
                return web.json_response(
                    dict(title="Demo Artist - Gulabi Kagaz", author_name="Demo Artist")
                )
            if r.query.get("track_name") == "Gulabi Kagaz":
                return web.json_response([ROW])
            return web.json_response([])

        app = web.Application()
        app.router.add_get("/{path}", endpoint)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        root = "http://127.0.0.1:" + str(runner.addresses[0][1])
        with patch.object(s, "OEMBED", root + "/meta"), patch.object(
            s, "SEARCH", root + "/search"
        ), patch.object(s.sources, "YOUTUBE_API_KEY", ""):
            async with ClientSession() as session:
                results = await s.lookup(session, VID)
        self.assertEqual(results[0][3], ROW["plainLyrics"])
