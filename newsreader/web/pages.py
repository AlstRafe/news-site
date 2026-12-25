"""HTML pages: the article list, an article, image delivery and the legacy URLs.

Nothing here parses saved HTML or touches the network while rendering a page: the list
and the article come from the index; images are fetched lazily by ``/img`` (D-04, D-05).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from flask import abort, current_app, g, jsonify, redirect, render_template, request, send_file, url_for

from newsreader import changes, i18n, paths
from newsreader.branding import APP_NAME, APP_TAGLINE, source_language
from newsreader.library import index, search
from newsreader.library.files import resolve_html_file, validate_directory
from newsreader.services import images as image_service
from newsreader.services import page_translation
from newsreader.sources import IMAGE_EXTENSIONS, ReaderError, extract_article
from newsreader.web import public
from newsreader.web.assets import CACHE_LIST, CACHE_PAGE, YEAR
from newsreader.web.kept import kept_page
from newsreader.web.routing import Routes
from newsreader.web.security import csrf_token

PER_PAGE = 24
_KEY_CHARS = 12  # of the image hash, carried in /img URLs so a changed image gets a new URL

routes = Routes()


# ---- helpers shared with the API ---------------------------------------------


def db_path() -> Path:
    return current_app.config["LIBRARY_DB"]


def library_root() -> Path:
    return validate_directory(current_app.config["LIBRARY_ROOT"] or paths.articles_dir())


def article_file(record: dict) -> Path:
    """Resolve an indexed article to its HTML file, refusing anything outside the library."""
    root = library_root()
    source = record["source"]
    if source and (Path(source).name != source or source in {".", ".."}):
        raise ReaderError("記事の場所が不正です。")
    directory = root / source if source else root
    if directory.is_symlink():
        raise ReaderError("記事の場所が不正です。")
    return resolve_html_file(validate_directory(directory), record["filename"])


def load_article(record: dict) -> dict:
    """The article body from the index; parses the file only if the index has no body yet.

    The fallback exists for the first minutes after upgrading from v3 (rows without a body
    until the background sync reaches them); it also nudges that sync to run now.
    """
    article = index.get_content(db_path(), record["id"])
    if article is not None:
        return article
    if record.get("error"):
        raise ReaderError(record["error"])
    worker = current_app.extensions.get("library_sync")
    if worker is not None:
        worker.trigger()
    return extract_article(article_file(record).read_bytes())


def image_url(article_id: int, n: int, source: str, size: str = "s") -> str:
    """``size``: "s" 一覧のサムネイル（幅 480）、"m" 記事の写真（幅 1200）、"" 元の画像。"""
    params = {"s": size} if size in image_service.VARIANT_WIDTHS else {}
    return url_for("image", article_id=article_id, n=n, k=image_service.image_key(source)[:_KEY_CHARS], **params)


def article_picture(article: dict, size: str = "s") -> str:
    """The address of an article's own picture, "" when it has none (or only its outlet's logo)."""
    source = article.get("thumb_src") or ""
    if not image_service.allowed_image_url(source) or source in index.outlet_pictures(db_path()):
        return ""
    return image_url(article["id"], 0, source, size)


def image_entries(article_id: int, article: dict) -> list[dict]:
    """Images the page may show: only those on the allowed hosts (as in v3), each via /img: ``url`` for the page, and
    ``original`` for a link's preview (as the outlet made it, mostly JPEG: not every app takes WebP there)."""
    logos = index.outlet_pictures(db_path())
    return [
        {
            **image,
            "url": image_url(article_id, n, image["src"], "m"),
            "original": image_url(article_id, n, image["src"], ""),
        }
        for n, image in enumerate(article["images"][: image_service.MAX_IMAGE_COUNT])
        if image_service.allowed_image_url(image["src"]) and image["src"] not in logos
    ]


def _error_page(message: str, status: int, heading: str = ""):
    heading = heading or _HEADINGS.get(status, _HEADINGS[400 if status < 500 else 500])
    if status >= 500 and public.is_visitor():  # the owner's log is not theirs to read
        message = "時間をおいて、もう一度開いてみてください。"
    # In the page's language first: a message that starts with the heading says it once, as the heading
    message, heading = i18n.text(message), i18n.text(heading)
    if message.startswith(heading):
        message = message[len(heading) :].lstrip("。. ")
    return render_template("error.html", message=message, status=status, heading=heading), status


