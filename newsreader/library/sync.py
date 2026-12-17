"""端末間の同期（あとで読む・既読・表示しない語・通知する語・読書の記録）。

訪問者の記録はその人のブラウザーにあり、ほかの端末には出ない。「同期コード」を作ると、その記録を
このサーバーにコードの名前で預け、同じコードを入れた端末どうしで同じ一覧になる。名前も
メールアドレスも要らない（コードを知っている人だけが読める）。

- 保存は記事ごとに「付けた/外した時刻」で持ち、新しいほうが勝つ（片方で外したものが戻ってこない）。
- 既読と読書の記録は足し合わせる。表示しない語・通知する語は、最後に変えた端末の一覧になる。
- 使われないまま ``KEEP_DAYS`` 日たったコードは消える（retention.sweep から）。
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

#: コードの文字（読み違えやすい 0 O 1 I L を除く）と長さ。
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 12
CODE = re.compile(rf"[{ALPHABET}]{{{CODE_LENGTH}}}")
KEEP_DAYS = 30
MAX_CODES = 20_000
MAX_SAVED = 200
MAX_READ = 1000
MAX_LOG = 2000
MAX_WORDS = 20
MAX_WORD_CHARS = 40
MAX_BODY_BYTES = 256 * 1024
_lock = threading.Lock()

_SCHEMA = "CREATE TABLE IF NOT EXISTS sync (code TEXT PRIMARY KEY, data TEXT NOT NULL, used REAL NOT NULL)"


def path_for(library_db: Path) -> Path:
    return Path(library_db).parent / "sync.sqlite3"


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.execute(_SCHEMA)
    return db


def normalize_code(text: str) -> str:
    """「abcd-efgh-jkmn」 -> 「ABCDEFGHJKMN」; "" when it is not a code."""
    code = re.sub(r"[\s-]", "", str(text or "")).upper()
    return code if CODE.fullmatch(code) else ""


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 2**53 else None


def _words(value) -> list[str]:
    out: list[str] = []
    for word in value if isinstance(value, list) else []:
        if isinstance(word, str):
            word = " ".join(word.split())[:MAX_WORD_CHARS]
            if word and word.casefold() not in {w.casefold() for w in out}:
                out.append(word)
    return out[:MAX_WORDS]


def clean(state) -> dict:
    """What a browser sent, kept to the shapes and sizes the pages use (anything else is dropped)."""
    state = state if isinstance(state, dict) else {}
    saved: dict[str, list[int]] = {}
    raw_saved = state.get("saved")
    for key, mark in raw_saved.items() if isinstance(raw_saved, dict) else []:
        article = _int(int(key)) if isinstance(key, str) and key.isdecimal() and len(key) < 16 else None
        if article and isinstance(mark, list) and len(mark) == 2 and mark[0] in (0, 1) and _int(mark[1]):
            saved[str(article)] = [int(mark[0]), mark[1]]
    newest = sorted(saved.items(), key=lambda kv: -kv[1][1])[: MAX_SAVED * 2]
    read = [n for n in (state.get("read") if isinstance(state.get("read"), list) else []) if _int(n)]
    log = []
    for entry in state.get("log") if isinstance(state.get("log"), list) else []:
        if isinstance(entry, dict) and _int(entry.get("i")) and _int(entry.get("t")):
            item = {"i": entry["i"], "t": entry["t"]}
            source = entry.get("s")
            if isinstance(source, str) and len(source) <= 40:
                item["s"] = source
            for key, top in (("m", 600), ("d", 7200)):
                if isinstance(entry.get(key), int) and not isinstance(entry.get(key), bool):
                    item[key] = max(0, min(top, entry[key]))
            log.append(item)
    lists = {}
    for name in ("mute", "mute_sources", "alerts"):
        stamp = _int((state.get("stamps") or {}).get(name)) if isinstance(state.get("stamps"), dict) else None
        lists[name] = {"items": _words(state.get(name)), "t": stamp or 0}
    return {
        "saved": dict(newest),
        "read": list(dict.fromkeys(read))[:MAX_READ],
        "log": log[:MAX_LOG],
        "lists": lists,
    }


def merge(old: dict, new: dict) -> dict:
    """Two cleaned states as one (see the module's rules)."""
    saved = dict(old.get("saved") or {})
    for key, mark in (new.get("saved") or {}).items():
        if key not in saved or mark[1] >= saved[key][1]:
            saved[key] = mark
    newest = dict(sorted(saved.items(), key=lambda kv: -kv[1][1])[: MAX_SAVED * 2])
    read = list(dict.fromkeys([*(new.get("read") or []), *(old.get("read") or [])]))[:MAX_READ]
    seen: dict[tuple, dict] = {}
    for entry in [*(old.get("log") or []), *(new.get("log") or [])]:
        key = (entry["i"], entry["t"])
        if key not in seen or entry.get("d", 0) > seen[key].get("d", 0):
            seen[key] = entry
    log = sorted(seen.values(), key=lambda e: -e["t"])[:MAX_LOG]
    lists = {}
    for name in ("mute", "mute_sources", "alerts"):
        a = (old.get("lists") or {}).get(name) or {"items": [], "t": 0}
        b = (new.get("lists") or {}).get(name) or {"items": [], "t": 0}
        lists[name] = b if b["t"] >= a["t"] else a
    return {"saved": newest, "read": read, "log": log, "lists": lists}


def create(path: Path, state) -> str:
    """A new code holding ``state``."""
    with _lock, closing(_connect(path)) as db:
        if db.execute("SELECT COUNT(*) FROM sync").fetchone()[0] >= MAX_CODES:
            raise OverflowError("too many sync codes")
        while True:
            code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
            if db.execute("SELECT 1 FROM sync WHERE code = ?", (code,)).fetchone() is None:
                break
        db.execute("INSERT INTO sync VALUES (?, ?, ?)", (code, json.dumps(clean(state)), time.time()))
        db.commit()
    return code


def exchange(path: Path, code: str, state) -> dict | None:
    """Merge what a device sent into what the code holds and return the result (None: no such code)."""
    with _lock, closing(_connect(path)) as db:
        row = db.execute("SELECT data FROM sync WHERE code = ?", (code,)).fetchone()
        if row is None:
            return None
        try:
            old = json.loads(row[0])  # written by this module (clean / merge), so already in shape
        except ValueError:
            old = clean({})
        merged = merge(old, clean(state))
        db.execute("UPDATE sync SET data = ?, used = ? WHERE code = ?", (json.dumps(merged), time.time(), code))
        db.commit()
    return merged


def forget(path: Path, code: str) -> bool:
    with _lock, closing(_connect(path)) as db:
        gone = db.execute("DELETE FROM sync WHERE code = ?", (code,)).rowcount
        db.commit()
    return bool(gone)


def expire(path: Path, now: float | None = None) -> int:
    """Codes nobody used for ``KEEP_DAYS`` days are deleted; how many."""
    if not Path(path).exists():
        return 0
    cutoff = (time.time() if now is None else now) - KEEP_DAYS * 86400
    with _lock, closing(_connect(path)) as db:
        gone = db.execute("DELETE FROM sync WHERE used < ?", (cutoff,)).rowcount
        db.commit()
    return gone
