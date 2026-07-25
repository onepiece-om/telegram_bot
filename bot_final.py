from __future__ import annotations
import os
import re
import html
import hashlib
import logging
import threading
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

import aiohttp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputTextMessageContent, BotCommand, MenuButtonCommands
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, InlineQueryHandler, MessageHandler, filters

logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("moviebot")

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
ARCHIVE_META = "https://archive.org/metadata/"
ARCHIVE_THUMB = "https://archive.org/services/img/"
RESULTS_PER_PAGE = 5
MAX_RESULTS = 25

# ─── In-memory cache for pagination ─────────────────────────────
QUERY_CACHE = {}

def cache_query(query):
    token = hashlib.md5(query.encode()).hexdigest()[:8]
    QUERY_CACHE[token] = query
    return token

def lookup_query(token):
    return QUERY_CACHE.get(token)

# ─── In-memory cache for identifiers (keeps callback_data short) ────
IDENT_CACHE = {}

def cache_ident(identifier):
    token = hashlib.md5(identifier.encode()).hexdigest()[:10]
    IDENT_CACHE[token] = identifier
    return token

def lookup_ident(token):
    return IDENT_CACHE.get(token)

# ─── Health-check server (for Render) ─────────────────────────────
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

# ─── Category + language filters ─────────────────────────────
# Each category has a "hindi" query (tried first) and a "fallback" query
# (used only if the hindi search returns zero results).
# Add new free sources later by adding a new key here + a new fetch
# function that returns docs in the same shape (identifier/title/year/...).
CATEGORIES = {
    "bollywood": {
        "label": "Bollywood",
        "hindi": '(collection:(bollywood) OR subject:("bollywood") OR subject:("hindi movie") OR subject:("hindi cinema")) AND language:(hin OR hindi)',
        "fallback": '(collection:(bollywood) OR subject:("bollywood") OR subject:("hindi movie") OR subject:("hindi cinema"))',
    },
    "hollywood": {
        "label": "Hollywood",
        "hindi": '(collection:(feature_films) OR collection:(movies)) AND (subject:("hindi dubbed") OR subject:("hindi dub") OR language:(hin OR hindi))',
        "fallback": '(collection:(feature_films) OR collection:(movies))',
    },
    "south": {
        "label": "South",
        "hindi": '(subject:("telugu") OR subject:("tamil") OR subject:("malayalam") OR subject:("kannada")) AND (subject:("hindi dubbed") OR language:(hin OR hindi))',
        "fallback": '(subject:("telugu") OR subject:("tamil") OR subject:("malayalam") OR subject:("kannada"))',
    },
    "kdrama": {
        "label": "K-Drama",
        "hindi": '(collection:(korean_drama) OR subject:("kdrama") OR subject:("korean drama")) AND (subject:("hindi dubbed") OR language:(hin OR hindi))',
        "fallback": '(collection:(korean_drama) OR subject:("kdrama") OR subject:("korean drama"))',
    },
    "anime": {
        "label": "Anime",
        "hindi": '(collection:(anime) OR subject:("anime")) AND (subject:("hindi dubbed") OR language:(hin OR hindi))',
        "fallback": '(collection:(anime) OR subject:("anime"))',
    },
}

# ─── Archive.org helpers ─────────────────────────────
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
    q = f'({query}) AND mediatype:(movies)'
    return await _run_search(session, q, page, rows, sort)

