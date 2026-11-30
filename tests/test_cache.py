import shutil
import tempfile
import unittest
from pathlib import Path

from newsreader.services import cache


class BrokenCacheTests(unittest.TestCase):
    """壊れた翻訳キャッシュは横へ退けて作り直す（黙って毎回失敗し続けない）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = cache.CACHE_PATH
        cache.CACHE_PATH = self.tmp / "translation_cache.sqlite3"

    def tearDown(self):
        cache.CACHE_PATH = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_broken_file_is_set_aside_and_cache_works_again(self):
        # 2026-11 に VM で見つかった形: 先頭 5 バイトが書き換わった SQLite
        cache.CACHE_PATH.write_bytes(b"xxxxxe format 3\x00" + b"\x00" * 4096)
        cache.put("t", "k", {"v": 1})
        self.assertEqual(cache.get("t", "k"), {"v": 1})
        self.assertEqual(len(list(self.tmp.glob("translation_cache.broken-*"))), 1)

    def test_healthy_and_empty_files_are_kept(self):
        cache.put("t", "k", "a")
        cache.put("t", "k2", "b")
        self.assertEqual(cache.get("t", "k"), "a")
        cache.CACHE_PATH.unlink()
        cache.CACHE_PATH.touch()
        cache.put("t", "k", "c")
        self.assertEqual(cache.get("t", "k"), "c")
        self.assertEqual(list(self.tmp.glob("*.broken-*")), [])


if __name__ == "__main__":
    unittest.main()
