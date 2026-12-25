"""People, places and organisations in the four languages, and the ones the headlines name most.

A name written in one language is known in the others: countries from places.py, the rest from data/names.toml (the
table that also keeps the translated headlines right). The search looks for every form of it, and 「よく出た名前」 and
「この記事に出てくる名前」 say it in the reader's language.
"""

from __future__ import annotations

import functools
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from newsreader.library import places

TABLE = Path(__file__).parent / "data" / "names.toml"
_ORDER = ("en", "ja", "ko", "zh-hant")
#: English words that mean a name of the table.
_ALSO = {
    **{"European": "Europe", "African": "Africa", "Asian": "Asia", "Serbian": "Serbia", "Crimean": "Crimea"},
    **{"Lifeng": "He Lifeng", "Strait of Hormuz": "Hormuz", "Covid-19": "Covid"},
}
_PLAIN_LETTERS = str.maketrans("áàâäãåéèêëíìîïñóòôöõúùûüç", "aaaaaaeeeeiiiinooooouuuuc")


@dataclass(frozen=True)
class Name:
    en: str
    ja: str
    ko: str
    zh: str
    forms: tuple[str, ...]  # every way it is written
    pattern: str  # finds it in a text of any of the languages

    def said(self, target: str) -> str:
        return {"en": self.en, "ja": self.ja, "ko": self.ko, "zh-hant": self.zh}.get(target, "")


def plain(expression: str) -> str:
    """A word of the table without what may not stand beside it: "高通(?!膨|脹)" → "高通"."""
    out, depth, at = [], 0, 0
    while at < len(expression):
        if expression.startswith("(?", at) or (depth and expression[at] == "("):
            depth += 1
        elif depth and expression[at] == ")":
            depth -= 1
        elif not depth:
            out.append(expression[at])
        at += 1
    return "".join(out)


@functools.cache
def table() -> dict[str, dict]:
    return tomllib.loads(TABLE.read_text(encoding="utf-8"))


def in_taiwan(text: str) -> str:
    """A Chinese translation in the words of Taiwan: 「特朗普：導彈…」 → 「川普：飛彈…」. Done twice, it changes nothing more."""
    pattern, words = _taiwan()
    return pattern.sub(lambda found: words[found[0]], text)


@functools.cache
def _taiwan() -> tuple[re.Pattern, dict[str, str]]:
    words = table()["taiwan"]
    pattern = "|".join(sorted(words, key=lambda word: -len(plain(word))))
    return re.compile(pattern), {plain(word): said for word, said in words.items()}


def _rows():
    """(en, ja, ko, zh-hant, the expressions of the table that find it) for each line of the table that is a name
    (a term like "listed" has no capital in English)."""
    for section, language in (("english", "en"), ("zh-hant", "zh-hant"), ("ko", "ko")):
        others = [other for other in _ORDER if other != language]
        for expression, said in table()[section].items():
            row = dict(zip(others, said)) | {language: plain(expression)}
            row["en"] = row["en"].removeprefix("the ")
            if not row["en"][0].islower():
                yield (*(row[each] for each in _ORDER), expression if expression != row[language] else "")


@functools.cache
def _all() -> tuple[dict[str, Name], dict[str, Name]]:
    """Every name by what it is called in each language, and by the English words for it ("Chinese" is China)."""
    merged: dict[str, dict] = {}
    for row in places.COUNTRIES:  # found by its capital, its people, … too, but called by its names only
        merged[_key(row[2])] = {
            "said": (row[2], row[1], row[3], row[4]),
            "called": list(places.names_of(row[0])),
            "forms": list(places.words_of(row[2])),
            "found_by": [places.pattern_of(places.words_of(row[2]))],
        }
    for *said, expression in _rows():
        entry = merged.setdefault(_key(said[0]), {"said": tuple(said), "called": [], "forms": [], "found_by": []})
        new = [each for each in said if each not in entry["forms"] and each != plain(expression)]
        entry["found_by"] += [places.pattern(each) for each in new] + ([expression] if expression else [])
        entry["called"] += said
        entry["forms"] += said
    names: dict[str, Name] = {}
    english: dict[str, Name] = {}
    for key, entry in merged.items():
        found_by = sorted(dict.fromkeys(entry["found_by"]), key=lambda each: (-len(plain(each)), each))
        pattern = "|".join(f"(?:{each})" for each in found_by)
        english[key] = name = Name(*entry["said"], tuple(dict.fromkeys(entry["forms"])), pattern)
        for form in entry["called"]:
            names.setdefault(_key(form), name)
    for row in places.COUNTRIES:
        for word in row[5]:
            if word.isascii():
                english.setdefault(_key(word), english[_key(row[2])])
    english |= {_key(word): english[_key(means)] for word, means in _ALSO.items()}
    for short, full in table()["full"].items():
        for form in full:
            names.setdefault(_key(form), english[_key(short)])
    return names, english


