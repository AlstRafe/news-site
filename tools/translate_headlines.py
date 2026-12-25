"""Translate the site's headlines and openings with an open model (GitHub Actions, headlines.yml).

    python tools/translate_headlines.py missing  --list URL --state DIR
    python tools/translate_headlines.py run      --list URL --state DIR --server URL [--seconds N] [--publish CMD]

``--list`` is the site's ``/api/headlines`` (or a file): the texts it shows, newest first. ``--state`` holds
``headlines.json.gz`` / ``recent.json.gz`` as published before; ``run`` adds what is missing, writes both files
every few minutes and runs ``--publish`` after each write. The model is a llama.cpp server with Hy-MT3.

A small model gets three things wrong that a reader must not see: large numbers ("7.1억명" became 7.1 billion),
Korean headlines' one-letter names (美, 北), and names it does not know (好市多, Costco, became Walmart). So numbers are
written in the reader's units, the letters spelled out and the names of ``names.toml`` put in the reader's
language before the text is sent, and an answer is kept only if it passes ``fits``. What an earlier version of these
rules let through is translated again (``right``). Japanese ones are put into the form papers print headlines in
here (``finish``), and the words of their long phrases found for the line breaks (``long_phrases``): the dictionary
that takes would fill a third of the server's memory.
"""

from __future__ import annotations

import argparse
import functools
import gzip
import json
import re
import shlex
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from newsreader.library import names as known_names
from newsreader.services import ja_polish
from newsreader.services.headlines import EVERYTHING, KEEP_SECONDS, RECENT, TARGETS, key
from newsreader.services.translation import finished

MODEL = "Hy-MT3-7B Q4_K_M"
LANGUAGE = {"en": "English", "ja": "Japanese", "ko": "Korean", "zh-hant": "Traditional Chinese"}
PROMPT = (
    "Translate the following {what} into {language}. Note that you should only output the translated result "
    "without any additional explanation:\n\n{text}"
)
WHAT = {"title": "news headline", "lead": "news text"}
WORKERS = 4
RECENT_DAYS = 3
#: How often the list is read again and the files are written while a run goes on.
REFRESH = 600

# ---- before: the source text ----------------------------------------------------------

_KO_WORDS = {
    "국힘": "국민의힘",
    "개보위": "개인정보보호위원회",
    "중기부": "중소벤처기업부",
    "과기부": "과학기술정보통신부",
    "방미통위": "방송미디어통신위원회",
    "노조": "노동조합",
    "우크라": "우크라이나",
    "우크라산": "우크라이나산",
}
_KO_ALONE = {
    **{
        "美": "미국",
        "日": "일본",
        "中": "중국",
        "北": "북한",
        "韓": "한국",
        "英": "영국",
        "獨": "독일",
        "佛": "프랑스",
    },
    **{
        "露": "러시아",
        "與": "여당",
        "野": "야당",
        "檢": "검찰",
        "靑": "청와대",
        "軍": "군",
        "女": "여성",
        "男": "남성",
    },
}
_KO_JOINED = {
    "美": "미",
    "日": "일",
    "中": "중",
    "北": "북",
    "韓": "한",
    "英": "영",
    "獨": "독",
    "佛": "불",
    "露": "러",
}
_KO_JOINED |= {"與": "여", "野": "야"}
_HAN = re.compile(r"[\u4e00-\u9fff\uf900-\ufaff]+")
_SYLLABLE = re.compile(r"[\uac00-\ud7a3]")
#: Particles that follow a name directly; before anything else a spelled-out name needs a space.
_PARTICLES = "의이가은는을를에와과도로서군산발"


def spell_out(text: str) -> str:
    """A Korean headline with its abbreviations written in full (美 → 미국, 韓美 → 한미)."""
    for short, full in _KO_WORDS.items():
        text = re.sub(rf"(?<![\uac00-\ud7a3]){short}(?![\uac00-\ud7a3])", full, text)

    def said(match: re.Match) -> str:
        letters = match.group()
        if len(letters) > 1:
            known = all(letter in _KO_JOINED for letter in letters)
            return "".join(_KO_JOINED[letter] for letter in letters) if known else letters
        full = _KO_ALONE.get(letters)
        if full is None:
            return letters
        after = text[match.end() : match.end() + 1]
        return full + (" " if _SYLLABLE.match(after) and after not in _PARTICLES else "")

    return _HAN.sub(said, text)


