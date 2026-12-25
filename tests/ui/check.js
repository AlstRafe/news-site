// Every page with the made-up news (tests/ui/serve.py) in every language, on a phone, a phone with the largest text, a
// tablet and a PC, light and dark: script errors, files that are missing or refused, anything wider than the screen,
// text that is cut off or lies over other text, Japanese left in the other languages. Then what a reader does: searches,
// keeps an article, hides a word, compares outlets, shares a list between two devices, reads without a connection.
//   python tests/ui/serve.py 5077 &  node tests/ui/check.js http://127.0.0.1:5077 [--owner] [--langs=ja,ko]
// --owner: the server runs with --owner; the pages a visitor has not. --langs: these languages only.
"use strict";

const { chromium } = require("playwright");

const base = (process.argv.slice(2).find((word) => word.startsWith("http")) || "http://127.0.0.1:5077") + "/news";
const owner = process.argv.includes("--owner");
const chosen = process.argv.find((word) => word.startsWith("--langs="));
const LANGS = chosen ? chosen.slice(8).split(",") : ["ja", "ko", "en-GB", "zh-TW"];
const ZONES = { "ja": "Asia/Tokyo", "ko": "Asia/Seoul", "en-GB": "Europe/London", "zh-TW": "Asia/Taipei" };
// [width, height, theme, how much larger the text is: Hangar's 「とても大きい」 (home-page homepage/common/common.css)]
const SCREENS = [
  [360, 780, "light", 1],
  [390, 844, "dark", 1.3],
  [768, 1024, "dark", 1],
  [1280, 900, "light", 1],
];
const PAGES = [
  "/",
  "/?page=2",
  "/?source=BBC",
  "/?genre=dev",
  "/?days=1&photo=1&sort=old",
  "/?q=cable",
  "/?q=zzzz",
  "/stories",
  "/stories?scope=disputes",
  "/digest",
  "/outlets",
  "/map",
  "/timeline",
  "/timeline?q=Japan",
  "/saved",
  "/reading",
  "/survey",
  "/changes",
  "/offline",
  "/nothing-here",
];
const OWNER_PAGES = [
  "/",
  "/stories",
  "/saved",
  "/reading",
  "/words",
  "/translation-settings",
  "/status",
  "/nothing-here",
];
const problems = [];

