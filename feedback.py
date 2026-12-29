"""One quiet, temporary acknowledgement per accepted Telegram interaction."""

import asyncio
from contextvars import ContextVar
import logging

from telegram import Update
from telegram.ext import Application

DELAY = 0.65
INTERVAL = 3
current = ContextVar("request_feedback", default=None)
LOG = logging.getLogger(__name__)


class Status:
    def __init__(self, bot, chat, thread, update_id):
        self.bot, self.chat, self.thread = bot, chat, thread
        self.update_id = update_id
        self.label = "Working on it…"
        self.done = asyncio.Event()
        self.timer = self.task = None
        self.deferred = False

    def arm(self):
        if self.timer is None and not self.done.is_set():
            self.timer = asyncio.get_running_loop().call_later(DELAY, self.launch)

    def launch(self):
        if not self.done.is_set():
            self.task = asyncio.create_task(self.display())

    async def finish(self):
        self.done.set()
        if self.timer:
            self.timer.cancel()
        if self.task:
            # Let an in-flight send return its ID so cleanup can target only that message.
            await asyncio.shield(self.task)

    async def display(self):
        current.set(None)  # Our own message must not count as the command response.
        mid = previous = None
        try:
            while not self.done.is_set():
                label = self.label() if callable(self.label) else self.label
                if label != previous:
                    text = "⏳ " + label
                    async with asyncio.timeout(4):
                        if mid is None:
                            msg = await self.bot.send_message(
                                chat_id=self.chat, text=text, message_thread_id=self.thread,
                                disable_notification=True,
                            )
                            mid = msg.message_id
                        else:
                            await self.bot.edit_message_text(
                                chat_id=self.chat, message_id=mid, text=text
                            )
                    previous = label
                try:
                    async with asyncio.timeout(INTERVAL):
                        await self.done.wait()
                except TimeoutError:
                    pass
        except Exception as exc:
            LOG.debug("Status unavailable (%s)", type(exc).__name__)
        finally:
            if mid is not None:
                try:
                    async with asyncio.timeout(4):
                        await self.bot.delete_message(chat_id=self.chat, message_id=mid)
                except Exception as exc:
                    LOG.debug("Status cleanup unavailable (%s)", type(exc).__name__)


class ResponsiveApplication(Application):
    __slots__ = ()

    async def process_update(self, update):
        msg = update.effective_message if isinstance(update, Update) else None
        if not msg or not msg.is_accessible or not (update.message or update.callback_query):
            return await super().process_update(update)
        outer = current.get()
        thread = getattr(msg, "message_thread_id", None)
        if outer and (outer.update_id, outer.chat, outer.thread) == (
            update.update_id, msg.chat_id, thread
        ):
            # A menu button or a ForceReply can re-enter the command dispatcher.
            return await super().process_update(update)
        status = Status(self.bot, msg.chat_id, thread, update.update_id)
        token = current.set(status)
        try:
            return await super().process_update(update)
        finally:
            current.reset(token)
            if not status.deferred:
                await status.finish()


async def arm(update, ctx):
    """Run after group admission. Ignore relays, passive events and other bots."""
    import command_menu as cm

    status = current.get()
    if not status or not cm.valid(update, ctx):
        return
    msg = update.effective_message
    if msg.chat_id < 0 and getattr(ctx, "owner_room", None) != msg.chat_id:
        return
    if not update.callback_query:
        text = (msg.text or "").strip()
        if not text:
            return
        if text.startswith("/"):
            _, _, target = text.split()[0].partition("@")
            if target and target.lower() != ctx.bot.username.lower():
                return
        elif msg.chat_id > 0 and (
            msg.chat_id in ctx.bot_data["room"].users
            or ctx.user_data.get("flow", {}).get("mode") == "support"
        ):
            return
    status.arm()


def responded(endpoint, data):
    # Existing replies such as “Finding jobs…” already acknowledge the request.
    state = current.get()
    if (state and not state.deferred and data and data.get("chat_id") == state.chat
            and endpoint in ("sendMessage", "editMessageText", "sendPhoto", "sendVideo",
                             "sendAudio", "sendDocument", "copyMessage")):
        state.done.set()


def stage(label):
    state = current.get()
    if state:
        state.label = label


def schedule(ctx, work, label):
    """Transfer the original status to a queued job without restarting its timer."""
    state = current.get()
    if not state or state.deferred:
        return ctx.application.create_task(work)
    state.label = label

    async def run():
        token = current.set(state)
        try:
            return await work
        finally:
            current.reset(token)
            await state.finish()

    task = ctx.application.create_task(run())
    state.deferred = True
    return task
