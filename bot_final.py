"""Multi Bot. Run python bot_final.py after setting environment variables."""

import asyncio
import logging
import os
import random
import secrets
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, HTTPServer

import aiohttp
from telegram import (
    BotCommand,
    InlineQueryResultArticle,
    InputTextMessageContent,
    MenuButtonCommands,
    Update,
)
from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as Markup
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application, TypeHandler,
    CallbackQueryHandler,
    CommandHandler,
    InlineQueryHandler,
    MessageHandler,
    PreCheckoutQueryHandler,
    filters,
)

import command_menu as cm
import linkmenu
import error_report
import explore_feed
import monitor
import interface
import feedback
import alerts
import career
import panel
import extras
import channel
import display
import download
import disk_import
import disk_request
import hub
import job_ui
import job_profile as prefs
import job_updates
import link_payments
import random_chat
import reels
import reel_text
import song_text
import sources as src
import summary
import support
import visitors

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
SIZE = 5
MENU = "Send a title or choose a category."
HELP = """FindBuddy
/language · Hindi, English or Hinglish menus
/commands · Browse tools and open a menu
/start or /menu · Choose a section
/videos · Search your channels and online sources
/study · Topic notes, books, videos and papers
/match · Set chat language and interest before /chat\n/alerts · Control job matches, deadline reminders and announcements\n/jobfilters · Set minimum pay, experience and location\n/saved · Check saved jobs\n/dl · Download a supported video in private chat\n/jobs · Choose a job type or send /jobs Sales in Patna
/govt SSC CGL · Government listings
/private Sales in Patna · Company jobs
/chat · 10–17 text only where eligible · 18+ media by consent · /exit to leave

Search videos
Send a title or use /find followed by a title. In private chat, channel matches appear first. Use All, Channel or Online to filter results.

Try /movies, /shows, /episodes, /shorts, /trailers, /docs, /sports or /anime. Add a title after any category. Use /all for unrestricted video types.

/channel name searches connected channels only in private chat.
/online name searches the web sources only.
/random and /popular · Choose Browse or search by title.
/videos opens categories. /id shows your user ID.
/dl · Paste a public Instagram, YouTube or Facebook video link in private chat. Use /dl off or /dl on to change automatic downloads.
/support · Choose whether to share your first name, then describe the problem. Direct /support text hides your name. /paysupport · Star payments.

Series and episode guides use TMDB when enabled. Availability varies by source. Channel posts open in Telegram."""
ABOUT = "Multi Bot · Videos, Padhai, Jobs and age-separated Random Chat. /privacy for chat data. Video search · Internet Archive, optional YouTube and TMDB, plus connected channels. Streaming data via JustWatch. This product uses the TMDB API but is not endorsed or certified by TMDB."
ALIASES = {
    "series": "shows",
    "tv": "shows",
    "movie": "movies",
    "padhai": "study",
    "job": "jobs",
    "sarkari": "govt",
    "documentaries": "docs",
    "clips": "shorts",
    "episode": "episodes",
}
sessions = OrderedDict()


def button(label, action):
    return B(label, callback_data=action)


def rows_of_two(buttons):
    return [buttons[i : i + 2] for i in range(0, len(buttons), 2)]


def menu(page=0):
    if page == 0:
        return Markup(
            [
                [
                    button(src.TYPES["movies"][0], "cat:movies"),
                    button("TV & series", "cat:shows"),
                ],
                [
                    button("My channels", "cat:channel"),
                    button("Popular", "cat:popular"),
                ],
                [button("All categories ›", "more:1"), button("Main menu", "menu")],
            ]
        )
    choices = [button(label, "cat:" + key) for key, (label, _) in src.TYPES.items()] + [
        button("Random", "cat:random")
    ]
    start = (page - 1) * 8
    nav = [button("‹ Back", "more:" + str(page - 1))]
    if page * 8 < len(choices):
        nav.append(button("More ›", "more:" + str(page + 1)))
    return Markup(
        rows_of_two(choices[start : start + 8]) + [nav, [button("Main menu", "menu")]]
    )


def result_rows(state, scope):
    if state.get("flat"):
        return [(i, display.compact(d), None, "") for i, d in enumerate(state["items"])]
    return display.grouped(state["items"], state.get("term", ""), scope)


def save(ctx, update, **values):
    now = time.monotonic()
    while sessions and (
        len(sessions) >= 400 or next(iter(sessions.values()))["expires"] < now
    ):
        sessions.popitem(last=False)
    token = secrets.token_hex(6)
    sessions[token] = dict(
        values,
        expires=now + 1800,
        user=update.effective_user.id,
        chat=update.effective_chat.id,
    )
    return token


