"""Search across languages: the headlines as written, as translated, and in English (library/search.py)."""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_extractor import CNA, NORMAL

from newsreader.library import index, search
from newsreader.services import cache, headlines
from newsreader.services import translation as ts
from newsreader.web import create_app

H = {"Host": "localhost"}


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        root = self.tmp / "articles"
        for site, name, data in [("BBC", "a.html", NORMAL), ("CNA", "c.html", CNA)]:
            (root / site).mkdir(parents=True, exist_ok=True)
            (root / site / name).write_bytes(data)
        self.db = self.tmp / "library.sqlite3"
        index._last_sync.clear()
        index.sync(root, self.db, force=True)
        self.cna = index.list_articles(self.db, source="CNA")["items"][0]["id"]
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE articles SET published = '2026-12-01T00:00:00Z' WHERE id = ?", (self.cna,))
            db.execute(
                "INSERT INTO story_items(article_id, title, lang, pivot) VALUES(?, ?, 'zh', ?)",
                (self.cna, "CNA headline", "Typhoon strikes Taiwan's east coast"),
            )
            db.commit()
        self.client = create_app(root, self.db, start_background=False, secret_key=b"s" * 32).test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ids(self, query, english=""):
        return [i["id"] for i in index.list_articles(self.db, query=query, english=english)["items"]]

    def say(self, target, title):
        """A translation of the Chinese article's headline, as the Headlines workflow makes them."""
        original = index.get(self.db, self.cna)["title"]
        cache.put_many(headlines.KIND, {f"{target}:{headlines.key('title', original)}": title}, 3600)
        self.addCleanup(cache.CACHE_PATH.unlink, missing_ok=True)

    def test_words(self):
        self.assertEqual(search.words('韓国　半導体、"AI chips" 、'), ["韓国", "半導体", "AI chips"])
        self.assertEqual(search.words("South Korea exports"), ["South Korea", "exports"])
        self.assertEqual(len(search.words(" ".join(f"word{n}" for n in range(10)))), search.MAX_WORDS)
        self.assertEqual(search.words(" 、 ... \0"), [])
        self.assertEqual(
            search.english_words("The typhoon strikes Taiwan's coast, says CNA"),
            ["typhoon", "strike", "taiwan", "coast", "cna"],
        )

    def test_latin_words_are_whole(self):
        found = lambda word, text: bool(search.word(word).pattern.search(text))
        self.assertTrue(found("AI", "日本のAI投資"))
        self.assertTrue(found("ai", "Two AIs talk"))
        self.assertFalse(found("AI", "He said it again in Taiwan"))
        self.assertFalse(found("US", "Russia and the house"))
        self.assertTrue(found("US", "The U.S. and Korea"))  # every name of the country
        self.assertFalse(found("WHO", "The man who left"))  # an abbreviation is not the word
        self.assertTrue(found("strike", "Doctors' strikes"))
        self.assertFalse(found("strike", "airstrike"))
        self.assertTrue(found("タイ", "태국 총리") and not found("タイ", "タイトル戦"))
        self.assertTrue(found("ＡＩ", "AI chips"))  # full-width letters

    def test_english_headline_finds_other_languages(self):
        self.assertEqual(self.ids("taiwan"), [self.cna])
        self.assertEqual(self.ids("strike"), [self.cna])  # word start: strikes
        self.assertEqual(self.ids("aiwan"), [])  # not inside a word
        self.assertEqual(self.ids("typhoon taiwan"), [self.cna])
        self.assertEqual(self.ids("typhoon volcano"), [])  # two words: both needed
        self.assertEqual(self.ids("News Headline")[0:1], self.ids_of("BBC"))

    def ids_of(self, source):
        return [i["id"] for i in index.list_articles(self.db, source=source)["items"]]

    def test_the_nearest_ones_when_none_has_every_word(self):
        result = index.list_articles(self.db, query="typhoon taiwan volcano")  # 2 of 3
        self.assertEqual([[i["id"] for i in result["items"]], result["loose"]], [[self.cna], True])
        self.say("ja", "台風が台湾の東海岸に上陸")
        result = index.list_articles(self.db, query="台湾の台風")
        self.assertEqual([[i["id"] for i in result["items"]], result["loose"]], [[self.cna], True])
        self.assertFalse(index.list_articles(self.db, query="台風 上陸")["loose"])

    def test_translated_headlines_are_searched_in_every_language(self):
        self.say("ja", "台風が東海岸に上陸、列車が運休")
        self.say("ko", "태풍 동해안 상륙, 열차 운행 중단")
        self.say("zh-hant", "颱風登陸東海岸")
        for query in ("運休", "上陸 台風", "열차", "颱風"):
            self.assertEqual(self.ids(query), [self.cna], query)
        self.assertEqual(self.ids("運休 地震"), [])
        self.assertEqual(index.sources(self.db, "運休"), [{"name": "BBC", "count": 0}, {"name": "CNA", "count": 1}])
        self.assertEqual(index.with_any(self.db, ("運休", "サッカー")), [self.cna])  # 表示しない語
        self.assertEqual(index.list_articles(self.db, mute_words=("運休",))["muted"], 1)
        self.assertEqual(index.newer_matching(self.db, ["열차", "지진"], "2000-01-01T00:00:00Z")[0]["count"], 1)

    def test_a_country_is_found_by_any_of_its_names(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE articles SET title = '대만 반도체 수출' WHERE id = ?", (self.cna,))
            db.commit()
        for query in ("台湾", "Taiwan", "taiwan", "台灣", "대만"):
            self.assertIn(self.cna, self.ids(query), query)
        self.assertEqual(self.ids("台湾 반도체"), [self.cna])

    def test_japanese_search_is_translated_once_and_matches_the_english_headlines(self):
        calls = []

        def english(titles):
            calls.append(titles)
            return ["Taiwan typhoon"]

        with (
            mock.patch.object(ts, "provider_ready", lambda provider=None: True),
            mock.patch.object(ts, "translate_titles_to_english", english),
        ):
            html = self.client.get("/?q=台湾の台風", headers=H).get_data(as_text=True)
        self.assertIn("CNA headline", html)
        self.assertNotIn("News Headline", html)
        said = html.replace("<wbr>", "").replace("\u2060", "")  # the places where its lines may and may not break
        self.assertIn("英語に訳した「Taiwan typhoon」でも", said)
        self.assertEqual(calls, [["台湾の台風"]])

    def test_without_a_key_the_search_still_works(self):
        with (
            mock.patch.object(ts, "provider_ready", lambda provider=None: False),
            mock.patch.object(ts, "translate_titles_to_english", side_effect=AssertionError("must not translate")),
        ):
            page = self.client.get("/?q=台湾", headers=H)
        self.assertEqual(page.status_code, 200)
        self.assertIn("CNA headline", page.get_data(as_text=True))
        with (
            mock.patch.object(ts, "provider_ready", lambda provider=None: True),
            mock.patch.object(ts, "translate_titles_to_english", side_effect=ts.TranslationError("上限")),
        ):
            self.assertEqual(self.client.get("/?q=台湾", headers=H).status_code, 200)

    def test_english_search_needs_no_translation(self):
        with mock.patch.object(ts, "translate_titles_to_english", side_effect=AssertionError("must not translate")):
            html = self.client.get("/?q=typhoon", headers=H).get_data(as_text=True)
        self.assertIn("CNA headline", html)

    def test_the_texts_are_read_once_until_an_article_or_a_translation_comes(self):
        first = search.texts(self.db)
        self.assertIs(search.texts(self.db), first)
        self.say("ja", "台風が台湾の東海岸に上陸")
        second = search.texts(self.db)
        self.assertIsNot(second, first)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE articles SET title = '대만 반도체 수출' WHERE id = ?", (self.cna,))
            db.commit()
        self.assertIsNot(search.texts(self.db), second)


class PartTests(unittest.TestCase):
    """A word is looked for in the texts of all articles at once, and found in the same ones as one by one."""

    TEXTS = [
        *("Samsung and SK Group", "", "Doctors' strikes hit Sam", "sung heroes of İzmir and İstanbul: AI, not said"),
        *(
            "삼성전자 실적",
            "三星の株、SKハイニックスも",
            "US and the U.S. say it to us",
            "メタの眼鏡とメタル",
            "ISTANBUL, ai",
        ),
    ]

    def test_the_same_as_one_by_one(self):
        part = search._Part(self.TEXTS)
        for text in (
            "Samsung",
            "sk group",
            "strike",
            "AI",
            "ai",
            "US",
            "us",
            "it",
            "istanbul",
            "メタ",
            "SKハイニックス",
            "삼성",
            "nothing",
        ):
            word = search.word(text)
            found = {place for form in word.forms for place in part.having(form, word.any_case, word.pattern)}
            self.assertEqual(found, {n for n, each in enumerate(self.TEXTS) if word.pattern.search(each)}, text)

    def test_a_word_does_not_run_from_one_article_into_the_next(self):
        self.assertEqual(list(search._Part(self.TEXTS).having("Samsung")), [0])

    def test_an_article_is_given_once(self):
        self.assertEqual(list(search._Part(["a a a", "b", "a"]).having("a")), [0, 2])


if __name__ == "__main__":
    unittest.main()
