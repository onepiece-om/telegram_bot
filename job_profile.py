"""Opt-in job preferences. Only fixed-choice codes are persisted."""

import json
import re
import secrets
import time
from datetime import date

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K

import hub
import vacancies as v

WORK = {
    "student": "Student",
    "fresh": "Fresher",
    "employed": "Job kar raha hoon",
    "self": "Self-employed",
    "seeking": "Job dhoondh raha hoon",
    "any": "Skip",
}
FIELD = {
    "accounts": "Accounts & Finance",
    "bank": "Banking & Insurance",
    "sales": "Sales & Marketing",
    "tech": "IT & Software",
    "eng": "Engineering",
    "trade": "Technician & Trades",
    "office": "Office & Admin",
    "teach": "Teaching",
    "health": "Healthcare",
    "forces": "Police & Defence",
    "rail": "Railways",
    "design": "Design & Media",
    "manage": "HR & Management",
    "supply": "Logistics & Delivery",
    "agri": "Agriculture",
    "law": "Law & Legal",
    "service": "Customer Support",
    "any": "Other / Skip",
}
EDU = {
    "school": "Below 10th",
    "ten": "10th",
    "twelve": "12th",
    "iti": "ITI",
    "dip": "Diploma / Polytechnic",
    "ba": "BA",
    "com": "BCom",
    "sc": "BSc",
    "tech": "BE / BTech",
    "bca": "BCA",
    "bba": "BBA",
    "bed": "BEd",
    "grad": "Other graduate",
    "mba": "MBA",
    "mca": "MCA",
    "master": "Other postgraduate",
    "phd": "PhD",
    "any": "Other / Skip",
}
OPTIONS = {"status": WORK, "field": FIELD, "edu": EDU}
PROMPT = {
    "status": "1/3 · Abhi aap kya karte hain?",
    "field": "2/3 · Aapka kaam ya pasand ki field kya hai?",
    "edu": "3/3 · Aapki highest completed qualification kya hai?",
}
TERMS = {
    "accounts": r"account(?:s|ant|ancy|ing)?|bookkeep\w*|audit\w*|taxation|finance|financial|gst|tally|लेखाकार",
    "bank": r"bank\w*|ibps|sbi|insurance|lic|बैंक",
    "sales": r"sales|marketing|business development|retail|brand executive|field executive|merchandis\w*",
    "tech": r"software|programmer|developer|devops|computer|data (?:scientist|engineer|analyst)|cyber security|information technology|network engineer|web design\w*|it (?:manager|officer|support|specialist)",
    "eng": r"engineer\w*|civil|mechanical|electrical|electronics|technologist|junior engineer|je|अभियंता",
    "trade": r"iti|trade|technician\w*|apprentice\w*|electrician|fitter|welder|machinist|mechanic",
    "office": r"office|cler\w*|assistant|data entry|steno\w*|typist|administrati\w*|secretary|ldc|udc|chsl|लिपिक",
    "teach": r"teach\w*|professor|instructor|lecturer|faculty|tutor|tgt|pgt|prt|education|शिक्षक",
    "health": r"medical|doctor|nurs\w*|pharma\w*|health\w*|hospital|clinical|surgeon|paramedical|anm|gnm|चिकित्सा",
    "forces": r"police|defence|constable|sub inspector|cisf|bsf|crpf|army|navy|air force|agniveer|पुलिस",
    "rail": r"rrb|rrc|railways?|रेलवे",
    "design": r"design\w*|graphic\w*|editor|animation|video|media|creative|illustrator",
    "manage": r"hr|human resources|management|manager|recruiter|talent acquisition",
    "supply": r"logistics|supply chain|delivery|warehouse|driver|transport|inventory|courier",
    "agri": r"agri\w*|farming|horticultur\w*|कृषि",
    "law": r"legal|lawyer|advocate|law|judicial|prosecutor",
    "service": r"customer (?:support|service|care|success)|call centre|call center|bpo|helpdesk",
}
STUDIES = {
    "school": r"8th|class 8|middle pass|eighth pass",
    "ten": r"10th|class 10|matric(?:ulation)?|mts|high school|दसवीं|मैट्रिक",
    "twelve": r"12th|class 12|10 2|intermediate|higher secondary|chsl|बारहवीं|इंटरमीडिएट",
    "iti": r"iti|industrial training institute|ncvt|scvt",
    "dip": r"diploma|polytechnic",
    "ba": r"ba|b a|bachelor of arts",
    "com": r"bcom|bachelor of commerce|commerce graduate",
    "sc": r"bsc|bachelor of science",
    "tech": r"btech|b e|bachelor of (?:technology|engineering)|engineering degree",
    "bca": r"bca|bachelor of computer applications",
    "bba": r"bba|bachelor of business administration",
    "bed": r"bed|bachelor of education",
    "mba": r"mba|master of business administration",
    "mca": r"mca|master of computer applications",
    "master": r"postgraduate|post graduate|master s|masters|mtech|mcom|स्नातकोत्तर",
    "phd": r"phd|ph d|doctorate",
}
GENERAL = r"(?<!post )graduate|graduation|cgl|bachelor(?: s)? degree|any degree|स्नातक"
STARTER = r"intern(?:ship|s)?|trainee|fresher\w*|entry level|apprentice\w*|no experience|0 to 1 year"
GRADS = {
    "ba",
    "com",
    "sc",
    "tech",
    "bca",
    "bba",
    "bed",
    "grad",
    "mba",
    "mca",
    "master",
    "phd",
}


