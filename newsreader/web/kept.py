"""The list pages as they were last made, used again for as long as nothing they are made of has changed.

The front page is 90 headlines out of 50 reads: 50 ms of the small server's whole CPU, and between two collections the
same for everyone with the same choices. A page is made of its address, who reads it (``_reader``), the files its data
is in (``_data``) and the time, which moves what is counted from now (the last 24 hours, the axis of the lead story): it
is used for KEEP_SECONDS at most. What each answer has of its own (the session's token, the name the site was asked
under, the clocks, 「5 分前」) is put into the kept page as it is sent.

Only a server with its background threads keeps pages (``web.create_app``), and only for an address without a query: a
search or a narrowed list is seldom asked for twice, and a crawler asks for all of them.
"""

from __future__ import annotations

import functools
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from flask import Flask, Response, current_app, g, render_template, request
from markupsafe import Markup, escape

from newsreader import i18n
from newsreader.library import arcs, index, pipeline, reading, status
from newsreader.services import cache, settings
from newsreader.web import public, zones
from newsreader.web.security import csrf_token

#: ``current_app.extensions`` has the kept pages (``Pages``) under this name where pages are kept.
EXTENSION = "kept_pages"
KEEP_SECONDS = 2 * pipeline.PAGES_SECONDS
#: The six pages in every language, and the ones of a few people with choices of their own.
MOST = 40
#: What opens the pages ahead of their readers (``web.open_pages``) says so in the WSGI environ: a page that has been
#: kept for half its time is made again then, so that nobody finds one run out.
RENEW = "newsbridge.renew"
#: The cookies a reader's choices are in (muted words, topics, kinds of news, zone) all have names that begin so.
CHOICES = "newsbridge-"

_CLOCK = rb'(?P<clock>(?<=<time data-zone=")(?P<zone>[^"]+)">\d\d:\d\d)'
_BADGE = rb'(?P<badge><a class="status-badge .*?</a>)'
_AGO = rb'(?P<ago>(?<=<time data-ago=")(?P<when>[^"]+)">[^<]*)'
_ORIGIN = rb'(?P<origin>(?<=content=")%s(?=/))'  # og:url and og:image, which take a whole address


def kept_page(view):
    """For a view: its page is kept."""

    @functools.wraps(view)
    def keeping(**values):
        pages = current_app.extensions.get(EXTENSION)
        if pages is None or request.query_string:
            return view(**values)
        return pages.answer(functools.partial(view, **values))

    return keeping


def ago(iso_utc: str) -> Markup:
    """「5 分前」 for a kept page: said anew in every answer."""
    return Markup('<time data-ago="%s">%s</time>') % (iso_utc, status.ago(iso_utc))


def _reader() -> tuple:
    """Everything of the request a page differs by."""
    choices = ((name, value) for name, value in request.cookies.items() if name.startswith(CHOICES))
    return (
        request.script_root,
        request.path,
        public.is_visitor(),
        public.translation_off(),
        i18n.current(),
        getattr(zones.current(), "key", ""),
        tuple(sorted(choice for choice in choices if choice[0] != zones.COOKIE)),
    )


def data(app: Flask) -> tuple:
    """What a visitor's pages are made of now: with a change they are made again ahead (pipeline.keep_warm)."""
    with app.app_context():
        return _data(owner=False)


def _data(owner: bool) -> tuple:
    """The files the pages are made of, as they are now, and the day their 今日 and 昨日 are counted from."""
    db = current_app.config["LIBRARY_DB"]
    files = [arcs.path_for(db), Path(settings.SETTINGS_PATH)]
    state = index.sync_state(db)
    return (
        index.db_stamp(db),
        index.db_stamp(cache.CACHE_PATH),
        index.db_stamp(reading.path_for(db)) if owner else (),  # 既読, 保存済み
        tuple(_file(path) for path in files),
        repr(status.read(current_app.config["STATUS_PATH"]).get("stories")),
        (state.get("error"), state.get("warning")),
        zones.local(datetime.now(UTC)).date(),
    )