_VALUE = {"조": 10**12, "兆": 10**12, "억": 10**8, "億": 10**8, "亿": 10**8, "만": 10**4, "萬": 10**4, "万": 10**4}
_SMALL = ((10**3, "천千"), (10**2, "백百"), (10, "십十"))
#: Up to 9,999 as it is written before 억 or 만, or alone: "7.1", "4,300", "2천339", "3천5백".
_COUNT = (
    r"\d+\s?[천千](?:\s?\d\s?[백百])?(?:\s?\d\s?[십十])?(?:\d{1,3})?"
    r"|\d+\s?[백百](?:\s?\d\s?[십十])?(?:\d{1,2})?|\d[\d,]*(?:\.\d+)?"
)
_PART = re.compile(rf"({_COUNT})\s?([조兆억億亿만萬万])")
_ASIAN = re.compile(
    rf"{_PART.pattern}(?:,?\s?{_PART.pattern})*(?:(?<=[만萬万])\s?(?:\d+[천千]\d{{0,3}}|\d{{1,4}}(?![\d.,]*[천千조兆억億亿만萬万])))?"
    rf"|\d+\s?[천千](?:\s?\d\s?[백百])?(?:\d{{1,3}})?|\d+\s?[백百](?=\s?[명원개여건곳個名人元])"
)


def _count(text: str) -> float:
    """ "2천339" → 2339, "7.1" → 7.1."""
    total = 0.0
    for size, letters in _SMALL:
        if found := re.match(rf"(\d+)\s?[{letters}]\s?", text):
            total += int(found.group(1)) * size
            text = text[found.end() :]
    return total + float(text.replace(",", "") or 0)


_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_WESTERN = re.compile(rf"({_NUMBER})\s?(trillion|tn|billion|bn|million|mn|m|thousand|k)\b", re.I)
_WEST_VALUE = {"trillion": 10**12, "tn": 10**12, "billion": 10**9, "bn": 10**9, "million": 10**6, "mn": 10**6}
_WEST_VALUE |= {"m": 10**6, "thousand": 10**3, "k": 10**3}
_FEW = {"半": 0.5, "一": 1, "兩": 2, "三": 3, "四": 4}
_POINTS = {"en": " percentage points", "ja": "ポイント", "ko": "%포인트"}
_UNITS = {"ja": "兆億万", "zh-hant": "兆億萬", "ko": "조억만"}


def _plain(number: float) -> str:
    return f"{number:,.3f}".rstrip("0").rstrip(".") if number % 1 else f"{int(number):,}"


def amount(value: int, target: str) -> str:
    """``value`` as a newspaper of the target language prints it."""
    if target == "en":
        for size, word in ((10**12, "trillion"), (10**9, "billion"), (10**6, "million")):
            if value >= size:
                return f"{_plain(round(value / size, 3))} {word}"
        return f"{value:,}"
    out, rest = "", value
    for size, unit in zip((10**12, 10**8, 10**4), _UNITS[target]):
        count, rest = divmod(rest, size)
        out += f"{count}{unit}" if count else ""
    return out + (str(rest) if rest or not out else "")


def write_amounts(text: str, language: str, target: str) -> str:
    """Large numbers in the target language's own units, so that the model only copies them."""

    def asian(match: re.Match) -> str:
        found, scales, total, end = match.group(), [], 0.0, 0
        for part in _PART.finditer(found):
            scales.append(_VALUE[part.group(2)])
            total += _count(part.group(1)) * scales[-1]
            end = part.end()
        if scales != sorted(set(scales), reverse=True):  # not one number ("4만 5천 1만")
            return found
        return amount(round(total + _count(found[end:].strip())), target)

    def western(match: re.Match) -> str:
        number, unit = match.group(1), match.group(2).lower()
        # "5m" may be metres: only after a currency, or written out
        if unit in ("m", "k") and text[: match.start()][-1:] not in tuple("$£€¥"):
            return match.group()
        return amount(round(float(number.replace(",", "")) * _WEST_VALUE[unit]), target)

    if language == "en":
        return _WESTERN.sub(western, text)
    if language == "zh-hant" and re.search("息|利率|補貼", text):  # 1碼 = a quarter of a point of interest
        points = lambda match: f"{(_FEW.get(match[1]) or int(match[1])) / 4:g}{_POINTS[target]}"
        text = re.sub(r"(?<![\d前後末])([1-9]|[半一兩三四])碼", points, text)
    return _ASIAN.sub(asian, text)


