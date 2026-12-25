"""What a visitor reads where nothing is left: a link to an article after its 14 days, to a group that went on under
another key, and a list narrowed down to nothing."""

import re
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import H, WebTestCase

from newsreader.library import index, retention, stories

VISITOR = {"headers": {"Host": "sites.duckdns.org"}, "environ_overrides": {"homepage.visitor": True}}


class GonePagesTests(WebTestCase):
    def setUp(self):
        super().setUp()
        with closing(index.connect(self.db)) as db:
            self.ids = [row[0] for row in db.execute("SELECT id FROM articles ORDER BY id")]
        keep = mock.patch.object(retention, "keep_days", return_value=14)  # the tests' own setting is "never"
        self.keep_days = keep.start()
        self.addCleanup(keep.stop)

    def write(self, *statements):
        with closing(index.connect(self.db)) as db, db:
            for sql, *values in statements:
                db.execute(sql, values)

    def words(self, address, **how):
        answer = self.client.get(address, **(how or VISITOR))
        main = re.search(r"<main.*?</main>", answer.get_data(as_text=True), re.DOTALL)
        text = main.group(0) if main else ""
        return answer.status_code, re.sub(r"<[^>]+>", "", text.replace("<wbr>", ""))

    def test_an_article_after_its_days_says_why_it_is_gone(self):
        self.write(("DELETE FROM articles WHERE id = ?", self.ids[0]))
        status, text = self.words(f"/a/{self.ids[0]}")
        self.assertEqual(status, 404)
        self.assertIn("この記事はもうありません", text)
        self.assertIn("記事は取得から 14 日でサイトから消えます。", text)
        # an id that was never given out, and a server that keeps its articles
        self.assertIn("ページが見つかりません", self.words("/a/99999")[1])
        self.assertIn("ページが見つかりません", self.words("/a/0")[1])
        self.keep_days.return_value = 0
        self.assertIn("ページが見つかりません", self.words(f"/a/{self.ids[0]}")[1])

    def test_a_link_to_a_group_finds_where_its_first_article_is_now(self):
        first, second, third = self.ids
        into = "INSERT INTO story_members(article_id, story_key, score) VALUES(?, ?, 1)"
        # the second article's group turned out to be the same news as the first's
        self.write((into, first, f"s{first}"), (into, second, f"s{first}"))
        self.assertEqual(stories.group_of(self.db, second), f"s{first}")
        moved = self.client.get(f"/stories/s{second}", **VISITOR)
        self.assertEqual((moved.status_code, moved.location), (302, f"/stories/s{first}"))
        # the third stands alone again; then it is gone
        alone = self.client.get(f"/stories/s{third}", **VISITOR)
        self.assertEqual((alone.status_code, alone.location), (302, f"/a/{third}"))
        self.write(("DELETE FROM articles WHERE id = ?", third))
        self.assertIn("この読み比べはもうありません", self.words(f"/stories/s{third}")[1])
        for key in ("s99999", "s", "x1", "s1x", "s" + "9" * 40, "s-1", "s²"):
            with self.subTest(key):
                status, text = self.words(f"/stories/{key}")
                self.assertEqual(status, 404)
                self.assertIn("ページが見つかりません", text)

    def test_a_list_narrowed_to_nothing_does_not_speak_to_the_owner(self):
        for address in ("/?source=BBC&genre=dev", "/?source=nobody", "/?genre=health&days=1"):
            with self.subTest(address):
                text = self.words(address)[1]
                self.assertIn("この条件に合う記事はありません。", text)
                self.assertIn("すべての記事を見る", text)
                self.assertNotIn("フォルダ", text)
        # nothing in the library at all: a visitor is told to come back, the owner what to do
        self.write(("DELETE FROM articles",))
        self.assertIn("記事を読み込めませんでした。", self.words("/")[1])
        self.assertIn("フォルダの下に", self.words("/", headers=H)[1])

    def test_what_is_wrong_with_the_folder_is_told_to_the_owner_only(self):
        state = {**index.sync_state(self.db), "error": "指定したディレクトリが見つかりません。"}
        with mock.patch.object(index, "sync_state", return_value=state):
            self.assertIn("指定したディレクトリが見つかりません。", self.words("/", headers=H)[1])
            self.assertNotIn("ディレクトリ", self.words("/")[1])


if __name__ == "__main__":
    unittest.main()
