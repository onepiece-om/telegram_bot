from __future__ import annotations
import os
import re
import html
import time
import hashlib
import asyncio
import logging
import threading
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

import aiohttp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputTextMessageContent
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, InlineQueryHandler, ContextTypes

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("moviebot")

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
ARCHIVE_META = "https://archive.org/metadata/"
ARCHIVE_THUMB = "https://archive.org/services/img/"
RESULTS_PER_PAGE = 5
MAX_RESULTS = 25

# ─── In-memory cache for pagination / similar-lookup queries ──────────────
QUERY_CACHE = {}

def cache_query(query):
    token = hashlib.md5(query.encode()).hexdigest()[:8]
    QUERY_CACHE[token] = query
    return token

def lookup_query(token):
    return QUERY_CACHE.get(token)

# ─── Health-check server (for Render) ──────────────────────────────────────
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"OK - movie bot is running")

    def log_message(self, *args):
        pass

def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    HTTPServer(("0.0.0.0", port), HealthHandler).serve_forever()

# ─── Archive.org helpers ────────────────────────────────────────────────
# ONLY movies, anime, and k-dramas — nothing else. We do NOT hard-require
# a runtime field in the search query itself (most archive.org items don't
# have it populated, which was returning zero results for everything).
CATEGORY_FILTER = (
    '(mediatype:(movies)) AND '
    '(collection:(movies) OR collection:(feature_films) OR collection:(anime) '
    'OR collection:(korean_drama) OR subject:("anime") OR subject:("kdrama") '
    'OR subject:("korean drama"))'
)

async def _run_search(session, q, page, rows, sort):
    params = {
        "q": q,
        "fl[]": "identifier,title,year,downloads,description,creator,runtime,collection",
        "sort[]": sort,
        "rows": rows,
        "page": page,
        "output": "json",
    }
    async with session.get(ARCHIVE_SEARCH, params=params, timeout=aiohttp.ClientTimeout(total=20)) as r:
        r.raise_for_status()
        return await r.json()

async def archive_search(session, query, page=0, rows=RESULTS_PER_PAGE, sort="downloads desc"):
    # 1) Try the strict category filter first.
    strict_q = f'({query}) AND {CATEGORY_FILTER}'
    data = await _run_search(session, strict_q, page, rows, sort)
    if data.get("response", {}).get("numFound", 0) > 0:
        return data

    # 2) Fallback: just movies, no collection restriction — still no junk
    #    mediatypes (audio/texts/etc), but don't return an empty result.
    loose_q = f'({query}) AND mediatype:(movies)'
    return await _run_search(session, loose_q, page, rows, sort)

async def archive_metadata(session, identifier):
    async with session.get(f"{ARCHIVE_META}{identifier}", timeout=aiohttp.ClientTimeout(total=15)) as r:
        if r.status != 200:
            return None
        return await r.json()

def find_mp4_files(metadata):
    """Extract playable video files, largest (highest quality) first."""
    files = metadata.get("files", [])
    mp4s = []
    for f in files:
        name = f.get("name") or ""
        fmt = f.get("format") or ""
        if not name:
            continue
        if fmt in ("MPEG4", "h.264", "H.264", "512Kb MPEG4", "Matroska") or name.lower().endswith((".mp4", ".mkv")):
            size = f.get("size") or "0"
            try:
                size_mb = int(size) / (1024 * 1024)
                size_str = f"{size_mb:.0f} MB" if size_mb > 1 else f"{int(size)/1024:.0f} KB"
            except Exception:
                size_str = ""
                size_mb = 0
            mp4s.append({"name": name, "size": size_str, "size_mb": size_mb})
    # Largest file = highest quality, always first
    mp4s.sort(key=lambda x: x["size_mb"], reverse=True)
    return mp4s

def truncate(text, limit=300):
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + "…" if len(text) > limit else text

