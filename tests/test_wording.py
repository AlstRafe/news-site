"""「言葉の違い」 (library/wording.py): what only one outlet's headlines say, in each of the readers' languages; and how a
page marks it (web/marks.py)."""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from newsreader.library import wording
from newsreader.phrases import mark
from newsreader.web import marks


def compared(lang: str, *headlines: tuple[str, str]) -> tuple[list[str], dict[str, list[str]]]:
    """(the shared words, {outlet: what is marked in its headlines}) of (outlet, headline) pairs, the newest first."""
    members = [
        {"id": 100 - n, "source": source, "published": "2026-12-25T00:00:00Z", "text": text}
        for n, (source, text) in enumerate(headlines)
    ]
    found = wording.wording(members, lang)
    return found["shared"], {
        outlet["source"]: [h["text"][a:b] for h in outlet["headlines"] for a, b in h["own"]]
        for outlet in found["outlets"]
    }


class WordingTests(unittest.TestCase):
    def test_japanese(self):
        shared, own = compared(
            "ja",
            ("BBC", "イラクで車両が攻撃され 4 人死亡、米国が半導体規制"),
            ("Yonhap", "イラクの車両攻撃で5人死亡　米国、半導体輸出規制を緩和（総合）"),
        )
        self.assertEqual(own, {"BBC": [], "Yonhap": ["輸出", "緩和"]})  # a word joined on is marked by itself
        self.assertEqual(shared, ["イラク", "車両", "攻撃", "死亡", "半導体", "規制"])

    def test_the_end_of_a_japanese_verb_goes_with_it(self):
        _, own = compared("ja", ("BBC", "各地で停電相次ぐ"), ("CNA", "各地で停電、復旧を急いだ"))
        self.assertEqual(own, {"BBC": ["相次ぐ"], "CNA": ["復旧"]})

    def test_words_that_tell_nothing_are_not_marked(self):
        _, own = compared("ja", ("BBC", "米大統領、今後の見通しを発表"), ("CNA", "トランプ氏が会見"))
        self.assertEqual(own, {"BBC": [], "CNA": ["トランプ", "会見"]})

    def test_chinese(self):
        shared, own = compared(
            "zh",
            ("CNA", "美國會通過晶片出口管制法案　將造成衝擊"),
            ("BBC", "美國國會通過AI晶片出口管制法案，輝達股價下跌"),
        )
        self.assertEqual(own["CNA"], ["造成衝擊"])  # without the 將 before it
        self.assertEqual(own["BBC"], ["AI", "輝達股價下跌"])
        self.assertEqual(shared, ["晶片出口管制法案", "國會通過"])

    def test_christmas_has_two_names_in_chinese(self):
        _, own = compared("zh", ("CNA", "耶誕停火生效"), ("BBC", "聖誕停火結束"))
        self.assertEqual(own, {"CNA": ["生效"], "BBC": ["結束"]})

    def test_korean_with_its_particles_and_free_spacing(self):
        shared, own = compared(
            "ko",
            ("Yonhap", "美의회, 수출통제법 통과…中 보복 예고(종합)"),
            ("BBC", "미국 의회에서 수출 통제 법안을 통과시켰다, 이란에 경고"),
        )
        self.assertEqual(own["Yonhap"], ["보복", "예고"])
        self.assertIn("경고", own["BBC"])
        self.assertNotIn("수출", own["BBC"])
        self.assertIn("이란", own["BBC"])  # not 「란에」 after a comma
        self.assertIn("통과", shared)

    def test_english_by_stem_and_meaning(self):
        shared, own = compared(
            "en",
            ("BBC", "Meta's glasses banned as White House warns workers"),
            ("Yonhap", "Meta told to halt sales of its glasses; warning for a worker (Summary)"),
        )
        self.assertEqual(own, {"BBC": ["banned", "White House"], "Yonhap": ["told", "halt sales"]})
        self.assertEqual(shared, ["Meta", "glasses", "warns", "worker"])

    def test_an_outlets_later_headlines_are_not_the_others(self):
        _, own = compared("ja", ("BBC", "首都で停電"), ("BBC", "首都の停電が復旧"), ("CNA", "首都で停電と報道"))
        self.assertEqual(own, {"BBC": ["復旧"], "CNA": ["報道"]})

    def test_the_newest_headlines_and_no_more_than_the_page_can_show(self):
        headlines = [("CNA", f"知らせ その{n}") for n in range(9)] + [("BBC", "知らせ"), ("Yonhap", "")]
        members = [
            {"id": n, "source": source, "published": f"2026-12-25T0{n % 9}:00:00Z", "text": text}
            for n, (source, text) in enumerate(headlines)
        ]
        found = wording.wording(members, "ja")
        shown = {outlet["source"]: [h["id"] for h in outlet["headlines"]] for outlet in found["outlets"]}
        self.assertEqual(shown, {"CNA": [8, 7, 6, 5], "BBC": [9]})  # one without a translation is left out

    def test_one_outlet_has_nothing_to_compare(self):
        for headlines in ([("BBC", "首都で停電")], [("BBC", "首都で停電"), ("CNA", " ")]):
            self.assertEqual(compared("ja", *headlines), ([], {}))


