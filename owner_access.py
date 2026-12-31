"""Group admission and command routing. Never derive permissions from a username."""
import logging
import time
from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop, TypeHandler
import error_report
import support

LOG = logging.getLogger(__name__)
PANEL = {"health", "dashboard", "stats", "errors", "sources", "growth",
         "queue", "progress", "large", "screen"}
# Private flows share a user's DM state, so start them in the actual owner DM.
PRIVATE = {"explore", "backup", "broadcast", "announce", "history", "group", "language",
           "match", "chat", "exit", "block", "report", "media", "testvisit",
           "paysupport", "terms", "jobprofile", "jobfilters", "alerts", "saved",
           "jobs", "govt", "private", "study", "job", "sarkari", "padhai", "channel",
           "reports", "ban", "unban", "resolve", "payissues", "payrefund", "payresolve", "remove"}
GENERAL = {"start", "menu", "commands", "stop", "id", "about", "help", "privacy",
           "videos","dl","disk","reels","audio","music","summary","quality","lyrics","caption",
           "movie","tv","series","episode","documentaries","clips","cancel"}

async def leave(ctx, chat):
    try:
        await ctx.bot.leave_chat(chat)
    except TelegramError as exc:
        LOG.warning("Group exit failed (%s). Group commands remain blocked.",type(exc).__name__)

async def reject(update):
    if update.callback_query:
        try:
            await update.callback_query.answer("Unavailable")
        except TelegramError:
            pass
    raise ApplicationHandlerStop

async def private_command(update, ctx):
    # Re-enter the normal private handlers, including admin and conversation guards.
    # No reply references or group message IDs cross the chat boundary.
    msg, uid = update.message, update.effective_user.id
    text = msg.text
    data = {"message_id": 0, "date": int(time.time()), "from": update.effective_user.to_dict(),
            "chat": {"id": uid, "type": "private", "first_name":"Owner"}, "text": text,
            "entities":[{"type":"bot_command","offset":0,"length":len(text.split()[0])}]}
    await ctx.application.process_update(Update.de_json(
        {"update_id":update.update_id, "message":data}, ctx.bot))
    raise ApplicationHandlerStop

async def guard(update, ctx):
    chat = update.effective_chat
    if not chat or chat.type not in ("group", "supergroup"):
        return
    try:
        await check(update, ctx, chat)
    except ApplicationHandlerStop:
        raise
    except Exception as exc:
        LOG.warning("Group check unavailable (%s)",type(exc).__name__)
        raise ApplicationHandlerStop from None

