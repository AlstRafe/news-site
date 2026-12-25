"""What happens after articles change: index, then same-news groups.

Used by the collector (right after each collection) and by the web app's background sync
(when files changed). A failure of the grouping step never fails the indexing step, and
neither ever fails a collection (§12).
"""

from __future__ import annotations

import functools
import hashlib
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from newsreader.library import (
    alike,
    arcs,
    compare,
    facts_watch,
    figures,
    index,
    provenance,
    search,
    status,
    stories,
    stories_core,
)

log = logging.getLogger("newsreader.pipeline")


def _code_of(*modules) -> str:
    digest = hashlib.sha256()
    for module in modules:
        digest.update(Path(module.__file__).read_bytes())
    return digest.hexdigest()[:16]


#: The code that makes the groups, read when this process loaded it: a deploy that changes it makes the web server
#: regroup at its next start (``after_sync``).
GROUPING_CODE = _code_of(stories, stories_core)
#: The code that compares their figures: a deploy that changes only this compares them again, without regrouping.
FIGURES_CODE = _code_of(facts_watch, compare, figures)
#: Code -> the code before it that makes the same groups (it was only made faster, or something else in those files
#: changed): regrouping for that would cost the server 40 s of its CPU and 300 MB for nothing.
SAME_GROUPS: dict[str, tuple[str, ...]] = {"8e15743250645970": ("398c6f0fd7ca1c13",)}


def refresh_stories(db_path: Path, status_path: Path | None = None) -> dict | None:
    """Re-group with the current settings; headline translation only if a key is configured."""
    from newsreader.services import headlines
    from newsreader.services.settings import SecretStoreError, get_story_settings
    from newsreader.services.translation import provider_ready, translate_titles_to_english

    settings = get_story_settings()
    try:
        translate = translate_titles_to_english if provider_ready() else None
    except SecretStoreError:
        translate = None
    try:
        result = stories.refresh(
            db_path,
            translate=translate,
            enabled=settings["stories_enabled"],
            daily_chars=settings["stories_daily_chars"],
            status_path=status_path,
            kept=headlines.english,
        )
    except Exception:
        log.exception("Same-news grouping failed")
        return None
    status_path = status_path or Path(db_path).parent / "status.json"
    status.update("stories", {"code": GROUPING_CODE}, path=status_path)
    if settings["stories_enabled"]:
        refresh_facts(db_path, status_path)
        try:
            status.update("stories", {"arcs": arcs.refresh(db_path)}, path=status_path)
        except Exception:
            log.exception("Finding the groups of the same matter failed")
    return result


def groups_current(status_path: Path) -> bool:
    """Whether the stored groups were made by this code after the last indexing pass (status.json),
    so that regrouping now would make them again as they are."""
    data = status.read(status_path)
    made = data.get("stories") or {}
    synced = (data.get("library") or {}).get("synced", "")
    codes = (GROUPING_CODE, *SAME_GROUPS.get(GROUPING_CODE, ()))
    return bool(made.get("refreshed")) and made.get("code") in codes and made["refreshed"] >= synced


def after_sync(result: dict, db_path: Path, status_path: Path) -> dict | None:
    """The web server's step after an index pass that changed articles, and after its first pass.

    The first pass after a start finds nothing new as a rule (the collector indexes and regroups what
    it saves), and regrouping then cost a small server ~40 s of its whole CPU and 300 MB of memory
    on every deploy. So it is left out while the stored groups are current (``groups_current``)."""
    if not (result.get("added") or result.get("updated") or result.get("removed")) and groups_current(status_path):
        log.info("Same-news groups are current: not regrouped")
        if (status.read(status_path).get("facts") or {}).get("code") != FIGURES_CODE:
            refresh_facts(db_path, status_path)
        return None
    return refresh_stories(db_path, status_path)


#: Without a change the pages are opened again this often (web/kept.py keeps one for twice as long).
PAGES_SECONDS = 900.0
#: How often the server looks whether there is a change (a few stat calls): whoever comes before it has made the pages
#: again waits for theirs.
LOOK_SECONDS = 5.0


