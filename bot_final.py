from __future__ import annotations
import os
import re
import html
import hashlib
import logging
import threading
import traceback
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer

import aiohttp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputTextMessageContent, BotCommand, MenuButtonCommands
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, InlineQueryHandler, MessageHandler, filters

# ─── Configuration ───────────────────────────────────────────────
# Both read from environment variables (set these in Render's Environment tab).
# TMDB_API_KEY is optional - get a free one at https://www.themoviedb.org/settings/api
# If left unset, the bot just skips the TMDB fallback and only uses Archive.org.
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "")
YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
TMDB_BASE_URL = "https://api.themoviedb.org/3"
POSTER_BASE_URL = "https://image.tmdb.org/t/p/w500"
ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
ARCHIVE_META = "https://archive.org/metadata/"
ARCHIVE_THUMB = "https://archive.org/services/img/"
DEFAULT_COUNTRY = "IN"  # Set to "US" if you want US streaming providers

RESULTS_PER_PAGE = 5
MAX_RESULTS = 25

# ─── Quality thresholds ─────────────────────────────
MIN_RUNTIME_SECONDS = 40 * 60          # 40 minutes minimum
MIN_DOWNLOADS = 50                     # ignore low-popularity junk
MIN_FILE_SIZE_MB = 600                 # prefer files at least this big (falls back if none qualify)

JUNK_KEYWORDS = [
    "theme song", "opening song", "ending song", "opening theme", "ending theme",
    "episode", "promo", "trailer", "teaser", "compilation", "mashup", "amv",
    "fan made", "fanmade", "tribute", "reaction", "unboxing", "review",
    "highlights", "clip", "scene only", "short film", "song video", "music video",
    "ost", "soundtrack", "behind the scenes", "bts", "interview", "making of",
    "deleted scene", "featurette", "preview", "sample", "demo", "test",
    "recap", "summary", "explained", "theory", "reaction video",
    # --- CAM QUALITY KEYWORDS ---
    "cam", "camrip", "ts", "tsrip", "hdcam", "predvd", "dvdscr", "r5", "tc", "telecine"
]

GENERIC_TITLES = {
    "anime", "anime movies", "anime movie", "bollywood", "hollywood", "south",
    "kdrama", "k-drama", "korean drama", "movies", "movie", "collection",
    "films", "film", "series", "drama", "show", "cinema",
}

CATEGORIES = {
    "bollywood": {
        "label": "Bollywood",
        "hindi": '(collection:(bollywood) OR subject:("bollywood") OR subject:("hindi film") OR subject:("hindi movie") OR subject:("hindi cinema")) AND language:(hin OR hindi)',
        "fallback": '(collection:(bollywood) OR subject:("bollywood") OR subject:("hindi film") OR subject:("hindi movie") OR subject:("hindi cinema"))',
    },
    "hollywood": {
        "label": "Hollywood",
        "hindi": '(collection:(feature_films) OR collection:(movies) OR subject:("feature film")) AND (subject:("hindi dubbed") OR subject:("hindi dub") OR language:(hin OR hindi))',
        "fallback": '(collection:(feature_films) OR collection:(movies) OR subject:("feature film"))',
    },
    "south": {
        "label": "South",
        "hindi": '(subject:("telugu") OR subject:("tamil") OR subject:("malayalam") OR subject:("kannada")) AND (subject:("hindi dubbed") OR language:(hin OR hindi))',
        "fallback": '(subject:("telugu") OR subject:("tamil") OR subject:("malayalam") OR subject:("kannada"))',
    },
    "kdrama": {
        "label": "K-Drama",
        "hindi": '(collection:(korean_drama) OR subject:("kdrama") OR subject:("korean drama") OR subject:("korean movie")) AND (subject:("hindi dubbed") OR language:(hin OR hindi))',
        "fallback": '(collection:(korean_drama) OR subject:("kdrama") OR subject:("korean drama") OR subject:("korean movie"))',
    },
    "anime": {
        "label": "Anime",
        "hindi": '(collection:(anime) OR subject:("anime") OR subject:("anime movie")) AND (subject:("hindi dubbed") OR language:(hin OR hindi))',
        "fallback": '(collection:(anime) OR subject:("anime") OR subject:("anime movie"))',
    },
}

# ─── Logging & Caching ───────────────────────────────────────────
logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("moviebot")

