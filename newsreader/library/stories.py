"""Same news across outlets (§10): pivot headlines to English, cluster, store, query.

``refresh`` is the only writer. It
1. gives every article an English *pivot* headline: English titles as they are; other titles
   translated through the configured provider, **headlines only**, within a daily character
   budget (D-08). Pivots are stored and never translated again. With no key, over budget or
   on a provider error the title simply waits (shown on /status) — English titles still group;
2. clusters all articles that have a pivot and a publication time with ``stories_core``;
3. replaces ``story_members``. A story's key is ``s<smallest member id>``, so its URL survives
   later articles joining it.

Readers (``list_stories``, ``get_story``, ``related``) only query.
"""

from __future__ import annotations

import json
import logging
import math
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path

from newsreader.library import index, status
from newsreader.library import stories_core as core

log = logging.getLogger("newsreader.stories")

#: Clustering looks at the newest N articles; older groups stay as they were last computed.
MAX_CLUSTER_ARTICLES = 3_000
_refresh_lock = threading.Lock()

Translator = Callable[[list[str]], list[str]]


def _today() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d")


def _used_today(db) -> int:
    row = db.execute("SELECT chars FROM story_usage WHERE day = ?", (_today(),)).fetchone()
    return int(row[0]) if row else 0


def _write(db, statements) -> None:
    index._write(db, statements)


def refresh(
    db_path: Path,
    *,
    translate: Translator | None,
    enabled: bool = True,
    daily_chars: int = 8_000,
    status_path: Path | None = None,
    kept: Translator | None = None,
) -> dict:
    """Bring pivots and groups up to date. ``translate`` None = no provider key (English only);
    ``kept`` gives the English headlines already at hand ("" = none yet), which cost nothing."""
    with _refresh_lock:
        started = time.perf_counter()
        result = _refresh_locked(Path(db_path), translate, enabled, daily_chars, kept)
        result["seconds"] = round(time.perf_counter() - started, 2)
        status.update(
            "stories",
            {
                **result,
                "refreshed": status.now_iso(),
                "enabled": enabled,
                "daily_limit": daily_chars,
                "key_configured": translate is not None,
            },
            path=status_path or Path(db_path).parent / "status.json",
        )
        return result


