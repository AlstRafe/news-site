"""What the front page (一面) is made of: the lead story with who reported it when, each country's top
story, the wire of newest headlines, and a column per kind of news. The data only; index.html lays it out.

Everything is read from the index and the translations already kept: nothing is translated here.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from urllib.parse import unquote

from flask import request

from newsreader import i18n
from newsreader.branding import OUTLET_COUNTRY, source_language
from newsreader.library import genres, index, stories
from newsreader.services import headlines, translation

#: Newest headlines in the wire, and how many of them one outlet may fill (Yonhap sends half of all news).
WIRE, WIRE_PER_OUTLET = 8, 4
#: Other stories several outlets report, under the lead.
ALSO = 6
#: The room a label on the axis takes, in percent of its width.
LABEL = 34
#: Headlines in a kind's column; the first has its picture.
COLUMN = 4
#: An outlet that wrote nothing for this long is not listed as "not yet".
ACTIVE_HOURS = 36
#: The countries, in the order of the time zones shown in the masthead.
COUNTRIES = ("英国", "米国", "台湾", "韓国")
#: The kinds of news a country's front page leads with, first choice first, when no story of its stands out.
WEIGHT = {key: place for place, key in enumerate(("politics", "economy", "society", "science", "tech"))}
SECTIONS_COOKIE = "newsbridge-sections"


def _iso(hours: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _moment(text: str | None) -> datetime | None:
    try:
        return datetime.strptime(text or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def in_page_language(articles: list[dict]) -> None:
    """``ja`` and ``lead_ja`` on each article: its headline and opening in the page's language, where kept."""
    from newsreader.web.pages import page_target

    target = page_target()
    titles = translation.cached_titles([a.get("title") or "" for a in articles], target)
    leads = translation.cached_titles([a.get("lead") or "" for a in articles], target, "lead")
    for article, title, lead in zip(articles, titles, leads):
        article["ja"], article["lead_ja"] = title, lead
        article["summary"] = headlines.opening(article.get("lead") or "")


# ---- 誰がいつ報じたか ----------------------------------------------------------------


def axis(story: dict, active: list[str]) -> dict | None:
    """Who reported a story when: a mark per outlet at its first report, placed in percent of the time
    from the first report to now (at least 3 hours), and the outlets that have not reported it.

    ``level`` keeps the labels of close marks apart (0 the lowest); a label past the middle is written
    to the left of its mark (``end``)."""
    firsts: dict[str, dict] = {}
    for member in sorted(story["members"], key=lambda m: (m["published"] or "", m["id"])):
        if _moment(member["published"]):
            firsts.setdefault(member["source"] or "未分類", member)
    if not firsts:
        return None
    start = _moment(next(iter(firsts.values()))["published"])
    span = max((datetime.now(UTC) - start).total_seconds(), 3 * 3600.0)
    marks = []
    for place, (source, member) in enumerate(firsts.items()):
        moment = _moment(member["published"])
        x = round(1 + 97 * min(1.0, (moment - start).total_seconds() / span), 2)
        marks.append(
            {
                "source": source,
                "id": member["id"],
                "published": member["published"],
                "after": "" if not place else i18n.minutes(max(1, round((moment - start).total_seconds() / 60))),
                "x": x,
                "end": x > 55,
                "level": 0,
            }
        )

    # A label takes up to a third of the width, to the right of its mark or (``end``) to the left. It stands above
    # the marks in that room, so that their lines do not run through it, and beside no label on the same line.
    def room(mark: dict) -> tuple[float, float]:
        return (mark["x"] - LABEL, mark["x"]) if mark["end"] else (mark["x"], mark["x"] + LABEL)

    placed: list[dict] = []
    for mark in [m for m in reversed(marks) if not m["end"]] + [m for m in marks if m["end"]]:
        left, right = room(mark)
        above = max((other["level"] + 1 for other in placed if left <= other["x"] <= right), default=0)
        taken = {other["level"] for other in placed if room(other)[0] < right + 1 and left < room(other)[1] + 1}
        mark["level"] = next(level for level in range(above, above + len(marks)) if level not in taken)
        placed.append(mark)
    half = start + timedelta(seconds=span / 2)
    return {
        "marks": marks,
        "levels": max(mark["level"] for mark in marks) + 1,
        "from": marks[0]["published"],
        "half": half.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "silent": [name for name in active if name not in firsts],
    }


def active_outlets(db: Path) -> list[str]:
    """The outlets that wrote something lately, the busiest first."""
    return _active(db, _iso(ACTIVE_HOURS)[:13])


@index.kept_until_changed
def _active(db: Path, since: str) -> list[str]:
    from contextlib import closing

    with closing(index.connect(db)) as connection:
        rows = connection.execute(
            "SELECT source, COUNT(*) AS n FROM articles WHERE error = '' AND source != '' AND published >= ? "
            "GROUP BY source ORDER BY n DESC, source",
            (since,),
        ).fetchall()
    return [row["source"] for row in rows]


