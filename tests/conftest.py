"""Every test runs against throw-away instance files.

CLAUDE.md §5: tests must never write to the real instance/ (translation cache, settings,
secret key, index, status). Modules keep their paths as module attributes; this session
fixture points all of them at a temporary directory before any test runs, and the
test-suite-level check at the end proves nothing was created in the project's instance/.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# 試験用の記事は日付が古い（2026-10 など）ので、保存期限（library/retention.py）では消さない。
# 期限そのものは tests/test_retention.py が日数を指定して確かめる。
os.environ["NEWS_KEEP_DAYS"] = "0"


def pytest_configure(config):
    config.addinivalue_line("markers", "phrases: the pages with their places for line breaks, as a reader gets them")


@pytest.fixture(autouse=True)
def texts_as_written(request, monkeypatch):
    """The pages without the places for line breaks (web/__init__.py _between_phrases), so that a test can look for a text
    as it is written. ``@pytest.mark.phrases``: with them, as a reader gets the page."""
    if not request.node.get_closest_marker("phrases"):
        monkeypatch.setattr("newsreader.web.mark_page", lambda page, lang: page)


@pytest.fixture(scope="session", autouse=True)
def isolated_instance():
    from newsreader import paths
    from newsreader.library import index, status
    from newsreader.services import cache, settings

    instance = ROOT / "instance"
    before = sorted(p.name for p in instance.iterdir()) if instance.is_dir() else None
    tmp = Path(tempfile.mkdtemp(prefix="newsreader-tests-"))
    saved = (cache.CACHE_PATH, settings.SETTINGS_PATH, paths.SECRET_KEY_PATH, index.DEFAULT_DB_PATH, status.STATUS_PATH)
    # No test may read or write the real OS credential store, or reach a real translation
    # provider: an in-memory keyring, and a provider call that fails loudly unless a test
    # installs its own fake (the existing tests do, and restore this guard afterwards).

    from newsreader.services import translation

    vault: dict[tuple[str, str], str] = {}

    class MemoryKeyring:
        @staticmethod
        def get_password(service, name):
            return vault.get((service, name))

        @staticmethod
        def set_password(service, name, value):
            vault[(service, name)] = value

        @staticmethod
        def delete_password(service, name):
            vault.pop((service, name), None)

    def provider_guard(provider, texts, target):
        raise AssertionError("a test reached the real translation provider")

    def network_guard(url, headers, data, provider):
        raise AssertionError("a test reached the real translation provider")

    saved_keyring, saved_batch, saved_post = settings.keyring, translation._translate_batch, translation._post_json
    settings.keyring, translation._translate_batch = MemoryKeyring, provider_guard
    translation._post_json = network_guard  # the dictionary lookup calls it directly
    cache.CACHE_PATH = tmp / "translation_cache.sqlite3"
    settings.SETTINGS_PATH = tmp / "settings.json"
    saved_paths_settings = paths.SETTINGS_PATH
    paths.SETTINGS_PATH = settings.SETTINGS_PATH  # paths.articles_dir() reads the same file
    paths.SECRET_KEY_PATH = tmp / "secret_key"
    index.DEFAULT_DB_PATH = tmp / "library.sqlite3"
    status.STATUS_PATH = tmp / "status.json"
    # The views are imported with the first site made. One made here, before any test: a view first imported while a test
    # has a stand-in for a function would keep that stand-in for all the tests after it.
    from newsreader.web import create_app

    (tmp / "articles").mkdir()
    create_app(tmp / "articles", tmp / "library.sqlite3", start_background=False, secret_key=b"k" * 32)
    yield tmp
    cache.CACHE_PATH, settings.SETTINGS_PATH, paths.SECRET_KEY_PATH, index.DEFAULT_DB_PATH, status.STATUS_PATH = saved
    paths.SETTINGS_PATH = saved_paths_settings
    settings.keyring, translation._translate_batch = saved_keyring, saved_batch
    translation._post_json = saved_post
    shutil.rmtree(tmp, ignore_errors=True)
    after = sorted(p.name for p in instance.iterdir()) if instance.is_dir() else None
    assert after == before, f"tests created files in the real instance/: {after} (before: {before})"
