"""The times of the pages are in the reader's own time zone (web/zones.py), whatever zone the server runs in: the public
server runs in UTC, and every time and 今日 / 昨日 was nine hours early in Japan."""

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stories import bbc
from test_web import H, WebTestCase

from newsreader.library import index
from newsreader.web import zones


class ZoneTests(WebTestCase):
    def setUp(self):
        super().setUp()
        (self.root / "BBC" / "dated.html").write_bytes(bbc("Dated headline", "2026-12-24T19:38:37Z"))
        index.sync(self.root, self.db, force=True)
        items = index.list_articles(self.db, query="Dated headline", per_page=1)["items"]
        self.address = f"/a/{items[0]['id']}"

    def page(self, address: str, lang: str = "ja", zone: str | None = None) -> str:
        self.client.delete_cookie(zones.COOKIE)
        if zone is not None:
            self.client.set_cookie(zones.COOKIE, zone)
        self.client.set_cookie("lang", lang)
        response = self.client.get(address, headers=H)
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_a_first_page_is_in_the_zone_of_its_language(self):
        for lang, said, foot in (
            ("ja", "2026年12月25日（金）04:38", "時刻は東京の時間です。"),
            ("ko", "2026년 12월 25일 (금) 04:38", "시각은 서울 시간입니다."),
            ("zh-TW", "2026年12月25日（週五）03:38", "時間以台北時間為準。"),
            ("en-GB", "Thu 24 Dec 2026, 19:38", "Times are London time."),
        ):
            with self.subTest(lang=lang):
                page = self.page(self.address, lang)
                self.assertIn(said, page)
                self.assertIn(foot, page)

    def test_then_the_zone_of_the_device_counts(self):
        page = self.page(self.address, "en-GB", "Asia/Tokyo")
        self.assertIn("Fri 25 Dec 2026, 04:38", page)
        self.assertIn("Times are Tokyo time.", page)
        page = self.page(self.address, "ja", "America/New_York")
        self.assertIn("2026年12月24日（木）14:38", page)
        self.assertIn("時刻は New York の時間です。", page)
        # the list's days too: the same article is a day later in Japan
        self.assertIn("12月24日（木）", self.page("/?q=Dated", zone="America/New_York"))
        self.assertIn("12月25日（金）", self.page("/?q=Dated"))

    def test_what_is_no_zone_is_ignored(self):
        for name in ("", "Asia", "Mars/Base", "../../etc/passwd", "/etc/localtime", "x" * 500, "Asia/Tokyo;x", "é"):
            with self.subTest(name=name):
                self.assertIsNone(zones.named(name))
        self.assertIn("2026年12月25日（金）04:38", self.page(self.address, zone="Mars/Base"))

    @unittest.skipUnless(hasattr(time, "tzset"), "the zone of a process can be set only on Unix")
    def test_the_servers_own_clock_says_nothing(self):
        import os
        from unittest import mock

        self.addCleanup(time.tzset)
        for own in ("UTC", "America/Los_Angeles"):
            with mock.patch.dict(os.environ, {"TZ": own}):
                time.tzset()
                self.assertIn("2026年12月25日（金）04:38", self.page(self.address))


if __name__ == "__main__":
    unittest.main()
