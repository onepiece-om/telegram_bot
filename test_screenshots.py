"""Inspect outgoing Bot API requests using the local Telegram test transport."""
import unittest
from unittest.mock import AsyncMock, patch
import monitor
import test_command_menu as menus
import test_disk_import as disk
import download

class Screenshots(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = menus.Menus.asyncSetUp
    asyncTearDown = menus.Menus.asyncTearDown
    dispatch = menus.Menus.dispatch
    tap = menus.Menus.tap

    def check_messages(self, calls):
        sent = [p for m,p in calls if m == "sendMessage"]
        self.assertTrue(sent)
        for item in sent:
            self.assertFalse(item.get("protect_content"))

    async def test_owner_dashboard_and_buttons(self):
        for name in ("health","dashboard","queue","sources","errors","growth",
                     "stats","large","history","progress","commands","dl","disk"):
            with self.subTest(command=name):
                start = len(self.net.calls)
                await self.dispatch("/"+name)
                self.check_messages(self.net.calls[start:])
        self.check_messages(await self.tap("pick:go:health"))

    async def test_source_refresh(self):
        with patch.object(monitor, "probe", new_callable=AsyncMock):
            start = len(self.net.calls)
            await self.dispatch("/sources check")
            await self.app.bot_data["live_probe"]
            calls = self.net.calls[start:]
            self.assertEqual(sum(m == "sendMessage" for m,p in calls), 2)
            self.check_messages(calls)

    async def test_download_prompts_and_errors(self):
        for topic in (None, 7):
            self.check_messages(await self.tap("pick:ask:disk", topic=topic))
            self.direct.side_effect = download.Failed("HTTP 403")
            start = len(self.net.calls)
            await self.dispatch("/disk "+disk.URL, topic)
            self.check_messages(self.net.calls[start:])
            self.assertIn("DW-403",self.net.calls[-1][1]["text"])

    async def test_protected_preferences_and_owner_access(self):
        _, pref = await self.dispatch("/match",uid=16)
        self.assertTrue(pref.get("protect_content"))
        for cmd in ("/health","/dashboard","/errors","/disk "+disk.URL):
            start = len(self.net.calls)
            await self.dispatch(cmd,uid=16)
            for _, payload in self.net.calls[start:]:
                self.assertNotIn("FindBuddy online",str(payload))
                self.assertNotIn("FindBuddy · Owner",str(payload))
                self.assertNotIn("Reel diagnostics",str(payload))
        self.direct.assert_not_called()

    async def test_latest_disk_error_with_old_data(self):
        import panel
        panel.error(self.app.bot_data, self.app.bot.id, "DiskWala · no public video")
        for _ in range(13):
            panel.error(self.app.bot_data, self.app.bot.id, "Other event")
        panel.error(self.app.bot_data, 999, "DiskWala DW-403")
        _, result = await self.dispatch("/errors")
        self.assertTrue(result["text"].startswith("Last DiskWala error"))
        self.assertIn("DW-NOFILE",result["text"])
        self.assertNotIn("DW-403",result["text"])
        self.assertNotIn(disk.URL, result["text"])

    async def test_disk_service_error(self):
        self.direct.side_effect = download.Temporary("DiskWala service temporarily unavailable.")
        _, msg = await self.dispatch("/disk "+disk.URL)
        self.assertIn("DW-SERVICE",msg["text"])
        self.assertEqual(self.direct.await_count,2)
        _, msg = await self.dispatch("/errors")
        self.assertIn("DW-SERVICE", msg["text"])
        self.assertNotIn(disk.URL, msg["text"])
