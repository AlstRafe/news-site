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

from newsreader.services import cache, headlines, translation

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
            ("a $700m settlement, 1.2bn people", "en", "ko", "a $7억 settlement, 12억 people"),
        ):
            with self.subTest(text=text, target=target):
                self.assertEqual(tool.prepare(text, language, target), expected)

    def test_other_numbers_stay(self):
        for text, language in (("5m wide, 24일 3.469%", "en"), ("4만 5천 1만2345명", "ko"), ("2026年12月24日", "ja")):
            self.assertEqual(tool.write_amounts(text, language, "ko"), text)

    def test_korean_one_letter_names_are_spelled_out(self):
        self.assertEqual(
            tool.spell_out("美 사형집행, 韓美日 회담…北 대러 지원"), "미국 사형집행, 한미일 회담…북한 대러 지원"
        )
        self.assertEqual(tool.spell_out('국힘 "日노동생산성"'), '국민의힘 "일본 노동생산성"')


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
            self.assertEqual(set(said) - {"d"}, set(headlines.TARGETS) - {row["l"]})
        again = Model()
        self.assertEqual(tool.run(lambda: SAMPLE, again, self.folder, 30), 0)
        self.assertEqual(again.asked, [])

    def test_a_refused_translation_is_not_asked_for_again(self):
        model = Model(bad=("zh-hant",))
        self.assertEqual(tool.run(lambda: SAMPLE[:1], model, self.folder, 30), 0)
        items = tool.load(self.folder)
        self.assertEqual(items[headlines.key("title", SAMPLE[0]["t"])]["zh-hant"], "")
        self.assertIn("News", model.asked[-1])  # the last try went by way of the English one

    def test_the_most_useful_come_first(self):
        order = [(kind, target) for kind, _, _, target in tool.missing(SAMPLE, {})]
        first_lead = next(i for i, (kind, _) in enumerate(order) if kind == "lead")
        self.assertTrue(all(kind == "title" for kind, _ in order[:first_lead]))
        self.assertEqual({target for _, target in order[:4]}, {"en", "ja"})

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

    def file(self, items):
        return gzip.compress(json.dumps({"items": items}).encode())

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

    def test_a_broken_or_missing_file_changes_nothing(self):
        for answer in ([(b"<html>", "")], [(self.file({}), "")], [(gzip.compress(b"[1]"), "")], OSError("offline")):
            self.assertEqual(self.pull(answer)[0], 0)
        self.assertFalse(headlines.available())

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