def setup(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS job_preferences(
             bot INTEGER, uid INTEGER, status TEXT, field TEXT, edu TEXT,
             PRIMARY KEY(bot,uid))""")
        db.execute("""CREATE TABLE IF NOT EXISTS job_dob(
             bot INTEGER, uid INTEGER, dob TEXT, PRIMARY KEY(bot,uid))""")
        db.execute("""CREATE TABLE IF NOT EXISTS job_place(
             bot INTEGER, uid INTEGER, city TEXT, state TEXT, PRIMARY KEY(bot,uid))""")


def get_dob(db, bot, uid):
    row = db.execute(
        "SELECT dob FROM job_dob WHERE bot=? AND uid=?", (bot, uid)
    ).fetchone()
    return date.fromisoformat(row[0]) if row else None


def save_dob(db, bot, uid, dob):
    with db:
        db.execute(
            "INSERT OR REPLACE INTO job_dob VALUES(?,?,?)", (bot, uid, dob.isoformat())
        )


def years(born, on):
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def parse_dob(text):
    m = re.fullmatch(r"\s*(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\s*", text)
    if not m:
        return None
    try:
        born = date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        return None
    return born if 10 <= years(born, v.today()) <= 80 else None


def get(update, ctx):
    return (
        ctx.bot_data["db"]
        .execute(
            "SELECT status,field,edu FROM job_preferences WHERE bot=? AND uid=?",
            (ctx.bot.id, update.effective_user.id),
        )
        .fetchone()
    )


def save(db, bot, uid, values):
    with db:
        if values is None or not values[0]:
            db.execute("DELETE FROM job_dob WHERE bot=? AND uid=?", (bot, uid))
            db.execute("DELETE FROM job_place WHERE bot=? AND uid=?", (bot, uid))
        if values is None:
            db.execute("DELETE FROM job_preferences WHERE bot=? AND uid=?", (bot, uid))
        else:
            db.execute(
                "INSERT OR REPLACE INTO job_preferences VALUES(?,?,?,?,?)",
                (bot, uid, *values),
            )


def valid(update):
    u, c = update.effective_user, update.effective_chat
    return bool(u and not u.is_bot and c and c.type == "private" and c.id == u.id)


def eligible(update, ctx):
    return valid(update) and get(update, ctx) is None


def summary(values):
    return (
        "\n".join(
            f"{label} · {opts[val]}"
            for (label, opts), val in zip(
                [("Work", WORK), ("Field", FIELD), ("Education", EDU)], values
            )
            if val != "any"
        )
        or "No preferences selected."
    )


def dob_line(flow):
    born = flow.get("dob")
    text = f"\nDate of birth · {born:%d-%m-%Y}" if born else ""
    place = flow.get("place")
    if place:
        text += "\nLocation · " + ", ".join(x for x in place if x)
    return text


async def text_input(update, ctx, flow):
    """Typed date of birth or location. False when neither was asked for."""
    if flow.get("stage") == "place":
        place = parse_place(update.message.text)
        if not place:
            await update.message.reply_text(
                "State ka poora naam likhiye, jaise Bihar ya Patna, Bihar"
            )
            return True
        flow["place"] = place
        if flow["back_to"] == "manage":
            uid = update.effective_user.id
            save_place(ctx.bot_data["db"], ctx.bot.id, uid, place)
            clear_results(ctx, uid)
        text, kb = screen(flow, flow["back_to"])
        await update.message.reply_text(text, reply_markup=kb)
        return True
    if flow.get("stage") != "dob":
        return False
    born = parse_dob(update.message.text)
    if not born:
        await update.message.reply_text("Date is tarah likhiye: 15-08-2000")
        return True
    flow["dob"] = born
    if flow["back_to"] == "manage":
        uid = update.effective_user.id
        save_dob(ctx.bot_data["db"], ctx.bot.id, uid, born)
        clear_results(ctx, uid)
    text, kb = screen(flow, flow["back_to"])
    await update.message.reply_text(text, reply_markup=kb)
    return True


def screen(flow, stage):
    token = secrets.token_hex(5)
    flow.update(stage=stage, token=token)

    def button(label, action):
        return B(label, callback_data=f"pref:{token}:{action}")

    if stage == "consent":
        text = (
            "💼 Aapke liye relevant jobs pehle dikhayein?\n\n"
            "Aapki permission se FindBuddy aapka work status, field aur padhai Telegram ID ke saath save karega. "
            "In choices se Government Jobs aur Private Jobs ka order badlega. Baaki jobs bhi dikhengi. "
            "Behtar match ke liye date of birth aur location aap chahein to add kar sakte hain.\n\n"
            "Profile employers, job websites ya support group ko nahi bheji jaayegi. "
            "Skip par sirf aapki Skip choice yaad rahegi. /jobprofile se kabhi bhi badlein ya delete karein."
        )
        rows = [
            [button("Haan, set up karein", "yes")],
            [button("Skip · All jobs", "skip")],
        ]
    elif stage in OPTIONS:
        text = PROMPT[stage] + "\nNeeche se ek option chunein."
        opts = [button(label, code) for code, label in OPTIONS[stage].items()]
        rows = [opts[i : i + 2] for i in range(0, len(opts), 2)]
        if stage != "status":
            rows.append([button("‹ Back", "back")])
    elif stage == "place":
        text = (
            "📍 Apna state likhiye, jaise Bihar ya Patna, Bihar\n\n"
            "Yeh aapki Telegram ID ke saath sirf job matching ke liye save hoga. "
            "Profile delete karne par yeh bhi delete ho jayega."
        )
        rows = [[button("‹ Back", "back")]]
    elif stage == "dob":
        text = (
            "🎂 Apni date of birth likhiye, jaise 15-08-2000\n\n"
            "Yeh aapki Telegram ID ke saath sirf age match ke liye save hogi. "
            "Profile delete karne par yeh bhi delete ho jayegi."
        )
        rows = [[button("‹ Back", "back")]]
    elif stage == "review":
        text = (
            "Job profile save karein?\n\n"
            + summary(flow["answers"])
            + dob_line(flow)
            + "\n\nMatches suggestions hain. Eligibility official notice se check karein."
        )
        rows = [
            [button("Save & continue", "save")],
            [button("🎂 Date of birth", "dob"), button("📍 Location", "place")],
            [button("‹ Back", "back")],
        ]
    elif stage == "manage":
        text = (
            "💼 Job profile\n\n"
            + summary(flow["current"])
            + dob_line(flow)
            + "\n\nYour choices apply to Government and Private jobs."
        )
        rows = [
            [button("Edit profile", "edit"), button("Delete profile", "delete")],
            [button("🎂 Date of birth", "dob"), button("📍 Location", "place")],
        ]
    else:
        text = "Saved job preferences delete karein? Agli search pe dobara consent poochha jayega."
        rows = [
            [button("Haan, delete karein", "confirm"), button("Keep profile", "keep")]
        ]
    if stage == "consent" and flow.get("current") and not flow["current"][0]:
        rows.append([button("Forget Skip choice", "delete")])
    rows.append([button("Cancel", "cancel")])
    return text, K(rows)


async def begin(update, ctx, edit, msg=None, pending=None):
    if not valid(update):
        await update.effective_message.reply_text(
            "Please open /jobprofile in private chat."
        )
        return
    flow = hub.state_for(update, ctx)
    flow.clear()
    current = get(update, ctx)
    flow.update(
        mode="jobprefs",
        pending=pending,
        answers=[],
        current=current,
        dob=get_dob(ctx.bot_data["db"], ctx.bot.id, update.effective_user.id),
        place=get_place(ctx.bot_data["db"], ctx.bot.id, update.effective_user.id),
        until=time.monotonic() + 600,
    )
    view = screen(flow, "manage" if current and current[0] else "consent")
    if msg:
        await edit(msg, *view)
    else:
        await update.message.reply_text(view[0], reply_markup=view[1])


def clear_results(ctx, uid):
    store = ctx.bot_data.get("job_results", {})
    for k in list(store):
        if store[k].owner == uid:
            del store[k]


async def handle(update, ctx, parts, edit):
    q = update.callback_query
    flow = hub.state_for(update, ctx)
    if (
        not valid(update)
        or len(parts) != 3
        or flow.get("mode") != "jobprefs"
        or parts[1] != flow.get("token")
        or flow.get("until", 0) < time.monotonic()
    ):
        if flow.get("mode") == "jobprefs" and flow.get("until", 0) < time.monotonic():
            flow.clear()
        await q.answer("This step expired. Open /jobs again.", show_alert=True)
        return
    stage, action = flow["stage"], parts[2]
    answers = flow["answers"]
    values = None
    next_stage = None
    if action == "cancel":
        await q.answer()
        await edit(q.message, *hub.screen(flow, "jobs"))
        return
    if stage in ("manage", "review") and action == "dob":
        flow["back_to"] = next_stage = stage
        next_stage = "dob"
    elif stage in ("manage", "review") and action == "place":
        flow["back_to"] = stage
        next_stage = "place"
    elif stage in ("dob", "place") and action == "back":
        next_stage = flow["back_to"]
    elif stage == "manage" and action in ("edit", "delete"):
        next_stage = "consent" if action == "edit" else "confirm"
    elif (
        stage == "consent"
        and action == "delete"
        and flow.get("current")
        and not flow["current"][0]
    ):
        next_stage = "confirm"
    elif stage == "confirm" and action == "keep":
        next_stage = "manage" if flow["current"][0] else "consent"
    elif stage == "consent" and action == "yes":
        next_stage = "status"
    elif stage == "consent" and action == "skip":
        values = (None, None, None)
    elif stage in OPTIONS and action in OPTIONS[stage]:
        answers.append(action)
        next_stage = ("status", "field", "edu", "review")[len(answers)]
    elif stage in ("field", "edu", "review") and action == "back":
        answers.pop()
        next_stage = ("status", "field", "edu")[len(answers)]
    elif stage == "review" and action == "save":
        values = (
            tuple(answers) if any(a != "any" for a in answers) else (None, None, None)
        )
    elif not (stage == "confirm" and action == "confirm"):
        await q.answer("Please use the current buttons.", show_alert=True)
        return
    await q.answer()
    if next_stage:
        await edit(q.message, *screen(flow, next_stage))
        return
    uid = update.effective_user.id
    save(ctx.bot_data["db"], ctx.bot.id, uid, values)
    clear_results(ctx, uid)
    if values and values[0] and flow.get("dob"):
        save_dob(ctx.bot_data["db"], ctx.bot.id, uid, flow["dob"])
    if values and values[0] and flow.get("place"):
        save_place(ctx.bot_data["db"], ctx.bot.id, uid, flow["place"])
    pending = flow.get("pending")
    flow.clear()
    if pending:
        return pending
    status = (
        "Profile deleted."
        if values is None
        else ("Preferences saved." if values[0] else "Personalisation off.")
    )
    text, kb = hub.screen(flow, "jobs")
    await edit(q.message, status + "\n\n" + text, kb)


def has(pattern, text):
    return bool(pattern and re.search(r"\b(?:" + pattern + r")\b", text))


def score(job, profile, qualification=""):
    status, field, edu = profile
    title = v.normalize(job.title)
    role = title + " " + v.normalize(job.employer)
    text = (
        role
        + " "
        + v.normalize(
            " ".join(
                [
                    str(job.body or "")[:4800],
                    qualification,
                    str(job.excerpt or "")[:1000],
                    *map(str, job.fields.values()),
                ]
            )
        )
    )
    points = 0
    reasons = []
    pattern = TERMS.get(field)
    if has(pattern, role):
        points += 6
        reasons.append("Field")
    elif has(pattern, text):
        points += 1
        reasons.append("Field")
    if has(STUDIES.get(edu), text):
        points += 5
        reasons.append("Education")
    elif edu in GRADS and has(GENERAL, text):
        points += 2
        reasons.append("Graduate")
    if status in ("student", "fresh") and has(STARTER, text):
        points += 3
        reasons.append("Entry level")
    if status in ("employed", "self") and has(
        r"experienced|senior|manager|team lead|years? (?:of )?experience", text
    ):
        points += 1
        reasons.append("Experience")
    return points, " + ".join(reasons)


def stage(job):
    """0 = open now, 1 = not confirmed or upcoming, 2 = notice or saved copy."""
    if job.kind != "job" or job.cached or job.reference_date:
        return 2
    if job.upcoming or (job.start and job.start > v.today()):
        return 1
    if (job.end and job.end >= v.today()) or job.can_apply():
        return 0
    return 1 if job.detail_url else 2


def is_opening(job):
    """False for plain notices, which nobody can apply to."""
    return job.kind == "job" and bool(
        not job.govt or job.detail_url or job.end or job.can_apply()
    )


SPECIAL = {"iti", "dip", "ba", "com", "sc", "tech", "bca", "bba", "bed",
           "mba", "mca", "master", "phd"}


def qualification(edu, text):
    """True or False only when the listing states it clearly, else None."""
    text = re.sub(r"\bb (com|sc|tech|a|ed|ca|ba)\b", r"b\1", v.normalize(text))
    found = {code for code, pattern in STUDIES.items() if has(pattern, text)}
    general = has(GENERAL, text)
    if edu in found:
        return True
    if found & SPECIAL:
        return None if general else False
    if general:
        return edu in GRADS
    higher = GRADS | {"twelve"}
    if "twelve" in found:
        return edu in higher
    if "ten" in found:
        return edu in higher | {"ten", "iti", "dip"}
    return None


def age_limit(text):
    """(lowest min, highest min), (lowest max, highest max), cut-off date."""
    low = [int(x) for x in re.findall(r"(?:min\w*|lower)\D{0,20}?\b(\d{2})\b", text, re.I)]
    high = [int(x) for x in re.findall(r"(?:max\w*|upper)\D{0,20}?\b(\d{2})\b", text, re.I)]
    for a, b in re.findall(r"(?<![\d/.-])(\d{2})\s*(?:-|–|to)\s*(\d{2})(?![\d/.-])", text):
        low.append(int(a))
        high.append(int(b))
    if not low or not high:
        return None
    m = re.search(r"\bon\s*:?\s*(\d{1,2}[\s/.-]+(?:\d{1,2}|[A-Za-z]{3,9})[\s/.-]+\d{4})", text, re.I)
    return (min(low), max(low)), (min(high), max(high)), cutoff(m[1]) if m else None


def cutoff(text):
    day, month, year = re.split(r"[\s/.-]+", text)
    names = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    try:
        number = int(month) if month.isdigit() else names.index(month[:3].lower()) + 1
        return date(int(year), number, int(day))
    except ValueError:
        return None


def checks(job, profile, born, saved=None):
    """Lines telling the user how one vacancy compares with their profile."""
    if not profile or not profile[0] or not is_opening(job):
        return []
    facts = {**(saved or {}), **job.fields, **(job.sections or {})}
    lines = []
    if profile[2] not in ("any", "grad"):
        edu = profile[2]
    else:
        edu = "grad" if profile[2] == "grad" else None
    if edu:
        ok = qualification(edu, f"{job.title} {facts.get('Qualifications') or facts.get('Education') or ''}")
        if ok is True:
            lines.append("✅ Aapki qualification is job ke liye sahi hai")
        elif ok is False:
            lines.append("❌ Is job ke liye alag qualification maangi gayi hai")
        else:
            lines.append("ℹ️ Qualification official notification mein dekh lijiye")
    if born:
        limit = age_limit(str(facts.get("Age limit") or facts.get("Age") or ""))
        if not limit:
            lines.append("ℹ️ Age limit official notification mein dekh lijiye")
            return lines
        low, high, on = limit
        age = years(born, on or v.today())
        note = "" if on else " (aaj ke hisaab se)"
        if low[1] <= age <= high[0]:
            lines.append("✅ Aapki age bhi limit ke andar hai" + note)
        elif age < low[0] or age > high[1]:
            lines.append(
                f"⚠️ Aapki age {age}, limit {low[0]}-{high[1]}{note}. "
                "Category ke hisaab se chhoot mil sakti hai"
            )
        else:
            lines.append("ℹ️ Post ke hisaab se age limit alag hai, notification dekh lijiye")
    return lines


# State -> words that identify its vacancies in a title or location.
STATES = {
    "Andhra Pradesh": "appsc", "Arunachal Pradesh": "", "Assam": "apsc",
    "Bihar": "patna|bpsc|bssc|btsc", "Chhattisgarh": "cgpsc", "Goa": "",
    "Gujarat": "gpsc|gsssb", "Haryana": "hssc|hpsc", "Himachal Pradesh": "hppsc",
    "Jharkhand": "jpsc|jssc", "Karnataka": "kpsc", "Kerala": "",
    "Madhya Pradesh": "mppsc|mpesb", "Maharashtra": "mpsc", "Manipur": "",
    "Meghalaya": "", "Mizoram": "", "Nagaland": "", "Odisha": "opsc|ossc",
    "Punjab": "ppsc|pspcl|psssb", "Rajasthan": "rpsc|rssb|rsmssb", "Sikkim": "",
    "Tamil Nadu": "tnpsc", "Telangana": "tspsc", "Tripura": "",
    "Uttar Pradesh": "up police|uppsc|upsssc", "Uttarakhand": "ukpsc|uksssc",
    "West Bengal": "wbpsc", "Delhi": "dsssb", "Jammu and Kashmir": "jkssb|jkpsc",
    "Ladakh": "", "Chandigarh": "", "Puducherry": "",
}


def mentions(state, text):
    pattern = state.lower()
    if STATES[state]:
        pattern += "|" + STATES[state]
    return bool(re.search(r"\b(?:" + pattern + r")\b", text))


def parse_place(text):
    """'Bihar' or 'Patna, Bihar' -> (city, state). None if the state is unknown."""
    parts = [" ".join(x.split()) for x in text.split(",")]
    state = next((s for s in STATES if s.lower() == parts[-1].lower()), None)
    city = parts[0].title() if len(parts) == 2 else ""
    if not state or len(parts) > 2 or (city and not re.fullmatch(r"[A-Za-z .-]{2,30}", city)):
        return None
    return city, state


def area(job, place):
    """0 own city, 1 own state, 2 open or unknown, 3 another state."""
    if not place:
        return 2
    city, state = place
    text = f"{job.title} {job.employer} {job.location}".lower()
    if city and re.search(r"\b" + re.escape(city.lower()) + r"\b", text):
        return 0
    if mentions(state, text):
        return 1
    return 3 if any(mentions(other, text) for other in STATES) else 2


def area_line(job, place):
    if not place or job.kind != "job":
        return []
    rank_ = area(job, place)
    if rank_ < 2:
        return ["📍 Aapke " + ("shehar" if rank_ == 0 else "state") + " ki job hai"]
    if rank_ == 3:
        return ["📍 Doosre state ki job hai, domicile rules dekh lijiye"]
    return []


def documents(job, saved=None):
    """A preparation checklist. The official notification is the real list."""
    facts = {**(saved or {}), **job.fields, **(job.sections or {})}
    need = v.normalize(f"{job.title} {facts.get('Qualifications') or facts.get('Education') or ''}")
    need = re.sub(r"\bb (com|sc|tech|a|ed|ca|ba)\b", r"b\1", need)
    found = {code for code, pattern in STUDIES.items() if has(pattern, need)}
    items = [
        "Passport size photo aur signature (notification wale size mein)",
        "Aadhaar ya koi aur photo ID",
        "10th certificate (date of birth ke liye)",
    ]
    if "twelve" in found:
        items.append("12th marksheet aur certificate")
    if "iti" in found:
        items.append("ITI / NCVT certificate")
    if "dip" in found:
        items.append("Diploma marksheet aur certificate")
    if found & GRADS or has(GENERAL, need):
        items.append("Graduation marksheet aur degree")
    if found & {"mba", "mca", "master", "phd"}:
        items.append("Post graduation marksheet aur degree")
    items += [
        "Category certificate (SC, ST, BC, EBC, EWS), agar laagu ho",
        "Domicile / residence certificate, agar maanga gaya ho",
        "Experience certificate, agar maanga gaya ho",
    ]
    return (
        "📄 Documents taiyaar rakhiye\n\n"
        + "\n".join("• " + item for item in items)
        + "\n\nYeh aam checklist hai. Sahi list official notification mein hi milegi."
    )


def get_place(db, bot, uid):
    return db.execute(
        "SELECT city,state FROM job_place WHERE bot=? AND uid=?", (bot, uid)
    ).fetchone()


def save_place(db, bot, uid, place):
    with db:
        db.execute("INSERT OR REPLACE INTO job_place VALUES(?,?,?,?)", (bot, uid, *place))


def rank(db, hits, profile, born=None, place=None):
    if not profile or not profile[0] or not hits:
        return sorted(hits, key=stage), ()
    # Read already-fetched qualifications without reusing a cached application URL.
    cached = {}
    saved = {}
    urls = {row.detail_url for row in hits if row.detail_url and not row.sections}
    if urls:
        wanted = list(urls)
        for start in range(0, len(wanted), 400):
            batch = wanted[start : start + 400]
            placeholders = ",".join("?" for _ in batch)
            for url, raw, seen in db.execute(
                f"SELECT url,facts,seen FROM fb_job_details WHERE url IN ({placeholders})",
                batch,
            ):
                saved[url] = json.loads(raw)
                if seen >= time.time() - 86400:
                    cached[url] = saved[url].get("Qualifications", "")
    ranked = []
    for job in hits:
        q = (job.sections or {}).get("Qualifications") or cached.get(job.detail_url, "")
        points, reason = score(job, profile, q)
        misfit = any(
            line.startswith(("❌", "⚠️"))
            for line in checks(job, profile, born, saved.get(job.detail_url))
        )
        key = (
            stage(job),
            bool(job.reference_date),
            bool(job.cached),
            misfit,
            area(job, place),
            -points,
        )
        ranked.append((key, job, reason))
    ranked.sort(key=lambda rec: rec[0])
    return [r[1] for r in ranked], tuple(r[2] for r in ranked)
