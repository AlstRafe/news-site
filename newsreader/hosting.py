"""News Site as one site of another server: on this PC, the Home Page project's server.

That server (``~/Documents/Claude/Home Page``, homepage/server.py) owns the address: it listens on
port 5000, lists the sites on "/", and calls ``site`` once at its start through its sites.toml
(``python = "../News Site/work/app"``, ``entry = "newsreader.hosting:site"``). It restarts into
new News Site code when ``version`` changes (a deployment writes VERSION) and reinstalls the
packages when requirements.txt changed.

Hosted, News Site does not start a server of its own: its start at logon is turned off and
``instance/hosted.json`` tells launcher.py where the site is served instead. Run on its own
(another PC, a test build), app.py serves it as before (newsreader.portal).
"""

from __future__ import annotations

import json
import os
from urllib.parse import quote

from newsreader import branding, i18n, paths

#: Under the mount, for crawlers to leave alone.
DISALLOW = ("/api/",)
#: Old addresses answered as they are (test builds POST to the relay at a fixed URL).
LEGACY_DIRECT = ("/relay/",)
#: Written here while another server hosts News Site (read by launcher.py).
HOSTED_PATH = paths.INSTANCE_DIR / "hosted.json"
#: Headlines the host's front page shows.
PREVIEW = 5
#: What the host's search over all its sites finds here: these pages by their name, and this many articles.
PAGES = (
    ("読み比べ", "/stories"),
    ("今日のまとめ", "/digest"),
    ("媒体くらべ", "/outlets"),
    ("ニュース地図", "/map"),
    ("話題の時系列", "/timeline"),
    ("保存した記事", "/saved"),
    ("読書の記録", "/reading"),
    ("読み方診断", "/survey"),
)
FOUND = 5


def site(mount: str = "/news", host: dict | None = None) -> dict:
    """News Site for a host server, served under ``mount``. ``host``: ``{"port": int, "addresses": [...],
    "names": [...], "urls": [...]}``, where and under which names the host answers.

    Returns the WSGI ``app`` and what the host's front page shows: ``name``, ``subtitle``,
    ``preview(lang)`` (the stories several outlets carried, and how fresh the collection is, in the
    visitor's language: newsreader/i18n.py), ``find(words, lang)`` (for the host's search over all its sites),
    ``disallow`` (for robots.txt), ``legacy`` (old addresses: the host redirects unknown ones under the
    mount and passes these prefixes as they are), ``version()`` (the deployed version) and ``ready(seconds)``
    (waits at most that long until the pages people come to are made)."""
    from newsreader.services.preset import import_relay_token
    from newsreader.web import create_app
    from newsreader.web.run import _record_web_status

    host = host or {}
    names = [str(item) for item in host.get("names", [])]
    # News Site answers only to the names it trusts: the host's addresses and names too.
    os.environ["NEWS_ALLOWED_HOSTS"] = ",".join(filter(None, [os.environ.get("NEWS_ALLOWED_HOSTS", ""), *names]))
    import_relay_token()
    app = create_app(mount=mount)
    addresses = [str(item) for item in host.get("addresses", [])] or ["127.0.0.1"]
    _record_web_status(app, addresses[0], int(host.get("port", 5000)), tuple(addresses[1:]))
    _hand_over_the_start(host, mount)
    first_round = app.extensions.get("first_round")  # none without the server's background work (a test)
    return {
        "app": app,
        "name": branding.APP_NAME,
        "subtitle": branding.APP_TAGLINE,
        "preview": lambda lang=i18n.DEFAULT: news_now(app, lang),
        "find": lambda words, lang=i18n.DEFAULT: find(app, words, lang),
        "disallow": DISALLOW,
        "legacy": LEGACY_DIRECT,
        "version": paths.deployed_version,
        "ready": first_round.wait if first_round else None,
    }


