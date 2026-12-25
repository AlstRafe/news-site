"""Japanese output of the translation engine, made to read like one written article.

Azure Translator translates each sentence on its own, so a Japanese article comes back mixing
the newspaper style (〜した、〜である) with the polite one (〜しました、〜です), sometimes in the
same paragraph, with Western spaces after 。 and half-width brackets and quotes around Japanese.
``polish`` puts it into the newspaper style a Japanese reader expects from news, and fixes the
typography. What people are quoted as saying (inside 「」 and 『』) is left as they said it.

The style change needs a morphological analyser (Janome, pure Python): ``ませんでした`` is
``なかった``, ``書きました`` is ``書いた`` but ``起きました`` is ``起きた``. Without it only the
typography is fixed. Every function returns its input unchanged when unsure.
"""

from __future__ import annotations

import functools
import itertools
import re
import threading

from newsreader import phrases

#: Japanese letters and the punctuation that sits flush against them.
_JA = "々〆〇぀-ヿ㐀-䶿一-鿿豈-﫿、。「-』（）！？・"
_SPACE_BETWEEN = re.compile(rf"(?<=[{_JA}])[ 　\t]+(?=[{_JA}])")
_SPACE_AFTER_PUNCT = re.compile(r"(?<=[、。，！？」』）])[ 　\t]+")
_SPACE_ASCII_JA = re.compile(rf"(?<=[A-Za-z0-9%])[ \t]+(?=[{_JA}])|(?<=[{_JA}])[ \t]+(?=[A-Za-z0-9])")
_HAS_JA = re.compile(r"[぀-ヿ㐀-鿿]")
_PARENS = re.compile(r"\(([^()]*)\)")
_QUOTES = re.compile(r"\"([^\"\n]+)\"|“([^“”\n]+)”")
_COMMA = re.compile(rf"(?<=[{_JA}]),\s*(?=[{_JA}])")
_WIDE_ALNUM = str.maketrans(
    {chr(c): chr(c - 0xFEE0) for c in [*range(0xFF10, 0xFF1A), *range(0xFF21, 0xFF3B), *range(0xFF41, 0xFF5B)]}
)
#: Polite forms a sentence may still contain; nothing to do for the analyser without them.
_POLITE = re.compile("ま[すしせ]|で[すし]")


def typography(text: str) -> str:
    """Spacing, brackets and quotes as Japanese is printed."""
    if not _HAS_JA.search(text):
        return text
    text = text.translate(_WIDE_ALNUM)
    text = _PARENS.sub(lambda m: f"（{m.group(1)}）" if _HAS_JA.search(m.group(1)) else m.group(0), text)
    text = _QUOTES.sub(
        lambda m: f"「{m.group(1) or m.group(2)}」" if _HAS_JA.search(m.group(1) or m.group(2)) else m.group(0), text
    )
    text = _COMMA.sub("、", text)
    text = _SPACE_AFTER_PUNCT.sub("", text)
    text = _SPACE_BETWEEN.sub("", text)
    return _SPACE_ASCII_JA.sub("", text)


# ---- 文体（です・ます → だ・である） -------------------------------------------------

_tokenizer = None
_tokenizer_lock = threading.Lock()
_UNAVAILABLE = object()


def _analyser():
    global _tokenizer
    if _tokenizer is None:
        with _tokenizer_lock:
            if _tokenizer is None:
                try:
                    from janome.tokenizer import Tokenizer

                    _tokenizer = Tokenizer()
                except Exception:  # not installed / broken: typography only
                    _tokenizer = _UNAVAILABLE
    return None if _tokenizer is _UNAVAILABLE else _tokenizer


#: Godan verbs: the vowel row a dictionary form's last kana moves to before ない.
_A_ROW = dict(zip("くぐすつぬぶむるう", "かがさたなばまらわ"))


def _past(token) -> str | None:
    """``書き`` (連用形 before ました) -> ``書いた``; None when the verb is not understood."""
    kind, base, surface = token.infl_type, token.base_form, token.surface
    if kind.startswith(("一段", "サ変", "カ変")):
        return surface + "た"
    if not kind.startswith("五段") or len(base) < 1:
        return None
    stem = base[:-1]
    if "カ行促音便" in kind:
        return stem + "った"
    if "カ行イ音便" in kind:
        return stem + "いた"
    if "ガ行" in kind:
        return stem + "いだ"
    if "サ行" in kind:
        return stem + "した"
    if "ワ行ウ音便" in kind:
        return stem + "うた"
    if any(row in kind for row in ("タ行", "ラ行", "ワ行")):
        return stem + "った"
    if any(row in kind for row in ("ナ行", "バ行", "マ行")):
        return stem + "んだ"
    return None