QUERY_CACHE = {}
IDENT_CACHE = {}

def cache_query(query):
    token = hashlib.md5(query.encode()).hexdigest()[:8]
    QUERY_CACHE[token] = query
    return token

def lookup_query(token): return QUERY_CACHE.get(token)

def cache_ident(identifier):
    token = hashlib.md5(identifier.encode()).hexdigest()[:10]
    IDENT_CACHE[token] = identifier
    return token

def lookup_ident(token): return IDENT_CACHE.get(token)

# ─── Health-check server (for deployment) ────────────────────────
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"OK - movie bot is running")
    def log_message(self, *args): pass

def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    HTTPServer(("0.0.0.0", port), HealthHandler).serve_forever()

# ─── Archive.org Helpers ─────────────────────────────────────────
def gv(d, key, default=""):
    val = d.get(key)
    if isinstance(val, list): val = val[0] if val else ""
    if val in (None, ""): return default
    return val

def get_int(d, key, default=0):
    val = d.get(key)
    try: return int(val) if val is not None else default
    except (ValueError, TypeError): return default

def clean_docs(docs):
    return [d for d in docs if gv(d, "identifier")]

def runtime_seconds(val):
    val = str(val).strip()
    if not val: return None
    try:
        parts = val.split(":")
        if len(parts) == 3: return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(float(parts[2]))
        if len(parts) == 2: return int(parts[0]) * 60 + int(float(parts[1]))
        return int(float(val))
    except Exception: return None

def is_junk(doc):
    title = str(gv(doc, "title", "")).strip().lower()
    if not title or title in GENERIC_TITLES: return True
    for kw in JUNK_KEYWORDS:
        if kw in title: return True
    rt = runtime_seconds(gv(doc, "runtime", ""))
    if rt is not None and rt < MIN_RUNTIME_SECONDS: return True
    downloads = get_int(doc, "downloads", 0)
    if downloads < MIN_DOWNLOADS: return True
    return False

def filter_quality(docs):
    return [d for d in docs if not is_junk(d)]

def truncate(text, limit=300):
    if not text: return ""
    text = str(text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + "..." if len(text) > limit else text

def find_mp4_files(metadata):
    """Extract playable video files, largest (highest quality) first.
    Prefers files at or above MIN_FILE_SIZE_MB; if none meet that bar,
    falls back to whatever's available so results aren't empty."""
    files = metadata.get("files", [])
    mp4s = []
    for f in files:
        name = f.get("name") or ""
        fmt = f.get("format") or ""
        if not name: continue
        if fmt in ("MPEG4", "h.264", "H.264", "512Kb MPEG4", "Matroska") or name.lower().endswith((".mp4", ".mkv")):
            size = f.get("size") or "0"
            try:
                size_mb = int(size) / (1024 * 1024)
                size_str = f"{size_mb:.0f} MB" if size_mb > 1 else f"{int(size)/1024:.0f} KB"
            except Exception:
                size_str = ""; size_mb = 0
            mp4s.append({"name": name, "size": size_str, "size_mb": size_mb})
    mp4s.sort(key=lambda x: x["size_mb"], reverse=True)
    quality_mp4s = [m for m in mp4s if m["size_mb"] >= MIN_FILE_SIZE_MB]
    return quality_mp4s if quality_mp4s else mp4s

async def archive_metadata(session, identifier):
    async with session.get(f"{ARCHIVE_META}{identifier}", timeout=aiohttp.ClientTimeout(total=15)) as r:
        if r.status != 200:
            return None
        return await r.json()

# ─── TMDB API (fallback for titles not on Archive.org) ───────────
async def tmdb_search(session, query):
    if not TMDB_API_KEY: return None
    url = f"{TMDB_BASE_URL}/search/movie"
    params = {"api_key": TMDB_API_KEY, "query": query, "include_adult": "false"}
    try:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as r:
            r.raise_for_status()
            data = await r.json()
            if data.get('results'):
                movie = data['results'][0]
                return {
                    "title": movie.get("title", "Untitled"),
                    "year": movie.get("release_date", "")[:4] if movie.get("release_date") else "",
                    "description": movie.get("overview", ""),
                    "poster": f"{POSTER_BASE_URL}{movie.get('poster_path')}" if movie.get('poster_path') else None,
                    "rating": movie.get("vote_average", "N/A"),
                    "tmdb_id": movie.get("id"),
                }
    except Exception as e:
        log.error(f"TMDB search error: {e}")
    return None

async def get_tmdb_streaming_providers(session, tmdb_id):
    if not TMDB_API_KEY or not tmdb_id: return ""
    url = f"{TMDB_BASE_URL}/movie/{tmdb_id}/watch/providers"
    params = {"api_key": TMDB_API_KEY}
    try:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=8)) as r:
            data = await r.json()
            results = data.get("results", {})
            country_data = results.get(DEFAULT_COUNTRY) or results.get("US")
            if not country_data: return ""

            lines = []
            if "flatrate" in country_data:
                names = html.escape(", ".join(p['provider_name'] for p in country_data['flatrate']))
                lines.append(f"\U0001F4FA <b>Watch on subscription:</b> {names}")
            if "rent" in country_data:
                names = html.escape(", ".join(p['provider_name'] for p in country_data['rent']))
                lines.append(f"\U0001F39F <b>Rent:</b> {names}")
            if "buy" in country_data:
                names = html.escape(", ".join(p['provider_name'] for p in country_data['buy']))
                lines.append(f"\U0001F4BE <b>Buy:</b> {names}")
            return "\n".join(lines)
    except Exception as e:
        log.warning(f"TMDB providers error: {e}")
        return ""

