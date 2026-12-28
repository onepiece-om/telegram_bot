"""Private job filters, saved openings and explicitly requested updates."""

import hashlib, re, asyncio

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K
import chat_safety, job_profile as prefs, vacancies as v, openings, resources, job_updates as ju
import panel


def setup(db):
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_opt(uid INTEGER,kind TEXT,PRIMARY KEY(uid,kind))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_filters(uid INTEGER PRIMARY KEY,pay INTEGER,level TEXT,place TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_saved(uid INTEGER,ref TEXT,title TEXT,deadline TEXT,stamp INTEGER,PRIMARY KEY(uid,ref))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_digest(uid INTEGER,day TEXT,kind TEXT,PRIMARY KEY(uid,day,kind))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_delivered(uid INTEGER,ref TEXT,stamp INTEGER,PRIMARY KEY(uid,ref))"
        )


def signature(j):
    target = j.detail_url or (
        j.apply.split("?")[0] if "lever.co/" in j.apply else j.apply
    )
    return hashlib.sha256((target + "|" + v.normalize(j.title)).encode()).hexdigest()[
        :20
    ]


def save(db, uid, j):
    if not openings.active(j):
        return "Opening unavailable. Refresh first."
    with db:
        db.execute(
            "INSERT OR REPLACE INTO fb_saved VALUES(?,?,?,?,unixepoch())",
            (uid, signature(j), j.title[:100], j.end.isoformat() if j.end else ""),
        )
        db.execute(
            "DELETE FROM fb_saved WHERE uid=? AND rowid NOT IN (SELECT rowid FROM fb_saved WHERE uid=? ORDER BY rowid DESC LIMIT 20)",
            (uid, uid),
        )
    return "Saved · /saved to open · /alerts for deadline reminders"


def salary(job):
    data = {**job.fields, **(job.sections or {})}
    for k, val in data.items():
        if not re.search(r"salary|pay|ctc", k, re.I):
            continue
        t = str(val).lower().replace(",", "")
        if re.search(r"usd|dollar|eur|\$|per day|hour|weekly|pay level", t):
            continue
        m = re.search(r"(?:₹|inr|rs\.?|^)\s*(\d+(?:\.\d+)?)", t.strip())
        if not m:
            continue
        n = float(m[1])
        if not 0 < n < 1e9:
            continue
        if re.search(r"\blpa\b|lakh.{0,15}(?:year|annum|p\.?a)", t):
            return int(n * 100000 / 12)
        if re.search(r"year|annual|annum|/yr|\bp\.?a\b", t):
            return int(n / 12)
        if re.search(r"month|/mo\b|\bp\.?m\b", t):
            return int(n)
    return 0


def filters(db, uid):
    return db.execute(
        "SELECT pay,level,place FROM fb_filters WHERE uid=?", (uid,)
    ).fetchone() or (0, "any", "")


def accepts(job, settings):
    pay, level, place = settings
    if pay and salary(job) < pay:
        return False
    if place and (" " + v.normalize(place) + " ") not in (
        " " + v.normalize(job.location + " " + job.title) + " "
    ):
        return False
    if level == "any":
        return True
    text = " ".join(
        [job.title, job.body or "", str(job.fields.get("Experience", ""))]
    ).lower()
    fresh = bool(
        re.search(
            r"\b(freshers?|interns?|internship|trainee|entry.level|no experience|0\s*[-–]\s*\d+)",
            text,
        )
    )
    if level == "fresher":
        return fresh
    return not fresh and bool(
        re.search(r"\b(experienced|senior|manager|[1-9]\d*\+? years?)\b", text)
    )


def opt(db, uid, k):
    return bool(
        db.execute("SELECT 1 FROM fb_opt WHERE uid=? AND kind=?", (uid, k)).fetchone()
    )


