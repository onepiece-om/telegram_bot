# FindBuddy request status

Use the repository root on main with the Public release (0a3034a8520f). Put the installer ZIP there and run `python3 FindBuddy-Status.zip --push`. Use `--test` for a dry run. The installer checks an isolated copy and pushes only the listed changes. Verify the new commit in /health after your server restarts.

- After admission, a command or menu button without a visible reply for 0.65 seconds gets a quiet temporary message. Fast menus and existing search acknowledgements stay as they are.
- Video requests show queue, download and send stages. /progress on adds stream details in the owner DM when available. /progress off keeps the basic notice.
- Audio, lyrics, summaries and server backups carry the same status through background work. Updates use one message per request and refresh at most every three seconds, with no URL, filename or user text in the status.
- /music opens an owner menu. Choose Audio, Download or Lyrics and follow the prompt. A link typed alongside /music is not stored or automatically reused.
- Delivery, failure and cancellation trigger status removal. Telegram outages, missing permissions or a hard restart may leave a notice behind. If delivery of the status fails the task can still finish.
- Existing group checks, roles, cooldowns, media expiry and provider rules are unchanged. Use /disk for owner diagnostics. This update adds no external download provider.

## Check after deployment

1. In a private chat try /start and /music. They should open their menus.
2. Try /audio with a permitted video link. Check that slow processing shows a status and the resulting file stays when the status disappears.
3. Try /progress on then /dl with a permitted video. Check that only one progress message appears. Test /progress off as well.
4. Check a slow job search and a button in your private owner topic. The bot should acknowledge each in the correct chat, with no duplicate waiting message.
