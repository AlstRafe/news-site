"""Finding articles by words: the search, 話題を追う, 新着を知らせる語, 表示しない語 and 時系列.

A word is looked for in an article's headline and opening as the outlet wrote them, in their translations at hand
(in the languages a reader who types that script reads) and in the English headline kept for same-news grouping.
Latin words count from the start of a word, short ones and abbreviations only as whole words ("AI" is not in
"said"); a country, a person or a company is found by its names in every language (names.py).

No article having all the words, the nearest ones are found instead (``loose``): most of the words, and of a
Japanese, Chinese or Korean word most of its pairs of characters ("台湾の台風" finds 「台風が台湾に接近」).
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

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
    for match in _PIECES.finditer(query):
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
    pattern: re.Pattern
    targets: frozenset[str]  # languages whose translations are read
    pairs: tuple[str, ...] = field(default=())

    def near(self, text: str) -> bool:
        if len(self.pairs) < 2:
            return bool(self.pattern.search(text))
        need = max(2, -(-3 * len(self.pairs) // 5))
        return sum(pair in text for pair in self.pairs) >= need or bool(self.pattern.search(text))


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
    return Word(forms, re.compile(pattern, re.IGNORECASE), frozenset(targets), pairs)


def like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _marks(db: sqlite3.Connection, looked_for: list[Word], since: str, near: bool = False) -> dict[int, int]:
    """{article: a bit for each word it has}, the articles with none left out."""
    from newsreader.services import translation

    tests: list[Callable[[str], object]] = [w.near if near else w.pattern.search for w in looked_for]
    # Most articles have none of the words: one look says so.
    first = re.compile(
        "|".join(
            f"(?:{part})"
            for w in looked_for
            for part in ([w.pattern.pattern, *map(re.escape, w.pairs)] if near else [w.pattern.pattern])
        ),
        re.IGNORECASE,
    )
    targets = frozenset().union(*(w.targets for w in looked_for))
    parts = [like(part) for w in looked_for for part in ((*w.forms, *w.pairs) if near else w.forms)]
    translated = [translation.kept_with(target, parts) for target in sorted(targets)]
    translated = [lookup for lookup in translated if lookup]
    english = {}
    if "en" in targets:
        english = dict(db.execute("SELECT article_id, pivot FROM story_items WHERE pivot IS NOT NULL"))
    found = {}
    for article, title, lead in db.execute(
        "SELECT id, title, lead FROM articles WHERE error = '' AND published >= ?", (since,)
    ):
        bits = 0
        texts = [f"{title}\n{lead}", english.get(article, "")]
        for lookup in translated:
            texts.append(f"{lookup('title', title)}\n{lookup('lead', lead)}")
        for text in texts:
            if len(text) > 1 and first.search(text):
                bits |= sum(1 << n for n, test in enumerate(tests) if test(text))
        if bits:
            found[article] = bits
    return found


def find_each(db: sqlite3.Connection, queries: Iterable[str], since: str = "") -> list[set[int]]:
    """For each search the articles that have all of its words (published at ``since`` or later)."""
    split = [words(query) for query in queries]
    place = {text: n for n, text in enumerate(dict.fromkeys(text for each in split for text in each))}
    if not place:
        return [set() for _ in split]
    marks = _marks(db, [word(text) for text in place], since)
    needed = [sum(1 << place[text] for text in each) for each in split]
    return [{article for article, bits in marks.items() if need and bits & need == need} for need in needed]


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


def find(db: sqlite3.Connection, query: str, english: str = "") -> dict:
    """``{"ids": the articles, "loose": whether they are only the nearest ones}``; ``english`` is the search
    in English when a translation provider gave it."""
    looked_for = [word(text) for text in words(query)]
    if not looked_for:
        return {"ids": [], "loose": False}
    ids = find_each(db, [query])[0]
    if english:
        ids.update(_by_english(db, english))
    if ids:
        return {"ids": sorted(ids, reverse=True), "loose": False}
    marks = _marks(db, looked_for, "", near=True)
    need = _most(len(looked_for))
    near = [article for article, bits in marks.items() if bits.bit_count() >= need]
    return {"ids": sorted(near, reverse=True), "loose": bool(near)}


def hits(query: str, english: str = "") -> str:
    """The words to mark in the results, as JSON for the page's script."""
    found = [form for text in words(query) for form in word(text).forms]
    return json.dumps(list(dict.fromkeys([*found, *english_words(english)])), ensure_ascii=False)