async def category_search(session, cat_key, page=0, rows=RESULTS_PER_PAGE, sort="downloads desc", search_term=None):
    """Try Hindi-filtered search first; fall back to original language if empty.
    Over-fetches and drops junk (theme songs, episodes, generic uploads) so the
    visible page is made of real, full-length titles.
    If search_term is given, results are narrowed to titles matching it within the category.
    Returns (docs, has_more: bool, used_fallback: bool)."""
    cat = CATEGORIES[cat_key]
    fetch_rows = rows * 4
    fetch_page = (page * rows) // fetch_rows
    offset_in_batch = (page * rows) % fetch_rows
    term_clause = f'({search_term}) AND ' if search_term else ''

    async def _search_and_slice(q):
        data = await _run_search(session, q, fetch_page, fetch_rows, sort)
        docs = filter_quality(clean_docs(data.get("response", {}).get("docs", [])))
        page_docs = docs[offset_in_batch:offset_in_batch + rows]
        raw_total = data.get("response", {}).get("numFound", 0)
        has_more = (len(docs) > offset_in_batch + rows) or (raw_total > fetch_page * fetch_rows + fetch_rows)
        return page_docs, has_more

    hindi_q = f'{term_clause}({cat["hindi"]}) AND mediatype:(movies)'
    page_docs, has_more = await _search_and_slice(hindi_q)
    if page_docs:
        return page_docs, has_more, False

    fallback_q = f'{term_clause}({cat["fallback"]}) AND mediatype:(movies)'
    page_docs, has_more = await _search_and_slice(fallback_q)
    if page_docs:
        return page_docs, has_more, True

    # Third tier: if a search term was given but the category's collection/subject
    # tags didn't match anything on Archive.org, drop the category filter entirely
    # and do a plain title search (same as /find) so real titles aren't missed
    # just because their metadata wasn't tagged the way we expected.
    if search_term:
        plain_q = f'({search_term}) AND mediatype:(movies)'
        page_docs, has_more = await _search_and_slice(plain_q)
        return page_docs, has_more, True

    return page_docs, has_more, True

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
    mp4s.sort(key=lambda x: x["size_mb"], reverse=True)
    return mp4s

def truncate(text, limit=300):
    if not text:
        return ""
    text = str(text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + "..." if len(text) > limit else text

def gv(d, key, default=""):
    """Safe getter for Archive.org data. Handles lists and null values safely."""
    val = d.get(key)
    if isinstance(val, list):
        val = val[0] if val else ""
    if val in (None, ""):
        return default
    return val

def get_int(d, key, default=0):
    val = d.get(key)
    try:
        return int(val) if val is not None else default
    except (ValueError, TypeError):
        return default

def clean_docs(docs):
    return [d for d in docs if gv(d, "identifier")]

# ─── Quality filter: drop obvious junk (theme songs, episodes, promos) ────
JUNK_KEYWORDS = [
    "theme song", "opening song", "ending song", "opening theme", "ending theme",
    "episode", "promo", "trailer", "teaser", "compilation", "mashup", "amv",
    "fan made", "fanmade", "tribute", "reaction", "unboxing", "review",
    "highlights", "clip", "scene only", "short film", "song video", "music video",
]
GENERIC_TITLES = {
    "anime", "anime movies", "anime movie", "bollywood", "hollywood", "south",
    "kdrama", "k-drama", "korean drama", "movies", "movie", "collection",
}

def runtime_seconds(val):
    val = str(val).strip()
    if not val:
        return None
    try:
        parts = val.split(":")
        if len(parts) == 3:
            h, m, s = parts
            return int(h) * 3600 + int(m) * 60 + int(float(s))
        if len(parts) == 2:
            m, s = parts
            return int(m) * 60 + int(float(s))
        return int(float(val))
    except Exception:
        return None

def is_junk(doc):
    title = str(gv(doc, "title", "")).strip().lower()
    if not title or title in GENERIC_TITLES:
        return True
    for kw in JUNK_KEYWORDS:
        if kw in title:
            return True
    rt = runtime_seconds(gv(doc, "runtime", ""))
    if rt is not None and rt < 300:  # under 5 minutes - not a real movie/episode
        return True
    return False

def filter_quality(docs):
    return [d for d in docs if not is_junk(d)]

# ─── Message formatting ─────────────────────────────
def format_movie_card(doc):
    title = html.escape(str(gv(doc, "title", "Untitled")))
    year = gv(doc, "year", "")
    creator = html.escape(str(gv(doc, "creator", "")))
    downloads = get_int(doc, "downloads", 0)
    desc = html.escape(truncate(gv(doc, "description", ""), 280))
    identifier = gv(doc, "identifier", "")

    lines = [f"<b>{title}</b>"]
    meta_parts = []
    if year:
        meta_parts.append(f"Year: {html.escape(str(year))}")
    if creator:
        meta_parts.append(f"By: {creator[:60]}")
    if downloads:
        meta_parts.append(f"{downloads:,} downloads")
    if meta_parts:
        lines.append(" | ".join(meta_parts))
    if desc:
        lines.append(f"\n{desc}")
    lines.append(f"\n<a href=\"https://archive.org/details/{identifier}\">View on Archive.org</a>")
    return "\n".join(lines)

async def send_poster_card(chat, doc, reply_markup):
    """Sends a movie card as a photo (poster) with caption, falling back to
    plain text if the poster image is missing or Telegram rejects it
    (e.g. caption too long or no valid thumbnail for this item)."""
    identifier = gv(doc, "identifier", "")
    caption = format_movie_card(doc)
    if len(caption) > 1024:
        caption = caption[:1000] + "..."
    if identifier:
        try:
            await chat.send_photo(
                photo=f"{ARCHIVE_THUMB}{identifier}",
                caption=caption,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
            return
        except Exception as e:
            log.warning(f"Poster send failed for {identifier}, falling back to text: {e}")
    await chat.send_message(
        format_movie_card(doc), parse_mode="HTML",
        disable_web_page_preview=True, reply_markup=reply_markup)

async def safe_show_menu(query):
    """The category menu is plain text, but the message it's replacing might
    now be a photo (poster) message, which Telegram won't let us edit into
    text. Try the normal edit first; if that fails, send a fresh message."""
    try:
        await query.edit_message_text("Pick a category:", reply_markup=category_menu_keyboard())
    except Exception:
        try:
            await query.message.delete()
        except Exception:
            pass
        await query.message.chat.send_message("Pick a category:", reply_markup=category_menu_keyboard())

def build_results_keyboard(docs, query, page, total):
    buttons = []
    token = cache_query(query)
    for d in clean_docs(docs):
        title = str(gv(d, "title", "Untitled"))[:45]
        ident = gv(d, "identifier")
        ident_token = cache_ident(ident)
        buttons.append([InlineKeyboardButton(title, callback_data=f"detail:{ident_token}")])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("Prev", callback_data=f"page:{page - 1}:{token}"))
    nav.append(InlineKeyboardButton(
        f"{page + 1}/{max(1, (total + RESULTS_PER_PAGE - 1) // RESULTS_PER_PAGE)}",
        callback_data="noop"))
    if (page + 1) * RESULTS_PER_PAGE < total:
        nav.append(InlineKeyboardButton("Next", callback_data=f"page:{page + 1}:{token}"))
    if nav:
        buttons.append(nav)
    return InlineKeyboardMarkup(buttons)

def build_category_keyboard(docs, cat_key, page, has_more, search_token=None):
    buttons = []
    for d in docs:
        title = str(gv(d, "title", "Untitled"))[:45]
        token = cache_ident(gv(d, "identifier"))
        buttons.append([InlineKeyboardButton(title, callback_data=f"detail:{token}")])

    suffix = f":{search_token}" if search_token else ""
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("Prev", callback_data=f"cat:{cat_key}:{page - 1}{suffix}"))
    nav.append(InlineKeyboardButton(f"Page {page + 1}", callback_data="noop"))
    if has_more:
        nav.append(InlineKeyboardButton("Next", callback_data=f"cat:{cat_key}:{page + 1}{suffix}"))
    if nav:
        buttons.append(nav)
    return InlineKeyboardMarkup(buttons)

