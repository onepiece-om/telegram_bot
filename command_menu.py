"""Inline menus for FindBuddy. Callbacks never accept arbitrary commands."""

import time
from telegram import (
    ForceReply,
    InlineKeyboardButton as B,
    InlineKeyboardMarkup as K,
    Update,
)
from telegram.ext import (
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)
from telegram.error import BadRequest

import channel
import disk_import
import monitor
import feedback
import download
import extras
import panel
import owner_access
import reels
import sources

CAT = {k: v[0] for k, v in sources.TYPES.items()}
CAT.update(
    find="Find a video",
    channel="Connected channels",
    online="Online videos",
    random="Random video",
    popular="Popular videos",
)
PUBLIC = {
    "home": (
        "FindBuddy",
        (
            "videos",
            "find",
            "study",
            "jobs",
            "chat",
            "match",
            "dl",
            "caption",
            "support",
            "help","language",
        ),
    ),
    "work": (
        "Jobs",
        ("jobs", "govt", "private", "jobprofile", "jobfilters", "saved", "alerts"),
    ),
    "info": (
        "Help & privacy",
        ("help", "about", "id", "privacy", "terms", "paysupport", "support"),
    ),
}
OWNER = (
    "dashboard", "screen", "sources", "queue", "growth", "progress", "large",
    "disk",
    "stats",
    "health",
    "errors",
    "backup",
    "broadcast",
    "group",
    "history",
    "quality",
    "audio",
    "summary",
    "lyrics",
    "reels",
)
ADMIN = (
    "reports",
    "ban",
    "unban",
    "resolve",
    "remove",
    "payissues",
    "payrefund",
    "payresolve",
)
LABELS = dict(
    jobprofile="Job profile",
    jobfilters="Job filters",
    govt="Government",
    private="Private jobs",
    dl="Download",
    disk="DiskWala", large="Large videos", language="Language / भाषा",
    match="Chat preferences",
    chat="Random chat",
    paysupport="Payment help",
    id="My ID",
    group="Support group",
    payissues="Payment issues",
    payrefund="Refund help",
    payresolve="Close issue",
    remove="Remove post",
    caption="Reel caption",
)
EXPLORE_INPUTS = {"xp_test": ("explore", "test "), "xp_folder": ("explore", "folder "), "xp_channel": ("explore", "channel "), "xp_video": ("dl", "")}
ASK = dict(
    xp_test="Reply with one public TeraBox share. I will check the listing and the first MP4 header without adding a source.",
    xp_folder="Reply with one public TeraBox folder or video link. Explore will remember this source and check it for new MP4s.",
    xp_channel="Add FindBuddy as admin to your channel. Reply with @channelname or its -100 ID to follow new posts.",
    xp_video="Reply with one public TeraBox MP4 share for a one-time download. Use Add folder for multiple videos.",
    dl="Send a supported video link.",
    disk="Send a DiskWala /app/ link you have permission to download.",
    audio="Send a video link you have permission to convert.",
    summary="Send a video link for an English summary.",
    hindi="Send a video link for a Hindi summary.",
    lyrics="Send a YouTube song link.",
    broadcast="Send up to 1,000 characters for a private preview. You will confirm before sending.",
    reels="Send a topic for Shorts.",
)
GUIDES = {
    "ban": "Use /ban USER_ID to ban a user from Random Chat.",
    "unban": "Use /unban USER_ID to restore access.",
    "resolve": "Use /resolve REPORT_NUMBER to close a report.",
    "remove": "Use /remove CHANNEL_ID POST_ID to remove an indexed post.",
    "payrefund": "Use /payrefund RECEIPT_NUMBER after checking the payment issue.",
    "payresolve": "Use /payresolve RECEIPT_NUMBER after reviewing the issue.",
}
PREFIX = "FindBuddy · Reply here"


def button(title, key):
    return B(title, callback_data="pick:" + key)


def go(key):
    return button(LABELS.get(key, key.title()), "go:" + key)


def rows(items):
    return [items[i : i + 2] for i in range(0, len(items), 2)]


def nav(*names):
    return K(rows([go(k) for k in names]) + [[button("All commands", "page:home")]])


def dashboard():
    return nav(
        "stats",
        "screen",
        "health",
        "errors",
        "backup",
        "broadcast",
        "group",
        "quality",
        "history", "sources", "queue", "growth", "progress", "large", "disk",
    )