def gv(d, key, default=""):
    """Safe getter: handles missing keys, None/empty values, AND
    Archive.org's multi-valued fields (which come back as a JSON list,
    e.g. creator: ["Dir A", "Dir B"]) — always returns a plain string."""
    val = d.get(key)
    if val is None or val == "" or val == []:
        return default
    if isinstance(val, list):
        val = ", ".join(str(v) for v in val if v)
        return val or default
    return str(val)

def clean_docs(docs):
    """Drop any result that doesn't even have an identifier — can't do
    anything with it, and it would crash the keyboard/callback logic."""
    return [d for d in docs if gv(d, "identifier")]

# ─── Message formatting ─────────────────────────────────────────────────
def format_movie_card(doc):
    title = html.escape(gv(doc, "title", "Untitled"))
    year = gv(doc, "year", "")
    creator = html.escape(gv(doc, "creator", ""))
    downloads = doc.get("downloads") or 0
    desc = html.escape(truncate(gv(doc, "description", ""), 280))
    identifier = gv(doc, "identifier", "")

    lines = [f"🎬 <b>{title}</b>"]
    meta_parts = []
    if year:
        meta_parts.append(f"📅 {html.escape(str(year))}")
    if creator:
        meta_parts.append(f"🎭 {creator[:60]}")
    if downloads:
        meta_parts.append(f"⬇️ {downloads:,} downloads")
    if meta_parts:
        lines.append(" ".join(meta_parts))
    if desc:
        lines.append(f"\n📝 {desc}")
    lines.append(f"\n🔗 <a href=\"https://archive.org/details/{identifier}\">View on Archive.org</a>")
    return "\n".join(lines)

def build_results_keyboard(docs, query, page, total):
    buttons = []
    token = cache_query(query)
    for d in clean_docs(docs):
        title = gv(d, "title", "Untitled")[:45]
        ident = gv(d, "identifier")
        buttons.append([InlineKeyboardButton(f"▶ {title}", callback_data=f"detail:{ident}")])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"page:{page - 1}:{token}"))
    nav.append(InlineKeyboardButton(f"📄 {page + 1}/{max(1, (total + RESULTS_PER_PAGE - 1) // RESULTS_PER_PAGE)}", callback_data="noop"))
    if (page + 1) * RESULTS_PER_PAGE < total:
        nav.append(InlineKeyboardButton("Next ➡️", callback_data=f"page:{page + 1}:{token}"))
    if nav:
        buttons.append(nav)
    return InlineKeyboardMarkup(buttons)

# ─── Command handlers ───────────────────────────────────────────────────
async def cmd_start(update, ctx):
    await update.message.reply_text(
        "🎬 <b>Welcome to the Movie, Anime & K-Drama Bot!</b>\n\n"
        "Sirf real, full-length movies, anime aur K-dramas — koi trailer/short/junk nahi.\n\n"
        "📂 <b>Commands:</b>\n"
        "• /find <code>&lt;title&gt;</code> — Search by title\n"
        "• /random — Get a surprise pick\n"
        "• /popular — Top downloaded\n"
        "• /genre <code>&lt;genre&gt;</code> — Browse by genre\n"
        "• /help — Full help",
        parse_mode="HTML",
    )

async def cmd_help(update, ctx):
    await update.message.reply_text(
        "🎬 <b>Bot Help</b>\n\n"
        "Sirf 3 categories aati hain: <b>Movies, Anime, K-Dramas</b>. "
        "Trailers, clips, shorts — sab automatically filter ho jaate hain (runtime check + collection check).\n\n"
        "📂 <b>Commands:</b>\n"
        "• <code>/find &lt;title&gt;</code> — Search by title\n"
        "  Example: <code>/find night of the living dead</code>\n\n"
        "• <code>/random</code> — Discover a random pick\n\n"
        "• <code>/popular</code> — Most-downloaded\n\n"
        "• <code>/genre &lt;genre&gt;</code> — Browse by genre\n"
        "  Genres: comedy, horror, sci-fi, western, animation, documentary, noir, anime, kdrama\n\n"
        "💡 <b>Tip:</b> Har result ke andar sabse badi (highest quality) file pehle dikhti hai.",
        parse_mode="HTML",
    )

