"""The reader's own tools (2026-12-17): 端末間の同期, 表示しない語・媒体, 検索の絞り込み, キーワード通知,
読書の記録, オフライン保存 and 話題の時系列."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_web import H, WebTestCase

from newsreader.library import index, sync
from newsreader.web import public

STATIC = Path(__file__).resolve().parents[1] / "newsreader" / "static"
#: The service worker told to keep an article, on a device that has the site's files from an earlier visit.
KEEP = r"""
  const origin = "https://x.test", asked = {}, on = {}, stores = {};
  const path = (request) => new URL(request.url ?? request, origin).href.slice(origin.length);
  const same = (a, b, how) => (how?.ignoreSearch ? a.split("?")[0] === b.split("?")[0] : a === b);
  const store = (list) => ({
    put: async (key) => { list.push(path(key)); },
    match: async (key, how) => list.find((one) => same(one, path(key), how)),
    keys: async (key, how) => list.filter((one) => !key || same(one, path(key), how)),
    delete: async (key) => { list.splice(list.indexOf(path(key)), 1); },
  });
  globalThis.caches = { open: async (name) => store((stores[name] ??= [])) };
  stores["nb-static"] = ["/news/static/style.css?v=1", "/news/static/app.js?v=1"];
  const html = `<link href="/news/static/style.css?v=1"><script src="/news/static/app.js?v=2"></script>
    <img src="/news/img/7/0?w=480&amp;f=webp">`;
  const answer = { ok: true, type: "basic", clone: () => answer, text: async () => html };
  globalThis.fetch = async (url, how) => { asked[path(url)] = how?.headers?.Accept ?? "*/*"; return answer; };
  globalThis.location = { origin };
  globalThis.self = { location, registration: { scope: origin + "/news/" }, addEventListener: (name, act) => (on[name] = act) };
  require(process.argv[1]);
  on.message({
    data: { type: "keep", url: "/news/a/7" },
    waitUntil: (work) => work.then(() => console.log(JSON.stringify({ asked, kept: stores }))),
  });
