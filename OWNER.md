# FindBuddy owner groups

Upload FindBuddy-Owner.zip to the root of your Codespaces checkout on main. Leave it compressed. Supported inputs are the FreeLink or Screenshots release. No Telegram login or new environment variables are required. The existing numeric SUPPORT_USER_ID remains authoritative.

    python3 FindBuddy-Owner.zip --push

For an isolated preview use --test. This installer checks its base and tracked edits, runs the test suite in a temporary copy, fast-forwards main only and verifies the remote commit. It does not start or change an Oracle service. After your updater runs, compare the revision from /health with the push result. If /screen is missing, verify deployment before repeating any steps.

## Personal chat

Send /screen to check the running build, Telegram's chat-level protection and protection on the fresh test reply. It reports forwarding flags. It cannot read or modify the device's screenshot settings. Move old protected messages out of view and try a fresh reply. Existing messages stay unchanged. Your group shortcut is a members-only link. Keep it private. Random chat messages, invoices, ticket content and visitor notifications retain their protections.

## Groups

Add FindBuddy yourself using the configured owner account to a private group you created. Send commands as yourself, with anonymous admin mode off. No binding is required for extra groups. Never run /bindsupport in a new group unless you intend to replace the complaint inbox. The existing support inbox requires exactly you and the bot, including when replying to tickets. Never share a private link in a group with other people.

- /start and /commands open menus. In private groups containing only you and the bot, tools such as /dashboard, /screen, /health, /errors, /sources, /disk, /dl, /audio, /reels and /quality work in General and separate topics. Use a separate topic for automatic downloads. If commands are ambiguous, append @FindBuddyOm_bot to the command name.
- Personal workflows such as jobs, profiles, history, random chat, backups, moderation and broadcast previews open in your direct bot chat. Existing independent admin permissions still apply. Keep using Telegram Reply in the support group to answer tickets.
- In your other private groups with more members, only you can operate commands. Basic public navigation and video searches can appear there. Owner diagnostics, download commands and personal workflows route to your direct chat. Your own typed group messages remain visible to all group members.
- Other people's group invitations trigger an automatic leave attempt when Telegram delivers a membership update. Unverified users and groups cannot use bot commands. The bot cannot veto the Telegram add dialog. In BotFather use /setjoingroups and Disable after adding your groups to prevent new additions by anyone. Enable temporarily to add more groups yourself.
- Ordinary users can still use the public bot features in personal chat. Channels used as sources are unchanged.

## DiskWala

In your owner DM send /disk followed by an authorized share URL. DW-NOFILE means no single supported video was available. Follow the second code or /errors. DW-PAGE indicates no supported direct video on the returned page. DW-LOGIN means a sign-in form. DW-REDIRECT indicates a different site. DW-PLAYER or DW-RESPONSE indicates an unsupported player or file response. No link or cookie is required for diagnosis. For app-only files, if the creator allows saving and sharing, use the app to save and reply to the prompt with your permitted copy within one hour. The existing seven-day saved-file feature works only in the same chat and topic. No paid API or protection bypass is included.