def category_menu_keyboard():
    buttons = []
    row = []
    for key, cat in CATEGORIES.items():
        row.append(InlineKeyboardButton(cat["label"], callback_data=f"cat:{key}:0"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    return InlineKeyboardMarkup(buttons)

def render_results_text(header, docs, page=0):
    lines = [f"<b>{header}</b>\n"]
    for i, d in enumerate(docs, 1):
        title = html.escape(str(gv(d, "title", "Untitled")))
        year = gv(d, "year", "")
        year_str = f" ({year})" if year else ""
        lines.append(f"{page * RESULTS_PER_PAGE + i}. <b>{title}</b>{year_str}")
    lines.append("\nTap a title for details, stream & download links:")
    return "\n".join(lines)

# ─── Command handlers ─────────────────────────────
async def cmd_start(update, ctx):
    await update.message.reply_text(
        "<b>Welcome to the Movie, Anime & K-Drama Bot!</b>\n\n"
        "Real, full-length content only - no trailers, shorts, or junk.\n"
        "Hindi-audio results are shown first where available.\n\n"
        "Pick a category below, or use /find to search by title.",
        parse_mode="HTML",
        reply_markup=category_menu_keyboard(),
    )

async def cmd_help(update, ctx):
    await update.message.reply_text(
        "<b>Bot Help</b>\n\n"
        "Categories: Bollywood, Hollywood, South, K-Drama, Anime.\n"
        "Hindi-audio content is tried first in every category. If none is "
        "found, the bot falls back to the original language and tells you.\n\n"
        "<b>Commands:</b>\n"
        "- /find &lt;title&gt; - Search by title (or just type the title, no command needed)\n"
        "- /bollywood, /hollywood, /south, /kdrama, /anime - Browse a category\n"
        "- /hollywood &lt;title&gt; - Search within a category, e.g. <code>/hollywood spiderman</code>\n"
        "- /random - Get a random pick\n"
        "- /popular - Most-downloaded titles\n\n"
        "Tip: the highest quality file is listed first in the detail view.",
        parse_mode="HTML",
    )

async def cmd_about(update, ctx):
    await update.message.reply_text(
        "<b>Movie, Anime & K-Drama Bot</b>\n\n"
        "Powered by the <a href=\"https://archive.org\">Internet Archive</a>.",
        parse_mode="HTML",
        disable_web_page_preview=True,
    )

async def cmd_find(update, ctx):
    if not ctx.args:
        await update.message.reply_text(
            "Usage: <code>/find &lt;title&gt;</code>\nExample: <code>/find your name</code>",
            parse_mode="HTML")
        return
    query = " ".join(ctx.args)
    msg = await update.message.reply_text(f"Searching for \u201c{html.escape(query)}\u201d...")
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, query, page=0, rows=RESULTS_PER_PAGE)
    except Exception as e:
        log.error(f"Search error: {e}")
        await msg.edit_text("Search failed. Please try again in a moment.")
        return

    docs = clean_docs(data.get("response", {}).get("docs", []))
    total = data.get("response", {}).get("numFound", 0)
    if not docs:
        await msg.edit_text(f"No matches for \u201c{html.escape(query)}\u201d.\nTry different keywords.")
        return

    keyboard = build_results_keyboard(docs, query, 0, min(total, MAX_RESULTS))
    text = render_results_text(f"{total} result(s) for \u201c{html.escape(query)}\u201d", docs)
    await msg.edit_text(text, parse_mode="HTML", reply_markup=keyboard)

async def on_text(update, ctx):
    """Any plain message (no leading /) is treated as a title search, same as /find."""
    text = (update.message.text or "").strip()
    if not text:
        return
    ctx.args = text.split()
    await cmd_find(update, ctx)

async def _run_category(update_or_query, cat_key, page=0, edit=False, search_term=None):
    cat = CATEGORIES.get(cat_key)
    if not cat:
        return
    try:
        async with aiohttp.ClientSession() as session:
            docs, has_more, used_fallback = await category_search(
                session, cat_key, page=page, rows=RESULTS_PER_PAGE, search_term=search_term)
    except Exception as e:
        log.error(f"Category error ({cat_key}): {e}")
        text = "Could not fetch this category right now. Please try again."
        if edit:
            await update_or_query.edit_message_text(text)
        else:
            await update_or_query.edit_text(text)
        return

    if not docs:
        base = f"No {cat['label']} titles found"
        text = f'{base} for "{html.escape(search_term)}".' if search_term else f"{base} right now."
        if edit:
            await update_or_query.edit_message_text(text)
        else:
            await update_or_query.edit_text(text)
        return

    try:
        search_token = cache_query(search_term) if search_term else None
        keyboard = build_category_keyboard(docs, cat_key, page, has_more, search_token=search_token)
        header = cat["label"]
        if search_term:
            header += f' - "{html.escape(search_term)}"'
        if used_fallback:
            header += " (not enough Hindi-dubbed titles - showing original language)"
        text = render_results_text(header, docs, page)
        if edit:
            await update_or_query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
        else:
            await update_or_query.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception as e:
        log.error(f"Category render error ({cat_key}): {e}")
        text = "Could not display this category right now. Please try again."
        if edit:
            await update_or_query.edit_message_text(text)
        else:
            await update_or_query.edit_text(text)

def cmd_category_factory(cat_key):
    async def handler(update, ctx):
        search_term = " ".join(ctx.args) if ctx.args else None
        label = CATEGORIES[cat_key]["label"]
        intro = f'Searching {label} for "{search_term}"...' if search_term else f"Browsing {label}..."
        msg = await update.message.reply_text(intro)
        await _run_category(msg, cat_key, page=0, edit=False, search_term=search_term)
    return handler

async def cmd_random(update, ctx):
    msg = await update.message.reply_text("Picking a random title...")
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, "*:*", page=0, rows=1, sort="random")
            docs = clean_docs(data.get("response", {}).get("docs", []))
    except Exception as e:
        log.error(f"Random error: {e}")
        await msg.edit_text("Could not fetch a random pick. Try again.")
        return
    if not docs:
        await msg.edit_text("Nothing found. Try again.")
        return
    doc = docs[0]
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("Watch / Download", callback_data=f"detail:{cache_ident(gv(doc, 'identifier'))}"),
        InlineKeyboardButton("Another", callback_data="random"),
    ]])
    try:
        await msg.delete()
    except Exception:
        pass
    await send_poster_card(update.effective_chat, doc, keyboard)

