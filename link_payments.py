"""Private, one-use Telegram Stars invoices for a single Random Chat URL."""

import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from telegram import LabeledPrice
from telegram.error import TelegramError

import channel
import chat_safety as safety

PRICE = 1
PREFIX = "link1_"
TTL = 300
# Only standalone, visible web addresses. No fetch, redirects or preview generation.
DOMAIN = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.IGNORECASE
)
CONTACT_SITES = ("t.me", "telegram.me", "telegram.dog", "wa.me", "whatsapp.com")
TERMS = (
    "Adult matches only · 1 Telegram Star per link. Send a single web address. "
    "Payment sends it once to your current partner. Each invoice expires in 5 minutes or when the chat ends. "
    "The latest invoice replaces an unpaid one. No contact details or unsafe links. "
    "If delivery fails, the bot requests a refund. Use /paysupport for help."
)


def web_link(text, entities):
    if len(text) > 1500 or any(c.isspace() or c in '<>@"\\' for c in text):
        return None
    if any(
        e.type
        in (
            "mention",
            "text_mention",
            "text_link",
            "email",
            "phone_number",
            "bot_command",
        )
        for e in entities
    ):
        return None
    if sum(e.type == "url" for e in entities) > 1:
        return None
    url = text if re.match(r"^https?://", text, re.IGNORECASE) else "https://" + text
    if url.count("://") != 1:
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (
            len(host) > 160
            or not DOMAIN.fullmatch(host)
            or parts.netloc.lower() != host
        ):
            return None
        if any(
            host == domain or host.endswith("." + domain) for domain in CONTACT_SITES
        ):
            return None
        return url
    except ValueError:
        return None


@dataclass
class Offer:
    payload: str
    session: str
    peer: int
    url: str
    expires: float
    checkout: str = ""


