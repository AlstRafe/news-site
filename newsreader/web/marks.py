"""A headline with what only its outlet says marked: the front page's lead story and 「言葉の違い」 of a group.

What to mark comes from ``library/wording.py``, as places in the text. The lines of a marked headline break where
those of the headline without marks do (cut on its own, a piece says nothing of the words beside it:
「致死性ド / ローン攻撃を」).
"""

from __future__ import annotations

from itertools import groupby
from operator import itemgetter

from markupsafe import Markup, escape

from newsreader import i18n
from newsreader.phrases import chunks


def phrases(text: str, own: list[tuple[int, int]]) -> list[list[tuple[str, bool]]]:
    """The phrases of ``text``, between which its lines break, each as ``[(piece, whether it is marked), …]``."""
    inside = {place for start, end in own for place in range(start, end)}
    out, at = [], 0
    for phrase in chunks(text, i18n.current()):
        flags = []
        for char in phrase:
            flags.append(at in inside)
            at += char != "\u2060"  # put in by the phrase rules, to hold two characters together
        pieces = groupby(zip(phrase, flags), key=itemgetter(1))
        out.append([("".join(char for char, _ in piece), marked) for marked, piece in pieces])
    return out


def markup(text: str, own: list[tuple[int, int]]) -> Markup:
    """``text`` with each stretch of ``own`` in one <mark> and <wbr> between its phrases."""
    out, is_open = "", False
    for i, phrase in enumerate(phrases(text, own)):
        for j, (piece, marked) in enumerate(phrase):
            out += "</mark>" if is_open and not marked else ""
            out += "<wbr>" if i and not j else ""
            out += "<mark>" if marked and not is_open else ""
            out += str(escape(piece))
            is_open = marked
    return Markup(out + ("</mark>" if is_open else ""))
