"""Exercise private access, owner isolation and direct MP4 delivery without real accounts."""
from pathlib import Path
import unittest
import unittest.mock
import unittest
from unittest.mock import patch
import json

import chat_safety
import download as dl
import ig_public
import test_command_menu as menus
import test_disk_import as disk
import test_freelink as free
import test_bot as f

IG = "https://www.instagram.com/reel/ExampleClip/"
YT = "https://youtu.be/abcdefghijk"
FB = "https://www.facebook.com/reel/123456/"


class PublicDownloads(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = menus.Menus.asyncTearDown
    dispatch = menus.Menus.dispatch
    tap = menus.Menus.tap
    keys = menus.Menus.keys
    request = free.FreeLink.request

    @classmethod
    def setUpClass(cls):
        free.FreeLink.setUpClass.__func__(cls)

    async def asyncSetUp(self):
        await menus.Menus.asyncSetUp(self)
        self.check = self.enterContext(patch.object(dl, "public", return_value=True))
        async def extracted(url, folder, owner, note):
            self.assertFalse(owner)
            out = Path(folder)/"clip.mp4"
            out.write_bytes(self.clip)
            return out
        self.media.side_effect = extracted

    async def paste(self, link, uid):
        """A public paste shows the menu. Tap Video and return the last call."""
        _, args = await self.dispatch(link, uid=uid)
        self.assertEqual(args.get("text"), "Is link ka kya karein?")
        data = args["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        return (await self.tap(data, uid=uid))[-1]

    async def test_three_social_sites_auto_and_manual(self):
        for i, link in enumerate([IG+"?igsh=abc", YT, FB, "/dl "+IG, "/dl "+YT, "/dl "+FB]):
            uid = 30 + i
            before = len(self.net.calls)
            send = self.dispatch if link.startswith("/") else self.paste
            name, args = await send(link, uid=uid)
            self.assertEqual((name, args.get("chat_id")), ("sendVideo", uid))
            self.assertEqual(args["width"], 160)
            self.assertNotIn("caption", args)
            self.assertEqual([n for n,p in self.net.calls[before:] if n.startswith("send")
                              and p.get("chat_id")==uid],
                             ["sendVideo"] if link.startswith("/") else ["sendMessage", "sendVideo"])
        self.assertEqual(self.media.await_count, 6)
        self.assertEqual(self.media.await_args_list[0].args[0], IG)
        self.direct.assert_not_awaited()

    async def test_home_and_menu_switch(self):
        _, home = await self.dispatch("/start", uid=16)
        self.assertIn("hub:more", self.keys(home))
        _, more = (await self.tap("hub:more", uid=16))[-1]
        self.assertNotIn("pick:go:dl", self.keys(more))
        _, menu = (await self.tap("pick:go:dl", uid=16))[-1]
        self.assertIn("pick:pubauto:off", self.keys(menu))
        self.assertNotIn("disk", str(menu).lower())
        _, menu = (await self.tap("pick:pubauto:off", uid=16))[-1]
        self.assertIn("pick:pubauto:on", self.keys(menu))
        self.assertFalse(dl.public_auto(self.db,16))
        self.assertTrue(dl.public_auto(self.db,17))
        await self.dispatch(IG,uid=16)
        self.media.assert_not_awaited()
        await self.tap("pick:pubauto:on",uid=16)
        self.assertEqual((await self.paste(IG,16))[0],"sendVideo")

    async def test_explicit_request_when_off(self):
        await self.dispatch("/dl off",uid=16)
        await self.dispatch(IG,uid=16)
        self.check.assert_not_awaited()
        self.assertEqual((await self.dispatch("/dl "+YT,uid=16))[0],"sendVideo")
        self.assertFalse(dl.public_auto(self.db,16))
        await self.dispatch("/dl on",uid=16)
        self.assertTrue(dl.public_auto(self.db,16))
        self.assertIn("10 min",(await self.paste(IG,16))[1]["text"])
        self.media.assert_awaited_once()

    async def test_disk_and_untrusted_links(self):
        for text in (disk.URL, "/disk "+disk.URL, "/dl "+disk.URL,
                     "/dl "+IG+" "+disk.URL, "/dl https://www.diskwala.com/file.mp4",
                     "/dl https://www.instagram.com.evil.example/reel/abc/",
                     "/dl https://www.youtube.com/redirect?q="+disk.URL,
                     "/dl https://www.facebook.com/l.php?u=bad",
                     "/dl https://:password@www.instagram.com/reel/abc/"):
            await self.dispatch(text,uid=16)
        await self.tap("pick:go:disk",uid=16)
        self.check.assert_not_awaited()
        self.media.assert_not_awaited()
        self.direct.assert_not_awaited()

    async def test_no_public_group_download(self):
        for text in (IG,"/dl "+IG,"/disk "+disk.URL):
            await self.dispatch(text,topic=7,uid=16)
        await self.tap("pick:pubauto:off",topic=7,uid=16)
        self.check.assert_not_awaited()
        self.media.assert_not_awaited()
        self.direct.assert_not_awaited()
        self.assertTrue(dl.public_auto(self.db,16))

    async def test_conversations_and_safety(self):
        chat_safety.record(self.db,16,15)
        await self.dispatch(IG,uid=16)
        await self.dispatch("/dl "+YT,uid=16)
        await self.dispatch("/support",uid=17)
        await self.dispatch(IG,uid=17)
        await self.dispatch("/chat",uid=18)
        await self.dispatch(IG,uid=18)
        await self.dispatch("/dl "+IG,uid=18)
        await self.dispatch(IG,uid=19,via_bot=f.SELF)
        await self.dispatch(IG,uid=20,has_protected_content=True)
        await self.dispatch("About "+IG,uid=21)
        self.check.assert_not_awaited()
        self.media.assert_not_awaited()

    async def test_share_redirect_rejected(self):
        from types import SimpleNamespace
        page = free.Page(b"",code=302,target=disk.URL)
        with self.assertRaises(dl.Failed):
            await dl.resolve(SimpleNamespace(get=lambda *a,**k:page),"https://fb.watch/abc/")

    def test_public_identity(self):
        args = dl.command(IG,"d",False,"owner.txt")
        self.assertNotIn("--cookies",args)
        self.assertIn("default,-generic",args)
        for link in (IG, YT, FB, "https://www.instagram.com/creator/reels/abc/",
                     "https://www.instagram.com/p/abc/", "https://www.youtube.com/shorts/abc",
                     "https://www.youtube.com/watch?v=abc","https://m.facebook.com/watch/?v=123",
                     "https://www.facebook.com/share/v/XyZ/"):
            self.assertTrue(dl.allowed_site(link),link)

    async def test_published_mp4_private_delivery(self):
        body = b'<script type="application/ld+json">{"@type":"VideoObject","isAccessibleForFree":true,"contentUrl":"/public/clip.mp4"}</script>'
        seen, calls = await self.request(body, {"/public/clip.mp4":free.Page(self.clip,"video/mp4")})
        self.assertEqual(seen,[disk.URL,free.HOST+"/public/clip.mp4"])
        self.assertEqual([n for n,_ in calls],["sendVideo"])
        self.assertNotIn("caption",calls[0][1])

    async def test_unavailable_share_page(self):
        _, calls = await self.request(b"<title>DiskWala</title><button>Open in app</button>",{})
        self.assertIn("DW-NOFILE",calls[-1][1]["text"])
        self.assertIn("DW-PAGE",calls[-1][1]["text"])
        self.assertNotIn("t.me",str(calls))

    def test_reject_unsuitable_metadata(self):
        base = {"@type":"VideoObject", "contentUrl":"/visible.mp4"}
        for obj in (dict(base,isAccessibleForFree=False), dict(base,requiresSubscription=True),
                    dict(base,contentUrl="https://example.org/file.mp4"),
                    [base,dict(base,contentUrl="/other.mp4")], dict(base,contentUrl="/bad.apk")):
            html = '<script type="application/ld+json">'+json.dumps(obj)+'</script>'
            hint = {}
            dl.embedded_url(disk.URL,html,False,hint)
            self.assertIsNone(hint["download"])

    def test_instagram_public_metadata_requires_correct_reel(self):
        target = "https://static.cdninstagram.com/clip.mp4"
        obj = {"@type":"VideoObject","contentUrl":target,"url":IG}
        def check(**changes):
            html = ('<link rel="canonical" href="'+IG+'"><script type="application/ld+json">'
                    + json.dumps(dict(obj, **changes)) + '</script>')
            return ig_public.preview(html,IG)
        self.assertEqual(check(),target)
        self.assertIsNone(check(url=IG.replace("Clip","Different")))
        self.assertIsNone(check(contentUrl=disk.URL))
        self.assertIsNone(check(isAccessibleForFree=False))


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