# ---- 見出しの違い ----------------------------------------------------------------------

#: A piece worth marking: a run of kanji, katakana, Hangul or Latin letters, or a number with its unit.
_PIECE = re.compile(
    r"\d[\d,.]*\s?(?:[%％兆億万萬억만조]+|[かカヵヶケ個]?月|년|개월|分|時間|日|시간|일)?[人名件社年位歳台隻명건대]?"
    r"|[\u4e00-\u9fff々]{2,}|[ァ-ヴー]{3,}|[가-힣]{2,}|[A-Za-z][A-Za-z'’-]{3,}"
)
_COMMON = frozenset(
    "said says after over with from that this have will into more than amid against their about being were been when "
    "what which news first year years were could would should".split()
)


def only_here(texts: list[str], most: int = 2) -> list[list[str]]:
    """For each headline, at most ``most`` pieces no other headline has: numbers first, then the longest."""
    folded = [text.casefold() for text in texts]
    out = []
    for i, text in enumerate(texts):
        others = [other for j, other in enumerate(folded) if j != i and other]
        found = []
        for piece in dict.fromkeys(match.group().strip() for match in _PIECE.finditer(text)):
            key = piece.casefold()
            if key in _COMMON or any(key in other or key[:4] in other for other in others):
                continue
            found.append(piece)
        found.sort(key=lambda piece: (not piece[0].isdigit(), -len(piece)))
        out.append(found[:most] if others else [])
    return out


def marked(text: str, pieces: list[str]):
    """``text`` as markup with ``pieces`` in <mark>, its lines breaking where those of the headline without them do
    (cut on its own, a piece says nothing of the words beside it: 「致死性ド / ローン攻撃を」)."""
    from markupsafe import Markup, escape

    from newsreader.phrases import chunks
    from newsreader.web import wbr

    if not pieces:
        return wbr(text)
    whole, edges = "", set()
    for chunk in chunks(text, i18n.current()):
        edges.add(len(whole))
        whole += chunk
    # the phrase rules hold spaces and places with characters of their own (U+00A0, U+2060)
    held = ["\u2060?".join("[ \u00a0]" if char.isspace() else re.escape(char) for char in piece) for piece in pieces]
    out, last = Markup(""), 0
    for found in [*re.finditer("|".join(held), whole), None]:
        start, end = found.span() if found else (len(whole), len(whole))
        for a, b, tag in ((last, start, "%s"), (start, end, "<mark>%s</mark>")):
            if a == b:
                continue
            places = [a, *sorted(edge for edge in edges if a < edge < b), b]
            words = Markup("<wbr>").join(escape(whole[i:j]) for i, j in pairwise(places))
            out += Markup("<wbr>" if a and a in edges else "") + Markup(tag) % words
        last = end
    return out


# ---- the parts ------------------------------------------------------------------------


def listed(db: Path, **narrowing) -> list[dict]:
    """The newest articles as the list shows them: without the words and outlets this reader muted."""
    from newsreader.web.pages import muted

    words, sources = muted()
    return index.list_articles(db, page=1, mute_words=words, mute_sources=sources, **narrowing)["items"]


def is_muted(article: dict) -> bool:
    from newsreader.web.pages import muted

    words, sources = muted()
    said = f"{article.get('title') or ''} {article.get('lead') or ''}".casefold()
    return article.get("source") in sources or any(word.casefold() in said for word in words)


def lead_story(story: dict, active: list[str]) -> dict:
    """The story that leads the page, with its axis and each outlet's own headline side by side."""
    from newsreader.web.pages import READER_SOURCE_LANGUAGE

    lead = next((m for m in story["members"] if m["id"] == story["lead_id"]), story["members"][0])
    seen: dict[str, dict] = {}
    for member in [lead, *sorted(story["members"], key=lambda m: m["published"] or "")]:
        seen.setdefault(member["source"] or "未分類", member)
    versions = list(seen.values())[:4]
    in_page_language(versions)
    # The big headline is one the reader can read: an outlet's of their language, else one with its translation
    if not lead["ja"] and source_language(lead["source"]) != READER_SOURCE_LANGUAGE.get(i18n.current(), ""):
        lead = next((version for version in versions if version["ja"]), lead)
    said = [version["ja"] or version["title"] for version in versions]
    # Words are compared only between headlines in one language: all translated, or all of outlets that share one
    written = {"" if version["ja"] else source_language(version["source"]) for version in versions}
    differing = only_here(said) if len(written) == 1 else [[] for _ in said]
    for version, text, pieces in zip(versions, said, differing):
        version["text"], version["marked"] = text, marked(text, pieces)
        version["country"] = OUTLET_COUNTRY.get(version["source"], "")
    story["article"], story["versions"], story["axis"] = lead, versions, axis(story, active)
    story["differs"] = any(differing)
    return story


