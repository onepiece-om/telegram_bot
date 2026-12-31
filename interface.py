"""Translate known UI literals only. Do not translate relayed messages, notices or queries."""

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from telegram.ext import ExtBot
import sqlite3
import feedback

HI = {
    "Aap kya karna chahte hain?\n\n📥 Video ya MP3 chahiye? Bas link yahan paste karo (YouTube · Instagram · Facebook).": "आप क्या करना चाहते हैं?\n\n📥 वीडियो या MP3 चाहिए? बस लिंक यहाँ पेस्ट करें (YouTube · Instagram · Facebook)।",
    "Aap kya karna chahte hain?": "आप क्या करना चाहते हैं?",
    "💡 Problem / Suggestion": "💡 समस्या / सुझाव",
    "❓ Help": "❓ मदद",
    "⚙️ More": "⚙️ और",
    "⬅️ Back": "⬅️ वापस",
    "🎬 Videos": "🎬 वीडियो",
    "📚 Padhai": "📚 पढ़ाई",
    "💼 Jobs": "💼 नौकरियाँ",
    "💬 Random Chat": "💬 रैंडम चैट",
    "Chat preferences": "चैट की पसंद",
    "Alerts": "सूचनाएँ",
    "Help": "मदद",
    "Support": "सहायता",
    "All commands": "सभी कमांड",
    "FindBuddy · Choose an option": "FindBuddy · विकल्प चुनें",
    "Jobs · Choose an option": "नौकरियाँ · विकल्प चुनें",
    "Owner tools · Choose an option": "मालिक के विकल्प",
    "Help & privacy · Choose an option": "मदद और गोपनीयता",
    "Commands": "कमांड",
    "‹ Commands": "‹ कमांड",
    "Main menu": "मुख्य मेन्यू",
    "‹ Back": "‹ वापस",
    "Next ›": "आगे ›",
    "Cancel": "रद्द करें",
    "Refresh": "फिर देखें",
    "Video categories": "वीडियो श्रेणियाँ",
    "Find": "खोजें",
    "Videos": "वीडियो",
    "Study": "पढ़ाई",
    "Jobs": "नौकरियाँ",
    "Help & privacy": "मदद और गोपनीयता",
    "Owner tools": "मालिक के विकल्प",
    "Random chat": "रैंडम चैट",
    "Reel caption": "रील का कैप्शन",
    "Download": "डाउनलोड",
    "Download video · Auto on\nYouTube, Instagram or Facebook\nPaste one public video link.\nOne request every 10 minutes.":
        "वीडियो डाउनलोड · ऑटो चालू\nYouTube, Instagram या Facebook\nएक सार्वजनिक वीडियो का लिंक भेजें।\nहर 10 मिनट में एक अनुरोध।",
    "Download video · Auto off\nYouTube, Instagram or Facebook\nUse /dl LINK for one video.\nOne request every 10 minutes.":
        "वीडियो डाउनलोड · ऑटो बंद\nYouTube, Instagram या Facebook\nएक वीडियो के लिए /dl LINK भेजें।\nहर 10 मिनट में एक अनुरोध।",
    "Download from link": "लिंक से डाउनलोड",
    "Quality": "गुणवत्ता",
    "Audio": "ऑडियो",
    "Summary": "सारांश",
    "History": "इतिहास",
    "Dashboard": "डैशबोर्ड",
    "Large videos": "बड़े वीडियो",
    "Stats": "आँकड़े",
    "Errors": "त्रुटियाँ",
    "Health": "सर्वर की स्थिति",
    "Growth": "नए यूज़र",
    "Progress": "प्रगति",
    "Queue": "कतार",
    "Sources": "स्रोत",
    "Check now": "अभी जाँचें",
    "Check link": "लिंक जाँचें",
    "Auto off": "ऑटो बंद करें",
    "Auto on": "ऑटो चालू करें",
    "Backup": "बैकअप",
    "On": "चालू",
    "Off": "बंद",
    "Split on": "भागों में भेजें",
    "Split off": "भाग बंद करें",
    "Support group": "सहायता ग्रुप",
    "Government Jobs": "सरकारी नौकरियाँ",
    "Private Jobs": "निजी नौकरियाँ",
    "Private jobs": "निजी नौकरियाँ",
    "Government": "सरकारी",
    "Current government openings": "खुली सरकारी भर्तियाँ",
    "Current private openings": "खुली निजी भर्तियाँ",
    "Current Bihar openings": "बिहार की खुली भर्तियाँ",
    "Current central openings": "केंद्र की खुली भर्तियाँ",
    "SarkariExam · Current openings": "SarkariExam · खुली भर्तियाँ",
    "Bihar Govt": "बिहार सरकार",
    "Central Govt": "केंद्र सरकार",
    "Railways": "रेलवे",
    "Banking": "बैंकिंग",
    "Results": "परिणाम",
    "Admit cards": "प्रवेश पत्र",
    "Answer keys": "उत्तर कुंजी",
    "Exam notices": "परीक्षा सूचनाएँ",
    "Job alerts": "नौकरी की सूचनाएँ",
    "Job profile": "जॉब प्रोफ़ाइल",
    "Saved jobs": "सेव की गई नौकरियाँ",
    "Job filters": "जॉब फ़िल्टर",
    "Filters": "फ़िल्टर",
    "Pay · Experience · Location": "वेतन · अनुभव · स्थान",
    "Internships": "इंटर्नशिप",
    "Fresher": "फ़्रेशर",
    "Work from home": "घर से काम",
    "Video lectures": "वीडियो व्याख्यान",
    "Hindi notes": "हिंदी नोट्स",
    "English notes": "अंग्रेज़ी नोट्स",
    "Exam papers": "प्रश्न पत्र",
    "NCERT books": "NCERT की किताबें",
    "Haan, set up karein": "हाँ, प्रोफ़ाइल बनाएँ",
    "Skip · All jobs": "छोड़ें · सभी नौकरियाँ",
    "Other / Skip": "अन्य / छोड़ें",
    "Send a title or choose a category.": "नाम भेजें या श्रेणी चुनें।",
    "Search by title": "नाम से खोजें",
    "Browse": "सूची देखें",
    "Categories": "श्रेणियाँ",
    "TV & series": "टीवी और सीरीज़",
    "My channels": "मेरे चैनल",
    "Popular": "लोकप्रिय",
    "Hide city": "शहर छिपाएँ",
    "Edit profile": "प्रोफ़ाइल बदलें",
    "Confirm & find partner": "पुष्टि करके साथी खोजें",
    "Block": "ब्लॉक करें",
    "Report": "रिपोर्ट करें",
    "Skip": "छोड़ें",
    "Clear": "हटाएँ",
    "Privacy": "गोपनीयता",
    "My ID": "मेरी आईडी",
    "Download video · Auto on": "वीडियो डाउनलोड · ऑटो चालू",
    "Download video · Auto off": "वीडियो डाउनलोड · ऑटो बंद",
    "Download video · YouTube, Instagram or Facebook": "वीडियो डाउनलोड · YouTube, Instagram या Facebook",
    "Download queue full. Try again shortly.": "डाउनलोड की कतार भर गई है। थोड़ी देर बाद कोशिश करें।",
    "Job profile saved.": "जॉब प्रोफ़ाइल सेव की गई।",
}
EN = {
    "Aap kya karna chahte hain?\n\n📥 Video ya MP3 chahiye? Bas link yahan paste karo (YouTube · Instagram · Facebook).": "What would you like to do?\n\n📥 Need a video or MP3? Just paste the link here (YouTube · Instagram · Facebook).",
    "Aap kya karna chahte hain?": "What would you like to do?",
    "📚 Padhai": "📚 Study",
    "Haan, set up karein": "Yes, set up",
    "Skip · All jobs": "Skip · All jobs",
}


