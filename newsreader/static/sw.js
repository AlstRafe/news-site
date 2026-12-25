// オフライン保存: NewsBridge's service worker (served at <site>/sw.js, so it covers the site's own path only).
// - pages: from the network; the articles opened lately (RECENT) and the ones saved (後で読む, kept until unsaved)
//   are also kept on this device, and shown from there when the network fails; anything else falls back to /offline.
// - versioned assets (?v=<hash>) and article pictures: from this device once fetched (their address names the content).
// - 新着を知らせる語: a tap on the device notification opens the article.
"use strict";
const SCOPE = new URL(self.registration.scope).pathname; // "/news/"
const RECENT = 40;
const PICTURES = 300;
const KEEP_PICTURES = 12;
const at = (path) => SCOPE + path.replace(/^\//, "");
const own = (url) => url.origin === location.origin && url.pathname.startsWith(SCOPE);
const article = (url) => /^\/a\/\d+$/.test("/" + url.pathname.slice(SCOPE.length));

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open("nb-shell")
      .then((cache) => cache.add(new Request(at("offline"), { credentials: "same-origin" })))
      .catch(() => {})
      .then(() => self.skipWaiting()),
  );
});
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

const trim = async (name, limit) => {
  const cache = await caches.open(name);
  const keys = await cache.keys();
  for (const request of keys.slice(0, Math.max(0, keys.length - limit))) await cache.delete(request);
};
const usable = (response) => response && response.ok && response.type === "basic";

const page = async (request) => {
  const url = new URL(request.url);
  try {
    const response = await fetch(request);
    if (usable(response) && article(url)) {
      const cache = await caches.open("nb-pages");
      await cache.put(url.pathname, response.clone());
      trim("nb-pages", RECENT);
    }
    return response;
  } catch (error) {
    for (const name of ["nb-kept", "nb-pages"]) {
      const hit = await (await caches.open(name)).match(url.pathname);
      if (hit) return hit;
    }
    const offline = await (await caches.open("nb-shell")).match(at("offline"));
    if (offline) return offline;
    throw error;
  }
};

const fromDevice = async (request, name, limit) => {
  const cache = await caches.open(name);
  const hit = await cache.match(request);
  if (hit) return hit;
  const response = await fetch(request);
  if (usable(response)) {
    await cache.put(request, response.clone());
    if (limit) trim(name, limit);
  }
  return response;
};

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (!own(url)) return;
  const path = "/" + url.pathname.slice(SCOPE.length);
  if (request.mode === "navigate") event.respondWith(page(request));
  else if ((path.startsWith("/static/") || path.startsWith("/i18n/")) && url.searchParams.has("v"))
    event.respondWith(fromDevice(request, "nb-static", 0));
  else if (path.startsWith("/img/")) event.respondWith(fromDevice(request, "nb-img", PICTURES));
});

// 後で読む: the page and its first pictures are kept until the article is unsaved. It asks as a navigation does: the
// site list's server adds its parts (the text size, the search) to pages, not to what scripts read.
const keep = async (address) => {
  const url = new URL(address, self.location.origin);
  if (!own(url) || !article(url)) return;
  const headers = { Accept: "text/html,application/xhtml+xml" };
  const response = await fetch(url, { credentials: "same-origin", headers });
  if (!usable(response)) return;
  const html = await response.clone().text();
  await (await caches.open("nb-kept")).put(url.pathname, response);
  const pictures = [...new Set(html.match(/\/img\/\d+\/\d+\?[^"'\s<>]+/g) || [])].slice(0, KEEP_PICTURES);
  const assets = [...new Set(html.match(/\/(?:static|i18n)\/[^"'\s<>]+\?v=[0-9a-f]+/g) || [])];
  for (const [list, name] of [
    [pictures, "nb-img"],
    [assets, "nb-static"],
  ])
    for (const path of list) {
      const target = new URL(path.replace(/&amp;/g, "&"), url);
      if (!own(target)) continue;
      const cache = await caches.open(name);
      if (await cache.match(target)) continue;
      const picture = await fetch(target, { credentials: "same-origin" }).catch(() => null);
      if (usable(picture)) await cache.put(target, picture);
    }
};
const drop = async (address) => {
  const url = new URL(address, self.location.origin);
  await (await caches.open("nb-kept")).delete(url.pathname);
};
self.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data.type === "keep" && typeof data.url === "string") event.waitUntil(keep(data.url).catch(() => {}));
  else if (data.type === "drop" && typeof data.url === "string") event.waitUntil(drop(data.url));
  else if (data.type === "keep-all" && Array.isArray(data.urls))
    event.waitUntil(
      (async () => {
        const cache = await caches.open("nb-kept");
        for (const address of data.urls.slice(0, 200))
          if (typeof address === "string" && !(await cache.match(new URL(address, self.location.origin).pathname)))
            await keep(address).catch(() => {});
      })(),
    );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = event.notification.data?.url;
  if (typeof target === "string" && target.startsWith(SCOPE)) event.waitUntil(self.clients.openWindow(target));
});
