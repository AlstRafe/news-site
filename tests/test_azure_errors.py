"""Azure's refusals name Azure's error number, never its message."""

from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest import mock

from newsreader.services import translation as ts

REAL_POST = ts._post_json  # conftest の自動 fixture が実行時に差し替える前の本物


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
