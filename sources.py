"""Online video lookup and metadata. Store URLs, never download media."""

import asyncio
import html
import logging
import os
import re
import unicodedata
from itertools import zip_longest
from urllib.parse import quote

import aiohttp

TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY", "")
YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
TMDB_BASE_URL = "https://api.themoviedb.org/3"
POSTER_BASE_URL = "https://image.tmdb.org/t/p/w500"
ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
ARCHIVE_META = "https://archive.org/metadata/"
ARCHIVE_THUMB = "https://archive.org/services/img/"
DEFAULT_COUNTRY = "IN"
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


def gv(d, key, default=""):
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


MOVIE_MIN = 90 * 60
YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"


def runtime_seconds(val):
    """Seconds, m:ss, h:mm:ss, ISO 8601, or explicitly labelled h/m/s."""
    raw = str(val).strip().lower()
    if re.fullmatch(r"\d{1,7}(?:\.\d+)?", raw):
        return int(float(raw))
    clock = re.fullmatch(r"(?:(\d{1,3}):)?(\d{1,4}):([0-5]\d)(?:\.\d+)?", raw)
    if clock:
        h, m, sec = clock.groups()
        if h and int(m) > 59:
            return None
        return int(h or 0) * 3600 + int(m) * 60 + int(sec)
    iso = re.fullmatch(
        r"pt(?:(\d{1,3})h)?(?:(\d{1,5})m)?(?:(\d{1,7})(?:\.\d+)?s)?", raw
    )
    units = iso or re.fullmatch(
        r"(?:(\d{1,3})\s*h(?:ours?|rs?)?\s*)?(?:(\d{1,5})\s*m(?:in(?:ute)?s?)?\s*)?(?:(\d{1,7})\s*s(?:ec(?:ond)?s?)?)?",
        raw,
    )
    if units and any(units.groups()):
        h, m, sec = units.groups()
        return int(h or 0) * 3600 + int(m or 0) * 60 + int(sec or 0)
    return None


