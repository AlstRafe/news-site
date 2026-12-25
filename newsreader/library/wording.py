"""読み比べ「言葉の違い」: how each outlet words the same news, all in one language.

``wording`` takes the headlines of a group in the reader's language (an outlet's own, or its translation) and marks in
each what no headline of another outlet says; the words every outlet uses are listed apart. The words stay in their
headline, so nobody has to guess what a lone word was about.

Japanese and Chinese are written without spaces and Korean joins its nouns at will, so there the comparison goes by
pairs of characters: 「半導体輸出規制」 beside 「半導体規制」 leaves 「輸出」. English words are compared by their stem.
A translated word can differ from its neighbour's only because the translation chose another; that is told on the page.
"""

from __future__ import annotations

import re
from itertools import groupby

from newsreader.library.compare import word_key
from newsreader.library.stories_core import _STOP

#: Headlines shown of one outlet, and words listed that every outlet uses.
HEADLINES = 4
SHARED = 6

#: What an outlet or its translation puts around a headline, 「（総合）」, "(Summary)", 「[속보]」: not about the news.
_LABEL = re.compile(
    r"[(（\[［【<〈]\s*(?:総合|종합|綜合|速報|속보|快訊|更新|업데이트|要約|요약|まとめ|独自|単独|단독|독자|獨家|写真|動画|影片|圖|影|포토|영상|\d보"
    r"|summary|comprehensive|roundup|breaking|update|exclusive|lead|photo|video|full)[^)）\]］】>〉]{0,12}[)）\]］】>〉]",
    re.IGNORECASE,
)
#: Numbers with what they count (31人, 6か月, 30萬人, 48시간): the figures have a comparison of their own.
_NUMBER = {
    "ja": re.compile(
        r"\d[\d.,]*\s*[百千万億兆]*\s*(?:(?:[かカヶ]?月|日|年|時間|分|秒|週|世紀)(?:間|目|後|前|ぶり)?|[かカヶ](?:国|所)|人(?:目|分|超)?"
        r"|名|件目?|回目?|隻|発|頭|匹|台|機|棟|戸|世帯|校|社|便|本|枚|円|元|倍|割|歳|位|点|度|階|票|議席|種|％|%|ドル|ウォン|ユーロ|トン|キロ)?"
    ),
    "zh": re.compile(
        r"(?:\d[\d.,]*\s*[百千萬億兆]*\s*|[一二兩三四五六七八九十]+(?=個月|小時|[人名位件天日年月週分秒次元台輛架艘枚起]))(?:個月|小時|公里|公尺|公噸|美元|週年|[人名位件天日年月週分秒次元台輛架艘枚發戶國州所家間棟歲倍度級噸班起場屆死傷])?"
    ),
    "ko": re.compile(
        r"\d[\d.,]*\s*[백천만억조]*\s*(?:개월|시간|달러|가구|포인트|명|건|일|년|월|분|초|개|대|척|발|국|원|배|살|세|위|도|층|톤|곳|차|번|회|㎞|km|%)?"
        r"(?:째|간|여|분)?(?:까지|부터|이후|이상|이하|으로|에서|로|이|가|은|는|을|를|에|의)?"
    ),
    "en": re.compile(r"\d[\d.,]*"),
}
#: A number with its unit, as the front page marks it beside the words; not one of a name (FP-7, 第3四半期, レオ14世),
#: and a lone digit only with a unit.
_UNIT = r"\s?(?:[%％兆億万萬억만조]+|[かカヵヶケ個]?月|개월|시간|時間|小時|년|월|분(?!기)|일|分|日|倍|배)[人名件社年位歳台隻명건대]?|[人名件社年位歳台隻명건대세곳종]"
_FIGURE = re.compile(rf"(?<![A-Za-z第제\d.,-])(?:\d[\d,.]*\d(?![世代])(?:{_UNIT})?|\d(?:{_UNIT}))")
_KANJI = r"\u4e00-\u9fff々〆"
#: A name or word in Latin letters ("Meta", "S&P", "Yes24").
_LATIN = r"[A-Za-z][A-Za-z0-9&’'.-]*[A-Za-z0-9]"
_WORDS = {
    "ja": re.compile(rf"[{_KANJI}]{{2,}}|[ァ-ヺー]{{2,}}|{_LATIN}"),
    "zh": re.compile(rf"[{_KANJI}]{{2,}}|{_LATIN}"),
    "ko": re.compile(rf"[가-힣]{{2,}}|{_LATIN}"),
    "en": re.compile(r"[A-Za-z][A-Za-z’'-]*[A-Za-z]"),
}
#: Korean particles and the endings of 하다/되다: "법안에" and "법안", "서명하겠다고" and "서명할" are one word.
_KO_ENDING = re.compile(
    r"(?:(?:하|되|시키|당하)(?:겠다고?|기로|는데?|고|며|자|지만|지|면서?|려|던|다)|(?:했|됐)(?:다고?|다는|던|으나|지만|으며)|한다고?|된다고?|할|한|해|했"
    r"|될|된|돼|됐|이라고|라고|라며|이라며|에서의|에서|에게|에는|으로의|으로|로의|부터|까지|보다|처럼|지만|(?<!스캔)들(?:이|을|은|의)?"
    r"|은|는|이|가|을|를|에|의|로|와|과|도|만|서|께)$"
)
#: The end of a Japanese verb after its kanji: 「相次」ぐ, 侵入「疑」い. (Not し, す, さ: 発射し, 拒否する, 悪用され stand alone.)
_OKURIGANA = re.compile(r"[いうえきぎくぐけげちつびぶべみむめりるれろわ]")
#: Chinese function words at the ends of what is left, and the words that begin or end with the same character.
_ZH_EDGES = "的與將會在為至對之已仍及也於了等並從由再又其該這是擬稱傳即就且而則因把被讓"
_ZH_KEEP = re.compile(
    r"^(?:將[領軍]|會[談議面晤長計]|在[野即場]|為[期何]|至[少今]|對[話手抗策立]|已故|因[應素]|由於|再生|其[他中]|是否|傳[出統聞]|就[業任職]|等[待級]"
    r"|仍[舊然]|並非|從業|被[告捕害]|讓步|稱霸|與會|及格|即[將時]|而且)"
    r"|(?:目的|參與|麻將|[工機社協員國大議聚年晚商學教宴]會|[成行認以作]為|[針反面應絕相]對|[至由對關位等]於|[除為]了|不再|[不但還就只或]是"
    r"|[宣名聲簡號]稱|之間)$"
)
#: Words that say nothing about how the news is told: titles, countries (「米議会」 and 「米国議会」 are one), fillers.
_PLAIN = {
    "ja": frozenset(
        "可能性 見通 今後 状況 結果 場合 理由 以上 以下 以来 関連 対象 予定 大統領 首相 総理 米国 中国 韓国 英国 日本 北朝鮮 一挙 解説 発表 最大 "
        "一部 依然 今年 来年 昨年 全体 主要 米大統領 当面 計画".split()
    ),
    "zh": frozenset(
        "可能 今後 目前 情況 結果 理由 以上 以下 以來 相關 對象 預計 一次看 後續發展一次看 表示 總統 總理 美國 中國 韓國 南韓 英國 日本 北韓 似乎 "
        "造成 將會 很快會 至少".split()
    ),
    "ko": frozenset(
        "가능성 전망 이후 상황 결과 경우 이유 이상 이하 관련 대상 예정 위해 위한 대한 대해 따라 통해 없이 있는 없는 있다 있어 것으로 보인다 밝혀 밝히자 "
        "밝혔다 대통령 총리 미국 중국 한국 영국 일본 북한 러우 전쟁 최소 최대 너무 한눈 향후 넘게 남아 받을 가운데 그대로 그대 전해져 같아 만난 "
        "이어지 좋다고 우리".split()
    ),
    "en": _STOP
    | frozenset(
        "s us uk eu u.s says said say saying claims report reports reported amid will he'll she'll they'll it'll we'll "
        "he's she's it's we're they're i'm i'll don't doesn't didn't won't can't isn't aren't wasn't too also just very "
        "more most least much many about after along another back been being both down during each even ever every from "
        "gets goes here into look like makes only onto other over some still such than that their them then there these "
        "they this those through under used uses using very what when where which while who whose why with without your "
        "appears faces first new one two three latest could would should may might must can near nearly likely until next "
        "right place time takes taking met held holds between against following further seven people president prime "
        "minister china chinese america american britain british japan japanese korea korean".split()
    ),
}


