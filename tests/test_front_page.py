"""The front page (一面): who reported a story when, each country's top story, the wire, and the chosen kinds of news."""

import json
import re
import sys
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from flask import g, request, request_finished

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_stories import NOBEL_ZH, NOBEL_ZH_EN, FakeTranslator, StoryTestCase, bbc

from newsreader.library import genres, index
from newsreader.phrases import mark
from newsreader.web import FIRST_PAGES, create_app, front_view, open_pages, public
from newsreader.web.pages import ROUTINE_TITLE, article_picture

H = {"Host": "127.0.0.1"}


def ago(hours: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def report(n: int, source: str, hours: float) -> dict:
    return {"id": n, "source": source, "published": ago(hours)}


class AxisTests(unittest.TestCase):
    def test_each_outlet_stands_at_its_first_report(self):
        story = {"members": [report(1, "Yonhap", 2), report(2, "BBC", 10), report(3, "BBC", 1), report(4, "CNA", 5)]}
        axis = front_view.axis(story, ["Yonhap", "BBC", "CNA", "InfoQ"])
        self.assertEqual([(m["source"], m["id"]) for m in axis["marks"]], [("BBC", 2), ("CNA", 4), ("Yonhap", 1)])
        places = [m["x"] for m in axis["marks"]]
        self.assertEqual(places, sorted(places))
        self.assertTrue(all(0 <= x <= 100 for x in places))
        self.assertEqual(axis["marks"][0]["after"], "")
        self.assertEqual(axis["silent"], ["InfoQ"])

    def test_labels_of_close_marks_do_not_share_a_line(self):
        story = {"members": [report(n, name, 9 - n / 10) for n, name in enumerate(("BBC", "CNA", "Yonhap"), 1)]}
        marks = front_view.axis(story, [])["marks"]
        self.assertEqual(sorted(m["level"] for m in marks), [0, 1, 2])

    def test_without_times_there_is_no_axis(self):
        self.assertIsNone(front_view.axis({"members": [{"id": 1, "source": "BBC", "published": ""}]}, []))


class RoutineTests(unittest.TestCase):
    def test_a_list_of_the_hours_headlines_is_not_a_story(self):
        for title in ("[연합뉴스 이 시각 헤드라인] - 18:00", "[오늘의 주요일정] 정치", "[부고] 홍길동씨 모친상"):
            self.assertTrue(ROUTINE_TITLE.match(title), title)
        self.assertFalse(ROUTINE_TITLE.match("[속보] 헌재, 탄핵 선고 일정 공지"))

    def test_draws_of_a_lottery_and_weather_tables_are_not_news(self):
        for title in (
            "今彩539第115308期開獎",
            "威力彩第115103期　頭獎槓龜",
            "세계의 날씨(12월25일)",
            "[북한날씨] 함경도 곳곳 눈·비",
        ):
            self.assertTrue(ROUTINE_TITLE.match(title), title)
        for title in ("大樂透頭獎1億元1注獨得　獎落台北信義區", '일기상청 "아이폰 날씨 앱 무허가 업무 해당"'):
            self.assertFalse(ROUTINE_TITLE.match(title), title)


class PhraseTests(unittest.TestCase):
    def test_no_break_inside_a_word_a_number_or_after_an_opening_mark(self):
        for text, wrong in (
            ("ウルジュ市施設公社SNSサポーターズ、コンテンツ121件を制作", "サ<wbr>ポ"),
            ("日本自衛隊員惨死事件容疑者、死亡した隊員を50回以上鞭打ったと供述", "50<wbr>回"),
            ("中国も米国との貿易休戦を6か月延長することを確認", "か<wbr>月"),
            ("一覧に出しません（その媒体を選んだときは出します）。", "（<wbr>"),
            ("[ショート] ロシア軍基地ドカン！…ウクライナ製弾道ミサイル", "<wbr>！"),
        ):
            with self.subTest(text=text):
                self.assertNotIn(wrong, mark(text, "ja"))
                self.assertIn("<wbr>", mark(text, "ja"))


class FrontPageTests(StoryTestCase):
    def setUp(self):
        super().setUp()
        self.refresh(FakeTranslator({NOBEL_ZH: NOBEL_ZH_EN}))
        self.app = create_app(library_root=self.root, db_path=self.db, start_background=False)
        self.client = self.app.test_client()

    def page(self, cookie: str = "") -> str:
        if cookie:
            self.client.set_cookie(front_view.SECTIONS_COOKIE, quote(cookie), domain="127.0.0.1")
        response = self.client.get("/", headers=H)
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_the_lead_has_its_axis_and_every_outlets_headline(self):
        page = self.page()
        lead = page[page.index('class="lead-story"') : page.index('class="abroad"')]
        self.assertIn("誰がいつ報じたか", lead)
        self.assertEqual(lead.count('class="version"'), 2)  # BBC and CNA
        self.assertIn('class="wire"', page)
        self.assertNotIn(' style="', page)  # the CSP allows no inline style

    def test_the_pages_opened_before_the_first_visitor(self):
        opened = []

        def note(_app, response, **_):
            opened.append((request.cookies["lang"], request.path, response.status_code, public.is_visitor()))

        with request_finished.connected_to(note, self.app), mock.patch("newsreader.web.time.sleep"):
            open_pages(self.app)
        self.assertEqual(
            opened,
            [("ja", page, 200, visitor) for page in FIRST_PAGES for visitor in (True, False)]
            + [(lang, "/", 200, True) for lang in ("ko", "en-GB", "zh-TW")],
        )

    def test_the_big_headline_is_one_the_reader_can_read(self):
        def kept(titles, target, kind="title"):
            return ["ノーベル賞の発表" if kind == "title" and target == "ja" and t == NOBEL_ZH else "" for t in titles]

        with mock.patch("newsreader.services.translation.cached_titles", kept):
            page = self.page()
            english = self.client.get("/?lang=en-GB", headers=H, follow_redirects=True).get_data(as_text=True)
        head = page[page.index('class="lead-story"') :]
        self.assertIn("ノーベル賞", head[: head.index("</h2>")].replace("<wbr>", ""))
        head = english[english.index('class="lead-story"') :]
        self.assertNotIn(NOBEL_ZH, head[: head.index("</h2>")])

    def test_words_are_marked_between_headlines_in_one_language(self):
        """A reader of Chinese has an outlet's own headline beside a translated one: both are in their language."""

        def kept(titles, target, kind="title"):
            return [
                "諾貝爾獎得主今晚揭曉" if kind == "title" and target == "zh-hant" and t != NOBEL_ZH else ""
                for t in titles
            ]

        with mock.patch("newsreader.services.translation.cached_titles", kept):
            chinese = self.client.get("/?lang=zh-TW", headers=H, follow_redirects=True).get_data(as_text=True)
            japanese = self.client.get("/?lang=ja", headers=H, follow_redirects=True).get_data(as_text=True)
        lead = chinese[chinese.index('class="versions') : chinese.index('class="abroad"')]
        self.assertIn("今晚", "".join(re.findall("<mark>(.*?)</mark>", lead)).replace("<wbr>", ""))
        self.assertIn('class="legend"', lead)
        self.assertNotIn('class="legend"', japanese)  # one in English, one in Chinese: nothing to compare

    def test_a_search_or_a_filter_shows_the_list_alone(self):
        page = self.client.get("/?source=BBC", headers=H).get_data(as_text=True)
        self.assertNotIn('class="lead-story"', page)
        self.assertNotIn('class="wire"', page)

    def test_the_reader_chooses_the_kinds_of_news(self):
        chosen = {"Cookie": f"{front_view.SECTIONS_COOKIE}={quote(json.dumps(['tech', 'x', 'dev']))}"}
        with self.app.test_request_context("/", headers=chosen):
            self.assertEqual(front_view.chosen_sections(), ["tech", "dev"])
        for broken in ("", "nonsense", "3", '{"a": 1}', "null", '[["tech"]]'):
            with self.subTest(cookie=broken):
                cookie = {"Cookie": f"{front_view.SECTIONS_COOKIE}={quote(broken)}"}
                with self.app.test_request_context("/", headers=cookie):
                    self.assertEqual(front_view.chosen_sections(), [key for key, _ in genres.GENRES])
                self.page(broken)
        self.assertIn('value="tech" checked', self.page(json.dumps(["tech"])))
        self.assertNotIn('value="economy" checked', self.page(json.dumps(["tech"])))

    def test_an_outlets_logo_is_not_a_photo_of_the_news(self):
        logo, photo = "https://ichef.bbci.co.uk/logo.jpg", "https://ichef.bbci.co.uk/photo.jpg"
        for n in range(index.SHARED_PICTURE):
            self.write("BBC", f"logo{n}.html", bbc(f"Council number {n} meets", ago(3)))
        self.write("BBC", "photo.html", bbc("Bridge closed after storm in Wales", ago(1)))
        index.sync(self.root, self.db, force=True)
        with closing(index.connect(self.db)) as db:
            db.execute("UPDATE articles SET thumb_src = ? WHERE filename LIKE 'logo%'", (logo,))
            db.execute("UPDATE articles SET thumb_src = ? WHERE filename = 'photo.html'", (photo,))
            db.commit()
        index.outlet_pictures.forget()
        self.assertEqual(index.outlet_pictures(self.db), {logo})
        with self.app.test_request_context("/"):
            self.assertEqual(article_picture({"id": 1, "thumb_src": logo}), "")
            self.assertIn("/img/1/", article_picture({"id": 1, "thumb_src": photo}))
        found = index.list_articles(self.db, photo=True)["items"]
        self.assertEqual([item["title"] for item in found], ["Bridge closed after storm in Wales"])

    def test_a_country_leads_with_what_the_page_does_not_show_yet(self):
        self.write("BBC", "late.html", bbc("Bridge closed after storm in Wales", ago(1)))
        index.sync(self.root, self.db, force=True)
        with self.app.test_request_context("/"):
            shown = {self.id_of("BBC", name) for name in ("a.html", "b.html")}
            tops = front_view.countries(self.db, {"no such story"}, shown)
        self.assertEqual([t["country"] for t in tops], ["英国", "台湾"])
        self.assertNotIn(tops[0]["id"], shown)

    @staticmethod
    def rows(count: int, outlet=lambda n: "Yonhap" if n % 2 else "CNA", ja=lambda n: "") -> list[dict]:
        """Articles as the index lists them, a quarter of an hour apart, newest first."""
        return [
            {
                "id": n,
                "title": f"News number {n}",
                "source": outlet(n),
                "published": ago(n / 4),
                "genre": "economy",
                "thumb_src": "",
                "lead": "",
                "ja": ja(n),
            }
            for n in range(1, count + 1)
        ]

    @staticmethod
    def translated_outside():
        return mock.patch("newsreader.web.public.translated_outside", return_value=True)

    def test_the_wire_is_not_one_outlets_alone(self):
        with self.app.test_request_context("/"), self.translated_outside():
            wire, waiting = front_view.wire(self.rows(60, lambda n: "Yonhap" if n < 40 else "CNA"))
        self.assertEqual([a["source"] for a in wire].count("Yonhap"), front_view.WIRE_PER_OUTLET)
        self.assertEqual(len(wire), front_view.WIRE)
        self.assertEqual(waiting, 0)  # nothing is translated: the page shows the newest as they are

    def test_the_wire_shows_what_the_reader_can_read(self):
        """Translations come every few hours: in the evening all eight were in Korean and Chinese (2026-12-26)."""
        rows = self.rows(40, ja=lambda n: "" if n <= 20 else f"ニュース{n}")
        with self.app.test_request_context("/"), self.translated_outside():
            wire, waiting = front_view.wire(rows)
        self.assertEqual([a["id"] for a in wire], list(range(21, 29)))
        self.assertEqual(waiting, 20)
        # with a key the page asks for the missing ones itself: the newest are the newest
        with self.app.test_request_context("/"), mock.patch.object(public.translation, "provider_ready", lambda: True):
            wire, waiting = front_view.wire(rows)
        self.assertEqual(([a["id"] for a in wire], waiting), (list(range(1, 9)), 0))
        # a few translated ones: they stand among the newest of the others, by the clock
        rows = self.rows(40, ja=lambda n: "ニュース" if n in (3, 30) else "")
        with self.app.test_request_context("/"), self.translated_outside():
            wire, _ = front_view.wire(rows)
        self.assertEqual([a["id"] for a in wire], [1, 2, 3, 4, 5, 6, 7, 30])

    def test_an_outlets_own_readers_need_no_translation(self):
        rows = self.rows(40, lambda n: ("CNA", "Yonhap", "ZDNet Korea", "BBC")[n % 4])
        with self.app.test_request_context("/"), self.translated_outside():
            g.lang = "ko"
            wire, waiting = front_view.wire(rows)
        self.assertEqual({a["source"] for a in wire}, {"Yonhap", "ZDNet Korea"})
        self.assertEqual(waiting, 6)  # as new as these, from the BBC and CNA

    def test_the_list_says_why_its_newest_are_not_translated(self):
        self.assertNotIn("muted-note", self.page())  # no translations at all
        with self.translated_outside():
            page, english = self.page(), self.client.get("/?lang=en-GB", headers=H, follow_redirects=True)
        self.assertIn("訳がまだの新しい記事です", page.replace("<wbr>", ""))
        self.assertNotIn("muted-note", english.get_data(as_text=True))  # most are the BBC's own words

    def test_a_column_starts_with_what_the_reader_can_read(self):
        rows = self.rows(30, ja=lambda n: f"ニュース{n}" if n > 12 else "")
        with self.app.test_request_context("/"), self.translated_outside():
            (column,) = front_view.sections(self.db, rows, ["economy"], {13})
        self.assertEqual([a["id"] for a in column["articles"]], [14, 15, 16, 17])
        with (
            self.app.test_request_context("/"),
            self.translated_outside(),
            mock.patch.object(front_view.index, "list_articles", return_value={"items": self.rows(6)}),
        ):
            (column,) = front_view.sections(self.db, self.rows(2), ["economy"], set())
        self.assertEqual([a["id"] for a in column["articles"]], [1, 2, 3, 4])  # looked further back


if __name__ == "__main__":
    unittest.main()
