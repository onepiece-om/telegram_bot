"""Study and jobs menus. Chat is intercepted before search."""

from telegram import InlineKeyboardButton as B
from telegram import InlineKeyboardMarkup as K

import resources as r
import vacancies as v
from resources import back, btn

HOME = "Aap kya karna chahte hain?\n\n📥 Video ya MP3 chahiye? Bas link yahan paste karo (YouTube · Instagram · Facebook)."


def home():
    return HOME, K(
        [
            [btn("🎬 Videos", "videos"), btn("💼 Jobs", "jobs")],
            [btn("📚 Padhai", "study"), btn("💬 Random Chat", "chat")],
            [B("💡 Problem / Suggestion", callback_data="sup:open")],
            [btn("❓ Help", "help"), btn("⚙️ More", "more")],
        ]
    )


def more():
    return "⚙️ More", K(
        [
            [B("Language / भाषा", callback_data="pick:go:language"), B("Chat preferences", callback_data="pref:match:open")],
            [B("Alerts", callback_data="career:alerts"), B("Privacy", callback_data="pick:go:privacy")],
            [B("All commands", callback_data="pick:page:home")],
            [btn("⬅️ Back", "home")],
        ]
    )


def state_for(update, ctx):
    if update.effective_chat.type != "private":
        return {}
    return ctx.user_data.setdefault("flow", {})


def screen(state, page):
    state.clear()
    state["mode"] = page
    if page == "more":
        return more()
    if page == "study":
        return r.study_menu()
    if page == "jobs":
        return r.jobs_menu()
    if page in v.SCOPE:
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
    query = " ".join(query.split())[:120]
    if mode in ("study", "hi", "en", "lecture", "papers"):
        return await r.study(session, mode, query)
    return home()
