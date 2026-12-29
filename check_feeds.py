"""Manual public-feed diagnostics. No credentials, Telegram calls or database."""

import asyncio
import aiohttp
import resources
import vacancies as v
import sarkari
import sources
import openings


async def main():
    cache = {}
    sem = asyncio.Semaphore(4)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=9)) as session:

        async def check(key):
            async with sem:
                try:
                    async with asyncio.timeout(12):
                        if key == "DiskWala home":
                            async with session.get(
                                "https://www.diskwala.com/", allow_redirects=False
                            ) as r:
                                result = f"HTTP {r.status} {r.content_type} (homepage only)"
                        elif key == "Archive query":
                            res = await sources.fetch(
                                session,
                                sources.ARCHIVE_SEARCH,
                                q="mediatype:movies AND title:astronomy",
                                rows=1,
                                output="json",
                            )
                            result = f"{res['response']['numFound']} index hits"
                        else:
                            rows = await v.feed(session, cache, key, resources.request)
                            n = sum(bool(openings.active(j)) for j in rows)
                            result = f"{len(rows)} rows · {n} open before detail checks"
                except Exception as exc:
                    result = type(exc).__name__
                    if isinstance(exc, aiohttp.ClientResponseError):
                        result += f" HTTP {exc.status}"
                print(f"{key:<34} {result}", flush=True)

        await asyncio.gather(
            *(
                check(k)
                for k in [
                    "DiskWala home",
                    "Archive query",
                    sarkari.NAME,
                    *v.GOV,
                    *v.BOARDS,
                    *v.LEVER,
                ]
            )
        )
    print("Index checks only. Detail pages may confirm more openings. No private URL was tested.")


if __name__ == "__main__":
    asyncio.run(main())