def _key(word: str) -> str:
    """An English word as it is compared, by its beginning: "extended" and "extension", "Zelensky" and "Zelenskyy" are
    the same word here."""
    return word_key(word)[:5]


def _core(word: str) -> str:
    """A Korean word without its particle or ending, if two syllables are left."""
    cut = _KO_ENDING.sub("", word)
    return cut if len(cut) >= 2 else word


def _words(text: str, lang: str) -> list[tuple[int, str]]:
    """The words of a headline with where they stand: no labels, no numbers with their unit."""
    for pattern in (_LABEL, _NUMBER[lang]):
        text = pattern.sub(lambda match: " " * len(match[0]), text)
    found = [(match.start(), match[0]) for match in _WORDS[lang].finditer(text)]
    return [(at, _core(word)) for at, word in found] if lang == "ko" else found


def _by_pairs(word: str, lang: str) -> bool:
    return lang != "en" and not word[0].isascii() and not re.match(r"[ァ-ヺー]", word)


def _searchable(texts: list[str], lang: str, *, spaces: bool = False) -> str:
    if lang == "en":
        return "".join(f" {_key(word)} " for text in texts for _, word in _words(text, lang))
    joined = "\n".join(texts).casefold()
    if lang == "zh":
        joined += joined.replace("耶誕", "聖誕").replace("聖誕", "耶誕")  # Christmas either way
    return re.sub(r"[ \u00a0]", "", joined) if lang == "ko" and not spaces else joined  # "수출 통제", "수출통제"


