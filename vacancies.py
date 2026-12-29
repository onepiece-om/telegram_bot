"""Recruitment feeds. Never submit application data or visit a user's URL."""

import asyncio
import html
import re
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import aiohttp
from bs4 import BeautifulSoup

import sources

GOV = {
    "BPSC": "https://bpsc.bihar.gov.in/",
    "BSSC": "https://bssc.bihar.gov.in/NoticeBoard.htm",
    "BTSC": "https://btsc.bihar.gov.in/recruitment",
    "Patna": "https://patna.nic.in/notice_category/recruitment/",
    "UPSC": "https://www.upsc.gov.in/advertisements/",
    "SSC": "https://www.sscer.org/",
    "RRB India": "https://rrb.indianrailways.gov.in/",
    "RRB Patna": "https://www.rrbpatna.gov.in/",
    "IBPS": "https://www.ibps.in/",
}
SCOPE = {"govt": tuple(GOV), "bihar": tuple(GOV)[:4], "central": tuple(GOV)[4:]}
BOARDS = {
    "razorpaysoftwareprivatelimited": "Razorpay",
    "pay2dc": "PayPay India",
    "groww": "Groww",
    "synerg": "Syner-G",
}
LEVER = {"paytmpayments": "Paytm Payments Services", "meesho": "Meesho"}
PRIVATE = ("private", "remote", "fresher", "intern")
TTL = 600
IST = ZoneInfo("Asia/Kolkata")
# Only agency-linked addresses on these domains can appear as government actions.
PUBLIC_HOSTS = (
    "gov.in",
    "nic.in",
    "ibps.in",
    "sscer.org",
    "sscwr.net",
    "onlinebssc.com",
)
EMPLOYER_HOSTS = (
    "greenhouse.io",
    "lever.co",
    "razorpay.com",
    "groww.in",
    "paypayindia.com",
    "paypay.ne.jp",
    "syner-g.com",
)
CLOSED = re.compile(
    r"\b(closed|cancel(?:l)?ed|expired|results?|answer keys?|shortlisted|rejection|corrigendum|tender|admit cards?|merit list|provisional list|eligible list|cut[ -]?off|document verification|examination schedule|exam schedule|marks|admission certificate|objection|interview schedule|score cards?)\b|निरस्त|परीक्षाफल|प्रवेश पत्र|परिणाम",
    re.IGNORECASE,
)
HIRING = re.compile(
    r"recruit|vacanc|advt|advertise|appointment|post[s]? of|invites? applications|online application|registration from|engagement|hiring|employment notice|\bCEN\b|notice of.*exam|combined graduate level|higher secondary level|selection posts|apply online|भर्ती|विज्ञापन|नियुक्ति|आवेदन",
    re.IGNORECASE,
)
DATE = (
    r"\b(?:\d{1,2}[./ -](?:\d{1,2}|[A-Za-z]{3,9})[./ ,-]+\d{2,4}|\d{4}-\d{2}-\d{2})\b"
)
DATE_END = r"application last date|registration end date|last date(?: and time)?(?: for (?:receipt|submission) of (?:online )?applications?)?|closing date|deadline|end date|apply (?:by|before)|अंतिम तिथि"


def today():
    return datetime.now(IST).date()


