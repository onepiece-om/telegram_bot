"""Secondary vacancy source. Read public facts and keep application URLs separate."""

import asyncio
import re
import time
from datetime import date
from urllib.parse import urljoin

import aiohttp
from bs4 import BeautifulSoup, Comment, NavigableString

import vacancies as v

INDEX = "https://sarkariresult.com.cm/latest-jobs/"
NAME = "Sarkari Result"
HOME = "https://sarkariresult.com.cm/"
# Temporary direct sources if both listing pages are down. A title and
# application details must actually be present in the fetched article.
ARTICLES = {
    "rail": (
        "rrb-group-d-2027",
        date(2027, 6, 30),
        r"\brrb\b.*?\bgroup d\b.*?\b2027\b",
    ),
    "aedo": ("bpsc-aedo-nov26", date(2027, 1, 31), r"\bbpsc\b.*?\baedo\b.*?\b2026\b"),
}
ARTICLE = re.compile(r"https://sarkariresult\.com\.cm/[a-z0-9][a-z0-9-]{3,155}/?")
EXCLUDE = re.compile(
    r"\b(?:yojana|scheme|up\s*tet|admissions?|admit|counsell?ing|entrance|scholarship|correction|syllabus|certificate|answer key|registration only|otr|e kyc|edit form|exam city|exam date|ctet|htet|uptet|jeecup|stet|deled|neet|jee|cuet|cat|gate|b[. ]?ed)\b",
    re.IGNORECASE,
)
# Application destinations are fixed here. Never use an arbitrary URL from the aggregator.
PORTALS = (
    (r"\bmppsc\b", "mppsc.mp.gov.in", "https://mppsc.mp.gov.in/"),
    (r"\brrb\b", "rrbapply.gov.in", "https://www.rrbapply.gov.in/"),
    (
        r"\bbpsc\b",
        "bpsconline.bihar.gov.in",
        "https://bpsconline.bihar.gov.in/candidate/login",
    ),
    (
        r"\brrc wr\b.*\bapprentice\b",
        "rrc-wr.com",
        "https://rrc-wr.com/TradeApp/Registration/Index",
    ),
    (r"\bup police\b", "www.upprpb.in", "https://www.upprpb.in/"),
    (r"\bupsc\b", "upsconline.nic.in", "https://upsconline.nic.in/"),
    (r"\bssc\b", "ssc.gov.in", "https://ssc.gov.in/"),
)
MISSING = "Not listed"


async def page(session, url):
    async with asyncio.timeout(7):
        for _ in range(3):
            if url != HOME and not ARTICLE.fullmatch(url):
                raise ValueError("Unexpected source")
            async with session.get(
                url,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=7),
                headers={"User-Agent": "FindBuddy/1.0 (Telegram vacancy lookup)"},
            ) as response:
                if response.status in (301, 302, 303, 307, 308):
                    target = urljoin(url, response.headers.get("Location", ""))
                    if target.rstrip("/") != url.rstrip("/"):
                        raise ValueError("Unexpected redirect")
                    url = target
                    continue
                if response.status != 200 or response.content_type not in (
                    "text/html",
                    "application/xhtml+xml",
                ):
                    raise ValueError("Source unavailable")
                buf = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    buf.extend(chunk)
                    if len(buf) > 2_500_000:
                        raise ValueError("Page too large")
                return buf.decode("utf-8", "replace")
    raise ValueError("Too many redirects")


SOURCE_ERRORS = (aiohttp.ClientError, ValueError, TimeoutError, OSError, UnicodeError)


async def index_rows(session):
    async with asyncio.timeout(10):
        for url in (INDEX, HOME):
            try:
                data = await page(session, url)
                rows = await asyncio.to_thread(listings, data)
                if rows:
                    return rows
            except SOURCE_ERRORS:
                pass
    raise ValueError("No usable index")


def article_row(html, url, which, pattern):
    doc = soup(html)
    node = doc.find("h1") or doc.title
    if not node:
        return None
    title = v.clean(node.get_text(" ", strip=True)).split("|")[0].strip()
    if (
        not re.search(pattern, v.normalize(title))
        or v.CLOSED.search(title)
        or EXCLUDE.search(title)
    ):
        return None
    job = v.Job(
        NAME, title[:220], "Bihar" if which == "aedo" else "", govt=True, detail_url=url
    )
    details(html, job)
    if not job.end and not job.upcoming:
        return None
    return job


