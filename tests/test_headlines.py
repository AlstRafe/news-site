"""Headlines translated outside the server: the workflow's tool, and what the site does with its files."""

import gzip
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import translate_headlines as tool

from newsreader import phrases
from newsreader.services import cache, headlines, ja_polish, translation

SAMPLE = json.loads((ROOT / "tests" / "fixtures" / "headlines.json").read_text(encoding="utf-8"))["texts"]


class PrepareTests(unittest.TestCase):
    def test_large_numbers_are_written_in_the_readers_units(self):
        for text, language, target, expected in (
            ("사용자 7.1억명", "ko", "en", "사용자 710 million명"),
            ("사용자 7.1억명", "ko", "ja", "사용자 7億1000万명"),
            ("6억 3400만원", "ko", "zh-hant", "6億3400萬원"),
            ("1조2천억원 투자", "ko", "en", "1.2 trillion원 투자"),
            ("1만2345명", "ko", "en", "12,345명"),
            ("成交金額6.67億美元", "zh-hant", "ja", "成交金額6億6700万美元"),
            ("聯準會升息1碼", "zh-hant", "ja", "聯準會升息0.25ポイント"),
            ("利率不變　補貼維持2碼", "zh-hant", "en", "利率不變　補貼維持0.5 percentage points"),
            ("密碼外洩　末3碼", "zh-hant", "en", "密碼外洩　末3碼"),
            ("a $700m settlement, 1.2bn people", "en", "ko", "a $7억 settlement, 12억 people"),
            ("2천339억원 계약", "ko", "ja", "2339億원 계약"),
            ("13조4천억원, 9천900억원", "ko", "en", "13.4 trillion원, 990 billion원"),
            ("1천408㎞, 2천500원", "ko", "ja", "1408㎞, 2500원"),
            ("38만2천500원, 5억6천570만원", "ko", "zh-hant", "38萬2500원, 5億6570萬원"),
            ("3백만명, 3千多名", "ko", "en", "3 million명, 3,000多名"),
        ):
            with self.subTest(text=text, target=target):
                self.assertEqual(tool.write_amounts(text, language, target), expected)

    def test_other_numbers_stay(self):
        for text, language in (("5m wide, 24일 3.469%", "en"), ("4만 1만2345명", "ko"), ("2026年12月24日", "ja")):
            self.assertEqual(tool.write_amounts(text, language, "ko"), text)

    def test_korean_one_letter_names_are_spelled_out(self):
        self.assertEqual(
            tool.spell_out("美 사형집행, 韓美日 회담…北 대러 지원"), "미국 사형집행, 한미일 회담…북한 대러 지원"
        )
        self.assertEqual(tool.spell_out('국힘 "日노동생산성"'), '국민의힘 "일본 노동생산성"')

    def test_names_are_sent_in_the_readers_language(self):
        for text, language, target, expected, names in (
            ("台灣好市多　個資外洩", "zh-hant", "ja", "台灣コストコ　個人情報外洩", ["コストコ", "個人情報"]),
            ("台灣好市多　個資外洩", "zh-hant", "ko", "台灣코스트코…개인정보外洩", ["코스트코", "개인정보"]),
            ("美超微、超微", "zh-hant", "en", "Supermicro、AMD", ["Supermicro", "AMD"]),
            ("高通膨、第一個資料中心、公共機構", "zh-hant", "ja", "高通膨、第一個資料中心、公共機構", []),
            ("피치 전망, 금융위기", "ko", "ja", "フィッチ 전망, 금융위기", ["フィッチ"]),
            ("충남 서천 지진, 포천시 지원", "ko", "ja", "忠清南道 舒川 지진, 抱川市 지원", ["舒川", "抱川"]),
            ("내년 예산 심의, 영덕군수", "ko", "ja", "내년 예산 심의, 盈徳군수", ["盈徳"]),
            ("포천시 지원", "ko", "en", "포천시 지원", []),
        ):
            with self.subTest(text=text, target=target):
                self.assertEqual(tool.prepare(text, language, target), (expected, names))


