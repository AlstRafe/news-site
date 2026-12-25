"""Headlines and openings translated outside this server, for free.

The server is too small to run a translation model and no paid key is stored, so a GitHub Actions
workflow of this repository does it (.github/workflows/headlines.yml, tools/translate_headlines.py):

1. it asks this site for the texts it shows (``recent``, served as ``/api/headlines``),
2. translates the ones it has not seen with an open model,
3. publishes the translations as two files of the ``headlines`` release: ``recent.json.gz``
   (the last days) and ``headlines.json.gz`` (everything still shown).

``pull`` downloads them (only when they changed) into the translation cache. The files hold no source
text: a translation is found by the hash of what it was made from (``key``). With them come the words of the
Japanese headlines' long phrases, for the line breaks (``phrases.learn``): the dictionary that takes is there too.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import logging
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import truststore

from newsreader import phrases
from newsreader.services import cache

log = logging.getLogger("newsreader.headlines")

#: Where the two files are published. ``NEWS_HEADLINES_URL`` points elsewhere; empty turns this off.
RELEASE = "https://github.com/AlstRafe/news-site/releases/download/headlines/"
RECENT, EVERYTHING = "recent.json.gz", "headlines.json.gz"
KIND, TAGS = "machine", "machine_tag"
#: The long phrases: ``{"半導体輸出規制法案を": "半導体|輸出|規制|法案を"}``.
PHRASES = "phrase"
MAX_PHRASE = 80
#: Longer than an article is kept (14 days), so a shown article never loses its translation.
KEEP_SECONDS = 20 * 86400
MAX_BYTES = 30_000_000
MAX_TEXT = 2_000
TARGETS = ("en", "ja", "ko", "zh-hant")

#: What an agency puts before its first sentence: "(서울=연합뉴스) 홍길동 기자 = ", "（中央社記者…24日電）".
_DATELINE = re.compile(
    r"^\s*(?:[（(][^（()）]{0,40}(?:연합뉴스|中央社|聯合ニュース|Yonhap|CNA)[^（()）]{0,60}[)）]"
    r"(?:\s*[가-힣·\s]{2,40}(?:기자|특파원|통신원)\s*=)?)\s*"
)


def opening(text: str) -> str:
    """An article's opening without the agency's dateline: what is translated and shown as its summary."""
    return _DATELINE.sub("", text or "", count=1).strip()


def key(kind: str, text: str) -> str:
    """The name a translation is kept under: ``kind`` is "title" or "lead"."""
    return hashlib.sha256(f"{kind}\0{text.strip()}".encode()).hexdigest()[:24]


def kept(texts: list[str], target: str, kind: str = "title") -> list[str]:
    """The translations at hand, "" where there is none."""
    names = [f"{target}:{key(kind, text)}" if text and text.strip() else "" for text in texts]
    found = cache.get_many(KIND, [name for name in dict.fromkeys(names) if name])
    return [value if isinstance(value := found.get(name), str) else "" for name in names]


def everything(target: str) -> dict[str, str]:
    """All translations into ``target``, by ``key``: for the search."""
    start = target + ":"
    return {name.removeprefix(start): said for name, said in cache.find(KIND, start).items() if isinstance(said, str)}


def english(titles: list[str]) -> list[str]:
    """Headlines in English, for grouping the same news across languages ("" = not translated yet)."""
    return kept(titles, "en")


def available() -> bool:
    """Whether any translation made this way is at hand."""
    return cache.has(KIND)


#: How far back the workflow is offered texts, and how many at most.
TITLE_DAYS, LEAD_DAYS, MAX_OFFERED = 4, 2, 4_000


def recent(db_path: Path) -> list[dict]:
    """The headlines and openings the site shows, newest first: ``{"k": kind, "l": language, "t": text}``."""
    from contextlib import closing
    from datetime import UTC, datetime, timedelta

    from newsreader.library import index
    from newsreader.library.stories_core import detect_lang

    since = lambda days: (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    leads_from = since(LEAD_DAYS)
    out, seen = [], set()
    with closing(index.connect(db_path)) as db:
        rows = db.execute(
            "SELECT title, lead, published FROM articles WHERE error = '' AND published >= ? "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (since(TITLE_DAYS), MAX_OFFERED),
        ).fetchall()
    for row in rows:
        texts = [("title", (row["title"] or "").strip())]
        if row["published"] >= leads_from:
            texts.append(("lead", opening(row["lead"])))
        for kind, text in texts:
            if not text or (kind, text) in seen:
                continue
            seen.add((kind, text))
            language = {"zh": "zh-hant"}.get(found := detect_lang(text), found)
            if language in TARGETS:
                out.append({"k": kind, "l": language, "t": text})
    return out


# ---- download --------------------------------------------------------------------


def _base() -> str:
    return os.environ.get("NEWS_HEADLINES_URL", RELEASE)


def _download(url: str, tag: str) -> tuple[bytes, str] | None:
    """(body, tag), or None when the file is still the one ``tag`` names."""
    request = urllib.request.Request(url, headers={"User-Agent": "newsbridge"})
    if tag:
        request.add_header("If-None-Match", tag)
    try:
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with urllib.request.urlopen(request, timeout=30, context=context) as response:
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise ValueError("too large")
            return body, response.headers.get("ETag") or ""
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None
        raise


def _read(body: bytes) -> tuple[dict[str, str], dict[str, str]]:
    """The file's translations and long phrases as cache entries; anything of an unexpected shape is left out."""
    with gzip.GzipFile(fileobj=io.BytesIO(body)) as packed:
        raw = packed.read(MAX_BYTES * 4 + 1)
    if len(raw) > MAX_BYTES * 4:
        raise ValueError("too large")
    file = json.loads(raw)
    items, words = file.get("items"), file.get("phrases")
    out = {}
    for name, said in items.items() if isinstance(items, dict) else ():
        if not (isinstance(name, str) and re.fullmatch(r"[0-9a-f]{24}", name) and isinstance(said, dict)):
            continue
        for target in TARGETS:
            text = said.get(target)
            if isinstance(text, str) and len(text) <= MAX_TEXT:
                out[f"{target}:{name}"] = text  # "" takes back one that was wrong
    words = [phrase for phrase in words if isinstance(phrase, str)] if isinstance(words, list) else []
    return out, {phrase.replace("|", ""): phrase for phrase in words if len(phrase) <= MAX_PHRASE}


