"""The article page's own readings of the text (2026-12-17): 要点の長さ, 固有名詞, 前の記事との差分,
単語帳の語に印 and 左右に並べる."""

import difflib
import random
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import H, WebTestCase

from newsreader.library import article_tools, reading

STORY = [
    "The central bank raised interest rates on Tuesday for the third time this year, citing stubborn inflation.",
    "Officials said the decision on interest rates was taken unanimously by the bank's board.",
    "Shoppers in the capital said prices for food and fuel had risen sharply since the summer.",
    "The bank expects inflation to fall back to its target by the end of next year, its governor said.",
    "Markets had widely expected the move, and the currency barely changed after the announcement.",
    "Some economists warned that higher interest rates could slow the economy and push up unemployment.",
]


class SummaryTests(unittest.TestCase):
    def test_short_medium_and_long_in_the_articles_order(self):
        found = article_tools.summary(STORY, "en")
        self.assertEqual([len(found[k]) for k in ("s", "m", "l")], [1, 3, 5])
        indexes = [item["p"] for item in found["l"]]
        self.assertEqual(indexes, sorted(indexes))
        self.assertIn("interest rates", found["s"][0]["text"])

    def test_a_short_article_has_none(self):
        self.assertEqual(article_tools.summary(STORY[:2], "en"), {})

    def test_chinese_and_korean_are_scored_too(self):
        zh = ["中央銀行週二宣布升息，這是今年第三次升息，原因是通膨居高不下。" * 1 for _ in range(1)] + [
            "官員表示，升息的決定由理事會一致通過，市場普遍預期這次升息。",
            "首都的民眾說，食品和燃料價格自夏天以來大幅上漲，生活壓力增加。",
            "央行預計通膨將在明年底前回到目標水準，總裁在記者會上表示。",
            "部分經濟學家警告，持續升息可能拖慢經濟成長並推高失業率。",
            "新台幣匯率在宣布後幾乎沒有變動，股市則小幅下跌收盤。",
        ]
        self.assertEqual(len(article_tools.summary(zh, "zh")["m"]), 3)


class NamesTests(unittest.TestCase):
    def test_names_not_sentence_starts(self):
        found = article_tools.names(
            [
                "Joe Biden met Rishi Sunak in London. The talks were short.",
                "Biden said the United Nations should act. However, Sunak disagreed. In London, crowds gathered.",
            ]
        )
        self.assertEqual(found[:2], ["Joe Biden", "Rishi Sunak"])
        self.assertIn("London", found)
        self.assertIn("United Nations", found)
        self.assertNotIn("The", found)
        self.assertNotIn("However", found)

    def test_a_name_ends_with_its_sentence_and_a_first_word_is_no_name_by_itself(self):
        self.assertEqual(article_tools.names(["Every so often in my job, something takes my breath away."] * 3), [])
        found = article_tools.names(
            [
                "Growth is back, Keir Starmer told Rachel Reeves. Starmer had said growth was slow.",
                "Teams at Goldman Sachs disagree with J.K. Rowling and Donald J. Trump in the U.S. The company agreed.",
            ]
        )
        self.assertEqual(
            sorted(found),
            ["Donald J. Trump", "Goldman Sachs", "J.K. Rowling", "Keir Starmer", "Rachel Reeves", "U.S."],
        )
        # In a Headline Like This a capital says nothing; the text under it does
        headline = "How Kubernetes Became the Control Plane for Every Workload"
        self.assertEqual(article_tools.names([headline, "Teams built on Kubernetes and like it."]), ["Kubernetes"])

    def test_what_is_no_name_is_left_out(self):
        text = [
            "Ukrainian President Volodymyr Zelensky met the owners of the Meta smart glasses.",
            "An AI-driven tool from Seoul-based Naver drew the Draw for Issue, said the Ministry of Housing, "
            "Communities and Local Government, and the European Commission.",
            "Owners of Meta glasses wear them outside, said a buyer in Oct 2026, and because of Inkling I’ll follow.",
            "The owner said I'll wait. Because of Inkling, It’s Later.",
        ]
        found = article_tools.names(text, {"draw", "issue", "communities", "local"})
        self.assertIn("Volodymyr Zelensky", found)
        self.assertIn("European Commission", found)
        self.assertIn("Naver", found)
        self.assertIn("Meta", found)
        self.assertIn("Inkling", found)
        for none in (
            "AI-driven",
            "Seoul-based Naver",
            "Draw",
            "Issue",
            "Communities",
            "of Meta",
            "Oct",
            "I'll",
            "I’ll",
        ):
            self.assertNotIn(none, found)

    def test_words_for_one_country_are_one_name(self):
        from unittest import mock

        found = {"Russia": {1, 2, 3}, "Russian": {3, 4}, "Kyiv": {1}, "Nowhere": set()}
        record = {"id": 1, "title": "Russia strikes Kyiv as Russian drones cross Nowhere"}
        with (
            mock.patch.object(article_tools, "names", return_value=list(found)),
            mock.patch.object(article_tools, "ordinary_words", return_value=set()),
            mock.patch("newsreader.library.index.connect"),
            mock.patch("newsreader.library.search.find_each", return_value=list(found.values())),
        ):
            self.assertEqual(
                article_tools.related_names(Path("x"), record, [], "en"),
                [{"name": "Russia", "count": 3}],
            )