def _refresh_locked(
    db_path: Path, translate: Translator | None, enabled: bool, daily_chars: int, kept: Translator | None = None
) -> dict:
    error = ""
    with closing(index.connect(db_path)) as db:
        # Orphans can appear if an older version (without foreign keys) deleted articles.
        _write(
            db,
            [
                ("DELETE FROM story_items WHERE article_id NOT IN (SELECT id FROM articles)", ()),
                ("DELETE FROM story_members WHERE article_id NOT IN (SELECT id FROM articles)", ()),
            ],
        )
        rows = db.execute(
            """SELECT a.id, a.title, a.published, s.title AS pivot_title, s.pivot
               FROM articles a LEFT JOIN story_items s ON s.article_id = a.id
               WHERE a.error = '' ORDER BY a.published DESC, a.id DESC"""
        ).fetchall()

        # 1. pivots for new or re-titled articles: English at once, others queued for translation.
        statements, waiting = [], []
        for row in rows:
            if row["pivot_title"] == row["title"] and (row["pivot"] is not None or not enabled):
                continue
            if row["pivot_title"] == row["title"] and row["pivot"] is None:
                waiting.append(row)
                continue
            lang = core.detect_lang(row["title"])
            if lang == "en":
                statements.append(
                    (
                        "INSERT OR REPLACE INTO story_items(article_id, title, lang, pivot, pivot_chars, pivot_at) "
                        "VALUES(?,?,?,?,0,?)",
                        (row["id"], row["title"], lang, row["title"], status.now_iso()),
                    )
                )
            else:
                statements.append(
                    (
                        "INSERT OR REPLACE INTO story_items(article_id, title, lang, pivot, pivot_chars, pivot_at) "
                        "VALUES(?,?,?,NULL,0,'')",
                        (row["id"], row["title"], lang),
                    )
                )
                waiting.append(row)
        _write(db, statements)

        translated = 0
        if enabled and kept is not None and waiting:
            now = status.now_iso()
            found = [(row, pivot) for row, pivot in zip(waiting, kept([row["title"] for row in waiting])) if pivot]
            _write(
                db,
                [
                    ("UPDATE story_items SET pivot=?, pivot_at=? WHERE article_id=?", (pivot, now, row["id"]))
                    for row, pivot in found
                ],
            )
            done = {row["id"] for row, _ in found}
            waiting, translated = [row for row in waiting if row["id"] not in done], len(found)
        used = _used_today(db)
        if enabled and translate is not None and waiting:
            budget = max(0, daily_chars - used)
            batch, size = [], 0
            for row in waiting:  # newest first
                cost = len(row["title"])
                if size + cost > budget:
                    break
                batch.append(row)
                size += cost
            if batch:
                try:
                    pivots = translate([row["title"] for row in batch])
                    now = status.now_iso()
                    _write(
                        db,
                        [
                            (
                                "UPDATE story_items SET pivot=?, pivot_chars=?, pivot_at=? WHERE article_id=?",
                                (pivot or row["title"], len(row["title"]), now, row["id"]),
                            )
                            for row, pivot in zip(batch, pivots)
                        ]
                        + [
                            (
                                "INSERT INTO story_usage(day, chars) VALUES(?, ?) "
                                "ON CONFLICT(day) DO UPDATE SET chars = chars + excluded.chars",
                                (_today(), size),
                            )
                        ],
                    )
                    translated, used = translated + len(batch), used + size
                except Exception as exc:  # provider down / quota: titles wait for the next refresh
                    error = str(exc)[:200] if exc.__class__.__name__ == "TranslationError" else type(exc).__name__
                    log.warning("Headline translation failed: %s", error)

        # 2. cluster everything that has a pivot and a time.
        items, shapes = {}, {}
        for row in db.execute(
            """SELECT a.id, a.published, s.pivot FROM articles a JOIN story_items s ON s.article_id = a.id
                   WHERE a.error = '' AND s.pivot IS NOT NULL AND a.published != ''
                   ORDER BY a.published DESC LIMIT ?""",
            (MAX_CLUSTER_ARTICLES,),
        ):
            moment = core.parse_utc(row["published"])
            feats = core.features(row["pivot"])
            if moment and feats:
                items[row["id"]] = (feats, moment)
                shapes[row["id"]] = core.shapes(row["pivot"])
        forbidden = {(row[0], row[1]) for row in db.execute("SELECT a, b FROM story_exclusions")}
        # Two articles in one language whose texts share almost nothing are different news, however
        # alike their headlines (D-75: 「日相高市」 tied a spy arrest, an Okinawa case and more)
        bodies = Bodies(
            db_path,
            [
                dict(row)
                for row in db.execute(
                    f"SELECT id, title, published FROM articles WHERE id IN ({','.join('?' * len(items))})",
                    tuple(items),
                )
            ],
        )

        def apart(a: int, b: int) -> bool:
            if min(bodies.size(a), bodies.size(b)) < BODY_APART_TERMS:
                return False
            alike = bodies.alike(a, b)
            return alike is not None and alike < BODY_APART

        clusters = core.cluster(items, shapes, forbidden, apart) if len(items) > 1 else []
        joins = [
            (row[0], row[1])
            for row in db.execute("SELECT a, b FROM story_joins")
            if row[0] in items and row[1] in items
        ]
        clusters = _apply_joins(clusters, joins, forbidden)

        # 3. replace the groups of the articles that took part in this run.
        statements = (
            [("DELETE FROM story_members WHERE article_id IN (%s)" % ",".join("?" * len(items)), tuple(items))]
            if items
            else []
        )
        for members in clusters:
            key = f"s{min(members)}"
            statements += [
                (
                    "INSERT OR REPLACE INTO story_members(article_id, story_key, score) VALUES(?,?,?)",
                    (article_id, key, round(score, 4)),
                )
                for article_id, score in members.items()
            ]
        # A group computed before may straddle the clustering window (newest MAX_CLUSTER_ARTICLES):
        # its newer members were just regrouped; never leave the rest as a one-article "group".
        statements.append(
            (
                "DELETE FROM story_members WHERE story_key IN (SELECT story_key FROM story_members "
                "GROUP BY story_key HAVING COUNT(*) < 2)",
                (),
            )
        )
        _write(db, statements)

        pending = db.execute("SELECT COUNT(*) FROM story_items WHERE pivot IS NULL").fetchone()[0]
        multi = db.execute(
            """SELECT COUNT(*) FROM (SELECT m.story_key FROM story_members m JOIN articles a ON a.id = m.article_id
               GROUP BY m.story_key HAVING COUNT(DISTINCT a.source) > 1)"""
        ).fetchone()[0]
    return {
        "groups": len(clusters),
        "multi_outlet": multi,
        "pending": pending,
        "translated": translated,
        "chars_today": used,
        "error": error,
    }


