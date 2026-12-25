"""The hourly collection end to end, offline: discovery -> robots.txt -> fetch -> save ->
status.json -> index -> visible on the list page with a fresh header badge.

The news sites are replaced by canned responses; everything is written to a temp dir.
"""

import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_extractor import CNA, NORMAL

from newsreader.collect import autofetch, pictures, runner
from newsreader.library import index, status
from newsreader.services import images, settings
from newsreader.web import create_app

ROBOTS_OK = b"User-agent: *\nAllow: /\n"
BBC_ARTICLE = NORMAL.replace(b"<head>", b'<head><link rel="canonical" href="https://www.bbc.com/news/articles/c1">')
BBC_NO_BODY = b'<html><head><link rel="canonical" href="https://www.bbc.com/news/videos/v1"></head><body></body></html>'
CNA_ARTICLE = CNA.replace(
    b"https://www.cna.com.tw/news/aopl/example.aspx", b"https://www.cna.com.tw/news/aopl/202610180001.aspx"
)

BBC_FEED = b"""<?xml version="1.0"?><rss><channel>
<item><link>https://www.bbc.com/news/articles/c1</link></item>
<item><link>https://www.bbc.com/news/videos/v1</link></item>
<item><link>https://www.bbc.com/sport/ignored</link></item>
</channel></rss>"""
CNA_FEED = b"""<?xml version="1.0"?><rss><channel>
<item><link>https://www.cna.com.tw/news/aopl/202610180001.aspx</link></item>
</channel></rss>"""

from test_yonhap import YONHAP

