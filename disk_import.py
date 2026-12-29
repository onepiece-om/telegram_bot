"""Owner-supplied Telegram media for app-only DiskWala shares.

Only a reply to a verified prompt registers a file. No search/channel indexing,
no external resolver, no raw link or media in the database.
"""

import hashlib
import re
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import ApplicationHandlerStop

import reels
import support

LEGACY_PROMPT = "DiskWala · Open in app"
PROMPT = "DiskWala · No direct video"
WINDOW = 7 * 86400
SHARE = re.compile(r"https://(?:www\.)?diskwala\.com/app/([a-fA-F0-9]{24})/?")
COLUMNS = "bot=? AND owner=? AND chat=? AND topic=?"


def digest(url):
    match = SHARE.fullmatch(url)
    return hashlib.sha256(match[1].encode("ascii")).hexdigest() if match else None


def prune(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS dw_owner(
            bot INTEGER, owner INTEGER, chat INTEGER, topic INTEGER, ref TEXT,
            prompt INTEGER, kind TEXT, fid TEXT, until INTEGER,
            PRIMARY KEY(bot,owner,chat,topic,ref))""")
        db.execute("DELETE FROM dw_owner WHERE until<=?", (int(time.time()),))


def scope(ctx, chat, topic):
    return (
        ctx.bot.id,
        ctx.bot_data["support_owner"],
        chat,
        topic.get("message_thread_id") or 0,
    )


async def safe(ctx, chat, topic):
    owner = ctx.bot_data.get("support_owner")
    if not owner:
        return False
    if chat > 0:
        return chat == owner
    return bool(
        (support.inbox_id(ctx) == chat or getattr(ctx, "owner_room", None) == chat)
        and await support.private_pair(ctx, chat)
    )


def remove(ctx, chat, topic, ref):
    db = ctx.bot_data["db"]
    prune(db)
    with db:
        return db.execute(
            "DELETE FROM dw_owner WHERE " + COLUMNS + " AND ref=?",
            (*scope(ctx, chat, topic), ref),
        ).rowcount


ISSUES = {
    "DW-PAGE": "The share page exposed no supported public video.",
    "DW-PLAYER": "Player found, but no single supported same-site video.",
    "DW-LOGIN": "Page includes a sign-in form. No login attempted.",
    "DW-RESPONSE": "Download link returned no supported video.",
    "DW-REDIRECT": "Share redirects outside DiskWala. Redirect stopped.",
    "DW-PAGE-LIMIT": "Page exceeds the safe inspection limit.",
}


async def prompt(ctx, chat, topic, url, *, local_only=False, issue="DW-NOFILE"):
    ref = digest(url)
    if not ref or not await safe(ctx, chat, topic):
        return
    db = ctx.bot_data["db"]
    prune(db)
    if local_only:
        # Never share a link with a second bot in guided mode.
        args = {
            "text": PROMPT + "\nDW-NOFILE · " + (issue+" · "+ISSUES[issue]+"\n" if issue in ISSUES else "")
                    + "Open DiskWala. If Gallery download is enabled, "
                    "reply here with one permitted video within 1 hour. "
                    "Reuse with /dl LINK for 7 days in this chat and topic. "
                    "Use /dl forget LINK to unlink. Your upload stays in Telegram.",
            "reply_markup": InlineKeyboardMarkup([[InlineKeyboardButton("Open in DiskWala", url=url)]]),
        }
    else:
        import disk_request

        note = (
            "Send once shares this link with a third party."
            if disk_request.enabled(ctx)
            else "Draft opens a third-party chat. Only Send shares the link."
        )
        args = {
            "text": PROMPT
            + "\n"
            + note
            + "\nOptional video reply saves its ID for 7 days.",
            "reply_markup": disk_request.options(ctx, url),
        }
    key = (*scope(ctx, chat, topic), ref)
    prior = db.execute(
        "SELECT prompt,fid,kind FROM dw_owner WHERE " + COLUMNS + " AND ref=?", key
    ).fetchone()
    if prior and (prior[1] or prior[2] == "attempted"):
        return
    if prior and prior[0] and not local_only:
        # Keep the original message ID so previous replies stay valid.
        try:
            await ctx.bot.edit_message_text(chat_id=chat, message_id=prior[0], **args)
            return
        except BadRequest as exc:
            reason = str(exc).lower()
            if "not modified" in reason:
                return
            if "message to edit not found" not in reason:
                raise
    sent = await ctx.bot.send_message(chat_id=chat, **topic, **args)
    with db:
        db.execute(
            """INSERT INTO dw_owner VALUES(?,?,?,?,?,?,NULL,NULL,?)
            ON CONFLICT(bot,owner,chat,topic,ref) DO UPDATE SET
            prompt=excluded.prompt,until=excluded.until WHERE dw_owner.fid IS NULL""",
            (*key, sent.message_id, int(time.time()) + 3600),
        )


async def replay(ctx, chat, topic, ref):
    db = ctx.bot_data["db"]
    prune(db)
    row = db.execute(
        "SELECT kind,fid FROM dw_owner WHERE "
        + COLUMNS
        + " AND ref=? AND fid IS NOT NULL",
        (*scope(ctx, chat, topic), ref),
    ).fetchone()
    if not row:
        return None
    kind, fid = row
    send = ctx.bot.send_video if kind == "video" else ctx.bot.send_document
    try:
        return await send(
            chat_id=chat,
            **topic,
            **{kind: fid},
        )
    except BadRequest as exc:
        if not any(
            s in str(exc).lower()
            for s in (
                "file identifier",
                "file_id",
                "file reference",
                "file_reference",
                "wrong file",
            )
        ):
            raise
        remove(ctx, chat, topic, ref)
        return None


async def attachment(update, ctx):
    msg = update.effective_message
    original = msg.reply_to_message
    if not (
        original
        and original.from_user
        and original.from_user.id == ctx.bot.id
        and (original.text or "").startswith((PROMPT + "\n", LEGACY_PROMPT + "\n"))
    ):
        return
    # Never let a reply to this private prompt reach a chat partner or ticket handler.
    try:
        await register(update, ctx, original)
    except Exception as exc:
        # Do not print Telegram identifiers, URLs or attachment metadata.
        import logging

        logging.getLogger(__name__).warning(
            "DiskWala reply failed (%s)", type(exc).__name__
        )
    raise ApplicationHandlerStop


async def register(update, ctx, original):
    msg = update.effective_message
    actor = update.effective_user
    chat = update.effective_chat
    if (
        not actor
        or actor.is_bot
        or actor.id != ctx.bot_data.get("support_owner")
        or msg.sender_chat
        or msg.via_bot
        or original.chat_id != chat.id
        or (chat.type != "private" and not reels.allowed(update, ctx))
    ):
        return
    topic = {"message_thread_id": msg.message_thread_id}
    if not await safe(ctx, chat.id, topic):
        return
    db = ctx.bot_data["db"]
    prune(db)
    kind = "video" if msg.video else "document"
    item = msg.video or msg.document
    if (
        msg.media_group_id
        or msg.has_protected_content
        or not item
        or (
            kind == "document"
            and (item.mime_type or "").lower()
            not in {"video/mp4", "video/webm", "video/quicktime", "video/x-matroska"}
        )
    ):
        text = "Reply with a single non-protected video, or attach it as a video file."
    else:
        with db:
            changed = db.execute(
                "UPDATE dw_owner SET kind=?,fid=?,prompt=NULL,until=? WHERE "
                + COLUMNS
                + " AND prompt=? AND fid IS NULL AND until>?",
                (
                    kind,
                    item.file_id,
                    int(time.time()) + WINDOW,
                    *scope(ctx, chat.id, topic),
                    original.message_id,
                    int(time.time()),
                ),
            ).rowcount
        text = (
            "Linked for 7 days. Send the same /dl link to get your copy. Your upload stays in Telegram."
            if changed
            else "Prompt expired or already used. Send /disk LINK again."
        )
    await ctx.bot.send_message(chat_id=chat.id, text=text, **topic)
