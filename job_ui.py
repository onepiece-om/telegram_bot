"""Telegram job results. Only the application button is an external link."""

import asyncio
import json
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field

import aiohttp
from telegram import MessageEntity, InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K

import job_profile as prefs
import openings
import career
import job_updates as ju
import resources as r
import sarkari
import vacancies as v

PAGE = 5
NAMES = {
    **ju.TYPES,
    "sr": "SarkariExam + Sarkari Result",
    "govt": "Government",
    "central": "Central Govt",
    "bihar": "Bihar Govt",
    "private": "Private",
    "remote": "Remote",
    "fresher": "Fresher",
    "intern": "Internships",
}
PRESETS = {
    **{k: (k, "") for k in ju.TYPES},
    "imports": ("sr", ""),  # Old Telegram keyboards still send browse:imports.
    "sr": ("sr", ""),
    "allgovt": ("govt", ""),
    "bihar": ("bihar", ""),
    "central": ("central", ""),
    "ibps": ("central", "IBPS"),
    "rrb": ("central", "RRB"),
    "ssc": ("central", "SSC"),
    "upsc": ("central", "UPSC"),
    "bpsc": ("bihar", "BPSC"),
    "bssc": ("bihar", "BSSC"),
    "btsc": ("bihar", "BTSC"),
    "patna": ("bihar", "Patna"),
    "allprivate": ("private", ""),
    "remote": ("remote", ""),
    "fresher": ("fresher", ""),
    "intern": ("intern", ""),
}


def auto_mode(query):
    return (
        "govt"
        if v.topic(query)
        or re.search(
            r"\b(govt|government|sarkari|central|mppsc|rrc|bank jobs?|ssc|bpsc|bssc|btsc|upsc|ibps|rrb|cgl|chsl|railways?)\b|सरकारी",
            v.normalize(query),
        )
        else "private"
    )


def display(s):
    s = re.sub(
        r"\b([BM])\.(Com|Tech|Sc|Ed|Arch|Phil|BA)\b", r"\1\2", s, flags=re.IGNORECASE
    )
    return re.sub(
        r"(?:https?://|www\.)\S+|\S+@\S+|\b[\w.-]+\.[a-zA-Z]{2,}\b(?:/\S*)?",
        "[link omitted]",
        s,
        flags=re.IGNORECASE,
    )


ICONS = {
    "Age limit": "🎂",
    "Application fees": "💳",
    "Qualifications": "🎓",
    "Salary": "💰",
    "Selection": "📋",
    "Dates": "📅",
    "Vacancy breakdown": "📊",
    "Physical criteria": "🏃",
    "Refund": "↩️",
    "Documents": "📎",
    "Exam date": "📅",
}
OVERVIEW = (
    "Qualifications",
    "Age limit",
    "Application fees",
    "Refund",
    "Selection",
    "Salary",
)


class NoticeText(str):
    """Keep plain text intact and use Telegram UTF-16 offsets for bold headings."""

    def bold(self):
        result, offset = [], 0
        headings = {icon + " " + key for key, icon in ICONS.items()}
        for i, line in enumerate(self.splitlines(keepends=True)):
            length = len(line.rstrip("\n").encode("utf-16-le")) // 2
            if length and (
                not i or line.strip() in headings or line.startswith("⏳ Last date")
            ):
                result.append(MessageEntity("bold", offset, length))
            offset += len(line.encode("utf-16-le")) // 2
        return result[:80]


def quick_facts(j, fields):
    result = []
    if j.end:
        result.append("⏳ Last date · " + j.end.strftime("%d %b %Y"))
    if j.start:
        result.append("Start date · " + j.start.strftime("%d %b %Y"))
    if fields.get("Total posts"):
        n = re.sub(r"(?i)\s+posts?\b", "", display(fields["Total posts"])).strip()
        if re.fullmatch(r"[\d,]+", n) and n.replace(",", "").isdigit():
            n = f"{int(n.replace(',', '')):,}"
        result.append("💼 Total posts · " + r.short(n, 90))
    if fields.get("Advertisement"):
        result.append("Advt. " + r.short(display(fields["Advertisement"]), 60))
    return result


