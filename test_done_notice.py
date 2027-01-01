import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import download


class DoneNotice(unittest.IsolatedAsyncioTestCase):
    async def test_sends_message_in_same_topic(self):
        send = AsyncMock(return_value=SimpleNamespace(message_id=5))
        ctx = SimpleNamespace(bot=SimpleNamespace(send_message=send),
                              bot_data={"db": sqlite3.connect(":memory:")})
        await download.done_notice(ctx, 1, {"message_thread_id": 2})
        send.assert_awaited_once_with(
            chat_id=1, text="\u2705 Download complete.", message_thread_id=2)