def parse_date(s):
    m = re.search(DATE, s)
    if not m:
        return None
    raw = re.sub(r"[./ ,\-]+", "-", m[0])
    for fmt in ("%d-%m-%Y", "%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d-%b-%y", "%d-%m-%y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    return None


def deadline(s):
    m = re.search(
        r"(?:" + DATE_END + r")\s*(?:is|on)?[\s:–-]*(" + DATE + ")", s, re.IGNORECASE
    )
    return parse_date(m[1]) if m else None


def clean(s):
    return " ".join(html.unescape(str(s or "")).split())


def plain(s):
    return (
        clean(
            BeautifulSoup(html.unescape(str(s or "")), "html.parser").get_text(
                " ", strip=True
            )
        )
        if s
        else ""
    )


def safe_url(value, gov=False):
    if (
        not isinstance(value, str)
        or len(value) > 1800
        or re.search(r"[\s\\\x00-\x1f]", value)
    ):
        return ""
    try:
        u = urlsplit(value)
        host = u.hostname or ""
        if u.scheme != "https" or u.netloc.lower() != host:
            return ""
        if not any(
            host == d or host.endswith("." + d)
            for d in (PUBLIC_HOSTS if gov else EMPLOYER_HOSTS)
        ):
            return ""
        return value
    except ValueError:
        return ""


@dataclass
class Job:
    employer: str
    title: str
    location: str = ""
    apply: str = ""
    body: str = ""
    end: date | None = None
    start: date | None = None
    fields: dict = field(default_factory=dict)
    pdf: str = ""
    govt: bool = False
    posted: date | None = None
    excerpt: str | None = None
    registration_checked: bool = False
    closes_at: datetime | None = None

    kind: str = "job"
    detail_url: str = ""
    sections: dict | None = None
    reference_date: date | None = None
    cached: bool = False
    upcoming: bool = False

    def can_apply(self):
        return bool(
            self.kind == "job"
            and not self.cached
            and not self.upcoming
            and not self.reference_date
            and self.apply
            and (not self.govt or self.end is not None)
            and (not self.closes_at or datetime.now(IST) < self.closes_at)
            and (not self.start or self.start <= today())
            and (not self.end or self.end >= today())
        )


def extracts(body, govt=False):
    # Retain source language. Do not estimate salary or eligibility.
    fields = {}
    for key, pattern in (
        (
            "Pay",
            r"(?:₹|\bINR\s?|\bRs\.?\s?)\s*[\d,]+(?:\.\d+)?(?:\s*(?:-|–|to)\s*(?:₹|INR|Rs\.?)?\s*[\d,.]+)?(?:\s*(?:lakh|lpa|per month|per year|monthly|annually))?|\bpay (?:matrix )?level\s*[-:]?\s*\d+",
        ),
        (
            "Experience",
            r"\b\d{1,2}(?:\s*(?:-|–|to)\s*\d{1,2})?\+?\s*(?:years?|yrs?)\b(?: of (?:relevant |work )?experience)?",
        ),
        (
            "Education",
            r"\b(?:bachelor['’]?s?|master['’]?s?|graduate(?! level)|diploma|10th pass|12th pass|B\.?Tech|B\.?Com|MBA)\b[^.;\n]{0,74}",
        ),
        ("Age", r"\bage(?: limit)?\s*[:–-]?\s*\d{2}\s*(?:-|–|to)\s*\d{2}(?:\s*years)?"),
        (
            "Posts",
            r"\b(?:total (?:posts|vacancies)|vacancies|number of posts)\s*[:–-]?\s*\d[\d,]*",
        ),
        ("Fee", r"\bapplication fee\s*[:–-]?\s*(?:₹|Rs\.?|INR|Nil|Free)\s*[\d,]*"),
    ):
        segment = body
        if govt and key in ("Pay", "Experience"):
            prefix = (
                r"salary|pay scale|pay matrix|monthly remuneration|stipend|basic pay|वेतन"
                if key == "Pay"
                else r"experience|अनुभव"
            )
            labeled = re.search(r"\b(?:" + prefix + r")\b.{0,90}", body, re.IGNORECASE)
            if not labeled:
                continue
            segment = re.split(
                r"application fee|examination fee|age limit|registration fee",
                labeled[0],
                flags=re.IGNORECASE,
            )[0]
        elif key == "Pay" and "fee" in body.lower():
            segment = re.sub(
                r"\b(?:application |exam(?:ination)? |registration )?fee[s]?\b.{0,70}?(?:₹|INR|Rs\.?)\s*[\d,]+",
                "",
                body,
                flags=re.IGNORECASE,
            )
        if key == "Experience":
            segment = re.sub(
                r"\bage(?: limit)?\s*[:–-]?\s*\d{1,2}(?:\s*(?:-|–|to)\s*\d{1,2})?\s*years?",
                "",
                body,
                flags=re.IGNORECASE,
            )
        m = re.search(pattern, segment, re.IGNORECASE)
        if m:
            fields[key] = m[0].strip()
    if body:
        for label, pattern in (
            ("Age limit", r"age limits?|age criteria|आयु सीमा"),
            ("Application fees", r"application fees?|examination fees?|आवेदन शुल्क"),
            (
                "Qualifications",
                r"educational qualifications?|essential qualifications?|academic qualifications?|शैक्षणिक योग्यता",
            ),
            (
                "Selection",
                r"mode of selection|selection process|selection procedure|चयन प्रक्रिया",
            ),
            ("Pay", r"salary|pay scale|stipend|वेतनमान"),
        ):
            match = re.search(
                r"(?:^|\s)(?:"
                + pattern
                + r")\s*[:–-]\s*(.{1,350}?)(?=\s(?:application fees?|age limit|last date|selection process|essential qualifications?|educational qualifications?|pay scale|salary)\s*[:–-]|[·\n]|$)",
                body,
                re.IGNORECASE,
            )
            if match:
                fields[label] = clean(match[1])
                alias = {
                    "Application fees": "Fee",
                    "Age limit": "Age",
                    "Qualifications": "Education",
                }.get(label)
                if alias:
                    fields.pop(alias, None)
    return fields


def private_rows(source, data):
    lever = source in LEVER
    entries = data if lever else data["jobs"]
    if not isinstance(entries, list):
        raise TypeError("invalid job feed")
    out = []
    for row in entries:
        if not isinstance(row, dict):
            continue
        if lever:
            company = LEVER[source]
            title = clean(row.get("text"))
            url = safe_url(row.get("applyUrl")) or safe_url(row.get("hostedUrl"))
            cat = row.get("categories") or {}
            loc = clean(
                " / ".join(cat.get("allLocations") or []) or cat.get("location")
            )
            attrs = {
                "Work mode": row.get("workplaceType"),
                "Type": cat.get("commitment"),
                "Team": cat.get("team"),
            }
            bio = row.get("descriptionPlain") or plain(row.get("description"))
            parts = [clean(bio)]
            for item in row.get("lists") or []:
                parts.extend([clean(item.get("text")), plain(item.get("content"))])
            parts.append(clean(row.get("additionalPlain")))
            body = "\n\n".join(filter(None, parts))
            salary = row.get("salaryRange") or {}
            if salary.get("min") and salary.get("max"):
                attrs["Pay"] = clean(
                    f"{salary.get('currency', '')} {salary['min']} – {salary['max']} {salary.get('interval', '')}"
                )
            posted = None
        else:
            company = BOARDS[source]
            title = clean(row.get("title"))
            url = safe_url(row.get("absolute_url"))
            loc = clean((row.get("location") or {}).get("name"))
            attrs = {
                "Team": ", ".join(
                    clean(x.get("name")) for x in (row.get("departments") or [])
                )
            }
            for item in row.get("metadata") or []:
                key = clean(item.get("name"))
                if re.search(
                    "salary|work mode|employment type|experience|qualification|age limit|application fee|selection process",
                    key,
                    re.IGNORECASE,
                ):
                    attrs[key] = item.get("value")
            body = plain(row.get("content"))
            posted = parse_date(str(row.get("first_published") or "")[:10])
        if (
            not title
            or not url
            or CLOSED.search(title)
            or urlsplit(url).path.lower().endswith(".pdf")
        ):
            continue
        fields = {k: clean(v) for k, v in attrs.items() if v and v != "unspecified"}
        end = deadline(body)
        begins = re.search(r"(?:applications? (?:open(?:s)?|start(?:s)?(?: date)?|from)|opening date|start date for applications?)\s*(?:on|from)?[\s:–-]*(" + DATE + ")", body, re.I)
        if re.search(r"\b(?:applications? (?:are |now )?closed|no longer (?:accepting applications|available for applications)|position (?:has been |is )?filled)\b", body, re.I):
            continue
        out.append(
            Job(company, title, loc, url, body, end, start=parse_date(begins[1]) if begins else None, fields=fields, posted=posted)
        )
    return out


def government_rows(source, doc):
    page = BeautifulSoup(doc, "html.parser")
    if not page.find("a", href=True) and not page.find("table"):
        raise ValueError("no readable listing")
    out = []

    def candidate(title, body, anchors, fields, start=None, end=None):
        if (
            len(title) < 5
            or CLOSED.search(title)
            or not (
                HIRING.search(title + " " + body[:250])
                or any(a.get("data-apply") for a in anchors)
            )
        ):
            return
        if re.search(
            r"(?:exam|advt|advertisement|CEN|recruitment|posts).*?(?:19|20)\d{2}",
            title,
            re.IGNORECASE,
        ):
            years = [int(n) for n in re.findall(r"\b20[0-9]{2}\b", title)]
            if years and max(years) < today().year - 1 and not end:
                return
        apply = pdf = ""
        for anchor in anchors:
            href = (anchor.get("href") or "").strip()
            if not href or href.startswith(("#", "javascript:")):
                continue
            try:
                url = safe_url(urljoin(GOV[source], href), True)
            except ValueError:
                continue
            if not url:
                continue
            path = urlsplit(url).path.lower()
            if path.endswith(".pdf"):
                if not pdf:
                    pdf = url
            elif path.endswith((".doc", ".docx", ".zip", ".jpg", ".png", ".xlsx")):
                continue
            elif (
                anchor.get("data-apply")
                or re.search(
                    r"\bapply\b|online application|register|registration from|आवेदन",
                    clean(anchor.get_text(" ")),
                    re.IGNORECASE,
                )
                or re.search(
                    r"applyonline|/apply(?:/|$)|ibpsreg\.ibps\.in|/registration/",
                    url,
                    re.IGNORECASE,
                )
            ):
                apply = url
        if not (apply or pdf):
            return
        if not start:
            m = re.search(r"(?:application(?:s)? (?:start(?:s)?(?: date)?|open(?:s)?|from)|opening date|registration (?:start(?:s)?(?: date)?|from)|apply from)\s*(?:on|from)?[\s:–-]*(" + DATE + ")",body,re.I)
            if m:
                start = parse_date(m[1])
        if not end:
            end = deadline(body)
        if end and end < today():
            return
        loc = (
            "Patna, Bihar"
            if source == "Patna"
            else "Bihar"
            if source in SCOPE["bihar"]
            else ""
        )
        out.append(
            Job(source, title[:280], loc, apply, body, end, start, fields, pdf, True)
        )

    table_headers = {}
    for tr in page.select("tr"):
        cells = tr.find_all("td", recursive=False)
        if not cells or not tr.find("a", href=True):
            continue
        vals = [clean(c.get_text(" ", strip=True)) for c in cells]
        body = " · ".join(v for v in vals if v)
        if len(body) > 1700 or CLOSED.search(body):
            continue
        table = tr.find_parent("table")
        if id(table) not in table_headers:
            header = table.find("th") if table else None
            table_headers[id(table)] = (
                [
                    clean(h.get_text(" ")).lower()
                    for h in header.find_parent("tr").find_all(
                        ["td", "th"], recursive=False
                    )
                ]
                if header and header.find_parent("tr")
                else []
            )
        headers = table_headers[id(table)]
        fields = {}
        title = ""
        start = end = None
        for h, v in zip(headers, vals):
            if not v:
                continue
            if re.search(r"last date|closing date|end date", h) and "payment" not in h:
                if "registration" not in h or not end:
                    end = parse_date(v) or end
            elif "start date" in h or "opening date" in h:
                start = parse_date(v)
            elif h in ("date of upload", "upload date"):
                fields["Published"] = v
            elif h in (
                "title",
                "advertisement name",
                "post",
                "post name",
                "name of post",
                "vacancy name",
            ):
                title = v
            elif re.search(
                "qualification|salary|vacanc|fee|age|advertisement number|pay scale|experience",
                h,
            ):
                fields[h.title()] = v
        if source == "BTSC" and len(vals) >= 8:
            title = title or vals[2]
            start = start or parse_date(vals[3])
            end = end or parse_date(vals[5]) or parse_date(vals[4])
            fields["Advt"] = vals[1]
        if source == "UPSC" and not title:
            title = vals[0]
        if not title:
            title = max(vals, key=len)
        if (
            not HIRING.search(title)
            and HIRING.search(body)
            and len(title) < 12
            and not headers
        ):
            title = body
        for h, cell in zip(headers, cells):
            if re.search(r"apply online|application link|apply link|^apply$", h):
                for link in cell.select("a[href]"):
                    link["data-apply"] = "true"
        candidate(title, body, tr.select("a[href]"), fields, start, end)
    for anchor in page.select("a[href]"):
        if anchor.find_parent("tr"):
            continue
        title = clean(anchor.get_text(" ", strip=True))
        if not 12 <= len(title) <= 520:
            continue
        title = re.sub(
            r"^(?:important )?notice\s*[:–-]\s*", "", title, flags=re.IGNORECASE
        )
        start = parse_date(title) if "registration from" in title.lower() else None
        candidate(title, title, [anchor], {}, start)
    return out


async def feed(session, cache, source, fetch):
    import monitor
    old=cache.get(("vacancy",source))
    try:
        result=await _load_feed(session, cache, source, fetch)
    except Exception as exc:
        monitor.stamp(cache.get("watch",{}),source,type(exc).__name__[:32],False)
        raise
    if cache.get(("vacancy",source)) is not old:
        monitor.stamp(cache.get("watch",{}),source,f"{len(result)} rows",bool(result))
    return result


async def _load_feed(session, cache, source, fetch):
    key = ("vacancy", source)
    if key in cache and cache[key][0] > time.monotonic():
        return cache[key][1]
    if source == "Sarkari Result":
        import sarkari

        rows = await sarkari.index_rows(session)
    elif source in GOV:
        data = await fetch(session, GOV[source], as_html=True)
        rows = await asyncio.to_thread(government_rows, source, data)
        if source.startswith("RRB "):
            if not rows:
                raise ValueError("No readable RRB recruitment notices")
            for row in rows:
                # A notice alone does not establish that applications are open.
                if not row.end or urlsplit(row.apply).hostname not in {
                    "rrbapply.gov.in",
                    "www.rrbapply.gov.in",
                    "rrb.indianrailways.gov.in",
                }:
                    row.apply = ""
    else:
        if source in LEVER:
            data = await fetch(
                session,
                "https://api.lever.co/v0/postings/" + source,
                params={"mode": "json"},
            )
        else:
            data = await fetch(
                session,
                "https://boards-api.greenhouse.io/v1/boards/" + source + "/jobs",
                params={"content": "true"},
            )
        rows = await asyncio.to_thread(private_rows, source, data)
    if source in GOV or source == "Sarkari Result":
        cache[("last_jobs", source)] = (time.monotonic() + 86400, rows)
    cache[key] = (time.monotonic() + TTL, rows)
    return rows


def normalize(text):
    text = sources.normalize(text)
    for old, new in (
        ("b com", "bcom"),
        ("b tech", "btech"),
        ("b sc", "bsc"),
        ("m com", "mcom"),
        ("m tech", "mtech"),
        ("b ed", "bed"),
        ("bangalore", "bengaluru"),
        ("gurgaon", "gurugram"),
        ("bombay", "mumbai"),
        ("combined graduate level", "cgl"),
        ("combined higher secondary level", "chsl"),
        ("railway recruitment board", "rrb"),
        ("r r b", "rrb"),
        ("आरआरबी", "rrb"),
        ("रेलवे", "rrb"),
        ("ग्रुप डी", "group d"),
        ("groupd", "group d"),
        ("level 1", "group d"),
        ("level1", "group d"),
        ("level 01", "group d"),
        ("assistant education development officer", "aedo"),
        ("assistant district education officer", "aedo"),
        ("सहायक शिक्षा विकास पदाधिकारी", "aedo"),
        ("a e d o", "aedo"),
        ("एईडीओ", "aedo"),
        ("railways", "rrb"),
        ("railway", "rrb"),
        ("banking", "ibps"),
        ("government of india", "central"),
        ("सरकारी", "govt"),
        ("india govt", "central"),
        ("staff selection commission", "ssc"),
        ("union public service commission", "upsc"),
        ("multi tasking staff", "mts"),
        ("work from home", "remote"),
        ("wfh", "remote"),
        ("internships", "intern"),
        ("internship", "intern"),
        ("freshers", "fresher"),
        ("entry level", "fresher"),
        ("patna city", "patna"),
        ("पटना", "patna"),
        ("बिहार", "bihar"),
        ("बैंक", "ibps"),
    ):
        if old in text:
            text = re.sub(r"(?<!\S)" + re.escape(old) + r"(?!\S)", new, text)
    return text


def company(source):
    return BOARDS.get(source) or LEVER.get(source) or source


def topic(query):
    text = normalize(query)
    if "aedo" in text.split():
        return "aedo"
    if "ibps" not in text.split() and re.search(r"\b(rrb|group d)\b", text):
        return "rail"
    return ""


def filters(mode, query):
    text = normalize(query)
    tags = set()
    if mode in ("remote", "fresher", "intern"):
        tags.add(mode)
    if mode not in SCOPE and mode != "sr":
        tags.update(set(text.split()) & {"remote", "intern", "fresher", "hybrid"})
    place = ""
    if mode in PRIVATE:
        parts = re.split(r"\s+in\s+|\s*[,|]\s*", query, maxsplit=1, flags=re.IGNORECASE)
        if len(parts) == 2:
            text, place = map(normalize, parts)
            place = " ".join(w for w in place.split() if w not in tags)
    ignored = {
        "jobs",
        "job",
        "hiring",
        "vacancy",
        "vacancies",
        "govt",
        "government",
        "sarkari",
        "private",
        "in",
        "recruitment",
        "for",
        "all",
        "latest",
        "नौकरी",
        "भर्ती",
    }
    if mode in SCOPE:
        if "bank" in text.split() and text in {"bank", "bank jobs", "bank job"}:
            text = "ibps"
        if "bihar" in text.split() and mode == "govt":
            mode = "bihar"
        if "central" in text.split() and mode == "govt":
            mode = "central"
        if mode == "bihar":
            ignored.add("bihar")
        if mode == "central":
            ignored.add("central")
    terms = [w for w in text.split() if w not in ignored and w not in tags]
    if place:
        place = " ".join(w for w in place.split() if w not in ignored)
    if mode == "sr":
        return ("Sarkari Result",), terms, place, tags
    if mode in SCOPE:
        if "mppsc" in terms:
            return ("Sarkari Result",), terms, place, tags
        if topic(query) == "rail":
            return ("RRB India", "RRB Patna", "Sarkari Result"), terms, place, tags
        if topic(query) == "aedo":
            return ("BPSC", "Sarkari Result"), terms, place, tags
    keys = SCOPE.get(mode, (*BOARDS, *LEVER))
    agencies = [k for k in keys if k != "Patna" and normalize(k).split()[0] in terms]
    return agencies or keys, terms, place, tags


def matches(job, terms, place, tags):
    if (job.end and job.end < today()) or (
        job.closes_at and job.closes_at < datetime.now(IST)
    ):
        return False
    location = normalize(job.location)
    attrs = normalize(" ".join(job.fields.values()))
    label = normalize(job.title + " " + job.employer)
    tokens = set((label + " " + location + " " + attrs).split())
    if "rrb" in terms and "ibps" in tokens and "ibps" not in terms:
        return False
    if "aedo" in tokens and job.govt and "bihar" in tokens:
        tokens.add("bpsc")
    if place and not set(place.split()).issubset(set(location.split())):
        return False
    qualifications = {
        "bcom",
        "bsc",
        "btech",
        "mcom",
        "mba",
        "mtech",
        "bed",
        "graduate",
        "diploma",
        "10th",
        "12th",
        "bca",
        "mca",
    }
    if any(w in qualifications for w in terms):
        tokens.update(qualifications.intersection(normalize(job.body).split()))
    if not all(
        w in tokens or (len(w) >= 4 and any(t.startswith(w) for t in tokens))
        for w in terms
    ):
        return False
    if "remote" in tags and "remote" not in tokens:
        return False
    if "hybrid" in tags and "hybrid" not in tokens:
        return False
    if "intern" in tags and "intern" not in tokens:
        return False
    return "fresher" not in tags or bool(
        re.search(
            r"\b(fresher|trainee|apprentice|graduate trainee)\b", label + " " + attrs
        )
        or re.search(
            r"\b(freshers? (?:welcome|can apply)|entry[ -]level|no (?:prior )?experience (?:required|needed)|0\s*(?:-|–|to)\s*[12]\s*years?)\b",
            job.body,
            re.IGNORECASE,
        )
    )


async def search(session, cache, mode, query, fetch):
    keys, terms, place, tags = filters(mode, query)
    groups = await asyncio.gather(
        *(feed(session, cache, k, fetch) for k in keys), return_exceptions=True
    )
    missing = []
    unique = {}
    for key, group in zip(keys, groups):
        if isinstance(group, Exception):
            missing.append(company(key))
            expires, previous = cache.get(("last_jobs", key), (0, []))
            if expires <= time.monotonic():
                continue
            group = [replace(j, cached=True, apply="") for j in previous]
        for job in group:
            if not matches(job, terms, place, tags):
                continue
            # Several distinct UPSC adverts may share one application portal.
            identity = job.detail_url or (
                (job.employer, normalize(job.title))
                if job.govt
                else job.apply.split("?")[0]
                if "lever.co/" in job.apply
                else job.apply
            )
            if identity not in unique or (job.apply and not unique[identity].apply):
                unique[identity] = job

    # When the index fails, look up the known notice on the source itself.
    # No local placeholder, and never promote an unavailable listing to a vacancy.
    which = topic(query)
    if (
        which
        and "Sarkari Result" in missing
        and not any(j.detail_url for j in unique.values())
    ):
        import sarkari

        article = await sarkari.recover(session, cache, which)
        if not article and not unique:
            article = sarkari.reference(which)
        if article and matches(article, terms, place, tags):
            unique[article.detail_url] = article

    def score(job):
        return (
            job.cached,
            0 if which == "rail" and "group d" in normalize(job.title) else 1,
            not job.can_apply(),
            job.end or date.max,
            -sum(w in normalize(job.title).split() for w in terms),
            -(job.posted or job.start or date.min).toordinal(),
            job.title.lower(),
        )

    return sorted(unique.values(), key=score), missing, len(keys)


async def registration_dates(session, job):
    """Read the application window on the official IBPS registration page, once."""
    if (
        job.registration_checked
        or job.employer != "IBPS"
        or not job.apply
        or urlsplit(job.apply).hostname != "ibpsreg.ibps.in"
    ):
        return
    job.registration_checked = True
    try:
        async with session.get(
            job.apply, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=5)
        ) as response:
            if response.status != 200:
                return
            buf = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                buf.extend(chunk)
                if len(buf) > 1_000_000:
                    return
        page = plain(buf.decode("utf-8", "replace"))
        for name, pattern in (
            ("start", r"commencement of online registration of application"),
            ("end", r"closure of registration of application"),
        ):
            m = re.search(
                pattern + r"[\s:–-]*(" + DATE + r")(?:\s+(\d{1,2}:\d\d [AP]M))?",
                page,
                re.IGNORECASE,
            )
            if m and (day := parse_date(m[1])):
                setattr(job, name, day)
                if name == "end" and m[2]:
                    t = datetime.strptime(m[2], "%I:%M %p").time()
                    job.closes_at = datetime.combine(day, t, IST)
                    job.fields["Registration closes"] = m[1] + " " + m[2] + " IST"
    except (aiohttp.ClientError, TimeoutError, ValueError, OSError):
        return


async def read_pdf(session, url):
    """Extract the opening pages of a bounded, official notice in a separate process."""
    import sys
    from pathlib import Path

    if not safe_url(url, True) or not urlsplit(url).path.lower().endswith(".pdf"):
        return ""
    try:
        async with asyncio.timeout(10):
            async with session.get(url, allow_redirects=False) as resp:
                if resp.status != 200:
                    return ""
                data = bytearray()
                async for chunk in resp.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > 6_000_000:
                        return ""
            if not data.startswith(b"%PDF"):
                return ""
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                str(Path(__file__).with_name("notice_text.py")),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env={"LANG": "C.UTF-8"},
            )
            try:
                result, _ = await proc.communicate(data)
                return result.decode("utf-8", "replace").strip()
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
    except (OSError, TimeoutError, ValueError):
        return ""