async def recover(session, cache, which):
    slug, until, pattern = ARTICLES[which]
    if v.today() > until:
        return None
    key = ("sr_article", which)
    if cache.get(key, (0, None))[0] > time.monotonic():
        return cache[key][1]
    url = HOME + slug + "/"
    try:
        async with asyncio.timeout(5):
            html = await page(session, url)
            job = await asyncio.to_thread(article_row, html, url, which, pattern)
    except SOURCE_ERRORS:
        job = None
    cache[key] = (time.monotonic() + (v.TTL if job else 30), job)
    return job


def reference(which):
    """Two dated, read-only notes for a cold-start outage. No live status or link."""
    stamp = date(2026, 12, 25)
    if not stamp <= v.today() <= date(2026, 12, 31):
        return None
    url = HOME + ARTICLES[which][0] + "/"
    if which == "rail":
        title = "Railway RRB Group D (Level 1) · 2027"
        fields = {
            "Total posts": "About 35,600, tentative",
            "Age limit": "Tentative 18–33 on 1 Jan 2027. Check category relaxations.",
            "Application fees": "Tentative ₹500 for General/OBC and ₹250 for SC, ST, EBC, women and transgender applicants.",
            "Qualifications": "Class 10 or an NCVT apprenticeship certificate. Check the recognition requirements in the official notice.",
            "Dates": "No start or closing date in the saved notice.",
            "Selection": "Computer test, physical test, document checks and medical exam.",
        }
    else:
        title = "BPSC AEDO · 2026"
        fields = {
            "Total posts": "935",
            "Advertisement": "16/2026",
            "Age limit": "On 1 Aug 2026, minimum 21. Upper age 37 for UR men, 40 for UR women and BC/EBC candidates, 42 for SC/ST.",
            "Application fees": "₹100 across categories",
            "Qualifications": "Recognised degree or equivalent.",
            "Dates": "Reported window 1–31 Dec 2026. Check BPSC for any changes.",
            "Selection": "Written test, document checks and medical exam.",
        }
    return v.Job(
        NAME,
        title,
        "Bihar" if which == "aedo" else "",
        govt=True,
        detail_url=url,
        sections=fields,
        cached=True,
        reference_date=stamp,
    )


def soup(body):
    doc = BeautifulSoup(body, "html.parser")
    for el in doc.select(
        "script, style, noscript, nav, footer, iframe, svg, form, aside"
    ):
        el.decompose()
    return doc


def adjacent_text(a):
    # Dates are often outside the anchor, including in the next table cell.
    parts = []
    for node in a.next_elements:
        if getattr(node, "name", None) in ("a", "h1", "h2", "h3"):
            break
        if (
            isinstance(node, NavigableString)
            and not isinstance(node, Comment)
            and a not in node.parents
        ):
            parts.append(str(node))
            if len(parts) > 15:
                break
    return v.clean(" ".join(parts))[:95]


def listings(body):
    doc = soup(body)
    rows = {}
    candidates = 0
    for a in doc.select("a[href]"):
        title = v.clean(a.get_text(" ", strip=True))
        if not 6 < len(title) <= 230 or not re.search(
            r"online form|recruitment|vacanc(?:y|ies)|apply online|bharti|apprentice|भर्ती",
            title,
            re.IGNORECASE,
        ):
            continue
        try:
            href = urljoin(INDEX, a["href"].strip())
        except ValueError:
            continue
        if not ARTICLE.fullmatch(href) or href.rstrip("/") == INDEX.rstrip("/"):
            continue
        candidates += 1
        if v.CLOSED.search(title) or EXCLUDE.search(title):
            continue
        suffix = adjacent_text(a)
        end = v.parse_date(suffix)
        upcoming = bool(
            re.search(r"available soon|coming soon|notify later", suffix, re.IGNORECASE)
        )
        if end and end < v.today():
            continue
        years = [int(x) for x in re.findall(r"\b20\d\d\b", title)]
        if (
            not end
            and not upcoming
            and not set(years) & {v.today().year, v.today().year + 1}
        ):
            continue
        if not end and years and max(years) < v.today().year:
            continue
        title = re.sub(
            r"\s*[–-]\s*(last date today|start|date extend(?:ed)?)\s*$",
            "",
            title,
            flags=re.IGNORECASE,
        )
        region = (
            "Bihar"
            if re.search(r"\b(bpsc|bssc|btsc|bihar|csbc|bpssc)\b", title, re.IGNORECASE)
            else ""
        )
        if href.rstrip("/") not in rows:
            rows[href.rstrip("/")] = v.Job(
                NAME,
                title,
                region,
                end=end,
                govt=True,
                detail_url=href,
                upcoming=upcoming and not end,
            )
    if not candidates:
        raise ValueError("Unrecognized job index")
    return list(rows.values())


