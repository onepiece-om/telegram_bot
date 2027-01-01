"""No real accounts, videos or network requests."""
import unittest
import unittest.mock

import unittest, tempfile
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch, AsyncMock, MagicMock
import ig_public as ig
import download as d
import test_disk_import as tests

URL = "https://www.instagram.com/reel/DEm_o-123/"
CDN = "https://scontent.xx.cdninstagram.com/example.mp4?test=hidden"
HTML = f'<head><meta property="og:url" content="{URL}"><meta property="og:video" content="{CDN}"></head>'
EMPTY = "ERROR: [Instagram] Instagram sent an empty media response. Check if this post is accessible in your browser without being logged-in."


class PublicReel(unittest.IsolatedAsyncioTestCase):
    def test_clean_only_reel(self):
        self.assertEqual(ig.reel(URL + "?igsh=abc#more"), URL)
        self.assertEqual(ig.reel(URL.replace("/reel/", "/example/reels/")), URL)
        for bad in (
            URL.replace("com", "com.example"),
            URL.replace("reel", "share/reel"),
            URL.replace("reel", "p"),
            URL + "more",
            URL.replace("www", "user@www"),
        ):
            self.assertIsNone(ig.reel(bad))

    def test_strict_preview(self):
        self.assertEqual(ig.preview(HTML, URL), CDN)
        for wrong in (
            "http://example.com/a.mp4",
            "https://cdninstagram.com.evil.x/a.mp4",
            "https://127.0.0.1/v.mp4",
            "https://a@b.fbcdn.net/a.mp4",
            "https://a.fbcdn.net/v.m3u8",
        ):
            self.assertIsNone(ig.preview(HTML.replace(CDN, wrong), URL))
        for bad in (
            HTML.replace("DEm", "dem"),
            HTML.replace("og:url", "url"),
            HTML + HTML.replace("example", "other"),
            '<input type="password">' + HTML,
        ):
            self.assertIsNone(ig.preview(bad, URL))

    def test_labels(self):
        for msg, label in [
            (EMPTY, "EMPTY"),
            ("API not granting access", "BLOCK"),
            ("HTTP Error 429", "LIMIT"),
            ("HTTP Error 403", "BLOCK"),
            ("redirected to the login page", "LOGIN"),
            ("HTTP Error 404", "GONE"),
            ("No module named yt_dlp", "TOOL"),
            ("requested format is not available", "FORMAT"),
            ("ordinary unknown", "OTHER"),
        ]:
            self.assertEqual(ig.diagnose(msg, 1), label)

    async def test_denied_and_unknown_never_retry(self):
        proc = SimpleNamespace(returncode=1, communicate=AsyncMock())
        with patch.object(
            d.asyncio, "create_subprocess_exec", return_value=proc
        ), patch.object(ig, "fallback") as fallback, patch.object(
            d, "COOKIES", None
        ), tempfile.TemporaryDirectory() as root:
            for reason in (
                "HTTP Error 429",
                "post is private",
                "login required",
                "HTTP Error 403",
                "restricted video",
                "DRM",
                "unknown",
            ):
                proc.communicate.return_value = (
                    b"",
                    ("ERROR: " + reason + " " + CDN).encode(),
                )
                with self.assertRaises(d.ReelFailure) as r:
                    await d.media(URL, root, False)
                self.assertNotIn("hidden", str(r.exception))
            fallback.assert_not_awaited()

    async def test_simulate_real_extractor_empty(self):
        proc = SimpleNamespace(
            returncode=1, communicate=AsyncMock(return_value=(b"", EMPTY.encode()))
        )
        with patch.object(
            d.asyncio, "create_subprocess_exec", return_value=proc
        ) as launch, patch.object(
            ig, "fallback", return_value="found"
        ) as fallback, tempfile.TemporaryDirectory() as root:
            self.assertEqual(await d.media(URL + "?token=secret", root, False), "found")
            self.assertEqual(launch.call_args.args[-1], URL)
            self.assertNotIn("--cookies", launch.call_args.args)
            self.assertEqual(fallback.await_args.args[2], d.PUBLIC_LIMIT)

    async def test_response_checks(self):
        def resp(body, mime, status=200):
            async def chunks(n):
                yield body

            m = MagicMock()
            m.__aenter__.return_value = SimpleNamespace(
                status=status,
                headers={},
                content_type=mime,
                content_length=len(body),
                content=SimpleNamespace(iter_chunked=chunks),
            )
            return m

        video = b"\x00\x00\x00\x18ftypisom" + b"a" * 1024
        for label in (
            "ok",
            "too big",
            "blocked",
            "redirect",
            "login",
            "html",
            "bad data",
        ):
            with tempfile.TemporaryDirectory() as root, patch.object(
                ig.aiohttp, "ClientSession"
            ) as factory:
                get = factory.return_value.__aenter__.return_value.get = MagicMock()
                get.side_effect = [
                    resp(HTML.encode(), "text/html", 401 if label == "login" else 200),
                    resp(
                        video if label != "bad data" else b"html",
                        "text/html" if label == "html" else "video/mp4",
                        302 if label == "redirect" else 200,
                    ),
                ]
                op = ig.fallback(
                    URL,
                    root,
                    100 if label == "too big" else 2048,
                    AsyncMock(side_effect=[True, label != "blocked"]),
                    d.TooBig,
                )
                if label == "ok":
                    self.assertEqual((await op).read_bytes(), video)
                    self.assertFalse(get.call_args.kwargs["allow_redirects"])
                elif label == "too big":
                    with self.assertRaises(d.TooBig):
                        await op
                elif label in ("login", "bad data"):
                    with self.assertRaises(ig.Problem):
                        await op
                else:
                    self.assertIsNone(await op)


