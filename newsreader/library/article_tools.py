"""What the article page works out from the text alone (no translation): 要約の長さ (an extract of
1, 3 or 5 sentences), 固有名詞 (the names in an article, each with how many other articles name it) and
差分 (what this article adds to the same outlet's earlier report of the same news).

Kept in memory per (article, file time): an article's text changes only when its file is saved again.
"""

from __future__ import annotations

import difflib
import math
import re
import threading
from collections import Counter, OrderedDict
from contextlib import closing
from pathlib import Path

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
    for index, paragraph in enumerate(paragraphs):
        for piece in sentences.split(paragraph):
            text = piece.strip()
            size = len(text.split()) if lang == "en" else len(text)
            if (lang == "en" and 6 <= size <= 70) or (lang != "en" and 15 <= size <= 220):
                found.append((index, text))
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

_NAME = re.compile(r"\b[A-Z][a-zA-Z.’'-]+(?:[ -](?:[A-Z][a-zA-Z.’'-]+|of|de|la|al|bin|von|van))*(?<![ -])")
_NOT_NAMES = frozenset(
    "The A An And But Or If In On At For With From By As It Its This That These Those He She They We You I His Her "
    "Their Our There Here When Where What Why How Who While After Before Since During Despite However Meanwhile "
    "Mr Mrs Ms Dr Sir Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March April May "
    "June July August September October November December BBC Reuters AP AFP CNA Yonhap Getty Images Image "
    "Watch Read More Also Some Many Most According Officials Police Government President Minister Prime".split()
)
#: Names shown per article.
MAX_NAMES = 8


def names(texts: list[str]) -> list[str]:
    """Proper names (people, places, organisations) in English text: capitalised words that are not
    only there because a sentence starts with them, most mentioned first."""
    counts: Counter[str] = Counter()
    for text in texts:
        for match in _NAME.finditer(text):
            name = re.sub(r"[’']s$", "", match.group(0)).strip(".-")
            words = name.split()
            while words and words[0] in _NOT_NAMES:
                words.pop(0)
            name = " ".join(words)
            if len(name) < 3 or name in _NOT_NAMES or name.isupper() and len(name) > 6:
                continue
            counts[name] += 1
    # a single word that is part of a longer name found here is that name ("Biden" in "Joe Biden")
    for name in list(counts):
        if " " not in name and any(name in other.split() for other in counts if other != name and " " in other):
            longer = max((o for o in counts if " " in o and name in o.split()), key=lambda o: counts[o])
            counts[longer] += counts.pop(name)
    return [name for name, _ in counts.most_common(MAX_NAMES)]


def _pivot(db_path: Path, article_id: int) -> str:
    from newsreader.library import index

    with closing(index.connect(db_path)) as db:
        row = db.execute("SELECT pivot FROM story_items WHERE article_id = ?", (article_id,)).fetchone()
    return (row[0] if row else "") or ""


def related_names(db_path: Path, record: dict, paragraphs: list[str], lang: str) -> list[dict]:
    """[{"name", "count"}]: the article's names (from its English text, or its English headline for
    Chinese and Korean) with how many other articles have them, those with none left out."""
    from newsreader.library import index

    texts = [record.get("title") or "", *paragraphs] if lang == "en" else [_pivot(db_path, record["id"])]
    found = []
    with closing(index.connect(db_path)) as db:
        for name in names([t for t in texts if t]):
            ids = index.search_ids(db, name, index.search_words(name) if " " in name else [name.lower()])
            count = len([i for i in ids if i != record["id"]])
            if count:
                found.append({"name": name, "count": count})
    return found[:6]


# --- 差分 ----------------------------------------------------------------------------

_SPACE = re.compile(r"\s+")
#: Two sentences this alike (difflib's ratio) are the same sentence, reworded a little.
SAME_SENTENCE = 0.8


def _norm(text: str) -> str:
    return _SPACE.sub(" ", text).strip().lower()


def _sentences(paragraphs: list[str]) -> list[str]:
    return [s for p in paragraphs for s in (_norm(x) for x in sentences.split(p)) if len(s) > 8]


def _known_in(pool: list[str]):
    """A test: is a sentence in ``pool``, word for word or reworded a little."""
    exact = set(pool)

    def known(sentence: str) -> bool:
        if sentence in exact:
            return True
        matcher = difflib.SequenceMatcher(None, sentence, autojunk=False)
        for other in pool:
            if abs(len(other) - len(sentence)) > 0.4 * len(sentence):
                continue
            matcher.set_seq2(other)
            if matcher.real_quick_ratio() >= SAME_SENTENCE and matcher.ratio() >= SAME_SENTENCE:
                return True
        return False

    return known


def difference(current: list[str], earlier: list[str]) -> dict:
    """{"new": [paragraph indexes mostly new], "added": sentences new, "dropped": earlier sentences gone}."""
    before = _sentences(earlier)
    in_before = _known_in(before)
    new_paragraphs, added = [], 0
    for index, paragraph in enumerate(current):
        mine = [s for s in (_norm(x) for x in sentences.split(paragraph)) if len(s) > 8]
        fresh = [s for s in mine if not in_before(s)]
        added += len(fresh)
        if mine and len(fresh) * 2 >= len(mine):
            new_paragraphs.append(index)
    in_now = _known_in(_sentences(current))
    dropped = sum(1 for s in before if not in_now(s))
    return {"new": new_paragraphs, "added": added, "dropped": dropped}


def earlier_report(db_path: Path, record: dict, related: dict | None) -> dict | None:
    """The same outlet's latest article of the same news published before this one (the group, then the
    groups of the same matter), or None."""
    from newsreader.library import stories

    published = record.get("published") or ""
    if not related or not published:
        return None
    candidates = [m for m in related["members"] if m.get("source") == record.get("source")]
    if not candidates:
        for group in stories.arc(db_path, related["key"])[:6]:
            if group.get("current"):
                continue
            story = stories.get_story(db_path, group["key"])
            candidates += [m for m in (story or {}).get("members", []) if m.get("source") == record.get("source")]
    earlier = [m for m in candidates if m["id"] != record["id"] and (m.get("published") or "") < published]
    return max(earlier, key=lambda m: m.get("published") or "", default=None)


_CACHE: OrderedDict[tuple, object] = OrderedDict()
_LOCK = threading.Lock()


def kept(key: tuple, work):
    """``work()`` once per key (an article's id and file time): the article page asks again on every visit."""
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    value = work()
    with _LOCK:
        _CACHE[key] = value
        while len(_CACHE) > 500:
            _CACHE.popitem(last=False)
    return value