def private_link(bot):
    return K([[B("Open FindBuddy privately", url="https://t.me/" + bot.username)]])


def pages(update, ctx):
    if update.effective_chat.type != "private":
        if owner_access.verified(update,ctx):
            return {"home": ("Owner group", ("dashboard","health","errors","screen","videos","dl","disk","quality","audio","reels","help")),
                    "owner": ("Owner tools", OWNER),
                    "work": PUBLIC["work"], "info": PUBLIC["info"]}
        names = ("videos", "find", "help")
        return {"home": ("Group tools", names)}
    result = dict(PUBLIC)
    if panel.owner(update, ctx):
        result["owner"] = ("Owner tools", OWNER)
    if update.effective_user.id in channel.ADMINS:
        result["admin"] = ("Moderation", ADMIN)
    return result


def screen(update, ctx, key):
    allowed = pages(update, ctx)
    title, names = allowed[key]
    keys = rows([go(n) for n in names])
    if key == "home":
        keys += [[B("Video categories", callback_data="more:1")]]
        keys += rows(
            [button(v[0], "page:" + k) for k, v in allowed.items() if k != "home"]
        )
        if update.effective_chat.type != "private":
            keys += list(private_link(ctx.bot).inline_keyboard)
    else:
        keys.append([button("‹ Commands", "page:home")])
    return title + " · Choose an option", K(keys)


def topic(msg):
    return (
        {"message_thread_id": msg.message_thread_id}
        if msg.is_topic_message and msg.message_thread_id
        else {}
    )


def valid(update, ctx):
    msg, user, chat = (
        update.effective_message,
        update.effective_user,
        update.effective_chat,
    )
    return bool(
        user
        and not user.is_bot
        and msg
        and msg.is_accessible
        and msg.from_user
        and msg.from_user.id == (ctx.bot.id if update.callback_query else user.id)
        and not msg.sender_chat
        and not msg.via_bot
        and not msg.forward_origin
        and not getattr(msg, "business_connection_id", None)
        and chat
        and (
            chat.type in ("group", "supergroup")
            or (chat.type == "private" and chat.id == user.id)
        )
    )


async def send(update, ctx, text, kb):
    await ctx.bot.send_message(
        chat_id=update.effective_chat.id,
        text=text,
        reply_markup=kb,
        **topic(update.effective_message)
    )


async def directory(update, ctx):
    if valid(update, ctx):
        await send(update, ctx, *screen(update, ctx, "home"))


async def category(update, ctx, key):
    if key == "channel" and update.effective_chat.type != "private":
        return await send(
            update, ctx, "Channel search is private.", private_link(ctx.bot)
        )
    browse = "all" if key == "find" else key
    title = CAT[key]
    kb = [
        [
            B(
                "Browse" if key != "random" else "Pick one",
                callback_data="cat:" + browse,
            ),
            button("Search by title", "ask:" + browse),
        ]
    ]
    if key in ("find", "all"):
        kb.append([button("Online only", "ask:online")])
        if update.effective_chat.type == "private":
            kb[-1].append(button("My channels", "ask:channel"))
    kb.append(
        [B("Categories", callback_data="more:1"), button("Commands", "page:home")]
    )
    if update.effective_chat.type == "private":
        state = ctx.user_data.setdefault("flow", {})
        state.clear()
        state.update(mode="videos", category=browse)
    await send(update, ctx, title + " · Choose how to search", K(kb))


async def media_access(update, ctx):
    if not valid(update, ctx):
        return False
    if update.effective_chat.type == "private":
        return panel.owner(update, ctx)
    return bool(
        reels.allowed(update, ctx)
        and await disk_import.safe(
            ctx, update.effective_chat.id, topic(update.effective_message)
        )
    )