async def send_tmdb_card(chat, movie, session):
    """Sends a standalone card for a TMDB-only result (nothing found on
    Archive.org) - shows poster, rating, and where it can be legally
    streamed/rented/bought, with safe HTML and a caption-length guard."""
    streaming_text = await get_tmdb_streaming_providers(session, movie.get("tmdb_id"))
    stream_block = (
        f"\n\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\n{streaming_text}"
        if streaming_text else
        "\n<i>Not currently listed on legal streaming platforms.</i>"
    )
    text = (
        f"\U0001F3AC <b>{html.escape(movie['title'])}</b> ({movie.get('year', 'N/A')})\n"
        f"\u2B50 Rating: <b>{movie.get('rating', 'N/A')}/10</b>\n\n"
        f"\U0001F4DD {html.escape(truncate(movie.get('description', ''), 500))}"
        f"{stream_block}"
    )
    if len(text) > 1024 and movie.get("poster"):
        text = text[:1000] + "..."
    if movie.get("poster"):
        try:
            await chat.send_photo(photo=movie["poster"], caption=text, parse_mode="HTML")
            return
        except Exception as e:
            log.warning(f"TMDB poster send failed, falling back to text: {e}")
    await chat.send_message(text, parse_mode="HTML", disable_web_page_preview=True)

# ─── YouTube API (full movies uploaded legally by official channels) ─
async def youtube_search_full_movies(session, query, max_results=5):
    """Searches YouTube for full-length movies. videoDuration='long' only
    returns videos over 20 minutes (filters out trailers/clips at the API
    level), and we additionally require 'full movie' in the title and drop
    anything matching our junk-keyword list, so results are the real thing."""
    if not YOUTUBE_API_KEY:
        return []
    params = {
        "part": "snippet",
        "q": f"{query} full movie",
        "type": "video",
        "videoDuration": "long",
        "maxResults": max_results,
        "safeSearch": "moderate",
        "key": YOUTUBE_API_KEY,
    }
    try:
        async with session.get(YOUTUBE_SEARCH_URL, params=params, timeout=aiohttp.ClientTimeout(total=10)) as r:
            r.raise_for_status()
            data = await r.json()
    except Exception as e:
        log.error(f"YouTube search error: {e}")
        return []

    videos = []
    for item in data.get("items", []):
        snippet = item.get("snippet", {})
        title = snippet.get("title", "")
        low = title.lower()
        if "full movie" not in low and "full film" not in low:
            continue
        if any(kw in low for kw in JUNK_KEYWORDS):
            continue
        video_id = item.get("id", {}).get("videoId")
        if not video_id:
            continue
        thumbs = snippet.get("thumbnails", {})
        thumb = (thumbs.get("high") or thumbs.get("default") or {}).get("url")
        videos.append({
            "title": title,
            "video_id": video_id,
            "channel": snippet.get("channelTitle", ""),
            "thumbnail": thumb,
            "description": snippet.get("description", ""),
        })
    return videos

