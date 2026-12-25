// Small behaviours every page shares. No inline scripts (CSP), no dependencies.
(() => {
  "use strict";
  const T = NR.t; // a text in the page's language (i18n.js)
  // the path the site is served under ("/news" behind the front page; "" on its own)
  const base = document.querySelector('meta[name="app-base"]')?.content || "";

  // 1. Images that cannot be fetched (offline, removed upstream) must not leave a broken-image
  //    icon or an empty grey box: cards fall back to the site initial, article figures disappear.
  const dropBrokenImage = (img) => {
    const card = img.closest(".card-thumb");
    if (card) {
      const fallback = document.createElement("span");
      fallback.className = "thumb-fallback";
      fallback.textContent = card.dataset.initial || "N";
      img.replaceWith(fallback);
      return;
    }
    const thumb = img.closest(".story-thumb");
    if (thumb) {
      thumb.remove();
      return;
    }
    const item = img.closest(".story-item");
    if (item) {
      item.classList.remove("with-thumb");
      img.remove();
      return;
    }
    const figure = img.closest(".article-images figure");
    if (figure) {
      const gallery = figure.parentElement;
      figure.remove();
      if (gallery && !gallery.querySelector("figure")) gallery.remove();
    }
  };
  document.addEventListener(
    "error",
    (event) => {
      if (event.target instanceof HTMLImageElement) dropBrokenImage(event.target);
    },
    true,
  );
  // this script is deferred: an image that failed while the page was still parsing fired its error
  // before the listener existed
  document.querySelectorAll("img").forEach((img) => {
    if (img.complete && img.naturalWidth === 0 && img.getAttribute("src")) dropBrokenImage(img);
  });

  // 1b. A long caption under the lead image is cut to two lines on phones; a tap shows it all.
  document.addEventListener("click", (event) => {
    const caption = event.target.closest?.(".lead-image figcaption");
    if (caption) caption.classList.toggle("full");
  });

  // 1c. A page left open on the phone while a new version was deployed: offer a reload when the
  //     page is looked at again (one small request, only when the tab becomes visible).
  const pageVersion = document.querySelector('meta[name="app-version"]')?.content || "";
  let versionNotice = null;
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState !== "visible" || !pageVersion || versionNotice) return;
    try {
      const response = await fetch(base + "/api/version", { cache: "no-store", credentials: "same-origin" });
      const { version } = await response.json();
      if (!version || version === pageVersion) return;
      versionNotice = document.createElement("button");
      versionNotice.type = "button";
      versionNotice.className = "version-notice";
      versionNotice.textContent = T("新しい版になりました。押すと再読み込み");
      versionNotice.addEventListener("click", () => location.reload());
      document.body.appendChild(versionNotice);
    } catch (_) {
      /* offline or restarting: try again next time */
    }
  });

  // 1d. The reader's own time zone, for the times on the pages (web/zones.py): the server knows it from the next page on.
  const zoneHere = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zoneHere && !document.cookie.split("; ").includes(`newsbridge-zone=${zoneHere}`)) {
    const secure = location.protocol === "https:" ? "; secure" : "";
    document.cookie = `newsbridge-zone=${zoneHere}; path=${base}/; max-age=31536000; samesite=lax${secure}`;
  }

  // 1e. The masthead's clocks: the time in the outlets' cities, kept going (the server wrote the time it was made at).
  const clocks = [...document.querySelectorAll(".clocks time")].map((time) => {
    const zone = { hour: "2-digit", minute: "2-digit", timeZone: time.dataset.zone };
    const format = new Intl.DateTimeFormat("en-GB", zone);
    return () => (time.textContent = format.format(new Date()));
  });
  if (clocks.length) {
    const show = () => clocks.forEach((write) => write());
    const tick = () => {
      show();
      setTimeout(tick, 60050 - (Date.now() % 60000));
    };
    document.addEventListener("visibilitychange", show);
    tick();
  }

  // 1f. On phones the outlets, topics and periods are rows that slide sideways: each page starts them at their left
  //     end, so the chosen one is brought into view.
  document.querySelectorAll(".chips, .genre-row").forEach((row) => {
    const chosen = row.querySelector("[aria-current]");
    if (!chosen || row.scrollWidth <= row.clientWidth) return;
    const left = chosen.offsetLeft - (chosen.offsetParent === row ? 0 : row.offsetLeft);
    if (left + chosen.offsetWidth > row.clientWidth) row.scrollLeft = left - (row.clientWidth - chosen.offsetWidth) / 2;
  });

  // 2. Theme: automatic (follow the OS) -> light -> dark -> automatic. The choice lives in
  //    localStorage("theme"); the inline boot script in <head> applies it before first paint.
  //    The button names what it changes (ダークモード 自動 / オフ / オン), and its spoken name starts
  //    with those same words.
  const THEMES = { auto: T("自動"), light: T("オフ"), dark: T("オン") };
  const toggle = document.getElementById("theme-toggle");
  const root = document.documentElement;
  const readTheme = () => {
    try {
      return localStorage.getItem("theme") || "auto";
    } catch (_) {
      return root.dataset.theme || "auto";
    }
  };
  const applyTheme = (theme) => {
    if (theme === "light" || theme === "dark") root.dataset.theme = theme;
    else delete root.dataset.theme;
    // Phone browsers colour their toolbar from theme-color; follow a forced choice there too.
    document.querySelectorAll('meta[name="theme-color"]').forEach((meta) => {
      const forDark = theme === "auto" ? meta.media.includes("dark") : theme === "dark";
      meta.content = forDark ? "#0f0f10" : "#fbfbfa"; // the page's ground (base.html, product.css)
    });
    if (toggle) {
      const label = THEMES[theme] || THEMES.auto;
      toggle.textContent = T("ダークモード {state}", { state: label });
      toggle.setAttribute(
        "aria-label",
        label === THEMES.auto
          ? T("ダークモード 自動（端末の設定に合わせる）、押すと切り替え")
          : T("ダークモード {state}、押すと切り替え", { state: label }),
      );
    }
  };
  applyTheme(readTheme());
  // Changed on another site of the list in another tab (they share one localStorage): follow it here too
  addEventListener("storage", (e) => {
    if (e.key === "theme" || e.key === null) applyTheme(readTheme());
  });
  if (toggle) {
    toggle.addEventListener("click", () => {
      const order = ["auto", "light", "dark"];
      const next = order[(order.indexOf(readTheme()) + 1) % order.length];
      try {
        if (next === "auto") localStorage.removeItem("theme");
        else localStorage.setItem("theme", next);
      } catch (_) {
        /* private mode */
      }
      applyTheme(next);
    });
  }

  // 2a. The language menu (base.html): closed by a click elsewhere or Escape (back on its button), as on
  //     every site of the list.
  const langMenu = document.querySelector("details.lang");
  if (langMenu) {
    document.addEventListener("click", (e) => {
      if (!langMenu.contains(e.target)) langMenu.open = false;
    });
    langMenu.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !langMenu.open) return;
      langMenu.open = false;
      langMenu.querySelector("summary").focus();
    });
  }

  // 2b. An article's "…の一覧へ戻る" goes back to the very list the reader came from (its kind of
  //     news, outlet, search and page), not to the outlet's first page.
  document.querySelectorAll("a[data-list-back]").forEach((link) => {
    try {
      const from = new URL(document.referrer);
      if (from.origin === location.origin && from.pathname === `${base}/` && from.search) {
        link.href = from.href;
        link.textContent = T("一覧へ戻る");
      }
    } catch (_) {
      /* no referrer */
    }
  });

  // 3. "今すぐ更新" on /stories: start a regrouping, poll its status, reload when done.
  const refresh = document.querySelector('[data-action="stories-refresh"]');
  if (refresh) {
    const state = refresh.parentElement.querySelector(".refresh-state");
    const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
    const say = (text) => {
      if (state) NR.put(state, text);
    };
    const poll = (tries) => {
      fetch(base + "/api/stories/status", { credentials: "same-origin", cache: "no-store" })
        .then((r) => r.json())
        .then((info) => {
          if (info.running && tries < 90) {
            setTimeout(() => poll(tries + 1), 2000);
            return;
          }
          if (info.error) {
            say(T("見出しの英訳に失敗しました（英語の見出しだけで集計）"));
            refresh.disabled = false;
            return;
          }
          location.reload();
        })
        .catch(() => {
          say(T("状態を取得できませんでした"));
          refresh.disabled = false;
        });
    };
    refresh.addEventListener("click", () => {
      refresh.disabled = true;
      say(T("集計中…"));
      fetch(base + "/api/stories/refresh", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRF-Token": csrf },
      })
        .then((r) => {
          if (r.status !== 202) throw new Error(String(r.status));
          setTimeout(() => poll(0), 1200);
        })
        .catch(() => {
          say(T("開始できませんでした"));
          refresh.disabled = false;
        });
    });
  }

  // 3a. Status page: undo every "別のニュース" / "同じニュース" correction.
  document.querySelectorAll('[data-action="stories-clear-exclusions"]').forEach((clearButton) => {
    clearButton.addEventListener("click", () => {
      const state = clearButton.parentElement.querySelector(".refresh-state");
      clearButton.disabled = true;
      if (state) state.textContent = T("取り消しています…");
      fetch(clearButton.dataset.clearUrl || base + "/api/stories/exclusions/clear", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]')?.content || "" },
      })
        .then((r) => {
          if (!r.ok) throw new Error(String(r.status));
          location.reload();
        })
        .catch(() => {
          clearButton.disabled = false;
          if (state) state.textContent = T("取り消せませんでした");
        });
    });
  });

  // 3b. Headlines in the reader's language above each original, wherever articles are listed (on unless turned off on
  //     this device; the page's inline script puts "gloss-off" on <html> before it is drawn). A page arrives with
  //     the ones already translated into its language; the rest are fetched where a translator is set up, and all of
  //     them for another 翻訳先.
  const glossed = () => [...document.querySelectorAll("a.card[data-id] h2, [data-gloss-id]")];
  if (glossed().length) {
    const GLOSS_KEY = "news-html-reader-list-gloss";
    const GLOSS = ".card-gloss, .story-gloss";
    const glossToggle = document.getElementById("gloss-toggle");
    const root = document.documentElement;
    const isOn = () => !root.classList.contains("gloss-off");
    const chosen = () => {
      try {
        const saved = localStorage.getItem("news-html-reader-translation-target");
        const menu = JSON.parse(document.querySelector('meta[name="translation-targets"]')?.content || "{}");
        return menu[saved]?.available ? saved : NR.target;
      } catch (_) {
        return NR.target;
      }
    };
    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
    const translates = Boolean(document.querySelector('meta[name="translates"]'));
    const idOf = (el) => Number(el.closest("a.card[data-id]")?.dataset.id || el.dataset.glossId);
    const glossOf = (el) => [el.previousElementSibling, el.firstElementChild].find((node) => node?.matches(GLOSS));
    const place = (el, text, phrases, lang) => {
      const line = document.createElement(el.matches("h2") ? "p" : "span");
      line.className = el.closest(".story-page, .stories-page, .timeline-page, .article")
        ? "story-gloss"
        : "card-gloss";
      line.lang = lang === "zh-hant" ? "zh-Hant" : lang; // BCP 47
      NR.phrased(line, phrases, text);
      // where the headline is the link itself (first reports, an outlet's own news) both go inside it
      if (el.matches("a")) {
        if (!el.querySelector(".original")) {
          const original = document.createElement("span");
          original.className = "original";
          original.append(...el.childNodes);
          el.append(original);
        }
        el.prepend(line);
      } else el.before(line);
    };
    let inPlace = NR.target; // the language of the ones on the page
    const fetchRest = async (asked) => {
      document.querySelectorAll(".gloss-error").forEach((node) => node.remove());
      const lang = chosen();
      if (lang !== inPlace) {
        document.querySelectorAll(GLOSS).forEach((node) => node.remove());
        inPlace = lang;
      }
      if (lang === NR.target && !translates) return; // the page has all there are
      const missing = glossed().filter((el) => !glossOf(el));
      const ids = [...new Set(missing.map(idOf).filter(Boolean))].slice(0, 200);
      if (glossToggle) glossToggle.disabled = true;
      try {
        for (let i = 0; i < ids.length && isOn(); i += 40) {
          const response = await fetch(base + "/api/translate-titles", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
            body: JSON.stringify({ ids: ids.slice(i, i + 40), target: lang, auto: true }),
          });
          const payload = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(payload.error || T("見出しを翻訳できませんでした。"));
          for (const el of missing) {
            const text = payload.translations?.[idOf(el)];
            if (text && !glossOf(el) && text !== el.textContent.trim())
              place(el, text, payload.phrases?.[idOf(el)], lang);
          }
        }
      } catch (error) {
        if (!asked) return; // the page did it by itself: the originals are there to read
        const note = document.createElement("p");
        note.className = "gloss-error hint";
        note.setAttribute("role", "status");
        NR.put(note, error.message || T("見出しを翻訳できませんでした。"));
        glossToggle.closest(".list-tools, .list-head, .story-tools, .stories-note")?.after(note);
      } finally {
        if (glossToggle) glossToggle.disabled = false;
      }
    };
    const set = (on, asked) => {
      root.classList.toggle("gloss-off", !on);
      if (glossToggle) {
        glossToggle.dataset.on = String(on);
        glossToggle.textContent = on ? T("原文の見出しだけにする") : T("見出しを訳す");
      }
      if (on) fetchRest(asked);
    };
    glossToggle?.addEventListener("click", () => {
      set(!isOn(), true);
      try {
        localStorage.setItem(GLOSS_KEY, isOn() ? "1" : "0");
      } catch (_) {
        /* private mode: for this page only */
      }
    });
    set(isOn());
  }

  // 3c. 前回からの新着: on the plain list (first page, no filter), a 新着 mark on each article and a line
  //     under the articles that came in since this device last looked at it. "Last looked" is the newest article shown,
  //     remembered when the page is left; the visit's starting point is held for the tab, so a
  //     reload or a trip to an article and back keeps the line where it was.
  const grid = document.querySelector(".card-grid");
  if (grid && !location.search.replace(/^\?/, "")) {
    const LAST_KEY = "news-html-reader-last-seen";
    const VISIT_KEY = "news-html-reader-visit-since";
    const cardsHere = [...grid.querySelectorAll("a.card[data-published]")];
    const newest =
      cardsHere
        .map((c) => c.dataset.published)
        .filter(Boolean)
        .sort()
        .pop() || "";
    let seen = "";
    try {
      seen = sessionStorage.getItem(VISIT_KEY) ?? localStorage.getItem(LAST_KEY) ?? "";
      sessionStorage.setItem(VISIT_KEY, seen);
    } catch (_) {
      seen = "";
    }
    const fresh = seen ? cardsHere.filter((c) => c.dataset.published > seen) : [];
    const firstOld = cardsHere.find((c) => c.dataset.published && c.dataset.published <= seen);
    // each new card carries the mark too, so it is seen while scrolling, not only at the line
    fresh.forEach((card) => {
      card.classList.add("is-new");
      const mark = document.createElement("span");
      mark.className = "new-mark";
      mark.textContent = T("新着");
      card.querySelector(".card-meta")?.prepend(mark);
    });
    if (fresh.length) {
      const line = document.createElement("p");
      line.className = "new-since";
      if (firstOld) {
        NR.put(line, T("ここまで前回からの新着 {count} 件", { count: fresh.length }));
        const anchorNode = firstOld.previousElementSibling?.classList.contains("day-sep")
          ? firstOld.previousElementSibling
          : firstOld;
        anchorNode.before(line);
      } else {
        // every card on this page came in since: say so above the list instead
        line.classList.add("all-new");
        NR.put(line, T("このページはすべて前回からの新着です（{count} 件）", { count: fresh.length }));
        grid.before(line);
      }
    }
    // 開いたままの一覧に、あとから入った記事の数を出す（見られている間だけ 5 分ごと＋タブに戻ったとき）
    let freshNotice = null;
    const checkFresh = async () => {
      if (!newest || document.visibilityState !== "visible") return;
      try {
        const response = await fetch(`${base}/api/version?since=${encodeURIComponent(newest)}`, {
          cache: "no-store",
          credentials: "same-origin",
        });
        const { fresh } = await response.json();
        if (!fresh) return;
        if (!freshNotice) {
          freshNotice = document.createElement("button");
          freshNotice.type = "button";
          freshNotice.className = "fresh-notice";
          freshNotice.addEventListener("click", () => location.reload());
          document.body.appendChild(freshNotice);
        }
        freshNotice.textContent = T("新着 {count} 件・押すと表示", { count: fresh });
      } catch (_) {
        /* offline: try again later */
      }
    };
    setInterval(checkFresh, 5 * 60 * 1000);
    document.addEventListener("visibilitychange", checkFresh);
    const remember = () => {
      if (newest)
        try {
          localStorage.setItem(LAST_KEY, newest);
        } catch (_) {
          /* optional */
        }
    };
    addEventListener("pagehide", remember);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") remember();
    });
  }

  // 話題を追う (D-61): follow a search from its results; stop following from the home page.
  //   A visitor's topics are kept in a cookie of their own browser (6 at most).
  const TOPICS_COOKIE = "newsbridge-topics";
  const VISITOR_TOPICS = 6;
  const visitorTopics = () => {
    const raw = document.cookie.split("; ").find((c) => c.startsWith(TOPICS_COOKIE + "="));
    try {
      const list = raw ? JSON.parse(decodeURIComponent(raw.slice(TOPICS_COOKIE.length + 1))) : [];
      return Array.isArray(list) ? list.filter((t) => typeof t === "string") : [];
    } catch (_) {
      return [];
    }
  };
  document.addEventListener("click", async (event) => {
    const button = event.target.closest?.("[data-topic-follow]");
    if (!button) return;
    const follow = button.getAttribute("aria-pressed") !== "true";
    button.disabled = true;
    try {
      if (visitor) {
        // 訪問者の話題はその人のブラウザー（クッキー）に。サーバーはトップページを作るときに読むだけ
        const topic = button.dataset.topicFollow.split(/\s+/).join(" ").trim();
        const others = visitorTopics().filter((t) => t.toLowerCase() !== topic.toLowerCase());
        if (follow && others.length >= VISITOR_TOPICS)
          throw new Error(T("追える話題は {count} 件までです。どれかを外してください。", { count: VISITOR_TOPICS }));
        const next = follow ? [topic, ...others] : others;
        document.cookie = `${TOPICS_COOKIE}=${encodeURIComponent(JSON.stringify(next))}; path=${base || "/"}; max-age=${next.length ? 31536000 : 0}; samesite=lax`;
      } else {
        const response = await fetch(base + "/api/topics", {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]')?.content || "",
          },
          body: JSON.stringify({ topic: button.dataset.topicFollow, follow }),
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.error || T("保存できませんでした。"));
      }
      const card = button.closest("[data-topic-card]");
      if (card && !follow) {
        const section = card.closest(".topics");
        card.remove();
        if (section && !section.querySelector("[data-topic-card]")) section.remove();
        return;
      }
      button.setAttribute("aria-pressed", String(follow));
      button.textContent = follow ? T("追跡中（やめる）") : T("この話題を追う");
    } catch (error) {
      button.title = error.message;
      button.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  // 同じニュース (D-72): put a similar article of another outlet into this article's group.
  //   Two taps (the first one asks), then the groups are recomputed and the group page opens.
  document.addEventListener("click", async (event) => {
    const button = event.target.closest?.(".join-button");
    if (!button) return;
    event.preventDefault();
    const label = T("同じニュース");
    if (!button.classList.contains("confirm")) {
      document.querySelectorAll(".join-button.confirm").forEach((other) => {
        other.classList.remove("confirm");
        other.textContent = label;
      });
      button.classList.add("confirm");
      button.textContent = T("まとめる（もう一度押す）");
      window.setTimeout(() => {
        if (button.isConnected && button.classList.contains("confirm") && !button.disabled) {
          button.classList.remove("confirm");
          button.textContent = label;
        }
      }, 4000);
      return;
    }
    button.disabled = true;
    button.textContent = T("まとめています…");
    try {
      const response = await fetch(base + "/api/stories/join", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]')?.content || "",
        },
        body: JSON.stringify({ id: Number(button.dataset.joinId), other: Number(button.dataset.joinOther) }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.error || T("まとめられませんでした。"));
      location.assign(payload.redirect || base + "/stories");
    } catch (error) {
      button.disabled = false;
      button.classList.remove("confirm");
      button.textContent = error.message;
    }
  });

  // 5. A visitor's own 後で読む and 既読, kept in their browser by the article page (reading.js): read
  //    articles are marked on every list, and their 保存 page lists what they saved.
  const visitor = Boolean(document.querySelector('meta[name="site-visitor"]'));
  const storedIds = (key) => {
    try {
      const list = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(list) ? list.filter(Number.isInteger) : [];
    } catch (_) {
      return [];
    }
  };
  const markRead = (card) => {
    if (card.classList.contains("is-read")) return;
    card.classList.add("is-read");
    const meta = card.querySelector(".card-meta");
    if (meta && !meta.querySelector(".read-mark")) {
      const mark = document.createElement("span");
      mark.className = "read-mark";
      mark.textContent = T("既読");
      meta.append(mark);
    }
  };
  if (visitor) {
    const read = new Set(storedIds("newsbridge-read"));
    document.querySelectorAll("a.card[data-id]").forEach((card) => {
      if (read.has(Number(card.dataset.id))) markRead(card);
    });
  }
  // 5b. 既読を隠す: the list without the articles already read (this device's choice); the button
  //     shows only when the page has a read article. A day heading with nothing left under it hides too.
  const hideRead = document.getElementById("hide-read");
  const cardGrid = document.querySelector(".card-grid");
  if (hideRead && cardGrid && cardGrid.querySelector(".card.is-read")) {
    const HIDE_KEY = "newsbridge-hide-read";
    const apply = (on) => {
      cardGrid.classList.toggle("hide-read", on);
      hideRead.textContent = on ? T("既読も表示") : T("既読を隠す");
      let heading = null;
      let shown = 0;
      const close = () => heading && heading.toggleAttribute("hidden", on && !shown);
      for (const node of cardGrid.children) {
        if (node.classList.contains("day-sep")) {
          close();
          heading = node;
          shown = 0;
        } else if (node.matches("a.card") && !node.classList.contains("is-read")) shown += 1;
      }
      close();
    };
    hideRead.hidden = false;
    hideRead.addEventListener("click", () => {
      const on = !cardGrid.classList.contains("hide-read");
      apply(on);
      try {
        localStorage.setItem(HIDE_KEY, on ? "1" : "0");
      } catch (_) {
        /* optional */
      }
    });
    let saved = null;
    try {
      saved = localStorage.getItem(HIDE_KEY);
    } catch (_) {
      /* optional */
    }
    apply(saved === "1");
  }
  const localSaved = document.getElementById("local-saved");
  if (localSaved) {
    const ids = storedIds("newsbridge-saved");
    const count = document.getElementById("local-saved-count");
    const empty = document.getElementById("local-saved-empty");
    const finish = (n) => {
      localSaved.removeAttribute("aria-busy");
      if (count) count.textContent = T("{count} 件", { count: n });
      if (empty) empty.hidden = n > 0;
    };
    const card = (item, read) => {
      const el = (tag, className, text) => {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text) node.textContent = text;
        return node;
      };
      const a = el("a", "card");
      a.href = item.url;
      a.dataset.id = item.id;
      const short = (item.source || "News").split(" ")[0];
      const thumb = el("div", "card-thumb");
      thumb.dataset.initial = short;
      thumb.dataset.lang = item.lang;
      if (item.thumb) {
        const img = el("img");
        img.src = item.thumb;
        img.alt = "";
        img.loading = "lazy";
        img.decoding = "async";
        thumb.append(img);
      } else thumb.append(el("span", "thumb-fallback", short));
      const body = el("div", "card-body");
      const meta = el("div", "card-meta");
      const badge = el("span", "badge", item.outlet);
      badge.dataset.lang = item.lang;
      meta.append(badge, el("span", "", item.time));
      body.append(meta);
      if (item.ja) {
        const gloss = NR.phrased(el("p", "card-gloss"), item.ja_phrases, item.ja);
        gloss.lang = NR.target === "zh-hant" ? "zh-Hant" : NR.target; // BCP 47
        body.append(gloss);
      }
      const title = NR.phrased(el("h2"), item.title_phrases, item.title);
      if (item.lang_tag) title.lang = item.lang_tag;
      body.append(title);
      a.append(thumb, body);
      if (read) markRead(a);
      return a;
    };
    if (!ids.length) finish(0);
    else
      fetch(`${base}/api/articles?ids=${ids.join(",")}`, { credentials: "same-origin" })
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then(({ items }) => {
          const read = new Set(storedIds("newsbridge-read"));
          localSaved.replaceChildren(...items.map((item) => card(item, read.has(item.id))));
          finish(items.length);
        })
        .catch(() => {
          localSaved.removeAttribute("aria-busy");
          const note = document.createElement("p");
          note.className = "empty";
          NR.put(note, T("保存した記事を読み込めませんでした。時間をおいて開き直してください。"));
          localSaved.replaceChildren(note);
        });
  }

  // 6. 共有: the phone's share sheet where there is one (a touch screen), else the address is copied.
  document.addEventListener("click", async (event) => {
    const button = event.target.closest?.("[data-share]");
    if (!button) return;
    const url = location.href.split("#")[0];
    const label = button.dataset.label || button.textContent;
    button.dataset.label = label;
    if (navigator.share && matchMedia("(pointer: coarse)").matches) {
      try {
        await navigator.share({ title: document.title, url });
      } catch (_) {
        /* closed without sharing */
      }
      return;
    }
    const copied = await navigator.clipboard?.writeText(url).then(
      () => true,
      () => false,
    );
    button.textContent = copied ? T("リンクをコピーしました") : T("コピーできませんでした");
    setTimeout(() => (button.textContent = label), 2200);
  });

  // 7. The words searched for (and a country's names in every language), marked in the headlines and openings of
  //    the results. Latin words from the start of a word; "US" in capitals is not the word "us" (library/search.py).
  const hits = JSON.parse(document.querySelector(".search-note[data-hits]")?.dataset.hits || "[]");
  if (hits.length) {
    const escape = (w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const anyCase = (w) =>
      [...w].map((c) => (/[a-z]/i.test(c) ? `[${c.toLowerCase()}${c.toUpperCase()}]` : escape(c))).join("");
    const found = (w) => {
      if (/[^\x20-\x7e]/.test(w)) return escape(w);
      const short = w.length <= 3 || w === w.toUpperCase();
      return `(?<![A-Za-z0-9])${short && w === w.toUpperCase() ? escape(w) : anyCase(w)}${short ? "(?![A-Za-z0-9])" : ""}`;
    };
    let pattern = null;
    try {
      const longest = [...hits].sort((a, b) => b.length - a.length);
      pattern = new RegExp(`(${longest.map(found).join("|")})`, "u");
    } catch {
      // a browser without (?<!): nothing is marked
    }
    const nodes = pattern
      ? document.querySelectorAll(".card h2, .card-lead, .card-gloss, .story-gloss, .story-title")
      : [];
    nodes.forEach((node) => {
      const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      const texts = [];
      while (walker.nextNode()) texts.push(walker.currentNode);
      texts.forEach((text) => {
        const parts = text.data.split(pattern);
        if (parts.length < 2) return;
        text.replaceWith(
          ...parts.map((part, i) => {
            if (i % 2 === 0) return document.createTextNode(part);
            const mark = document.createElement("mark");
            mark.className = "hit";
            mark.textContent = part;
            return mark;
          }),
        );
      });
    });
  }

  // 8. Keys: J / K go through the cards of a list, "/" goes to the search box, "?" lists the keys of
  //    the page (the article and comparison pages add their own: article_translate.js, stories.js).
  const typing = (target) => target.closest?.("input, textarea, select, [contenteditable]");
  let keysDialog = null;
  const keysHelp = () => {
    if (keysDialog?.open) {
      keysDialog.close();
      return;
    }
    const rows = [["?", T("この一覧を表示・閉じる")]];
    if (document.querySelector(".card-grid a.card"))
      rows.push(["J / K", T("次・前の記事を選ぶ")], ["Enter", T("選んだ記事を開く")]);
    if (document.querySelector('form[role="search"] input')) rows.push(["/", T("検索欄へ移る")]);
    if (document.getElementById("reading-content"))
      rows.push(["J / K", T("次の記事・前の記事へ")], ["B", T("対訳の表示を切り替える")], ["Esc", T("翻訳を閉じる")]);
    if (document.querySelector('meta[name="story-key"]'))
      rows.push(
        ["F", T("数字を比べる")],
        ["W", T("言葉の違い")],
        ["Q", T("発言を比べる")],
        ["T", T("時系列と媒体ごとを切り替える")],
      );
    keysDialog?.remove();
    keysDialog = document.createElement("dialog");
    keysDialog.className = "keys-dialog";
    keysDialog.setAttribute("aria-labelledby", "keys-title");
    const title = document.createElement("h2");
    title.id = "keys-title";
    title.textContent = T("キーボード操作");
    const list = document.createElement("dl");
    rows.forEach(([key, what]) => {
      const dt = document.createElement("dt");
      key.split(" / ").forEach((k, i) => {
        if (i) dt.append(" / ");
        const kbd = document.createElement("kbd");
        kbd.textContent = k;
        dt.append(kbd);
      });
      const dd = document.createElement("dd");
      dd.textContent = what;
      list.append(dt, dd);
    });
    const close = document.createElement("button");
    close.type = "button";
    close.className = "text-button";
    close.textContent = T("閉じる");
    close.addEventListener("click", () => keysDialog.close());
    keysDialog.append(title, list, close);
    keysDialog.addEventListener("click", (e) => {
      if (e.target === keysDialog) keysDialog.close(); // a click outside the box
    });
    document.body.append(keysDialog);
    keysDialog.showModal();
  };
  document.querySelector("[data-keys-help]")?.addEventListener("click", keysHelp);
  document.addEventListener("keydown", (event) => {
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return;
    if (typing(event.target)) return;
    if (event.key === "?") {
      event.preventDefault();
      keysHelp();
      return;
    }
    if (keysDialog?.open) return;
    const search = document.querySelector('form[role="search"] input[type="search"]');
    if (event.key === "/" && search) {
      event.preventDefault();
      search.focus();
      search.select();
      return;
    }
    const key = event.key.toLowerCase();
    if (key !== "j" && key !== "k") return;
    const cards = [...document.querySelectorAll(".card-grid a.card")];
    if (!cards.length) return;
    event.preventDefault();
    const at = cards.indexOf(document.activeElement);
    const next =
      at < 0
        ? key === "j"
          ? 0
          : cards.length - 1
        : Math.min(cards.length - 1, Math.max(0, at + (key === "j" ? 1 : -1)));
    cards[next].focus();
    cards[next].scrollIntoView({
      block: "nearest",
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    });
  });

  // 4. Prefetch fallback for browsers without Speculation Rules (e.g. Safari on iPhone):
  //    warm the HTTP cache for an article / comparison page when a pointer rests on its link
  //    or a finger touches it. Those pages are "Cache-Control: private, max-age=60", so the
  //    navigation that follows is served from that cache. It asks as a navigation does: the site
  //    list's server adds its parts (the search, the text size) to pages, not to what scripts read.
  if (window.HTMLScriptElement && HTMLScriptElement.supports && HTMLScriptElement.supports("speculationrules")) return;
  const warmed = new Set();
  // from the attribute: a link in a drawing (the front page's axis) has an object for its href
  const linked = (target) => {
    const a = target && target.closest ? target.closest("a[href]") : null;
    return a && new URL(a.getAttribute("href"), location.href);
  };
  // the pathname under the site's own path ("/news/a/1" behind the front page)
  const wanted = (url) =>
    url &&
    url.origin === location.origin &&
    url.pathname.startsWith(`${base}/`) &&
    /^\/(a|stories)\//.test(url.pathname.slice(base.length)) &&
    url.pathname !== location.pathname &&
    !warmed.has(url.href);
  const warm = (url) => {
    warmed.add(url.href);
    const asked = { credentials: "same-origin", headers: { Accept: "text/html,application/xhtml+xml" } };
    fetch(url, asked).catch(() => warmed.delete(url.href));
  };
  let timer = 0;
  document.addEventListener(
    "pointerover",
    (event) => {
      const url = linked(event.target);
      if (!wanted(url)) return;
      clearTimeout(timer);
      timer = setTimeout(() => warm(url), 80);
    },
    { passive: true },
  );
  document.addEventListener("pointerout", () => clearTimeout(timer), { passive: true });
  document.addEventListener(
    "touchstart",
    (event) => {
      const url = linked(event.target);
      if (wanted(url)) warm(url);
    },
    { passive: true },
  );
})();