def media_keys(kind, owner, auto=False):
    keys = []
    if kind == "dl":
        keys.append([button("Download from link", "ask:dl")])
        if owner:
            keys.append(
                [
                    go("quality"),
                    button(
                        "Auto off" if auto else "Auto on",
                        "auto:off" if auto else "auto:on",
                    ),
                ]
            )
            keys.append([go("audio"), go("summary")])
            keys.append([go("disk")])
        else:
            keys.append([button("Auto off" if auto else "Auto on",
                                "pubauto:off" if auto else "pubauto:on")])
    elif kind == "audio":
        keys.append([button("Video link → Audio", "ask:audio"), go("dl")])
    elif kind == "reels":
        keys.append(
            [button("Play next", "play:next"), button("Choose topic", "ask:reels")]
        )
    else:
        if owner and kind == "summary":
            keys.append(
                [
                    button("English summary", "ask:summary"),
                    button("Hindi summary", "ask:hindi"),
                ]
            )
        if owner and kind == "lyrics":
            keys.append([button("YouTube song link", "ask:lyrics")])
        keys.append([go("caption") if kind != "caption" else go("dl")])
        if owner:
            keys[-1].append(go("summary" if kind != "summary" else "lyrics"))
    keys.append([button("Commands", "page:home")])
    return K(keys)


async def download_menu(update, ctx):
    if not valid(update, ctx):
        return
    if ctx.args:
        return await download.start(update, ctx)
    owner = await media_access(update, ctx)
    if not owner and update.effective_chat.type != "private":
        return
    m = update.message
    auto = owner and download.is_download_topic(
        ctx.bot_data["db"], m.chat_id, m.message_thread_id if m.chat_id < 0 else 0
    )
    text = "Download video"
    if owner:
        text += " · Auto " + ("on" if auto else "off")
        text += "\nTeraBox · /dl followed by one public MP4 share link."
    else:
        auto = download.public_auto(ctx.bot_data["db"], m.chat_id)
        text += " · Auto " + ("on" if auto else "off")
        text += "\nYouTube, Instagram or Facebook"
        text += "\nPaste one public video link." if auto else "\nUse /dl LINK for one video."
        text += "\nOne request every 10 minutes."
    keys=media_keys("dl",owner,auto)
    if owner and m.chat_id>0:
        extra = [[go("large"), go("progress")]]
        if ctx.bot_data.get("explore"):
            extra.append([B("Explore", callback_data="xp:all")])
        keys = K([*keys.inline_keyboard[:-1], *extra, keys.inline_keyboard[-1]])
    return await send(update,ctx,text,keys)


async def disk_menu(update, ctx):
    if not await media_access(update, ctx):
        return
    m = update.message
    if not ctx.args:
        mode=" (per file)" if download.LOCAL else " per file · /large for parts"
        text = (f"DiskWala · Owner only\nVideo upload limit · {download.LIMIT // 1048576} MiB{mode}\n"
                "Use a free public /app/ link. If there is no supported video, you can link your own copy. "
                "This command does not contact other bots.")
        return await send(update, ctx, text, K([[button("Check link", "ask:disk")], [go("dl")]]))
    if len(ctx.args) != 1 or not disk_import.digest(ctx.args[0]):
        return await send(update, ctx, "Use an HTTPS DiskWala /app/ link with a 24-character file ID, without a query string.", K([[button("Try again", "ask:disk")]]))
    if monitor.full(ctx.bot_data,True):
        return await send(update, ctx, "Download queue full. Try again shortly.", K([[go("disk")]]))
    feedback.schedule(ctx, download.job(ctx, m.chat_id, topic(m), ctx.args[0], guided=True), "Checking DiskWala…")


async def music_menu(update, ctx):
    if await media_access(update, ctx):
        await send(update, ctx, "Choose a tool, then send your link.",
                   nav("audio", "dl", "lyrics"))


async def audio_menu(update, ctx):
    reply = update.message.reply_to_message
    if ctx.args or (reply and download.first_link(reply.text or "")):
        return await extras.audio(update, ctx)
    if await media_access(update, ctx):
        await send(
            update, ctx, "Audio · Choose a video source", media_keys("audio", True)
        )


async def reels_menu(update, ctx):
    if not await media_access(update, ctx):
        return
    if ctx.args:
        return await reels.show(update, ctx)
    await send(update, ctx, "Reels · Choose how to play", media_keys("reels", True))


async def allowed_input(update, ctx, key):
    dm = update.effective_chat.type == "private"
    if key in EXPLORE_INPUTS:
        return dm and panel.owner(update, ctx) and bool(ctx.bot_data.get("explore"))
    if key in CAT:
        return dm or key != "channel"
    if key == "dl" and dm:
        return True
    if key == "broadcast":
        return panel.owner(update, ctx)
    return key in ASK and await media_access(update, ctx)


