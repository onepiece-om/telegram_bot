"""Optional owner-initiated Telegram relay. Never transmit a link on paste."""

import time
import logging
from collections.abc import Mapping
from urllib.parse import quote

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop

import disk_import as di

TARGET = "DiskwaalaDownloaderBot"
BUTTON = "dw:once"
TTL = 120


def enabled(ctx):
    # PTB 21 stores fields added by later Bot API versions in api_kwargs.
    me = getattr(ctx.bot, "bot", None)
    extra = getattr(me, "api_kwargs", {})
    return getattr(me, "can_communicate_with_bots", False) is True or (
        isinstance(extra, Mapping) and extra.get("can_communicate_with_bots") is True
    )


def options(ctx, url, manual=False):
    rows = [[B("Open in DiskWala ↗", url=url)]]
    if not manual and enabled(ctx):
        rows.append([B("Send link once to @" + TARGET, callback_data=BUTTON)])
    else:
        rows.append(
            [
                B(
                    "Open draft · @" + TARGET,
                    url="https://t.me/" + TARGET + "?text=" + quote(url, safe=""),
                )
            ]
        )
    return K(rows)


def pending(ctx, chat, topic, mid, ref):
    db = ctx.bot_data["db"]
    di.prune(db)
    return db.execute(
        "SELECT 1 FROM dw_owner WHERE "
        + di.COLUMNS
        + " AND ref=? AND prompt=? AND fid IS NULL",
        (*di.scope(ctx, chat, topic), ref, mid),
    ).fetchone()


async def edit(ctx, record, status):
    chat, topic, mid, ref, url, owner = record
    if owner != ctx.bot_data.get("support_owner") or not pending(
        ctx, chat, topic, mid, ref
    ):
        return
    if not await di.safe(ctx, chat, topic):
        return
    try:
        await ctx.bot.edit_message_text(
            chat_id=chat,
            message_id=mid,
            text=di.PROMPT
            + "\n"
            + status
            + "\nDraft opens a third-party chat. Only tap Send if you want to share this link.",
            reply_markup=options(ctx, url, True),
        )
    except TelegramError:
        pass


async def once(update, ctx):
    q = update.callback_query
    msg = q.message
    actor = q.from_user
    if (
        not msg
        or not actor
        or actor.is_bot
        or actor.id != ctx.bot_data.get("support_owner")
        or not getattr(msg, "from_user", None)
        or msg.from_user.id != ctx.bot.id
        or not msg.reply_markup
    ):
        return
    chat = msg.chat_id
    topic = {"message_thread_id": msg.message_thread_id}
    rows = msg.reply_markup.inline_keyboard
    if not (
        len(rows) == 2 and rows[0] and rows[1] and rows[1][0].callback_data == BUTTON
    ):
        return
    url = rows[0][0].url
    ref = di.digest(url or "")
    if (
        not ref
        or not pending(ctx, chat, topic, msg.message_id, ref)
        or not await di.safe(ctx, chat, topic)
    ):
        return
    record = (chat, topic, msg.message_id, ref, url, actor.id)
    if not enabled(ctx):
        await edit(ctx, record, "Automatic relay unavailable. Nothing sent.")
        return
    if ctx.bot_data.get("dw_wait"):
        return "A request is pending. Wait up to 2 minutes."
    # One attempt per prompt, including network timeouts. Persist across restarts.
    db = ctx.bot_data["db"]
    with db:
        changed = db.execute(
            "UPDATE dw_owner SET kind='attempted' WHERE "
            + di.COLUMNS
            + " AND ref=? AND prompt=? AND fid IS NULL AND kind IS NULL AND until>?",
            (*di.scope(ctx, chat, topic), ref, msg.message_id, int(time.time())),
        ).rowcount
    if not changed:
        return "Already attempted. No link sent again."
    try:
        await q.answer("Requesting a video once…")
    except TelegramError:
        return False
    try:
        # Only the canonical URL. Never forward the owner's Telegram identity or caption.
        sent = await ctx.bot.send_message(
            chat_id="@" + TARGET,
            text=url,
            disable_web_page_preview=True,
            read_timeout=12,
            write_timeout=12,
        )
    except TelegramError:
        await edit(
            ctx, record, "Telegram could not confirm delivery. No automatic retry."
        )
        return False
    if (
        sent.chat.type != "private"
        or (sent.chat.username or "").lower() != TARGET.lower()
    ):
        await edit(ctx, record, "Could not verify the recipient. No retry.")
        return False
    ctx.bot_data["dw_wait"] = (
        sent.chat.id,
        sent.message_id,
        time.monotonic() + TTL,
        record,
    )
    await edit(ctx, record, "Sent once. Waiting up to 2 minutes for a video reply.")
    return False


async def confirm(update, ctx):
    try:
        answer = await once(update, ctx)
        if answer is not False:
            await update.callback_query.answer(answer or "Expired or unavailable.")
    except Exception as exc:
        logging.getLogger(__name__).warning("Request failed (%s)", type(exc).__name__)
    raise ApplicationHandlerStop


async def timeout(ctx):
    record = ctx.bot_data.get("dw_wait")
    if record and time.monotonic() >= record[2]:
        ctx.bot_data.pop("dw_wait", None)
        await edit(ctx, record[3], "No matching video reply. No retry.")


async def receive(update, ctx):
    """Ignore unsolicited private bot messages. Do not feed back into command handlers."""
    actor = update.effective_user
    if not actor or not actor.is_bot:
        return
    try:
        msg = update.effective_message
        wait = ctx.bot_data.get("dw_wait")
        if not wait or time.monotonic() >= wait[2]:
            return
        peer, mid, _, record = wait
        if (
            peer != actor.id
            or msg.chat_id != peer
            or (actor.username or "").lower() != TARGET.lower()
            or not msg.reply_to_message
            or msg.reply_to_message.message_id != mid
            or not msg.reply_to_message.from_user
            or msg.reply_to_message.from_user.id != ctx.bot.id
            or msg.reply_to_message.text != record[4]
            or msg.has_protected_content
            or msg.media_group_id
        ):
            return
        if not msg.video and not (
            msg.document
            and msg.document.mime_type
            in {"video/mp4", "video/webm", "video/quicktime", "video/x-matroska"}
        ):
            return
        ctx.bot_data.pop("dw_wait", None)
        chat, topic, anchor, ref, url, owner = record
        if ctx.bot_data.get("support_owner") != owner or not pending(
            ctx, chat, topic, anchor, ref
        ):
            return
        if not await di.safe(ctx, chat, topic):
            return
        # Resend the media ID alone, never external messages, buttons, captions or URLs.
        kind = "video" if msg.video else "document"
        fid = (msg.video or msg.document).file_id
        send = ctx.bot.send_video if msg.video else ctx.bot.send_document
        try:
            sent = await send(
                chat_id=chat,
                **topic,
                **{kind: fid},
                caption="From @" + TARGET + " · Expires in 10 minutes."
            )
        except TelegramError:
            await edit(ctx, record, "Telegram could not deliver the video.")
            return
        import download

        download.expire_later(ctx.bot_data["db"], chat, sent.message_id)
        try:
            await ctx.bot.edit_message_text(
                chat_id=chat, message_id=anchor, text="Video delivered · 10 min"
            )
        except TelegramError:
            pass
        di.remove(ctx, chat, topic, ref)
    except Exception as exc:
        logging.getLogger(__name__).warning("Receipt failed (%s)", type(exc).__name__)
    raise ApplicationHandlerStop


async def guard_bot(update, ctx):
    if update.effective_user and update.effective_user.is_bot:
        await receive(update, ctx)
        raise ApplicationHandlerStop
