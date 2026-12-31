"""リリースノート（/changes）: リポジトリの changes.json を日ごとに、4 言語で。"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import H, WebTestCase

from newsreader import changes, paths


class ChangesTests(WebTestCase):
    def test_the_file_is_well_formed(self):
        data = json.loads((paths.PROJECT_ROOT / "changes.json").read_text(encoding="utf-8"))
        self.assertEqual(changes.problems(data), [], "4 言語・新しい順・kind")

    def test_the_page_in_every_language(self):
        newest = json.loads((paths.PROJECT_ROOT / "changes.json").read_text(encoding="utf-8"))["changes"][0]
        for lang, heading in {
            "ja": "リリースノート",
            "ko": "릴리스",
            "en-GB": "Release notes",
            "zh-TW": "版本資訊",
        }.items():
            with self.subTest(lang=lang):
                self.client.set_cookie("lang", lang, domain="localhost")
                page = self.client.get("/changes", headers=H)
                self.assertEqual(page.status_code, 200)
                text = page.get_data(as_text=True)
                self.assertIn(heading, text)
                self.assertIn(f'<time datetime="{newest["day"]}">', text)
                self.assertRegex(text, r'href="https://github\.com/AlstRafe/news-site/pull/\d+" target="_blank"')
        self.client.set_cookie("lang", "ja", domain="localhost")
        self.assertIn('href="/changes">リリースノート</a>', self.client.get("/", headers=H).get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