def section(key, text):
    """Preserve qualifiers and numbers. Strip site boilerplate, not eligibility rules."""
    lines = []
    for raw in display(text).splitlines():
        line = raw.strip(" •")
        if not line:
            continue
        if key in ("Application fees", "Refund"):
            line = re.sub(r"^For\s+", "", line, flags=re.I)
            line = re.sub(r"\s*/\s*(?=[a-zA-Z])", "/", line)
            line = re.sub(r"₹\s*0+\b", "₹0", line)
            line = line.replace("/-", "")
        if key == "Age limit":
            line = re.sub(r"^As On\b", "As of", line, flags=re.I)
            line = re.sub(r"^(Minimum|Maximum) Age\b", r"\1", line, flags=re.I)
            if re.fullmatch(
                r".{1,48} provides age relaxation .*as per (?:their|its) (?:rules|regulations)\.?",
                line,
                re.I,
            ):
                line = "Age relaxation as per recruitment rules."
        if key == "Dates":
            line = re.sub(
                "Online Apply Start Date", "Applications open", line, flags=re.I
            )
            line = re.sub(
                "Online Apply Last Date", "Applications close", line, flags=re.I
            )
            line = re.sub(
                "Last Date For Fee Payment", "Fee Payment deadline", line, flags=re.I
            )
        line = re.sub(r",?\s*:\s+(?=\S)", " · ", line)
        line = re.sub(r"\b(\d{2,}) Year$", r"\1 years", line)
        if key == "Qualifications":
            line = re.sub(r"^Candidates must (?:have )?passed ", "", line, flags=re.I)
            line = re.sub(r"^Candidates must have a ", "A ", line, flags=re.I)
            line = line.replace(
                " and hold an ITI certificate", " and an ITI certificate"
            )
        if key == "Vacancy breakdown":
            line = re.sub(r" · (\d{4,8})$", lambda m: f" · {int(m[1]):,}", line)
        lines.append(line)
    if not lines:
        return ""
    return (
        ICONS[key]
        + " "
        + key
        + "\n"
        + "\n".join(
            ("• " if len(lines) > 1 and key != "Vacancy breakdown" else "") + line
            for line in lines
        )
    )