def hosted() -> dict:
    """Where another server serves News Site (``{"url": ..., "port": ...}``), or {}."""
    try:
        value = json.loads(HOSTED_PATH.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _hand_over_the_start(host: dict, mount: str) -> None:
    """The host is the server started at logon now: News Site's own start would race it for the port."""
    from newsreader.services.settings import save_start_at_logon

    urls = [str(item) for item in host.get("urls", [])] or ["http://127.0.0.1:5000/"]
    try:
        HOSTED_PATH.parent.mkdir(parents=True, exist_ok=True)
        HOSTED_PATH.write_text(
            json.dumps(
                {"by": "Home Page", "url": urls[0].rstrip("/") + mount + "/", "port": int(host.get("port", 5000))},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        save_start_at_logon(False)
    except OSError:
        pass
    _remove_logon_task()


def _remove_logon_task() -> None:
    """launcher.py's start-at-logon task, if it registered one (Windows)."""
    if os.name != "nt":
        return
    from newsreader.web.run import set_logon_task

    try:
        set_logon_task(False)
    except Exception as exc:  # the site is served either way
        print(f"News Site のログオン時の自動起動を外せませんでした: {exc!r}", flush=True)


def news_now(news_app, lang: str = i18n.DEFAULT) -> dict:
    """The latest stories several outlets carried (or the newest articles) whose headline is in the visitor's
    language (translated already, or written in it), and when the collector last ran; paths are under the
    site."""
    from flask import g

    from newsreader.library import index, status
    from newsreader.library.stories import LANG_TARGETS
    from newsreader.services import translation
    from newsreader.services.settings import collects_hourly
    from newsreader.web.assets import localclock_filter
    from newsreader.web.pages import front_stories
    from newsreader.web.status_view import status_data

    db = news_app.config["LIBRARY_DB"]
    target = i18n.TARGETS.get(lang, "ja")
    with news_app.test_request_context("/"):  # front_stories builds picture URLs
        g.lang = lang if lang in i18n.LANGS else i18n.DEFAULT
        # More than are shown: headlines the visitor can read go first (an hour's new Korean or English
        # headline waits until someone has opened it in their language here).
        stories = front_stories(db)
        if stories:
            rows = [
                (
                    s["lead_title"],
                    f"/stories/{quote(s['key'])}",
                    s.get("lead_source") or "",
                    i18n.text("{n} 媒体", n=s["outlets"]) if s.get("outlets") else "",
                )
                for s in stories
            ]
        else:
            rows = [
                (a["title"], f"/a/{a['id']}", a.get("source") or "", localclock_filter(a["published"]))
                for a in index.list_articles(db, page=1, per_page=PREVIEW * 3)["items"]
            ]
        image = stories[0].get("thumb") or "" if stories else ""
        kept = translation.cached_titles([row[0] for row in rows], target)
        badge = status.badge(status_data(), collects=collects_hourly())
        title = i18n.text("各社が伝えた話題" if stories else "新着記事")
    readable = lambda row, said: bool(said) or LANG_TARGETS.get(branding.source_language(row[2]), "") == target
    # Only headlines in the visitor's language: an untranslated one would mix another language into the list
    # (the host then shows the site's shortcuts instead).
    shown = [pair for pair in zip(rows, kept) if readable(*pair)][:PREVIEW]
    first = bool(shown) and shown[0][0] is rows[0]
    return {
        "title": title,
        "note": badge["label"] if badge.get("tone") != "idle" else "",
        # The front page's lead comes first when it can be read in this language, and then its picture too
        "image": image if first else "",
        "items": [(said or headline, path, extra) for (headline, path, _, extra), said in shown],
    }


def find(news_app, words: str, lang: str = i18n.DEFAULT) -> list[tuple[str, str, str]]:
    """What the host's search shows from here as (title, path under the site, note): pages of that name, then the
    newest articles with all the words, their headline in the visitor's language where it is at hand. Those with the
    words in their headline come first: the others have them somewhere in the text."""
    from flask import g

    from newsreader.library import index
    from newsreader.services import translation
    from newsreader.web.assets import localtime_short_filter

    asked = words.casefold().split()
    if not asked:
        return []
    with news_app.test_request_context("/"):
        g.lang = lang if lang in i18n.LANGS else i18n.DEFAULT
        names = [(i18n.text(name), path, "") for name, path in PAGES]
        found = index.list_articles(news_app.config["LIBRARY_DB"], query=words, per_page=FOUND * 4)
        rows = [] if found["loose"] else found["items"]  # near matches are for the site's own search
        said = translation.cached_titles([row["title"] for row in rows], i18n.TARGETS.get(g.lang, "ja"))
        note = lambda row: " · ".join(filter(None, (row.get("source"), localtime_short_filter(row["published"]))))
        articles = [(kept or row["title"], f"/a/{row['id']}", note(row)) for row, kept in zip(rows, said)]
        articles.sort(key=lambda article: sum(part not in article[0].casefold() for part in asked))
        return [page for page in names if all(part in page[0].casefold() for part in asked)] + articles[:FOUND]