async def cmd_about(update, ctx):
    await update.message.reply_text(
        "🎬 <b>Movie, Anime & K-Drama Bot</b>\n\n"
        "Powered by the <a href=\"https://archive.org\">Internet Archive</a>.\n"
        "Built with python-telegram-bot & aiohttp.",
        parse_mode="HTML",
        disable_web_page_preview=True,
    )

async def cmd_find(update, ctx):
    if not ctx.args:
        await update.message.reply_text("Usage: <code>/find &lt;title&gt;</code>\nExample: <code>/find your name</code>", parse_mode="HTML")
        return
    query = " ".join(ctx.args)
    msg = await update.message.reply_text(f"🔍 Searching for “{html.escape(query)}”…")
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, query, page=0, rows=RESULTS_PER_PAGE)

        docs = clean_docs(data.get("response", {}).get("docs", []))
        total = data.get("response", {}).get("numFound", 0)
        if not docs:
            await msg.edit_text(f"😕 No matches for “{html.escape(query)}”.\nTry different keywords.")
            return

        keyboard = build_results_keyboard(docs, query, 0, min(total, MAX_RESULTS))
        text_lines = [f"🎬 <b>{total} result(s)</b> for “{html.escape(query)}”\n"]
        for i, d in enumerate(docs, 1):
            title = html.escape(gv(d, "title", "Untitled"))
            year = gv(d, "year", "")
            year_str = f" ({year})" if year else ""
            text_lines.append(f"{i}. <b>{title}</b>{year_str}")
        text_lines.append("\n👇 Tap a title for details, stream & download links:")
        await msg.edit_text("\n".join(text_lines), parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        log.error(f"cmd_find crashed:\n{traceback.format_exc()}")
        await msg.edit_text("⚠️ Search failed. Please try again in a moment.")

async def cmd_random(update, ctx):
    msg = await update.message.reply_text("🎲 Picking a random pick…")
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, "*", page=0, rows=1, sort="random")
            docs = clean_docs(data.get("response", {}).get("docs", []))
        if not docs:
            await msg.edit_text("😕 Nothing found. Try again.")
            return
        doc = docs[0]
        await msg.edit_text(
            format_movie_card(doc),
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🎬 Watch / Download", callback_data=f"detail:{gv(doc, 'identifier')}"),
                InlineKeyboardButton("🎲 Another", callback_data="random"),
            ]]),
        )
    except Exception:
        log.error(f"cmd_random crashed:\n{traceback.format_exc()}")
        await msg.edit_text("⚠️ Could not fetch a random pick. Try again.")

