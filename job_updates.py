"""Public recruitment facts only. No channel history, private messages or user identifiers."""

import asyncio
import json
import logging
import re
import sqlite3
import time
from dataclasses import replace
from datetime import date
from urllib.parse import urljoin

from telegram import MessageOriginChannel

import sarkari as sr
import openings
import vacancies as v

HANDLE = "sarkariresulinfo"
PUBLISHER = "SarkariExam"
TYPES = {
    "results": "Results",
    "admit": "Admit cards",
    "keys": "Answer keys",
    "exams": "Exam notices",
}
PATTERNS = {
    "keys": r"answer ?keys?|response sheets?|उत्तर कुंजी",
    "results": r"results?|merit list|cut off|score cards?|marks|परिणाम",
    "admit": r"admit cards?|call letters?|hall tickets?|प्रवेश पत्र",
    "exams": r"exam(?:ination)? (?:dates?|time table|city|schedule)|interview (?:dates?|schedule)|document verification|test dates?|exam centres?|time table",
}
LOG = logging.getLogger(__name__)
DAY = 86400
INTERVAL = 900


def setup(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS fb_notices(
            provider TEXT,kind TEXT,url TEXT,title TEXT,region TEXT,
            opened TEXT,deadline TEXT,posted TEXT,facts TEXT,seen INTEGER,
            PRIMARY KEY(provider,kind,url))""")
        db.execute("""CREATE TABLE IF NOT EXISTS fb_job_details(
            url TEXT PRIMARY KEY, facts TEXT,opened TEXT,deadline TEXT,seen INTEGER)""")
        prune(db)


def prune(db):
    now = int(time.time())
    db.execute(
        "DELETE FROM fb_notices WHERE seen < ? OR (provider=? AND seen < ?)",
        (now - 14 * DAY, sr.NAME, now - DAY),
    )
    db.execute("DELETE FROM fb_job_details WHERE seen < ?", (now - DAY,))
    for table in ("fb_notices", "fb_job_details"):
        db.execute(
            f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} ORDER BY seen DESC,rowid DESC LIMIT -1 OFFSET 800)"
        )


def kind_for(title):
    norm = v.normalize(title)
    for name, pat in PATTERNS.items():
        if re.search(r"\b(?:" + pat + r")\b", norm):
            return name
    if (
        not sr.EXCLUDE.search(title)
        and not v.CLOSED.search(title)
        and re.search(
            r"\b(?:apply online|online form|recruitment|vacanc(?:ies|y)|bharti|apprentice|भर्ती)\b",
            norm,
        )
    ):
        return "job"
    return ""


def canonical(link):
    link = link.strip().rstrip("/.,)")
    if not sr.ARTICLE.fullmatch(link) or link == sr.INDEX.rstrip("/"):
        return ""
    return link + "/"


# Only standalone labelled facts from a supported channel, never entire captions.
CAPTION_KEYS = {
    "Qualifications": r"(?:education(?:al)? )?(?:eligibility(?: criteria)?|qualifications?|education)",
    "Age limit": r"(?:(?:minimum|maximum|min|max) )?age(?: limits?)?",
    "Application fees": r"(?:(?:application|exam|examination) )?fees?(?: \([^)]{1,42}\))?",
    "Salary": r"salary|pay scale|stipend",
    "Selection": r"selection(?: process| mode)?|mode of selection",
    "Advertisement": r"(?:advt\.?|advertisement)(?: no\.?)?",
    "Vacancy breakdown": r"(?:post|category)[ -]wise vacanc(?:y|ies)|post name",
    "Dates": r"(?:fee payment (?:last )?date|last date for fee payment|correction (?:date|window))",
}


def caption_facts(rows):
    facts = {}
    for line in rows:
        line = re.sub(r"^[^\w]+", "", line).strip("* ")
        if len(line) > 350 or re.search(
            r"(?i)@|#|://|www\.|\w+\.(?:com|in|me|org|net|cm)\b|\d{9}|join |follow |click |whatsapp|telegram|instagram|subscribe|[\u202a-\u202e\u2066-\u2069]",
            line,
        ):
            continue
        for key, pattern in CAPTION_KEYS.items():
            match = re.fullmatch(r"(" + pattern + r")\s*[:：–-]\s*(.+)", line, re.I)
            if not match:
                continue
            label, value = match.groups()
            value = value.strip("* ")
            if not value:
                break
            if key == "Dates" or "(" in label or re.match(r"(?i)(min|max)", label):
                value = label + " · " + value
            old = facts.get(key, "")
            if len(old) + len(value) < 680 and value not in old.splitlines():
                facts[key] = (old + "\n" + value).strip()
            break
    return facts


def post(text, links, posted):
    """Accept only a classified title and a same-site article. Never store the caption."""
    rows = [v.clean(line).strip("*_ ") for line in text.splitlines() if line.strip()]
    links = [
        *links,
        *re.findall(
            r"https://sarkariresult\.com\.cm/[a-zA-Z0-9-]+/?(?=[\s)*]|$)", text
        ),
    ]
    url = next((u for val in links if (u := canonical(val))), None)
    if not url or re.search(
        r"(?i)\b(?:yojana|scheme|scholarship|deled|up\s*tet|htet|ctet)\b",
        " ".join(rows[:3]),
    ):
        return None
    for line in rows[:4]:
        title = re.sub(r"^[^\w]+|[^\w)]+$", "", line).strip()
        if (
            re.match(
                r"(?i)^(?:apply online|start date|last date|click here|exam date|total posts?)\b",
                title,
            )
            or len(title) < 9
            or len(title) > 200
            or re.search(
                r"[@#]|https?:|www\.|sarkariresult|join us|click here",
                line,
                re.IGNORECASE,
            )
        ):
            continue
        kind = kind_for(title)
        if kind:
            break
        if (
            "mppsc" in v.normalize(title).split()
            and "mppsc-pre-" in url
            and not sr.EXCLUDE.search(title)
            and not v.CLOSED.search(title)
        ):
            kind = "job"
            break
    else:
        return None
    fields = caption_facts(rows) if kind == "job" else {}
    start = end = None
    for line in rows:
        count = re.search(
            r"(?i)\b(?:total(?: no\.? of)?(?: posts?| vacanc(?:y|ies))?|vacancies|no\.? of posts?)\s*[:：–-]?\s*([1-9][0-9,]{0,8})\b",
            line,
        )
        if count and not re.search(r"(?i)total (?:fee|marks|salary)", line):
            fields["Total posts"] = count[1].rstrip(",")
        if re.search(r"(?i)fee|correction|refund|payment|objection", line):
            continue
        day = v.parse_date(line)
        if not day:
            continue
        if re.search("last date|closing date", line, re.IGNORECASE) and not re.search(
            r"fee|correction", line, re.IGNORECASE
        ):
            end = day
        elif re.search("start date|opening date", line, re.IGNORECASE):
            start = day
        elif re.search("exam date", line, re.IGNORECASE):
            fields["Exam date"] = day.strftime("%d %b %Y")
    if start and end and start > end:
        return None
    return v.Job(
        PUBLISHER,
        title,
        region(title),
        govt=True,
        start=start,
        end=end if kind == "job" else None,
        posted=posted,
        fields=fields,
        detail_url=url,
        kind=kind,
    )


def region(title):
    return (
        "Bihar"
        if re.search(r"\b(?:bihar|bpsc|bssc|btsc|bpssc|csbc)\b", v.normalize(title))
        else ""
    )


def headlines(html):
    rows = {}
    for a in sr.soup(html).select("a[href]"):
        title = v.clean(a.get_text(" ", strip=True))
        kind = kind_for(title)
        if (
            not 10 <= len(title) <= 200
            or kind not in TYPES
            or re.search(r"[@#]|https?:|www\.", title, re.IGNORECASE)
        ):
            continue
        try:
            url = canonical(urljoin(sr.HOME, a["href"]))
        except ValueError:
            continue
        if url:
            rows.setdefault(
                (kind, url),
                v.Job(
                    sr.NAME, title, region(title), govt=True, detail_url=url, kind=kind
                ),
            )
    return list(rows.values())


def save(db, jobs):
    now = int(time.time())
    with db:
        for j in reversed(jobs):
            url = canonical(j.detail_url)
            if not url or j.reference_date or j.cached:
                continue
            fields = {**j.fields}
            if j.upcoming:
                fields["pending"] = True
            db.execute(
                """INSERT OR REPLACE INTO fb_notices VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    j.employer,
                    j.kind,
                    url,
                    j.title,
                    j.location,
                    iso(j.start),
                    iso(j.end),
                    iso(j.posted),
                    json.dumps(fields),
                    now,
                ),
            )
        prune(db)