def movie_time(seconds):
    hours, mins = divmod(seconds // 60, 60)
    return f"{hours}h {mins:02d}m"


async def fill_lengths(rows, lookup):
    """Limit per-search enrichment work and isolate slow or unavailable records."""
    gate = asyncio.Semaphore(4)

    async def load(row):
        try:
            async with gate:
                async with asyncio.timeout(3):
                    row["seconds"] = await lookup(row["ref"])
        except (
            TimeoutError,
            aiohttp.ClientError,
            ValueError,
            TypeError,
            AttributeError,
            OSError,
        ):
            pass

    async with asyncio.TaskGroup() as group:
        for row in [r for r in rows if r.get("seconds") is None][:12]:
            group.create_task(load(row))
    return [row for row in rows if movie_ok(row)]


def truncate(text, limit=300):
    if not text:
        return ""
    text = str(text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + "..." if len(text) > limit else text


# Key, menu label, search terms used in addition to a user's title.
TYPES = {
    "all": ("All videos", ""),
    "movies": ("Movies · 90 min+", "full movie"),
    "shows": ("TV & web series", "TV series"),
    "episodes": ("Episodes", "episode"),
    "shorts": ("Shorts & clips", "shorts"),
    "trailers": ("Trailers", "official trailer"),
    "docs": ("Documentaries", "documentary"),
    "sports": ("Sports", "sports highlights"),
    "cartoons": ("Cartoons", "cartoon"),
    "learn": ("Tutorials", "tutorial"),
    "vlogs": ("Vlogs", "vlog"),
    "news": ("News", "news"),
    "comedy": ("Comedy", "comedy"),
    "gaming": ("Gaming", "gaming"),
    "interviews": ("Interviews", "interview"),
    "podcasts": ("Video podcasts", "video podcast"),
    "reality": ("Reality shows", "reality show"),
    "travel": ("Travel", "travel"),
    "food": ("Food & cooking", "cooking"),
    **{k: (v["label"], v["label"]) for k, v in CATEGORIES.items()},
}
TAGS = {
    "movies": (
        "movie",
        "movies",
        "film",
        "cinema",
        "feature film",
        "फिल्म",
        "फ़िल्म",
        "मूवी",
    ),
    "shows": (
        "shows",
        "सीरीज",
        "सीरीज़",
        "धारावाहिक",
        "show",
        "sitcom",
        "webseries",
        "web series",
        "series",
        "tv",
        "serial",
        "season",
        "episode",
        "episodes",
        "kdrama",
    ),
    "episodes": ("episode", "episodes", "ep", "एपिसोड"),
    "shorts": (
        "short",
        "shorts",
        "clip",
        "clips",
        "reel",
        "reels",
        "teaser",
        "short film",
    ),
    "trailers": ("trailer", "trailers", "teaser"),
    "docs": ("documentary", "documentaries", "docuseries", "docs"),
    "sports": ("sports", "sport", "cricket", "football", "highlights", "ipl"),
    "cartoons": ("cartoon", "cartoons", "animation"),
    "learn": (
        "tutorial",
        "tutorials",
        "education",
        "learning",
        "lesson",
        "learn",
        "how to",
    ),
    "vlogs": ("vlog", "vlogs"),
    "news": ("news", "current affairs"),
    "comedy": ("comedy", "standup", "stand up", "funny"),
    "gaming": ("gaming", "gameplay", "games"),
    "interviews": ("interview", "interviews"),
    "podcasts": ("podcast", "podcasts"),
    "reality": ("reality", "reality show"),
    "travel": ("travel", "trip", "tour", "tourism"),
    "food": ("food", "cooking", "recipe", "recipes"),
    "bollywood": ("bollywood", "hindi film", "hindi movie"),
    "hollywood": ("hollywood", "english movie"),
    "south": ("south", "telugu", "tamil", "malayalam", "kannada"),
    "anime": ("anime",),
    "kdrama": ("kdrama", "k drama", "korean drama", "korean series"),
}
EP = re.compile(
    r"(?<![a-z0-9])(?:season|s)\s*0*(\d{1,3})[ ._-]*(?:episode|ep|e)\s*0*(\d{1,4})(?!\d)",
    re.IGNORECASE,
)
BAD_MOVIE = re.compile(
    r"\b(?:trailers?|teasers?|episodes?|reviews?|clips?|short film|shorts|interviews?|behind the scenes|highlights|s\d+e\d+|cam|camrip|hdcam|ts|tsrip|predvd|dvdscr|r5|tc|telecine)\b",
    re.IGNORECASE,
)


def movie_title(title):
    return not (BAD_MOVIE.search(str(title).replace("_", " ")) or EP.search(str(title)))


def movie_ok(row):
    seconds = row.get("seconds")
    return (
        isinstance(seconds, int)
        and seconds >= MOVIE_MIN
        and row.get("kind") != "Series"
        and movie_title(row["title"])
    )


def normalize(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    value = EP.sub(lambda m: f" s{int(m[1]):02}e{int(m[2]):02} ", value)
    return " ".join(
        "".join(
            c if unicodedata.category(c)[0] in "LNM" else " " for c in value
        ).split()
    )


def matches_type(text, key):
    if key == "all":
        return True
    if key in ("episodes", "shows") and re.search(r"\b(?:s\d+e\d+|ep\d+)\b", text):
        return True
    return any(" " + tag + " " in " " + text + " " for tag in TAGS[key])


def item(source, ref, title, **fields):
    return dict(
        source=source,
        ref=str(ref),
        title=truncate(str(title or "Untitled"), 150),
        **fields,
    )


async def fetch(session, url, **params):
    async with session.get(
        url, params=params, timeout=aiohttp.ClientTimeout(total=9)
    ) as r:
        r.raise_for_status()
        return await r.json(content_type=None)


def archive_clause(key):
    if key == "all":
        return ""
    if key in CATEGORIES:
        return CATEGORIES[key]["fallback"]
    words = " OR ".join('"' + w + '"' for w in TAGS[key])
    extra = " OR collection:feature_films" if key == "movies" else ""
    return f"(title:({words}) OR subject:({words}){extra})"


async def archive(session, key, query, popular=False):
    term = normalize(query)
    conditions = ["mediatype:movies"]
    if term:
        conditions.append(f'(title:"{term}" OR subject:"{term}")')
    cat = archive_clause(key)
    if cat and not (key in ("episodes", "shows") and EP.search(query)):
        conditions.append(cat)
    params = {
        "fl[]": [
            "identifier",
            "title",
            "year",
            "downloads",
            "description",
            "creator",
            "runtime",
            "language",
            "subject",
        ],
        "rows": 50,
        "page": 1,
        "output": "json",
    }
    if popular or not term:
        params["sort[]"] = "downloads desc"
    q = " AND ".join(conditions)
    if key in CATEGORIES:
        preferred = " AND ".join([*conditions[:-1], CATEGORIES[key]["hindi"]])
        data = await fetch(session, ARCHIVE_SEARCH, q=preferred, **params)
        if not data.get("response", {}).get("docs"):
            data = await fetch(session, ARCHIVE_SEARCH, q=q, **params)
    else:
        data = await fetch(session, ARCHIVE_SEARCH, q=q, **params)
    results = []
    for d in data.get("response", {}).get("docs", []):
        ident = gv(d, "identifier")
        title = str(gv(d, "title"))
        if not ident or not title:
            continue
        if key == "movies" and not movie_title(title):
            continue
        path = quote(str(ident), safe="")
        language = normalize(
            str(d.get("language", "")) + " " + title + " " + str(d.get("subject", ""))
        )
        results.append(
            item(
                "Archive",
                ident,
                title,
                year=str(gv(d, "year")),
                seconds=runtime_seconds(gv(d, "runtime")) if key == "movies" else None,
                info=truncate(gv(d, "description"), 390),
                url="https://archive.org/details/" + path,
                poster=ARCHIVE_THUMB + path,
                hindi=bool(re.search(r"\b(?:hi|hin|hindi|हिन्दी|हिंदी)\b", language)),
            )
        )
    if key != "all" and not popular:
        results.sort(key=lambda x: not x["hindi"])
    if key == "movies":

        async def length(ident):
            data = await fetch(session, ARCHIVE_META + quote(ident, safe=""))
            files = archive_files(data)
            if not files:
                return None
            lengths = [
                runtime_seconds(f.get("length"))
                for f in files
                if movie_title(f["name"])
            ]
            known = [duration for duration in lengths if duration is not None]
            if known:
                return max(known)
            return (
                runtime_seconds(gv(data.get("metadata", {}), "runtime"))
                if len(files) == 1 and movie_title(files[0]["name"])
                else None
            )

        results = await fill_lengths(results, length)
    return results[:25]


def archive_files(data):
    if data.get("is_dark") or data.get("metadata", {}).get(
        "access-restricted-item"
    ) in ("true", "1", True):
        return []
    files = [
        f
        for f in data.get("files", [])
        if not f.get("private")
        and str(f.get("name", ""))
        .lower()
        .endswith((".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".ogv"))
    ]
    return files


async def archive_links(session, ident, movies=False):
    path = quote(ident, safe="")
    data = await fetch(session, ARCHIVE_META + path)
    files = archive_files(data)
    if movies:
        files = [
            f
            for f in files
            if movie_title(f["name"])
            and (runtime_seconds(f.get("length")) or 0) >= MOVIE_MIN
        ]
    files.sort(key=lambda f: get_int(f, "size"), reverse=True)
    links = []
    for f in files[:2]:
        name = f["name"]
        size = get_int(f, "size") / 1048576
        label = name.split(".")[-1].upper() + (f" · {size:.1f} MB" if size else "")
        links.append(
            (
                label,
                "https://archive.org/download/" + path + "/" + quote(name, safe="/"),
            )
        )
    return links


async def youtube(session, key, query):
    term = " ".join(filter(None, [query, TYPES[key][1]])) or "popular videos India"
    params = {
        "part": "snippet",
        "q": term,
        "type": "video",
        "maxResults": 15,
        "safeSearch": "moderate",
        "regionCode": "IN",
        "relevanceLanguage": "hi",
        "key": YOUTUBE_API_KEY,
    }
    if key == "movies":
        params["videoDuration"] = "long"
    if key == "shorts":
        params["videoDuration"] = "short"
    data = await fetch(session, YOUTUBE_SEARCH_URL, **params)
    results = []
    for v in data.get("items", []):
        vid = v.get("id", {}).get("videoId")
        s = v.get("snippet", {})
        title = html.unescape(s.get("title", ""))
        if not vid or (key == "movies" and not movie_title(title)):
            continue
        results.append(
            item(
                "YouTube",
                vid,
                title,
                info=html.unescape(
                    s.get("channelTitle", "") + "\n" + s.get("description", "")
                ),
                url="https://www.youtube.com/watch?v=" + quote(vid, safe=""),
                poster=(s.get("thumbnails", {}).get("high") or {}).get("url"),
            )
        )
    if key == "movies" and results:
        data = await fetch(
            session,
            YOUTUBE_VIDEOS_URL,
            part="contentDetails",
            id=",".join(r["ref"] for r in results),
            key=YOUTUBE_API_KEY,
        )
        durations = {
            v.get("id"): runtime_seconds(
                (v.get("contentDetails") or {}).get("duration")
            )
            for v in data.get("items", [])
        }
        for row in results:
            row["seconds"] = durations.get(row["ref"])
        results = [row for row in results if movie_ok(row)]
    return results


async def tmdb(session, path, **params):
    return await fetch(
        session, TMDB_BASE_URL + "/" + path, api_key=TMDB_API_KEY, **params
    )


async def catalog(session, key, query):
    kind = {"movies": "movie", "shows": "tv", "episodes": "tv", "all": "multi"}[key]
    match = EP.search(query)
    title = EP.sub(" ", query).strip()
    if match and key == "movies":
        return []
    if match:
        kind = "tv"
    if title:
        data = await tmdb(session, "search/" + kind, query=title, include_adult="false")
    else:
        data = await tmdb(
            session, "trending/" + ("all" if kind == "multi" else kind) + "/week"
        )
    results = []
    for d in data.get("results", []):
        typ = d.get("media_type", kind)
        if typ not in ("movie", "tv") or not d.get("id") or d.get("adult"):
            continue
        path = f"{typ}/{d['id']}"
        name = d.get("title") or d.get("name")
        if key == "movies" and (typ != "movie" or not movie_title(name)):
            continue
        year = (d.get("release_date") or d.get("first_air_date") or "")[:4]
        label = "Series" if typ == "tv" else "Film"
        results.append(
            item(
                "TMDB",
                path,
                name,
                kind=label,
                seconds=(
                    60 * get_int(d, "runtime")
                    if key == "movies" and get_int(d, "runtime") > 0
                    else None
                ),
                year=year,
                info=d.get("overview") or "",
                rating=d.get("vote_average"),
                url="https://www.themoviedb.org/" + path,
                poster=(
                    POSTER_BASE_URL + d["poster_path"] if d.get("poster_path") else ""
                ),
                target=[int(match[1]), int(match[2])] if match else None,
            )
        )
    if key == "movies":

        async def length(path):
            info = await tmdb(session, path)
            return 60 * get_int(info, "runtime")

        results = await fill_lengths(results, length)
    return results[:12]


async def providers(session, path):
    data = await tmdb(session, path + "/watch/providers")
    india = data.get("results", {}).get(DEFAULT_COUNTRY, {})
    lines = []
    for key, label in [
        ("flatrate", "Subscription"),
        ("free", "Free"),
        ("ads", "With ads"),
        ("rent", "Rent"),
        ("buy", "Buy"),
    ]:
        names = [
            p["provider_name"] for p in india.get(key, []) if p.get("provider_name")
        ]
        if names:
            lines.append(label + " · " + ", ".join(names[:6]))
    return (
        "India · JustWatch\n" + "\n".join(lines) if lines else "No India listing found."
    ), india.get("link")


async def online(session, key, query, popular=False):
    jobs = {"Archive": archive(session, key, query, popular)}
    if not popular and YOUTUBE_API_KEY:
        jobs["YouTube"] = youtube(session, key, query)
    if not popular and TMDB_API_KEY and key in ("all", "movies", "episodes", "shows"):
        jobs["TMDB"] = catalog(session, key, query)
    values = await asyncio.gather(*jobs.values(), return_exceptions=True)
    sources = []
    failed = []
    for name, value in zip(jobs, values):
        if isinstance(value, Exception):
            logging.getLogger(__name__).warning(
                "%s lookup failed (%s)", name, type(value).__name__
            )
            failed.append(name)
        else:
            sources.append(value)
    return [v for row in zip_longest(*sources) for v in row if v], failed