def lines(doc):
    # Keep bullet boundaries, table row order, post labels and category names.
    for t in list(doc.find_all(string=True)):
        if not isinstance(t, Comment) and ("\n" in t or "\r" in t):
            t.replace_with(re.sub(r"\s+", " ", t))
    for cell in doc.select("td,th"):
        cell.insert_before(" | ")
    for node in doc.select("h1,h2,h3,h4,h5,h6,p,br,div,li,tr,section,table,ul,ol"):
        node.insert_before("\n")
        node.insert_after("\n")
    for raw in doc.get_text(" ").splitlines():
        line = v.clean(raw).strip(" |•")
        if line:
            yield re.sub(r"\s*\|\s*", " · ", line).strip(" ·")


def collect(doc):
    blocks = {}
    current = None

    def add(key, value):
        value = value.lstrip(" :–-·").strip().removesuffix("/-").rstrip()
        if value and (key not in blocks or not blocks[key] or blocks[key][-1] != value):
            blocks.setdefault(key, []).append(value)

    for line in lines(doc):
        # Preserve the requirement if a publisher appends its boilerplate
        # to the same bullet. Keep how-to notes out of the age section.
        line = re.split(
            r"(?i)(?:^|(?<=[.!?])\s+)(?:for (?:more|complete|full) details[ ,]*|please )?(?:please )?(?:check|read|refer to) (?:the )?official noti",
            line,
            maxsplit=1,
        )[0].strip()
        if not line or re.search(
            r"(?i)^(?:note|important note|नोट)\s*[:–-]|join (?:now|our)|meditate &|preferred source|subscribe to|last date, age limit",
            line,
        ):
            continue
        low = line.lower()
        if re.fullmatch(
            r"(?:post name|category|trade|division)\s*·\s*(?:eligibility criteria|no\.? of posts?|vacancies)",
            low,
        ):
            current = "Qualifications" if "eligibility" in low else "Vacancy breakdown"
            continue
        if re.search(r"\b(?:refund amount|fee refund)\b", low):
            current = "Refund"
            if "₹" in line or "(" in line:
                add(current, line)
            continue
        if re.search(r"(?:https?://|www\.|@|t\.me/|sarkariresult\.)", low):
            continue
        if re.search(
            r"^(?:some useful |some )?(?:important links?|useful links?|join our|frequently asked questions|important question)\b",
            low,
        ):
            if blocks:
                break
            continue
        if re.search(
            "how to (fill|apply)|you may also|download sarkari|check also|also check|click here|whatsapp|telegram channel|follow us|payment mode|payment method",
            low,
        ):
            current = None
            continue
        if (
            re.search(
                r"\b(?:documents? required|required documents?|documents? to upload)\b",
                low,
            )
            and len(line) < 145
        ):
            current = "Documents"
            if ":" in line:
                add(current, line.split(":", 1)[1])
            continue
        if re.match(r"^important dates?\b", low):
            current = "Dates"
            continue
        if re.match(r"^(application|examination) fees?\b", low):
            current = "Application fees"
            if re.search(r"₹|rs[. ]|nil|free", low):
                add(current, line)
            continue
        if (
            re.search(r"\bage limit(s)?\b", low)
            and len(line) < 200
            and "relaxation" not in low
        ):
            current = "Age limit"
            rest = re.split(r"\bage limits?\b", line, flags=re.IGNORECASE)[-1]
            add(current, rest)
            continue
        if re.match(r"^total (?:no\.? of )?(posts?|vacanc(?:ies|y))\b", low):
            current = "Total posts"
            add(
                current,
                re.sub(
                    r"^total (?:no\.? of )?(posts?|vacanc(?:ies|y))\b",
                    "",
                    line,
                    flags=re.IGNORECASE,
                ),
            )
            continue
        if (
            re.search(
                r"\b(?:mode of selection|selection (?:procedure|process|mode))\b", low
            )
            and len(line) < 200
        ):
            current = "Selection"
            if re.match(
                r"^(selection (?:process|mode|procedure)|mode of selection)\s*[:–-]",
                low,
            ):
                add(current, re.split(r"[:–-]", line, maxsplit=1)[-1])
            continue
        if (
            re.search(
                r"physical (?:standard|eligibility|efficiency|measurement|test)", low
            )
            and current != "Selection"
        ):
            current = "Physical criteria"
            add(current, line.split(":")[-1])
            continue
        if (
            re.search(
                r"\b(?:eligibility criteria|education(?:al)? qualifications?|eligibility details)\b",
                low,
            )
            and len(line) < 190
        ):
            current = "Qualifications"
            if (
                " · " in line
                or ":" in line
                and re.match(r"^(education|eligibility)", low)
            ):
                add(current, line)
            continue
        if (
            re.search(
                r"vacancy details|post wise vacancy|category wise vacancy|no\.? of posts?",
                low,
            )
            and len(line) < 190
        ):
            current = "Vacancy breakdown"
            if " · " in line:
                add(current, line)
            continue
        if re.search(r"\b(pay scale|salary|stipend)\b", low) and len(line) < 180:
            current = "Salary"
            if re.search(r"\d", line.split(":")[-1]):
                add(current, line.split(":")[-1])
            continue
        if re.search(
            r"candidates are advised|www\.|https?://|sarkariresult|advertisement here",
            low,
        ):
            continue
        if current == "Total posts":
            if re.search(r"\d|notify|soon", low):
                add(current, line)
            current = None
        elif current:
            add(current, line)
    return {key: "\n".join(items) for key, items in blocks.items() if items}


