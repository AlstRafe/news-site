// Article page, after article_translate.js: 要点の長さ (短・中・長), 左右に並べる (the 対訳 side by side on a wide
// screen), 前の記事との差分 (paragraphs this report adds) and 単語帳の語に印 (the reader's saved words marked in the text).
(() => {
  "use strict";
  const T = NR.t;
  const reader = document.getElementById("reading-content");
  if (!reader) return;
  const remember = (key, value) => {
    try {
      localStorage.setItem(key, value);
    } catch (_) {
      /* optional */
    }
  };
  const recall = (key) => {
    try {
      return localStorage.getItem(key);
    } catch (_) {
      return null;
    }
  };
  const originals = () => [...reader.querySelectorAll(":scope > p:not(.bi-tr)")];

  // 要点の長さ: the choice is kept for the next article
  const SIZE_KEY = "newsbridge-summary-size";
  const sizeButtons = [...document.querySelectorAll("[data-summary-size]")];
  const showSize = (size) => {
    if (!sizeButtons.some((b) => b.dataset.summarySize === size)) return;
    sizeButtons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.summarySize === size)));
    document.querySelectorAll("[data-summary]").forEach((list) => (list.hidden = list.dataset.summary !== size));
  };
  sizeButtons.forEach((button) =>
    button.addEventListener("click", () => {
      showSize(button.dataset.summarySize);
      remember(SIZE_KEY, button.dataset.summarySize);
    }),
  );
  showSize(recall(SIZE_KEY) || "m");
  // a sentence of the extract leads to its paragraph, marked for a moment
  document.addEventListener("click", (event) => {
    const link = event.target.closest?.("[data-to-paragraph]");
    if (!link) return;
    const paragraph = originals()[Number(link.dataset.toParagraph)];
    if (!paragraph) return;
    event.preventDefault();
    paragraph.scrollIntoView({
      block: "center",
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    });
    paragraph.classList.remove("lit");
    void paragraph.offsetWidth; // restart the mark's fade
    paragraph.classList.add("lit");
  });

  // 左右に並べる: offered while the 対訳 is shown on a wide screen; the choice is kept
  const SIDE_KEY = "newsbridge-side-by-side";
  const side = document.getElementById("side-by-side");
  const wide = matchMedia("(min-width: 64rem)");
  const syncSide = () => {
    if (!side) return;
    const bilingual = reader.classList.contains("bilingual");
    side.hidden = !bilingual || !wide.matches;
    const on = bilingual && wide.matches && recall(SIDE_KEY) === "1";
    reader.classList.toggle("side", on);
    side.setAttribute("aria-pressed", String(on));
  };
  side?.addEventListener("click", () => {
    remember(SIDE_KEY, side.getAttribute("aria-pressed") === "true" ? "0" : "1");
    syncSide();
  });
  wide.addEventListener?.("change", syncSide);

  // 前の記事との差分
  const diff = document.getElementById("show-diff");
  diff?.addEventListener("click", () => {
    const on = !reader.classList.contains("diff-on");
    reader.classList.toggle("diff-on", on);
    diff.setAttribute("aria-pressed", String(on));
    if (on) reader.querySelector(":scope > p[data-new]")?.scrollIntoView({ block: "center" });
  });

  // 単語帳の語に印: the owner's list comes with the page (only its words in this text), a visitor's from the browser
  const note = document.getElementById("known-note");
  const knownWords = () => {
    const read = () => {
      try {
        return JSON.parse(reader.dataset.known || "null") || JSON.parse(recall("newsbridge-words") || "[]");
      } catch (_) {
        return [];
      }
    };
    const list = read();
    return (Array.isArray(list) ? list : []).filter((w) => w && typeof w.w === "string" && w.w.trim().length > 1);
  };
  const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const mark = () => {
    reader.querySelectorAll("mark.known-term").forEach((node) => node.replaceWith(node.textContent));
    reader.normalize();
    if (reader.classList.contains("bilingual")) return; // the 対訳 rebuilds the paragraphs: marked again after
    const words = knownWords().sort((a, b) => b.w.length - a.w.length);
    if (!words.length) return;
    const meaning = new Map(words.map((w) => [w.w.toLowerCase(), w.m || ""]));
    const latin = (w) => /^[\x20-\x7e]+$/.test(w);
    const pattern = new RegExp(
      words.map((w) => (latin(w.w) ? `\\b${escape(w.w.trim())}\\b` : escape(w.w.trim()))).join("|"),
      "gi",
    );
    const found = new Set();
    for (const paragraph of originals()) {
      const walker = document.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);
      const nodes = [];
      while (walker.nextNode()) nodes.push(walker.currentNode);
      for (const node of nodes) {
        const text = node.nodeValue;
        pattern.lastIndex = 0;
        if (!pattern.test(text)) continue;
        pattern.lastIndex = 0;
        const pieces = document.createDocumentFragment();
        let at = 0;
        for (const match of text.matchAll(pattern)) {
          pieces.append(text.slice(at, match.index));
          const term = document.createElement("mark");
          term.className = "known-term";
          term.textContent = match[0];
          term.title = meaning.get(match[0].toLowerCase()) || "";
          pieces.append(term);
          found.add(match[0].toLowerCase());
          at = match.index + match[0].length;
        }
        pieces.append(text.slice(at));
        node.replaceWith(pieces);
      }
    }
    if (note) {
      note.hidden = !found.size;
      NR.put(
        note,
        found.size ? T("単語帳の語 {count} 個に印を付けています（指すと訳が出ます）。", { count: found.size }) : "",
      );
    }
  };
  mark();
  document.addEventListener("newsbridge-words", mark);
  new MutationObserver(() => {
    syncSide();
    if (!reader.classList.contains("bilingual") && !reader.querySelector("mark.known-term")) mark();
  }).observe(reader, { attributes: true, attributeFilter: ["class"] });
  syncSide();
})();
// 画像で共有: a 1200 x 630 card (headline in the reader's language when shown, the original headline,
// outlet and date) drawn here, shared as a picture where the device can, otherwise downloaded.
(() => {
  "use strict";
  const T = NR.t;
  // under the title (wider screens) and after the text
  const buttons = document.querySelectorAll("[data-share-card]");
  const canvas = document.createElement("canvas");
  if (!buttons.length) return;
  if (!canvas.getContext || !canvas.toBlob) {
    buttons.forEach((button) => (button.hidden = true)); // in the page from the start (reading.js: 読み上げ)
    return;
  }
  const lines = (ctx, text, width, most) => {
    // by word where there are spaces, by character in Japanese, Chinese and inside long words
    const pieces =
      text.match(/[\u3000-\u9fff\uac00-\ud7af\uff00-\uffef]|[^\s\u3000-\u9fff\uac00-\ud7af\uff00-\uffef]+\s*|\s+/g) ||
      [];
    const out = [""];
    for (const piece of pieces) {
      const next = out[out.length - 1] + piece;
      if (ctx.measureText(next.trimEnd()).width <= width || !out[out.length - 1]) out[out.length - 1] = next;
      else if (out.length < most) out.push(piece.trimStart());
      else {
        out[out.length - 1] = out[out.length - 1].replace(/\s*\S?$/, "…");
        break;
      }
    }
    return out.map((l) => l.trim());
  };
  const draw = () => {
    const style = getComputedStyle(document.documentElement);
    const link = style.getPropertyValue("--link").trim() || "#1f5fd1";
    const font = getComputedStyle(document.body).fontFamily;
    canvas.width = 1200;
    canvas.height = 630;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#fbfbfa";
    ctx.fillRect(0, 0, 1200, 630);
    ctx.fillStyle = link;
    ctx.fillRect(0, 0, 16, 630);
    const meta = document.querySelector(".article-meta > span")?.textContent.split(" · ").slice(0, 2).join(" · ") || "";
    ctx.fillStyle = "#6e6e73";
    ctx.font = `600 30px ${font}`;
    ctx.fillText(meta, 80, 100);
    const shown = document.getElementById("bi-title");
    const original = document.querySelector("h1")?.textContent.trim() || document.title;
    const main = shown && !shown.hidden && shown.textContent.trim() ? shown.textContent.trim() : original;
    ctx.fillStyle = "#1d1d1f";
    ctx.font = `700 60px ${font}`;
    let y = 190;
    for (const line of lines(ctx, main, 1040, 4)) {
      ctx.fillText(line, 80, y);
      y += 78;
    }
    if (main !== original) {
      ctx.fillStyle = "#6e6e73";
      ctx.font = `400 30px ${font}`;
      for (const line of lines(ctx, original, 1040, 2)) {
        ctx.fillText(line, 80, y + 10);
        y += 42;
      }
    }
    ctx.fillStyle = link;
    ctx.font = `700 30px ${font}`;
    ctx.fillText(document.querySelector('meta[property="og:site_name"]')?.content || "NewsBridge", 80, 570);
    ctx.fillStyle = "#6e6e73";
    ctx.font = `400 26px ${font}`;
    ctx.textAlign = "right";
    // in Hangar (the PC app) the page's own address is 127.0.0.1: the site's public one
    const address = document.querySelector('meta[property="og:url"]')?.content;
    ctx.fillText(address ? new URL(address).host : location.host, 1120, 570);
  };
  const share = (button) => {
    draw();
    canvas.toBlob(async (blob) => {
      if (!blob) return;
      const file = new File([blob], "newsbridge-card.png", { type: "image/png" });
      if (navigator.canShare?.({ files: [file] })) {
        try {
          await navigator.share({ files: [file], title: document.title, url: location.href.split("#")[0] });
          return;
        } catch (error) {
          if (error?.name === "AbortError") return;
        }
      }
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = file.name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      button.textContent = T("画像を保存しました");
    }, "image/png");
  };
  buttons.forEach((button) => button.addEventListener("click", () => share(button)));
})();
