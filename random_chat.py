"""Opt-in age-separated chat for one sequential Telegram polling process."""

import asyncio
import logging
import math
import re
import secrets
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from html import escape

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import ApplicationHandlerStop

import channel
import extras
import vacancies
import chat_safety as safety
import hub
import link_payments

WAIT = 600
IDLE = 1200
DELAY = 60
REPORT_WINDOW = 1800
CONTACT = re.compile(
    r"@|https?[:/]|www\.|t\.me/|tg:|(?:\d[ .()+-]*){7,}|\b[\w-]+\.[a-z]{2,}\b",
    re.IGNORECASE,
)
BAD_ENTITIES = {
    "mention",
    "text_mention",
    "text_link",
    "url",
    "phone_number",
    "email",
    "bot_command",
}


def token():
    return secrets.token_hex(6)


def key(label, act, sid, style=None):
    return B(
        label,
        callback_data=f"rc:{act}:{sid}",
        api_kwargs={"style": style} if style else None,
    )


def cancel(sid):
    return K([[key("/exit", "exit", sid)]])


REPLIES = (
    ("👋 Hi!", "How are you?"),
    ("I’m good 🙂", "Not great today"),
)


def youth_controls(p):
    rows = [
        [key(label, f"quick{i * 2 + j}", p.sid) for j, label in enumerate(pair)]
        for i, pair in enumerate(REPLIES)
    ]
    return K(
        rows
        + [
            [
                key("Block", "block", p.sid),
                key("Report", "report", p.sid),
                key("/exit", "exit", p.sid),
            ]
        ]
    )


def controls(p):
    sid = p.sid
    if p.age < safety.ADULT:
        return youth_controls(p)
    return K(
        [
            [
                key("Media", "media", sid),
                key("Block", "block", sid),
                key("Report", "report", sid),
                key("/exit", "exit", sid),
            ]
        ]
    )


def details(p):
    if p.age < safety.ADULT:
        shared = [v for v in (p.gender, p.city) if v and v != "Not shared"]
        return " · ".join(shared) if shared else "City and gender hidden"
    return f"{p.age} · {p.gender} · {p.city}"


def profile(p):
    return f"{p.name}\n{details(p)}"


def valid_label(t, city=False):
    if not (2 <= len(t) <= (65 if city else 26)) or sum(c.isalpha() for c in t) < 2:
        return False
    allowed = " -’'"
    if city:
        # City, optional region and country. Keep the user's spelling and script.
        parts = re.split("[,،、]", t)
        if len(parts) > 3 or any(not any(c.isalpha() for c in part) for part in parts):
            return False
        # Allow initials and abbreviations such as D.C. or St. John's, not domains.
        for word in (word for part in parts for word in part.split() if "." in word):
            if not re.fullmatch(r"(?:[^\W\d_]+\.|(?:[A-Za-z]\.){2,})", word):
                return False
        allowed += ",،、.‐–"
    return all(c in allowed or unicodedata.category(c)[0] in ("L", "M") for c in t)


def scrub(t):
    t = unicodedata.normalize("NFKC", t)
    return " ".join("".join(c for c in t if unicodedata.category(c) != "Cf").split())


def now():
    return time.monotonic()


def searching_adult(p):
    """An adult already in the queue keeps searching until matched or /exit."""
    return p.phase == "wait" and p.age >= 18


@dataclass
class Entry:
    uid: int
    phase: str = "age"
    sid: str = field(default_factory=token)
    name: str = ""
    gender: str = "Not shared"
    age: int = 0
    city: str = ""
    guard_tail: str = field(default="",repr=False)
    guard_time: float = 0
    peer: int = 0
    started: float = 0
    seen: float = field(default_factory=now)
    allow: bool = False
    floor: int = 0
    media_floor: int = 0
    status: str = ""
    retry_after: float = 0
    wait_id: int = 0
    offer: link_payments.Offer | None = field(default=None, repr=False)
    timer_id: int = 0
    timer_task: asyncio.Task | None = field(default=None, repr=False, compare=False)
    sent: deque = field(default_factory=deque)
    language: str="Any"
    interest: str="Any"
    repeated: deque = field(default_factory=lambda: deque(maxlen=8))
    checked: bool=False
    attempts: int=0

    def move(self, phase, sid=None):
        self.phase = phase
        self.seen = now()
        self.sid = sid or token()
        self.peer = 0
        self.allow = False
        self.offer = None
        self.started = 0
        self.floor = 0
        self.media_floor = 0
        self.sent.clear()
        self.repeated.clear()
        self.status = ""


GENDERS = {
    "male": "Male",
    "female": "Female",
    "other": "Non-binary",
    "skip": "Not shared",
}


def gender_buttons(sid):
    return K(
        [
            [key("Male", "male", sid), key("Female", "female", sid)],
            [key("Non-binary", "other", sid), key("Prefer not to say", "skip", sid)],
            [key("/exit", "exit", sid)],
        ]
    )


