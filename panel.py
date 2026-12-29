"""Owner-only operations in private chat. Aggregate usage, never store raw messages."""

import asyncio, hmac, os, shutil, sqlite3, tempfile, time, secrets
from pathlib import Path
from datetime import datetime
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from telegram.error import TelegramError
import monitor
import feedback
import chat_safety
import vacancies as v

import owner_access

NAMES = ("screen","large","sources","queue","progress","growth","dashboard", "stats", "health", "errors", "backup", "broadcast", "announce")


def setup(data):
    data["boot"] = time.monotonic()
    db = data["db"]
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_metrics(bot,day,kind,n INTEGER,PRIMARY KEY(bot,day,kind))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_active(bot,tag,last INTEGER,PRIMARY KEY(bot,tag))"
        )
        db.execute("CREATE TABLE IF NOT EXISTS fb_errors(bot,at,kind)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS fb_opt(uid INTEGER,kind TEXT,PRIMARY KEY(uid,kind))"
        )
        db.execute("DELETE FROM fb_active WHERE last < unixepoch()-604800")
        db.execute("DELETE FROM fb_metrics WHERE day<date('now','-31 days')")


def private(update):
    u, c, m = update.effective_user, update.effective_chat, update.effective_message
    return bool(
        u
        and c
        and m
        and c.type == "private"
        and c.id == u.id
        and not u.is_bot
        and not m.sender_chat
        and not m.via_bot
        and not m.forward_origin
        and not getattr(m, "business_connection_id", None)
    )


def owner(update, ctx):
    return private(update) and update.effective_user.id == ctx.bot_data.get(
        "support_owner"
    )


async def observe(update, ctx):
    if not private(update) or owner(update, ctx):
        return
    uid = update.effective_user.id
    d = ctx.bot_data
    q = update.callback_query
    cmd = (q.data or "").split(":") if q else []
    action = (
        cmd[1]
        if len(cmd) > 1 and cmd[0] == "hub"
        else (
            cmd[0]
            if cmd
            else (
                ((update.message.text or "").split() or [""])[0]
                .lower()
                .split("@")[0][1:]
                if (update.message.text or "").startswith("/")
                else ""
            )
        )
    )
    kind = next(
        (
            category
            for category, names in {
                "Jobs": "jobs job govt private jobprofile jobfilters saved browse jp job career sarkari",
                "Videos": "movies videos all open channel online shows shorts find cat episodes popular",
                "Study": "study padhai",
                "Random Chat": "chat rc block report",
                "Support": "support sup",
                "Downloads": "dl",
                "Menu": "start menu home",
                "Settings": "alerts match",
            }.items()
            if action in names.split()
        ),
        None,
    )
    now = int(time.time())
    tag = hmac.digest(d["visitor_key"], str(uid).encode(), "sha256")
    with d["db"] as db:
        db.execute(
            "INSERT OR REPLACE INTO fb_active VALUES(?,?,?)", (ctx.bot.id, tag, now)
        )
        if kind:
            db.execute(
                "INSERT INTO fb_metrics VALUES(?,?,?,1) ON CONFLICT(bot,day,kind) DO UPDATE SET n=n+1",
                (ctx.bot.id, v.today().isoformat(), kind),
            )
    if now >= d.get("stats_prune", 0):
        with d["db"] as db:
            db.execute("DELETE FROM fb_active WHERE last<?", (now - 604800,))
            db.execute("DELETE FROM fb_metrics WHERE day<date('now','-31 days')")
        d["stats_prune"] = now + 3600


def error(data, bot, kind):
    try:
        with data["db"] as db:
            db.execute(
                "INSERT INTO fb_errors VALUES(?,unixepoch(),?)", (bot, kind[:60])
            )
            db.execute(
                "DELETE FROM fb_errors WHERE rowid NOT IN (SELECT rowid FROM fb_errors ORDER BY rowid DESC LIMIT 30)"
            )
    except (KeyError, sqlite3.Error):
        pass


