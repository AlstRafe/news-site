"""/stories (groups), /stories/<key> (one group, a column per outlet) and the refresh API (§10)."""

from __future__ import annotations

import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from flask import abort, current_app, jsonify, redirect, render_template, request, url_for

from newsreader.library import arcs, article_tools, index, names, status, stories
from newsreader.web.kept import ago, kept_page
from newsreader.web.pages import article_picture, db_path, gone, not_prepared, page_target, reader_lead, said
from newsreader.web.routing import Routes

routes = Routes()
_refresh_thread: threading.Thread | None = None
_refresh_guard = threading.Lock()


#: Timeline chart geometry (an inline SVG: the CSP forbids inline styles, attributes are fine).
CHART_ROW = 30


def timeline_chart(story: dict) -> dict | None:
    """Who reported when, one row per outlet (the first to report on top): x in percent of the
    time between the first and the last report (at least an hour)."""
    dated = []
    for member in story["members"]:
        try:
            dated.append((member, datetime.strptime(member["published"], "%Y-%m-%dT%H:%M:%SZ")))
        except TypeError, ValueError:
            continue
    if len({m["source"] for m, _ in dated}) < 2:
        return None
    first, last = min(t for _, t in dated), max(t for _, t in dated)
    span = max((last - first).total_seconds(), 3600.0)
    rows: dict[str, list] = {}
    for member, moment in sorted(dated, key=lambda pair: pair[1]):
        rows.setdefault(member["source"] or "未分類", []).append(
            {
                "id": member["id"],
                "title": member["title"],
                "published": member["published"],
                "x": round(3 + 94 * (moment - first).total_seconds() / span, 2),
            }
        )
    from newsreader import i18n

    return {
        "rows": [
            {
                "source": source,
                "y": index * CHART_ROW + CHART_ROW // 2,
                "points": points,
                "label": i18n.text("{outlet} {count} 本", outlet=i18n.text(source), count=len(points)),
            }
            for index, (source, points) in enumerate(rows.items())
        ],
        "height": len(rows) * CHART_ROW,
        "first": story["oldest"],
        "last": story["newest_time"],
        "hours": round(span / 3600, 1),
    }


def _since(hours: int) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _with_thumbs(members: list[dict]) -> list[dict]:
    for member in members:
        member["thumb"] = article_picture(member)
    return members


