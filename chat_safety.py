"""Random Chat eligibility. Declared ages are not proof of identity or age."""

import json
import re
import time
import unicodedata
from pathlib import Path

YEAR = 365 * 86400
MIN_AGE = 10
ADULT = 18
MAX_AGE = 110

LOCKED = "Under 18 · Photos, videos, links and contact details are blocked. No timer or payment can unlock them."
RULES = "Ages 10–17 · Text only"
ALIASES = (
    "Blue Kite",
    "Green Turtle",
    "Silver Star",
    "Happy Panda",
    "Sunbeam",
    "Snow Fox",
    "Mango",
    "Little Cloud",
)


def create(db):
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS chat_age_review(uid INTEGER PRIMARY KEY)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS chat_age_band(
            uid INTEGER PRIMARY KEY, band INTEGER NOT NULL CHECK(band BETWEEN 9 AND 18),
            entered INTEGER NOT NULL)""")


def record(db, uid, age):
    # A user cannot exchange a minor profile for an adult one by exiting,
    # editing or restarting. No birthday or precise adult age is persisted.
    band = min(ADULT, max(MIN_AGE - 1, age))
    when = int(time.time())
    with db:
        if db.execute("SELECT 1 FROM chat_age_review WHERE uid=?", (uid,)).fetchone():
            return False
        row = db.execute(
            "SELECT band,entered FROM chat_age_band WHERE uid=?", (uid,)
        ).fetchone()
        if row is not None:
            old, entered = row
            if old == ADULT and band < ADULT:
                # Conflicting reports of being an adult and a child require review.
                db.execute("INSERT OR IGNORE INTO chat_age_review VALUES (?)", (uid,))
                return False
            if old == band:
                return True
            if band < old or band > old + max(0, when - entered) // YEAR:
                return False
        db.execute(
            "INSERT OR REPLACE INTO chat_age_band VALUES (?,?,?)", (uid, band, when)
        )
    return True


def eligible(db, p):
    if (
        not p
        or not MIN_AGE <= p.age <= MAX_AGE
        or db.execute("SELECT 1 FROM chat_age_review WHERE uid=?", (p.uid,)).fetchone()
    ):
        return False
    return bool(
        db.execute(
            "SELECT 1 FROM chat_age_band WHERE uid=? AND band=?",
            (p.uid, min(ADULT, p.age)),
        ).fetchone()
    )


def adults(p, q):
    return bool(p and q and ADULT <= p.age <= MAX_AGE and ADULT <= q.age <= MAX_AGE)


def compatible(p, q):
    return adults(p, q) or bool(
        p and q and MIN_AGE <= p.age < ADULT and MIN_AGE <= q.age < ADULT
    )


def restricted(db, uid):
    return bool(
        db.execute(
            "SELECT 1 FROM chat_age_band WHERE uid=? AND band<18 UNION SELECT 1 FROM chat_age_review WHERE uid=?",
            (uid, uid),
        ).fetchone()
    )


# Plain text only. Avoid relying on Telegram to identify every URL.
PUNCTUATION = frozenset(
    " ,!?‘’'।🙂😀😃😄😁😅😂🤣😊😎🤔😐🙁😢😭😆🙃😇👋👍👎👏🙏🤝✨🎉⚽🏏📚🎵🌟"
)
CONTACT_WORDS = re.compile(
    r"\b(?:www|http[s]?|ftp|mailto|dot|com|org|net|link|url|joinchat|username|handle|dm|pm|id|"
    r"phone|mobile|number|whats?app|whatsapp|whatsap|telegram|insta(?:gram)?|snap(?:chat)?|discord|"
    r"gmail|email|facebook|fb|address|location|pincode|postcode|meetup|facetime|videochat|"
    r"sendpic[s]?|nudes?|naked|porn|sext?ing|sexual|sex|password|otp|call|schoolname)\b"
    r"|नंबर|नम्बर|इंस्टा|व्हाट्स|फोन|टेलीग्राम|डॉट|लिंक|पता बताओ|लोकेशन|मिलने आ|फोटो भेज|स्कूल का नाम|मेरा नाम|मेरा घर|कहाँ रहते|कहां रहते",
    re.IGNORECASE,
)
COMPACT = re.compile(
    r"https?|www|dot(?:com|in|net|org|me|io|co|app|xyz|gg|info|link|online)|"
    r"schoolname|myschoolis|whichschool|whatschool|whereisyourschool|ilivein|mycity|mynameis|"
    r"meranaam|meraname|meraghar|meraschool|konsaschool|kaunsaschool|mereshahar|meraaddress|"
    r"tdotme|telegram|instagram|whatsapp|snapchat|discord|gmail|phone(?:no|number)|"
    r"send(?:me)?(?:pic|photo|video|nude|your)|share(?:your)?(?:number|id|location|address)|"
    r"addme|dmme|contactme|messageme|wheredoyoulive|whereareyoufrom|"
    r"whatsyour(?:name|school|city|address|number)|yourrealname|myrealname|"
    r"let[s]?meet|meetme|keepitsecret|kahanrehte|kaharehte|kaharehti|kahaseho|kahanseho|"
    r"apna(?:naam|pata|number|photo)|photobhej|videobhej|numberdo|iddo|milneao|milneaao",
    re.IGNORECASE,
)
DIGIT_WORDS = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ek|do|teen|char|chaar|paanch|chhe|saat|aath|nau)\b",
    re.IGNORECASE,
)


def plain_text(value, entities=(), *, is_support=False):
    if (
        not value
        or len(value) > 500
        or any(
            not (is_support and e.type == "bot_command" and e.offset == 0)
            for e in entities
        )
    ):
        return None
    if any(unicodedata.category(c) in ("Cf", "Cs", "Co") for c in value):
        return None
    text = " ".join(unicodedata.normalize("NFKC", value).split())
    if not text or len(text) > 500:
        return None
    # Only a final full stop may survive. Domain separators, command characters,
    # email signs, digits, slash variants and formatting controls are rejected.
    for c in text.rstrip("."):
        if c in PUNCTUATION:
            continue
        if (
            not (c.isalpha() or unicodedata.category(c) in ("Mn", "Mc"))
            or c.isnumeric()
        ):
            return None
    # Mixed Latin/Cyrillic or Latin/Greek lookalikes can hide handles.
    scripts={unicodedata.name(c,"").split(" ")[0] for c in text if c.isalpha()}
    if "LATIN" in scripts and scripts.intersection({"CYRILLIC","GREEK"}):
        return None
    if not text.rstrip(".") or CONTACT_WORDS.search(text) or split_contact("",text):
        return None
    compact = "".join(
        c for c in unicodedata.normalize("NFKD", text.casefold()) if c.isalpha()
    )
    if COMPACT.search(compact) or len(DIGIT_WORDS.findall(text)) >= 3:
        return None
    if re.search(r"\b(?:[a-z]\s+){2,}[a-z]\b", text, re.IGNORECASE):
        return None
    return text


# City names derived from GeoNames via geonamescache. See README for attribution.
# Never echo raw input or ask a third-party service to geocode a minor.
CITIES = json.loads(
    Path(__file__).with_name("city_names.json").read_text(encoding="utf-8")
)


def city_name(value):
    if not 2 <= len(value) <= 42 or not all(
        c in " -’'" or unicodedata.category(c)[0] in ("L", "M") for c in value
    ):
        return None
    key = "".join(
        c
        for c in unicodedata.normalize("NFKD", value.casefold())
        if c.isalpha() or (unicodedata.category(c).startswith("M") and ord(c) > 0x36F)
    )
    return CITIES.get(key)

# Combine short fragments in RAM only, reset per conversation.
def split_contact(previous, text):
    sample=unicodedata.normalize("NFKC", previous+" "+text).casefold()
    compact="".join(c for c in unicodedata.normalize("NFKD",sample) if c.isalpha())
    return bool(COMPACT.search(compact) or CONTACT_WORDS.search(sample)
        or len(DIGIT_WORDS.findall(sample))>=3
        or re.search(r"(?:instagram|instaid|whatsapp|telegr[ae]m|snapid|discord|gmail|callme|sendnumber|sharecontact|whereistay|meraid|meranumber|apnanumber|addressbhej|meetoutside)",compact)
        or re.search(r"(?:नंबर|नम्बर|नंबरदो|कॉलकर|मुझसेमिलो|इंस्टा|टेलीग्राम|व्हाट्सएप|घरकापता|फोटोभेज|अपनीआईडी)",re.sub(r"\s+","",sample))
        or re.search(r"(?:\b(?:zero|one|two|three|four|five|six|seven|eight|nine|एक|दो|तीन|चार|पाँच|छह|सात|आठ|नौ)\s*){3,}",sample))