def last_disk_error(db, bot):
    """Return the most recent retained DiskWala error without any share data."""
    row = db.execute(
        "SELECT at,kind FROM fb_errors WHERE bot=? AND kind LIKE 'DiskWala %' "
        "ORDER BY rowid DESC LIMIT 1", (bot,)
    ).fetchone()
    if not row:
        return ""
    at, kind = row
    code = kind.split()[-1]
    if "no public video" in kind:
        code = "DW-NOFILE"
    notes = {
        "DW-NOFILE": "No single supported public file found. App-only links need a permitted copy.",
        "DW-DNS": "Server could not resolve DiskWala. Check /sources.",
        "DW-401": "Sign-in required. Use a public download.",
        "DW-403": "Access denied by DiskWala. Check the creator's download settings.",
        "DW-404": "File or page not found. Check the original link.",
        "DW-410": "Link expired or removed. Request a new link.",
        "DW-429": "Rate limited. Wait before trying again.",
        "DW-SIZE": "File exceeds the limit. Check /large for MP4 splitting.",
        "DW-SPLIT": "Cannot split this file safely. Try a smaller MP4.",
        "DW-FORMAT": "Not a playable MP4. Check the original file.",
        "DW-UPLOAD": "Telegram could not complete delivery. Check /health.",
        "DW-TIMEOUT": "Request timed out. Retry later.",
        "DW-NET": "Network request failed. Check /sources.",
        "DW-SERVICE": "DiskWala temporarily unavailable. Retry later.",
        "DW-URL": "Unsupported link or redirect. Check the share URL.",
        "DW-IO": "Server file error. Check /health.",
        "DW-STORAGE": "Low server storage. Check /health.",
        "DW-SCOPE": "Could not verify the topic. Try the owner DM.",
        "DW-FAILED": "Try /disk with the original link in your private chat.",
    }
    import disk_import
    notes.update(disk_import.ISSUES)
    if code not in notes:
        code = "DW-FAILED"
    when = datetime.fromtimestamp(at, v.IST).strftime("%d %b %H:%M IST")
    return f"Last DiskWala error · {when}\n{code} · {notes[code]}\n\n"


def subscribers(db, kind):
    return [
        uid
        for uid, in db.execute("SELECT uid FROM fb_opt WHERE kind=?", (kind,))
        if not chat_safety.restricted(db, uid)
    ]


