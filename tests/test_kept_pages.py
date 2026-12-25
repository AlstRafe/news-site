"""The list pages are made once and used again (web/kept.py): the same page for everyone it is right for, for nobody else,
and for no longer than what it is made of stays as it was."""

import json
import re
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import pytest
from flask import template_rendered

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_stories import NOBEL_ZH, NOBEL_ZH_EN, FakeTranslator, StoryTestCase, bbc

from newsreader.library import index, reading, status
from newsreader.services import cache, settings
from newsreader.web import create_app, front_view, kept, open_pages, pages, public, zones

HOST = "news.example"
PATHS = ("/", "/stories", "/digest", "/timeline", "/outlets", "/map")
TOKEN = re.compile(r'<meta name="csrf-token" content="([^"]+)">')


class KeptPagesTests(StoryTestCase):
    def setUp(self):
        super().setUp()
        self.refresh(FakeTranslator({NOBEL_ZH: NOBEL_ZH_EN}))
        self.app = create_app(library_root=self.root, db_path=self.db, start_background=False, mount="/news")
        cache.has("title")  # its file is there from the start
        self.keep()
        self.made: list[str] = []
        template_rendered.connect(self._note, self.app)

    def tearDown(self):
        template_rendered.disconnect(self._note, self.app)
        super().tearDown()

    def _note(self, _app, template, **_):
        if not template.name.startswith("_"):
            self.made.append(template.name)

    def keep(self):
        self.app.extensions[kept.EXTENSION] = kept.Pages()

    def reader(self, owner=False, lang="ja", **choices):
        client = self.app.test_client()
        client.set_cookie("lang", lang, domain=HOST)
        for name, value in choices.items():
            client.set_cookie("newsbridge-" + name, quote(value, safe="/"), domain=HOST)
        client.owner = owner
        return client

    def get(self, client, path="/", host=HOST, **environ):
        environ |= {public.HOST_OWNER_KEY if client.owner else public.HOST_VISITOR_KEY: True}
        answer = client.get(path, base_url=f"https://{host}/news", environ_overrides=environ)
        self.assertEqual(answer.status_code, 200)
        return answer.get_data(as_text=True)

    def assertMade(self, times: int, client, path="/", **options) -> str:
        before = len(self.made)
        page = self.get(client, path, **options)
        self.assertEqual(len(self.made) - before, times, path)
        return page

    # ---- the same page ----

    @pytest.mark.phrases
    def test_a_kept_page_is_the_page_made_now(self):
        for owner in (False, True):
            for lang in ("ja", "ko", "en-GB", "zh-TW"):
                for path in PATHS:
                    with self.subTest(path=path, lang=lang, owner=owner), mock.patch.object(zones, "clock", str.lower):
                        self.app.extensions.pop(kept.EXTENSION)
                        client = self.reader(owner, lang)
                        now = self.get(client, path)
                        self.keep()
                        self.get(self.reader(owner, lang), path)  # somebody else had it made
                        self.assertEqual(self.assertMade(0, client, path), now)

    def test_everyone_has_a_token_of_their_own(self):
        tokens = set()
        for client in (self.reader(), self.reader(), self.reader()):
            token = TOKEN.search(self.get(client)).group(1)
            with client.session_transaction(base_url=f"https://{HOST}/news") as session:
                self.assertEqual(session["csrf"], token)
            self.assertEqual(TOKEN.search(self.get(client)).group(1), token)
            tokens.add(token)
        self.assertEqual((len(tokens), self.made), (3, ["index.html"]))

    def test_what_moves_by_the_minute_is_said_anew(self):
        owner = self.reader(owner=True)
        status.update("collector", {"finished": "2026-12-25T05:00:00Z", "ok": True}, path=self.status)
        self.get(owner), self.get(owner, "/stories")
        with (
            mock.patch.object(zones, "clock", lambda zone: "12:34"),
            mock.patch.object(status, "minutes_since", lambda iso: 7),
        ):
            page = self.assertMade(0, owner)
            self.assertEqual(re.findall(r'<time data-zone="[^"]+">([^<]*)', page), ["12:34"] * len(zones.CITIES))
            self.assertRegex(page, r'<a class="status-badge tone-ok"[^>]*>取得 7 分前</a>')
            self.assertIn(">7 分前</time>に集計", self.assertMade(0, owner, "/stories"))

    def test_a_page_opened_ahead_is_right_under_the_sites_own_name(self):
        with mock.patch("newsreader.web.time.sleep"):
            open_pages(self.app)
        page = self.assertMade(0, self.reader(zone="Asia/Tokyo"))
        self.assertIn(f'<meta property="og:url" content="https://{HOST}/news/">', page)
        self.assertIn(f'<meta property="og:image" content="https://{HOST}/news/static/', page)
        self.assertNotIn("127.0.0.1", page)
        self.assertIn('href="/news/stories"', page)
        self.assertMade(0, self.reader(owner=True))
        self.assertMade(0, self.reader(lang="ko"))

    def test_a_visitor_gets_the_page_from_before_while_a_collection_is_at_work(self):
        """Its steps change what the pages are made of one after the other; the server makes them again at the end."""
        visitor, owner = self.reader(), self.reader(owner=True)
        before = self.get(visitor)
        self.get(owner)
        status.update("collector", {"working": True, "started": status.now_iso()}, path=self.status)
        self.write("BBC", "new.html", bbc("Storm closes the harbour", "2026-10-19T03:00:00Z"))
        index.sync(self.root, self.db, force=True)
        self.assertEqual(self.assertMade(0, visitor), before)
        self.assertIn("Storm closes the harbour", self.assertMade(1, owner))
        since = "/api/version?since=2026-10-01T00:00:00Z"
        self.assertEqual(json.loads(self.get(visitor, since))["fresh"], 0)
        self.assertMade(1, self.reader(topics='["Nobel"]'))  # nothing of theirs is kept: made as ever
        status.update("collector", {"working": False}, path=self.status)
        self.assertIn("Storm closes the harbour", self.assertMade(1, visitor))
        self.assertGreater(json.loads(self.get(visitor, since))["fresh"], 0)

    # ---- only for whom it is right ----

    def test_readers_who_see_something_else_have_pages_of_their_own(self):
        seen = {}
        for who, client in {
            "visitor": self.reader(),
            "owner": self.reader(owner=True),
            "ko": self.reader(lang="ko"),
            "London": self.reader(zone="Europe/London"),
            "mutes": self.reader(mute='{"w": ["Nobel"], "s": []}'),
            "sections": self.reader(sections='["tech"]'),
            "topics": self.reader(topics='["Nobel"]'),
        }.items():
            seen[who] = TOKEN.sub("", self.assertMade(1, client))
            self.assertEqual(TOKEN.sub("", self.assertMade(0, client)), seen[who])
        self.assertEqual(len(set(seen.values())), len(seen))

    def test_every_cookie_and_header_a_page_is_made_from_is_known(self):
        for name in (pages.MUTE_COOKIE, pages.VISITOR_TOPICS_COOKIE, front_view.SECTIONS_COOKIE, zones.COOKIE):
            self.assertTrue(name.startswith(kept.CHOICES))
        code = "".join(path.read_text(encoding="utf-8") for path in Path(kept.__file__).parent.glob("*.py"))
        code += "".join(path.read_text(encoding="utf-8") for path in Path(self.app.template_folder).glob("*.html"))
        self.assertEqual(
            set(re.findall(r"request\.cookies(?:\.get\(([\w.]+))?", code)),
            {"MUTE_COOKIE", "VISITOR_TOPICS_COOKIE", "SECTIONS_COOKIE", "COOKIE", "i18n.COOKIE", ""},  # "": kept.py
        )
        self.assertEqual(
            set(re.findall(r"request\.headers(?:\.get\(\"([\w-]+))?", code)),
            {"Accept-Language", "Authorization", "Sec-Fetch-Site", "X-CSRF-Token"},
        )

    def test_a_search_or_a_narrowed_list_is_made_every_time(self):
        reader = self.reader()
        for path in ("/?q=Nobel", "/?source=BBC", "/stories?scope=all", "/digest?hours=48"):
            self.assertMade(1, reader, path)
            self.assertMade(1, reader, path)

    def test_nothing_is_kept_without_the_background_threads(self):
        self.assertNotIn(kept.EXTENSION, create_app(self.root, self.db, start_background=False).extensions)

    # ---- for as long as it is right ----

    def test_a_change_makes_the_page_again(self):
        def article():
            self.write("BBC", "new.html", bbc("A late headline", "2026-10-13T14:00:00Z"))
            index.sync(self.root, self.db, force=True)

        first = self.id_of("BBC", "a.html")
        for what, change, owner, visitor in (
            ("an article", article, 1, 1),
            ("a translation", lambda: cache.put("title", "x", "y"), 1, 1),
            ("the groups", lambda: status.update("stories", {"pending": 3}, path=self.status), 1, 1),
            ("a setting", lambda: settings.save_topic("Nobel", True), 1, 1),
            ("an error", lambda: index._set_state(self.db, error="記事フォルダがありません"), 1, 1),
            ("what the owner read", lambda: self._read(first), 1, 0),
            ("nothing", lambda: None, 0, 0),
        ):
            with self.subTest(what=what):
                readers = self.reader(owner=True), self.reader()
                for reader in readers:
                    self.get(reader)
                    self.assertMade(0, reader)
                change()
                self.assertMade(owner, readers[0])
                self.assertMade(visitor, readers[1])
        self.assertIn("A late headline", self.get(readers[1]))
        index._state.clear()
        settings.save_topic("Nobel", False)

    def _read(self, article: int) -> None:
        reading.mark_read(reading.path_for(self.db), index.get(self.db, article))

    def test_a_new_day_and_half_an_hour_make_it_again(self):
        reader = self.reader()
        self.get(reader)
        with mock.patch.object(kept, "KEEP_SECONDS", 0.0):
            self.assertMade(1, reader)
        with mock.patch.object(zones, "local", lambda moment: moment.replace(year=2030)):
            self.assertMade(1, reader)

    def test_a_page_opened_ahead_is_made_again_at_half_its_time(self):
        reader = self.reader()
        self.get(reader)
        page = next(iter(self.app.extensions[kept.EXTENSION]._kept.values()))
        page.since -= kept.KEEP_SECONDS * 0.6
        self.assertMade(0, reader)
        self.assertMade(1, reader, **{kept.RENEW: True})
        self.assertMade(0, reader, **{kept.RENEW: True})

    def test_a_change_while_the_page_is_made_is_not_missed(self):
        build = front_view.build

        def changing(*args):
            cache.put("title", "x", "y")
            return build(*args)

        with mock.patch.object(front_view, "build", changing):
            self.assertMade(1, self.reader())
        self.assertMade(1, self.reader())
        self.assertMade(0, self.reader())

    # ---- many at once ----

    def test_those_who_ask_while_it_is_made_wait_for_it(self):
        build, started = front_view.build, threading.Barrier(5)

        def slowly(*args):
            threading.Event().wait(0.2)
            return build(*args)

        def ask():
            started.wait()
            self.get(self.reader())

        with mock.patch.object(front_view, "build", slowly):
            threads = [threading.Thread(target=ask) for _ in range(5)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(self.made, ["index.html"])
        self.assertEqual(self.app.extensions[kept.EXTENSION]._making, {})

    def test_the_pages_of_many_readers_do_not_pile_up(self):
        with mock.patch.object(kept, "MOST", 3):
            for n in range(5):
                self.get(self.reader(mute='{"w": ["word %d"]}' % n))
        self.assertEqual(len(self.app.extensions[kept.EXTENSION]._kept), 3)

    def test_an_error_is_not_kept(self):
        reader = self.reader()
        with mock.patch.object(front_view, "build", side_effect=RuntimeError):
            answer = reader.get("/", base_url=f"https://{HOST}/news", environ_overrides={public.HOST_VISITOR_KEY: True})
        self.assertEqual(answer.status_code, 500)
        self.assertMade(1, reader)


class IndexingTests(StoryTestCase):
    def test_the_page_of_a_library_being_read_is_not_kept(self):
        app = create_app(library_root=self.root, db_path=self.tmp / "empty.sqlite3", start_background=False)
        app.extensions[kept.EXTENSION] = kept.Pages()
        index._set_state(self.tmp / "empty.sqlite3", running=True, progress=[1, 4])
        page = app.test_client().get("/", headers={"Host": "127.0.0.1"}).get_data(as_text=True)
        self.assertIn('http-equiv="refresh"', page)
        self.assertFalse(app.extensions[kept.EXTENSION]._kept)


if __name__ == "__main__":
    unittest.main()
