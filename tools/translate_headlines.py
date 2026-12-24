"""Translate the site's headlines and openings with an open model (GitHub Actions, headlines.yml).

    python tools/translate_headlines.py missing  --list URL --state DIR
    python tools/translate_headlines.py run      --list URL --state DIR --server URL [--seconds N] [--publish CMD]

``--list`` is the site's ``/api/headlines`` (or a file): the texts it shows, newest first. ``--state`` holds
``headlines.json.gz`` / ``recent.json.gz`` as published before; ``run`` adds what is missing, writes both files
every few minutes and runs ``--publish`` after each write. The model is a llama.cpp server with Hy-MT3.

A small model gets two things wrong that a reader must not see: large numbers ("7.1억명" became 7.1 billion)
and Korean headlines' one-letter names (美, 北). So numbers are written in the reader's units and the letters
spelled out before the text is sent, and an answer is kept only if it passes ``fits``.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from newsreader.services.headlines import EVERYTHING, KEEP_SECONDS, RECENT, TARGETS, key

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


_VALUE = {
    **{"천": 10**3, "만": 10**4, "억": 10**8, "조": 10**12, "千": 10**3},
    **{"萬": 10**4, "万": 10**4, "億": 10**8, "亿": 10**8, "兆": 10**12},
}
_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_PART = re.compile(rf"({_NUMBER})\s?([천千]?[조兆억億亿만萬万]|[천千])")
_ASIAN = re.compile(rf"{_PART.pattern}(?:,?\s?{_PART.pattern})*(?:(?<=[만萬万])\d{{1,4}})?")
_WESTERN = re.compile(rf"({_NUMBER})\s?(trillion|tn|billion|bn|million|mn|m|thousand|k)\b", re.I)
_WEST_VALUE = {"trillion": 10**12, "tn": 10**12, "billion": 10**9, "bn": 10**9, "million": 10**6, "mn": 10**6}
_WEST_VALUE |= {"m": 10**6, "thousand": 10**3, "k": 10**3}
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
        parts, scales, total = _PART.findall(match.group()), [], 0.0
        for number, unit in parts:
            scales.append(math.prod(_VALUE[letter] for letter in unit))
            total += float(number.replace(",", "")) * scales[-1]
        if scales != sorted(set(scales), reverse=True):  # not one number ("4만 5천 1만")
            return match.group()
        rest = re.search(r"\d*$", match.group())
        return amount(round(total) + int(rest.group() or 0), target)

    def western(match: re.Match) -> str:
        number, unit = match.group(1), match.group(2).lower()
        # "5m" may be metres: only after a currency, or written out
        if unit in ("m", "k") and text[: match.start()][-1:] not in tuple("$£€¥"):
            return match.group()
        return amount(round(float(number.replace(",", "")) * _WEST_VALUE[unit]), target)

    if language == "en":
        return _WESTERN.sub(western, text)
    return _ASIAN.sub(asian, text)


def prepare(text: str, language: str, target: str) -> str:
    return write_amounts(spell_out(text) if language == "ko" else text, language, target)


# ---- after: the answer ----------------------------------------------------------------

_HANGUL, _KANA, _HANZI = re.compile(r"[가-힣]"), re.compile(r"[ぁ-ヿ]"), re.compile(r"[\u4e00-\u9fff]")
_DIGITS = re.compile(r"\d+(?:[.,]\d+)*")


def _numbers(text: str) -> set[str]:
    return {
        found.replace(",", "")
        for found in _DIGITS.findall(text.translate(str.maketrans("０１２３４５６７８９", "0123456789")))
    }


def _in_big5(said: str) -> bool:
    """Whether every Chinese character is one Taiwan's Big5 has: a simplified one (「进行中」) is not."""
    try:
        "".join(_HANZI.findall(said)).encode("cp950")
    except UnicodeEncodeError:
        return False
    return True


def fits(prepared: str, said: str, language: str, target: str) -> bool:
    """Whether an answer may be shown: in the right script, of a likely length, with every number kept.
    Numbers up to 12 may be written as words ("1심" → "first trial")."""
    if not said or "\n\n" in said or len(said) > 4 * len(prepared) + 60:
        return False
    hangul, kana, hanzi = (bool(script.search(said)) for script in (_HANGUL, _KANA, _HANZI))
    letters = re.search(r"[^\W\d_]", prepared)
    if target == "en" and (hangul or kana or hanzi):
        return False
    if target == "ko" and letters and not hangul:
        return False
    if target == "ja" and (hangul or (letters and not (kana or hanzi))):
        return False
    if target == "zh-hant" and (hangul or kana or (letters and not hanzi) or not _in_big5(said)):
        return False
    missing = _numbers(prepared) - _numbers(said)
    return not any("." in number or int(number) > 12 for number in missing)


def tidy(said: str, source: str) -> str:
    said = " ".join(said.strip().split())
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
    for source, said_in, attempt in tries:
        prepared = prepare(source, said_in, target)
        prompt = PROMPT.format(what=WHAT[kind], language=LANGUAGE[target], text=prepared)
        said = tidy(server.say(prompt, attempt), prepared)
        if fits(prepared, said, said_in, target):
            return said
    return ""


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


def save(folder: Path, items: dict[str, dict]) -> None:
    """Both files; what the site no longer shows is dropped."""
    now = datetime.now(UTC)
    day = lambda days: (now - timedelta(days=days)).strftime("%Y-%m-%d")
    oldest = day(KEEP_SECONDS // 86400)
    for name in [name for name, said in items.items() if said.get("d", "") < oldest]:
        del items[name]
    folder.mkdir(parents=True, exist_ok=True)
    recent = {name: said for name, said in items.items() if said["d"] >= day(RECENT_DAYS)}
    for file, part in ((EVERYTHING, items), (RECENT, recent)):
        body = {"made": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "model": MODEL, "items": part}
        packed = gzip.compress(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0)
        (folder / file).write_bytes(packed)


def missing(texts: list[dict], items: dict[str, dict]) -> list[tuple[str, str, str, str]]:
    """What is still to do as (kind, text, language, target), the most useful first: headlines in English
    (they group the news) and Japanese, then in the other languages, then the openings; newest first."""
    ranked = []
    for place, row in enumerate(texts):
        kind, language, text = row["k"], row["l"], row["t"]
        done = items.get(key(kind, text), {})
        for order, target in enumerate(TARGETS):
            if target != language and target not in done:
                ranked.append(((kind == "lead") * 2 + (order > 1), place, order, (kind, text, language, target)))
    ranked.sort(key=lambda row: row[:3])
    return [row[3] for row in ranked]


def run(read_list, server, folder: Path, seconds: float, publish=lambda: None, refresh: float = REFRESH) -> int:
    """Work through ``missing`` until nothing is left or the time is up; returns how many are left."""
    ends = time.monotonic() + seconds
    items = load(folder)
    lock = threading.Lock()
    count = refused = 0
    while True:
        queue = missing(read_list(), items)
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
                    said = translate(server, kind, text, language, target, english)
                except Exception as exc:
                    failure.append(exc)
                    return
                with lock:
                    entry = items.setdefault(key(kind, text), {"d": datetime.now(UTC).strftime("%Y-%m-%d")})
                    entry[target] = said
                    count, refused = count + bool(said), refused + (not said)

        workers = [threading.Thread(target=work) for _ in range(WORKERS)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        save(folder, items)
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