class OneHeadlineEachTests(unittest.TestCase):
    """The front page's lead story: at most two marks in each outlet's headline, its figures first."""

    def only_here(self, lang: str, *texts: str) -> list[list[str]]:
        return [[text[a:b] for a, b in own] for text, own in zip(texts, wording.only_here(list(texts), lang))]

    def test_figures_first_then_the_longest_words(self):
        first, second = self.only_here("ja", "米中、貿易休戦を6か月延長", "米中の貿易休戦、半導体は対象外で協議へ")
        self.assertEqual(first, ["6か月", "延長"])
        self.assertEqual(second, ["半導体", "対象外"])

    def test_a_figure_told_with_another_unit_is_the_same(self):
        self.assertEqual(self.only_here("ja", "死者1,200人", "死者1200名"), [[], []])
        self.assertEqual(self.only_here("ko", "96세로 별세", "91세로 별세"), [["96세"], ["91세"]])

    def test_the_number_of_a_name_is_no_figure(self):
        for text in ("FP-7が命中", "レオ14世の祈り", "第3四半期は増収", "停戦が発効（総合2報）"):
            with self.subTest(text=text):
                self.assertNotRegex(" ".join(self.only_here("ja", text, "発射")[0]), r"\d")

    def test_one_headline_alone_has_no_marks(self):
        self.assertEqual(wording.only_here(["ひとつだけ 600人"], "ja"), [[]])


class MarksTests(unittest.TestCase):
    def test_the_marked_words_stay_escaped(self):
        text = "<b> 600 dead"
        self.assertEqual(str(marks.markup(text, [(4, 7)])), "&lt;b&gt; <mark>600</mark> dead")
        self.assertEqual(marks.phrases(text, [(4, 7)]), [[("<b> ", False), ("600", True), (" dead", False)]])

    def test_marks_leave_the_line_breaks_as_they_are(self):
        for text, pieces in (
            ("イラン、イラクでの致死性ドローン攻撃を米国の責任と非難", ["致死性", "責任"]),
            ("イラクで車両が攻撃され 4 人死亡…「親イラン民兵組織の指揮官が死亡」と発表", ["4 人", "民兵組織", "発表"]),
            ("伊拉克總理稱無人機襲車輛　傳美軍打擊伊朗目標", ["無人機襲車輛"]),
        ):
            with self.subTest(text=text):
                own = [(at := text.index(piece), at + len(piece)) for piece in pieces]
                marked = str(marks.markup(text, own))
                self.assertEqual(re.sub("</?mark>", "", marked), mark(text, "ja"))
                shown = [
                    re.sub("<wbr>|\u2060", "", m).replace("\xa0", " ") for m in re.findall("<mark>(.*?)</mark>", marked)
                ]
                self.assertEqual(shown, pieces)
                phrases = ["".join(piece for piece, _ in phrase) for phrase in marks.phrases(text, own)]
                self.assertEqual("<wbr>".join(phrases), mark(text, "ja"))


if __name__ == "__main__":
    unittest.main()