class LinkPayments:
    def __init__(self, room):
        self.room = room
        self.db = room.db
        self.db.execute("""CREATE TABLE IF NOT EXISTS link_receipts(
          id INTEGER PRIMARY KEY, charge TEXT UNIQUE NOT NULL, uid INTEGER NOT NULL,
          state TEXT NOT NULL, support INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP)""")

    async def offer(self, p, url):
        if not self.room.adult_pair(p):
            await self.room.say(p.uid, safety.LOCKED)
            return
        if p.offer and p.offer.checkout and p.offer.expires > time.monotonic():
            await self.room.say(
                p.uid, "Payment pending. Please wait or use /paysupport."
            )
            return
        order = Offer(
            PREFIX + secrets.token_urlsafe(20),
            p.sid,
            p.peer,
            url,
            time.monotonic() + TTL,
        )
        host = urlsplit(url).hostname
        await self.room.bot.send_invoice(
            chat_id=p.uid,
            title="Send one link · 1 Star",
            description=f"Send {host} once to this chat. Valid for 5 minutes. Paying accepts /terms. Help via /paysupport.",
            payload=order.payload,
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice("One link", PRICE)],
            protect_content=True,
            start_parameter="one_link",
        )
        p.offer = order

    def match(self, uid, payment):
        p = self.room.users.get(uid)
        order = p.offer if p else None
        if (
            not order
            or order.payload != payment.invoice_payload
            or order.expires <= time.monotonic()
        ):
            return None
        peer = self.room.users.get(order.peer)
        if (
            not peer
            or not self.room.adult_pair(p)
            or p.phase != "active"
            or peer.phase != "active"
            or p.peer != peer.uid
            or peer.peer != uid
            or order.session != p.sid
            or p.sid != peer.sid
            or payment.currency != "XTR"
            or payment.total_amount != PRICE
            or self.room.blocked(uid, peer.uid)
            or self.room.banned(uid)
            or self.room.banned(peer.uid)
        ):
            return None
        return order

    async def checkout(self, query):
        order = self.match(query.from_user.id, query)
        if not order or order.checkout and order.checkout != query.id:
            await query.answer(
                False,
                error_message="Invoice expired or unavailable. Send the link again in your current chat.",
            )
            return
        order.checkout = query.id
        # Allow a short window for the receipt if checkout started near expiry.
        order.expires = max(order.expires, time.monotonic() + 60)
        await query.answer(True)

    def state(self, receipt, state):
        with self.db:
            self.db.execute(
                "UPDATE link_receipts SET state=?, support=0 WHERE id=?",
                (state, receipt),
            )

    async def refund(self, receipt, uid, charge):
        self.state(receipt, "refund_pending")
        try:
            ok = await self.room.bot.refund_star_payment(
                user_id=uid, telegram_payment_charge_id=charge
            )
        except TelegramError:
            ok = False
        if ok:
            self.state(receipt, "refunded")
        await self.room.optional(
            uid,
            f"Payment #{receipt} · "
            + (
                "Payment refunded."
                if ok
                else "Refund pending. Use /paysupport for help."
            ),
        )
        return ok

    async def paid(self, uid, payment):
        if not payment.invoice_payload.startswith(PREFIX) or payment.currency != "XTR":
            return
        charge = payment.telegram_payment_charge_id
        with self.db:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO link_receipts(charge,uid,state) VALUES(?,?,'processing')",
                (charge, uid),
            )
        if not cur.rowcount:
            return
        receipt = cur.lastrowid
        order = self.match(uid, payment)
        if order and order.checkout:
            self.room.users[uid].offer = None
            try:
                await self.room.say(order.peer, order.url)
            except TelegramError:
                pass
            else:
                self.state(receipt, "sent")
                await self.room.optional(uid, f"Link sent · 1 Star · #{receipt}")
                return
        # No link survives a restart or a match change. Never send into a later chat.
        await self.refund(receipt, uid, charge)

    async def command(self, uid, action, arg):
        import command_menu as cm
        if action == "terms":
            await self.room.say(uid, TERMS, cm.nav("paysupport","privacy"))
            return
        number = int(arg) if arg.isdecimal() and len(arg) <= 18 else 0
        if action == "paysupport":
            if number:
                with self.db:
                    changed = self.db.execute(
                        "UPDATE link_receipts SET support=1 WHERE uid=? AND id=?",
                        (uid, number),
                    ).rowcount
                await self.room.say(
                    uid,
                    "Support request saved for admin review."
                    if changed
                    else "Receipt not found. Use /paysupport.",
                )
                return
            rows = self.db.execute(
                "SELECT id,state FROM link_receipts WHERE uid=? ORDER BY id DESC LIMIT 10",
                (uid,),
            ).fetchall()
            history = "\n".join(f"#{i} · {state}" for i, state in rows)
            await self.room.say(
                uid,
                (
                    "Link payments · 1 Star each\n"
                    + history
                    + f"\nRequest an admin review with /paysupport {rows[0][0]} or use another receipt number."
                )
                if rows
                else "No link payments on this account. Use /terms for help.",
                cm.nav("terms","support"),
            )
            return
        if uid not in channel.ADMINS:
            await self.room.say(uid, "Admin access required.")
            return
        if not arg and action in cm.GUIDES:
            await self.room.say(uid,cm.GUIDES[action],cm.nav("payissues","payrefund","payresolve"))
            return
        if action == "payissues":
            rows = self.db.execute(
                "SELECT id,uid,state,created FROM link_receipts WHERE support=1 OR state IN ('processing','refund_pending') ORDER BY id LIMIT 30"
            ).fetchall()
            await self.room.say(
                uid,
                "\n".join(
                    f"#{i} · user {who} · {state} · {date} UTC"
                    for i, who, state, date in rows
                )
                or "No open payment issues.",
                cm.nav("payrefund","payresolve"),
            )
            return
        row = self.db.execute(
            "SELECT uid,charge,state FROM link_receipts WHERE id=?", (number,)
        ).fetchone()
        if not row:
            await self.room.say(uid, "Receipt not found.")
            return
        who, charge, state = row
        if action == "payrefund" and state != "refunded":
            ok = await self.refund(number, who, charge)
            await self.room.say(
                uid,
                "Refunded."
                if ok
                else "Refund pending. Check Telegram before retrying.",
            )
        elif action == "payresolve" and state in ("sent", "refunded"):
            self.state(number, state)
            await self.room.say(uid, "Review closed.")
        else:
            await self.room.say(uid, "No change. Check /payissues.")


async def precheckout(update, ctx):
    room = ctx.bot_data["room"]
    async with room.lock:
        await room.links.checkout(update.pre_checkout_query)
