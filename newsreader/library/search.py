"""Finding articles by words: the search, 話題を追う, 新着を知らせる語, 表示しない語 and 時系列.

A word is looked for in an article's headline and opening as the outlet wrote them, in their translations at hand
(in the languages a reader who types that script reads) and in the English headline kept for same-news grouping.
Latin words count from the start of a word, short ones and abbreviations only as whole words ("AI" is not in
"said"); a country, a person or a company is found by its names in every language (names.py).

No article having all the words, the nearest ones are found instead (``loose``): most of the words, and of a
Japanese, Chinese or Korean word most of its pairs of characters ("台湾の台風" finds 「台風が台湾に接近」).
"""

from __future__ import annotations

import functools
import itertools
import json
import re
import sqlite3
import threading
import unicodedata
from array import array
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from newsreader.library import names

#: Words of one search that count; the rest are left out.
MAX_WORDS = 6
#: At most this many articles are found through the English translation of a search.
MAX_ENGLISH_MATCHES = 900

_KANA, _HANGUL = re.compile(r"[ぁ-ヿ]"), re.compile(r"[가-힣]")
_LATIN = re.compile(r"[\x20-\x7e’]+")
_PIECES = re.compile(r'"([^"]+)"|“([^”]+)”|([^\s、，]+)')
_EDGES = " .,;:!?。！？…·‧・()[]（）「」『』《》〈〉“”\"'‘’"
#: Pairs of characters with one of these say nothing about a Japanese word (particles).
_PARTICLES = frozenset("のはがをにとでもやへ")


def words(query: str) -> list[str]:
    """The words of a search, each of which must be found: split at spaces and 、; "…" is kept together, and
    so is a known name of several words (South Korea, Kim Jong Un)."""
    pieces = []
    for match in _PIECES.finditer(query.replace("\0", " ")):
        piece = " ".join(next(filter(None, match.groups())).split())
        if not names.known(piece):
            piece = piece.strip(_EDGES)
        if piece:
            pieces.append(piece)
    found, at = [], 0
    while at < len(pieces):
        size = next((n for n in (3, 2) if at + n <= len(pieces) and names.known(" ".join(pieces[at : at + n]))), 1)
        found.append(" ".join(pieces[at : at + size]))
        at += size
    return list(dict.fromkeys(found))[:MAX_WORDS]


@dataclass(frozen=True)
class Word:
    """How one word is looked for."""

    forms: tuple[str, ...]  # as typed and with full-width letters made plain, or a known name in every language
    pattern: re.Pattern  # matches where one of ``forms`` begins and is this word
    targets: frozenset[str]  # languages whose translations are read
    pairs: tuple[str, ...] = field(default=())
    any_case: bool = True  # a known name is written as it is ("US" is not "us")


def _pattern(text: str) -> str:
    """A Latin word counts from the start of a word, and to its end too (a plural counts) when it is short, an
    abbreviation or a number; a short katakana word to its end (メタ is not in メタル); any other as it is."""
    if not _LATIN.fullmatch(text):
        return re.escape(text) + (r"(?![ァ-ヴー])" if re.fullmatch("[ァ-ヴー]{2,3}", text) else "")
    start = r"(?<![A-Za-z0-9])" if text[0].isalnum() else ""
    if not text[-1].isalnum() or not (len(text) <= 3 or text.isupper() or text[-1].isdigit()):
        return start + re.escape(text)
    whole = rf"{start}{re.escape(text)}(?:(?:['’]|e)?s)?(?![A-Za-z0-9])"
    # "IT" and "WHO" typed in capitals are not the words "it" and "who"
    return f"(?-i:{whole})" if len(text) <= 3 and text.isupper() else whole