_PROVINCES = {
    **{"경기": "京畿道", "강원": "江原道", "충북": "忠清北道", "충남": "忠清南道", "전북": "全羅北道"},
    **{"전남": "全羅南道", "경북": "慶尚北道", "경남": "慶尚南道"},
}
#: The characters of Korean place names that Japanese writes in its own form.
_JAPANESE = str.maketrans("橫鐵靈龜榮寶禮濟營晉餘實歸德雞", "横鉄霊亀栄宝礼済営晋余実帰徳鶏")


@functools.cache
def _names(language: str, target: str) -> tuple[re.Pattern, list[str]] | None:
    """One pattern with a group for every name of ``names.toml``, and what each is in ``target``."""
    table = known_names.table().get(language)
    if not table:
        return None
    column = [other for other in TARGETS if other != language].index(target)
    words = sorted(table, key=lambda word: (-len(known_names.plain(word)), word))
    start = "(?<![가-힣])" if language == "ko" else ""
    return re.compile(start + "(?:" + "|".join(f"({word})" for word in words) + ")"), [
        table[word][column] for word in words
    ]


@functools.cache
def _places() -> tuple[re.Pattern, dict[str, str]]:
    table = known_names.table()["places"]
    names = "|".join(sorted(table, key=len, reverse=True))
    provinces = "|".join(_PROVINCES)
    return re.compile(
        rf"(?<![가-힣])(?:({provinces}) ({names})(?![가-힣]{{2}})|({names})(시|군)(?![키켜작즌간절대스]))"
    ), table


def name_names(text: str, language: str, target: str) -> tuple[str, list[str]]:
    """The text with the names the model does not know in the reader's language, and those names."""
    said: list[str] = []
    if language == "ko" and target in ("ja", "zh-hant"):
        pattern, table = _places()

        def place(match: re.Match) -> str:
            province, after, alone, kind = match.groups()
            name = table[after or alone]
            if target == "ja":
                name = name.translate(_JAPANESE)
            said.append(name)
            if province:
                return f"{_PROVINCES[province]} {name}"
            holder = text[match.end() : match.end() + 1]  # 시장 (mayor) and 군수 stay for the model
            return name + (kind if holder in ("장", "수") else {"시": "市", "군": "郡"}[kind])

        text = pattern.sub(place, text)
    if found := _names(language, target):
        pattern, names = found

        def name(match: re.Match) -> str:
            said.append(names[match.lastindex - 1])
            return said[-1]

        text = pattern.sub(name, text)
    return text, said


def prepare(text: str, language: str, target: str) -> tuple[str, list[str]]:
    """What is sent to the model, and the names its answer should have."""
    text, names = name_names(spell_out(text) if language == "ko" else text, language, target)
    if language == "zh-hant" and target == "ko":  # the two halves of a headline, as Korean papers part them
        text = re.sub(r"\s*\u3000\s*|\s{2,}", "…", text)
    return write_amounts(text, language, target), names


# ---- after: the answer ----------------------------------------------------------------

_HANGUL, _KANA, _HANZI = re.compile(r"[가-힣]"), re.compile(r"[ぁ-ヿ]"), re.compile(r"[\u4e00-\u9fff]")
_DIGITS = re.compile(r"\d+(?:[.,]\d+)*")


def _numbers(text: str) -> set[str]:
    return {
        found.replace(",", "")
        for found in _DIGITS.findall(text.translate(str.maketrans("０１２３４５６７８９", "0123456789")))
    }


def _in_big5(said: str, prepared: str) -> bool:
    """Whether every Chinese character is one Taiwan's Big5 has (a simplified one, 「进行中」, is not) or one
    of the source's."""
    try:
        "".join(c for c in _HANZI.findall(said) if c not in prepared).encode("cp950")
    except UnicodeEncodeError:
        return False
    return True


def fits(prepared: str, said: str, language: str, target: str) -> bool:
    """Whether an answer may be shown: in the right script, of a likely length, with every number kept.
    Numbers up to 12 may be written as words ("1심" → "first trial")."""
    if not said or len(said) > 4 * len(prepared) + 60:
        return False
    hangul, kana, hanzi = (bool(script.search(said)) for script in (_HANGUL, _KANA, _HANZI))
    letters = re.search(r"[^\W\d_]", prepared)
    if target == "en" and (hangul or kana or hanzi):
        return False
    if target == "ko" and letters and not hangul:
        return False
    if target == "ja" and (hangul or (letters and not (kana or hanzi))):
        return False
    if target == "zh-hant" and (hangul or kana or (letters and not hanzi) or not _in_big5(said, prepared)):
        return False
    missing = _numbers(prepared) - _numbers(said)
    return not any("." in number or int(number) > 12 for number in missing)


