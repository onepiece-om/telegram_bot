import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import download


class DownloadTest(unittest.IsolatedAsyncioTestCase):
    async def test_private_addresses_blocked(self):
        for url in (
            "http://127.0.0.1/", "http://169.254.169.254/opc/v2/", "http://10.0.0.1/a",
            "http://[::1]/", "file:///etc/passwd", "ftp://example.com/a",
        ):
            self.assertFalse(await download.public(url), url)
        self.assertTrue(await download.public("https://93.184.216.34/a"))

    async def test_only_owner_topic(self):
        ctx = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        with patch.object(download.reels, "allowed", return_value=False):
            await download.start(SimpleNamespace(), ctx)
        ctx.bot.send_message.assert_not_called()

    async def test_redirect_to_private_address_blocked(self):
        class Reply:
            status = 302
            headers = {"Location": "http://127.0.0.1/secret"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        session = SimpleNamespace(get=lambda *a, **k: Reply())
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            await download.direct(session, "https://93.184.216.34/a", d)
