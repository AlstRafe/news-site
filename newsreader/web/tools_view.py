"""The reader's own tools: 端末間の同期, キーワード通知, 読書の記録, オフライン保存, 話題の時系列.

What a visitor keeps (保存, 既読, 表示しない語, 通知する語, 読書の記録) is in their browser (prefs.js);
the server only holds it under a sync code when they ask for one (library/sync.py).
"""

from __future__ import annotations

import re
from pathlib import Path

from flask import abort, current_app, jsonify, render_template, request

from newsreader.library import index, sync
from newsreader.web.pages import db_path, query_in_english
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


@routes.get("/timeline", "timeline_page")
def timeline_page():
    """話題の時系列: every article with the words, oldest first and by day, with which outlets reported
    it each day (a bar per day) and the 読み比べ group an article is in."""
    from newsreader.library import stories

    query = request.args.get("q", "").strip()[:100]
    days: list[dict] = []
    total = 0
    english = ""
    if query:
        english = query_in_english(query) if re.search(r"[^\x00-\x7f]", query) else ""
        db = db_path()
        from contextlib import closing

        with closing(index.connect(db)) as conn:
            ids = index.search_ids(conn, query, index.search_words(english or query))
        total = len(ids)
        rows = [r for r in index.get_many(db, ids) if r.get("published")]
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
            d["outlets"] = sorted(d["outlets"].items(), key=lambda kv: -kv[1])
            # one bar per day as an inline SVG (the CSP allows no style attributes): a piece per outlet
            x = 0.0
            d["segments"] = []
            for source, n in d["outlets"]:
                width = 100 * n / most
                d["segments"].append({"source": source, "n": n, "x": round(x, 2), "w": round(width, 2)})
                x += width
    response = current_app.make_response(
        render_template("timeline.html", query=query, english_query=english, days=days, total=total)
    )
    response.headers["Cache-Control"] = "no-cache"
    return response