def _negative(token) -> str | None:
    """``行き`` (連用形 before ません) -> ``行かない``; ``あり`` -> ``ない``."""
    kind, base, surface = token.infl_type, token.base_form, token.surface
    if base == "ある":
        return "ない"
    if kind.startswith("一段") or kind.startswith("サ変・−ズル"):
        return surface + "ない"
    if kind.startswith("サ変"):
        return surface[:-1] + "しない" if surface.endswith("し") else None
    if kind.startswith("カ変"):
        return ("来" if surface == "来" else "こ") + "ない"
    if kind.startswith("五段") and base and base[-1] in _A_ROW:
        return base[:-1] + _A_ROW[base[-1]] + "ない"
    return None


def _plain(token, before) -> str | None:
    """``し`` (連用形 before ます) -> ``する``; ``おり`` after て -> ``いる``."""
    base = token.base_form
    if base in ("*", "") or token.infl_type == "*":
        return None
    if base == "おる" and before is not None and before.surface in ("て", "で"):
        return "いる"
    return base


def _is(token, pos: str, kind: str = "", surface: str = "") -> bool:
    return (
        token is not None
        and token.part_of_speech.startswith(pos)
        and token.infl_type.startswith(kind)
        and (not surface or token.surface == surface)
    )


def _restyle(tokens: list, depth: int) -> tuple[str, int]:
    """Tokens of one sentence in the plain style; returns the text and the quote depth after it."""
    out: list[str] = []
    i, n = 0, len(tokens)
    at = lambda k: tokens[k] if 0 <= k < n else None
    while i < n:
        token = tokens[i]
        nxt, nxt2, nxt3, nxt4 = at(i + 1), at(i + 2), at(i + 3), at(i + 4)
        if depth == 0 and token.infl_form.startswith("連用") and _is(nxt, "助動詞", "特殊・マス"):
            before = at(i - 1)
            if nxt.surface == "ます":
                plain = _plain(token, before)
                if plain:
                    out.append(plain)
                    i += 2
                    continue
            elif nxt.surface == "まし" and _is(nxt2, "助動詞", "特殊・タ"):
                if token.base_form == "おる" and before is not None and before.surface in ("て", "で"):
                    out.append("いた")
                    i += 3
                    continue
                past = _past(token)
                if past:
                    out.append(past)
                    i += 3
                    continue
            elif nxt.surface == "ませ" and _is(nxt2, "助動詞", surface="ん"):
                negative = _negative(token)
                if negative:
                    if _is(nxt3, "助動詞", "特殊・デス", "でし") and _is(nxt4, "助動詞", "特殊・タ"):
                        out.append(negative[:-1] + "かった")
                        i += 5
                    else:
                        out.append(negative)
                        i += 3
                    continue
        if depth == 0 and _is(token, "助動詞", "特殊・デス"):
            before = at(i - 1)
            after_adjective = before is not None and (
                before.part_of_speech.startswith("形容詞")
                or (before.part_of_speech.startswith("助動詞") and before.base_form in ("ない", "たい", "らしい", "た"))
            )
            if token.surface == "です":
                if after_adjective or _is(nxt, "助詞", surface="か"):
                    i += 1
                else:
                    out.append("だ")
                    i += 1
                continue
            if (
                token.surface == "でし"
                and _is(nxt, "助動詞", "特殊・タ")
                and not after_adjective
                and not _is(before, "助動詞", surface="ん")
            ):
                out.append("だった")
                i += 2
                continue
            if token.surface == "でしょ" and _is(nxt, "助動詞", surface="う"):
                out.append("だろう")
                i += 2
                continue
        for char in token.surface:
            if char in "「『":
                depth += 1
            elif char in "」』" and depth:
                depth -= 1
        out.append(token.surface)
        i += 1
    return "".join(out), depth


def _depth_after(text: str, depth: int) -> int:
    for char in text:
        if char in "「『":
            depth += 1
        elif char in "」』" and depth:
            depth -= 1
    return depth


