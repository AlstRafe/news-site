"""The figures of a news text: how many died, were injured, were arrested … and shares, amounts, ages.

``facts_in`` reads English, ``native_facts`` the counts of people in Korean and Chinese as they are written: nothing is
translated. A wrong figure is worse than a missed one, so the words of a sentence are shared out between its numbers
("45車釀21傷" is 21 injured, not 45), what counts something else is left alone ("45 vehicles damaged", "on 12 December
killed 16"), and so is a count of a part ("including three children", "사망자 중 3명").
A figure is written in Japanese ("少なくとも 53人") and kept that way; ``say_fact`` says it in the page's language.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from itertools import pairwise

# ---- the words -----------------------------------------------------------------------------------

_SMALL = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
}
_VAGUE = {
    "a dozen": "十数",
    "dozens": "数十",
    "scores": "数十",
    "hundreds": "数百",
    "thousands": "数千",
    "tens of thousands": "数万",
    "hundreds of thousands": "数十万",
    "millions": "数百万",
}
_SCALE = {"thousand": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "trillion": 1e12, "tn": 1e12}
_QUALIFIERS = (
    ("at least", "少なくとも"),
    ("more than", "超"),
    ("over", "超"),
    ("nearly", "近く"),
    ("almost", "近く"),
    ("about", "約"),
    ("around", "約"),
    ("approximately", "約"),
    ("roughly", "約"),
    ("some", "約"),
    ("estimated", "約"),
    ("up to", "最大"),
    ("as many as", "最大"),
    ("fewer than", "未満"),
    ("less than", "未満"),
)
_CURRENCY_PREFIX = {
    "us$": "ドル",
    "nt$": "台湾ドル",
    "$": "ドル",
    "€": "ユーロ",
    "£": "ポンド",
    "¥": "円",
    "₩": "ウォン",
}
_CURRENCY_WORD = {
    "dollars": "ドル",
    "dollar": "ドル",
    "won": "ウォン",
    "yuan": "元",
    "yen": "円",
    "euros": "ユーロ",
    "euro": "ユーロ",
    "pounds": "ポンド",
    "rupees": "ルピー",
    "rubles": "ルーブル",
    "roubles": "ルーブル",
    "dinars": "ディナール",
    "pesos": "ペソ",
    "reais": "レアル",
    "shekels": "シェケル",
    "baht": "バーツ",
    "rupiah": "ルピア",
    "francs": "フラン",
    "hryvnias": "フリヴニャ",
    "ringgit": "リンギット",
}

#: kind -> (label, words that, near a number, say what is counted)
_KINDS = {
    "dead": (
        "死者",
        (
            "killed",
            "kills",
            "kill",
            "dead",
            "died",
            "die",
            "deaths",
            "death",
            "toll",
            "fatalities",
            "fatality",
            "lives",
            "bodies",
            "killing",
        ),
    ),
    "injured": ("負傷者", ("injured", "injures", "injuring", "wounded", "wounds", "wounding", "hurt", "injuries")),
    "missing": ("行方不明", ("missing",)),
    "detained": ("拘束・逮捕", ("arrested", "detained", "arrests", "detentions", "custody")),
    "displaced": ("避難", ("evacuated", "displaced", "evacuees", "homeless")),
}
_PEOPLE = (
    "people",
    "persons",
    "residents",
    "citizens",
    "soldiers",
    "troops",
    "protesters",
    "workers",
    "children",
    "students",
    "passengers",
    "civilians",
    "employees",
    "members",
    "voters",
    "nationals",
    "migrants",
    "patients",
    "staff",
    "police",
    "officers",
    "fighters",
    "hostages",
    "prisoners",
    "votes",
)
#: Counts of people that are compared between outlets (others are shown side by side only).
COMPARED = ("dead", "injured", "missing", "detained", "displaced")
LABELS = {kind: label for kind, (label, _) in _KINDS.items()} | {
    "percent": "割合",
    "money": "金額",
    "people": "人数",
    "age": "年齢",
}
ORDER = ("dead", "injured", "missing", "detained", "displaced", "people", "money", "percent", "age")

_NUMBER = re.compile(
    r"(?P<cur>US\$|NT\$|\$|€|£|¥|₩)?\s?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<scale>thousand|million|billion|trillion|bn|tn|m)\b)?"
    r"(?P<pct>\s?%|\s?percent\b|\s?per cent\b|\s?percentage points?\b|%p)?"
    r"(?P<yo>-year-old|\s?years? old)?",
    re.IGNORECASE,
)
_MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December|"
    "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec"
)
#: A day of the month ("12 December", "Dec 12"); "12 may have died" is not one, so the capital counts.
_DATE_AFTER = re.compile(rf"\s(?:{_MONTHS})\b")
_DATE_BEFORE = re.compile(rf"\b(?:{_MONTHS})\s$")
_ONES = "one|two|three|four|five|six|seven|eight|nine"
_WORDNUM = re.compile(
    r"\b(?P<word>" + "|".join(sorted([*_SMALL, *_VAGUE], key=len, reverse=True)) + r")"
    rf"(?:-(?P<ones>{_ONES}))?(?:\s(?P<scale>hundred|thousand|million|billion))?\b",
    re.IGNORECASE,
)
#: Any count, also a vague one: the words of a sentence are shared out between its counts.
_ANY_COUNT = re.compile(
    r"\d[\d,]*(?:\.\d+)?|\b(?:"
    + "|".join(sorted([*_SMALL, *_VAGUE, "many", "several"], key=len, reverse=True))
    + r")\b",
    re.IGNORECASE,
)
#: After these a number is a time, a distance, a date or one half of a word ("25-30km", "40-storey").
_MEASURE = re.compile(
    r"\s*(?:a\.m\.|p\.m\.|(?:am|pm|gmt|bst|kst|km|kg|cm|mm|ft|km/h|metres|meters|miles|kilomet(?:re|er)s|feet|acres"
    r"|hectares|tons|tonnes|degrees|years?|days?|weeks?|months?|nights?|hours?|minutes?|seconds?|times|percent)\b)"
    r"|[-–/]\w",
    re.IGNORECASE,
)
#: What a number counts when it does not count people ("45 vehicles damaged", "250 families evacuated").
_THINGS = frozenset(
    """vehicles vehicle cars car trucks buses bus lorries motorcycles trains planes plane aircraft jets helicopters
    ships ship boats boat vessels tankers drones drone missiles missile rockets bombs bomb shells bullets shots rounds
    strikes airstrikes raids attacks attack explosions blasts fires earthquakes storms incidents accidents cases
    homes houses buildings flats apartments households families shops businesses schools hospitals hotels churches
    mosques villages towns cities countries nations states provinces districts regions areas sites
    points seats goals games matches charges counts offences crimes pages bears dogs cats birds cattle cows sheep
    goats pigs chickens whales dolphins elephants animals sharks horses""".split()
)
#: The noun after a number stops at these.
_PAST_NOUN = frozenset(
    """in at on by from to for with after when while and or as who whom that which were was are is be been being have
    has had also more others""".split()
)
_PERSON = "man|woman|boy|girl|child|baby|driver|pilot|soldier|officer|guard|worker|journalist|teenager|student|teacher|doctor|civilian"
_PERSONS = frozenset([*_PEOPLE, *(f"{word}s" for word in _PERSON.split("|")), "men", "women", "babies", "adults"])
#: "bus drivers", "a hospital worker": the people of a thing.
_OF_A_THING = re.compile(
    rf"(?:{_PERSON})|\w+(?:ers?|ors?|ants?|ists?|ees?|men|women|children|patients|residents|staff)"
)
#: "died in one village", "one of the deadliest attacks": no count.
_ONE_PLACE = re.compile(
    rf"\b(in|at|on|from|of|near|across|inside|outside) one\b(?!\s+(?:[a-z]+\s+)?(?:person|{_PERSON}|death|fatality|injury)\b)",
    re.IGNORECASE,
)
#: "three Iranians and an Iraqi", "a woman and two children": neither number is the whole.
_AND_ONE_MORE = re.compile(
    rf"\s*(?:[\w’'-]+\s+){{1,3}}and\s+(?:an?|another)\s+(?:[a-z]+\s+)?(?:(?:{_PERSON})\b|[A-Z][a-z]+)(?P<then>(?:\W+\w+){{0,5}})"
)
_ONE_AND = re.compile(rf"\b(?:an?|another)\s+(?:[a-z]+\s+)?(?:(?:{_PERSON})|[A-Z][a-z]+)\s+and\s+$")
_AND = re.compile(r"\s*(?P<who>(?:[\w’'-]+\s+){1,3})and\s+(?:at least\s+|about\s+|another\s+)?$")
#: Counts of a part of the people ("12 people, including three children, were killed"), the old one of two ("rose from
#: 16 to 20"), and words about death that count nobody.
_PARTS = re.compile(
    r"\([^)]*\)|[,–—]?\s*\b(?:including|among them|among whom|most of them|many of them|some of them|of whom)\b"
    r"[^,;.–—]*(?:[,–—]|(?=[;.])|$)|\bfrom \d[\d,]*(?= to \d)"
    r"|\b(?:sentenced|put) to death\b|\bdeath (?:sentences?|penalty|row)\b|\bkill zones?\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“‘'(])|(?<=[.!?][\"”’'])\s+(?=[A-Z\"“‘'(])|\n+")
_YEAR = re.compile(r"^(19|20)\d\d$")


@dataclass
class Fact:
    kind: str
    value: float | None  # None: "dozens", "hundreds" …
    text: str  # as shown: "少なくとも 53人", "数十人", "1.9兆ドル"
    number: str  # the figure as written, for highlighting: "53", "1.9"
    sentence: str  # the sentence it came from
    qualifier: str = ""  # "少なくとも", "約", "超" …

    @property
    def reach(self) -> tuple[float, float]:
        """The figures it can stand for: "about 20", "more than 20" and "20여 명" do not contradict 21."""
        value = self.value or 0
        if self.qualifier in ("超", "余り"):
            digits = f"{value:.0f}"
            step = 10 ** (len(digits) - len(digits.rstrip("0")))  # 20 → 10, 1,800 → 100
            return value, value + min(step, max(9, value / 4))
        low, high = {"約": (0.9, 1.1), "近く": (0.9, 1), "未満": (0.8, 1)}.get(self.qualifier, (1, 1))
        return round(value * low, 1), round(value * high, 1)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text) if len(s.strip()) > 2]


def _qualifier(before: str) -> str:
    tail = before.lower().rstrip()
    for english, japanese in _QUALIFIERS:
        if tail.endswith(english):
            return japanese
    return ""


_KIND_OF_WORD = {word: kind for kind, (_, words) in _KINDS.items() for word in words}
WINDOW = 5
_COUNTING = "|".join(_KIND_OF_WORD)
#: "19 people and wounded more than 50": the last verb belongs to the number that follows it.
_HANDED_ON = re.compile(
    rf"\b(?:{_COUNTING})\s+(?:(?:at least|more than|over|about|around|approximately|roughly|nearly|almost|some|another"
    r"|up to|as many as|an estimated|fewer than|less than|a further|a|the)\s+)*$"
)
#: "two men killed a guard": the verb has an object of its own.
_OBJECT = re.compile(r"\s+(?:an?|the|his|her|their|its|him|them|people|civilians|someone)\b")
_CLAUSE = re.compile(r"\b(?:and|but|while|as|after|when|where)\b|[;,]")


def _counted(before: str, after: str, *, more: bool) -> str:
    """What happened to the people a number counts: the nearest counting word among the words that are its own
    ("killed 5 people and injured 20": 5 is dead, 20 injured), a word after winning a tie. ``before`` and
    ``after`` reach to the next number on either side; ``more``: there is one after it."""
    before, after = _CLAUSE.split(before.lower())[-1], after.lower()
    if re.match(r"\s*(?:[\w-]+\s+){0,3}(?:being |been )?treated for (?:[\w-]+\s+){0,4}injur", after):
        return "injured"
    if re.match(r"\s*(?:[,;:]|of (?:the|those|these|them|whom|its|his|her|their)\b)", after):
        after = ""  # "aged 21 and 23, died", "five of those who died"
    elif more:
        after = _HANDED_ON.sub("", after)
    best: tuple[float, str] | None = None
    for distance, word in enumerate(re.finditer(r"[a-z]+", after), start=1):
        kind = _KIND_OF_WORD.get(word[0]) if distance <= WINDOW else None
        if kind and not (
            word[0] in ("killing", "injuring", "wounding")  # an -ing verb counts the number after it
            or (word[0] in ("death", "lives") and distance > 1)  # "two men charged over the death of"
            or _OBJECT.match(after, word.end())
        ):
            best = (distance - 0.5, kind)
            break
    for distance, word in enumerate(reversed(re.findall(r"[a-z]+", before)[-WINDOW:]), start=1):
        if word in _KIND_OF_WORD and word not in ("death", "lives"):
            if best is None or distance < best[0]:
                best = (distance, _KIND_OF_WORD[word])
            break
    return best[1] if best else ""


def _of_things(after: str) -> bool:
    words = re.findall(r"[a-z]+", after.lower())[:5]
    for word, following in pairwise([*words, ""]):
        if word in _THINGS:
            return following in _THINGS or not _OF_A_THING.fullmatch(following)
        if word in _PEOPLE or word in _PAST_NOUN or word in _KIND_OF_WORD:
            return False
    return False


def _kind(before: str, after: str, *, more: bool, percent: bool = False, currency: str = "", age: bool = False) -> str:
    """What a number counts."""
    if age:
        return "age"
    if percent:
        return "percent"
    if currency:
        return "money"
    if _of_things(after):
        return ""
    kind = _counted(before, after, more=more)
    if kind == "dead" and re.match(r"\s*more\b", after, re.IGNORECASE):
        return ""  # "one more person has died": not how many
    if not kind and any(word in _PEOPLE for word in re.findall(r"[a-z]+", after.lower())[:2]):
        return "people"
    return kind


def _format(value: float) -> str:
    for size, suffix in ((1e12, "兆"), (1e8, "億"), (1e4, "万")):
        if value >= size:
            shown = value / size
            return (f"{shown:,.1f}".rstrip("0").rstrip(".")) + suffix
    return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}".rstrip("0").rstrip(".")


def _unit(kind: str) -> str:
    return "人" if kind in COMPARED or kind == "people" else ""


def _with_qualifier(shown: str, qualifier: str) -> str:
    """少なくとも 20人 / 約 200人 / 最大 5人, but 50人超 / 30人近く / 10人未満 / 20人余り."""
    if qualifier in ("少なくとも", "約", "最大"):
        return f"{qualifier} {shown}"
    return f"{shown}{qualifier}" if qualifier else shown


def _fact(kind: str, value: float | None, shown: str, qualifier: str, number: str) -> Fact:
    return Fact(kind, value, _with_qualifier(shown, qualifier), number, "", qualifier)


def _are_persons(words: str) -> bool:
    """ "soldiers", "Iranians", "young women": the noun of a count of people."""
    return any(
        word.lower() in _PERSONS or re.fullmatch(r"[A-Z][a-z]+s", word) for word in re.findall(r"[\w’'-]+", words)[:3]
    )


# ---- English -------------------------------------------------------------------------------------


@dataclass
class _Count:
    """A number in a sentence, and the figure it tells (None: it says nothing by itself)."""

    start: int
    end: int
    fact: Fact | None = None

    @property
    def of_people(self) -> bool:
        return self.fact is not None and self.fact.kind in COMPARED


def _own_words(sentence: str, spans: list[tuple[int, int]], start: int, end: int) -> dict:
    """The words between a number and its neighbours, as ``_kind`` wants them."""
    before = max((b for _, b in spans if b <= start), default=0)
    after = min((a for a, _ in spans if a >= end), default=None)
    return {"before": sentence[before:start], "after": sentence[end:after][:80], "more": after is not None}


def _is_age(match: re.Match, before: str, after: str) -> bool:
    """ "54-year-old", "aged 54", and "Rob Smith, 54, was arrested"."""
    if match["yo"] or re.search(r"\baged?(?:\s+(?:between|from|just))?\s*$", before, re.IGNORECASE):
        return True
    return bool(
        re.fullmatch(r"\d{1,3}", match["num"])
        and re.search(r"[A-Za-z][A-Za-z’'.-]*,\s*$", before)
        and re.match(r"\s*,", after)
    )


def _digits(sentence: str, spans: list[tuple[int, int]]) -> list[_Count]:
    """The numbers written in digits: "53", "1,700", "$1.4bn", "47%", "54-year-old"."""
    counts = []
    for match in _NUMBER.finditer(sentence):
        raw = match["num"]
        start, end = match.start("cur") if match["cur"] else match.start("num"), match.end()
        if start > 0 and (sentence[start - 1].isalnum() or sentence[start - 1] in ":/.,"):
            continue  # part of a word, a time or a date
        if end < len(sentence) and sentence[end].isalnum():
            continue  # "19th", "5G", "G7"
        before, after = sentence[:start], sentence[end : end + 60]
        if _MEASURE.match(after) or _DATE_AFTER.match(after) or _DATE_BEFORE.search(before):
            continue
        value = float(raw.replace(",", ""))
        plain = f"{value:g}"
        scale = (match["scale"] or "").lower()
        percent = (match["pct"] or "").lower()
        age = _is_age(match, before, after)
        currency = _CURRENCY_PREFIX.get((match["cur"] or "").lower(), "")
        word_currency = re.match(r"\s*(?:[A-Za-z]+\s)?(" + "|".join(_CURRENCY_WORD) + r")\b", after, re.IGNORECASE)
        if not currency and word_currency:
            currency = _CURRENCY_WORD.get(word_currency.group(1).lower(), "")
        if scale == "m" and not currency:
            scale = ""  # "5m" without money is more likely metres
        if _YEAR.match(raw) and not (scale or percent or currency or age):
            continue
        value *= _SCALE.get(scale, 1)
        kind = _kind(**_own_words(sentence, spans, start, end), percent=bool(percent), currency=currency, age=age)
        if not kind or (_unit(kind) and value != int(value)):
            counts.append(_Count(start, end))
            continue
        if percent:
            shown = plain + ("ポイント" if "point" in percent or percent == "%p" else "%")
        else:
            shown = _format(value) + (currency or ("歳" if age else _unit(kind)))
        counts.append(_Count(start, end, _fact(kind, value, shown, _qualifier(before), raw)))
    return counts


def _spelt(sentence: str, spans: list[tuple[int, int]]) -> list[_Count]:
    """The counts of people written in words: "seven", "twenty-five", "two hundred", "dozens"."""
    counts = []
    for match in _WORDNUM.finditer(sentence):
        word, start, end = match["word"].lower(), *match.span()
        before, after = sentence[:start], sentence[end : end + 60]
        if (
            _MEASURE.match(after)
            or before.endswith("-")
            or (word == "one" and re.search(r"\b(?:no|any|every|each|this|that|which)[ -]$", before, re.IGNORECASE))
        ):
            continue
        kind = _kind(**_own_words(sentence, spans, start, end))
        if not _unit(kind):
            counts.append(_Count(start, end))
            continue
        value = None
        if word in _SMALL:
            value = float(_SMALL[word] + _SMALL.get((match["ones"] or "").lower(), 0))
            value *= {"hundred": 100, **_SCALE}.get((match["scale"] or "").lower(), 1)
        shown = (_VAGUE.get(word) or _format(value or 0)) + _unit(kind)
        counts.append(_Count(start, end, _fact(kind, value, shown, _qualifier(before), match[0])))
    return counts


def _without_parts(sentence: str, counts: list[_Count]) -> list[Fact]:
    """The figures of a sentence but those of a list ("killed two soldiers and three civilians")."""
    parts: set[int] = set()
    for number, count in enumerate(counts):
        if count.of_people:
            one_more = _AND_ONE_MORE.match(sentence, count.end)
            own_verb = one_more and any(w in _KIND_OF_WORD for w in re.findall(r"[a-z]+", one_more["then"].lower()))
            if (one_more and not own_verb) or _ONE_AND.search(sentence[: count.start]):
                parts.add(number)
        if number + 1 < len(counts):
            other = counts[number + 1]
            joined = _AND.fullmatch(sentence[count.end : other.start])
            if joined and count.of_people != other.of_people:
                if _are_persons(joined["who"]) and _are_persons(sentence[other.end : other.end + 40]):
                    parts |= {number, number + 1}
    return [count.fact for number, count in enumerate(counts) if count.fact and number not in parts]


def facts_in(text: str) -> list[Fact]:
    """The figures of known kinds in an English text, in order."""
    found: list[Fact] = []
    for original in sentences(text):
        sentence = _ONE_PLACE.sub(r"\1 a", _PARTS.sub(" ", original))
        spans = [match.span() for match in _ANY_COUNT.finditer(sentence)]
        counts = sorted([*_digits(sentence, spans), *_spelt(sentence, spans)], key=lambda count: count.start)
        found += [replace(fact, sentence=original) for fact in _without_parts(sentence, counts)]
    return found


# ---- Korean and Chinese (D-65) --------------------------------------------------------------------
# Counts of people are written in a few fixed ways ("최소 53명이 숨졌다", "至少53人死亡",
# "4軍人罹難"), so they are read from the original text: no translation, no MT drift in numbers.

#: What happened to the people counted. The words that hold one of these and mean something else are left out:
#: 死傷 (dead and injured together), 死刑, 傷害罪, 경상북도, 체포영장 …
_NATIVE_KINDS = {
    "ko": {
        "dead": r"사망|숨지|숨졌|숨진|숨져|숨을 거|압사|익사|질식사|감전사|추락사|폭사|즉사|피살|사살|살해|전사|순직"
        r"|죽|목숨을? (?:잃|앗)|희생",
        "injured": r"부상|다치|다쳤|다쳐|다친|중경상|중상|경상(?!도|남|북|수지)",
        "missing": r"실종|행방불명|연락 ?두절",
        "detained": r"체포(?! ?영장)|구금|연행|구속(?! ?영장)|붙잡|검거",
        "displaced": r"대피|이재민|피란|피난",
    },
    "zh": {
        "dead": r"死亡|罹難|喪生|喪命|身亡|遇難|遇害|殞命|斃命|溺斃|擊斃|殉職|陣亡|不治|^命|死(?!傷|刑|守|角|忠|對頭)",
        "injured": r"受傷|輕重傷|重傷|輕傷|(?<!死)傷(?!害|心|感|亡|痕)",
        "missing": r"失蹤|下落不明|失聯",
        "detained": r"被捕|逮捕|拘留|拘捕|羈押|落網",
        "displaced": r"撤離|疏散|流離失所",
    },
}
_NATIVE_KIND = {
    lang: re.compile("|".join(f"(?P<{kind}>{words})" for kind, words in kinds.items()))
    for lang, kinds in _NATIVE_KINDS.items()
}
#: The same word in front of its count: "사망자는 19명으로", "死亡人數增至53人", "부상 3명".
_NATIVE_BEFORE = {
    "ko": re.compile(
        r"(?:(?P<dead>사망|숨진 (?:사람|이)|희생)|(?P<injured>부상|중상|경상|다친 사람)|(?P<missing>실종)"
        r"|(?P<detained>체포|구속|연행|검거)|(?P<displaced>대피|이재민))"
        r"(?:자|자들)?(?: ?(?:수|숫자))?(?:는|은|가|이|도|를|을|만)?\s*(?:모두|총|현재|현재까지|지금까지|최대|더해)?\s*$"
    ),
    "zh": re.compile(
        r"(?:(?P<dead>死亡|罹難|喪生|遇難|死)|(?P<injured>受傷|輕傷|重傷|傷)|(?P<missing>失蹤|失聯)|(?P<detained>逮捕|拘留|羈押)"
        r"|(?P<displaced>撤離|疏散))(?:者|人數|人口|總數|數)*(?:已|共|累計|從|由|自|原先的?|原本的?|先前的?|增加|上升|攀升|增|升"
        r"|至|到|為|是|達|有|約|[:：]|\s)*$"
    ),
}
_ZH_DIGITS = {"一": 1, "兩": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_KO_DIGITS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}
_NATIVE_COUNT = {
    "ko": re.compile(
        r"(?P<pre>최소|적어도|약)?\s*(?<![\d.])(?P<num>(?=\d)(?:\d[\d,.]*\s*만\s*)?(?:\d[\d,.]*\s*천\s*)?(?:\d[\d,.]*)?"
        r"|열?(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉)|열)\s*(?P<about>여)?\s*명(?!령|당|칭|예|단)"
        r"(?:\s*(?P<post>이상|이?\s*넘(?:는|게|어)?|가량|안팎))?"
    ),
    "zh": re.compile(
        r"(?P<pre>至少|最少|逾|超過|超|約|近)?\s*"
        r"(?<![\d.])(?P<num>(?=\d)(?:\d[\d,.]*\s*萬\s*)?(?:\d[\d,.]*\s*千\s*)?(?:\d[\d,.]*)?"
        r"|[二三四五六七八九]?十[一二三四五六七八九]?|[一兩二三四五六七八九])"
        r"\s*(?P<about>多|餘)?\s*(?P<who>名|人|位)?"
    ),
}
_NATIVE_VAGUE = {
    "ko": re.compile(r"(?P<word>수십|수백|수천|수만|수십만)\s*(?:여\s*)?명"),
    "zh": re.compile(r"(?P<word>數十|數百|數千|數萬|數十萬|上百|上千|上萬)\s*(?:名|人)"),
}
_NATIVE_VAGUE_SAID = {
    "수십": "数十",
    "수백": "数百",
    "수천": "数千",
    "수만": "数万",
    "수십만": "数十万",
    "數十": "数十",
    "數百": "数百",
    "數千": "数千",
    "數萬": "数万",
    "數十萬": "数十万",
    "上百": "百",
    "上千": "千",
    "上萬": "数万",
}
#: 3棟, 45車, 1倍: a Chinese number that counts something else, or is a time, a share, an amount.
_ZH_THINGS = re.compile(
    r"\s*(?:[年月日時點分秒天週周歲%％億元倍成度輛車台臺架艘機船棟戶間屋隻頭起次處件國家所座枚顆層樓級號屆場項份張塊噸斤克坪"
    r"州省縣市區鎮村校店彈]|個|公[里尺頃噸斤分]|美元|平方|世紀|小時|大)"
)
#: Before a count: it is a part of the people ("死者包括15名女性", "사망자 중 3명", "자국민 3명").
_NATIVE_PART = re.compile(r"其中|包括|包含|(?:중|가운데)(?:에는?)?\s*$|(?:국민|한국인|교민)\s*$")
#: 3名嫌犯涉殺死: the people counted did it.
_ZH_DOERS = re.compile(r"[涉嫌疑兇]")
_ZH_ORDER = re.compile(r"[數幾上第]$")
#: "3명은 병원으로": three of them.
_KO_OF_THEM = re.compile(r"\s*(?:은|는|도)\s")
#: Between two counts of a list, neither of which is the whole: "2명과 3명이 숨졌다", "2名警察、3名平民死亡".
_NATIVE_AND = {"ko": re.compile(r"과|와|,|\s*및"), "zh": re.compile(r"[^，。；…]{0,8}[、及和與]")}
#: Between the old figure and the new one.
_NATIVE_ROSE = re.compile(r"\s*(?:에서|增至|增加到|增加至|升至|上升至|攀升至|到|至)\s*")
_NATIVE_STOP = re.compile(r"[，、；。,…·]")
_NATIVE_SENTENCE = re.compile(r"(?<=[.!?。！？])\s*(?!\d)|\n+")
#: How far after a count its word may stand.
_NATIVE_WINDOW = {"ko": 14, "zh": 8}


def _native_value(raw: str) -> float:
    total, rest = 0.0, raw.replace(",", "").replace(" ", "")
    if not rest[0].isdigit():
        if "十" in rest:
            tens, ones = rest.split("十")
            return _ZH_DIGITS.get(tens, 1) * 10.0 + _ZH_DIGITS.get(ones, 0)
        if rest in _ZH_DIGITS:
            return float(_ZH_DIGITS[rest])
        return float(_KO_DIGITS.get(rest.removeprefix("열"), 0) + (10 if rest.startswith("열") else 0))
    for unit, size in (("만", 1e4), ("萬", 1e4), ("천", 1e3), ("千", 1e3)):
        if unit in rest:
            head, rest = rest.split(unit, 1)
            total += float(head.rstrip(".") or 0) * size
    return round(total + float(rest.rstrip(".") or 0), 2)


def _native_counts(sentence: str, lang: str) -> list[re.Match]:
    """Every count of people or things in a Korean or Chinese sentence, in order."""
    found = [
        match
        for match in _NATIVE_COUNT[lang].finditer(sentence)
        # a lone 一/三… is a word; 數十人 is "dozens" (below), 第三人 the third
        if lang == "ko"
        or match["num"][0].isdigit()
        or (match["who"] and not _ZH_ORDER.search(sentence[: match.start("num")]))
    ]
    return sorted([*found, *_NATIVE_VAGUE[lang].finditer(sentence)], key=lambda match: match.start())


def _native_qualifier(match: re.Match) -> str:
    before, after = match["pre"] or "", match.groupdict().get("post") or ""
    if before in ("최소", "적어도", "至少", "最少"):
        return "少なくとも"
    if before in ("逾", "超過", "超") or after == "이상" or "넘" in after:
        return "超"
    if before in ("약", "約") or after in ("가량", "안팎"):
        return "約"
    if match["about"]:
        return "余り"
    return "近く" if before == "近" else ""


def native_facts(text: str, lang: str) -> list[Fact]:
    """Counts of people (COMPARED kinds) in Korean ("ko") or Chinese ("zh") text. The words of a sentence are
    shared out between its counts from left to right: "3死5傷" is three dead and five injured."""
    if lang not in _NATIVE_COUNT:
        return []
    found: list[Fact] = []
    for original in (s.strip() for s in _NATIVE_SENTENCE.split(text) if s.strip()):
        sentence = re.sub(r"\([^)]*\)|（[^）]*）", "", original)
        counts = _native_counts(sentence, lang)
        free = 0  # where the words begin that no count has taken yet
        in_list, last = False, ""  # whether the count before begins a list; what it counts
        for number, match in enumerate(counts):
            start, end = match.span()
            until = counts[number + 1].start() if number + 1 < len(counts) else len(sentence)
            vague = "word" in match.groupdict()
            things = lang == "zh" and not vague and not match["who"] and bool(_ZH_THINGS.match(sentence, end))
            before = _NATIVE_STOP.split(sentence[free:start])[-1]
            after = _NATIVE_STOP.split(sentence[end:until])[0][: _NATIVE_WINDOW[lang]]
            told = _NATIVE_BEFORE[lang].search(before)
            kind, free = "", end
            if things:
                pass
            elif last and _NATIVE_ROSE.fullmatch(sentence[counts[number - 1].end() : start]):
                kind = last  # "9人增至19人", "16명에서 20명으로": the count is the new figure
                found.pop()
            elif told:
                kind = told.lastgroup or ""
            elif not in_list and not _NATIVE_PART.search(before) and not (lang == "ko" and _KO_OF_THEM.match(after)):
                seen = _NATIVE_KIND[lang].search(after)
                if seen and not (seen.lastgroup in ("dead", "injured") and _ZH_DOERS.search(after[: seen.start()])):
                    kind, free = seen.lastgroup or "", end + seen.end()
            in_list = not kind and not things and until < len(sentence)
            in_list = in_list and bool(_NATIVE_AND[lang].match(sentence[end:until]))
            last = kind
            if not kind:
                continue
            if vague:
                fact = _fact(kind, None, _NATIVE_VAGUE_SAID[match["word"]] + "人", "", match["word"])
            else:
                value = _native_value(match["num"])
                if value != int(value):
                    last = ""
                    continue
                fact = _fact(kind, value, _format(value) + "人", _native_qualifier(match), match["num"].strip())
            found.append(replace(fact, sentence=original))
    return found


# ---- a figure in the page's language --------------------------------------------------------------
# Facts are written once, in Japanese ("少なくとも 53人", "1.9兆ドル", "50人超"), and kept that way
# (facts_watch stores them); a page in another language says them in its own words.

_SAID = re.compile(
    r"^(?:(?P<pre>少なくとも|約|最大) )?(?:(?P<vague>数十万?|数百万?|数千|数万|十数|百|千)人|(?P<num>\d[\d,]*(?:\.\d+)?)"
    r"(?P<big>兆|億|万)?(?P<unit>ポイント|%|歳|人|[^\d\s超近未余]+)?)(?P<post>超|近く|未満|余り)?$"
)
_BIG = {"兆": 1e12, "億": 1e8, "万": 1e4}
_SAY = {  # lang -> what each Japanese piece is
    "ko": {
        "pre": {"少なくとも": "최소 {x}", "約": "약 {x}", "最大": "최대 {x}"},
        "post": {"超": "{x} 이상", "近く": "{x} 가까이", "未満": "{x} 미만", "余り": "{n}여 명"},
        "vague": {
            "数十": "수십 명",
            "数百": "수백 명",
            "数千": "수천 명",
            "数万": "수만 명",
            "数十万": "수십만 명",
            "数百万": "수백만 명",
            "十数": "십수 명",
            "百": "백여 명",
            "千": "천여 명",
        },
        "big": {"兆": "조", "億": "억", "万": "만"},
        "unit": {"人": "{x}명", "歳": "{x}세", "ポイント": "{x}%p", "%": "{x}%"},
        "money": {
            "ドル": "달러",
            "台湾ドル": "대만달러",
            "ユーロ": "유로",
            "ポンド": "파운드",
            "円": "엔",
            "ウォン": "원",
            "元": "위안",
            "ルピー": "루피",
            "ルーブル": "루블",
            "ディナール": "디나르",
            "ペソ": "페소",
            "レアル": "헤알",
            "シェケル": "셰켈",
            "バーツ": "바트",
            "ルピア": "루피아",
            "フラン": "프랑",
            "フリヴニャ": "흐리우냐",
            "リンギット": "링깃",
        },
    },
    "en-GB": {
        "pre": {"少なくとも": "at least {x}", "約": "about {x}", "最大": "up to {x}"},
        "post": {"超": "more than {x}", "近く": "nearly {x}", "未満": "fewer than {x}", "余り": "just over {x}"},
        "vague": {
            "数十": "dozens",
            "数百": "hundreds",
            "数千": "thousands",
            "数万": "tens of thousands",
            "数十万": "hundreds of thousands",
            "数百万": "millions",
            "十数": "a dozen or so",
            "百": "a hundred or so",
            "千": "a thousand or so",
        },
        "unit": {"人": "{x}", "歳": "aged {x}", "ポイント": "{x} points", "%": "{x}%"},
        "money": {
            "ドル": "${x}",
            "台湾ドル": "NT${x}",
            "ユーロ": "€{x}",
            "ポンド": "£{x}",
            "円": "¥{x}",
            "ウォン": "₩{x}",
            "元": "{x} yuan",
            "ルピー": "{x} rupees",
            "ルーブル": "{x} roubles",
            "ディナール": "{x} dinars",
            "ペソ": "{x} pesos",
            "レアル": "{x} reais",
            "シェケル": "{x} shekels",
            "バーツ": "{x} baht",
            "ルピア": "{x} rupiah",
            "フラン": "{x} francs",
            "フリヴニャ": "{x} hryvnias",
            "リンギット": "{x} ringgit",
        },
    },
    "zh-TW": {
        "pre": {"少なくとも": "至少{x}", "約": "約{x}", "最大": "最多{x}"},
        "post": {"超": "超過{x}", "近く": "近{x}", "未満": "不到{x}", "余り": "{n}多人"},
        "vague": {
            "数十": "數十人",
            "数百": "數百人",
            "数千": "數千人",
            "数万": "數萬人",
            "数十万": "數十萬人",
            "数百万": "數百萬人",
            "十数": "十多人",
            "百": "上百人",
            "千": "上千人",
        },
        "big": {"兆": "兆", "億": "億", "万": "萬"},
        "unit": {"人": "{x}人", "歳": "{x}歲", "ポイント": "{x}個百分點", "%": "{x}%"},
        "money": {
            "ドル": "美元",
            "台湾ドル": "新台幣",
            "ユーロ": "歐元",
            "ポンド": "英鎊",
            "円": "日圓",
            "ウォン": "韓元",
            "元": "人民幣",
            "ルピー": "盧比",
            "ルーブル": "盧布",
            "ディナール": "第納爾",
            "ペソ": "披索",
            "レアル": "雷亞爾",
            "シェケル": "謝克爾",
            "バーツ": "泰銖",
            "ルピア": "印尼盾",
            "フラン": "法郎",
            "フリヴニャ": "格里夫納",
            "リンギット": "令吉",
        },
    },
}


def _english_number(value: float) -> str:
    for size, word in ((1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
        if value >= size:
            return f"{value / size:,.2f}".rstrip("0").rstrip(".") + f" {word}"
    return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}".rstrip("0").rstrip(".")


def say_fact(text: str, lang: str) -> str:
    """A fact's figure ("少なくとも 53人", "1.9兆ドル", "50人超") as ``lang`` writes it ("최소 53명",
    "$1.9 trillion", "超過50人"); a figure written another way is shown as it is."""
    say = _SAY.get(lang)
    found = _SAID.match(text or "") if say else None
    if not found:
        return text
    number = ""
    if found["vague"]:
        shown = say["vague"][found["vague"]]
    else:
        unit = found["unit"] or ""
        if lang == "en-GB":
            number = _english_number(float(found["num"].replace(",", "")) * _BIG.get(found["big"] or "", 1))
        else:
            number = found["num"] + (say["big"][found["big"]] if found["big"] else "")
        if unit in say["unit"]:
            shown = say["unit"][unit].replace("{x}", number)
            if lang == "ko" and found["big"] and unit == "人":
                shown = f"{number} 명"  # 5만 명, but 53명
        elif unit in say["money"]:
            money = say["money"][unit]
            shown = (
                money.replace("{x}", number)
                if "{x}" in money
                else f"{number}{money}"
                if lang == "zh-TW"
                else f"{number} {money}"
            )
        elif not unit:
            shown = number
        else:
            return text
    if found["pre"]:
        shown = say["pre"][found["pre"]].replace("{x}", shown)
    if found["post"]:
        shown = say["post"][found["post"]].replace("{x}", shown).replace("{n}", number)
    return shown
