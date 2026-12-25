"""What a link shows where it is pasted (X, Discord, LINE, KakaoTalk ...): each page names itself."""

import re
import struct
import sys
import unittest
from html import unescape
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import H, WebTestCase

from newsreader.services import translation

PAGES = ("/", "/stories", "/digest", "/timeline", "/map", "/outlets", "/changes")


def tags(html: str) -> dict:
    found = re.findall(r'<meta (?:property|name)="((?:og|twitter):[^"]+|description)" content="([^"]*)"', html)
    names = [name for name, _ in found]
    assert len(names) == len(set(names)), names  # an app takes the first of two, or the last
    return {name: unescape(content) for name, content in found}


class SharingTests(WebTestCase):
    def page(self, path: str, lang: str = "ja") -> str:
        self.client.set_cookie("lang", lang, domain="localhost")
        response = self.client.get(path, headers=H)
        self.assertEqual(response.status_code, 200, path)
        return response.get_data(as_text=True)

    def test_every_page_says_what_it_is(self):
        for lang in ("ja", "ko", "en-GB", "zh-TW"):
            said = {path: tags(self.page(path, lang)) for path in PAGES}
            for path, found in said.items():
                with self.subTest(lang=lang, path=path):
                    self.assertEqual(found["og:description"], found["description"])
                    self.assertEqual(found["og:site_name"], "NewsBridge")
                    self.assertGreater(len(found["og:description"]), 25)
                    if lang != "ja":
                        self.assertFalse(re.findall("[ぁ-んァ-ヶ]", found["og:title"] + found["og:description"]))
            for tag in ("og:title", "og:description", "og:url"):
                self.assertEqual(len({found[tag] for found in said.values()}), len(PAGES), (lang, tag))

    def test_the_front_page_has_a_large_picture(self):
        found = tags(self.page("/"))
        self.assertEqual(found["og:title"], "NewsBridge｜翻訳して読み比べるニュース")
        self.assertEqual(found["twitter:card"], "summary_large_image")
        self.assertRegex(found["og:image"], r"^http://localhost/static/og\.png\?v=")
        picture = self.client.get(found["og:image"].removeprefix("http://localhost"), headers=H).get_data()
        self.assertEqual(struct.unpack(">II", picture[16:24]), (1200, 630))  # IHDR of the PNG
        self.assertEqual((found["og:image:width"], found["og:image:height"]), ("1200", "630"))
        self.assertLess(len(picture), 100_000)

    def test_a_list_that_is_narrowed_down_says_to_what(self):
        self.assertEqual(tags(self.page("/?source=CNA"))["og:title"], "CNA | NewsBridge")

    def test_an_article_comes_with_its_own_photo_as_the_outlet_made_it(self):
        found = tags(self.page(f"/a/{self.cna}"))
        self.assertRegex(found["og:image"], rf"^http://localhost/img/{self.cna}/0\?k=\w+$")  # not the WebP of the page
        self.assertNotIn("og:image:width", found)  # nobody measured it
        self.assertEqual(found["twitter:card"], "summary_large_image")
        self.assertEqual(found["og:type"], "article")
        self.assertEqual(found["og:description"], "First CNA paragraph.")

    def test_an_article_opens_in_the_readers_language_once_that_is_kept(self):
        def kept(texts, target, kind="title"):
            said = {"title": "見出しの訳", "lead": "書き出しの訳。"}[kind]
            return [said if text in ("CNA headline", "First CNA paragraph.") else "" for text in texts]

        with mock.patch.object(translation, "cached_titles", kept):
            found = tags(self.page(f"/a/{self.cna}"))
        self.assertEqual(found["og:title"], "見出しの訳｜CNA")
        self.assertEqual(found["og:description"], "書き出しの訳。")  # the headline stands above it, once


if __name__ == "__main__":
    unittest.main()
