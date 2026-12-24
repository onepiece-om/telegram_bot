# Multi Bot · Telegram

Private chat mein **Start** dabayein. Active Random Chat ko chhodne ke liye /exit karein. `/menu` ya `/start` se section reset hota hai. Section choose karne se pehle plain text par menu aata hai. Chat reopen karne par Telegram automatic /start nahi bhejta. Direct commands bhi available hain.

| Option | Kaise use karein |
| --- | --- |
| Videos | `/videos` par title bhejein. Example `/find Planet Earth`. |
| Padhai | `/study` → Hindi/English notes, lectures, papers, NCERT ya SWAYAM. Example `/study Photosynthesis`. |
| Jobs | `/jobs` par pehle Government Jobs ya Private Jobs choose karein. |
| Government Jobs | Bihar ya Central select karke post/exam likhein. Example `/govt SSC CGL`. |
| Private Jobs | Role ke baad “in” aur city likhein. Example `/private Accountant in Patna`. Fresher, remote aur internship filters bhi hain. |
| Random Chat · 18+ | `/chat` se joining form. Profile confirm karne ke baad match milega. `/exit` se queue ya chat chhodein. |

### Coverage

- Padhai mein Wikipedia introduction mil sakta hai. Ye prepared exam notes nahi hain. Hindi ke liye Devanagari mein topic bhejna useful hai. Education links PDF searches, lectures, courses aur paper portals kholte hain.
- Govt mode mein BPSC, BSSC, BTSC aur UPSC ke selected pages ke notice titles check hote hain. SSC, RRB Patna aur IBPS ke liye direct portal links hain. Eligible notices aur open vacancies alag ho sakti hain. Last date, eligibility aur apply link original notice mein verify karein.
- Private mode mein selected Greenhouse company boards (Razorpay, PayPay India, Groww) check hote hain. Wider search ke liye LinkedIn, Indeed aur company search buttons khulte hain. In websites ki listings bot mein import nahi hoti. Bot apply ya payment nahi karta.
- Study aur Jobs ke liye extra API key ki zaroorat nahi. Sites, quotas, page formats aur network access par results depend karte hain. Listings 10 minutes tak memory mein cache hoti hain. Section state restart par reset ho jaati hai.
- Study/video queries search providers ko jaa sakti hain. External links kholne par search words us site ko jaate hain. Personal flow ke liye bot ki private chat use karein.

## Random Chat · 18+

1. Private chat mein /chat kholein. Nickname, age, gender aur city enter karein. Gender ke liye “Prefer not to say” par “Not shared” dikhega. Kisi bhi desh ki city manually likhein, jaise Dubai, UAE ya Patna, Bihar, India. State aur country optional hain. Bot country guess ya automatically add nahi karta. GPS share na karein. Apna profile check karein aur 18+ confirmation ke baad Join dabayein.
2. Do alag adult accounts ko isi bot mein join karna hoga. Global queue mein jo available hai, usse random match hota hai. Koi simulated user nahi hai. Queue/profile 10 minutes mein expire hote hain. Chat 20 minutes inactivity ke baad band ho jaati hai. Active chat mein partner switch nahi hota. /exit ya /stop se chat end karein. Uske baad hi exit message par New chat button milega. Previous match se turant reconnect nahi hoga.
3. Joining message par partner ki self-reported details dikhti hain. Bot age ya location verify nahi karta. Under-18 age enter karne par 24 hours ka restriction lagta hai. Ye age verification system nahi hai. Live use ke liye operator ko appropriate age assurance aur moderation arrange karni hogi.
4. /media se photo/video sharing manage karein. Connection ke 60 seconds ke baad dono Allow media choose karein. Captions, forwards, locations, voice, contacts aur document files relay nahi hote. Plain text immediately allowed hai. /media se sharing off kar sakte hain. Har naye match par timer aur consent reset hote hain.
5. /exit se dono sides ko exit message aur duration dikhenge. /block se rematch band. /report se block aur report save hoti hai. Reason button optional hai. Last partner ke liye 30 minutes tak, agla match ya restart hone se pehle, exit message par Block aur Report available hain. Active chat mein /menu, /start aur /chat current match ko nahi badalte. Block aur Report current conversation ko turant end karte hain.
6. Bot Telegram profile forward nahi karta. Text aur file IDs ko Telegram Bot API ke through relay karta hai. File contents, metadata aur self-entered details identify kar sakte hain. No end-to-end secrecy. Do not share personal or intimate content. Contact filtering is approximate. The bot does not automatically screen images or video.