def snapshot(source, directory):
    dest = Path(directory)
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    if dest.is_symlink():
        raise OSError()
    dest.chmod(0o700)
    filename = (
        "FindBuddy-"
        + datetime.now(v.IST).strftime("%Y%m%d-%H%M%S")
        + "-"
        + secrets.token_hex(3)
        + ".sqlite3"
    )
    fd, temp = tempfile.mkstemp(dir=dest)
    os.close(fd)
    try:
        src = sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(temp)
            try:
                src.backup(dst, pages=128)
                if dst.execute("pragma quick_check").fetchone() != ("ok",):
                    raise sqlite3.DatabaseError()
            finally:
                dst.close()
        finally:
            src.close()
        os.replace(temp, dest / filename)
        for file in sorted(
            dest.glob("FindBuddy-????????-??????-??????.sqlite3"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[3:]:
            file.unlink()
    finally:
        Path(temp).unlink(missing_ok=True)
    return filename


def health(data):
    ram = "unavailable"
    try:
        mem = {
            s.split(":")[0]: int(s.split()[1])
            for s in Path("/proc/meminfo").read_text().splitlines()
        }
        ram = f"{(mem['MemTotal']-mem['MemAvailable'])//1024} / {mem['MemTotal']//1024} MB"
    except (OSError, ValueError, KeyError):
        pass
    disk = shutil.disk_usage(".")
    workers = [
        k
        for k in ("alert_task", "visitor_task", "refresh_job", "dl_task")
        if k in data and not data[k].done()
    ]
    return (
        f"FindBuddy online · {(time.monotonic()-data['boot'])//60:.0f} min uptime\nServer RAM · {ram}\nDisk free · {disk.free/2**30:.1f} / {disk.total/2**30:.1f} GB\nWorkers · "
        + (", ".join(workers) or "none")
    )


async def command(update, ctx):
    msg = update.message
    key = msg.text.split()[0].split("@")[0][1:].lower()
    if not owner(update, ctx) and not (key in owner_access.PANEL and owner_access.verified(update,ctx)):
        return
    if key == "screen":
        return await owner_access.screen(msg,ctx)
    uid = msg.chat_id
    d = ctx.bot_data
    db = d["db"]
    bot = ctx.bot.id
    parts = msg.text.split(maxsplit=1)
    name = parts[0].split("@")[0][1:].lower()
    import command_menu as cm
    kb = cm.nav("dashboard","health","stats","errors")
    if name=="large":
        import extras,download
        if parts[1:] in (["on"],["off"]) and not download.LOCAL:
            extras.put(db,uid,"large",parts[1])
        text=monitor.capacity()
        if download.LOCAL:
            text+="\nLocal mode configured. Verify the API service and shared folder before sending a large file."
            kb=cm.nav("dashboard","queue")
        else:
            text+="\nSplit MP4 · "+extras.get(db,uid,"large","off")+"\nOn allows owner videos up to 450 MiB as separate playable parts. Long keyframe gaps may prevent splitting. Large files use more traffic. For single files use a local Bot API server."
            kb=K([[cm.button("Split on","make:split"),cm.button("Split off","make:single")],[cm.go("queue"),cm.go("dashboard")]])
    elif name=="sources":
        kb=K([[cm.button("Check now","make:check"),cm.go("sources")],[cm.go("dashboard")]])
        text=monitor.sources(d)
        if parts[1:]==["check"]:
            if d.get("probe_busy") or d.get("probe_after",0)>time.monotonic():
                text="Check running or on cooldown. Refresh with /sources in a minute.\n"+text
            else:
                d["probe_busy"]=True
                d["probe_after"]=time.monotonic()+120
                async def check():
                    try:
                        await monitor.probe(d)
                        if uid < 0:
                            import support
                            if not await support.private_pair(ctx, uid):
                                return
                        await msg.reply_text(monitor.sources(d),reply_markup=kb)
                    except Exception as exc:
                        error(d,bot,"Status check "+type(exc).__name__)
                    finally:
                        d["probe_busy"]=False
                text="Checking configured sources…"
                d["live_probe"]=asyncio.create_task(check())
    elif name=="queue":
        text=monitor.queue(d)
        kb=cm.nav("queue","progress","health","dashboard")
    elif name=="growth":
        text=monitor.summary(d,True)
        kb=cm.nav("dashboard","stats","queue","sources")
    elif name=="progress":
        import extras
        if parts[1:] in (["on"],["off"]):
            extras.put(db,uid,"progress",parts[1])
        text="Download progress · "+extras.get(db,uid,"progress","off")+"\nShow detailed video progress in your private chat when on. Percent appears when the stream size is known. Slow requests always show a brief status."
        kb=K([[cm.button("On","make:show"),cm.button("Off","make:hide")],[cm.go("queue"),cm.go("dashboard")]])
    elif name == "dashboard":
        kb = cm.dashboard()
        count = lambda sql: db.execute(sql, (bot,)).fetchone()[0]
        total = count("SELECT count(*) FROM visitor_seen WHERE bot=?")
        active = count(
            "SELECT count(*) FROM fb_active WHERE bot=? AND last>=unixepoch()-86400"
        )
        new = count(
            "SELECT count(*) FROM fb_active WHERE bot=? AND last>=unixepoch()-604800"
        )
        reports = db.execute(
            "SELECT count(*) FROM chat_reports WHERE resolved=0"
        ).fetchone()[0]
        text = f"FindBuddy · Owner\n\nTracked visitors · {total}\nActive 24h · {active}\nActive 7d · {new}\nOpen reports · {reports}\nJob alerts · {len(subscribers(db,'jobs'))}\nAnnouncements · {len(subscribers(db,'news'))}\n\n/stats   /health   /errors\n/backup   /broadcast   /group\n/quality   /history   /audio   /lyrics   /summary\n\n/broadcast previews first. /backup stays on your server."
        text+="\n\n"+monitor.summary(d)
    elif name == "stats":
        rows = db.execute(
            "SELECT kind,sum(n) FROM fb_metrics WHERE bot=? AND day>=date(?,'-6 days') GROUP BY kind ORDER BY sum(n) DESC",
            (bot, v.today().isoformat()),
        )
        text = "Feature taps and commands · 7 days IST\nOwner excluded\n\n" + (
            "\n".join(f"{k} · {n}" for k, n in rows) or "No activity recorded yet."
        )
    elif name == "health":
        text = health(d)+"\n"+monitor.capacity()+"\nStarted from · "+d["release"]+"\n/screen · /sources · /queue"
    elif name == "errors":
        rows = db.execute(
            "SELECT at,kind FROM fb_errors WHERE bot=? ORDER BY rowid DESC LIMIT 12",
            (bot,),
        )
        text = last_disk_error(db, bot) + "Recent errors · IST\n" + (
            "\n".join(
                f"{datetime.fromtimestamp(t,v.IST):%d %b %H:%M} · {k}" for t, k in rows
            )
            or "No recorded errors."
        )
        from importlib.metadata import version, PackageNotFoundError
        import sys
        def tool(package):
            try:
                return version(package)
            except PackageNotFoundError:
                return "missing"
        text += (f"\n\nReel diagnostics · Python {sys.version_info.major}.{sys.version_info.minor}"
                 f"\nyt-dlp {tool('yt-dlp')} · curl-cffi {tool('curl-cffi')}")
    elif name == "backup":
        source = db.execute("pragma database_list").fetchone()[2]
        if not source:
            text = "File database unavailable."
        elif len(parts) != 2 or parts[1] != "confirm":
            text = "Create a database backup on the server? Only the latest three are retained."
            kb = K([[cm.button("Create backup","make:backup"), cm.button("Cancel","page:owner")]])
        elif d.get("backup_busy"):
            text = "Backup already running."
        else:
            d["backup_busy"] = True

            async def run():
                try:
                    filename = await asyncio.to_thread(
                        snapshot, source, Path.home() / ".findbuddy-backups"
                    )
                    result = f"Checked SQLite backup saved on server\n~/.findbuddy-backups/{filename}\nLatest 3 kept. No copy sent to Telegram."
                except (sqlite3.Error, OSError) as e:
                    error(d, bot, type(e).__name__)
                    result = "Backup failed. Check disk space and permissions."
                finally:
                    d.pop("backup_busy", None)
                await ctx.bot.send_message(chat_id=uid, text=result, reply_markup=kb)

            feedback.schedule(ctx, run(), "Creating backup…")
            return
    else:
        if len(parts) < 2 or len(parts[1]) > 1000:
            text = "Announcement · Preview before sending to subscribers."
            kb = K([[cm.button("Write announcement","ask:broadcast")],[cm.go("dashboard")]])
        else:
            recipients = set(subscribers(db, "news")) - {uid}
            token = secrets.token_hex(6)
            d["preview"] = (token, time.monotonic() + 180, parts[1], recipients)
            text = f"Preview · {len(recipients)} opted-in recipients\n\n📢 {parts[1]}"
            kb = K(
                [
                    [
                        B("Send", callback_data="cast:send:" + token),
                        B("Cancel", callback_data="cast:cancel:" + token),
                    ]
                ]
            )
    await msg.reply_text(
        text, reply_markup=kb, disable_web_page_preview=True
    )


async def confirm(update, ctx):
    q = update.callback_query
    preview = ctx.bot_data.get("preview")
    if (
        not owner(update, ctx)
        or not preview
        or q.data.split(":")[-1] != preview[0]
        or time.monotonic() >= preview[1]
    ):
        return await q.answer("Unavailable")
    _, _, text, users = ctx.bot_data.pop("preview")
    await q.answer()
    if q.data.startswith("cast:cancel:"):
        return await q.edit_message_text("Cancelled.")
    await q.edit_message_text("Sending to opted-in users…")

    async def deliver():
        db = ctx.bot_data["db"]
        from alerts import broadcast

        count = await broadcast(
            ctx.bot,
            db,
            users,
            "📢 " + text,
            K([[B("Stop announcements", callback_data="career:news:off")]]),
            kind="news",
        )
        await ctx.bot.send_message(chat_id=q.from_user.id, text=f"Delivered · {count}")

    ctx.application.create_task(deliver())
