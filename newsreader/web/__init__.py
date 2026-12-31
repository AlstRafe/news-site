"""Flask layer: HTTP, templates and the JSON API.

``create_app`` builds a fully configured application. Importing this package has no side
effects: no secret key file, no thread, no database until ``create_app`` is called.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import jinja2
from flask import Flask, g
from markupsafe import Markup

from newsreader import i18n, paths
from newsreader.phrases import mark, mark_page

#: Runs in <head> before the stylesheet applies, so a saved light/dark choice never flashes
#: the other theme first. No choice saved = follow the OS (prefers-color-scheme).
THEME_BOOT = (
    # A browser with a translator of its own (Chrome and Edge on computers): the article page opens with its controls,
    # in any other with the way to the translated original (article.html, product.css).
    '(function(){if("Translator"in self)document.documentElement.classList.add("translator");'
    'try{var t=localStorage.getItem("theme");'
    'if(t==="light"||t==="dark")document.documentElement.setAttribute("data-theme",t);'
    # Translated headlines are printed with the page; someone who turned them off never sees them flash.
    'if(localStorage.getItem("news-html-reader-list-gloss")==="0")document.documentElement.classList.add("gloss-off");'
    # Signed in to an account of the site list (Home Page common/account.js keeps this note): saved.html.
    'if(localStorage.getItem("account"))document.documentElement.classList.add("signed-in");'
    'var z=localStorage.getItem("news-html-reader-text-size");if(z==="s"||z==="l")document.documentElement.setAttribute("data-text-size",z)'
    "}catch(e){}})();"
)


def wbr(text) -> Markup:
    """Japanese and Chinese text with ``<wbr>`` between its phrases (newsreader/phrases), so that every browser breaks
    a line between words, never inside one (product.css sets ``word-break: keep-all`` on these texts)."""
    return Markup(mark(str(text), i18n.current())) if text else Markup("")


def phrases(text: str) -> Markup:
    """A big headline with each phrase (up to its 、 。 , . and the like) in its own span, so the phrases can come
    in one after another (product.css), and inside a span ``<wbr>`` between its words (``wbr``)."""
    parts = re.findall(r"(.+?(?:[。．.,、，!！?？]|$))(\s*)", text.strip())
    return (
        Markup("")
        .join(Markup('<span class="w">%s</span>%s') % (wbr(word), " " if gap else "") for word, gap in parts if word)
        .rstrip()
    )


#: What people open first, and between them the reads the other pages share (stories, names in the headlines).
FIRST_PAGES = ("/", "/stories", "/timeline", "/digest")
#: Opened after those and after what the article pages need: counted anew from every article of the last days.
LATER_PAGES = ("/outlets", "/map")


def open_pages(app: Flask, pages: tuple[str, ...] = FIRST_PAGES) -> None:
    """Opens the pages people come to, so that they are made when somebody asks (kept.py), with their reads, headlines
    and line breaks (pipeline.keep_warm): in Japanese as a visitor and as the owner, and the front page in the other
    languages as a visitor. Nothing is marked as read. After each it rests as long as it took, for whoever asks for a
    page meanwhile."""
    from werkzeug.test import Client  # Flask's own loads a debugger and asyncio: a second on the server, and 8 MB

    from newsreader.web import kept, public

    client, owner = Client(app), {"REMOTE_ADDR": "127.0.0.1", kept.RENEW: True}
    visitor = {**owner, public.HOST_VISITOR_KEY: True}
    asked = [(i18n.DEFAULT, page, who) for page in pages for who in (visitor, owner)]
    asked += [(lang, "/", visitor) for lang in i18n.LANGS if lang != i18n.DEFAULT and "/" in pages]
    for lang, page, who in asked:
        client.set_cookie("lang", lang, domain="127.0.0.1")
        began = time.monotonic()
        client.get(page, base_url="http://127.0.0.1" + app.config["MOUNT"], environ_overrides=who)
        time.sleep(min(time.monotonic() - began, 2.0))


def _speculation_rules(mount: str = "") -> str:
    # Prefetch article and comparison pages when the pointer rests on a link, or on a phone when a scroll ends
    # near one (moderate), so the click opens a page that is already in the browser's cache (§6). Not "eager": a
    # phone would then fetch every article that scrolls by, which keeps a small server busy for minutes.
    rules = {
        "prefetch": [
            {
                "where": {"or": [{"href_matches": f"{mount}/a/*"}, {"href_matches": f"{mount}/stories/*"}]},
                "eagerness": "moderate",
            }
        ]
    }
    return json.dumps(rules, separators=(",", ":"))


def create_app(
    library_root: Path | str | None = None,
    db_path: Path | str | None = None,
    *,
    start_background: bool = True,
    secret_key: bytes | None = None,
    sync_interval: float = 60.0,
    mount: str = "",
) -> Flask:
    """Build the app.

    library_root: saved-HTML folder (default: ``HTML_DIRECTORY`` or ``articles/``).
    db_path: index database (default: ``instance/library.sqlite3``).
    start_background: run the index sync thread (tests pass False and sync explicitly).
    secret_key: session key; default is the persistent ``instance/secret_key``.
    mount: the path the app is served under (``/news`` behind the portal; links come from url_for).
    """
    from newsreader.library import index
    from newsreader.library.files import validate_directory
    from newsreader.web import (
        api,
        assets,
        compare_view,
        kept,
        language,
        pages,
        public,
        reading_view,
        relay_view,
        security,
        settings_view,
        status_view,
        stories_view,
        tools_view,
    )

    app = Flask("newsreader", template_folder=str(paths.TEMPLATES_DIR), static_folder=None)
    root = Path(library_root).expanduser() if library_root else paths.articles_dir()
    app.config.update(
        LIBRARY_ROOT=root,
        LIBRARY_DB=Path(db_path) if db_path else index.DEFAULT_DB_PATH,
        MOUNT=mount,
    )
    # status.json lives beside the index: instance/ in production, the test's temp dir in tests.
    app.config["STATUS_PATH"] = app.config["LIBRARY_DB"].parent / "status.json"
    bind_host = security.configured_bind_host()
    security.init_app(
        app, bind_host=bind_host, secret_key=secret_key or security.persistent_secret_key(paths.SECRET_KEY_PATH)
    )
    assets.init_app(app, dev=assets.is_dev())
    language.init_app(app)  # after assets: its answers are put in the page's language before they are gzipped
    public.init_app(app)  # after language: a visitor's 404 for an owner page is in their language too

    @app.after_request  # after assets: an answer is marked before it is given its ETag and gzipped
    def _between_phrases(response):
        # The texts no template marked with ``wbr``: labels, hints, notes (newsreader/phrases)
        if "phrases_marked" in g:  # a kept page (kept.py) was marked when it was made
            return response
        if response.mimetype == "text/html" and not response.direct_passthrough and not response.is_streamed:
            response.set_data(mark_page(response.get_data(as_text=True), i18n.current()))
        return response

    app.jinja_env.globals["speculation_rules"] = security.register_inline_script(
        "speculation_rules", _speculation_rules(mount)
    )
    app.jinja_env.globals["theme_boot"] = security.register_inline_script("theme_boot", THEME_BOOT)

    status_view.init_app(app)
    from newsreader import branding
    from newsreader.services import translation
    from newsreader.services.settings import build_channel, get_settings

    # The version this process serves (a deployment restarts it): pages carry it, /api/version
    # answers it, and an open page offers a reload when the two differ.
    app.config.setdefault("APP_VERSION", paths.deployed_version())
    app.jinja_env.globals.update(
        app_name=branding.APP_NAME,
        app_name_ja=branding.APP_NAME_JA,
        app_tagline=branding.APP_TAGLINE,
        outlet_intro=branding.OUTLET_INTRO,
        auto_limit=translation.AUTO_MONTHLY_CHARS,
        app_version=app.config["APP_VERSION"],
        build_channel=build_channel(),
    )
    app.add_template_filter(branding.source_language, "src_lang")
    app.add_template_filter(branding.lang_attr, "lang_attr")
    # Texts kept in Japanese by the library (labels, outlet names, figures), in the page's language:
    # an outlet's name stays the key (filters, links, data-lang); only what is shown changes.
    from markupsafe import escape

    from newsreader.library import figures, status

    app.add_template_filter(lambda name: i18n.text(name) if name else name, "outlet")
    app.add_template_filter(lambda ja: i18n.text(ja) if ja else ja, "tr")
    app.add_template_filter(i18n.target_name, "lang_name")
    app.add_template_filter(status.say_stored, "stored")
    app.add_template_filter(lambda text: figures.say_fact(text, i18n.current()), "fact")
    app.add_template_filter(lambda value: Markup("<strong>%s</strong>") % escape(i18n.figure(value)), "strong")
    app.add_template_filter(i18n.figure, "figure")
    app.add_template_filter(phrases, "phrases")
    app.add_template_filter(wbr, "wbr")
    from newsreader.library.provenance import dateline_label

    app.add_template_filter(dateline_label, "dateline_label")

    @app.context_processor
    def _translation_targets():
        # One list of translation targets for every page and script (base.html meta tag).
        menu = translation.target_menu(get_settings()["provider"])
        return {"translation_targets": menu, "translation_targets_json": json.dumps(menu, ensure_ascii=False)}

    for module in (
        pages,
        api,
        settings_view,
        status_view,
        stories_view,
        relay_view,
        compare_view,
        reading_view,
        tools_view,
    ):
        module.routes.register(app)
    pages.register_error_handlers(app)

    if start_background:
        from newsreader.library import pipeline

        collecting = lambda: status.collecting(app.config["STATUS_PATH"])
        app.extensions["library_sync"] = index.start_background_sync(
            lambda: validate_directory(app.config["LIBRARY_ROOT"]),
            app.config["LIBRARY_DB"],
            sync_interval,
            after_change=lambda result: pipeline.after_sync(
                result, app.config["LIBRARY_DB"], app.config["STATUS_PATH"]
            ),
            collecting=collecting,
        )
        app.extensions[kept.EXTENSION] = kept.Pages()
        # The compiled templates stay on disk over a restart: compiling them was a seventh of the work of a start
        compiled = app.config["LIBRARY_DB"].parent / f"templates-{jinja2.__version__}"
        compiled.mkdir(parents=True, exist_ok=True)
        app.jinja_env.bytecode_cache = jinja2.FileSystemBytecodeCache(str(compiled))
        app.extensions["first_round"] = pipeline.keep_warm(
            app.config["LIBRARY_DB"],
            min(sync_interval, pipeline.LOOK_SECONDS),
            templates=app.jinja_env,
            pages=lambda: open_pages(app),
            later=lambda: open_pages(app, LATER_PAGES),
            made_of=lambda: kept.data(app),
            collecting=collecting,
        )
        from newsreader.services import headlines

        headlines.keep_fresh()
    return app