def application(doc, title):
    for a in doc.select("a[href]"):
        text = v.clean(a.get_text(" ")).lower()
        prev = a.find_previous(
            ["h3", "h4", "h5", "h6", "td", "th", "strong"],
            string=re.compile(r"apply online|online apply", re.IGNORECASE),
        )
        context = a.find_parent("tr")
        nearby = context.get_text(" ", strip=True) if context else ""
        if not re.search(
            r"apply online|online apply|registration|register|apply now",
            text + " " + nearby,
            re.IGNORECASE,
        ) and (not prev or a != prev.find_next("a")):
            continue
        try:
            link = v.urlsplit(a["href"].strip())
            if link.scheme != "https" or link.netloc.lower() != link.hostname:
                continue
        except ValueError:
            continue
        for pattern, domain, target in PORTALS:
            if re.search(pattern, title, re.IGNORECASE) and link.hostname in {
                domain,
                "www." + domain,
            }:
                return target
        if "mppsc" in v.normalize(title).split() and link.hostname in (
            "www.mponline.gov.in",
            "mponline.gov.in",
            "mppsc.mponline.gov.in",
        ):
            return "https://www.mponline.gov.in/"
        if v.topic(title) == "rail" or set(v.normalize(title).split()) & {
            "aedo",
            "mppsc",
        }:
            continue
        # Only accept simple HTTPS paths on government hosts; reject redirect parameters.
        if (
            (link.hostname or "").endswith((".gov.in", ".nic.in"))
            and v.safe_url(a["href"], True)
            and not link.query
            and not link.fragment
            and re.fullmatch(r"/[A-Za-z0-9_/-]*", link.path)
            and not re.search(
                "redirect|logout|delete|remove|cancel|download|return|exit",
                link.path,
                re.IGNORECASE,
            )
            and re.search(
                r"apply|register|registration|online|recruit", link.path, re.IGNORECASE
            )
        ):
            return a["href"]
    return ""


