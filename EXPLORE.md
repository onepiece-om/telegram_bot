# FindBuddy Explore

## Deploy from Codespaces

Use the repository root on main after TeraFix. Apply just this one ZIP. Upload FindBuddy-TeraCheck.zip and run `python3 FindBuddy-TeraCheck.zip --push`. For an isolated test without committing use `--test`. The installer checks source hashes and the offline suite before changing files. It does not copy your database, .env or .env.terabox. Check the resulting short commit against /health after the Oracle updater runs. If needed run `sudo systemctl start findbuddy-update.service` on Oracle.

## TeraBox quick start

Open a fresh `/explore` in your private chat and tap **TeraBox**. The active tab has a check mark. One-time setup options are also available through `/explore tera`.

- **Add folder** remembers a public share. Reply to the prompt with the link. The checking message updates with the result. Use **Send video here** to receive a listed MP4.
- **Add channel** follows new posts on a channel you manage. No need to submit each share individually.
- **Test link** checks a share with the configured Worker using a short byte range from the first MP4 candidate. No source is stored. TB-LIST-404 indicates no listing. TB-STREAM-404 means the listing succeeded but the Worker could not open the file. TB-FILES means no eligible MP4 was listed. TB-OK only verifies the file header. Full uploads can still fail.
- For multiple videos in the owner DM choose **Add to Explore** to save the source and choose a clip. A pending offer keeps the link in memory for five minutes. A newer offer replaces it. To remove a saved source use /explore remove ID.
- **Get video** sends one public MP4 through the normal download queue without adding a source.
- **Check Worker** checks the configured key and whether a session is configured. It cannot verify that a specific file is available. Never enter a key or cookie into Telegram.
- **Refresh** on TeraBox rechecks the latest share. **Sources → Sync now** schedules all sources. On an explicit listing error 404 not_found the bot tries equivalent public link forms. A terasharefile.com or terasharelink.com link may trigger up to four listing calls in total. The alternate result must match the original share ID. Private and deleted videos remain unavailable.

## Use the owner's private Telegram chat

- Send `/explore` or open Download → Explore. The command in an approved owner group routes to the owner DM. Keep source links in the DM.
- Automatic discovery starts with NASA public video search. A different space or nature topic is selected daily. Use `/explore discover aurora` for another search source. Queries go to NASA. NASA may return older clips or no playable MP4.
- To collect channel posts, add FindBuddy to a channel you manage, with the minimum admin permissions needed to receive posts and check membership. Use `/explore channel @yourchannel` or replace the handle with a numeric -100 channel ID. On first install configured CHANNEL_IDS are included, with up to 100 previously indexed video entries per channel. New connections receive future and edited posts. Telegram does not supply arbitrary channel history or a deletion feed. Use #noindex in an edit to withdraw a post, or remove its source.
- New Telegram video posts and MP4 documents are available through **Send video here**. Telegram copies the original post to your DM with the caption cleared. Native posts play in Telegram. A protected or removed post may be unavailable.
- Public TeraBox links in connected channel posts, captions and URL buttons are queued automatically. Use `/explore folder YOUR_PUBLIC_HTTPS_SHARE` once to follow a separate public share. This uses the existing unofficial Worker and your .env.terabox. Only MP4s returned by the Worker are considered, up to the first 200 entries per share, with no recursion or password support. The Worker does not supply global TeraBox recommendations. No new account is needed for this patch.
- `/explore sources` lists source IDs, counts and status. `/explore sync` requests a background refresh, and `/explore remove 2` removes source 2 from Explore only. The normal interval is about 30 minutes for folders and NASA. New channel links queue on arrival and are rechecked daily. There is a 3-second pause between lookups. Refresh the menu after syncing.
- `/explore search earth` filters titles. Use Next, Prev, Shuffle, Like, Save, History, Most played, Channels or TeraBox. Most played counts your own plays and successful deliveries. Save bookmarks the entry while its source is available. It does not preserve a video file.
- The feed shows up to 500 matching items. Periodic pruning keeps up to 3,000 video rows and 300 recent channel shares. Source URLs and metadata live in the server database and backups. Anyone with access to that database could see them. Add only authorized sources. Never send credentials through chat. If an old session or API key was exposed, revoke it and update the Worker and private server setup per TERABOX.md.
- TeraBox and NASA delivery uses one temporary file and the existing Telegram upload limit. Explore allows one transfer at a time on a separate queue. Before starting, it reserves twice the regular upload limit plus 512 MiB of free disk space for other work. The temporary directory is removed after delivery or failure. The bot schedules deletion of its DM video after 10 minutes. Save or forward it in Telegram if needed.

## Optional swipe view

Chat mode works without a tunnel. The Mini App listens on the bot machine at http://127.0.0.1:8791. Keep it bound to loopback. A trusted HTTPS endpoint is required for Telegram to open the swipe interface.

For a temporary preview install cloudflared from https://pkg.cloudflare.com/ on Oracle, then run in the bot directory as the service user

```sh
cd /home/ubuntu/telegram_bot
.venv/bin/python explore_preview.py
```

Leave the terminal open and send /explore again. Tap **Open swipe feed**. Stop with Ctrl+C. A preview URL changes between runs. Do not use an old preview button. After an abrupt stop, check for a stale .env.explore file before restarting.

For permanent use configure a named Cloudflare Tunnel with a private dedicated hostname you control, HTTPS at the edge, and service http://127.0.0.1:8791. Disable caching and URL logging for this hostname. Write only that HTTPS origin to .env.explore in the bot directory, or set EXPLORE_URL in the bot service environment and restart it. Never use an arbitrary third-party origin. The existing TeraBox Worker URL serves a different application.

The Mini App validates Telegram launch signatures, owner ID and timestamp. Reopen the app after an hour. The player uses short-lived video URLs good for five minutes, so refresh if later seeking fails. Treat these URLs as secrets. TeraBox and NASA previews stream through the server without writing video files. Native Telegram posts open through Send to Telegram. Streaming requires a compatible codec and network, and may use substantial bandwidth.

## Verify after deployment

Check a small authorized MP4 from a connected channel and a public TeraBox share. Confirm no other user can open the catalogue. Check Sources for failed lookups. A passing offline test or a healthy Worker alone does not verify live delivery. To undo the code update use git revert on the TeraCheck commit. Existing metadata is left in SQLite.

## Compatibility

Normal commands keep their existing download queue. Channel posts go to the existing jobs and video handlers first. An occupied web port leaves Explore in chat mode. To turn Explore off, set FINDBUDDY_EXPLORE=0 in the service environment and restart the bot. Remove that setting and restart to re-enable. This switch leaves metadata intact. Service restarts can interrupt active transfers, so deploy while the download queue is empty.
