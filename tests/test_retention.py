"""保存データの期限（library/retention.py）と、写真の縮小版（services/images.variant）。"""

import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_extractor import CNA, NORMAL

from newsreader.collect import autofetch
from newsreader.library import index, reading, retention
from newsreader.services import cache
from newsreader.services import images as image_service

DAY = 86400


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "articles"
        (self.root / "BBC").mkdir(parents=True)
        (self.root / "CNA").mkdir(parents=True)
        self.now = time.time()
        self.old = self.root / "BBC" / "old.html"
        self.new = self.root / "BBC" / "new.html"
        self.kept = self.root / "CNA" / "kept.html"
        for path, data, age in [(self.old, NORMAL, 20), (self.new, NORMAL, 2), (self.kept, CNA, 20)]:
            path.write_bytes(data)
            os.utime(path, (self.now - age * DAY, self.now - age * DAY))
        media = self.root / "BBC" / "old_media"
        media.mkdir()
        (media / "a.jpg").write_bytes(b"x" * 1000)
        orphan = self.root / "CNA" / "gone_media"
        orphan.mkdir()
        (orphan / "b.jpg").write_bytes(b"y" * 10)
        self.db = self.tmp / "library.sqlite3"
        self.reader = reading.path_for(self.db)
        reading.set_saved(self.reader, {"source": "CNA", "filename": "kept.html", "title": "t"}, True)
        self.cache_path = cache.CACHE_PATH
        cache.CACHE_PATH = self.tmp / "cache.sqlite3"
        self.env = mock.patch.dict(os.environ, {"NEWS_KEEP_DAYS": "14", "NEWS_SAVED_DAYS": "30"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cache.CACHE_PATH = self.cache_path
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_old_articles_and_their_images_go_saved_ones_stay(self):
        result = retention.sweep(self.root, self.db, now=self.now)
        self.assertFalse(self.old.exists())
        self.assertFalse((self.root / "BBC" / "old_media").exists())
        self.assertFalse((self.root / "CNA" / "gone_media").exists())
        self.assertTrue(self.new.exists())
        self.assertTrue(self.kept.exists(), "a saved article is kept while the save lasts")
        self.assertEqual(result["articles"], 1)
        self.assertGreaterEqual(result["bytes"], len(NORMAL) + 1000)
        index.sync(self.root, self.db, force=True)
        with index.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM articles").fetchone()[0], 2)

    def test_compact_shrinks_the_index_after_many_rows_go(self):
        for n in range(300):
            (self.root / "BBC" / f"x{n}.html").write_bytes(NORMAL.replace(b"News Headline", b"Headline %d" % n))
        index.sync(self.root, self.db, force=True)
        for n in range(300):
            (self.root / "BBC" / f"x{n}.html").unlink()
        index.sync(self.root, self.db, force=True)
        before = self.db.stat().st_size
        self.assertTrue(retention.compact(self.db))
        self.assertLess(self.db.stat().st_size, before)
        self.assertFalse(retention.compact(self.db), "nothing left to free")

    def test_saves_and_reads_expire_after_saved_days_and_words_stay(self):
        reading.add_word(self.reader, "word", "ja", "語", "", None)
        later = self.now + 31 * DAY
        result = retention.sweep(self.root, self.db, now=later)
        self.assertEqual(result["saves"], 1)
        self.assertEqual(reading.saved(self.reader), [])
        self.assertFalse(self.kept.exists(), "once the save has expired the article goes too")
        self.assertEqual(len(reading.words(self.reader)), 1)

    def test_old_cache_rows_expire(self):
        cache.put("translation", "a", "x")
        self.assertEqual(cache.get("translation", "a"), "x")
        retention.sweep(self.root, self.db, now=self.now + 31 * DAY)
        self.assertIsNone(cache.get("translation", "a"))

    def test_zero_days_keeps_everything(self):
        with mock.patch.dict(os.environ, {"NEWS_KEEP_DAYS": "0", "NEWS_SAVED_DAYS": "0"}):
            result = retention.sweep(self.root, self.db, now=self.now + 400 * DAY)
        self.assertEqual(result["articles"], 0)
        self.assertTrue(self.old.exists())
        self.assertEqual(len(reading.saved(self.reader)), 1)

    def test_symlinked_media_folder_is_not_followed(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "keep.jpg").write_bytes(b"z")
        try:
            (self.root / "BBC" / "x_media").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks not available")
        retention.sweep(self.root, self.db, now=self.now)
        self.assertTrue((outside / "keep.jpg").exists())

    def test_collector_does_not_save_articles_older_than_the_keep_period(self):
        stamp = lambda days: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * DAY))  # noqa: E731
        self.assertTrue(autofetch._too_old(stamp(20)))
        self.assertFalse(autofetch._too_old(stamp(1)))
        self.assertFalse(autofetch._too_old(""))


class VariantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def picture(self, width, height, name="p.jpg"):
        from PIL import Image

        buffer = io.BytesIO()
        noise = Image.effect_noise((width, height), 60).convert("RGB")
        noise.save(buffer, "JPEG", quality=92)
        path = self.tmp / name
        path.write_bytes(buffer.getvalue())
        return path

    def test_large_photo_becomes_a_small_webp_once(self):
        from PIL import Image

        original = self.picture(1800, 1200)
        small = image_service.variant(original, "s")
        self.assertEqual(small.suffix, ".webp")
        self.assertLess(small.stat().st_size, original.stat().st_size / 3)
        with Image.open(small) as image:
            self.assertEqual(image.size[0], 480)
        mtime = small.stat().st_mtime_ns
        self.assertEqual(image_service.variant(original, "s"), small)
        self.assertEqual(small.stat().st_mtime_ns, mtime, "made only once")
        self.assertEqual(image_service.find_cached(self.tmp, "p"), original, "the cache lookup ignores variants")

    def test_a_moving_picture_stands_still_in_the_lists(self):
        from PIL import Image

        frames = [Image.effect_noise((480, 270), 60).convert("P") for _ in range(4)]
        original = self.tmp / "moving.gif"
        frames[0].save(original, save_all=True, append_images=frames[1:], duration=100, loop=0)
        still = image_service.variant(original, "s")
        self.assertEqual(still.suffix, ".webp")
        self.assertLess(still.stat().st_size, original.stat().st_size / 4)
        with Image.open(still) as image:
            self.assertFalse(getattr(image, "is_animated", False))
        self.assertEqual(image_service.variant(original, "m"), original, "and moves in its article")

    def test_unknown_size_and_broken_files_fall_back_to_the_original(self):
        original = self.picture(100, 80)
        self.assertEqual(image_service.variant(original, ""), original)
        gif = self.tmp / "a.gif"
        gif.write_bytes(b"GIF89a....")
        self.assertEqual(image_service.variant(gif, "s"), gif)
        broken = self.tmp / "b.jpg"
        broken.write_bytes(b"\xff\xd8\xffnot really")
        self.assertEqual(image_service.variant(broken, "s"), broken)


if __name__ == "__main__":
    unittest.main()
