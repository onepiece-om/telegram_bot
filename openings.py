"""Check vacancy windows before ranking, counting, paging or sending alerts."""

import asyncio
import re
import time
from dataclasses import replace
from datetime import datetime

import sarkari as sr
import vacancies as v

NON_VACANCY = re.compile(
    r"\b(?:option[ -]+(?:cum[ -]+)?preference|preference form|sample (?:option|form)"
    r"|correction (?:window|form)|exam (?:city|date)|shortlist|call letter"
    r"|important notice regarding|final selection|applications? (?:suspended|on hold)"
    r"|upcoming|coming soon|available soon|apply soon|talent (?:pool|network|community)"
    r"|future opportunities|expression of interest)\b",
    re.I,
)


def candidate(j):
    day = v.today()
    return not (
        j.kind != "job"
        or j.cached
        or j.reference_date
        or j.upcoming
        or (j.start and j.start > day)
        or (j.end and j.end < day)
        or (j.posted and j.posted > day)
        or (j.closes_at and datetime.now(v.IST) >= j.closes_at)
        or v.CLOSED.search(j.title)
        or NON_VACANCY.search(j.title)
        or (j.govt and sr.EXCLUDE.search(j.title))
    )


def active(j):
    if not candidate(j):
        return False
    if j.detail_url:
        # A secondary index often lists a deadline before applications begin.
        return bool(j.start and j.end and sr.ARTICLE.fullmatch(j.detail_url))
    # Direct boards supply a registration link. Government rows also need
    # a deadline. Employer feeds routinely publish rolling vacancies.
    return bool(j.can_apply() and v.safe_url(j.apply, j.govt))


def key(j):
    return (j.detail_url.rstrip("/"), j.title, j.end, j.start, j.apply)


def cached_window(cache, j):
    entry = cache.get("opening_checks", {}).get(key(j))
    return entry[1] if entry and entry[0] > time.monotonic() else None


async def current(session, cache, hits, *, background=False, refresh=False):
    """Resolve missing dates in small batches. Never mutate shared feed rows."""
    checks = cache.setdefault("opening_checks", {})
    for k, (until, _) in list(checks.items()):
        if until <= time.monotonic():
            del checks[k]
    limit = cache.setdefault("opening_limit", asyncio.Semaphore(3))
    jobs = [j for j in hits if candidate(j)]
    pending = {}
    for j in jobs:
        if j.detail_url and sr.ARTICLE.fullmatch(j.detail_url) and not j.sections:
            if not (j.start and j.end):
                pending[key(j)] = j
        elif (
            j.employer == "IBPS"
            and j.apply
            and not j.registration_checked
            and v.urlsplit(j.apply).hostname == "ibpsreg.ibps.in"
        ):
            pending[key(j)] = j

    if refresh:
        # Respect a short cooldown and only expire the current search.
        for k in pending:
            if k in checks:
                until, row = checks[k]
                if time.monotonic() >= until - (60 if row.cached else 900) + 30:
                    checks.pop(k)

    async def check(j):
        async with limit:
            if cached_window(cache, j) is not None:
                return
            row = replace(j, fields=j.fields.copy())
            if j.detail_url:
                # Require both dates from the article itself, not a date
                # next to a headline which could refer to an exam or fee.
                row.start = row.end = None
                ok = await sr.expand(session, row) and bool(row.start and row.end)
            else:
                await v.registration_dates(session, row)
                ok = row.registration_checked and bool(row.end)
            if not ok:
                row = replace(j, cached=True, apply="")
            if len(checks) >= 800:
                checks.pop(next(iter(checks)))
            checks[key(j)] = (time.monotonic() + (900 if ok else 60), row)

    work = [j for j in pending.values() if cached_window(cache, j) is None]
    try:
        async with asyncio.timeout(150 if background else 5):
            for i in range(0, len(work) if background else min(len(work), 12), 3):
                await asyncio.gather(*(check(j) for j in work[i : i + 3]))
                if background and i + 3 < len(work):
                    await asyncio.sleep(1)
    except TimeoutError:
        pass
    result = []
    incomplete = False
    for j in jobs:
        if key(j) in pending:
            checked = cached_window(cache, j)
            if checked is None or checked.cached:
                incomplete = True
                continue
            j = replace(
                checked, employer=j.employer, fields={**j.fields, **checked.fields}
            )
        if active(j):
            result.append(j)
    return result, incomplete
