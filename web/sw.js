/* Lets Shay's Time open with no connection to the Mac, and plays the videos downloaded to
   this phone or tablet. The page itself is always asked from the Mac first, so an update shows
   at once; the copy kept here is used only when the Mac cannot be reached. Videos are kept
   under /offline/<id>, and their pieces are answered from here (video players ask for a file
   piece by piece, with "Range"). */
const SHELL = "shell-v1";
const VIDEOS = "videos-v1";
const SHELL_FILES = ["/", "/manifest.json", "/bow.svg", "/logo.svg", "/icon.svg", "/icon-192.png", "/apple-touch-icon.png"];

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(SHELL_FILES)).catch(() => {}));
});

self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== location.origin || request.method !== "GET") return;
  if (url.pathname.startsWith("/offline/")) return event.respondWith(fromPhone(request, url.pathname));
  // Live data, videos and pictures from the Mac go straight to it: never kept here, and never cut
  // short (a video can take a while to start arriving from Telegram).
  if (/^\/(api|stream|play|hls|thumb|poster|userposter|avatars|chatpic|frame|test)\//.test(url.pathname)) return;
  event.respondWith(macFirst(request, url));
});

/* Asks the Mac, and keeps a copy for later. A Mac that does not answer in a few seconds
   (switched off, or the phone is away from it) is not waited for. */
async function macFirst(request, url) {
  const page = request.mode === "navigate";
  const key = page ? "/" : request;
  try {
    const response = await Promise.race([
      fetch(request),
      new Promise((_, fail) => setTimeout(() => fail(new Error("slow")), page ? 4000 : 8000)),
    ]);
    if (response.ok && response.type === "basic") {
      const copy = response.clone();
      const cache = await caches.open(SHELL);
      if (!page && url.search) {
        // app.js?v=…: drop the copies of older versions.
        for (const old of await cache.keys()) {
          const o = new URL(old.url);
          if (o.pathname === url.pathname && o.search !== url.search) cache.delete(old);
        }
      }
      cache.put(key, copy);
    }
    return response;
  } catch (error) {
    // The same version if it is here, or else the newest kept (app.js?v=… after an update).
    const kept = (await caches.match(key)) || (await caches.match(key, { ignoreSearch: true }));
    if (kept) return kept;
    throw error;
  }
}

async function fromPhone(request, path) {
  const cache = await caches.open(VIDEOS);
  const kept = await cache.match(path);
  if (!kept) return new Response("", { status: 404 });
  const range = request.headers.get("range");
  if (!range) return kept;
  const blob = await kept.blob();
  const total = blob.size;
  const match = /bytes=(\d*)-(\d*)/.exec(range);
  let start = 0;
  let end = total - 1;
  if (match && match[1]) {
    start = Number(match[1]);
    if (match[2]) end = Math.min(Number(match[2]), total - 1);
  } else if (match && match[2]) {
    start = Math.max(0, total - Number(match[2]));
  }
  if (start > end) return new Response("", { status: 416, headers: { "Content-Range": `bytes */${total}` } });
  return new Response(blob.slice(start, end + 1), {
    status: 206,
    headers: {
      "Content-Type": kept.headers.get("Content-Type") || "video/mp4",
      "Content-Range": `bytes ${start}-${end}/${total}`,
      "Content-Length": String(end - start + 1),
      "Accept-Ranges": "bytes",
    },
  });
}

/* Notifications: a new episode of a show on the list. Tapping it opens the show. */
self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (_) {
    data = { body: event.data ? event.data.text() : "" };
  }
  event.waitUntil(
    self.registration.showNotification(data.title || "Shay's Time", {
      body: data.body || "",
      icon: "/icon-192.png",
      badge: "/icon-192.png",
      tag: data.tag,
      data: { url: data.url || "/" },
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL(event.notification.data?.url || "/", self.location.origin).href;
  event.waitUntil(
    (async () => {
      const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of open) {
        if (new URL(client.url).origin === self.location.origin) {
          await client.focus();
          return client.navigate(url).catch(() => {});
        }
      }
      return self.clients.openWindow(url);
    })()
  );
});
