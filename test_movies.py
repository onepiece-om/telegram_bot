"""Offline movie filters and Telegram navigation. No tokens or live requests."""

import unittest
from unittest.mock import patch
import sources as src
import test_bot as t
import bot_final as bot


class DurationTests(unittest.IsolatedAsyncioTestCase):
    def test_time_units(self):
        for value in [
            "1:30:00",
            "90:00",
            "PT1H30M",
            "5400.7",
            5400,
            "90 minutes",
            "1 hr 30 min",
        ]:
            self.assertEqual(src.runtime_seconds(value), 5400, value)
        for value in [
            None,
            "",
            -100,
            "1:60:00",
            "90:75",
            "NaN",
            "PT",
            "unknown",
            "2 hr trailer",
        ]:
            self.assertIsNone(src.runtime_seconds(value), value)
        self.assertFalse(src.movie_ok(dict(title="Title", seconds=5399)))
        self.assertTrue(src.movie_ok(dict(title="Title", seconds=5400)))
        self.assertTrue(src.movie_ok(dict(title="Title", seconds=7200)))
        for title in [
            "Title Clip",
            "Demo_S02E09",
            "Actor Interview",
            "Film Trailer",
            "Film Review",
        ]:
            self.assertFalse(src.movie_ok(dict(title=title, seconds=7200)))

    async def test_archive_lengths(self):
        docs = [
            {"identifier": str(i), "title": "Movie " + str(i), "runtime": n}
            for i, n in enumerate(["1:29:59", "1:30:00", None, None, None, "02:05:12"])
        ]

        async def record(session, url, **params):
            if url == src.ARCHIVE_SEARCH:
                return {"response": {"docs": docs}}
            if url.endswith("/2"):
                raise TimeoutError
            if url.endswith("/3"):
                return {
                    "files": [
                        {"name": "full.mp4", "length": "5402.48"},
                        {"name": "clip.mp4", "length": "500"},
                        {"name": "secret.mp4", "private": True, "length": "8000"},
                    ]
                }
            return {
                "files": [
                    {"name": "unknown.mp4"},
                    {"name": "a.mp4", "length": 3000},
                    {"name": "b.mp4", "length": 2700},
                ]
            }

        with patch.object(src, "fetch", side_effect=record):
            films = await src.archive(None, "movies", "")
            self.assertEqual([x["ref"] for x in films], ["1", "3", "5"])
            links = await src.archive_links(None, "3", movies=True)
            self.assertEqual(len(links), 1)
            self.assertTrue(links[0][1].endswith("/full.mp4"))
            self.assertFalse(await src.archive_links(None, "4", movies=True))
            self.assertEqual(len(await src.archive(None, "all", "")), 6)

    async def test_youtube_duration_by_id(self):
        async def record(session, url, **params):
            if url == src.YOUTUBE_SEARCH_URL:
                return {
                    "items": [
                        {"id": {"videoId": i}, "snippet": {"title": "Title " + i}}
                        for i in "abcd"
                    ]
                }
            self.assertEqual(url, src.YOUTUBE_VIDEOS_URL)
            self.assertEqual(params["id"], "a,b,c,d")
            return {
                "items": [
                    {"id": i, "contentDetails": {"duration": s}}
                    for i, s in [("c", "PT2H"), ("b", "PT89M59S"), ("a", "PT90M")]
                ]
            }

        with patch.object(src, "fetch", side_effect=record) as f:
            videos = await src.youtube(None, "movies", "Test")
            self.assertEqual([v["ref"] for v in videos], ["a", "c"])
            self.assertEqual(f.await_count, 2)
            self.assertEqual(len(await src.youtube(None, "all", "Test")), 4)
            self.assertEqual(f.await_count, 3)

    async def test_tmdb_details(self):
        async def record(session, path, **params):
            if path == "search/movie":
                return {
                    "results": [{"id": n, "title": str(n)} for n in range(1, 5)]
                    + [{"media_type": "tv", "id": 50, "name": "Series"}]
                }
            if path == "movie/4":
                raise TimeoutError
            return {"runtime": {"movie/1": 89, "movie/2": 90, "movie/3": None}[path]}

        with patch.object(src, "tmdb", side_effect=record):
            movies = await src.catalog(None, "movies", "Title")
            self.assertEqual([x["seconds"] for x in movies], [5400])
            self.assertEqual(await src.catalog(None, "movies", "Title s01e02"), [])


class MovieBotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = t.TestBot()
        await self.client.asyncSetUp()
        self.addCleanup(self.client.doCleanups)
        self.addAsyncCleanup(self.client.asyncTearDown)

    async def test_movies_channel_and_typed_search(self):
        for i, seconds in enumerate([40, 5399, 5400, 7250]):
            await self.client.send(
                channel_post={
                    **t.POST,
                    "message_id": 100 + i,
                    "caption": "Orbit " + str(i) + " #movies",
                    "video": {**t.VIDEO, "duration": seconds},
                }
            )
        db = self.client.app.bot_data["db"]
        with db:
            db.execute(
                "INSERT INTO videos VALUES (?,?,?,?,?)",
                (t.CID, 200, "Orbit", "orbit movie", "File"),
            )
        for action in [
            lambda: self.client.tap("cat:movies"),
            lambda: self.client.message("Orbit"),
            lambda: self.client.message("/movies Orbit"),
            lambda: self.client.message("/movie Orbit"),
        ]:
            _, p = await action()
            items = bot.sessions[self.client.latest()]["items"]
            self.assertEqual([i["seconds"] for i in items], [7250, 5400])
            self.assertIn("1h 30m", str(p["reply_markup"]))
            self.assertIn("2h 00m", str(p["reply_markup"]))
            self.assertIn("90 min+", p["text"])
        await self.client.tap("hub:videos")
        await self.client.message("Orbit")
        self.assertEqual(
            len(
                [
                    x
                    for x in bot.sessions[self.client.latest()]["items"]
                    if x["source"] == "Channel"
                ]
            ),
            5,
        )

    async def test_no_unverified_fallback(self):
        rows = [
            src.item("Archive", str(i), "Orbit", seconds=n)
            for i, n in enumerate([None, 5399])
        ]
        with patch.object(src, "online", return_value=(rows, [])):
            _, p = await self.client.message("/movies Orbit")
            self.assertIn("90 minutes", p["text"])
            self.assertFalse(bot.sessions[self.client.latest()]["items"])
            await self.client.message("/all Orbit")
            self.assertEqual(len(bot.sessions[self.client.latest()]["items"]), 2)