YONHAP_FEED = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><title>Yonhap item</title><link>https://www.yna.co.kr/view/AKR20261019174900007</link></item>
<item><title>English service</title><link>https://www.yna.co.kr/view/AEN20261019000100315</link></item>
</channel></rss>"""

RESPONSES = {
    "https://feeds.bbci.co.uk/robots.txt": (ROBOTS_OK, "text/plain"),
    "https://www.bbc.com/robots.txt": (ROBOTS_OK, "text/plain"),
    "https://feeds.feedburner.com/robots.txt": (ROBOTS_OK, "text/plain"),
    "https://www.cna.com.tw/robots.txt": (ROBOTS_OK, "text/plain"),
    "https://feeds.bbci.co.uk/news/world/rss.xml": (BBC_FEED, "application/rss+xml"),
    "https://feeds.feedburner.com/rsscna/intworld": (CNA_FEED, "application/rss+xml"),
    "https://www.bbc.com/news/articles/c1": (BBC_ARTICLE, "text/html"),
    "https://www.bbc.com/news/videos/v1": (BBC_NO_BODY, "text/html"),
    "https://www.cna.com.tw/news/aopl/202610180001.aspx": (CNA_ARTICLE, "text/html"),
    "https://www.yna.co.kr/robots.txt": (b"User-agent: *\nAllow: /\nDisallow: /view/AEN*\n", "text/plain"),
    "https://www.yna.co.kr/rss/international.xml": (YONHAP_FEED, "application/rss+xml"),
    "https://www.yna.co.kr/view/AKR20261019174900007": (YONHAP, "text/html"),
}


class FakeResponse(io.BytesIO):
    def __init__(self, url, data, content_type):
        super().__init__(data)
        self.url = url
        self.headers = mock.Mock()
        self.headers.get_content_type.return_value = content_type

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_urlopen(request, timeout=None):
    url = request.full_url if hasattr(request, "full_url") else request
    if url not in RESPONSES:
        from urllib.error import HTTPError

        raise HTTPError(url, 404, "not found", {}, None)
    data, content_type = RESPONSES[url]
    return FakeResponse(url, data, content_type)


def photo(width: int = 1800, height: int = 1000) -> bytes:
    """A JPEG with something in it."""
    from PIL import Image

    out = io.BytesIO()
    Image.radial_gradient("L").resize((width, height)).convert("RGB").save(out, "JPEG", quality=90)
    return out.getvalue()


class CollectionEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.instance = self.tmp / "instance"
        self.root = self.tmp / "articles"
        self.root.mkdir()
        self.fetched: list[tuple[str, int]] = []  # (picture, how many articles were there then)
        autofetch._robots_cache.clear()
        self.patches = [
            mock.patch.object(autofetch, "urlopen", fake_urlopen),
            mock.patch.object(images, "_download", self.picture),
            mock.patch.object(runner, "INSTANCE_DIRECTORY", self.instance),
            mock.patch.object(runner, "LOCK_FILE", self.instance / "collector.lock"),
            mock.patch.object(runner, "get_library_root", lambda: self.root),
            mock.patch.object(runner.library, "DEFAULT_DB_PATH", self.instance / "library.sqlite3"),
            mock.patch.object(settings, "SETTINGS_PATH", self.instance / "settings.json"),
            mock.patch.object(sys, "argv", ["collector.py", "--once"]),
        ]
        for patch in self.patches:
            patch.start()
        # Logging must go to the temp instance dir, not the real one.
        for handler in list(autofetch._log.handlers):
            autofetch._log.removeHandler(handler)

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        for handler in list(autofetch._log.handlers):
            handler.close()
            autofetch._log.removeHandler(handler)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def picture(self, source: str, referer: str) -> tuple[bytes, str]:
        self.fetched.append((source, len(list(self.root.glob("Yonhap/*.html")))))
        return photo(), ".jpg"

    def test_a_new_article_comes_with_its_picture(self):
        """Fetched and made small in both sizes before the article is there; its other pictures when it is opened."""
        self.assertEqual(runner.main(), 0)
        source = "https://img1.yna.co.kr/photo/yna/YH/2026/10/19/PYH2026101909630001300_P4.jpg"
        self.assertEqual(self.fetched, [(source, 0)])
        made = {path.name.partition(".")[2] for path in self.root.glob("Yonhap/*_media/*")}
        self.assertEqual(made, {"jpg", "w480.webp", "w1200.webp"})

        app = create_app(self.root, self.instance / "library.sqlite3", start_background=False, secret_key=b"k" * 32)
        client = app.test_client()
        page = client.get("/", headers={"Host": "localhost"}).get_data(as_text=True)
        address = re.search(r'<img src="(/img/[^"]+)"', page)[1].replace("&amp;", "&")
        answer = client.get(address, headers={"Host": "localhost"})
        self.assertEqual((answer.status_code, answer.mimetype), (200, "image/webp"))
        self.assertEqual(len(self.fetched), 1, "whoever opens the page waits for no other server")

    def test_a_picture_host_that_wants_no_collectors_is_left_to_the_readers(self):
        asked = {"https://img1.yna.co.kr/robots.txt": (b"User-agent: *\nDisallow: /photo/\n", "text/plain")}
        with mock.patch.dict(RESPONSES, asked):
            self.assertEqual(runner.main(), 0)
        self.assertEqual(self.fetched, [])
        self.assertEqual(len(list(self.root.glob("Yonhap/*.html"))), 1)

    def test_a_picture_that_does_not_come_costs_no_article(self):
        asked = []

        def silent(source, referer):
            asked.append(source)
            raise TimeoutError(source)

        with mock.patch.object(images, "_download", silent):
            self.assertEqual(runner.main(), 0)
            self.assertEqual((len(asked), len(list(self.root.glob("Yonhap/*.html")))), (1, 1))
            kept = pictures.Pictures(lambda url: True)
            for n in range(4):  # a host that does not answer is not waited for again and again
                article = {"images": [{"src": f"https://img2.yna.co.kr/{n}.jpg"}]}
                kept.prepare(self.root / "Yonhap" / f"{n}.html", article)
        self.assertEqual(len(asked), 1 + pictures.FAILURES)

    def test_an_outlets_logo_is_not_fetched(self):
        kept = pictures.Pictures(lambda url: True)
        kept.logos = {"https://img1.yna.co.kr/logo.jpg"}
        for shown in ([{"src": "https://img1.yna.co.kr/logo.jpg"}], [], [{"src": "https://elsewhere.example/a.jpg"}]):
            kept.prepare(self.root / "a.html", {"images": shown})
        self.assertEqual(self.fetched, [])

    def test_collection_saves_reports_indexes_and_shows_on_the_list(self):
        self.assertEqual(runner.main(), 0)
        saved = sorted(p.relative_to(self.root).as_posix() for p in self.root.glob("*/*.html"))
        self.assertEqual(len(saved), 3, saved)  # BBC text, CNA and Yonhap articles; the video page has no body

        data = json.loads((self.instance / "status.json").read_text(encoding="utf-8"))
        collector = data["collector"]
        self.assertTrue(collector["ok"])
        self.assertFalse(collector["running"])
        self.assertEqual(collector["sites"]["BBC"]["saved"], 1)
        self.assertEqual(collector["sites"]["BBC"]["skipped"], 1)
        self.assertEqual(collector["sites"]["CNA"]["saved"], 1)
        self.assertEqual(collector["sites"]["Yonhap"]["saved"], 1)  # the English-service link is not an article
        self.assertNotIn("NAVER NEWS", collector["sites"])
        self.assertTrue(collector["library_root"])  # lets a copy showing this folder follow this task
        self.assertEqual(data["library"]["result"]["added"], 3)

        app = create_app(self.root, self.instance / "library.sqlite3", start_background=False, secret_key=b"k" * 32)
        page = app.test_client().get("/", headers={"Host": "localhost"}).get_data(as_text=True)
        self.assertIn("News Headline", page)
        self.assertIn("CNA headline", page)
        self.assertIn("取得 たった今", page)
        status_page = app.test_client().get("/status", headers={"Host": "localhost"}).get_data(as_text=True)
        self.assertIn("Yonhap", status_page)

        # Second run: everything is a duplicate, nothing new saved, still ok.
        autofetch._robots_cache.clear()
        self.assertEqual(runner.main(), 0)
        self.assertEqual(len(list(self.root.glob("*/*.html"))), 3)
        again = json.loads((self.instance / "status.json").read_text(encoding="utf-8"))["collector"]
        self.assertEqual(again["sites"]["BBC"]["duplicates"] + again["sites"]["BBC"]["saved"], 1)

    def test_section_feeds_add_a_few_articles_each_and_their_kind_is_known(self):
        responses = dict(RESPONSES)
        finance = [f"https://www.cna.com.tw/news/afe/20261018000{n}.aspx" for n in (2, 3, 4)]
        responses["https://feeds.feedburner.com/rsscna/finance"] = (
            (
                "<?xml version='1.0'?><rss><channel>"
                + "".join(f"<item><link>{u}</link></item>" for u in finance)
                + "</channel></rss>"
            ).encode(),
            "application/rss+xml",
        )
        for u in finance:
            responses[u] = (
                CNA.replace(b"https://www.cna.com.tw/news/aopl/example.aspx", u.encode()).replace(
                    b"<h1>", f"<h1>{u[-8:]} ".encode(), 1
                ),
                "text/html",
            )

        def opener(request, timeout=None):
            target = request.full_url if hasattr(request, "full_url") else request
            if target not in responses:
                from urllib.error import HTTPError

                raise HTTPError(target, 404, "not found", {}, None)
            return FakeResponse(target, *responses[target])

        with mock.patch.object(autofetch, "urlopen", opener):
            self.assertEqual(runner.main(), 0)
        collector = json.loads((self.instance / "status.json").read_text(encoding="utf-8"))["collector"]
        self.assertTrue(collector["ok"], "missing section feeds (404 here) are not a failed collection")
        self.assertEqual(collector["sites"]["CNA"]["saved"], 1 + autofetch.MAX_NEW_PER_SECTION_FEED)
        db = self.instance / "library.sqlite3"
        index.sync(self.root, db, force=True)
        self.assertEqual(index.genre_counts(db, source="CNA").get("economy"), autofetch.MAX_NEW_PER_SECTION_FEED)
        self.assertEqual(index.list_articles(db, genre="economy")["total"], autofetch.MAX_NEW_PER_SECTION_FEED)

    def run_with(self, url, body, env="1"):
        responses = dict(RESPONSES)
        responses[url] = (body, "text/html")

        def opener(request, timeout=None):
            target = request.full_url if hasattr(request, "full_url") else request
            if target not in responses:
                from urllib.error import HTTPError

                raise HTTPError(target, 404, "not found", {}, None)
            return FakeResponse(target, *responses[target])

        with mock.patch.object(autofetch, "urlopen", opener), mock.patch.dict(os.environ, {"NEWS_SLIM_ON_SAVE": env}):
            self.assertEqual(runner.main(), 0)

    def test_new_pages_are_saved_slimmed_when_extraction_is_identical(self):
        fat = BBC_ARTICLE.replace(
            b"</head>", b"<script>" + b"var x = 1;" * 2000 + b"</script><style>p{color:red}</style></head>"
        )
        self.run_with("https://www.bbc.com/news/articles/c1", fat)
        saved = next(self.root.glob("BBC/*.html")).read_bytes()
        self.assertLess(len(saved), len(fat) // 4)
        self.assertNotIn(b"<script>", saved)
        from newsreader.sources import extract_article

        self.assertEqual(extract_article(saved), extract_article(fat))
        # The slimmed file keeps its canonical link, so the next run sees it as a duplicate.
        autofetch._robots_cache.clear()
        self.run_with("https://www.bbc.com/news/articles/c1", fat)
        self.assertEqual(len(list(self.root.glob("BBC/*.html"))), 1)

    def test_original_is_kept_when_slimming_would_change_the_article(self):
        # Text inside an inline <svg>: the extractor reads it, slimming would drop it.
        page = CNA_ARTICLE.replace(
            b'<div class="paragraph"><p>Second CNA paragraph.</p></div>',
            b'<div class="paragraph"><p>Chart<svg><text>2026</text></svg></p></div>'
            b"<script>" + b"x" * 5000 + b"</script>",
        )
        from newsreader.sources import extract_article

        self.assertIn("Chart 2026", extract_article(page)["paragraphs"])
        self.run_with("https://www.cna.com.tw/news/aopl/202610180001.aspx", page)
        self.assertEqual(next(self.root.glob("CNA/*.html")).read_bytes(), page)

    def test_slimming_can_be_turned_off(self):
        fat = BBC_ARTICLE.replace(b"</head>", b"<script>" + b"y" * 5000 + b"</script></head>")
        self.run_with("https://www.bbc.com/news/articles/c1", fat, env="0")
        self.assertEqual(next(self.root.glob("BBC/*.html")).read_bytes(), fat)

    def test_unreadable_pages_are_not_downloaded_again_for_a_day(self):
        requested = []

        def counting(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else request
            requested.append(url)
            return fake_urlopen(request, timeout)

        with mock.patch.object(autofetch, "urlopen", counting):
            self.assertEqual(runner.main(), 0)
            self.assertEqual(requested.count("https://www.bbc.com/news/videos/v1"), 1)
            memory = json.loads((self.instance / "collector_skipped.json").read_text(encoding="utf-8"))
            self.assertEqual(list(memory), ["https://www.bbc.com/news/videos/v1"])
            autofetch._robots_cache.clear()
            self.assertEqual(runner.main(), 0)
            self.assertEqual(requested.count("https://www.bbc.com/news/videos/v1"), 1)  # not fetched again
            again = json.loads((self.instance / "status.json").read_text(encoding="utf-8"))["collector"]
            self.assertEqual(again["sites"]["BBC"]["skipped"], 1)  # still reported as skipped
            # A day later it is tried once more.
            stale = {url: at - autofetch.SKIP_REMEMBER_SECONDS - 1 for url, at in memory.items()}
            (self.instance / "collector_skipped.json").write_text(json.dumps(stale), encoding="utf-8")
            autofetch._robots_cache.clear()
            self.assertEqual(runner.main(), 0)
            self.assertEqual(requested.count("https://www.bbc.com/news/videos/v1"), 2)

    def test_network_failures_are_not_remembered_and_a_corrupt_memory_is_ignored(self):
        (self.instance).mkdir(parents=True, exist_ok=True)
        (self.instance / "collector_skipped.json").write_text("{not json", encoding="utf-8")
        broken = dict(RESPONSES)
        del broken["https://www.cna.com.tw/news/aopl/202610180001.aspx"]  # 404 -> failed, not unreadable

        def opener(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else request
            if url not in broken:
                from urllib.error import HTTPError

                raise HTTPError(url, 404, "not found", {}, None)
            return FakeResponse(url, *broken[url])

        with mock.patch.object(autofetch, "urlopen", opener):
            self.assertEqual(runner.main(), 0)
        memory = json.loads((self.instance / "collector_skipped.json").read_text(encoding="utf-8"))
        self.assertNotIn("https://www.cna.com.tw/news/aopl/202610180001.aspx", memory)

    def test_unreachable_site_is_reported_and_others_still_collected(self):
        broken = dict(RESPONSES)
        del broken["https://feeds.bbci.co.uk/news/world/rss.xml"]

        def partial(request, timeout=None):
            url = request.full_url
            if url == "https://feeds.bbci.co.uk/news/world/rss.xml":
                from urllib.error import URLError

                raise URLError("offline")
            return fake_urlopen(request, timeout)

        with mock.patch.object(autofetch, "urlopen", partial):
            self.assertEqual(runner.main(), 0)
        collector = json.loads((self.instance / "status.json").read_text(encoding="utf-8"))["collector"]
        self.assertIn("失敗", collector["sites"]["BBC"]["error"])
        self.assertEqual(collector["sites"]["CNA"]["saved"], 1)

    def test_the_server_knows_until_when_the_collector_is_at_work(self):
        path = self.instance / "status.json"
        steps = []
        for module, name in ((runner, "fetch_cycle"), (runner, "update_library_index"), (runner, "expire_old")):
            real = getattr(module, name)
            step = lambda *a, _real=real, _name=name, **k: (
                steps.append((_name, status.collecting(path))),
                _real(*a, **k),
            )[1]
            self.enterContext(mock.patch.object(module, name, step))
        self.enterContext(
            mock.patch(
                "newsreader.library.pipeline.refresh_stories",
                lambda *a: steps.append(("groups", status.collecting(path))),
            )
        )
        self.assertEqual(runner.main(), 0)
        self.assertEqual([name for name, _ in steps], ["fetch_cycle", "expire_old", "update_library_index", "groups"])
        self.assertTrue(all(at_work for _, at_work in steps), steps)
        self.assertFalse(status.collecting(path))
        # one that was stopped on the way (the computer went off) is not waited for all day
        status.update("collector", {"working": True}, path=path)
        self.assertTrue(status.collecting(path))
        status.update("collector", {"started": "2026-12-25T05:00:00Z"}, path=path)
        self.assertFalse(status.collecting(path))

    def test_crash_is_recorded_as_a_failed_collection(self):
        with mock.patch.object(runner, "fetch_cycle", side_effect=RuntimeError("boom")):
            self.assertEqual(runner.main(), 1)
        self.assertFalse(status.collecting(self.instance / "status.json"))
        collector = json.loads((self.instance / "status.json").read_text(encoding="utf-8"))["collector"]
        self.assertFalse(collector["ok"])
        self.assertIn("RuntimeError", collector["error"])
        self.assertEqual(status.badge({"collector": collector})["tone"], "bad")


class ExistingPagesTests(unittest.TestCase):
    """What is saved already comes from the library index; only pages it has not read are parsed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root, self.db = self.tmp / "articles", self.tmp / "library.sqlite3"
        (self.root / "BBC").mkdir(parents=True)
        (self.root / "BBC" / "c1.html").write_bytes(BBC_ARTICLE)
        index.sync(self.root, self.db, force=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def existing(self):
        with mock.patch.object(autofetch, "_page_url", wraps=autofetch._page_url) as parsed:
            urls = autofetch._existing_article_urls(self.root / "BBC", (), autofetch._indexed_urls(self.db, "BBC"))
        return urls, parsed.call_count

    def test_an_indexed_page_is_not_parsed_again(self):
        self.assertEqual(self.existing(), ({"https://www.bbc.com/news/articles/c1"}, 0))

    def test_a_page_the_index_has_not_read_as_it_is_now_is_parsed(self):
        (self.root / "BBC" / "c2.html").write_bytes(BBC_ARTICLE.replace(b"articles/c1", b"articles/c2"))
        page = self.root / "BBC" / "c1.html"
        os.utime(page, ns=(page.stat().st_atime_ns, page.stat().st_mtime_ns + 1_000_000_000))  # changed since
        urls, parsed = self.existing()
        self.assertEqual(urls, {"https://www.bbc.com/news/articles/c1", "https://www.bbc.com/news/articles/c2"})
        self.assertEqual(parsed, 2)

    def test_without_an_index_every_page_is_parsed(self):
        self.assertEqual(autofetch._indexed_urls(self.tmp / "missing.sqlite3", "BBC"), {})
        self.assertEqual(autofetch._indexed_urls(None, "BBC"), {})
        self.assertEqual(autofetch._existing_article_urls(self.root / "BBC"), {"https://www.bbc.com/news/articles/c1"})


class StatusFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "status.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_and_corrupt_files_never_break_reading(self):
        self.assertEqual(status.read(self.path), {})
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(status.read(self.path), {})
        self.assertEqual(status.badge({})["tone"], "idle")

    def test_corrupt_file_after_a_good_one_keeps_the_last_good_view(self):
        status.update("collector", {"ok": True, "finished": status.now_iso()}, path=self.path)
        good = status.read(self.path)
        self.path.write_text('{"collector": ', encoding="utf-8")  # a torn write
        os.utime(self.path, ns=(1, 1))
        self.assertEqual(status.read(self.path), good)

    def test_two_reports_within_one_tick_of_the_clock_are_both_seen(self):
        for working in (True, False, True):  # Windows: both within its 16 ms
            status.update("collector", {"started": status.now_iso(), "working": working}, path=self.path)
            os.utime(self.path, ns=(10**18, 10**18))
            self.assertEqual(status.collecting(self.path), working)

    def test_update_replaces_a_damaged_section_instead_of_failing(self):
        self.path.write_text(json.dumps({"collector": ["not", "an", "object"]}), encoding="utf-8")
        self.assertEqual(status.update("collector", {"ok": True}, path=self.path), {"ok": True})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"collector": {"ok": True}})

    def test_update_merges_sections_and_leaves_no_temp_files(self):
        status.update("collector", {"ok": True}, path=self.path)
        status.update("library", {"synced": "x"}, path=self.path)
        status.update("collector", {"seconds": 3}, path=self.path)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data, {"collector": {"ok": True, "seconds": 3}, "library": {"synced": "x"}})
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["status.json"])

    def test_pages_render_with_a_corrupt_status_file(self):
        from newsreader.web import create_app

        root = self.tmp / "articles"
        root.mkdir()
        self.path.write_text("garbage", encoding="utf-8")
        client = create_app(
            root, self.tmp / "library.sqlite3", start_background=False, secret_key=b"k" * 32
        ).test_client()
        for url in ("/", "/status"):
            self.assertEqual(client.get(url, headers={"Host": "localhost"}).status_code, 200, url)

    def test_badge_warns_when_collection_stopped_for_hours(self):
        old = "2000-01-01T00:00:00Z"
        self.assertEqual(status.badge({"collector": {"ok": True, "finished": old}})["tone"], "warn")
        self.assertEqual(status.badge({"collector": {"ok": True, "finished": status.now_iso()}})["tone"], "ok")
        self.assertEqual(status.badge({"collector": {"running": True}})["label"], "取得中…")