def _file(path: Path) -> tuple:
    try:
        found = path.stat()
    except OSError:
        return ()
    return (found.st_ino, found.st_mtime_ns, found.st_size)


class _Page:
    """One made page, cut where an answer has something of its own."""

    def __init__(self, response: Response, made_of: tuple) -> None:
        self.made_of, self.since = made_of, time.monotonic()
        self.headers = [(name, value) for name, value in response.headers if name.lower() != "content-length"]
        body = response.get_data()
        token, origin = b"(?P<token>%s)" % re.escape(_token()), _ORIGIN % re.escape(_origin())
        own = re.compile(b"|".join((_CLOCK, _AGO, _BADGE, token, origin)), re.DOTALL)
        #: Bytes, or what comes in between: its name (a group of the patterns) and what it is said of.
        self.pieces: list[bytes | tuple[str, str]] = []
        at = 0
        for found in own.finditer(body):
            of = found["zone"] or found["when"] or b""
            self.pieces += [body[at : found.start()], (found.lastgroup or "", of.decode())]
            at = found.end()
        self.pieces.append(body[at:])

    def sent(self) -> Response:
        """The answer to this request."""
        g.phrases_marked = True  # web/__init__.py _between_phrases
        body = b"".join(piece if isinstance(piece, bytes) else _said(*piece) for piece in self.pieces)
        return Response(body, headers=self.headers)


def _token() -> bytes:
    return csrf_token().encode()


def _origin() -> bytes:
    return str(escape(request.host_url.rstrip("/"))).encode()


def _said(name: str, of: str) -> bytes:
    """What this answer has in the place ``name`` of a kept page."""
    from newsreader import web

    if name == "token":
        return _token()
    if name == "origin":
        return _origin()
    if name == "clock":
        return f'{of}">{zones.clock(of)}'.encode()
    if name == "ago":
        return f'{of}">{web.mark_page(str(escape(status.ago(of))), i18n.current())}'.encode()
    return web.mark_page(render_template("_badge.html"), i18n.current()).encode()


class Pages:
    def __init__(self) -> None:
        self._kept: OrderedDict[tuple, _Page] = OrderedDict()
        #: The pages being made now -> their lock, and how many requests hold it or wait for it.
        self._making: dict[tuple, list] = {}
        self._lock = threading.Lock()

    def answer(self, make: Callable) -> Response:
        """The page kept for this reader, or the one ``make`` makes now."""
        from newsreader import web

        name = _reader()
        with self._alone(name):
            made_of = _data(owner=not public.is_visitor())  # first: a change while the page is made is seen next time
            with self._lock:
                kept = self._kept.get(name)
                if kept is not None:
                    self._kept.move_to_end(name)
            keep = KEEP_SECONDS / 2 if request.environ.get(RENEW) else KEEP_SECONDS
            if kept is not None and time.monotonic() - kept.since < keep:
                # While the collector is at work each of its steps changes the pages: a visitor gets the one from
                # before, and the new one is made ahead when it is through (pipeline.keep_warm).
                if kept.made_of == made_of or (
                    public.is_visitor() and status.collecting(current_app.config["STATUS_PATH"])
                ):
                    return kept.sent()
            response = current_app.make_response(make())
            if response.status_code != 200 or response.mimetype != "text/html":
                return response
            response.set_data(web.mark_page(response.get_data(as_text=True), i18n.current()))
            g.phrases_marked = True
            if b'http-equiv="refresh"' not in response.get_data():  # 「索引を作成しています」 counts on
                made = _Page(response, made_of)
                with self._lock:
                    self._kept[name] = made
                    self._kept.move_to_end(name)
                    while len(self._kept) > MOST:
                        self._kept.popitem(last=False)
            return response

    @contextmanager
    def _alone(self, name: tuple):
        """One request makes a page; the others that ask for it meanwhile wait, and find it kept."""
        with self._lock:
            making = self._making.setdefault(name, [threading.Lock(), 0])
            making[1] += 1
        try:
            with making[0]:
                yield
        finally:
            with self._lock:
                making[1] -= 1
                if not making[1]:
                    self._making.pop(name, None)