/** Runs in the page: what is wrong with how it looks, one line each. */
function inspect(lang) {
  const found = [];
  const wide = document.documentElement.clientWidth;
  const styles = new Map();
  const css = (el) => styles.get(el) || styles.set(el, getComputedStyle(el)).get(el);
  const name = (el) => {
    const parts = [];
    for (let at = el; at && at !== document.body && parts.length < 3; at = at.parentElement)
      parts.unshift(
        at.tagName.toLowerCase() + (at.id ? `#${at.id}` : at.classList.length ? `.${at.classList[0]}` : ""),
      );
    return `${parts.join(" > ")} “${(el.innerText || el.value || "").trim().replace(/\s+/g, " ").slice(0, 40)}”`;
  };
  // Whether something around it cuts it off or scrolls (a row of chips that slides), or it stays at the window's edge.
  const inside = (el) => {
    for (let at = el.parentElement; at && at !== document.documentElement; at = at.parentElement)
      if (css(at).overflowX !== "visible" || css(at).position === "fixed") return true;
    return css(el).position === "fixed";
  };
  // The wide space (U+3000) between the halves of a headline hangs over the end of its line: the box of the words is
  // wider then, but there is nothing to see or to scroll to in the block around them.
  const hanging = (el) => {
    let block = el;
    while (css(block).display === "inline") block = block.parentElement;
    return block !== el && block.scrollWidth <= block.clientWidth + 1;
  };
  const own = (el) => [...el.childNodes].some((node) => node.nodeType === 3 && node.data.trim());
  const all = [...document.body.querySelectorAll("*")].filter(
    (el) =>
      !el.closest("svg, script, style, template, noscript, select") &&
      el.checkVisibility({ visibilityProperty: true, opacityProperty: true }) &&
      Math.min(el.offsetWidth ?? 9, el.offsetHeight ?? 9) > 1, // one pixel: for screen readers only
  );
  if (document.documentElement.scrollWidth > wide + 1)
    found.push(`the page is ${document.documentElement.scrollWidth}px wide on a screen of ${wide}px`);
  for (const el of all) {
    const box = el.getBoundingClientRect();
    if ((box.left < -1 || (box.right > wide + 1 && !hanging(el))) && !inside(el))
      found.push(`outside the screen: ${name(el)}`);
    const style = css(el);
    if (!own(el) || el.matches("input, textarea, .wordmark")) continue; // the name is drawn taller than its line
    const cutAcross =
      style.overflowX === "hidden" && style.textOverflow !== "ellipsis" && el.scrollWidth > el.clientWidth + 1;
    const cutBelow =
      style.overflowY === "hidden" && style.webkitLineClamp === "none" && el.scrollHeight > el.clientHeight + 2;
    if (cutAcross || cutBelow) found.push(`text cut off: ${name(el)}`);
    const words = [...el.childNodes].filter((node) => node.nodeType === 3).map((node) => node.data);
    if (lang !== "ja" && /[ぁ-ヿ]/.test(words.join("")) && !el.closest("[lang=ja], .lang"))
      found.push(`Japanese: ${name(el)}`);
  }
  const lines = all
    .filter((el) => own(el) && !inside(el))
    .flatMap((el) => [...el.getClientRects()].map((box) => ({ el, box })))
    .filter(({ box }) => box.width > 1 && box.height > 1)
    .sort((a, b) => a.box.top - b.box.top);
  lines.forEach(({ el, box }, at) => {
    for (let next = at + 1; next < lines.length && lines[next].box.top < box.bottom - 3; next++) {
      const other = lines[next];
      if (el.contains(other.el) || other.el.contains(el)) continue;
      if (Math.min(box.right, other.box.right) - Math.max(box.left, other.box.left) < 4) continue;
      if (Math.min(box.bottom, other.box.bottom) - Math.max(box.top, other.box.top) < 4) continue;
      found.push(`text over text: ${name(el)} and ${name(other.el)}`);
    }
  });
  return [...new Set(found)].slice(0, 6);
}

/** A page of ``context`` that notes its own errors under ``where()``. */
async function watched(context, where) {
  const page = await context.newPage();
  page.on("pageerror", (error) => problems.push(`${where()}: script error: ${error.message}`));
  page.on("console", (said) => {
    // the page itself answers 404 (nothing-here): the browser says so, and it is meant
    if (said.type() === "error" && !/nothing-here/.test(said.location().url))
      problems.push(`${where()}: ${said.text()}`);
  });
  page.on("response", (answer) => {
    if (answer.status() >= 400 && !/nothing-here/.test(answer.url()))
      problems.push(`${where()}: ${answer.status()} ${answer.url()}`);
  });
  return page;
}

async function reader(browser, lang, [width, height, theme, larger] = SCREENS[0], offline = false) {
  const context = await browser.newContext({
    viewport: { width, height },
    colorScheme: theme,
    timezoneId: ZONES[lang],
    reducedMotion: "reduce",
    serviceWorkers: offline ? "allow" : "block",
  });
  await context.addCookies([{ name: "lang", value: lang, url: base }]);
  if (larger !== 1)
    await context.addInitScript((zoom) => {
      new MutationObserver((_, watching) => {
        if (!document.documentElement) return;
        watching.disconnect();
        document.documentElement.style.cssText = `zoom: ${zoom}; --zoom: ${zoom}; --view-zoom: ${zoom}`;
      }).observe(document, { childList: true });
    }, larger);
  return context;
}

