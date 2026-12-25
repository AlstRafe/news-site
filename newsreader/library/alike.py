"""似た記事 (D-66): articles of other outlets whose English headlines resemble an article's, looser than grouping
(core.PAIR_THRESHOLD), for the reader to judge.

All headlines are read once per state of the index, and an article is compared only with those that share a name with
it (the others are no answer anyway). Weighing the words of the three days around it anew for each article that was
opened took a hundred times as long.
"""

from __future__ import annotations

import math
import sys
import threading
from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from newsreader.library import index
from newsreader.library import stories_core as core

SIMILAR_MIN = 0.2
SIMILAR_HOURS = 72


class _Weighed(core.Corpus):
    """Some headlines of a corpus, their words weighed as in all of it: ``words_in`` says in how many of the ``n``."""

    def __init__(self, features: dict[int, dict[str, float]], words_in: dict[str, int], n: int):
        self.vectors, self.norms, self.mass = {}, {}, {}
        for i, words in features.items():
            vector = {w: (math.log((n + 1) / (words_in[w] + 1)) + 1.0) * boost for w, boost in words.items()}
            self.vectors[i] = vector
            self.norms[i] = math.sqrt(sum(w * w for w in vector.values())) or 1.0
            self.mass[i] = sum(vector.values()) or 1.0


class Headlines:
    """The English headlines of every article, in the order they were published."""

    def __init__(self, db_path: Path, before: Headlines | None = None):
        with closing(index.connect(db_path)) as db:
            self.rows = db.execute(
                "SELECT a.id, a.source, a.title, a.published, s.pivot, m.story_key FROM articles a "
                "JOIN story_items s ON s.article_id = a.id LEFT JOIN story_members m ON m.article_id = a.id "
                "WHERE a.error = '' AND s.pivot IS NOT NULL AND a.published != '' "
                "ORDER BY a.published, a.mtime, a.id DESC"
            ).fetchall()
            self.apart = {frozenset(pair) for pair in db.execute("SELECT a, b FROM story_exclusions")}
        self.published = [row["published"] for row in self.rows]
        self.places = {row["id"]: place for place, row in enumerate(self.rows)}
        read = before.read if before else {}
        #: headline -> (its words with their weight, those that are names)
        self.read = {row["pivot"]: read.get(row["pivot"]) or _words(row["pivot"]) for row in self.rows}
        self.having: dict[str, list[int]] = defaultdict(list)
        self.naming: dict[str, list[int]] = defaultdict(list)
        for place, row in enumerate(self.rows):
            words, names = self.read[row["pivot"]]
            for word in words:
                self.having[word].append(place)
            for name in names:
                self.naming[name].append(place)
        if before is None:  # thousands at once: what these functions keep of them (14 MB) is all here
            for kept in (core.features, core.shapes, core._token_list):
                kept.cache_clear()

    def like(self, article_id: int, limit: int) -> list[dict]:
        at = self.places.get(article_id)
        moment = core.parse_utc(self.published[at]) if at is not None else None
        if moment is None:
            return []
        me = self.rows[at]
        around = timedelta(hours=SIMILAR_HOURS)
        first = bisect_left(self.published, (moment - around).strftime("%Y-%m-%dT%H:%M:%SZ"))
        end = bisect_right(self.published, (moment + around).strftime("%Y-%m-%dT%H:%M:%SZ"))

        def within(places: list[int]) -> list[int]:
            return places[bisect_left(places, first) : bisect_left(places, end)]

        named = {place for name in self.read[me["pivot"]][1] for place in within(self.naming[name])}
        others = [
            place
            for place in sorted(named, reverse=True)
            if (row := self.rows[place])["source"] != me["source"]
            and not (me["story_key"] and row["story_key"] == me["story_key"])
            and frozenset((article_id, row["id"])) not in self.apart
        ]
        if not others:
            return []
        features = {place: self.read[self.rows[place]["pivot"]][0] for place in (at, *others)}
        words_in = {
            word: bisect_left(places, end) - bisect_left(places, first)
            for word in set().union(*features.values())
            for places in (self.having[word],)
        }
        corpus = _Weighed(features, words_in, end - first)
        found = [
            {**{key: self.rows[place][key] for key in ("id", "source", "title", "published")}, "score": round(score, 2)}
            for place in others
            if (score := corpus.raw(at, place)) >= SIMILAR_MIN
        ]
        found.sort(key=lambda item: -item["score"])
        return found[:limit]


def _words(pivot: str) -> tuple[dict[str, float], tuple[str, ...]]:
    names = (word for word, shapes in core.shapes(pivot).items() if shapes & {"name", "quoted"})
    return {sys.intern(word): weight for word, weight in core.features(pivot).items()}, tuple(map(sys.intern, names))


_kept: dict[str, tuple[tuple, Headlines]] = {}
_reading = threading.Lock()


def headlines(db_path: Path) -> Headlines:
    """The headlines of ``db_path``, read again when the index changed. One request reads them, the others wait."""
    stamp, name = index.db_stamp(db_path), str(db_path)
    kept = _kept.get(name)
    if kept is None or kept[0] != stamp:
        with _reading:
            stamp, kept = index.db_stamp(db_path), _kept.get(name)
            if kept is None or kept[0] != stamp:
                kept = _kept[name] = (stamp, Headlines(db_path, kept[1] if kept else None))
    return kept[1]


def similar(db_path: Path, article_id: int, limit: int = 5) -> list[dict]:
    """Articles of other outlets whose English headlines resemble this one's, within three days, that are not in its
    group: [{"id", "source", "title", "published", "score"}], the most alike first."""
    return headlines(db_path).like(article_id, limit)