def seconds_left(p):
    remaining = p.started + DELAY - now()
    if remaining <= 0:
        return 0
    # Ignore floating-point noise at integer seconds, but never unlock early.
    return max(1, math.ceil(round(remaining, 6)))


def timer_text(remaining):
    if not remaining:
        return (
            "00:00 · Share photos and videos?\nBoth must agree. Resend after approval."
        )
    return f"🔒 Media locked · {remaining // 60:02}:{remaining % 60:02}\nPhoto or video not sent."


def media_status(me, peer):
    if not safety.adults(me, peer):
        return safety.RULES
    remaining = seconds_left(me)
    if remaining and me.timer_id:
        return "Media locked"
    if remaining > 0:
        return f"Media in {min(DELAY, ((remaining + 14) // 15) * 15)}s"
    if me.allow and peer.allow:
        return "Media on"
    if me.allow:
        return "Waiting for consent"
    if peer.allow:
        return "Media request received"
    return "Media ready · Both must agree"


def join_text(peer, status):
    return f"🟢 <b>Connected with {escape(peer.name)}</b>\n{escape(details(peer))}\n<i>{escape(status)}</i>"


def exit_text(p, notice="You left the chat."):
    seconds = max(0, int(now() - p.started))
    elapsed = f"{seconds // 60:02}:{seconds % 60:02}"
    if seconds >= 3600:
        elapsed = f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"
    return f"<b>Chat ended</b> · {elapsed}\n{escape(notice)}"


