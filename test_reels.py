import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import reels


class Reels(unittest.IsolatedAsyncioTestCase):
    async def test_show_sends_only_short_video_into_topic(self):
        items = [
            {"channel": -1, "post": 1, "title": "Long", "info": "Video · 9:00"},
            {"channel": -1, "post": 2, "title": "Short", "info": "Video · 0:30"},
        ]
        ctx = MagicMock(bot=AsyncMock(), bot_data={"db": None}, user_data={})
        ctx.bot_data["support_owner"] = 5
        update = MagicMock()
        update.effective_chat.id = -100
        update.effective_user.id = 5
        update.effective_chat.type = "supergroup"
        update.effective_message.is_topic_message = True
        update.effective_message.message_thread_id = 9
        with patch("channel.search", AsyncMock(return_value=items)):
            with patch("support.inbox_id", return_value=-100):
                update.effective_chat.id = 5  # private chat
                await reels.show(update, ctx)
                ctx.bot.copy_message.assert_not_awaited()
                update.effective_chat.id = -100
                await reels.show(update, ctx)
        sent = ctx.bot.copy_message.await_args.kwargs
        self.assertEqual((sent["message_id"], sent["message_thread_id"]), (2, 9))

    async def test_youtube_fallback_uses_search_word(self):
        ctx = MagicMock(bot=AsyncMock(), user_data={})
        ctx.bot_data = {"db": None, "support_owner": 5, "session": None}
        update = MagicMock(callback_query=None)
        update.effective_user.id = 5
        update.effective_chat.id = -100
        update.effective_message.text = "/reels comedy"
        found = {"items": [{"id": {"videoId": "abc"}}]}
        with patch("support.inbox_id", return_value=-100), patch(
            "channel.search", AsyncMock(return_value=[])
        ), patch("sources.YOUTUBE_API_KEY", "k"), patch(
            "sources.fetch", AsyncMock(return_value=found)
        ) as fetch:
            await reels.show(update, ctx)
        self.assertEqual(fetch.await_args.kwargs["q"], "comedy #shorts")
        self.assertIn("shorts/abc", ctx.bot.send_message.await_args.kwargs["text"])


if __name__ == "__main__":
    unittest.main()
