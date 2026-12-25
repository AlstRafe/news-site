"""``instance/status.json``: what the background jobs last did, for the header badge and /status.

Written by the collector process (and later the story pipeline), read by the web app on
every page. Two rules keep that cheap and safe (D-12):
- writers replace the file atomically (temp file + ``os.replace``), with a short retry on
  Windows, where a reader holding the file open makes the replace fail for a moment;
- readers ``stat`` it once per request and re-read only when it is another file (the time alone is
  not enough: two reports can come within one tick of the clock, 16 ms on Windows); a missing or
  corrupt file reads as "nothing known yet" — it never breaks a page.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from newsreader import paths

#: Module-level so tests can point it at an isolated file.
STATUS_PATH = paths.STATUS_PATH
_REPLACE_RETRIES = 20

_cache_lock = threading.Lock()
_cache: dict[str, tuple[tuple, dict]] = {}


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def read(path: Path | None = None) -> dict:
    path = Path(path or STATUS_PATH)
    try:
        found = path.stat()
    except OSError:
        return {}
    key, stamp = str(path), (found.st_mtime_ns, found.st_ino, found.st_size)
    cached = _cache.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except OSError, ValueError:
        return cached[1] if cached else {}  # half-written or corrupt: keep the last good view
    with _cache_lock:
        _cache[key] = (stamp, data)
    return data


def update(section: str, values: dict, path: Path | None = None) -> dict:
    """Merge ``values`` into ``status[section]`` and write the file atomically. Never raises."""
    path = Path(path or STATUS_PATH)
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(current, dict):
            current = {}
    except OSError, ValueError:
        current = {}
    previous = current.get(section)
    merged = {**(previous if isinstance(previous, dict) else {}), **values}
    current[section] = merged
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".status-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(current, handle, ensure_ascii=False, indent=1)
            for attempt in range(_REPLACE_RETRIES):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:  # Windows: a reader has it open right now
                    if attempt == _REPLACE_RETRIES - 1:
                        raise
                    time.sleep(0.05)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    except OSError:
        pass  # status is informational; a failed write must not fail the job that reports it
    return merged


def minutes_since(iso_utc: str) -> int | None:
    try:
        moment = datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except TypeError, ValueError:
        return None
    return max(0, int((datetime.now(UTC) - moment).total_seconds() // 60))


#: A collector that began longer ago than this and never said it was done was stopped on the way.
COLLECTING_MINUTES = 20


def collecting(path: Path | None = None) -> bool:
    """Whether the collector is at work on the library: from its start until its articles are indexed and grouped."""
    collector = read(path).get("collector") or {}
    minutes = minutes_since(collector.get("started", "")) if collector.get("working") else None
    return minutes is not None and minutes < COLLECTING_MINUTES


def ago(iso_utc: str) -> str:
    """ "5分前", in the page's language (newsreader/i18n.py)."""
    minutes = minutes_since(iso_utc)
    if minutes is None:
        return ""
    if minutes < 1:
        return _say("たった今")
    if minutes < 60:
        return _say("{n} 分前", n=minutes)
    if minutes < 48 * 60:
        return _say("{n} 時間前", n=minutes // 60)
    return _say("{n} 日前", n=minutes // (24 * 60))


def _say(ja: str, **values) -> str:
    from newsreader import i18n

    return i18n.text(ja, **values)


#: Messages the collector and the index keep in status.json with a detail filled in: said in the page's
#: language when shown (``say_stored``), the detail kept as it is.
STORED = (
    "自動取得が失敗しました（{name}）",
    "一覧の取得に失敗（{name}）",
    "記事数の上限（{n} 本）に達しているため取得していません",
    "解析できませんでした（{name}）",
    "翻訳サービスがエラーを返しました（HTTP {code}）。設定または時間を置いた再試行をご確認ください。",
    "中継先がエラーを返しました（HTTP {code}）。",
)
_STORED = [(re.compile(re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.+?)", re.escape(template))), template) for template in STORED]


def say_stored(message):
    """A message kept in Japanese (status.json, the index's state) in the page's language."""
    if not isinstance(message, str) or not message:
        return message
    said = _say(message)
    if said != message:
        return said
    for pattern, template in _STORED:
        found = pattern.fullmatch(message)
        if found:
            return _say(template, **found.groupdict())
    return message


def badge(data: dict | None = None, collects: bool = True) -> dict:
    """The header badge: label, tone (ok / warn / bad / idle) and a tooltip. ``collects`` False:
    this copy registers no hourly collection (a test build, D-55)."""
    data = read() if data is None else data
    collector = data.get("collector") or {}
    finished = collector.get("finished", "")
    if collector.get("running"):
        return {"label": _say("取得中…"), "tone": "ok", "title": _say("自動取得を実行中です")}
    if not finished:
        if not collects:
            return {
                "label": _say("サンプル記事"),
                "tone": "idle",
                "title": _say("テスト版: 記事はサンプルのみで、自動取得はしません"),
            }
        return {"label": _say("未取得"), "tone": "idle", "title": _say("自動取得の記録がまだありません")}
    since = minutes_since(finished)
    if not collector.get("ok", False):
        return {
            "label": _say("取得失敗 · {when}", when=ago(finished)),
            "tone": "bad",
            "title": collector.get("error", ""),
        }
    # The task runs hourly; three missed hours means the PC slept or the task stopped.
    tone = "warn" if since is not None and since > 3 * 60 else "ok"
    sites = (collector.get("sites") or {}).values()
    saved = sum(int(site.get("saved", 0)) for site in sites)
    if sites and all(site.get("limited") for site in sites):  # a test build at its article limit
        return {
            "label": _say("記事数の上限"),
            "tone": "idle",
            "title": _say("テスト版の記事数の上限に達しているため、新しい記事は追加していません"),
        }
    return {
        "label": _say("取得 {when}", when=ago(finished)),
        "tone": tone,
        "title": _say("前回の自動取得で {count} 件保存", count=saved)
        + (_say("（3 時間以上更新がありません）") if tone == "warn" else ""),
    }