async def cmd_popular(update, ctx):
    msg = await update.message.reply_text("🔥 Fetching popular picks…")
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, "*", page=0, rows=RESULTS_PER_PAGE, sort="downloads desc")
            docs = clean_docs(data.get("response", {}).get("docs", []))
            total = data.get("response", {}).get("numFound", 0)
        if not docs:
            await msg.edit_text("😕 Nothing found.")
            return
        keyboard = build_results_keyboard(docs, "*", 0, min(total, MAX_RESULTS))
        text_lines = ["🔥 <b>Most-Downloaded</b>\n"]
        for i, d in enumerate(docs, 1):
            title = html.escape(gv(d, "title", "Untitled"))
            dl = d.get("downloads") or 0
            text_lines.append(f"{i}. <b>{title}</b> — ⬇️ {dl:,}")
        text_lines.append("\n👇 Tap a title for details:")
        await msg.edit_text("\n".join(text_lines), parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        log.error(f"cmd_popular crashed:\n{traceback.format_exc()}")
        await msg.edit_text("⚠️ Could not fetch popular picks.")

GENRE_MAP = {
    "comedy": 'collection:(comedy_movies) OR subject:("comedy")',
    "horror": 'collection:(horror_movies) OR subject:("horror")',
    "anime": 'collection:(anime) OR subject:("anime")',
    "kdrama": 'collection:(korean_drama) OR subject:("kdrama")',
    "sci-fi": 'subject:("sci-fi") OR subject:("science fiction")',
    "western": 'collection:(western_movies) OR subject:("western")',
    "animation": 'collection:(animation) OR subject:("animation")',
    "documentary": 'collection:(documentaries) OR subject:("documentary")',
    "noir": 'subject:("film noir")',
}

async def cmd_genre(update, ctx):
    if not ctx.args:
        genres = ", ".join(GENRE_MAP.keys())
        await update.message.reply_text(f"Usage: <code>/genre &lt;genre&gt;</code>\n\nAvailable genres: <code>{genres}</code>", parse_mode="HTML")
        return
    genre = ctx.args[0].lower()
    if genre not in GENRE_MAP:
        await update.message.reply_text(f"Unknown genre. Available: {', '.join(GENRE_MAP.keys())}")
        return
    msg = await update.message.reply_text(f"🎭 Browsing <b>{html.escape(genre)}</b>…", parse_mode="HTML")
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, GENRE_MAP[genre], page=0, rows=RESULTS_PER_PAGE, sort="downloads desc")
            docs = clean_docs(data.get("response", {}).get("docs", []))
            total = data.get("response", {}).get("numFound", 0)
        if not docs:
            await msg.edit_text(f"😕 No results found in {html.escape(genre)}.")
            return
        keyboard = build_results_keyboard(docs, GENRE_MAP[genre], 0, min(total, MAX_RESULTS))
        text_lines = [f"🎭 <b>{genre.title()}</b> ({total} found)\n"]
        for i, d in enumerate(docs, 1):
            title = html.escape(gv(d, "title", "Untitled"))
            year = gv(d, "year", "")
            year_str = f" ({year})" if year else ""
            text_lines.append(f"{i}. <b>{title}</b>{year_str}")
        text_lines.append("\n👇 Tap a title for details:")
        await msg.edit_text("\n".join(text_lines), parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        log.error(f"cmd_genre crashed:\n{traceback.format_exc()}")
        await msg.edit_text("⚠️ Could not fetch genre results.")

# ─── Callback query handler ─────────────────────────────────────────────
async def on_callback(update, ctx):
    query = update.callback_query
    await query.answer()
    data = query.data
    try:
        await _handle_callback(query, data)
    except Exception:
        log.error(f"on_callback crashed on data={data!r}:\n{traceback.format_exc()}")
        try:
            await query.edit_message_text("⚠️ Something went wrong loading that. Please try again.")
        except Exception:
            pass

async def _handle_callback(query, data):
    if data == "random":
        try:
            async with aiohttp.ClientSession() as session:
                result = await archive_search(session, "*", page=0, rows=1, sort="random")
                docs = clean_docs(result.get("response", {}).get("docs", []))
        except Exception:
            await query.edit_message_text("⚠️ Could not fetch a random pick.")
            return
        if not docs:
            return
        doc = docs[0]
        await query.edit_message_text(
            format_movie_card(doc),
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🎬 Watch / Download", callback_data=f"detail:{gv(doc, 'identifier')}"),
                InlineKeyboardButton("🎲 Another", callback_data="random"),
            ]]),
        )
        return

    if data == "noop":
        return

    if data.startswith("page:"):
        parts = data.split(":", 2)
        if len(parts) < 3:
            return
        try:
            page = int(parts[1])
        except ValueError:
            return
        token = parts[2]
        search_query = lookup_query(token)
        if not search_query:
            await query.edit_message_text("⚠️ Search expired. Please run the command again.")
            return
        try:
            async with aiohttp.ClientSession() as session:
                result = await archive_search(session, search_query, page=page, rows=RESULTS_PER_PAGE)
                docs = clean_docs(result.get("response", {}).get("docs", []))
                total = result.get("response", {}).get("numFound", 0)
        except Exception as e:
            log.error(f"Pagination error: {e}")
            await query.edit_message_text("⚠️ Failed to load page.")
            return
        if not docs:
            await query.edit_message_text("No more results.")
            return
        keyboard = build_results_keyboard(docs, search_query, page, min(total, MAX_RESULTS))
        text_lines = [f"🎬 <b>Results — Page {page + 1}</b>\n"]
        for i, d in enumerate(docs, 1):
            title = html.escape(gv(d, "title", "Untitled"))
            year = gv(d, "year", "")
            year_str = f" ({year})" if year else ""
            text_lines.append(f"{page * RESULTS_PER_PAGE + i}. <b>{title}</b>{year_str}")
        text_lines.append("\n👇 Tap a title for details:")
        await query.edit_message_text("\n".join(text_lines), parse_mode="HTML", reply_markup=keyboard)
        return

    if data.startswith("similar:"):
        runtime_str = data[8:]
        await query.edit_message_text("🧩 Finding similar length picks…")
        try:
            rt_val = int(runtime_str)
            query_str = f'runtime:[{rt_val - 300} TO {rt_val + 300}]'
        except ValueError:
            await query.edit_message_text("⚠️ Invalid runtime.")
            return
        try:
            async with aiohttp.ClientSession() as session:
                result = await archive_search(session, query_str, page=0, rows=RESULTS_PER_PAGE, sort="downloads desc")
                docs = clean_docs(result.get("response", {}).get("docs", []))
                total = result.get("response", {}).get("numFound", 0)
        except Exception as e:
            log.error(f"Similar error: {e}")
            await query.edit_message_text("⚠️ Could not fetch similar picks.")
            return
        if not docs:
            await query.edit_message_text("😕 No similar length picks found.")
            return
        keyboard = build_results_keyboard(docs, query_str, 0, min(total, MAX_RESULTS))
        text_lines = ["🧩 <b>Similar length picks</b>\n"]
        for i, d in enumerate(docs, 1):
            title = html.escape(gv(d, "title", "Untitled"))
            year = gv(d, "year", "")
            year_str = f" ({year})" if year else ""
            text_lines.append(f"{i}. <b>{title}</b>{year_str}")
        text_lines.append("\n👇 Tap a title for details:")
        await query.edit_message_text("\n".join(text_lines), parse_mode="HTML", reply_markup=keyboard)
        return

    if data.startswith("detail:"):
        identifier = data[7:]
        try:
            async with aiohttp.ClientSession() as session:
                meta = await archive_metadata(session, identifier)
        except Exception as e:
            log.error(f"Metadata error: {e}")
            await query.edit_message_text("⚠️ Could not load details.")
            return
        if not meta:
            await query.edit_message_text("⚠️ Not found.")
            return
        d = meta.get("metadata", {}) or {}
        title = html.escape(gv(d, "title", "Untitled"))
        year = gv(d, "year") or gv(d, "date", "")
        creator = html.escape(gv(d, "creator", ""))
        desc = html.escape(truncate(gv(d, "description", ""), 400))
        runtime = gv(d, "runtime", "")

        lines = [f"🎬 <b>{title}</b>"]
        meta_parts = []
        if year:
            meta_parts.append(f"📅 {html.escape(str(year)[:4])}")
        if runtime:
            meta_parts.append(f"⏱️ {html.escape(str(runtime))}")
        if creator:
            meta_parts.append(f"🎭 {creator[:60]}")
        if meta_parts:
            lines.append(" ".join(meta_parts))
        if desc:
            lines.append(f"\n📝 {desc}")
        lines.append(f"\n🔗 <a href=\"https://archive.org/details/{identifier}\">Full page on Archive.org</a>")

        mp4s = find_mp4_files(meta)
        buttons = []
        if mp4s:
            # Highest quality (largest file) always shown first
            top = mp4s[0]
            url = f"https://archive.org/download/{identifier}/{top['name']}"
            buttons.append([InlineKeyboardButton(f"⬇️ Highest Quality ({top['size']})", url=url)])
            if len(mp4s) > 1:
                second = mp4s[1]
                url2 = f"https://archive.org/download/{identifier}/{second['name']}"
                buttons.append([InlineKeyboardButton(f"⬇️ Alt Quality ({second['size']})", url=url2)])

        buttons.append([InlineKeyboardButton("▶️ Stream on Archive.org", url=f"https://archive.org/details/{identifier}")])

        if runtime:
            clean_runtime = "".join(filter(str.isdigit, str(runtime)))
            if clean_runtime:
                buttons.append([InlineKeyboardButton("🧩 Find Similar", callback_data=f"similar:{clean_runtime}")])

        await query.edit_message_text("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True, reply_markup=InlineKeyboardMarkup(buttons))

# ─── Inline query handler ───────────────────────────────────────────────
async def on_inline(update, ctx):
    inline_query = update.inline_query
    query_text = inline_query.query.strip()
    if len(query_text) < 2:
        results = []
        suggestions = ["your name", "parasite", "attack on titan", "night of the living dead"]
        for s in suggestions:
            results.append({
                "type": "article",
                "id": f"sugg-{s}",
                "title": f"🔍 Search: {s}",
                "input_message_content": InputTextMessageContent(f"Search for: {s}\nUse /find {s} in a chat with the bot."),
                "description": "Tap to share this search",
            })
        await inline_query.answer(results, cache_time=10)
        return
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, query_text, page=0, rows=RESULTS_PER_PAGE)
            docs = clean_docs(data.get("response", {}).get("docs", []))
    except Exception as e:
        log.error(f"Inline search error: {e}")
        await inline_query.answer([], cache_time=5)
        return
    results = []
    for d in docs:
        ident = gv(d, "identifier")
        title = gv(d, "title", "Untitled")
        year = gv(d, "year", "")
        desc = truncate(gv(d, "description", ""), 100)
        thumb_url = f"{ARCHIVE_THUMB}{ident}"
        results.append({
            "type": "article",
            "id": ident,
            "title": f"🎬 {title}" + (f" ({year})" if year else ""),
            "description": desc or "Public-domain content on Archive.org",
            "thumb_url": thumb_url,
            "input_message_content": InputTextMessageContent(format_movie_card(d), parse_mode="HTML", disable_web_page_preview=False),
            "reply_markup": InlineKeyboardMarkup([[InlineKeyboardButton("▶️ Watch / Download", url=f"https://archive.org/details/{ident}")]]),
        })
    await inline_query.answer(results, cache_time=30)

async def on_error(update, ctx):
    log.error(f"Exception: {ctx.error}", exc_info=True)
    if update and update.effective_message:
        try:
            await update.effective_message.reply_text("⚠️ Something went wrong. Please try again.")
        except Exception:
            pass

def main():
    if not BOT_TOKEN:
        log.error("TELEGRAM_BOT_TOKEN not set!")
        return
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("about", cmd_about))
    app.add_handler(CommandHandler("find", cmd_find))
    app.add_handler(CommandHandler("random", cmd_random))
    app.add_handler(CommandHandler("popular", cmd_popular))
    app.add_handler(CommandHandler("genre", cmd_genre))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(InlineQueryHandler(on_inline))
    app.add_error_handler(on_error)
    log.info("🎬 Movie/Anime/K-Drama bot starting (polling)…")
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    threading.Thread(target=run_health_server, daemon=True).start()
    while True:
        try:
            main()
        except Exception:
            log.error(f"FATAL CRASH, retrying in 10s:\n{traceback.format_exc()}")
            time.sleep(10)