async def cmd_popular(update, ctx):
    msg = await update.message.reply_text("Fetching popular titles...")
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, "*:*", page=0, rows=RESULTS_PER_PAGE, sort="downloads desc")
            docs = clean_docs(data.get("response", {}).get("docs", []))
            total = data.get("response", {}).get("numFound", 0)
    except Exception as e:
        log.error(f"Popular error: {e}")
        await msg.edit_text("Could not fetch popular titles.")
        return
    if not docs:
        await msg.edit_text("Nothing found.")
        return
    keyboard = build_results_keyboard(docs, "*:*", 0, min(total, MAX_RESULTS))
    text = render_results_text("Most-downloaded titles", docs)
    await msg.edit_text(text, parse_mode="HTML", reply_markup=keyboard)

# ─── Callback query handler ─────────────────────────────
async def on_callback(update, ctx):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "noop":
        return

    if data == "random":
        try:
            async with aiohttp.ClientSession() as session:
                result = await archive_search(session, "*:*", page=0, rows=1, sort="random")
                docs = clean_docs(result.get("response", {}).get("docs", []))
        except Exception:
            await query.edit_message_text("Could not fetch a random pick.")
            return
        if not docs:
            return
        doc = docs[0]
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("Watch / Download", callback_data=f"detail:{cache_ident(gv(doc, 'identifier'))}"),
            InlineKeyboardButton("Another", callback_data="random"),
        ]])
        try:
            await query.message.delete()
        except Exception:
            pass
        await send_poster_card(query.message.chat, doc, keyboard)
        return

    if data.startswith("cat:"):
        parts = data.split(":")
        cat_key = parts[1]
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        search_term = lookup_query(parts[3]) if len(parts) > 3 else None
        await _run_category(query, cat_key, page=page, edit=True, search_term=search_term)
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
            await query.edit_message_text("Search expired. Please run the command again.")
            return
        try:
            async with aiohttp.ClientSession() as session:
                result = await archive_search(session, search_query, page=page, rows=RESULTS_PER_PAGE)
                docs = clean_docs(result.get("response", {}).get("docs", []))
                total = result.get("response", {}).get("numFound", 0)
        except Exception as e:
            log.error(f"Pagination error: {e}")
            await query.edit_message_text("Failed to load page.")
            return
        if not docs:
            await query.edit_message_text("No more results.")
            return
        keyboard = build_results_keyboard(docs, search_query, page, min(total, MAX_RESULTS))
        text = render_results_text(f"Results - page {page + 1}", docs, page)
        await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
        return

    if data.startswith("detail:"):
        token = data[7:]
        identifier = lookup_ident(token)
        if not identifier:
            await query.edit_message_text("This result expired. Please search again.")
            return
        try:
            async with aiohttp.ClientSession() as session:
                meta = await archive_metadata(session, identifier)
        except Exception as e:
            log.error(f"Metadata error: {e}")
            await query.edit_message_text("Could not load details.")
            return
        if not meta:
            await query.edit_message_text("Not found.")
            return
        d = meta.get("metadata", {}) or {}
        title = html.escape(str(gv(d, "title", "Untitled")))
        year = gv(d, "year") or gv(d, "date", "")
        creator = html.escape(str(gv(d, "creator", "")))
        desc = html.escape(truncate(gv(d, "description", ""), 400))
        runtime = gv(d, "runtime", "")

        lines = [f"<b>{title}</b>"]
        meta_parts = []
        if year:
            meta_parts.append(f"Year: {html.escape(str(year))}")
        if runtime:
            meta_parts.append(f"Runtime: {html.escape(str(runtime))}")
        if creator:
            meta_parts.append(f"By: {creator[:60]}")
        if meta_parts:
            lines.append(" | ".join(meta_parts))
        if desc:
            lines.append(f"\n{desc}")
        lines.append(f"\n<a href=\"https://archive.org/details/{identifier}\">Full page on Archive.org</a>")

        mp4s = find_mp4_files(meta)
        buttons = []
        if mp4s:
            top = mp4s[0]
            url = f"https://archive.org/download/{identifier}/{top['name']}"
            buttons.append([InlineKeyboardButton(f"Highest quality ({top['size']})", url=url)])
            if len(mp4s) > 1:
                second = mp4s[1]
                url2 = f"https://archive.org/download/{identifier}/{second['name']}"
                buttons.append([InlineKeyboardButton(f"Alt quality ({second['size']})", url=url2)])
        buttons.append([InlineKeyboardButton("Stream on Archive.org", url=f"https://archive.org/details/{identifier}")])
        buttons.append([InlineKeyboardButton("Back to menu", callback_data="menu")])

        caption = "\n".join(lines)
        reply_markup = InlineKeyboardMarkup(buttons)
        if len(caption) > 1024:
            caption = caption[:1000] + "..."
        try:
            await query.message.chat.send_photo(
                photo=f"{ARCHIVE_THUMB}{identifier}",
                caption=caption, parse_mode="HTML", reply_markup=reply_markup)
            try:
                await query.message.delete()
            except Exception:
                pass
        except Exception as e:
            log.warning(f"Poster send failed for {identifier}, falling back to text: {e}")
            await query.edit_message_text(
                "\n".join(lines), parse_mode="HTML", disable_web_page_preview=True,
                reply_markup=reply_markup)
        return

    if data == "menu":
        await safe_show_menu(query)
        return

