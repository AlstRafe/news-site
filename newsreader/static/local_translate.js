// 本文の翻訳をブラウザーの中で: the Translator API of Chrome and Edge on computers, for a visitor of a server that has
// no translation service of its own (article.html data-off). The browser downloads a model per language once and
// translates on the device; the text goes nowhere. Answers the same requests as the server's /api/translate*, so
// article_translate.js works as it does with one (NR.local.answer). Without the API nothing changes on the page.
(() => {
  "use strict";
  const T = NR.t;
  const controls = document.getElementById("translation-controls");
  const reader = document.getElementById("reading-content");
  const from = controls?.dataset.sourceTag || "";
  // The page's codes as the browser names them (Traditional Chinese by its script)
  const tag = (code) => ({ "zh-hant": "zh-Hant", "zh-hans": "zh" })[code] || code;
  const makers = new Map();

  // "available" (at hand), "downloadable" / "downloading", or "unavailable"
  const state = async (target) => {
    if (!("Translator" in window) || !from || tag(target) === from) return "unavailable";
    try {
      return await window.Translator.availability({ sourceLanguage: from, targetLanguage: tag(target) });
    } catch (_) {
      return "unavailable";
    }
  };

  const translator = (target) => {
    if (!makers.has(target)) {
      const made = window.Translator.create({
        sourceLanguage: from,
        targetLanguage: tag(target),
        monitor(download) {
          download.addEventListener("downloadprogress", (event) => {
            if (event.loaded < 1)
              local.say(T("翻訳モデルを取り込んでいます… {n}%", { n: Math.round(event.loaded * 100) }));
          });
        },
      });
      makers.set(target, made);
      made.catch(() => makers.delete(target)); // refused or offline: the next press tries again
    }
    return makers.get(target);
  };

  const originals = () => [...reader.querySelectorAll(":scope > p:not(.bi-tr)")].map((p) => p.textContent.trim());

  const each = async (texts, target) => {
    const engine = await translator(target);
    const out = [];
    for (const text of texts) {
      if (texts.length > 1) local.say(T("訳しています… {done} / {all}", { done: out.length + 1, all: texts.length }));
      out.push(text ? await engine.translate(text) : "");
    }
    return out;
  };

  const local = {
    on: false,
    say: () => {},
    state,
    // The answer to a request of the page, or null for one the server answers (the headline's kept translation)
    async answer(path, data) {
      if (!local.on) return null;
      try {
        if (path === "/api/translate") {
          const [translation] = await each([data.text], data.target);
          return { ok: true, payload: { translation } };
        }
        if (path === "/api/translate-paragraphs")
          return { ok: true, payload: { paragraphs: await each(originals(), data.target) } };
        if (path === "/api/translate-article")
          return { ok: true, payload: { translation: (await each(originals(), data.target)).join("\n") } };
      } catch (_) {
        return {
          ok: false,
          payload: { error: T("ブラウザーの翻訳機能を使えませんでした。もう一度押すと、やり直します。") },
        };
      }
      if (path === "/api/dictionary" || path === "/api/translate-captions") return { ok: false, payload: {} };
      return null;
    },
  };
  NR.local = local;
})();