#: The similarity recorded for an article the reader put into a group (D-72): above the
#: "closely matched" lines, since the reader confirmed it.
JOINED_SCORE = 0.3
#: A reader's joins may make a group somewhat larger than automatic grouping does (core.MAX_CLUSTER).
JOINED_MAX = 16


def _apply_joins(
    clusters: list[dict[int, float]], joins: list[tuple[int, int]], forbidden: set[tuple[int, int]]
) -> list[dict[int, float]]:
    """Merge the groups (or lone articles) of every pair the reader said is the same news,
    unless that would put a pair the reader separated into one group."""
    owner = {article: index for index, members in enumerate(clusters) for article in members}
    groups = [dict(members) for members in clusters]
    for a, b in joins:
        for article in (a, b):
            if article not in owner:
                owner[article] = len(groups)
                groups.append({article: JOINED_SCORE})
        ga, gb = owner[a], owner[b]
        if ga == gb or len(groups[ga]) + len(groups[gb]) > JOINED_MAX:
            continue
        if any((min(x, y), max(x, y)) in forbidden for x in groups[ga] for y in groups[gb]):
            continue
        for article, score in groups[gb].items():
            groups[ga][article] = max(score, JOINED_SCORE) if article in (a, b) else score
            owner[article] = ga
        groups[ga][a] = max(groups[ga][a], JOINED_SCORE)
        groups[gb] = {}
    return [members for members in groups if len(members) > 1]


def join(db_path: Path, article_id: int, other_id: int) -> bool:
    """The reader says two articles are the same news: remember the pair (and forget an earlier
    "別のニュース" between exactly these two). Returns False when either article is unknown."""
    if article_id == other_id:
        return False
    a, b = min(article_id, other_id), max(article_id, other_id)
    with closing(index.connect(db_path)) as db:
        if db.execute("SELECT COUNT(*) FROM articles WHERE id IN (?, ?)", (a, b)).fetchone()[0] != 2:
            return False
        _write(
            db,
            [
                ("INSERT OR IGNORE INTO story_joins(a, b, created) VALUES(?,?,?)", (a, b, status.now_iso())),
                ("DELETE FROM story_exclusions WHERE a = ? AND b = ?", (a, b)),
            ],
        )
    return True


# ---- queries -----------------------------------------------------------------