def label(d):
    text = d["title"]
    if d.get("source") == "Channel":
        text += " · " + d["info"]
    if d.get("seconds"):
        text += " · " + src.movie_time(d["seconds"])
    if d.get("year"):
        text += f" ({d['year']})"
    return text


def page_view(token, scope, page):
    state = sessions[token]
    selected = result_rows(state, scope)
    pages = max(1, (len(selected) + SIZE - 1) // SIZE)
    page = max(0, min(pages - 1, page))
    batch = selected[page * SIZE : (page + 1) * SIZE]
    text = state["heading"]
    if selected:
        text += f"\n{len(selected)} result" + ("s" if len(selected) != 1 else "")
    buttons = []
    for idx, name, children, _ in batch:
        action = "folder" if children else "open"
        d = state["items"][idx]
        if not children and d.get("seconds"):
            name = src.movie_time(d["seconds"]) + " · " + name
        name = name if len(name) <= 40 else name[:38].rstrip() + "…"
        buttons.append(
            [
                button(
                    name + ("  ›" if children else ""),
                    f"{action}:{token}:{idx}:{scope}:{page}",
                )
            ]
        )
    if not batch and state.get("movies"):
        text += "\nNo movies with a confirmed runtime of at least 90 minutes. Try another title."
    elif not batch:
        text += "\nNo matches. Try a shorter title or another category."
    if state.get("failed") and scope != "channel":
        text += "\nUnavailable: " + ", ".join(state["failed"])
    if pages > 1:
        nav = []
        if page:
            nav.append(button("‹ Prev", f"p:{token}:{scope}:{page - 1}"))
        nav.append(button(f"{page + 1} / {pages}", "noop"))
        if page + 1 < pages:
            nav.append(button("Next ›", f"p:{token}:{scope}:{page + 1}"))
        buttons.append(nav)
    if state.get("switch"):
        buttons.append(
            [
                button(("• " if scope == s else "") + name, f"p:{token}:{s}:0")
                for s, name in [
                    ("both", "All"),
                    ("channel", "Channel"),
                    ("online", "Online"),
                ]
            ]
        )
    if state.get("movies"):
        buttons.append([button("All video lengths", "hub:videos")])
    if state.get("back"):
        buttons.append([button("‹ Back", state["back"])])
    if state.get("random"):
        buttons.append([button("Another", "cat:random")])
    buttons.append([button("Main menu", "menu")])
    return text, Markup(buttons)


async def edit(msg, text, markup=None):
    try:
        extra = {"entities": text.bold()} if isinstance(text, job_ui.NoticeText) else {}
        await msg.edit_text(
            text, reply_markup=markup, disable_web_page_preview=True, **extra
        )
    except BadRequest as e:
        if "message is not modified" not in str(e).lower():
            raise


async def run_search(update, ctx, mode, term="", msg=None):
    term = " ".join(term.split())[:150]
    if msg is None:
        msg = await update.message.reply_text("Searching…")
    else:
        await edit(msg, "Searching…")
    is_private = update.effective_chat.type == "private"
    if mode == "channel" and (not is_private or not channel.CHANNELS):
        await edit(
            msg,
            (
                "Open a private chat with the bot for channel results."
                if not is_private
                else "No channels connected. The owner can set CHANNEL_IDS."
            ),
            menu(),
        )
        return
    key = mode if mode in src.TYPES else "all"
    use_channel = (
        is_private and bool(channel.CHANNELS) and mode not in ("online", "popular")
    )
    use_online = mode != "channel"
    heading = {
        "random": "Random pick",
        "popular": "Popular on Archive",
        "channel": "Channel videos",
        "online": "Online videos",
    }.get(mode, src.TYPES[key][0])
    if term:
        heading = term if mode in ("all", "find") else heading + " · " + term

    async def local():
        if not use_channel:
            return []
        return await channel.search(
            ctx.bot_data["db"], ctx.bot, update.effective_user.id, key, term
        )

    async def web():
        if not use_online:
            return [], []
        return await src.online(ctx.bot_data["session"], key, term, mode == "popular")

    local_items, (web_items, failures) = await asyncio.gather(local(), web())
    items = local_items + web_items
    if key == "movies":
        hub.state_for(update, ctx)["category"] = "movies"
        items = [d for d in items if src.movie_ok(d)]
    if mode == "random" and items:
        items = [random.choice(items)]
    token = save(
        ctx,
        update,
        items=items,
        term=term,
        heading=heading,
        failed=failures,
        switch=use_channel and use_online and mode != "random",
        random=mode == "random",
        movies=key == "movies",
    )
    await edit(msg, *page_view(token, "both", 0))


async def command(update, ctx):
    if not update.message:
        return
    name = update.message.text.split()[0].split("@")[0][1:].lower()
    name = ALIASES.get(name, name)
    if update.effective_chat.type != "private" and name in ("menu","start","stop"):
        return await cm.directory(update,ctx)
    state = hub.state_for(update, ctx)
    term = " ".join(update.message.text.split()[1:])
    if not term and name in cm.CAT:
        return await cm.category(update, ctx, name)
    if not term and update.effective_chat.type != "private" and name in (
        "jobs","govt","private","chat","exit","block","report",
        "support","media","terms","paysupport","study","id",
    ):
        return await cm.send(update, ctx, "Open this section in your private chat.", cm.private_link(ctx.bot))
    if name == "jobprofile":
        await prefs.begin(update, ctx, edit)
        return
    if name == "support":
        await update.message.reply_text("Open /support in a private chat with the bot.")
        return
    if name in ("exit", "media", "block", "report"):
        await update.message.reply_text("Use /chat in a private chat.")
        return
    if name in (
        "start",
        "menu",
        "stop",
        "study",
        "jobs",
        "govt",
        "private",
        "chat",
        "videos",
    ):
        if name == "chat" and update.effective_chat.type != "private":
            await update.message.reply_text("Use /chat in private chat only.")
            return
        if name == "videos":
            state.clear()
            state["mode"] = "videos"
            if term:
                await run_search(update, ctx, "all", term)
            else:
                await update.message.reply_text(MENU, reply_markup=menu())
            return
        page = "home" if name in ("start", "menu", "stop") else name
        if (
            not term
            and page in ("jobs", "govt", "private")
            and prefs.eligible(update, ctx)
        ):
            await prefs.begin(update, ctx, edit, pending=(page, None))
            return
        text, kb = hub.screen(state, page)
        if term and name in ("study", "jobs", "govt", "private"):
            await hub_search(update, ctx, name, term)
            return
        await update.message.reply_text(text, reply_markup=kb)
    elif name == "help":
        state.clear()
        await update.message.reply_text(HELP, reply_markup=hub.home()[1])
    elif name == "privacy":
        await update.message.reply_text(
            "Choose job matches, saved deadlines and updates separately in /alerts (off by default). Subscribers, saved jobs, job filters and match preferences use your ID. Remove via /saved, /jobfilters reset or Any in /match. A coded activity marker lasts 7 days. Aggregate feature counts last about a month. Up to three local database backups may contain these records. Birth year is checked in memory only. Downloaded messages are scheduled for deletion after 10 minutes. Instagram captions are kept in memory for up to 10 minutes.\n"
            "Random Chat · 10+ where eligible. Ages are self-reported and unverified.\n"
            "Ages 10–17 · You match only with people who also enter 10–17. Your match sees a generated nickname and the optional gender and city you confirm. You can hide either. Your exact age is hidden. City names are checked offline using GeoNames data. Filtered text only. No media, links or Stars purchases for links. Never share contact details. Use /block or /report if unsafe.\n"
            "18+ · Your match sees your nickname, age, gender choice and location. Media needs both users’ consent after 60 seconds.\n"
            "The bot processes Telegram IDs and messages. No end-to-end secrecy. Chat profiles and matches are temporary. IDs, age group (under 10, each age from 10 to 17, or adult), timestamp and conflicting age flags can persist to prevent switching. Reports, blocks and bans retain account IDs. Telegram may retain messages. "
            "Link payment records include your Telegram ID, transaction ID and status. This code does not archive chat bodies or media. Media can identify you. Use /exit to leave. Search terms in other sections can go to external services.\n\n"
            "Jobs · With your permission we store work status, field and education choices with your Telegram ID to reorder vacancies. These choices stay on the bot server until you update or delete them. An optional date of birth and location are stored only for job matching. Skip only records your opt-out. Use /jobprofile to manage preferences.\n\n"
            "The first private interaction recorded after visitor alerts are enabled sends an anonymous notification to the operator. A coded identifier is kept to avoid repeat alerts. Alerts omit names, Telegram IDs and message content.\n\n"
            "For help or a manual data deletion request, use /support in private. The operator receives your message, Telegram ID, topic and time in a private group with the bot. You can choose to include your Telegram first name. For known under-18 accounts it stays hidden. Ticket status, routing IDs and timestamps expire after 7 days per message and are removed at startup or the next support exchange. Telegram may retain messages. Use /paysupport for Stars.",
            reply_markup=cm.nav("support", "alerts", "jobprofile", "terms"),
        )
    elif name == "about":
        await update.message.reply_text(ABOUT, reply_markup=cm.nav("help", "privacy"))
    elif name == "id":
        await update.message.reply_text(f"Your ID: {update.effective_user.id}", reply_markup=cm.nav("privacy", "support"))
    elif name == "remove":
        await channel.remove(update, ctx)
    else:
        state.clear()
        state["mode"] = "videos"
        await run_search(update, ctx, name, term)


async def hub_search(update, ctx, mode, term):
    if mode in job_ui.NAMES or mode == "jobs":
        await job_ui.run(update, ctx, mode, term, edit)
        return
    m = await update.message.reply_text("Searching…")
    await edit(m, *await hub.search(ctx, mode, term))


async def on_text(update, ctx):
    if not update.message or not update.message.text.strip():
        return
    state = hub.state_for(update, ctx)
    mode = state.get("mode", "home")
    # Telegram can mark a pasted command as PRE/CODE instead of BOT_COMMAND.
    head = update.message.text.split()[0].lower()
    cmd, _, target = head.partition("@")
    if (cmd.startswith("/") and target in ("",ctx.bot.username.lower()) and
        ALIASES.get(cmd[1:],cmd[1:]) in (*cm.CAT, "jobs","govt","private","videos","jobprofile")):
        await command(update, ctx)
        return
    # Never consume text being entered for a profile or support case.
    if mode not in ('jobprefs', 'support') and await download.pasted_private(update, ctx):
        return
    if mode == "jobprefs":
        if state.get("until", 0) < time.monotonic():
            state.clear()
            await update.message.reply_text("Setup expired. Open /jobs again.")
        elif not await prefs.text_input(update, ctx, state):
            await update.message.reply_text(
                "Upar diye buttons se chunein, ya /menu se bahar aayein."
            )
        return
    if mode == "videos":
        await run_search(update, ctx, state.get("category", "all"), update.message.text)
        return
    if mode == "home":
        text, kb = hub.screen(state, mode)
    else:
        await hub_search(update, ctx, mode, update.message.text)
        return
    await update.message.reply_text(text, reply_markup=kb)


async def on_media(update, ctx):
    state = hub.state_for(update, ctx)
    state.clear()
    text, kb = hub.home()
    await update.message.reply_text(text, reply_markup=kb)


async def open_channel(update, ctx, d):
    q = update.callback_query
    cid = d["channel"]
    pid = d["post"]
    if update.effective_chat.type != "private":
        return
    chat = await channel.access(ctx.bot, cid, update.effective_user.id)
    current = (
        ctx.bot_data["db"]
        .execute("SELECT title FROM videos WHERE channel=? AND post=?", (cid, pid))
        .fetchone()
    )
    if not chat or not current or current[0] != d["title"]:
        await q.message.reply_text(
            "Unavailable. Check membership or repeat the search."
        )
        return
    if chat.username and not chat.has_protected_content:
        try:
            await ctx.bot.copy_message(
                chat_id=update.effective_chat.id, from_chat_id=cid, message_id=pid
            )
            return
        except TelegramError:
            pass
    path = chat.username or "c/" + str(cid)[4:]
    await q.message.reply_text(
        "Open the original channel post.",
        reply_markup=Markup(
            [[B("View in Telegram", url=f"https://t.me/{path}/{pid}")]]
        ),
    )


async def series_page(update, ctx, d, back, season=None):
    session = ctx.bot_data["session"]
    title = d["title"]
    path = d["ref"]
    if season is None:
        response = await src.tmdb(session, path)
        items = [
            src.item(
                "Season",
                path,
                x.get("name") or f"Season {x['season_number']}",
                season=x["season_number"],
                series=title,
                kind=f"{x.get('episode_count', 0)} episodes",
            )
            for x in response.get("seasons", [])
            if x.get("season_number") is not None
        ]
        heading = title + " · Seasons"
    else:
        name = d.get("series", title)
        path += f"/season/{season}"
        response = await src.tmdb(session, path)
        items = []
        for x in response.get("episodes", []):
            number = x.get("episode_number")
            if number is None:
                continue
            code = f"S{season:02}E{number:02}"
            ref = f"{path}/episode/{number}"
            items.append(
                src.item(
                    "Episode",
                    ref,
                    code + " · " + str(x.get("name") or name),
                    info=x.get("overview") or "",
                    year=x.get("air_date") or "",
                    url="https://www.themoviedb.org/" + ref,
                    search=name + " " + code,
                )
            )
        heading = f"{name} · Season {season}"
        if d.get("target"):
            n = d["target"][1]
            items = [x for x in items if x["ref"].endswith(f"/episode/{n}")]
            heading += f" · Episode {n}"
    token = save(ctx, update, items=items, heading=heading, back=back)
    await edit(update.callback_query.message, *page_view(token, "both", 0))


async def detail(update, ctx, d, token, index, scope, page):
    msg = update.callback_query.message
    session = ctx.bot_data["session"]
    back = f"p:{token}:{scope}:{page}"
    if d["source"] == "Channel":
        await open_channel(update, ctx, d)
        return
    if d["source"] == "Season":
        await series_page(update, ctx, d, back, d["season"])
        return
    text = display.tidy(label(d)) + "\n" + d["source"]
    if d.get("rating"):
        text += f" · ★ {d['rating']:.1f}/10"
    if d.get("info"):
        text += "\n\n" + src.truncate(d["info"], 470)
    action = {
        "Archive": "Stream on Archive",
        "YouTube": "Watch on YouTube",
        "TMDB": "Open TMDB",
        "Episode": "Episode details",
    }
    rows = [[B(action[d["source"]], url=d["url"])]]
    if d.get("poster"):
        rows.append([button("Poster", f"poster:{token}:{index}")])
    if d["source"] == "Archive":
        try:
            for name, url in await src.archive_links(
                session, d["ref"], movies=bool(d.get("seconds"))
            ):
                rows.append([B("Download " + name, url=url)])
        except (aiohttp.ClientError, ValueError, TimeoutError):
            text += "\nFile details unavailable."
    if d["source"] == "TMDB":
        if d["ref"].startswith("tv/"):
            rows.append(
                [
                    button(
                        "Seasons & episodes", f"seasons:{token}:{index}:{scope}:{page}"
                    )
                ]
            )
            if d.get("target"):
                s, e = d["target"]
                rows.append(
                    [
                        button(
                            f"S{s:02}E{e:02} details",
                            f"target:{token}:{index}:{scope}:{page}",
                        )
                    ]
                )
        try:
            info, url = await src.providers(session, d["ref"])
            text += "\n\n" + info[:780]
            if url and url.startswith("https://"):
                rows.append([B("Where to watch · IN", url=url)])
        except (aiohttp.ClientError, ValueError, TimeoutError):
            text += "\nStreaming information unavailable."
    if d.get("search"):
        rows.append([button("Search for this episode", f"lookup:{token}:{index}")])
    rows.append([button("‹ Results", back), button("Main menu", "menu")])
    await edit(msg, text, Markup(rows))


async def on_callback(update, ctx):
    q = update.callback_query
    if not q.message or not isinstance(q.data, str):
        return
    parts = q.data.split(":")
    action = parts[0]
    flow = hub.state_for(update, ctx)
    if action == "pref":
        resume = await prefs.handle(update, ctx, parts, edit)
        if resume:
            dest, query = resume
            if query is None:
                await edit(q.message, *hub.screen(flow, dest))
            else:
                await job_ui.run(update, ctx, dest, query, edit, msg=q.message)
        return
    if action in ("job", "browse"):
        await job_ui.callback(update, ctx, parts, edit)
        return
    if action in ("hub", "menu", "help"):
        page = (
            parts[1]
            if action == "hub" and len(parts) == 2
            else "help" if action == "help" else "home"
        )
        if update.effective_chat.type != "private" and page not in (
            "home",
            "videos",
            "help",
        ):
            await q.answer("Open a private chat to use this section.", show_alert=True)
            return
        await q.answer()
        if page == "jobprofile":
            # Older inline menus may still have this button.
            page = "jobs"
        if page in ("jobs", "govt", "private", "central", "bihar") and prefs.eligible(update, ctx):
            await prefs.begin(
                update,
                ctx,
                edit,
                msg=q.message,
                pending=(page, None),
            )
            return
        if page == "videos":
            flow.clear()
            flow["mode"] = "videos"
            await edit(q.message, MENU, menu())
        elif page == "help":
            flow.clear()
            await edit(q.message, HELP, hub.home()[1])
        else:
            await edit(q.message, *hub.screen(flow, page))
        return
    if action in ("cat", "more"):
        flow.clear()
        flow["mode"] = "videos"
    if action == "more" and len(parts) == 2 and parts[1].isdigit():
        await q.answer()
        n = int(parts[1])
        await edit(q.message, "Browse categories" if n else MENU, menu(n))
        return
    if action in ("noop", "cat"):
        await q.answer()
        if (
            action == "cat"
            and len(parts) == 2
            and parts[1] in (*src.TYPES, "random", "popular", "channel", "online")
        ):
            await run_search(update, ctx, parts[1], msg=q.message)
        return
    state = sessions.get(parts[1]) if len(parts) > 1 else None
    if not state or state["expires"] < time.monotonic():
        await q.answer("Search expired. Send the title again.", show_alert=True)
        return
    if (
        state["user"] != update.effective_user.id
        or state["chat"] != update.effective_chat.id
    ):
        await q.answer("Start your own search with /find.", show_alert=True)
        return
    await q.answer()
    token = parts[1]
    if action == "p" and len(parts) == 4 and parts[3].isdigit():
        await edit(q.message, *page_view(token, parts[2], int(parts[3])))
        return
    if len(parts) < 3 or not parts[2].isdigit() or int(parts[2]) >= len(state["items"]):
        return
    index = int(parts[2])
    d = state["items"][index]
    if action == "poster" and d.get("poster"):
        try:
            await q.message.reply_photo(d["poster"], caption=label(d))
        except TelegramError:
            await q.message.reply_text("Poster unavailable.")
    elif action == "lookup" and d.get("search"):
        await run_search(update, ctx, "episodes", d["search"], q.message)
    elif len(parts) == 5 and parts[4].isdigit():
        scope, page = parts[3], int(parts[4])
        if action == "folder":
            row = next((r for r in result_rows(state, scope) if r[0] == index), None)
            if not row or not row[2]:
                return
            sub = save(
                ctx,
                update,
                items=row[2],
                heading=row[3],
                flat=True,
                back=f"p:{token}:{scope}:{page}",
            )
            await edit(q.message, *page_view(sub, "both", 0))
        elif action == "open":
            await detail(update, ctx, d, token, index, scope, page)
        elif (
            action in ("seasons", "target")
            and d["source"] == "TMDB"
            and d["ref"].startswith("tv/")
        ):
            season = d["target"][0] if action == "target" and d.get("target") else None
            back = f"open:{token}:{index}:{scope}:{page}"
            try:
                await series_page(update, ctx, d, back, season)
            except (aiohttp.ClientError, ValueError, TimeoutError):
                await q.message.reply_text(
                    "Episode guide unavailable. Try another season."
                )


async def on_inline(update, ctx):
    iq = update.inline_query
    query = iq.query.strip()[:120]
    results = []
    if len(query) >= 2:
        try:
            docs = await asyncio.wait_for(
                src.archive(ctx.bot_data["session"], "all", query), timeout=5
            )
            for i, d in enumerate(docs[:10]):
                results.append(
                    InlineQueryResultArticle(
                        id=str(i),
                        title=label(d),
                        description=d["info"][:110] or "Internet Archive",
                        input_message_content=InputTextMessageContent(
                            label(d) + "\n" + d["url"]
                        ),
                        reply_markup=Markup([[B("Watch on Archive", url=d["url"])]]),
                    )
                )
        except (aiohttp.ClientError, ValueError, TimeoutError):
            pass
    await iq.answer(results, cache_time=30, is_personal=True)


COMMANDS = {
    "start": "Open the main menu",
    "menu": "Choose a section",
    "videos": "Videos, movies and series",
    "study": "Study resources",
    "jobs": "Choose Government or Private",
    "jobprofile": "Update or delete job preferences",
    "govt": "Government notices",
    "private": "Private jobs by role and city",
    "chat": "Random chat · 10–17 text only, 18+ adult mode",
    "exit": "Leave chat or queue",
    "media": "Manage chat media permission",
    "terms": "Link sharing terms",
    "paysupport": "Link payments and refund requests",
    "block": "Block a chat partner",
    "report": "Report and block a partner",
    "stop": "Exit and return home",
    "find": "Search by title",
    "channel": "Connected channels only",
    "online": "Online sources only",
    **{k: v[0] for k, v in src.TYPES.items()},
    "popular": "Popular on Archive",
    "random": "Pick a random video",
    "help": "Search tips",
    "id": "Show your user ID",
    "privacy": "How chat data is handled",
    "support": "Private help and data requests",
    "about": "About this bot",
}


async def start(app):
    app.bot_data["db"] = channel.database()
    support.configure(app)
    visitors.setup(app)
    panel.setup(app.bot_data)
    app.bot_data["bot_id"]=app.bot.id
    monitor.setup(app.bot_data)
    extras.setup(app.bot_data["db"])
    if isinstance(app.bot,interface.MenuBot):
        app.bot.attach_ui(app.bot_data["db"])
    if app.bot_data.get("support_owner"):
        app.bot_data["visitor_task"] = asyncio.create_task(visitors.worker(app))
    job_updates.setup(app.bot_data["db"])
    prefs.setup(app.bot_data["db"])
    app.bot_data["feed_cache"] = {"watch":app.bot_data}
    room = app.bot_data["room"] = random_chat.Room(app.bot, app.bot_data["db"])
    room.task = asyncio.create_task(room.housekeeping())
    alerts.setup(app.bot_data["db"])
    if app.bot_data.get("enable_refresh"):
        app.bot_data["alert_task"] = asyncio.create_task(alerts.worker(app))
    app.bot_data["session"] = aiohttp.ClientSession()
    if app.bot_data.get("enable_refresh"):
        app.bot_data["monitor_task"]=asyncio.create_task(monitor.periodic(app.bot_data))
        app.bot_data["dl_task"] = asyncio.create_task(download.worker(app))
    if app.bot_data.get("enable_refresh"):
        app.bot_data["refresh_job"] = asyncio.create_task(
            job_updates.loop(app.bot_data)
        )
    try:
        await app.bot.set_my_commands(
            [BotCommand("commands", "Browse command menus")] + [BotCommand(k, v) for k, v in COMMANDS.items()]
            + [BotCommand(k,label) for k,label in (("alerts","Choose notifications"),("saved","Saved jobs"),("jobfilters","Job filters"),("match","Chat interests and language"),("dl","Download a supported video in private"))]
        )
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except TelegramError:
        logging.getLogger(__name__).warning("Could not update the Telegram menu.")
    if os.getenv("PORT"):

        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if app.running else 503)
                self.end_headers()
                self.wfile.write(b"Running" if app.running else b"Starting")

            def log_message(self, *args):
                pass

        server = HTTPServer(("0.0.0.0", int(os.environ["PORT"])), Health)
        app.bot_data["server"] = server
        threading.Thread(target=server.serve_forever, daemon=True).start()
    # Reserve the existing health endpoint and start the original workers first.
    await explore_feed.start(app)