class FitsTests(unittest.TestCase):
    def test_a_changed_number_or_a_left_over_script_is_refused(self):
        for prepared, said, language, target, expected in (
            ("사용자 7億1000万명", "利用者71億人", "ko", "ja", False),
            ("사용자 7億1000万명", "利用者7億1000万人", "ko", "ja", True),
            ("1심서 집행유예 4년", "Suspended sentence of four years at first trial", "ko", "en", True),
            ("금리 3.469%", "Yield 3.5%", "ko", "en", False),
            ("중소벤처기업부 시상식", "중소벤처기업부 시상식", "ko", "zh-hant", False),
            ("聖誕樹", "クリスマス樹", "zh-hant", "zh-hant", False),
            ("Rescue continues", "救援仍在进行中", "en", "zh-hant", False),
            ("Rescue continues", "救援仍在進行中", "en", "zh-hant", True),
            ("Peru landslide", "ペルーの土砂崩れ", "en", "ja", True),
            ("Peru landslide", "", "en", "ja", False),
        ):
            with self.subTest(said=said):
                self.assertEqual(tool.fits(prepared, said, language, target), expected)

    def test_quotation_marks_the_model_added_are_taken_off(self):
        self.assertEqual(tool.tidy('"Peru landslide"\n', "Peru landslide"), "Peru landslide")
        self.assertEqual(tool.tidy("「安定」と発言", "“안정” 발언"), "「安定」と発言")

    def test_an_answer_that_goes_on_about_itself_is_refused(self):
        self.assertEqual(tool.tidy("ペルーの土砂崩れ\n\n（注: 直訳です）", "Peru landslide"), "")
        self.assertEqual(tool.tidy("ペルーの\n土砂崩れ\n", "Peru landslide"), "ペルーの 土砂崩れ")


class Model:
    """Answers with the target's name; ``bad`` targets never give an answer that fits."""

    def __init__(self, bad=()):
        self.bad, self.asked = bad, []

    def say(self, prompt, attempt):
        self.asked.append(prompt)
        text = prompt.split("\n\n", 1)[1]
        numbers = " ".join(tool._DIGITS.findall(text))
        for target, name in tool.LANGUAGE.items():
            if f"into {name}." in prompt:
                if target in self.bad:
                    return "한글 кирилл"
                return {"en": "News", "ja": "ニュース", "ko": "뉴스", "zh-hant": "新聞"}[target] + " " + numbers
        raise AssertionError(prompt)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_everything_is_translated_once_and_published(self):
        published = []
        left = tool.run(lambda: SAMPLE, Model(), self.folder, 30, publish=lambda: published.append(1))
        self.assertEqual((left, len(published)), (0, 1))
        items = tool.load(self.folder)
        for row in SAMPLE:
            said = items[headlines.key(row["k"], row["t"])]
            self.assertEqual(set(said) - {"d", "ok"}, set(headlines.TARGETS) - {row["l"]})
        again = Model()
        self.assertEqual(tool.run(lambda: SAMPLE, again, self.folder, 30), 0)
        self.assertEqual(again.asked, [])

    def test_a_refused_translation_is_not_asked_for_again(self):
        model, korean = Model(bad=("zh-hant",)), next(row for row in SAMPLE if row["l"] == "ko")
        self.assertEqual(tool.run(lambda: [korean], model, self.folder, 30), 0)
        items = tool.load(self.folder)
        self.assertEqual(items[headlines.key("title", korean["t"])]["zh-hant"], "")
        self.assertIn("News", model.asked[-1])  # the last try went by way of the English one

    def test_the_most_useful_come_first(self):
        order = [(kind, target) for kind, _, _, target in tool.missing(SAMPLE, {})]
        first_lead = next(i for i, (kind, _) in enumerate(order) if kind == "lead")
        self.assertTrue(all(kind == "title" for kind, _ in order[:first_lead]))
        self.assertEqual({target for _, target in order[:4]}, {"en", "ja"})
        with mock.patch.object(tool, "STEP", 5):  # the first five in every language before the last ones in one
            order = [(text, target) for _, text, _, target in tool.missing(SAMPLE, {})]
        texts = [row["t"] for row in SAMPLE]
        self.assertLess(order.index((texts[0], "ko")), order.index((texts[-3], "ja")))

    def test_a_translation_with_a_wrong_number_or_name_is_made_again(self):
        title = {"k": "title", "l": "ko", "t": "피치, 2천339억원 계약"}
        name = headlines.key("title", title["t"])
        said = {
            "en": "Moody's: 233.9 billion won deal",
            "ja": "フィッチ、2兆339億ウォンの契約",
            "zh-hant": "惠譽：2339億韓元合約",
        }
        self.assertEqual([row[3] for row in tool.missing([title], {name: said})], ["en", "ja"])
        # the best the model could do is kept, and not asked for in every run
        self.assertEqual(tool.missing([title], {name: said | {"ok": ["en", "ja"]}}), [])
        with mock.patch.object(Model, "say", lambda self, prompt, attempt: "Moody's: 233.9 billion won"):
            tool.run(lambda: [title | {"t": "피치 2천339억원"}], Model(), self.folder, 30)
        entry = tool.load(self.folder)[headlines.key("title", "피치 2천339억원")]
        self.assertEqual((entry["en"], "en" in entry["ok"]), ("Moody's: 233.9 billion won", True))

    def test_japanese_headlines_are_published_in_their_form(self):
        row, published = {"k": "title", "l": "en", "t": "Fed raises rates"}, []
        name = headlines.key("title", row["t"])
        run = lambda model: tool.run(lambda: [row], model, self.folder, 30, publish=lambda: published.append(1))
        with mock.patch.object(Model, "say", lambda self, prompt, attempt: "FRBが利上げを決定した。"):
            run(Model())
        self.assertEqual(tool.load(self.folder)[name]["ja"], "FRBが利上げを決定")
        items = tool.load(self.folder)
        items[name] |= {"ja": "FRBが利上げを決定した", "ok": list(headlines.TARGETS)}  # as published before
        tool.save(self.folder, items, [row])
        published.clear()
        for _ in range(2):  # the second run finds nothing to do
            run(Model())
        self.assertEqual((tool.load(self.folder)[name]["ja"], published), ("FRBが利上げを決定", [1]))

    def test_the_words_of_long_phrases_are_published(self):
        texts = [{"k": "title", "l": "en", "t": "US Senate passes chip bill"}]
        texts.append({"k": "title", "l": "ja", "t": "日米韓首脳会談開催で一致"})
        items = {headlines.key("title", texts[0]["t"]): {"d": "2999-01-01", "ja": "米上院、半導体輸出規制法案を可決"}}
        tool.save(self.folder, items, texts)
        for file in (headlines.EVERYTHING, headlines.RECENT):
            said = json.loads(gzip.decompress((self.folder / file).read_bytes()))["phrases"]
            self.assertEqual(said, ["半導体|輸出|規制|法案を", "日米韓|首脳|会談|開催で"])

    def test_no_time_left(self):
        self.assertGreater(tool.run(lambda: SAMPLE, Model(), self.folder, 0), 0)