@routes.get("/stories", "stories_page")
@kept_page
def stories_page():
    scope = request.args.get("scope") if request.args.get("scope") in ("all", "disputes") else "multi"
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        page = 1
    from newsreader.library import facts_watch, search
    from newsreader.web.pages import query_in_english

    query = request.args.get("q", "").strip()[:100]
    english = query_in_english(query)

    keys = facts_watch.disputed_keys(db_path()) if scope == "disputes" else None
    result = stories.list_stories(
        db_path(),
        scope="multi" if scope == "disputes" else scope,
        page=page,
        query=query,
        english=english,
        keys=keys,
    )
    result["scope"] = scope
    result["english_query"] = english
    result["hits"] = search.hits(query, english)
    disputes = facts_watch.disputed(db_path(), [story["key"] for story in result["stories"]])
    for story in result["stories"]:
        reader_lead(story)
        story["disputes"] = disputes.get(story["key"], [])
        _with_thumbs(story["members"])
        # One picture per group: the lead's, else the newest member's that has one.
        ordered = sorted(story["members"], key=lambda m: m["id"] != story["lead_id"])
        story["picture"] = next((m["thumb"] for m in ordered if m["thumb"]), "")
    info = status.read(current_app.config["STATUS_PATH"]).get("stories") or {}
    response = current_app.make_response(
        render_template(
            "stories.html",
            result=result,
            info=info,
            refreshed_ago=ago(info.get("refreshed", "")),
            said=said(t for s in result["stories"] for t in (s["lead_title"], *(m["title"] for m in s["preview"]))),
        )
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@index.kept_until_changed
def _named(db: Path, hours: int) -> list[dict]:
    """``names.most_named`` in the headlines of the last ``hours`` (all of them tell which words are ordinary)."""
    with closing(index.connect(db)) as connection:
        rows = connection.execute(
            "SELECT s.pivot, a.source FROM articles a JOIN story_items s ON s.article_id = a.id "
            "WHERE a.error = '' AND s.pivot IS NOT NULL AND a.published >= ?",
            (_since(hours),),
        ).fetchall()
    return names.most_named([dict(row) for row in rows], common=article_tools.ordinary_words(db))


def named_lately(hours: int) -> list[dict]:
    """The people, places and organisations most named in the headlines of the last ``hours``: ``name`` in English
    and ``said`` in the page's language ("" where that is not known)."""
    from newsreader.services import translation

    target = page_target()
    named = _named(db_path(), hours)
    for entry in named:
        entry["said"] = entry["known"].said(target) if entry["known"] else ""
    unknown = [entry for entry in named if not entry["known"]]
    if target == "en" or not unknown:
        return named
    try:  # an automatic translation, kept for good: it stops at the month's limit
        with translation.automatic(True):
            said = translation.translate_titles([e["name"] for e in unknown], target, kind="name", max_chars=60)
    except Exception:  # no key, quota, network: the English names are still right
        return named
    for entry, text in zip(unknown, said):
        entry["said"] = text if text and text.casefold() != entry["name"].casefold() else ""
    return named


def own_news(stats: dict) -> list[str]:
    """The headlines under "only this outlet reported" of every outlet."""
    return [article["title"] for outlet in stats["outlets"] for article in outlet.get("recent_scoops", [])]


@routes.get("/digest", "digest_page")
@kept_page
def digest_page():
    """今日の読み比べ (D-68): the last 24 hours across outlets and languages on one page — the news
    several outlets reported (who first, how much later, disagreements on counts) and each
    outlet's own news. Nothing is translated here; the headlines can be glossed on the page."""
    from newsreader.library import facts_watch, outlets

    try:
        hours = min(72, max(6, int(request.args.get("hours", "24"))))
    except ValueError:
        hours = 24
    since = _since(hours)
    groups = [
        g
        for g in stories.list_stories(db_path(), scope="multi", per_page=60)["stories"]
        if (g["newest"] or "") >= since
    ]
    disputes = facts_watch.disputed(db_path(), [g["key"] for g in groups])
    # The 続報 are worked out where the groups are made (pipeline.refresh_stories): not waited for here
    follows = arcs.arcs(db_path(), [g["key"] for g in groups], wait=not_prepared())
    for group in groups:
        reader_lead(group)
        group["disputes"] = disputes.get(group["key"], [])
        firsts: dict[str, dict] = {}
        for member in sorted(group["members"], key=lambda m: m["published"] or ""):
            firsts.setdefault(member["source"] or "未分類", member)
        group["firsts"] = sorted(firsts.values(), key=lambda m: m["published"] or "")
        # 続報 (D-74): the latest earlier group of the same matter
        earlier = [g for g in follows[group["key"]] if not g["current"] and g["oldest"] < group["oldest"]]
        group["earlier"] = earlier[-1] if earlier else None
    groups.sort(key=lambda g: g["newest"] or "", reverse=True)
    groups.sort(key=lambda g: (-len(g["firsts"]), not g["disputes"]))  # stable: newest first within
    stats = outlets.stats(db_path(), days=max(1, hours // 24))
    shown = [title for g in groups for title in (g["lead_title"], *(m["title"] for m in g["firsts"]))]
    shown += [g["earlier"]["title"] for g in groups if g["earlier"]] + own_news(stats)
    response = current_app.make_response(
        render_template(
            "digest.html", groups=groups, stats=stats, hours=hours, names=named_lately(hours), said=said(shown)
        )
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.get("/outlets", "outlets_page")
@kept_page
def outlets_page():
    """媒体くらべ (D-62): the outlets side by side over the last days."""
    from newsreader.library import outlets

    try:
        days = min(30, max(1, int(request.args.get("days", "7"))))
    except ValueError:
        days = 7
    from newsreader.library import provenance

    stats = outlets.stats(db_path(), days=days)
    response = current_app.make_response(
        render_template(
            "outlets.html",
            stats=stats,
            profiles=provenance.profiles(db_path(), days=days),
            said=said(own_news(stats)),
        )
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


def _no_group(key: str):
    """A kept or shared link to a group that is not there: on to the group its first article is in by now, or to that
    article when it stands alone again."""
    first = stories.first_article(key)
    if first is None:
        abort(404)
    if now := stories.group_of(db_path(), first):
        return redirect(url_for("story_page", key=now))
    if index.get(db_path(), first):
        return redirect(url_for("show_article", article_id=first))
    if index.was_here(db_path(), first):
        return gone("この読み比べはもうありません")
    abort(404)


@routes.get("/stories/<key>", "story_page")
def story_page(key: str):
    story = stories.get_story(db_path(), key[:32])
    if story is None:
        return _no_group(key[:32])
    reader_lead(story)
    _with_thumbs(story["members"])
    from newsreader.library import facts_watch

    disputes = facts_watch.disputed(db_path(), [story["key"]]).get(story["key"], [])
    # 国・地域ごと: the outlets of one country together, the first report and its headline on top
    from newsreader.branding import OUTLET_COUNTRY
    from newsreader.library import provenance

    countries: dict[str, dict] = {}
    for member in story["timeline"]:
        where = OUTLET_COUNTRY.get(member.get("source") or "", "")
        entry = countries.setdefault(where, {"country": where, "outlets": [], "members": []})
        if member.get("source") not in entry["outlets"]:
            entry["outlets"].append(member.get("source"))
        entry["members"].append(member)
    arc = arcs.arc(db_path(), story["key"], wait=not_prepared())
    headlines = said([story["lead_title"], *(m["title"] for m in story["members"]), *(g["title"] for g in arc)])
    response = current_app.make_response(
        render_template(
            "story.html",
            countries=list(countries.values()) if len(countries) > 1 else [],
            story=story,
            chart=timeline_chart(story),
            title_ja=headlines.get(story["lead_title"], ""),
            said=headlines,
            openings=said((m["lead"] for m in story["members"]), "lead"),
            disputes=disputes,
            arc=arc,
            provenance=provenance.story(db_path(), story["members"]),
        )
    )
    # Not reused from the browser cache: a group changes when it is corrected or re-grouped.
    response.headers["Cache-Control"] = "no-cache"
    return response


@routes.post("/api/stories/refresh", "stories_refresh")
def stories_refresh():
    """Start a regrouping in the background; 202 at once (it may translate headlines)."""
    global _refresh_thread
    from newsreader.library import pipeline

    with _refresh_guard:
        if _refresh_thread is not None and _refresh_thread.is_alive():
            return jsonify({"started": False, "running": True}), 202
        db, status_path = db_path(), current_app.config["STATUS_PATH"]
        _refresh_thread = threading.Thread(
            target=pipeline.refresh_stories, args=(db, status_path), name="stories-refresh", daemon=True
        )
        _refresh_thread.start()
    return jsonify({"started": True, "running": True}), 202


@routes.get("/api/stories/status", "stories_status")
def stories_status():
    info = status.read(current_app.config["STATUS_PATH"]).get("stories") or {}
    running = _refresh_thread is not None and _refresh_thread.is_alive()
    return jsonify({**info, "running": running})


@routes.post("/api/stories/exclude", "stories_exclude")
def stories_exclude():
    """ "別のニュース": take one article out of a group for good, re-group, and say where to go next."""
    from newsreader.library import pipeline

    payload = request.get_json(silent=True) if request.is_json else None
    article_id = payload.get("id") if isinstance(payload, dict) else None
    key = payload.get("key") if isinstance(payload, dict) else None
    if not isinstance(article_id, int) or isinstance(article_id, bool) or not isinstance(key, str) or len(key) > 32:
        return jsonify({"error": "指定が不正です。"}), 400
    db = db_path()
    story = stories.get_story(db, key)
    remaining = [m["id"] for m in story["members"] if m["id"] != article_id] if story else []
    if not stories.exclude(db, article_id, key):
        return jsonify({"error": "この記事はこのグループに入っていません。"}), 404
    with _refresh_guard:
        pipeline.refresh_stories(db, current_app.config["STATUS_PATH"])
    # Where the rest of the group lives now (its key can change when the smallest id left).
    for other in remaining:
        group = stories.related(db, other)
        if group:
            return jsonify({"ok": True, "redirect": url_for("story_page", key=group["key"])})
    return jsonify({"ok": True, "redirect": url_for("stories_page")})


@routes.post("/api/stories/join", "stories_join")
def stories_join():
    """「同じニュース」(D-72): put an article and a similar one of another outlet into one group."""
    from newsreader.library import pipeline

    payload = request.get_json(silent=True) if request.is_json else None
    ids = [payload.get(name) if isinstance(payload, dict) else None for name in ("id", "other")]
    if not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        return jsonify({"error": "指定が不正です。"}), 400
    db = db_path()
    if not stories.join(db, ids[0], ids[1]):
        return jsonify({"error": "記事が見つかりませんでした。"}), 404
    with _refresh_guard:
        pipeline.refresh_stories(db, current_app.config["STATUS_PATH"])
    group = stories.related(db, ids[0])
    if not group or ids[1] not in {m["id"] for m in group["members"]}:
        return jsonify(
            {
                "error": "まとめられませんでした（「別のニュース」で分けた記事がある、グループが大きすぎる、"
                "または古すぎる記事です）。"
            }
        ), 409
    return jsonify({"ok": True, "redirect": url_for("story_page", key=group["key"])})


@routes.post("/api/stories/exclusions/clear", "stories_clear_exclusions")
def stories_clear_exclusions():
    from newsreader.library import pipeline

    cleared = stories.clear_exclusions(db_path())
    with _refresh_guard:
        pipeline.refresh_stories(db_path(), current_app.config["STATUS_PATH"])
    return jsonify({"ok": True, "cleared": cleared})


@routes.post("/api/stories/joins/clear", "stories_clear_joins")
def stories_clear_joins():
    """Undo every 「同じニュース」 (D-72) and re-group."""
    from newsreader.library import pipeline

    cleared = stories.clear_joins(db_path())
    with _refresh_guard:
        pipeline.refresh_stories(db_path(), current_app.config["STATUS_PATH"])
    return jsonify({"ok": True, "cleared": cleared})
