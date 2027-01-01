"""Exercise the dispatcher, real video probe, and Worker contract offline."""
import unittest
import unittest.mock
import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import unittest
import download as dl
import test_disk_import as fixture
from test_freelink import Page
import test_freelink
import terabox as tb

ORIGIN = "https://example.account.workers.dev"
LINK = "https://www.1024terabox.com/s/1TestLink"
SECRET = "unit-test-key"


def obj(value, status=200):
    return Page(json.dumps(value).encode(), "application/json", status)


def failure(code, status):
    return obj({"error":{"code":code,"message":"secret-message"}}, status)


def resolution(size):
    return obj({"status":"success", "files":[{"fs_id":"987", "file_name":"sample.mp4",
                "size_bytes":size, "stream_url":"https://other.invalid/file"}]})


class Integration(unittest.IsolatedAsyncioTestCase):
    dispatch = fixture.DiskTest.dispatch
    asyncTearDown = fixture.DiskTest.asyncTearDown

    @classmethod
    def setUpClass(cls):
        test_freelink.FreeLink.setUpClass.__func__(cls)

    async def asyncSetUp(self):
        await fixture.DiskTest.asyncSetUp(self)
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(dl, "FOLDER", self.tmp))
        self.enterContext(patch.object(tb, "CONFIG", Path(self.tmp)/".env.terabox"))
        self.enterContext(patch.object(tb, "credentials", return_value=(ORIGIN, SECRET)))
        self.session = MagicMock()
        self.enterContext(patch.object(tb.aiohttp,"ClientSession")).return_value.__aenter__.return_value = self.session
        self.session.post.return_value = resolution(len(self.clip))
        self.session.get.return_value = Page(self.clip,"video/mp4")

    async def test_owner_and_topic(self):
        for topic in (None, 7):
            name, p = await self.dispatch("/dl "+LINK+"?utm_source=ignored", topic=topic)
            self.assertEqual(name,"sendVideo",p)
            self.assertEqual(p.get("message_thread_id"),topic)
            self.assertNotIn("caption",p)
            self.assertEqual(p["width"],160)
            self.assertEqual(list(Path(self.tmp).iterdir()), [])
        self.assertEqual(self.session.post.call_args.kwargs["json"],{"link":LINK})
        self.assertEqual(self.session.get.call_args.kwargs["params"],{"link":LINK,"fs_id":"987","download":"1"})
        for call, path in [(self.session.post,"/api/resolve"),(self.session.get,"/stream")]:
            self.assertEqual(call.call_args.args,(ORIGIN+path,))
            self.assertFalse(call.call_args.kwargs["allow_redirects"])
            self.assertEqual(call.call_args.kwargs["headers"]["Authorization"],"Bearer "+SECRET)
        self.assertNotIn("1TestLink","".join(self.db.iterdump()))
        self.direct.assert_not_called()
        self.media.assert_not_called()

    async def test_auto(self):
        await self.dispatch("/dl on")
        self.assertEqual((await self.dispatch(LINK))[0],"sendVideo")

    async def test_public_block(self):
        for t in (LINK, "/dl "+LINK):
            await self.dispatch(t,uid=16)
            await self.dispatch(t,topic=7,uid=16)
        self.session.post.assert_not_called()
        self.direct.assert_not_called()
        self.media.assert_not_called()

    async def test_changed_membership(self):
        with patch.object(dl.disk_import,"safe",new=AsyncMock(side_effect=[True,False])):
            await self.dispatch("/dl "+LINK,topic=7)
        self.assertFalse(any(n=="sendVideo" for n,p in self.net.calls))

    async def test_unsafe_and_invalid(self):
        for link in ("https://terabox.com.example.org/s/a","https://terabox.com@evil.org/s/1",
                     LINK+"?pwd=abc",LINK+"/../", "http://terabox.com/s/1", "https://user@terabox.com/s/1"):
            with self.assertRaises(tb.Error):
                tb.clean(link)
        self.assertEqual(tb.clean("https://terabox.com/sharing/link?surl=Ab_1&track=A"),
                         "https://terabox.com/sharing/link?surl=Ab_1")
        for origin in (ORIGIN+"@example.com",ORIGIN+"/x",ORIGIN+".example", "http://localhost"):
            with self.assertRaises(tb.Error):
                tb.validate(origin,SECRET)

    async def test_error_redaction(self):
        for tag, status in [("unauthorized",401),("cookie_invalid",502),("rate_limited",429),
                            ("verification_required",503),("password_required",401),("internal",500)]:
            self.session.post.return_value = failure(tag,status)
            _, data = await self.dispatch("/dl "+LINK)
            self.assertIn("TeraBox",data["text"])
            for item in (SECRET,LINK,"secret-message"):
                self.assertNotIn(item,str(data))
        self.session.get.assert_not_called()
        self.media.assert_not_called()

    async def test_bad_stream(self):
        for page in (Page(self.clip,"video/mp4",302),Page(self.clip,"text/html"),
                     Page(b"invalid","video/mp4"),Page(self.clip[:-1],"video/mp4")):
            self.session.get.return_value=page
            self.assertEqual((await self.dispatch("/dl "+LINK))[0],"sendMessage")
            self.assertFalse(list(Path(self.tmp).iterdir()))
        self.direct.assert_not_called()
        self.media.assert_not_called()

    async def test_limits(self):
        self.session.post.return_value=resolution(dl.LIMIT+1)
        self.assertIn("limit",(await self.dispatch("/dl "+LINK))[1]["text"])
        self.session.get.assert_not_called()
        self.session.post.return_value = resolution(0)
        page = Page(self.clip,"video/mp4")
        page.content_length = None
        self.session.get.return_value = page
        with patch.object(dl,"LIMIT",32):
            self.assertIn("limit",(await self.dispatch("/dl "+LINK))[1]["text"])
        self.assertFalse(list(Path(self.tmp).iterdir()))

    async def test_ambiguous(self):
        for files in ([],[{"category":"video","fs_id":123}]*2):
            self.session.post.return_value=obj({"status":"success","files":files})
            self.assertEqual((await self.dispatch("/dl "+LINK))[0],"sendMessage")
        self.session.get.assert_not_called()

    async def test_setup(self):
        self.session.get.return_value=obj({"status":"ok","config":{"cookies_configured":1,"auth_required":True}})
        self.session.post.side_effect=[failure("unauthorized",401),failure("missing_parameter",400)]
        await tb.setup(ORIGIN,SECRET)
        self.assertEqual(tb.CONFIG.stat().st_mode & 0o777,0o600)
        self.assertEqual(json.loads(tb.CONFIG.read_text())["key"],SECRET)
        self.session.post.side_effect=[failure("unauthorized",401),failure("unauthorized",401)]
        with self.assertRaises(tb.Error):
            await tb.setup(ORIGIN,"bad")
        self.assertEqual(json.loads(tb.CONFIG.read_text())["key"],SECRET)

    async def test_setup_unprotected(self):
        self.session.get.return_value=obj({"status":"ok","config":{"cookies_configured":1,"auth_required":False}})
        with self.assertRaises(tb.Error):
            await tb.setup(ORIGIN,SECRET)
        self.session.post.assert_not_called()
        self.assertFalse(tb.CONFIG.exists())


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