def details(body, job):
    doc = soup(body)
    h = doc.find("h1")
    if h:
        title = v.normalize(h.get_text(" ", strip=True))
        tokens = set(v.normalize(job.title).split()) - {
            "online",
            "recruitment",
            "form",
            "apply",
            "post",
            "posts",
            "jobs",
            "vacancy",
            "bharti",
            "for",
        }
        meaningful = {t for t in tokens if not t.isdigit() and len(t) > 1}
        if (
            meaningful and not meaningful.intersection(title.split())
        ) or v.CLOSED.search(title):
            raise ValueError("Article no longer matches the listing")
        for term in ("aedo", "mppsc", "bpsc", "rrb", "rrc", "ssc", "upsc", "ibps"):
            if term in tokens and term not in title.split():
                raise ValueError("Different recruiting board or post")
        years = {x for x in tokens if re.fullmatch(r"20[0-9]{2}", x)}
        heading_years = set(re.findall(r"\b20[0-9]{2}\b", title))
        if years and heading_years and years.isdisjoint(heading_years):
            raise ValueError("Different recruitment year")
        if "group d" in v.normalize(job.title) and "group d" not in title:
            raise ValueError("Different railway post")
    link = application(doc, job.title)
    blocks = collect(doc)
    dates = blocks.get("Dates", "")
    if not dates and len(blocks) < 2:
        raise ValueError("No recognizable vacancy fields")
    confirmed_end = None
    confirmed_start = None
    for line in dates.splitlines():
        if re.search(
            r"payment|fees?|correction|exam date|admit card|result|adjustment",
            line,
            re.IGNORECASE,
        ):
            continue
        if re.search(
            r"start date|opening date|applications? from", line, re.IGNORECASE
        ):
            confirmed_start = v.parse_date(line) or confirmed_start
        if re.search(r"last date|closing date|apply by", line, re.IGNORECASE):
            confirmed_end = v.parse_date(line) or confirmed_end
    job.start = confirmed_start or job.start
    job.end = confirmed_end or job.end
    if confirmed_end and job.start:
        job.upcoming = job.start > v.today()
    elif re.search(
        r"(?:start date|last date)[^\n]*(?:soon|notify later)", dates, re.IGNORECASE
    ):
        job.upcoming = True
        job.end = confirmed_end
    all_text = doc.get_text(" ", strip=True)
    ad = re.search(
        r"\bAdvt\.?\s*No\.?\s*[:–-]?\s*((?:CEN\s+)?[A-Za-z0-9./-]{2,40})",
        all_text,
        re.IGNORECASE,
    )
    if ad:
        blocks["Advertisement"] = ad[1].rstrip(".")
    if "aedo" in v.normalize(job.title).split():
        for key in ("Qualifications", "Vacancy breakdown"):
            if key in blocks:
                blocks[key] = re.sub(
                    r"Assistant (?:District Education|Education Development) Officer\s*\(AEDO\)",
                    "AEDO",
                    blocks[key],
                    flags=re.IGNORECASE,
                )
    # Prefer the article for overlapping facts. Caption facts never authorize Apply.
    for key, value in job.fields.items():
        if key == "Exam date":
            if not re.search("exam date", blocks.get("Dates", ""), re.I):
                blocks["Dates"] = (
                    blocks.get("Dates", "") + "\nExam date · " + value
                ).strip()
        elif key in {
            "Total posts",
            "Age limit",
            "Application fees",
            "Qualifications",
            "Salary",
            "Selection",
            "Advertisement",
            "Vacancy breakdown",
            "Dates",
        }:
            blocks.setdefault(key, value)
    job.sections = blocks
    job.apply = (
        link
        if confirmed_end and confirmed_start and job.start <= v.today() <= job.end
        else ""
    )


async def expand(session, job):
    if job.sections is not None:
        return True
    try:
        html = await page(session, job.detail_url)
        await asyncio.to_thread(details, html, job)
        return True
    except SOURCE_ERRORS:
        return False


def render(job):
    b = job.sections or {}
    fields = []
    for key in (
        "Total posts",
        "Advertisement",
        "Age limit",
        "Application fees",
        "Refund",
        "Qualifications",
        "Dates",
        "Selection",
        "Salary",
        "Vacancy breakdown",
        "Physical criteria",
    ):
        if key in (
            "Advertisement",
            "Refund",
            "Physical criteria",
            "Vacancy breakdown",
        ) and not b.get(key):
            continue
        fields.append(key + "\n" + b.get(key, MISSING))
    return "\n\n".join(fields)