def pair(raw, en, hi):
    HI[raw] = hi
    EN[raw] = en


pair(
    "Padhai\nTopic bhejein ya resource choose karein.",
    "Study\nSend a topic or pick a resource.",
    "पढ़ाई\nविषय भेजें या कोई संसाधन चुनें।",
)
pair(
    "Jobs\nKis type ki job chahiye? SSC CGL ya Sales in Patna bhi type kar sakte hain.",
    "Jobs\nChoose a category or type SSC CGL or Sales in Patna.",
    "नौकरियाँ\nश्रेणी चुनें या SSC CGL या Sales in Patna लिखें।",
)
pair(
    "Private Jobs\nRole aur city bhejein, jaise Sales in Patna.",
    "Private jobs\nSend role and city, e.g. Sales in Patna.",
    "निजी नौकरियाँ\nकाम और शहर लिखें, जैसे Sales in Patna।",
)
for label in ("Government Jobs", "Central Govt", "Bihar Govt"):
    pair(
        label + "\nExam ya post bhejein, ya list chunein.",
        label + "\nSend an exam or job title, or choose a list.",
        HI[label] + "\nपरीक्षा या पद लिखें या सूची चुनें।",
    )
for i, (raw, en, hi) in enumerate(
    [
        ("Abhi aap kya karte hain?", "What do you currently do?", "आप अभी क्या करते हैं?"),
        (
            "Aapka kaam ya pasand ki field kya hai?",
            "Which field interests you?",
            "आपका काम या पसंदीदा क्षेत्र क्या है?",
        ),
        (
            "Aapki highest completed qualification kya hai?",
            "Highest completed qualification?",
            "आपकी पूरी की हुई सबसे ऊँची योग्यता क्या है?",
        ),
    ],
    1,
):
    step = f"{i}/3 · "
    pair(
        step + raw + "\nNeeche se ek option chunein.",
        step + en + "\nChoose an option.",
        step + hi + "\nएक विकल्प चुनें।",
    )


