"""The translation cache mends itself, and Azure's refusals name Azure's error number."""

from __future__ import annotations

import io
import json
import sqlite3
import unittest
import urllib.error
from unittest import mock

from newsreader.services import cache
from newsreader.services import translation as ts

REAL_POST = ts._post_json  # conftest の自動 fixture が実行時に差し替える前の本物


class BrokenCacheTest(unittest.TestCase):
    def test_a_broken_file_is_replaced_and_the_cache_works_again(self):
        # VM の translation_cache.sqlite3 は先頭が "xxxxx" になっていて、何週間も保存できなかった
        cache.CACHE_PATH.write_bytes(b"xxxxxe format 3\x00" + b"\x00" * 4096)
        cache.put("t", "k", {"a": 1})
        self.assertEqual(cache.get("t", "k"), {"a": 1})
        self.assertTrue(cache.CACHE_PATH.read_bytes().startswith(b"SQLite format 3\x00"))

    def test_a_locked_cache_is_left_alone(self):
        cache.put("t", "k", 1)
        before = cache.CACHE_PATH.read_bytes()
        real = cache._open
        calls = []

        def locked():
            calls.append(1)
            raise sqlite3.OperationalError("database is locked")

        with mock.patch.object(cache, "_open", side_effect=locked):
            self.assertIsNone(cache.get("t", "k"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(cache.CACHE_PATH.read_bytes(), before)
        self.assertIs(cache._open, real)


class AzureCodeTest(unittest.TestCase):
    def refusal(self, status: int, body: bytes):
        error = urllib.error.HTTPError("https://x", status, "no", {}, io.BytesIO(body))
        with mock.patch.object(ts.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(ts.TranslationError) as caught:
                REAL_POST("https://x", {}, b"[]", "azure")
        return str(caught.exception)

    def test_the_number_is_shown_but_not_the_message(self):
        text = self.refusal(401, json.dumps({"error": {"code": 401000, "message": "subscription abc"}}).encode())
        self.assertIn("401000", text)
        self.assertNotIn("subscription", text)

    def test_an_unreadable_body_still_gives_the_plain_message(self):
        self.assertIn("APIキー", self.refusal(401, b"<html>"))


if __name__ == "__main__":
    unittest.main()