def _members(db, keys: list[str]) -> dict[str, list[dict]]:
    if not keys:
        return {}
    rows = db.execute(
        f"""SELECT m.story_key, m.score, a.id, a.source, a.title, a.published, a.lead, a.thumb_src, s.pivot, s.lang
            FROM story_members m JOIN articles a ON a.id = m.article_id
            LEFT JOIN story_items s ON s.article_id = a.id
            WHERE m.story_key IN ({",".join("?" * len(keys))}) AND a.error = ''
            ORDER BY a.published DESC, a.id DESC""",
        keys,
    ).fetchall()
    grouped: dict[str, list[dict]] = {key: [] for key in keys}
    for row in rows:
        grouped[row["story_key"]].append(dict(row))
    return grouped


@index.kept_until_changed
def list_stories(
    db_path: Path,
    scope: str = "multi",
    page: int = 1,
    per_page: int = 20,
    query: str = "",
    english: str = "",
    keys: list[str] | None = None,
) -> dict:
    """Groups, newest first. scope "multi" = reported by more than one outlet; "all" = any group.
    ``query`` keeps the groups with an article that matches it (as in the article search);
    ``keys`` only those groups (数字が違う, D-67)."""
    having = "HAVING COUNT(DISTINCT a.source) > 1" if scope != "all" else ""
    page = min(max(1, page), index.MAX_PAGE)
    query = query.strip()[:100]
    found = index.found(db_path, query, english) if query else {"ids": [], "loose": False}
    with closing(index.connect(db_path)) as db:
        restrict, params = "", []
        if query:
            restrict = f" AND m.story_key IN (SELECT story_key FROM story_members WHERE article_id IN {index.AMONG})"
            params = [json.dumps(found["ids"])]
        if keys is not None:
            restrict += f" AND m.story_key IN ({','.join('?' * len(keys)) or 'NULL'})"
            params = params + list(keys)
        base = f"""SELECT m.story_key, MAX(a.published) AS newest, COUNT(*) AS n, COUNT(DISTINCT a.source) AS outlets
                   FROM story_members m JOIN articles a ON a.id = m.article_id WHERE a.error = ''{restrict}
                   GROUP BY m.story_key {having}"""
        total = db.execute(f"SELECT COUNT(*) FROM ({base})", params).fetchone()[0]
        heads = db.execute(
            f"{base} ORDER BY newest DESC LIMIT ? OFFSET ?", params + [per_page, (page - 1) * per_page]
        ).fetchall()
        members = _members(db, [h["story_key"] for h in heads])
    stories = []
    for h in heads:
        group = members.get(h["story_key"], [])
        central = max(group, key=lambda m: (m["score"], m["published"])) if group else None
        lead_id = central["id"] if central else 0
        stories.append(
            {
                "key": h["story_key"],
                "newest": h["newest"],
                "count": h["n"],
                "outlets": h["outlets"],
                "members": group,
                "lead_title": central["title"] if central else "",
                "lead_source": central["source"] if central else "",
                "lead_id": lead_id,
                "preview": preview(group, lead_id),
                **_summary(group),
            }
        )
    return {
        "stories": stories,
        "total": total,
        "page": page,
        "pages": max(1, -(-total // per_page)),
        "scope": scope,
        "query": query,
        "loose": found["loose"],
    }


def lead_for_reader(story: dict, language: str) -> dict:
    """Head a group with an article written in the reader's language when it has one (a British
    reader sees the BBC's own headline rather than a translation of Yonhap's): the most central
    such member, ties to the newest. ``language`` is a source language ("en", "ko", "zh"); a
    Japanese page, or a group with no article in it, keeps its most central member."""
    from newsreader.branding import source_language

    if not language or source_language(story.get("lead_source")) == language:
        return story
    own = [m for m in story.get("members") or [] if source_language(m.get("source")) == language]
    if not own:
        return story
    best = max(own, key=lambda m: (m.get("score") or 0, m.get("published") or ""))
    story.update(lead_title=best["title"], lead_id=best["id"], lead_source=best["source"])
    if "preview" in story:
        story["preview"] = preview(story["members"], best["id"])
    return story


#: Headlines shown under the lead on the list page; the rest are on the group page.
PREVIEW_HEADLINES = 3


def preview(members: list[dict], lead_id: int, limit: int = PREVIEW_HEADLINES) -> list[dict]:
    """Headlines to show under the lead: first the newest article of every *other* outlet (how
    the others headlined it), then the newest remaining ones. ``members`` is newest first."""
    lead = next((m for m in members if m["id"] == lead_id), None)
    rest = [m for m in members if m["id"] != lead_id]
    seen = {lead["source"]} if lead else set()
    chosen: list[dict] = []
    for member in rest:
        if member["source"] not in seen:
            seen.add(member["source"])
            chosen.append(member)
    chosen += [m for m in rest if m not in chosen]
    return chosen[:limit]


def _summary(members: list[dict]) -> dict:
    """Outlets (most articles first), first report and the time span of a group."""
    counts: dict[str, int] = {}
    for member in members:
        counts[member["source"] or "未分類"] = counts.get(member["source"] or "未分類", 0) + 1
    dated = sorted((m for m in members if m.get("published")), key=lambda m: (m["published"], m["id"]))
    return {
        "outlet_counts": sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].casefold())),
        "first": dated[0] if dated else None,
        "oldest": dated[0]["published"] if dated else "",
        "newest_time": dated[-1]["published"] if dated else "",
    }