def learn() -> None:
    """The long phrases at hand, for the line breaks."""
    phrases.learn(cache.find(PHRASES).values())


def pull() -> int:
    """Bring in new translations; returns how many entries were written (0 = nothing new, or unreachable)."""
    base = _base()
    if not base:
        return 0
    name = RECENT if available() else EVERYTHING
    try:
        got = _download(base + name, cache.get(TAGS, name) or "")
        if got is None:
            return 0
        items, words = _read(got[0])
        written = cache.put_many(KIND, items, KEEP_SECONDS)
        cache.put_many(PHRASES, words, KEEP_SECONDS)
    except (OSError, ValueError, AttributeError, EOFError) as exc:  # offline, no release yet, a broken file
        log.info("Translated headlines not fetched (%s)", type(exc).__name__)
        return 0
    if written and got[1]:
        cache.put(TAGS, name, got[1])
    return written


def keep_fresh(interval: float = 600.0) -> threading.Thread:
    """In the web server: look for new translations every ``interval`` seconds."""

    def loop() -> None:
        while True:
            try:
                learn()  # what is at hand from before, and what the collector's process pulled
                if pull():
                    learn()
            except Exception:
                log.exception("Fetching translated headlines failed")
            time.sleep(interval)

    thread = threading.Thread(target=loop, name="headlines", daemon=True)
    thread.start()
    return thread
