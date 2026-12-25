// Article page: 後で読む (and a visitor's 既読), 文字の大きさ, 続きから読む and 読み上げ.
(() => {
  "use strict";
  const T = NR.t; // a text in the page's language (i18n.js)
  const base = document.querySelector('meta[name="app-base"]')?.content || "";
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const reader = document.getElementById("reading-content");
  const post = async (url, body) => {
    const response = await fetch(base + url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || T("保存できませんでした。"));
    return payload;
  };

  // 後で読む: the owner's list is kept on the server, so what is saved on the PC is on the phone's 保存
  // page too. A visitor's (data-local) is kept in their browser, newest first, with the articles
  // they have opened (既読, shown on the lists by app.js).
  const save = document.getElementById("save-article");
  const show = (on) => {
    save.setAttribute("aria-pressed", String(on));
    save.textContent = on ? T("保存済み") : T("後で読む");
  };
  const LIMIT = { "newsbridge-saved": 200, "newsbridge-read": 1000 };
  const ids = (key) => {
    try {
      const list = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(list) ? list.filter(Number.isInteger) : [];
    } catch (_) {
      return [];
    }
  };
  const keep = (key, list) => {
    try {
      localStorage.setItem(key, JSON.stringify(list.slice(0, LIMIT[key])));
      return true;
    } catch (_) {
      return false; // storage off (private mode, blocked): nothing is kept
    }
  };
  const id = Number(save?.dataset.id);
  if (save?.dataset.local) {
    show(ids("newsbridge-saved").includes(id));
    keep("newsbridge-read", [id, ...ids("newsbridge-read").filter((n) => n !== id)]);
  }
  save?.addEventListener("click", async () => {
    const on = save.getAttribute("aria-pressed") !== "true";
    if (save.dataset.local) {
      const others = ids("newsbridge-saved").filter((n) => n !== id);
      if (keep("newsbridge-saved", on ? [id, ...others] : others)) {
        show(on);
        NR.markSaved?.(id, on); // the time of the change (端末間の同期) and the offline copy (prefs.js)
      } else save.textContent = T("このブラウザーでは保存できません");
      return;
    }
    save.disabled = true;
    try {
      const payload = await post("/api/saved", { id, saved: on });
      show(payload.saved);
      NR.offline?.(`${base}/a/${id}`, payload.saved); // kept on this device for reading offline (prefs.js)
    } catch (error) {
      save.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  });

  // 文字の大きさ: per device, applied before the page is drawn (base.html) so nothing jumps.
  const SIZE_KEY = "news-html-reader-text-size";
  const sizes = [...document.querySelectorAll("[data-text-size]")];
  const setSize = (size) => {
    if (size === "m") document.documentElement.removeAttribute("data-text-size");
    else document.documentElement.setAttribute("data-text-size", size);
    sizes.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.textSize === size)));
    try {
      localStorage.setItem(SIZE_KEY, size);
    } catch (_) {
      /* optional */
    }
  };
  sizes.forEach((b) => b.addEventListener("click", () => setSize(b.dataset.textSize)));
  setSize(document.documentElement.getAttribute("data-text-size") || "m");

  // 続きから読む: where the reader got to in each article (the first paragraph still on screen), kept on
  // this device; reopened from the top, the article offers to go back there. Read to the end, it is
  // forgotten. Nothing is sent anywhere.
  const PLACE_KEY = "newsbridge-place";
  const PLACES = 100; // articles remembered, the latest first
  const places = () => {
    try {
      const kept = JSON.parse(localStorage.getItem(PLACE_KEY) || "{}");
      return kept && typeof kept === "object" && !Array.isArray(kept) ? kept : {};
    } catch (_) {
      return {};
    }
  };
  const article = Number(document.getElementById("translation-controls")?.dataset.articleId);
  const originals = () => (reader ? [...reader.querySelectorAll(":scope > p:not(.bi-tr)")] : []);
  if (Number.isInteger(article) && article > 0 && originals().length >= 4) {
    // the top of the article says nothing (a reader who comes back and scrolls a little has not lost
    // their place); the end forgets it
    const remember = (index) => {
      const total = originals().length;
      if (index < 1) return;
      const kept = places();
      delete kept[article];
      const rest = Object.entries(kept)
        .filter(([, v]) => v && Number.isInteger(v.p))
        .sort((a, b) => (b[1].t || 0) - (a[1].t || 0))
        .slice(0, PLACES - 1);
      const next = Object.fromEntries(rest);
      if (index < total - 1) next[article] = { p: index, t: Date.now() };
      try {
        localStorage.setItem(PLACE_KEY, JSON.stringify(next));
      } catch (_) {
        /* storage off: nothing is kept */
      }
    };
    // where the screen's free space starts: under the header where it stays at the top (wider screens)
    const top = () => {
      const bar = document.querySelector(".topbar");
      const stays = bar && /sticky|fixed/.test(getComputedStyle(bar).position);
      return (stays ? Math.max(0, bar.getBoundingClientRect().bottom) : 0) + 12;
    };
    const current = () => {
      const list = originals();
      const end = list.at(-1).getBoundingClientRect();
      if (end.bottom <= innerHeight) return list.length - 1; // the end is on screen: read through
      return Math.max(
        0,
        list.findIndex((el) => el.getBoundingClientRect().bottom > top()),
      );
    };
    const saved = places()[article];
    const total = originals().length;
    if (saved && Number.isInteger(saved.p) && saved.p >= 2 && saved.p < total - 1 && scrollY < 200) {
      const resume = document.createElement("button");
      resume.type = "button";
      resume.className = "resume-float";
      resume.textContent = T("続きから読む（{n} / {total} 段落）", { n: saved.p + 1, total });
      resume.addEventListener("click", () => {
        resume.remove();
        const target = originals()[saved.p];
        if (target) {
          const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
          scrollTo({ top: scrollY + target.getBoundingClientRect().top - top(), behavior: calm ? "auto" : "smooth" });
          target.classList.add("resumed");
          setTimeout(() => target.classList.remove("resumed"), 2400);
        }
      });
      document.body.append(resume);
      // a floating pill at the bottom; gone once the reader is there by themselves
      addEventListener(
        "scroll",
        function passed() {
          if (current() >= saved.p) {
            resume.remove();
            removeEventListener("scroll", passed);
          }
        },
        { passive: true },
      );
    }
    let timer = 0;
    addEventListener(
      "scroll",
      () => {
        clearTimeout(timer);
        timer = setTimeout(() => remember(current()), 600);
      },
      { passive: true },
    );
    addEventListener("pagehide", () => {
      clearTimeout(timer);
      if (scrollY > 0) remember(current());
    });
  }

  // 読み上げ: the device's own voices (nothing is sent anywhere). In 対訳 the translation is read,
  // otherwise the original in its language; the paragraph being read is marked and kept in view.
  const aloud = document.getElementById("read-aloud");
  const synth = window.speechSynthesis;
  if (!aloud) return;
  // The button stands in the page from the start: put in here, it moved the text below it
  if (!synth || !reader || typeof SpeechSynthesisUtterance === "undefined") {
    aloud.hidden = true;
    return;
  }
  let speaking = false;
  // the page follows the voice, away from the button at the head of the text: this one stays on screen
  const halt = document.createElement("button");
  halt.type = "button";
  halt.className = "resume-float";
  halt.textContent = T("読み上げを止める");
  halt.addEventListener("click", () => {
    stop();
    aloud.focus({ preventScroll: true });
  });
  const voiceFor = (lang) => {
    const prefix = (lang || "ja").toLowerCase().split("-")[0];
    const voices = synth.getVoices().filter((v) => v.lang.toLowerCase().replace("_", "-").startsWith(prefix));
    // Traditional Chinese text: a Taiwan voice when there is one
    if (prefix === "zh") return voices.find((v) => /tw|hant/i.test(v.lang)) || voices[0] || null;
    return voices.find((v) => v.localService) || voices[0] || null;
  };
  const pieces = (text) => text.match(/[^。！？.!?]+[。！？.!?」』"']*\s*|.+$/g) || [text];
  const stop = () => {
    speaking = false;
    synth.cancel();
    reader.querySelectorAll(".speaking").forEach((p) => p.classList.remove("speaking"));
    aloud.setAttribute("aria-pressed", "false");
    halt.remove();
  };
  // where the screen's free space starts: under the header while it stays at the top, else the screen's top
  const headerBottom = () => Math.max(0, document.querySelector(".topbar")?.getBoundingClientRect().bottom || 0);
  const start = () => {
    const bilingual = reader.classList.contains("bilingual") && reader.querySelector(".bi-tr");
    const paragraphs = [...reader.querySelectorAll(bilingual ? ":scope > p.bi-tr" : ":scope > p:not(.bi-tr)")].filter(
      (p) => p.textContent.trim(),
    );
    if (!paragraphs.length) return;
    // start from the first paragraph on screen (below the header, which stays at the top on wider screens),
    // so a reader halfway down is not sent back
    const first = Math.max(
      0,
      paragraphs.findIndex((p) => p.getBoundingClientRect().bottom > headerBottom() + 12),
    );
    speaking = true;
    aloud.setAttribute("aria-pressed", "true");
    document.querySelector(".resume-float")?.remove(); // 続きから読む has the same place
    document.body.append(halt);
    paragraphs.slice(first).forEach((p, i, list) => {
      const lang = p.lang || p.closest("[lang]")?.lang || "ja";
      const voice = voiceFor(lang);
      pieces(p.textContent.trim()).forEach((text, j, all) => {
        const u = new SpeechSynthesisUtterance(text);
        u.lang = voice?.lang || lang;
        if (voice) u.voice = voice;
        if (j === 0)
          u.onstart = () => {
            reader.querySelectorAll(".speaking").forEach((n) => n.classList.remove("speaking"));
            p.classList.add("speaking");
            const r = p.getBoundingClientRect();
            if (r.top < headerBottom() || r.bottom > innerHeight - 60)
              p.scrollIntoView({ behavior: "smooth", block: "center" });
          };
        if (i === list.length - 1 && j === all.length - 1)
          u.onend = () => {
            if (speaking) stop();
          };
        synth.speak(u);
      });
    });
  };
  aloud.addEventListener("click", () => (speaking ? stop() : start()));
  addEventListener("pagehide", () => synth.cancel());
})();