def _has(others: str, word: str, lang: str) -> bool:
    return (f" {_key(word)} " if lang == "en" else word.casefold()) in others


def _plain(word: str, lang: str) -> bool:
    if lang == "en":
        lowered = word.lower().replace("’", "'")
        return len(word) < 3 or lowered in _PLAIN["en"] or re.sub(r"'s$", "", lowered) in _PLAIN["en"]
    return word in _PLAIN[lang]


def _tidy(text: str, start: int, end: int, lang: str) -> tuple[int, int]:
    """The ends of a stretch put where a word ends."""
    if lang == "ja" and end < len(text) and _OKURIGANA.match(text[end]):
        return (start, end + 1) if end - start == 2 else (start, end - 1)
    if lang == "zh":
        while end - start > 2 and text[start] in _ZH_EDGES and not _ZH_KEEP.match(text[start:end]):
            start += 1
        while end - start > 2 and text[end - 1] in _ZH_EDGES and not _ZH_KEEP.search(text[start:end]):
            end -= 1
    return start, end


def _own(text: str, lang: str, others: str) -> list[tuple[int, int]]:
    """Where a headline says what ``others`` (the headlines of the other outlets) do not."""
    found: list[tuple[int, int]] = []
    for at, word in _words(text, lang):
        if not _by_pairs(word, lang):
            if not _plain(word, lang) and not _has(others, word, lang):
                found.append((at, at + len(word)))
            continue
        known = [word[i : i + 2] in others for i in range(len(word) - 1)]
        alone = [not (a or b) for a, b in zip([False, *known], [*known, False], strict=True)]
        for is_own, run in groupby(alone):
            length = len(list(run))
            start, end = _tidy(text, at, at + length, lang) if is_own and length >= 2 else (at, at)
            if end - start >= 2 and not _plain(text[start:end], lang):
                found.append((start, end))
            at += length
    # one name in two scripts or two words is one mark: 「ナスダック先物」, "White House"
    joined: list[tuple[int, int]] = []
    for start, end in found:
        if joined and (text[joined[-1][1] : start] == "" or (text[joined[-1][1] : start] == " " and lang == "en")):
            joined[-1] = (joined[-1][0], end)
        else:
            joined.append((start, end))
    return joined