def iso(dt):
    return dt.isoformat() if dt else None


def day(raw):
    return date.fromisoformat(raw) if raw else None


def stored(db, kind):
    now = time.time()
    result = []
    for who, url, title, place, start, end, posted, fields, seen in db.execute(
        "SELECT provider,url,title,region,opened,deadline,posted,facts,seen FROM fb_notices WHERE kind=? AND seen>=? ORDER BY seen DESC,rowid DESC",
        (kind, now - 14 * DAY),
    ):
        if who == sr.NAME and now - seen > DAY:
            continue
        if who == PUBLISHER and posted and (v.today() - day(posted)).days > 14:
            continue
        data = json.loads(fields)
        upcoming = data.pop("pending", False)
        result.append(
            v.Job(
                who,
                title,
                place,
                start=day(start),
                end=day(end),
                posted=day(posted),
                fields=data,
                detail_url=url,
                govt=True,
                kind=kind,
                upcoming=upcoming,
                cached=who == sr.NAME and now - seen > 2 * INTERVAL,
            )
        )
    return result


def remember(db, j):
    if (
        db is None
        or not j.sections
        or j.cached
        or j.reference_date
        or not canonical(j.detail_url)
    ):
        return
    facts = json.dumps(j.sections)
    if len(facts) > 60000:
        return
    with db:
        db.execute(
            "INSERT OR REPLACE INTO fb_job_details VALUES(?,?,?,?,?)",
            (
                canonical(j.detail_url),
                facts,
                iso(j.start),
                iso(j.end),
                int(time.time()),
            ),
        )
        if j.end:
            db.execute(
                "UPDATE fb_notices SET deadline=? WHERE url=? AND kind='job'",
                (iso(j.end), canonical(j.detail_url)),
            )
        prune(db)