def format_youtube_card(video):
    title = html.escape(video["title"])
    channel = html.escape(video.get("channel", ""))
    desc = html.escape(truncate(video.get("description", ""), 200))
    lines = [f"<b>{title}</b>"]
    if channel:
        lines.append(f"Channel: {channel}")
    if desc:
        lines.append(f"\n{desc}")
    lines.append(f"\n<a href=\"https://www.youtube.com/watch?v={video['video_id']}\">Watch on YouTube</a>")
    return "\n".join(lines)

# ─── Search Functions ────────────────────────────────────────────
async def _run_search(session, q, page, rows, sort):
    params = {
        "q": q, "fl[]": "identifier,title,year,downloads,description,creator,runtime,collection",
        "sort[]": sort, "rows": rows, "page": page, "output": "json",
    }
    async with session.get(ARCHIVE_SEARCH, params=params, timeout=aiohttp.ClientTimeout(total=15)) as r:
        r.raise_for_status()
        return await r.json()

async def archive_search(session, query, page=0, rows=RESULTS_PER_PAGE, sort="downloads desc"):
    q = (
        f'({query}) AND mediatype:(movies) '
        f'AND -subject:(trailer) AND -subject:(promo) AND -subject:(teaser) '
        f'AND -subject:(cam) AND -subject:(camrip) AND -subject:(hdcam) '
        f'AND -subject:(episode) AND -subject:(ost)'
    )
    return await _run_search(session, q, page, rows, sort)

async def category_search(session, cat_key, page=0, rows=RESULTS_PER_PAGE, sort="downloads desc", search_term=None):
    cat = CATEGORIES[cat_key]
    fetch_rows = rows * 10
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
    if page_docs: return page_docs, has_more, False

    fallback_q = f'{term_clause}({cat["fallback"]}) AND mediatype:(movies)'
    page_docs, has_more = await _search_and_slice(fallback_q)
    if page_docs: return page_docs, has_more, True

    if search_term:
        plain_q = f'({search_term}) AND mediatype:(movies) AND -subject:(trailer) AND -subject:(cam)'
        page_docs, has_more = await _search_and_slice(plain_q)
        return page_docs, has_more, True

    return page_docs, has_more, True

async def enhanced_multi_search(session, query):
    """Searches Archive.org, YouTube, and TMDB concurrently. Each source's
    results are returned separately (never mixed into one list) so the
    caller can show them in priority order: Archive.org (direct downloads)
    first, then YouTube (watchable full movies), then TMDB (info + legal
    streaming pointers) only if nothing playable was found."""
    archive_task = archive_search(session, query, page=0, rows=RESULTS_PER_PAGE)
    youtube_task = youtube_search_full_movies(session, query)
    tmdb_task = tmdb_search(session, query)
    archive_data, youtube_data, tmdb_data = await asyncio.gather(
        archive_task, youtube_task, tmdb_task, return_exceptions=True)

    archive_docs = []
    if isinstance(archive_data, dict):
        archive_docs = filter_quality(clean_docs(archive_data.get("response", {}).get("docs", [])))
    youtube_videos = youtube_data if isinstance(youtube_data, list) else []
    tmdb_movie = tmdb_data if isinstance(tmdb_data, dict) and tmdb_data else None
    return archive_docs, youtube_videos, tmdb_movie

# ─── Message Formatting ──────────────────────────────────────────
def format_movie_card(doc):
    title = html.escape(str(gv(doc, "title", "Untitled")))
    year = gv(doc, "year", "")
    creator = html.escape(str(gv(doc, "creator", "")))
    downloads = get_int(doc, "downloads", 0)
    desc = html.escape(truncate(gv(doc, "description", ""), 280))
    identifier = gv(doc, "identifier", "")

    lines = [f"<b>{title}</b>"]
    meta_parts = []
    if year: meta_parts.append(f"Year: {html.escape(str(year))}")
    if creator: meta_parts.append(f"By: {creator[:60]}")
    if downloads: meta_parts.append(f"{downloads:,} downloads")
    if meta_parts: lines.append(" | ".join(meta_parts))
    if desc: lines.append(f"\n{desc}")
    lines.append(f"\n<a href=\"https://archive.org/details/{identifier}\">View on Archive.org</a>")
    return "\n".join(lines)