class DifferenceTests(unittest.TestCase):
    def test_paragraphs_mostly_new_are_marked(self):
        earlier = STORY[:3]
        now = [
            STORY[0],
            STORY[1].replace("unanimously", "unanimously,"),
            "A brand new paragraph about protests in the city.",
        ]
        found = article_tools.difference(now, earlier)
        self.assertEqual(found["new"], [2])
        self.assertEqual(found["added"], 1)
        self.assertEqual(found["dropped"], 1)

    def test_a_reworded_sentence_is_known_as_difflib_says(self):
        dice, near = random.Random(3), 0
        for _ in range(1500):
            sentence = dice.choice(STORY).lower()[: dice.randint(12, 110)]
            other = list(sentence)
            for _ in range(dice.randint(0, len(other) // 4)):
                at = dice.randrange(len(other))
                other[at : at + dice.randint(0, 2)] = dice.choices("abcdefgh ", k=dice.randint(0, 2))
            other = "".join(other)
            alike = difflib.SequenceMatcher(None, sentence, other, autojunk=False).ratio()
            expected = alike >= 0.8 and abs(len(other) - len(sentence)) <= 0.4 * len(sentence)
            self.assertEqual(
                article_tools._known_in(["snow in the hills", other])(sentence), expected, (sentence, other)
            )
            near += 0.75 < alike < 0.85
        self.assertGreater(near, 200)


class KeptTests(unittest.TestCase):
    def test_several_readers_at_once_work_it_out_once(self):
        begun, go_on, made = threading.Event(), threading.Event(), []

        def work():
            begun.set()
            go_on.wait(10)
            made.append(1)
            return "found"

        key = ("test", object())
        with ThreadPoolExecutor(4) as readers:
            first = readers.submit(article_tools.kept, key, work)
            begun.wait(10)
            others = [readers.submit(article_tools.kept, key, work) for _ in range(3)]
            go_on.set()
            self.assertEqual([r.result(10) for r in (first, *others)], ["found"] * 4)
        self.assertEqual(len(made), 1)

    def test_a_failure_is_not_kept(self):
        key = ("test", object())
        with self.assertRaises(ZeroDivisionError):
            article_tools.kept(key, lambda: 1 // 0)
        self.assertEqual(article_tools.kept(key, lambda: 2), 2)


class ArticlePageTests(WebTestCase):
    def test_visitors_can_keep_words_and_the_owner_words_are_marked(self):
        page = self.client.get(
            f"/a/{self.cna}", headers={"Host": "sites.duckdns.org"}, environ_overrides={"homepage.visitor": True}
        )
        self.assertIn('id="save-word" type="button" hidden data-local="1"', page.get_data(as_text=True))
        record = {"source": "CNA", "filename": "c.html", "title": "CNA headline"}
        reading.add_word(reading.path_for(self.db), "Second", "ja", "二番目", "", record)
        page = self.client.get(f"/a/{self.cna}", headers=H).get_data(as_text=True)
        self.assertIn(
            'data-known="[{&#34;m&#34;: &#34;\\u4e8c\\u756a\\u76ee&#34;, &#34;w&#34;: &#34;Second&#34;}]"', page
        )
        self.assertIn('id="side-by-side"', page)
        self.assertIn("article_extras.js", page)

    def test_without_a_translation_key_every_reader_gets_a_way_to_read_the_text(self):
        from newsreader.services import headlines, translation

        visitor = {"headers": {"Host": "sites.duckdns.org"}, "environ_overrides": {"homepage.visitor": True}}
        said = "いまは翻訳を止めているため"
        read = lambda page: page.get_data(as_text=True).replace("<wbr>", "").replace("\xa0", " ")  # noqa: E731
        translated = mock.patch.object(translation, "cached_titles", lambda titles, *_: ["訳した文"] * len(titles))
        with translated:
            page = read(self.client.get(f"/a/{self.cna}", **visitor))
        # the opening in the reader's language, and one press to the rest of it
        self.assertIn('<p class="lead-ja" lang="ja">訳した文</p>', page)
        self.assertIn("見出しと書き出しは機械翻訳、本文は原文です。", page)
        self.assertRegex(
            page, r'<div class="read-on" data-without-translator><a class="open" href="https://translate\.'
        )
        page = read(self.client.get(f"/a/{self.cna}", **visitor))  # no translation of the headline yet
        self.assertIn("日本語で読む（Google 翻訳）", page)
        self.assertNotIn("機械翻訳、本文は原文です。", page)
        self.assertNotIn('class="lead-ja"', page)
        # the controls come with the browser's own translator, where it has one (local_translate.js)
        self.assertRegex(page, r'<section [^>]* data-needs-translator data-off data-source-tag="zh-Hant">')
        self.assertIn("local_translate.js", page)
        # read in the language it is written in, there is nothing to translate
        taiwan = {**visitor, "headers": {**visitor["headers"], "Accept-Language": "zh-TW"}}
        own = read(self.client.get(f"/a/{self.cna}", **taiwan))
        self.assertNotIn("data-without-translator", own)
        self.assertRegex(own, r'<section class="translation-controls"[^>]* data-needs-translator hidden')
        with mock.patch.object(headlines, "available", return_value=False):  # whatever this computer has collected
            self.assertIn(said, read(self.client.get("/", **visitor)))
        self.assertNotIn("翻訳キー未設定", read(self.client.get("/stories", **visitor)))
        token = translation.visitor_translations.set(True)
        try:
            with self.assertRaisesRegex(translation.TranslationError, said):
                raise translation._no_key()
        finally:
            translation.visitor_translations.reset(token)
        # the owner reads as a visitor does, with a line that says where to add the key
        settings = "Azure の無料のキーを入れると"
        self.assertNotIn(settings, page)
        owner = read(self.client.get(f"/a/{self.cna}", headers=H))
        for part in ("data-off", "local_translate.js", 'class="read-on"', settings, 'href="/translation-settings"'):
            self.assertIn(part, owner)
        self.assertIn("設定画面から登録", str(translation._no_key()))
        with mock.patch.object(translation, "provider_ready", return_value=True):
            for reader in (visitor, {"headers": H}):
                page = read(self.client.get(f"/a/{self.cna}", **reader))
                self.assertIn('<div class="tc-buttons" role="group"', page)
                for part in ("data-off", "data-needs-translator", "read-on", settings, "local_translate.js"):
                    self.assertNotIn(part, page)


class PageTranslationTests(unittest.TestCase):
    def link(self, outlet="Yonhap", url="https://www.yna.co.kr/view/1", text=("본문",), language="ko", page="ja"):
        from newsreader.services import page_translation

        return page_translation.link(outlet, url, list(text), language, page)

    def test_the_outlets_page_in_the_readers_language(self):
        for page, target in (("ja", "ja"), ("en-GB", "en"), ("zh-TW", "zh-TW")):
            self.assertEqual(
                self.link(page=page),
                f"https://translate.google.com/translate?sl=ko&tl={target}&hl={target}"
                "&u=https%3A%2F%2Fwww.yna.co.kr%2Fview%2F1",
            )

    def test_nothing_to_offer(self):
        self.assertEqual(self.link(page="ko"), "")  # written in the reader's language
        self.assertEqual(self.link(url=""), "")
        self.assertEqual(self.link(url="javascript:alert(1)"), "")

    def test_an_outlet_that_opens_under_its_own_address_only_hands_over_its_text(self):
        from urllib.parse import parse_qs, urlsplit

        from newsreader.services import page_translation

        text = ["第一段，海底電纜的容量提高一倍。", "第二段。"]
        made = self.link("CNA", "https://www.cna.com.tw/news/1.aspx", text, "zh")
        self.assertEqual(parse_qs(urlsplit(made).query)["text"], ["\n\n".join(text)])
        self.assertNotIn("cna.com.tw", made)
        # as much of a long one as an address holds, in whole paragraphs
        long = self.link("CNA", "https://www.cna.com.tw/news/1.aspx", [str(n) + "長" * 199 for n in range(20)], "zh")
        self.assertLessEqual(len(long), page_translation.LONGEST)
        kept = parse_qs(urlsplit(long).query)["text"][0].split("\n\n")
        self.assertGreater(len(kept), 4)
        self.assertEqual({len(part) for part in kept}, {200})
        # one paragraph that is longer than that
        self.assertEqual(self.link("CNA", "https://www.cna.com.tw/news/1.aspx", ["長" * 5000], "zh"), "")


if __name__ == "__main__":
    unittest.main()
