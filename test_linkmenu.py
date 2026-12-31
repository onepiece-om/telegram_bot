"""Offline tests with a fake bot. No network or Telegram."""
import sqlite3
import unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock, patch

from telegram.ext import ApplicationHandlerStop

import download
import linkmenu

YT = "https://youtu.be/dQw4w9WgXcQ"


def context():
    return N(bot=AsyncMock(), bot_data={"support_owner": 7, "db": sqlite3.connect(":memory:")})


def labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


def tapped(ctx, action, user=7):
    token = next(iter(ctx.bot_data["link_menu"]))
    q = N(data=f"lm:{action}:{token}", answer=AsyncMock(), from_user=N(id=user),
          message=N(chat_id=7), edit_message_reply_markup=AsyncMock())
    return N(callback_query=q, effective_user=N(id=user))


class Menu(unittest.IsolatedAsyncioTestCase):
    def test_options_match_the_site(self):
        self.assertIn("🎤 Lyrics", labels(linkmenu.keyboard("t", YT)))
        self.assertNotIn("🎤 Lyrics", labels(linkmenu.keyboard("t", "https://vimeo.com/1")))

    async def test_owner_paste_opens_menu_instead_of_downloading(self):
        ctx = context()
        download.remember(ctx.bot_data["db"], 7, 0)
        update = N(effective_chat=N(id=7, type="private"), effective_user=N(id=7),
                   effective_message=N(text=YT))
        with patch.object(download, "start", AsyncMock()) as start:
            self.assertTrue(await download.pasted_private(update, ctx))
        start.assert_not_called()
        self.assertEqual(ctx.bot.send_message.await_args.kwargs["text"], "Is link ka kya karein?")

    async def test_tap_routes_and_others_are_refused(self):
        ctx = context()
        await linkmenu.offer(ctx, 7, YT)
        with patch.object(linkmenu, "run", AsyncMock()) as run:
            with self.assertRaises(ApplicationHandlerStop):
                await linkmenu.tap(tapped(ctx, "audio", user=8), ctx)
            run.assert_not_called()
            with self.assertRaises(ApplicationHandlerStop):
                await linkmenu.tap(tapped(ctx, "audio"), ctx)
            run.assert_awaited_once_with(ctx, 7, YT, "audio")

    async def test_private_address_is_blocked(self):
        ctx = context()
        with patch.object(linkmenu, "info_job", AsyncMock()) as job:
            await linkmenu.run(ctx, 7, "http://127.0.0.1/x", "details")
        job.assert_not_called()

    async def test_details_sends_caption(self):
        ctx = context()
        with patch.object(linkmenu, "fetch",
                          AsyncMock(return_value=b'{"title":"T","description":"D"}')):
            await linkmenu.info_job(ctx, 7, YT, "details")
        self.assertEqual(ctx.bot.send_message.await_args.kwargs["text"], "T\n\nD")


if __name__ == "__main__":
    unittest.main()
