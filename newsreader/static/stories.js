// Same-news pages (and the related block on an article): the views of a group, translated openings side by
// side, and "別のニュース" corrections (the translated headlines: app.js 3b). No inline scripts (CSP).
(() => {
  "use strict";
  const T = NR.t; // a text in the page's language (i18n.js)
  // the path the site is served under ("/news" behind the front page; "" on its own)
  const base = document.querySelector('meta[name="app-base"]')?.content || "";
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const readLocal = (key) => {
    try {
      return localStorage.getItem(key);
    } catch (_) {
      return null;
    }
  };
  const writeLocal = (key, value) => {
    try {
      localStorage.setItem(key, value);
    } catch (_) {
      /* private mode */
    }
  };
  const targetMenu = (() => {
    try {
      return JSON.parse(document.querySelector('meta[name="translation-targets"]')?.content || "{}");
    } catch (_) {
      return {};
    }
  })();
  const targetLang = () => {
    const saved = readLocal("news-html-reader-translation-target");
    return targetMenu[saved]?.available ? saved : NR.target;
  };
  const langTag = (t) => targetMenu[t]?.tag || t;
  const post = async (url, body) => {
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || T("処理できませんでした。"));
    return payload;
  };
  const errorBox = document.getElementById("story-error");
  const say = (text) => {
    if (errorBox) {
      NR.put(errorBox, text);
      errorBox.hidden = !text;
    }
  };

  // 1. A group by outlet or as one timeline (remembered).
  const VIEW_KEY = "news-html-reader-story-view";
  const segs = [...document.querySelectorAll(".seg[data-view]")]; // the article page has others (要点の長さ)
  const setView = (view) => {
    for (const seg of segs) seg.setAttribute("aria-pressed", String(seg.dataset.view === view));
    document.querySelectorAll("[data-view-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.viewPanel !== view;
    });
    writeLocal(VIEW_KEY, view);
  };
  if (segs.length) {
    segs.forEach((seg) => seg.addEventListener("click", () => setView(seg.dataset.view)));
    const saved = readLocal(VIEW_KEY);
    setView(segs.some((seg) => seg.dataset.view === saved) ? saved : "outlets");
  }

  // 2. The opening of every article, in full and translated, to compare how each outlet tells it.
  const leadsButton = document.getElementById("translate-leads");
  //    Done when the page opens too (unless translated headlines are off on this device): the
  //    comparison is what the page is for.
  const translateLeads = async (auto = false) => {
    const ids = [
      ...new Set([...document.querySelectorAll("[data-article-id]")].map((el) => Number(el.dataset.articleId))),
    ];
    if (!ids.length) return;
    leadsButton.disabled = true;
    leadsButton.textContent = T("翻訳しています…");
    try {
      const payload = await post(base + "/api/translate-leads", { ids: ids.slice(0, 12), target: targetLang(), auto });
      for (const [id, lead] of Object.entries(payload.leads || {})) {
        document.querySelectorAll(`[data-lead-for="${id}"]`).forEach((el) => {
          NR.phrased(el, lead.original_phrases, lead.original);
          el.classList.add("full");
        });
        document.querySelectorAll(`[data-lead-tr-for="${id}"]`).forEach((el) => {
          NR.phrased(el, lead.phrases, lead.translation);
          el.lang = langTag(targetLang());
          el.hidden = !lead.translation;
        });
      }
      // done: the button now shows or hides those translations (a disabled "done" button read as a dead end)
      leadsButton.dataset.done = "1";
      leadsButton.disabled = false;
      leadsButton.textContent = T("書き出しの訳を隠す");
      leadsButton.setAttribute("aria-pressed", "true");
      say("");
    } catch (error) {
      leadsButton.disabled = false;
      leadsButton.textContent = T("書き出しを訳して比べる");
      say(T("書き出しを翻訳できませんでした: {reason}", { reason: error.message }));
    }
  };
  if (leadsButton) {
    leadsButton.addEventListener("click", () => {
      if (!leadsButton.dataset.done) {
        translateLeads(false);
        return;
      }
      const show = leadsButton.getAttribute("aria-pressed") !== "true";
      document.querySelectorAll("[data-lead-tr-for]").forEach((el) => {
        el.hidden = !show || !el.textContent;
      });
      leadsButton.setAttribute("aria-pressed", String(show));
      leadsButton.textContent = show ? T("書き出しの訳を隠す") : T("書き出しの訳を表示");
    });
    if (readLocal("news-html-reader-list-gloss") !== "0") translateLeads(true);
  }

  // 2b. "言語をそろえる": the other articles' headline and opening in the language of one outlet
  //     (e.g. CNA in English beside BBC), hidden until asked for; the reader's own translations
  //     (訳 / 書き出しを訳して比べる) stay as they are, so both can be shown at once.
  const alignButtons = [...document.querySelectorAll("[data-align]")];
  const aligned = {}; // target -> {id: {title, lead}}
  const hideAligned = () =>
    document.querySelectorAll(".cmp-tr").forEach((box) => {
      box.hidden = true;
      box.replaceChildren();
    });
  async function alignTo(target, button) {
    if (button.getAttribute("aria-pressed") === "true") {
      button.setAttribute("aria-pressed", "false");
      hideAligned();
      return;
    }
    alignButtons.forEach((other) => other.setAttribute("aria-pressed", "false"));
    button.setAttribute("aria-pressed", "true");
    hideAligned();
    const ids = [
      ...new Set(
        [...document.querySelectorAll("[data-article-id]")]
          .filter((el) => el.dataset.langTarget !== target)
          .map((el) => Number(el.dataset.articleId)),
      ),
    ];
    if (!aligned[target]) {
      button.disabled = true;
      try {
        aligned[target] = {};
        for (let i = 0; i < ids.length; i += 12) {
          const payload = await post(base + "/api/compare-translate", { ids: ids.slice(i, i + 12), target });
          Object.assign(aligned[target], payload.items || {});
        }
        say("");
      } catch (error) {
        delete aligned[target];
        button.setAttribute("aria-pressed", "false");
        say(T("翻訳できませんでした: {reason}", { reason: error.message }));
        return;
      } finally {
        button.disabled = false;
      }
    }
    if (button.getAttribute("aria-pressed") !== "true") return;
    const label = T("{language}に翻訳（{outlets}と同じ言語）", {
      language: targetMenu[target]?.label || target,
      outlets: button.querySelector("small")?.textContent || "",
    });
    for (const [id, item] of Object.entries(aligned[target])) {
      document.querySelectorAll(`[data-cmp-for="${id}"]`).forEach((box) => {
        const head = document.createElement("span");
        head.className = "cmp-label";
        head.textContent = label;
        const title = document.createElement("strong");
        title.className = "cmp-title";
        NR.phrased(title, item.title_phrases, item.title || "");
        box.replaceChildren(head, title);
        if (item.lead) {
          const lead = document.createElement("p");
          lead.className = "cmp-lead";
          NR.phrased(lead, item.lead_phrases, item.lead);
          box.appendChild(lead);
        }
        const full = document.createElement("a");
        full.className = "cmp-full";
        full.href = `${base}/a/${id}?tr=${encodeURIComponent(target)}`;
        NR.put(full, T("全文を{language}の対訳で読む", { language: targetMenu[target]?.label || target }));
        box.appendChild(full);
        box.lang = langTag(target);
        box.hidden = false;
      });
    }
  }
  alignButtons.forEach((button) => button.addEventListener("click", () => alignTo(button.dataset.align, button)));
  // "?align=en" (from an article's "…にそろえて比べる"): start in that language.
  const askedAlign = new URLSearchParams(location.search).get("align");
  const askedButton = alignButtons.find((button) => button.dataset.align === askedAlign);
  if (askedButton) alignTo(askedAlign, askedButton);

  // 3. "別のニュース": two taps (the first one asks), then the group is corrected and re-grouped.
  const key = document.querySelector('meta[name="story-key"]')?.content || "";
  document.addEventListener("click", async (event) => {
    const button = event.target.closest?.(".exclude-button");
    if (!button || !key) return;
    event.preventDefault();
    if (!button.classList.contains("confirm")) {
      document.querySelectorAll(".exclude-button.confirm").forEach((other) => {
        other.classList.remove("confirm");
        other.textContent = T("別のニュース");
      });
      button.classList.add("confirm");
      button.textContent = T("このグループから外す（もう一度押す）");
      window.setTimeout(() => {
        if (button.isConnected && button.classList.contains("confirm") && !button.disabled) {
          button.classList.remove("confirm");
          button.textContent = T("別のニュース");
        }
      }, 4000);
      return;
    }
    button.disabled = true;
    button.textContent = T("外しています…");
    try {
      const payload = await post(base + "/api/stories/exclude", { id: Number(button.dataset.excludeId), key });
      location.replace(payload.redirect || base + "/stories");
    } catch (error) {
      button.disabled = false;
      button.classList.remove("confirm");
      button.textContent = T("別のニュース");
      say(error.message);
    }
  });
})();