def polish_pieces(pieces: list[str], analysed: bool = True) -> list[str]:
    """Polish consecutive sentences of one text; each output piece renders the same input piece.
    ``analysed=False``: the typography only."""
    out = [typography(piece) for piece in pieces]
    # Spaces at the joins between sentences, where each piece alone cannot see its neighbour.
    for k in range(1, len(out)):
        if out[k - 1].rstrip(" 　\t")[-1:] and re.match(rf"[{_JA}]", out[k - 1].rstrip(" 　\t")[-1]):
            if re.match(rf"[ 　\t]+[{_JA}]", out[k]):
                out[k] = out[k].lstrip(" 　\t")
            elif out[k][:1] and re.match(rf"[{_JA}]", out[k][0]):
                out[k - 1] = out[k - 1].rstrip(" 　\t")
    analyser = _analyser() if analysed and any(_POLITE.search(piece) for piece in out) else None
    if analyser is None:
        return out
    depth = 0
    for k, piece in enumerate(out):
        if not _POLITE.search(piece):
            depth = _depth_after(piece, depth)
            continue
        try:
            tokens = list(analyser.tokenize(piece))
        except Exception:  # leave the sentence as it came
            depth = _depth_after(piece, depth)
            continue
        if "".join(token.surface for token in tokens) != piece:
            depth = _depth_after(piece, depth)
            continue
        out[k], depth = _restyle(tokens, depth)
    return out


def polish(text: str) -> str:
    return "".join(polish_pieces([text])) if text else text


# ---- 長い文節の中の言葉（「半導体|輸出|規制|法案を」） -------------------------------

_KANJI = re.compile("[\u3400-\u4dbf\u4e00-\u9fff々]")
#: Countries in one character, which go with the word after them (「2028年|米大統領選」「対北|制裁」).
_COUNTRIES = set("米韓中日英独仏露台印豪北")


def long_phrases(text: str) -> list[str]:
    """The phrases of a Japanese headline too long for a narrow column, with ``|`` between their words
    (``phrases.learn``)."""
    held, spans = phrases.long_phrases(text)
    starts = _word_starts(held) if spans and "|" not in held else set()
    out = []
    for a, b, places in spans if starts else ():
        edges = [a, *(i for i in places if i in starts), b]
        out.append("|".join(held[i:j] for i, j in itertools.pairwise(edges)))
    return out


def _word_starts(text: str) -> set[int]:
    """Where a word begins that can begin a line. What cannot stand alone goes with its neighbour: a particle or an
    ending, a prefix, a suffix, a given name, a unit, a single character (「米中|首脳」「台湾株|急落」)."""
    analyser = _analyser()
    # NBSP and word joiners: spaces to the dictionary
    tokens = list(analyser.tokenize(re.sub("[\u00a0\u2060]", " ", text))) if analyser else []
    if sum(len(token.surface) for token in tokens) != len(text):
        return set()
    starts, at = set(), 0
    before, kind_before, leads = "", [""] * 4, False
    for token in tokens:
        word, kind = token.surface, token.part_of_speech.split(",")
        after_kanji = _KANJI.match(before[-1:]) and kind_before[2] != "助数詞"
        if word == "米" and not after_kanji:  # America, not rice (「備蓄米」), though the dictionary takes it for that
            kind = ["名詞", "固有名詞", "地域", "国"]
        held = (
            leads  # a single character stands before it that goes with it
            or kind[1] in ("接尾", "非自立")
            or ("\u3041" <= word[0] <= "\u309f" and kind[0] not in ("副詞", "接続詞", "連体詞"))
            or not (word[0].isalnum() or word[0] in phrases.OPENING)
            or kind_before[0] == "接頭詞"
            or kind_before[1] in ("数", "接続詞的")
            or (kind_before[3] == "姓" and kind[3] == "名")
            or (word in _COUNTRIES and before and set(before) <= _COUNTRIES)  # 「日米韓|首脳」
        )
        leads = False
        if not held and len(word) == 1 and _KANJI.match(word):
            # 「反発で|株急騰」「職員|約千人」, but 「台湾株|急騰」
            leads = word in _COUNTRIES or kind[0] == "接頭詞" or kind[1] == "接続詞的" or not after_kanji
            held = not leads
        if not held:
            starts.add(at)
        at += len(word)
        before, kind_before = word, kind
    return starts


# ---- 見出しの切れ目（「前半　後半」） -------------------------------------------------

_GAP = re.compile(r"(?<=\S)[ \t\u3000]+(?=\S)")
_WIDE = re.compile(r"[々〆〇ぁ-ヿ㐀-䶿一-鿿豈-﫿「『（」』）！？％]")
_KATAKANA = re.compile(r"[゠-ヿ]")
_OPEN, _CLOSED = "「『（(［[【《〈“", "」』）)］]】》〉”"
#: What a break never follows: a comma has parted the halves already, 【速報】 belongs to what comes next.
_NOT_AFTER = "、。，；：…・:;,［[【］]】"


