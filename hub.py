"""Study and jobs menus. Chat is intercepted before search."""

from telegram import InlineKeyboardMarkup as K

import resources as r
from resources import back, btn

HOME = "Aap kya karna chahte hain?"


def home():
    return HOME, K(
        [
            [btn("🎬 Videos", "videos"), btn("📚 Padhai", "study")],
            [btn("💼 Jobs", "jobs"), btn("💬 Random Chat", "chat")],
            [btn("Help", "help")],
        ]
    )


def state_for(update, ctx):
    if update.effective_chat.type != "private":
        return {}
    return ctx.user_data.setdefault("flow", {})


def screen(state, page):
    state.clear()
    state["mode"] = page
    if page == "study":
        return r.study_menu()
    if page == "jobs":
        return r.jobs_menu()
    if page in r.SCOPE:
        return r.govt_menu(page)
    if page == "private":
        return r.private_menu()
    prompts = {
        "en": "English notes · Send a topic, e.g. Photosynthesis",
        "hi": "Hindi notes · Topic bhejein, jaise प्रकाश संश्लेषण",
        "lecture": "Video lectures · Subject ya topic bhejein.",
        "papers": "Exam papers · Exam ka naam bhejein.",
        "remote": "Work from home · Role bhejein.",
        "fresher": "Fresher jobs · Role aur city bhejein.",
        "intern": "Internships · Role aur city bhejein.",
    }
    if page in prompts:
        return prompts[page], K(
            [back("private" if page in ("remote", "fresher", "intern") else "study")]
        )
    state.clear()
    return home()


async def search(ctx, mode, query):
    session = ctx.bot_data["session"]
    cache = ctx.bot_data.setdefault("feed_cache", {})
    query = " ".join(query.split())[:120]
    if mode in ("study", "hi", "en", "lecture", "papers"):
        return await r.study(session, mode, query)
    if mode in r.SCOPE:
        return await r.government(session, cache, mode, query)
    if mode in ("private", "remote", "intern", "fresher"):
        return await r.private_jobs(session, cache, mode, query)
    if mode == "jobs":
        return r.jobs_menu()
    return home()