@dataclass
class Results:
    owner: int
    chat: int
    mode: str
    query: str
    hits: list
    failed: list
    total: int
    until: float
    token: str
    incomplete: bool = False
    reasons: tuple = ()
    profile: tuple | None = None
    born: object = None
    place: tuple | None = None
    saved: dict = field(default_factory=dict)

    filtering: tuple = ()

    def checks(self, j):
        lines = prefs.checks(j, self.profile, self.born, self.saved.get(j.detail_url))
        if self.profile and self.profile[0]:
            lines += prefs.area_line(j, self.place)
        return lines

    def button(self, label, action, index=0, part=0):
        return B(label, callback_data=f"job:{self.token}:{action}:{index}:{part}")

    def listing(self, page):
        if self.mode not in ju.TYPES and any(not openings.active(j) for j in self.hits):
            return "Openings have changed. Tap Refresh for current jobs.", K(
                [[self.button("Refresh", "refresh")], r.back("jobs")]
            )
        total = len(self.hits)
        pages = max(1, (total + PAGE - 1) // PAGE)
        page = max(0, min(page, pages - 1))
        vacancies = self.mode not in ju.TYPES
        lines = [NAMES[self.mode] + (" · Current openings" if vacancies else "")
                 + (" · " + display(self.query) if self.query else "")]
        if self.filtering and self.filtering != (0,"any",""):
            pay,level,place=self.filtering
            lines.append(f"₹{pay:,}+ / month · {level} · {place or 'Anywhere'} · /jobfilters reset")
        if self.reasons and any(self.reasons):
            lines.append("★ Profile matches first")
        combined = self.mode in v.SCOPE and v.topic(self.query)
        if combined:
            lines.append("Boards + Sarkari Result")
        rows = []
        if total:
            lines.append(
                f"{total} {'match' if total == 1 else 'matches'} · Page {page + 1}/{pages}"
            )
            choices = []
            for i in range(page * PAGE, min(total, (page + 1) * PAGE)):
                j = self.hits[i]
                label = f"{i + 1}. {r.short(display(j.title), 78)}"
                tags = [j.employer, r.short(j.location, 52)]
                if vacancies:
                    tags.insert(0, "🟢 Open")
                    if j.detail_url and not j.can_apply():
                        tags.append("Check official portal")
                    if self.reasons and self.reasons[i]:
                        label += " ★"
                if j.fields.get("Total posts"):
                    tags.append(display(j.fields["Total posts"]) + " posts")
                if j.cached:
                    tags.append("Cached · up to 24h old")
                if j.kind != "job":
                    tags.append(ju.TYPES[j.kind])
                    if j.posted:
                        tags.append(j.posted.strftime("%d %b %Y"))
                elif j.end:
                    tags.append("Last date " + j.end.strftime("%d %b %Y"))
                lines.extend(["", label, display(" · ".join(t for t in tags if t))])
                lines.extend(self.checks(j))
                choices.append(self.button(str(i + 1), "open", i))
            rows.append(choices)
            nav = []
            if page:
                nav.append(self.button("‹ Previous", "page", page - 1))
            if page + 1 < pages:
                nav.append(self.button("Next ›", "page", page + 1))
            if nav:
                rows.append(nav)
        elif self.failed and len(self.failed) == self.total:
            lines.append("Sources unavailable. Please retry later.")
        else:
            lines.append(
                "No match among confirmed current openings. Try another role or location."
                if vacancies else "No matching notices. Try fewer words."
            )
        if self.incomplete:
            lines.append("Some application dates could not be checked. Tap Refresh to retry.")
        if self.failed:
            lines.append(
                "\nUnavailable · "
                + ", ".join(
                    "Sarkari Result index" if name == sarkari.NAME else name
                    for name in self.failed
                )
            )
        lines.append(
            "\nTap a number for details or type a new search."
            if total
            else "\nType a new search or tap Refresh."
        )
        rows.append(
            [
                self.button("Refresh", "refresh"),
                r.btn(
                    "Filters",
                    "govt" if self.mode not in v.PRIVATE else "private",
                ),
            ]
        )
        if self.mode in v.SCOPE and not combined:
            rows.append([self.button("Search Sarkari Result", "sr")])
        rows.append(r.back("jobs"))
        return "\n".join(lines), K(rows)

    async def details(self, session, i, part, db=None):
        j = self.hits[i]
        if j.detail_url:
            if j.kind != "job":
                header = [display(j.title), j.employer + " · " + ju.TYPES[j.kind]]
                if j.posted:
                    header.append("Posted " + j.posted.strftime("%d %b %Y"))
                if j.cached:
                    header.append("Cached notice · up to 24h old")
                if not j.fields and not j.cached:
                    try:
                        article = await sarkari.page(session, j.detail_url)

                        def get_dates():
                            return sarkari.collect(sarkari.soup(article)).get(
                                "Dates", ""
                            )

                        dates = await asyncio.to_thread(get_dates)
                        relevant = [
                            line
                            for line in dates.splitlines()
                            if re.search(
                                "result|admit|exam date|answer key|objection",
                                line,
                                re.IGNORECASE,
                            )
                        ]
                        if relevant:
                            j.fields["Important dates"] = display("\n".join(relevant))[
                                :850
                            ]
                    except sarkari.SOURCE_ERRORS:
                        pass
                info = "\n".join(k + " · " + value for k, value in j.fields.items())
                return self.pages(
                    j,
                    i,
                    part,
                    header,
                    (info + "\n\nVerify on the board's official notice board.").strip(),
                )
            loaded = j.sections is not None and not j.cached
            if not await sarkari.expand(session, j) and not ju.restore(db, j):
                header = [
                    r.short(display(j.title), 155),
                    j.employer + " · Full details unavailable",
                ]
                if j.cached:
                    header.append("Saved listing · up to 24h old")
                header.extend(quick_facts(j, j.fields))
                if j.posted:
                    header.append("Posted " + j.posted.strftime("%d %b %Y"))
                header.append("Check the official notice. Application link withheld.")
                body = [
                    section(k, j.fields[k])
                    for k in (*OVERVIEW, "Exam date", "Dates", "Vacancy breakdown")
                    if j.fields.get(k)
                ]
                j.apply = ""
                return self.pages(
                    j,
                    i,
                    part,
                    header,
                    "\n\n".join(body),
                    tabs=[self.button("Try again", "open", i)],
                )
            if not loaded:
                ju.remember(db, j)
            if j.end and j.end < v.today():
                return "Application deadline passed. Refresh the results.", K(
                    [[self.button("Refresh", "refresh")], r.back("jobs")]
                )
            if j.upcoming or (j.start and j.start > v.today()):
                return "Applications are not open yet. Refresh the results.", K(
                    [[self.button("Refresh", "refresh")], r.back("jobs")]
                )
            return self.notice(j, i, part)
        await v.registration_dates(session, j)
        if j.pdf and j.excerpt is None:
            try:
                j.excerpt = await v.read_pdf(session, j.pdf)
            except aiohttp.ClientError:
                j.excerpt = ""
            # Only use a clearly labelled deadline, never an arbitrary date in a PDF.
            if j.excerpt and not j.end:
                j.end = v.deadline(j.excerpt)
        if j.end and (j.end < v.today() or (j.closes_at and not j.can_apply())):
            return "Application deadline passed. Refresh the results.", K(
                [[self.button("Refresh", "refresh")], r.back("jobs")]
            )
        excerpt = j.excerpt or ""
        title = r.short(display(j.title), 220)
        heading = [
            title,
            display(
                j.employer + " · " + (r.short(j.location, 150) or "Location not listed")
            ),
        ]
        if j.cached:
            heading.append("Cached · up to 24h old. Refresh before applying.")
        fields = j.fields.copy()
        if j.start:
            fields["Registration starts"] = j.start.strftime("%d %b %Y")
        if j.posted:
            fields["Published"] = j.posted.strftime("%d %b %Y")
        fields["Last date"] = j.end.strftime("%d %b %Y") if j.end else "Not listed"
        for k, val in v.extracts(j.body + " " + excerpt, govt=j.govt).items():
            fields.setdefault(k, val)
        for label, pattern in (
            ("Age limit", r"\bage\b"),
            ("Application fees", "fee"),
            ("Qualifications", "education|qualification|eligibility"),
            ("Selection", "selection"),
        ):
            if not any(re.search(pattern, k, re.IGNORECASE) for k in fields):
                fields[label] = "Not listed"
        summary = [display(f"{r.short(k, 45)} · {val}") for k, val in fields.items()]
        if not any(
            re.search(r"\b(pay|salary|compensation)\b", k, re.IGNORECASE)
            for k in fields
        ):
            summary.append("Pay · Not listed")
        if j.govt and not j.end:
            summary.append(
                "Application status unconfirmed. Check dates before applying."
            )
        if not j.can_apply():
            summary.append(
                "Applications have not opened yet."
                if j.start and j.start > v.today()
                else "No active application link provided."
            )
        body = "\n".join(summary)
        if j.body and j.body != j.title:
            body += "\n\n" + display(j.body)
        if excerpt:
            body += "\n\nNotice extract · first pages\n" + display(excerpt)
        elif j.pdf:
            body += "\n\nNotice text unavailable. Only the listing details are shown."
        return self.pages(j, i, part, heading, body)

    def notice(self, j, i, part):
        """Keep each tab in the same Telegram message. Each supports pagination."""
        fields = j.sections or {}
        header = [r.short(display(j.title), 155)]
        if j.reference_date:
            header.append(
                "Offline reference from "
                + j.reference_date.strftime("%d %b %Y")
                + ". Live status unavailable. Refresh before applying."
            )
        elif j.cached:
            header.append("Cached · up to 24h old. Refresh before applying.")
        elif j.upcoming or (j.start and j.start > v.today()):
            header.append(
                "Applications not open yet."
                + (" Dates pending." if not j.start else "")
            )
        elif not j.can_apply():
            header.append("Application link unconfirmed.")
        else:
            header.append("🟢 Applications open")
        header.extend(quick_facts(j, fields))
        header.append(
            ("SarkariExam + " if j.employer == ju.PUBLISHER else "")
            + "Sarkari Result · Check the official notice."
        )
        tabs = [("Overview", OVERVIEW)]
        if fields.get("Dates"):
            tabs.append(("Dates", ("Dates",)))
        criteria = ("Vacancy breakdown", "Physical criteria", "Documents")
        if any(fields.get(k) for k in criteria):
            tabs.append(("Posts & criteria", criteria))
        tab, number = divmod(part, 1000)
        if tab >= len(tabs):
            tab, number = 0, 0
        body = [section(k, fields[k]) for k in tabs[tab][1] if fields.get(k)]
        if tab == 0:
            missing = [k for k in OVERVIEW if k != "Refund" and not fields.get(k)]
            if missing:
                body.append("Not listed · " + ", ".join(missing))
        nav = [
            self.button(label, "open", i, idx * 1000)
            for idx, (label, _) in enumerate(tabs)
            if idx != tab
        ]
        return self.pages(j, i, number, header, "\n\n".join(body), tab * 1000, nav)

    def pages(self, j, i, part, heading, body, offset=0, tabs=None):
        # Split at a word boundary and leave room for Unicode and heading.
        pieces = []
        while len(body) > 1450:
            end = body.rfind("\n", 950, 1450)
            if end < 0:
                end = body.rfind(" ", 1050, 1450)
            if end < 950:
                end = 1450
            pieces.append(body[:end].strip())
            body = body[end:].strip()
        pieces.append(body)
        part = max(0, min(len(pieces) - 1, part))
        checks = self.checks(j)
        if checks:
            heading.extend(checks)
            heading.append("Apply karne se pehle official notification zaroor padh lijiye 🙏")
        rows = []
        if len(pieces) > 1:
            nav = []
            if part:
                nav.append(self.button("‹ Earlier", "open", i, offset + part - 1))
            if part + 1 < len(pieces):
                nav.append(self.button("Read more ›", "open", i, offset + part + 1))
            rows.append(nav)
            heading.append(f"Details {part + 1}/{len(pieces)}")
        if tabs:
            rows.append(tabs)
        if prefs.is_opening(j):
            rows.append([self.button("📄 Documents", "docs", i)])
        if openings.active(j):
            rows.append([self.button("⭐ Save job","save",i)])
        if j.can_apply() and (v.safe_url(j.apply,j.govt) or (j.govt and j.apply in {portal[2] for portal in sarkari.PORTALS})):
            rows.append([B("Apply on website ↗", url=j.apply)])
        rows.append(
            [self.button("‹ Results", "page", i // PAGE), r.btn("Main menu", "home")]
        )
        text = ("\n".join(heading) + "\n\n" + pieces[part]).strip()
        return NoticeText(text) if j.detail_url else text, K(rows)


def register(update, ctx, mode, query, hits, missing, total):
    store = ctx.bot_data.setdefault("job_results", OrderedDict())
    while store and (
        len(store) >= 150 or next(iter(store.values())).until <= time.monotonic()
    ):
        store.popitem(last=False)
    token = secrets.token_hex(6)
    res = store[token] = Results(
        update.effective_user.id,
        update.effective_chat.id,
        mode,
        query,
        hits,
        missing,
        total,
        time.monotonic() + v.TTL,
        token,
    )
    return res


async def run(update, ctx, mode, query, edit, msg=None, refresh=False):
    if update.effective_chat.type != "private":
        await update.effective_message.reply_text("Open Jobs in a private chat.")
        return
    if mode == "imports":
        mode = "sr"
    query = " ".join(query.split())[:120]
    prefix = re.match(
        r"^(?:sr|sarkari\s*(?:exam|result))(?:\s+|$)", query, re.IGNORECASE
    )
    if mode in ("jobs", "govt", "sr") and prefix:
        mode, query = "sr", query[prefix.end() :]
    mode, query = ju.choose(mode, query)
    if mode not in ju.TYPES and prefs.eligible(update, ctx):
        await prefs.begin(update, ctx, edit, msg=msg, pending=(mode, query))
        return
    input_mode = mode
    if mode == "jobs":
        mode = auto_mode(query)
    if msg is None:
        msg = await update.message.reply_text("Finding jobs…")
    else:
        await edit(msg, "Finding jobs…")
    cache = ctx.bot_data.setdefault("feed_cache", {})
    if refresh and mode not in ju.TYPES:
        for key in v.filters(mode, query)[0]:
            # Collapse refresh bursts across users.
            entry = cache.get(("vacancy", key))
            if entry and entry[0] - time.monotonic() <= v.TTL - 30:
                cache.pop(("vacancy", key), None)
    db = ctx.bot_data.get("db")
    session = ctx.bot_data["session"]
    if mode in ju.TYPES:
        if time.monotonic() - cache.get("sync_time", -1e9) > (
            60 if refresh else ju.INTERVAL
        ):
            await ju.sync(session, db, cache)
        missing = [sarkari.NAME] if cache.get("sync_failed") else []
        hits, total = [], 1
    else:
        hits, missing, total = await v.search(session, cache, mode, query, r.request)
    hits, missing, total = ju.augment(db, mode, query, hits, missing, total)
    incomplete = False
    if mode not in ju.TYPES:
        hits, incomplete = await openings.current(session, cache, hits, refresh=refresh)
    reasons = ()
    if mode not in ju.TYPES and prefs.valid(update):
        selected = career.filters(db,update.effective_user.id)
        hits=[j for j in hits if career.accepts(j,selected)]
        hits, reasons = prefs.rank(
            db,
            hits,
            prefs.get(update, ctx),
            prefs.get_dob(db, ctx.bot.id, update.effective_user.id),
            prefs.get_place(db, ctx.bot.id, update.effective_user.id),
        )
    res = register(update, ctx, mode, query, hits, missing, total)
    res.reasons = reasons
    res.incomplete = incomplete
    if mode not in ju.TYPES and prefs.valid(update):
        res.filtering=selected
        res.profile = prefs.get(update, ctx)
        res.born = prefs.get_dob(db, ctx.bot.id, update.effective_user.id)
        res.place = prefs.get_place(db, ctx.bot.id, update.effective_user.id)
        urls = [j.detail_url for j in hits if j.detail_url]
        for start in range(0, len(urls), 400):
            batch = urls[start : start + 400]
            marks = ",".join("?" for _ in batch)
            for url, raw in db.execute(
                f"SELECT url,facts FROM fb_job_details WHERE url IN ({marks})", batch
            ):
                res.saved[url] = json.loads(raw)
    ctx.user_data["flow"] = {"mode": input_mode}
    await edit(msg, *res.listing(0))


async def callback(update, ctx, parts, edit):
    q = update.callback_query
    if update.effective_chat.type != "private":
        await q.answer("Use Jobs in private.", show_alert=True)
        return
    if parts[0] == "browse" and len(parts) == 2 and parts[1] in PRESETS:
        await q.answer()
        await run(update, ctx, *PRESETS[parts[1]], edit, msg=q.message)
        return
    res = ctx.bot_data.get("job_results", {}).get(parts[1]) if len(parts) == 5 else None
    if (
        not res
        or res.owner != update.effective_user.id
        or res.chat != update.effective_chat.id
        or res.until <= time.monotonic()
    ):
        await q.answer("Search expired. Open /jobs to search again.", show_alert=True)
        return
    if not all(x.isascii() and x.isdigit() and len(x) < 9 for x in parts[3:]):
        await q.answer("Invalid selection")
        return
    action = parts[2]
    i, part = map(int, parts[3:])
    if action=="save" and i<len(res.hits):
        return await q.answer(career.save(ctx.bot_data["db"],res.owner,res.hits[i]),show_alert=True)
    await q.answer()
    ctx.user_data["flow"] = {"mode": res.mode}
    if action == "sr" and res.mode in v.SCOPE:
        await run(update, ctx, "sr", res.query, edit, q.message)
    elif action == "refresh":
        await run(update, ctx, res.mode, res.query, edit, q.message, True)
    elif res.mode not in ju.TYPES and any(not openings.active(j) for j in res.hits):
        # Old buttons have positional IDs. Never shift them onto another vacancy.
        ctx.bot_data["job_results"].pop(res.token, None)
        await run(update, ctx, res.mode, res.query, edit, q.message, True)
    elif action == "page":
        await edit(q.message, *res.listing(i))
    elif action == "docs" and i < len(res.hits):
        job = res.hits[i]
        await edit(
            q.message,
            f"{r.short(display(job.title), 155)}\n\n"
            + prefs.documents(job, res.saved.get(job.detail_url)),
            K([[res.button("‹ Job details", "open", i)], r.back("jobs")]),
        )
    elif action == "open" and i < len(res.hits):
        await edit(
            q.message,
            *await res.details(
                ctx.bot_data["session"], i, part, ctx.bot_data.get("db")
            ),
        )
