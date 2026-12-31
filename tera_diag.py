"""Live TeraBox check through your Worker. Run on the bot server.

Prints status codes and error codes only: never the API key, cookie,
share link or download link. Nothing is saved.
"""
import asyncio
import getpass

import aiohttp

import terabox


async def diagnose(link, origin, key, session):
    async with session.get(origin + "/health", allow_redirects=False) as r:
        health = await terabox.payload(r)
        print("health:", r.status, "worker version", str(health.get("version"))[:12])

    auth = {"Authorization": "Bearer " + key, "Accept-Encoding": "identity"}
    async with session.post(origin + "/api/resolve", json={"link": link},
                            headers=auth, allow_redirects=False) as r:
        data = await terabox.payload(r)
    if r.status != 200:
        print("list: FAILED", r.status, terabox.code(data)[:40] + terabox.errno_note(data))
        return False

    files = [f for f in data.get("files", []) if isinstance(f, dict)]
    videos = [f for f in files if str(f.get("file_name", "")).lower().endswith(".mp4")]
    share = data.get("share") if isinstance(data.get("share"), dict) else {}
    print(f"list: OK files={len(files)} mp4={len(videos)} "
          f"strategy={str(share.get('strategy'))[:12]} truncated={bool(share.get('truncated'))}")
    if not videos:
        print("stream: skipped, no MP4")
        return False

    params = {"link": link, "fs_id": str(videos[0].get("fs_id", "")), "download": "1"}
    async with session.get(origin + "/stream", params=params,
                           headers={**auth, "Range": "bytes=0-31"}, allow_redirects=False) as r:
        if r.status not in (200, 206):
            body = await terabox.payload(r) if r.content_type == "application/json" else {}
            print("stream: FAILED", r.status, terabox.code(body)[:40])
            return False
        head = bytearray()
        async for chunk in r.content.iter_chunked(32):
            head.extend(chunk[:32 - len(head)])
            if len(head) >= 12:
                break
    ok = head[4:8] == b"ftyp"
    print("stream:", r.status, "MP4 header OK" if ok else "NOT an MP4")
    return ok


async def main(link):
    origin, key = terabox.credentials()
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(),
                                     timeout=aiohttp.ClientTimeout(total=90)) as session:
        return await diagnose(link, origin, key, session)


if __name__ == "__main__":
    try:
        ok = asyncio.run(main(terabox.clean(getpass.getpass("Share link (hidden): ").strip())))
    except terabox.Error as exc:
        raise SystemExit(str(exc)) from None
    except (aiohttp.ClientError, TimeoutError, OSError, EOFError):
        raise SystemExit("Could not reach the Worker.") from None
    raise SystemExit(0 if ok else 1)