class SharedLibraryStatusTests(unittest.TestCase):
    """A second copy of the app showing another installation's article folder follows that
    installation's hourly collection in its header badge (its own task may not run at all)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "live" / "articles"
        self.root.mkdir(parents=True)
        self.live_status = self.tmp / "live" / "instance" / "status.json"
        self.own_status = self.tmp / "dev" / "instance" / "status.json"
        from newsreader.web import create_app

        self.app = create_app(
            self.root, self.tmp / "dev" / "library.sqlite3", start_background=False, secret_key=b"k" * 32
        )
        self.app.config["STATUS_PATH"] = self.own_status
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def page(self, url="/status"):
        return self.client.get(url, headers={"Host": "localhost"}).get_data(as_text=True)

    def test_badge_and_status_page_follow_the_newer_collection_beside_the_folder(self):
        status.update("collector", {"ok": True, "finished": "2000-01-01T00:00:00Z"}, path=self.own_status)
        status.update(
            "collector",
            {"ok": True, "finished": status.now_iso(), "library_root": str(self.root), "sites": {"BBC": {"saved": 2}}},
            path=self.live_status,
        )
        with self.app.test_request_context(headers={"Host": "localhost"}):
            from newsreader.web import status_view

            self.assertEqual(status.badge(status_view.status_data())["tone"], "ok")
        self.assertIn("記事フォルダ側の収集タスク", self.page())
        # a newer run of this copy's own task wins again
        status.update("collector", {"ok": True, "finished": "2999-01-01T00:00:00Z"}, path=self.own_status)
        self.assertNotIn("記事フォルダ側の収集タスク", self.page())

    def test_a_task_collecting_into_another_folder_is_ignored(self):
        status.update(
            "collector",
            {"ok": True, "finished": status.now_iso(), "library_root": str(self.tmp / "elsewhere")},
            path=self.live_status,
        )
        self.assertNotIn("記事フォルダ側の収集タスク", self.page())
        self.assertIn("まだ記録がありません", self.page())

    def test_this_copys_task_leaves_the_folder_to_the_owner_that_collected_recently(self):
        with mock.patch.object(runner, "status_path", return_value=self.own_status):
            self.assertFalse(runner.collected_elsewhere(self.root))  # nothing recorded there yet
            status.update(
                "collector",
                {"ok": True, "finished": status.now_iso(), "library_root": str(self.root)},
                path=self.live_status,
            )
            status._cache.clear()  # same-second rewrites: some file systems keep the mtime
            self.assertTrue(runner.collected_elsewhere(self.root))
            status.update("collector", {"ok": True, "finished": "2000-01-01T00:00:00Z"}, path=self.live_status)
            status._cache.clear()  # same-second rewrites: some file systems keep the mtime
            self.assertFalse(runner.collected_elsewhere(self.root))  # stale: collect here
            status.update("collector", {"ok": False, "finished": status.now_iso()}, path=self.live_status)
            status._cache.clear()  # same-second rewrites: some file systems keep the mtime
            self.assertFalse(runner.collected_elsewhere(self.root))  # failed there: collect here
        # the skip record defers to the owner's record on the status page
        status.update(
            "collector",
            {"ok": True, "finished": status.now_iso(), "library_root": str(self.root), "sites": {"BBC": {"saved": 2}}},
            path=self.live_status,
        )
        status.update(
            "collector",
            {"ok": True, "finished": "2999-01-01T00:00:00Z", "skipped_for": "x", "sites": {}},
            path=self.own_status,
        )
        self.assertIn("記事フォルダ側の収集タスク", self.page())

    def test_own_status_beside_the_folder_is_not_read_twice(self):
        from newsreader.web import status_view

        self.assertIsNone(status_view.library_collector(self.root, self.live_status))
        self.assertIsNone(status_view.library_collector(self.tmp / "nowhere" / "articles", self.own_status))


if __name__ == "__main__":
    unittest.main()