/** Every page on one screen in one language. */
async function look(browser, lang, screen, pages) {
  const context = await reader(browser, lang, screen);
  let where = "";
  const page = await watched(context, () => where);
  for (const path of pages) {
    where = `${lang} ${screen[0]}px${screen[3] === 1 ? "" : ` ×${screen[3]}`} ${path}`;
    await page.goto(base + path, { waitUntil: "load" });
    await page.evaluate(async () => {
      for (const row of document.querySelectorAll("details:not(.lang)")) row.open = true;
      for (let y = 0; y < document.documentElement.scrollHeight; y += innerHeight) {
        scrollTo(0, y);
        await new Promise((done) => requestAnimationFrame(done));
      }
      scrollTo(0, 0);
    });
    await page.waitForTimeout(150);
    for (const line of await page.evaluate(inspect, lang)) problems.push(`${where}: ${line}`);
  }
  await context.close();
}

/** Say so unless ``held``. */
function expect(held, what) {
  if (!held) problems.push(what);
}

/** What a reader does, one after the other in the same browser. */
async function use(browser, lang) {
  let step = "";
  const context = await reader(browser, lang);
  const page = await watched(context, () => `${lang}, ${step}`);
  const open = (path) => page.goto(base + path, { waitUntil: "load" });
  const cards = () => page.locator(".card-grid .card").count();

  step = "search";
  await open("/");
  await page.fill("input[type=search]", "cable");
  await page.press("input[type=search]", "Enter");
  await page.waitForURL(/q=cable/);
  expect((await cards()) === 5, `${lang}: ${await cards()} articles for “cable”, not 5`);

  step = "keep for later";
  await page.locator(".card-grid .card").first().click();
  await page.waitForURL(/\/a\/\d+/);
  const kept = page.url().match(/\/a\/(\d+)/)[1];
  await page.click("#save-article");
  await open("/saved");
  await page.waitForSelector(`#local-saved a[href$="/a/${kept}"]`, { timeout: 5000 });

  step = "the same list on another device";
  await page.click("#sync-create");
  await page.waitForSelector("#sync-on:not([hidden])");
  const code = await page.innerText("#sync-code");
  const elsewhere = await reader(browser, lang);
  const other = await watched(elsewhere, () => `${lang}, ${step}`);
  await other.goto(`${base}/saved`, { waitUntil: "load" });
  await other.fill("#sync-code-input", code);
  await other.press("#sync-code-input", "Enter");
  await other.waitForSelector(`#local-saved a[href$="/a/${kept}"]`, { timeout: 5000 });
  await elsewhere.close();

  step = "hide a word";
  await open("/?q=Antarctic");
  const about = await cards();
  await page.click("[data-mute-word]");
  await open("/?genre=politics");
  expect(about > 0 && (await cards()) === 0, `${lang}: ${await cards()} of ${about} articles with a hidden word`);

  step = "compare outlets";
  await open("/stories?scope=disputes");
  await page.locator(".story-headline a").first().click();
  await page.waitForURL(/\/stories\/s\d+/);
  for (const part of ["facts", "words", "quotes"]) {
    await page.click(`#compare-${part}`);
    await page.waitForFunction((id) => document.getElementById(id).innerText.trim().length > 20, `${part}-panel`, {
      timeout: 10000,
    });
    for (const line of await page.evaluate(inspect, lang)) problems.push(`${lang}, ${part}: ${line}`);
  }
  await open("/stories?q=Arven"); // its three headlines are worded differently in every language
  await page.locator(".story-headline a").first().click();
  await page.waitForURL(/\/stories\/s\d+/);
  await page.click("#compare-words");
  const marks = page.locator("#words-panel mark");
  await marks.first().waitFor({ timeout: 10000 });
  const written = await page.locator("#words-panel .worded a").first().getAttribute("lang");
  expect(written.slice(0, 2) === lang.slice(0, 2), `${lang}: the headlines are compared in ${written}`);
  for (const line of await page.evaluate(inspect, lang)) problems.push(`${lang}, marked words: ${line}`);

  step = "the order of a comparison and the length of an article's key points";
  const story = page.url();
  await page.click('.seg[data-view="timeline"]');
  await open("/a/2"); // one of a group, with key points: both switches' scripts run on its page
  const lengths = page.locator('.summary-head .seg[aria-pressed="true"]');
  expect((await lengths.count()) === 1, `${lang}: ${await lengths.count()} lengths of the key points are marked`);
  await page.click('.summary-head .seg[data-summary-size="s"]');
  await page.goto(story, { waitUntil: "load" });
  expect(
    (await page.getAttribute('.seg[data-view="timeline"]', "aria-pressed")) === "true",
    `${lang}: reading an article has changed the order of the comparison`,
  );

  step = "an article where the browser cannot translate";
  const plain = await reader(browser, lang, SCREENS[1]);
  await plain.addInitScript(() => delete window.Translator);
  const phone = await watched(plain, () => `${lang}, ${step}`);
  for (const id of [1, 25, 35]) {
    await phone.goto(`${base}/a/${id}`, { waitUntil: "load" });
    const own = (await phone.getAttribute("h1", "lang")).slice(0, 2) === lang.slice(0, 2);
    const ways = await phone.locator('.read-on a[href^="https://translate.google.com/"]:visible').count();
    expect(ways === (own ? 0 : 1), `${lang}, article ${id}: ${ways} ways to read it in the reader's language`);
    expect(!(await phone.isVisible("#translation-controls")), `${lang}, article ${id}: controls that do nothing`);
    for (const line of await phone.evaluate(inspect, lang)) problems.push(`${lang}, ${step}, ${id}: ${line}`);
  }
  await plain.close();

  step = "keys";
  await open("/");
  await page.keyboard.press("?");
  await page.waitForSelector("dialog[open]");
  for (const line of await page.evaluate(inspect, lang)) problems.push(`${lang}, the list of keys: ${line}`);
  await page.keyboard.press("Escape");
  await context.close();
}

