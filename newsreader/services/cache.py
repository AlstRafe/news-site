"""Small SQLite cache for translation and dictionary lookups."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime

from newsreader import paths

# Module-level so tests can point it at an isolated file and never touch the real cache.
CACHE_PATH = paths.DEFAULT_TRANSLATION_CACHE


def _set_aside_if_broken() -> None:
    """壊れたキャッシュ（SQLite でないファイル）を横へ退けて、次の接続で作り直させる。

    キャッシュは消えても困らないが、壊れたまま置いておくと get/put が黙って毎回失敗し、
    翻訳がキャッシュされず、毎晩のバックアップも止まる（2026-11 に実際に起きた）。"""
    try:
        with CACHE_PATH.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return  # 無い（これから作る）か読めない: 何もしない
    if not head or head == b"SQLite format 3\x00":
        return  # 空のファイルは SQLite がそのまま使える
    broken = CACHE_PATH.with_name(f"{CACHE_PATH.stem}.broken-{datetime.now():%Y%m%d-%H%M%S}")
    try:
        CACHE_PATH.replace(broken)
        for extra in ("-wal", "-shm", "-journal"):
            CACHE_PATH.with_name(CACHE_PATH.name + extra).unlink(missing_ok=True)
    except OSError:
        return
    print(f"翻訳キャッシュが壊れていたので作り直します（元のファイルは {broken.name}）", file=sys.stderr)


def _connect() -> sqlite3.Connection:
    """A connection with the tables made. Callers close it: ``with closing(_connect()) as db, db:``
    (a connection's own ``with`` only commits; it never closes)."""
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _set_aside_if_broken()
    db = sqlite3.connect(CACHE_PATH, timeout=5)
    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS cache (kind TEXT NOT NULL, cache_key TEXT NOT NULL, value TEXT NOT NULL,"
            " expires REAL, updated REAL NOT NULL, PRIMARY KEY(kind, cache_key))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS translation_usage (id INTEGER PRIMARY KEY, provider TEXT NOT NULL,"
            " target TEXT NOT NULL, source_chars INTEGER NOT NULL, metered_chars INTEGER NOT NULL, created REAL NOT NULL)"
        )
    except BaseException:
        db.close()
        raise
    return db


def record_translation_usage(provider: str, target: str, source_chars: int, metered_chars: int | None = None) -> None:
    """Record a successful uncached provider request; failures and cache hits are excluded."""
    if provider != "azure" or source_chars < 0:
        return
    now = time.time()
    try:
        with closing(_connect()) as db, db:
            db.execute(
                "INSERT INTO translation_usage(provider,target,source_chars,metered_chars,created) VALUES(?,?,?,?,?)",
                (
                    provider,
                    target,
                    source_chars,
                    max(0, metered_chars if metered_chars is not None else source_chars),
                    now,
                ),
            )
    except OSError, sqlite3.Error:
        # Usage reporting must never turn a successful translation into an error.
        return


def monthly_translation_usage() -> dict:
    """Return app-local totals for the current calendar month (server local time)."""
    now = datetime.now().astimezone()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    try:
        with closing(_connect()) as db, db:
            rows = db.execute(
                "SELECT provider, SUM(source_chars), SUM(metered_chars), COUNT(*) FROM translation_usage WHERE created >= ? GROUP BY provider",
                (start,),
            ).fetchall()
    except OSError, sqlite3.Error:
        rows = []
    totals = {"azure": {"source_chars": 0, "metered_chars": 0, "requests": 0}}
    for provider, source, metered, requests in rows:
        if provider in totals:
            totals[provider] = {
                "source_chars": int(source or 0),
                "metered_chars": int(metered or 0),
                "requests": int(requests or 0),
            }
    from newsreader import i18n

    return {"month": i18n.month(now), "providers": totals}


def get(kind: str, key: str):
    try:
        with closing(_connect()) as db, db:
            row = db.execute("SELECT value, expires FROM cache WHERE kind=? AND cache_key=?", (kind, key)).fetchone()
            if not row:
                return None
            if row[1] is not None and row[1] <= time.time():
                db.execute("DELETE FROM cache WHERE kind=? AND cache_key=?", (kind, key))
                return None
            return json.loads(row[0])
    except OSError, sqlite3.Error, ValueError, TypeError:
        return None


def put(kind: str, key: str, value, ttl: int | None = None, max_entries: int = 500) -> None:
    try:
        now = time.time()
        expires = now + ttl if ttl else None
        with closing(_connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO cache(kind, cache_key, value, expires, updated) VALUES(?,?,?,?,?)",
                (kind, key, json.dumps(value, ensure_ascii=False), expires, now),
            )
            db.execute("DELETE FROM cache WHERE expires IS NOT NULL AND expires <= ?", (now,))
            db.execute(
                "DELETE FROM cache WHERE rowid IN (SELECT rowid FROM cache WHERE kind=? ORDER BY updated DESC LIMIT -1 OFFSET ?)",
                (kind, max_entries),
            )
    except OSError, sqlite3.Error, TypeError, ValueError:
        # Caching is an optimization; provider results remain usable if SQLite is unavailable.
        return


def get_many(kind: str, keys: list[str]) -> dict:
    """The kept values of ``keys`` in one read (missing and expired ones are left out)."""
    found: dict = {}
    if not keys:
        return found
    now = time.time()
    try:
        with closing(_connect()) as db, db:
            for start in range(0, len(keys), 500):
                part = keys[start : start + 500]
                for key, value, expires in db.execute(
                    f"SELECT cache_key, value, expires FROM cache WHERE kind=? AND cache_key IN ({','.join('?' * len(part))})",
                    (kind, *part),
                ):
                    if expires is None or expires > now:
                        found[key] = json.loads(value)
    except OSError, sqlite3.Error, ValueError, TypeError:
        return found
    return found


def find(kind: str, start: str, likes: list[str]) -> dict:
    """The kept values of ``kind`` whose key begins with ``start`` and whose text is LIKE one of ``likes``
    (SQL patterns, ``\\`` escapes)."""
    found: dict = {}
    if not likes:
        return found
    wanted = " OR ".join(["value LIKE ? ESCAPE '\\'"] * len(likes))
    try:
        with closing(_connect()) as db, db:
            for key, value in db.execute(
                f"SELECT cache_key, value FROM cache WHERE kind=? AND cache_key >= ? AND cache_key < ?"
                f" AND (expires IS NULL OR expires > ?) AND ({wanted})",
                (kind, start, start + "\U0010ffff", time.time(), *likes),
            ):
                found[key] = json.loads(value)
    except OSError, sqlite3.Error, ValueError, TypeError:
        return found
    return found


def put_many(kind: str, values: dict, ttl: int) -> int:
    """Keep many values in one write; each lives ``ttl`` seconds. Returns how many were written."""
    now = time.time()
    try:
        rows = [(kind, key, json.dumps(value, ensure_ascii=False), now + ttl, now) for key, value in values.items()]
        with closing(_connect()) as db, db:
            db.executemany(
                "INSERT OR REPLACE INTO cache(kind, cache_key, value, expires, updated) VALUES(?,?,?,?,?)", rows
            )
    except OSError, sqlite3.Error, TypeError, ValueError:
        return 0
    return len(rows)


def has(kind: str) -> bool:
    """Whether anything of ``kind`` is kept."""
    try:
        with closing(_connect()) as db, db:
            return db.execute("SELECT 1 FROM cache WHERE kind=? LIMIT 1", (kind,)).fetchone() is not None
    except OSError, sqlite3.Error:
        return False


def expire(before: float, usage_before: float) -> int:
    """``before`` より前に書いた翻訳・辞書のキャッシュと、``usage_before`` より前の利用量の記録を消す。"""
    if not CACHE_PATH.exists():
        return 0
    try:
        with closing(_connect()) as db, db:
            removed = db.execute("DELETE FROM cache WHERE updated < ?", (before,)).rowcount
            db.execute("DELETE FROM translation_usage WHERE created < ?", (usage_before,))
        return removed
    except OSError, sqlite3.Error:
        return 0
