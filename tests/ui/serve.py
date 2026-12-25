"""NewsBridge with a made-up day of news (sample.py), to look at and for tests/ui/check.js. Nothing is collected, fetched
or sent: the articles, their translated headlines and the pictures are made here, in a temporary folder that goes with it.

python tests/ui/serve.py [port, default 5077] [--owner]

http://127.0.0.1:5077/news/ is what a visitor of the public site sees. ``--owner``: what the owner sees on their own PC
(settings, the state of the collection, their word list). A change of a template or a script shows after a reload.
"""

from __future__ import annotations

import io
import os
import random
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1])]
os.environ["NEWS_HEADLINES_URL"] = ""  # the headlines are translated in sample.py, not downloaded
os.environ["NEWS_DEV"] = "1"
os.environ["NEWS_KEEP_DAYS"] = "0"

import sample
from apart import apart
from PIL import Image, ImageDraw
from waitress import serve


def picture(source: str, _referer: str = "") -> tuple[bytes, str]:
    """Hills under a sky, a different view for every address: what the outlets' servers would answer."""
    draws = random.Random(source)
    size = (1000, 1300) if draws.random() < 0.15 else (1200, 675)
    hue = draws.randrange(360)
    image = Image.new("RGB", size, f"hsl({hue}, 45%, 78%)")
    pen = ImageDraw.Draw(image)
    left, top, wide = draws.randrange(size[0]), draws.randrange(size[1] // 3), draws.randrange(60, 160)
    pen.ellipse((left, top, left + wide, top + wide), fill=f"hsl({(hue + 40) % 360}, 80%, 88%)")
    for depth in range(1, 5):
        base = size[1] * (0.35 + 0.14 * depth)
        points = [(x, base + draws.randrange(-60, 60)) for x in range(-100, size[0] + 200, 150)]
        pen.polygon([(0, size[1]), *points, size], fill=f"hsl({(hue + 150) % 360}, 30%, {66 - 12 * depth}%)")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=82)
    return out.getvalue(), ".jpg"


def library(folder: Path) -> None:
    """The saved pages, as the collector leaves them."""
    for outlet, name, when, page in sample.articles():
        target = folder / outlet / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page, encoding="utf-8")
        os.utime(target, (when, when))


def translated() -> None:
    """The headlines and openings in every language, as the round on GitHub leaves them (services/headlines.py)."""
    from newsreader.services import cache, headlines

    names = {"zh": "zh-hant"}
    made = {}
    for kind, said in sample.translations():
        for text in said.values():
            for lang, other in said.items():
                if other != text:
                    made[f"{names.get(lang, lang)}:{headlines.key(kind, text)}"] = other
    cache.put_many(headlines.KIND, made, headlines.KEEP_SECONDS)


def main() -> None:
    owner = "--owner" in sys.argv
    port = int(next((word for word in sys.argv[1:] if word.isdigit()), 5077))
    with tempfile.TemporaryDirectory(prefix="newsbridge-sample-", ignore_cleanup_errors=True) as made:
        tmp = Path(made)
        with apart(tmp, provider=True):
            from newsreader import portal
            from newsreader.library import status
            from newsreader.services import images
            from newsreader.web import create_app
            from newsreader.web.public import HOST_VISITOR_KEY

            images._download = picture
            library(tmp / "articles")
            translated()
            now = status.now_iso()
            status.update("collector", {"started": now, "finished": now, "ok": True}, path=tmp / "status.json")
            app = create_app(tmp / "articles", tmp / "library.sqlite3", secret_key=b"k" * 32, mount=portal.NEWS_MOUNT)
            app.extensions["first_round"].wait(60)
            site = portal.build(app)

            def seen(environ, start_response):
                return site(environ if owner else {**environ, HOST_VISITOR_KEY: True}, start_response)

            print(
                f"http://127.0.0.1:{port}/news/ ({'the owner' if owner else 'a visitor'}, Ctrl+C ends it)", flush=True
            )
            serve(seen, listen=f"127.0.0.1:{port}", threads=8, _quiet=True)


if __name__ == "__main__":
    main()
