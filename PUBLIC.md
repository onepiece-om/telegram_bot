# FindBuddy public video downloads

Upload FindBuddy-Public.zip to the root of the Codespaces checkout on main. Keep the ZIP compressed. This update accepts the FreeLink, Screenshots and Owner releases. It includes the owner group controls and the /screen diagnostic from Owner. Keep the existing numeric SUPPORT_USER_ID. No new token or paid service is needed.

    python3 FindBuddy-Public.zip --push

Use --test to validate without changing the repo. The installer checks base files and tracked edits, runs 318 tests in an isolated copy, then verifies the GitHub main revision after a push. It does not deploy Oracle itself. After the server updater runs, compare the revision in your bot's /health reply with the pushed commit.

## Personal chats

- The new Download button opens /dl. A public user can send a single HTTPS video link from Instagram, Facebook or YouTube without a command. Use only videos you have permission to download. Forwarded messages, replies and normal conversation text do not trigger public automatic downloads. Use a fresh message.
- Auto starts on for public DMs. The /dl menu buttons and /dl on or /dl off change only that account. /dl LINK still works when Auto is off. One public request per ten minutes, including failed attempts once admitted to the queue. File size and queue limits remain. Telegram removes the delivered copy after about ten minutes when the deletion worker runs.
- Owner-only credentials are excluded from public downloads. Random chat, support, profile entry and existing safety restrictions remain separate. Other people cannot use download commands in groups. See OWNER.md for group setup and admin commands.
- The owner can use /dl on in a DM or in a verified private download topic. /dl off stops automatic downloads. Do not paste private links in rooms containing other people.

## DiskWala and Instagram

Only the configured owner can use DiskWala. Send /disk followed by the original app link for diagnostics in your DM or the private owner-and-bot topic. /dl LINK remains silent on DiskWala failures. The downloader also checks public VideoObject metadata for an unambiguous same-origin MP4. For Instagram, the fallback checks a matching reel identity and approved media host. The tests use synthetic pages and a generated silent video with simulated Telegram delivery. A successful test cannot guarantee access to any individual live link.

DW-NOFILE with DW-PAGE means the page returned no usable direct media to this bot. Changing chat or quality cannot make the source expose a file. If the creator permits saving, you can use the app and reply to the latest /disk prompt with the video within one hour. For the next seven days /dl with the original link can reuse that Telegram copy only in the same chat and topic. Send /dl forget LINK to remove the mapping. No login bypass, paid API or link submission to a third-party resolver is added.

Use /errors after a failed attempt to inspect the latest code. Keep URLs, invite links, login cookies and tokens private.
