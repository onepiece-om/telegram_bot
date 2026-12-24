"""Independent study, official-notice and company search sources."""

import asyncio
import html
import re
import time
from urllib.parse import urlencode, urljoin, urlsplit

import aiohttp
from bs4 import BeautifulSoup
from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K

import sources as src

GOV = {
    "BPSC": "https://bpsc.bihar.gov.in/",
    "BSSC": "https://bssc.bihar.gov.in/NoticeBoard.htm",
    "BTSC": "https://btsc.bihar.gov.in/recruitment",
    "UPSC": "https://www.upsc.gov.in/advertisements/",
    "SSC": "https://ssc.gov.in/home/notice-board",
    "RRB Patna": "https://www.rrbpatna.gov.in/",
    "IBPS": "https://ibps.in/",
}
BOARDS = {
    "razorpaysoftwareprivatelimited": "Razorpay",
    "pay2dc": "PayPay India",
    "groww": "Groww",
}
SCOPE = {
    "govt": tuple(GOV),
    "bihar": ("BPSC", "BSSC", "BTSC"),
    "central": ("UPSC", "SSC", "RRB Patna", "IBPS"),
}
READABLE = {"BPSC", "BSSC", "BTSC", "UPSC"}


def btn(text, page):
    return B(text, callback_data="hub:" + page)


def link(text, url):
    return B(text, url=url)


def back(page):
    return [btn("‹ Back", page), btn("Main menu", "home")]


def pair(items):
    return [items[i : i + 2] for i in range(0, len(items), 2)]


def short(s, n=45):
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def search_link(text, q):
    return link(text, "https://www.google.com/search?" + urlencode({"q": q}))


def urls(keys):
    return pair([link(k, GOV[k]) for k in keys])


def clean(s):
    return " ".join(html.unescape(str(s)).split())


def study_menu():
    return "Padhai\nTopic bhejein ya resource choose karein.", K(
        [
            [btn("Hindi notes", "hi"), btn("English notes", "en")],
            [btn("Video lectures", "lecture"), btn("Exam papers", "papers")],
            [
                link("NCERT books", "https://ncert.nic.in/textbook.php"),
                link("SWAYAM", "https://swayam.gov.in/"),
            ],
            [btn("Main menu", "home")],
        ]
    )


def jobs_menu():
    return "Jobs\nKis type ki job chahiye?", K(
        [
            [btn("Government Jobs", "govt")],
            [btn("Private Jobs", "private")],
            [btn("Main menu", "home")],
        ]
    )


def govt_menu(scope):
    if scope == "govt":
        return "Government Jobs\nExam ya post ka naam bhejein, ya section chunein.", K(
            [
                [btn("Bihar Govt", "bihar"), btn("Central Govt", "central")],
                [
                    link("Railways · RRB Patna", GOV["RRB Patna"]),
                    link("Banking · IBPS", GOV["IBPS"]),
                ],
                back("jobs"),
            ]
        )
    name = "Bihar Government" if scope == "bihar" else "Central Government"
    return (
        name + "\nPost ya exam ka naam bhejein, ya official notice board kholein.",
        K(urls(SCOPE[scope]) + [back("govt")]),
    )


def private_menu():
    return "Private Jobs\nRole aur city bhejein. Example: Accountant in Patna", K(
        [
            [btn("Fresher", "fresher"), btn("Work from home", "remote")],
            [btn("Internships", "intern")],
            back("jobs"),
        ]
    )


async def request(session, url, as_html=False, params=None):
    async with session.get(
        url,
        params=params,
        timeout=aiohttp.ClientTimeout(total=6),
        headers={"User-Agent": "MultiStudyBot/1.0 (Telegram study and jobs lookup)"},
    ) as response:
        response.raise_for_status()
        if as_html:
            return await response.text(errors="replace")
        return await response.json(content_type=None)


