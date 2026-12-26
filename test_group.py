import unittest
from types import SimpleNamespace as N

from telegram.ext import ApplicationHandlerStop

import support


class SupportGroupCommands(unittest.IsolatedAsyncioTestCase):
    async def run_group(self, text, uid=7, topic=True):
        ctx = N(bot=N(username="FindBuddyOm_bot", id=1), bot_data={"support_owner": 7, "db": None})
        msg = N(chat_id=-100, text=text, from_user=N(id=uid, is_bot=False),
                sender_chat=None, forward_origin=None, via_bot=None, reply_to_message=None, is_topic_message=topic,
                chat=N(type="supergroup"), successful_payment=None, refunded_payment=None)
        old, support.inbox_id = support.inbox_id, lambda ctx: -100
        try:
            await support.group(N(message=msg, effective_message=msg), ctx)
            return "passed"
        except ApplicationHandlerStop:
            return "stopped"
        finally:
            support.inbox_id = old

    async def test_owner_public_commands_pass(self):
        for text in ("/videos@FindBuddyOm_bot", "/videos Demo", "/menu", "/help"):
            self.assertEqual(await self.run_group(text), "passed", text)

    async def test_complaints_topic_ignores_videos_and_reels(self):
        for text in ("/videos Demo", "/reels"):
            self.assertEqual(await self.run_group(text, topic=False), "stopped", text)

    async def test_others_stay_blocked(self):
        self.assertEqual(await self.run_group("/videos", uid=8), "stopped")
        self.assertEqual(await self.run_group("/videos@other_bot"), "stopped")
        self.assertEqual(await self.run_group("/chat"), "stopped")


if __name__ == "__main__":
    unittest.main()
