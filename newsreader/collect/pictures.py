"""The pictures of a collection's new articles: each article's own one is fetched and made small before the article is
in the library.

Until 2026-12-25 the first reader of a page with a new article waited for both, one and a half to two seconds a picture
on the small server; and with a collection every hour and few readers, most of them were the first. The other pictures
of an article still come when somebody opens it (services/images.py).
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from newsreader.services import images

_log = logging.getLogger("news_autofetch")

#: A picture host that failed this often is left alone for the rest of the collection: one that does not answer costs
#: images.FETCH_TIMEOUT_SECONDS each time.
FAILURES = 2


class Pictures:
    """One collection's. ``allowed(url)``: whether the host's robots.txt lets a collector have it (collect/autofetch.py);
    ``db_path``: the library index, which knows the outlets' logos (no page shows those)."""

    def __init__(self, allowed: Callable[[str], bool], db_path: Path | None = None) -> None:
        self.allowed = allowed
        self.logos: set[str] = set()
        self.failed: Counter[str] = Counter()
        if db_path is not None and Path(db_path).is_file():
            from newsreader.library import index  # late: the index pulls in more than discovery needs

            try:
                self.logos = index.outlet_pictures(db_path)
            except Exception as exc:  # the index is being repaired, say: a logo more is fetched
                _log.warning("Outlet logos unknown (%s)", type(exc).__name__)

    def prepare(self, target: Path, article: dict) -> None:
        """The picture the lists show for ``article``, beside ``target``, the file it is about to be saved as."""
        shown = article.get("images") or []
        source = shown[0]["src"] if shown else ""
        host = urlsplit(source).netloc
        if not images.allowed_image_url(source) or source in self.logos or self.failed[host] >= FAILURES:
            return
        try:
            if not self.allowed(source):
                return
            original = images.cached_or_fetch(source, images.media_dir_for(target), referer=article.get("url", ""))
            for size in images.VARIANT_WIDTHS:
                images.variant(original, size)
        except Exception as exc:  # a picture never costs the article: whoever opens it asks for the picture again
            self.failed[host] += 1
            _log.info(
                "Picture not ready (%s): %s", exc if isinstance(exc, images.ImageUnavailable) else repr(exc), source
            )
