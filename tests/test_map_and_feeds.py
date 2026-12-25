"""ニュース地図, 出典の偏り目安 and the feed list (OPML), 2026-12-17."""

import sys
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import H, WebTestCase

from newsreader.library import index, names, places, provenance

VISITOR = {"headers": {"Host": "sites.duckdns.org"}, "environ_overrides": {"homepage.visitor": True}}


class PlaceTests(unittest.TestCase):
    def test_names_and_capitals_in_each_language(self):
        self.assertEqual(places.countries_in("Talks in Washington; Seoul replies"), {"840", "410"})
        self.assertEqual(places.countries_in("북한, 평양에서 회의"), {"408"})
        self.assertEqual(places.countries_in("日本與台灣合作"), {"392", "158"})
        # one or many of a people: the same country
        found = places.countries_in("Houthis and Iranians met a Houthi envoy in the Philippines")
        self.assertEqual(found, {"887", "364", "608"})
        # whole words only: "Usual" is not the US, "Iranian" is Iran
        self.assertEqual(places.countries_in("Usual business for Iranian firms"), {"364"})

    def test_the_map_counts_every_country_the_news_names(self):
        """Half of the map could never be anything but blank: 13 headlines about Serbia, 0 on the map (2026-12-26)."""
        for text, country in (
            ("塞爾維亞大爆炸", "688"),
            ("쿠웨이트 정부가 이라크", "414"),
            ("Greenland's PM said", "304"),
            ("남수단 내년 870만명", "728"),
            ("요르단강 서안 베들레헴", "275"),
            ("數千民眾齊聚約旦河西岸", "275"),
            ("아이티 갱단 폭력", "332"),
            ("海地首都太子港", "332"),
            ("가나 대통령 방한", "288"),
        ):
            self.assertEqual(places.countries_in(text), {country} | ({"368"} if "이라크" in text else set()), text)
        # words that only look like a country
        for text in (
            *("아이티센그룹, 2027년", "부탄가스 폭발", "오만한 태도", "말리지 마라", "금리 어디로 가나", "암만 해도"),
            *(
                "沿海地區",
                "透過AI與「海地星空」網路",
                "參加彭博論壇",
                "歐巴馬利用",
                "Jordan Bardella said",
                "Iceland boss says",
            ),
        ):
            self.assertEqual(places.countries_in(text), set(), text)
        self.assertEqual(places.countries_in("上海地鐵 印尼日惹 소말리아 索馬利亞"), {"360", "706"})

    def test_the_colours_tell_few_articles_from_many(self):
        self.assertEqual([places.level(count, 685) for count in (1, 5, 6, 30, 122, 186, 685)], [1, 1, 2, 3, 3, 4, 4])
        self.assertEqual((places.level(1, 1), places.level(2, 2)), (1, 3))

    def test_every_country_has_four_names_in_the_right_script(self):
        for row in places.COUNTRIES:
            self.assertTrue(all(row[1:5]), row)
            row[4].encode("cp950")  # zh-TW: Big5 characters only
            self.assertNotRegex(row[3], r"[\u3040-\u30ff\u4e00-\u9fff]", row)
        missing = [row[2] for row in places.COUNTRIES if row[0] not in places.outlines()]
        self.assertEqual(missing, ["Singapore"])  # too small for the 1:110m outlines; still in the list


class BiasTests(unittest.TestCase):
    def test_levels(self):
        self.assertIsNone(provenance.bias({"AP": 4}))
        self.assertEqual(provenance.bias({"AP": 6, "Reuters": 2})["level"], "偏りが大きい")
        self.assertEqual(provenance.bias({"AP": 4, "Reuters": 3, "AFP": 3})["level"], "やや偏り")
        lean = provenance.bias({str(n): 1 for n in range(10)})
        self.assertEqual((lean["level"], lean["spread"]), ("分散", 8))


class MapPageTests(WebTestCase):
    def setUp(self):
        super().setUp()
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with closing(index.connect(self.db)) as db:
            db.execute("UPDATE articles SET published = ?", (now,))
            db.execute("UPDATE articles SET title = 'Taiwan and Japan talk' WHERE id = ?", (self.cna,))
            db.commit()
        places._COUNTS.clear()

    def test_the_map_counts_countries_and_links_to_a_search(self):
        page = self.client.get("/map", headers=H).get_data(as_text=True)
        self.assertIn('<svg viewBox="0 0 360 150"', page)
        self.assertIn(f'href="/?q={quote("台湾")}"', page)
        self.assertIn("台湾 1 件", page)
        self.assertEqual(self.client.get("/map?days=99", headers=H).status_code, 200)

    def test_the_map_in_other_languages(self):
        page = self.client.get("/map?lang=ko", headers=H, follow_redirects=True).get_data(as_text=True)
        self.assertIn("대만", page)
        self.assertIn(f'href="/?q={quote("대만")}"', page)
        self.assertIn("뉴스 지도", page)

    def test_a_country_is_found_by_its_name_in_every_language(self):
        for country in places.BY_ID:
            found = {lang: names.known(places.name(country, lang)) for lang in ("ja", "ko", "en-GB", "zh-TW")}
            self.assertNotIn(None, found.values(), country)
            self.assertEqual(len({name.en for name in found.values()}), 1, country)


class OpmlTests(WebTestCase):
    def test_the_feed_list(self):
        response = self.client.get("/feeds.opml", **VISITOR)
        self.assertEqual(response.mimetype, "text/x-opml")
        root = ET.fromstring(response.data)
        here, original = root.find("body")
        outlets = [o.get("text") for o in here]
        self.assertIn("BBC", outlets)
        self.assertTrue(all("/feed.xml?source=" in o.get("xmlUrl") for o in here))
        self.assertTrue(
            all(o.get("xmlUrl").endswith("&lang=ja") for o in here)
        )  # the reader app is told it by the address
        bbc = [o for o in original if o.get("text") == "BBC"]
        self.assertIn("www.bbc.com", bbc[0].get("hosts"))
        outlets = self.client.get("/outlets", headers=H).get_data(as_text=True)
        self.assertIn("data-opml-import", outlets)


if __name__ == "__main__":
    unittest.main()