/** An article kept for later opens without a connection, and another address says what is kept. */
async function withoutConnection(browser, lang) {
  const context = await reader(browser, lang, SCREENS[0], true);
  const page = await context.newPage();
  await page.goto(`${base}/a/1`, { waitUntil: "load" });
  await page.evaluate(() => navigator.serviceWorker.ready);
  await page.reload({ waitUntil: "load" }); // from now on through the worker
  const title = await page.innerText("h1");
  await page.click("#save-article");
  const kept = async () => (await (await caches.open("nb-kept")).keys()).length;
  for (let round = 0; round < 50 && !(await page.evaluate(kept)); round++) await page.waitForTimeout(100);
  await page.waitForTimeout(500); // its pictures and scripts
  await context.setOffline(true);
  await page.goto(`${base}/a/1`, { waitUntil: "load" });
  expect((await page.innerText("h1")) === title, `${lang}: the kept article does not open without a connection`);
  expect(
    await page.evaluate(() => [...document.images].some((image) => image.naturalWidth > 0)),
    `${lang}: the kept article has no picture without a connection`,
  );
  await page.goto(`${base}/stories`, { waitUntil: "load" });
  await page.waitForSelector('a[href$="/a/1"]', { timeout: 5000 });
  await context.close();
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM || undefined,
    args: ["--no-proxy-server"],
  });
  let pages = OWNER_PAGES;
  if (!owner) {
    // one group, and an article of each kind: BBC and CNA with a photo, a technology outlet without
    const page = await browser.newPage();
    await page.goto(`${base}/stories`);
    const story = await page.getAttribute(".story-headline a", "href");
    await page.close();
    pages = [...PAGES, story.slice(story.indexOf("/stories")), "/a/1", "/a/2", "/a/3", "/a/18"];
  }
  await Promise.all(
    LANGS.map(async (lang) => {
      for (const screen of SCREENS) await look(browser, lang, screen, pages);
      if (owner) return;
      for (const work of [use, withoutConnection])
        await work(browser, lang).catch((error) => problems.push(`${lang}, ${work.name}: ${error.message}`));
    }),
  );
  await browser.close();
  for (const line of [...new Set(problems)]) console.log(line);
  console.log(
    `${pages.length} pages × ${LANGS.length} languages × ${SCREENS.length} screens: ${problems.length} problems`,
  );
  process.exit(problems.length ? 1 : 0);
})();
