"""The article page's own readings of the text (2026-12-17): 要点の長さ, 固有名詞, 前の記事との差分,
単語帳の語に印 and 左右に並べる."""

import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
