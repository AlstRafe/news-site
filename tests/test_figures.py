"""The figures of a news text (library/figures.py). The sentences are real ones from the outlets where the
reading went wrong once, or the forms they are written in day after day."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from newsreader.library import figures


def kinds(text):
    return [(f.kind, f.text) for f in figures.facts_in(text)]


class FactExtractionTests(unittest.TestCase):
    def test_counts_of_people_by_kind(self):
        self.assertEqual(kinds("Houthi missile strike on Yemen camp kills 50"), [("dead", "50人")])
        self.assertEqual(kinds("A missile hit the base, killing at least 20 people."), [("dead", "少なくとも 20人")])
        self.assertEqual(kinds("The death toll rose to 53 on Sunday."), [("dead", "53人")])
        self.assertEqual(kinds("He killed 5 people and injured 20."), [("dead", "5人"), ("injured", "20人")])
        self.assertEqual(
            kinds("Two people were killed and 15 injured, while dozens remain missing."),
            [("dead", "2人"), ("injured", "15人"), ("missing", "数十人")],
        )
        self.assertEqual(kinds("More than 1,200 protesters were detained in Paris."), [("detained", "1,200人超")])
        self.assertEqual(
            kinds("The attack killed more than 50 people and injuring about 200, officials said."),
            [("dead", "50人超"), ("injured", "約 200人")],
        )

    def test_money_percent_age_and_what_is_not_a_figure(self):
        self.assertEqual(kinds("Iraq lost about $1.4bn."), [("money", "約 14億ドル")])
        self.assertEqual(kinds("It earned 5.2 billion won."), [("money", "52億ウォン")])
        self.assertEqual(kinds("Support fell to 47%, the lowest since 2021."), [("percent", "47%")])
        self.assertEqual(kinds("The gap narrowed to 0.6 percentage points."), [("percent", "0.6ポイント")])
        self.assertEqual(kinds("A 54-year-old man was arrested."), [("age", "54歳")])
        for text in (
            "The G7 met for the 19th time.",
            "It happened in 2026 at 10:30.",
            "on 19 October",
            "Musk will give every child one share.",
            "The road is 5m wide.",
        ):
            self.assertEqual(kinds(text), [], text)

    def test_each_number_has_its_own_words(self):
        """The nearest word of death or injury may belong to the next number, or to a thing."""
        for text, wanted in {
            "A barrage of strikes killed at least 16 people and injured many more, according to officials.": [
                ("dead", "少なくとも 16人")
            ],
            "A bombing has killed at least 19 people and wounded more than 50 others.": [
                ("dead", "少なくとも 19人"),
                ("injured", "50人超"),
            ],
            "At least 23 people have died and dozens of others have been injured.": [
                ("dead", "少なくとも 23人"),
                ("injured", "数十人"),
            ],
            "The incident left 45 vehicles damaged and 21 people being treated for non-life threatening injuries.": [
                ("injured", "21人")
            ],
            "Another mudslide buried dozens of houses and killed at least 25 others.": [("dead", "少なくとも 25人")],
            "The attack on 23 October killed 10 people.": [("dead", "10人")],
            "Kenya has had a total of nine cases and two deaths.": [("dead", "2人")],
            "The death toll rose from 16 to 20 on Monday.": [("dead", "20人")],
            "A 40-storey building collapsed, killing eight.": [("dead", "8人")],
            "Two people were shot and killed.": [("dead", "2人")],
            "Twenty-five people were killed and two hundred evacuated.": [("dead", "25人"), ("displaced", "200人")],
            "Tens of thousands of people were displaced.": [("displaced", "数万人")],
            # A place, an incident and "one of …" are no counts; the people of a thing are people
            "At least 20 died in one of the deadliest attacks this year.": [("dead", "少なくとも 20人")],
            "Police said 14 died in one village.": [("dead", "14人")],
            "Three members of one family died.": [("dead", "3人")],
            "Seven hospital workers were killed in the strike.": [("dead", "7人")],
            "Two bus drivers were killed and one passenger injured.": [("dead", "2人"), ("injured", "1人")],
            "Two buses crashed, and the number of dead is 9": [("dead", "9人")],
        }.items():
            self.assertEqual(kinds(text), wanted, text)

    def test_what_does_not_count_the_dead(self):
        for text in (
            "They face each other in the so-called kill zone - 25-30km (16-19 miles) of contested ground.",
            "More than 250 families had to be evacuated after torrential rains.",
            "Two polar bears killed in Iceland after rare sighting.",
            "Serbian TV said that one more person had died in hospital.",
            "No one was injured.",
            "Two men killed a guard.",
            "Three men were sentenced to death.",
            "Two men have been charged over the death of a teenager.",
        ):
            self.assertEqual(kinds(text), [], text)
        self.assertEqual(kinds("Rob Smith, 43, who lives in Leeds, was arrested."), [("age", "43歳")])

    def test_a_part_is_not_the_whole(self):
        self.assertEqual(
            kinds("At least 12 people, including three children, were killed when a bus crashed."),
            [("dead", "少なくとも 12人")],
        )
        self.assertEqual(kinds("Five children among 19 dead after flash flood."), [("people", "5人"), ("dead", "19人")])
        for text in (
            "A drone strike killed three Iranians and an Iraqi said to be a commander.",
            "Two soldiers and three civilians were killed.",
            "The blast killed a woman and two children.",
            "Five of those who died were children.",
        ):
            self.assertEqual([kind for kind in kinds(text) if kind[0] == "dead"], [], text)
        self.assertEqual(kinds("The crash killed three people and a woman was injured."), [("dead", "3人")])

    def test_figures_that_do_not_contradict_each_other(self):
        def reach(text):
            return figures.facts_in(text)[0].reach

        self.assertEqual(reach("20 killed."), (20, 20))
        self.assertEqual(reach("More than 20 killed."), (20, 29))
        self.assertEqual(reach("More than 1,700 injured."), (1700, 1800))
        self.assertEqual(reach("About 200 killed."), (180, 220))


class NativeCountTests(unittest.TestCase):
    """D-65: counts of people read in Korean and Chinese without translation."""

    def native(self, text, lang):
        return [(f.kind, f.text) for f in figures.native_facts(text, lang)]

    def test_korean(self):
        self.assertEqual(
            self.native("이날 공격으로 최소 20명이 사망했으며 24명 이상의 부상자도 발생했다.", "ko"),
            [("dead", "少なくとも 20人"), ("injured", "24人超")],
        )
        self.assertEqual(
            self.native("50명 이상이 죽고 200여명이 부상하는 등 피해가 발생했다.", "ko"),
            [("dead", "50人超"), ("injured", "200人余り")],
        )
        self.assertEqual(self.native("아이티 갱단, 유엔지원군 공격…4명 실종", "ko"), [("missing", "4人")])
        self.assertEqual(self.native("수십 명이 다쳤다.", "ko"), [("injured", "数十人")])
        self.assertEqual(self.native("2026년 10월 19일 3명이 회의에 참석했다.", "ko"), [])

    def test_chinese(self):
        self.assertEqual(self.native("總理：已知4軍人罹難數十人重傷", "zh"), [("dead", "4人"), ("injured", "数十人")])
        self.assertEqual(
            self.native("至少53人死亡，逾200人受傷。", "zh"), [("dead", "少なくとも 53人"), ("injured", "200人超")]
        )
        self.assertEqual(self.native("火災造成3人死亡、10多人受傷。", "zh"), [("dead", "3人"), ("injured", "10人余り")])
        self.assertEqual(self.native("兩人遭逮捕", "zh"), [("detained", "2人")])
        self.assertEqual(self.native("有5000人參加示威。這是1名男子的故事。", "zh"), [])
        self.assertEqual(self.native("anything", "en"), [])

    def test_korean_as_it_is_written(self):
        for text, wanted in {
            "우크라서 17명 숨져(종합2보)": [("dead", "17人")],
            "나이지리아서 최소 19명 압사": [("dead", "少なくとも 19人")],
            "최소 16명이 숨지고 1천700명 이상이 부상했다.": [("dead", "少なくとも 16人"), ("injured", "1,700人超")],
            "차량 40여대를 들이받고 20여명을 다치게 했다.": [("injured", "20人余り")],
            "차량 폭발…3명 사망·7명 부상": [("dead", "3人"), ("injured", "7人")],
            "사망 3명, 부상 5명": [("dead", "3人"), ("injured", "5人")],
            "사망자가 16명에서 20명으로 늘어났다.": [("dead", "20人")],
            "홍수로 20만명이 넘는 이재민이 발생했다.": [("displaced", "20万人超")],
            "2만3천명이 대피했고 두 명이 실종됐다.": [("displaced", "2.3万人"), ("missing", "2人")],
            "수만 명이 대피했다.": [("displaced", "数万人")],
            # a part of them, or somebody else
            "여성 15명과 성인 남성 3명, 미성년자 1명이 사망했다.": [],
            "사망자 가운데는 어린이 5명도 포함됐다.": [],
            "차량 피격으로 자국민 3명이 숨진 사건": [],
            "부상자 12명은 병원에서 치료받고 있다.": [("injured", "12人")],
            "한명은 병원에서 숨졌고 3명은 추가로 확인됐다.": [],
            # dead and injured together, a warrant, a province
            "버스 추락으로 30여명 사상": [],
            "경찰은 3명에 대해 체포영장을 신청했다.": [],
            "시위대 3명이 경상북도 도청을 찾았다.": [],
        }.items():
            self.assertEqual(self.native(text, "ko"), wanted, text)

    def test_chinese_as_it_is_written(self):
        for text, wanted in {
            "新加坡巴士衝撞45車釀21傷": [("injured", "21人")],
            "公布的傷亡人數為13死25傷，高於其他官員的說法。": [("dead", "13人"), ("injured", "25人")],
            "5天內第2起土石流奪31命": [("dead", "31人")],
            "造成3人喪命。": [("dead", "3人")],
            "爆槍擊1死多傷": [("dead", "1人")],
            "洪災死亡人數從原先的9人增至19人，仍有1人下落不明。": [("dead", "19人"), ("missing", "1人")],
            "造成約7萬5800名低收入民眾死於高溫": [("dead", "約 7.6万人")],
            "二十一人死亡，十人受傷": [("dead", "21人"), ("injured", "10人")],
            "3人確診1人死亡": [("dead", "1人")],
            "其中1人死亡，另外2人住院治療。": [],
            # a part of them, or who did it
            "死者包括15名女性、3名成年男性及1名未成年人。": [],
            "造成3名伊朗人及一名親伊朗的指揮官喪生。": [],
            "造成2名警察、3名平民死亡。": [],
            "3名嫌犯涉殺死店員。": [],
            # dead and injured together, a sentence, a multiple
            "造成十多人死傷": [],
            "3人遭判死刑": [],
            "死亡人數已增加超過1倍。": [],
            "2機相撞，死因待查。": [],
        }.items():
            self.assertEqual(self.native(text, "zh"), wanted, text)


if __name__ == "__main__":
    unittest.main()