async def send_poster_card(chat, doc, reply_markup):
    identifier = gv(doc, "identifier", "")
    caption = format_movie_card(doc)
    if len(caption) > 1024: caption = caption[:1000] + "..."
    if identifier:
        try:
            await chat.send_photo(photo=f"{ARCHIVE_THUMB}{identifier}", caption=caption, parse_mode="HTML", reply_markup=reply_markup)
            return
        except Exception: pass
    await chat.send_message(caption, parse_mode="HTML", disable_web_page_preview=True, reply_markup=reply_markup)

async def safe_show_menu(query):
    try: await query.edit_message_text("Pick a category:", reply_markup=category_menu_keyboard())
    except Exception:
        try: await query.message.delete()
        except Exception: pass
        await query.message.chat.send_message("Pick a category:", reply_markup=category_menu_keyboard())

def build_results_keyboard(docs, query, page, total):
    buttons = []
    token = cache_query(query)
    for d in clean_docs(docs):
        title = str(gv(d, "title", "Untitled"))[:45]
        ident_token = cache_ident(gv(d, "identifier"))
        buttons.append([InlineKeyboardButton(title, callback_data=f"detail:{ident_token}")])

    nav = []
    if page > 0: nav.append(InlineKeyboardButton("Prev", callback_data=f"page:{page - 1}:{token}"))
    nav.append(InlineKeyboardButton(f"{page + 1}/{max(1, (total + RESULTS_PER_PAGE - 1) // RESULTS_PER_PAGE)}", callback_data="noop"))
    if (page + 1) * RESULTS_PER_PAGE < total: nav.append(InlineKeyboardButton("Next", callback_data=f"page:{page + 1}:{token}"))
    if nav: buttons.append(nav)
    return InlineKeyboardMarkup(buttons)

def build_category_keyboard(docs, cat_key, page, has_more, search_token=None):
    buttons = []
    for d in docs:
        title = str(gv(d, "title", "Untitled"))[:45]
        token = cache_ident(gv(d, "identifier"))
        buttons.append([InlineKeyboardButton(title, callback_data=f"detail:{token}")])

    suffix = f":{search_token}" if search_token else ""
    nav = []
    if page > 0: nav.append(InlineKeyboardButton("Prev", callback_data=f"cat:{cat_key}:{page - 1}{suffix}"))
    nav.append(InlineKeyboardButton(f"Page {page + 1}", callback_data="noop"))
    if has_more: nav.append(InlineKeyboardButton("Next", callback_data=f"cat:{cat_key}:{page + 1}{suffix}"))
    if nav: buttons.append(nav)
    return InlineKeyboardMarkup(buttons)

