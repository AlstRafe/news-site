"""読み比べの「違いを見る」: what outlets report differently about the same news (D-56).

Pure functions over English text (an English outlet's own words, or other outlets' text
translated to English once and cached by the caller); nothing here translates or reads files.

1. Numbers (``facts``): figures in each article's headline and opening, sorted into kinds
   (死者, 負傷者, 行方不明, 拘束, 避難, 割合, 金額, 人数, 年齢). For counts of people
   (死者 … 避難) the outlets' figures are compared and a difference is flagged — the classic
   "BBC says 50 dead, Yonhap says at least 53" — with each report's time beside it, since a
   later report often carries an updated figure (``rises``: the count only went up).
   How the numbers are read: ``figures.py``. "About 20" does not contradict 21.
2. Quotes (``quote_groups``): the same statement as each outlet reported it.

How each outlet words its headlines is compared in the reader's language: ``wording.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations

from newsreader.library.figures import COMPARED, LABELS, ORDER, Fact, facts_in, native_facts, sentences
from newsreader.library.stories_core import _CANON, _STOP, _stem

# ---- numbers -----------------------------------------------------------------------------------

#: Figures this many times apart count different things ("19人" of a flood, "7万5800人" of twenty years of heat).
DISPUTE_TIMES = 100
#: Reports further apart than this are not called a disagreement (D-68).
DISPUTE_HOURS = 24
#: A larger figure this long after a smaller one is the count going up, not a disagreement (after "at least 16",
#: it is one at any time).
UPDATE_HOURS = 2
#: From the second paragraph on, sentences about other events or longer times: their figures are not this news's.
_ELSEWHERE = {
    "en": re.compile(
        r"\b(?:another|last (?:year|month|week)|earlier this|previous(?:ly)?|(?:days|weeks|months|years) (?:after|ago"
        r"|earlier|before)|(?:in|since) (?:19|20)\d\d|so far this year)\b",
        re.IGNORECASE,
    ),
    "ko": re.compile(r"지난해|작년|지난달|지난주|앞서|이전|년 전|달 전|올해|올 들어|지금까지|직전까지|(?:19|20)\d\d년"),
    "zh": re.compile(r"去年|上個?月|上週|先前|此前|年前|月前|以來|迄今|歷來|(?:19|20)\d\d年"),
}


def _moment(stamp: str) -> datetime | None:
    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    except TypeError, ValueError:
        return None


def _placed(text: str, lang: str) -> list[tuple[int, Fact]]:
    """The figures of an article, each with where it stands: 0 the headline (the last line of the text), 1 the
    first paragraph, 2 the second …"""
    lines = [line for line in text.split("\n") if line.strip()]
    read = facts_in if lang == "en" else lambda line: native_facts(line, lang)
    found = []
    for place, line in enumerate(lines[:-1], start=1):
        for fact in read(line):
            if place == 1 or not _ELSEWHERE[lang].search(fact.sentence):
                found.append((place, fact))
    return found + [(0, fact) for line in lines[-1:] for fact in read(line)]


def _own_figures(member: dict) -> dict[str, list[Fact]]:
    """{kind: the figures of one article, its answer first}. The headline and the first paragraph tell the news;
    later ones often count a part of it, or another event. "17人" and "少なくとも 17人" are one figure."""
    placed = _placed(member.get("english", ""), "en")
    if member.get("native") and member.get("lang") in _ELSEWHERE:
        # counts of people from the outlet's own Korean or Chinese text (D-65)
        placed = [item for item in placed if item[1].kind not in COMPARED] + _placed(member["native"], member["lang"])
    figures: dict[tuple[str, str], tuple[int, Fact]] = {}
    for place, fact in placed:
        key = (fact.kind, fact.text.replace(fact.qualifier, "").strip() if fact.qualifier else fact.text)
        first, kept = figures.get(key, (place, fact))
        figures[key] = (min(first, place), fact if fact.qualifier and not kept.qualifier else kept)

    def order(item: tuple[int, Fact]) -> tuple[float, float]:
        place, fact = item
        if fact.value is None:  # "dozens" in the headline, "at least 23" below it: 23
            return max(place, 1) + 0.5, 0
        return place, -fact.value

    by_kind: dict[str, list[Fact]] = {}
    for _place, fact in sorted(figures.values(), key=order):
        by_kind.setdefault(fact.kind, []).append(fact)
    return by_kind


def _disagree(a: Fact, b: Fact) -> bool:
    if max(a.value, b.value) >= DISPUTE_TIMES * max(1, min(a.value, b.value)):
        return False
    return a.reach[0] > b.reach[1] or b.reach[0] > a.reach[1]


def compare(members: list[dict]) -> list[dict]:
    """Group the facts of several articles by kind. ``members``: dicts with id, source, published,
    and ``english`` (opening, then the headline on the last line, in English) or ``native`` with ``lang``.
    Returns, in ORDER: ``[{"kind", "label", "compared", "differs", "rises", "rows": [{"id", "source", "published",
    "facts": [...]}]}]``, keeping only kinds that at least two outlets report. The first of a row's facts is the
    article's answer. ``differs``: two outlets give different figures; ``rises``: only because the later ones are
    larger, as a toll does while the news goes on."""
    per_kind: dict[str, list[tuple[dict, list[Fact]]]] = {}
    for member in members:
        for kind, facts in _own_figures(member).items():
            per_kind.setdefault(kind, []).append((member, facts))
    out = []
    for kind in ORDER:
        reports = sorted(per_kind.get(kind, []), key=lambda r: (r[0].get("published") or "", r[0]["id"]))
        if len({member.get("source") or "" for member, _ in reports}) < 2:
            continue
        # Two outlets whose reports came out within DISPUTE_HOURS of each other give different figures. Reports
        # days apart are more likely about another event.
        apart = []
        if kind in COMPARED:
            told = [
                (member.get("source"), _moment(member.get("published", "")), facts[0])
                for member, facts in reports
                if facts[0].value is not None
            ]
            told = [entry for entry in told if entry[1]]
            for (outlet, then, one), (other, later, two) in combinations(told, 2):
                hours = (later - then).total_seconds() / 3600
                if outlet != other and hours <= DISPUTE_HOURS and _disagree(one, two):
                    apart.append(two.value > one.value and (hours >= UPDATE_HOURS or one.qualifier == "少なくとも"))
        rows = [
            {
                "id": member["id"],
                "source": member.get("source") or "",
                "published": member.get("published", ""),
                "facts": [
                    {
                        "text": fact.text,
                        "value": fact.value,
                        "number": fact.number,
                        "sentence": fact.sentence,
                        "native": bool(member.get("native")) and kind in COMPARED,
                    }
                    for fact in facts
                ],
            }
            for member, facts in reports
        ]
        out.append(
            {
                "kind": kind,
                "label": LABELS[kind],
                "compared": kind in COMPARED,
                "differs": bool(apart),
                "rises": bool(apart) and all(apart),
                "rows": rows,
            }
        )
    return out


# ---- quotes ------------------------------------------------------------------------------------

_QUOTE = re.compile(r"[“\"]([^”\"]{12,400})[”\"]|‘([^’]{12,300})’")
_QUOTE_WORD = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_QUOTE_STOP = _STOP | frozenset("s us uk eu says said report reports reported amid".split())
QUOTE_MIN_WORDS = 4
QUOTE_SAME = 0.35  # word overlap (Jaccard of content words) for "the same statement"


@dataclass
class Quote:
    text: str  # the quoted words (English)
    sentence: str  # the English sentence around them


def quotes_in(text: str) -> list[Quote]:
    """Quoted statements (four words or more) in an English text, in order."""
    found = []
    for sentence in sentences(text):
        for match in _QUOTE.finditer(sentence):
            quoted = (match.group(1) or match.group(2) or "").strip(" ,.")
            if len(_QUOTE_WORD.findall(quoted)) >= QUOTE_MIN_WORDS:
                found.append(Quote(quoted, sentence))
    return found


def word_key(word: str) -> str:
    """An English word without its ending, one word for its synonyms: "kills", "killed", "deaths" → "dead"."""
    lowered = re.sub(r"'s?$", "", word.lower().replace("’", "'"))
    stem = _stem(_CANON.get(lowered, lowered))
    return _CANON.get(stem, stem)


def _content_words(text: str) -> set[str]:
    return {word_key(w) for w in _QUOTE_WORD.findall(text) if w.lower() not in _QUOTE_STOP and len(w) > 2}


def quote_groups(members: list[dict], limit: int = 8) -> list[dict]:
    """Quotes from the articles' English text, the same statement as reported by different
    outlets put together (most outlets first): [{"outlets", "quotes": [{"id", "source",
    "published", "text", "sentence"}]}]. ``members`` as for ``compare``."""
    items = []
    for member in members:
        seen: set[str] = set()
        for quote in quotes_in(member.get("english", "")):
            if quote.text in seen:
                continue
            seen.add(quote.text)
            items.append(
                {
                    "id": member["id"],
                    "source": member.get("source") or "",
                    "published": member.get("published", ""),
                    "text": quote.text,
                    "sentence": quote.sentence,
                    "words": _content_words(quote.text),
                }
            )
    groups: list[list[dict]] = []
    for item in items:
        best, best_score = None, 0.0
        for group in groups:
            score = max(
                len(item["words"] & other["words"]) / max(1, len(item["words"] | other["words"])) for other in group
            )
            if score > best_score:
                best, best_score = group, score
        if best is not None and best_score >= QUOTE_SAME:
            best.append(item)
        else:
            groups.append([item])
    out = []
    for group in groups:
        for item in group:
            item.pop("words", None)
        group.sort(key=lambda q: (q["published"] or "", q["id"]))
        out.append({"outlets": len({q["source"] for q in group}), "quotes": group})
    out.sort(key=lambda g: (-g["outlets"], -len(g["quotes"])))
    return out[:limit]


# ---- names -------------------------------------------------------------------------------------

_NAME_WORD = r"(?:[A-Z][a-zà-ÿ]+(?:[A-Z][A-Za-z]*)?(?:-[a-z]+)?|[A-Z]{2,}[a-z]*)"  # Zelensky, OpenAI, Jae-myung, NATO
#: "Iran-backed", "Saudi-led": the tail is no part of the name.
_ADJECTIVE_TAIL = re.compile(
    r"-(?:backed|led|based|made|born|owned|run|funded|linked|style|era|related|wide|bound|"
    r"controlled|allied|occupied|held|affiliated|aligned|friendly|majority|speaking)$"
)
_NAME = re.compile(rf"(?<![A-Za-z'’])({_NAME_WORD}(?:[ -]{_NAME_WORD}){{0,2}})")
_NOT_NAMES = frozenset(
    "The A An In On At For To Of And But Or As By With From After Before Over Under Into Amid Why How What Who When "
    "Where Which This That These Those It Its He She They We I You His Her Their Our My Your Is Are Was Were Be Will "
    "Would Could Can May Might Has Have Had Not No New More Most First Last Says Said Live Watch Photos Video Analysis "
    "Ex Former Ex-PM Mr Mrs Ms Dr President Prime Minister PM "
    "Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March April May June July August "
    "September October November December BBC Yonhap CNA AP AFP Reuters".split()
)


def names_in(pivot: str, with_initial: bool = False) -> list[str]:
    """Names in an English headline: runs of capitalised words ("Kim Jong Un", "Zelensky",
    "Lee Jae-myung", "OpenAI"), possessive dropped; "Iran-backed" gives Iran, "US-Japan" two names.
    A single capitalised first word is left out unless ``with_initial`` ("Missile strike…")."""
    found: list[str] = []

    def add(words: list[str]) -> None:
        words = [w for w in words if w not in _NOT_NAMES]
        name = re.sub(r"['’]s$", "", " ".join(words))
        if len(name) >= 3 and name not in found and name.lower() not in _STOP:
            found.append(name)

    for match in _NAME.finditer(pivot):
        if (
            match.start() == 0
            and " " not in match.group(1)
            and "-" not in match.group(1)
            and match.group(1)[1:].islower()
            and not with_initial
        ):
            continue  # "Missile strike…": capitalised because it starts the headline
        current: list[str] = []
        for token in match.group(1).split(" "):
            parts = re.split(r"-(?=[A-Z])", token)  # "US-Japan": two names
            for index, part in enumerate(parts):
                if index:
                    add(current)
                    current = []
                stripped = _ADJECTIVE_TAIL.sub("", part)
                current.append(stripped)
                if stripped != part:  # "Iran-backed Houthis": the name ends at the adjective
                    add(current)
                    current = []
        add(current)
    return found