async def invoke(update, ctx, command, argument=""):
    # Only fixed, whitelisted actions reach here. Re-enter normal command guards.
    msg = update.effective_message
    text = "/" + command
    data = {
        "message_id": msg.message_id,
        "date": int(time.time()),
        "chat": msg.chat.to_dict(),
        "from": update.effective_user.to_dict(),
        "text": text + (" " + argument if argument else ""),
        "entities": [{"type": "bot_command", "offset": 0, "length": len(text)}],
    }
    if topic(msg):
        data.update(topic(msg), is_topic_message=True)
    await ctx.application.process_update(
        Update.de_json({"update_id": update.update_id, "message": data}, ctx.bot)
    )


async def prompt(update, ctx, key):
    m = update.effective_message
    hint = ASK[key] if key in ASK else "Enter a title for " + CAT[key] + "."
    # In groups target the request to the person who pressed the button.
    from telegram import MessageEntity

    mention = " · you" if m.chat_id < 0 else ""
    entities = (
        [MessageEntity("text_mention", len(PREFIX) + 3, 3, user=update.effective_user)]
        if mention
        else None
    )
    result = await ctx.bot.send_message(
        chat_id=m.chat_id,
        text=PREFIX
        + mention
        + " · "
        + hint
        + "\nValid for 5 minutes. /cancel to close.",
        entities=entities,
        reply_markup=ForceReply(
            selective=bool(mention), input_field_placeholder="Reply here"
        ),
        **topic(m)
    )
    pending = ctx.user_data.setdefault("menu_prompts", {})
    now = time.monotonic()
    for scope in list(pending):
        if pending[scope][0] <= now or len(pending) >= 8:
            pending.pop(scope)
    pending[(m.chat_id, topic(m).get("message_thread_id"))] = (
        now + 300,
        result.message_id,
        key,
    )


async def consume(update, ctx):
    m = update.message
    parent = m.reply_to_message
    if (
        not parent
        or not parent.from_user
        or parent.from_user.id != ctx.bot.id
        or not (parent.text or "").startswith(PREFIX + " · ")
    ):
        return
    if not valid(update, ctx):
        raise ApplicationHandlerStop
    scope = (m.chat_id, topic(m).get("message_thread_id"))
    pending = ctx.user_data.get("menu_prompts", {})
    item = pending.get(scope)
    if not item or item[1] != parent.message_id or item[0] <= time.monotonic():
        await send(update, ctx, "Prompt expired. Choose again.", nav())
        raise ApplicationHandlerStop
    _, _, key = pending.pop(scope)
    if m.chat_id > 0 and (
        update.effective_user.id in ctx.bot_data["room"].users
        or ctx.user_data.get("flow", {}).get("mode") == "support"
    ):
        await send(update, ctx, "Finish your chat or support request first.", nav())
        raise ApplicationHandlerStop
    if not await allowed_input(update, ctx, key):
        raise ApplicationHandlerStop
    value = (m.text or "").strip()
    if (
        not value
        or value.startswith("/")
        or (
            key in {"dl", "disk", "audio", "lyrics", "summary", "hindi"}
            and (len(value.split()) != 1 or not download.first_link(value))
        )
    ):
        await send(
            update, ctx, "Send a single link or the requested text. Try again.", nav()
        )
    elif key in EXPLORE_INPUTS:
        import terabox
        command, prefix = EXPLORE_INPUTS[key]
        if key != "xp_channel":
            try:
                if len(value.split()) != 1:
                    raise ValueError
                value = terabox.clean(value)
            except (ValueError, terabox.Error):
                await send(update, ctx, "Use one public HTTPS TeraBox share without a password. Try /explore tera again.", nav())
                raise ApplicationHandlerStop
        await invoke(update, ctx, command, prefix + value)
    elif key in CAT:
        await invoke(update, ctx, key, value[:150])
    elif key == "hindi":
        await invoke(update, ctx, "summary", "hi " + value)
    elif key == "summary":
        await invoke(update, ctx, "summary", "en " + value)
    else:
        await invoke(update, ctx, key, value)
    raise ApplicationHandlerStop