def gone(heading: str):
    """An article after its days on this site, or a group whose articles have all left it. Links that were kept or
    shared lead here, so the page says why instead of guessing at a wrong address."""
    from newsreader.library import retention

    days = retention.keep_days()
    if not days:  # nothing expires here
        abort(404)
    return _error_page(i18n.text("記事は取得から {count} 日でサイトから消えます。", count=days), 404, heading)


# ---- pages -------------------------------------------------------------------


def query_in_english(query: str) -> str:
    """A non-English search, translated to English (cached; sent once per distinct search) so it
    also matches the English headlines kept for every article. "" without a key or on failure, and
    for a search in English."""
    from newsreader.services import translation
    from newsreader.services.settings import SecretStoreError

    try:
        if query.isascii() or not translation.provider_ready():
            return ""
        return translation.translate_titles_to_english([query])[0].strip()
    except translation.TranslationError, SecretStoreError:
        return ""


#: 話題を追う: how many articles per followed topic the home page looks at, and how many it lists.
TOPIC_SCAN = 30
TOPIC_SHOWN = 3


def topic_digest(db: Path, topic: str) -> dict:
    """The newest articles matching a followed topic in any language (the same search as the
    list: headlines and openings, and the English headlines of every article)."""
    result = index.list_articles(db, query=topic, page=1, per_page=TOPIC_SCAN, english=query_in_english(topic))
    since = (datetime.now(UTC) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent = sum(1 for item in result["items"] if (item.get("published") or "") >= since)
    return {
        "q": topic,
        "total": result["total"],
        "recent": recent,
        "more": recent >= TOPIC_SCAN,
        "articles": result["items"][:TOPIC_SHOWN],
    }


#: Notices that are not news (appointments, obituaries, notices, book listings, the world's weather, the draws of a
#: lottery) never lead the page: twelve draws in a week were once Taiwan's top story.
ROUTINE_TITLE = re.compile(
    r"^\s*(?:[\[［【〔](?:인사|부고|동정|알림|게시판|신간|표|사진|포토|그래픽|訃告|人事|\w*날씨"
    r"|(?:연합뉴스\s*)?이\s*시각\s*헤드라인|(?:오늘|내일)의\s*(?:주요\s*일정|운세))[\]］】〕]"
    r"|(?:세계|오늘|내일)의\s*날씨"
    r"|(?:今彩539|威力彩|大樂透|雙贏彩|[34]星彩|[34]9樂合彩)第\d+期)"
)
FRONT_STORIES = 5


def front_stories(db: Path, most: int = FRONT_STORIES) -> list[dict]:
    """The page's top: the newest stories several outlets carried, routine notices left out; the
    first is the one the most outlets carry (newest among equals) and has a picture when any
    of its articles has one."""
    from newsreader.library import stories

    found = [
        reader_lead(s)
        for s in stories.list_stories(db, per_page=most * 2)["stories"]
        if not ROUTINE_TITLE.match(s["lead_title"] or "")
    ][:most]
    if not found:
        return []
    lead = max(found, key=lambda s: (s["outlets"], s["count"], s["newest"] or ""))
    found.remove(lead)
    found.insert(0, lead)
    lead["thumb"] = ""
    for member in sorted(lead["members"], key=lambda m: m.get("id") != lead["lead_id"]):
        lead["thumb"] = article_picture(member, "m")
        if lead["thumb"]:
            break
    return found


#: 訪問者が追う話題: その人のブラウザーのクッキー（JSON の配列を encodeURIComponent したもの）。
#: 持ち主の話題（設定）は訪問者には見せない。
VISITOR_TOPICS_COOKIE = "newsbridge-topics"
VISITOR_TOPICS = 6


def visitor_topics() -> list[str]:
    """The topics a visitor follows, from their browser's cookie; [] when missing or unreadable."""
    import json
    from urllib.parse import unquote

    from newsreader.services.settings import MAX_TOPIC_CHARS

    raw = request.cookies.get(VISITOR_TOPICS_COOKIE, "")
    try:
        value = json.loads(unquote(raw)) if raw else []
    except ValueError:
        return []
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for topic in value:
        if isinstance(topic, str):
            topic = " ".join(topic.split())
            if 0 < len(topic) <= MAX_TOPIC_CHARS and topic.casefold() not in {t.casefold() for t in out}:
                out.append(topic)
    return out[:VISITOR_TOPICS]


def _list_filters() -> tuple[str, str, str]:
    """The article list's own filters from the address: outlet, kind of news and search words."""
    from newsreader.library import genres

    genre = request.args.get("genre", "")
    genre = genre if genre in genres.LABELS or genre == genres.OTHER else ""
    return request.args.get("source", "")[:100], genre, request.args.get("q", "").strip()[:100]


#: 検索の絞り込み: the periods (days) and the outlets' languages a list can be narrowed to.
LIST_DAYS = (1, 3, 7, 14)
LIST_LANGS = ("en", "zh", "ko")
#: 表示しない語・媒体: the cookie a device keeps them in ({"w": [words], "s": [outlets]}, set by prefs.js).
MUTE_COOKIE = "newsbridge-mute"
MAX_MUTED = 20


def list_narrowing() -> dict:
    """The list's narrowing from the address, only what is set and valid: {"days", "lang", "sort", "photo"}
    (as they go back into links)."""
    keep: dict[str, str] = {}
    days = request.args.get("days", "")
    if days.isdecimal() and int(days) in LIST_DAYS:
        keep["days"] = days
    if request.args.get("lang") in LIST_LANGS:
        keep["lang"] = request.args["lang"]
    if request.args.get("sort") == "old":
        keep["sort"] = "old"
    if request.args.get("photo") == "1":
        keep["photo"] = "1"
    return keep


def muted() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(words, outlets) this device chose not to see in the lists, from its cookie; empty when unreadable."""
    if "muted" not in g:  # the front page asks for each article
        g.muted = _muted()
    return g.muted


def _muted() -> tuple[tuple[str, ...], tuple[str, ...]]:
    import json
    from urllib.parse import unquote

    raw = request.cookies.get(MUTE_COOKIE, "")
    try:
        value = json.loads(unquote(raw)) if raw else {}
    except ValueError:
        return (), ()
    if not isinstance(value, dict):
        return (), ()

    def clean(items, limit: int) -> tuple[str, ...]:
        out: list[str] = []
        for item in items if isinstance(items, list) else []:
            if isinstance(item, str):
                item = " ".join(item.split())[:limit]
                if item and item.casefold() not in {o.casefold() for o in out}:
                    out.append(item)
        return tuple(out[:MAX_MUTED])

    return clean(value.get("w"), 40), clean(value.get("s"), 100)


def _other_words() -> list[dict]:
    """What to look for instead, under a search that found nothing: the names in the last three days' headlines."""
    from newsreader.web.stories_view import named_lately

    return named_lately(72)


def _since(days: int) -> str:
    """The start of the last ``days`` days, to the hour (one cached list per hour, not per second)."""
    from datetime import UTC, datetime, timedelta

    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:00:00Z")


@routes.get("/", "index")
@kept_page
def index_page():
    from newsreader.branding import SOURCE_LANGUAGES
    from newsreader.library import genres

    source, genre, query = _list_filters()
    keep = list_narrowing()
    mute_words, mute_sources = muted()
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        page = 1
    db = db_path()
    english = query_in_english(query)
    result = index.list_articles(
        db,
        source=source,
        query=query,
        page=page,
        per_page=PER_PAGE,
        english=english,
        genre=genre,
        since=_since(int(keep["days"])) if "days" in keep else "",
        sources_in=tuple(sorted(n for n, lang in SOURCE_LANGUAGES.items() if lang == keep.get("lang"))),
        photo="photo" in keep,
        oldest_first="sort" in keep,
        mute_words=() if query else mute_words,
        mute_sources=() if source else tuple(s for s in mute_sources),
    )
    from newsreader.library import stories

    marks = stories.badges(db, [item["id"] for item in result["items"]])
    for item in result["items"]:
        item["thumb"] = article_picture(item)
        item["story"] = marks.get(item["id"])
    # The newest stories several outlets reported, on the first page of the plain list only;
    # the one most outlets carry leads the page with its picture.
    narrowed = bool(source or query or genre or keep or result["page"] > 1)
    highlights = [] if narrowed else front_stories(db, FRONT_STORIES * 3)
    # Headlines already translated into the page's language are printed with the page (the rest are
    # fetched after load).
    from newsreader.services import translation

    kept = translation.cached_titles(
        [item["title"] for item in result["items"]] + [story["lead_title"] for story in highlights], page_target()
    )
    for item, ja in zip(result["items"] + highlights, kept):
        item["ja"] = ja
    leads = translation.cached_titles([item.get("lead") or "" for item in result["items"]], page_target(), "lead")
    for item, ja in zip(result["items"], leads):
        item["lead_ja"] = ja
    # 既読・保存 (the same on the PC and the phone)
    from newsreader.library import reading

    marks = {} if public.is_visitor() else reading.states(reading.path_for(db), result["items"])
    for item in result["items"]:
        item["mark"] = marks.get(item["id"], {})
    # ...and those whose outlets disagree on a count (D-59), computed in the background.
    from newsreader.library import facts_watch

    disputes = [] if narrowed else facts_watch.differing(db, limit=3)
    for item, ja in zip(disputes, translation.cached_titles([d["title"] for d in disputes], page_target())):
        item["ja"] = ja
    from newsreader.web import front_view

    front = None if narrowed else front_view.build(db, highlights)
    # headlines of this list that stay in their original language until the next translations come
    can_read = front_view.reader()
    untranslated = 0 if query else sum(not can_read(item) for item in result["items"])
    from newsreader.services.settings import collects_hourly
    from newsreader.services.settings import topics as followed_topics

    followed = visitor_topics() if public.is_visitor() else followed_topics()
    topic_cards = [] if narrowed else [topic_digest(db, t) for t in followed[:6]]
    state = index.sync_state(db)
    indexing = bool(state.get("running")) and not result["total"] and not source and not query and not genre
    response = current_app.make_response(
        render_template(
            "index.html",
            error=state.get("error", ""),
            warning=state.get("warning", ""),
            indexing=indexing,
            progress=state.get("progress") or [0, 0],
            items=result["items"],
            sources=index.sources(db, query, english, genre=genre),
            genres=genres.menu(index.genre_counts(db, source, query, english)),
            genre=genre,
            genre_names=genres.LABELS,
            genre_label=genres.LABELS.get(genre, "その他" if genre else ""),
            source=source,
            query=query,
            english_query=english,
            loose=result["loose"],
            hits=search.hits(query, english),
            page=result["page"],
            pages=result["pages"],
            total=result["total"],
            csrf=csrf_token(),
            highlights=highlights,
            front=front,
            disputes=disputes,
            topic_cards=topic_cards,
            following=any(t.casefold() == query.casefold() for t in followed) if query else False,
            opening=not narrowed,
            keep=keep,
            muted=result["muted"],
            untranslated=untranslated,
            mute_words=mute_words,
            mute_sources=mute_sources,
            list_days=LIST_DAYS,
            hourly=collects_hourly(),
            names=_other_words() if query and not result["total"] else [],
        )
    )
    response.headers["Cache-Control"] = CACHE_LIST
    return response


#: Words (English) or characters (Chinese, Korean) a reader gets through in a minute.
_READ_PER_MINUTE = {"en": 220, "zh": 400, "ko": 500}


def reading_minutes(paragraphs: list[str], language: str) -> int:
    """About how many minutes the original text takes to read (at least 1): counted in words for
    English, in characters for Chinese and Korean (and for an outlet of unknown language)."""
    text = " ".join(paragraphs)
    amount = len(text.split()) if language == "en" else len(re.sub(r"\s", "", text))
    return max(1, round(amount / _READ_PER_MINUTE.get(language, 400)))


#: The page's language -> the outlets' language a group is best headed in for it (lead_for_reader).
READER_SOURCE_LANGUAGE = {"en-GB": "en", "ko": "ko", "zh-TW": "zh"}


def reader_lead(story: dict) -> dict:
    """A group headed by an article in the page's language when it has one."""
    from newsreader.library import stories

    return stories.lead_for_reader(story, READER_SOURCE_LANGUAGE.get(i18n.current(), ""))


def not_prepared() -> bool:
    """Whether nothing in the background prepares what a page needs (a test, a tool): the page does it itself then."""
    return "library_sync" not in current_app.extensions


def page_target() -> str:
    """The translation target that reads as the page's language (翻訳先 follows it until the reader picks one)."""
    return i18n.TARGETS[i18n.current()]


def said(titles: Iterable[str | None], kind: str = "title") -> dict[str, str]:
    """{headline: the same in the page's language}, for the ones with a translation kept. A page that lists
    articles arrives with these printed (templates/_headline.html); its script fetches only the rest."""
    from newsreader.services import translation

    asked = list(dict.fromkeys(title for title in titles if title))
    kept = translation.cached_titles(asked, page_target(), kind)
    return {title: text for title, text in zip(asked, kept) if text and text != title}


@routes.get("/a/<int:article_id>", "show_article")
def show_article(article_id: int):
    record = index.get(db_path(), article_id)
    if record is None:
        if index.was_here(db_path(), article_id):
            return gone("この記事はもうありません")
        abort(404)
    try:
        article = load_article(record)
    except (ReaderError, OSError) as exc:
        return _error_page(str(exc) if isinstance(exc, ReaderError) else "記事ファイルを読み取れません。", 400)
    article = {**article, "images": image_entries(article_id, article)}
    from newsreader.library import alike, arcs, stories

    related, arc = stories.related(db_path(), article_id), []
    if related:
        # Offer "read the others in this article's language" when the group mixes languages.
        own = stories.LANG_TARGETS.get(stories.headline_language(db_path(), article_id), "")
        others = {stories.LANG_TARGETS.get(m.get("lang") or "", "") for m in related["members"]}
        related["align"] = own if own and others - {own, ""} else ""
        # The group's outlets disagree on a count (background comparison, D-59): say so up top.
        from newsreader.library import facts_watch

        related["disputes"] = facts_watch.disputed(db_path(), [related["key"]]).get(related["key"], [])
        # このニュースの流れ (D-74): earlier / later groups of the same matter
        arc = arcs.arc(db_path(), related["key"], wait=not_prepared())
        current = next((g for g in arc if g["current"]), None)
        related["arc"] = len(arc) - 1 if arc else 0
        related["later"] = bool(current) and any(g["oldest"] > current["newest_time"] for g in arc if not g["current"])
    # 情報の出どころ (D-73): dateline, cited organisations, own reporting — read from the text.
    from newsreader.library import provenance

    prov = provenance.analyze(record.get("source") or "", article.get("paragraphs") or [])
    cited_outlets = {c["key"] for c in prov["cites"]}
    prov_links, seen = [], set()
    for m in (related or {}).get("members", []):
        if provenance.SELF.get(m.get("source")) in cited_outlets and m["source"] not in seen:
            seen.add(m["source"])
            prov_links.append(m)
    from newsreader.library import reading

    marks_db = reading.path_for(db_path())
    saved = False
    if not public.is_visitor():  # a visitor of the public site leaves no marks of the owner's
        saved = reading.states(marks_db, [record]).get(article_id, {}).get("saved", False)
        try:
            reading.mark_read(marks_db, record)
        except Exception:  # a read mark is a convenience; the page is shown regardless
            pass
    # 要約の長さ・固有名詞・差分 (2026-12-17): worked out from the text once per file version
    from newsreader.library import article_tools

    language = source_language(record.get("source"))
    paragraphs = article.get("paragraphs") or []
    stamp = (str(db_path()), article_id, record.get("mtime"), record.get("size"))
    state = index.db_stamp(db_path())  # what depends on the other articles as well is worked out again when one comes
    summary = article_tools.kept(("summary", *stamp), lambda: article_tools.summary(paragraphs, language))
    names = article_tools.kept(
        ("names", *stamp, state),
        lambda: article_tools.related_names(db_path(), record, paragraphs, language),
    )
    from newsreader.library.names import in_english

    names = [{**n, "said": known.said(page_target()) if (known := in_english(n["name"])) else ""} for n in names]
    earlier = article_tools.earlier_report(db_path(), record, related, arc)
    diff = None
    if earlier:
        earlier_content = index.get_content(db_path(), earlier["id"]) or {}
        diff = article_tools.kept(
            ("diff", *stamp, earlier["id"]),
            lambda: article_tools.difference(paragraphs, earlier_content.get("paragraphs") or []),
        )
        diff = {**diff, "earlier": earlier} if diff["added"] else None
    # 単語帳の語に印 (the owner's list; a visitor's is in their browser): only the words in this text
    known = []
    if not public.is_visitor():
        text = " ".join(paragraphs).lower()
        known = [{"w": w["word"], "m": w["meaning"]} for w in reading.words(marks_db) if w["word"].lower() in text][
            :200
        ]
    neighbours = index.neighbours(db_path(), article_id)
    similar = alike.similar(db_path(), article_id)
    listed = [*(related or {}).get("members", []), *similar, *(a for a in neighbours.values() if a)]
    headlines = said([record.get("title"), *(a["title"] for a in listed)])
    response = current_app.make_response(
        render_template(
            "article.html",
            summary=summary,
            names=names,
            diff=diff,
            known_words=known,
            article=article,
            record=record,
            article_id=article_id,
            csrf=csrf_token(),
            saved=saved,
            related=related,
            neighbours=neighbours,
            prov=prov,
            prov_links=prov_links,
            similar=similar,
            title_ja=headlines.get(record.get("title") or "", ""),
            lead_ja=said([record.get("lead")], "lead").get(record.get("lead") or "", ""),
            said=headlines,
            minutes=reading_minutes(paragraphs, language),
            read_on=page_translation.link(
                record.get("source") or "", article.get("url") or "", paragraphs, language, i18n.current()
            ),
            # written in the page's language: there is nothing to translate
            own_language=bool(language) and language == READER_SOURCE_LANGUAGE.get(i18n.current()),
        )
    )
    response.headers["Cache-Control"] = CACHE_PAGE
    return response


#: Entries in the Atom feed (/feed.xml): the newest of the list it follows.
FEED_ENTRIES = 30
_ATOM = "http://www.w3.org/2005/Atom"


@routes.get("/feed.xml", "atom_feed")
def atom_feed():
    """The newest articles of the list as an Atom feed, for a feed reader (Feedly, Inoreader, ...):
    the same filters as the list (?source=, ?genre=, ?q=), in the language of its address (?lang=, as
    the links to it say: a reader app sends none, language.py). Each entry links to its page here and
    carries the original headline, the headline in the reader's language when it was already
    translated (nothing is translated for the feed) and the article's opening."""
    from xml.etree import ElementTree as ET

    from newsreader.library import genres
    from newsreader.services import translation

    source, genre, query = _list_filters()
    db = db_path()
    items = index.list_articles(
        db,
        source=source,
        query=query,
        page=1,
        per_page=FEED_ENTRIES,
        english=query_in_english(query),
        genre=genre,
    )["items"]
    kept = translation.cached_titles([item["title"] for item in items], page_target())
    filters = {"source": source or None, "genre": genre or None, "q": query or None}
    named = [i18n.text(source) if source else "", i18n.text(genres.LABELS.get(genre, "その他")) if genre else ""]
    named.append(i18n.text("「{q}」の検索結果", q=query) if query else "")
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    feed = ET.Element("feed", {"xmlns": _ATOM, "xml:lang": i18n.current()})
    ET.SubElement(feed, "title").text = " · ".join([APP_NAME, *(n for n in named if n)])
    ET.SubElement(feed, "subtitle").text = i18n.text(APP_TAGLINE)
    named_lang = {i18n.COOKIE: i18n.current()} if i18n.COOKIE in request.args else {}
    ET.SubElement(feed, "id").text = url_for("index", _external=True, **filters, **named_lang)
    ET.SubElement(
        feed, "link", {"rel": "alternate", "type": "text/html", "href": url_for("index", _external=True, **filters)}
    )
    ET.SubElement(feed, "link", {"rel": "self", "href": url_for("atom_feed", _external=True, **filters, **named_lang)})
    ET.SubElement(feed, "updated").text = max((item.get("published") or "" for item in items), default="") or now
    ET.SubElement(feed, "icon").text = url_for("static", filename="icon-192.png", _external=True)
    for item, translated in zip(items, kept):
        entry = ET.SubElement(feed, "entry")
        link = url_for("show_article", article_id=item["id"], _external=True)
        title = item.get("title") or ""
        ET.SubElement(entry, "title").text = f"{translated} ({title})" if translated and translated != title else title
        ET.SubElement(entry, "id").text = link
        ET.SubElement(entry, "link", {"rel": "alternate", "type": "text/html", "href": link})
        ET.SubElement(entry, "updated").text = item.get("published") or now
        if item.get("published"):
            ET.SubElement(entry, "published").text = item["published"]
        ET.SubElement(ET.SubElement(entry, "author"), "name").text = i18n.text(item.get("source") or "未分類")
        if item.get("genre") in genres.LABELS:
            ET.SubElement(entry, "category", {"term": item["genre"], "label": i18n.text(genres.LABELS[item["genre"]])})
        if item.get("lead"):
            ET.SubElement(entry, "summary").text = item["lead"]
    body = b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(feed, encoding="utf-8", xml_declaration=False)
    response = current_app.make_response(body)
    response.headers["Content-Type"] = "application/atom+xml; charset=utf-8"
    response.headers["Cache-Control"] = "public, max-age=600"
    return response


#: PR 番号のリンク先（リリースノート）。
REPOSITORY = "https://github.com/AlstRafe/news-site"
_EN_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def full_day(lang: str, day) -> str:
    """A date with its year: 2026年11月30日 / 30 November 2026 / 2026년 11월 30일 (as Home Page's i18n.full_day)."""
    if lang == "en-GB":
        return f"{day.day} {_EN_MONTHS[day.month - 1]} {day.year}"
    if lang == "ko":
        return f"{day.year}년 {day.month}월 {day.day}일"
    return f"{day.year}年{day.month}月{day.day}日"


@routes.get("/changes", "changes_page")
def changes_page():
    """リリースノート: リポジトリの changes.json（Home Page docs/CONVENTIONS.md「リリースノート」）を日ごとに新しい順で。"""
    lang = i18n.current()
    days = [
        {"iso": day.isoformat(), "label": full_day(lang, day), "lines": found}
        for day, found in changes.by_day(changes.read(paths.PROJECT_ROOT))
    ]
    response = current_app.make_response(
        render_template(
            "changes.html",
            days=days,
            heading=changes.TITLE[lang],
            kinds={kind: names[lang] for kind, names in changes.KIND_NAMES.items()},
            repository=REPOSITORY,
        )
    )
    response.headers["Cache-Control"] = CACHE_PAGE
    return response


@routes.get("/manifest.webmanifest", "web_manifest")
def web_manifest():
    """Added to a phone's home screen, the site opens as its own app with its name and icon."""
    from newsreader import branding

    response = jsonify(
        {
            "name": branding.APP_NAME,
            "short_name": branding.APP_NAME,
            "description": i18n.text(branding.APP_TAGLINE),
            "lang": i18n.current(),
            "start_url": url_for("index"),
            "scope": url_for("index"),
            "display": "standalone",
            "background_color": "#ffffff",
            "theme_color": "#ffffff",
            "icons": [
                {
                    "src": url_for("static", filename=f"icon-{name}.png"),
                    "sizes": f"{size}x{size}",
                    "type": "image/png",
                    "purpose": purpose,
                }
                for name, size, purpose in (("192", 192, "any"), ("512", 512, "any"), ("maskable", 512, "maskable"))
            ],
            # The menu of the icon on the home screen (a long press on Android, a right click on a PC)
            "shortcuts": [
                {"name": i18n.text(name), "url": url_for(page)}
                for name, page in (
                    ("読み比べ", "stories_page"),
                    ("今日のまとめ", "digest_page"),
                    ("保存した記事", "saved_page"),
                )
            ],
        }
    )
    response.mimetype = "application/manifest+json"
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@routes.get("/favicon.ico", "favicon")
def favicon():
    """Browsers ask for /favicon.ico regardless of <link rel=icon>; answer without a 404."""
    return redirect(url_for("static", filename="favicon.svg"), code=301)


@routes.get("/article", "legacy_article_link")
def legacy_article_link():
    """Keep old bookmarks (``/article?file=...&path=SITE``) working."""
    record = index.find_by_file(db_path(), request.args.get("path", "").strip("/"), request.args.get("file", ""))
    if record is None:
        return redirect(url_for("index"))
    return redirect(url_for("show_article", article_id=record["id"]))


@routes.get("/img/<int:article_id>/<int:n>", "image")
def image(article_id: int, n: int):
    record = index.get(db_path(), article_id)
    if record is None or n >= image_service.MAX_IMAGE_COUNT:
        abort(404)
    try:
        article = load_article(record)
        images = article["images"]
        if n >= len(images):
            abort(404)
        source = images[n]["src"]
        requested = request.args.get("k", "")
        current = image_service.image_key(source)[:_KEY_CHARS]
        if requested and requested != current:
            # The article was re-saved with a different image: send the browser to the new URL.
            return redirect(image_url(article_id, n, source, request.args.get("s", "")))
        path = image_service.cached_or_fetch(
            source, image_service.media_dir_for(article_file(record)), referer=article.get("url", "")
        )
        path = image_service.variant(path, request.args.get("s", ""))
    except ReaderError, OSError, image_service.ImageUnavailable:
        response = current_app.make_response(("", 404))
        response.headers["Cache-Control"] = "no-store"
        return response
    response = send_file(
        path,
        mimetype=image_service.EXTENSION_MIMES.get(path.suffix.lower(), "application/octet-stream"),
        conditional=True,
        max_age=YEAR if requested else 0,
    )
    if requested:  # the URL names this exact image, so it never needs revalidating
        response.headers["Cache-Control"] = f"public, max-age={YEAR}, immutable"
    return response


@routes.get("/article-image", "article_image")
def legacy_article_image():
    """v3's image URL. Serves an already-cached file only; never fetches."""
    try:
        record = index.get(db_path(), int(request.args.get("id", "0")))
        if record is None:
            abort(404)
        image_name = request.args.get("image", "")
        if Path(image_name).name != image_name or Path(image_name).suffix.lower() not in IMAGE_EXTENSIONS:
            abort(404)
        media_dir = image_service.media_dir_for(article_file(record))
        image_path = media_dir / image_name
        if (
            image_path.is_symlink()
            or not image_path.is_file()
            or image_path.resolve(strict=True).parent != media_dir.resolve()
        ):
            abort(404)
        return send_file(image_path, conditional=True)
    except ReaderError, OSError, ValueError:
        abort(404)


# ---- errors ------------------------------------------------------------------

_MESSAGES = {
    400: "リクエストが正しくありません。ページを読み込み直してからもう一度お試しください。",
    403: "このアドレスからはアクセスできません。",
    404: "ページが見つかりません。記事が削除されたか、URLが変わった可能性があります。",
    405: "この操作はできません。",
    413: "送信データが大きすぎます。",
    500: "内部エラーが発生しました。アプリのコマンド画面に表示されたログを確認してください。",
}
_HEADINGS = {
    400: "うまく開けませんでした",
    403: "このページは開けません",
    404: "ページが見つかりません",
    405: "この操作はできません",
    413: "送信データが大きすぎます",
    500: "サーバーで問題が起きました",
}


def register_error_handlers(app) -> None:
    def handler(exc):
        status = getattr(exc, "code", 500) or 500
        message = _MESSAGES.get(status, _MESSAGES[500])
        if request.path.startswith("/api/"):
            return jsonify({"error": message}), status
        if status == 403:  # foreign Host: answer plainly, render nothing of the app
            return message, 403, {"Content-Type": "text/plain; charset=utf-8"}
        return _error_page(message, status)

    for status in _MESSAGES:
        app.register_error_handler(status, handler)
