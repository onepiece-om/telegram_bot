# FindBuddy · TeraBox

This update works with FindBuddy Public or Status. It includes slow-command feedback.
Upload the ZIP to the root of the telegram_bot Codespace on main. Run
`python3 FindBuddy-TeraBox.zip --push` once. The installer runs isolated tests before pushing.
Use `--test` instead for tests only. Wait for the Oracle updater to deploy the commit.
Check the commit with /health in the owner DM.

## One-time setup on the Oracle bot server

As the bot service user, from /home/ubuntu/telegram_bot run
`.venv/bin/python terabox.py --setup https://WORKER.ACCOUNT.workers.dev`
with your exact trusted production Worker origin. Type the Worker API_KEY into
the hidden prompt. Never use a Cloudflare token, Telegram token, TeraBox password
or browser cookie here. Do not paste keys into commands, GitHub, Telegram or chat.
The script checks health and rejection of an anonymous request. A second request
with no share link tests the key. Success stores the key and Worker origin on the
server only in .env.terabox, mode 0600, ignored by git. It leaves .env alone.
No restart is needed after key setup. Repeat to rotate. To disable, remove only
.env.terabox on the server and revoke the Worker key. Remove any duplicate key in
Builds when no longer needed. Keep the production runtime secret.

## Test delivery

In the owner's private chat, send /dl followed by one public HTTPS TeraBox share
link for an MP4 you may download. Use a small test clip first. The existing
verified owner room and topic rules, queue, size limits, temporary local storage,
Telegram deletion timer and /dl on or off apply. No caption is added.
This integration asks for the original file. Quality selection does not transcode it.
No folder picker, password-protected shares or non-MP4 conversions are included.
Health alone cannot verify the session or prove video delivery.
The unofficial Worker sees the share URL and can access its configured account.
Use only a dedicated account and a trusted deployment. The stream URL includes
the share link. Review Worker log retention and avoid logging request URLs.
For cookie_invalid renew the session in the Worker only. Never share cookies.