def exclude(db_path: Path, article_id: int, key: str) -> int:
    """The reader says ``article_id`` is not the same news as the rest of group ``key``: remember
    every such pair (never grouped again). Returns the number of new pairs; the caller re-groups."""
    with closing(index.connect(db_path)) as db:
        others = [
            row[0]
            for row in db.execute(
                "SELECT article_id FROM story_members WHERE story_key = ? AND article_id != ?", (key, article_id)
            )
        ]
        if (
            not others
            or db.execute(
                "SELECT 1 FROM story_members WHERE story_key = ? AND article_id = ?", (key, article_id)
            ).fetchone()
            is None
        ):
            return 0
        before = db.execute("SELECT COUNT(*) FROM story_exclusions").fetchone()[0]
        _write(
            db,
            [
                (
                    "INSERT OR IGNORE INTO story_exclusions(a, b, created) VALUES(?,?,?)",
                    (min(article_id, other), max(article_id, other), status.now_iso()),
                )
                for other in others
            ]
            + [
                ("DELETE FROM story_joins WHERE a = ? AND b = ?", (min(article_id, other), max(article_id, other)))
                for other in others
            ]
            + [("DELETE FROM story_members WHERE article_id = ?", (article_id,))],
        )
        return db.execute("SELECT COUNT(*) FROM story_exclusions").fetchone()[0] - before


def exclusion_count(db_path: Path) -> int:
    with closing(index.connect(db_path)) as db:
        return db.execute("SELECT COUNT(*) FROM story_exclusions").fetchone()[0]


def join_count(db_path: Path) -> int:
    with closing(index.connect(db_path)) as db:
        return db.execute("SELECT COUNT(*) FROM story_joins").fetchone()[0]


def clear_joins(db_path: Path) -> int:
    with closing(index.connect(db_path)) as db:
        count = db.execute("SELECT COUNT(*) FROM story_joins").fetchone()[0]
        _write(db, [("DELETE FROM story_joins", ())])
        return count


def clear_exclusions(db_path: Path) -> int:
    with closing(index.connect(db_path)) as db:
        count = db.execute("SELECT COUNT(*) FROM story_exclusions").fetchone()[0]
        _write(db, [("DELETE FROM story_exclusions", ())])
        return count


