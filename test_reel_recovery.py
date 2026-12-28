"""No Instagram or Telegram network calls. Use local responses and fake transport."""

from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch, MagicMock
import download as dl
import ig_public as ig
import test_disk_import as disk

LINK = "https://www.instagram.com/reel/ABC123_xyz/"
MEDIA = "https://scontent.xx.cdninstagram.com/clip.mp4?token=redact"
HTML = f'<head><link rel="canonical" href="{LINK}"><meta property="og:video" content="{MEDIA}"></head>'


def result(text, stdout="[Instagram] ABC123_xyz: Downloading webpage", status=1):
    return NS(
        returncode=status,
        communicate=AsyncMock(return_value=(stdout.encode(), text.encode())),
    )


class Recovery(IsolatedAsyncioTestCase):
    def test_status_and_tool_markers(self):
        for line, code in [
            ("unable to download webpage (HTTP Error 400: Bad Request)", "HTTP"),
            ("HTTP Error 503", "NET"),
            ("ERROR curl: (35)", "NET"),
            ("ModuleNotFoundError: somefile", "TOOL"),
            ("HTTP Error 403", "BLOCK"),
            ("Failed to extract field", "PARSE"),
        ]:
            self.assertEqual(ig.process_problem("", line, 1).code, code)

    def test_public_enclosure_bound_to_reel(self):
        html = f'<link rel="canonical" href="{LINK}"><link rel="enclosure" type="video/mp4" href="{MEDIA}">'
        self.assertEqual(ig.preview(html, LINK), MEDIA)
        self.assertIsNone(ig.preview(html, LINK.replace("ABC", "abc")))
        self.assertIsNone(
            ig.preview(html.replace("cdninstagram.com", "example.invalid"), LINK)
        )

    async def test_owner_unknown_uses_public_file_once(self):
        def response(data, mime):
            async def chunks(size):
                yield data

            r = MagicMock()
            r.__aenter__.return_value = NS(
                status=200,
                headers={},
                content_type=mime,
                content_length=len(data),
                content=NS(iter_chunked=chunks),
            )
            return r

        raw = b"\x00\x00\x00\x18ftypisom" + b"a" * 123
        with patch.object(dl, "COOKIES", None), patch.object(
            dl, "public", return_value=True
        ), patch.object(
            dl.asyncio,
            "create_subprocess_exec",
            return_value=result("ERROR: [Instagram] ABC123_xyz: unknown failure"),
        ) as run, patch.object(
            ig.aiohttp, "ClientSession"
        ) as net, tempfile.TemporaryDirectory() as root:
            get = net.return_value.__aenter__.return_value.get = MagicMock(
                side_effect=[
                    response(HTML.encode(), "text/html"),
                    response(raw, "video/mp4"),
                ]
            )
            video = await dl.media(LINK + "?test=redact", root, True, {})
            self.assertEqual(video.read_bytes(), raw)
            self.assertEqual([c.args[0] for c in get.call_args_list], [LINK, MEDIA])
            self.assertTrue(
                all(not c.kwargs["allow_redirects"] for c in get.call_args_list)
            )
            self.assertEqual(run.await_count, 1)

    async def test_owner_denial_never_retries(self):
        with patch.object(dl, "COOKIES", None), patch.object(
            dl.asyncio, "create_subprocess_exec"
        ) as run, patch.object(
            ig, "fallback"
        ) as fallback, tempfile.TemporaryDirectory() as root:
            for detail in (
                "Please log in",
                "private post",
                "status code 403",
                "Rate limit exceeded",
                "HTTP Error 429",
                "This content is restricted",
                "account required",
                "This reel is no longer available",
                "HTTP Error 401",
                "consent required",
                "checkpoint_required",
                "DRM protected",
                "temporarily blocked",
                "HTTP Error 404",
                "age verification",
            ):
                with self.subTest(reason=detail):
                    run.return_value = result(
                        "ERROR: [Instagram] ABC123_xyz: " + detail
                    )
                    with self.assertRaises(dl.ReelFailure):
                        await dl.media(LINK, root, True)
                    fallback.assert_not_awaited()

    async def test_blank_stderr_real_exit(self):
        with patch.object(dl, "COOKIES", None), patch.object(
            dl.asyncio,
            "create_subprocess_exec",
            return_value=result("", "ERROR: HTTP Error 429"),
        ), patch.object(
            ig, "fallback"
        ) as fallback, tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(dl.ReelFailure, "IG-LIMIT"):
                await dl.media(LINK, root, True)
            fallback.assert_not_awaited()


class Trace(IsolatedAsyncioTestCase):
    asyncSetUp = disk.DiskTest.asyncSetUp
    asyncTearDown = disk.DiskTest.asyncTearDown
    dispatch = disk.DiskTest.dispatch

    async def test_failure_only_in_owner_log(self):
        with tempfile.TemporaryDirectory() as root, patch.object(
            dl, "COOKIES", None
        ), patch.object(
            dl.asyncio,
            "create_subprocess_exec",
            return_value=result("ERROR: [Instagram] ABC123_xyz: some secret " + MEDIA),
        ), patch.object(
            ig, "fallback", return_value=None
        ):
            with self.assertRaises(dl.ReelFailure) as e:
                await ORIGINAL(LINK, root, True)
        self.media.side_effect = e.exception
        with patch.object(dl, "public", return_value=True):
            _, msg = await self.dispatch("/dl " + LINK, 7)
        _, log = await self.dispatch("/errors")
        self.assertIn("IG-OTHER", log["text"])
        self.assertIn("page", log["text"])
        self.assertIn("exit=1", log["text"])
        self.assertIn("no-mp4", log["text"])
        self.assertIn("yt-dlp", log["text"])
        self.assertNotIn("exit=", msg["text"])
        for token in ["ABC123_xyz", "secret", "redact", "cdninstagram.com"]:
            self.assertNotIn(token, log["text"] + msg["text"])
        start = len(self.net.calls)
        await self.dispatch("/errors", uid=16)
        self.assertNotIn("exit=1", str(self.net.calls[start:]))


ORIGINAL = dl.media