def _common(text: str, at: int, word: str, lang: str, everywhere: list[str]) -> list[str]:
    """What every outlet has of a word: from its beginning, or (but for Korean, where that is a particle) to its end."""
    if not _by_pairs(word, lang):
        said = re.sub(r"['’]s$", "", word)
        return [said] if all(_has(other, word, lang) for other in everywhere) else []
    size = len(word)
    spans = [(0, n) for n in range(2, size + 1)] + [(size - n, size) for n in range(2, size) if lang != "ko"]
    spans = [(a, b) for a, b in spans if all(word[a:b] in other for other in everywhere)]
    longest = [(a, b) for a, b in spans if not any((c, d) != (a, b) and c <= a and b <= d for c, d in spans)]
    found = [_tidy(text, at + a, at + b, lang) if b == size or lang == "zh" else (at + a, at + b) for a, b in longest]
    return [text[a:b] for a, b in found if b - a >= 2]


def _shared(texts: dict[str, list[str]], lang: str) -> list[str]:
    """The words that every outlet's headlines have, the most frequent first."""
    everywhere = [_searchable(said, lang, spaces=True) for said in texts.values()]
    seen: dict[str, list] = {}
    for text in (text for said in texts.values() for text in said):
        for at, word in _words(text, lang):
            for part in _common(text, at, word, lang, everywhere):
                if not _plain(part, lang):
                    entry = seen.setdefault(_key(part) if lang == "en" else part.casefold(), [0, part])
                    entry[0] += 1
                    if part[0].islower():  # an English word as it is written inside a sentence
                        entry[1] = min(entry[1], part, key=lambda form: (form[0].isupper(), len(form)))
    ranked = sorted(seen, key=lambda name: -seen[name][0])
    return [seen[name][1] for name in ranked if not any(name != other and name in other for other in ranked)][:SHARED]


def only_here(texts: list[str], lang: str, most: int = 2) -> list[list[tuple[int, int]]]:
    """For one headline of each outlet, all in ``lang``: at most ``most`` places in each where it says what no other
    does, its figures first, then its longest words."""
    out = []
    texts = [_LABEL.sub(lambda label: " " * len(label[0]), text) for text in texts]
    for i, text in enumerate(texts):
        others = [other for j, other in enumerate(texts) if j != i and other]
        told = {_digits(figure[0]) for other in others for figure in _FIGURE.finditer(other)}
        figures = [found.span() for found in _FIGURE.finditer(text) if _digits(found[0]) not in told]
        words = sorted(_own(text, lang, _searchable(others, lang)), key=lambda place: place[0] - place[1])
        words = [(a, b) for a, b in words if not any(a < d and c < b for c, d in figures)]
        out.append([*figures, *words][:most] if others else [])
    return out


def _digits(figure: str) -> str:
    return re.sub(r"[^\d.]", "", figure)


def wording(members: list[dict], lang: str) -> dict:
    """``members``: ``[{"id", "source", "published", "text"}]``, each headline in ``lang`` ("ja", "zh", "ko" or "en").
    ``{"shared": [words of every outlet], "outlets": [{"source", "headlines": [{"id", "published", "text", "own":
    [(from, to), …]}]}]}``, an outlet's newest headlines first; empty with fewer than two outlets."""
    by_outlet: dict[str, list[dict]] = {}
    for member in sorted(members, key=lambda m: (m["published"] or "", m["id"]), reverse=True):
        if member["text"].strip():
            by_outlet.setdefault(member["source"], []).append(member)
    if len(by_outlet) < 2:
        return {"shared": [], "outlets": []}
    texts = {source: [member["text"] for member in found] for source, found in by_outlet.items()}
    outlets = []
    for source, found in by_outlet.items():
        others = _searchable([text for other, said in texts.items() if other != source for text in said], lang)
        headlines = [
            {key: member[key] for key in ("id", "published", "text")} | {"own": _own(member["text"], lang, others)}
            for member in found[:HEADLINES]
        ]
        outlets.append({"source": source, "headlines": headlines})
    return {"shared": _shared(texts, lang), "outlets": outlets}