# ─── Inline query handler ─────────────────────────────
async def on_inline(update, ctx):
    inline_query = update.inline_query
    query_text = inline_query.query.strip()
    if len(query_text) < 2:
        await inline_query.answer([], cache_time=5)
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
        title = str(gv(d, "title", "Untitled"))
        year = gv(d, "year", "")
        desc = truncate(gv(d, "description", ""), 100)
        results.append({
            "type": "article",
            "id": ident,
            "title": title + (f" ({year})" if year else ""),
            "description": desc or "Public-domain content on Archive.org",
            "thumb_url": f"{ARCHIVE_THUMB}{ident}",
            "input_message_content": InputTextMessageContent(
                format_movie_card(d), parse_mode="HTML", disable_web_page_preview=False),
            "reply_markup": InlineKeyboardMarkup([[
                InlineKeyboardButton("Watch / Download", url=f"https://archive.org/details/{ident}")]]),
        })
    await inline_query.answer(results, cache_time=30)

# ─── Error handler ─────────────────────────────
async def on_error(update, ctx):
    log.error(f"Exception: {ctx.error}", exc_info=True)
    if update and getattr(update, "effective_message", None):
        try:
            await update.effective_message.reply_text("Something went wrong. Please try again.")
        except Exception:
            pass

async def post_init(app):
    """Registers commands with Telegram so typing '/' shows the autocomplete menu,
    and enables the ☰ menu button next to the message box for quick command access."""
    commands = [
        BotCommand("start", "Show category menu"),
        BotCommand("find", "Search by title"),
        BotCommand("bollywood", "Browse, or /bollywood <title> to search"),
        BotCommand("hollywood", "Browse, or /hollywood <title> to search"),
        BotCommand("south", "Browse, or /south <title> to search"),
        BotCommand("kdrama", "Browse, or /kdrama <title> to search"),
        BotCommand("anime", "Browse, or /anime <title> to search"),
        BotCommand("random", "Get a random pick"),
        BotCommand("popular", "Most-downloaded titles"),
        BotCommand("help", "How to use this bot"),
        BotCommand("about", "About this bot"),
    ]
    try:
        await app.bot.set_my_commands(commands)
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        log.info("Command menu and menu button registered with Telegram.")
    except Exception as e:
        log.error(f"Failed to set command menu: {e}")

def main():
    if not BOT_TOKEN:
        log.error("TELEGRAM_BOT_TOKEN not set!")
        return
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("about", cmd_about))
    app.add_handler(CommandHandler("find", cmd_find))
    app.add_handler(CommandHandler("random", cmd_random))
    app.add_handler(CommandHandler("popular", cmd_popular))

    for key in CATEGORIES:
        app.add_handler(CommandHandler(key, cmd_category_factory(key)))

    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(InlineQueryHandler(on_inline))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)
    log.info("Movie/Anime/K-Drama bot starting (polling)...")
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    threading.Thread(target=run_health_server, daemon=True).start()
    while True:
        try:
            main()
        except Exception:
            log.error(f"FATAL CRASH:\n{traceback.format_exc()}")
            import time
            time.sleep(5)