def _plain_letters(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


def has_names(said: str, names: list[str]) -> bool:
    said = _plain_letters(said)
    return all(_plain_letters(name) in said for name in names)


def right(text: str, language: str, target: str, said: str) -> bool:
    """Whether a translation made before passes the rules of today."""
    prepared, names = prepare(text, language, target)
    return fits(prepared, said, language, target) and has_names(said, names)


def tidy(said: str, source: str) -> str:
    """The answer on one line, without quotation marks of its own; "" when it goes on about itself after an empty
    line (a note, another version)."""
    if re.search(r"\n\s*\n", said.strip()) and "\n" not in source.strip():
        return ""
    said = " ".join(said.split())
    for left, right in (('"', '"'), ("“", "”"), ("「", "」"), ("『", "』")):
        # quotation marks around the whole answer that the source does not have
        if said.startswith(left) and said.endswith(right) and said.count(left) == (2 if left == right else 1):
            if source.strip()[:1] not in "\"“”'‘「『《〈":
                said = said[1:-1].strip()
    return said


# ---- the model ------------------------------------------------------------------------


class Server:
    """A llama.cpp server (OpenAI-style chat completions)."""

    def __init__(self, url: str):
        self.url = url.rstrip("/") + "/v1/chat/completions"

    def say(self, prompt: str, attempt: int) -> str:
        body = {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.7 if attempt else 0,
            "top_p": 0.6,
            "top_k": 20,
            "repeat_penalty": 1.05,
            "seed": 7 + attempt,
            "max_tokens": 700,
            "cache_prompt": True,
        }
        request = urllib.request.Request(
            self.url, json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=600) as response:
            return json.load(response)["choices"][0]["message"]["content"]


ATTEMPTS = 3


def translate(server, kind: str, text: str, language: str, target: str, english: str = "") -> str:
    """The translation, or "" when no attempt gave one that may be shown."""
    tries = [(text, language, attempt) for attempt in range(ATTEMPTS)]
    if english and target != "en":
        tries[-1] = (english, "en", 0)  # the last try goes by way of the English one
    names = prepare(text, language, target)[1]
    nearest = ""  # fits, but without one of the names
    for source, said_in, attempt in tries:
        prepared = prepare(source, said_in, target)[0]
        prompt = PROMPT.format(what=WHAT[kind], language=LANGUAGE[target], text=prepared)
        said = tidy(server.say(prompt, attempt), prepared)
        if fits(prepared, said, said_in, target):
            if has_names(said, names):
                return said
            nearest = nearest or said
    return nearest


# ---- the work ---------------------------------------------------------------------------


def _read_json(where: str):
    if where.startswith("http"):
        request = urllib.request.Request(where, headers={"User-Agent": "newsbridge-headlines"})
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    return json.loads(Path(where).read_text(encoding="utf-8"))


def load(folder: Path) -> dict[str, dict]:
    path = folder / EVERYTHING
    if not path.is_file():
        return {}
    items = json.loads(gzip.decompress(path.read_bytes())).get("items")
    return items if isinstance(items, dict) else {}


def long_phrases(texts: list[dict], items: dict[str, dict]) -> list[str]:
    """The long phrases of the Japanese headlines with their words (``newsreader.phrases.learn``)."""
    titles = [row for row in texts if row["k"] == "title"]
    said = [row["t"] if row["l"] == "ja" else items.get(key("title", row["t"]), {}).get("ja", "") for row in titles]
    return sorted({phrase for title in said if title for phrase in _phrases_of(title)})


_phrases_of = functools.cache(ja_polish.long_phrases)


def save(folder: Path, items: dict[str, dict], texts: list[dict]) -> None:
    """Both files; what the site no longer shows is dropped."""
    now = datetime.now(UTC)
    day = lambda days: (now - timedelta(days=days)).strftime("%Y-%m-%d")
    oldest = day(KEEP_SECONDS // 86400)
    for name in [name for name, said in items.items() if said.get("d", "") < oldest]:
        del items[name]
    folder.mkdir(parents=True, exist_ok=True)
    recent = {name: said for name, said in items.items() if said["d"] >= day(RECENT_DAYS)}
    phrases = long_phrases(texts, items)
    for file, part in ((EVERYTHING, items), (RECENT, recent)):
        body = {"made": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "model": MODEL, "items": part, "phrases": phrases}
        packed = gzip.compress(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0)
        (folder / file).write_bytes(packed)


#: The list is worked through in steps of this many texts (``missing``).
STEP = 100


def missing(texts: list[dict], items: dict[str, dict]) -> list[tuple[str, str, str, str]]:
    """What is still to do as (kind, text, language, target), the most useful first. The newest headlines come
    first in English (they group the news) and Japanese; while the next step's are done in those two, the step
    before gets the other languages, and the one before that its openings. So no reader waits for the whole
    list. A translation that is not ``right`` is done once more."""
    ranked = []
    for place, row in enumerate(texts):
        kind, language, text = row["k"], row["l"], row["t"]
        done = items.get(key(kind, text), {})
        for order, target in enumerate(TARGETS):
            if target == language or target in done.get("ok", ()):
                continue
            if target not in done or not right(text, language, target, done[target]):
                step = place // STEP + (2 if kind == "lead" else order > 1)
                ranked.append(((step, place, order), (kind, text, language, target)))
    ranked.sort(key=lambda row: row[0])
    return [row[1] for row in ranked]


def finish(texts: list[dict], items: dict[str, dict]) -> int:
    """The translations at hand as the site shows them (those made before ``finished`` was part of this, or with an
    earlier version of it); returns how many changed."""
    changed = 0
    for row in texts:
        said = items.get(key(row["k"], row["t"]), {})
        for target in TARGETS:
            if said.get(target) and (now := finished(row["k"], target, row["t"], said[target])) != said[target]:
                said[target], changed = now, changed + 1
    return changed


def run(read_list, server, folder: Path, seconds: float, publish=lambda: None, refresh: float = REFRESH) -> int:
    """Work through ``missing`` until nothing is left or the time is up; returns how many are left."""
    ends = time.monotonic() + seconds
    items = load(folder)
    lock = threading.Lock()
    count = refused = 0
    while True:
        texts = read_list()
        if changed := finish(texts, items):
            print(f"{changed} finished", flush=True)
            save(folder, items, texts)
            publish()
        queue = missing(texts, items)
        if not queue or time.monotonic() >= ends:
            print(f"{count} translated, {refused} refused, {len(queue)} left", flush=True)
            return len(queue)
        turn_ends = min(ends, time.monotonic() + refresh)
        queue.reverse()
        failure: list[Exception] = []

        def work(queue=queue, turn_ends=turn_ends, failure=failure) -> None:
            nonlocal count, refused
            while time.monotonic() < turn_ends and not failure:
                with lock:
                    if not queue:
                        return
                    kind, text, language, target = queue.pop()
                    english = items.get(key(kind, text), {}).get("en", "")
                try:
                    said = finished(kind, target, text, translate(server, kind, text, language, target, english))
                except Exception as exc:
                    failure.append(exc)
                    return
                good = right(text, language, target, said)
                with lock:
                    entry = items.setdefault(key(kind, text), {})
                    entry["d"] = datetime.now(UTC).strftime("%Y-%m-%d")  # the site reads the last days' only
                    entry[target] = said
                    if not good:  # as good as it gets: not tried again
                        entry["ok"] = [*entry.get("ok", ()), target]
                    count, refused = count + bool(said), refused + (not said)

        workers = [threading.Thread(target=work) for _ in range(WORKERS)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        save(folder, items, texts)
        publish()
        print(f"{datetime.now(UTC):%H:%M} {count} translated, {refused} refused, {len(queue)} waiting", flush=True)
        if failure:
            raise failure[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("what", choices=["missing", "run"])
    parser.add_argument("--list", required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--server", default="http://127.0.0.1:8080")
    parser.add_argument("--seconds", type=float, default=3600)
    parser.add_argument("--publish", default="")
    parser.add_argument("--show", action="store_true", help="print the texts with their translations")
    args = parser.parse_args(argv)
    read_list = lambda: _read_json(args.list)["texts"]
    if args.what == "missing":
        print(len(missing(read_list(), load(args.state))))
        return 0
    publish = (lambda: subprocess.run(shlex.split(args.publish), check=False)) if args.publish else (lambda: None)
    left = run(read_list, Server(args.server), args.state, args.seconds, publish)
    if args.show:
        items = load(args.state)
        for row in read_list():
            said = items.get(key(row["k"], row["t"]), {})
            print("\n".join([row["t"], *(f"  {target}: {said[target]}" for target in TARGETS if target in said)]))
    print(f"left={left}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