def category_menu_keyboard():
    buttons = []
    row = []
    for key, cat in CATEGORIES.items():
        row.append(InlineKeyboardButton(cat["label"], callback_data=f"cat:{key}:0"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row: buttons.append(row)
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

# ─── Command Handlers ────────────────────────────────────────────
async def cmd_start(update, ctx):
    await update.message.reply_text(
        "<b>Welcome to the High-Quality Movie Bot!</b>\n\n"
        "Real, full-length content only - no cams, no trailers, no junk.\n"
        "Hindi-audio results are shown first where available.\n\n"
        "Pick a category below, or use /find to search by title.",
        parse_mode="HTML", reply_markup=category_menu_keyboard())

async def cmd_help(update, ctx):
    await update.message.reply_text(
        "<b>Bot Help</b>\n\n"
        "Categories: Bollywood, Hollywood, South, K-Drama, Anime.\n"
        "Hindi-audio content is tried first in every category.\n\n"
        "<b>Commands:</b>\n"
        "- /find &lt;title&gt; - Search by title\n"
        "- /bollywood, /hollywood, /south, /kdrama, /anime - Browse a category\n"
        "- /hollywood &lt;title&gt; - Search within a category\n"
        "- /random - Get a random pick\n"
        "- /popular - Most-downloaded titles\n\n"
        "/find also automatically checks YouTube and TMDB if nothing is found on Archive.org.", parse_mode="HTML")

async def cmd_about(update, ctx):
    await update.message.reply_text(
        "<b>High-Quality Movie Bot</b>\n\n"
        "Powered by the Internet Archive, with TMDB as a fallback for legal streaming info. Strictly filters out CAM quality and junk files.",
        parse_mode="HTML", disable_web_page_preview=True)

async def cmd_find(update, ctx):
    if not ctx.args:
        await update.message.reply_text("Usage: <code>/find &lt;title&gt;</code>\nExample: <code>/find your name</code>", parse_mode="HTML")
        return
    query = " ".join(ctx.args)
    msg = await update.message.reply_text(f"\U0001F50D Searching for \u201c{html.escape(query)}\u201d...")
    try:
        async with aiohttp.ClientSession() as session:
            docs, youtube_videos, tmdb_movie = await enhanced_multi_search(session, query)
            if docs:
                keyboard = build_results_keyboard(docs, query, 0, len(docs))
                text = render_results_text(f"Results for \u201c{html.escape(query)}\u201d", docs)
                await msg.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
            elif youtube_videos:
                buttons = [[InlineKeyboardButton(v["title"][:45], url=f"https://www.youtube.com/watch?v={v['video_id']}")] for v in youtube_videos]
                text = f"<b>Found on YouTube for \u201c{html.escape(query)}\u201d</b>\n\nTap to watch:"
                await msg.edit_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(buttons))
            elif tmdb_movie:
                await msg.delete()
                await send_tmdb_card(update.effective_chat, tmdb_movie, session)
            else:
                await msg.edit_text(f"No matches for \u201c{html.escape(query)}\u201d.\nTry different keywords.")
    except Exception as e:
        log.error(f"Search error: {e}")
        try:
            await msg.edit_text("Search failed. Please try again in a moment.")
        except Exception:
            pass

async def on_text(update, ctx):
    text = (update.message.text or "").strip()
    if not text: return
    ctx.args = text.split()
    await cmd_find(update, ctx)

async def _run_category(update_or_query, cat_key, page=0, edit=False, search_term=None):
    cat = CATEGORIES.get(cat_key)
    if not cat: return
    try:
        async with aiohttp.ClientSession() as session:
            docs, has_more, used_fallback = await category_search(session, cat_key, page=page, rows=RESULTS_PER_PAGE, search_term=search_term)
    except Exception as e:
        log.error(f"Category error ({cat_key}): {e}")
        text = "Could not fetch this category right now. Please try again."
        if edit: await update_or_query.edit_message_text(text)
        else: await update_or_query.edit_text(text)
        return

    if not docs:
        base = f"No {cat['label']} titles found"
        text = f'{base} for "{html.escape(search_term)}".' if search_term else f"{base} right now."
        if edit: await update_or_query.edit_message_text(text)
        else: await update_or_query.edit_text(text)
        return

    try:
        search_token = cache_query(search_term) if search_term else None
        keyboard = build_category_keyboard(docs, cat_key, page, has_more, search_token=search_token)
        header = cat["label"]
        if search_term: header += f' - "{html.escape(search_term)}"'
        if used_fallback: header += " (showing original language)"
        text = render_results_text(header, docs, page)
        if edit: await update_or_query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
        else: await update_or_query.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
    except Exception as e:
        log.error(f"Category render error ({cat_key}): {e}")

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
            docs = filter_quality(clean_docs(data.get("response", {}).get("docs", [])))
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
    try: await msg.delete()
    except Exception: pass
    await send_poster_card(update.effective_chat, doc, keyboard)

async def cmd_popular(update, ctx):
    msg = await update.message.reply_text("Fetching popular titles...")
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, "*:*", page=0, rows=RESULTS_PER_PAGE, sort="downloads desc")
            docs = filter_quality(clean_docs(data.get("response", {}).get("docs", [])))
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

