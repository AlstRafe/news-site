"""このニュースの流れ (D-74), worked out once per group and kept in a file beside the index.

Which groups are about the same matter as a group comes from comparing the texts of three weeks: seconds of a
small server's CPU and tens of MB of its memory, and the web server did it again after every start and every
collection while the first readers of a group or an article waited. Now it is done where the groups are made
(``pipeline.refresh_stories``: in the collector's own process as a rule), for the groups that are new or have changed,
and the pages read what is kept. That is only which groups belong together: their headlines, outlets and times are
read from the groups as they are now.
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from newsreader.library import index, stories
from newsreader.library import stories_core as core

log = logging.getLogger("newsreader.arcs")

#: Groups before and after a group about the same matter (a developing story is several groups: the attack, the
#: second attack, the response), within DAYS of it.
DAYS = 10
#: Two articles in one language whose opening paragraphs share this much (tf-idf cosine) are about
#: the same matter (measured: follow-ups 0.17-0.25, unrelated news at most 0.13).
BODY_MIN = 0.16
#: Across languages only headlines compare: this similar (core.Corpus.raw) with two shared names,
#: or ONE_NAME with one.
HEADLINE_MIN = 0.22
ONE_NAME = 0.4
#: Groups in one 流れ, the one it is asked for included.
LIMIT = 8
#: Groups worked out in one go, the newest first; the rest follow after the next collection.
MOST = 150

_read: dict[str, tuple[tuple, dict]] = {}


def path_for(db_path: Path) -> Path:
    return Path(db_path).with_name("arcs.json")


def _stamp(path: Path) -> tuple:
    try:
        info = os.stat(path)
    except OSError:
        return ()
    return (info.st_ino, info.st_mtime_ns, info.st_size)


def _kept(db_path: Path) -> dict[str, dict]:
    """{group: {"of": its articles when it was worked out, "with": {group about the same matter: how close}}}"""
    path = path_for(db_path)
    stamp, name = _stamp(path), str(path)
    if name not in _read or _read[name][0] != stamp:
        try:
            found = json.loads(path.read_text(encoding="utf-8")) if stamp else {}
        except (OSError, ValueError) as exc:
            log.warning("%s cannot be read (%s)", path.name, type(exc).__name__)
            found = {}
        _read[name] = (stamp, found)
    return _read[name][1]


def ready(db_path: Path) -> bool:
    return bool(_stamp(path_for(db_path)))


@index.kept_until_changed
def _groups(db_path: Path, keys: list[str]) -> dict[str, dict]:
    """What a page shows of the groups ``keys`` (those there still are)."""
    with closing(index.connect(db_path)) as db:
        found = stories._members(db, keys)
    shown = {}
    for key, members in found.items():
        if members:
            central = max(members, key=lambda m: (m["score"], m["published"]))
            shown[key] = {
                "key": key,
                "title": central["title"],
                "lead_id": central["id"],
                "lead_source": central["source"],
                "count": len(members),
                **stories._summary(members),
            }
    return shown


def arcs(db_path: Path, keys: list[str], wait: bool = True) -> dict[str, list[dict]]:
    """{key: ``arc``} of several groups. ``wait``: groups that are not worked out yet are, now; else they have []."""
    kept = _kept(db_path)
    if wait and any(key not in kept for key in keys):
        refresh(db_path)
        kept = _kept(db_path)
    known = {key: kept[key]["with"] for key in keys if key in kept and kept[key]["with"]}
    groups = _groups(db_path, sorted({*known}.union(*known.values()))) if known else {}
    out: dict[str, list[dict]] = {key: [] for key in keys}
    for key, others in known.items():
        found = [
            {**groups[other], "current": other == key, "score": others.get(other, 0.0)}
            for other in (*others, key)
            if other in groups
        ]
        if key in groups and len(found) > 1:
            out[key] = sorted(found, key=lambda g: (g["oldest"], g["key"]))
    return out


def arc(db_path: Path, key: str, wait: bool = True) -> list[dict]:
    """Groups of the same developing matter as group ``key``, oldest first, this group included
    (``"current": True``); [] when there is none. Each: {"key", "title", "lead_id", "lead_source",
    "count", "current", "score", "outlet_counts", "first", "oldest", "newest_time"}."""
    return arcs(db_path, [key], wait)[key]


class _Window:
    """Every group with an article between two times, and what comparing them needs: the texts, and the
    English headlines as a corpus. The larger part of the work, and the same for all groups of a day."""

    def __init__(self, db_path: Path, low: str, high: str) -> None:
        with closing(index.connect(db_path)) as db:
            keys = [
                row[0]
                for row in db.execute(
                    """SELECT DISTINCT m.story_key FROM story_members m JOIN articles a ON a.id = m.article_id
                   WHERE a.error = '' AND a.published BETWEEN ? AND ?""",
                    (low, high),
                )
            ]
            self.groups = stories._members(db, keys)
        everyone = [m for g in self.groups.values() for m in g]
        self.bodies = stories.Bodies(db_path, everyone)
        # headlines (English pivots) for pairs in different languages
        pivoted = {m["id"]: m["pivot"] for m in everyone if m.get("pivot")}
        some_time = next(
            (d for d in (core.parse_utc(m["published"]) for m in everyone if m.get("published")) if d), None
        )
        self.items = {i: (f, some_time) for i, f in ((i, core.features(p)) for i, p in pivoted.items()) if f}
        self.corpus = core.Corpus(self.items) if self.items else None
        # whatever ties two groups, their headlines must share a name (a place, person, organisation):
        # "military base", "killed" alone tie a fire in Canada to a missile strike in Yemen
        # (a name here: capitalised in the window's headlines and never written in lower case: not "Military Base")
        seen: dict[str, set[str]] = {}
        for pivot in pivoted.values():
            for word, found in core.shapes(pivot).items():
                seen.setdefault(word, set()).update(found)
        self.names = core.name_tokens({0: seen})
        self.proper = {
            w
            for w, f in seen.items()
            if "lower" not in f and f & {"name", "quoted", "initial"} and w not in core._GENERIC
        }
        #: The names in each group's headlines; None while none of them is in English: nothing to require.
        self.named: dict[str, set[str] | None] = {}
        for key, members in self.groups.items():
            ids = [m["id"] for m in members if m["id"] in self.items]
            self.named[key] = {t for i in ids for t in self.items[i][0] if t in self.proper} if ids else None

    def tie(self, a: int, b: int) -> float:
        """How strongly two articles tie their groups: 1.0 = just enough."""
        body = self.bodies.alike(a, b)
        if body is not None:
            return body / BODY_MIN
        if self.corpus is None or a not in self.items or b not in self.items:
            return 0.0
        theirs = self.items[b][0]
        common = sum(1 for t in self.items[a][0] if t in theirs and t in self.names)
        score = self.corpus.raw(a, b)
        return score / HEADLINE_MIN if common >= 2 or (common and score >= ONE_NAME) else 0.0


def _near(db_path: Path, key: str, published: list[str], windows: dict) -> dict[str, float]:
    """The groups about the same matter as ``key`` (``published``: the times of its articles): {group: how close},
    the closest LIMIT - 1. ``windows`` is handed from one group to the next."""
    dated = [d for d in map(core.parse_utc, published) if d]
    if not dated:
        return {}
    # whole days, and none after today, so that the groups of one day share a window
    low = (min(dated) - timedelta(days=DAYS)).strftime("%Y-%m-%dT00:00:00Z")
    high = min(max(dated) + timedelta(days=DAYS), max(datetime.now(UTC), *dated)).strftime("%Y-%m-%dT23:59:59Z")
    if (low, high) not in windows:
        windows.clear()  # one at a time: they are large
        windows[low, high] = _Window(db_path, low, high)
    window = windows[low, high]
    mine = window.groups.get(key)
    if not mine:
        return {}
    my_names = window.named[key]
    found = []
    for other, members in window.groups.items():
        if other == key:
            continue
        if my_names is not None and (theirs := window.named[other]) is not None and not my_names & theirs:
            continue
        best = max((window.tie(a["id"], b["id"]) for a in mine for b in members), default=0.0)
        if best >= 1.0:
            found.append((best, other))
    found.sort(reverse=True)
    return {other: round(score, 2) for score, other in found[: LIMIT - 1]}


def refresh(db_path: Path, most: int = MOST, pause: bool = False) -> int:
    """Work out the groups that are new or have changed; returns how many. ``pause``: in the web server, rest after
    each for as long as it took."""
    with closing(index.connect(db_path)) as db:
        rows = db.execute(
            "SELECT m.story_key, a.id, a.published FROM story_members m JOIN articles a ON a.id = m.article_id "
            "WHERE a.error = '' ORDER BY a.id"
        ).fetchall()
    articles: dict[str, list[int]] = {}
    times: dict[str, list[str]] = {}
    for key, article, published in rows:
        articles.setdefault(key, []).append(article)
        times.setdefault(key, []).append(published)
    before = _kept(db_path)
    kept = {key: {**before[key], "with": dict(before[key]["with"])} for key in articles if key in before}
    todo = [key for key, members in articles.items() if key not in kept or kept[key]["of"] != members]
    todo = sorted(todo, key=lambda key: max(times[key]), reverse=True)[:most]
    # Those of one day after each other: they share the larger part of the work (_Window)
    todo.sort(key=lambda key: (min(times[key])[:10], max(times[key])[:10]))
    windows: dict = {}
    for done, key in enumerate(todo, start=1):
        began = time.monotonic()
        near = _near(db_path, key, times[key], windows)
        _tell(kept, key, near)
        kept[key] = {"of": articles[key], "with": near}
        if done % 25 == 0:
            _write(db_path, kept)
        if pause:
            time.sleep(min(time.monotonic() - began, 2.0))
    if todo or kept.keys() != before.keys():
        _write(db_path, kept)
    stories._body_cache.clear()  # the words of thousands of texts, of no use until the next collection
    return len(todo)


def _tell(kept: dict[str, dict], key: str, near: dict[str, float]) -> None:
    """The groups ``key`` turned out to be close to (or no longer) are close to it as well."""
    for other in kept[key]["with"] if key in kept else ():
        if other in kept and other not in near:
            kept[other]["with"].pop(key, None)
    for other, score in near.items():
        if other in kept:
            found = {**kept[other]["with"], key: score}
            closest = sorted(found, key=lambda k: -found[k])[: LIMIT - 1]
            kept[other]["with"] = {k: found[k] for k in closest}


def _write(db_path: Path, kept: dict[str, dict]) -> None:
    path = path_for(db_path)
    new = path.with_name(f"{path.name}.{os.getpid()}")
    try:
        new.write_text(json.dumps(kept, separators=(",", ":")), encoding="utf-8")
        os.replace(new, path)
    except OSError as exc:  # a page then has no 流れ, or an old one
        log.warning("%s cannot be written (%s)", path.name, type(exc).__name__)
        new.unlink(missing_ok=True)
