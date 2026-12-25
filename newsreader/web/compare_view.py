"""読み比べ「違いを見る」(D-56): numbers, words and quotes compared across the outlets of one news group.

They answer on request (a button on the group page), translate only what they show, and reuse
every cache: an English outlet's own text is never sent; other outlets' openings go to English
once (kind "facts_src"); the sentences shown go to the reader's language once each. The translated
headlines and openings the lists show (services/headlines.py) come first: on a server without a
translator they are all there is, and what they cover is read in the reader's language all the same.
"""

from __future__ import annotations

import functools
import re

from flask import jsonify

from newsreader import branding, i18n
from newsreader.library import compare, facts_watch, figures, stories, wording
from newsreader.phrases import chunks
from newsreader.services import headlines, sentences
from newsreader.services.translation import (
    LANG_TAGS,
    TARGETS,
    TranslationError,
    automatic,
    cached_titles,
    translate_titles,
)
from newsreader.web import marks, public
from newsreader.web.api import _json_request
from newsreader.web.pages import db_path
from newsreader.web.routing import Routes

routes = Routes()

FACTS_PER_ROW = 3
_KEY = re.compile(r"s\d{1,9}")


def _story(payload: dict):
    key, target = payload.get("key"), payload.get("target")
    if not isinstance(key, str) or not _KEY.fullmatch(key) or not isinstance(target, str) or target not in TARGETS:
        return None, (jsonify({"error": "ニュースまたは翻訳先の指定が不正です。"}), 400)
    story = stories.get_story(db_path(), key)
    if story is None:
        return None, (jsonify({"error": "このニュースのグループは見つかりませんでした。"}), 404)
    return (story, target), None


def _comparison(view):
    """The endpoint of ``view(story, target)``, which returns the answer. Without a key it is made of the translations
    at hand, for the owner as for a visitor; with one, what goes wrong is told."""

    @functools.wraps(view)
    def answer():
        found, error = _story(_json_request())
        if error:
            return error
        try:
            with automatic(public.translation_off()):
                return jsonify(view(*found))
        except TranslationError as exc:
            return jsonify({"error": str(exc)}), 503

    return answer


def _to_english(texts: list[str]) -> list[str]:
    return translate_titles(texts, "en", kind="facts_src", max_chars=facts_watch.FACT_CHARS)


def _same(a: str, b: str) -> bool:
    a, b = (" ".join(text.split()).removesuffix("…").strip() for text in (a, b))  # a long opening is cut short
    return bool(a and b) and (a in b or b in a)


def _english_texts(story: dict, *, openings: bool = False):
    """(members, {id: English text}, {id: [(own sentence, English sentence)]}) for a group. ``openings``: where
    nothing translates here, with the first paragraph as the English lists show it; for what is quoted, not for
    amounts, which that translation may get wrong."""
    members = facts_watch.newest_members(story)
    english_of, foreign = facts_watch.english_of(db_path(), members, _to_english)
    shown = set()
    if openings:
        untold = [member for member in members if member["id"] in foreign and not foreign[member["id"]][1]]
        for member, english in zip(untold, cached_titles([member["lead"] or "" for member in untold], "en", "lead")):
            if english:
                foreign[member["id"]] = (headlines.opening(member["lead"]), english)
                shown.add(member["id"])
                english_of[member["id"]] = f"{english}\n{member['pivot']}"
    originals: dict[int, list[tuple[str, str]]] = {}
    for member in members:
        if member["id"] in foreign:
            own, english = foreign[member["id"]]
            told = sentences.pairs("en", own, english) or ([(own, english)] if member["id"] in shown else [])
            originals[member["id"]] = [(member["title"], member["pivot"]), *told]
    return members, english_of, originals


def _at_hand(members: list[dict], target: str) -> dict[int, list[tuple[str, str]]]:
    """{article: [(its own sentence, the same in the reader's language)]}: its headline and opening, as the lists
    show them. An opening whose sentences cannot be told apart is one piece."""
    titles = cached_titles([member["title"] for member in members], target)
    leads = cached_titles([member["lead"] or "" for member in members], target, "lead")
    found = {}
    for member, title, lead in zip(members, titles, leads):
        opening = headlines.opening(member["lead"] or "")
        told = (sentences.pairs(target, opening, lead) or [(opening, lead)]) if lead else []
        found[member["id"]] = [(own, said) for own, said in [(member["title"], title), *told] if own and said]
    return found


