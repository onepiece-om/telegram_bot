"""Independent study, official-notice and company search sources."""

import html
import re
from urllib.parse import urlencode

import aiohttp
from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K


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
    return (
        "Jobs\nKis type ki job chahiye? SSC CGL ya Sales in Patna bhi type kar sakte hain.",
        K(
            [
                [btn("Government Jobs", "govt")],
                [btn("Private Jobs", "private")],
                [B("Saved jobs",callback_data="career:saved"),B("Job alerts",callback_data="career:alerts")],
                [B("Pay · Experience · Location",callback_data="career:filters")],
                [btn("Main menu", "home")],
            ]
        ),
    )


def browse(label, key):
    return B(label, callback_data="browse:" + key)


def govt_menu(scope):
    rows = {
        "govt": [
            [browse("Current government openings", "allgovt")],
            [browse("SarkariExam · Current openings", "sr")],
            [browse("Results", "results"), browse("Admit cards", "admit")],
            [browse("Answer keys", "keys"), browse("Exam notices", "exams")],
            [btn("Bihar Govt", "bihar"), btn("Central Govt", "central")],
            [browse("Railways", "rrb"), browse("Banking", "ibps")],
        ],
        "central": [
            [browse("Current central openings", "central")],
            [browse("SSC", "ssc"), browse("UPSC", "upsc")],
            [browse("Railways", "rrb"), browse("Banking", "ibps")],
        ],
        "bihar": [
            [browse("Current Bihar openings", "bihar")],
            [browse("BPSC", "bpsc"), browse("BSSC", "bssc")],
            [browse("BTSC", "btsc"), browse("Patna", "patna")],
        ],
    }
    label = {
        "govt": "Government Jobs",
        "central": "Central Govt",
        "bihar": "Bihar Govt",
    }[scope]
    return label + "\nExam ya post bhejein, ya list chunein.", K(
        rows[scope]
        + [
            back("jobs" if scope == "govt" else "govt"),
        ]
    )


def private_menu():
    return "Private Jobs\nRole aur city bhejein, jaise Sales in Patna.", K(
        [
            [browse("Current private openings", "allprivate")],
            [browse("Fresher", "fresher"), browse("Work from home", "remote")],
            [browse("Internships", "intern")],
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
