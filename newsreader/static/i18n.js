/* NR.t: a text of the scripts in the page's language (newsreader/i18n.py). Texts are written in
   Japanese and looked up by it; /i18n/<lang>.js, loaded before this file, brings the translations
   (none for Japanese) and where the longer texts may break, and a text without one stays Japanese.
   NR.t("{n} 件", { n: 3 }) fills in {n}; a translation {one, other} is picked by the number (count or n). */
(() => {
  "use strict";
  const texts = window.NR_TEXTS || {};
  const phrases = window.NR_PHRASES || {};
  const cut = new Map(); // a longer text as NR.t said it → its pieces, for NR.put
  const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  window.NR = window.NR || {};
  NR.lang = document.documentElement.lang || "ja";
  // The translation target that reads as the page's language: 翻訳先 until the reader picks another
  NR.target = document.querySelector('meta[name="translation-default"]')?.content || "ja";
  const figure = (value) => (Number.isInteger(value) ? value.toLocaleString("en") : value); // 1,412, as the server does
  const fill = (said, values) =>
    values ? String(said).replace(/\{(\w+)\}/g, (hole, key) => (own(values, key) ? figure(values[key]) : hole)) : said;
  NR.t = (ja, values) => {
    let said = own(texts, ja) ? texts[ja] : ja;
    if (said && typeof said === "object")
      said = said[values && (values.count ?? values.n) === 1 ? "one" : "other"] || ja;
    const text = fill(said, values);
    if (own(phrases, ja))
      cut.set(
        text,
        phrases[ja].map((piece) => fill(piece, values)),
      );
    return text;
  };
  // NR.when(iso): "12/25 08:34", "25 Dec 08:34", as the server writes the times of a list (newsreader/i18n.py short_time)
  const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
  NR.when = (iso) => {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    const two = (number) => String(number).padStart(2, "0");
    const day =
      NR.lang === "en-GB"
        ? `${date.getDate()} ${MONTHS[date.getMonth()]}`
        : `${two(date.getMonth() + 1)}/${two(date.getDate())}`;
    return `${day} ${two(date.getHours())}:${two(date.getMinutes())}`;
  };
  // NR.phrased(node, pieces, text): a headline from the server put on the page with <wbr> between its phrases
  // (the pieces the server cut it into, newsreader/phrases), so its lines break between words in every browser;
  // without pieces, the text as it is.
  NR.phrased = (node, pieces, text) => {
    if (Array.isArray(pieces) && pieces.length > 1)
      node.replaceChildren(...pieces.flatMap((piece, i) => (i ? [document.createElement("wbr"), piece] : [piece])));
    else node.textContent = text;
    return node;
  };
  // NR.put(node, text, …): the same for texts of the scripts (NR.t), one after another; any other text as it is
  NR.put = (node, ...said) =>
    NR.phrased(
      node,
      said.flatMap((text) => (text ? cut.get(text) || [text] : [])),
      said.join(""),
    );
})();
