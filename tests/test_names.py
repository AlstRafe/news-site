"""人名・国名・社名 (library/names.py and its table): one name in every language, and よく出た名前."""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import H, WebTestCase

from newsreader.library import index, names

HANGUL, KANA, HANZI = "[가-힣]", "[ぁ-ヿ]", "[\u4e00-\u9fff]"


class TableTests(unittest.TestCase):
    def test_every_line_says_the_name_in_the_right_scripts(self):
        table = names.table()
        for section, order in (
            ("zh-hant", ("en", "ja", "ko")),
            ("ko", ("en", "ja", "zh")),
            ("english", ("ja", "ko", "zh")),
        ):
            for name, said in table[section].items():
                with self.subTest(section=section, name=name):
                    said = dict(zip(order, said, strict=True))
                    self.assertTrue(said.get("en", name).isascii())
                    self.assertNotRegex(said["ja"], HANGUL)
                    self.assertNotRegex(said.get("ko", name if section == "ko" else "A"), KANA)
                    self.assertNotRegex(said.get("zh", ""), f"{HANGUL}|{KANA}")
                    # Taiwan's characters only (慜 is in Son Heung-min's name there, though not in Big5)
                    said.get("zh", "").replace("慜", "").encode("cp950")

    def test_every_pattern_works_and_finds_the_name_it_belongs_to(self):
        for name in {id(n): n for n in names._all()[1].values()}.values():
            pattern = re.compile(name.pattern)
            for form in (name.en, name.ja, name.ko, name.zh):
                self.assertTrue(pattern.search(form), (name.en, form))

    def test_full_names_belong_to_a_name_of_the_table(self):
        for short in names.table()["full"]:
            self.assertIsNotNone(names.known(short), short)


class KnownTests(unittest.TestCase):
    def test_one_name_in_every_language(self):
        for text in ("Trump", "トランプ", "트럼프", "川普", "ドナルド・トランプ", "Donald Trump"):
            self.assertEqual(names.known(text).en, "Trump", text)
        self.assertEqual(names.known("台積電").said("ja"), "TSMC")
        self.assertEqual(names.known("韓国").said("zh-hant"), "南韓")
        self.assertEqual(names.known("星國").said("zh-hant"), "新加坡")
        self.assertIsNone(names.known("Chinese"))  # a search for "Chinese" is not one for China

    def test_the_word_beside_it_tells(self):
        qualcomm = re.compile(names.known("高通").pattern)
        self.assertTrue(qualcomm.search("高通發表新晶片"))
        self.assertFalse(qualcomm.search("高通膨壓力"))  # high inflation
        self.assertFalse(re.search(names.known("Washington").pattern, "The Washington Post says"))
        self.assertFalse(re.search(names.known("アジア").pattern, "아시아나항공"))  # Asiana Airlines

    def test_english_words_for_a_name(self):
        for text, expected in (
            ("South Korean", "South Korea"),
            ("Houthis", "Houthi"),
            ("El Niño", "El Nino"),
            ("European", "Europe"),
            ("Kyiv", "Kyiv"),
        ):
            self.assertEqual(names.in_english(text).en, expected)


class MostNamedTests(unittest.TestCase):
    def named(self, *pivots, **rest):
        sources = ("BBC", "CNA", "Yonhap")
        items = [{"pivot": pivot, "source": sources[n % 3]} for n, pivot in enumerate(pivots)]
        return {entry["name"]: entry for entry in names.most_named(items, **rest)}

    def test_forms_of_a_name_count_together_and_two_headlines_are_needed(self):
        found = self.named(
            "Ukrainian drones hit Russia",
            "Talks with Ukraine stall",
            "Yemen's Houthis fire missile",
            "Houthi strike kills 50",
            "Ultimately Driven By Houthi Offensive Saudi Postpones Event",
            "Lone Name here",
        )
        self.assertEqual((found["Ukraine"]["articles"], found["Ukraine"]["outlets"]), (2, ["BBC", "CNA"]))
        self.assertEqual(found["Houthi"]["articles"], 3)
        self.assertNotIn("Russia", found)  # one headline only
        self.assertNotIn("Talks", found)  # a first word, never a name in mid-sentence
        self.assertNotIn("Ultimately Driven", found)

    def test_ordinary_words_with_a_capital_are_no_names(self):
        found = self.named(
            "Finance Ministry Issues Summary of Taiwan Dollar Moves",
            "the Ministry says a summary of dollar moves is due",
            "Kim meets the Ministry over Tarnowski report",
            "Tarnowski and Kim respond to the Summary",
        )
        self.assertEqual(sorted(found), ["Tarnowski"])
        self.assertIsNone(found["Tarnowski"]["known"])


class PageTests(WebTestCase):
    def test_names_are_said_in_the_readers_language(self):
        with index.connect(self.db) as db:
            ids = [row[0] for row in db.execute("SELECT id FROM articles ORDER BY id")]
            db.execute("UPDATE articles SET published = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 hour')")
            for article in ids:
                db.execute(
                    "INSERT OR REPLACE INTO story_items (article_id, title, lang, pivot) VALUES (?, ?, 'en', ?)",
                    (article, "Talks with Taiwan go on", "Talks with Taiwan go on"),
                )
            db.commit()
        page = self.client.get("/digest", headers=H).get_data(as_text=True)
        self.assertIn("q=%E5%8F%B0%E6%B9%BE", page)
        self.assertIn("<span>台湾</span>", page)
        self.client.set_cookie("lang", "ko")
        self.assertIn("<span>대만</span>", self.client.get("/timeline", headers=H).get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