def keep_warm(
    db_path: Path,
    interval: float = LOOK_SECONDS,
    templates=None,
    pages: Callable | None = None,
    later: Callable | None = None,
    made_of: Callable | None = None,
    collecting: Callable[[], bool] = lambda: False,
) -> threading.Event:
    """In the web server: prepare what the pages ask for whenever the groups change (the
    collector regroups in its own process, so this looks rather than waits to be told). Each
    round is cheap when nothing changed. Returns what is set once the first round is done: a new
    version takes over from the one that runs only then (hosting.site ``ready``).

    pages: opens the pages visitors come to first (web.open_pages). They come before everything else, at the start
    and after each change: the first visitor after a deploy waited 10 to 20 seconds on the VM, for these pages and
    for the rest of this work, which now rests as long as it works. ``later``: opens more of them, after the rest.
    ``made_of``: what the pages are made of besides the index (web/kept.py ``data``). Without a change they are opened
    every ``PAGES_SECONDS``: what they say of the last 24 hours moves on.
    ``collecting()``: whether the collector is at work now. Its changes come one after the other (articles, headlines,
    groups, figures), so all of this is done once, when it is through.
    templates: the app's Jinja environment, compiled once at the start so that the first visitor to a page
    does not wait for it (about 0.3 s per page on a fast PC, seconds on the VM)."""

    def prepare(what: str, work: Callable) -> bool:
        try:
            work()
            return True
        except Exception:
            log.exception("Preparing %s failed", what)
            return False

    first_round = threading.Event()

    def loop() -> None:
        started, warmed = True, None
        opened, of = 0.0, None  # when the pages were opened last, and what they were made of
        while True:
            if not started and collecting():
                time.sleep(interval)
                continue
            now, data = index.db_stamp(db_path), made_of() if made_of is not None else None
            again = now != warmed or data != of or time.monotonic() - opened >= PAGES_SECONDS
            if again:  # else nothing to prepare (no query at all)
                if pages is not None:
                    prepare("pages", pages)
                prepare("the search", functools.partial(_rested, search.texts, db_path))
            if now != warmed:
                if started and templates is not None:
                    for name in templates.list_templates(extensions=["html"]):
                        prepare(name, functools.partial(_rested, templates.get_template, name))
                started = False
                if prepare("似た記事", functools.partial(_rested, alike.headlines, db_path)) and prepare(
                    "媒体くらべ", functools.partial(provenance.profiles, db_path)
                ):
                    warmed = now
                if not arcs.ready(db_path):  # else whoever makes the groups does it (refresh_stories)
                    prepare("続報", functools.partial(arcs.refresh, db_path, most=60, pause=True))
            if again:
                if later is not None:
                    prepare("the other pages", later)
                opened, of = time.monotonic(), data
            first_round.set()
            time.sleep(interval)

    threading.Thread(target=loop, name="warm-pages", daemon=True).start()
    return first_round


def _rested(work: Callable, *args):
    """``work``, then a rest as long as it took: background work that lets a visitor's page go first."""
    began = time.monotonic()
    made = work(*args)
    time.sleep(min(time.monotonic() - began, 2.0))
    return made


def refresh_facts(db_path: Path, status_path: Path | None = None) -> dict | None:
    """Compare the counts of people in new multi-outlet groups (D-59, D-65: no translation);
    never fails the caller."""
    try:
        result = facts_watch.refresh(db_path)
    except Exception:
        log.exception("Comparing figures failed")
        return None
    status.update(
        "facts",
        {**result, "refreshed": status.now_iso(), "code": FIGURES_CODE},
        path=status_path or Path(db_path).parent / "status.json",
    )
    return result


def refresh(library_root: Path, db_path: Path, status_path: Path | None = None) -> dict:
    result = {"index": None, "stories": None}
    try:
        result["index"] = index.sync(library_root, db_path, force=True)
    except Exception:
        log.exception("Index sync failed")
        return result
    result["stories"] = refresh_stories(db_path, status_path)
    return result