class Room:
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        safety.create(db)
        extras.setup(db)
        self.links = link_payments.LinkPayments(self)
        self.users = {}
        self.last = {}
        self.exit_messages = {}
        self.lock = asyncio.Lock()
        self.task = None
        db.executescript("""
        CREATE TABLE IF NOT EXISTS chat_blocks(a INTEGER,b INTEGER,PRIMARY KEY(a,b));
        CREATE TABLE IF NOT EXISTS chat_reports(id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter INTEGER,subject INTEGER,session TEXT,reason TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP,
            resolved INTEGER DEFAULT 0,UNIQUE(reporter,session));
        CREATE TABLE IF NOT EXISTS chat_bans(uid INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS chat_age_limit(uid INTEGER PRIMARY KEY,until_ts INTEGER);
        """)

    async def say(self, uid, text, kb=None):
        return await self.bot.send_message(
            chat_id=uid,
            text=text,
            reply_markup=kb,
            disable_web_page_preview=True,
            protect_content=True,
        )

    async def optional(self, *args):
        try:
            return await self.say(*args)
        except TelegramError:
            return None

    def banned(self, uid):
        return bool(
            self.db.execute(
                "SELECT 1 FROM chat_bans WHERE uid=? UNION SELECT 1 FROM chat_age_limit WHERE uid=? AND until_ts>?",
                (uid, uid, int(time.time())),
            ).fetchone()
        )

    def adult_pair(self, p):
        q = self.users.get(p.peer)
        return bool(
            safety.adults(p, q)
            and self.users.get(p.uid) is p
            and p.phase == q.phase == "active"
            and q.peer == p.uid
            and p.sid == q.sid
            and safety.eligible(self.db, p)
            and safety.eligible(self.db, q)
        )

    def blocked(self, a, b):
        return bool(
            self.db.execute(
                "SELECT 1 FROM chat_blocks WHERE a=? AND b=?", tuple(sorted((a, b)))
            ).fetchone()
        )

    async def begin(self, uid):
        if uid in self.users:
            return
        if self.banned(uid):
            await self.say(
                uid,
                "Random Chat unavailable. Use /menu for other sections.",
            )
            return
        # Remove New chat from the previous exit message. A stale button is also
        # rejected by the server even if Telegram no longer allows the edit.
        previous = self.exit_messages.pop(uid, None)
        if previous:
            message_id, sid = previous
            try:
                await self.bot.edit_message_reply_markup(
                    chat_id=uid,
                    message_id=message_id,
                    reply_markup=K(
                        [[key("Block", "block", sid), key("Report", "report", sid)]]
                    ),
                )
            except TelegramError:
                pass
        p = self.users[uid] = Entry(uid)
        p.language=extras.get(self.db,uid,"language")
        p.interest=extras.get(self.db,uid,"interest")
        await self.say(
            uid,
            "Random Chat · Set preferences with /match before starting. Enter your actual age in years (10–110).\n"
            "Ages 10–17 · Match within 10–17 only. City and gender are optional. No photos, videos or links.\n"
            "18+ · Type your age, e.g. 24.\n\n"
            "Join only if you meet the age rules for Telegram where you live. EU, UK and Australia require 18+ for signup. Your ID and age group are saved to prevent switching. Ages are self-reported. /exit cancels.",
            K(
                [
                    [key(str(n), "age" + str(n), p.sid) for n in row]
                    for row in (range(10, 14), range(14, 18))
                ]
                + [[key("/exit", "exit", p.sid)]]
            ),
        )

    async def youth_gender(self, p):
        p.gender = "Not shared"
        p.city = ""
        p.guard_tail=""
        p.move("gender")
        await self.say(
            p.uid,
            "2/3 · Gender (optional)\nChoose what your match sees. You can hide this.",
            gender_buttons(p.sid),
        )

    async def youth_city(self, p, retry=False):
        prompt = "3/3 · City (optional)\nKeep your city hidden for privacy. If you choose to share, type only a large city. Never send your neighbourhood, school, address or GPS."
        if retry:
            prompt = "City not recognised. Use a large city name only, or hide it."
        await self.say(
            p.uid,
            prompt,
            K([[key("Hide city", "hidecity", p.sid), key("/exit", "exit", p.sid)]]),
        )

    async def youth_preview(self, p, city):
        p.guard_tail=""
        p.city = city
        p.move("confirm")
        await self.say(
            p.uid,
            "What your match will see\n"
            + profile(p)
            + "\n"
            + safety.RULES
            + "\n\nBy joining, you share the details above with one match. Ages are unverified. Never share contact details or arrange meetups. Block or report unsafe chats.\n"
            + safety.LOCKED,
            K(
                [
                    [key("Confirm & find partner", "join", p.sid)],
                    [key("Edit profile", "edit", p.sid), key("/exit", "exit", p.sid)],
                ]
            ),
        )

    async def setup(self, p, text):
        uid = p.uid
        if p.phase=="year":
            year=vacancies.today().year
            if not re.fullmatch("[0-9]{4}",text) or year-int(text) not in (p.age,p.age+1):
                p.attempts+=1
                if p.attempts>=3:
                    with self.db:
                        self.db.execute("INSERT OR REPLACE INTO chat_age_limit VALUES (?,?)",(uid,int(time.time())+3600))
                    self.users.pop(uid,None)
                    await self.say(uid,"Age mismatch. Try again in an hour or contact /support.")
                    return
                await self.say(uid,"Birth year and age do not match. Enter your four-digit birth year or /exit.",cancel(p.sid))
                return
            p.checked=True
            p.move("confirm")
            await self.join(p)
            return
        if p.phase == "age":
            if not text.isdecimal() or len(text) > 3 or int(text) > safety.MAX_AGE:
                await self.say(
                    uid, "Enter your actual age in years, e.g. 24.", cancel(p.sid)
                )
                return
            age = int(text)
            allowed = safety.record(self.db, uid, age)
            if age < safety.MIN_AGE:
                self.users.pop(uid, None)
                with self.db:
                    self.db.execute(
                        "INSERT OR REPLACE INTO chat_age_limit VALUES (?,?)",
                        (uid, int(time.time()) + 86400),
                    )
                await self.say(
                    uid, "Random Chat starts at age 10. You cannot join.", hub.home()[1]
                )
                return
            if not allowed:
                self.users.pop(uid, None)
                await self.say(
                    uid,
                    "Age does not match your saved age group. Use /support for corrections.",
                    hub.home()[1],
                )
                return
            p.age = age
            if age < safety.ADULT:
                p.name = secrets.choice(safety.ALIASES)
                await self.youth_gender(p)
                return
            p.move("name")
            await self.say(
                uid,
                "2/4 · Choose a nickname, e.g. Blue Sky. No real full names or contact details. Your match sees your nickname, age, gender choice and city. This is not a secret chat.",
                cancel(p.sid),
            )
        elif p.phase == "name":
            if not valid_label(text):
                await self.say(
                    uid, "Use a nickname with 2–26 letters and spaces.", cancel(p.sid)
                )
                return
            p.name = text
            p.move("gender")
            await self.say(
                uid,
                "3/4 · What should your match see for gender?",
                gender_buttons(p.sid),
            )
        elif p.phase == "gender":
            await self.say(uid, "Choose a gender option below.", gender_buttons(p.sid))
        elif p.phase == "city" and p.age < safety.ADULT:
            city = safety.city_name(text)
            if city:
                await self.youth_preview(p, city)
            else:
                await self.youth_city(p, True)
        elif p.phase == "city":
            if not valid_label(text, True):
                await self.say(
                    uid,
                    "Enter a city anywhere in the world, e.g. Dubai, UAE. Use up to 65 characters. No links, numbers or addresses.",
                    cancel(p.sid),
                )
                return
            p.city = text
            p.move("confirm")
            await self.say(
                uid,
                "Your chat profile\n\n"
                + profile(p)
                + "\n\nOnly join if you are 18+ and agree to share these details with each match. No harassment, explicit content or contact sharing. Blocks and reports store account IDs. Photos and videos require mutual consent after 60s. Web links cost 1 Star each. /terms",
                K(
                    [
                        [key("I am 18+ · Find partner", "join", p.sid)],
                        [
                            key("Edit profile", "edit", p.sid),
                            key("/exit", "exit", p.sid),
                        ],
                    ]
                ),
            )
        elif p.phase == "confirm":
            await self.say(
                uid, "Confirm your profile using the button above, or /exit."
            )
        elif p.phase == "wait":
            await self.say(
                uid,
                "Waiting for another user. Your message was not sent.",
                cancel(p.sid),
            )

    def remember(self, p):
        if p.peer:
            self.last[p.uid] = (p.peer, p.sid, now())

    def after(self, p):
        return K(
            [
                [
                    B(
                        "New chat",
                        callback_data="hub:chat",
                        api_kwargs={"style": "primary"},
                    )
                ],
                [
                    key("Block", "block", p.sid),
                    key("Report", "report", p.sid),
                    B("Menu", callback_data="hub:home"),
                ],
            ]
        )

    async def status_message(self, uid, text, kb):
        try:
            return await self.bot.send_message(
                chat_id=uid,
                text=text,
                parse_mode="HTML",
                reply_markup=kb,
                protect_content=True,
            )
        except TelegramError:
            return None

    async def clear_status(self, p):
        # Only temporary bot messages, never a participant's messages.
        message_id = p.wait_id or p.floor
        if not message_id:
            return
        p.wait_id = 0
        await self.remove_notice(
            p.uid, message_id, "Chat closed." if p.floor else "Search finished."
        )

    async def remove_notice(self, uid, message_id, fallback):
        try:
            await self.bot.delete_message(chat_id=uid, message_id=message_id)
        except TelegramError:
            try:
                await self.bot.edit_message_text(
                    chat_id=uid,
                    message_id=message_id,
                    text=fallback,
                )
            except TelegramError:
                pass

    async def refresh_status(self, p):
        peer = self.users.get(p.peer)
        if (
            self.users.get(p.uid) is not p
            or p.phase != "active"
            or not peer
            or peer.sid != p.sid
            or peer.peer != p.uid
        ):
            return
        status = media_status(p, peer)
        if p.status == status or p.retry_after > now():
            return
        # One edit per milestone. Display failures cannot grant media access.
        try:
            await self.bot.edit_message_text(
                chat_id=p.uid,
                message_id=p.floor,
                text=join_text(peer, status),
                parse_mode="HTML",
                reply_markup=controls(p),
            )
        except TelegramError as error:
            if p.retry_after:
                p.retry_after = 0
                p.status = status
            else:
                p.retry_after = now() + max(5, getattr(error, "retry_after", 0))
            return
        p.status = status
        p.retry_after = 0

    async def refresh_countdowns(self):
        for p in list(self.users.values()):
            if (
                p.status.startswith("Media in ")
                or p.retry_after
                or (p.status == "Media locked" and not seconds_left(p))
            ):
                await self.refresh_status(p)

    async def ended(self, p, notice="You left the chat."):
        message = await self.status_message(p.uid, exit_text(p, notice), self.after(p))
        if message:
            self.exit_messages[p.uid] = (message.message_id, p.sid)

    async def leave(self, uid, notice="Your partner left."):
        p = self.users.pop(uid, None)
        if not p:
            return
        q = self.users.get(p.peer)
        if q and q.peer == uid and q.sid == p.sid:
            self.users.pop(q.uid, None)
            self.remember(p)
            self.remember(q)
            await asyncio.gather(self.clear_timer(p), self.clear_timer(q))
            await self.clear_status(p)
            await self.clear_status(q)
            await self.ended(q, notice)
        elif p.wait_id:
            await self.clear_status(p)
        return p

    async def join(self, p):
        uid = p.uid
        if self.users.get(uid) is not p or p.phase != "confirm" or p.peer:
            return
        if self.banned(uid) or not safety.eligible(self.db, p):
            self.users.pop(uid, None)
            await self.say(uid, "Random Chat unavailable.")
            return
        if not p.checked:
            p.move("year")
            await self.say(uid,"Age check · Type your four-digit birth year. It is checked here only, never shared with a match or stored in the bot database. Self-reported ages are unverified. /exit cancels.",cancel(p.sid))
            return
        p.move("wait")
        self.users[uid] = p
        prev = self.last.get(uid)
        choices = [
            x
            for x in self.users.values()
            if x.uid != uid
            and x.phase == "wait"
            and safety.compatible(p, x)
            and safety.eligible(self.db, x)
            and (searching_adult(x) or now() - x.seen < WAIT)
            and not self.blocked(uid, x.uid)
            and not self.banned(x.uid)
            and not (prev and prev[0] == x.uid and now() - prev[2] < 90)
            and not (
                self.last.get(x.uid)
                and self.last[x.uid][0] == uid
                and now() - self.last[x.uid][2] < 90
            )
        ]
        if not choices:
            try:
                waiting = await self.say(
                    uid, "Finding someone to chat with…", cancel(p.sid)
                )
                p.wait_id = waiting.message_id
            except TelegramError:
                self.users.pop(uid, None)
                raise
            return
        best=max(extras.score(p,x) for x in choices)
        q=secrets.choice([x for x in choices if extras.score(p,x)==best])
        await self.clear_status(q)
        sid = token()
        for me, peer in ((p, q), (q, p)):
            me.move("active", sid)
            me.guard_tail=""
            me.guard_time=0
            me.peer = peer.uid
        for me, peer in ((q, p), (p, q)):
            me.status = (
                f"Media in {DELAY}s" if safety.adults(me, peer) else safety.RULES
            )
            msg = await self.status_message(
                me.uid, join_text(peer, me.status), controls(me)
            )
            if not msg:
                self.users.pop(p.uid, None)
                self.users.pop(q.uid, None)
                await self.clear_status(peer)
                await self.optional(
                    peer.uid,
                    "Could not connect this match. Try /chat again.",
                    hub.home()[1],
                )
                return
            me.floor = msg.message_id
        p.started = q.started = p.seen = q.seen = now()

    async def clear_timer(self, p):
        task, message_id = p.timer_task, p.timer_id
        p.timer_task = None
        p.timer_id = 0
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if message_id:
            await self.remove_notice(p.uid, message_id, "Timer closed.")

    async def run_timer(self, p, sid, message_id, shown):
        # Only edit this sender's notice. No room lock during sleep or network I/O.
        deadline = p.started + DELAY
        failures = 0
        while shown:
            # Use the connection deadline so API latency never extends the wait.
            await asyncio.sleep(max(0, deadline - shown + 1 - now()))
            if (
                not self.adult_pair(p)
                or self.users.get(p.uid) is not p
                or p.sid != sid
                or p.timer_id != message_id
            ):
                return
            left = seconds_left(p)
            if left >= shown:
                continue
            try:
                await self.bot.edit_message_text(
                    chat_id=p.uid,
                    message_id=message_id,
                    text=timer_text(left),
                    reply_markup=None if left else self.permission(p),
                )
            except RetryAfter as error:
                await asyncio.sleep(error.retry_after)
                continue
            except BadRequest as error:
                if "not modified" not in str(error).lower():
                    # The user may have deleted the notice. A new attempt can restart the display.
                    p.timer_id = 0
                    return
            except TelegramError:
                failures += 1
                if failures >= 3:
                    p.timer_id = 0
                    return
                await asyncio.sleep(failures)
                continue
            failures = 0
            shown = left

    async def media(self, p, action):
        if not self.adult_pair(p):
            await self.say(p.uid, safety.LOCKED, controls(p))
            return
        q = self.users[p.peer]
        remaining = seconds_left(p)
        if remaining:
            if not p.timer_id:
                notice = await self.say(p.uid, timer_text(remaining))
                p.timer_id = notice.message_id
                p.timer_task = asyncio.create_task(
                    self.run_timer(p, p.sid, p.timer_id, remaining)
                )
                await self.refresh_status(p)
            return
        await self.clear_timer(p)
        if action in ("allow", "deny"):
            await self.clear_timer(q)
        if action == "deny":
            p.allow = q.allow = False
            for x in (p, q):
                await self.optional(
                    x.uid,
                    "Media off.",
                )
        elif action == "allow":
            if p.allow:
                return
            p.allow = True
            if q.allow:
                for x in (p, q):
                    result = await self.optional(
                        x.uid,
                        "Media on. Use /media to turn it off.",
                    )
                    if not result:
                        p.allow = q.allow = False
                        for partner in (p, q):
                            await self.optional(
                                partner.uid,
                                "Media could not be enabled. Please retry /media.",
                            )
                        await self.refresh_status(p)
                        await self.refresh_status(q)
                        return
                    x.media_floor = result.message_id
            else:
                await self.say(p.uid, "Waiting for your partner’s consent.")
                await self.optional(
                    q.uid,
                    "Share photos and videos? You can stay text only.",
                    self.permission(q),
                )
        else:
            await self.say(
                p.uid,
                "Share photos and videos in this chat? Media can reveal identity. Never share intimate or identifying content.",
                self.permission(p),
            )

        await self.refresh_status(p)
        await self.refresh_status(q)

    def permission(self, p):
        if not self.adult_pair(p):
            return cancel(p.sid)
        actions = [key("Turn off" if p.allow else "Keep text only", "deny", p.sid)]
        if not p.allow:
            actions.insert(0, key("Allow media", "allow", p.sid))
        return K([actions, [key("/exit", "exit", p.sid)]])

    async def youth_send(self, p, q, text):
        if (
            not q
            or p.age >= safety.ADULT
            or not safety.compatible(p, q)
            or p.phase != "active"
            or q.phase != "active"
            or q.peer != p.uid
            or p.sid != q.sid
            or not safety.eligible(self.db, p)
            or not safety.eligible(self.db, q)
            or self.blocked(p.uid, q.uid)
            or self.banned(p.uid)
            or self.banned(q.uid)
        ):
            await self.leave(p.uid)
            await self.optional(p.uid, "The session is no longer available.")
            return
        try:
            await self.say(q.uid, text)
            p.seen = q.seen = now()
        except TelegramError:
            await self.leave(p.uid)
            await self.optional(p.uid, "Could not deliver. Chat closed.")

    async def youth_relay(self, p, q, msg):
        text = safety.plain_text(msg.text, msg.entities)
        if text:
            stamp=now()
            previous=p.guard_tail if stamp-p.guard_time<60 else ""
            if safety.split_contact(previous,text):
                text=None
            else:
                p.guard_tail=(previous+" "+text)[-90:]
                p.guard_time=stamp
        if text:
            await self.youth_send(p, q, text)
        else:
            await self.say(
                p.uid,
                safety.LOCKED
                + "\nUse plain text up to 500 characters, without numbers or formatting.",
            )

    async def quick(self, p, act):
        if p.age >= safety.ADULT or not re.fullmatch(r"quick[0-9]{1,2}", act):
            return
        index = int(act[5:])
        if index >= len(REPLIES) * 2:
            return
        while p.sent and now() - p.sent[0] >= 10:
            p.sent.popleft()
        if len(p.sent) >= 8:
            await self.say(p.uid, "Slow down. Try again in a few seconds.")
            return
        p.sent.append(now())
        await self.youth_send(p, self.users.get(p.peer), REPLIES[index // 2][index % 2])

    async def relay(self, p, msg):
        q = self.users[p.peer]
        if msg.message_id <= p.floor:
            await self.say(
                p.uid, "Earlier message skipped. Send a new message for this match."
            )
            return
        while p.sent and now() - p.sent[0] >= 10:
            p.sent.popleft()
        if len(p.sent) >= 8:
            await self.say(p.uid, "Slow down. Try again in a few seconds.")
            return
        if msg.text:
            key=" ".join(msg.text.casefold().split())
            if len(key)>3 and sum(k==key and now()-ts<30 for k,ts in p.repeated)>=2:
                await self.say(p.uid,"Repeated message blocked. Wait before trying again.")
                return
            p.repeated.append((key,now()))
        p.sent.append(now())
        if (
            msg.forward_origin
            or msg.via_bot
            or msg.has_protected_content
            or msg.sender_chat
        ):
            await self.say(
                p.uid,
                "Send original text or an approved photo/video only."
                if self.adult_pair(p)
                else safety.LOCKED,
            )
            return
        if msg.reply_to_message and msg.reply_to_message.message_id < p.floor:
            await self.say(p.uid, "Replies to older chats are not shared.")
            return
        if not self.adult_pair(p):
            await self.youth_relay(p, q, msg)
            return
        if msg.text:
            text = scrub(msg.text)
            url = link_payments.web_link(text, msg.entities)
            if url:
                await self.links.offer(p, url)
                return
            if any(e.type in ("url", "text_link") for e in msg.entities) or re.search(
                r"https?://|www\.|[a-z0-9-]+\.[a-z]{2,}", text, re.IGNORECASE
            ):
                await self.say(
                    p.uid,
                    "Links cost 1 Telegram Star each. Send one visible web address by itself. Contact links and hidden links are blocked.",
                )
                return
            if (
                not text
                or len(text) > 1500
                or text.startswith("/")
                or CONTACT.search(text)
                or any(e.type in BAD_ENTITIES for e in msg.entities)
            ):
                await self.say(
                    p.uid,
                    "Use plain text, up to 1500 characters, without links or contact details.",
                )
                return
            send = self.bot.send_message(
                chat_id=q.uid,
                text=text,
                disable_web_page_preview=True,
                protect_content=True,
            )
        elif msg.photo or msg.video:
            if seconds_left(p) or not (p.allow and q.allow):
                await self.media(p, "media")
                return
            if msg.message_id <= p.media_floor:
                await self.say(
                    p.uid,
                    "Earlier media skipped. Send a new photo or video after both users agree.",
                )
                return
            if msg.caption:
                await self.say(p.uid, "Send without a caption.")
                return
            if msg.photo:
                send = self.bot.send_photo(
                    chat_id=q.uid,
                    photo=msg.photo[-1].file_id,
                    protect_content=True,
                    has_spoiler=True,
                )
            else:
                send = self.bot.send_video(
                    chat_id=q.uid,
                    video=msg.video.file_id,
                    protect_content=True,
                    has_spoiler=True,
                )
        else:
            await self.say(
                p.uid,
                "Only text and approved photos/videos. Contact, voice, location and files are disabled.",
            )
            return
        try:
            await send
            p.seen = q.seen = now()
        except TelegramError:
            await self.leave(p.uid)
            await self.optional(
                p.uid,
                "Delivery failed. Chat closed. Use /chat to try again.",
                self.after(p),
            )

    async def expire(self):
        for uid, p in list(self.users.items()):
            if self.users.get(uid) != p:
                continue
            if p.offer and p.offer.expires <= time.monotonic():
                p.offer = None
            if searching_adult(p):
                continue
            if now() - p.seen >= (IDLE if p.phase == "active" else WAIT):
                await self.leave(uid, "Chat closed due to inactivity.")
                if p.phase == "active":
                    await self.ended(p, "Chat closed due to inactivity.")
                else:
                    await self.optional(
                        uid, "Chat request expired. Use /chat to try again."
                    )
        for uid, (_, _, when) in list(self.last.items()):
            if now() - when >= REPORT_WINDOW:
                self.last.pop(uid, None)
                self.exit_messages.pop(uid, None)

    async def housekeeping(self):
        while True:
            for _ in range(30):
                await asyncio.sleep(1)
                async with self.lock:
                    await self.refresh_countdowns()
            with self.db:
                self.db.execute(
                    "DELETE FROM chat_age_limit WHERE until_ts <= ?",
                    (int(time.time()),),
                )
            async with self.lock:
                await self.expire()

    async def safety(self, uid, act, sid, p):
        current = p and p.phase == "active" and p.sid == sid
        if current:
            target = p.peer
        elif uid in self.last and self.last[uid][1] == sid:
            target = self.last[uid][0]
        else:
            await self.say(uid, "That match is no longer available.", controls(p) if p and p.phase=="active" else hub.home()[1])
            return
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO chat_blocks VALUES(?,?)",
                tuple(sorted((uid, target))),
            )
            if act == "report":
                self.db.execute(
                    "INSERT OR IGNORE INTO chat_reports(reporter,subject,session,reason) VALUES(?,?,?,?)",
                    (uid, target, sid, "unspecified"),
                )
        if current:
            await self.leave(uid)
        if act == "report":
            buttons = [
                [key("Spam", "spam", sid), key("Harassment", "abuse", sid)],
                [key("Unsafe media", "unsafe", sid), key("Age concern", "minor", sid)],
                [B("Main menu", callback_data="hub:home")],
            ]
            await self.say(
                uid,
                "Match blocked. Report saved. You can add a reason below.",
                K(buttons),
            )
        else:
            kb = (
                controls(p)
                if p and p.phase == "active" and not current
                else hub.home()[1]
            )
            await self.say(uid, "Match blocked. You will not be paired again.", kb)

    async def moderate(self, uid, act, arg):
        if uid not in channel.ADMINS:
            await self.say(uid, "Admin access required.")
            return
        import command_menu as cm
        if not arg and act in cm.GUIDES:
            await self.say(uid, cm.GUIDES[act], cm.nav("reports", "ban", "unban", "resolve"))
            return
        if act == "reports":
            rows = self.db.execute(
                "SELECT id,subject,reason,created FROM chat_reports WHERE resolved=0 ORDER BY id DESC LIMIT 15"
            ).fetchall()
            text = "Open reports · newest 15\n" + "\n".join(
                f"#{i} · user {s} · {r} · {d} UTC" for i, s, r, d in rows
            )
            await self.say(uid, text if rows else "No open reports.", cm.nav("ban","unban","resolve"))
            return
        if not arg.isdecimal() or len(arg) > 18 or not int(arg):
            await self.say(
                uid, "Use /ban USER_ID, /unban USER_ID or /resolve REPORT_NUMBER."
            )
            return
        n = int(arg)
        with self.db:
            cur = self.db.execute(
                {
                    "ban": "INSERT OR IGNORE INTO chat_bans VALUES(?)",
                    "unban": "DELETE FROM chat_bans WHERE uid=?",
                    "resolve": "UPDATE chat_reports SET resolved=1 WHERE id=?",
                }[act],
                (n,),
            )
        if act == "ban" and n in self.users:
            await self.leave(n)
            await self.optional(n, "Random Chat is unavailable.")
        await self.say(uid, "Updated." if cur.rowcount else "No change.")

    async def route(self, update, ctx):
        uid = update.effective_user.id
        if update.effective_user.is_bot or update.effective_chat.id != uid:
            return False
        query = update.callback_query
        msg = update.message
        if (
            msg
            and msg.forward_origin
            and (msg.successful_payment or msg.refunded_payment)
        ):
            return True
        if msg and msg.successful_payment:
            await self.links.paid(uid, msg.successful_payment)
            return True
        if msg and msg.refunded_payment:
            with self.db:
                self.db.execute(
                    "UPDATE link_receipts SET state='refunded',support=0 WHERE uid=? AND charge=?",
                    (uid, msg.refunded_payment.telegram_payment_charge_id),
                )
            return True
        p = self.users.get(uid)
        flow = hub.state_for(update, ctx)
        text = (msg.text or "").strip() if msg else ""
        arg = ""
        sid = p.sid if p else ""
        act = ""
        if query:
            data = query.data or ""
            if data == "hub:chat":
                act = "chat"
            elif data.startswith("rc:") and len(data.split(":")) == 3:
                _, act, sid = data.split(":")
            elif p and data in ("menu", "hub:home"):
                act = "menu"
            elif p:
                await query.answer(
                    "Use /exit before switching sections.", show_alert=True
                )
                return True
            else:
                return False
            if p and p.phase == "active" and p.sid == sid and act == "media":
                if not self.adult_pair(p):
                    await query.answer(safety.LOCKED, show_alert=True)
                    return True
                remaining = seconds_left(p)
                if remaining > 0:
                    await query.answer(
                        f"Media available in {remaining}s with mutual consent."
                    )
                    return True
            await query.answer()
        elif text.startswith("/"):
            head, _, arg = text.partition(" ")
            act = head.split("@")[0][1:].lower()
            if act in ("paysupport", "terms", "payissues", "payrefund", "payresolve"):
                await self.links.command(uid, act, arg.strip())
                return True
            if act in ("reports", "ban", "unban", "resolve"):
                await self.moderate(uid, act, arg.strip())
                return True
            if act not in (
                "exit",
                "media",
                "block",
                "report",
                "chat",
                "stop",
                "start",
                "menu",
            ):
                if not p:
                    return False
                await self.say(
                    uid, "Use /exit before switching sections.", cancel(p.sid)
                )
                return True
            if act in ("block", "report") and not p and uid in self.last:
                sid = self.last[uid][1]
        elif not p:
            return False
        if act == "exit" and not p:
            flow.clear()
            await self.say(uid, *hub.home())
            return True
        if act in ("start", "menu", "stop") and not p:
            return False
        flow.clear()
        if (
            p
            and p.phase == "active"
            and act in ("next", "start", "menu", "chat", "join", "edit")
        ):
            await self.say(uid, "Pehle /exit se current chat end karein.", controls(p))
            return True
        if act == "next":
            await self.say(uid, "This button has expired. Use /exit to leave.")
            return True
        if act == "chat":
            if not p:
                await self.begin(uid)
            else:
                await self.say(
                    uid,
                    "Request in progress. Finish the steps above or use /exit.",
                    cancel(p.sid),
                )
            return True
        if act in ("block", "report"):
            await self.safety(uid, act, sid, p)
            return True
        if query and act in ("spam", "abuse", "unsafe", "minor"):
            with self.db:
                cur = self.db.execute(
                    "UPDATE chat_reports SET reason=? WHERE session=? AND reporter=? AND resolved=0",
                    (act, sid, uid),
                )
            await self.say(
                uid, "Report reason saved." if cur.rowcount else "Report unavailable."
            )
            return True
        if not p or p.sid != sid:
            await self.say(uid, "This chat control expired.", hub.home()[1])
            return True
        if act in ("exit", "stop", "start", "menu"):
            await self.leave(uid)
            if p.phase == "active":
                await self.ended(p)
            if p.phase != "active" or act in ("start", "menu"):
                await self.say(uid, *hub.home())
            return True
        if query and p.phase == "age" and re.fullmatch(r"age1[0-7]", act):
            await self.setup(p, act[3:])
        elif query and p.phase == "gender" and act in GENDERS:
            p.gender = GENDERS[act]
            p.move("city")
            if p.age < safety.ADULT:
                await self.youth_city(p)
                return True
            await self.say(
                uid,
                "4/4 · City anywhere in the world\nDubai, UAE  ·  Patna, Bihar, India\nState and country are optional. No GPS or street address.",
                cancel(p.sid),
            )
        elif query and p.phase == "city" and p.age < safety.ADULT and act == "hidecity":
            await self.youth_preview(p, "")
        elif query and p.phase == "confirm" and act == "edit" and p.age < safety.ADULT:
            await self.youth_gender(p)
        elif query and p.phase == "confirm" and act == "edit" and p.age >= safety.ADULT:
            p.move("name")
            await self.say(uid, "Choose your new nickname.", cancel(p.sid))
        elif query and p.phase == "confirm" and act == "join":
            await self.join(p)
        elif p.phase == "active" and (
            act == "media" or (query and act in ("allow", "deny"))
        ):
            await self.media(p, act)
        elif query and p.phase == "active" and act.startswith("quick"):
            await self.quick(p, act)
        elif query or act:
            await self.say(uid, "This action is unavailable. Use /exit to leave.", cancel(p.sid))
        elif p.phase == "active":
            await self.relay(p, msg)
        elif (
            p.phase == "city"
            and p.age < safety.ADULT
            and (msg.entities or msg.location or msg.contact or msg.caption)
        ):
            await self.youth_city(p, True)
        elif msg.forward_origin or not text or msg.via_bot:
            await self.say(uid, "Use typed text or the buttons only. /exit to cancel.")
        else:
            await self.setup(p, scrub(text))
        return True


async def guard(update, ctx):
    if (
        not update.effective_chat
        or update.effective_chat.type != "private"
        or not update.effective_user
    ):
        return
    room = ctx.bot_data["room"]
    async with room.lock:
        try:
            await room.expire()
            handled = await room.route(update, ctx)
        except Exception as err:  # noqa: BLE001
            # Fail closed: never let a chat payload reach a search handler on error.
            logging.getLogger(__name__).warning(
                "Chat action failed (%s)", type(err).__name__
            )
            await room.optional(
                update.effective_user.id,
                "Could not finish this action. Use /exit or try again.",
            )
            handled = True
    if handled:
        raise ApplicationHandlerStop
