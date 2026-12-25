"""The reader's own tools: 端末間の同期, キーワード通知, 読書の記録, オフライン保存, 話題の時系列.

What a visitor keeps (保存, 既読, 表示しない語, 通知する語, 読書の記録) is in their browser (prefs.js);
the server only holds it under a sync code when they ask for one (library/sync.py).
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from flask import abort, current_app, jsonify, render_template, request

from newsreader.branding import source_language
from newsreader.library import index, search, sync
from newsreader.web.kept import kept_page
from newsreader.web.pages import db_path, query_in_english, said
from newsreader.web.routing import Routes

routes = Routes()
_ISO_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def sync_db() -> Path:
    return sync.path_for(current_app.config["LIBRARY_DB"])


@routes.post("/api/sync", "sync_reading")
def sync_reading():
    """{"code": "" | code, "state": {...}, "forget": bool} -> {"code", "state"}.

    No code: a new one is made holding the state. A code: the state is merged into it and the result
    returned (404 when the code is unknown or expired). ``forget``: the code is deleted."""
    if request.content_length and request.content_length > sync.MAX_BODY_BYTES:
        return jsonify({"error": "送る記録が大きすぎます。"}), 413
    payload = request.get_json(silent=True) if request.is_json else None
    if not isinstance(payload, dict):
        abort(400)
    raw = payload.get("code") or ""
    code = sync.normalize_code(raw) if isinstance(raw, str) else ""
    if raw and not code:
        return jsonify({"error": "同期コードの形が違います。"}), 400
    if code and payload.get("forget") is True:
        sync.forget(sync_db(), code)
        return jsonify({"code": "", "state": None})
    if not code:
        try:
            code = sync.create(sync_db(), payload.get("state"))
        except OverflowError:
            return jsonify({"error": "いまは新しい同期コードを作れません。時間をおいて試してください。"}), 503
    state = sync.exchange(sync_db(), code, payload.get("state"))
    if state is None:
        return jsonify({"error": "この同期コードは見つかりません（30 日使わないと消えます）。"}), 404
    response = jsonify({"code": code, "state": state})
    response.headers["Cache-Control"] = "no-store"
    return response


#: キーワード通知: the most words one request may ask about.
MAX_ALERT_WORDS = 10


@routes.get("/api/alerts", "keyword_alerts")
def keyword_alerts():
    """``?since=<ISO>&w=<word>&w=…`` -> {"alerts": [{"word", "count", "items": [{"id", "title", "source",
    "url"}]}]}: new articles since then with each word in their headline or opening."""
    from flask import url_for

    from newsreader import i18n

    since = request.args.get("since", "")
    words = []
    for word in request.args.getlist("w")[:MAX_ALERT_WORDS]:
        word = " ".join(word.split())[:40]
        if word and word not in words:
            words.append(word)
    if not _ISO_TIME.fullmatch(since) or not words:
        return jsonify({"alerts": []})
    found = index.newer_matching(db_path(), words, since)
    for entry in found:
        for item in entry["items"]:
            item["url"] = url_for("show_article", article_id=item["id"])
            item["outlet"] = i18n.text(item["source"] or "未分類")
    response = jsonify({"alerts": found})
    response.headers["Cache-Control"] = "no-store"
    return response


@routes.get("/reading", "reading_stats_page")
def reading_stats_page():
    """読書の記録: drawn in the browser from what it kept (prefs.js); the page brings the outlets' names."""
    from newsreader import i18n
    from newsreader.branding import SOURCE_LANGUAGES

    outlets = {name: {"name": i18n.text(name), "lang": lang} for name, lang in SOURCE_LANGUAGES.items()}
    response = current_app.make_response(render_template("reading.html", outlets=outlets))
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.get("/survey", "survey_page")
def survey_page():
    """読み方診断: the questions, the scoring and the result all stay in the browser (survey.js)."""
    from newsreader import i18n
    from newsreader.branding import SOURCE_LANGUAGES

    outlets = {name: i18n.text(name) for name in SOURCE_LANGUAGES}
    response = current_app.make_response(render_template("survey.html", outlets=outlets))
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.get("/offline", "offline_page")
def offline_page():
    """What the service worker shows when a page cannot be fetched: the articles kept on this device."""
    response = current_app.make_response(render_template("offline.html"))
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.get("/sw.js", "service_worker")
def service_worker():
    """The service worker, from the site's own path so that it covers the whole site (and nothing else
    of the host): /news/sw.js controls /news/."""
    from flask import Response

    entry = current_app.extensions["static_files"].get("sw.js")
    if entry is None:
        abort(404)
    response = Response(entry.data, mimetype="text/javascript")
    response.set_etag(entry.digest, weak=True)
    response.headers["Cache-Control"] = "no-cache"
    return response.make_conditional(request)


#: 話題の時系列: the most articles one timeline shows.
TIMELINE_MAX = 300
#: The languages of the outlets, in the order of a bar's pieces and of its key (an outlet not known comes last).
_LANGUAGES = {"en": "英語", "zh": "中国語", "ko": "韓国語"}


def _in_bar(source: str) -> tuple[int, str]:
    order = list(_LANGUAGES)
    language = source_language(source)
    return (order.index(language) if language in order else len(order), source)