def countries(db: Path, skip: set[str], shown: set[int]) -> list[dict]:
    """Each country's top story of the last day and a half: the one its outlets wrote most about (a story
    carried elsewhere counts more), or the newest article when none was written about twice. ``alone``: no
    outlet of another country has it. ``skip`` and ``shown``: the stories and articles already on the page."""
    since = _iso(ACTIVE_HOURS)
    groups = [
        group
        for group in stories.list_stories(db, scope="all", per_page=80)["stories"]
        if (group["newest"] or "") >= since and group["key"] not in skip
    ]
    from newsreader.web.pages import ROUTINE_TITLE

    out, used = [], set()
    for country in COUNTRIES:
        best = None
        for group in groups:
            own = [m for m in group["members"] if OUTLET_COUNTRY.get(m["source"]) == country]
            own = [m for m in own if not (ROUTINE_TITLE.match(m["title"] or "") or is_muted(m))]
            if not own or group["key"] in used:
                continue
            weight = (len(own) + 2 * (group["outlets"] - 1), group["newest"] or "")
            if best is None or weight > best[0]:
                best = (weight, group, own)
        if best:
            _, group, own = best
            used.add(group["key"])
            article = max(own, key=lambda m: (m["score"], m["published"] or ""))
            alone = all(OUTLET_COUNTRY.get(m["source"]) == country for m in group["members"])
            out.append({**article, "country": country, "story": group["key"], "count": group["count"], "alone": alone})
            continue
        names = tuple(sorted(name for name, where in OUTLET_COUNTRY.items() if where == country))
        # nothing its outlets came back to: the newest of the weightier kinds of news, not of the last minute's notice
        newest = [
            item
            for item in listed(db, per_page=40, sources_in=names)
            if item["id"] not in shown and not ROUTINE_TITLE.match(item["title"] or "")
        ]
        if newest:
            first = min(newest, key=lambda item: WEIGHT.get(item["genre"], len(WEIGHT)))
            out.append({**first, "country": country, "story": "", "count": 1, "alone": False})
    return out


def wire(db: Path) -> list[dict]:
    """The newest headlines, routine notices left out, not all from one outlet."""
    from newsreader.web.pages import ROUTINE_TITLE

    taken: dict[str, int] = {}
    out = []
    for item in listed(db, per_page=60):
        if ROUTINE_TITLE.match(item["title"] or "") or taken.get(item["source"], 0) >= WIRE_PER_OUTLET:
            continue
        taken[item["source"]] = taken.get(item["source"], 0) + 1
        out.append(item)
        if len(out) == WIRE:
            break
    return out


def chosen_sections() -> list[str]:
    """The kinds of news this reader wants on the front page, in their order (all of them without a choice)."""
    keys = [key for key, _ in genres.GENRES]
    try:
        value = json.loads(unquote(request.cookies.get(SECTIONS_COOKIE, "")) or "[]")
    except ValueError:
        value = []
    value = value if isinstance(value, list) else []
    chosen = [key for key in dict.fromkeys(v for v in value if isinstance(v, str)) if key in keys]
    return chosen or keys


def sections(db: Path, chosen: list[str], shown: set[int]) -> list[dict]:
    """A column of headlines per kind of news, without what the page already shows above."""
    from newsreader.web.pages import article_picture

    out = []
    for key in chosen:
        items = [item for item in listed(db, per_page=COLUMN * 3, genre=key) if item["id"] not in shown]
        # the first with a picture goes on top
        top = next((item for item in items if article_picture(item)), None)
        if top:
            items.remove(top)
            items.insert(0, top)
        if items:
            out.append({"key": key, "label": genres.LABELS[key], "articles": items[:COLUMN]})
    return out


def build(db: Path, highlights: list[dict]) -> dict:
    """The parts of the front page above the article list. ``highlights``: pages.front_stories, the lead first."""
    from newsreader.web.pages import article_picture

    highlights = [story for story in highlights if not all(map(is_muted, story["members"]))]
    active = active_outlets(db)
    lead = lead_story(highlights[0], active) if highlights else None
    shown = {member["id"] for member in lead["members"]} if lead else set()
    tops = countries(db, {lead["key"]} if lead else set(), shown)
    shown |= {article["id"] for article in tops}
    led = {article["story"] for article in tops}
    also = [story for story in highlights[1:] if story["key"] not in led][:ALSO]
    newest = wire(db)
    chosen = chosen_sections()
    columns = sections(db, chosen, shown)
    articles = tops + newest + [article for column in columns for article in column["articles"]]
    in_page_language(articles)
    for column in columns:
        for place, article in enumerate(column["articles"]):
            article["thumb"] = article_picture(article) if not place else ""
    return {
        "lead": lead,
        "also": also,
        "countries": tops,
        "wire": newest,
        "sections": columns,
        "chosen": chosen,
    }