def settings(db, uid, kind):
    if kind == "alerts":
        if chat_safety.restricted(db, uid):
            return (
                "Alerts are unavailable on this account.",
                K([[B("Turn all off", callback_data="career:off")]]),
            )
        rows = []
        for key, label in [
            ("jobs", "Daily job matches"),
            ("due", "Saved job deadlines"),
            ("news", "Owner updates"),
        ]:
            on = opt(db, uid, key)
            rows.append(
                [
                    B(
                        ("🟢 On" if on else "⚪ Off") + " · " + label,
                        callback_data="career:" + key + (":off" if on else ":on"),
                    )
                ]
            )
        return (
            "Alerts · Tap to change\nDaily matches use your /jobprofile and filters. Skip profile for general openings. Deadline reminders use /saved. Enabling an alert saves your ID. Known under-18 accounts cannot subscribe.",
            K(rows + [[B("Turn all off", callback_data="career:off")]]),
        )
    if kind == "filters":
        pay, level, place = filters(db, uid)
        return (
            f"Job filters · ₹{pay:,}+ per month · {level} · {place or 'Anywhere'}\n\nUse /jobfilters 25000 fresher Patna\nEnter 0 for any pay. Choose any, fresher or experienced. Location is optional. Only listings with matching pay information pass a minimum salary. Filters stay saved for searches and alerts.\nRun a fresh search after changing.",
            K(
                [
                    [
                        B(
                            f"₹{p//1000}k+" if p else "Any pay",
                            callback_data=f"career:pay:{p}",
                        )
                        for p in (0, 15000, 25000, 50000)
                    ],
                    [
                        B(x.title(), callback_data="career:level:" + x)
                        for x in ("any", "fresher", "experienced")
                    ],
                    [
                        B("Reset", callback_data="career:reset"),
                        B("Jobs", callback_data="hub:jobs"),
                    ],
                ]
            ),
        )
    rows = db.execute(
        "SELECT ref,title,deadline FROM fb_saved WHERE uid=? ORDER BY rowid DESC",
        (uid,),
    ).fetchall()
    keys = []
    for ref, title, deadline in rows:
        keys.append(
            [
                B(
                    title[:42] + (" · " + deadline if deadline else ""),
                    callback_data="career:view:" + ref,
                ),
                B("Remove", callback_data="career:remove:" + ref),
            ]
        )
    return (
        "Saved jobs · "
        + str(len(rows))
        + "/20\nTap a job to check the latest listing. Saved dates may change.\n/alerts for reminders.",
        K(keys + [[B("Jobs", callback_data="hub:jobs")]]),
    )


async def current(data, mode):
    session, db, cache = data["session"], data["db"], data["feed_cache"]
    hits, missing, total = await v.search(session, cache, mode, "", resources.request)
    merged = ju.augment(db, mode, "", hits, missing, total)[0]
    return (await openings.current(session, cache, merged))[0]


async def all_jobs(data):
    results = await asyncio.gather(
        *(current(data, m) for m in ("govt", "private")), return_exceptions=True
    )
    for part in results:
        if isinstance(part, Exception):
            panel.error(data, data.get("bot_id", 0), "Feed " + type(part).__name__)
    return {
        signature(j): j
        for part in results
        if isinstance(part, list)
        for j in part
        if openings.active(j)
    }


async def handle(update, ctx):
    if not panel.private(update):
        return
    db = ctx.bot_data["db"]
    uid = update.effective_user.id
    q = update.callback_query
    if q:
        a = q.data.split(":")[1:]
        kind = a[0] if a else "off"
        arg = a[1] if len(a) > 1 else ""
        if q.data == "alert:off":
            kind = "off"
        await q.answer()
    else:
        parts = update.message.text.split(maxsplit=1)
        kind = parts[0][1:].split("@")[0].lower().replace("jobfilters", "filters")
        arg = parts[1].strip() if len(parts) > 1 else ""
    if kind == "view":
        if not db.execute(
            "SELECT 1 FROM fb_saved WHERE uid=? AND ref=?", (uid, arg)
        ).fetchone():
            return
        jobs = await all_jobs(ctx.bot_data)
        job = jobs.get(arg)
        if not job:
            return await ctx.bot.send_message(
                chat_id=uid,
                text="Opening not confirmed. It may have closed or the source may be unavailable.",
            )
        import job_ui

        res = job_ui.register(
            update, ctx, "govt" if job.govt else "private", "", [job], [], 1
        )
        res.profile = prefs.get(update, ctx)
        res.born = prefs.get_dob(db, ctx.bot.id, uid)
        res.place = prefs.get_place(db, ctx.bot.id, uid)
        text, kb = await res.details(ctx.bot_data["session"], 0, 0, db)
    else:
        with db:
            if kind == "remove":
                db.execute("DELETE FROM fb_saved WHERE uid=? AND ref=?", (uid, arg))
                kind = "saved"
            elif kind in ("jobs", "due", "news", "off"):
                if kind == "off":
                    db.execute("DELETE FROM fb_opt WHERE uid=?", (uid,))
                elif arg == "off":
                    db.execute("DELETE FROM fb_opt WHERE uid=? AND kind=?", (uid, kind))
                elif arg == "on" and not chat_safety.restricted(db, uid):
                    db.execute("INSERT OR IGNORE INTO fb_opt VALUES(?,?)", (uid, kind))
                kind = "alerts"
            elif kind == "reset" or (kind == "filters" and arg.lower() == "reset"):
                db.execute("DELETE FROM fb_filters WHERE uid=?", (uid,))
                kind = "filters"
            elif kind in ("pay", "level") or (kind == "filters" and arg):
                pay, level, place = filters(db, uid)
                if kind == "pay" and arg in ("0", "15000", "25000", "50000"):
                    pay = int(arg)
                elif kind == "level" and arg in ("any", "fresher", "experienced"):
                    level = arg
                else:
                    m = re.fullmatch(
                        r"([0-9]{1,7})\s+(any|fresher|experienced)(?:\s+([a-zA-Z \u0900-\u097f-]{2,45}))?",
                        arg,
                        re.I,
                    )
                    if not m:
                        return await ctx.bot.send_message(
                            chat_id=uid,
                            text="Use /jobfilters 25000 fresher Patna or /jobfilters reset",
                        )
                    pay, level, place = int(m[1]), m[2].lower(), (m[3] or "").strip()
                db.execute(
                    "INSERT OR REPLACE INTO fb_filters VALUES(?,?,?,?)",
                    (uid, pay, level, place),
                )
                kind = "filters"
        text, kb = settings(db, uid, kind)
    if (
        q
        and q.data.startswith("career:")
        and q.data not in ("career:alerts", "career:filters", "career:saved")
        and kind != "view"
        and not q.data.startswith(
            ("career:news:off", "career:jobs:off", "career:due:off")
        )
    ):
        from bot_final import edit

        return await edit(q.message, text, kb)
    await ctx.bot.send_message(
        chat_id=uid, text=text, reply_markup=kb, disable_web_page_preview=True
    )


