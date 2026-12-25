"""What the article page works out from the text alone (no translation): 要約の長さ (an extract of
1, 3 or 5 sentences), 固有名詞 (the names in an article, each with how many other articles name it) and
差分 (what this article adds to the same outlet's earlier report of the same news).

Kept in memory per (article, file time): an article's text changes only when its file is saved again.
"""

from __future__ import annotations

import difflib
import functools
import math
import re
import threading
from collections import Counter, OrderedDict
from contextlib import closing
from pathlib import Path

from newsreader.branding import SOURCE_LANGUAGES
from newsreader.library import index
from newsreader.library import names as known_names
from newsreader.services import sentences

#: Sentences of the short, medium and long extract.
SUMMARY_SIZES = {"s": 1, "m": 3, "l": 5}
#: An article shorter than this many sentences gets no extract (it is its own summary).
SUMMARY_MIN_SENTENCES = 5

_EN_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]+")
_HANGUL_WORD = re.compile(r"[가-힣]{2,}")
_HAN = re.compile(r"[㐀-䶿一-鿿]")
_STOP = frozenset(
    "the a an and or but of to in on at for with from by as is are was were be been being has have had it its "
    "this that these those he she they we you i his her their our said says will would could should may might "
    "not no than then there here which who whom what when where why how also about after before over into more "
    "most some such only other new one two three last first year years".split()
)


def _terms(sentence: str, lang: str) -> list[str]:
    if lang == "en":
        return [
            w for w in (m.lower().strip("'’-") for m in _EN_WORD.findall(sentence)) if w not in _STOP and len(w) > 2
        ]
    if lang == "ko":
        return [w[:3] for w in _HANGUL_WORD.findall(sentence)]  # the stem, roughly (particles left off)
    han = "".join(_HAN.findall(sentence))
    return [han[i : i + 2] for i in range(len(han) - 1)]  # Chinese: pairs of characters


def summary(paragraphs: list[str], lang: str) -> dict:
    """{"s"|"m"|"l": [{"text", "p": paragraph index}]}, each in the article's order; {} for a short article.

    A sentence scores by how much of the article's frequent vocabulary it carries (per term, so long
    sentences are not favoured), with a bonus for coming early (news puts the gist first)."""
    found: list[tuple[int, str]] = []
    for place, paragraph in enumerate(paragraphs):
        for piece in sentences.split(paragraph):
            text = piece.strip()
            size = len(text.split()) if lang == "en" else len(text)
            if (lang == "en" and 6 <= size <= 70) or (lang != "en" and 15 <= size <= 220):
                found.append((place, text))
    if len(found) < SUMMARY_MIN_SENTENCES:
        return {}
    terms = [_terms(text, lang) for _, text in found]
    counts = Counter(t for each in terms for t in set(each))
    scored = []
    for order, each in enumerate(terms):
        if not each:
            continue
        weight = sum(counts[t] - 1 for t in set(each)) / math.sqrt(len(set(each)))
        scored.append((weight * (1.0 + 0.6 / (1 + order)), order))
    ranked = [order for _, order in sorted(scored, reverse=True)]
    out = {}
    for key, size in SUMMARY_SIZES.items():
        out[key] = [{"text": found[o][1], "p": found[o][0]} for o in sorted(ranked[:size])]
    if len(out["l"]) <= len(out["m"]):
        out.pop("l")
    return out


# --- names ---------------------------------------------------------------------------

#: A word with a capital, or initials ("J.", "U.S."); a full stop after any other word ends the name.
_CAPITAL = r"(?:(?:[A-Z]\.)+(?:[A-Z]\b)?|[A-Z][a-zA-Z’'-]+)"
_NAME = re.compile(rf"\b{_CAPITAL}(?:[ -](?:{_CAPITAL}|of|de|la|al|bin|von|van))*(?<![ -])")
_NOT_NAMES = frozenset(
    "The A An And But Or If In On At For With From By As It Its This That These Those He She They We You I His Her "
    "Their Our There Here When Where What Why How Who While After Before Since During Despite However Meanwhile "
    "Every Each Another Such Any All Both Few Several Other Others One Two Three Four Five No Not Yet So Then Now "
    "Mr Mrs Ms Dr Sir Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March April May "
    "June July August September October November December BBC Reuters AP AFP CNA Yonhap Getty Images Image "
    "Watch Read More Also Some Many Most According Officials Police Government President Minister Prime Follow "
    "Because Later Back Jan Feb Mar Apr Jun Jul Aug Sept Sep Oct Nov Dec".split()
)
#: "I'll", "It's", "We’ve": a pronoun and its verb.
_SHORTENED = re.compile(r"^(?:I|It|He|She|We|You|They|That|There|Here|What|Who|Let)[’'](?:s|m|d|ll|re|ve)$")
#: Where a capital says nothing: at the start of the text, after a full stop, a colon or an opening quotation mark.
_SENTENCE_START = re.compile(r"(?:^|[.!?…:;]['\"’”)\]]*\s+|(?:^|\s)[\"“‘(\[]+)$")
#: What a person is called by before the name ("Ukrainian President Volodymyr Zelensky").
_TITLES = frozenset(
    "president minister premier chancellor king queen prince princess pope secretary senator governor mayor leader "
    "chairman chairwoman ceo chief director general judge justice sir".split()
)
#: "AI-driven", "Seoul-based": says how something is, names nothing.
_MADE_OF = re.compile(r"-(?:based|backed|driven|led|native|powered|related|style)$", re.IGNORECASE)
#: Names shown per article.
MAX_NAMES = 8