async def stop(app):
    await explore_feed.stop(app)
    for task in (app.bot_data.get('monitor_task'),app.bot_data.get('live_probe')):
        if task:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    if dl_task := app.bot_data.get("dl_task"):
        dl_task.cancel()
        await asyncio.gather(dl_task, return_exceptions=True)
    if visitor_task := app.bot_data.get("visitor_task"):
        visitor_task.cancel()
        await asyncio.gather(visitor_task, return_exceptions=True)
    if alert_task := app.bot_data.get("alert_task"):
        alert_task.cancel()
        await asyncio.gather(alert_task, return_exceptions=True)
    if refresh := app.bot_data.get("refresh_job"):
        refresh.cancel()
        await asyncio.gather(refresh, return_exceptions=True)
    if room := app.bot_data.get("room"):
        tasks = [room.task] + [
            p.timer_task for p in room.users.values() if p.timer_task
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if server := app.bot_data.get("server"):
        server.shutdown()
        server.server_close()
    if session := app.bot_data.get("session"):
        await session.close()
    if db := app.bot_data.get("db"):
        db.close()


async def on_error(update, ctx):
    panel.error(ctx.bot_data,ctx.bot.id,type(ctx.error).__name__)
    logging.getLogger(__name__).error("Update failed (%s)", type(ctx.error).__name__)
    user = update.effective_user if isinstance(update, Update) else None
    if user and user.id != ctx.bot_data.get("support_owner"):
        await error_report.send(ctx, "Bot", f"Crash ({type(ctx.error).__name__})")
    if (
        isinstance(update, Update)
        and update.effective_message
        and update.effective_chat.type != "channel"
    ):
        try:
            await update.effective_message.reply_text(
                "Could not complete that action. Try /start."
            )
        except TelegramError:
            pass


async def receive_post(update, ctx):
    if not await job_updates.ingest(update, ctx):
        await channel.on_post(update, ctx)
        explore_feed.ingest(update, ctx)


async def receive_forward(update, ctx):
    if not await job_updates.ingest(update, ctx):
        await channel.on_forward(update, ctx)


def build(token, request=None):
    options={}
    if request:
        options.update(request=request,get_updates_request=request)
    elif server := os.getenv("BOT_API_URL", "").rstrip("/"):
        options.update(base_url=server+"/bot",base_file_url=server+"/file/bot",local_mode=True)
    bot=interface.MenuBot(token,**options)
    app = (Application.builder().application_class(feedback.ResponsiveApplication)
           .bot(bot).post_init(start).post_shutdown(stop).build())
    import owner_access
    owner_access.install(app)
    app.add_handler(TypeHandler(Update, feedback.arm), group=-99)
    app.bot_data["enable_refresh"] = request is None
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE,
        disk_request.guard_bot),group=-7)
    app.add_handler(CallbackQueryHandler(disk_request.confirm,pattern=r"^dw:once$"),group=-7)
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE
            & filters.ChatType.PRIVATE
            & ~filters.StatusUpdate.ALL,
            visitors.observe,
        ),
        group=-3,
    )
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE & filters.REPLY
            & (filters.VIDEO | filters.Document.ALL | filters.PHOTO | filters.ANIMATION),
            disk_import.attachment,
        ),
        group=-6,
    )
    app.add_handler(CallbackQueryHandler(song_text.select, pattern=r"^song:[0-9a-f]{12}:[0-4]$"))
    dm=filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE
    app.add_handler(CommandHandler("language", interface.language, filters=dm))
    app.add_handler(CommandHandler(list(panel.NAMES), panel.command, filters=filters.UpdateType.MESSAGE))
    app.add_handler(CallbackQueryHandler(panel.confirm, pattern=r"^cast:(?:send|cancel):[a-f0-9]{12}$"))
    # The owner group guard runs before all media and support handlers.
    quality_chats = filters.ChatType.PRIVATE | filters.ChatType.GROUPS
    app.add_handler(CommandHandler("quality", extras.quality,
        filters=filters.UpdateType.MESSAGE & quality_chats), group=-8)
    app.add_handler(CallbackQueryHandler(extras.quality, pattern=r"^pref:quality:"), group=-8)
    app.add_handler(CommandHandler(["match","history"],extras.settings,filters=dm))
    app.add_handler(CallbackQueryHandler(extras.settings, pattern=r"^pref:(?:match|language|interest|history):[a-zA-Z0-9]+$"))
    app.add_handler(CommandHandler("explore", explore_feed.command, filters=dm))
    app.add_handler(CallbackQueryHandler(explore_feed.tap, pattern=r"^xp:"))
    cm.register(app)
    app.add_handler(CommandHandler(["saved","alerts","jobfilters"],career.handle,filters=dm))
    app.add_handler(CallbackQueryHandler(career.handle,pattern=r"^(?:career:(?:saved|alerts|filters|reset|off|(?:view|remove|level|pay|due|jobs|news):[a-zA-Z0-9]+)|alert:off)$"))
    # Handle topic requests before support, private ones after the chat guard.
    query = filters.UpdateType.MESSAGE & filters.TEXT & filters.Regex(reel_text.QUERY)
    app.add_handler(MessageHandler(query & filters.ChatType.GROUPS, reel_text.request), group=-8)
    app.add_handler(MessageHandler(query & filters.ChatType.PRIVATE, reel_text.request))
    # Runs before the support handlers so a pasted link reaches the downloader.
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE
            & filters.ChatType.GROUPS
            & filters.TEXT
            & ~filters.COMMAND,
            download.pasted,
        ),
        group=-5,
    )
    app.add_handler(CallbackQueryHandler(visitors.observe), group=-3)
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE, alerts.touch
        ),
        group=-4,
    )
    app.add_handler(CallbackQueryHandler(alerts.touch), group=-4)
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE, support.handle
        ),
        group=-2,
    )
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE & filters.ChatType.GROUPS, support.group
        ),
        group=-2,
    )
    app.add_handler(CallbackQueryHandler(support.callback, pattern=r"^sup:"), group=-2)
    app.add_handler(PreCheckoutQueryHandler(link_payments.precheckout), group=-1)
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE, random_chat.guard
        ),
        group=-1,
    )
    app.add_handler(CallbackQueryHandler(random_chat.guard), group=-1)
    app.add_handler(MessageHandler(filters.UpdateType.CHANNEL_POSTS, receive_post))
    app.add_handler(
        CommandHandler(
            "testvisit",
            visitors.preview,
            filters=filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE,
        )
    )
    app.add_handler(
        CommandHandler(
            [*COMMANDS, *ALIASES, "remove"], command, filters=filters.UpdateType.MESSAGE
        )
    )
    app.add_handler(CallbackQueryHandler(reels.callback, pattern=r"^reel:"))
    app.add_handler(
        CommandHandler("summary", summary.start, filters=filters.UpdateType.MESSAGE)
    )
    app.add_handler(CommandHandler("ask", linkmenu.command, filters=dm))
    app.add_handler(CallbackQueryHandler(linkmenu.tap, pattern=r"^lm:"))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(InlineQueryHandler(on_inline))
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE & filters.FORWARDED,
            receive_forward,
        )
    )
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE
            & filters.ChatType.PRIVATE
            & filters.TEXT
            & ~filters.COMMAND,
            on_text,
        )
    )
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGE
            & filters.ChatType.PRIVATE
            & (
                filters.PHOTO | filters.VIDEO | filters.Document.ALL | filters.ANIMATION
            ),
            on_media,
        )
    )
    app.add_error_handler(on_error)
    return app


if __name__ == "__main__":
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN before starting.")
    build(token).run_polling(
        allowed_updates=[
            "message",
            "my_chat_member",
            "channel_post",
            "edited_channel_post",
            "callback_query",
            "pre_checkout_query",
            "inline_query",
        ],
        drop_pending_updates=False,
    )