@routes.get("/timeline", "timeline_page")
@kept_page
def timeline_page():
    """話題の時系列: every article with the words, oldest first and by day, with which outlets reported
    it each day (a bar per day) and the 読み比べ group an article is in."""
    from newsreader.library import stories

    query = request.args.get("q", "").strip()[:100]
    days: list[dict] = []
    total = 0
    english, loose = "", False
    names: list[dict] = []
    key: list[dict] = []
    if not query:  # somewhere to start: who and what the last three days' headlines name most
        from newsreader.web.stories_view import named_lately

        names = named_lately(72)
    else:
        english = query_in_english(query)
        db = db_path()
        found = index.found(db, query, english)
        total, loose = len(found["ids"]), found["loose"]
        rows = [r for r in index.get_many(db, found["ids"]) if r.get("published")]
        rows.sort(key=lambda r: r["published"])
        rows = rows[-TIMELINE_MAX:]
        marks = stories.badges(db, [r["id"] for r in rows])
        from newsreader.web.assets import localday_filter

        for row in rows:
            row["story"] = marks.get(row["id"])
            day = localday_filter(row["published"])
            if not days or days[-1]["day"] != day:
                days.append({"day": day, "articles": [], "outlets": {}})
            days[-1]["articles"].append(row)
            source = row.get("source") or "未分類"
            days[-1]["outlets"][source] = days[-1]["outlets"].get(source, 0) + 1
        most = max((len(d["articles"]) for d in days), default=1)
        for d in days:
            # one bar per day as an inline SVG (the CSP allows no style attributes): a piece per outlet, the
            # languages in the same order every day, so that a language can be followed from bar to bar
            x = 0.0
            d["segments"] = []
            for source, n in sorted(d["outlets"].items(), key=lambda kv: _in_bar(kv[0])):
                width = 100 * n / most
                d["segments"].append({"source": source, "n": n, "x": round(x, 2), "w": round(width, 2)})
                x += width
        written = Counter(source_language(row.get("source")) for row in rows)
        key = [{"lang": lang, "name": name, "n": written[lang]} for lang, name in _LANGUAGES.items() if written[lang]]
    response = current_app.make_response(
        render_template(
            "timeline.html",
            query=query,
            english_query=english,
            loose=loose,
            hits=search.hits(query, english),
            days=days,
            total=total,
            key=key,
            names=names,
            said=said(a["title"] for d in days for a in d["articles"]),
        )
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.get("/map", "news_map_page")
@kept_page
def news_map_page():
    """ニュース地図: how many articles of the last days are about each country (a name or capital in
    the headline or opening), as a shaded world map and a list; a country links to its search."""
    from newsreader import i18n
    from newsreader.library import places

    try:
        days = int(request.args.get("days", "7"))
    except ValueError:
        days = 7
    if days not in places.MAP_DAYS:
        days = 7
    found = places.counts(db_path(), days)
    lang = i18n.current()
    shapes = []
    for country, shape in places.outlines().items():
        entry = found["countries"].get(country)
        shapes.append(
            {
                "d": shape["d"],
                "level": entry["level"] if entry else 0,
                "count": entry["count"] if entry else 0,
                "name": places.name(country, lang) if entry else "",
            }
        )
    ranking = sorted(found["countries"].items(), key=lambda kv: -kv[1]["count"])
    rows = [
        {
            "name": places.name(country, lang),
            "count": entry["count"],
            "level": entry["level"],
            "sources": sorted(entry["sources"].items(), key=lambda kv: -kv[1])[:3],
        }
        for country, entry in ranking
    ]
    response = current_app.make_response(
        render_template(
            "map.html", shapes=shapes, rows=rows, days=days, day_choices=places.MAP_DAYS, total=found["total"]
        )
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.get("/feeds.opml", "feeds_opml")
def feeds_opml():
    """Every outlet as a feed list for a feed reader: this site's Atom feed per outlet, then the
    outlet's own feeds (with the hosts its articles are on, so /outlets can match a reader's list)."""
    from xml.etree import ElementTree as ET

    from flask import url_for

    from newsreader import branding, i18n
    from newsreader.collect import autofetch

    opml = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(opml, "head")
    ET.SubElement(head, "title").text = branding.APP_NAME
    body = ET.SubElement(opml, "body")
    here = ET.SubElement(body, "outline", {"text": i18n.text("このサイトのフィード")})
    original = ET.SubElement(body, "outline", {"text": i18n.text("媒体のフィード（原文）")})
    for source in autofetch.SOURCES:
        name = source["name"]
        ET.SubElement(
            here,
            "outline",
            {
                "type": "rss",
                "text": name,
                "title": name,
                "xmlUrl": url_for("atom_feed", source=name, lang=i18n.current(), _external=True),
                "htmlUrl": url_for("index", source=name, _external=True),
            },
        )
        for url in (source["url"], *source.get("section_feeds", ())):
            ET.SubElement(
                original,
                "outline",
                {
                    "type": "rss",
                    "text": name,
                    "title": name,
                    "xmlUrl": url,
                    "htmlUrl": "https://" + sorted(source["article_hosts"])[0] + "/",
                    "hosts": " ".join(sorted(source["article_hosts"])),
                },
            )
    ET.indent(opml)
    data = b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(opml, encoding="utf-8")
    response = current_app.response_class(data, mimetype="text/x-opml")
    response.headers["Content-Disposition"] = 'inline; filename="newsbridge-feeds.opml"'
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response
