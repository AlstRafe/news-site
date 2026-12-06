"""A visitor's own 話題を追う (a cookie of their browser), the open list's 「新着 N 件」 (/api/version?since=),
既読を隠す, and the speed-ups of 2026-12-07 (媒体くらべ kept per index state, contents read in one go)."""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import H, WebTestCase

from newsreader.library import index, provenance
from newsreader.services import settings

VISITOR = {"headers": {"Host": "sites.duckdns.org"}, "environ_overrides": {"homepage.visitor": True}}


def topics_cookie(value) -> str:
    return quote(json.dumps(value, ensure_ascii=False))


class VisitorTopicsTests(WebTestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: [settings.save_topic(t, False) for t in settings.topics()])

    def test_visitors_see_their_own_topics_never_the_owners(self):
        settings.save_topic("owner-only-topic", True)
        page = self.client.get("/", **VISITOR).get_data(as_text=True)
        self.assertNotIn("owner-only-topic", page)
        self.client.set_cookie(
            "newsbridge-topics", topics_cookie(["CNA", "  CNA ", "cna", "x" * 61]), domain="sites.duckdns.org"
        )
        page = self.client.get("/", **VISITOR).get_data(as_text=True)
        self.assertEqual(page.count('data-topic-card="CNA"'), 1)  # blanks folded, case-insensitive duplicates dropped
        self.assertNotIn("x" * 61, page)
        self.assertNotIn("owner-only-topic", page)
        self.assertIn('class="topic-remove" data-topic-follow="CNA"', page)
        # the owner still sees the topics of the settings
        owner = self.client.get("/", headers=H).get_data(as_text=True)
        self.assertIn('data-topic-card="owner-only-topic"', owner)

    def test_a_broken_cookie_is_no_topics(self):
        for raw in ("%7B", quote('{"a": 1}'), quote("[1, 2]")):
            self.client.set_cookie("newsbridge-topics", raw, domain="sites.duckdns.org")
            page = self.client.get("/", **VISITOR)
            self.assertEqual(page.status_code, 200)
            self.assertNotIn("data-topic-card", page.get_data(as_text=True))

    def test_the_follow_button_is_offered_to_visitors(self):
        page = self.client.get("/?q=CNA", **VISITOR).get_data(as_text=True)
        self.assertIn('class="follow-topic" data-topic-follow="CNA" aria-pressed="false"', page)
        self.client.set_cookie("newsbridge-topics", topics_cookie(["cna"]), domain="sites.duckdns.org")
        page = self.client.get("/?q=CNA", **VISITOR).get_data(as_text=True)
        self.assertIn('data-topic-follow="CNA" aria-pressed="true"', page)

    def test_the_cookie_is_six_topics_at_most(self):
        self.client.set_cookie(
            "newsbridge-topics", topics_cookie([f"t{n}" for n in range(9)]), domain="sites.duckdns.org"
        )
        page = self.client.get("/", **VISITOR).get_data(as_text=True)
        self.assertEqual(page.count("data-topic-card="), 6)


class FreshCountTests(WebTestCase):
    def test_articles_after_the_newest_shown(self):
        from test_stories import bbc

        (self.root / "BBC" / "dated.html").write_bytes(bbc("Dated headline", "2026-12-07T01:00:00Z"))
        index.sync(self.root, self.db, force=True)
        response = self.client.get("/api/version?since=2000-01-01T00:00:00Z", **VISITOR)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        dated = [i for i in index.list_articles(self.db, page=1, per_page=50)["items"] if i["published"]]
        self.assertEqual(response.get_json()["fresh"], len(dated))
        self.assertTrue(dated)
        newer = self.client.get("/api/version?since=2026-12-07T00:59:59Z", **VISITOR).get_json()["fresh"]
        self.assertEqual(newer, 1)
        self.assertEqual(self.client.get("/api/version?since=2999-01-01T00:00:00Z", **VISITOR).get_json()["fresh"], 0)
        # anything but an ISO time: only the version, as before
        for since in ("", "yesterday", "2026-12-07", "2026-12-07T00:00:00Z' OR 1=1"):
            body = self.client.get("/api/version?since=" + quote(since), **VISITOR).get_json()
            self.assertNotIn("fresh", body)
            self.assertIn("version", body)

    def test_the_hide_read_button_waits_for_a_read_article(self):
        page = self.client.get("/", headers=H).get_data(as_text=True)
        self.assertIn('id="hide-read" hidden', page)  # app.js shows it once a card is marked 既読


class SpeedTests(WebTestCase):
    def test_contents_for_many_ids_match_one_by_one(self):
        ids = [row["id"] for row in index.list_articles(self.db, page=1, per_page=50)["items"]]
        many = index.get_contents(self.db, ids + [999999])
        self.assertEqual(set(many), set(ids))
        for article_id in ids:
            self.assertEqual(many[article_id], index.get_content(self.db, article_id))
        self.assertEqual(index.get_contents(self.db, []), {})

    def test_outlet_profiles_are_kept_until_the_index_changes(self):
        provenance._PROFILES.clear()
        first = provenance.profiles(self.db, days=3650)
        with mock.patch.object(provenance, "_profiles", side_effect=AssertionError("worked out again")):
            again = provenance.profiles(self.db, days=3650)
        self.assertEqual(again, first)
        again["CNA"] = "changed by a caller"
        self.assertNotEqual(provenance.profiles(self.db, days=3650).get("CNA"), "changed by a caller")
        with mock.patch.object(index, "db_stamp", return_value=("another",)):
            with mock.patch.object(provenance, "_profiles", return_value={"new": 1}) as worked:
                self.assertEqual(provenance.profiles(self.db, days=3650), {"new": 1})
        worked.assert_called_once()

    def test_paragraphs_without_any_organisation_skip_the_scan(self):
        self.assertEqual(provenance._mentions("A quiet day in the village, with nothing to report."), [])
        found = provenance._mentions("Reuters and AP said so, citing 교도통신 and 新華社.")
        self.assertEqual([key for key, _, _ in found][:1], [found[0][0]])
        self.assertGreaterEqual(len(found), 3)


if __name__ == "__main__":
    unittest.main()