class SiteTests(unittest.TestCase):
    """The published files in the site's cache."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        patch = mock.patch.object(cache, "CACHE_PATH", self.folder / "cache.sqlite3")
        patch.start()
        self.addCleanup(patch.stop)

    def file(self, items, **more):
        return gzip.compress(json.dumps({"items": items} | more).encode())

    def pull(self, answer):
        with (
            mock.patch.dict("os.environ", {"NEWS_HEADLINES_URL": "https://example.invalid/"}),
            mock.patch.object(headlines, "_download", side_effect=[answer] if answer is None else answer) as asked,
        ):
            return headlines.pull(), asked

    def test_pulled_translations_are_shown_without_a_provider(self):
        title, lead = "中도 美와 무역휴전", "(서울=연합뉴스) 홍길동 기자 = 정부가 24일 밝혔다."
        items = {
            headlines.key("title", title): {"d": "2026-12-24", "en": "China too", "ja": "中国も「休戦」"},
            headlines.key("lead", "정부가 24일 밝혔다."): {"d": "2026-12-24", "ja": "政府が24日に明らかにした。"},
            "not a key": {"ja": "×"},
        }
        self.assertFalse(headlines.available())
        written, asked = self.pull([(self.file(items), '"tag"')])
        self.assertEqual(written, 3)
        self.assertTrue(asked.call_args.args[0].endswith(headlines.EVERYTHING))
        self.assertTrue(headlines.available())
        self.assertEqual(translation.cached_titles([title, "ほか"], "ja"), ["中国も「休戦」", ""])
        self.assertEqual(translation.cached_titles([lead], "ja", "lead"), ["政府が24日に明らかにした。"])
        self.assertEqual(headlines.english([title]), ["China too"])
        # asked for by a page that can have only what is at hand
        self.assertEqual(translation.translate_titles([title], "ja"), ["中国も「休戦」"])
        _, asked = self.pull(None)
        self.assertTrue(asked.call_args.args[0].endswith(headlines.RECENT))

    def test_a_long_phrase_breaks_between_the_words_that_come_along(self):
        self.addCleanup(phrases.mark.cache_clear)
        title, words = "米国会、半導体輸出規制法案を可決", ["半導体|輸出|規制|法案を", 7, "長" * 99]
        with mock.patch.dict(phrases._words):
            self.assertNotIn("輸出<wbr>規制", phrases.mark(title, "ja"))
            self.pull([(self.file({}, phrases=words), "")])
            headlines.learn()
            self.assertEqual("|".join(phrases.chunks(title, "ja")), "米国会、|半導体輸出|規制法案を可決")
        self.assertEqual(self.pull([(self.file({}, phrases={"not": "a list"}), "")])[0], 0)

    def test_the_server_leaves_the_dictionary_of_japanese_unread(self):
        items = {headlines.key(kind, "Rates rise"): {"ja": "利上げを決定した。"} for kind in ("title", "lead")}
        self.pull([(self.file(items), "")])
        with mock.patch.object(ja_polish, "_analyser", side_effect=AssertionError("80 MB")):
            self.assertEqual(translation.cached_titles(["Rates rise"], "ja"), ["利上げを決定した"])
            self.assertEqual(translation.cached_titles(["Rates rise"], "ja", "lead"), ["利上げを決定した。"])

    def test_a_broken_or_missing_file_changes_nothing(self):
        for answer in ([(b"<html>", "")], [(self.file({}), "")], [(gzip.compress(b"[1]"), "")], OSError("offline")):
            self.assertEqual(self.pull(answer)[0], 0)
        self.assertFalse(headlines.available())

    def test_the_halves_of_a_headline_stay_apart(self):
        for source, said, expected in (
            ("成長放緩　央行：不升息", "成長が減速した 中央銀行：利上げせず", "成長が減速　中央銀行：利上げせず"),
            ("輝達大漲　AI需求強", "エヌビディア急騰 AI需要が堅調", "エヌビディア急騰　AI需要が堅調"),
            ("輝達　傳推新品", "エヌビディア、新製品か", "エヌビディア、新製品か"),
            (
                "[영상] 신작 '세븐나이츠 리버스'",
                "[動画] 新作「セブンナイツ リバース」",
                "[動画] 新作「セブンナイツ リバース」",
            ),
            ("Deal in sight", "合意へ、 米国が発表", "合意へ、米国が発表"),
        ):
            with self.subTest(source=source):
                self.assertEqual(translation.finished("title", "ja", source, said), expected)
                self.assertEqual(translation.finished("title", "ja", source, expected), expected)
        self.assertEqual(
            translation.finished("title", "zh-hant", "Fed holds, markets rise", "聯準會按兵不動 股市上漲"),
            "聯準會按兵不動　股市上漲",
        )
        self.assertEqual(translation.finished("lead", "ja", "a　b", "前半 後半。"), "前半後半。")

    def test_chinese_is_told_in_the_words_of_taiwan(self):
        for said, shown in (
            ("特朗普：導彈防禦與英偉達芯片", "川普：飛彈防禦與輝達晶片"),
            ("索馬里蘭、索馬里與哈薩克斯坦", "索馬利蘭、索馬利亞與哈薩克"),
            ("艾迪拜恩在迪拜，貨品在室內存放，博客來漲價", "艾迪拜恩在杜拜，貨品在室內存放，博客來漲價"),
            ("重大項目進入廢除程序", "重大項目進入廢除程序"),  # said in Taiwan too, of other things
        ):
            for kind in ("title", "lead"):
                with self.subTest(said=said, kind=kind):
                    self.assertEqual(translation.finished(kind, "zh-hant", "source", said), shown)
                    self.assertEqual(translation.finished(kind, "zh-hant", "source", shown), shown)
        self.assertEqual(translation.finished("lead", "ja", "source", "特朗普"), "特朗普")

    def test_datelines_are_left_out(self):
        for text, expected in (
            ("(베이징=연합뉴스) 한종구 특파원 = 미국과 중국이", "미국과 중국이"),
            ("(서울=연합뉴스) 우크라이나가", "우크라이나가"),
            ("（中央社記者 吳昇鴻 新加坡24日專電）新加坡昨晚", "新加坡昨晚"),
            ("(중략) 본문", "(중략) 본문"),
            ("Plain opening.", "Plain opening."),
        ):
            self.assertEqual(headlines.opening(text), expected)


if __name__ == "__main__":
    unittest.main()