async def cancel(update, ctx):
    if not valid(update, ctx):
        return
    m = update.message
    if m.chat_id > 0 and ctx.user_data.get("flow", {}).get("mode") == "support":
        return
    pending = ctx.user_data.get("menu_prompts", {})
    if pending.pop((m.chat_id, topic(m).get("message_thread_id")), None):
        await send(update, ctx, "Request cancelled.", nav())
        raise ApplicationHandlerStop
    if m.chat_id > 0 and update.effective_user.id not in ctx.bot_data["room"].users:
        await send(update, ctx, "No pending command prompt.", nav())
        raise ApplicationHandlerStop


async def choose(update, ctx):
    q = update.callback_query
    if not valid(update, ctx):
        return await q.answer("Unavailable")
    m = q.message
    action, _, key = q.data[5:].partition(":")
    allowed = pages(update, ctx)
    dm = m.chat.type == "private"
    if action=="ui" and dm and key in ("en","hi","default"):
        await q.answer()
        return await invoke(update,ctx,"language",key)
    if action == "page" and key in allowed:
        await q.answer()
        text, kb = screen(update, ctx, key)
        try:
            await m.edit_text(text, reply_markup=kb)
        except BadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise
        return
    if action == "ask" and await allowed_input(update, ctx, key):
        if dm and ctx.user_data.get("flow", {}).get("mode") == "support":
            return await q.answer(
                "Finish support or send /cancel first.", show_alert=True
            )
        await q.answer()
        return await prompt(update, ctx, key)
    if action=="make" and key in ("split","single") and (panel.owner(update,ctx) or owner_access.verified(update,ctx)):
        await q.answer()
        return await invoke(update,ctx,"large","on" if key=="split" else "off")
    if action=="make" and key in ("check","show","hide") and (panel.owner(update,ctx) or owner_access.verified(update,ctx)):
        await q.answer()
        if key=="check":
            return await invoke(update,ctx,"sources","check")
        return await invoke(update,ctx,"progress","on" if key=="show" else "off")
    if action == "make" and key == "backup" and panel.owner(update, ctx):
        await q.answer()
        return await invoke(update, ctx, "backup", "confirm")
    if action == "go" and not dm and owner_access.verified(update,ctx) and key in owner_access.PRIVATE:
        await q.answer("Opening in your private bot chat.")
        return await invoke(update,ctx,key)
    if action == "go":
        names = {n for _, items in allowed.values() for n in items}
        if (
            not dm
            and not owner_access.verified(update,ctx)
            and key not in ("videos", "find", "help")
            and not await media_access(update, ctx)
        ):
            return await q.answer("Unavailable")
        if key in names:
            await q.answer()
            return await invoke(update, ctx, key)
    if action == "pubauto" and key in ("on", "off") and dm and not panel.owner(update, ctx):
        download.remember(ctx.bot_data["db"], m.chat_id, 0 if key == "on" else -1)
        await q.answer("Auto " + key)
        return await invoke(update, ctx, "dl")
    if action == "auto" and key in ("on", "off") and await media_access(update, ctx):
        if not dm and not m.is_topic_message:
            return await q.answer("Use a separate topic for automatic downloads.",show_alert=True)
        place = 0 if dm else m.message_thread_id
        db = ctx.bot_data["db"]
        if key == "on":
            download.remember(db, m.chat_id, place)
        elif download.is_download_topic(db, m.chat_id, place):
            download.forget(db, m.chat_id)
        await q.answer("Auto " + key)
        return await invoke(update, ctx, "dl")
    if (
        action == "play"
        and key == "next"
        and await media_access(update, ctx)
    ):
        await q.answer()
        ctx.user_data["reel_term"] = ""
        return await reels.show(update, ctx)
    await q.answer("Unavailable")


def register(app):
    messages = filters.UpdateType.MESSAGE
    app.add_handler(
        MessageHandler(
            messages & filters.REPLY & ~filters.COMMAND & filters.TEXT, consume
        ),
        group=-9,
    )
    app.add_handler(CommandHandler("cancel", cancel, filters=messages), group=-9)
    app.add_handler(CommandHandler("commands", directory, filters=messages))
    app.add_handler(CallbackQueryHandler(choose, pattern=r"^pick:"))
    for cmd, fn in [
        ("dl", download_menu),
        ("disk", disk_menu),
        ("audio", audio_menu),
        ("music", music_menu),
        ("reels", reels_menu),
    ]:
        app.add_handler(CommandHandler(cmd, fn, filters=messages))