def matches(db, bot, uid, jobs):
    profile = db.execute(
        "SELECT status,field,edu FROM job_preferences WHERE bot=? AND uid=?", (bot, uid)
    ).fetchone()
    config = filters(db, uid)
    items = [j for j in jobs if accepts(j, config)]
    if profile and profile[0]:
        born = prefs.get_dob(db, bot, uid)
        items, reasons = prefs.rank(
            db, items, profile, born, prefs.get_place(db, bot, uid)
        )
        items = [
            j
            for j, why in zip(items, reasons)
            if why
            and not any(
                line.startswith(("❌", "⚠️")) for line in prefs.checks(j, profile, born)
            )
        ]
    return items


async def daily(app, now=None):
    import alerts

    db = app.bot_data["db"]
    local = now or v.datetime.now(v.IST)
    if not 10 <= local.hour < 20:
        return
    day = local.date().isoformat()
    with db:
        db.execute("DELETE FROM fb_digest WHERE day<?", (day,))
        db.execute("DELETE FROM fb_delivered WHERE stamp<unixepoch()-2592000")
    pending = [
        (uid, k)
        for uid, k in db.execute(
            "SELECT uid,kind FROM fb_opt WHERE kind IN ('jobs','due') AND NOT EXISTS(SELECT 1 FROM fb_digest d WHERE d.uid=fb_opt.uid AND d.kind=fb_opt.kind AND day=?)",
            (day,),
        )
        if not chat_safety.restricted(db, uid)
    ]
    if not pending:
        return
    jobs = await all_jobs(app.bot_data)
    if not jobs:
        return
    for uid, k in pending:
        await asyncio.sleep(0)
        if not opt(db, uid, k) or chat_safety.restricted(db, uid):
            continue
        if k == "due":
            saved = {
                ref
                for ref, in db.execute("SELECT ref FROM fb_saved WHERE uid=?", (uid,))
            }
            items = [
                j
                for ref, j in jobs.items()
                if ref in saved and j.end and (j.end - local.date()).days in (0, 1)
            ]
            heading = "⏳ Saved jobs · closing today or tomorrow"
        else:
            delivered = {
                ref
                for ref, in db.execute(
                    "SELECT ref FROM fb_delivered WHERE uid=?", (uid,)
                )
            }
            items = matches(
                db,
                app.bot.id,
                uid,
                [j for ref, j in jobs.items() if ref not in delivered],
            )[:5]
            heading = "💼 Current openings · check eligibility"
        if not items:
            continue
        body = (
            heading
            + "\n\n"
            + "\n".join(
                "• " + j.title[:95] + (" · " + j.end.isoformat() if j.end else "")
                for j in items
            )
        )
        kb = K(
            [
                [
                    B(
                        "Saved jobs" if k == "due" else "View jobs",
                        callback_data="career:saved" if k == "due" else "hub:jobs",
                    )
                ],
                [B("Alert settings", callback_data="career:alerts")],
            ]
        )
        if await alerts.broadcast(app.bot, db, [uid], body, kb, kind=k):
            with db:
                db.execute(
                    "INSERT OR IGNORE INTO fb_digest VALUES(?,?,?)", (uid, day, k)
                )
                if k == "jobs":
                    db.executemany(
                        "INSERT OR REPLACE INTO fb_delivered VALUES(?,?,unixepoch())",
                        [(uid, signature(j)) for j in items],
                    )