@functools.lru_cache(maxsize=512)
def word(text: str) -> Word:
    if name := names.known(text):
        forms, pattern = name.forms, f"(?-i:{name.pattern})"
    else:
        forms = tuple(dict.fromkeys([text, unicodedata.normalize("NFKC", text)]))
        pattern = "|".join(map(_pattern, forms))
    pairs: tuple[str, ...] = ()
    if _LATIN.fullmatch(text):
        targets = {"en"}
    else:
        targets = {"ja"} if _KANA.search(text) else {"ko"} if _HANGUL.search(text) else {"ja", "zh-hant"}
        if name:  # Korean headlines shorten countries to one letter (美, 北), which English ones write out
            targets.add("en")
        else:
            cut = (forms[-1][at : at + 2] for at in range(len(forms[-1]) - 1))
            pairs = tuple(dict.fromkeys(p for p in cut if not _PARTICLES.intersection(p) and p.isalnum()))
    return Word(forms, re.compile(pattern, re.IGNORECASE), frozenset(targets), pairs, any_case=not name)


class _Part:
    """One text of each article (its headline and opening, its translation, …) as one long string, ``\\0`` between two."""

    def __init__(self, texts: list[str]):
        self.text = "\0".join(texts)
        self.starts = array("L", itertools.accumulate((len(text) + 1 for text in texts), initial=0))

    @functools.cached_property
    def small(self) -> str:
        """The text in small letters, every letter in its place ("İ" would become two)."""
        small = self.text.lower()
        return small if len(small) == len(self.text) else "".join(letter.lower()[0] for letter in self.text)

    def having(self, form: str, any_case: bool = False, pattern: re.Pattern | None = None) -> Iterator[int]:
        """The places (0, 1, …) of the articles with ``form``, where ``pattern`` matches at it."""
        text = self.text
        if any_case and form.lower() != form.upper():
            text, form = self.small, form.lower()
        at = text.find(form)
        while at >= 0:
            if pattern is None or pattern.match(self.text, at):
                place = bisect_right(self.starts, at) - 1
                yield place
                at = text.find(form, self.starts[place + 1])
            else:
                at = text.find(form, at + 1)


