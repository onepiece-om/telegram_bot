"""No external traffic. Test the download flow with a real generated silent MP4."""
import unittest
import unittest.mock
import asyncio
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import imageio_ffmpeg
import test_disk_import as fixture
import download as dl

DIRECT = dl.direct
HOST = "https://www.diskwala.com"

class Page:
    def __init__(self, body, mime="text/html", code=200, filename=None, target=None):
        self.body = body
        self.content = self
        self.content_disposition = NS(filename=filename) if filename else None
        self.status = code
        self.headers = {"Location":target} if target else {}
        self.content_type = mime
        self.content_length = len(body)

    async def __aenter__(self):
        return self

    async def __aexit__(self,*args):
        pass

    async def iter_chunked(self,n):
        yield self.body

class FreeLink(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=fixture.DiskTest.asyncSetUp
    asyncTearDown=fixture.DiskTest.asyncTearDown
    dispatch=fixture.DiskTest.dispatch

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as root:
            clip = Path(root)/"clip.mp4"
            tool = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
            subprocess.run([tool,"-v","error","-f","lavfi","-i","color=black:size=160x120:d=1",
                            "-threads","1","-c:v","mpeg4",str(clip)], check=True)
            cls.clip=clip.read_bytes()

    async def request(self, html, pages, command="/disk"):
        self.direct.side_effect=DIRECT
        routes={fixture.URL:Page(html),**{HOST+k:v for k,v in pages.items()}}
        seen=[]
        def get(url,**kw):
            seen.append(url)
            return routes[url]
        with patch.dict(self.app.bot_data,session=NS(get=get)),patch.object(dl,"public",return_value=True):
            offset=len(self.net.calls)
            await self.dispatch(command+" "+fixture.URL)
            self.media.assert_not_called()
            return seen,[(n,p) for n,p in self.net.calls[offset:] if n.startswith("send")]

    async def test_action_and_redirect(self):
        _,calls=await self.request(b'<a href="/get">Download video</a>',{
            "/get":Page(b"",code=302,target="/file"),
            "/file":Page(self.clip,"video/mp4")})
        self.assertEqual([n for n,p in calls],["sendVideo"])
        self.assertNotIn("caption",calls[0][1])
        self.assertEqual(calls[0][1]["width"],160)

    async def test_typed_source_without_extension(self):
        _,calls=await self.request(b'<video><source type="video/mp4" src="/open/file"></video>',
                                   {"/open/file":Page(self.clip,"video/mp4")},"/dl")
        self.assertEqual([n for n,p in calls],["sendVideo"])

    async def test_attachment_name(self):
        _,calls=await self.request(b'<a download href="/file">Download</a>',
                              {"/file":Page(self.clip,"application/octet-stream",filename="public.mp4")})
        self.assertEqual([n for n,p in calls],["sendVideo"])

    async def test_reject_nonvideo(self):
        _,calls=await self.request(b'<a href="/file">Download MP4</a>',
                             {"/file":Page(b"not video","application/octet-stream",filename="app.apk")})
        self.assertIn("DW-NOFILE",calls[-1][1]["text"])

    async def test_no_other_destinations(self):
        for html in (b'<a href="https://outside.example/get">Download video</a>',
                     b'<div hidden><a href="/get">Download video</a></div>',
                     b'<input type="password"><a href="/get">Download video</a>',
                     b'<a href="/get">Download video</a><a href="/other">Download MP4</a>',
                     b'<button>Open app</button>'):
            seen,calls=await self.request(html,{},"/dl")
            self.assertEqual(seen,[fixture.URL])
            self.assertFalse(calls)

    async def test_no_cross_site_redirect(self):
        seen,calls=await self.request(b'<a href="/get">Download video</a>',
                {"/get":Page(b"",code=302,target="https://outside.example/v.mp4")})
        self.assertEqual(seen,[fixture.URL,HOST+"/get"])
        self.assertIn("DW-NOFILE",calls[-1][1]["text"])

    async def test_dns_retry(self):
        self.direct.side_effect=DIRECT
        with patch.object(asyncio.get_running_loop(),"getaddrinfo",side_effect=socket.gaierror) as lookup:
            _,reply=await self.dispatch("/disk "+fixture.URL)
            self.assertEqual(lookup.await_count,2)
            self.assertIn("DW-DNS",reply["text"])
            self.assertNotIn(fixture.URL,reply["text"])

    async def test_player_mp4_source_without_suffix(self):
        _, calls = await self.request(b'<iframe src="/player" allowfullscreen></iframe>', {
            "/player": Page(b'<video><source src="/get/clip" type="video/mp4"></video>'),
            "/get/clip": Page(self.clip, "video/mp4")})
        self.assertEqual([n for n,p in calls],["sendVideo"])
        self.assertNotIn("caption",calls[0][1])

    async def test_hidden_player_and_unrelated_download(self):
        for body in [b'<video hidden><source src="/get" type="video/mp4"></video>',
                     b'<video></video><a href="/other.mp4">Download</a>',
                     b'<video src="/a.mp4"><source src="/b.mp4"></video>']:
            seen,calls = await self.request(b'<iframe src="/player" allowfullscreen></iframe>',{
                "/player":Page(body)})
            self.assertEqual(seen,[fixture.URL, HOST+"/player"])
            self.assertIn("DW-NOFILE",calls[-1][1]["text"])

    async def test_same_site_native_source(self):
        for html in (b'<video src="/file/abc"></video>',b'<video><source src="/file/abc"></video>'):
            seen,calls=await self.request(html,{"/file/abc":Page(self.clip,"video/mp4")})
            self.assertEqual([n for n,p in calls],["sendVideo"])
            self.assertNotIn("caption",calls[0][1])

    async def test_no_file_reasons(self):
        for markup,expected in ((b'<button>Launch App</button>',"DW-PAGE"),
                                (b'<input type="password">',"DW-LOGIN"),
                                (b'<video src="https://other.example/clip"></video>',"DW-PLAYER")):
            seen,calls=await self.request(markup,{})
            self.assertEqual(seen,[fixture.URL])
            self.assertIn(expected,calls[-1][1]["text"])
            _,p=await self.dispatch("/errors")
            self.assertIn(expected,p["text"].splitlines()[1])
            self.assertNotIn(fixture.URL,p["text"])


def setUpModule():
    # These tests check file delivery; the completion notice has its own test.
    quiet = unittest.mock.patch("download.done_notice", new=unittest.mock.AsyncMock())
    quiet.start()
    unittest.addModuleCleanup(quiet.stop)