def _key(text: str) -> str:
    return text.casefold().translate(_PLAIN_LETTERS)


def known(text: str) -> Name | None:
    """The name that is written ``text`` in one of the languages (a country, a person, a company, …)."""
    return _all()[0].get(_key(text))


def in_english(text: str) -> Name | None:
    """The name behind an English word: also "South Korean", "Houthis"."""
    key, english = _key(text), _all()[1]
    return english.get(key) or known(text) or (english.get(key[:-1]) if key.endswith("s") else None)


# ---- よく出た名前 -----------------------------------------------------------------------------

#: Korean and Chinese family names: alone they say nothing about who it is.
_FAMILY_NAMES = frozenset(
    "kim lee park choi jung jeong chung kang cho jo yoon yoo jang lim han shin seo kwon hwang ahn song hong chen lin "
    "huang chang wang liu tsai yang hsu cheng hsieh kuo".split()
)
#: Words of offices and headings that Korean and Chinese headlines in English write with a capital.
_OFFICES = frozenset(
    "advisor agency aiming aims association bureau center centre chairman chief commerce commission committee communications "
    "comprehensive council court department deputy director finance force foundation general group headquarters "
    "industries industry institute minister ministry office party president report reporter science secretary "
    "strait summary team university zone zones".split()
)
_LOWER_WORD = re.compile(r"(?<![A-Za-z'’-])[a-z][a-z'’-]+")


def ordinary(texts) -> set[str]:
    """The words written in small letters somewhere in these English texts: capitals at the start of a headline, or
    all over it ("Ministry", "Summary"), do not make them names."""
    return _OFFICES.union(*(_LOWER_WORD.findall(text) for text in texts))


def _names_in(raw: str, common: set[str], sure: set[str]) -> list[tuple[str, Name | None]]:
    """What a run of capitalised words names, as (English name, the Name when known): every known name in it, else
    what is left of it without the ordinary words at its ends when that is ``sure`` to be a name."""
    words, found, at = raw.split(), [], 0
    while at < len(words):
        size = next((n for n in range(len(words) - at, 0, -1) if in_english(" ".join(words[at : at + n]))), 0)
        if size:
            name = in_english(" ".join(words[at : at + size]))
            found.append((name.en, name))
        at += size or 1
    if found:
        return found

    def small(word: str) -> bool:
        word = word.casefold()
        return not common.isdisjoint((word, word + "s", word.removesuffix("s")))

    while words and small(words[0]):
        words.pop(0)
    while words and small(words[-1]):
        words.pop()
    rest = " ".join(words)
    if len(words) == 1 and (rest.casefold() in _FAMILY_NAMES or len(rest) < (3 if rest.isupper() else 4)):
        return []
    return [(rest, None)] if words and not sure.isdisjoint((rest.casefold(), raw.casefold())) else []


def most_named(items: list[dict], limit: int = 15, common: set[str] | None = None) -> list[dict]:
    """The names most outlets and headlines mention: [{"name": in English, "known": Name or None, "articles",
    "outlets"}]. ``items`` have "pivot" (the headline in English) and "source"; ``common``: ordinary words
    (``ordinary`` of more headlines than these)."""
    from newsreader.library.compare import names_in
    from newsreader.library.stories_core import is_title_case

    common = ordinary(item.get("pivot") or "" for item in items) if common is None else common
    # A name nobody knows counts when some headline has it in mid-sentence; a headline In Title Case says nothing.
    sure = {
        name.casefold()
        for item in items
        if not is_title_case(item.get("pivot") or "")
        for name in names_in(item.get("pivot") or "")
    }
    counts: dict[str, dict] = {}
    for item in items:
        seen: set[str] = set()
        for raw in names_in(item.get("pivot") or "", with_initial=True):
            for english, name in _names_in(raw, common, sure):
                key = english.casefold()
                if key in seen:
                    continue
                seen.add(key)
                entry = counts.setdefault(key, {"name": english, "known": name, "articles": 0, "outlets": set()})
                entry["articles"] += 1
                entry["outlets"].add(item.get("source") or "")
    out: list[dict] = []
    for entry in sorted(counts.values(), key=lambda e: (-len(e["outlets"]), -e["articles"], e["name"])):
        # a part of a longer name already listed ("Jong Un" in "Kim Jong Un") is left out
        if entry["articles"] < 2 or any(f" {entry['name']} " in f" {other['name']} " for other in out):
            continue
        out.append({**entry, "outlets": sorted(entry["outlets"])})
        if len(out) >= limit:
            break
    return out