def restore(db, j):
    if db is None:
        return False
    row = db.execute(
        "SELECT facts,opened,deadline FROM fb_job_details WHERE url=? AND seen>=?",
        (canonical(j.detail_url), time.time() - DAY),
    ).fetchone()
    if not row:
        return False
    j.sections = json.loads(row[0])
    j.start = day(row[1]) or j.start
    j.end = day(row[2]) or j.end
    j.cached = True
    j.apply = ""
    return True


async def sync(session, db, cache):
    # Only public website indexes. Never request Telegram history or follow arbitrary URLs.
    async def load(url):
        try:
            body = await sr.page(session, url)
            if url == sr.INDEX:
                return await asyncio.to_thread(sr.listings, body)
            events = await asyncio.to_thread(headlines, body)
            try:
                return events + await asyncio.to_thread(sr.listings, body)
            except ValueError:
                return events
        except sr.SOURCE_ERRORS as exc:
            LOG.warning("Notice index %s unavailable (%s)", url, type(exc).__name__)
            return []

    main, home = await asyncio.gather(load(sr.INDEX), load(sr.HOME))
    unique = {}
    for row in main + home:
        if row.kind == "job" and kind_for(row.title) != "job":
            continue
        unique.setdefault((row.kind, canonical(row.detail_url)), row)
    rows = list(unique.values())
    save(db, rows)
    jobs = [row for row in rows if row.kind == "job"]
    if jobs:
        cache[("vacancy", sr.NAME)] = (time.monotonic() + v.TTL, jobs)
    cache["sync_time"] = time.monotonic()
    cache["sync_failed"] = not bool(rows)
    import monitor
    monitor.stamp(cache.get("watch",{}),"Sarkari sync",f"{len(rows)} notices",bool(rows))
    return len(rows)


async def loop(data):
    while True:
        started = time.monotonic()
        try:
            await sync(data["session"], data["db"], data["feed_cache"])
            await openings.current(data["session"], data["feed_cache"],
                                   stored(data["db"], "job"), background=True)
        except (OSError, ValueError, sqlite3.Error, RuntimeError) as exc:
            LOG.warning("Job refresh skipped (%s)", type(exc).__name__)
        await asyncio.sleep(max(1, INTERVAL - (time.monotonic() - started)))


def choose(mode, query):
    if mode in ("govt", "jobs", "central", "bihar"):
        tail = re.fullmatch(
            r"(.+?)\s+(results?|admit cards?|answer keys?|exam dates?)",
            query,
            re.IGNORECASE,
        )
        if tail:
            query = tail[2] + " " + tail[1]
        match = re.fullmatch(
            r"(results?|admit(?: cards?)?|answer keys?|exam dates?)\b\s*(.*)",
            query,
            re.IGNORECASE,
        )
        if match:
            return {
                "r": "results",
                "a": "admit" if match[1].lower().startswith("admit") else "keys",
                "e": "exams",
            }[match[1][0].lower()], match[2]
    return mode, query


