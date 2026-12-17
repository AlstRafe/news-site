"""保存データの期限（2026-12-09「保存してあるものも一定期間以降は消えるように」）。

自動取得のたびに（1 時間ごと）次を消す。日数は環境変数で変えられ、0 で消さない。

- 記事（HTML）と画像キャッシュ（``*_media``）: 取得（ファイルの日時）から ``NEWS_KEEP_DAYS`` 日（既定 14）。
  持ち主が「保存」した記事は、保存が続いている間は残す。索引・読み比べの行は次の索引更新で消える。
- 持ち主の「保存」と「既読」: 付けてから ``NEWS_SAVED_DAYS`` 日（既定 30）。単語帳は消さない。
- 翻訳・辞書のキャッシュ: 書いてから ``NEWS_SAVED_DAYS`` 日。翻訳の利用量の記録は 62 日（月の集計に使う）。
- 記事が無くなった画像キャッシュ（``*_media``）。

訪問者の「保存」「既読」はその人のブラウザーにあり、記事が消えれば一覧からも外れる。
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

from newsreader.library import reading
from newsreader.library.files import scan_library
from newsreader.services import cache

log = logging.getLogger(__name__)

DEFAULT_KEEP_DAYS = 14
DEFAULT_SAVED_DAYS = 30
USAGE_KEEP_DAYS = 62
_DAY = 86400


def _days(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def keep_days() -> int:
    """記事を残す日数（0 = 消さない）。"""
    return _days("NEWS_KEEP_DAYS", DEFAULT_KEEP_DAYS)


def saved_days() -> int:
    """「保存」を残す日数（0 = 消さない）。"""
    return _days("NEWS_SAVED_DAYS", DEFAULT_SAVED_DAYS)


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _size(path: Path) -> int:
    total = 0
    for folder, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def _remove_dir(path: Path) -> int:
    """``path`` を消して、消した大きさを返す。シンボリックリンクはたどらない（消しもしない）。"""
    try:
        if path.is_symlink() or not path.is_dir():
            return 0
        size = _size(path)
        shutil.rmtree(path)
        return size
    except OSError:
        return 0


def sweep(root: Path, db_path: Path, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    keep, saved_for = keep_days(), saved_days()
    result = {
        "articles": 0,
        "bytes": 0,
        "saves": 0,
        "reads": 0,
        "cached": 0,
        "keep_days": keep,
        "saved_days": saved_for,
    }
    reader = reading.path_for(db_path)
    from newsreader.library import sync

    result["sync_codes"] = sync.expire(sync.path_for(db_path), now)
    if saved_for:
        cutoff = now - saved_for * _DAY
        result.update(reading.expire(reader, _iso(cutoff), _iso(cutoff)))
        result["cached"] = cache.expire(cutoff, now - USAGE_KEEP_DAYS * _DAY)
    if not keep or not root.is_dir():
        return result
    protected = reading.saved_keys(reader)
    cutoff = now - keep * _DAY
    files = scan_library(root)
    for (source, filename), info in files.items():
        if info.mtime >= cutoff or f"{source}/{filename}" in protected:
            continue
        try:
            info.path.unlink()
        except OSError:
            continue
        result["articles"] += 1
        result["bytes"] += info.size
        for suffix in ("_media", "_files"):
            result["bytes"] += _remove_dir(info.path.with_name(info.path.stem + suffix))
    # 記事が無くなった画像キャッシュ（古い版や手で消した記事の分）
    folders = [root] + [
        p for p in root.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.endswith(("_media", "_files"))
    ]
    for folder in folders:
        try:
            for entry in folder.iterdir():
                if entry.name.endswith("_media") and not any(
                    entry.with_name(entry.name[: -len("_media")] + ext).exists() for ext in (".html", ".htm")
                ):
                    result["bytes"] += _remove_dir(entry)
        except OSError:
            continue
    if result["articles"]:
        log.info("Expired %d articles older than %d days (%d bytes)", result["articles"], keep, result["bytes"])
    return result


#: 空きページがこの割合を超えたら索引を詰め直す（期限で行を消したあと、ファイルだけ大きいままにしない）。
COMPACT_FREE_RATIO = 0.25


def compact(db_path: Path) -> bool:
    """索引の空きが多ければ VACUUM する。WAL なので、その間もページは読める。"""
    import sqlite3
    from contextlib import closing

    if not Path(db_path).exists():
        return False
    try:
        with closing(sqlite3.connect(db_path, timeout=30, isolation_level=None)) as db:
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            free = db.execute("PRAGMA freelist_count").fetchone()[0]
            if not pages or free / pages < COMPACT_FREE_RATIO:
                return False
            db.execute("VACUUM")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        log.info("Compacted %s (%d of %d pages were free)", db_path, free, pages)
        return True
    except sqlite3.Error:
        log.warning("Compacting %s failed", db_path, exc_info=True)
        return False
