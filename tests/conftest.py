"""Every test runs against throw-away instance files.

Tests must never write to the real instance/ (translation cache, settings, secret key, index,
status) nor reach the real credential store or a translation provider: the session fixture sets
the app apart from all of them (apart.py) before any test runs, and the check at the end proves
that nothing was created in the project's instance/.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from apart import apart

# 試験用の記事は日付が古い（2026-10 など）ので、保存期限（library/retention.py）では消さない。
# 期限そのものは tests/test_retention.py が日数を指定して確かめる。
os.environ["NEWS_KEEP_DAYS"] = "0"
# A test that starts the server's own threads would fetch the site's real translated headlines from GitHub, and the tests
# after it would find them kept.
os.environ["NEWS_HEADLINES_URL"] = ""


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
    instance = ROOT / "instance"
    before = sorted(p.name for p in instance.iterdir()) if instance.is_dir() else None
    tmp = Path(tempfile.mkdtemp(prefix="newsreader-tests-"))
    with apart(tmp):
        # The views are imported with the first site made. One made here, before any test: a view first imported while a
        # test has a stand-in for a function would keep that stand-in for all the tests after it.
        from newsreader.web import create_app

        (tmp / "articles").mkdir()
        create_app(tmp / "articles", tmp / "library.sqlite3", start_background=False, secret_key=b"k" * 32)
        yield tmp
    shutil.rmtree(tmp, ignore_errors=True)
    after = sorted(p.name for p in instance.iterdir()) if instance.is_dir() else None
    assert after == before, f"tests created files in the real instance/: {after} (before: {before})"