def get_story(db_path: Path, key: str) -> dict | None:
    """One group with its members split into columns per outlet."""
    with closing(index.connect(db_path)) as db:
        members = _members(db, [key]).get(key, [])
    if not members:
        return None
    columns: dict[str, list[dict]] = {}
    for member in members:
        columns.setdefault(member["source"] or "未分類", []).append(member)
    # Heading: the most central member (highest mean similarity), ties to the newest.
    central = max(members, key=lambda m: (m["score"], m["published"]))
    timeline = sorted(members, key=lambda m: (m["published"], m["id"]))
    return {
        "key": key,
        "members": members,
        "columns": sorted(columns.items(), key=lambda kv: kv[0].casefold()),
        "newest": members[0]["published"],
        "lead_title": central["title"],
        "lead_id": central["id"],
        "lead_source": central["source"],
        "timeline": timeline,
        "languages": languages(members),
        **_summary(members),
    }


def first_article(key: str) -> int | None:
    """The article a group's key is named after (the smallest id in it), None for no key of ours."""
    number = key.removeprefix("s")
    return int(number) if key != number and number.isascii() and number.isdecimal() and len(number) < 19 else None


def group_of(db_path: Path, article_id: int) -> str | None:
    """The key of the group an article is in. Two groups that turn out to be the same news go on as one, under the
    older key: a link to the other finds it by this."""
    with closing(index.connect(db_path)) as db:
        row = db.execute("SELECT story_key FROM story_members WHERE article_id = ?", (article_id,)).fetchone()
    return row["story_key"] if row else None


#: Headline language (story_items.lang) -> translation target code.
LANG_TARGETS = {"en": "en", "zh": "zh-hant", "ko": "ko", "ja": "ja"}


def languages(members: list[dict]) -> list[dict]:
    """The languages of a group, for "read them all in one outlet's language": each with its
    target code and outlets, most articles first. Sets ``lang_target`` on every member."""
    found: dict[str, dict] = {}
    for member in members:
        target = LANG_TARGETS.get(member.get("lang") or "", "")
        member["lang_target"] = target
        if target:
            entry = found.setdefault(target, {"target": target, "outlets": [], "count": 0})
            entry["count"] += 1
            source = member["source"] or "未分類"
            if source not in entry["outlets"]:
                entry["outlets"].append(source)
    return sorted(found.values(), key=lambda e: (-e["count"], e["target"]))


def headline_language(db_path: Path, article_id: int) -> str:
    """ "en" / "zh" / "ko" / "ja" / "other" as detected for grouping ("" when not known yet)."""
    with closing(index.connect(db_path)) as db:
        row = db.execute("SELECT lang FROM story_items WHERE article_id = ?", (article_id,)).fetchone()
    return row[0] if row else ""


@index.kept_until_changed
def badges(db_path: Path, article_ids: list[int]) -> dict[int, dict]:
    """For list cards: {article_id: {"key", "count", "outlets"}} for articles in a multi-outlet group."""
    if not article_ids:
        return {}
    marks = ",".join("?" * len(article_ids))
    with closing(index.connect(db_path)) as db:
        rows = db.execute(
            f"""SELECT m.article_id, g.story_key, g.n, g.outlets FROM story_members m
                JOIN (SELECT m2.story_key, COUNT(*) AS n, COUNT(DISTINCT a.source) AS outlets
                      FROM story_members m2 JOIN articles a ON a.id = m2.article_id WHERE a.error = ''
                      GROUP BY m2.story_key) g ON g.story_key = m.story_key
                WHERE m.article_id IN ({marks}) AND g.outlets > 1""",
            list(article_ids),
        ).fetchall()
    return {row[0]: {"key": row[1], "count": row[2], "outlets": row[3]} for row in rows}


def related(db_path: Path, article_id: int) -> dict | None:
    """The other articles grouped with ``article_id`` (None when it is in no group)."""
    with closing(index.connect(db_path)) as db:
        row = db.execute("SELECT story_key FROM story_members WHERE article_id = ?", (article_id,)).fetchone()
        if row is None:
            return None
        members = _members(db, [row["story_key"]]).get(row["story_key"], [])
    others = [m for m in members if m["id"] != article_id]
    return {"key": row["story_key"], "members": others} if others else None


