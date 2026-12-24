// 読み方診断（/survey）: 設問は survey-data.js、出し方は survey.js。読書の記録（prefs.js）から言えることを添える。
(() => {
  "use strict";
  const el = document.getElementById("survey");
  const Survey = window.Survey;
  if (!el || !Survey || !window.SURVEY) return;

  /** この端末で開いた記事のうち、いちばん多い媒体。10 本までは傾向と言えないので出さない。 */
  function facts() {
    let log;
    try {
      log = JSON.parse(localStorage.getItem("newsbridge-read-log") || "[]");
    } catch (_) {
      return [];
    }
    if (!Array.isArray(log) || log.length < 10) return [];
    const outlets = {};
    for (const one of log) if (one && typeof one.s === "string" && one.s) outlets[one.s] = (outlets[one.s] || 0) + 1;
    const [top] = Object.entries(outlets).sort((a, b) => b[1] - a[1]);
    if (!top) return [];
    const names = JSON.parse(el.dataset.outlets || "{}");
    const name = names[top[0]] || top[0];
    const share = Math.round((top[1] / log.length) * 100);
    const out = [
      [
        `開いた記事 ${log.length} 本のうち、いちばん多いのは${name}（${share}%）です。`,
        `연 기사 ${log.length}편 가운데 가장 많은 곳은 ${name}(${share}%)입니다.`,
        `Of the ${log.length} articles you opened, most are from ${name} (${share}%).`,
        `你開過的 ${log.length} 篇報導中，最多的是${name}（${share}%）。`,
      ],
    ];
    if (share >= 60)
      out.push([
        "1 つの媒体に寄っています。同じ出来事を別の媒体でも読むと、書かれていないことに気づけます。",
        "한 매체에 치우쳐 있습니다. 같은 일을 다른 매체로도 읽으면 빠진 내용을 알아챌 수 있습니다.",
        "That leans on one outlet. Reading the same event elsewhere shows you what one report leaves out.",
        "你偏向單一媒體。同一事件也看看其他媒體，就能發現其中沒寫到的部分。",
      ]);
    return out;
  }

  /** 7 日間の課題のうち、読書の記録から終わったとわかるもの（計画を始めてから開いた記事で見る）。 */
  function done(task, since) {
    let log;
    try {
      log = JSON.parse(localStorage.getItem("newsbridge-read-log") || "[]");
    } catch (_) {
      return false;
    }
    const lately = Array.isArray(log) ? log.filter((one) => one && one.t >= since) : [];
    if (task.id === "slow") return lately.some((one) => one.d >= 180);
    if (task.id === "three") return new Set(lately.map((one) => one.s).filter(Boolean)).size >= 3;
    return false;
  }

  Survey.mount(el, window.SURVEY, { base: el.dataset.base, home: el.dataset.home, facts, done });
})();
