"""Compact labels and expandable result folders. Underlying files are kept intact."""

import re

import sources as src


def tidy(title):
    text = re.sub(
        r"\.(?:mp4|mkv|avi|webm|mov|m4v|mpeg|3gp|wmv)$", "", title, flags=re.IGNORECASE
    )
    text = re.sub(
        r"(?i)(?<!\w)(?:https?://\S+|@\w+|#(?:" + "|".join(src.TYPES) + r")\b)",
        " ",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:web[ .-]?dl|webrip|bluray|[xh]26[45]|hevc|aac|dvdrip|hdrip)\b",
        " ",
        text.replace("_", " "),
    )
    text = (
        re.sub(r"(?<!\d)\.(?!\s)|(?<=\d)\.(?=[a-zA-Z])", " ", text)
        if title.lower().endswith((".mp4", ".mkv", ".webm", ".avi"))
        else text
    )
    text = re.sub(r"\[\s*\]|\(\s*\)", "", text)
    return " ".join(text.split()).strip(" -·|:") or "Video"


def compact(d, term=""):
    if d.get("short"):
        return d["short"]
    text = tidy(d["title"])
    if (
        term
        and src.normalize(term) == src.normalize(text)
        and d.get("kind") == "Series"
    ):
        text = "Series guide"
    elif term and text.casefold().startswith(term.casefold() + " "):
        text = text[len(term) :].strip(" -·|:") or text
    if d.get("year") and str(d["year"]) not in text:
        text += " · " + str(d["year"])
    if d.get("source") == "Season":
        text += " · " + d["kind"]
    elif d["source"] == "YouTube":
        text += " · YouTube"
    elif d["source"] == "Archive":
        text += " · Archive"
    elif (
        d["source"] == "TMDB" and d.get("kind") and not text.startswith("Series guide")
    ):
        text += " · " + d["kind"]
    return text


def grouped(items, term, scope):
    groups = {}
    for idx, d in enumerate(items):
        if scope != "both" and (d["source"] == "Channel") != (scope == "channel"):
            continue
        text = tidy(d["title"])
        match = src.EP.search(text)
        if match and d["source"] == "Channel" and not src.EP.search(term):
            name = text[: match.start()].strip(" -·|:")
            if name:
                key = ("season", src.normalize(name), int(match[1]))
                groups.setdefault(key, []).append((idx, d, match, name))
                continue
        key = ("title", src.normalize(text), d.get("year") or "", d.get("kind") or "")
        groups.setdefault(key, []).append((idx, d, None, ""))
    rows = []
    for key, entries in groups.items():
        idx, d, match, name = entries[0]
        if match and len(entries) > 1:
            entries.sort(key=lambda x: int(x[2][2]))
            n = len({int(e[2][2]) for e in entries})
            season = f"Season {int(match[1])}"
            short = (
                season
                if src.normalize(name) == src.normalize(term)
                else f"{name} · {season}"
            )
            short += f" · {n} episode" + ("s" if n != 1 else "")
            children = []
            for _, child, m, _ in entries:
                rest = tidy(child["title"])[m.end() :].strip(" -·|:")
                shortname = f"Episode {int(m[2])}" + (" · " + rest if rest else "")
                children.append(dict(child, short=shortname))
            rows.append((idx, short, children, f"{name} · {season}"))
        elif len(entries) > 1:
            name = tidy(d["title"])
            children = [
                dict(
                    x,
                    short=f"{i}. {x['source']} · {x.get('info', '') if x['source'] == 'Channel' else name}".strip(),
                )
                for i, (_, x, _, _) in enumerate(entries, 1)
            ]
            rows.append((idx, f"{name} · {len(children)} options", children, name))
        else:
            rows.append((idx, compact(d, term), None, ""))
    return rows