async def study(session, mode, term):
    lang = (
        "hi" if mode == "hi" or (mode == "study" and re.search("[ऀ-ॿ]", term)) else "en"
    )
    text = "Padhai · " + term
    rows = []
    if mode not in ("lecture", "papers"):
        try:
            data = await request(
                session,
                f"https://{lang}.wikipedia.org/w/api.php",
                params={
                    "format": "json",
                    "formatversion": "2",
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": term,
                    "gsrlimit": 3,
                    "gsrnamespace": 0,
                    "prop": "extracts",
                    "exintro": 1,
                    "explaintext": 1,
                    "exchars": 650,
                    "exlimit": 3,
                },
            )
            pages = sorted(
                data.get("query", {}).get("pages", []),
                key=lambda x: x.get("index", 999),
            )
            for p in pages:
                if p.get("extract") and p.get("pageid"):
                    text = f"{p['title']} · Wikipedia\n\n" + short(
                        clean(p["extract"]), 550
                    )
                    rows.append(
                        [
                            link(
                                "Read full article · CC BY-SA",
                                f"https://{lang}.wikipedia.org/?curid={int(p['pageid'])}",
                            )
                        ]
                    )
                    break
            else:
                text += "\nNo summary found. Try the study links below."
        except (
            aiohttp.ClientError,
            TimeoutError,
            ValueError,
            TypeError,
            AttributeError,
        ):
            text += "\nSummary unavailable. Study links are ready."
    if mode == "papers":
        rows += [
            [
                search_link(
                    "Previous papers · PDF",
                    term
                    + " previous question paper filetype:pdf (site:gov.in OR site:nic.in OR site:ac.in)",
                )
            ],
            [
                link(
                    "UPSC papers",
                    "https://www.upsc.gov.in/exam-documents/question-papers/",
                ),
                link("CBSE Academics", "https://cbseacademic.nic.in/"),
            ],
        ]
    else:
        rows.append(
            [
                link(
                    l + " lecture",
                    "https://www.youtube.com/results?"
                    + urlencode({"search_query": term + " lecture in " + l}),
                )
                for l in ("Hindi", "English")
            ]
        )
        rows.append(
            [
                search_link(
                    "Notes · PDF",
                    term
                    + (" Hindi" if lang == "hi" else "")
                    + " notes filetype:pdf (site:ac.in OR site:edu OR site:ncert.nic.in)",
                ),
                search_link("Courses", term + " site:swayam.gov.in"),
            ]
        )
    return text, K(rows + [back("study")])


def notice_list(agency, doc):
    page = BeautifulSoup(doc, "html.parser")
    out = {}
    for a in page.select("a[href]"):
        url = urljoin(GOV[agency], a["href"].strip())
        host = urlsplit(url)
        if host.scheme != "https" or not (host.hostname or "").endswith(
            (".gov.in", ".nic.in")
        ):
            continue
        row = a.find_parent("tr")
        if row and len(row.select("td")) > 0:
            title = clean(row.get_text(" ", strip=True))
            if re.search(r"\bclosed\b|tender", title, re.IGNORECASE):
                continue
        else:
            title = clean(a.get_text(" ", strip=True))
        if len(title) < 14 or len(title) > 650:
            continue
        if not re.search(
            "advt|advertis|recruit|appointment|vacanc|examination|notice|post of|भर्ती|विज्ञापन|परीक्षा",
            title,
            re.IGNORECASE,
        ):
            continue
        if not (
            host.path.lower().endswith(".pdf") or row or "notice" in host.path.lower()
        ):
            continue
        title = re.sub(
            r"^(important notice|notice)\s*[: -]+", "", title, flags=re.IGNORECASE
        )
        out.setdefault(title, url)
    return [(agency, title, url) for title, url in out.items()]


async def read_listing(session, cache, source):
    saved = cache.get(source)
    if saved and time.monotonic() - saved[0] < 600:
        return saved[1]
    if source in GOV:
        doc = await request(session, GOV[source], as_html=True)
        values = await asyncio.to_thread(notice_list, source, doc)
    else:
        data = await request(
            session, "https://boards-api.greenhouse.io/v1/boards/" + source + "/jobs"
        )
        values = []
        for x in data.get("jobs", []):
            url = x.get("absolute_url", "")
            if url.startswith("https://") and x.get("title"):
                values.append(
                    (
                        BOARDS[source],
                        clean(x["title"]),
                        clean((x.get("location") or {}).get("name", "")),
                        url,
                    )
                )
    cache[source] = (time.monotonic(), values)
    return values