def parts(text: str, breaks: int = 0) -> list[str]:
    """The parts of a translated headline, which Japanese and Chinese papers set apart with a wide space.

    A translation has a plain space there. Between two letters it can only be such a break; beside a Latin
    word it is one when the source has ``breaks`` and no better place is found. A space inside brackets or
    between two katakana words belongs to a name (「セブンナイツ リバース」) and comes back as a no-break one,
    which ``typography`` leaves."""
    if not _HAS_JA.search(text):
        return [text]
    sure, maybe, names = [], [], []
    for gap in _GAP.finditer(text):
        before, after, head = text[gap.start() - 1], text[gap.end()], text[: gap.start()]
        wide = bool(_WIDE.match(before)) + bool(_WIDE.match(after))
        inside = sum(map(head.count, _OPEN)) > sum(map(head.count, _CLOSED)) or head.count('"') % 2
        if inside or (_KATAKANA.match(before) and _KATAKANA.match(after) and "\u3000" not in gap.group()):
            if wide == 2:
                names.append(gap.span())
        elif before in _NOT_AFTER or not wide:
            continue
        elif wide == 2 or "\u3000" in gap.group():
            sure.append(gap.span())
        else:
            maybe.append(gap.span())
    if len(sure) < breaks:  # the one nearest the middle: the halves of a headline are about as long
        maybe.sort(key=lambda span: abs(span[0] - len(text) / 2))
        sure = sorted([*sure, *maybe[: breaks - len(sure)]])
    out, start = [], 0
    for begin, end in [*sure, (len(text), len(text))]:
        piece = "".join("\xa0" if any(a <= i < b for a, b in names) else text[i] for i in range(start, begin))
        out.append(re.sub("\xa0+", "\xa0", piece))
        start = end
    return out


# ---- 見出し（文の形 → 見出しの形） ---------------------------------------------------

#: Passive and plain endings a headline drops after a サ変 noun: 確認した → 確認, 逮捕された → 逮捕.
_SURU_TAIL = (
    ("し", "た"),
    ("する",),
    ("し", "て", "いる"),
    ("さ", "れ", "た"),
    ("さ", "れる"),
    ("し", "て", "い", "た"),
)


#: The last letter of every ending ``headline`` changes; the analyser is not asked about the other headlines.
_CHANGED_ENDINGS = ("た", "だ", "る")


@functools.lru_cache(maxsize=4096)
def headline(text: str, analysed: bool = True) -> str:
    """A translated headline in the form Japanese papers print them: no closing 。, a noun ending
    instead of ``〜を確認した`` / ``〜予定だ``, and the present ``述べる`` for ``述べた`` / ``述べている``. Only the
    end of the headline changes; anything not understood is left as it is. ``analysed=False``: only the 。 goes."""
    text = text.strip()
    stripped = re.sub(r"[。．.]+$", "", text) if _HAS_JA.search(text) else text
    analyser = _analyser() if analysed and stripped.endswith(_CHANGED_ENDINGS) else None
    if analyser is None:
        return stripped
    try:
        tokens = list(analyser.tokenize(stripped))
    except Exception:  # leave it as it came
        return stripped
    if "".join(t.surface for t in tokens) != stripped or len(tokens) < 2:
        return stripped
    surfaces = [t.surface for t in tokens]
    keep = None
    for tail in _SURU_TAIL:
        n = len(tail)
        if len(tokens) > n and tuple(surfaces[-n:]) == tail:
            noun = tokens[-n - 1]
            if noun.part_of_speech.startswith("名詞,サ変接続"):
                keep = "".join(surfaces[:-n])
            break
    if keep is None:
        last, before = tokens[-1], tokens[-2]
        verb = lambda t: (
            t.part_of_speech.startswith("動詞,自立") and t.base_form not in ("*", "") and t.infl_form.startswith("連用")
        )
        if (
            last.infl_type == "特殊・ダ"
            and last.surface == "だ"
            and (before.part_of_speech.startswith("名詞") or before.part_of_speech.startswith("副詞,助詞類接続"))
        ):
            keep = "".join(surfaces[:-1])
        elif len(tokens) > 2 and surfaces[-2:] == ["で", "ある"] and tokens[-3].part_of_speech.startswith("名詞"):
            keep = "".join(surfaces[:-2])
        elif last.infl_type == "特殊・タ" and last.surface in ("た", "だ") and verb(before):
            # The base form comes from the dictionary, so sound changes need no rules: 読んだ → 読む.
            keep = "".join(surfaces[:-2]) + before.base_form
        elif len(tokens) > 3 and surfaces[-2:] in (["て", "いる"], ["で", "いる"]) and verb(tokens[-3]):
            keep = "".join(surfaces[:-3]) + tokens[-3].base_form
    return keep if keep else stripped