### Link sharing and Telegram Stars

- In an active Random Chat, send one visible website address by itself. The bot sends the sender a private invoice for **1 Telegram Star (XTR)**. Only a verified payment sends that link to the same partner. The next URL needs a new payment. Ordinary messages and matches remain free.
- A new unpaid invoice replaces the previous one. Invoices expire after five minutes or at the end of the match. A checkout in progress gets a short grace period for Telegram's payment confirmation. Payment never changes media consent.
- Use a standard HTTP or HTTPS address with a domain name. The bot adds HTTPS to a bare domain. Links hidden under text, multiple links, links in media captions, Telegram and WhatsApp contact domains are blocked. Filters are approximate. The bot does not verify website safety or follow links.
- Set TELEGRAM_BOT_TOKEN and ADMIN_IDS, use persistent SQLite storage and run one polling process. No additional payment provider token is needed. Check /terms and /paysupport in private. Before taking real payments, test with two adult accounts in the [Telegram test environment](https://core.telegram.org/bots/payments-stars). These automated tests simulate Telegram payments.
- Pending links stay in memory. Telegram charge IDs, payer IDs, timestamps, support requests and delivery states are stored in SQLite. If payment arrives after the match has closed, after a restart or if sending fails, the bot requests a refund. A process interruption during delivery can leave a receipt in processing. Check Telegram before issuing a manual refund.
- Users can request review with `/paysupport 12` for receipt 12. Admins should check `/payissues` regularly. Use `/payrefund 12` to issue a real full refund, or `/payresolve 12` to close a reviewed issue. Failed refunds remain listed for follow-up. Support is manual.

### Operator setup

- Set ADMIN_IDS to trusted numeric Telegram user IDs before public use. Admin commands work in private: /reports shows the latest 15 open reports, /ban USER_ID disconnects a user and disables their random chat, /unban USER_ID restores it, /resolve REPORT_NUMBER marks an item reviewed. Reports are stored for manual review. There is no automatic human moderation or external abuse notification.
- Keep DB_PATH on a private persistent disk. SQLite holds the channel index, blocks, reports, bans and temporary underage restrictions. Reports include both IDs, session key, optional reason and timestamp. Resolved entries remain in SQLite until the operator deletes them. Chat bodies and files are not archived by this code. Telegram and your hosting provider have separate data policies. Secure the disk, backups and logs and provide a contact for privacy or abuse requests.
- Run one process only. Profiles, consent, queues and matches are in memory. Restarting clears them. Serial update processing suits a small deployment. Slow external searches may delay chat. No credentials included. Test with two consenting adult accounts before opening to users.
- For a test: account A and B each select Random Chat, enter their profiles and confirm. Check reciprocal profiles and both directions of text. Check an early media attempt stays locked, both choose /media after a minute, then /exit on A should close B too. Check the age gate, report handling and persistent volume before inviting other people.
- Telegram displays the actual fonts and colors. The chat preview uses sample values.

## 1. Start karein

Python service, Dockerfile or Procfile worker mein se sirf ek start karein. Docker mein persistent volume ko /app/data par UID 10001 ke liye writable rakhein. .env.example sirf template hai. Token ko hosting dashboard mein secret ke taur par set karein, Git mein nahi. Purana bot pehle stop karein.

ZIP extract karke files ko repo root mein push karein. Python 3.11 ya 3.12 use karke us folder se run karein jahan `bot_final.py` hai. Project ki saari Python files saath rakhein.

    python -m pip install -r requirements.txt
    python bot_final.py

Run karne se pehle hosting dashboard ya shell mein environment variables set karein. BotFather token ko chat mein ya code mein paste na karein. Windows PowerShell example, sirf apne computer par:

    $env:TELEGRAM_BOT_TOKEN = "YOUR_TOKEN"
    $env:CHANNEL_IDS = "-1001234567890"
    $env:ADMIN_IDS = "123456789"
    python bot_final.py

| Variable | Kya set karna hai |
| --- | --- |
| TELEGRAM_BOT_TOKEN | BotFather token. Required. |
| CHANNEL_IDS | Apne video channels ki numeric IDs, comma-separated. Example `-1001234567890,-1009876543210`. Khali hone par sirf online search chalegi. |
| ADMIN_IDS | Bot ko private chat mein /id bhej kar apni Telegram user ID lein. Chat moderation, import aur /remove ke liye sirf trusted IDs daalein. |
| YOUTUBE_API_KEY | Optional. YouTube Data API v3 results ke liye. |
| TMDB_API_KEY | Optional. TMDB v3 API key. Film/show info, seasons, episodes aur India ke streaming options ke liye. |
| DB_PATH | Default `data/videos.sqlite3`. Hosting par persistent disk ke andar file path rakhein. |
| PORT | Hosting service agar port deti hai toh bot HTTP health check bhi start karega. |

Hosting par build command `python -m pip install -r requirements.txt` aur start command `python bot_final.py` hai. Ek hi polling instance chalayein. Pichla instance pehle stop karein. Bot ko running Python process chahiye. Yeh Cloudflare Workers webhook package nahi hai. Is version mein auto-restart ke liye hosting ki restart policy use karein.

## 2. Apna Telegram channel connect karein

1. Bot ko channel mein admin add karein. Is bot ko channel mein post, edit ya delete karne ki zaroorat nahi hai. Sirf apne authorized channels connect karein.
2. ID ke liye channel ki koi post bot ke private chat mein forward karein, sender name visible rakhein. Agar forwarding protected hai toh channel mein nayi post daal kar bot logs mein “Unconfigured channel ID” dekhein.
3. `CHANNEL_IDS` mein channel ID aur `ADMIN_IDS` mein apni user ID set karke restart karein. Dono IDs alag hain.
4. Ab nayi channel videos search mein aayengi. Test ke liye apni video ka caption `Demo Season 1 Episode 2 #shows` rakhein. Bot ko `/channel Demo S01E02` bhejein.
5. Purani posts automatically import nahi hoti. Configured admin unhe original channel se bot ke private chat mein forward kar sakta hai. Original sender aur caption rakhein. Protected post ke liye channel mein uska caption edit karke update bhejein. Video dobara post karna bhi possible hai.
6. Caption mein `#noindex` daalne se post search se hatt jaati hai. Delete hui post ka index manually hatane ke liye admin private chat mein `/remove -1001234567890 42` bheje, jahan 42 post link ka last number hai. Is command se Telegram ki original post delete nahi hogi.

Channel ke video messages, video files (MP4, MKV, WebM, MOV, AVI etc.), animations aur video notes supported hain. Bot caption, filename aur post ID ko index karta hai. Video ki copy server par store nahi hoti. Bina caption aur filename ki post ko `Video 42` jaisa naam milta hai. Category ke liye caption mein #movies, #episodes, #shorts, #anime, #docs ya menu ke kisi command ka tag add karein. Bina tag ke bhi title search kar sakte hain.

**Access** — Public channel ke unprotected videos bot private chat mein copy karne ki koshish karta hai. Private channel ke liye membership check hota hai. Private ya protected post ka original link hi diya jaata hai. Group mein commands aur inline mode mein channel content nahi dikhta. Bot saare Telegram channels ko search nahi kar sakta.

## 3. Search examples

| Command | Result |
| --- | --- |
| /start | Main menu |
| /find Planet Earth | Connected channels aur enabled online sources |
| /shows Panchayat | TV aur web series |
| /episodes Panchayat S01E02 | Channel aur online search. TMDB series result se season/episode guide kholiye. |
| /movies, /bollywood, /hollywood, /south, /anime, /kdrama | Category browse karein ya command ke baad title likhein |
| /shorts, /trailers, /docs, /cartoons, /sports, /reality | Short videos, trailers, documentaries aur shows |
| /learn, /news, /vlogs, /gaming, /comedy, /interviews, /podcasts, /travel, /food | Baaki categories |
| /channel Demo | Sirf connected channels. Ye search term online sources ko nahi bheja jaata. |
| /online Demo | Sirf online search |
| /all, /popular, /random | All types, Archive ke popular videos ya current results se random pick |

Normal search text enabled online providers ko bhi jaata hai. Sensitive title ke liye /channel use karein. Archive bina key ke chalta hai. YouTube watch links deta hai. TMDB episode details aur streaming info deta hai. Har result ka full video ya download available ho, zaroori nahi. Archive file links sirf tab aate hain jab metadata mein matching files milti hain. Hindi priority metadata par based hai. Category labels exact video content verify nahi karte.

Search snapshot per channel latest 50 matching posts, Archive 25, YouTube 15 aur TMDB 12 tak limited hai. Zyada specific keywords se purani matching post dhoondhein. Buttons 30 minutes, cache eviction ya restart tak chalte hain. Persistent disk na ho toh redeploy par channel index dobara banana pad sakta hai.

Optional inline search ke liye BotFather mein /setinline enable karein. Inline replies sirf Archive search use karti hain.

## Offline checks

    python -m unittest -v

Tests Telegram dispatcher ke saath simulated network responses use karte hain. Real token ki zaroorat nahi hai. Partial outage test mein simulated timeout warning normal hai.

[Telegram Bot API](https://core.telegram.org/bots/api) · [Internet Archive](https://archive.org/advancedsearch.php) · [YouTube](https://developers.google.com/youtube/v3/docs/search/list) · [TMDB](https://developer.themoviedb.org/reference/search-multi). Streaming provider data via JustWatch. This product uses the TMDB API but is not endorsed or certified by TMDB.

## Clean search

Use /start → Videos → All categories for the complete menu. The first screen shows up to five tappable results per page. Files with matching cleaned titles are grouped into options. For channel episodes, use a caption like `Panchayat S01E02 #shows` or `Panchayat Season 1 Episode 2`. Use the same series name before the episode code on every post. Search the series name to group multiple episodes by season, then tap the season for episode buttons. Single matches may appear directly. Online providers use their own metadata. Results depend on available sources. The Telegram app controls fonts, colors, wallpaper and button width.

## Live chat status

The bot shows the partner’s nickname in the connection message with one row of controls. Text replies have no automatic name prefix. The media countdown changes in place at 45, 30 and 15 seconds remaining. At 60 seconds both users can choose whether to allow media. Tap Media for the precise remaining time. Sending a photo, video or /media in the first minute starts one private countdown for that sender. It edits the same notice each second, measured from the connection time. At 00:00 the notice offers a choice about media sharing. Repeated attempts do not reset the clock. The bot discards early uploads. Send a fresh file after both people agree. Leaving the chat stops the timer. Telegram delays or failed edits can affect the display. The server enforces the timer and both permissions independently.

On exit the bot tries to remove its temporary status and sends a short duration summary. Participant messages stay in Telegram history. Stale buttons cannot replace a live match. The previous image renderer and its fonts, artwork and resvg dependency are no longer needed.