def augment(db, mode, query, hits, missing, total):
    if db is None or mode not in (*v.SCOPE, *TYPES, "sr", "imports"):
        return hits, missing, total
    kind = mode if mode in TYPES else "job"
    _, terms, place, tags = v.filters(mode if mode in v.SCOPE else "sr", query)
    merged = {}
    for j in hits:
        merged[canonical(j.detail_url) or (j.employer, j.title)] = replace(
            j, fields=j.fields.copy()
        )
    extra = 0
    for j in stored(db, kind):
        if mode == "bihar" and j.location != "Bihar":
            continue
        if mode == "central" and not re.search(
            r"\b(?:ssc|rrb|rrc|upsc|ibps|navy|army|air force|cisf|crpf|bsf|indian coast guard|sbi|nabard)\b",
            v.normalize(j.title),
        ):
            continue
        if not v.matches(j, terms, place, tags):
            continue
        key = canonical(j.detail_url)
        prev = merged.get(key)
        if prev and not prev.reference_date:
            if j.employer == PUBLISHER:
                prev.fields.update(j.fields)
                prev.employer = PUBLISHER
                prev.start = prev.start or j.start
                prev.end = prev.end or j.end
            if not prev.cached or j.cached:
                continue
        merged[key] = j
        extra += 1
    values = list(merged.values())
    if kind == "job":
        values.sort(
            key=lambda item: (
                bool(item.reference_date),
                item.cached,
                not bool(item.detail_url or item.can_apply()),
                not (v.topic(query) == "rail" and "group d" in v.normalize(item.title)),
            )
        )
    return values, missing, total + int(bool(extra))


async def ingest(update, ctx):
    m = update.effective_message
    forwarded = update.message is not None
    if forwarded:
        origin = m.forward_origin
        if not isinstance(origin, MessageOriginChannel):
            return False
        chat = origin.chat
        stamp = origin.date
    else:
        chat = m.chat
        stamp = m.date
    if (chat.username or "").casefold() != HANDLE:
        return False
    if forwarded and (
        not ctx.bot_data.get("support_owner")
        or update.effective_user.id != ctx.bot_data["support_owner"]
    ):
        await m.reply_text(
            "Only the owner can import job notices. Search with /govt instead."
        )
        return True
    posted = stamp.astimezone(v.IST).date()
    if m.has_protected_content or not 0 <= (v.today() - posted).days <= 14:
        if forwarded:
            await m.reply_text(
                "Skipped. Use an unprotected channel post from the last 14 days."
            )
        return True
    entities = m.parse_entities() if m.text else m.parse_caption_entities()
    links = [ent.url for ent in entities if ent.url]
    job = post(m.text or m.caption or "", links, posted)
    if job:
        save(ctx.bot_data["db"], [job])
    if forwarded:
        if not job:
            reply = "No supported notice and matching Sarkari Result link found."
        elif job.end and job.end < v.today():
            reply = "Deadline passed. This vacancy is excluded from search."
        else:
            reply = "Updated · " + TYPES.get(job.kind, "Jobs") + "\n" + job.title
        if job and job.kind == "job" and not openings.active(job) and not (job.end and job.end < v.today()):
            await m.reply_text("Saved for checking. This opening is not confirmed yet.")
            return True
        if job and (not job.end or job.end >= v.today()):
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup

            key = "sr" if job.kind == "job" else job.kind
            from job_ui import register, display, quick_facts

            res = register(update, ctx, key, "", [job], [], 1)
            if job.kind == "job":
                reply = "Updated · SarkariExam\n" + display(job.title)
                reply += "\n" + "\n".join(quick_facts(job, job.fields))
            buttons = InlineKeyboardMarkup(
                [
                    [res.button("View full details", "open", 0)],
                    [
                        InlineKeyboardButton(
                            "View " + TYPES.get(job.kind, "latest jobs"),
                            callback_data="browse:" + key,
                        )
                    ],
                ]
            )
            await m.reply_text(
                reply, reply_markup=buttons, disable_web_page_preview=True
            )
        else:
            await m.reply_text(reply, disable_web_page_preview=True)
    return True