def _show_sentences(items: list[tuple[dict, dict]], originals: dict, target: str) -> None:
    """For each (member, item with an English "sentence"): set "original" (the outlet's own
    sentence, when known) and "shown" (in the reader's language: as the lists have it, else translated
    once from the outlet's own sentence or the English one), each with its phrases. Raises TranslationError."""
    wanted: dict[str, str] = {}
    at_hand = _at_hand(list({member["id"]: member for member, _ in items}.values()), target)
    for member, item in items:
        own = (
            item["sentence"]
            if item.get("native") or member.get("lang") == "en"
            else next((o for o, e in originals.get(member["id"], []) if _same(e, item["sentence"])), "")
        )
        item["original"] = own
        kept = next((said for written, said in at_hand[member["id"]] if _same(written, own)), "") if own else ""
        if stories.LANG_TARGETS.get(member.get("lang") or "", "") == target:
            item["shown"] = own or item["sentence"]
        elif kept:
            item["shown"] = kept
        elif target == "en" and not own:
            item["shown"] = item["sentence"]
        else:
            wanted.setdefault(own or item["sentence"], "")
            item["shown_from"] = own or item["sentence"]
    if wanted:
        texts = list(wanted)
        for text, out in zip(texts, translate_titles(texts, target, kind="fact", max_chars=600)):
            wanted[text] = out
    for _, item in items:
        if "shown_from" in item:
            item["shown"] = wanted.get(item.pop("shown_from"), "")
        for key in ("shown", "original"):  # where their lines may break (NR.phrased)
            pieces = chunks(item.get(key) or "", i18n.current())
            item[key + "_phrases"] = pieces if len(pieces) > 1 else None


def _outlet_fields(row: dict) -> None:
    row["lang"] = branding.source_language(row["source"])  # badge colour
    row["tag"] = branding.LANG_TAGS.get(row["lang"], "")  # the original sentence's lang


@routes.post("/api/story-facts", "story_facts")
@_comparison
def story_facts(story: dict, target: str) -> dict:
    """{"categories": [...]} — see compare.compare; each fact also carries its sentence in the reader's language
    ("shown", "" without a translation) and as the outlet wrote it ("original")."""
    members, english_of, originals = _english_texts(story)
    by_id = {member["id"]: member for member in members}
    native = facts_watch.native_texts(db_path(), members)  # counts read in Korean/Chinese (D-65)
    categories = compare.compare(
        [
            dict(member, english=english_of[member["id"]], native=native.get(member["id"]))
            for member in members
            if member["id"] in english_of
        ]
    )
    facts_watch.store(db_path(), story["key"], members, categories)  # the home page's 数字の食い違い
    items = []
    for category in categories:
        for row in category["rows"]:
            row["facts"] = row["facts"][:FACTS_PER_ROW]
            _outlet_fields(row)
            items += [(by_id[row["id"]], fact) for fact in row["facts"]]
    _show_sentences(items, originals, target)
    # Kept in Japanese (facts_watch above); said in the page's language
    lang = i18n.current()
    for category in categories:
        category["label"] = i18n.text(category["label"])
        for row in category["rows"]:
            for fact in row["facts"]:
                fact["text"] = figures.say_fact(fact["text"], lang)
    return {"categories": categories, "compared": len(english_of)}


@routes.post("/api/story-quotes", "story_quotes")
@_comparison
def story_quotes(story: dict, target: str) -> dict:
    """発言を比べる (D-64): {"groups": [{"outlets", "quotes": [{"id", "source", "published",
    "text", "sentence", "original", "shown", "lang", "tag"}]}]} — the same statement as each
    outlet reported (and translated) it, side by side."""
    members, english_of, originals = _english_texts(story, openings=True)
    by_id = {member["id"]: member for member in members}
    groups = compare.quote_groups(
        [dict(member, english=english_of[member["id"]]) for member in members if member["id"] in english_of]
    )
    items = []
    for group in groups:
        for quote in group["quotes"]:
            _outlet_fields(quote)
            items.append((by_id[quote["id"]], quote))
    _show_sentences(items, originals, target)
    return {"groups": groups, "compared": len(english_of)}


def _headlines(members: list[dict], target: str) -> tuple[list[dict], str]:
    """The headlines of a group in the reader's language, and that language; in English as long as fewer than two
    outlets have one."""
    foreign = [m for m in members if stories.LANG_TARGETS.get(m.get("lang") or "", "") != target]
    titles = [member["title"] for member in foreign]
    try:
        said = translate_titles(titles, target)
    except TranslationError:  # the translator is down: the headlines the lists have
        said = cached_titles(titles, target)
    text = {member["id"]: member["title"] for member in members} | {m["id"]: t for m, t in zip(foreign, said)}
    if len({member["source"] for member in members if text[member["id"]]}) < 2:
        target, text = "en", {member["id"]: member["pivot"] or "" for member in members}
    keys = ("id", "source", "published")
    return [{key: member[key] for key in keys} | {"text": text[member["id"]]} for member in members], target


@routes.post("/api/story-words", "story_words")
@_comparison
def story_words(story: dict, target: str) -> dict:
    """{"tag": the language of the headlines, "shared": [words every outlet uses], "outlets": [{"source", "lang",
    "headlines": [{"id", "published", "phrases": [[[text, whether only this outlet says it], …], …]}]}]}."""
    members, target = _headlines(story["members"], target)
    lang = next(lang for lang, code in stories.LANG_TARGETS.items() if code == target)
    compared = wording.wording(members, lang)
    for outlet in compared["outlets"]:
        outlet["lang"] = branding.source_language(outlet["source"])  # badge colour
        for headline in outlet["headlines"]:
            headline["phrases"] = marks.phrases(headline.pop("text"), headline.pop("own"))
    return {"tag": LANG_TAGS[target], **compared}