@index.kept_until_changed
def ordinary_words(db_path: Path) -> set[str]:
    """The ordinary words (``names.ordinary``) of every headline in English here, and of what English articles start with."""
    english = [source for source, language in SOURCE_LANGUAGES.items() if language == "en"]
    with closing(index.connect(db_path)) as db:
        rows = db.execute(
            "SELECT s.pivot, a.source, a.lead FROM articles a JOIN story_items s ON s.article_id = a.id "
            "WHERE a.error = '' AND s.pivot IS NOT NULL"
        ).fetchall()
    return known_names.ordinary(
        text for row in rows for text in (row["pivot"], row["lead"] if row["source"] in english else "") if text
    )


def _person(words: list[str]) -> list[str]:
    """``words`` without the title before a known name: "US President Donald Trump" is Donald Trump."""
    if known_names.in_english(" ".join(words)):
        return words
    for at in range(1, len(words)):
        if words[at - 1].casefold() in _TITLES and known_names.in_english(" ".join(words[at:])):
            return words[at:]
    return words


def names(texts: list[str], ordinary: set[str] = frozenset()) -> list[str]:
    """Proper names (people, places, organisations) in English text: capitalised words that are not
    only there because a sentence starts with them, most mentioned first. ``ordinary``: words that alone name
    nothing, whatever this text writes with a capital."""
    from newsreader.library.stories_core import is_title_case

    common = known_names.ordinary(texts)
    counts: Counter[str] = Counter()
    unsure: Counter[str] = Counter()
    for text in texts:
        everywhere = is_title_case(text)  # In a Headline Like This capitals say nothing at all
        for match in _NAME.finditer(text):
            words = re.sub(r"[’']s$", "", match.group(0)).strip(".-").split()
            starts = everywhere or bool(_SENTENCE_START.search(text[: match.start()]))
            while words and (
                words[0] in _NOT_NAMES
                or words[0].islower()
                or _SHORTENED.match(words[0])
                or _MADE_OF.search(words[0])
                or starts
                and words[0].casefold() in common
            ):
                words.pop(0)
                starts = everywhere
            while words and (words[-1] in _NOT_NAMES or words[-1].islower() or _SHORTENED.match(words[-1])):
                words.pop()
            words = _person(words)
            name = " ".join(words)
            if len(name) < 3 or name in _NOT_NAMES or name.isupper() and len(name) > 6:
                continue
            if name.casefold() in ordinary and not known_names.in_english(name):
                continue
            if starts and (everywhere or len(words) == 1) and not known_names.in_english(name):
                unsure[name] += 1
            else:
                counts[name] += 1
    for name, n in unsure.items():
        if name in counts:
            counts[name] += n
    # a single word that is part of a longer name found here is that name ("Biden" in "Joe Biden")
    for name in list(counts):
        if " " not in name and any(name in other.split() for other in counts if other != name and " " in other):
            longer = max((o for o in counts if " " in o and name in o.split()), key=lambda o: counts[o])
            counts[longer] += counts.pop(name)
    return [name for name, _ in counts.most_common(MAX_NAMES)]


def _pivot(db_path: Path, article_id: int) -> str:
    with closing(index.connect(db_path)) as db:
        row = db.execute("SELECT pivot FROM story_items WHERE article_id = ?", (article_id,)).fetchone()
    return (row[0] if row else "") or ""


def related_names(db_path: Path, record: dict, paragraphs: list[str], lang: str) -> list[dict]:
    """[{"name", "count"}]: the article's names (from its English text, or its English headline for
    Chinese and Korean) with how many other articles have them, those with none left out. Words for the same thing
    ("Russia" and "Russian") are one name."""
    from newsreader.library import search

    texts = [record.get("title") or "", *paragraphs] if lang == "en" else [_pivot(db_path, record["id"])]
    named = names([t for t in texts if t], ordinary_words(db_path))
    others: dict[str, set[int]] = {}
    for name, ids in zip(named, search.find_each(db_path, named)):
        known = known_names.in_english(name)
        others.setdefault(known.en if known else name, set()).update(ids - {record["id"]})
    found = [{"name": name, "count": len(ids)} for name, ids in others.items()]
    return [entry for entry in found if entry["count"]][:6]


# --- 差分 ----------------------------------------------------------------------------