def translate(text, lang):
    words = HI if lang == "hi" else EN
    if text.startswith("💼 Aapke liye relevant jobs pehle dikhayein?\n\n"):
        return (
            "💼 संबंधित नौकरियाँ पहले दिखाएँ?\n\nआपकी अनुमति से काम, क्षेत्र और पढ़ाई आपकी Telegram ID के साथ सेव होंगे। सरकारी और निजी नौकरियों का क्रम बदलेगा। बाकी नौकरियाँ भी दिखेंगी। जन्मतिथि और स्थान वैकल्पिक हैं।\n\nप्रोफ़ाइल कंपनियों, वेबसाइटों या सहायता ग्रुप को नहीं भेजी जाएगी। छोड़ने पर सिर्फ़ वह चुनाव याद रहेगा। /jobprofile से बदलें या हटाएँ।"
            if lang == "hi"
            else "💼 Show relevant jobs first?\n\nWith consent, your work status, field and education are saved with your Telegram ID. They reorder government and private jobs. Other jobs remain visible. Birth date and location are optional.\n\nYour profile is not sent to employers, job sites or the support group. Skip stores only that choice. Edit or delete with /jobprofile."
        )
    if lang == "hi" and text.endswith(" · Choose how to search"):
        return text.removesuffix(" · Choose how to search") + " · खोज का तरीका चुनें"
    return words.get(text, text)


class MenuBot(ExtBot):
    __slots__ = ("_ui_db",)

    def attach_ui(self, db):
        self._ui_db = db

    async def _post(self, endpoint, data=None, **kwargs):
        # PTB 21.4 central send/edit hook. Only replace bot-authored menu literals.
        db = getattr(self, "_ui_db", None)
        if (
            db is not None
            and data
            and endpoint in ("sendMessage", "editMessageText", "editMessageReplyMarkup")
        ):
            uid = data.get("chat_id")
            kb = data.get("reply_markup")
            if isinstance(uid, int) and uid > 0 and isinstance(kb, K):
                try:
                    row = db.execute(
                        "SELECT val FROM fb_choice WHERE uid=? AND kind='ui'", (uid,)
                    ).fetchone()
                except sqlite3.Error:
                    row = None
                if row and row[0] in ("en", "hi"):
                    lang = row[0]
                    words = HI if lang == "hi" else EN
                    data = dict(data)
                    if data.get("text"):
                        data["text"] = translate(data["text"], lang)

                    def button(b):
                        if (
                            b.callback_data
                            and b.text in words
                            and not b.callback_data.startswith(
                                ("result:", "open:", "play:", "cast:")
                            )
                        ):
                            return B(words[b.text], callback_data=b.callback_data)
                        return b

                    data["reply_markup"] = K([[button(b) for b in r] for r in kb.inline_keyboard])
        result = await super()._post(endpoint, data, **kwargs)
        feedback.responded(endpoint, data)
        return result


async def language(update, ctx):
    import panel, extras

    if not panel.private(update):
        return
    uid = update.effective_user.id
    arg = ctx.args[0] if ctx.args else ""
    if arg in ("hi", "en", "default"):
        extras.put(ctx.bot_data["db"], uid, "ui", "Any" if arg == "default" else arg)
    current = extras.get(ctx.bot_data["db"], uid, "ui", "default")
    text = {
        "hi": "मेन्यू की भाषा · हिंदी\nचैट की भाषा /match से बदलें।",
        "en": "Menu language · English\nUse /match for chat language.",
        "default": "Menu language / मेन्यू की भाषा · Hinglish",
    }[current]
    await update.message.reply_text(
        text,
        reply_markup=K(
            [
                [B("हिंदी", callback_data="pick:ui:hi"), B("English", callback_data="pick:ui:en")],
                [
                    B("Hinglish", callback_data="pick:ui:default"),
                    B("Main menu", callback_data="hub:home"),
                ],
            ]
        ),
    )