async def check(update, ctx, chat):
    import command_menu as cm
    uid = ctx.bot_data.get("support_owner")
    actor = update.effective_user
    trusted = bool(uid and actor and not actor.is_bot and actor.id == uid)
    member = update.my_chat_member
    if member:
        old, new = member.old_chat_member, member.new_chat_member
        if (new.user.id == ctx.bot.id and old.status in ("left","kicked")
                and new.status in ("member","administrator","restricted")):
            if not trusted or chat.username:
                await leave(ctx,chat.id)
            else:
                # On a transient API failure do not eject a legitimate owner.
                # Commands always require a fresh independent ownership check.
                admins = await ctx.bot.get_chat_administrators(chat.id)
                if not any(a.status=="creator" and a.user.id == uid for a in admins):
                    await leave(ctx,chat.id)
        raise ApplicationHandlerStop
    msg = update.effective_message
    if not msg or not msg.is_accessible:
        await reject(update)
    if any(u.id == ctx.bot.id for u in (msg.new_chat_members or ())):
        if not trusted:
            await leave(ctx, chat.id)
        raise ApplicationHandlerStop
    if not trusted or not cm.valid(update, ctx):
        await reject(update)
    head = ((msg.text or "").split() or [""])[0].lower()
    cmd, sep, target = head.partition("@")
    if update.message and cmd.startswith("/") and not (
            msg.entities and msg.entities[0].offset == 0 and msg.entities[0].type=="bot_command"
            and msg.entities[0].length == len(head)):
        await reject(update)
    if update.message and cmd.startswith("/") and sep and target != ctx.bot.username.lower():
        await reject(update)
    if update.message and cmd.partition("@")[0] in ("/reporthere", "/reportoff"):
        # Only a private group that the owner created.
        if not await support.owned_private(ctx, chat.id):
            await reject(update)
        on = cmd == "/reporthere"
        error_report.bind(ctx.bot_data, ctx.bot.id, chat.id if on else None)
        await msg.reply_text("FindBuddy · Public user errors will be posted here." if on
                             else "FindBuddy · Error reports are off.")
        raise ApplicationHandlerStop
    bound = support.inbox_id(ctx)
    if update.message and cmd == "/bindsupport" and len(msg.text.split()) == 1:
        # Binding performs its own private group verification before saving anything.
        return
    if chat.id == bound:
        if not await support.private_pair(ctx, chat.id):
            await reject(update)
    else:
        proof = await support.owned_private(ctx,chat.id)
        if not proof:
            await reject(update)
        if proof[1] > 2:
            # Only public navigation and public search results go to a shared room.
            # Never replay a ticket, user attachment, or chat reply into a DM.
            if update.callback_query:
                action = update.callback_query.data or ""
                if not action.startswith(("cat:", "more:", "pick:page:home", "pick:go:videos",
                                          "pick:go:help", "pick:go:find", "open:", "result:", "play:")):
                    await reject(update)
                return
            if not update.message or not cmd.startswith("/"):
                await reject(update)
            name = cmd[1:]
            if name in PRIVATE | PANEL | {"dl","disk","audio","music","reels","quality","lyrics","summary",
                                           "caption","support","commands","id"}:
                await private_command(update,ctx)
            if name not in ({"start","menu","help","about","videos","movie","series","tv",
                             "documentaries","episode","clips","privacy"} | set(cm.CAT)):
                await reject(update)
            return
        if cmd == "/support" and update.message:
            await private_command(update,ctx)
    ctx.owner_room = chat.id
    if update.message and cmd.startswith("/") and cmd[1:] in PRIVATE:
        await private_command(update,ctx)

def verified(update, ctx):
    chat = getattr(update, "effective_chat", None)
    return bool(chat and chat.id < 0 and getattr(ctx,"owner_room",None) == chat.id
                and update.effective_user and update.effective_user.id == ctx.bot_data.get("support_owner"))

def install(app):
    app.add_handler(TypeHandler(Update, guard), group=-100)

async def screen(msg, ctx):
    """Test Telegram's returned content flags. Cannot read OS screenshot policy."""
    try:
        info = await ctx.bot.get_chat(msg.chat_id)
        chat = ("ON" if info.has_protected_content else "OFF") if info.id == msg.chat_id else "unknown"
    except TelegramError:
        chat = "unknown"
    test = await msg.reply_text("FindBuddy · Checking Telegram protection…",protect_content=False)
    flag = "ON" if test.has_protected_content else "OFF"
    note = ("Telegram reports protection. Check the sharing setting for this chat."
            if "ON" in (chat,flag) else
            "Move older protected messages off screen. Close the chat, open it again and try this fresh message."
            if chat != "unknown" else "The chat setting could not be verified. Try again later.")
    import command_menu as cm
    await test.edit_text(
        "FindBuddy · Screen check\n"
        f"Build · {ctx.bot_data['release']}\n"
        f"Chat protection · {chat}\n"
        f"New message protection · {flag}\n\n"
        f"{note}\n\nTelegram reports forwarding restrictions. Only your device can confirm screen capture.\n\n"
        "You can copy these status lines without sharing your links, account ID or private messages.\n\n"
        "/health · Server status\n/errors · Download issue\n/dashboard · Owner controls",
        reply_markup=cm.nav("health","errors","dashboard"))