_SPACE = re.compile(r"\s+")
#: Two sentences this alike (difflib's ratio) are the same sentence, reworded a little.
SAME_SENTENCE = 0.8


def _norm(text: str) -> str:
    return _SPACE.sub(" ", text).strip().lower()


def _sentences(paragraphs: list[str]) -> list[str]:
    return [s for p in paragraphs for s in (_norm(x) for x in sentences.split(p)) if len(s) > 8]


def _pairs(text: str) -> set[tuple[str, int]]:
    """Every two letters that follow each other, the second time the same two come as another pair."""
    seen: Counter[str] = Counter()
    out = set()
    for pair in map("".join, zip(text, text[1:])):
        seen[pair] += 1
        out.add((pair, seen[pair]))
    return out


def _in_order(places: dict[str, int], size: int, other: str) -> int:
    """How many letters of ``other`` are in a sentence of ``size`` letters in the same order (the longest common
    subsequence, a bit per letter). ``places``: letter -> the bits where the sentence has it."""
    every = left = (1 << size) - 1
    for letter in other:
        if at := places.get(letter):
            at &= left
            left = ((left + at) | (left - at)) & every
    return size - left.bit_count()


def _known_in(pool: list[str]):
    """A test: is a sentence in ``pool``, word for word or reworded a little.

    difflib says how alike two sentences are, and takes long for it. So first what it cannot exceed: of L letters in
    both together it must find 0.4 L in each alike (M), in stretches in the same order. There is a letter outside
    them between any two, so there are at most 1 + L - 2 M, and both sentences have M - (1 + L - 2 M) pairs of
    neighbours in common."""
    exact = set(pool)
    pairs_of = functools.cache(_pairs)

    def known(sentence: str) -> bool:
        if sentence in exact:
            return True
        size, places, matcher = len(sentence), {}, None
        for at, letter in enumerate(sentence):
            places[letter] = places.get(letter, 0) | 1 << at
        for other in pool:
            letters = size + len(other)
            alike = SAME_SENTENCE / 2 * letters - 1e-6
            if (
                abs(len(other) - size) > 0.4 * size
                or min(size, len(other)) < alike
                or len(pairs_of(sentence) & pairs_of(other)) < 3 * alike - letters - 1
                or _in_order(places, size, other) < alike
            ):
                continue
            matcher = matcher or difflib.SequenceMatcher(None, sentence, autojunk=False)
            matcher.set_seq2(other)
            if matcher.ratio() >= SAME_SENTENCE:
                return True
        return False

    return known


def difference(current: list[str], earlier: list[str]) -> dict:
    """{"new": [paragraph indexes mostly new], "added": sentences new, "dropped": earlier sentences gone}."""
    before = _sentences(earlier)
    in_before = _known_in(before)
    new_paragraphs, added = [], 0
    for place, paragraph in enumerate(current):
        mine = [s for s in (_norm(x) for x in sentences.split(paragraph)) if len(s) > 8]
        fresh = [s for s in mine if not in_before(s)]
        added += len(fresh)
        if mine and len(fresh) * 2 >= len(mine):
            new_paragraphs.append(place)
    in_now = _known_in(_sentences(current))
    dropped = sum(1 for s in before if not in_now(s))
    return {"new": new_paragraphs, "added": added, "dropped": dropped}


def earlier_report(db_path: Path, record: dict, related: dict | None, arc: list[dict]) -> dict | None:
    """The same outlet's latest article of the same news published before this one (the group, then the
    groups of the same matter: its ``arc``), or None."""
    from newsreader.library import stories

    published, source = record.get("published") or "", record.get("source")
    if not related or not published:
        return None
    candidates = [m for m in related["members"] if m.get("source") == source]
    if not candidates:
        for group in arc[:6]:
            if group.get("current") or (source or "未分類") not in dict(group["outlet_counts"]):
                continue
            story = stories.get_story(db_path, group["key"])
            candidates += [m for m in (story or {}).get("members", []) if m.get("source") == source]
    earlier = [m for m in candidates if m["id"] != record["id"] and (m.get("published") or "") < published]
    return max(earlier, key=lambda m: m.get("published") or "", default=None)


_CACHE: OrderedDict[tuple, object] = OrderedDict()
_DOING: dict[tuple, threading.Event] = {}
_LOCK = threading.Lock()


def kept(key: tuple, work):
    """``work()`` once per key (an article's id and file time): the article page asks again on every visit. Of several
    requests at once one does the work, the others wait for it."""
    while True:
        with _LOCK:
            if key in _CACHE:
                _CACHE.move_to_end(key)
                return _CACHE[key]
            if (doing := _DOING.get(key)) is None:
                mine = _DOING[key] = threading.Event()
                break
        doing.wait()
    try:
        value = work()
        with _LOCK:
            _CACHE[key] = value
            while len(_CACHE) > 500:
                _CACHE.popitem(last=False)
        return value
    finally:  # when it failed, one of those that waited tries again
        with _LOCK:
            del _DOING[key]
        mine.set()