async def get_lists(session, cache, keys):
    groups = await asyncio.gather(
        *(read_listing(session, cache, k) for k in keys), return_exceptions=True
    )
    return [v for group in groups if isinstance(group, list) for v in group], sum(
        isinstance(group, Exception) for group in groups
    )


async def government(session, cache, scope, term):
    keys = SCOPE[scope]
    named = [
        k
        for k in keys
        if re.search(r"\b" + re.escape(k.lower().split()[0]) + r"\b", term.casefold())
    ]
    keys = named or keys
    fetchable = [k for k in keys if k in READABLE]
    data, failed = await get_lists(session, cache, fetchable)
    keywords = [
        w
        for w in src.normalize(term).split()
        if w
        not in {
            "govt",
            "job",
            "jobs",
            "government",
            "bihar",
            "vacancy",
            "recruitment",
            "central",
            "in",
        }
    ]
    hits = [
        (k, t, u)
        for k, t, u in data
        if all(w in src.normalize(k + " " + t) for w in keywords)
    ]
    text = (
        (
            "Government Jobs"
            if scope == "govt"
            else "Bihar Govt"
            if scope == "bihar"
            else "Central Govt"
        )
        + " · "
        + term
    )
    rows = []
    if hits:
        text += "\nMatching notices. Check eligibility and last date in the original notice."
        rows = [[link(short(k + " · " + t), u)] for k, t, u in hits[:4]]
    elif failed and failed == len(fetchable):
        text += "\nNotice feeds unavailable. Open official sources below."
    elif fetchable:
        text += "\nNo matching notices in the feeds checked. Search the official sites below."
    else:
        text += "\nOpen the official portal or search its notices."
    domains = " OR ".join(
        "site:" + urlsplit(GOV[k]).hostname.removeprefix("www.") for k in keys
    )
    rows.append(
        [
            search_link(
                "Search official sites",
                src.normalize(term) + " recruitment (" + domains + ")",
            )
        ]
    )
    rows += (
        urls(keys)
        if len(keys) <= 4
        else [[btn("Bihar Govt", "bihar"), btn("Central Govt", "central")]]
    )
    return text, K(rows + [back(scope)])


def location_query(query):
    parts = re.split(r"\s+in\s+|\s*[,|]\s*", query, flags=re.IGNORECASE)
    if len(parts) > 1 and parts[-1] and parts[0]:
        return " ".join(parts[:-1]), parts[-1]
    return query, "India"


async def private_jobs(session, cache, mode, term):
    role, place = location_query(term)
    if mode == "remote":
        place = "Remote"
    if mode in ("fresher", "intern"):
        role += " fresher" if mode == "fresher" else " internship"
    feed, failed = await get_lists(session, cache, BOARDS)
    words = src.normalize(role).split()

    def city(s):
        return (
            src.normalize(s)
            .replace("bangalore", "bengaluru")
            .replace("gurgaon", "gurugram")
        )

    hits = []
    seen = set()
    for company, title, where, url in feed:
        if place.casefold() != "india" and city(place) not in city(where):
            continue
        if not all(w in src.normalize(title + " " + company) for w in words):
            continue
        if url not in seen:
            hits.append((company, title, where, url))
        seen.add(url)
    rows = [[link(short(c + " · " + t + " · " + w), u)] for c, t, w, u in hits[:4]]
    text = f"Private Jobs · {role}\n{place}"
    if hits:
        text += " · Company listings"
    elif failed == len(BOARDS):
        text += "\nCompany feeds unavailable. Try the job portals below."
    else:
        text += "\nNo match on the company boards checked. Try these searches."
    params = {"keywords": role, "location": place}
    if mode == "remote":
        params.update(location="India", f_WT="2")
    rows += [
        [
            link(
                "LinkedIn", "https://www.linkedin.com/jobs/search/?" + urlencode(params)
            ),
            link(
                "Indeed",
                "https://in.indeed.com/jobs?" + urlencode({"q": role, "l": place}),
            ),
        ],
        [
            search_link(
                "Company career pages",
                role
                + " "
                + place
                + " (site:jobs.lever.co OR site:job-boards.greenhouse.io OR site:jobs.smartrecruiters.com)",
            )
        ],
        back("private"),
    ]
    return text, K(rows)
