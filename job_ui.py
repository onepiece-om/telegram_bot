"""Telegram job results. Only the application button is an external link."""

import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass

import aiohttp
from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K

import resources as r
import vacancies as v

PAGE = 5
NAMES = {
    "govt": "Government",
    "central": "Central Govt",
    "bihar": "Bihar Govt",
    "private": "Private",
    "remote": "Remote",
    "fresher": "Fresher",
    "intern": "Internships",
}
PRESETS = {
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
        if re.search(
            r"\b(govt|government|sarkari|central|bank jobs?|ssc|bpsc|bssc|btsc|upsc|ibps|rrb|cgl|chsl|railways?)\b|सरकारी",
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

    def button(self, label, action, index=0, part=0):
        return B(label, callback_data=f"job:{self.token}:{action}:{index}:{part}")

    def listing(self, page):
        total = len(self.hits)
        pages = max(1, (total + PAGE - 1) // PAGE)
        page = max(0, min(page, pages - 1))
        query = display(self.query) if self.query else "All listings"
        lines = [f"{NAMES[self.mode]} · {query}"]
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
                if j.end:
                    tags.append("Last date " + j.end.strftime("%d %b %Y"))
                if not j.can_apply():
                    tags.append(
                        "Opens " + j.start.strftime("%d %b")
                        if j.start and j.start > v.today()
                        else "Notice only"
                    )
                lines.extend(["", label, display(" · ".join(t for t in tags if t))])
                choices.append(self.button(str(i + 1), "open", i))
            rows.append(choices)
            nav = []
            if page:
                nav.append(self.button("‹ Previous", "page", page - 1))
            if page + 1 < pages:
                nav.append(self.button("Next ›", "page", page + 1))
            if nav:
                rows.append(nav)
        elif len(self.failed) == self.total:
            lines.append("Sources unavailable. Please retry later.")
        else:
            lines.append(
                "No match in the listings checked. Try fewer words or a different location."
            )
        if self.failed and len(self.failed) < self.total:
            lines.append("\nUnavailable · " + ", ".join(self.failed))
        lines.append(
            "\nTap a number for details or type a new search."
            if total
            else "\nType a new search or tap Refresh."
        )
        rows.append(
            [
                self.button("Refresh", "refresh"),
                r.btn("Filters", "govt" if self.mode in v.SCOPE else "private"),
            ]
        )
        rows.append(r.back("jobs"))
        return "\n".join(lines), K(rows)

    async def details(self, session, i, part):
        j = self.hits[i]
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
        fields = j.fields.copy()
        if j.start:
            fields["Registration starts"] = j.start.strftime("%d %b %Y")
        if j.posted:
            fields["Published"] = j.posted.strftime("%d %b %Y")
        fields["Last date"] = j.end.strftime("%d %b %Y") if j.end else "Not listed"
        for k, val in v.extracts(j.body + " " + excerpt).items():
            fields.setdefault(k, val)
        summary = [
            display(f"{r.short(k, 45)} · {r.short(str(val), 130)}")
            for k, val in fields.items()
        ]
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
        # Split at a word boundary and leave room for Unicode and heading.
        pieces = []
        while len(body) > 1450:
            end = body.rfind(" ", 1050, 1450)
            if end < 1050:
                end = 1450
            pieces.append(body[:end].strip())
            body = body[end:].strip()
        pieces.append(body)
        part = max(0, min(len(pieces) - 1, part))
        rows = []
        if len(pieces) > 1:
            nav = []
            if part:
                nav.append(self.button("‹ Earlier", "open", i, part - 1))
            if part + 1 < len(pieces):
                nav.append(self.button("Read more ›", "open", i, part + 1))
            rows.append(nav)
            heading.append(f"Details {part + 1}/{len(pieces)}")
        if j.can_apply():
            rows.append([B("Apply on website ↗", url=j.apply)])
        rows.append(
            [self.button("‹ Results", "page", i // PAGE), r.btn("Main menu", "home")]
        )
        return "\n".join(heading) + "\n\n" + pieces[part], K(rows)


async def run(update, ctx, mode, query, edit, msg=None, refresh=False):
    if update.effective_chat.type != "private":
        await update.effective_message.reply_text("Open Jobs in a private chat.")
        return
    query = " ".join(query.split())[:120]
    input_mode = mode
    if mode == "jobs":
        mode = auto_mode(query)
    if msg is None:
        msg = await update.message.reply_text("Finding jobs…")
    else:
        await edit(msg, "Finding jobs…")
    cache = ctx.bot_data.setdefault("feed_cache", {})
    if refresh:
        for key in v.filters(mode, query)[0]:
            # Collapse refresh bursts across users.
            entry = cache.get(("vacancy", key))
            if entry and entry[0] - time.monotonic() <= v.TTL - 30:
                cache.pop(("vacancy", key), None)
    hits, missing, total = await v.search(
        ctx.bot_data["session"], cache, mode, query, r.request
    )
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
    await q.answer()
    ctx.user_data["flow"] = {"mode": res.mode}
    if action == "refresh":
        await run(update, ctx, res.mode, res.query, edit, q.message, True)
    elif action == "page":
        await edit(q.message, *res.listing(i))
    elif action == "open" and i < len(res.hits):
        await edit(q.message, *await res.details(ctx.bot_data["session"], i, part))