class Texts:
    """Everything the search looks at, as one long string per language: a word is found in 5,000 articles in a few
    milliseconds, where asking article by article took a hundred times as long."""

    #: Words whose articles are remembered.
    WORDS = 1_000

    def __init__(self, db_path: Path):
        from newsreader.library import index
        from newsreader.services import translation

        with closing(index.connect(db_path)) as db:
            rows = db.execute(
                "SELECT a.id, a.published, a.title, a.lead, s.pivot FROM articles a "
                "LEFT JOIN story_items s ON s.article_id = a.id WHERE a.error = ''"
            ).fetchall()
        self.ids = [row["id"] for row in rows]
        self.published = [row["published"] for row in rows]
        self.parts = {
            "written": _Part([f"{row['title']}\n{row['lead']}" for row in rows]),
            "pivot": _Part([row["pivot"] or "" for row in rows]),
        }
        written = [(kind, row[kind]) for kind in ("title", "lead") for row in rows]
        for target, said in translation.everything_kept(written).items():
            self.parts[target] = _Part(list(map("\n".join, zip(said[: len(rows)], said[len(rows) :]))))
        self._found: dict[tuple, frozenset[int]] = {}

    def having(self, looked_for: Word, targets: frozenset[str], near: bool = False) -> frozenset[int]:
        """The places in ``ids`` of the articles that have the word; ``near``: or most of its pairs of characters."""
        key = (looked_for.forms, targets, near)
        if (found := self._found.get(key)) is None:
            names_of_parts = ["written", *(["pivot"] if "en" in targets else []), *sorted(targets)]
            places = set()
            for part in (self.parts[name] for name in names_of_parts if name in self.parts):
                for form in looked_for.forms:
                    places.update(part.having(form, looked_for.any_case, looked_for.pattern))
                if near and len(looked_for.pairs) > 1:
                    need = max(2, -(-3 * len(looked_for.pairs) // 5))
                    pairs = Counter(place for pair in looked_for.pairs for place in part.having(pair))
                    places.update(place for place, count in pairs.items() if count >= need)
            if len(self._found) >= self.WORDS:
                self._found.clear()
            self._found[key] = found = frozenset(places)
        return found


_kept: dict[str, tuple[tuple, Texts]] = {}
_reading = threading.Lock()


def texts(db_path: Path) -> Texts:
    """The texts of ``db_path``, read again when an article or a translation came. One request reads them, those that
    come meanwhile wait for it."""
    from newsreader.library import index
    from newsreader.services import cache

    def at_hand() -> tuple[tuple, Texts | None]:
        stamp = (index.db_stamp(db_path), index.db_stamp(cache.CACHE_PATH))
        kept = _kept.get(str(db_path))
        return stamp, kept[1] if kept and kept[0] == stamp else None

    if found := at_hand()[1]:
        return found
    with _reading:
        stamp, found = at_hand()
        if found is None:
            _kept.clear()  # the old ones go first: they are megabytes
            found = Texts(db_path)
            _kept[str(db_path)] = (stamp, found)
        return found


def find_each(db_path: Path, queries: Iterable[str], since: str = "") -> list[set[int]]:
    """For each search the articles that have all of its words (published at ``since`` or later)."""
    split = [[word(text) for text in words(query)] for query in queries]
    targets = frozenset().union(*(each.targets for looked_for in split for each in looked_for))
    if not targets:
        return [set() for _ in split]
    at_hand = texts(db_path)
    out = []
    for looked_for in split:
        places = frozenset.intersection(*(at_hand.having(each, targets) for each in looked_for)) if looked_for else ()
        out.append({at_hand.ids[place] for place in places if at_hand.published[place] >= since})
    return out


_SMALL_WORDS = frozenset(
    "the and for with from into over after about than that this what when where who why how "
    "are was were have has had its his her their our not but says said will would can could "
    "new news".split()
)


def english_words(text: str) -> list[str]:
    """The words of a search translated to English that are looked for in the English headlines (at most 6)."""
    found: list[str] = []
    for raw in re.findall(r"[A-Za-z][A-Za-z0-9'’-]*|\d{2,}", text):
        each = re.sub(r"['’]s$", "", raw.lower()).strip("'’-")
        if len(each) > 4 and each.endswith("s") and not each.endswith("ss"):
            each = each[:-1]
        if len(each) >= 3 and each not in _SMALL_WORDS and each not in found:
            found.append(each)
    return found[:MAX_WORDS]


def _by_english(db: sqlite3.Connection, english: str) -> list[int]:
    """Articles whose English headline has the words of a translated search, at word starts ("strike" finds
    "strikes"). One or two words must all be there; of more, two thirds (a translation words it differently)."""
    patterns = [re.compile(r"(?<![A-Za-z0-9])" + re.escape(w), re.IGNORECASE) for w in english_words(english)]
    if not patterns:
        return []
    need = _most(len(patterns))
    found = []
    for article, pivot in db.execute(
        "SELECT article_id, pivot FROM story_items WHERE pivot IS NOT NULL ORDER BY article_id DESC"
    ):
        if sum(1 for pattern in patterns if pattern.search(pivot)) >= need:
            found.append(article)
            if len(found) >= MAX_ENGLISH_MATCHES:
                break
    return found


def _most(count: int) -> int:
    return count if count <= 2 else -(-2 * count // 3)


def find(db_path: Path, query: str, english: str = "") -> dict:
    """``{"ids": the articles, "loose": whether they are only the nearest ones}``; ``english`` is the search
    in English when a translation provider gave it."""
    from newsreader.library import index

    looked_for = [word(text) for text in words(query)]
    if not looked_for:
        return {"ids": [], "loose": False}
    ids = find_each(db_path, [query])[0]
    if english:
        with closing(index.connect(db_path)) as db:
            ids.update(_by_english(db, english))
    if ids:
        return {"ids": sorted(ids, reverse=True), "loose": False}
    at_hand, targets = texts(db_path), frozenset().union(*(each.targets for each in looked_for))
    counts = Counter(place for each in looked_for for place in at_hand.having(each, targets, near=True))
    need = _most(len(looked_for))
    near = [at_hand.ids[place] for place, count in counts.items() if count >= need]
    return {"ids": sorted(near, reverse=True), "loose": bool(near)}


def hits(query: str, english: str = "") -> str:
    """The words to mark in the results, as JSON for the page's script."""
    found = [form for text in words(query) for form in word(text).forms]
    return json.dumps(list(dict.fromkeys([*found, *english_words(english)])), ensure_ascii=False)
