"""An article in the reader's language where neither this server nor the browser translates it (iPhones, Firefox, most
phones): a link to the outlet's own page in Google's page translation. It is an ordinary link: nothing is sent before
the reader presses it, and the outlet keeps its reader."""

from urllib.parse import urlencode

#: The languages of the pages and of the outlets, as Google writes them.
TARGETS = {"ja": "ja", "ko": "ko", "en-GB": "en", "zh-TW": "zh-TW"}
SOURCES = {"en": "en", "ko": "ko", "zh": "zh-TW"}
#: Outlets whose page empties itself under any other address (tried on 2026-12-26): their text goes to the translator.
OWN_ADDRESS_ONLY = {"CNA"}
#: Google took addresses up to 15,800 letters (2026-12-26). A Chinese character needs nine of them.
LONGEST = 12_000


def link(outlet: str, url: str, paragraphs: list[str], language: str, page_language: str) -> str:
    """The address where the article can be read in ``page_language`` ("" when there is none)."""
    source, target = SOURCES.get(language, "auto"), TARGETS.get(page_language, "")
    if not target or source == target or not url.startswith(("https://", "http://")):
        return ""
    if outlet not in OWN_ADDRESS_ONLY:
        return "https://translate.google.com/translate?" + urlencode(
            {"sl": source, "tl": target, "hl": target, "u": url}
        )
    best = ""
    for count in range(1, len(paragraphs) + 1):
        text = "\n\n".join(paragraphs[:count])
        made = "https://translate.google.com/?" + urlencode(
            {"sl": source, "tl": target, "hl": target, "op": "translate", "text": text}
        )
        if len(made) > LONGEST:
            break
        best = made
    return best