"""
VISITOR = {"headers": {"Host": "sites.duckdns.org"}, "environ_overrides": {"homepage.visitor": True}}


class SyncStoreTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "sync.sqlite3"

    def test_codes_are_read_back_with_or_without_dashes(self):
        code = sync.create(self.path, {})
        self.assertRegex(code, sync.CODE)
        self.assertEqual(sync.normalize_code(f"{code[:4].lower()}-{code[4:8]} {code[8:]}"), code)
        self.assertEqual(sync.normalize_code("0000-OOOO-1111"), "")  # letters that are easy to misread are never used

    def test_the_newer_change_wins_and_reads_add_up(self):
        code = sync.create(self.path, {"saved": {"5": [1, 100], "6": [1, 100]}, "read": [5]})
        # the phone unsaved 5 later and saved 7; it has read 9
        state = sync.exchange(self.path, code, {"saved": {"5": [0, 200], "7": [1, 150]}, "read": [9]})
        self.assertEqual(state["saved"], {"5": [0, 200], "6": [1, 100], "7": [1, 150]})
        self.assertEqual(sorted(state["read"]), [5, 9])
        # an older device that still has 5 saved does not bring it back
        state = sync.exchange(self.path, code, {"saved": {"5": [1, 120]}})
        self.assertEqual(state["saved"]["5"], [0, 200])

    def test_lists_follow_the_device_that_changed_them_last(self):
        code = sync.create(self.path, {"mute": ["sport"], "stamps": {"mute": 10}})
        state = sync.exchange(self.path, code, {"mute": ["golf"], "stamps": {"mute": 5}})
        self.assertEqual(state["lists"]["mute"]["items"], ["sport"])
        state = sync.exchange(self.path, code, {"mute": ["golf"], "stamps": {"mute": 20}})
        self.assertEqual(state["lists"]["mute"]["items"], ["golf"])

    def test_odd_input_is_dropped_not_kept(self):
        state = sync.clean(
            {
                "saved": {"x": [1, 2], "3": [5, 2], "4": "yes", "9" * 30: [1, 1], "8": [1, 1]},
                "read": [1, "2", True, -3, 4],
                "log": [{"i": 1, "t": 2, "d": 99999, "s": "BBC"}, {"i": "1"}, 7],
                "mute": ["  a   b ", "A B", 5, "x" * 99],
                "alerts": "nope",
            }
        )
        self.assertEqual(state["saved"], {"8": [1, 1]})
        self.assertEqual(state["read"], [1, 4])
        self.assertEqual(state["log"], [{"i": 1, "t": 2, "s": "BBC", "d": 7200}])
        self.assertEqual(state["lists"]["mute"]["items"], ["a b", "x" * sync.MAX_WORD_CHARS])
        self.assertEqual(state["lists"]["alerts"]["items"], [])

    def test_unused_codes_expire_and_can_be_forgotten(self):
        old = sync.create(self.path, {})
        kept = sync.create(self.path, {})
        self.assertEqual(sync.expire(self.path, now=time.time() + (sync.KEEP_DAYS + 1) * 86400), 2)
        self.assertIsNone(sync.exchange(self.path, old, {}))
        fresh = sync.create(self.path, {})
        self.assertTrue(sync.forget(self.path, fresh))
        self.assertIsNone(sync.exchange(self.path, kept, {}))


class SyncApiTests(WebTestCase):
    def post(self, body):
        token = self.csrf()
        return self.client.post("/api/sync", json=body, headers={**H, "X-CSRF-Token": token})

    def test_make_use_and_delete_a_code(self):
        made = self.post({"code": "", "state": {"saved": {str(self.cna): [1, 1000]}}})
        self.assertEqual(made.status_code, 200)
        code = made.get_json()["code"]
        other = self.post({"code": code.lower(), "state": {"read": [self.cna]}}).get_json()
        self.assertEqual(other["state"]["saved"], {str(self.cna): [1, 1000]})
        self.assertEqual(other["state"]["read"], [self.cna])
        self.assertEqual(self.post({"code": code, "forget": True}).status_code, 200)
        self.assertEqual(self.post({"code": code, "state": {}}).status_code, 404)
        self.assertEqual(self.post({"code": "short", "state": {}}).status_code, 400)
        self.assertEqual(self.post(["not", "an", "object"]).status_code, 400)

    def test_visitors_may_use_it(self):
        self.assertIn("sync_reading", public.VISITOR_POSTS)
        page = self.client.get("/saved", **VISITOR).get_data(as_text=True)
        self.assertIn('id="sync-box"', page)
        self.assertNotIn('id="sync-box"', self.client.get("/saved", headers=H).get_data(as_text=True))

    def test_the_other_way_is_an_account_of_the_site_list(self):
        self.assertNotIn("sync-account", self.client.get("/saved", **VISITOR).get_data(as_text=True))  # no list, none
        under = {**VISITOR, "base_url": "http://localhost/news"}
        page = self.client.get("/saved", **under).get_data(as_text=True)
        self.assertEqual(page.count('href="/account"'), 2)  # to sign in, and for someone who has
        self.assertIn('localStorage.getItem("account")', page)  # which of the two the page shows


class ListNarrowingTests(WebTestCase):
    def titles(self, query="", cookie=None):
        if cookie is not None:
            self.client.set_cookie("newsbridge-mute", quote(json.dumps(cookie)), domain="localhost")
        page = self.client.get("/" + query, headers=H).get_data(as_text=True)
        return [t for t in ("CNA headline", "NAVER headline", "News Headline") if f">{t}<" in page], page

    def test_language_photo_order_and_period(self):
        self.assertEqual(self.titles("?lang=zh")[0], ["CNA headline"])
        self.assertEqual(self.titles("?photo=1")[0], ["CNA headline"])
        newest, page = self.titles("?sort=old")
        self.assertIn('<option value="old" selected>', page)
        self.assertIn("?sort=old", page.split('class="chips"')[1].split("</nav>")[0])  # the chips keep it
        self.assertIn('<details class="narrow" open>', page)
        # an unknown value is ignored, not an error
        self.assertEqual(self.client.get("/?days=5&lang=xx&sort=up", headers=H).status_code, 200)
        self.assertEqual(self.titles("?days=1")[0], [])  # the test articles are older than a day

    def test_muted_words_and_outlets_leave_the_list_but_not_a_search(self):
        shown, page = self.titles(cookie={"w": ["cna headline"], "s": ["NAVER NEWS"]})
        self.assertEqual(shown, ["News Headline"])
        self.assertIn("表示しない語・媒体の設定で 2 件を出していません。", page)
        self.assertIn('data-value="cna headline"', page)
        self.assertIn('value="NAVER NEWS" checked', page)
        self.assertIn("CNA headline", self.titles("?q=CNA")[0])
        self.assertIn("NAVER headline", self.titles("?source=NAVER%20NEWS")[0])
        # a broken cookie is no list at all, not an error
        self.client.set_cookie("newsbridge-mute", "%7Bnot-json", domain="localhost")
        self.assertEqual(self.client.get("/", headers=H).status_code, 200)

    def test_search_results_offer_alerts_muting_and_the_timeline(self):
        page = self.client.get("/?q=CNA", headers=H).get_data(as_text=True)
        self.assertIn('data-alert-word="CNA"', page)
        self.assertIn('data-mute-word="CNA"', page)
        self.assertIn('href="/timeline?q=CNA"', page)


class AlertAndTimelineTests(WebTestCase):
    def setUp(self):
        super().setUp()
        from contextlib import closing

        with closing(index.connect(self.db)) as db:  # the saved test pages carry no date
            db.execute("UPDATE articles SET published = '2026-12-01T0' || id || ':00:00Z'")
            db.commit()
        index.list_articles.forget()

    def test_new_articles_with_the_words(self):
        record = index.get(self.db, self.cna)
        before = "2000-01-01T00:00:00Z"
        answer = self.client.get(f"/api/alerts?since={before}&w=CNA&w=nothing-like-this", headers=H).get_json()
        self.assertEqual([a["word"] for a in answer["alerts"]], ["CNA"])
        self.assertEqual(answer["alerts"][0]["items"][0]["url"], f"/a/{self.cna}")
        later = record["published"]
        self.assertEqual(self.client.get(f"/api/alerts?since={later}&w=CNA", headers=H).get_json()["alerts"], [])
        self.assertEqual(self.client.get("/api/alerts?since=bad&w=CNA", headers=H).get_json()["alerts"], [])

    def test_the_timeline_of_a_word(self):
        page = self.client.get("/timeline?q=headline", headers=H).get_data(as_text=True)
        self.assertIn("「headline」の時系列", page)
        self.assertIn('<svg class="tl-bar"', page)
        self.assertIn(f'href="/a/{self.cna}"', page)
        self.assertEqual(self.client.get("/timeline", **VISITOR).status_code, 200)
        self.assertIn('<p class="empty">', self.client.get("/timeline?q=zzzz", headers=H).get_data(as_text=True))

    def test_the_bars_of_the_timeline_keep_the_languages_in_order_and_say_which_is_which(self):
        page = self.client.get("/timeline?q=headline", headers=H).get_data(as_text=True)
        order = [("en", "英語"), ("zh", "中国語"), ("ko", "韓国語")]
        key = re.findall(r'<li><span class="tl-swatch" data-lang="(\w+)"[^>]*></span>(\S+) <small>\d+</small>', page)
        self.assertEqual(key, [entry for entry in order if entry in key])
        self.assertGreater(len(key), 1)
        for bar in re.findall(r'<svg class="tl-bar".*?</svg>', page, re.S):
            pieces = [[lang for lang, _ in order].index(lang) for lang in re.findall(r'data-lang="(\w+)"', bar)]
            self.assertEqual(pieces, sorted(pieces))


class OfflineAndStatsTests(WebTestCase):
    def test_the_service_worker_covers_the_site_path(self):
        response = self.client.get("/sw.js", headers=H)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/javascript")
        self.assertEqual(response.headers["Cache-Control"], "no-cache")
        self.assertIn('<meta name="sw-url" content="/sw.js">', self.client.get("/", headers=H).get_data(as_text=True))
        self.assertEqual(self.client.get("/offline", **VISITOR).status_code, 200)

    def test_pages_read_ahead_are_asked_for_as_a_visitor_opens_them(self):
        """The site list's server adds the search and the text size to pages, not to what scripts read (home-page
        homepage/common.py): a page a script reads for later must ask as a navigation does, or it opens without them."""
        app = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertRegex(app, r'headers: \{ Accept: "text/html,application/xhtml\+xml" \} \};\s+fetch\(url, asked\)')
        # a link in a drawing (the front page's axis) has an object for its href, not an address
        self.assertIn('new URL(a.getAttribute("href"), location.href)', app)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_a_saved_article_is_kept_as_a_visitor_opens_it(self):
        """With its pictures and the newest version of the site's own files, under the site's path (/news)."""
        run = ["node", "-e", KEEP, str(STATIC / "sw.js")]
        got = json.loads(subprocess.run(run, capture_output=True, text=True, check=True).stdout)
        self.assertEqual(got["asked"]["/news/a/7"], "text/html,application/xhtml+xml")
        kept = {
            "nb-kept": ["/news/a/7"],
            "nb-img": ["/news/img/7/0?w=480&f=webp"],
            "nb-static": ["/news/static/style.css?v=1", "/news/static/app.js?v=2"],
        }
        self.assertEqual(got["kept"], kept)

    def test_the_reading_record_page(self):
        page = self.client.get("/reading", **VISITOR).get_data(as_text=True)
        self.assertIn('id="reading-stats"', page)
        self.assertIn("&#34;CNA&#34;", page)  # the outlets' names and languages for the bars
        article = self.client.get(f"/a/{self.cna}", headers=H).get_data(as_text=True)
        self.assertIn('data-source="CNA" data-minutes="1"', article)

    def test_pages_stand_as_a_first_visitor_sees_them_before_any_script(self):
        """What the scripts showed or took away moved everything below it, a second or two after the page had opened."""
        page = self.client.get("/reading", **VISITOR).get_data(as_text=True)
        self.assertRegex(page, r'<div id="reading-stats"[^>]* hidden>')
        self.assertRegex(page, r'<button[^>]* id="reading-stats-clear" hidden>')
        for said in ("reading-stats-empty", "local-words-empty"):
            self.assertIn(f'<p class="empty" id="{said}">', page)
        article = self.client.get(f"/a/{self.cna}", **VISITOR).get_data(as_text=True)
        self.assertIn('<button type="button" class="act" data-share-card>', article)
        self.assertIn('<button type="button" class="act" id="read-aloud" aria-pressed="false">', article)
        # 読み上げ and the text size stand where the text begins, not between the headline and the picture
        head, text = article.split('class="reading-head"')
        self.assertNotIn("data-text-size=", head)
        self.assertLess(text.index('id="read-aloud"'), text.index("data-text-size="))
        self.assertLess(text.index("data-text-size="), text.index("<p"))

    def test_the_survey_page_and_where_its_result_points(self):
        page = self.client.get("/survey", **VISITOR).get_data(as_text=True)
        self.assertIn('id="survey"', page)
        self.assertIn("survey-data.js", page)
        self.assertIn('data-home=""', page)  # on its own there is no site list to sum the results up
        under = self.client.get("/survey", environ_overrides={"SCRIPT_NAME": "/news"}, **{"headers": H})
        self.assertIn('data-home="/survey"', under.get_data(as_text=True))
        addresses = set(re.findall(r'href: "([^"]+)"', (STATIC / "survey-data.js").read_text(encoding="utf-8")))
        self.assertGreater(len(addresses), 8)
        for address in addresses:
            with self.subTest(address):
                self.assertEqual(self.client.get(address, **VISITOR).status_code, 200)


if __name__ == "__main__":
    unittest.main()