#: The paragraphs of an article that its text is compared by.
BODY_PARAGRAPHS = 8
#: D-75: same-language articles below this text similarity are not grouped (measured on the live
#: library: different news 0.014-0.045, the same news from 0.07; on the labelled set from 0.10)...
BODY_APART = 0.045
#: ...when both have enough text to judge (distinct terms in the opening paragraphs).
BODY_APART_TERMS = 40
_body_cache: dict[tuple[int, str], tuple[str, dict[str, float]]] = {}


def _body_terms(db_path: Path, article: dict, content: dict | None = None) -> tuple[str, dict[str, float]]:
    """(language, term -> 1 + log count) of the opening paragraphs (``content``: already read)."""
    key = (article["id"], article["published"] or "")
    if key not in _body_cache:
        if len(_body_cache) > 4000:
            _body_cache.clear()
        content = content or index.get_content(db_path, article["id"]) or {"paragraphs": []}
        lang = core.detect_lang(article["title"])
        counts = core.body_terms("\n".join(content["paragraphs"][:BODY_PARAGRAPHS]), lang)
        # 語は intern、重みは回数ごとに 1 つの float を使い回す: 20 日分（約 4000 本）を持つと、
        # 語と重みが記事ごとの別オブジェクトでサーバーの 100 MB 以上を占めていた（2026-11-30）
        _body_cache[key] = (lang, {sys.intern(t): _weight(c) for t, c in counts.items()})
    return _body_cache[key]


_weights: dict[int, float] = {}


def _weight(count: int) -> float:
    """1 + log(count)。同じ回数には同じ float オブジェクト。"""
    found = _weights.get(count)
    if found is None:
        found = _weights.setdefault(count, 1 + math.log(count))
    return found


class Bodies:
    """The opening paragraphs of articles, to say how alike two of them are: the cosine of their words, a word weighing
    more the fewer of the given articles in the same language have it ("했다", "表示" are in every Korean / Chinese
    article, rare among all)."""

    def __init__(self, db_path: Path, articles: list[dict]):
        # まだ持っていない本文は 1 回の接続でまとめて読む（記事ごとに接続すると 1,500 本で 0.4 秒）
        missing = [a["id"] for a in articles if (a["id"], a["published"] or "") not in _body_cache]
        contents = index.get_contents(db_path, missing) if missing else {}
        self.terms = {a["id"]: _body_terms(db_path, a, contents.get(a["id"])) for a in articles}
        having: dict[str, Counter] = {}
        docs: Counter = Counter()
        for lang, tf in self.terms.values():
            docs[lang] += 1
            having.setdefault(lang, Counter()).update(tf.keys())
        self.rare = {
            lang: {t: math.log((docs[lang] + 1) / (count + 0.5)) ** 2 for t, count in counts.items()}
            for lang, counts in having.items()
        }
        self.lengths: dict[int, float] = {}

    def size(self, article_id: int) -> int:
        return len(self.terms[article_id][1]) if article_id in self.terms else 0

    def _length(self, article_id: int) -> float:
        if article_id not in self.lengths:
            lang, tf = self.terms[article_id]
            rare = self.rare[lang]
            self.lengths[article_id] = math.sqrt(sum([w * w * rare[t] for t, w in tf.items()])) or 1.0
        return self.lengths[article_id]

    def alike(self, a: int, b: int) -> float | None:
        """None when the two are in different languages (or one has no text)."""
        (lang, small), (other, big) = self.terms[a], self.terms[b]
        if lang != other or not small or not big:
            return None
        if len(small) > len(big):
            small, big = big, small
        rare = self.rare[lang]
        shared = sum([w * big[t] * rare[t] for t, w in small.items() if t in big])
        return shared / (self._length(a) * self._length(b))
