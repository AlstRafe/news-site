"""読み比べ「違いを見る」(D-56): figures and words compared across the outlets of one news group."""

import shutil
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from newsreader.library import compare, index
from newsreader.services import cache, headlines, sentences
from newsreader.services import translation as ts
from newsreader.web import create_app

H = {"Host": "localhost"}
BBC_TITLE = "Houthi missile strike on Yemen camp kills 50"
YONHAP_TITLE = "후티, 예멘 정부군 기지에 탄도미사일…최소 53명 사망"
JA = {
    BBC_TITLE: "フーシ派のミサイル、イエメンのキャンプで50人死亡",
    YONHAP_TITLE: "フーシ派、イエメン政府軍の基地に弾道ミサイル…少なくとも53人死亡",
}


def keep(kind: str, target: str, said: dict[str, str]) -> None:
    """Translations made outside the server, as the lists show them (services/headlines.py)."""
    made = {f"{target}:{headlines.key(kind, text)}": translated for text, translated in said.items()}
    cache.put_many(headlines.KIND, made, 3600)


class ComparisonTests(unittest.TestCase):
    def test_outlets_that_disagree_on_a_count_are_flagged(self):
        members = [
            {
                "id": 1,
                "source": "BBC",
                "published": "2026-10-19T16:20:00Z",
                "english": "Missile strike kills 50 at Yemen camp.",
            },
            {
                "id": 2,
                "source": "Yonhap",
                "published": "2026-10-19T11:06:00Z",
                "english": "Missile attack: at least 20 dead.",
            },
            {
                "id": 3,
                "source": "Yonhap",
                "published": "2026-10-19T12:00:00Z",
                "english": "The toll rose to 53 dead. 12% of the camp burned.",
            },
            {
                "id": 4,
                "source": "CNA",
                "published": "2026-10-19T13:00:00Z",
                "english": "Rescuers found 50 bodies; 30% of the camp burned.",
            },
        ]
        found = {c["kind"]: c for c in compare.compare(members)}
        self.assertTrue(found["dead"]["differs"])
        self.assertEqual([r["id"] for r in found["dead"]["rows"]], [2, 3, 4, 1])  # oldest report first
        self.assertFalse(found["percent"]["compared"])  # shown side by side, never called a discrepancy
        self.assertFalse(found["percent"]["differs"])
        same = compare.compare([dict(m, english="Strike kills 50.") for m in members[:2]])
        self.assertFalse(same[0]["differs"])

    def differ(self, *reports, kind="dead"):
        """(differs, rises) for reports as (outlet, hours after the first one, text or (language, text))."""
        members = []
        for number, (source, hours, text) in enumerate(reports, start=1):
            stamp = (datetime(2026, 12, 24) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
            member = {"id": number, "source": source, "published": stamp}
            members.append(
                member | ({"english": text} if isinstance(text, str) else {"lang": text[0], "native": text[1]})
            )
        found = {c["kind"]: c for c in compare.compare(members)}
        return found[kind]["differs"], found[kind]["rises"]

    def test_a_toll_that_only_goes_up_is_told_from_a_disagreement(self):
        peru = [
            ("BBC", 0, "At least 23 killed."),
            ("CNA", 12, ("zh", "土石流奪31命")),
            ("BBC", 34, "At least 54 people killed."),
        ]
        self.assertEqual(self.differ(*peru), (True, True))
        # at about the same time, or fewer in the later report
        self.assertEqual(self.differ(("BBC", 0, "50 killed."), ("Yonhap", 1, ("ko", "53명 숨져"))), (True, False))
        self.assertEqual(
            self.differ(("Yonhap", 0, ("ko", "최소 27명 사망")), ("BBC", 4, "At least 19 killed.")), (True, False)
        )
        # "at least 16" leaves room for 17
        self.assertEqual(
            self.differ(("BBC", 0, "At least 16 killed."), ("Yonhap", 0.3, ("ko", "17명 숨져"))), (True, True)
        )

    def test_the_same_count_in_other_words_is_no_disagreement(self):
        bus = [
            (
                "BBC",
                0,
                "The incident left 45 vehicles damaged and 21 people injured.\nBus driver shot dead after chase",
            ),
            ("CNA", 2, ("zh", "造成21傷。\n新加坡巴士衝撞45車釀21傷")),
            ("Yonhap", 6, ("ko", "차량 40여대를 들이받고 20여명을 다치게 했다.\n버스 기사, 차 45대 충돌")),
        ]
        self.assertEqual(self.differ(*bus, kind="injured"), (False, False))
        nigeria = [
            (
                "Yonhap",
                0,
                ("ko", "최소 19명이 압사했다.\n경찰은 미성년자 1명이 사망했다고 전했다.\n나이지리아서 최소 19명 압사"),
            ),
            ("CNA", 1, ("zh", "死者包括15名女性。\n發生踩踏 至少19死12傷")),
        ]
        self.assertEqual(self.differ(*nigeria), (False, False))

    def test_the_headline_and_the_first_paragraph_answer_for_an_article(self):
        text = (
            "At least 23 people have died after a mudslide.\n"
            "It comes days after another mudslide killed at least 25 others.\n"
            "At least 23 killed in second deadly mudslide in Peru"
        )
        members = [
            {"id": 1, "source": "BBC", "published": "", "english": text},
            {"id": 2, "source": "CNA", "published": "", "lang": "zh", "native": "已知23死。\n去年曾有80人死亡。\n23死"},
        ]
        rows = compare.compare(members)[0]["rows"]
        self.assertEqual([[f["text"] for f in row["facts"]] for row in rows], [["少なくとも 23人"], ["23人"]])
        # A headline that only says "dozens" leaves the answer to the first paragraph, not to a later one
        for paragraphs, answer in (
            (
                "At least 23 people have died.\nPolice said 14 died in one village.",
                ["少なくとも 23人", "数十人", "14人"],
            ),
            ("Dozens of people have died.\nPolice said 14 died in one village.", ["数十人", "14人"]),
        ):
            members[0]["english"] = f"{paragraphs}\nDozens killed in mudslide"
            with self.subTest(paragraphs):
                facts = compare.compare(members)[0]["rows"][0]["facts"]
                self.assertEqual([fact["text"] for fact in facts], answer)

    def test_reports_days_apart_are_not_a_disagreement(self):
        members = [
            {"id": 1, "source": "BBC", "published": "2026-10-16T00:31:00Z", "english": "Attack kills five."},
            {"id": 2, "source": "CNA", "published": "2026-10-18T17:57:00Z", "english": "Crash kills 2 officers."},
        ]
        dead = compare.compare(members)[0]
        self.assertFalse(dead["differs"])

    def test_a_kind_one_outlet_reports_is_left_out(self):
        members = [
            {"id": 1, "source": "BBC", "published": "", "english": "50 dead."},
            {"id": 2, "source": "BBC", "published": "", "english": "52 dead."},
            {"id": 3, "source": "CNA", "published": "", "english": "A fire broke out."},
        ]
        self.assertEqual(compare.compare(members), [])

    def test_native_counts_replace_translated_ones(self):
        members = [
            {"id": 1, "source": "BBC", "published": "1", "english": "50 people were killed."},
            {
                "id": 2,
                "source": "Yonhap",
                "lang": "ko",
                "published": "2",
                "english": "At least 5 people died.",
                "native": "최소 53명이 숨졌다.",
            },
        ]
        dead = compare.compare(members)[0]
        self.assertEqual([f["text"] for row in dead["rows"] for f in row["facts"]], ["50人", "少なくとも 53人"])
        self.assertTrue(dead["rows"][1]["facts"][0]["native"])


class NameTests(unittest.TestCase):
    def test_names_in_headlines(self):
        self.assertEqual(compare.names_in("Yemen's Iran-backed Houthis fire missile"), ["Iran", "Houthis"])
        self.assertEqual(
            compare.names_in("Yemen's Iran-backed Houthis fire missile", with_initial=True),
            ["Yemen", "Iran", "Houthis"],
        )
        self.assertEqual(
            compare.names_in("President Lee Jae-myung meets Prime Minister Takaichi"), ["Lee Jae-myung", "Takaichi"]
        )
        self.assertEqual(compare.names_in("Ex-OpenAI worker had Saudi links"), ["OpenAI", "Saudi"])
        self.assertEqual(compare.names_in("Trump on whether he will meet Kim Jong Un"), ["Kim Jong Un"])
        self.assertEqual(compare.names_in("The Louvre is blockaded in Paris on Monday"), ["Louvre", "Paris"])


class CompareApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "articles").mkdir()
        self.db = self.tmp / "library.sqlite3"
        rows = [
            (
                1,
                "BBC",
                BBC_TITLE,
                "en",
                BBC_TITLE,
                "2026-10-19T16:20:00Z",
            ),
            (
                2,
                "Yonhap",
                YONHAP_TITLE,
                "ko",
                "Houthis fire ballistic missile at Yemeni government base... at least 53 dead",
                "2026-10-19T12:00:00Z",
            ),
        ]
        with closing(index.connect(self.db)) as db:
            for aid, source, title, lang, pivot, published in rows:
                db.execute(
                    "INSERT INTO articles(id, source, filename, title, published, paragraph_count, size, mtime)"
                    " VALUES(?,?,?,?,?,9,1,1)",
                    (aid, source, f"{aid}.html", title, published),
                )
                db.execute(
                    "INSERT INTO story_items(article_id, title, lang, pivot, pivot_chars, pivot_at) VALUES(?,?,?,?,0,'')",
                    (aid, title, lang, pivot),
                )
                db.execute("INSERT INTO story_members(article_id, story_key, score) VALUES(?, 's1', 0.5)", (aid,))
        self.contents = contents = {
            1: {"paragraphs": ["The Houthis fired a missile at a camp in Yemen, killing 50 people.", "More later."]},
            2: {"paragraphs": ["후티 반군이 미사일을 발사했다. 최소 53명이 숨졌다고 정부가 밝혔다."]},
        }
        self.sent = []

        def fake_batch(provider, texts, target):
            self.sent.append((target, list(texts)))
            if target == "en":
                out = [
                    "The Houthi rebels fired a missile. At least 53 people were killed, the government said."
                    if t.startswith("후티")
                    else t
                    for t in texts
                ]
            else:
                out = [f"[{target}] {t}" for t in texts]
            for source, translated in zip(texts, out):
                if source.startswith("후티 반군"):
                    sentences.remember(target, source, translated, [18, 21], [35, 52])
            return out

        self.patches = [
            mock.patch.object(cache, "CACHE_PATH", self.tmp / "cache.sqlite3"),
            mock.patch.object(ts, "active_provider", lambda: "azure"),
            mock.patch.object(ts, "_translate_batch", fake_batch),
            mock.patch.object(index, "get_content", lambda db, aid: contents.get(aid)),
        ]
        for patch in self.patches:
            patch.start()
        self.client = create_app(
            self.tmp / "articles", self.db, start_background=False, secret_key=b"c" * 32
        ).test_client()
        self.client.get("/", headers=H)
        with self.client.session_transaction() as session:
            self.csrf = session["csrf"]

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, path, body):
        return self.client.post(path, json=body, headers={**H, "X-CSRF-Token": self.csrf})

    def test_figures_are_compared_with_each_outlets_own_sentence(self):
        reply = self.post("/api/story-facts", {"key": "s1", "target": "ja"})
        self.assertEqual(reply.status_code, 200)
        dead = {c["kind"]: c for c in reply.get_json()["categories"]}["dead"]
        self.assertTrue(dead["differs"])
        yonhap = next(r for r in dead["rows"] if r["source"] == "Yonhap")
        own = [f["original"] for f in yonhap["facts"]]
        self.assertIn(
            "최소 53명이 숨졌다고 정부가 밝혔다.", own
        )  # the outlet's own sentence, found via sentence lengths
        shown = [f["shown"] for f in yonhap["facts"]]
        self.assertIn(
            "[ja] 최소 53명이 숨졌다고 정부가 밝혔다.", shown
        )  # translated from the original, not from English
        english_sent = [t for target, texts in self.sent if target == "en" for t in texts]
        self.assertFalse(any("Houthis fired a missile at a camp" in t for t in english_sent))  # BBC is not translated

    def test_the_same_statement_from_two_outlets(self):
        self.contents[1]["paragraphs"].insert(
            0, 'The president said: "We will respond firmly to this criminal attack on our soldiers."'
        )
        self.contents[2]["paragraphs"] = ['대통령은 "우리 군인에 대한 이번 범죄적 공격에 단호히 대응하겠다"고 말했다.']
        english = 'The president said, "We will firmly respond to this criminal attack against our soldiers."'
        with mock.patch.object(
            ts,
            "_translate_batch",
            lambda provider, texts, target: [english if target == "en" else f"[{target}] {t}" for t in texts],
        ):
            reply = self.post("/api/story-quotes", {"key": "s1", "target": "ja"}).get_json()
        top = reply["groups"][0]
        self.assertEqual(top["outlets"], 2)
        by = {q["source"]: q for q in top["quotes"]}
        self.assertEqual(
            by["Yonhap"]["original"], '대통령은 "우리 군인에 대한 이번 범죄적 공격에 단호히 대응하겠다"고 말했다.'
        )
        self.assertTrue(by["Yonhap"]["shown"].startswith("[ja] 대통령은"))
        self.assertTrue(by["BBC"]["shown"].startswith("[ja] The president said"))

    def words(self) -> tuple[dict, dict[str, list[str]]]:
        """The answer of 「言葉の違い」 in Japanese, and what is marked in each outlet's headlines."""
        reply = self.post("/api/story-words", {"key": "s1", "target": "ja"}).get_json()
        marked = {}
        for outlet in reply["outlets"]:
            phrases = [phrase for headline in outlet["headlines"] for phrase in headline["phrases"]]
            marked[outlet["source"]] = "".join(piece for phrase in phrases for piece, own in phrase if own)
        return reply, marked

    def test_words_are_compared_in_the_readers_language(self):
        with mock.patch.object(ts, "_translate_batch", lambda provider, texts, target: [JA[text] for text in texts]):
            reply, marked = self.words()
        self.assertEqual((reply["tag"], reply["shared"]), ("ja", ["フーシ", "ミサイル", "イエメン", "死亡"]))
        self.assertEqual(marked, {"BBC": "キャンプ", "Yonhap": "政府軍基地弾道"})
        first = reply["outlets"][0]["headlines"][0]  # the newest report first, as it is written
        self.assertEqual((first["id"], first["published"]), (1, "2026-10-19T16:20:00Z"))
        self.assertEqual("".join(piece for phrase in first["phrases"] for piece, _ in phrase), JA[BBC_TITLE])

    def test_words_are_compared_when_the_translator_is_down(self):
        with mock.patch.object(ts, "_translate_batch", side_effect=ts.TranslationError("down")):
            reply, marked = self.words()  # no headline is translated yet: in English
            self.assertEqual(reply["tag"], "en")
            self.assertIn("camp", marked["BBC"])
            keep("title", "ja", JA)
            reply, marked = self.words()
        self.assertEqual((reply["tag"], marked["BBC"]), ("ja", "キャンプ"))

    def without_a_key(self):
        """A server as the public one is: every translation comes from outside, for the owner too."""
        return mock.patch.multiple(
            ts,
            provider_ready=lambda provider=None: False,
            _translate_batch=mock.Mock(side_effect=ts.TranslationError("no key")),
        )

    def test_quotes_without_a_key_are_those_of_the_openings(self):
        said = 'The president said: "We will respond firmly to this criminal attack on our soldiers."'
        opening = '대통령은 "이번 범죄적 공격에 단호히 대응하겠다"고 말했다. 회의는 두 시간 이어졌다.'
        self.contents[1]["paragraphs"] = [said, "More later."]
        with closing(index.connect(self.db)) as db, db:
            db.execute("UPDATE articles SET lead = ? WHERE id = 1", (said,))
            db.execute("UPDATE articles SET lead = ? WHERE id = 2", (f"(서울=연합뉴스) 홍길동 기자 = {opening}",))
        english = 'The president said, "We will firmly respond to this criminal attack." The meeting took two hours.'
        keep("lead", "en", {opening: english})
        keep(
            "lead",
            "ja",
            {
                said: "大統領は「わが兵士への犯罪的な攻撃に断固として対応する」と述べた。",
                opening: "大統領は「今回の犯罪的な攻撃に断固対応する」と話した。会議は2時間続いた。",
            },
        )
        with self.without_a_key():
            reply = self.post("/api/story-quotes", {"key": "s1", "target": "ja"}).get_json()
        self.assertEqual(reply["groups"][0]["outlets"], 2)
        quotes = {quote["source"]: (quote["shown"], quote["original"]) for quote in reply["groups"][0]["quotes"]}
        self.assertEqual(quotes["BBC"], ("大統領は「わが兵士への犯罪的な攻撃に断固として対応する」と述べた。", said))
        self.assertEqual(
            quotes["Yonhap"],
            (
                "大統領は「今回の犯罪的な攻撃に断固対応する」と話した。",  # the one sentence of the opening
                '대통령은 "이번 범죄적 공격에 단호히 대응하겠다"고 말했다.',
            ),
        )

    def test_an_opening_whose_sentences_do_not_pair_stays_in_one_piece(self):
        opening = '회의가 끝났다. 대통령은 "이번 범죄적 공격에 단호히 대응하겠다"고 말했다.'
        with closing(index.connect(self.db)) as db, db:
            db.execute("UPDATE articles SET lead = ? WHERE id = 2", (opening,))
        keep("lead", "en", {opening: 'After the meeting the president said, "We will respond firmly to this attack."'})
        keep("lead", "ja", {opening: "会議のあと大統領は「断固対応する」と話した。"})
        with self.without_a_key():
            reply = self.post("/api/story-quotes", {"key": "s1", "target": "ja"}).get_json()
        [quote] = [quote for group in reply["groups"] for quote in group["quotes"] if quote["source"] == "Yonhap"]
        self.assertEqual((quote["shown"], quote["original"]), ("会議のあと大統領は「断固対応する」と話した。", opening))

    def test_figures_without_a_key_come_with_the_outlets_own_words(self):
        opening = self.contents[2]["paragraphs"][0]
        with closing(index.connect(self.db)) as db, db:
            db.execute("UPDATE articles SET lead = ? WHERE id = 2", (opening,))
        keep("lead", "ja", {opening: "フーシ派がミサイルを発射した。少なくとも53人が死亡したと政府が明らかにした。"})
        with self.without_a_key():
            reply = self.post("/api/story-facts", {"key": "s1", "target": "ja"}).get_json()
        dead = next(category for category in reply["categories"] if category["kind"] == "dead")
        facts = {row["source"]: row["facts"][0] for row in dead["rows"]}
        said = (facts["BBC"]["shown"], facts["BBC"]["original"])
        self.assertEqual(said, ("", "The Houthis fired a missile at a camp in Yemen, killing 50 people."))
        self.assertEqual(facts["Yonhap"]["shown"], "少なくとも53人が死亡したと政府が明らかにした。")

    def test_bad_requests(self):
        self.assertEqual(self.post("/api/story-facts", {"key": "s999", "target": "ja"}).status_code, 404)
        self.assertEqual(self.post("/api/story-facts", {"key": "x'1", "target": "ja"}).status_code, 400)
        self.assertEqual(self.post("/api/story-words", {"key": "s1", "target": "fr"}).status_code, 400)
        self.assertEqual(
            self.client.post("/api/story-words", json={"key": "s1", "target": "ja"}, headers=H).status_code, 400
        )

    def test_group_page_offers_the_comparisons(self):
        page = self.client.get("/stories/s1", headers=H).get_data(as_text=True)
        self.assertIn('id="compare-facts"', page)
        self.assertIn('id="compare-words"', page)
        self.assertIn('id="compare-quotes"', page)
        self.assertIn('<span class="lag first">最初の報道</span>', page)  # Yonhap 12:00
        self.assertEqual(page.count('class="chart-dot"'), 2)  # 報道のタイムライン: one dot per article
        self.assertIn('cx="3.0%"', page)  # the first report at the left edge
        self.assertIn('cx="97.0%"', page)  # the last at the right
        self.assertIn('<span class="lag" title="最初の報道から">+4 時間 20 分</span>', page)  # BBC 16:20


if __name__ == "__main__":
    unittest.main()
