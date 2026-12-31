"""Private support inbox. No forwarding or persistent copy of support text."""

import os
import re
import secrets
import time
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import ForceReply
from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop

import chat_safety

PROMPT = "FindBuddy Support · Send your question"
CHOICE = "FindBuddy Support · New request"
TICKET = "FindBuddy · Support request"
RESPONSE = "FindBuddy · Support reply"
WINDOW = 7 * 86400
LIMIT = 1500
UNAVAILABLE = "Support is temporarily unavailable. Your request was not sent."


def configure(app):
    raw = os.getenv("SUPPORT_USER_ID", "").strip()
    owner = int(raw) if re.fullmatch(r"[1-9][0-9]{0,15}", raw) else 0
    app.bot_data["support_owner"] = owner if owner < 2**52 else 0
    db = app.bot_data["db"]
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS support_inbox(
            bot INTEGER PRIMARY KEY, owner INTEGER NOT NULL, chat INTEGER NOT NULL CHECK(chat<0))""")
        if "anchor" not in {
            r[1] for r in db.execute("PRAGMA table_info(support_inbox)")
        }:
            db.execute("ALTER TABLE support_inbox ADD COLUMN anchor INTEGER")
        cols = {r[1] for r in db.execute("PRAGMA table_info(support_routes)")}
        if cols and "inbox" not in cols:
            if not db.in_transaction:
                db.execute("BEGIN")
            db.execute("ALTER TABLE support_routes RENAME TO legacy_support_routes")
        db.execute("""CREATE TABLE IF NOT EXISTS support_routes(
            owner INTEGER, inbox INTEGER NOT NULL, mid INTEGER, requester INTEGER, created INTEGER,
            ticket TEXT, state TEXT DEFAULT 'Open', PRIMARY KEY(owner,inbox,mid))""")
        if cols and "inbox" not in cols:
            # Positive old DM routes cannot match new group message IDs.
            ticket = "ticket" if "ticket" in cols else "'OLD'||mid"
            state = "state" if "state" in cols else "'Open'"
            db.execute(f"""INSERT INTO support_routes
                SELECT owner,owner,mid,requester,created,{ticket},{state} FROM legacy_support_routes""")
            db.execute("DROP TABLE legacy_support_routes")
        prune(db)


def inbox_id(ctx):
    row = (
        ctx.bot_data["db"]
        .execute(
            "SELECT chat FROM support_inbox WHERE bot=? AND owner=?",
            (ctx.bot.id, ctx.bot_data["support_owner"]),
        )
        .fetchone()
    )
    return row[0] if row else None


async def private_pair(ctx, chat):
    result = await owned_private(ctx, chat)
    return result[0] if result and result[1] == 2 else None


async def owned_private(ctx, chat):
    """Require private group, verified creator and current bot membership."""
    if not chat or chat >= 0:
        return None
    try:
        info = await ctx.bot.get_chat(chat)
        if (
            info.id != chat
            or info.type not in ("group", "supergroup")
            or info.username
            or info.active_usernames
            or info.linked_chat_id
            or info.location
        ):
            return None
        admins = await ctx.bot.get_chat_administrators(chat)
        if not any(
            a.status == "creator" and a.user.id == ctx.bot_data["support_owner"]
            for a in admins
        ):
            return None
        member = await ctx.bot.get_chat_member(chat, ctx.bot.id)
        if member.user.id != ctx.bot.id or member.status not in (
            "member",
            "administrator",
        ):
            return None
        count = await ctx.bot.get_chat_member_count(chat)
        return (info,count) if count >= 2 else None
    except TelegramError:
        return None


async def shortcut(ctx, msg, args):
    """Only an authenticated operator DM can request a members-only message link."""
    uid = msg.from_user.id
    if (
        not ctx.bot_data["support_owner"]
        or uid != ctx.bot_data["support_owner"]
        or msg.chat_id != uid
        or msg.chat.type != "private"
        or msg.forward_origin
        or msg.via_bot
        or msg.sender_chat
        or msg.from_user.is_bot
        or getattr(msg, "business_connection_id", None)
    ):
        await send(ctx.bot, uid, "Access denied.")
        return
    if args:
        await send(
            ctx.bot,
            uid,
            "Send /group alone. Telegram verifies your account automatically.",
        )
        return
    chat = inbox_id(ctx)
    info = await private_pair(ctx, chat)
    bind = f"/bindsupport@{ctx.bot.username}"
    if not info:
        await send(
            ctx.bot,
            uid,
            f"Cannot verify the support group. Keep it private with just you as owner and this bot. Send {bind} inside the group.",
        )
        return
    if info.type != "supergroup" or chat >= -(10**12):
        await send(
            ctx.bot,
            uid,
            f"Owner verified. This is a basic group. For a direct link, enable Topics in group settings if available, keep the group private and send {bind} there again.",
        )
        return
    db = ctx.bot_data["db"]
    key = (ctx.bot.id, uid, chat)
    row = db.execute(
        "SELECT anchor FROM support_inbox WHERE bot=? AND owner=? AND chat=?", key
    ).fetchone()
    if not row:
        await send(ctx.bot, uid, "Group unavailable.")
        return
    anchor = row[0]
    if not anchor:
        # Upgrade a group connected before shortcuts existed. No ticket text is used.
        marker = await send(ctx.bot, chat, "FindBuddy Support · Private inbox")
        anchor = marker.message_id
        with db:
            db.execute(
                "UPDATE support_inbox SET anchor=? WHERE bot=? AND owner=? AND chat=?",
                (anchor, *key),
            )
    if anchor <= 0:
        await send(ctx.bot, uid, f"Please send {bind} again in the private group.")
        return
    # Convert Bot API supergroup ID to the MTProto channel ID for t.me/c.
    link = f"https://t.me/c/{-chat - 10**12}/{anchor}"
    await send(
        ctx.bot,
        uid,
        "Owner verified · Private group",
        protect_content=False,
        reply_markup=K([[B("Open FindBuddy Support", url=link)]]),
    )


async def group(update, ctx):
    msg = update.message
    chat = msg.chat_id
    owner = ctx.bot_data["support_owner"]
    bound = inbox_id(ctx)
    text = (msg.text or "").strip()
    cmd = text.lower().removesuffix("@" + ctx.bot.username.lower())
    setup = cmd == "/bindsupport"
    if cmd == "/group":
        raise ApplicationHandlerStop
    if not setup and chat != bound:
        return
    if (
        not owner
        or not msg.from_user
        or msg.from_user.id != owner
        or msg.from_user.is_bot
        or msg.sender_chat
        or msg.forward_origin
        or msg.via_bot
    ):
        raise ApplicationHandlerStop
    # Keep menu commands separate from ticket replies.
    import command_menu as cm
    head, _, target = (text.split() or [""])[0].lower().partition("@")
    import owner_access
    if (not setup and owner_access.verified(update,ctx) and head.startswith("/")
            and head[1:] in owner_access.GENERAL | owner_access.PANEL | set(cm.CAT)):
        return
    if cmd == "/commands":
        return
    if (
        not setup
        # Only in a separate topic; the main topic stays for complaints.
        and getattr(msg, "is_topic_message", False)
        and (head in ("/videos", "/menu", "/help", "/reels", "/dl", "/disk", "/audio", "/summary", "/commands")
             or head in {"/"+key for key in cm.CAT} or head in ("/movie","/tv","/series","/clips","/episode","/documentaries"))
        and target in ("", ctx.bot.username.lower())
    ):
        return
    db = ctx.bot_data["db"]
    if setup:
        if await private_pair(ctx, chat):
            note = (
                "Use /group in my private chat to open this group."
                if msg.chat.type == "supergroup"
                else "For the /group shortcut, enable Topics if available and bind again in the private supergroup."
            )
            marker = await send(
                ctx.bot,
                chat,
                "Support group connected. Keep this group private with just you and the bot. "
                + note,
                reply_markup=cm.private_link(ctx.bot),
            )
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO support_inbox(bot,owner,chat,anchor) VALUES(?,?,?,?)",
                    (
                        ctx.bot.id,
                        owner,
                        chat,
                        marker.message_id if msg.chat.type == "supergroup" else None,
                    ),
                )
        else:
            await send(
                ctx.bot,
                chat,
                "Could not verify the group. Create a private group you own with only you and this bot.",
            )
        raise ApplicationHandlerStop
    parent = msg.reply_to_message
    ticket = (
        parent
        and parent.chat_id == chat
        and parent.from_user
        and parent.from_user.id == ctx.bot.id
        and (parent.text or "").startswith(TICKET + "\n")
    )
    if not ticket and cmd != "/support":
        raise ApplicationHandlerStop
    with db:
        prune(db)
    if not await private_pair(ctx, chat):
        raise ApplicationHandlerStop
    if not ticket:
        await status(ctx, chat, chat)
    elif not text or len(text) > LIMIT or text.startswith("/"):
        await send(ctx.bot, chat, "Reply with plain text only, up to 1,500 characters.")
    else:
        try:
            await answer_ticket(ctx, msg, chat, owner, text)
        except TelegramError:
            await send(ctx.bot, chat, "Could not confirm delivery to the requester.")
    raise ApplicationHandlerStop


async def answer_ticket(ctx, msg, chat, owner, text):
    db = ctx.bot_data["db"]
    row = db.execute(
        "SELECT requester,ticket,state FROM support_routes WHERE owner=? AND inbox=? AND mid=?",
        (owner, chat, msg.reply_to_message.message_id),
    ).fetchone()
    if (
        not row
        or row[2] == "Resolved"
        or not msg.reply_to_message.text.startswith(f"{TICKET}\n#{row[1]} · ")
    ):
        await send(ctx.bot, chat, "This request expired or is resolved.")
        return
    if chat_safety.restricted(db, row[0]):
        text = chat_safety.plain_text(text, msg.entities, is_support=True)
        if not text:
            await send(
                ctx.bot,
                chat,
                "Restricted account. Reply with plain text only, without links, numbers or contact details.",
            )
            return
    await send(ctx.bot, row[0], RESPONSE + f" · #{row[1]}\n\n" + text)
    with db:
        db.execute(
            "UPDATE support_routes SET state='Answered' WHERE owner=? AND inbox=? AND ticket=?",
            (owner, chat, row[1]),
        )
    await send(ctx.bot, chat, "Reply sent.")


async def status(ctx, chat, target):
    import command_menu as cm
    counts = dict(
        ctx.bot_data["db"].execute(
            "SELECT state,count(DISTINCT ticket) FROM support_routes WHERE owner=? AND inbox=? GROUP BY state",
            (ctx.bot_data["support_owner"], chat),
        )
    )
    await send(
        ctx.bot,
        target,
        "Support inbox connected.\n"
        + " · ".join(
            f"{label} {counts.get(label, 0)}"
            for label in ("Open", "Answered", "Resolved")
        )
        + "\nUse Telegram Reply within 7 days. Mark resolved when finished. Send /group in my private chat for the shortcut.",
        protect_content=target < 0,
        reply_markup=cm.nav("group", "dashboard") if target>0 else cm.private_link(ctx.bot),
    )


def prune(db):
    db.execute(
        "DELETE FROM support_routes WHERE created<=?", (int(time.time()) - WINDOW,)
    )


def category(text):
    for label, pattern in (
        ("Safety", r"abuse|harass|spam|unsafe|threat|bully|scam|blackmail|report|धमकी"),
        ("Privacy", r"privacy|delete|erase|data removal|age correction|डिलीट"),
        ("Payments", r"pay|refund|star[s]?\b|charge|paisa|पैसे"),
        ("Jobs", r"jobs?|vacanc|recruit|apply|naukri|नौकरी"),
        ("Study", r"study|padhai|exam|notes|lecture|पढ़ाई"),
        ("Videos", r"videos?|movies?|episode|series|फिल्म"),
        ("Chat", r"chat|match|partner|चैट"),
    ):
        if re.search(pattern, text, re.IGNORECASE):
            return label
    return "General"


def first_name(user):
    raw = " ".join((user.first_name or "").split())
    if (
        not raw
        or len(raw) > 48
        or not all(c in " -’'" or unicodedata.category(c)[0] in ("L", "M") for c in raw)
    ):
        return ""
    return raw


async def send(bot, uid, text, *, protect_content=True, **kwargs):
    return await bot.send_message(
        chat_id=uid,
        text=text,
        protect_content=protect_content,
        disable_web_page_preview=True,
        **kwargs,
    )


async def begin(ctx, uid, user):
    db = ctx.bot_data["db"]
    flow = ctx.user_data.setdefault("flow", {})
    flow.clear()
    chat = inbox_id(ctx)
    if uid == ctx.bot_data["support_owner"]:
        import command_menu as cm
        if await private_pair(ctx, chat):
            await status(ctx, chat, uid)
        else:
            await send(
                ctx.bot,
                uid,
                f"Support group unavailable. Send /bindsupport@{ctx.bot.username} in your private group with only this bot.",
                reply_markup=cm.nav("group","dashboard"),
            )
        return
    if not chat:
        await send(ctx.bot, uid, UNAVAILABLE)
        return
    name = "" if chat_safety.restricted(db, uid) else first_name(user)
    if not name:
        await prompt(ctx, uid, "")
        return
    sid = secrets.token_hex(6)
    flow.update(mode="support", sid=sid, until=time.monotonic() + 600)
    await send(
        ctx.bot,
        uid,
        CHOICE
        + "\nThe operator receives your message and numeric Telegram ID in a private support group. Include your Telegram first name?",
        reply_markup=K(
            [
                [B("Use " + name, callback_data=f"sup:name:{sid}")],
                [
                    B("Without name", callback_data=f"sup:hide:{sid}"),
                    B("Cancel", callback_data=f"sup:cancel:{sid}"),
                ],
            ]
        ),
    )


async def prompt(ctx, uid, name):
    msg = await send(
        ctx.bot,
        uid,
        PROMPT
        + "\n"
        + ("Name · " + name if name else "Name hidden")
        + "\nReply with your problem or suggestion. The operator sees your message and Telegram ID in a private support group. No passwords, OTPs or banking details. Use /paysupport for Stars. /cancel to stop.",
        reply_markup=ForceReply(
            selective=True, input_field_placeholder="Problem or suggestion"
        ),
    )
    flow = ctx.user_data.setdefault("flow", {})
    flow.clear()
    flow.update(
        mode="support",
        prompt=msg.message_id,
        include=bool(name),
        until=time.monotonic() + 600,
    )


async def close(ctx, q, owner, token):
    db = ctx.bot_data["db"]
    chat = inbox_id(ctx)
    if (
        not owner
        or q.from_user.id != owner
        or not q.message
        or q.message.chat.id != chat
        or q.message.chat.type not in ("group", "supergroup")
        or not await private_pair(ctx, chat)
    ):
        await q.answer(
            "Only the operator in the connected private group can do this.",
            show_alert=True,
        )
        return
    with db:
        prune(db)
    row = db.execute(
        "SELECT requester,state FROM support_routes WHERE owner=? AND inbox=? AND mid=? AND ticket=?",
        (owner, chat, q.message.message_id, token),
    ).fetchone()
    if not row or row[1] == "Resolved":
        await q.answer("Already closed, expired or unavailable.")
        return
    with db:
        db.execute(
            "UPDATE support_routes SET state='Resolved' WHERE owner=? AND inbox=? AND ticket=?",
            (owner, chat, token),
        )
    await q.answer("Resolved")
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except TelegramError:
        pass
    try:
        await send(
            ctx.bot,
            row[0],
            f"Support #{token} · Resolved\nStill need help? Open /support.",
        )
    except TelegramError:
        await send(ctx.bot, chat, f"#{token} closed. Could not notify the requester.")


async def callback(update, ctx):
    q = update.callback_query
    uid = q.from_user.id
    owner = ctx.bot_data["support_owner"]
    db = ctx.bot_data["db"]
    bits = q.data.split(":")
    if len(bits) == 3 and bits[1] == "resolve":
        await close(ctx, q, owner, bits[2])
    elif not q.message or q.message.chat.type != "private" or q.message.chat.id != uid:
        await q.answer("Use /support privately.", show_alert=True)
    elif not owner or owner == ctx.bot.id:
        await q.answer(UNAVAILABLE, show_alert=True)
    elif uid in ctx.bot_data["room"].users:
        await q.answer("Use /exit before opening support.", show_alert=True)
    else:
        with db:
            prune(db)
        flow = ctx.user_data.setdefault("flow", {})
        if q.data == "sup:open":
            await q.answer()
            await begin(ctx, uid, q.from_user)
        elif (
            len(bits) != 3
            or bits[1] not in ("name", "hide", "cancel")
            or flow.get("sid") != bits[2]
            or flow.get("until", 0) <= time.monotonic()
        ):
            await q.answer("Expired. Open /support again.")
        else:
            await q.answer()
            flow.clear()
            if bits[1] == "cancel":
                await send(ctx.bot, uid, "Request cancelled.")
            else:
                name = (
                    first_name(q.from_user)
                    if bits[1] == "name" and not chat_safety.restricted(db, uid)
                    else ""
                )
                await prompt(ctx, uid, name)
    raise ApplicationHandlerStop


async def handle(update, ctx):
    msg = update.message
    if (
        not msg
        or not msg.from_user
        or msg.from_user.is_bot
        or msg.successful_payment
        or msg.refunded_payment
    ):
        return
    uid = msg.from_user.id
    if msg.chat_id != uid:
        return
    reply = msg.reply_to_message
    parent = (
        (reply.text or "")
        if reply and reply.from_user and reply.from_user.id == ctx.bot.id
        else ""
    )
    text = (msg.text or "").strip()
    route = re.fullmatch(
        r"/group(?:@" + re.escape(ctx.bot.username) + r")?(?:\s+(.*))?",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if route:
        try:
            await shortcut(ctx, msg, route[1])
        except TelegramError:
            await send(ctx.bot, uid, "Group unavailable. Try again later.")
        raise ApplicationHandlerStop
    command = re.fullmatch(
        r"/support(?:@" + re.escape(ctx.bot.username) + r")?(?:\s+(.*))?",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    flow = ctx.user_data.setdefault("flow", {})
    pending = flow.get("mode") == "support"
    if pending and text.startswith("/") and not command:
        flow.clear()
        if text.lower() == "/cancel":
            await send(ctx.bot, uid, "Request cancelled.")
            raise ApplicationHandlerStop
        if not parent.startswith((PROMPT, CHOICE, TICKET, RESPONSE)):
            return
    if not (
        command or pending or parent.startswith((PROMPT, CHOICE, TICKET, RESPONSE))
    ):
        return
    try:
        await dispatch(ctx, uid, msg, command, parent, text, flow)
    except TelegramError:
        try:
            await send(
                ctx.bot,
                uid,
                "Delivery could not be confirmed. Please check before retrying.",
            )
        except TelegramError:
            pass
    raise ApplicationHandlerStop


async def dispatch(ctx, uid, msg, command, parent, text, flow):
    owner = ctx.bot_data["support_owner"]
    db = ctx.bot_data["db"]
    if not owner or owner == ctx.bot.id:
        await send(ctx.bot, uid, UNAVAILABLE)
        return
    if uid in ctx.bot_data["room"].users:
        await send(
            ctx.bot,
            uid,
            "Leave Random Chat with /exit before using /support. Nothing was sent.",
        )
        return
    now = int(time.time())
    with db:
        prune(db)
    if command and not command[1]:
        await begin(ctx, uid, msg.from_user)
        return
    if command:
        text = command[1].strip()
        flow.clear()
        parent = ""
    if (
        msg.forward_origin
        or msg.via_bot
        or not text
        or len(text) > LIMIT
        or text.startswith("/")
    ):
        await send(
            ctx.bot,
            uid,
            "Use plain text only, up to 1,500 characters. Nothing was sent.",
        )
        return
    if parent.startswith(TICKET + "\n") or uid == owner:
        await send(
            ctx.bot,
            uid,
            "Only the assigned operator can reply in the connected private group.",
        )
        return
    chat = inbox_id(ctx)
    if not chat:
        await send(ctx.bot, uid, UNAVAILABLE)
        return
    name = ""
    if not command and not parent.startswith(RESPONSE):
        if (
            flow.get("until", 0) <= time.monotonic()
            or not flow.get("prompt")
            or (
                msg.reply_to_message
                and msg.reply_to_message.message_id != flow["prompt"]
            )
        ):
            await send(
                ctx.bot,
                uid,
                "Choose a name option or reopen /support. Nothing was sent.",
            )
            return
        if flow.get("include"):
            name = first_name(msg.from_user)
    if chat_safety.restricted(db, uid):
        name = ""
        text = chat_safety.plain_text(text, msg.entities, is_support=True)
        if not text:
            await send(
                ctx.bot,
                uid,
                "Plain text only. No links, numbers or contact details. Try /support Delete my data",
            )
            return
    if (
        db.execute(
            "SELECT count(*) FROM support_routes WHERE requester=? AND created>?",
            (uid, now - 300),
        ).fetchone()[0]
        >= 3
    ):
        await send(
            ctx.bot, uid, "Please wait 5 minutes before sending another request."
        )
        return
    ref = re.match(re.escape(RESPONSE) + r" · #([A-F0-9]{10})\n", parent)
    if ref:
        token = ref[1]
        row = db.execute(
            "SELECT created,state FROM support_routes WHERE owner=? AND inbox=? AND ticket=? AND requester=? ORDER BY created LIMIT 1",
            (owner, chat, token, uid),
        ).fetchone()
        if not row or row[1] == "Resolved":
            await send(
                ctx.bot, uid, "Ticket closed or expired. Use /support to open another."
            )
            return
    else:
        token = secrets.token_hex(5).upper()
    timestamp = datetime.fromtimestamp(now, ZoneInfo("Asia/Kolkata")).strftime(
        "%d %b · %H:%M IST"
    )
    label = "Follow-up" if ref else category(text)
    header = f"{TICKET}\n#{token} · {label}\nName · {name or 'Not shared'}\nUser ID · {uid}\n{timestamp}\n\n"
    if not await private_pair(ctx, chat):
        await send(ctx.bot, uid, UNAVAILABLE)
        return
    sent = await send(
        ctx.bot,
        chat,
        header + text,
        reply_markup=K([[B("Mark resolved", callback_data=f"sup:resolve:{token}")]]),
    )
    with db:
        db.execute(
            "UPDATE support_routes SET state='Open' WHERE owner=? AND inbox=? AND ticket=?",
            (owner, chat, token),
        )
        db.execute(
            "INSERT INTO support_routes(owner,inbox,mid,requester,created,ticket,state) VALUES(?,?,?,?,?,?,'Open')",
            (owner, chat, sent.message_id, uid, now, token),
        )
    flow.clear()
    await send(ctx.bot, uid, f"Request sent · #{token}\nReplies will arrive here.")