// 4. 違いを見る (D-56): the outlets' figures side by side (a count they disagree on is flagged),
//    and the words of the headlines only one outlet uses. Fetched when first opened.
(() => {
  "use strict";
  const T = NR.t; // a text in the page's language (i18n.js)
  const base = document.querySelector('meta[name="app-base"]')?.content || "";
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const key = document.querySelector('meta[name="story-key"]')?.content || "";
  const targetMenu = (() => {
    try {
      return JSON.parse(document.querySelector('meta[name="translation-targets"]')?.content || "{}");
    } catch (_) {
      return {};
    }
  })();
  const targetLang = () => {
    let saved;
    try {
      saved = localStorage.getItem("news-html-reader-translation-target");
    } catch (_) {
      saved = null;
    }
    return targetMenu[saved]?.available ? saved : NR.target;
  };
  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) NR.put(node, text);
    return node;
  };
  // A sentence of an article or its translation, with the places the server found for its line breaks
  const said = (tag, className, text, pieces) => NR.phrased(el(tag, className), pieces, text);
  const badge = (source, lang) => {
    const b = el("span", "badge", source || T("未分類"));
    b.dataset.lang = lang || "";
    return b;
  };
  const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // The sentence with the figure marked: the English digits ("1,200"), without commas, or the
  // digits of the figure as shown ("少なくとも 53" -> 53).
  function sentenceWithFigure(fact, lang) {
    const p = el("p", "fact-sentence");
    if (lang) p.lang = lang;
    const pieces = fact.shown_phrases || [fact.shown];
    const text = pieces.join("");
    const part = (from, to) => {
      const nodes = [];
      let at = 0;
      for (const piece of pieces) {
        const words = text.slice(Math.max(from, at), Math.min(to, at + piece.length));
        if (words && at > from) nodes.push(document.createElement("wbr"));
        if (words) nodes.push(words);
        at += piece.length;
      }
      return nodes;
    };
    const candidates = [
      fact.number,
      String(fact.number || "").replace(/,/g, ""),
      ...(String(fact.text).match(/[\d.,]*\d/g) || []),
    ].filter((c) => c && /\d/.test(c));
    for (const candidate of candidates) {
      const found = new RegExp(`(?<![\\d.,])${escape(candidate)}(?![\\d])`).exec(text);
      if (found) {
        p.append(
          ...part(0, found.index),
          el("mark", "fact-num", found[0]),
          ...part(found.index + found[0].length, text.length),
        );
        return p;
      }
    }
    p.append(...part(0, text.length));
    return p;
  }
  async function post(url, body) {
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || T("処理できませんでした。"));
    return payload;
  }

  function renderFacts(panel, payload, target) {
    panel.replaceChildren();
    const tag = targetMenu[target]?.tag || target;
    if (!payload.categories?.length) {
      panel.append(
        el(
          "p",
          "hint",
          T("2 つ以上の媒体が報じた同じ種類の数字（死者・負傷者・金額・割合など）は見つかりませんでした。"),
        ),
      );
      return;
    }
    panel.append(
      el(
        "p",
        "hint",
        T("{count} 本の見出しと書き出しから数字を拾いました。訳文の下は、その媒体の元の文です。", {
          count: payload.compared,
        }),
      ),
    );
    // A plain-text summary to paste elsewhere (notes, a message): one line per kind of figure.
    const compared = payload.categories.filter((c) => c.compared);
    if (compared.length && navigator.clipboard) {
      const copy = el("button", "text-button copy-facts", T("数字の比較をコピー"));
      copy.type = "button";
      copy.addEventListener("click", async () => {
        const title = document.querySelector("h1 [data-gloss-id]")?.textContent.trim() || "";
        const lines = compared.map(
          (c) =>
            T("【{kind}】", { kind: c.label }) +
            c.rows
              .map((row) =>
                T("{outlet} {figure}（{when}）", {
                  outlet: row.source,
                  figure: row.facts[0]?.text || "",
                  when: NR.when(row.published),
                }),
              )
              .join(" → "),
        );
        try {
          await navigator.clipboard.writeText([title, ...lines, location.href.split("#")[0]].join("\n"));
          copy.textContent = T("コピーしました");
        } catch (_) {
          copy.textContent = T("コピーできませんでした");
        }
      });
      panel.append(copy);
    }
    for (const category of payload.categories) {
      const box = el("section", "fact-kind" + (category.differs ? " differs" : ""));
      const head = el("h3", "", category.label);
      if (category.differs)
        head.append(
          el("span", "diff-flag", category.rises ? T("後の記事ほど数字が増えています") : T("媒体で数字が違います")),
        );
      box.append(head);
      if (category.compared) {
        // At a glance: each report's figure in the order they were published.
        const trail = el("ol", "fact-trail");
        trail.setAttribute("aria-label", T("{kind}の数字（報じた順）", { kind: category.label }));
        for (const row of category.rows) {
          const step = el("li");
          step.append(
            badge(row.source, row.lang),
            el("strong", "", row.facts[0]?.text || ""), // its own answer comes first (library/compare.py)
            el("time", "", NR.when(row.published)),
          );
          trail.append(step);
        }
        box.append(trail);
      }
      if (category.differs && !category.rises)
        box.append(el("p", "hint", T("報じた時刻の違い（その後の更新）による場合もあります。古い順に並べています。")));
      const list = el("ul", "fact-rows");
      for (const row of category.rows) {
        const item = el("li", "fact-row");
        const meta = el("div", "fact-meta");
        meta.append(badge(row.source, row.lang), el("time", "", NR.when(row.published)));
        const values = el("strong", "fact-values", row.facts.map((f) => f.text).join(" / "));
        meta.append(values);
        const link = el("a", "fact-link", T("記事"));
        link.href = `${base}/a/${row.id}`;
        meta.append(link);
        item.append(meta);
        for (const fact of row.facts) {
          if (fact.shown) item.append(sentenceWithFigure(fact, tag));
          else if (fact.original) {
            // no translation at hand: the outlet's own words, with the figure marked in them all the same
            const own = { ...fact, shown: fact.original, shown_phrases: fact.original_phrases };
            item.append(sentenceWithFigure(own, row.tag));
          }
          if (fact.shown && fact.original && fact.original !== fact.shown) {
            const own = said("p", "fact-original", fact.original, fact.original_phrases);
            if (row.tag) own.lang = row.tag;
            item.append(own);
          }
        }
        list.append(item);
      }
      box.append(list);
      panel.append(box);
    }
  }

  // The headlines of every outlet in one language; what only one of them says is marked (library/wording.py)
  function renderWords(panel, payload) {
    panel.replaceChildren();
    if (!payload.outlets?.length) {
      panel.append(el("p", "hint", T("比べられる見出しがありません。")));
      return;
    }
    panel.append(
      el(
        "p",
        "hint",
        T(
          "見出しを 1 つの言語にそろえて並べました。印は、ほかの媒体の見出しにない言葉です（訳し方の違いによることもあります）。",
        ),
      ),
    );
    if (payload.shared.length) {
      const shared = el("div", "word-group");
      const words = el("ul", "shared-words");
      words.lang = payload.tag;
      for (const word of payload.shared) words.append(el("li", "", word));
      shared.append(el("h3", "", T("どの媒体も使う言葉")), words);
      panel.append(shared);
    }
    for (const outlet of payload.outlets) {
      const group = el("section", "word-group");
      const head = el("h3");
      head.append(badge(outlet.source, outlet.lang));
      const list = el("ul", "worded");
      for (const headline of outlet.headlines) {
        const link = el("a");
        link.href = `${base}/a/${headline.id}`;
        link.lang = payload.tag;
        let into = link; // or the mark that is being written
        headline.phrases.forEach((phrase, i) =>
          phrase.forEach(([text, own], j) => {
            if (!own) into = link;
            if (i && !j) into.append(document.createElement("wbr"));
            if (own && into === link) link.append((into = el("mark")));
            into.append(text);
          }),
        );
        const item = el("li");
        item.append(link, el("time", "", NR.when(headline.published)));
        list.append(item);
      }
      group.append(head, list);
      panel.append(group);
    }
  }

  function renderQuotes(panel, payload, target) {
    panel.replaceChildren();
    const tag = targetMenu[target]?.tag || target;
    if (!payload.groups?.length) {
      panel.append(
        el("p", "hint", T("かぎかっこで引用された発言は見つかりませんでした（見出しと最初の段落から探しています）。")),
      );
      return;
    }
    const together = payload.groups.some((group) => group.outlets > 1);
    panel.append(
      el(
        "p",
        "hint",
        together
          ? T("同じ発言を、各媒体がどう伝え（どう訳し）たか。訳文の下は、その媒体の元の文です。")
          : T("2 つ以上の媒体が伝えた発言はありません。それぞれの記事が引用した発言です。"),
      ),
    );
    for (const group of payload.groups) {
      const box = el("section", "quote-group" + (group.outlets > 1 ? " shared" : ""));
      if (group.outlets > 1)
        box.append(el("span", "quote-shared", T("{count} 媒体が伝えた発言", { count: group.outlets })));
      for (const quote of group.quotes) {
        const item = el("div", "quote-item");
        const meta = el("div", "fact-meta");
        meta.append(badge(quote.source, quote.lang), el("time", "", NR.when(quote.published)));
        const link = el("a", "fact-link", T("記事"));
        link.href = `${base}/a/${quote.id}`;
        meta.append(link);
        const words = quote.shown || quote.original || quote.sentence; // without a translation: its own words
        const shown = said(
          "blockquote",
          "quote-shown",
          words,
          quote.shown ? quote.shown_phrases : quote.original_phrases,
        );
        shown.lang = quote.shown ? tag : quote.original ? quote.tag : "en";
        item.append(meta, shown);
        if (quote.shown && quote.original && quote.original !== quote.shown) {
          const own = said("p", "fact-original", quote.original, quote.original_phrases);
          if (quote.tag) own.lang = quote.tag;
          item.append(own);
        }
        box.append(item);
      }
      panel.append(box);
    }
  }

  function wire(buttonId, panelId, url, render, labels) {
    const button = document.getElementById(buttonId);
    const panel = document.getElementById(panelId);
    if (!button || !panel || !key) return;
    let loadedFor = "";
    button.addEventListener("click", async () => {
      const open = button.getAttribute("aria-expanded") === "true";
      if (open) {
        panel.hidden = true;
        button.setAttribute("aria-expanded", "false");
        button.textContent = labels.show;
        return;
      }
      const target = targetLang();
      panel.hidden = false;
      button.setAttribute("aria-expanded", "true");
      button.textContent = labels.hide;
      if (loadedFor === target) return;
      panel.replaceChildren(el("p", "hint", labels.loading));
      button.disabled = true;
      try {
        render(panel, await post(url, { key, target }), target);
        loadedFor = target;
      } catch (error) {
        panel.replaceChildren(el("p", "gloss-error hint", `${labels.failed}: ${error.message}`));
      } finally {
        button.disabled = false;
      }
    });
  }
  wire("compare-facts", "facts-panel", base + "/api/story-facts", renderFacts, {
    show: T("数字を比べる"),
    hide: T("数字を隠す"),
    loading: T("記事の数字を集めています…"),
    failed: T("数字を比べられませんでした"),
  });
  wire("compare-words", "words-panel", base + "/api/story-words", renderWords, {
    show: T("言葉の違い"),
    hide: T("言葉の違いを隠す"),
    loading: T("見出しの言葉を比べています…"),
    failed: T("言葉を比べられませんでした"),
  });
  wire("compare-quotes", "quotes-panel", base + "/api/story-quotes", renderQuotes, {
    show: T("発言を比べる"),
    hide: T("発言を隠す"),
    loading: T("引用された発言を探しています…"),
    failed: T("発言を比べられませんでした"),
  });
  // Keys on a group page: F 数字 / W 言葉 / Q 発言 / T 時系列と媒体ごとの切り替え.
  document.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return;
    if (event.target.closest?.("input, textarea, select, [contenteditable]")) return;
    const target = { f: "compare-facts", w: "compare-words", q: "compare-quotes" }[event.key.toLowerCase()];
    if (target && document.getElementById(target)) {
      event.preventDefault();
      document.getElementById(target).click();
      return;
    }
    if (event.key.toLowerCase() === "t") {
      // the next way of laying the group out (媒体ごと → 時系列 → 国・地域ごと → …)
      const views = [...document.querySelectorAll(".seg[data-view]")];
      const at = views.findIndex((seg) => seg.getAttribute("aria-pressed") === "true");
      const other = views[(at + 1) % views.length];
      if (other) {
        event.preventDefault();
        other.click();
      }
    }
  });
  // Arriving from an article's "各社の数字を比べる →" (#facts) or a link to #words / #quotes: open that panel.
  const wanted = { "#facts": "compare-facts", "#words": "compare-words", "#quotes": "compare-quotes" }[location.hash];
  if (wanted) {
    const button = document.getElementById(wanted);
    button?.click();
    button?.closest(".insights")?.scrollIntoView({ block: "start" });
  }
})();