class Route(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = tests.DiskTest.asyncSetUp
    asyncTearDown = tests.DiskTest.asyncTearDown
    dispatch = tests.DiskTest.dispatch

    async def test_both_routes(self):
        async def media(url, folder, owner, note):
            self.assertEqual(url, URL)
            path = Path(folder) / "demo.mp4"
            path.write_bytes(b"example")
            return path

        self.media.side_effect = media
        with patch.object(d, "public", return_value=True), patch.object(
            d, "details", return_value={"width": 100, "height": 100}
        ):
            for prefix in ["/dl ", ""]:
                name, p = await self.dispatch(prefix + URL + "?test=data", 7)
                self.assertEqual(name, "sendVideo")
                self.assertNotIn("caption", p)
            self.assertEqual(self.media.await_count, 2)
            self.direct.assert_not_awaited()

    async def test_error_dashboard(self):
        self.media.side_effect = d.ReelFailure(ig.Problem("LIMIT"))
        with patch.object(d, "public", return_value=True):
            n, p = await self.dispatch("/dl " + URL + "?test=data", 7)
        self.assertIn("IG-LIMIT", p["text"])
        n, p = await self.dispatch("/errors")
        self.assertIn("IG-LIMIT", p["text"])
        self.assertNotIn("DEm_o", p["text"])

    async def test_private_topic_audience_checked_at_delivery(self):
        async def media(url, folder, owner, note):
            self.net.count = 3
            path = Path(folder) / "clip.mp4"
            path.write_bytes(b"sample")
            return path

        self.media.side_effect = media
        with patch.object(d, "public", return_value=True), patch.object(
            d, "details", return_value={"width": 100, "height": 100}
        ):
            await self.dispatch("/dl " + URL, 7)
        self.assertFalse(any(n == "sendVideo" for n, _ in self.net.calls))


class DownloadBoundary(unittest.IsolatedAsyncioTestCase):
    async def test_empty_output_is_not_reported_as_size_limit(self):
        proc = SimpleNamespace(
            returncode=0, communicate=AsyncMock(return_value=(b"", b""))
        )
        with tempfile.TemporaryDirectory() as root, patch.object(
            d.asyncio, "create_subprocess_exec", return_value=proc
        ), patch.object(ig, "fallback", return_value=None):
            with self.assertRaisesRegex(d.ReelFailure, "IG-EMPTY"):
                await d.media(URL, root, False)

    async def test_telegram_media_timeout_reported(self):
        with tempfile.TemporaryDirectory() as root, patch.object(
            d, "_extract", side_effect=TimeoutError
        ), patch.object(ig, "fallback") as fetch:
            with self.assertRaisesRegex(d.ReelFailure, "IG-NET"):
                await d.media(URL, root, False)
            fetch.assert_not_called()

    async def test_500_does_not_mean_empty(self):
        resp = SimpleNamespace(status=503)
        with self.assertRaisesRegex(ig.Problem, "IG-NET"):
            ig.gate(resp)

    async def test_no_second_attempt_for_new_limit_hint(self):
        self.assertEqual(ig.diagnose(EMPTY + "\nERROR: HTTP Error 429", 1), "LIMIT")

    async def test_nonempty_metadata_with_no_file_respects_limits(self):
        proc = SimpleNamespace(
            returncode=0,
            communicate=AsyncMock(return_value=(b"", b"WARNING: HTTP Error 403")),
        )
        with tempfile.TemporaryDirectory() as root, patch.object(
            d.asyncio, "create_subprocess_exec", return_value=proc
        ), patch.object(ig, "fallback") as fetch:
            with self.assertRaisesRegex(d.ReelFailure, "IG-BLOCK"):
                await d.media(URL, root, False)
            fetch.assert_not_called()


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
