"""Run the app apart from this PC's own data: the tests (conftest.py) and the server with made-up news (ui/serve.py).

Nothing in here reads or writes the real ``instance/`` or the real credential store.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path


@contextmanager
def apart(tmp: Path, provider: bool = False):
    """The modules keep their paths as module attributes: all of them point into ``tmp`` until this ends. Without
    ``provider`` a text on its way to a real translation provider fails loudly (a test puts its own stand-in there);
    with it the app does what it does anywhere, and says that no key is stored."""
    from newsreader import paths
    from newsreader.library import index, status
    from newsreader.services import cache, settings, translation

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

    def guard(*_):
        raise AssertionError("a test reached the real translation provider")

    own = {
        (cache, "CACHE_PATH"): tmp / "translation_cache.sqlite3",
        (settings, "SETTINGS_PATH"): tmp / "settings.json",
        (paths, "SETTINGS_PATH"): tmp / "settings.json",  # paths.articles_dir() reads the same file
        (paths, "SECRET_KEY_PATH"): tmp / "secret_key",
        (index, "DEFAULT_DB_PATH"): tmp / "library.sqlite3",
        (status, "STATUS_PATH"): tmp / "status.json",
        (settings, "keyring"): MemoryKeyring,
    }
    if not provider:
        own |= {
            (translation, "_translate_batch"): guard,
            (translation, "_post_json"): guard,  # the dictionary lookup calls it directly
        }
    saved = {(module, name): getattr(module, name) for module, name in own}
    for (module, name), value in own.items():
        setattr(module, name, value)
    try:
        yield
    finally:
        for (module, name), value in saved.items():
            setattr(module, name, value)