# ─── Callback Query Handler ──────────────────────────────────────
async def on_callback(update, ctx):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "noop": return

    if data == "random":
        try:
            async with aiohttp.ClientSession() as session:
                result = await archive_search(session, "*:*", page=0, rows=1, sort="random")
                docs = filter_quality(clean_docs(result.get("response", {}).get("docs", [])))
        except Exception:
            await query.edit_message_text("Could not fetch a random pick.")
            return
        if not docs: return
        doc = docs[0]
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("Watch / Download", callback_data=f"detail:{cache_ident(gv(doc, 'identifier'))}"),
            InlineKeyboardButton("Another", callback_data="random"),
        ]])
        try: await query.message.delete()
        except Exception: pass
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
        if len(parts) < 3: return
        try: page = int(parts[1])
        except ValueError: return
        token = parts[2]
        search_query = lookup_query(token)
        if not search_query:
            await query.edit_message_text("Search expired. Please run the command again.")
            return
        try:
            async with aiohttp.ClientSession() as session:
                result = await archive_search(session, search_query, page=page, rows=RESULTS_PER_PAGE)
                docs = filter_quality(clean_docs(result.get("response", {}).get("docs", [])))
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
        if year: meta_parts.append(f"Year: {html.escape(str(year))}")
        if runtime: meta_parts.append(f"Runtime: {html.escape(str(runtime))}")
        if creator: meta_parts.append(f"By: {creator[:60]}")
        if meta_parts: lines.append(" | ".join(meta_parts))
        if desc: lines.append(f"\n{desc}")
        lines.append(f"\n<a href=\"https://archive.org/details/{identifier}\">Full page on Archive.org</a>")

        mp4s = find_mp4_files(meta)
        buttons = []
        if mp4s:
            top = mp4s[0]
            url = f"https://archive.org/download/{identifier}/{top['name']}"
            buttons.append([InlineKeyboardButton(f"Best quality ({top['size']})", url=url)])
            if len(mp4s) > 1:
                second = mp4s[1]
                url2 = f"https://archive.org/download/{identifier}/{second['name']}"
                buttons.append([InlineKeyboardButton(f"Alt quality ({second['size']})", url=url2)])
        buttons.append([InlineKeyboardButton("Stream on Archive.org", url=f"https://archive.org/details/{identifier}")])
        buttons.append([InlineKeyboardButton("Back to menu", callback_data="menu")])

        caption = "\n".join(lines)
        reply_markup = InlineKeyboardMarkup(buttons)
        if len(caption) > 1024: caption = caption[:1000] + "..."
        try:
            await query.message.chat.send_photo(photo=f"{ARCHIVE_THUMB}{identifier}", caption=caption, parse_mode="HTML", reply_markup=reply_markup)
            try: await query.message.delete()
            except Exception: pass
        except Exception as e:
            log.warning(f"Poster send failed for {identifier}, falling back to text: {e}")
            await query.edit_message_text("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True, reply_markup=reply_markup)
        return

    if data == "menu":
        await safe_show_menu(query)
        return

# ─── Inline Query Handler ────────────────────────────────────────
async def on_inline(update, ctx):
    inline_query = update.inline_query
    query_text = inline_query.query.strip()
    if len(query_text) < 2:
        await inline_query.answer([], cache_time=5)
        return
    try:
        async with aiohttp.ClientSession() as session:
            data = await archive_search(session, query_text, page=0, rows=RESULTS_PER_PAGE)
            docs = filter_quality(clean_docs(data.get("response", {}).get("docs", [])))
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
            "type": "article", "id": ident,
            "title": title + (f" ({year})" if year else ""),
            "description": desc or "Public-domain content on Archive.org",
            "thumb_url": f"{ARCHIVE_THUMB}{ident}",
            "input_message_content": InputTextMessageContent(format_movie_card(d), parse_mode="HTML", disable_web_page_preview=False),
            "reply_markup": InlineKeyboardMarkup([[InlineKeyboardButton("Watch / Download", url=f"https://archive.org/details/{ident}")]]),
        })
    await inline_query.answer(results, cache_time=30)

# ─── Error Handler & Init ────────────────────────────────────────
async def on_error(update, ctx):
    log.error(f"Exception: {ctx.error}", exc_info=True)
    if update and getattr(update, "effective_message", None):
        try: await update.effective_message.reply_text("Something went wrong. Please try again.")
        except Exception: pass

async def post_init(app):
    commands = [
        BotCommand("start", "Show category menu"),
        BotCommand("find", "Search by title"),
        BotCommand("bollywood", "Browse / Search Bollywood"),
        BotCommand("hollywood", "Browse / Search Hollywood"),
        BotCommand("south", "Browse / Search South"),
        BotCommand("kdrama", "Browse / Search K-Drama"),
        BotCommand("anime", "Browse / Search Anime"),
        BotCommand("random", "Get a random pick"),
        BotCommand("popular", "Most-downloaded titles"),
        BotCommand("help", "How to use this bot"),
        BotCommand("about", "About this bot"),
    ]
    try:
        await app.bot.set_my_commands(commands)
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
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

    log.info("Enhanced Movie Bot starting (polling)...")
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
