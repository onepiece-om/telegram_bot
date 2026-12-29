# FindBuddy FreeLink · one installation

Upload FindBuddy-FreeLink.zip to your GitHub Codespaces repository root on main. Leave it zipped. It includes the earlier DiskCheck and Plus changes. No other patch should be applied afterwards.

Optional preview only

    python3 FindBuddy-FreeLink.zip --test

One combined push, including tests

    python3 FindBuddy-FreeLink.zip --push

Run the second command once when ready. It checks the source files, runs all 284 local tests in a temporary folder without production data, then fetches main, makes one commit and verifies the remote revision. It stops on an incompatible base or tracked local edits. It never force-pushes. A successful push deletes only the untracked installer matching the original filename. If GitHub accepts the push, the existing auto-updater may deploy it. A failed test never triggers a push.

## Oracle Ubuntu

In the bot DM check /health for the running revision after your existing update timer fires. Match it to Verified origin/main. Oracle checks if needed

    cd ~/telegram_bot
    git rev-parse --short=12 HEAD
    systemctl is-active findbuddy-update.timer telegrambot
    .venv/bin/python check_feeds.py

The existing systemd updater, if previously installed, continues to work. The repo copy of FindBuddy-AutoUpdate.sh now uses full test discovery. Updating the already installed updater is optional. Only on the original Ubuntu deployment with the same paths and service names, review it and run bash FindBuddy-AutoUpdate.sh once from the project root. This replaces the updater units and starts the timer. The ZIP never runs sudo. Test with a disposable, authorised small MP4. Test a second upload before raising limits. Back up production data separately and restore only to a spare directory. To undo the code update use a normal git revert of the verified release commit. Do not reset the database.

## Owner controls in the private bot chat

- /dashboard opens the menu. Use /health to check the running revision, mode, file limit and available storage. Access uses the existing numeric support owner. Keep your support group private with only owner and bot.
- /sources shows last checks and last successful checks in IST. Check now tests the five configured media homepages and public job indexes. Manual checks have a two-minute cooldown. Background checks start after 45 seconds and run approximately hourly. Website status, job rows, scheduled notice sync and actual video attempts are separate. HTTP 200 is not proof a file is accessible. A redirect can mean the site expects an app or session. Generic owner URLs are grouped as Other and are never automatically rechecked.
- /growth shows seven days of new visitors and successful, failed and retried video requests. Metrics start with this release, measured in IST. New visitor counts follow the existing support-inbox visitor tracker. Only aggregates go into new statistics tables. Existing jobs, settings and tickets remain in place.
- /queue lists active and pending video requests without links or user identifiers. Capacity is eight including the running request. Two places are reserved for owner requests. One video is processed at a time. Restart clears the in-memory queue. Audio and summary keep their own busy behavior. Some transient retrieval failures receive one additional bot attempt. Access denial, app-only pages and Telegram upload errors are not re-submitted.
- /progress is off by default. Choose On for temporary status in the owner DM. Percent is per stream when total bytes are available. Unknown totals show transferred bytes or current stage. Telegram upload progress is displayed as a stage. Status deletion is best effort. The owner group stays quiet.
- /dl followed by an authorised video URL keeps video-only Instagram and DiskWala delivery. To stop automatic link handling use /dl off once after updating. To resume, choose Auto on in /dl. Public video sites retain their original cooldown and limits.
- /disk lets you check a free, authorised DiskWala HTTPS /app/ URL with its original 24-hex-character ID and no query. Eligible direct files and supported same-origin redirects are handled. /errors contains short diagnostics. If the page only opens the app, you can reply to the guided prompt within one hour with your permitted video. That manual action stores a Telegram file reference for reuse in the same chat and topic for seven days. /dl forget LINK unlinks it. Telegram copies remain in Telegram. No login, payment bypass or third-party forwarding is added.

## Large MP4 files

Select /large then Split on in your owner DM to enable multipart delivery without another API server. Default cloud cap is 49 MiB per upload. The larger source limit of 450 MiB is for owner video jobs only. Supported MP4s are split at keyframes without re-encoding, validated before sending and delivered in order. Remain in the chat and save parts as they arrive. Normal 10-minute cleanup applies to each bot upload. A long gap between keyframes, missing duration, unsupported format, low space or a Telegram outage can prevent delivery. Some parts may already have been sent if a later upload fails. Use lower quality if the provider supports it.

Single uploads up to the configured 1900 MiB cap still need an actual local Telegram Bot API service. The patch preserves existing local mode. It does not provision another service, log your bot out or change credentials. On a small VM start with Split on. For a planned migration follow the official instructions at https://github.com/tdlib/telegram-bot-api#moving-a-bot-to-a-local-server . Provision the official server in local mode on a private loopback interface with its own API ID and hash. Verify it and the shared absolute directory, disk space and permissions. Plan a maintenance window. Stop the cloud polling client and use Telegram logOut as documented before switching. Set BOT_API_URL to the local HTTP base without /bot and DOWNLOAD_DIR to a shared dedicated directory readable at the same path on both services. Start only one polling client. Use /health and a non-sensitive file to verify. Never post tokens, login codes or cookies in chat.

## Public controls and safety

/language selects Hindi, English or the default Hinglish for main menus, common navigation, job consent and selected prompts in private chat. The choice is stored separately from /match. Technical diagnostics, some secondary screens, external listings and chat messages retain their original language. /chat uses stricter contact filtering, including short split fragments over 60 seconds. Filter context stays in memory and resets for a new match. City remains optional. Users should keep it hidden. Declared age is not verified. Filters can miss obfuscated details or reject innocent messages. Block and report remain available. Existing age and media restrictions remain in place.

## Free DiskWala checks

In the owner DM, try /disk LINK. A single public video can be sent without a caption. This version also checks same-site Download video actions and MP4 sources without a filename extension, and MP4 filenames in server attachment headers. DW-DNS indicates a name lookup failure after retry. DW-NOFILE means no single supported public file was found. It does not tell you whether Gallery download is enabled in the app. App-only links still require the manual step above. The tests use simulated HTTP and Telegram responses with generated media. They do not check a specific live link.
