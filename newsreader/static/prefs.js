// The reader's own records, kept in this browser and shared by every page: 表示しない語・媒体 (a cookie the server reads
// for the lists), 新着を知らせる語 (polled while the site is open), 読書の記録 (each article opened, and how long it
// was looked at), 端末間の同期 (a sync code; library/sync.py) and オフライン保存 (the service worker, sw.js).
(() => {
  "use strict";
  const T = NR.t;
  const meta = (name) => document.querySelector(`meta[name="${name}"]`)?.content || "";
  const base = meta("app-base");
  const csrf = meta("csrf-token");
  const visitor = Boolean(meta("site-visitor"));

  const store = {
    get(key, fallback) {
      try {
        const value = JSON.parse(localStorage.getItem(key));
        return value ?? fallback;
      } catch (_) {
        return fallback;
      }
    },
    set(key, value) {
      try {
        localStorage.setItem(key, JSON.stringify(value));
        return true;
      } catch (_) {
        return false; // storage off (private mode, blocked): nothing is kept
      }
    },
  };
  NR.store = store;
  const list = (key) => {
    const value = store.get(key, []);
    return Array.isArray(value) ? value : [];
  };
  const words = (key) => list(key).filter((w) => typeof w === "string" && w);
  const stamp = (name) => {
    const stamps = store.get("newsbridge-stamps", {});
    stamps[name] = Date.now();
    store.set("newsbridge-stamps", stamps);
  };

  // ---- 表示しない語・媒体: one cookie ({w: words, s: outlets}) the server reads when it makes a list ----
  const MUTE_COOKIE = "newsbridge-mute";
  const readMute = () => {
    const raw = document.cookie.split("; ").find((c) => c.startsWith(MUTE_COOKIE + "="));
    try {
      const value = raw ? JSON.parse(decodeURIComponent(raw.slice(MUTE_COOKIE.length + 1))) : {};
      return {
        w: Array.isArray(value.w) ? value.w.filter((x) => typeof x === "string") : [],
        s: Array.isArray(value.s) ? value.s.filter((x) => typeof x === "string") : [],
      };
    } catch (_) {
      return { w: [], s: [] };
    }
  };
  const writeMute = (mute) => {
    const empty = !mute.w.length && !mute.s.length;
    document.cookie = `${MUTE_COOKIE}=${encodeURIComponent(JSON.stringify({ w: mute.w.slice(0, 20), s: mute.s.slice(0, 20) }))}; path=${base || "/"}; max-age=${empty ? 0 : 31536000}; samesite=lax`;
  };

  // ---- 分野ごとの紙面: the kinds of news on the front page, a cookie the server reads ([] or no cookie: all) ----
  const SECTIONS_COOKIE = "newsbridge-sections";
  const picker = document.getElementById("pick-sections");
  if (picker) {
    const button = document.querySelector("[data-pick-sections]");
    button?.addEventListener("click", () => {
      picker.hidden = !picker.hidden;
      button.setAttribute("aria-expanded", String(!picker.hidden));
      if (!picker.hidden) picker.querySelector("input")?.focus();
    });
    picker.addEventListener("submit", (event) => {
      event.preventDefault();
      const boxes = [...picker.querySelectorAll('input[type="checkbox"]')];
      const chosen = boxes.filter((box) => box.checked).map((box) => box.value);
      const all = !chosen.length || chosen.length === boxes.length;
      document.cookie = `${SECTIONS_COOKIE}=${encodeURIComponent(JSON.stringify(all ? [] : chosen))}; path=${base || "/"}; max-age=${all ? 0 : 31536000}; samesite=lax`;
      const here = new URL(location.href);
      here.hash = "kinds-head";
      history.replaceState(null, "", here);
      location.reload();
    });
  }

  const sameWord = (a, b) => a.toLowerCase() === b.toLowerCase();
  const addWord = (items, word) => [word, ...items.filter((w) => !sameWord(w, word))].slice(0, 20);

  // ---- 新着を知らせる語 ----
  const ALERTS = "newsbridge-alerts";
  const ALERT_SINCE = "newsbridge-alerts-since";
  const ALERT_SEEN = "newsbridge-alerts-seen";
  const iso = (ms) => new Date(ms).toISOString().replace(/\.\d+Z$/, "Z");
  // Articles come in up to some hours after they were published: each check looks back this far and
  // leaves out the ones already told about.
  const LOOK_BACK = 6 * 3600 * 1000;

  const renderAlertList = () => {
    const ul = document.querySelector('[data-pref-list="alerts"]');
    if (!ul) return;
    ul.replaceChildren(
      ...words(ALERTS).map((word) => {
        const li = document.createElement("li");
        const span = document.createElement("span");
        span.textContent = word;
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "pref-remove";
        remove.dataset.prefRemove = "alerts";
        remove.dataset.value = word;
        remove.setAttribute("aria-label", T("「{q}」を外す", { q: word }));
        remove.textContent = "×";
        li.append(span, remove);
        return li;
      }),
    );
    const notify = document.getElementById("alerts-notify");
    if (notify)
      notify.hidden = !(words(ALERTS).length && "Notification" in window && Notification.permission === "default");
  };
  const alertButtons = () =>
    document.querySelectorAll("[data-alert-word]").forEach((button) => {
      const on = words(ALERTS).some((w) => sameWord(w, button.dataset.alertWord));
      button.setAttribute("aria-pressed", String(on));
      button.textContent = on ? T("知らせる（やめる）") : T("新着を知らせる");
    });

  const fetchAlerts = async (since, list) => {
    const query = list.map((w) => "w=" + encodeURIComponent(w)).join("&");
    const response = await fetch(`${base}/api/alerts?since=${encodeURIComponent(since)}&${query}`, {
      cache: "no-store",
      credentials: "same-origin",
    });
    if (!response.ok) throw new Error(String(response.status));
    return (await response.json()).alerts || [];
  };
  // Everything already there when a word is added counts as seen: only what comes in after is new.
  const primeAlerts = async (word) => {
    try {
      const found = await fetchAlerts(iso(Date.now() - LOOK_BACK), [word]);
      const seen = list(ALERT_SEEN);
      found.forEach((entry) => entry.items.forEach((item) => seen.unshift(item.id)));
      store.set(ALERT_SEEN, [...new Set(seen)].slice(0, 500));
    } catch (_) {
      /* offline: the next check counts them */
    }
  };
  let alertNotice = null;
  const showAlert = (fresh) => {
    if (!alertNotice) {
      alertNotice = document.createElement("a");
      alertNotice.className = "fresh-notice alert-notice";
      document.body.appendChild(alertNotice);
    }
    const first = fresh[0];
    const count = fresh.reduce((n, entry) => n + entry.items.length, 0);
    alertNotice.href = `${base}/?q=${encodeURIComponent(first.word)}`;
    alertNotice.textContent =
      fresh.length > 1
        ? T("「{q}」ほかの新着 {count} 件", { q: first.word, count })
        : T("「{q}」の新着 {count} 件", { q: first.word, count });
  };
  const notifyDevice = async (fresh) => {
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    const registration = await navigator.serviceWorker?.getRegistration?.(base + "/").catch(() => null);
    for (const entry of fresh) {
      const item = entry.items[0];
      const title = T("「{q}」の新着 {count} 件", { q: entry.word, count: entry.items.length });
      const options = {
        body: `${item.outlet} · ${item.title}`,
        tag: "newsbridge-" + entry.word,
        data: { url: item.url },
      };
      try {
        if (registration) await registration.showNotification(title, options);
        else new Notification(title, options).onclick = () => location.assign(item.url);
      } catch (_) {
        /* not allowed here */
      }
    }
  };
  const checkAlerts = async () => {
    const list_ = words(ALERTS);
    if (!list_.length || document.visibilityState !== "visible") return;
    const last = Date.parse(store.get(ALERT_SINCE, "")) || Date.now();
    try {
      const found = await fetchAlerts(iso(last - LOOK_BACK), list_);
      const seen = new Set(list(ALERT_SEEN));
      const fresh = found
        .map((entry) => ({ ...entry, items: entry.items.filter((item) => !seen.has(item.id)) }))
        .filter((entry) => entry.items.length);
      store.set(ALERT_SINCE, iso(Date.now()));
      if (!fresh.length) return;
      store.set(ALERT_SEEN, [...fresh.flatMap((entry) => entry.items.map((item) => item.id)), ...seen].slice(0, 500));
      showAlert(fresh);
      notifyDevice(fresh);
    } catch (_) {
      /* offline: try again later */
    }
  };
  if (words(ALERTS).length) {
    setTimeout(checkAlerts, 4000);
    setInterval(checkAlerts, 5 * 60 * 1000);
    document.addEventListener("visibilitychange", checkAlerts);
  }

  const changed = () => NR.sync?.soon();
  const setAlerts = async (next, added) => {
    store.set(ALERTS, next.slice(0, 10));
    stamp("alerts");
    if (added) await primeAlerts(added);
    if (!store.get(ALERT_SINCE, "")) store.set(ALERT_SINCE, iso(Date.now()));
    renderAlertList();
    alertButtons();
    changed();
  };

  renderAlertList();
  alertButtons();
  document.addEventListener("submit", async (event) => {
    const form = event.target.closest?.("[data-pref-add]");
    if (!form) return;
    event.preventDefault();
    const input = form.querySelector("input");
    const word = input.value.split(/\s+/).join(" ").trim();
    if (!word) return;
    if (form.dataset.prefAdd === "mute") {
      const mute = readMute();
      mute.w = addWord(mute.w, word);
      writeMute(mute);
      stamp("mute");
      changed();
      location.reload();
    } else {
      if (words(ALERTS).length >= 10 && !words(ALERTS).some((w) => sameWord(w, word))) {
        input.setCustomValidity(T("知らせる語は {count} 件までです。どれかを外してください。", { count: 10 }));
        input.reportValidity();
        return;
      }
      input.value = "";
      await setAlerts(addWord(words(ALERTS), word), word);
    }
  });
  document.addEventListener("input", (event) => event.target.setCustomValidity?.(""));
  document.addEventListener("click", async (event) => {
    const remove = event.target.closest?.("[data-pref-remove]");
    if (remove) {
      const value = remove.dataset.value;
      if (remove.dataset.prefRemove === "mute") {
        const mute = readMute();
        mute.w = mute.w.filter((w) => !sameWord(w, value));
        writeMute(mute);
        stamp("mute");
        changed();
        location.reload();
      } else await setAlerts(words(ALERTS).filter((w) => !sameWord(w, value)));
      return;
    }
    const muteWord = event.target.closest?.("[data-mute-word]");
    if (muteWord) {
      const mute = readMute();
      mute.w = addWord(mute.w, muteWord.dataset.muteWord);
      writeMute(mute);
      stamp("mute");
      changed();
      muteWord.disabled = true;
      muteWord.textContent = T("一覧に出しません");
      return;
    }
    const alertWord = event.target.closest?.("[data-alert-word]");
    if (alertWord) {
      const word = alertWord.dataset.alertWord;
      const on = words(ALERTS).some((w) => sameWord(w, word));
      await setAlerts(
        on ? words(ALERTS).filter((w) => !sameWord(w, word)) : addWord(words(ALERTS), word),
        on ? "" : word,
      );
      if (!on && "Notification" in window && Notification.permission === "default")
        Notification.requestPermission().catch(() => {});
      return;
    }
    if (event.target.closest?.("#alerts-notify")) {
      Notification.requestPermission()
        .catch(() => {})
        .finally(renderAlertList);
      return;
    }
    if (event.target.closest?.("[data-open-prefs]")) {
      const details = document.getElementById("list-prefs");
      if (details) details.open = true;
    }
  });
  document.addEventListener("change", (event) => {
    if (!event.target.matches?.("[data-pref-source]")) return;
    const mute = readMute();
    const name = event.target.value;
    mute.s = event.target.checked ? [name, ...mute.s.filter((s) => s !== name)] : mute.s.filter((s) => s !== name);
    writeMute(mute);
    stamp("mute_sources");
    changed();
    location.reload();
  });
  // ---- OPML を読み込む (/outlets): the reader's feed list is read here, never sent; the outlets of
  // this site found in it (by the hosts in /feeds.opml) can become the only ones in the list ----
  const hostsOf = (doc) =>
    [...doc.querySelectorAll("outline")].flatMap((o) =>
      ["xmlUrl", "htmlUrl"].map((key) => {
        try {
          return new URL(o.getAttribute(key) || "").hostname.replace(/^www\./, "");
        } catch (_) {
          return "";
        }
      }),
    );
  let opmlChosen = [];
  document.addEventListener("change", async (event) => {
    const input = event.target.closest?.("[data-opml-import]");
    if (!input || !input.files?.[0]) return;
    const box = document.querySelector("[data-opml-result]");
    const found = document.querySelector("[data-opml-found]");
    const apply = document.querySelector("[data-opml-apply]");
    const parse = (text) => new DOMParser().parseFromString(text, "text/xml");
    try {
      const theirs = new Set(hostsOf(parse(await input.files[0].text())).filter(Boolean));
      const ours = parse(await (await fetch(input.dataset.opmlUrl)).text());
      const outlets = new Map();
      for (const o of ours.querySelectorAll("outline[hosts]")) {
        const name = o.getAttribute("text");
        const hosts = [o.getAttribute("hosts"), o.getAttribute("xmlUrl")].join(" ").split(" ");
        for (const h of hosts) {
          let host = h;
          try {
            if (h.includes("/")) host = new URL(h).hostname;
          } catch (_) {
            host = "";
          }
          if (host) outlets.set(name, [...(outlets.get(name) || []), host.replace(/^www\./, "")]);
        }
      }
      opmlChosen = [...outlets].filter(([, hosts]) => hosts.some((h) => theirs.has(h))).map(([name]) => name);
      box.hidden = false;
      NR.put(
        found,
        opmlChosen.length
          ? T("このサイトにある媒体: {names}", { names: opmlChosen.join(", ") })
          : T("このサイトにある媒体は見つかりませんでした。"),
      );
      apply.hidden = !opmlChosen.length;
      apply.dataset.others = JSON.stringify([...outlets.keys()].filter((n) => !opmlChosen.includes(n)));
    } catch (_) {
      box.hidden = false;
      found.textContent = T("OPML を読めませんでした。");
      apply.hidden = true;
    }
    input.value = "";
  });
  document.addEventListener("click", (event) => {
    const apply = event.target.closest?.("[data-opml-apply]");
    if (!apply || !opmlChosen.length) return;
    const mute = readMute();
    mute.s = JSON.parse(apply.dataset.others || "[]");
    writeMute(mute);
    stamp("mute_sources");
    changed();
    location.href = apply.closest("[data-opml-result]").dataset.listUrl || "./";
  });
  // 絞り込み: the choices left at すべて are not put in the address
  document.addEventListener("submit", (event) => {
    const form = event.target.closest?.("form[data-drop-empty]");
    if (!form) return;
    form.querySelectorAll("select").forEach((select) => (select.disabled = !select.value));
    setTimeout(() => form.querySelectorAll("select").forEach((select) => (select.disabled = false)));
  });

  // ---- 読書の記録: each article opened, with how long it was looked at (only while the page was visible) ----
  const LOG = "newsbridge-read-log";
  const article = document.getElementById("save-article");
  const about = document.getElementById("article-actions");
  if (article?.dataset.id) {
    const entry = {
      i: Number(article.dataset.id),
      t: Date.now(),
      s: about?.dataset.source || "",
      m: Number(about?.dataset.minutes) || 1,
      d: 0,
    };
    let shownSince = document.visibilityState === "visible" ? Date.now() : 0;
    let seconds = 0;
    const record = () => {
      if (shownSince) seconds += (Date.now() - shownSince) / 1000;
      shownSince = document.visibilityState === "visible" ? Date.now() : 0;
      entry.d = Math.min(7200, Math.round(seconds));
      const log = list(LOG).filter((e) => !(e.i === entry.i && e.t === entry.t));
      store.set(LOG, [entry, ...log].slice(0, 2000));
    };
    record();
    document.addEventListener("visibilitychange", record);
    addEventListener("pagehide", () => {
      record();
      changed();
    });
  }

  const statsRoot = document.getElementById("reading-stats");
  const drawStats = () => {
    const log = list(LOG).filter((e) => Number.isInteger(e.i) && Number.isInteger(e.t));
    const empty = document.getElementById("reading-stats-empty");
    statsRoot.hidden = !log.length;
    if (empty) empty.hidden = Boolean(log.length);
    if (!log.length) return;
    const clear = document.getElementById("reading-stats-clear");
    if (clear) clear.hidden = false; // nothing to clear for a first visitor
    const day = (t) => new Date(t).toLocaleDateString(NR.lang, { month: "numeric", day: "numeric" });
    const dayKey = (t) => {
      const d = new Date(t);
      return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
    };
    const now = Date.now();
    const week = log.filter((e) => now - e.t < 7 * 86400000);
    const minutes = Math.round(week.reduce((n, e) => n + (e.d || 0), 0) / 60);
    const days = new Set(log.map((e) => dayKey(e.t)));
    let streak = 0;
    for (let t = now; days.has(dayKey(t)); t -= 86400000) streak += 1;
    const set = (name, text) => {
      const node = statsRoot.querySelector(`[data-stat="${name}"]`);
      if (node) node.textContent = text;
    };
    set("week", T("{count} 本", { count: week.length }));
    set("minutes", T("{n} 分", { n: minutes }));
    set("streak", T("{n} 日", { n: streak }));
    set("total", T("{count} 本", { count: new Set(log.map((e) => e.i)).size }));
    const bars = (name, rows) => {
      const ol = statsRoot.querySelector(`[data-chart="${name}"]`);
      if (!ol) return;
      const most = Math.max(1, ...rows.map((r) => r.n));
      ol.replaceChildren(
        ...rows.map((row) => {
          const li = document.createElement("li");
          const label = document.createElement("span");
          label.className = "stat-label";
          label.textContent = row.label;
          const bar = document.createElement("span");
          bar.className = "stat-bar";
          const fill = document.createElement("span");
          fill.className = "stat-fill";
          if (row.lang) fill.dataset.lang = row.lang;
          fill.style.width = `${(100 * row.n) / most}%`;
          bar.append(fill);
          const n = document.createElement("span");
          n.className = "stat-n";
          n.textContent = String(row.n);
          li.append(label, bar, n);
          return li;
        }),
      );
    };
    const dayRows = [];
    for (let back = 13; back >= 0; back -= 1) {
      const t = now - back * 86400000;
      dayRows.push({ label: day(t), n: log.filter((e) => dayKey(e.t) === dayKey(t)).length });
    }
    bars("days", dayRows);
    const outlets = {};
    log.forEach((e) => (outlets[e.s || ""] = (outlets[e.s || ""] || 0) + 1));
    const known = JSON.parse(statsRoot.dataset.outlets || "{}");
    bars(
      "outlets",
      Object.entries(outlets)
        .sort((a, b) => b[1] - a[1])
        .map(([source, n]) => ({
          label: known[source]?.name || source || T("未分類"),
          n,
          lang: known[source]?.lang || "",
        })),
    );
    const hours = Array.from({ length: 8 }, (_, k) => ({ label: `${k * 3}–${k * 3 + 3}`, n: 0 }));
    log.forEach((e) => (hours[Math.floor(new Date(e.t).getHours() / 3)].n += 1));
    bars("hours", hours);
  };
  if (statsRoot) {
    drawStats();
    document.getElementById("reading-stats-clear")?.addEventListener("click", (event) => {
      if (event.currentTarget.dataset.armed !== "1") {
        event.currentTarget.dataset.armed = "1";
        event.currentTarget.textContent = T("もう一度押すと消します");
        return;
      }
      store.set(LOG, []);
      drawStats();
      event.currentTarget.textContent = T("消しました");
    });
  }

  // ---- 単語帳 (a visitor's, in this browser; article_translate.js adds to it, article_extras.js marks its words) ----
  const wordList = document.getElementById("local-words");
  const drawWords = () => {
    const kept = list("newsbridge-words").filter((w) => w && typeof w.w === "string");
    document.getElementById("local-words-empty").hidden = kept.length > 0;
    wordList.replaceChildren(
      ...kept.map((word) => {
        const li = document.createElement("li");
        const term = document.createElement("strong");
        term.textContent = word.w;
        const meaning = document.createElement("span");
        meaning.textContent = word.m || "";
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "pref-remove";
        remove.setAttribute("aria-label", T("「{q}」を外す", { q: word.w }));
        remove.textContent = "×";
        remove.addEventListener("click", () => {
          store.set(
            "newsbridge-words",
            list("newsbridge-words").filter((w) => !(w.w === word.w && w.t === word.t)),
          );
          drawWords();
        });
        li.append(term, meaning, remove);
        return li;
      }),
    );
  };
  if (wordList) drawWords();

  // ---- 後で読む (a visitor's, in this browser) with the time of each change, so that devices agree ----
  const SAVED = "newsbridge-saved";
  const SAVED_MARKS = "newsbridge-saved-marks";
  NR.markSaved = (id, on) => {
    const marks = store.get(SAVED_MARKS, {});
    marks[id] = [on ? 1 : 0, Date.now()];
    store.set(SAVED_MARKS, marks);
    changed();
    NR.offline?.(`${base}/a/${id}`, on);
  };

  // ---- 端末間の同期 ----
  const SYNC = "newsbridge-sync";
  const syncInfo = () => store.get(SYNC, {});
  const localState = () => {
    const marks = store.get(SAVED_MARKS, {});
    const saved = list(SAVED).filter(Number.isInteger);
    // saved before marks were kept: counted as saved now
    saved.forEach((id) => {
      if (!marks[id]) marks[id] = [1, Date.now()];
    });
    const mute = readMute();
    return {
      saved: marks,
      read: list("newsbridge-read").filter(Number.isInteger),
      log: list(LOG),
      mute: mute.w,
      mute_sources: mute.s,
      alerts: words(ALERTS),
      stamps: store.get("newsbridge-stamps", {}),
    };
  };
  const applyState = (state) => {
    const saved = Object.entries(state.saved || {})
      .filter(([, mark]) => mark[0] === 1)
      .sort((a, b) => b[1][1] - a[1][1])
      .map(([id]) => Number(id));
    store.set(SAVED_MARKS, state.saved || {});
    store.set(SAVED, saved.slice(0, 200));
    store.set("newsbridge-read", (state.read || []).slice(0, 1000));
    store.set(LOG, (state.log || []).slice(0, 2000));
    const lists = state.lists || {};
    const stamps = store.get("newsbridge-stamps", {});
    for (const name of ["mute", "mute_sources", "alerts"]) if (lists[name]) stamps[name] = lists[name].t;
    store.set("newsbridge-stamps", stamps);
    if (lists.alerts) store.set(ALERTS, lists.alerts.items);
    if (lists.mute || lists.mute_sources)
      writeMute({ w: lists.mute?.items || readMute().w, s: lists.mute_sources?.items || readMute().s });
  };
  const syncRequest = async (body) => {
    const response = await fetch(base + "/api/sync", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || T("同期できませんでした。時間をおいて試してください。"));
      error.status = response.status;
      throw error;
    }
    return payload;
  };
  const syncNow = async (code) => {
    const payload = await syncRequest({ code: code ?? syncInfo().code ?? "", state: localState() });
    applyState(payload.state);
    store.set(SYNC, { code: payload.code, at: Date.now() });
    return payload;
  };
  let syncTimer = 0;
  NR.sync = {
    soon() {
      if (!syncInfo().code) return;
      clearTimeout(syncTimer);
      syncTimer = setTimeout(() => syncNow().catch(() => {}), 1500);
    },
  };
  // a page opened a while after the last exchange brings this device up to date
  if (visitor && syncInfo().code && Date.now() - (syncInfo().at || 0) > 10 * 60 * 1000)
    syncNow()
      .then(() => {
        if (document.getElementById("local-saved")) location.reload();
      })
      .catch((error) => {
        if (error.status === 404) store.set(SYNC, {});
      });

  const box = document.getElementById("sync-box");
  if (box) {
    const status = document.getElementById("sync-status");
    const show = () => {
      const info = syncInfo();
      document.getElementById("sync-off").hidden = Boolean(info.code);
      document.getElementById("sync-on").hidden = !info.code;
      if (info.code) {
        document.getElementById("sync-code").textContent = info.code.replace(/(.{4})(?=.)/g, "$1-");
        document.getElementById("sync-when").textContent = info.at
          ? T("最後に同期: {when}", {
              when: new Date(info.at).toLocaleString(NR.lang, { dateStyle: "short", timeStyle: "short" }),
            })
          : "";
      }
    };
    const run = async (work, done) => {
      status.textContent = T("同期しています…");
      try {
        await work();
        NR.put(status, done);
        show();
        setTimeout(() => location.reload(), 600);
      } catch (error) {
        NR.put(status, error.message);
      }
    };
    show();
    document
      .getElementById("sync-create")
      .addEventListener("click", () =>
        run(() => syncNow(""), T("同期コードを作りました。ほかの端末の「保存」ページでこのコードを入れてください。")),
      );
    document.getElementById("sync-join").addEventListener("submit", (event) => {
      event.preventDefault();
      const code = document.getElementById("sync-code-input").value.replace(/[\s-]/g, "").toUpperCase();
      run(() => syncNow(code), T("つなぎました。この端末の記録もコードに足しました。"));
    });
    document.getElementById("sync-now").addEventListener("click", () => run(() => syncNow(), T("同期しました。")));
    document.getElementById("sync-copy").addEventListener("click", () =>
      navigator.clipboard?.writeText(syncInfo().code || "").then(
        () => (status.textContent = T("コピーしました")),
        () => {},
      ),
    );
    document.getElementById("sync-leave").addEventListener("click", () => {
      store.set(SYNC, {});
      NR.put(status, T("この端末の同期をやめました（記録はこの端末に残ります）。"));
      show();
    });
    document.getElementById("sync-delete").addEventListener("click", (event) => {
      if (event.currentTarget.dataset.armed !== "1") {
        event.currentTarget.dataset.armed = "1";
        event.currentTarget.textContent = T("もう一度押すと消します");
        return;
      }
      run(async () => {
        await syncRequest({ code: syncInfo().code, forget: true });
        store.set(SYNC, {});
      }, T("同期コードを消しました。"));
    });
    // a link with ?sync=<code> (from another device) fills in the code
    const fromLink = new URLSearchParams(location.search).get("sync");
    if (fromLink && !syncInfo().code) document.getElementById("sync-code-input").value = fromLink;
  }

  // ---- オフライン保存: the service worker keeps saved articles (and the ones opened lately) on this device ----
  const swUrl = meta("sw-url");
  if ("serviceWorker" in navigator && swUrl && window.isSecureContext) {
    const register = () => navigator.serviceWorker.register(swUrl, { scope: base + "/" }).catch(() => null);
    const ready = new Promise((resolve) => {
      if (document.readyState === "complete") setTimeout(() => resolve(register()), 1000);
      else addEventListener("load", () => setTimeout(() => resolve(register()), 1000), { once: true });
    });
    NR.offline = async (url, keep) => {
      const registration = await ready;
      const worker = registration?.active || navigator.serviceWorker.controller;
      worker?.postMessage({ type: keep ? "keep" : "drop", url });
    };
    // the visitor's saved list (and the owner's) is kept offline from the 保存 page too
    ready.then(() => {
      const ids = visitor
        ? list(SAVED)
        : [...document.querySelectorAll(".card-grid a.card[data-id]")].map((a) => Number(a.dataset.id));
      if (document.querySelector(".my-tabs") && ids.length)
        navigator.serviceWorker.controller?.postMessage({ type: "keep-all", urls: ids.map((id) => `${base}/a/${id}`) });
    });
  }
  const offlineList = document.getElementById("offline-list");
  if (offlineList && "caches" in window) {
    (async () => {
      const rows = [];
      for (const name of ["nb-kept", "nb-pages"]) {
        const cache = await caches.open(name);
        for (const request of await cache.keys()) {
          if (!/\/a\/\d+$/.test(new URL(request.url).pathname) || rows.some((r) => r.url === request.url)) continue;
          const html = await (await cache.match(request))?.text();
          const page = new DOMParser().parseFromString(html || "", "text/html");
          const h1 = page.querySelector("h1");
          h1?.querySelectorAll("wbr").forEach((wbr) => wbr.replaceWith("\u200b"));
          const title = h1?.textContent || request.url;
          rows.push({
            url: request.url,
            kept: name === "nb-kept",
            title: title.replaceAll("\u200b", ""),
            phrases: title.split("\u200b"),
            lang: h1?.lang || "",
            outlet: page.querySelector(".article-meta span")?.textContent.split(" · ")[0] || "",
          });
        }
      }
      offlineList.removeAttribute("aria-busy");
      document.getElementById("offline-empty").hidden = rows.length > 0;
      offlineList.replaceChildren(
        ...rows.map((row) => {
          const li = document.createElement("li");
          const a = document.createElement("a");
          a.href = row.url;
          const badge = document.createElement("span");
          badge.className = "badge";
          badge.textContent = row.outlet;
          const title = document.createElement("span");
          title.className = "story-title";
          NR.phrased(title, row.phrases, row.title);
          if (row.lang) title.lang = row.lang;
          a.append(badge, title);
          if (row.kept) {
            const mark = document.createElement("span");
            mark.className = "saved-mark";
            mark.textContent = T("保存済み");
            a.append(mark);
          }
          li.append(a);
          return li;
        }),
      );
    })().catch(() => offlineList.removeAttribute("aria-busy"));
  }
})();
