"""The time zone a page's times are in: the reader's own.

The server's clock is no guide (the public server runs in UTC, and showed Japan nine hours too early), so every time and
every 今日 / 昨日 of a page is said in the zone of the cookie which app.js writes from the browser. A device that
has not sent one yet (its first page, a crawler, the site list asking for its preview) gets the zone of the page's
language. The foot of every page names the zone.
"""

from __future__ import annotations

import re
from datetime import datetime
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import g, has_request_context, request

from newsreader import i18n

#: Not "tz": VAL Tracker, at the same address, keeps its own there (minutes from UTC), and each site undid the other's.
COOKIE = "newsbridge-zone"
OF_LANGUAGE = {"ja": "Asia/Tokyo", "ko": "Asia/Seoul", "zh-TW": "Asia/Taipei", "en-GB": "Europe/London"}
#: The cities of the masthead's clocks (where the outlets are, and the reader's own).
CITIES = (
    ("ロンドン", "Europe/London"),
    ("台北", "Asia/Taipei"),
    ("ソウル", "Asia/Seoul"),
    ("東京", "Asia/Tokyo"),
)
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}")


@lru_cache(maxsize=64)
def named(name: str) -> ZoneInfo | None:
    """The zone of an IANA name; None for anything else, and on a computer without the zones (Windows without tzdata)."""
    if len(name) > 64 or not _NAME.fullmatch(name):
        return None
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError, OSError:  # "Asia" is a folder of the zones, not one
        return None


def current() -> ZoneInfo | None:
    """The zone of the page being made; None (then the computer's own clock counts) where no zones are at hand."""
    if not has_request_context():
        return named(OF_LANGUAGE[i18n.current()])
    if "zone" not in g:
        g.zone = named(request.cookies.get(COOKIE, "")) or named(OF_LANGUAGE[i18n.current()])
    return g.zone


def local(moment: datetime) -> datetime:
    """``moment`` as the reader's clock shows it."""
    return moment.astimezone(current())


def city() -> str:
    """The zone's name for the reader: a city of the masthead in the page's language, any other as the zones spell it
    ("New York"); "" where no zones are at hand."""
    zone = current()
    if zone is None:
        return ""
    for name, key in CITIES:
        if key == zone.key:
            return i18n.text(name)
    said = zone.key.rpartition("/")[2].replace("_", " ")
    return f" {said} " if i18n.current() in ("ja", "zh-TW") else said


def clock(name: str) -> str:
    """The time now in a zone ("21:05")."""
    return datetime.now(zone).strftime("%H:%M") if (zone := named(name)) else "--:--"


def clocks() -> list[tuple[str, str, str]]:
    """(city, zone, time now) for the masthead; app.js keeps them going, and fills in the time itself where Python
    knows no zones."""
    return [(name, key, clock(key)) for name, key in CITIES]
