"use strict";

const $ = (sel) => document.querySelector(sel);
const main = $("#main");
let token = "", homeAddress = null, webVersion = 0;
let current = { query: "", titles: [] };
let playing = null; // { id, title, subtitle, poster, query, next }

/* ---------- helpers ---------- */

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* An error on the phone is written to the Mac's log (data/background.log), to be found and fixed. */
let errorsSent = 0;
function reportError(message, where) {
  if (errorsSent++ >= 5) return;
  fetch("/api/client-error", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Profile": localStorage.getItem("profile") || "" },
    body: JSON.stringify({ message: String(message || "").slice(0, 600), where: String(where || "").slice(0, 600), page: location.hash, agent: navigator.userAgent }),
  }).catch(() => {});
}
window.addEventListener("error", (e) => reportError(e.message, `${e.filename || ""}:${e.lineno || ""}`));
window.addEventListener("unhandledrejection", (e) => {
  const r = e.reason;
  if (r?.message === "pin" || r?.name === "AbortError") return;
  reportError(r?.message || r, r?.stack);
});

async function api(path, options = {}) {
  // A Mac that never answers must not leave a page spinning forever (the waiting room of
  // "watch together" waits on purpose, so it is left alone).
  // Searches (the bots answer slowly) and watching together wait as long as it takes.
  const wait = options.body || /^\/api\/(together|search)/.test(path) ? 0 : 40000;
  const stop = wait && !options.signal ? new AbortController() : null;
  const timer = stop && setTimeout(() => stop.abort(), wait);
  let response;
  try {
    response = await fetch(path, {
      ...options,
      ...(stop ? { signal: stop.signal } : {}),
      headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), "X-Profile": profileId() },
      credentials: "same-origin",
    });
  } finally {
    clearTimeout(timer);
  }
  if (response.status === 401) {
    showPin();
    throw new Error("pin");
  }
  if (!response.ok) {
    const why = await response.json().then((b) => b?.error || "").catch(() => "");
    throw Object.assign(new Error(`HTTP ${response.status}`), { reason: typeof why === "string" ? why : "" });
  }
  return response.json();
}

const APPLE_TOUCH = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
// An iPad (or another tablet): the menu floats at the bottom like on the phone, with its names.
/* The iPhone's own text size (Settings → Display → Text Size): the app's text follows it. */
function followTextSize() {
  if (!APPLE_TOUCH || !CSS.supports("font", "-apple-system-body")) return;
  const probe = document.createElement("span");
  probe.style.cssText = "font: -apple-system-body; position: absolute; visibility: hidden";
  document.documentElement.append(probe);
  const size = parseFloat(getComputedStyle(probe).fontSize) || 17; // 17 is the iPhone's usual size.
  probe.remove();
  const scale = Math.min(1.5, Math.max(0.85, size / 17));
  document.documentElement.style.fontSize = Math.abs(scale - 1) < 0.02 ? "" : `${(16 * scale).toFixed(2)}px`;
}
followTextSize();
document.addEventListener("visibilitychange", () => !document.hidden && followTextSize()); // Changed meanwhile.
const TV_BROWSER = /SMART-?TV|SmartTV|Tizen|Web0S|webOS|NetCast|BRAVIA|AFT[A-Z]|Android TV|GoogleTV|CrKey|HbbTV|VIDAA|Opera TV|Viera|PhilipsTV|Roku/i;
const TABLET = (APPLE_TOUCH || /Android/.test(navigator.userAgent)) && navigator.maxTouchPoints > 0 && Math.min(screen.width, screen.height) >= 700;
if (TABLET) {
  document.body.classList.add("tablet");
  // Out of the header: a blurred header would hold a fixed bar inside it.
  const tabs = document.querySelector(".tabs");
  if (tabs) document.body.append(tabs);
}

/* On an iPhone or iPad only what is between the bars scrolls (#main), not the whole page. When the
   page itself scrolled, iOS sometimes let the bars go and they moved away with the pictures. */
const SHELL = APPLE_TOUCH;
if (SHELL) {
  document.documentElement.classList.add("shell");
  // The floating menu sits outside the header; a phone held sideways has it inside, as on a computer.
  const tabs = document.querySelector(".tabs"), narrow = matchMedia("(max-width: 640px)");
  const place = () => {
    if (TABLET || narrow.matches) {
      if (tabs.parentElement !== document.body) document.body.append(tabs);
    } else if (tabs.parentElement === document.body) document.querySelector("#searchForm").after(tabs);
  };
  place();
  narrow.addEventListener("change", place);
}
if (SHELL) {
  // The keyboard pushes the whole screen up to show the field; iOS does not always put it back.
  const typing = () => document.activeElement?.matches?.("input, textarea, select, [contenteditable]");
  const settle = () => setTimeout(() => !typing() && (window.scrollY || document.body.scrollTop) && (window.scrollTo(0, 0), (document.body.scrollTop = 0)), 60);
  document.addEventListener("focusout", settle);
  window.addEventListener("scroll", settle, { passive: true });
  window.visualViewport?.addEventListener("resize", settle);
}
const pager = () => (SHELL ? document.querySelector("#main") : document.scrollingElement);

// A question in the app's own glass, instead of the browser's grey box. Resolves true or false.
function askConfirm(title, text, ok = "אישור", danger = false) {
  return new Promise((resolve) => {
    const box = document.createElement("div");
    box.className = "ask";
    box.innerHTML = `<div class="ask-card" role="alertdialog" aria-modal="true" aria-labelledby="askTitle">
      <h3 id="askTitle">${esc(title)}</h3>${text ? `<p>${esc(text).replace(/\n/g, "<br>")}</p>` : ""}
      <div class="ask-buttons"><button type="button" class="btn${danger ? " danger" : " primary"}" data-ask="1">${esc(ok)}</button>
      <button type="button" class="btn" data-ask="0">ביטול</button></div></div>`;
    const done = (yes) => {
      box.classList.add("going");
      setTimeout(() => box.remove(), 180);
      document.removeEventListener("keydown", key);
      resolve(yes);
    };
    const key = (e) => e.key === "Escape" && done(false);
    box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-ask]");
      if (b) done(b.dataset.ask === "1");
      else if (e.target === box) done(false);
    });
    document.addEventListener("keydown", key);
    document.body.append(box);
    box.querySelector('[data-ask="0"]').focus();
  });
}

/* A picture for a title with none (or a better one), chosen from the device. Posters stand 2:3. */
function posterPicture(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      const w = img.naturalWidth, h = img.naturalHeight;
      if (!w || !h) return reject(new Error("empty"));
      const W = 400, H = 600;
      const scale = Math.max(W / w, H / h);
      const canvas = document.createElement("canvas");
      canvas.width = W;
      canvas.height = H;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, W, H);
      ctx.drawImage(img, (W - w * scale) / 2, (H - h * scale) / 2, w * scale, h * scale);
      resolve(canvas.toDataURL("image/jpeg", 0.86));
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("bad image"));
    };
    img.src = url;
  });
}

async function setPoster(key, clear) {
  const t = findTitle(key);
  let picture = null;
  if (!clear) {
    const file = await new Promise((resolve) => {
      const input = document.createElement("input");
      input.type = "file";
      input.accept = "image/*";
      input.onchange = () => resolve(input.files[0] || null);
      input.click();
    });
    if (!file) return;
    try {
      picture = await posterPicture(file);
    } catch {
      return toast("זו לא תמונה שאפשר לפתוח. נסו אחרת.", "error");
    }
  } else if (!(await askConfirm("להחזיר את התמונה המקורית?", "התמונה שהוספתם תוסר מהכותר הזה.", "להחזיר"))) return;
  const videos = t ? [...(t.versions || []), ...(t.seasons || []).flatMap((s) => s.episodes.flatMap((e) => e.versions))].map((v) => v.id) : [];
  try {
    const r = await api("/api/poster", { method: "POST", body: JSON.stringify({ key, picture, videos }) });
    current.titles = (current.titles || []).filter((x) => x.key !== key && x.key !== r.key);
    current.query = null;
    pageStale = true;
    upcomingCache = null; // The "coming soon" cards too.
    toast(clear ? "התמונה המקורית חזרה ✓" : "התמונה נשמרה ✓");
    openTitle(r.key || key);
  } catch {
    toast("התמונה לא נשמרה. נסו שוב.", "error");
  }
}
document.addEventListener("click", (event) => {
  const b = event.target.closest("[data-poster]");
  if (!b) return;
  event.preventDefault();
  event.stopPropagation();
  setPoster(b.dataset.poster, b.hasAttribute("data-poster-clear"));
}, true);

/* After an update: what is new and what was fixed, once on each device. */
function updateHtml(u) {
  const list = (items) => `<ul>${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
  return `${u.added?.length ? `<h4>מה חדש</h4>${list(u.added)}` : ""}${u.fixed?.length ? `<h4>מה תוקן</h4>${list(u.fixed)}` : ""}`;
}
function showUpdates(always) {
  const all = window.UPDATES || [];
  if (!all.length) return;
  const seen = localStorage.getItem("seenUpdate");
  if (!always && seen === all[0].id) return;
  // Automated test browsers skip it, so it never covers what they click.
  if (!always && navigator.webdriver) return;
  const fresh = always ? all.slice(0, 1) : all.filter((u) => !seen || u.id > seen).slice(0, 3);
  localStorage.setItem("seenUpdate", all[0].id);
  const box = document.createElement("div");
  box.className = "ask";
  box.innerHTML = `<div class="ask-card update-card" role="dialog" aria-modal="true" aria-labelledby="updTitle">
    <div class="update-badge">✨ האפליקציה עודכנה</div>
    <h3 id="updTitle">${esc(fresh[0].title || "עדכון חדש")}</h3>
    <div class="update-body">${fresh.map(updateHtml).join("<hr>")}</div>
    <div class="ask-buttons"><button type="button" class="btn primary" data-upd-ok>מעולה</button></div></div>`;
  const done = () => {
    box.classList.add("going");
    setTimeout(() => box.remove(), 180);
  };
  box.addEventListener("click", (e) => {
    if (e.target.closest("[data-upd-ok]") || e.target === box) done();
  });
  document.body.append(box);
}

async function hideTitles(keys) {
  const names = keys.map((k) => findTitle(k)?.meta?.name || findTitle(k)?.title || k);
  const what = keys.length === 1 ? `"${names[0]}"` : `${keys.length} כותרים`;
  const yes = await askConfirm(`להעלים את ${what}?`,
    "זה לא סרט ולא סדרה (קליפ, פרסומת, טריילר…), אז הוא ייעלם מהאפליקציה לכל הפרופילים.\nאפשר להחזיר בהגדרות ← הגדרות מתקדמות ← תכנים שהועלמו.",
    "להעלים", true);
  if (!yes) return false;
  const body = { hide: keys, titles: Object.fromEntries(keys.map((k) => {
    const t = findTitle(k);
    if (!t) return [k, null];
    const ids = [...(t.versions || []), ...(t.seasons || []).flatMap((s) => s.episodes.flatMap((e) => e.versions))].map((v) => v.id);
    return [k, { kind: t.kind, title: t.meta?.name || t.title, year: t.year || null, videos: ids }];
  }).filter(([, v]) => v)) };
  try {
    await api("/api/fixes", { method: "POST", body: JSON.stringify(body) });
  } catch {
    toast("ההעלמה לא עברה. נסו שוב.", "error");
    return false;
  }
  current.titles = (current.titles || []).filter((t) => !keys.includes(t.key));
  current.query = null;
  pageStale = true;
  toast(keys.length === 1 ? "הועלם ✓" : `הועלמו ${keys.length} ✓`);
  return true;
}

function profileId() {
  return localStorage.getItem("profile") || "";
}

// A short message floating in glass under the top bar: a red mark for what went wrong (said
// outright, or recognized by its words), a check for what was done.
const TOAST_FAILED = /^לא |לא הצלח|לא עבר|לא נשמר|נסו שוב|לא תקינ|לא מתאחד|רק של|לא נמצא|נכשל|שגיאה/;
function toast(text, kind, action) {
  const el = $("#toast");
  const failed = kind ? kind === "error" : TOAST_FAILED.test(text);
  const done = !failed && /✓/.test(text);
  el.className = `toast${failed ? " error" : done ? " done" : ""}`;
  el.innerHTML = `${failed ? '<span class="toast-icon">!</span>' : done ? '<span class="toast-icon">✓</span>' : ""}<span>${esc(text.replace(/\s*✓\s*$/, ""))}</span>${action ? `<button type="button" class="toast-action">${esc(action.label)}</button>` : ""}`;
  if (action) el.querySelector(".toast-action").onclick = () => { el.hidden = true; action.run(); };
  el.hidden = false;
  el.style.animation = "none";
  void el.offsetWidth; // Start the entrance again for a message right after another.
  el.style.animation = "";
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.hidden = true), action ? 7000 : failed ? 4200 : 2600);
}

function size(bytes) {
  if (!bytes) return "";
  const gb = bytes / 1024 ** 3;
  return gb >= 1 ? `${gb.toFixed(1)} ג׳יגה` : `${Math.round(bytes / 1024 ** 2)} מגה`;
}

function duration(seconds) {
  if (!seconds) return "";
  const m = Math.round(seconds / 60);
  return m >= 60 ? `${Math.floor(m / 60)} ש׳ ${m % 60} ד׳` : `${m} ד׳`;
}

function posterOf(title) {
  return title.meta?.poster || (title.thumb_id ? `/thumb/${encodeURIComponent(title.thumb_id)}` : null);
}

// Safari plays HLS by itself, so files it cannot play (AVI, MKV...) are converted on the Mac.
const HLS_OK = !!document.createElement("video").canPlayType("application/vnd.apple.mpegurl");

function playUrl(id, force = false) {
  const q = [HLS_OK ? "hls=1" : "", force ? "force=1" : "", token ? `t=${token}` : ""].filter(Boolean).join("&");
  return `/play/${encodeURIComponent(id)}${q ? "?" + q : ""}`;
}

function streamUrl(id, absolute = false) {
  const path = `/stream/${encodeURIComponent(id)}${token ? `?t=${token}` : ""}`;
  return absolute ? location.origin + path : path;
}

/* How much is left to watch: "נשארו 12 דק׳". */
function leftText(seconds) {
  const m = Math.round(seconds / 60);
  if (m < 1) return "כמעט נגמר";
  if (m === 1) return "נשארה דקה";
  if (m < 60) return `נשארו ${m} דק׳`;
  const h = Math.floor(m / 60), rest = m % 60;
  return `נשארו ${h === 1 ? "שעה" : h === 2 ? "שעתיים" : `${h} שעות`}${rest ? ` ו־${rest} דק׳` : ""}`;
}

let watching = {}; // What this profile is in the middle of: title key -> the video to go on from.

function cardHtml({ poster, title, sub, badge, progress, wide, attrs, actions, more, left, badges }) {
  // Without a picture the title is drawn large in the middle, so the bottom label only adds the subtitle.
  const img = poster
    ? `<img src="${esc(poster)}" alt="" loading="lazy" onerror="this.parentNode.querySelector('.label span')?.remove();this.remove()">`
    : "";
  return `<button class="card${wide ? " wide" : ""}" ${attrs}>
    <div class="fallback">${esc(title)}</div>${img}
    ${badges?.length ? `<span class="badges">${badges.map(([text, look]) => `<span class="badge ${look || ""}">${esc(text)}</span>`).join("")}</span>` : badge ? `<span class="badge">${esc(badge)}</span>` : ""}
    <div class="label">${poster ? `<span>${esc(title)}</span>` : ""}${left ? `<small class="with-left"><bdi>${esc(sub || "")}</bdi><bdi>${esc(left)}</bdi></small>` : sub ? `<small>${esc(sub)}</small>` : ""}${more || ""}</div>
    ${progress ? `<div class="progress"><span style="width:${Math.min(100, progress * 100).toFixed(1)}%"></span></div>` : ""}
    ${actions || ""}
  </button>`;
}

/* ---------- pages ---------- */

/* An empty page: a small drawing, a line, and somewhere to go. */
const ARTS = {
  list: '<rect class="a2" x="34" y="26" width="46" height="66" rx="7" transform="rotate(-11 57 59)"/><rect class="a2" x="80" y="26" width="46" height="66" rx="7" transform="rotate(11 103 59)"/><rect class="a1" x="55" y="18" width="50" height="74" rx="8"/><path class="a3" d="M80 44v22M69 55h22"/>',
  down: '<path class="a1" d="M36 62v22a9 9 0 0 0 9 9h70a9 9 0 0 0 9-9V62"/><path class="a2" d="M36 62h26l6 11h24l6-11h26"/><path class="a3" d="M80 14v40M65 40l15 15 15-15"/>',
  search: '<circle class="a1" cx="72" cy="48" r="31"/><path class="a1" d="m95 71 24 24"/><path class="a3" d="M61 43v1M83 43v1M62 60q10-8 20 0"/><path class="a2" d="M124 22v10M119 27h10M30 80v8M26 84h8"/>',
  tv: '<rect class="a1" x="32" y="34" width="96" height="60" rx="11"/><path class="a2" d="m62 14 18 20 18-20"/><path class="a3" d="M67 58v1M93 58v1M70 73q10 6 20 0"/><path class="a2" d="M50 94v6M110 94v6"/>',
  plane: '<path class="a1" d="M124 18 34 53l32 13 13 33z"/><path class="a1" d="M66 66l58-48"/><path class="a3" d="M44 84q-8 3-14 11M58 92q-5 4-7 9"/>',
};
function emptyHtml(art, heading, text = "", extra = "", attrs = "") {
  return `<div class="empty" ${attrs}><svg class="empty-art" viewBox="0 0 160 110" aria-hidden="true">${ARTS[art]}</svg><h2>${heading}</h2>${text ? `<p>${text}</p>` : ""}${extra ? `<div class="row-buttons center">${extra}</div>` : ""}</div>`;
}
const goTo = (hash, words) => `<a class="btn primary" href="${hash}">${words}</a>`;

/* While a page loads: its shape in soft grey, instead of a spinner. */
/* ---------- drawing a page again without a flash ---------- */

/* A page that is already on the screen is never wiped to be drawn again: what did not change stays
   the very same element (its picture, its place in the row), and only the rest is replaced. */
let painted = "";
const thisPage = () => `${profileId()}${location.hash || "#/"}`;
const repainting = () => painted === thisPage();
const drawn = new WeakMap(); // Element -> how it was drawn, before anything was changed on it.
const PAINT_LISTS = "section, .row, .grid, .watch-order, .channel-grid, .top-item";
function paintInfo(el) {
  let info = drawn.get(el);
  if (!info) {
    const id = el.dataset.open || el.dataset.resume || el.dataset.search || (el.matches("section") ? el.querySelector("h2")?.textContent.replace(/\d+/g, "") : el.matches(PAINT_LISTS) && !el.matches(".top-item") ? "" : el.querySelector("[data-open]")?.dataset.open);
    drawn.set(el, (info = { html: el.outerHTML, like: `${el.tagName}.${el.className}|${id || ""}`, list: el.matches(PAINT_LISTS) }));
  }
  return info;
}
function notePaint(el) {
  if (paintInfo(el).list) for (const child of el.children) notePaint(child);
}
function syncPaint(box, fresh, news, olds) {
  const wanted = [...fresh.children];
  const left = new Set([...box.children].filter((el) => !el.matches("main > .soon"))); // That row comes by itself, after the page.
  const take = (fits) => {
    for (const el of left) if (fits(paintInfo(el))) return left.delete(el), el;
  };
  const places = wanted.map((el) => take((i) => i.html === paintInfo(el).html));
  wanted.forEach((el, n) => {
    if (places[n]) return;
    const info = paintInfo(el), old = info.list && take((i) => i.list && i.like === info.like);
    if (old) {
      syncPaint(old, el, news, olds);
      drawn.set(old, info);
    } else news.push(el);
    places[n] = old || el;
  });
  olds.push(...left);
  left.forEach((el) => el.remove());
  let at = box.firstElementChild;
  for (const el of places) {
    while (at?.matches("main > .soon")) at = at.nextElementSibling;
    if (el === at) at = at.nextElementSibling;
    else box.insertBefore(el, at);
  }
}
function paint(html) {
  const again = repainting();
  painted = html.includes("page-failed") ? "" : thisPage();
  if (!again) {
    main.innerHTML = html;
    for (const el of main.children) notePaint(el);
    return;
  }
  const fresh = document.createElement("template");
  fresh.innerHTML = html;
  for (const el of fresh.content.children) notePaint(el);
  main.classList.remove("page-in"); // The entrance is for a page that opens.
  const had = new Set([...main.querySelectorAll("img")].filter((i) => i.complete && i.naturalWidth).map((i) => i.getAttribute("src")));
  const news = [], olds = [];
  syncPaint(main, fresh.content, news, olds);
  // A card that changed keeps the picture that was already on it.
  const pictures = new Map();
  for (const el of olds) for (const img of el.querySelectorAll("img")) if (img.complete && img.naturalWidth) pictures.set(img.getAttribute("src"), img);
  for (const el of news) for (const img of el.querySelectorAll("img")) {
    const src = img.getAttribute("src"), old = pictures.get(src);
    if (old && old.className === img.className) {
      pictures.delete(src);
      img.replaceWith(old);
    } else if (had.has(src)) {
      img.decoding = "sync";
      img.loading = "eager";
    }
  }
}
/* The sign that a page loads: only where the page itself is not there yet. */
function paintLoading(html) {
  if (repainting()) return;
  painted = "";
  main.innerHTML = html;
}
/* ---------- "not for me": it crumbles into dust ---------- */

/* The picture is split, grain by grain, between layers; one after another they are carried away by
   the wind, from one side of the picture to the other. Resolves when nearly all of it is gone, to
   the animation that hides the element itself (cancel it to bring the element back). */
async function crumble(el, picture = el) {
  const r = picture?.getBoundingClientRect();
  if (!r || !el.animate || matchMedia("(prefers-reduced-motion: reduce)").matches || document.hidden) return null;
  const left = Math.max(0, r.left), top = Math.max(0, r.top), w = Math.min(innerWidth, r.right) - left, h = Math.min(innerHeight, r.bottom) - top;
  if (w < 12 || h < 12) return null;
  const look = getComputedStyle(picture);
  let img = picture.matches("img") ? picture : picture.querySelector(":scope > img");
  const behind = /url\("(.+?)"\)/.exec(look.backgroundImage)?.[1];
  if (!img && behind) {
    img = new Image();
    img.src = behind;
    await Promise.race([img.decode().catch(() => {}), new Promise((done) => setTimeout(done, 300))]);
  }
  const sheet = (width, height) => Object.assign(document.createElement("canvas"), { width, height });
  const scale = Math.min(devicePixelRatio || 1, 2, Math.sqrt((innerWidth > 800 ? 520000 : 240000) / (w * h)));
  const W = Math.max(1, Math.round(w * scale)), H = Math.max(1, Math.round(h * scale));
  // The picture as it is on the screen (only the part that is in view).
  const whole = sheet(W, H), g = whole.getContext("2d");
  g.scale(scale, scale);
  g.translate(r.left - left, r.top - top);
  const round = Math.min(parseFloat(look.borderTopLeftRadius) || 0, r.width / 2);
  if (round && g.roundRect) {
    g.beginPath();
    g.roundRect(0, 0, r.width, r.height, round);
    g.clip();
  }
  const fill = g.createLinearGradient(0, 0, r.width, r.height);
  fill.addColorStop(0, "#4a4350");
  fill.addColorStop(1, "#22202a");
  g.fillStyle = fill;
  g.fillRect(0, 0, r.width, r.height);
  if (img?.complete && img.naturalWidth) {
    const fit = Math.max(r.width / img.naturalWidth, r.height / img.naturalHeight), iw = img.naturalWidth * fit, ih = img.naturalHeight * fit;
    g.drawImage(img, (r.width - iw) / 2, (r.height - ih) / 2, iw, ih);
  }
  // Which layer each grain belongs to: the right side goes first, in uneven patches.
  const LAYERS = 30, gw = Math.ceil(W / 2), gh = Math.ceil(H / 2);
  const masks = Array.from({ length: LAYERS }, () => new ImageData(gw, gh));
  const a = Math.random() * 9, b = Math.random() * 9;
  for (let y = 0, at = 3; y < gh; y++) for (let x = 0; x < gw; x++, at += 4) {
    const patch = Math.sin(x / gw * 7 + a + 2 * Math.sin(y / gh * 5 + b)) * Math.sin(y / gh * 9 + b) * 0.1;
    const when = (1 - x / gw) * 0.62 + (1 - y / gh) * 0.12 + patch + Math.random() * 0.26;
    masks[Math.max(0, Math.min(LAYERS - 1, Math.floor(when * LAYERS)))].data[at] = 255;
  }
  const grain = sheet(gw, gh), gc = grain.getContext("2d");
  const size = Math.min(1, w / 260) * 0.5 + 0.5; // A small card throws its dust less far.
  const layers = masks.map((mask, n) => {
    const c = sheet(W, H), x = c.getContext("2d");
    gc.putImageData(mask, 0, 0);
    x.imageSmoothingEnabled = false;
    x.drawImage(grain, 0, 0, gw * 2, gh * 2);
    x.globalCompositeOperation = "source-in";
    x.drawImage(whole, 0, 0);
    return { c, start: n / LAYERS * 900, dx: (50 + Math.random() * 90) * size, dy: -(25 + Math.random() * 80) * size, turn: (Math.random() - 0.4) * 0.28, sway: Math.random() * 6 };
  });
  const show = sheet(Math.round(innerWidth * scale), Math.round(innerHeight * scale)), s = show.getContext("2d");
  show.className = "dust";
  show.setAttribute("aria-hidden", "true");
  const draw = (t) => {
    s.setTransform(1, 0, 0, 1, 0, 0);
    s.clearRect(0, 0, show.width, show.height);
    let any = false;
    for (const l of layers) {
      const p = Math.max(0, (t - l.start) / 950);
      if (p >= 1) continue;
      any = true;
      const go = p * p * (1.6 - 0.6 * p);
      s.globalAlpha = p < 0.25 ? 1 : 1 - (p - 0.25) / 0.75;
      const cx = (left + w / 2 + l.dx * go + Math.sin(l.sway + p * 5) * 5 * p) * scale, cy = (top + h / 2 + l.dy * go) * scale;
      s.setTransform(Math.cos(l.turn * go) * (1 + go * 0.08), Math.sin(l.turn * go), -Math.sin(l.turn * go), Math.cos(l.turn * go) * (1 + go * 0.08), cx, cy);
      s.drawImage(l.c, -W / 2, -H / 2);
    }
    return any;
  };
  draw(0);
  document.body.append(show);
  const fade = el.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 260, fill: "forwards" });
  await new Promise((gone) => {
    let begun = 0;
    const end = () => {
      gone();
      show.remove();
      for (const c of [show, whole, grain, ...layers.map((l) => l.c)]) c.width = c.height = 0; // iPhones keep them otherwise.
    };
    setTimeout(end, 2600); // A page that stopped drawing (another app in front).
    setTimeout(gone, 1150);
    const step = (now) => {
      begun = begun || now;
      if (!show.isConnected) return;
      if (draw(now - begun)) requestAnimationFrame(step);
      else end();
    };
    requestAnimationFrame(step);
  });
  return fade;
}

/* A card leaves its row: it fades, or turns to dust (`dust` says if it still should go once it did),
   and its neighbours slide into its place. */
async function leaveRow(box, dust = null) {
  if (!box?.isConnected) return;
  const calm = !box.animate || matchMedia("(prefers-reduced-motion: reduce)").matches;
  let fade = dust ? await crumble(box, box.matches(".card") ? box : box.querySelector(".card")).catch(() => null) : null;
  if (!fade && !calm && box.isConnected) {
    fade = box.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "scale(.85)" }], { duration: 200, easing: "ease-in", fill: "forwards" });
    await fade.finished.catch(() => {});
  }
  if (!box.isConnected || (dust && !dust())) return fade?.cancel(); // Taken back meanwhile.
  const near = [];
  for (let el = box.nextElementSibling; !calm && el && near.length < 14; el = el.nextElementSibling) near.push([el, el.getBoundingClientRect()]);
  if (tvMode && box.contains(document.activeElement)) (box.nextElementSibling || box.previousElementSibling)?.focus?.({ preventScroll: true });
  box.remove();
  fade?.cancel();
  for (const [el, was] of near) {
    const now = el.getBoundingClientRect(), x = was.left - now.left, y = was.top - now.top;
    if (x || y) el.animate([{ transform: `translate(${x}px, ${y}px)` }, { transform: "none" }], { duration: 280, easing: "cubic-bezier(.25, .1, .25, 1)" });
  }
}

function skeleton(shape = "rows") {
  const cards = (n) => `<i></i>`.repeat(n);
  const row = (wide) => `<div class="sk-section"><b></b><div class="sk-row${wide ? " wide" : ""}">${cards(wide ? 6 : 9)}</div></div>`;
  return `<div class="skeleton" role="status" aria-label="טוען">${
    shape === "home" ? `<div class="sk-hero"><b></b><b></b><b></b></div>${row(true)}${row()}` :
    shape === "grid" ? `<div class="sk-section"><b></b><div class="sk-grid">${cards(18)}</div></div>` : row() + row() + row()
  }</div>`;
}

/* The title's own lettering (from TMDB) in place of plain text. The name stays under it when the
   lettering is not in Hebrew, and comes back by itself if the picture cannot be shown. */
function logoHtml(t) {
  const name = esc(t.meta?.name || t.title);
  const logo = t.meta?.logo;
  if (!logo?.url) return name;
  return `<img class="title-logo" src="/api/image?url=${encodeURIComponent(logo.url)}" alt="" onload="checkLogo(this)" onerror="this.parentNode.classList.remove('has-logo');this.nextElementSibling.className='';this.remove()"><span class="${logo.he ? "sr-only" : "logo-name"}">${name}</span>`;
}
/* Black lettering cannot be read on this dark app: it is shown in white. */
window.checkLogo = (img) => {
  try {
    const canvas = document.createElement("canvas");
    canvas.width = 60; canvas.height = 30;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(img, 0, 0, 60, 30);
    const px = ctx.getImageData(0, 0, 60, 30).data;
    let light = 0, all = 0;
    for (let i = 0; i < px.length; i += 4) {
      light += (0.3 * px[i] + 0.59 * px[i + 1] + 0.11 * px[i + 2]) * px[i + 3];
      all += px[i + 3];
    }
    if (all && light / all < 70) img.classList.add("too-dark");
  } catch { /* Shown as it is. */ }
};

/* The big picture at the top, laid out like the Apple TV app: a label, the name, what kind
   of title it is, and a play button with a round "add to my list" next to it. */
function heroHtml(top) {
  const resume = top.seasons || top.versions ? resumePoint(top).label : "▶ נגן";
  const backdrop = top.meta?.backdrop || posterOf(top);
  const names = Object.fromEntries(shelfCache.map((x) => [x.id, x.name]));
  const kinds = [top.kind === "series" ? (kindName(top) === "תוכנית" ? "תוכנית טלוויזיה" : "סדרה") : "סרט"]
    .concat((top.tags || []).map((id) => names[id]).filter(Boolean).slice(0, 2));
  const fresh = freshness(top);
  const inList = myList.has(top.key);
  return `
    <section class="hero tv-hero" data-tint="${esc(top.meta?.poster || backdrop || "")}" data-roll="${esc(top.meta?.trailer || "")}" style="${backdrop ? `background-image:url('${esc(backdrop)}')` : ""}">
      <div class="tv-hero-text">
        <span class="tv-pill">${esc(fresh ? fresh[0] : kindName(top))}</span>
        <h1><button type="button" class="tv-title" data-open="${esc(top.key)}">${logoHtml(top)}</button></h1>
        <div class="tv-kinds">${esc(kinds.join(" · "))}</div>
        <div class="meta-line">${esc(factsText(top))}</div>
        <div class="tv-buttons">
          <button class="btn primary tv-play" data-play-title="${esc(top.key)}">${esc(resume)}</button>
          <button class="round-btn${inList ? " on" : ""}" data-mylist="${esc(top.key)}" title="${inList ? "הסר מהרשימה שלי" : "הוסף לרשימה שלי"}" aria-label="${inList ? "הסר מהרשימה שלי" : "הוסף לרשימה שלי"}">${inList ? "✓" : "＋"}</button>
        </div>
      </div>
    </section>`;
}

function listButton(key) {
  return `<button class="btn" data-mylist="${esc(key)}">${myList.has(key) ? "✓ ברשימה שלי" : "＋ הרשימה שלי"}</button>`;
}

const SHOW_TAGS = ["reality", "shows", "cooking"];
function kindName(t) {
  if (t.kind !== "series") return "סרט";
  return (t.tags || []).some((x) => SHOW_TAGS.includes(x)) ? "תוכנית" : "סדרה";
}

/* Small marks on a card: new this week, 4K, dubbed. */
/* "New" is by the day it came out, never by the day it reached Telegram: an old movie that was
   posted today only "came up lately". */
function freshness(t) {
  const m = t.meta || {}, ago = (day) => (day ? (Date.now() - new Date(day)) / 86400000 : Infinity);
  const out = ago(m.released), posted = ago(t.latest);
  if (m.released ? out > -60 && out < 120 : (m.year || t.year) >= new Date().getFullYear()) return ["חדש", "fresh"];
  if (!(posted >= -1 && posted < 7)) return null;
  const aired = t.kind === "series" ? ago(m.last_aired) : Infinity;
  return aired > -2 && aired < 21 ? ["פרק חדש", "fresh"] : ["עלה לאחרונה", "added"];
}
function cardBadges(t) {
  const out = [];
  const fresh = freshness(t);
  if (fresh) out.push(fresh);
  if (t.uhd) out.push(["4K", "uhd"]);
  if ((t.tags || []).includes("dubbed")) out.push(["מדובב", "dub"]);
  return out;
}

/* A title's card. `special` replaces its marks ({ badge: [text, look], sub }). */
function titleCard(t, special) {
  const inList = myList.has(t.key);
  const facts = [t.kind === "series" ? t.meta?.year || t.year : "", t.meta?.rating ? `★ ${t.meta.rating}` : ""].filter(Boolean).join(" · ");
  return cardHtml({
    more: `<span class="card-more">${facts ? `<bdi>${esc(facts)}</bdi>` : ""}<span class="card-play" role="button" ${watching[t.key] ? `data-resume="${esc(watching[t.key])}">▶ המשך` : `data-play-title="${esc(t.key)}">▶ נגן`}</span></span>`,
    actions: `<span class="card-actions"><span class="card-action${inList ? " on" : ""}" role="button" tabindex="0" data-mylist="${esc(t.key)}" title="${inList ? "הסר מהרשימה שלי" : "הוסף לרשימה שלי"}" aria-label="${inList ? "הסר מהרשימה שלי" : "הוסף לרשימה שלי"}">${inList ? "✓" : "＋"}</span></span>`,
    poster: posterOf(t),
    title: t.meta?.name || t.title,
    sub: special?.sub || (t.kind === "series" ? `${t.count} פרקים` : t.year || t.meta?.year || "סרט"),
    badges: special?.badge ? [special.badge] : cardBadges(t),
    attrs: `data-open="${esc(t.key)}"`,
  });
}

/* A show on the list with a new episode. */
function newsCard(t, label, badge = ["🔔 פרק חדש", "news"]) {
  return titleCard(t, { badge, sub: label });
}

/* "Coming soon": the next episode of shows on my list, with its day. Added after the home page
   is drawn, since TMDB is asked for it. */
function soonLabel(next) {
  const day = new Date(next.date + "T12:00");
  const days = Math.round((day - new Date(new Date().toDateString())) / 86400000);
  const when = days <= 0 ? "היום" : days === 1 ? "מחר" : days < 7 ? day.toLocaleDateString("he-IL", { weekday: "long" })
    : day.toLocaleDateString("he-IL", { day: "numeric", month: "numeric" });
  return `${when} · עונה ${next.season ?? "?"} פרק ${next.episode ?? "?"}`;
}
let upcomingCache = null; // { at, titles }: the dates change slowly, so ask the server at most every 10 minutes.
let homeRender = 0;
let soonDrawn = ""; // The row as it was drawn.
async function addUpcoming() {
  const render = homeRender;
  const list = myListItems.map((m) => m.key).join("|"); // A show just added to the list counts at once.
  if (!upcomingCache || upcomingCache.list !== list || Date.now() - upcomingCache.at > 600000) {
    const got = await api("/api/upcoming");
    upcomingCache = { at: Date.now(), list, titles: got.titles || [] };
  }
  const r = upcomingCache;
  // Only on the same home page that asked: a newer render adds its own row.
  if (render !== homeRender || (location.hash && location.hash !== "#/") || !r.titles.length) return;
  const known = new Set((current.titles || []).map((t) => t.key));
  current.titles = (current.titles || []).concat(r.titles.filter((t) => !known.has(t.key)));
  const cards = r.titles.map((t) => titleCard(t, { badge: ["בקרוב", "soon-badge"], sub: soonLabel(t.next) }));
  const section = `<section class="section soon" data-row="soon"><h2>בקרוב בסדרות שלך</h2><div class="row">${cards.join("")}</div></section>`;
  const before = main.querySelector(".soon");
  const place = homeOrder(), at = place.indexOf("soon");
  const own = prefs.row_order?.length ? [...main.querySelectorAll(":scope > .section[data-row]:not(.soon)")].filter((s) => place.indexOf(s.dataset.row) < at).pop() || main.querySelector(":scope > .section[data-row]:not(.soon)")?.previousElementSibling : null;
  const after = own || [...main.querySelectorAll(".section")].find((s) => s.querySelector('a[href="#/mylist"]')) ||
    main.querySelector(".section.inbox") || main.querySelector(".section:not(.soon)");
  if (before && soonDrawn === section) {
    if (after && after.nextElementSibling !== before) after.after(before);
    return;
  }
  before?.remove();
  soonDrawn = section;
  if (after) after.insertAdjacentHTML("afterend", section);
  else main.insertAdjacentHTML("beforeend", section);
}

/* A new episode on the home page, with "סבבה" to put the note away. */
function newsNoteCard(t, label) {
  return `<div class="news-item">${newsCard(t, label)}<button type="button" class="news-ok" data-news-ok="${esc(t.key)}">👍 סבבה</button></div>`;
}

/* A place in this week's top 10: the big number, then the poster. */
function topCard(t, n) {
  return `<div class="top-item${n > 9 ? " two" : ""}"><span class="top-num" aria-hidden="true">${n}</span>${titleCard(t)}</div>`;
}

/* A title another profile recommended: who sent it, and ✕ to put it away. */
function inboxCard(t, from) {
  return titleCard(t, { badge: [`💌 מ־${from}`, "from"] })
    .replace('<span class="card-actions">', `<span class="card-actions"><span class="card-action" role="button" tabindex="0" data-dismiss="${esc(t.key)}" title="הסר" aria-label="הסר את ההמלצה">✕</span>`);
}

/* "ערב טוב שי": by the hour on this device. */
function greetingHtml(onPicture) {
  const name = profiles.find((p) => p.id === profileId())?.name || "";
  const h = new Date().getHours();
  const [words, sign] = h >= 5 && h < 12 ? ["בוקר טוב", "☀️"] : h >= 12 && h < 17 ? ["צהריים טובים", "🌤️"] : h >= 17 && h < 22 ? ["ערב טוב", "🌙"] : ["לילה טוב", "✨"];
  return `<div class="greeting${onPicture ? " on-picture" : ""}">${words}${name ? ` <b>${esc(name)}</b>` : ""} <span aria-hidden="true">${sign}</span></div>`;
}

/* The top of the home page: big pictures that take turns, with dots to pick one. */
function carouselHtml(list) {
  return `<div class="hero-carousel" data-at="0">${list
    .map((t, i) => heroHtml(t).replace('<section class="hero tv-hero"', `<section class="hero tv-hero${i === 0 ? " active" : ""}"`))
    .join("")}<div class="hero-dots">${list
    .map((_, i) => `<button type="button" class="hero-dot${i === 0 ? " active" : ""}" data-slide="${i}" aria-label="תמונה ${i + 1}"></button>`)
    .join("")}</div></div>`;
}

/* The trailer plays silently behind the big picture (on a computer and on a TV), and at the top of
   a title's page (everywhere). The picture stays until the video really plays, so a trailer that cannot be shown changes nothing. */
let rolling = null; // { slide, frame, since }
let rollTimer = null;
function stopTrailer() {
  clearTimeout(rollTimer);
  if (!rolling) return;
  const { slide, box, sound } = rolling;
  sound.remove();
  rolling = null;
  slide.classList.remove("rolling");
  setTimeout(() => box.remove(), 700); // After it has faded back to the picture.
}
function heroInView() {
  const box = main.querySelector(".hero-carousel, .tv-hero");
  return box && !document.hidden && $("#titleModal").hidden && $("#player").hidden && $("#profiles").hidden && box.getBoundingClientRect().bottom > innerHeight * 0.35;
}
function titleInView(picture) {
  return picture.isConnected && !document.hidden && !$("#titleModal").hidden && $("#player").hidden && !$(".trailer-box") && picture.getBoundingClientRect().bottom > 60;
}
function rollTrailer(slide) {
  const inTitle = Boolean(slide?.closest("#titleModal"));
  if (!inTitle && !$("#titleModal").hidden) return; // The title over the page has its own.
  stopTrailer();
  const key = slide?.dataset.roll;
  const big = inTitle || document.body.classList.contains("tv") || matchMedia("(min-width: 900px) and (hover: hover)").matches;
  if (!/^[\w-]{6,20}$/.test(key || "") || !big || prefs.hero_trailer === false || navigator.connection?.saveData || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  rollTimer = setTimeout(() => {
    if (!slide.isConnected || !(inTitle ? titleInView(slide) : heroInView())) return;
    const box = document.createElement("div");
    box.className = "hero-video";
    box.innerHTML = `<iframe src="https://www.youtube-nocookie.com/embed/${key}?autoplay=1&mute=1&controls=0&playsinline=1&rel=0&disablekb=1&iv_load_policy=3&enablejsapi=1&origin=${encodeURIComponent(location.origin)}"
      title="" tabindex="-1" aria-hidden="true" allow="autoplay; encrypted-media"></iframe>`;
    const sound = document.createElement("button");
    sound.type = "button";
    sound.className = "round-btn hero-sound";
    sound.innerHTML = SOUND.off;
    sound.setAttribute("aria-label", "הפעלת הקול");
    const frame = box.querySelector("iframe");
    const say = (message) => frame.contentWindow?.postMessage(JSON.stringify(message), "https://www.youtube-nocookie.com");
    rolling = { slide, box, frame, sound, since: 0 };
    const mine = rolling;
    frame.onload = () => {
      let tries = 0;
      const ask = setInterval(() => (rolling !== mine || mine.since || ++tries > 20 ? clearInterval(ask) : say({ event: "listening", id: 1, channel: "widget" })), 500);
    };
    let loud = false;
    sound.onclick = (event) => {
      event.stopPropagation();
      loud = !loud;
      say({ event: "command", func: loud ? "unMute" : "mute", args: [] });
      sound.innerHTML = loud ? SOUND.on : SOUND.off;
      sound.setAttribute("aria-label", loud ? "השתקה" : "הפעלת הקול");
    };
    slide.prepend(box);
    slide.append(sound);
  }, inTitle ? 1200 : 3000);
}
const SOUND = {
  off: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM16 9.5l5 5m0-5-5 5"/></svg>',
  on: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM15.5 9a4.5 4.5 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11"/></svg>',
};
addEventListener("message", (event) => {
  if (!rolling || event.source !== rolling.frame.contentWindow || event.origin !== "https://www.youtube-nocookie.com") return;
  let message;
  try { message = JSON.parse(event.data); } catch { return; }
  const state = message.event === "onStateChange" ? message.info : message.info?.playerState;
  if (state === 1 && !rolling.since) {
    rolling.since = Date.now();
    rolling.slide.classList.add("rolling");
  } else if (state === 0 || message.event === "onError") stopTrailer();
});
document.addEventListener("visibilitychange", () => document.hidden && stopTrailer());

/* The page takes a hint of the color of the big picture's poster. */
const tints = {};
async function tintOf(url) {
  if (url in tints) return tints[url];
  const small = url.startsWith("/") ? url : `/api/image?url=${encodeURIComponent(url.replace(/(image\.tmdb\.org\/t\/p\/)[^/]+/, "$1w92"))}`;
  const img = new Image();
  img.src = small;
  await img.decode();
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 20;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(img, 0, 0, 20, 20);
  const px = ctx.getImageData(0, 0, 20, 20).data;
  let r = 0, g = 0, b = 0, all = 0;
  for (let i = 0; i < px.length; i += 4) {
    const max = Math.max(px[i], px[i + 1], px[i + 2]), min = Math.min(px[i], px[i + 1], px[i + 2]);
    const weight = 0.05 + ((max - min) / 255) ** 1.5; // Colorful parts count more than grey ones.
    r += px[i] * weight; g += px[i + 1] * weight; b += px[i + 2] * weight; all += weight;
  }
  // Always dark, and nearly nothing for a grey picture: only the hue is wanted.
  const most = Math.max(r, g, b) || 1, grey = Math.min(r, g, b) / most;
  const k = (130 * (1 - 0.75 * grey)) / most;
  return (tints[url] = `rgb(${Math.round(r * k)}, ${Math.round(g * k)}, ${Math.round(b * k)})`);
}
let tintWanted = null;
function tintPage(url) {
  tintWanted = url || null;
  const root = document.documentElement.style;
  if (!url) return void root.removeProperty("--tint");
  tintOf(url).then((color) => tintWanted === url && root.setProperty("--tint", color), () => tintWanted === url && root.removeProperty("--tint"));
}

let carouselTimer = null;
let carouselAt = 0; // Kept when the home page is drawn again while the library is read.
/* No zoom by two fingers or a double tap. An iPhone does not listen to the page's word alone. */
for (const name of ["gesturestart", "gesturechange"]) document.addEventListener(name, (event) => event.preventDefault(), { passive: false });
document.addEventListener("touchstart", (event) => event.touches.length > 1 && event.cancelable && event.preventDefault(), { passive: false });

/* On an iPhone a finger that comes in from the side of the screen goes a page back or forward. Here
   it only scrolls, like anywhere else: a touch that begins at the very side is ours, so the phone
   does not take it, and the scroll and the tap it stood for are done here. */
if (APPLE_TOUCH) {
  const SIDE = 20;
  let held = null;
  const scroller = (el, way) => {
    for (; el && el !== document.documentElement; el = el.parentElement) {
      const style = getComputedStyle(el), much = way === "x" ? el.scrollWidth - el.clientWidth : el.scrollHeight - el.clientHeight;
      if (much > 1 && /auto|scroll/.test(way === "x" ? style.overflowX : style.overflowY)) return el;
    }
    return null;
  };
  document.addEventListener("touchstart", (event) => {
    held = null;
    const t = event.touches[0];
    if (event.touches.length > 1 || (t.clientX > SIDE && t.clientX < innerWidth - SIDE)) return;
    if (!event.cancelable || event.target.closest("input, textarea, select, .order-grip, .pad")) return;
    event.preventDefault();
    held = { x: t.clientX, y: t.clientY, target: event.target, way: null, box: null };
  }, { passive: false });
  document.addEventListener("touchmove", (event) => {
    if (!held) return;
    const t = event.touches[0], dx = t.clientX - held.x, dy = t.clientY - held.y;
    if (!held.way) {
      if (Math.hypot(dx, dy) < 8) return;
      held.way = Math.abs(dx) > Math.abs(dy) ? "x" : "y";
      held.box = scroller(held.target, held.way);
    }
    if (held.way === "x") held.box?.scrollBy({ left: -dx, behavior: "instant" });
    else held.box?.scrollBy({ top: -dy, behavior: "instant" });
    held.x = t.clientX;
    held.y = t.clientY;
  }, { passive: true });
  document.addEventListener("touchend", () => {
    const was = held;
    held = null;
    if (was && !was.way && was.target.isConnected) was.target.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window, clientX: was.x, clientY: was.y }));
  }, { passive: true });
  document.addEventListener("touchcancel", () => (held = null), { passive: true });
}

const heroesStarted = new WeakSet();
function startCarousel() {
  const same = main.querySelector(".hero-carousel, .tv-hero");
  if (same && heroesStarted.has(same)) { // The page was drawn again around it: it goes on as it was.
    if (!rolling) rollTrailer(same.matches(".tv-hero") ? same : same.querySelector(".hero.active"));
    return;
  }
  if (same) heroesStarted.add(same);
  clearInterval(carouselTimer);
  if ($("#titleModal").hidden) stopTrailer();
  const box = main.querySelector(".hero-carousel");
  const only = main.querySelector(".tv-hero");
  tintPage(only?.dataset.tint);
  if (!box) return rollTrailer(only);
  const show = (n) => {
    const slides = box.querySelectorAll(".hero");
    const at = (n + slides.length) % slides.length;
    carouselAt = at;
    box.dataset.at = at;
    slides.forEach((s, i) => s.classList.toggle("active", i === at));
    box.querySelectorAll(".hero-dot").forEach((d, i) => d.classList.toggle("active", i === at));
    tintPage(slides[at].dataset.tint);
    rollTrailer(slides[at]);
  };
  show(carouselAt || 0);
  const tick = () => {
    if (!box.isConnected) return clearInterval(carouselTimer);
    if (!heroInView()) return void ($("#titleModal").hidden && stopTrailer());
    // A trailer that plays holds the picture for a while.
    if (rolling && Date.now() - (rolling.since || Date.now()) < 40000 && (rolling.since || (rolling.waits = (rolling.waits || 0) + 1) < 2)) return;
    show(Number(box.dataset.at) + 1);
  };
  carouselTimer = setInterval(tick, 7000);
  box.querySelector(".hero-dots").onclick = (event) => {
    const dot = event.target.closest("[data-slide]");
    if (!dot) return;
    show(Number(dot.dataset.slide));
    clearInterval(carouselTimer);
    carouselTimer = setInterval(tick, 9000);
  };
}

let homeTimer = null;

/* The rows of the home page, as they come by themselves. A profile may put them in its own order. */
const HOME_ROWS = [["continue", "המשך צפייה"], ["downloads", "ההורדות שלי"], ["mylist", "הרשימה שלי"], ["soon", "בקרוב בסדרות שלך"], ["news", "פרקים חדשים ברשימה שלך"],
  ["inbox", "המלצות מאחרים"], ["foryou", "מומלץ בשבילך"], ["story", "הסיפורים שאהבתם (מהשאלון)"], ["because", "כי צפית ב…"], ["top10", "טופ 10 השבוע"],
  ["new", "עלה לאחרונה בערוצים שלך"], ["shelves", "אולפנים וסוגים"]];
function homeOrder() {
  const usual = HOME_ROWS.map(([id]) => id), order = (prefs.row_order || []).filter((id) => usual.includes(id));
  // A row added to the app since then goes where it usually is: after the one before it.
  usual.forEach((id, n) => order.includes(id) || order.splice(n ? order.indexOf(usual[n - 1]) + 1 : 0, 0, id));
  return order;
}
function orderRowsDialog() {
  document.querySelector(".order-ask")?.remove();
  const names = Object.fromEntries(HOME_ROWS), box = document.createElement("div");
  box.className = "ask order-ask";
  const row = (id) => `<li data-id="${id}"><span class="order-grip" aria-hidden="true">≡</span><b>${esc(names[id])}</b>
    <button type="button" data-move="-1" aria-label="${esc(names[id])}: למעלה">▲</button><button type="button" data-move="1" aria-label="${esc(names[id])}: למטה">▼</button></li>`;
  box.innerHTML = `<div class="ask-card order-card" role="dialog" aria-modal="true" aria-labelledby="orderTitle"><h3 id="orderTitle">סידור השורות בדף הבית</h3>
    <p class="small">גוררים שורה למקום שלה, או לוחצים על החצים. זה רק בפרופיל שלך.</p>
    <ol class="order-list">${homeOrder().map(row).join("")}</ol>
    <div class="ask-buttons"><button type="button" class="btn primary" data-order-save>שמירה</button>
      <div class="order-more"><button type="button" class="btn" data-order-usual>הסדר הרגיל</button><button type="button" class="btn" data-ask="0">ביטול</button></div></div></div>`;
  const list = box.querySelector(".order-list");
  const ends = () => [...list.children].forEach((li, n, all) => { li.querySelector('[data-move="-1"]').disabled = !n; li.querySelector('[data-move="1"]').disabled = n === all.length - 1; });
  const glide = (change) => { // The rows that make way slide to their new place.
    const was = new Map([...list.children].map((li) => [li, li.offsetTop]));
    change();
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) for (const [li, top] of was) if (li !== held?.li && li.offsetTop !== top) li.animate([{ transform: `translateY(${top - li.offsetTop}px)` }, { transform: "none" }], { duration: 170, easing: "ease-out" });
    ends();
  };
  let held = null;
  const follow = () => {
    if (!held) return;
    const y = held.y - list.getBoundingClientRect().top + list.scrollTop - held.grab;
    for (let near; (near = held.li.previousElementSibling) && y < near.offsetTop + near.offsetHeight / 2; ) glide(() => near.before(held.li));
    for (let near; (near = held.li.nextElementSibling) && y + held.li.offsetHeight > near.offsetTop + near.offsetHeight / 2; ) glide(() => near.after(held.li));
    held.li.style.transform = `translateY(${y - held.li.offsetTop}px) scale(1.02)`;
  };
  const roll = () => { // Held at the edge of a long list: it scrolls.
    if (!held) return;
    const r = list.getBoundingClientRect(), by = held.y < r.top + 36 ? -7 : held.y > r.bottom - 36 ? 7 : 0;
    if (by) { list.scrollTop += by; follow(); }
    requestAnimationFrame(roll);
  };
  list.addEventListener("pointerdown", (e) => {
    const li = e.target.closest("li");
    // A finger drags by the grip, so that the list can still be scrolled; a mouse, from anywhere.
    if (!li || held || e.button || e.target.closest("button") || (e.pointerType !== "mouse" && !e.target.closest(".order-grip"))) return;
    e.preventDefault();
    held = { li, id: e.pointerId, y: e.clientY, grab: e.clientY - li.getBoundingClientRect().top };
    try { list.setPointerCapture(e.pointerId); } catch {}
    li.classList.add("held");
    navigator.vibrate?.(10);
    requestAnimationFrame(roll);
  });
  list.addEventListener("pointermove", (e) => { if (held?.id === e.pointerId) { held.y = e.clientY; follow(); } });
  const drop = (e) => {
    if (!held || held.id !== e.pointerId) return;
    held.li.classList.remove("held");
    held.li.style.transform = "";
    held = null;
  };
  list.addEventListener("pointerup", drop);
  list.addEventListener("pointercancel", drop);
  const save = async (order) => {
    box.remove();
    await savePrefs({ row_order: order });
    if (!location.hash || location.hash === "#/") showHome().catch(() => {});
  };
  box.addEventListener("click", (e) => {
    const move = e.target.closest("[data-move]");
    if (move) {
      const li = move.closest("li"), up = move.dataset.move === "-1";
      glide(() => (up ? li.previousElementSibling?.before(li) : li.nextElementSibling?.after(li)));
      (move.disabled ? li.querySelector("[data-move]:not(:disabled)") : move).focus({ preventScroll: true });
      li.scrollIntoView({ block: "nearest" });
    } else if (e.target.closest("[data-order-save]")) save([...list.children].map((li) => li.dataset.id));
    else if (e.target.closest("[data-order-usual]")) save([]);
    else if (e.target === box || e.target.closest('[data-ask="0"]')) box.remove();
  });
  box.addEventListener("keydown", (e) => e.key === "Escape" && box.remove());
  ends();
  document.body.append(box);
  box.querySelector("[data-order-save]").focus({ preventScroll: true });
}

async function showHome() {
  document.title = "Shay's Time";
  clearTimeout(homeTimer);
  if (!main.querySelector(".hero, .section")) main.innerHTML = skeleton("home");
  let browseError = null;
  const [home, shelf] = await Promise.all([api("/api/home"), api("/api/browse").catch((e) => { browseError = e; return null; })]);
  if (location.hash && location.hash !== "#/") return; // Moved to another page meanwhile.
  // The library did not answer: say so, never "your library is empty".
  if (!shelf && home.online && browseError?.message !== "pin") throw browseError || new Error("browse");
  const browse = shelf || { titles: [], rows: [], hero: null, scanning: false };
  const byKey = Object.fromEntries(browse.titles.map((t) => [t.key, t]));
  current = { query: "", titles: browse.titles };
  keepWall(browse.titles);
  watching = Object.fromEntries(home.continue.filter((p) => p.key).map((p) => [p.key, p.id]));
  setMyList(home.mylist);
  applyPrefs(home.prefs);
  seen = home.seen || {};
  wantedList = home.wanted || [];
  ownerAccess = home.owner || "";
  dl = Object.fromEntries(home.downloads.map((i) => [i.id, i]));
  let html = home.online
    ? ""
    : `<div class="offline">אין כרגע חיבור לספרייה של שי. ההורדות שלכם זמינות לצפייה.</div>`;
  // On a phone, what is on the phone comes first (it plays with no connection), then the Mac's.
  const ready = (ON_PHONE ? Object.values(phone).filter((i) => i.status === "done").reverse().map((i) => ({ ...i, where: "📱 באייפון" })) : [])
    .concat(home.downloads.filter((i) => i.status === "done" && !(ON_PHONE && phone[i.id]?.status === "done")).reverse()
      .map((i) => ({ ...i, where: ON_PHONE ? "על המק" : "אופליין" })));
  if (browse.shelves) shelfCache = browse.shelves;
  const hero = byKey[browse.hero];
  const heroes = (browse.heroes || []).map((k) => byKey[k]).filter(Boolean);
  html += greetingHtml(Boolean(hero || heroes.length));
  const install = installBanner();
  if (heroes.length > 1) html += carouselHtml(heroes);
  else if (hero) html += heroHtml(hero);
  html += install;
  if (install) bindInstall();
  else if (home.taste === false && browse.titles.length >= 12 && !localStorage.getItem(`tasteAway:${profileId()}`)) html += tasteBanner();
  if (browse.titles.length >= 12) html += tonightCard();
  html += arrivedHtml(); // What a search was waiting for, right under the big pictures.
  if (browse.scanning && browse.titles.length < 20) {
    const progress = browse.chats_total ? ` (${browse.chats_done} מתוך ${browse.chats_total} ערוצים וקבוצות)` : "";
    html += `<div class="scanning"><span class="dot"></span>מכינים את הספרייה מהערוצים שלך${progress}…</div>`;
  }
  const parts = []; // [which row it is, its html]: put together in the order this profile chose.
  if (home.continue.length) {
    parts.push(["continue", `<section class="section" data-row="continue"><h2>המשך צפייה</h2><div class="row wide">${home.continue
      .map((p) =>
        cardHtml({
          wide: true,
          poster: p.poster || `/thumb/${encodeURIComponent(p.id)}`,
          title: p.title,
          sub: p.subtitle,
          left: p.up_next || !p.duration ? "" : leftText(p.duration - p.position),
          progress: p.duration ? p.position / p.duration : 0,
          badge: p.up_next ? "הפרק הבא" : "",
          attrs: `data-resume="${esc(p.id)}"`,
          actions: `<span class="card-actions">
            ${p.key ? `<span class="card-action" role="button" tabindex="0" data-open="${esc(p.key)}" title="${p.key.endsWith("~movie") ? "לדף הסרט" : "לדף הסדרה"}" aria-label="${p.key.endsWith("~movie") ? "מעבר לדף הסרט" : "מעבר לדף הסדרה"}"><svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" d="M9 6h11M9 12h11M9 18h11"/><circle cx="4.5" cy="6" r="1.4" fill="currentColor"/><circle cx="4.5" cy="12" r="1.4" fill="currentColor"/><circle cx="4.5" cy="18" r="1.4" fill="currentColor"/></svg></span>` : ""}
            <span class="card-action" role="button" tabindex="0" data-watched="${esc(p.id)}" title="צפיתי" aria-label="סמן כנצפה">✓</span>
            <span class="card-action" role="button" tabindex="0" data-forget="${esc(p.id)}" title="הסר מהמשך צפייה" aria-label="הסר מהמשך צפייה">✕</span>
          </span>`,
        })
      )
      .join("")}</div></section>`]);
  }
  if (ready.length) {
    parts.push(["downloads", `<section class="section" data-row="downloads"><h2><a href="#/downloads">ההורדות שלי ›</a></h2><div class="row wide">${ready
      .map((i) =>
        cardHtml({ wide: true, poster: downloadPicture(i), title: i.title, sub: i.subtitle, badge: i.where, attrs: `data-resume="${esc(i.id)}"` })
      )
      .join("")}</div></section>`]);
  }
  if (home.mylist.length) {
    parts.push(["mylist", `<section class="section" data-row="mylist"><h2><a href="#/mylist">הרשימה שלי ›</a></h2><div class="row">${home.mylist
      .map((m) => listCard(m, byKey))
      .join("")}</div></section>`]);
  }
  if (browse.shelves) shelfCache = browse.shelves;
  browse.rows.forEach((row, i) => {
    const titles = row.keys.map((k) => byKey[k]).filter(Boolean);
    const heading = rowHeading(row);
    const cards = row.inbox
      ? titles.map((t) => inboxCard(t, row.from[t.key]))
      : row.news
        ? titles.map((t) => newsNoteCard(t, row.label[t.key]))
        : row.top
          ? titles.map((t, n) => topCard(t, n + 1))
          : titles.map(titleCard);
    if (titles.length) parts.push([row.id || "", `<section class="section${row.inbox ? " inbox" : ""}${row.top ? " top10" : ""}" data-row="${esc(row.id || "")}"><h2>${heading}</h2><div class="row">${cards.join("")}</div></section>`]);
  });
  const order = homeOrder();
  html += parts.sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0])).map(([, part]) => part).join("");
  if (parts.length > 1) html += `<div class="order-rows"><button type="button" class="btn" data-order-rows>⇅ סידור השורות</button></div>`;
  if (!html.includes("<section")) {
    html += `<div class="empty welcome"><div class="brand-mark" aria-hidden="true"></div>
      <h2 class="wordmark" dir="ltr">SHAY’S TIME</h2>
      <div class="rule" aria-hidden="true"></div>
      <div class="tagline" dir="ltr">BLACK TIE · PYJAMAS WELCOME</div>
      <p>מה בא לכם לראות? כל הספרייה של שי מחכה כאן.</p></div>`;
  }
  paint(html);
  homeRender++;
  setTimeout(() => showUpdates(), 800);
  startCarousel();
  addUpcoming().catch(() => {});
  if (document.activeElement !== $("#searchInput")) $("#searchInput").value = ""; // Not while typing.
  home.continue.forEach((p) => (resumeIndex[p.id] = p));
  // While the channels are still being read, add what has arrived (only if nothing is open).
  if (browse.scanning || browse.busy) {
    homeTimer = setTimeout(() => {
      const typing = document.activeElement === $("#searchInput");
      if ((!location.hash || location.hash === "#/") && $("#titleModal").hidden && $("#player").hidden && !typing) showHome().catch(() => {});
    }, browse.titles.length < 20 ? 6000 : 60000);
  }
}
const resumeIndex = {};
let seen = {}; // video id -> how much was watched, 0 to 1

function setMyList(items) {
  myListItems = items;
  myList.clear();
  items.forEach((m) => myList.add(m.key));
}

function listCard(m, byKey) {
  return cardHtml({
    poster: byKey?.[m.key]?.meta?.poster || m.poster || (m.thumb_id ? `/thumb/${encodeURIComponent(m.thumb_id)}` : null),
    title: m.title,
    sub: m.note ? `📝 ${m.note}` : undefined,
    attrs: `data-open="${esc(m.key)}"`,
    actions: `<span class="card-actions"><span class="card-action on" role="button" tabindex="0" data-mylist="${esc(m.key)}" title="הסר מהרשימה שלי" aria-label="הסר מהרשימה שלי">✓</span></span>`,
  });
}

/* Pages from the menu: My List, Series, Movies. */
async function showMyList() {
  document.title = "הרשימה שלי · Shay's Time";
  $("#searchInput").value = "";
  const [home, shelf] = await Promise.all([api("/api/home"), api("/api/browse").catch(() => null)]);
  if (location.hash !== "#/mylist") return;
  setMyList(home.mylist);
  const titles = shelf ? shelf.titles : [];
  current = { query: "", titles };
  const byKey = Object.fromEntries(titles.map((t) => [t.key, t]));
  paint(home.mylist.length
    ? `<section class="section page"><h2>הרשימה שלי</h2><div class="grid">${home.mylist.map((m) => listCard(m, byKey)).join("")}</div></section>`
    : emptyHtml("list", "הרשימה שלך ריקה", "לחצו על <b>＋</b> בפינת כל סרט או סדרה, והם יחכו לכם כאן.", goTo("#/movies", "לבחור סרט") + `<a class="btn" href="#/series">לבחור סדרה</a>`));
}

/* The way to the Marvel watching order: from the movies and series pages, the Marvel shelf and
   row, a Marvel title and a search for Marvel. */
const marvelLink = (cls = "chip") => (prefs.kids_only ? "" : `<a class="${cls} marvel-link" href="#/c/marvel-order">מארוול: סדר הצפייה ›</a>`);
const rowHeading = (row) => (row.more ? `<a href="${row.more}">${esc(row.name)} ›</a>${row.more === "#/c/marvel" ? ` ${marvelLink()}` : ""}` : esc(row.name));

const marvelSearch = (query) => (/מארוול|מארבל|marvel|\bmcu\b/i.test(query) ? `<p>${marvelLink()}</p>` : "");

let kindObserver = null;
/* The series page and the movies page: a few big pictures, then rows (new, series of movies,
   best rated, every kind of story and studio), like a streaming service. All of them: at the end. */
async function showKind(kind) {
  const name = kind === "series" ? "סדרות" : "סרטים";
  const hash = location.hash;
  document.title = `${name} · Shay's Time`;
  paintLoading(skeleton());
  const page = await api(`/api/kind?kind=${kind}`);
  if (location.hash !== hash) return;
  const byKey = Object.fromEntries(page.titles.map((t) => [t.key, t]));
  current = { query: "", titles: page.titles };
  const all = `#/${kind === "series" ? "series" : "movies"}/all`;
  if (!page.total) {
    paint(emptyHtml("tv", `אין עדיין ${name}`, "הספרייה עוד נקראת מהערוצים שלך. עוד כמה דקות יהיה כאן מה לראות.", goTo("#/channels", "לערוצים")));
    return;
  }
  const heroes = page.heroes.map((k) => byKey[k]).filter(Boolean);
  let html = heroes.length > 1 ? carouselHtml(heroes) : heroes.length ? heroHtml(heroes[0]) : "";
  html += `<div class="kind-head"><h1>${name}</h1><a class="chip" href="${all}">כל ה${name} (${page.total}) ›</a><a class="chip" href="#/shelves">קטגוריות ›</a>${marvelLink()}</div>`;
  for (const row of page.rows) {
    const titles = row.keys.map((k) => byKey[k]).filter(Boolean);
    if (!titles.length) continue;
    const heading = rowHeading(row);
    const cards = row.label
      ? titles.map((t) => newsCard(t, row.label[t.key], ["סדרת סרטים"]))
      : row.top
        ? titles.map((t, n) => topCard(t, n + 1))
        : titles.map(titleCard);
    html += `<section class="section${row.top ? " top10" : ""}"><h2>${heading}</h2><div class="row">${cards.join("")}</div></section>`;
  }
  html += `<section class="section"><a class="btn kind-all" href="${all}">לכל ה${name} (${page.total}) ›</a></section>`;
  paint(html);
  startCarousel();
}

async function showAllOfKind(kind) {
  const name = kind === "series" ? "סדרות" : "סרטים";
  return showList({ name: `כל ה${name}`, hash: `#/${kind === "series" ? "series" : "movies"}/all`, params: `kind=${kind}`, empty: `אין עדיין ${name}` });
}

/* The channels tab: every channel and group the library reads, with its picture. */
async function showChannels() {
  const removing = repainting() && !!main.querySelector(".channels-page.removing"); // Drawn again: still choosing what to remove.
  document.title = "ערוצים · Shay's Time";
  $("#searchInput").value = "";
  paintLoading(skeleton("grid"));
  const [{ chats, removed = [] }, mac] = await Promise.all([api("/api/channels"), api("/api/owner").catch(() => null)]);
  if (location.hash !== "#/channels") return;
  const mine = mac?.access === "open"; // Removing a channel is for the owner: it goes from every profile.
  const withTitles = chats.filter((c) => c.titles > 0 || c.fav).sort((a, b) => b.fav - a.fav || (b.latest || "").localeCompare(a.latest || "") || b.titles - a.titles);
  if (!withTitles.length && !removed.length) {
    paint(emptyHtml("plane", "עוד אין ערוצים", "הספרייה עדיין קוראת את הערוצים שלך בטלגרם."));
    return;
  }
  const tile = (c) => {
    const letter = esc([...(c.name || "?").replace(/^[^\p{L}\p{N}]+/u, "")][0] || "?");
    return `<a class="channel-tile" href="#/ch/${encodeURIComponent(c.peer)}" data-name="${esc((c.name || "").toLowerCase())}">
      <span class="channel-pic" style="--h:${[...c.peer].reduce((a, x) => (a * 31 + x.charCodeAt(0)) % 9973, 7) * 47 % 360}"><b>${letter}</b>
        <img src="/chatpic/${encodeURIComponent(c.peer)}" alt="" loading="lazy" onerror="this.remove()"></span>
      <span class="channel-name">${esc(c.name || c.peer)}</span>
      <span class="small">${c.titles} כותרים${c.read < 100 ? ` · נקרא ${c.read}%` : ""}</span>
      <span class="channel-star${c.fav ? " on" : ""}" role="button" tabindex="0" data-fav-chat="${esc(c.peer)}" aria-label="${c.fav ? "הסר ממועדפים" : "ערוץ מועדף: לקרוא אותו קודם"}" title="${c.fav ? "מועדף" : "ערוץ מועדף: נקרא ראשון ומהר"}">${c.fav ? "★" : "☆"}</span>
      ${mine ? `<span class="channel-remove" role="button" tabindex="0" data-remove-chat="${esc(c.peer)}" aria-label="להסיר את ${esc(c.name || c.peer)} מהאפליקציה">✕</span>` : ""}</a>`;
  };
  const reading = chats.filter((c) => c.read < 100).length;
  paint(`<section class="section page channels-page${removing ? " removing" : ""}"><h2>הערוצים שלי</h2>
    <p class="small channels-note">⭐ ערוץ מועדף נקרא ראשון וכולו, מהר יותר, כך שכל מה שיש בו מופיע בחיפוש.${reading ? ` עדיין קוראים ${reading} ערוצים עד הסוף.` : " כל הערוצים נקראו עד הסוף ✓"}</p>
    <div class="channels-tools"><input class="channel-filter" id="channelsFilter" placeholder="חיפוש ערוץ…" aria-label="חיפוש ערוץ">
      ${mine && withTitles.length ? `<button type="button" class="btn" id="channelsRemove" aria-pressed="${removing}">${removing ? "סיום" : "הסרת ערוצים"}</button>` : ""}</div>
    <p class="small channels-remove-note">לחצו ✕ על ערוץ שלא קשור לכאן. הוא והתוכן שנמצא רק בו ייעלמו מהאפליקציה, לכל הפרופילים. בטלגרם לא משתנה כלום.</p>
    <div class="channel-grid">${withTitles.map(tile).join("")}</div>
    ${mine && removed.length ? `<details class="channels-removed"><summary>ערוצים שהוסרו (${removed.length})</summary><ul class="channel-list">${removed
      .map((c) => `<li class="channel-row"><b>${esc(c.name)}</b><button type="button" class="btn" data-return-chat="${esc(c.peer)}">להחזיר</button></li>`).join("")}</ul></details>` : ""}</section>`);
  const setRemoved = async (peer, on) => {
    try {
      await api("/api/channels/remove", { method: "POST", body: JSON.stringify({ peer, on }) });
      return true;
    } catch {
      toast("לא נשמר. נסו שוב.");
      return false;
    }
  };
  const bringBack = async (peer) => {
    if (!(await setRemoved(peer, false))) return;
    toast("הערוץ חזר ✓");
    if (location.hash === "#/channels") showChannels().catch(() => {});
  };
  if ($("#channelsRemove")) $("#channelsRemove").onclick = (event) => {
    const on = main.querySelector(".channels-page").classList.toggle("removing");
    event.currentTarget.textContent = on ? "סיום" : "הסרת ערוצים";
    event.currentTarget.setAttribute("aria-pressed", on);
  };
  main.querySelectorAll(".channel-tile").forEach((a) => (a.onclick = (event) => {
    // While removing, a tap anywhere on a channel does not open it; only its ✕ removes.
    if (a.closest(".removing")) event.preventDefault();
  }));
  main.querySelectorAll("[data-remove-chat]").forEach((x) => {
    const remove = async (event) => {
      event.preventDefault();
      event.stopPropagation();
      const a = x.closest(".channel-tile"), peer = x.dataset.removeChat;
      if (a.classList.contains("going")) return;
      a.classList.add("going");
      if (!(await setRemoved(peer, true))) return a.classList.remove("going");
      toast(`${a.querySelector(".channel-name").textContent} הוסר ✓`, null, { label: "ביטול", run: () => bringBack(peer) });
      await leaveRow(a);
      if (location.hash === "#/channels" && !main.querySelector(".channel-tile.going")) showChannels().catch(() => {});
    };
    x.onclick = remove;
    x.onkeydown = (e) => (e.key === "Enter" || e.key === " ") && remove(e);
  });
  main.querySelectorAll("[data-return-chat]").forEach((b) => (b.onclick = () => { b.disabled = true; bringBack(b.dataset.returnChat).finally(() => (b.disabled = false)); }));
  main.querySelectorAll("[data-fav-chat]").forEach((star) => {
    const toggle = async (event) => {
      event.preventDefault();
      event.stopPropagation();
      const on = !star.classList.contains("on");
      try {
        await api("/api/channels/fav", { method: "POST", body: JSON.stringify({ peer: star.dataset.favChat, on }) });
      } catch {
        return toast("לא נשמר. נסו שוב.");
      }
      toast(on ? "⭐ מועדף: המק קורא אותו עכשיו, ראשון וכולו" : "הוסר מהמועדפים");
      showChannels();
    };
    star.onclick = toggle;
    star.onkeydown = (e) => (e.key === "Enter" || e.key === " ") && toggle(e);
  });
  $("#channelsFilter").oninput = (event) => {
    const q = event.target.value.trim().toLowerCase();
    main.querySelectorAll(".channel-tile").forEach((a) => (a.hidden = q && !a.dataset.name.includes(q)));
  };
}

let channelNames = {};
async function showChannel(peer) {
  if (!channelNames[peer]) channelNames = Object.fromEntries((await api("/api/channels")).chats.map((c) => [c.peer, c.name]));
  const name = channelNames[peer] || peer;
  return showList({ name, hash: `#/ch/${encodeURIComponent(peer)}`, params: `chat=${encodeURIComponent(name)}`, empty: `אין עדיין כותרים מ${name}`, filters: true });
}

let shelfCache = [];
async function showShelf(id) {
  if (!shelfCache.length) shelfCache = (await api("/api/shelves")).shelves;
  const shelf = shelfCache.find((x) => x.id === id);
  const name = shelf ? shelf.name : id;
  return showList({ name, hash: `#/c/${id}`, params: `shelf=${encodeURIComponent(id)}`, empty: `אין עדיין כותרים ב${name}`, filters: true });
}

// One grid of the library (series, movies or a shelf), more of it loaded while scrolling down.
async function showList({ name, hash, params, empty, filters = false }) {
  document.title = `${name} · Shay's Time`;
  $("#searchInput").value = "";
  paintLoading(skeleton("grid"));
  kindObserver?.disconnect();
  const again = repainting(); // The same filter and as many cards as there were.
  let kind = (again && main.querySelector("[data-list-kind].on")?.dataset.listKind) || "";
  const many = Math.max(60, again ? main.querySelectorAll("#kindGrid > *").length : 0);
  const query = () => `${params}${kind ? `&kind=${kind}` : ""}`;
  const parts = await Promise.all(Array.from({ length: Math.ceil(many / 200) }, (_, n) => api(`/api/library?${query()}&offset=${n * 200}&limit=${Math.min(200, many - n * 200)}`)));
  const first = { ...parts[0], titles: parts.flatMap((p) => p.titles) };
  if (location.hash !== hash) return;
  current = { query: "", titles: first.titles };
  if (!first.titles.length && !kind) {
    paint(emptyHtml("search", esc(empty), first.busy ? "הספרייה עוד נקראת מהערוצים שלך, נסו שוב בעוד כמה דקות." : "חפשו למעלה כדי למצוא עוד.", goTo("#/", "לדף הבית")));
    return;
  }
  const reading = first.reading_back
    ? `<div class="scanning"><span class="dot"></span>עדיין קורא את ההיסטוריה של ${first.reading_back} ערוצים. עוד כותרים יתווספו כאן מעצמם.</div>`
    : "";
  const filterButtons = filters
    ? `<div class="chips list-filter">${[["", "הכל"], ["series", "סדרות"], ["movie", "סרטים"]]
        .map(([k, label]) => `<button class="chip${k === kind ? " on" : ""}" data-list-kind="${k}">${label}</button>`)
        .join("")}</div>`
    : "";
  paint(`${reading}<section class="section page"><h2>${esc(name)} (<span id="listTotal">${first.total}</span>)</h2>${hash === "#/c/marvel" ? `<p>${marvelLink()}</p>` : ""}${filterButtons}
    <div class="grid" id="kindGrid">${first.titles.map(titleCard).join("")}</div><div id="kindMore" class="more-marker"></div></section>`);
  let offset = first.titles.length;
  let total = first.total;
  let loading = false;
  kindObserver = new IntersectionObserver(async (entries) => {
    if (!entries.some((e) => e.isIntersecting) || loading || offset >= total || location.hash !== hash) return;
    loading = true;
    const asked = kind;
    const page = await api(`/api/library?${query()}&offset=${offset}&limit=60`).catch(() => null);
    loading = false;
    if (!page || location.hash !== hash || asked !== kind) return;
    offset += page.titles.length;
    current.titles = current.titles.concat(page.titles);
    $("#kindGrid")?.insertAdjacentHTML("beforeend", page.titles.map(titleCard).join(""));
  }, { root: SHELL ? main : null, rootMargin: "800px" });
  kindObserver.observe($("#kindMore"));
  main.querySelectorAll("[data-list-kind]").forEach((button) => {
    button.onclick = async () => {
      kind = button.dataset.listKind;
      main.querySelectorAll("[data-list-kind]").forEach((b) => b.classList.toggle("on", b === button));
      const page = await api(`/api/library?${query()}&limit=60`).catch(() => null);
      if (!page || location.hash !== hash) return;
      offset = page.titles.length;
      total = page.total;
      current.titles = page.titles;
      $("#listTotal").textContent = page.total;
      $("#kindGrid").innerHTML = page.titles.map(titleCard).join("") || `<p class="small">אין כאן ${kind === "series" ? "סדרות" : "סרטים"}.</p>`;
    };
  });
}

// The shelves a title is on, as links: "מארוול · אקשן והרפתקאות · מדובב לעברית".
function tagChips(t) {
  const names = Object.fromEntries(shelfCache.map((x) => [x.id, x.name]));
  const links = (t.tags || []).filter((id) => names[id]).map((id) => `<a class="tag-chip" href="#/c/${esc(id)}">${esc(names[id])}</a>`);
  if ((t.tags || []).includes("marvel")) links.push(marvelLink("tag-chip"));
  const saga = t.kind === "movie" && !prefs.kids_only && t.meta?.collection;
  if (saga && /^\d+$/.test(saga.id)) links.push(`<a class="tag-chip saga-link" href="#/saga/${saga.id}">${esc((saga.name || "כל הסדרה").replace(/\s*[-–]?\s*(אוסף|collection)$/i, ""))}: כל הסרטים לפי הסדר ›</a>`);
  return links.length ? `<div class="tag-chips">${links.join("")}</div>` : "";
}

function shelfTile(shelf) {
  const pics = shelf.posters.map((p) => `<img src="${esc(p)}" alt="" loading="lazy">`).join("");
  const count = shelf.count == null ? "לפי הסדר הנכון" : `${shelf.count} כותרים`;
  return `<a class="shelf-tile${shelf.posters.length ? "" : " plain"}" href="#/c/${esc(shelf.id)}" style="--c:${esc(shelf.color)}">
    <span class="shelf-pics" aria-hidden="true">${pics}</span>
    <span class="shelf-name">${esc(shelf.name)}</span><span class="shelf-count">${count}</span></a>`;
}

function shelvesHtml(shelves, more = true) {
  const studios = shelves.filter((x) => x.group === "studio");
  const genres = shelves.filter((x) => x.group === "genre");
  let html = "";
  if (studios.length)
    html += `<section class="section"><h2>${more ? `<a href="#/shelves">אולפנים וערוצים ›</a>` : "אולפנים וערוצים"}</h2><div class="row shelves">${studios.map(shelfTile).join("")}</div></section>`;
  if (genres.length)
    html += `<section class="section"><h2>${more ? `<a href="#/shelves">קטגוריות ›</a>` : "קטגוריות"}</h2><div class="row shelves">${genres.map(shelfTile).join("")}</div></section>`;
  return html;
}

async function showShelves() {
  document.title = "קטגוריות · Shay's Time";
  $("#searchInput").value = "";
  paintLoading(`<div class="spinner"></div>`);
  const { shelves } = await api("/api/shelves");
  shelfCache = shelves;
  if (location.hash !== "#/shelves") return;
  paint(shelves.length
    ? `<div class="page shelves-page">${shelvesHtml(shelves, false).replaceAll('class="row shelves"', 'class="grid shelves"')}</div>`
    : emptyHtml("tv", "אין עדיין קטגוריות", "הקטגוריות נבנות מהפוסטרים והמידע של TMDB. זה לוקח כמה דקות אחרי שהספרייה נקראת.", goTo("#/", "לדף הבית")));
}

/* A list to watch in order: how much of it was seen, a ✓ on each line, and what comes next. */
function seenHead(items) {
  const out = items.filter((i) => i.out);
  const done = out.filter((i) => i.seen).length;
  const next = out.find((i) => !i.seen);
  return `<div class="list-seen"><div class="list-seen-line"><b>ראית ${done} מתוך ${out.length}</b>${done && done === out.length ? "<span>🎉 סיימת הכול</span>" : ""}</div>
    <div class="mac-meter"><i style="width:${out.length ? (done / out.length) * 100 : 0}%"></i></div>
    ${next ? `<button type="button" class="btn next-up" ${next.open ? `data-open="${esc(next.open)}"${next.season ? ` data-season-open="${next.season}"` : ""}` : `data-search="${esc(next.name)}"`}>${next.open ? "▶" : "🔎"} הבא בתור: <bdi>${esc(next.name)}</bdi>${next.season > 1 ? ` · עונה ${next.season}` : ""}</button>` : ""}
    <p class="small">ראית משהו במקום אחר? לחיצה על העיגול מסמנת אותו.</p></div>`;
}
const seenButton = (i) => `<button type="button" class="wo-seen${i.seen ? " on" : ""}" data-seen-mark="${esc(i.seen_id)}" aria-pressed="${Boolean(i.seen)}" aria-label="${i.seen ? "ראיתי. לחיצה מבטלת" : "לסמן שראיתי"}" title="${i.seen ? "ראיתי" : "לסמן שראיתי"}">✓</button>`;
function bindSeen(items, redraw) {
  main.querySelectorAll("[data-seen-mark]").forEach((b) => (b.onclick = async (event) => {
    event.stopPropagation(); // Not the line under it, which opens the title.
    const id = b.dataset.seenMark, seenNow = !b.classList.contains("on");
    const mine = items.filter((i) => i.seen_id === id);
    const set = (value) => { for (const i of mine) i.seen = value; redraw(); };
    set(seenNow);
    pop([...main.querySelectorAll("[data-seen-mark]")].find((x) => x.dataset.seenMark === id));
    try {
      await api("/api/seen", { method: "POST", body: JSON.stringify({ id, seen: seenNow }) });
    } catch {
      set(!seenNow);
      toast("הסימון לא נשמר. נסו שוב.", "error");
    }
  }));
}

// The Marvel movies and shows in the order to watch them, the missing ones a search away.
async function showMarvel() {
  const hash = "#/c/marvel-order";
  document.title = "מארוול: סדר הצפייה · Shay's Time";
  $("#searchInput").value = "";
  paintLoading(`<div class="spinner"></div>`);
  let order = localStorage.getItem("marvelOrder") || "story";
  const render = async () => {
    const data = await api(`/api/marvel?order=${order}`);
    if (location.hash === hash) draw(data);
  };
  const draw = (data) => {
    const byKey = Object.fromEntries(data.titles.map((t) => [t.key, t]));
    current = { query: "", titles: data.titles };
    const have = data.entries.filter((e) => e.here).length;
    const seasonsOf = {};
    for (const e of data.entries) if (e.season) seasonsOf[e.name] = (seasonsOf[e.name] || 0) + 1;
    const kindOf = (e) =>
      e.kind === "short" ? "סרטון קצר" : e.kind === "movie" ? "סרט" : seasonsOf[e.name] > 1 ? `סדרה · עונה ${e.season}` : "סדרה";
    const since = data.entries.findIndex((e) => e.since);
    const sinceNote = `<li class="wo-note">יצאו אחרי העדכון האחרון של הרשימה הרשמית, לפי תאריך היציאה</li>`;
    paint(`<section class="section page marvel-page">
      <h2>מארוול: סדר הצפייה</h2>
      <p class="small">הרשימה הרשמית של מארוול ו-Disney+, עם כל עונה במקום שלה.<br>${have} מתוך ${data.entries.length} נמצאים בספרייה שלך. מה שחסר אפשר לחפש בלחיצה.</p>
      ${seenHead(data.entries.map((e) => ({ ...e, out: true, open: e.here ? e.key : null })))}
      <div class="chips list-filter">
        <button class="chip${order === "story" ? " on" : ""}" data-marvel-order="story">לפי הסיפור (כרונולוגי)</button>
        <button class="chip${order === "release" ? " on" : ""}" data-marvel-order="release">לפי סדר היציאה</button>
      </div>
      <ol class="watch-order">${data.entries
        .map((e, i) => {
          const t = e.key && byKey[e.key];
          const kind = kindOf(e);
          const note = order === "story" && i === since ? sinceNote : "";
          if (t)
            return `${note}<li class="wo-item ${e.here ? "has" : "missing"}${e.seen ? " seen" : ""}" data-open="${esc(t.key)}"${e.season ? ` data-season-open="${e.season}"` : ""} tabindex="0">
              ${seenButton(e)}<span class="wo-num">${i + 1}</span>
              <img class="wo-poster" src="${esc(posterOf(t))}" alt="" loading="lazy">
              <span class="wo-text"><b>${esc(t.meta?.name || t.title)}</b><span class="small">${kind} · ${e.year}${(t.meta?.name || t.title) === e.name ? "" : ` · <span dir="ltr">${esc(e.name)}</span>`}${e.here ? "" : " · העונה לא בספרייה"}</span></span>
              <span class="wo-state">${e.here ? "▶" : "לסדרה ›"}</span></li>`;
          return `${note}<li class="wo-item missing${e.seen ? " seen" : ""}" data-search="${esc(e.name)}" tabindex="0">
            ${seenButton(e)}<span class="wo-num">${i + 1}</span><span class="wo-poster blank">?</span>
            <span class="wo-text"><b dir="ltr">${esc(e.name)}</b><span class="small">${kind} · ${e.year} · לא בספרייה</span></span>
            <span class="wo-state">חיפוש ›</span></li>`;
        })
        .join("")}</ol></section>`);
    bindSeen(data.entries, () => draw(data));
    main.querySelectorAll("[data-marvel-order]").forEach((b) => {
      b.onclick = () => {
        order = b.dataset.marvelOrder;
        localStorage.setItem("marvelOrder", order);
        render().catch(() => {});
      };
    });
  };
  await render();
}
/* ---------- every movie of one series of movies ---------- */

// Words that may ask for a list ("סדרת הסרטים של…", "all … movies"); the Mac decides.
const LIST_WORDS = /סרטי|סרטים|סדר|רשימ|אוסף|טרילוג|סאג|איך |^כל |\b(all|every|movies|films|order|collection|saga|franchise|trilogy)\b/i;
const sagaAnswers = new Map(); // What each search leads to, asked once.
function askSaga(query) {
  if (prefs.kids_only) return Promise.resolve(null);
  const known = sagaAnswers.get(query);
  if (known) return known;
  const asked = api(`/api/saga/ask?q=${encodeURIComponent(query)}`).catch(() => null);
  sagaAnswers.set(query, asked);
  setTimeout(() => sagaAnswers.delete(query), 60000);
  return asked;
}
const sagaCount = (n) => (n === 1 ? "סרט אחד" : `${n} סרטים`);

// Above the results of a search for one of its movies, or for its name.
function sagaBanner(r) {
  if (!r?.saga) return "";
  const s = r.saga;
  const have = s.parts.filter((p) => p.key).length;
  const pics = s.parts.filter((p) => p.poster).slice(0, 3);
  return `<a class="saga-banner" href="#/saga/${s.id}"><span class="saga-pics" aria-hidden="true">${pics.map((p) => `<img src="${esc(p.poster)}" alt="">`).join("")}</span>
    <span class="saga-text"><b>כל הסרטים של ${esc(s.name)}, לפי הסדר</b><small>${sagaCount(s.parts.length)} · ${have} אצלך בספרייה</small></span><span aria-hidden="true">›</span></a>`;
}

async function showSaga(id) {
  const hash = location.hash;
  $("#searchInput").value = "";
  document.title = "סדרת סרטים · Shay's Time";
  paintLoading(`<div class="spinner"></div>`);
  let saga;
  try {
    saga = await api(`/api/saga/${encodeURIComponent(id)}`);
  } catch (error) {
    if (location.hash !== hash || error.message === "pin") return;
    if (error.message !== "HTTP 404") throw error;
    paint(`<div class="empty"><h2>הרשימה לא נמצאה</h2><p><a href="#/movies"><u>לדף הסרטים</u></a></p></div>`);
    return;
  }
  if (location.hash === hash) renderSaga(saga, hash);
}

// The list itself: on its own page, or as the answer to a search that asked for it.
function renderSaga(saga, hash, asked = null) {
  let order = saga.story ? localStorage.getItem("sagaOrder") || "release" : "release";
  let shown = "";
  document.title = `${saga.name} · Shay's Time`;
  const draw = () => {
    current = { query: "", titles: saga.titles };
    const byKey = Object.fromEntries(saga.titles.map((t) => [t.key, t]));
    const parts = [...saga.parts];
    if (order === "story") parts.sort((a, b) => a.story - b.story);
    const out = parts.filter((p) => p.out || p.key);
    const missing = out.filter((p) => !p.key);
    const job = saga.job;
    const none = new Set(job?.none || []);
    let status = "";
    if (job?.running) status = `<p class="saga-status" role="status"><span class="dot"></span>${job.now ? `מחפש את <bdi>${esc(job.now)}</bdi> (${Math.min(job.done + 1, job.total)} מתוך ${job.total})` : "מתחיל לחפש"}. אפשר להמשיך לגלוש, החיפוש ממשיך לבד.</p>`;
    else if (job?.stopped) status = `<p class="saga-status">החיפוש נעצר באמצע, כי טלגרם ביקש להמתין או שאין חיבור. נסו שוב עוד כמה דקות.</p>`;
    else if (job && job.total) status = `<p class="saga-status">✓ החיפוש הסתיים: ${job.found ? `נמצאו ${sagaCount(job.found)}` : "לא נמצאו סרטים חדשים"}.</p>`;
    const html = `<section class="section page saga-page">
      <h2>${esc(saga.name)}: כל הסרטים לפי הסדר</h2>
      <p class="small">${out.length - missing.length} מתוך ${out.length} נמצאים בספרייה שלך.${missing.length ? " מה שחסר אפשר לחפש בלחיצה." : " יש לך את כולם 🎉"}</p>
      ${seenHead(parts.map((p) => ({ ...p, out: p.out || p.key, open: p.key && byKey[p.key] ? p.key : null })))}
      ${saga.story ? `<div class="chips list-filter">
        <button type="button" class="chip${order === "release" ? " on" : ""}" data-saga-order="release">לפי סדר היציאה</button>
        <button type="button" class="chip${order === "story" ? " on" : ""}" data-saga-order="story">לפי הסיפור (כרונולוגי)</button></div>` : ""}
      ${missing.length && !job?.running ? `<button type="button" class="btn primary" data-saga-search>${missing.length === 1 ? "לחפש את הסרט שחסר" : `לחפש את ${missing.length} הסרטים שחסרים`}</button>` : ""}
      ${status}
      <ol class="watch-order">${parts.map((p, i) => {
        const t = p.key && byKey[p.key];
        const about = `סרט${p.year ? ` · ${p.year}` : ""}${p.extra ? " · סרט צד" : ""}${p.en && p.en !== p.name ? ` · <span dir="ltr">${esc(p.en)}</span>` : ""}`;
        const poster = (t && posterOf(t)) || p.poster;
        const inside = (state, note = "") => `${p.out || p.key ? seenButton(p) : `<span class="wo-seen-none"></span>`}<span class="wo-num">${i + 1}</span>
          ${poster ? `<img class="wo-poster" src="${esc(poster)}" alt="" loading="lazy">` : `<span class="wo-poster blank">?</span>`}
          <span class="wo-text"><b dir="auto">${esc(p.name)}</b><span class="small">${about}${note}</span></span><span class="wo-state">${state}</span>`;
        if (t) return `<li class="wo-item has${p.seen ? " seen" : ""}" data-open="${esc(t.key)}" tabindex="0">${inside("▶")}</li>`;
        if (!p.out) return `<li class="wo-item missing soon">${inside("", " · עוד לא יצא")}</li>`;
        if (none.has(p.id)) return `<li class="wo-item not-found${p.seen ? " seen" : ""}">${inside(wantButton(p.name, true), " · לא נמצא בטלגרם")}</li>`;
        return `<li class="wo-item missing${p.seen ? " seen" : ""}" data-search="${esc(p.name)}" tabindex="0">${inside("חיפוש ›", " · לא בספרייה")}</li>`;
      }).join("")}</ol>
      ${asked?.others?.length ? `<h3 class="person-sub">התכוונת לסדרה אחרת?</h3><div class="chips">${asked.others.map((o) => `<a class="chip" href="#/saga/${o.id}">${esc(o.name)} (${o.count}) ›</a>`).join("")}</div>` : ""}
      ${asked ? `<p class="want-line small"><a href="#/search/${encodeURIComponent(asked.name)}"><u>לתוצאות החיפוש הרגיל של "${esc(asked.name)}"</u></a></p>` : ""}
    </section>`;
    if (html === shown) return;
    shown = html;
    paint(html);
    bindSeen(saga.parts, draw);
    main.querySelectorAll("[data-saga-order]").forEach((b) => (b.onclick = () => {
      order = b.dataset.sagaOrder;
      localStorage.setItem("sagaOrder", order);
      draw();
    }));
    const search = main.querySelector("[data-saga-search]");
    if (search) search.onclick = async () => {
      search.disabled = true;
      try {
        saga = await api(`/api/saga/${saga.id}/search`, { method: "POST" });
      } catch (_) {
        search.disabled = false;
        return toast("אין חיבור לטלגרם כרגע. נסו שוב עוד מעט.", "error");
      }
      if (location.hash !== hash) return;
      draw();
      follow();
    };
  };
  const here = () => location.hash === hash && main.querySelector(".saga-page");
  let following = false;
  const follow = async () => {
    if (following) return;
    following = true;
    while (saga.job?.running && here()) {
      await new Promise((done) => setTimeout(done, 2500));
      if (!here()) break;
      const now = await api(`/api/saga/${saga.id}`).catch(() => null);
      if (!now || !here()) continue;
      saga = now;
      if ($("#titleModal").hidden && $("#player").hidden) draw();
    }
    following = false;
    if (here() && $("#titleModal").hidden && $("#player").hidden) draw();
  };
  draw();
  if (saga.job?.running) follow();
}

/* Settings: the TMDB key, pasted here instead of in a file. */
/* ---------- each profile's own settings ---------- */

let prefs = { player_skin: "cinema", accent: "gold", autoplay: true, intro: true, pip: true, hero_trailer: true, auto_dl: "0", kids_only: false, show_top10: true, show_foryou: true, show_new: true, hide_tags: [] };

function applyPrefs(p) {
  if (!p) return;
  prefs = { ...prefs, ...p };
  document.body.className = document.body.className.replace(/\baccent-\w+/g, "").trim();
  if (prefs.accent !== "gold") document.body.classList.add(`accent-${prefs.accent}`);
  const player = $("#player");
  player.classList.remove("skin-cinema", "skin-capsule", "skin-classic");
  player.classList.add(`skin-${prefs.player_skin}`);
  // The capsule look holds play and the skip buttons inside its bar.
  const center = player.querySelector(".player-center");
  const bottom = player.querySelector(".player-bottom");
  if (prefs.player_skin === "capsule" && center.parentElement !== bottom) bottom.prepend(center);
  if (prefs.player_skin !== "capsule" && center.parentElement === bottom) bottom.before(center);
  localStorage.setItem(`prefs:${profileId()}`, JSON.stringify(prefs));
}
try { applyPrefs(JSON.parse(localStorage.getItem(`prefs:${localStorage.getItem("profile") || ""}`) || "null")); } catch {}

async function savePrefs(change) {
  applyPrefs(change);
  try {
    applyPrefs(await api("/api/prefs", { method: "POST", body: JSON.stringify(change) }));
  } catch {
    toast("ההגדרה לא נשמרה. נסו שוב.");
  }
}

const SKINS = [
  ["cinema", "קולנוע", "כותרת גדולה, פס מואר וכפתורים בזכוכית"],
  ["capsule", "קפסולה", "הכול בפס צף אחד למטה, התמונה נקייה"],
  ["classic", "קלאסי", "המראה הקודם, פשוט ומוכר"],
];
const ACCENTS = [["gold", "#c49a45", "זהב"], ["red", "#e0413a", "אדום"], ["blue", "#3d8bfd", "כחול"], ["purple", "#9b6bf2", "סגול"], ["green", "#2fb57c", "ירוק"], ["pink", "#e5487f", "ורוד"]];
const TAG_NAMES = { horror: "אימה", anime: "אנימה", reality: "ריאליטי", romance: "רומנטיקה", documentary: "דוקו", korean: "קוריאני",
  turkish: "טורקי", shows: "תוכניות ובידור", cooking: "בישול ואוכל", crime: "פשע ומתח", kids: "ילדים ומשפחה" };
const HIDEABLE = ["horror", "anime", "reality", "romance", "documentary", "korean", "turkish", "shows", "cooking", "crime", "kids"];

function prefSwitch(name, title, note = "") {
  return `<label class="pref-row"><span><b>${title}</b>${note ? `<small>${note}</small>` : ""}</span>
    <span class="switch"><input type="checkbox" data-pref="${name}" ${prefs[name] ? "checked" : ""}><i></i></span></label>`;
}

function personalSettings() {
  const me = profiles.find((p) => p.id === profileId());
  return `
    <div class="setting-card"><h3>המראה שלי${me ? ` · ${esc(me.name)}` : ""}</h3>
      <p class="small">הצבע של האפליקציה בפרופיל שלך.</p>
      <div class="swatches">${ACCENTS.map(([id, color, name]) => `<button type="button" class="swatch${prefs.accent === id ? " on" : ""}" data-accent="${id}" style="background:${color}" aria-label="${name}" title="${name}"></button>`).join("")}</div>
    </div>
    <div class="setting-card" id="tasteCard"><h3>🎯 התאמת פרופיל צפייה</h3><p class="small">טוען…</p></div>
    <div class="setting-card"><h3>מראה הנגן</h3>
      <div class="skins">${SKINS.map(([id, name, note]) => `<button type="button" class="skin${prefs.player_skin === id ? " on" : ""}" data-skin="${id}">
        <span class="skin-pic ${id}" aria-hidden="true"><i class="t"></i><i class="p"></i><i class="b"></i></span><b>${name}</b><small>${note}</small></button>`).join("")}</div>
    </div>
    <div class="setting-card"><h3>צפייה</h3>
      ${prefSwitch("autoplay", "הפרק הבא מתחיל לבד", "בסוף פרק הכפתור מתמלא, ואחרי 10 שניות הפרק הבא מתחיל")}
      ${prefSwitch("pip", "חלון צף כשיוצאים מהאפליקציה", APPLE_TOUCH ? "באייפון ובאייפד: בנגן לוחצים \"חלון צף\", או \"מסך מלא\" ואז מחליקים למעלה. כך אפל מאפשרת" : "מחליקים למעלה לצאת, והסרטון ממשיך להתנגן בחלון קטן מעל כל האפליקציות")}
      ${prefSwitch("intro", "פתיח באנימציה", "הפפיון והשם כשפותחים את האפליקציה")}
    </div>
    ${ON_PHONE ? `<div class="setting-card"><h3>הורדה אוטומטית למכשיר</h3>
      <p class="small">הפרקים הבאים של הסדרות שאתם באמצע יורדים לבד למכשיר, כדי שיהיה מה לראות גם בלי אינטרנט. פרק שהורד ככה ונצפה עד הסוף נמחק לבד. ההורדה קורית כשהאפליקציה פתוחה.</p>
      <div class="segmented">${[["0", "כבוי"], ["1", "פרק אחד"], ["2", "2 פרקים"], ["3", "3 פרקים"]].map(([v, name]) =>
        `<button type="button" class="${String(prefs.auto_dl || "0") === v ? "on" : ""}" data-auto-dl="${v}">${name}</button>`).join("")}</div>
    </div>` : ""}
    <div class="setting-card"><h3>דף הבית</h3>
      ${prefSwitch("hero_trailer", "טריילר ברקע", "הטריילר מתנגן בלי קול בראש הדף של כל סרט וסדרה. במחשב ובטלוויזיה גם בדף הבית")}
      ${prefSwitch("show_top10", "טופ 10 השבוע", "מה שכולם רואים עכשיו, מתוך הספרייה")}
      ${prefSwitch("show_foryou", "מומלץ בשבילך", "לפי מה שצפית, שמרת וענית בשאלון")}
      ${prefSwitch("show_new", "עלה לאחרונה בערוצים שלך", "מה שעלה לאחרונה בטלגרם")}
      <div class="row-buttons"><button type="button" class="btn" data-order-rows>⇅ סידור השורות</button></div>
    </div>
    <div class="setting-card"><h3>מה להציג לי</h3>
      ${prefSwitch("kids_only", "פרופיל ילדים", "רק סרטים וסדרות לילדים ולכל המשפחה")}
      <p class="small">סוגים שלא מעניינים אותך. לחיצה מסתירה אותם מכל האפליקציה בפרופיל שלך:</p>
      <div class="tag-chips">${HIDEABLE.map((id) => `<button type="button" class="chip${prefs.hide_tags.includes(id) ? " on" : ""}" data-hide-tag="${id}">${prefs.hide_tags.includes(id) ? "🚫 " : ""}${esc(TAG_NAMES[id] || id)}</button>`).join("")}</div>
    </div>
    <div class="setting-card" id="pushCard"></div>
    <div class="setting-card" id="notForMeCard" hidden></div>
    <div class="setting-card" id="wantedCard"></div>
    <div class="setting-card"><h3>פרופילים</h3>
      <p class="small">שם, תמונה, ומי עוד צופה כאן.</p>
      ${prefSwitch("show_seen", "להראות לאחרים מה ראיתי", "בדף של סרט או סדרה, הפרופילים האחרים רואים עד איפה הגעת")}
      <div class="row-buttons"><button type="button" class="btn" id="settingsProfiles">ניהול פרופילים</button><a class="btn" href="#/invite">✉️ הזמנת חבר</a></div>
    </div>`;
}

function bindPersonalSettings() {
  bindTasteCard().catch(() => {});
  if ($("#settingsProfiles")) $("#settingsProfiles").onclick = () => showProfiles(true);
  main.querySelectorAll("[data-accent]").forEach((b) => (b.onclick = () => {
    main.querySelectorAll("[data-accent]").forEach((x) => x.classList.toggle("on", x === b));
    savePrefs({ accent: b.dataset.accent });
  }));
  main.querySelectorAll("[data-skin]").forEach((b) => (b.onclick = () => {
    main.querySelectorAll("[data-skin]").forEach((x) => x.classList.toggle("on", x === b));
    savePrefs({ player_skin: b.dataset.skin });
  }));
  main.querySelectorAll("[data-pref]").forEach((input) => (input.onchange = () => savePrefs({ [input.dataset.pref]: input.checked })));
  main.querySelectorAll("[data-auto-dl]").forEach((b) => (b.onclick = async () => {
    main.querySelectorAll("[data-auto-dl]").forEach((x) => x.classList.toggle("on", x === b));
    await savePrefs({ auto_dl: b.dataset.autoDl });
    autoDownloadNext();
  }));
  main.querySelectorAll("[data-hide-tag]").forEach((b) => (b.onclick = () => {
    const id = b.dataset.hideTag;
    const hide = prefs.hide_tags.includes(id) ? prefs.hide_tags.filter((x) => x !== id) : [...prefs.hide_tags, id];
    b.classList.toggle("on", hide.includes(id));
    b.textContent = `${hide.includes(id) ? "🚫 " : ""}${TAG_NAMES[id] || id}`;
    savePrefs({ hide_tags: hide });
  }));
}

// The Mac's settings are its owner's: "open", "locked" (after his code), or "" in any other profile.
let ownerAccess = "";

function ownerLocked() {
  return `<details class="advanced"><summary><span>🔒 הגדרות מתקדמות <small>· רק לשי</small></span></summary>
    <div class="setting-card"><p>כדי לפתוח במכשיר הזה, מקלידים את הקוד.</p>
    <form id="ownerForm" class="tmdb-form"><input id="ownerCode" type="password" autocomplete="off" placeholder="הקוד" aria-label="קוד ההגדרות המתקדמות"><button class="btn primary" type="submit">פתיחה</button></form>
    <p class="small" id="ownerNote">שכחתם? פותחים את האפליקציה במק עצמו (<bdi dir="ltr">http://localhost:8080</bdi>) ומסירים שם את הקוד.</p></div></details>`;
}

async function unlockOwner(event) {
  event.preventDefault();
  try {
    await api("/api/owner/unlock", { method: "POST", body: JSON.stringify({ code: $("#ownerCode").value }) });
  } catch (error) {
    $("#ownerNote").textContent = error.message === "HTTP 429" ? "יותר מדי ניסיונות. חכו קצת ונסו שוב." : error.message === "HTTP 400" ? "הקוד לא נכון." : "לא הצלחתי לבדוק. נסו שוב.";
    return;
  }
  await showSettings();
  const box = $("details.advanced");
  if (box) box.open = true;
}

function ownerSettings(st) {
  return `<details class="advanced"><summary><span>הגדרות מתקדמות <small>· רק לשי: המק, טלגרם והחיבורים</small></span></summary>
    <div class="setting-card" id="ownerCard"></div>
    <div class="setting-card" id="updateCard"><h3>🔄 עדכונים</h3><p class="small">טוען…</p></div>
    <div class="setting-card" id="completeCard"><h3>📚 השלמת סדרות</h3><p class="small">טוען…</p></div>
    <div class="setting-card" id="botSetup"><h3>🤖 הבוט המשפחתי</h3><p class="small">טוען…</p></div>
    <div class="setting-card" id="macCard"><h3>מצב המק</h3><p class="small">טוען…</p></div>
    <div class="setting-card">
      <h3>פוסטרים ותקצירים בעברית ${st.tmdb ? `<span class="ok-mark">✓ מחובר</span>` : ""}</h3>
      ${st.tmdb
        ? `<p>המפתח של TMDB שמור. הפוסטרים והתקצירים מתעדכנים ברקע.</p><p class="small">כדי להחליף מפתח, הדביקו מפתח אחר למטה.</p>`
        : `<ol>
            <li>נכנסים ל-<a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noopener"><u>דף המפתחות של TMDB</u></a> (צריך להיות מחובר).</li>
            <li>מעתיקים את הקוד שכתוב מעליו <b dir="ltr">API Key</b>: 32 אותיות ומספרים.</li>
            <li>מדביקים אותו כאן ולוחצים "שמירה".</li>
          </ol>`}
      <form id="tmdbForm" class="tmdb-form">
        <input id="tmdbKey" dir="ltr" autocomplete="off" spellcheck="false" placeholder="API Key" aria-label="המפתח של TMDB">
        <button class="btn primary" type="submit">שמירה</button>
      </form>
      <p class="small" id="tmdbNote"></p>
    </div>
    ${tvCard(st.tv)}
    <div class="setting-card" id="backupCard"><h3>גיבוי</h3><p class="small">טוען…</p></div>
    <div class="setting-card" id="hiddenCard" hidden></div>
    <div class="setting-card" id="channelsCard">
      <h3>ערוצים</h3>
      <p class="small">כמה סרטונים נקראו מכל ערוץ. לוחצים על ערוץ כדי לראות את הפוסטים האחרונים שלו, ולמה כל אחד מופיע או לא מופיע באפליקציה.</p>
      <input id="channelFilter" class="channel-filter" placeholder="חיפוש ערוץ…" aria-label="חיפוש ערוץ">
      <ul class="channel-list" id="channelList"><li class="small">טוען…</li></ul></div></details>`;
}

async function bindOwnerCard() {
  const card = $("#ownerCard");
  if (!card) return;
  const { code } = await api("/api/owner");
  card.innerHTML = `<h3>🔒 קוד להגדרות האלה ${code ? `<span class="ok-mark">✓ נעול</span>` : ""}</h3>
    <p class="small">${code ? "כל מכשיר חדש מתבקש להקליד את הקוד פעם אחת. קוד חדש מנתק את שאר המכשירים." : "ההגדרות האלה מופיעות רק בפרופיל שלך. אבל מי שייכנס לפרופיל שלך יראה אותן, אז כדאי לנעול אותן בקוד."}</p>
    <form id="ownerCodeForm" class="tmdb-form"><input id="ownerNew" type="password" autocomplete="new-password" minlength="4" maxlength="64" required placeholder="${code ? "קוד חדש" : "קוד, לפחות 4 תווים"}" aria-label="קוד חדש"><button class="btn primary" type="submit">${code ? "החלפה" : "נעילה"}</button></form>
    ${code ? `<button type="button" class="link-button" id="ownerClear">הסרת הקוד</button>` : ""}`;
  $("#ownerCodeForm").onsubmit = async (event) => {
    event.preventDefault();
    try {
      await api("/api/owner", { method: "POST", body: JSON.stringify({ code: $("#ownerNew").value }) });
    } catch (error) {
      return toast(error.message === "HTTP 400" ? "צריך קוד של 4 תווים לפחות." : "הקוד לא נשמר. נסו שוב.", "error");
    }
    toast("ההגדרות נעולות בקוד ✓");
    bindOwnerCard().catch(() => {});
  };
  if ($("#ownerClear")) $("#ownerClear").onclick = async () => {
    if (!(await askConfirm("להסיר את הקוד?", "מי שייכנס לפרופיל שלך יראה את ההגדרות המתקדמות.", "הסרה", true))) return;
    await api("/api/owner", { method: "DELETE" }).then(() => toast("הקוד הוסר ✓"), () => toast("לא הוסר. נסו שוב.", "error"));
    bindOwnerCard().catch(() => {});
  };
}

async function showSettings() {
  document.title = "הגדרות · Shay's Time";
  const page = location.hash;
  const [st, mine, mac] = await Promise.all([api("/api/settings"), api("/api/prefs").catch(() => null), api("/api/owner").catch(() => null)]);
  if (location.hash !== page) return; // Moved to another page meanwhile.
  if (mine) applyPrefs(mine);
  ownerAccess = mac?.access || "";
  main.innerHTML = `<section class="section page settings-page"><h2>הגדרות</h2>
    <div id="healthNote"></div>
    ${installCard()}
    ${personalSettings()}
    ${(window.UPDATES || []).length ? `<details class="setting-card whats-new"><summary><h3>מה חדש באפליקציה</h3></summary>
      ${window.UPDATES.slice(0, 8).map((u) => `<div class="update-entry"><div class="small">${esc(u.id.split("-").reverse().join("."))} · ${esc(u.title || "")}</div>${updateHtml(u)}</div>`).join("")}</details>` : ""}
    ${bigScreenCard(st.tv)}
    <div class="setting-card" id="botCard" hidden></div>
    ${ownerAccess === "open" ? ownerSettings(st) : ownerAccess === "locked" ? ownerLocked() : ""}</section>`;
  if ($("#ownerForm")) $("#ownerForm").onsubmit = unlockOwner;
  if ($("#tmdbForm")) $("#tmdbForm").onsubmit = async (event) => {
    event.preventDefault();
    const key = $("#tmdbKey").value.trim();
    $("#tmdbNote").textContent = "בודק את המפתח מול TMDB…";
    try {
      await api("/api/settings", { method: "POST", body: JSON.stringify({ tmdb_key: key }) });
      toast("המפתח נשמר. הפוסטרים יתעדכנו בדקות הקרובות");
      showSettings();
    } catch (error) {
      $("#tmdbNote").textContent =
        error.message === "HTTP 400"
          ? "המפתח לא התקבל. ודאו שהעתקתם את ה-API Key (הקוד הקצר), לא את ה-Read Access Token."
          : "לא הצלחתי לבדוק את המפתח. ודאו שהמחשב מחובר לאינטרנט ונסו שוב.";
    }
  };
  bindInstall();
  bindPersonalSettings();
  bindTvCard();
  bindBigScreen();
  bindPush().catch(() => {});
  bindWanted().catch(() => {});
  bindNotForMe().catch(() => {});
  loadBot().catch(() => {});
  if (ownerAccess !== "open") return;
  for (const load of [bindOwnerCard, loadUpdate, bindChannels, loadCompletion, loadBackups, loadMac, loadHidden]) load().catch(() => {});
}

/* ---------- the Mac: free space, what takes room, and cleaning what can be made again ---------- */
function macCard(r) {
  const d = r.disk;
  const pct = d ? Math.round((d.used / d.total) * 100) : 0;
  const level = !d ? "" : d.free < 3 * 1024 ** 3 ? "bad" : d.free < r.low ? "warn" : "ok";
  const ago = (s) => (s < 3600 ? `${Math.max(1, Math.round(s / 60))} דקות` : s < 86400 ? `${Math.round(s / 3600)} שעות` : `${Math.round(s / 86400)} ימים`);
  const cleanable = r.parts.filter((p) => p.clean).reduce((n, p) => n + p.size, 0);
  const parts = r.parts.filter((p) => p.size > 0).sort((a, b) => b.size - a.size);
  const other = r.downloads_disk;
  return `<div class="card-head"><h3>מצב המק</h3><button class="link-button" id="macRefresh">רענון</button></div>
    <div class="mac-facts">
      <span class="mac-chip ${r.telegram ? "ok" : "bad"}">${r.telegram ? "✓ טלגרם מחובר" : "⚠ טלגרם מנותק"}</span>
      <span class="mac-chip">פועל ${ago(r.uptime)}</span>
      ${r.warming ? `<span class="mac-chip">⏳ מכין פרק מראש</span>` : ""}
    </div>
    ${r.ahead?.looked ? `<p class="small">✓ נבדקו ${r.ahead.looked} סרטונים שאתם עומדים לראות${r.ahead.gone ? `. ${r.ahead.gone} נמחקו מטלגרם, ול-${r.ahead.replaced} נמצאה גרסה אחרת` : ", וכולם עדיין בטלגרם"} (${whenText(r.ahead.at)})</p>` : ""}
    ${d ? `<div class="mac-disk ${level}">
      <div class="mac-disk-line"><b>${size(d.free)} פנויים</b><span>מתוך ${size(d.total)}</span></div>
      <div class="mac-meter"><i style="width:${pct}%"></i></div>
      ${level === "bad" ? `<p class="small">⚠ המק כמעט מלא: הורדות חדשות ייעצרו. כדאי למחוק הורדות שכבר נצפו.</p>` : level === "warn" ? `<p class="small">המקום מתחיל להיגמר. מה שאפשר ליצור מחדש מתנקה מעצמו.</p>` : ""}
    </div>` : ""}
    ${other?.total ? `<div class="mac-disk"><div class="mac-disk-line"><b>דיסק ההורדות: ${size(other.free)} פנויים</b><span>מתוך ${size(other.total)}</span></div>
      <div class="mac-meter"><i style="width:${Math.round((other.used / other.total) * 100)}%"></i></div></div>` : ""}
    <ul class="mac-parts">${parts.map((p) => `<li><span>${esc(p.name)}${p.clean ? ` <small>· מתנקה</small>` : ""}</span><b>${size(p.size)}</b></li>`).join("")}</ul>
    <button class="btn" id="macClean" ${cleanable < 1024 ** 2 ? "disabled" : ""}>🧹 ניקוי ${cleanable >= 1024 ** 2 ? size(cleanable) : ""}</button>
    <p class="small">הניקוי מוחק רק מה שנוצר מחדש לבד: פרקים שהוכנו מראש, המרות ויומן ישן. הורדות וגיבויים לא נמחקים.
    ${r.auto_clean ? ` ניקוי אוטומטי אחרון: לפני ${ago(Date.now() / 1000 - r.auto_clean.at)} (${size(r.auto_clean.freed) || "0 מגה"}).` : ""}</p>`;
}

async function loadUpdate() {
  const r = await api("/api/mac/update"), card = $("#updateCard");
  if (!card) return;
  const when = (t) => new Date(t * 1000).toLocaleString("he-IL", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" });
  card.innerHTML = `<h3>🔄 עדכונים ${r.able && r.on ? `<span class="ok-mark">✓ אוטומטי</span>` : ""}</h3>
    <p class="small">${!r.able ? "עדכון לבד עובד כש-Shay's Time רץ ברקע במק: <code dir=\"ltr\">bash background.command</code>"
      : r.on ? "גרסה חדשה מותקנת לבד, רק כשאף אחד לא צופה. אם היא לא עולה, המק חוזר לגרסה הקודמת." : "העדכון האוטומטי כבוי."}</p>
    <p class="small">${r.at ? `הגרסה כאן מ־${when(r.at)}.` : ""}${r.checked ? ` נבדק ב־${when(r.checked)}.` : ""}${r.waiting ? " <b>גרסה חדשה מחכה, ותותקן כשיסיימו לצפות.</b>" : ""}${r.refused ? " <b>העדכון האחרון לא עלה, אז נשארה הגרסה הקודמת.</b>" : ""}${r.error ? " <b>הבדיקה האחרונה לא עברה. המק ינסה שוב לבד.</b>" : ""}</p>
    ${r.able ? `<div class="row-buttons"><button type="button" class="btn" id="updateNow">בדיקה עכשיו</button><button type="button" class="btn" id="updateSwitch">${r.on ? "כיבוי" : "הפעלה"}</button></div>` : ""}`;
  if (!r.able) return;
  $("#updateNow").onclick = async () => {
    $("#updateNow").disabled = true;
    const done = await api("/api/mac/update", { method: "POST", body: "{}" }).catch(() => null);
    toast(done?.started ? "מתקין גרסה חדשה. חוזרים בעוד דקה" : done?.waiting ? "יש גרסה חדשה, אבל מישהו צופה עכשיו. היא תותקן כשיסיימו" : !done || done.error ? "הבדיקה לא עברה. נסו שוב." : "הכל מעודכן ✓");
    if (!done?.started) loadUpdate().catch(() => {});
  };
  $("#updateSwitch").onclick = () => api("/api/mac/update", { method: "POST", body: JSON.stringify({ on: !r.on }) }).then(loadUpdate, () => toast("לא נשמר. נסו שוב.", "error"));
}
async function loadMac() {
  const card = $("#macCard");
  if (!card) return;
  const r = await api("/api/mac");
  if (!$("#macCard")) return;
  card.innerHTML = macCard(r);
  $("#macRefresh").onclick = () => loadMac().catch(() => toast("לא הצלחתי לטעון. נסו שוב."));
  $("#macClean").onclick = async () => {
    $("#macClean").disabled = true;
    try {
      const done = await api("/api/mac/clean", { method: "POST" });
      toast(`פונו ${size(done.freed) || "0 מגה"} ✓`);
    } catch {
      toast("הניקוי לא עבר. נסו שוב.");
    }
    loadMac().catch(() => {});
  };
}

async function loadHidden() {
  const r = await api("/api/hidden");
  const card = $("#hiddenCard");
  if (!card) return;
  card.hidden = !r.hidden.length;
  card.innerHTML = `<h3>תכנים שהועלמו</h3><p class="small">מה שסומן "לא סרט או סדרה". מחזירים בלחיצה.</p>
    <ul class="invite-list">${r.hidden.map((h) => `<li class="invite-item"><div class="invite-row"><div class="invite-text"><b>${esc(h.name)}</b>
      <small>${h.count} ${h.count === 1 ? "קובץ" : "קבצים"}</small></div><button class="btn" data-unhide="${esc(h.mark)}">החזרה</button></div></li>`).join("")}</ul>`;
  card.querySelectorAll("[data-unhide]").forEach((b) => {
    b.onclick = async () => {
      try {
        await api("/api/fixes", { method: "POST", body: JSON.stringify({ unhide: b.dataset.unhide }) });
        toast("הוחזר ✓");
      } catch {
        toast("ההחזרה לא עברה. נסו שוב.");
      }
      loadHidden().catch(() => {});
    };
  });
}

/* ---------- backups, and what is stuck ---------- */
const BACKUP_WHY = { manual: "ידני", before_restore: "לפני שחזור" };
async function loadBackups() {
  const r = await api("/api/backups");
  const note = $("#healthNote"), card = $("#backupCard");
  if (!card) return;
  if (note)
    note.innerHTML = r.problems.length
      ? `<div class="setting-card health-card">${r.problems.map((p) => `<p><b>⚠️ ${esc(p.name)}</b><br><span class="small">${esc(p.text)}</span></p>`).join("")}</div>`
      : "";
  const day = (d) => new Date(d + "T12:00").toLocaleDateString("he-IL", { weekday: "long", day: "numeric", month: "numeric" });
  const rows = r.backups.slice(0, 20).map((b) => `<li class="invite-item"><div class="invite-row">
      <div class="invite-text"><b>${esc(day(b.day))}${b.why ? ` · ${esc(BACKUP_WHY[b.why] || b.why)}` : ""}</b>
        <small>${b.watched} צפיות · ${b.listed} ברשימות · ${esc(b.profiles.join(", "))}${b.where === "disk" ? " · בדיסק ההורדות" : ""}</small></div>
      ${r.may_restore ? `<button class="btn" data-restore="${esc(b.name)}">שחזור</button>` : ""}</div></li>`);
  card.innerHTML = `<div class="card-head"><h3>גיבוי</h3><button class="link-button" id="backupNow">גיבוי עכשיו</button></div>
    <p class="small">כל יום נשמר עותק של הפרופילים, מה שראיתם, הרשימות, התיקונים וההגדרות. נשמרים 14 הימים האחרונים במק${r.backups.some((b) => b.where === "disk") ? ", וגם בדיסק ההורדות" : ""}.
    ${r.may_restore ? "שחזור מחזיר הכל למצב של אותו יום. לפני שחזור נשמר עותק של המצב הנוכחי." : "רק שי יכול לשחזר (מהכתובת המאובטחת או מהמק עצמו)."}</p>
    ${rows.length ? `<ul class="invite-list">${rows.join("")}</ul>` : `<p class="small">הגיבוי הראשון ייעשה בדקות הקרובות.</p>`}`;
  $("#backupNow").onclick = async () => {
    try {
      await api("/api/backups", { method: "POST" });
      toast("נשמר גיבוי ✓");
    } catch {
      toast("הגיבוי לא נשמר. נסו שוב.");
    }
    loadBackups().catch(() => {});
  };
  card.querySelectorAll("[data-restore]").forEach((b) => {
    b.onclick = async () => {
      if (!confirm("לשחזר את הגיבוי הזה? מה שהשתנה מאז (צפיות, רשימות, תיקונים) יחזור למצב של אותו יום.")) return;
      try {
        await api("/api/backups/restore", { method: "POST", body: JSON.stringify({ name: b.dataset.restore }) });
        toast("שוחזר ✓");
        setTimeout(() => location.reload(), 800);
      } catch {
        toast("השחזור לא עבר. נסו שוב.");
      }
    };
  });
}

/* ---------- "what do you like to watch": a short questionnaire for each profile ---------- */

function tasteBanner() {
  return `<div class="setting-card install-banner"><button type="button" class="p-round small" data-taste-away aria-label="סגירה" title="סגירה">✕</button>
    <h3>🎯 מה אתם אוהבים לראות?</h3><p>שאלון של חצי דקה, וההמלצות מתאימות לטעם שלכם.</p>
    <div class="row-buttons"><button type="button" class="btn primary" data-taste>מתחילים</button></div></div>`;
}

async function bindTasteCard() {
  const card = $("#tasteCard");
  if (!card) return;
  const q = await api("/api/taste");
  const names = Object.fromEntries([...q.genres, ...q.stories, ...q.origins].map((o) => [o.id, o.name]));
  const loved = q.mine.love.map((id) => names[id]).filter(Boolean);
  card.innerHTML = `<h3>🎯 התאמת פרופיל צפייה ${q.done ? `<span class="ok-mark">✓ מולא</span>` : ""}</h3>
    ${q.done && loved.length ? `<p>אהוב עליכם: ${loved.map(esc).join(" · ")}</p>` : ""}
    <p class="small">${q.done ? "הטעם השתנה? אפשר לשנות מתי שרוצים." : "שאלון קצר: אילו סוגים וסיפורים אתם אוהבים, וההמלצות מתאימות לזה."} לכל פרופיל יש תשובות משלו.</p>
    <div class="row-buttons"><button type="button" class="btn primary" data-taste>${q.done ? "שינוי התשובות" : "מתחילים"}</button>
    ${q.done ? `<button type="button" class="btn" data-taste-forget>איפוס</button>` : ""}</div>`;
}

document.addEventListener("click", async (event) => {
  if (event.target.closest("[data-taste-away]")) {
    localStorage.setItem(`tasteAway:${profileId()}`, "1");
    event.target.closest(".install-banner")?.remove();
  } else if (event.target.closest("[data-taste]")) openTaste();
  else if (event.target.closest("[data-taste-forget]")) {
    if (!(await askConfirm("לאפס את השאלון?", "ההמלצות יחזרו להתבסס רק על מה שצפיתם ושמרתם.", "איפוס"))) return;
    try {
      await api("/api/taste", { method: "DELETE" });
    } catch (_) {
      return toast("לא הצלחתי לאפס. נסו שוב.", "error");
    }
    bindTasteCard().catch(() => {});
  }
});

async function openTaste() {
  if ($(".taste-box")) return;
  let q;
  try {
    q = await api("/api/taste");
  } catch (_) {
    return toast("השאלון לא נטען. נסו שוב.", "error");
  }
  if ($(".taste-box")) return; // Pressed twice.
  const who = profileId(), back = document.activeElement;
  const love = new Set(q.mine.love), less = new Set(q.mine.less), liked = new Set(q.mine.liked);
  let kind = q.mine.kind || "", step = 0, titles = null, picks = null, busy = false, saved = false;
  const answer = () => ({ love: [...love], less: [...less], kind, liked: [...liked] });
  const chips = (list, on, group) => `<div class="taste-chips">${list.map((o) =>
    `<button type="button" class="chip${on(o.id) ? " on" : ""}" data-pick="${group}:${esc(o.id)}" aria-pressed="${on(o.id)}">${esc(o.name)}</button>`).join("")}</div>`;
  const posters = (list, attr) => `<div class="taste-posters">${list.map((t) => `<button type="button" class="taste-poster${attr === "liked" && liked.has(t.key) ? " on" : ""}" ${attr === "liked" ? `data-pick="liked:${esc(t.key)}" aria-pressed="${liked.has(t.key)}"` : `data-taste-open="${esc(t.key)}"`}>
      ${t.poster ? `<img src="${esc(t.poster)}" alt="" loading="lazy">` : `<span class="taste-blank" aria-hidden="true">🎬</span>`}<b dir="auto">${esc(t.name)}</b>${t.why ? `<small>${esc(t.why)}</small>` : ""}</button>`).join("")}</div>`;
  const steps = [
    () => ["מה אתם הכי אוהבים לראות?", "אפשר לבחור כמה שרוצים", chips(q.genres, (id) => love.has(id), "love")],
    () => ["אילו סיפורים תופסים אתכם?", "למשל, מבוסס על סיפור אמיתי", chips(q.stories, (id) => love.has(id), "love")],
    () => ["ומה פחות בשבילכם?", "זה לא יוצע בדף הבית, ועדיין אפשר למצוא את זה בחיפוש", chips(q.genres.filter((o) => !love.has(o.id)), (id) => less.has(id), "less")],
    () => ["סרטים או סדרות?", "", chips(q.kinds, (id) => kind === id, "kind") + `<h4>ומאיפה?</h4>` + chips(q.origins, (id) => love.has(id), "love")],
    () => ["אילו מאלה כבר אהבתם?", "ככה נדע לחפש דומים להם", titles === null ? `<div class="spinner"></div>`
      : titles.length ? posters(titles, "liked") : `<p>אין עדיין מספיק כותרים עם תמונה. אפשר להמשיך.</p>`],
  ];
  const box = document.createElement("div");
  box.className = "ask taste-box";
  box.innerHTML = `<div class="ask-card taste-card" role="dialog" aria-modal="true" aria-labelledby="tasteTitle"></div>`;
  const draw = (top = true) => {
    const card = box.firstElementChild, at = card.querySelector(".taste-body")?.scrollTop || 0;
    const end = step === steps.length;
    const [title, note, body] = end
      ? ["🎉 הנה מה שמתאים לכם", "ההמלצות בדף הבית כבר התעדכנו", picks?.length ? posters(picks, "open") : `<p>שמרנו את התשובות. ככל שהספרייה תתמלא, יופיעו יותר התאמות.</p>`]
      : steps[step]();
    card.innerHTML = `<div class="taste-head"><button type="button" class="p-round small" data-ask="0" aria-label="סגירה">✕</button>
      <div class="taste-dots" role="img" aria-label="שלב ${Math.min(step + 1, steps.length)} מתוך ${steps.length}">${steps.map((_, i) => `<i class="${i < step ? "done" : i === step ? "now" : ""}"></i>`).join("")}</div></div>
      <h3 id="tasteTitle">${title}</h3>${note ? `<p class="small">${note}</p>` : ""}<div class="taste-body">${body}</div>
      <div class="taste-foot">${end ? `<button type="button" class="btn primary" data-ask="0">לדף הבית</button>`
        : `${step ? `<button type="button" class="btn" data-taste-back>חזרה</button>` : ""}<button type="button" class="btn primary" data-taste-next>${step === steps.length - 1 ? "סיום" : "המשך"}</button>`}</div>`;
    if (!top) card.querySelector(".taste-body").scrollTop = at;
  };
  const close = () => {
    document.removeEventListener("keydown", onKey, true);
    box.classList.add("going");
    setTimeout(() => box.remove(), 180);
    if (!saved || who !== profileId()) return back?.isConnected && back.focus?.({ preventScroll: true });
    if (location.hash === "#/settings") bindTasteCard().catch(() => {});
    else if (!location.hash || location.hash === "#/") showHome().catch(() => {});
  };
  const onKey = (e) => {
    if (e.key !== "Escape" || !$("#titleModal").hidden) return;
    e.stopImmediatePropagation();
    close();
  };
  box.addEventListener("click", async (e) => {
    const pick = e.target.closest("[data-pick]"), open = e.target.closest("[data-taste-open]");
    e.stopPropagation();
    if (pick) {
      const [group, ...rest] = pick.dataset.pick.split(":"), id = rest.join(":");
      if (group === "kind") kind = id;
      else {
        const set = { love, less, liked }[group];
        set.has(id) ? set.delete(id) : set.add(id);
        if (group === "love") less.delete(id);
      }
      box.querySelectorAll(`[data-pick^="${group}:"]`).forEach((b) => {
        const mine = b.dataset.pick.slice(group.length + 1);
        const on = group === "kind" ? kind === mine : { love, less, liked }[group].has(mine);
        b.classList.toggle("on", on);
        b.setAttribute("aria-pressed", on);
      });
    } else if (open) {
      close();
      openTitle(open.dataset.tasteOpen);
    } else if (e.target.closest('[data-ask="0"]')) close();
    else if (e.target.closest("[data-taste-back]")) {
      step -= 1;
      draw();
    } else if (e.target.closest("[data-taste-next]") && !busy) {
      if (step < steps.length - 1) {
        step += 1;
        if (step === steps.length - 1) {
          titles = null;
          api("/api/taste/titles", { method: "POST", body: JSON.stringify(answer()) }).then((r) => r.titles, () => []).then((list) => {
            titles = list;
            if (step === steps.length - 1 && box.isConnected) draw();
          });
        }
        return draw();
      }
      busy = true;
      e.target.closest("button").disabled = true;
      try {
        if (who !== profileId()) return close();
        picks = (await api("/api/taste", { method: "POST", body: JSON.stringify(answer()) })).picks.map((t) => ({ key: t.key, name: t.meta?.name || t.title, poster: t.meta?.poster, why: t.why }));
        saved = true;
        prefs.show_foryou = true;
        step += 1;
      } catch (_) {
        toast("לא נשמר. נסו שוב.", "error");
      }
      busy = false;
      draw();
    }
  });
  document.addEventListener("keydown", onKey, true);
  draw();
  document.body.append(box);
}

/* ---------- the app on the home screen ---------- */

// On an iPhone every icon on the home screen opens as an app. Android does so only when the app
// is installed from the secure address; anything else it puts there is a link to a web page.
const ANDROID = /Android/.test(navigator.userAgent) && !TV_BROWSER.test(navigator.userAgent);
const IN_OTHER_APP = ANDROID && /; wv\)|FBAN|FBAV|Instagram/.test(navigator.userAgent); // A page inside WhatsApp, Facebook…
const STANDALONE = window.matchMedia?.("(display-mode: standalone)").matches || navigator.standalone === true;
let installPrompt = null;
let secureHost = null;
window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  installPrompt = event;
  paintInstall();
});
window.addEventListener("appinstalled", () => {
  installPrompt = null;
  paintInstall(true);
  toast("האפליקציה הותקנה. מעכשיו פותחים אותה מהאייקון ✓");
});

function installHtml(installed) {
  if (installed) return `<p>✓ האפליקציה מותקנת. סוגרים את הדפדפן ופותחים אותה מהאייקון במסך הבית.</p>
    <p class="small">נשאר אייקון ישן שנפתח כאתר? אפשר למחוק אותו.</p>`;
  if (APPLE_TOUCH) return `<p class="small">בספארי לוחצים על כפתור השיתוף ← <b>הוספה למסך הבית</b>, ופותחים מהאייקון.</p>`;
  const link = secureHost ? `https://${secureHost}/` : "";
  const chrome = secureHost ? `intent://${secureHost}/#Intent;scheme=https;package=com.android.chrome;end` : "";
  if (!window.isSecureContext) return link
    ? `<p>כדי שזה ייפתח כאפליקציה ולא כאתר, מתקינים מהכתובת המאובטחת:</p>
      <div class="row-buttons"><a class="btn primary" href="${esc(IN_OTHER_APP ? chrome : link)}">מעבר לכתובת המאובטחת</a></div>
      <p class="small">שם לוחצים "התקנה". לא נפתח? מוודאים ש-Tailscale מחובר בטלפון, ושבמק הריצו פעם אחת <code dir="ltr">tailscale serve --bg 8080</code>.</p>`
    : `<p class="small">כדי שזה ייפתח כאפליקציה ולא כאתר, צריך להתקין מהכתובת המאובטחת (https://…ts.net): מחברים את Tailscale במק ובטלפון, ומריצים במק פעם אחת <code dir="ltr">tailscale serve --bg 8080</code>.</p>`;
  if (IN_OTHER_APP) return `<p>הדף פתוח בתוך אפליקציה אחרת. כדי להתקין, פותחים אותו בכרום.</p>
    ${chrome ? `<div class="row-buttons"><a class="btn primary" href="${esc(chrome)}">פתיחה בכרום</a></div>` : ""}`;
  if (installPrompt) return `<p>לחיצה אחת, ומקבלים אפליקציה אמיתית במסך הבית: מסך מלא, בלי שורת כתובת.</p>
    <div class="row-buttons"><button type="button" class="btn primary" data-install>📲 התקנה</button></div>`;
  return `<p class="small">בכרום: לוחצים ⋮ למעלה ← <b>הוספה למסך הבית</b> ← <b>התקנה</b> (לא "יצירת קיצור דרך", שנפתח כאתר).
    יש כבר אייקון שנפתח כאתר? מוחקים אותו קודם. כבר מותקן? פותחים מהאייקון.</p>`;
}

function paintInstall(installed = false) {
  document.querySelectorAll("[data-install-body]").forEach((el) => (el.innerHTML = installHtml(installed)));
}

async function bindInstall() {
  if (ANDROID && !STANDALONE && secureHost === null) {
    secureHost = (await api("/api/address").catch(() => ({}))).host || "";
    paintInstall();
  }
}

function installCard() {
  if (STANDALONE || !(ANDROID || APPLE_TOUCH)) return "";
  return `<div class="setting-card" id="installCard"><h3>📲 התקנה כאפליקציה</h3><div data-install-body>${installHtml()}</div></div>`;
}

// On the home page, until it is installed or put away. An iPhone's Safari needs no help with it.
function installBanner() {
  if (STANDALONE || !ANDROID || offlineMode || localStorage.getItem("installAway")) return "";
  return `<div class="setting-card install-banner"><button type="button" class="p-round small" data-install-away aria-label="סגירה" title="סגירה">✕</button>
    <h3>📲 להתקין כאפליקציה</h3><div data-install-body>${installHtml()}</div></div>`;
}

document.addEventListener("click", async (event) => {
  if (event.target.closest("[data-install-away]")) {
    localStorage.setItem("installAway", "1");
    document.querySelector(".install-banner")?.remove();
  } else if (event.target.closest("[data-install]") && installPrompt) {
    const ask = installPrompt;
    installPrompt = null; // A phone lets each one be used once.
    try {
      await ask.prompt();
      await ask.userChoice;
    } catch (_) {}
    paintInstall();
  }
});

/* ---------- notifications: a new episode of a show on my list ---------- */

// Each profile turns notifications on for itself, on each of its devices.
const pushFlag = () => `pushOn:${profileId()}`;

function keyBytes(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

const PUSH_HERE = window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
const sameBytes = (a, b) => a && a.byteLength === b.byteLength && new Uint8Array(a).every((x, i) => x === b[i]);

/* This phone's address for notifications: the one it has, or a new one if there is none or it was
   made for another Mac's key. */
async function pushAddress(key) {
  const reg = await navigator.serviceWorker.ready, mine = keyBytes(key);
  let sub = await reg.pushManager.getSubscription();
  if (sub && sub.options?.applicationServerKey && !sameBytes(sub.options.applicationServerKey, mine)) {
    await sub.unsubscribe().catch(() => {});
    sub = null;
  }
  return sub || reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: mine });
}

/* Turns notifications on for this profile on this device. Returns what went wrong, or "". */
async function turnPushOn() {
  try {
    if ((await Notification.requestPermission()) !== "granted") return `ההתראות חסומות. אפשר לאשר אותן בהגדרות של ${APPLE_TOUCH ? "האייפון" : ANDROID ? "הטלפון" : "הדפדפן"} ← התראות ← Shay's Time.`;
    const st = await api("/api/push");
    if (!st.available) return "צריך לעדכן את Shay's Time במק כדי להפעיל התראות.";
    const sub = await pushAddress(st.key);
    await api("/api/push", { method: "POST", body: JSON.stringify({ subscription: sub.toJSON(), test: true }) });
    localStorage.setItem(pushFlag(), "1");
    return "";
  } catch (error) {
    return "לא הצלחתי להפעיל התראות במכשיר הזה. נסו שוב.";
  }
}

/* The phone changes its address now and then, and the Mac forgets one that stopped working: each time
   the app opens they agree again. Notifications that were blocked meanwhile do not stay "on". */
async function keepPushOn() {
  const flag = pushFlag(), who = profileId();
  if (!PUSH_HERE || localStorage.getItem(flag) !== "1") return;
  if (Notification.permission !== "granted") return localStorage.removeItem(flag);
  const st = await api("/api/push");
  if (!st.available) return;
  const sub = await pushAddress(st.key);
  if (who === profileId()) await api("/api/push", { method: "POST", body: JSON.stringify({ subscription: sub.toJSON() }) });
}

/* "Shay recommends": shown once, as soon as the app is open, also without notifications. */
let sentChecked = 0;
async function showSent() {
  if (offlineMode || document.hidden || Date.now() - sentChecked < 20000 || !profiles.some((p) => p.id === profileId())) return;
  sentChecked = Date.now();
  const who = profileId();
  const { new: list = [] } = await api("/api/recommend").catch(() => ({}));
  const busy = () => who !== profileId() || !$("#player").hidden || !$("#profiles").hidden || document.querySelector("body > .ask, #intro:not([hidden]), #cardMenu");
  if (!list.length) return;
  if (busy()) { // Asked again in a moment, once nothing else is open.
    sentChecked = 0;
    return void (!showSent.again && (showSent.again = setTimeout(() => ((showSent.again = 0), showSent().catch(() => {})), 4000)));
  }
  const pushOff = PUSH_HERE && localStorage.getItem(pushFlag()) !== "1";
  const box = document.createElement("div");
  box.className = "ask sent-box";
  box.innerHTML = `<div class="ask-card" role="dialog" aria-modal="true" aria-labelledby="sentTitle">
    <h3 id="sentTitle">💌 ${list.length === 1 ? `המלצה מ־${esc(list[0].from)}` : `${list.length} המלצות בשבילך`}</h3>
    <div class="sent-list">${list.map((r) => `<button type="button" class="identify-one" data-sent="${esc(r.key)}">
      ${r.poster ? `<img src="${esc(r.poster)}" alt="">` : `<span class="wo-poster blank">?</span>`}
      <span><b dir="auto">${esc(r.name)}</b><small>${r.kind === "series" ? "סדרה" : "סרט"} · מ־${esc(r.from)}</small></span></button>`).join("")}</div>
    <div class="ask-buttons">${pushOff ? `<button type="button" class="btn" data-sent-push>🔔 לקבל התראה בפעם הבאה</button>` : ""}
      <button type="button" class="btn primary" data-sent-ok>סגירה</button></div><p class="small" data-sent-note hidden></p></div>`;
  const done = () => {
    box.classList.add("going");
    setTimeout(() => box.remove(), 180);
  };
  box.addEventListener("click", async (e) => {
    e.stopPropagation();
    const one = e.target.closest("[data-sent]"), push = e.target.closest("[data-sent-push]");
    if (push) {
      push.disabled = true;
      const problem = await turnPushOn();
      const note = box.querySelector("[data-sent-note]");
      note.hidden = false;
      note.textContent = problem || "✓ התראות הופעלו. שלחנו התראת בדיקה.";
      if (problem) push.disabled = false;
      else push.remove();
    } else if (one) {
      done();
      openTitle(one.dataset.sent);
    } else if (e.target === box || e.target.closest("[data-sent-ok]")) done();
  });
  document.body.append(box);
  api("/api/recommend/shown", { method: "POST", body: JSON.stringify({ until: Math.max(...list.map((r) => r.at)) }) }).catch(() => {});
}
setInterval(() => showSent().catch(() => {}), 25000);
document.addEventListener("visibilitychange", () => !document.hidden && setTimeout(() => showSent().catch(() => {}), 800));

// What this profile marked "not for me", to bring back.
async function bindNotForMe() {
  const { hidden = [] } = await api("/api/rate");
  const card = $("#notForMeCard");
  if (!card) return;
  card.hidden = !hidden.length;
  card.innerHTML = `<h3>👎 לא בשבילי (${hidden.length})</h3>
    <p class="small">לא מופיעים במסכים שלך, אבל עדיין קיימים: אפשר למצוא אותם בחיפוש, ופרופילים אחרים רואים אותם כרגיל.</p>
    <ul class="wanted-list">${hidden.map((h) => `<li class="wanted-item"><span><b>${esc(h.name)}</b></span>
      <button type="button" class="btn want-small" data-bring-back="${esc(h.key)}">להחזיר</button></li>`).join("")}</ul>`;
  card.querySelectorAll("[data-bring-back]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try {
      await api("/api/rate", { method: "POST", body: JSON.stringify({ key: b.dataset.bringBack, vote: 0 }) });
    } catch (_) {
      b.disabled = false;
      return toast("לא נשמר. נסו שוב.", "error");
    }
    rated = null;
    toast("חזר למסכים שלך ✓");
    bindNotForMe().catch(() => {});
  }));
}

async function bindWanted() {
  const card = $("#wantedCard");
  if (!card) return;
  wantedList = (await api("/api/wanted")).wanted || [];
  card.innerHTML = `<h3>🔔 מחכים שיגיעו</h3>${wantedList.length
    ? `<p class="small">חיפושים שעוד לא נמצאו. המק מחפש אותם שוב כל שעתיים, ומודיע כשהם מגיעים.</p><ul class="wanted-list">${wantedList.map((w) => `<li class="wanted-item">
        <span>${w.found ? "🎉" : "⏳"} <b>${esc(w.q)}</b><small>${w.found ? ` · הגיע: ${esc(w.found.name)}` : ` · מאז ${new Date(w.at * 1000).toLocaleDateString("he-IL")}`}</small></span>
        <button type="button" class="p-round small" data-unwant="${esc(w.q)}" aria-label="הסרה" title="הסרה">✕</button></li>`).join("")}</ul>`
    : `<p class="small">כשחיפוש לא מוצא כלום, לוחצים שם "🔔 תודיעו לי כשזה יגיע", והוא יופיע כאן עד שיגיע.</p>`}`;
}

async function bindPush() {
  const card = $("#pushCard");
  if (!card) return;
  const pushOn = localStorage.getItem(pushFlag()) === "1";
  const title = `<h3>התראות על פרקים חדשים והמלצות ${pushOn ? `<span class="ok-mark">✓ פעיל במכשיר הזה</span>` : ""}</h3>`;
  const intro = `<p class="small">כשמתווסף פרק חדש לסדרה שברשימה שלכם, או כשמישהו ממליץ לכם על משהו, תקבלו התראה למכשיר. ההתראות של כל פרופיל נפרדות.</p>`;
  const supported = PUSH_HERE;
  const st = await api("/api/push").catch(() => ({ available: false }));
  if (!st.available) {
    card.innerHTML = title + intro + `<p class="small">צריך לעדכן את Shay's Time במק כדי להפעיל התראות.</p>`;
    return;
  }
  if (!supported) {
    const iOS = /iPad|iPhone|iPod/.test(navigator.userAgent);
    card.innerHTML = title + intro + `<p class="small">${
      iOS && !STANDALONE
        ? "באייפון התראות עובדות רק מהאייקון במסך הבית: פותחים את הכתובת המאובטחת (https://…ts.net) בספארי, לוחצים שיתוף ← <b>הוסף למסך הבית</b>, ונכנסים מהאייקון."
        : ANDROID
          ? "באנדרואיד התראות עובדות רק מהכתובת המאובטחת (https://…ts.net): מתקינים ממנה את האפליקציה (למעלה בעמוד הזה) ונכנסים מהאייקון."
        : "המכשיר או הכתובת הזאת לא תומכים בהתראות. באייפון: פותחים מהאייקון במסך הבית, בכתובת המאובטחת (https://…ts.net)."
    }</p>`;
    return;
  }
  card.innerHTML = title + intro + `<div class="row-buttons"><button class="btn primary" id="pushOn">${pushOn ? "שליחת התראת בדיקה" : "🔔 הפעלת התראות"}</button>${pushOn ? `<button class="btn" id="pushOff">כיבוי במכשיר הזה</button>` : ""}</div><p class="small" id="pushNote"></p>`;
  $("#pushOn").onclick = async () => {
    const problem = await turnPushOn();
    if (problem) return void ($("#pushNote").textContent = problem);
    toast("התראות הופעלו. שלחנו התראת בדיקה");
    bindPush();
  };
  if ($("#pushOff"))
    $("#pushOff").onclick = async () => {
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.getSubscription();
      if (sub) {
        const left = await api("/api/push", { method: "DELETE", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => ({ used: true }));
        if (!left.used) await sub.unsubscribe().catch(() => {}); // Another profile on this phone may still get them.
      }
      localStorage.removeItem(pushFlag());
      toast("ההתראות כובו במכשיר הזה");
      bindPush();
    };
}

/* ---------- channels: what the library takes from each one, and why not the rest ---------- */

const POST_KINDS = {
  shown: ["✅", "מופיע באפליקציה"],
  not_read: ["⏳", "עוד לא נקרא (הספרייה עדיין קוראת את הערוץ)"],
  short_movie: ["⏱", "סרטון קצר מ-5 דקות (טריילר או פרומו), מוסתר"],
  copy: ["👯", "עותק נוסף של פרק או סרט שכבר מוצג (נשמרים רק שני העותקים הטובים)"],
  hidden: ["🙈", "נקרא אבל לא מוצג"],
  link: ["🔗", "פוסט עם קישור, בלי הסרטון עצמו"],
  file: ["🗜", "קובץ שאינו סרטון (zip, rar, חלקים…)"],
  short: ["✂️", "סרטון קצר מדקה, נחשב קליפ"],
  photo: ["🖼", "תמונה בלבד"],
  text: ["💬", "טקסט בלבד"],
};

async function bindChannels() {
  const { chats } = await api("/api/channels");
  const list = $("#channelList");
  if (!list) return;
  const draw = () => {
    const q = ($("#channelFilter").value || "").trim().toLowerCase();
    const shownChats = chats.filter((c) => !q || (c.name || "").toLowerCase().includes(q));
    list.innerHTML = shownChats.length
      ? shownChats
          .map(
            (c) => `<li class="channel" data-peer="${esc(c.peer)}">
              <button class="channel-row" data-check-channel="${esc(c.peer)}">
                <b>${esc(c.name || c.peer)}</b>
                <span class="small">${c.videos} סרטונים${c.complete ? "" : " · עדיין קורא אחורה"}</span>
              </button><div class="channel-report"></div></li>`
          )
          .join("")
      : `<li class="small">לא נמצאו ערוצים</li>`;
  };
  draw();
  $("#channelFilter").oninput = draw;
  list.onclick = async (event) => {
    const button = event.target.closest("[data-check-channel]");
    if (!button) return;
    const box = button.parentElement.querySelector(".channel-report");
    if (box.innerHTML) return (box.innerHTML = "");
    box.innerHTML = `<p class="small">בודק את 400 הפוסטים האחרונים…</p>`;
    try {
      const r = await api(`/api/channels/${encodeURIComponent(button.dataset.checkChannel)}/check`);
      const order = Object.keys(POST_KINDS).filter((k) => r.counts[k]);
      box.innerHTML = `<div class="report-counts">${order
        .map((k) => `<button class="report-chip" data-kind="${k}">${POST_KINDS[k][0]} ${r.counts[k]} · ${esc(POST_KINDS[k][1])}</button>`)
        .join("")}</div><ul class="report-posts"></ul>`;
      const posts = box.querySelector(".report-posts");
      const showKind = (kind) => {
        box.querySelectorAll(".report-chip").forEach((c) => c.classList.toggle("on", c.dataset.kind === kind));
        posts.innerHTML = r.posts
          .filter((p) => p.kind === kind)
          .slice(0, 40)
          .map(
            (p) => `<li><a href="${esc(p.link)}" target="_blank" rel="noopener">${esc(p.title || p.name || p.text || "(בלי טקסט)")}</a>
              <span class="small">${p.date ? new Date(p.date).toLocaleDateString("he-IL") : ""}${p.name && p.title ? ` · <span dir="ltr">${esc(p.name)}</span>` : ""}</span>
              ${p.in?.key ? `<button type="button" class="report-in" data-open="${esc(p.in.key)}">מופיע ב: ${esc(p.in.name || "")} ←</button>` : ""}</li>`
          )
          .join("");
      };
      box.querySelectorAll(".report-chip").forEach((c) => (c.onclick = () => showKind(c.dataset.kind)));
      const firstMissing = order.find((k) => k !== "shown") || order[0];
      if (firstMissing) showKind(firstMissing);
    } catch (error) {
      box.innerHTML = `<p class="small">${error.message === "HTTP 503" ? "טלגרם לא מחובר כרגע." : "הבדיקה לא הצליחה. נסו שוב."}</p>`;
    }
  };
}

/* ---------- invites: anyone asks, only Shay approves (in his Telegram Saved Messages) ---------- */

const INVITE_STATUS = {
  pending: ["⏳", "מחכה לאישור של שי בטלגרם"],
  waiting_key: ["⏳", "שי אישר. מחכה לחיבור Tailscale"],
  approved: ["✅", "אושר. ההזמנה נשלחה במייל"],
  declined: ["🚫", "שי לא אישר"],
  failed: ["⚠️", "לא נשלחה"],
  cancelled: ["↩︎", "בוטל"],
};
let invitePoll;

function inviteItem(i, owner = false) {
  const [mark, text] = INVITE_STATUS[i.status] || ["", i.status];
  const share = i.share
    ? `<div class="invite-share">
        <a class="btn primary" href="https://wa.me/?text=${encodeURIComponent(i.share)}" target="_blank" rel="noopener">שליחה בוואטסאפ</a>
        <button class="btn" data-invite-copy="${esc(i.id)}">העתקת ההודעה</button>
      </div>`
    : "";
  return `<li class="invite-item ${esc(i.status)}">
    <div class="invite-row"><span class="invite-mark">${mark}</span>
      <div class="invite-text"><b dir="ltr">${esc(i.email).replace("@", "<wbr>@")}</b><small>${esc(text)}${i.error ? ` · ${esc(i.error)}` : ""} · ביקש/ה: ${esc(i.by || "")}</small></div>
      <button class="p-round small invite-remove" data-invite-remove="${esc(i.id)}" aria-label="מחיקת הבקשה" title="מחיקה"><svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M9 3h6l1 2h4v2H4V5h4zm-3 6h12l-1 12H7zm4 2v8h1.5v-8zm3.5 0v8H15v-8z"/></svg></button>
    </div>${i.status === "pending" && owner ? `<div class="invite-share"><button class="btn primary" data-invite-answer="${esc(i.id)}" data-yes="1">✓ אישור</button><button class="btn" data-invite-answer="${esc(i.id)}" data-yes="0">דחייה</button></div>` : ""}${share}</li>`;
}

let inviteShown = "", sharesShown = "";
async function showInvite(quiet = false) {
  document.title = "הזמנת חבר · Shay's Time";
  clearTimeout(invitePoll);
  const [st, mac] = await Promise.all([api("/api/invites"), api("/api/owner")]);
  ownerAccess = mac.access;
  if (location.hash !== "#/invite") return;
  // Checked again in the background: the page is drawn again only if something changed,
  // so it does not jump while it is read.
  const shown = JSON.stringify([st, mac]);
  if (quiet && shown === inviteShown && $(".invite-page")) return pollInvite(st);
  inviteShown = shown;
  const scroll = pager().scrollTop;
  const keyForm = (replace) => `
    <ol>
      <li>נכנסים ל<a href="https://login.tailscale.com/admin/settings/oauth" target="_blank" rel="noopener"><u>דף ה-OAuth של Tailscale</u></a> ולוחצים <b dir="ltr">Generate OAuth client…</b>.</li>
      <li>מסמנים הרשאת <b>כתיבה</b> (<b dir="ltr">Write</b>) ל-<b dir="ltr">Devices</b>, ולוחצים <b dir="ltr">Generate client</b>.</li>
      <li>מעתיקים את ה-<b dir="ltr">Client secret</b> (מתחיל ב-<b dir="ltr">tskey-client-</b>), מדביקים כאן ולוחצים "חיבור".</li>
    </ol>
    <p class="small">מפתח כזה לא פג אף פעם. אפשר גם מפתח רגיל מ<a href="https://login.tailscale.com/admin/settings/keys" target="_blank" rel="noopener"><u>דף המפתחות</u></a> (<b dir="ltr">tskey-api-</b>), אבל הוא פג אחרי 90 יום.</p>
    ${st.owner ? "" : `<p class="small">אחרי ההדבקה תגיע לשי הודעה בטלגרם, ב"הודעות שמורות". משיבים לה במילה <b>כן</b>.</p>`}
    <form id="tsKeyForm" class="tmdb-form">
      <input id="tsKey" dir="ltr" autocomplete="off" spellcheck="false" placeholder="tskey-client-…" aria-label="המפתח של Tailscale">
      <button class="btn primary" type="submit">${replace ? "החלפה" : "חיבור"}</button>
    </form>
    <p class="small" id="tsKeyNote"></p>`;
  let keyCard = "";
  if (ownerAccess !== "open") {
    if (!st.ready) keyCard = `<p class="small">שי עוד לא חיבר את Tailscale. אפשר לשלוח בקשה, והיא תצא אחרי שהוא יחבר.</p>`;
  } else if (!st.ready) {
    keyCard = st.key_pending
      ? `<div class="setting-card"><h3>חיבור Tailscale</h3><p>⏳ המפתח מחכה לאישור של שי: בטלגרם, ב"הודעות שמורות", משיבים (Reply) להודעה על המפתח במילה <b>כן</b>.</p>${st.key_id ? `<div class="invite-share"><button class="btn primary" data-invite-answer="${esc(st.key_id)}" data-yes="1">✓ אישור המפתח</button><button class="btn" data-invite-answer="${esc(st.key_id)}" data-yes="0">דחייה</button></div>` : ""}</div>`
      : `<div class="setting-card"><h3>חיבור חד־פעמי ל-Tailscale</h3><p class="small">כדי שהאפליקציה תוכל לשתף את המק בעצמה. עושים את זה פעם אחת.</p>${keyForm(false)}</div>`;
  } else if (st.owner && st.key_kind === "api") {
    keyCard = `<details class="setting-card key-card"${st.key_days_left <= 7 ? " open" : ""}><summary><h3>🔑 המפתח יפוג בעוד ${st.key_days_left} ימים</h3>
      <p class="small">לחצו כדי להחליף אותו במפתח שלא פג אף פעם.</p></summary>${keyForm(true)}</details>`;
  }
  const ownerNote = st.owner
    ? `<p class="small">✅ זיהיתי אותך לפי חשבון ה-Tailscale שלך: הזמנה שתשלח כאן יוצאת מיד, בלי אישור בטלגרם.</p>`
    : `<p class="small">הבקשה מגיעה לשי בטלגרם. רק אחרי שהוא מאשר, החבר מקבל הזמנה במייל, וגישה רק למק שמריץ את Shay's Time.</p>`;
  main.innerHTML = `<section class="section page settings-page invite-page"><h2>הזמנת חבר</h2>
    <div class="setting-card">
      <h3>למי לתת גישה?</h3>
      ${ownerNote}
      <p class="small">כותבים את המייל שהחבר יתחבר איתו ל-Tailscale (למשל ה-Gmail שלו).</p>
      <form id="inviteForm" class="tmdb-form">
        <input id="inviteEmail" type="email" dir="ltr" autocomplete="email" placeholder="name@gmail.com" aria-label="המייל של החבר">
        <button class="btn primary" type="submit">${st.owner ? "שליחת הזמנה" : "שליחת בקשה"}</button>
      </form>
      <p class="small" id="inviteNote">${st.telegram || st.owner ? "" : "טלגרם לא מחובר כרגע, אז אי אפשר לשלוח בקשה."}</p>
    </div>
    ${keyCard}
    ${st.items.length ? `<div class="setting-card"><div class="card-head"><h3>בקשות</h3><button class="link-button" data-invite-clear>מחיקת הכל</button></div>
      <ul class="invite-list">${st.items.map((i) => inviteItem(i, st.owner)).join("")}</ul></div>` : ""}
    ${st.owner && st.ready && ownerAccess === "open" ? `<div class="setting-card" id="sharesCard">${sharesShown || `<h3>מי מחובר למק</h3><p class="small">טוען…</p>`}</div>` : ""}
  </section>`;
  if (quiet) pager().scrollTop = scroll;
  if ($("#sharesCard") && !quiet) loadShares().catch(() => {});
  else if ($("#sharesCard")) bindShares();
  const fail = (id, error, texts) => {
    $(id).textContent = texts[error.message] || "משהו לא הצליח. נסו שוב עוד מעט.";
  };
  $("#inviteForm").onsubmit = async (event) => {
    event.preventDefault();
    const email = $("#inviteEmail").value.trim();
    $("#inviteNote").textContent = "שולח לשי לאישור…";
    try {
      const r = await api("/api/invites", { method: "POST", body: JSON.stringify({ email }) });
      toast(r.owner ? "ההזמנה נשלחה ✓" : "הבקשה נשלחה לשי לאישור");
      showInvite();
    } catch (error) {
      fail("#inviteNote", error, { "HTTP 400": "צריך מייל תקין (או שיש כבר יותר מדי בקשות שמחכות).", "HTTP 503": "טלגרם לא מחובר כרגע. נסו שוב עוד מעט." });
    }
  };
  if ($("#tsKeyForm"))
    $("#tsKeyForm").onsubmit = async (event) => {
      event.preventDefault();
      $("#tsKeyNote").textContent = "בודק את המפתח מול Tailscale…";
      try {
        const r = await api("/api/invites/key", { method: "POST", body: JSON.stringify({ key: $("#tsKey").value.trim() }) });
        toast(r.owner ? "מחובר ✓ מעכשיו הזמנות יוצאות מיד" : "נשלח לשי לאישור בטלגרם");
        showInvite();
      } catch (error) {
        fail("#tsKeyNote", error, {
          "HTTP 400": "המפתח לא התקבל. ודאו שהעתקתם את כל המפתח (מתחיל ב-tskey-client- או tskey-api-), ושלמפתח OAuth יש הרשאת כתיבה ל-Devices.",
          "HTTP 503": "טלגרם לא מחובר כרגע. נסו שוב עוד מעט.",
        });
      }
    };
  main.querySelectorAll("[data-invite-answer]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try {
        await api(`/api/invites/${encodeURIComponent(b.dataset.inviteAnswer)}/answer`, { method: "POST", body: JSON.stringify({ yes: b.dataset.yes === "1" }) });
        toast(b.dataset.yes === "1" ? "אושר ✓" : "נדחה");
      } catch (error) {
        toast("האישור לא עבר. נסו שוב.");
      }
      showInvite();
    };
  });
  main.querySelectorAll("[data-invite-remove]").forEach((b) => {
    b.onclick = async () => {
      const item = st.items.find((i) => i.id === b.dataset.inviteRemove);
      const sent = item && (item.status === "approved" || item.status === "sent" || item.url);
      if (!confirm(`למחוק את הבקשה של ${item?.email || "החבר"}?${sent ? "\nההזמנה שכבר נשלחה נשארת בתוקף. לביטול הגישה: \"מי מחובר למק\"." : ""}`)) return;
      await api(`/api/invites/${encodeURIComponent(b.dataset.inviteRemove)}?remove=1`, { method: "DELETE" })
        .then(() => toast("הבקשה נמחקה ✓"), () => toast("המחיקה לא עברה. נסו שוב."));
      showInvite();
    };
  });
  const clear = main.querySelector("[data-invite-clear]");
  if (clear)
    clear.onclick = async () => {
      if (!confirm("למחוק את כל הבקשות ולהתחיל מחדש?\nהזמנות שכבר נשלחו נשארות בתוקף. לביטול גישה: \"מי מחובר למק\".")) return;
      await api("/api/invites", { method: "DELETE" }).then(() => toast("כל הבקשות נמחקו ✓"), () => toast("המחיקה לא עברה. נסו שוב."));
      showInvite();
    };
  main.querySelectorAll("[data-invite-copy]").forEach((b) => {
    b.onclick = async () => {
      const item = st.items.find((i) => i.id === b.dataset.inviteCopy);
      try {
        await navigator.clipboard.writeText(item.share);
        toast("ההודעה הועתקה");
      } catch (_) {
        prompt("העתיקו את ההודעה:", item.share);
      }
    };
  });
  pollInvite(st);
}

// While something waits for Shay, check quietly so his answer shows up here.
function pollInvite(st) {
  clearTimeout(invitePoll);
  if (st.key_pending || st.items.some((i) => i.status === "pending" || i.status === "waiting_key"))
    invitePoll = setTimeout(() => location.hash === "#/invite" && !document.activeElement?.matches("input") && showInvite(true).catch(() => {}), 4000);
}

/* Who the Mac is shared with, for the owner: each friend, and a button to take the access back. */
async function loadShares() {
  const card = $("#sharesCard");
  let r;
  try {
    r = await api("/api/invites/shares");
  } catch (error) {
    if (card) card.innerHTML = sharesShown || `<h3>מי מחובר למק</h3><p class="small">לא הצלחתי לקבל את הרשימה מ-Tailscale. נסו שוב עוד מעט.</p>`;
    return;
  }
  const rows = r.shares.map((x) => `<li class="invite-item"><div class="invite-row"><span class="invite-mark">${x.accepted ? "✅" : "✉️"}</span>
      <div class="invite-text"><b dir="ltr">${esc(x.login || x.email || "קישור הזמנה").replace("@", "<wbr>@")}</b><small>${x.accepted ? "מחובר/ת" : "הוזמן/ה, עוד לא אישר/ה"}</small></div>
      <button class="btn" data-revoke="${esc(x.id)}">${x.accepted ? "ביטול גישה" : "ביטול הזמנה"}</button></div></li>`);
  sharesShown = `<h3>מי מחובר למק</h3>${rows.length ? `<ul class="invite-list">${rows.join("")}</ul>` : `<p class="small">עוד לא שיתפת את המק עם אף אחד.</p>`}`;
  if (!$("#sharesCard")) return;
  $("#sharesCard").innerHTML = sharesShown;
  bindShares();
}

function bindShares() {
  $("#sharesCard").querySelectorAll("[data-revoke]").forEach((b) => {
    b.onclick = async () => {
      if (!confirm("לבטל את הגישה? החבר לא יוכל להיכנס יותר ל-Shay's Time.")) return;
      b.disabled = true;
      try {
        await api(`/api/invites/shares/${encodeURIComponent(b.dataset.revoke)}`, { method: "DELETE" });
        toast("הגישה בוטלה");
      } catch (error) {
        toast("הביטול לא עבר. נסו שוב.");
      }
      loadShares().catch(() => {});
    };
  });
}

/* The big screen: this device's TV mode, and the ways to watch on a TV. */
function bigScreenCard(tv) {
  const mode = localStorage.getItem("tvMode") || "auto";
  return `<div class="setting-card" id="bigScreenCard">
    <h3>📺 צפייה בטלוויזיה</h3>
    <h4 class="tv-sub">יש אפל TV</h4>
    <ol class="tv-steps">
      <li><b>AirPlay, הכי פשוט:</b> מנגנים באייפון ולוחצים בנגן על <span class="airplay-mark" aria-label="כפתור AirPlay"><svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M3 4h18v12h-4l-1.6-2H19V6H5v8h2.6L6 16H3zm9 9 6 7H6z"/></svg></span> ובוחרים את האפל TV.
        הסרט עובר לטלוויזיה באיכות מלאה, והאייפון נהיה שלט. אפשר לנעול אותו.
        <span class="small">צריך שהאייפון והאפל TV יהיו על ה-Wi-Fi של הבית.</span></li>
      <li><b>אפליקציה על האפל TV:</b> כל הספרייה באפליקציית Swiftfin, עם השלט של האפל TV. התקנה חד-פעמית:
        ${ownerAccess === "open" ? `<button class="link-button" id="toTvApp">איך מתקינים ›</button>` : "שי מגדיר אותה פעם אחת מהפרופיל שלו."}</li>
      <li><b>מחוץ לבית:</b> אפל TV של מישהו אחר? שיקוף מסך מהאייפון עובד מכל מקום.
        אפל TV שלכם? מתקינים עליו <a href="https://apps.apple.com/app/tailscale/id1470499037" target="_blank" rel="noopener"><u>Tailscale</u></a>, ואז AirPlay עובד גם משם.</li>
    </ol>
    <h4 class="tv-sub">טלוויזיה חכמה או מחשב</h4>
    <ol class="tv-steps">
      <li><b>טלוויזיה עם דפדפן (LG, סמסונג, אנדרואיד):</b> פותחים את הדפדפן כשהיא על הרשת של הבית, ונכנסים לכתובת:
        ${tv?.app_address ? `<code dir="ltr" class="copy" data-copy="${esc(tv.app_address)}">${esc(tv.app_address)}</code>` : ""}</li>
      <li><b>מק או מחשב מחובר לטלוויזיה:</b> מדליקים כאן "מצב טלוויזיה", ומשתמשים בחיצים במקלדת.</li>
    </ol>
    <p><a class="btn" href="#/remote">📱 שלט מהטלפון</a></p>
    <label class="tv-toggle"><input type="checkbox" id="tvModeOn" ${tvMode ? "checked" : ""}> מצב טלוויזיה במכשיר הזה</label>
    <p class="small">ממשק גדול שנשלט בשלט: חיצים לתנועה, OK לבחירה, "חזרה" לחזרה. ${mode === "auto" ? "נדלק לבד בטלוויזיה חכמה." : ""}</p>
  </div>`;
}

function bindBigScreen() {
  const card = $("#bigScreenCard");
  if (!card) return;
  card.querySelectorAll("[data-copy]").forEach((el) => {
    el.onclick = () => navigator.clipboard?.writeText(el.dataset.copy).then(() => toast("הועתק"), () => {});
  });
  if ($("#toTvApp")) $("#toTvApp").onclick = () => {
    const box = $("details.advanced");
    if (box) box.open = true;
    $("#tvCard")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  $("#tvModeOn").onchange = (e) => {
    localStorage.setItem("tvMode", e.target.checked ? "on" : "off");
    setTvMode(e.target.checked);
    toast(e.target.checked ? "מצב טלוויזיה פועל ✓" : "מצב טלוויזיה כבוי");
  };
}

/* The library in the Jellyfin apps: Swiftfin on Apple TV, iPhone and iPad. */
function tvCard(tv) {
  if (!tv) return "";
  const status = !tv.enabled
    ? "כבוי"
    : tv.error === "folder"
      ? "⚠ תיקיית ההורדות לא זמינה (דיסק חיצוני מנותק?)"
      : tv.files
        ? `✓ ${tv.files.toLocaleString("he-IL")} סרטים ופרקים מוכנים לאפליקציה`
        : "מכין את הספרייה… (כמה דקות)";
  return `<div class="setting-card" id="tvCard">
    <h3>אפליקציה בטלוויזיה (Apple TV) ${tv.jellyfin ? `<span class="ok-mark">✓ Jellyfin מחובר</span>` : ""}</h3>
    <p>כל הספרייה מופיעה באפליקציית <b>Swiftfin</b> באפל TV, באייפון ובאייפד, עם פוסטרים ועונות. הצפייה עוברת דרך Shay's Time מטלגרם.</p>
    <p class="tv-status">${esc(status)}</p>
    <ol class="tv-steps">
      <li>במק: מתקינים את <a href="https://jellyfin.org/downloads/macos" target="_blank" rel="noopener"><u>Jellyfin</u></a> ופותחים אותו.</li>
      <li>ב-Jellyfin מוסיפים שתי ספריות (לחיצה על כתובת מעתיקה אותה):
        <span class="tv-line"><b>סרטים</b> מהתיקייה</span><code dir="ltr" class="copy" data-copy="${esc(tv.folder)}/Movies">${esc(tv.folder)}/Movies</code>
        <span class="tv-line"><b>סדרות</b> מהתיקייה</span><code dir="ltr" class="copy" data-copy="${esc(tv.folder)}/Shows">${esc(tv.folder)}/Shows</code></li>
      <li>באפל TV: מתקינים את <a href="https://apps.apple.com/app/swiftfin/id1604098728" target="_blank" rel="noopener"><u>Swiftfin</u></a> מה-App Store ומחברים לשרת:
        <code dir="ltr" class="copy" data-copy="${esc(tv.jellyfin_address)}">${esc(tv.jellyfin_address)}</code></li>
    </ol>
    <details class="tv-advanced"><summary>מתקדם</summary>
      <label class="tv-toggle"><input type="checkbox" id="tvEnabled" ${tv.enabled ? "checked" : ""}> להכין את הספרייה לאפליקציות</label>
      <p class="small">הכתובת שממנה האפליקציות מנגנות${tv.auto ? " (זוהתה אוטומטית)" : ""}:</p>
      <form id="tvForm" class="tmdb-form"><input id="tvBase" dir="ltr" value="${esc(tv.base)}" aria-label="כתובת">
        <button class="btn" type="submit">שמירה</button></form>
    </details>
  </div>`;
}

function bindTvCard() {
  const card = $("#tvCard");
  if (!card) return;
  card.querySelectorAll("[data-copy]").forEach((el) => {
    el.onclick = () => navigator.clipboard?.writeText(el.dataset.copy).then(() => toast("הועתק"), () => {});
  });
  const save = async (body) => {
    try {
      const st = await api("/api/settings/tv", { method: "POST", body: JSON.stringify(body) });
      card.outerHTML = tvCard(st.tv);
      bindTvCard();
      toast("נשמר");
    } catch {
      toast("הכתובת לא תקינה. למשל: http://192.168.1.20:8080");
    }
  };
  $("#tvEnabled").onchange = (e) => save({ enabled: e.target.checked });
  $("#tvForm").onsubmit = (e) => {
    e.preventDefault();
    save({ base: $("#tvBase").value.trim() });
  };
}

const myList = new Set();

/* ---------- downloads ---------- */

let dl = {}; // id -> download item from the server
let dlFree = 0;
/* ---------- downloads kept on this phone ----------
   On the iPhone (or any device but the Mac itself) "download" keeps the file on the device,
   so it plays with no connection at all: on a plane, or when the Mac is off. The files are
   kept by the browser (Cache Storage) and played through sw.js. This needs the secure
   (https) address, which Tailscale gives; on the plain home address the browser allows
   neither, and downloads go to the Mac as before. */
const ON_MAC = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const PHONE_OK = window.isSecureContext && "serviceWorker" in navigator && "caches" in window;
const ON_PHONE = PHONE_OK && !ON_MAC;
const PHONE_CACHE = "videos-v1";
let phone = {};
try { phone = JSON.parse(localStorage.getItem("phoneDownloads") || "{}"); } catch (_) {}
for (const item of Object.values(phone)) {
  // A download the app was closed in the middle of starts again from the beginning.
  if (item.status === "downloading" || item.status === "queued") item.status = "stopped";
}
const phoneJobs = {}; // id -> AbortController of the download running now
let offlineMode = false;

if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});

function savePhone() {
  localStorage.setItem("phoneDownloads", JSON.stringify(phone));
}

/* The state of a download, wherever this device keeps them. */
function dlOf(id) {
  return ON_PHONE ? phone[id] : dl[id];
}

/* Downloads by themselves: the next episodes of the shows being watched, so there is always
   something to watch with no connection (a flight, the road). What was downloaded this way and
   then watched to the end is removed, to keep room. */
let autoBusy = false;
async function autoDownloadNext() {
  const n = +(prefs.auto_dl || 0);
  if (!ON_PHONE || offlineMode || autoBusy) return;
  autoBusy = true;
  try {
    const home = await api("/api/home");
    seen = home.seen || seen;
    // Watched to the end: away, if it came by itself.
    for (const i of Object.values(phone)) {
      if (i.auto && i.status === "done" && (seen[i.id] || 0) >= 0.95) await phoneRemove(i.id);
    }
    if (!n) return;
    const recent = home.continue.filter((p) => p.key && (!p.updated || Date.now() / 1000 - p.updated < 21 * 86400)).slice(0, 3);
    const wanted = [];
    for (const p of recent) {
      const t = await fullTitle(p.key).catch(() => null);
      if (!t || t.kind !== "series") continue;
      const eps = t.seasons.flatMap((s) => s.episodes.map((e) => ({ s: s.season, e: e.episode, v: e.versions[0], ids: e.versions.map((v) => v.id) }))).filter((x) => x.v);
      const start = eps.findIndex((x) => x.ids.includes(p.id));
      if (start < 0) continue;
      for (const x of eps.slice(start, start + n)) {
        if (x.ids.some((id) => phone[id]) || x.ids.some((id) => (seen[id] || 0) >= 0.95)) continue;
        wanted.push({ id: x.v.id, file_name: x.v.file_name, size: x.v.size, quality: x.v.quality, low: !!x.v.low, ...episodeInfo(t, x.s, x.e) });
      }
    }
    if (wanted.length) {
      await phoneAdd(wanted);
      wanted.forEach((w) => phone[w.id] && (phone[w.id].auto = true));
      savePhone();
      toast(`${wanted.length === 1 ? "פרק אחד יורד" : `${wanted.length} פרקים יורדים`} לבד למכשיר, לצפייה בלי אינטרנט`);
    }
  } catch {
    // Tried again next time.
  } finally {
    autoBusy = false;
  }
}

async function phoneAdd(items) {
  if (navigator.storage?.persist) navigator.storage.persist().catch(() => {});
  for (const i of items) {
    phone[i.id] = {
      id: i.id, title: i.title || "", subtitle: i.subtitle || "", key: i.key || "", season: i.season ?? null, episode: i.episode ?? null,
      size: i.size || 0, done_bytes: 0, status: "queued", added: Date.now() / 1000, poster: i.poster || null,
    };
  }
  savePhone();
  phoneUpdated();
  phoneNext();
}

/* An iPhone stops a web app's download when the screen locks. While something downloads, the
   screen is kept on (the app can still be left on the table, dimmed). */
let wakeLock = null;
async function keepAwake(on) {
  try {
    if (on && !wakeLock && navigator.wakeLock && document.visibilityState === "visible") {
      wakeLock = await navigator.wakeLock.request("screen");
      wakeLock.addEventListener("release", () => (wakeLock = null));
    } else if (!on && wakeLock) {
      await wakeLock.release();
      wakeLock = null;
    }
  } catch (_) {}
}
document.addEventListener("visibilitychange", () => keepAwake(Object.keys(phoneJobs).length > 0));

async function phoneNext() {
  if (Object.keys(phoneJobs).length) return;
  const next = Object.values(phone).filter((i) => i.status === "queued").sort((a, b) => a.added - b.added)[0];
  keepAwake(Boolean(next));
  if (!next) return;
  const job = (phoneJobs[next.id] = new AbortController());
  next.status = "downloading";
  next.done_bytes = 0;
  savePhone();
  phoneUpdated();
  const key = `/offline/${encodeURIComponent(next.id)}`;
  try {
    const cache = await caches.open(PHONE_CACHE);
    // The picture first, so the downloads list has it with no connection.
    for (const src of [next.poster, `/thumb/${encodeURIComponent(next.id)}`].filter(Boolean)) {
      try {
        const pic = await fetch(src, { signal: job.signal });
        if (pic.ok) {
          await cache.put(`${key}/poster`, pic);
          next.picture = `${key}/poster`;
          break;
        }
      } catch (_) {}
    }
    const response = await fetch(streamUrl(next.id), { signal: job.signal });
    if (!response.ok) {
    const why = await response.json().then((b) => b?.error || "").catch(() => "");
    throw Object.assign(new Error(`HTTP ${response.status}`), { reason: typeof why === "string" ? why : "" });
  }
    next.size = Number(response.headers.get("content-length")) || next.size;
    const reader = response.body.getReader();
    let last = 0;
    const counted = new ReadableStream({
      async pull(controller) {
        const { done, value } = await reader.read();
        if (done) return controller.close();
        next.done_bytes += value.byteLength;
        if (Date.now() - last > 1000) {
          last = Date.now();
          phoneUpdated();
        }
        controller.enqueue(value);
      },
      cancel(reason) {
        reader.cancel(reason);
      },
    });
    const headers = { "Content-Type": response.headers.get("content-type") || "video/mp4" };
    if (next.size) headers["Content-Length"] = String(next.size);
    await cache.put(key, new Response(counted, { headers }));
    if (!phone[next.id]) throw new Error("removed");
    next.status = "done";
    next.done_bytes = next.size;
    next.finished = Date.now() / 1000;
    toast(`"${[next.title, next.subtitle].filter(Boolean).join(" · ")}" ירד לאייפון`);
  } catch (error) {
    if (phone[next.id]) {
      next.status = job.signal.aborted ? "stopped" : "error";
      next.error = String(error.message || error).slice(0, 120);
      if (/quota/i.test(next.error)) next.status = "no_space";
    }
    caches.open(PHONE_CACHE).then((c) => c.delete(key)).catch(() => {});
  } finally {
    delete phoneJobs[next.id];
    savePhone();
    phoneUpdated();
    phoneNext();
  }
}

async function phoneRemove(id) {
  phoneJobs[id]?.abort();
  delete phone[id];
  savePhone();
  const cache = await caches.open(PHONE_CACHE);
  const key = `/offline/${encodeURIComponent(id)}`;
  await Promise.all([cache.delete(key), cache.delete(`${key}/poster`)]);
  phoneUpdated();
}

/* Buttons, the count on the menu, and the downloads page follow the downloads here. */
function phoneUpdated() {
  if (!ON_PHONE) return;
  document.querySelectorAll("[data-dl]").forEach(updateDlButton);
  const active = Object.values(phone).filter((i) => ["queued", "downloading"].includes(i.status)).length;
  $("#dlCount").textContent = active;
  $("#dlCount").hidden = !active;
  if (location.hash === "#/downloads" || offlineMode) renderDownloads();
}

function phoneSection() {
  const items = Object.values(phone).sort((a, b) => a.added - b.added);
  if (!items.length) {
    return emptyHtml("down", "אין הורדות באייפון עדיין", "בדף של סדרה או סרט לוחצים ⬇ הורדה. הקובץ נשמר באייפון ומתנגן גם בלי אינטרנט ובלי המק.", goTo("#/", "לבחור מה להוריד"), 'style="padding:6vh 0"');
  }
  return `<ul class="downloads phone-list">${items
    .map((i) => {
      const done = i.status === "done";
      const loading = i.status === "downloading";
      const state = { queued: "⏳ בתור", downloading: "מוריד… המסך יישאר דלוק עד שזה נגמר", stopped: "⏸ נעצר", no_space: "⛔ אין מספיק מקום באייפון", error: "⚠ ההורדה נכשלה" }[i.status] || "";
      return `<li class="download" data-id="${esc(i.id)}">
        <div class="thumb">${i.picture ? `<img src="${esc(i.picture)}" alt="" loading="lazy" onerror="this.remove()">` : ""}</div>
        <div class="download-text">
          <h4>${esc(i.title)}</h4>
          <div class="small">${esc([i.subtitle, size(i.size), done ? "📱 באייפון" : ""].filter(Boolean).join(" · "))}</div>
          ${done ? "" : `<div class="bar${loading ? " moving" : ""}" style="--p:${dlPercent(i)}"><span></span><b class="bar-bow" aria-hidden="true"></b></div><div class="small">${esc(state)}</div>`}
        </div>
        <div class="download-actions">
          ${done ? `<button class="btn primary" data-resume="${esc(i.id)}">▶ נגן</button>` : ""}
          ${["stopped", "error", "no_space"].includes(i.status) && !offlineMode ? `<button class="btn" data-phone-retry="${esc(i.id)}">↻ שוב</button>` : ""}
          ${done || !["queued", "downloading"].includes(i.status)
            ? `<button class="btn" data-dl-delete="${esc(i.id)}" aria-label="מחיקה">🗑</button>`
            : `<button class="btn" data-dl-stop="${esc(i.id)}">⏹ עצירה</button>`}
        </div></li>`;
    })
    .join("")}</ul>`;
}

async function phoneSpaceText() {
  if (!navigator.storage?.estimate) return "";
  const { usage, quota } = await navigator.storage.estimate().catch(() => ({}));
  return usage != null && quota ? `תופס ${size(usage)} באייפון · אפשר עוד בערך ${size(Math.max(0, quota - usage))}` : "";
}

/* With no connection to the Mac the app still opens, straight to what is on the phone. */
function enterOffline() {
  offlineMode = true;
  document.body.classList.add("offline-mode");
  if (location.hash !== "#/downloads" && location.hash !== "#/") history.replaceState(null, "", "#/");
  document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === (location.hash || "#/")));
  moveTabMarker();
  if (location.hash === "#/downloads") renderDownloads();
  else offlineHome();
}

/* The home page with no connection: only what was downloaded to this device, by show. */
function offlineHome() {
  document.title = "Shay's Time";
  const done = Object.values(phone).filter((i) => i.status === "done").sort((a, b) => (b.added || 0) - (a.added || 0));
  const card = (i) => cardHtml({ wide: true, poster: i.picture, title: i.title, sub: i.subtitle || "", attrs: `data-resume="${esc(i.id)}"` });
  let html = `<div class="offline">אין חיבור לאינטרנט, אז מוצגות רק ההורדות שבמכשיר הזה. הן מתנגנות גם בלי חיבור.
    <button class="btn small-btn" data-reconnect>נסו להתחבר שוב</button></div>`;
  if (!done.length) {
    html += emptyHtml("down", "אין הורדות במכשיר הזה", "כשיש חיבור: בדף של סדרה או סרט לוחצים ⬇ הורדה, והקובץ יישמר כאן לצפייה בלי אינטרנט.");
  } else {
    const shows = new Map(), movies = [];
    for (const i of done) {
      if (i.episode != null || i.season != null || /פרק|עונה/.test(i.subtitle || "")) {
        if (!shows.has(i.title)) shows.set(i.title, []);
        shows.get(i.title).push(i);
      } else movies.push(i);
    }
    html += `<section class="section"><h2>הורדו לאחרונה</h2><div class="row wide">${done.slice(0, 12).map(card).join("")}</div></section>`;
    for (const [name, eps] of shows) {
      eps.sort((a, b) => (a.season ?? 0) - (b.season ?? 0) || (a.episode ?? 0) - (b.episode ?? 0));
      html += `<section class="section"><h2>${esc(name)} <small class="muted">· ${eps.length} פרקים</small></h2><div class="row wide">${eps.map(card).join("")}</div></section>`;
    }
    if (movies.length) html += `<section class="section"><h2>סרטים</h2><div class="row wide">${movies.map(card).join("")}</div></section>`;
  }
  main.innerHTML = html;
}

// The phone lost its connection while the app was open, or got it back.
window.addEventListener("offline", () => {
  if (!offlineMode && $("#player").hidden) fetch("/api/config", { cache: "no-store" }).catch(() => enterOffline());
});
window.addEventListener("online", () => {
  if (offlineMode) setTimeout(() => fetch("/api/config", { cache: "no-store" }).then((r) => r.ok && location.reload(), () => {}), 1500);
});

let dlSummary = null; // settings, places to save, space used
const dlInfo = {}; // id -> what to send when the download is asked for
let dlTimer = null;

async function refreshDownloads() {
  const data = await api("/api/downloads");
  dl = Object.fromEntries(data.items.map((i) => [i.id, i]));
  dlFree = data.free;
  dlSummary = data;
  document.querySelectorAll("[data-dl]").forEach(updateDlButton);
  const active = data.items.filter((i) => ["queued", "downloading"].includes(i.status)).length;
  if (!ON_PHONE) {
    $("#dlCount").textContent = active;
    $("#dlCount").hidden = !active;
  }
  // Not while a setting is being chosen, so the open list does not close under the finger.
  if (location.hash === "#/downloads" && !document.activeElement?.matches("[data-setting]")) renderDownloads();
  clearTimeout(dlTimer);
  if (active) dlTimer = setTimeout(() => refreshDownloads().catch(() => {}), 2000);
}

function dlPercent(item) {
  return item?.size ? Math.min(100, Math.floor((item.done_bytes / item.size) * 100)) : 0;
}

/* While a file downloads, its button shows a ring that fills slowly, not running numbers.
   The ring is changed in place, so it glides from one step to the next. */
function updateDlButton(b) {
  const item = dlOf(b.dataset.dl);
  const ring = b.querySelector(".load-ring");
  if (item?.status === "downloading" && ring) return ring.style.setProperty("--p", dlPercent(item));
  b.innerHTML = b.classList.contains("ep-dl") ? dlIcon(b.dataset.dl) : dlButtonLabel(b.dataset.dl);
  b.classList.toggle("is-loading", item?.status === "downloading" || item?.status === "queued");
}

function loadRing(item) {
  return `<span class="load-ring" style="--p:${dlPercent(item)}" aria-hidden="true"></span>`;
}

function dlButtonLabel(id) {
  const item = dlOf(id);
  if (item?.status === "downloading") return `${loadRing(item)}<span>מוריד… · עצירה</span>`;
  if (item?.status === "queued") return `<span class="queue-dots" aria-hidden="true"><i></i><i></i><i></i></span><span>בתור · עצירה</span>`;
  return esc(dlLabel(id));
}

function dlLabel(id) {
  const item = dlOf(id);
  if (!item) return dlSummary?.jellyfin && !ON_PHONE ? "＋ לספרייה" : "⬇ הורדה";
  if (item.status === "done") return ON_PHONE ? "✓ באייפון" : "✓ הורד";
  if (item.status === "stopped") return "⬇ הורדה";
  if (item.status === "downloading") return "מוריד…";
  if (item.status === "queued") return "⏳ בתור";
  if (item.status === "waiting") return "⏸ ממתין לחיבור";
  if (item.status === "no_space") return "⛔ אין מספיק מקום";
  if (item.status === "no_disk") return "🔌 הדיסק לא מחובר";
  return "⚠ נסו שוב";
}

function dlButton(video, info) {
  dlInfo[video.id] = { id: video.id, file_name: video.file_name, size: video.size, quality: video.quality, low: !!video.low, ...info };
  return `<button class="dl" data-dl="${esc(video.id)}" aria-label="הורדה לצפייה אופליין">${dlButtonLabel(video.id)}</button>`;
}

async function stopDownload(id) {
  if (!confirm("לעצור את ההורדה? החלק שכבר ירד יימחק.")) return;
  if (ON_PHONE && phone[id]) {
    await phoneRemove(id);
    return toast("ההורדה נעצרה");
  }
  await api(`/api/downloads/${encodeURIComponent(id)}`, { method: "DELETE" });
  toast("ההורדה נעצרה");
  await refreshDownloads();
}

async function startDownloads(items) {
  if (ON_PHONE) {
    let fresh = items.filter((i) => !phone[i.id] || ["error", "stopped", "no_space"].includes(phone[i.id].status));
    if (!fresh.length) return toast("כבר באייפון או בתור להורדה");
    fresh = await askLowQuality(fresh);
    if (!fresh.length) return;
    await phoneAdd(fresh);
    return toast(`${fresh.length > 1 ? `${fresh.length} פרקים יורדים` : "יורד"} לאייפון. המסך יישאר דלוק עד שזה נגמר; לא לסגור את האפליקציה`);
  }
  let fresh = items.filter((i) => !dl[i.id] || dl[i.id].status === "error");
  if (!fresh.length) {
    toast("כבר הורד או בתור להורדה");
    return;
  }
  fresh = await askLowQuality(fresh);
  if (!fresh.length) return;
  await api("/api/downloads", { method: "POST", body: JSON.stringify(fresh) });
  const what = fresh.length > 1 ? `${fresh.length} פרקים נוספו` : "נוסף";
  toast(dlSummary?.jellyfin ? `${what} לספרייה. יופיע ב-Streamyfin כשההורדה תסתיים` : `${what} להורדות`);
  await refreshDownloads();
}

function qualityName(q) {
  return q ? qualityLabel(q) : "לא ידועה";
}

// "1080p" → "1080 · HD מלא" is still English; in Hebrew: what the picture is like.
function qualityLabel(q) {
  const n = parseInt(q || "", 10);
  if (!n) return q || "";
  if (n >= 2000) return "איכות על";
  if (n >= 1000) return "איכות גבוהה מאוד";
  if (n >= 700) return "איכות גבוהה";
  if (n >= 470) return "איכות רגילה";
  return "איכות נמוכה";
}

/* Downloads always take the best version found (see library.py). When even the best one is
   below 720p, ask first. Resolves to the items to download; an empty list means cancel. */
function askLowQuality(items) {
  const low = items.filter((i) => i.low);
  if (!low.length) return Promise.resolve(items);
  const good = items.filter((i) => !i.low);
  let text;
  if (items.length === 1) {
    text = `"${[low[0].title, low[0].subtitle].filter(Boolean).join(" · ")}" זמין בטלגרם רק באיכות ${qualityName(low[0].quality)}. חיפשנו ואין גרסה טובה יותר. להוריד בכל זאת?`;
  } else {
    const names = low.map((i) => (i.episode != null ? `פרק ${i.episode}` : i.title)).join(", ");
    text = low.length === items.length
      ? `כל ${items.length} הפרקים זמינים בטלגרם רק באיכות ירודה (מתחת ל-\u2066720p\u2069). חיפשנו ואין גרסה טובה יותר. להוריד בכל זאת?`
      : `${low.length} מתוך ${items.length} פרקים זמינים רק באיכות ירודה: ${names}. חיפשנו ואין להם גרסה טובה יותר. להוריד גם אותם?`;
  }
  const buttons = [["all", low.length === items.length ? "הורד בכל זאת" : `הורד את כולם (${items.length})`, "btn"]];
  if (good.length && low.length < items.length) buttons.push(["good", `רק את האיכותיים (${good.length})`, "btn primary"]);
  buttons.push(["cancel", "ביטול", "btn"]);
  $("#qualityText").textContent = text;
  $("#qualityButtons").innerHTML = buttons
    .map(([value, label, cls]) => `<button class="${cls}" data-answer="${value}">${esc(label)}</button>`)
    .join("");
  const modal = $("#qualityModal");
  modal.hidden = false;
  (modal.querySelector(".btn.primary") || modal.querySelector("[data-answer=cancel]")).focus();
  return new Promise((resolve) => {
    const answer = (value) => {
      modal.hidden = true;
      modal.onclick = null;
      document.removeEventListener("keydown", onKey, true);
      resolve(value === "all" ? items : value === "good" ? good : []);
    };
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        answer("cancel");
      }
    };
    document.addEventListener("keydown", onKey, true);
    modal.onclick = (e) => {
      const b = e.target.closest("[data-answer]");
      e.stopPropagation();
      if (b) answer(b.dataset.answer);
      else if (e.target === modal) answer("cancel");
    };
  });
}

function downloadPicture(item) {
  return item.picture || `/thumb/${encodeURIComponent(item.id)}`;
}

let downloadsShape = "";
let phoneShape = "";
function renderPhoneDownloads() {
  const items = Object.values(phone);
  const onMac = offlineMode ? [] : Object.values(dl).sort((a, b) => a.added - b.added);
  const shape = JSON.stringify([offlineMode, items.map((i) => [i.id, i.status, i.picture]), onMac.map((i) => [i.id, i.status, i.watched_at, i.available])]);
  if (shape === phoneShape && main.querySelector(".phone-downloads")) {
    items.forEach((i) => main.querySelector(`.phone-list .download[data-id="${CSS.escape(i.id)}"] .bar`)?.style.setProperty("--p", dlPercent(i)));
    onMac.forEach((i) => main.querySelector(`.mac-list .download[data-id="${CSS.escape(i.id)}"] .bar`)?.style.setProperty("--p", dlPercent(i)));
    return;
  }
  phoneShape = shape;
  document.title = "הורדות · Shay's Time";
  main.innerHTML = `<section class="section phone-downloads">
    ${offlineMode ? `<div class="offline">אין כרגע חיבור למק. אלה ההורדות שבאייפון הזה, והן מתנגנות גם בלי אינטרנט.
      <button class="btn small-btn" data-reconnect>נסו להתחבר שוב</button></div>` : ""}
    <div class="season-bar"><h2>ההורדות באייפון</h2></div>
    <div class="small phone-space"></div>
    ${phoneSection()}
    ${onMac.length ? `<div class="season-bar"><h2>על המק</h2></div>
      <div class="small">אלה מתנגנות מהמק כשיש חיבור. כדי שיהיו באייפון גם בלי חיבור, לוחצים "📱 לאייפון".</div>
      ${macList(onMac, true)}` : ""}
  </section>`;
  phoneSpaceText().then((text) => main.querySelector(".phone-space") && (main.querySelector(".phone-space").textContent = text));
}
function renderDownloads() {
  if (ON_PHONE || offlineMode) return renderPhoneDownloads();
  const items = Object.values(dl).sort((a, b) => a.added - b.added);
  // Only the progress changed: move the bars, and leave the page (pictures, scroll) as it is.
  const shape = JSON.stringify([items.map((i) => [i.id, i.status, i.watched_at, i.delete_at, i.available, i.error]), dlSummary?.settings, ownerAccess]);
  if (shape === downloadsShape && main.querySelector(".downloads")) {
    items.forEach((i) => main.querySelector(`.mac-list .download[data-id="${CSS.escape(i.id)}"] .bar`)?.style.setProperty("--p", dlPercent(i)));
    return;
  }
  downloadsShape = shape;
  document.title = "הורדות · Shay's Time";
  const stuck = items.some((i) => ["error", "waiting", "no_space", "no_disk"].includes(i.status));
  main.innerHTML = `<section class="section">
    <div class="season-bar"><h2>הורדות</h2></div>
    ${settingsPanel()}
    ${stuck ? `<button class="btn" data-dl-retry>נסו שוב את ההורדות שנעצרו</button>` : ""}
    ${items.length ? "" : `<div class="empty" style="padding:8vh 0"><svg class="empty-art" viewBox="0 0 160 110" aria-hidden="true">${ARTS.down}</svg><h2>אין הורדות עדיין</h2>
      <p>בדף של סדרה או סרט לוחצים ⬇ הורדה. הקובץ נשמר, ומתנגן גם בלי אינטרנט.</p></div>`}
    ${macList(items)}</section>`;
}

/* The downloads kept on the Mac. On a phone each has a button to copy it to the phone. */
function macList(items, toPhone = false) {
  return `<ul class="downloads mac-list">${items
      .map((i) => {
        const done = i.status === "done";
        const loading = i.status === "downloading";
        return `<li class="download" data-id="${esc(i.id)}">
          <div class="thumb"><img src="${esc(downloadPicture(i))}" alt="" loading="lazy" onerror="this.remove()"></div>
          <div class="download-text">
            <h4>${esc(i.title)}</h4>
            <div class="small">${esc([i.subtitle, size(i.size), done && !i.available ? "🔌 על דיסק שלא מחובר" : "", watchedText(i)].filter(Boolean).join(" · "))}</div>
            ${done ? "" : `<div class="bar${loading ? " moving" : ""}" style="--p:${dlPercent(i)}"><span></span><b class="bar-bow" aria-hidden="true"></b></div><div class="small">${esc(macLabel(i))}${i.status === "error" && i.error ? ` · ${esc(i.error)}` : ""}</div>`}
          </div>
          <div class="download-actions">
            ${done ? `<button class="btn primary" data-resume="${esc(i.id)}">▶ נגן</button>` : ""}
            ${done && toPhone && !phone[i.id] ? `<button class="btn" data-to-phone="${esc(i.id)}">📱 לאייפון</button>` : ""}
            ${done && !toPhone ? `<a class="btn" href="${esc(streamUrl(i.id) + (token ? "&" : "?") + "save=1")}" download>📱 שמור למכשיר</a>` : ""}
            ${done ? `<button class="btn" data-dl-delete="${esc(i.id)}" data-on-mac aria-label="מחיקה">🗑</button>`
              : `<button class="btn" data-dl-stop="${esc(i.id)}" data-on-mac>⏹ עצירה</button>`}
          </div></li>`;
      })
      .join("")}</ul>`;
}

/* The words for a download on the Mac, whichever device is looking. */
function macLabel(item) {
  return { done: "✓ הורד", downloading: "מוריד…", queued: "⏳ בתור", waiting: "⏸ ממתין לחיבור", no_space: "⛔ אין מספיק מקום", no_disk: "🔌 הדיסק לא מחובר" }[item.status] || "⚠ נסו שוב";
}

function watchedText(item) {
  if (!item.watched_at) return "";
  if (!item.delete_at) return "✓ נצפה";
  const hours = (item.delete_at * 1000 - Date.now()) / 3600000;
  if (hours <= 0.1) return "✓ נצפה · יימחק בקרוב";
  return `✓ נצפה · יימחק בעוד ${hours >= 36 ? `${Math.round(hours / 24)} ימים` : `${Math.max(1, Math.round(hours))} שעות`}`;
}

const AUTO_DELETE_NAMES = { off: "אף פעם", 0: "מיד אחרי הצפייה", 6: "6 שעות אחרי הצפייה", 24: "יום אחרי הצפייה", 72: "3 ימים אחרי הצפייה", 168: "שבוע אחרי הצפייה" };

function settingsPanel() {
  if (!dlSummary) return "";
  const st = dlSummary.settings;
  const auto = st.auto_delete_hours === null ? "off" : String(st.auto_delete_hours);
  const autoOptions = dlSummary.choices.auto_delete_hours
    .map((h) => (h === null ? "off" : String(h)))
    .map((v) => `<option value="${v}" ${v === auto ? "selected" : ""}>${AUTO_DELETE_NAMES[v]}</option>`)
    .join("");
  const limitOptions = dlSummary.choices.limit_gb
    .map((g) => `<option value="${g}" ${g === st.limit_gb ? "selected" : ""}>${g ? `עד ${g} ג׳יגה` : "ללא מגבלה"}</option>`)
    .join("");
  const places = dlSummary.locations
    .map((l) => `<option value="${esc(l.folder)}" ${l.folder === st.folder ? "selected" : ""}>${esc(
      l.missing ? `${l.name} (לא מחובר)` : `${l.name}${l.free != null ? ` · ${size(l.free)} פנויים` : ""}`
    )}</option>`)
    .join("");
  const usedText = `ההורדות תופסות ${size(dlSummary.used) || "0 מגה"}${st.limit_gb ? ` מתוך ${st.limit_gb} ג׳יגה` : ""}`;
  const freeText = dlSummary.free == null ? "🔌 הדיסק שנבחר לא מחובר" : `פנוי בדיסק: ${size(dlSummary.free)}`;
  const pct = st.limit_gb ? Math.min(100, (dlSummary.used / (st.limit_gb * 1024 ** 3)) * 100) : 0;
  if (ownerAccess !== "open") return "";
  return `<div class="settings">
    <label><span>מחיקה אוטומטית</span><select data-setting="auto_delete_hours">${autoOptions}</select>
      <small>רק פרקים וסרטים שראיתם עד הסוף</small></label>
    <label><span>מגבלת מקום</span><select data-setting="limit_gb">${limitOptions}</select>
      <small>כשמגיעים אליה, נמחקים קודם מה שנצפה הכי מזמן</small></label>
    <label><span>איפה לשמור</span><select data-setting="folder">${places}</select>
      <small>דיסק חיצוני מופיע כאן כשהוא מחובר למק</small></label>
    <div class="usage">${!dlSummary.jellyfin ? "" : dlSummary.jellyfin_ok
      ? `<div class="small">✓ מחובר ל-Jellyfin: הורדות שהסתיימו מופיעות ב-Streamyfin, ומה שנצפה שם נחשב נצפה גם כאן.</div>`
      : `<div class="small">⚠ Jellyfin לא עונה. בדקו שהוא פועל במק ושמפתח ה-API בקובץ ‎.env נכון.</div>`}${st.limit_gb ? `<div class="bar"><span style="width:${pct.toFixed(1)}%"></span></div>` : ""}
      <span class="small">${esc(usedText)} · ${esc(freeText)}</span>
      <div class="small path">תיקיות הספרייה ל-Jellyfin:<br>סדרות: <bdi dir="ltr">${esc(dlSummary.library)}/Shows</bdi><br>סרטים: <bdi dir="ltr">${esc(dlSummary.library)}/Movies</bdi></div></div>
  </div>`;
}

document.addEventListener("change", async (event) => {
  const select = event.target.closest("[data-setting]");
  if (!select) return;
  const value = select.value;
  const name = select.dataset.setting;
  try {
    dlSummary = await api("/api/download-settings", { method: "POST", body: JSON.stringify({ [name]: name === "limit_gb" ? Number(value) : value }) });
    toast("ההגדרה נשמרה");
  } catch (_) {
    toast("לא הצלחתי לשמור. אם בחרתם דיסק חיצוני, בדקו שהוא מחובר");
  }
  refreshDownloads().catch(() => {});
});

function nextOnPhone(item) {
  if (item.episode == null) return null;
  const same = Object.values(phone)
    .filter((i) => i.status === "done" && i.key === item.key && i.episode != null)
    .sort((a, b) => (a.season ?? 1) - (b.season ?? 1) || a.episode - b.episode);
  const index = same.findIndex((i) => i.id === item.id);
  return index >= 0 ? same[index + 1]?.id || null : null;
}

function nextDownloaded(item) {
  if (!item || item.episode == null) return null;
  const same = Object.values(dl)
    .filter((i) => i.status === "done" && i.key === item.key && i.episode != null)
    .sort((a, b) => (a.season ?? 1) - (b.season ?? 1) || a.episode - b.episode);
  const index = same.findIndex((i) => i.id === item.id);
  return index >= 0 ? same[index + 1]?.id || null : null;
}

/* "Tell me when it arrives": searches that found nothing yet, asked again by the Mac. */
let wantedList = [];
function isWanted(query) {
  return wantedList.some((w) => w.q.toLowerCase() === query.trim().toLowerCase() && !w.found);
}
function wantButton(query, small = false) {
  const on = isWanted(query);
  return `<button type="button" class="btn${small ? " want-small" : " primary"} want-btn${on ? " on" : ""}" data-want="${esc(query)}"${on ? " disabled" : ""}>${
    on ? "✓ נודיע לך כשזה יגיע" : "🔔 תודיעו לי כשזה יגיע"}</button>`;
}
function arrivedHtml() {
  const arrived = wantedList.filter((w) => w.found);
  if (!arrived.length) return "";
  return `<div class="arrived">${arrived.map((w) => `<div class="arrived-item">
    ${w.found.poster ? `<img src="${esc(w.found.poster)}" alt="" loading="lazy">` : `<span class="arrived-icon">🎉</span>`}
    <a class="arrived-text" href="#/search/${encodeURIComponent(w.q)}"><b>הגיע: ${esc(w.found.name)}</b><small>חיפשת "${esc(w.q)}", ועכשיו זה זמין לצפייה ›</small></a>
    <button type="button" class="p-round small" data-unwant="${esc(w.q)}" aria-label="הסרה" title="הסרה">✕</button></div>`).join("")}</div>`;
}
async function setWanted(query, on) {
  const r = on
    ? await api("/api/wanted", { method: "POST", body: JSON.stringify({ q: query }) })
    : await api(`/api/wanted?q=${encodeURIComponent(query)}`, { method: "DELETE" });
  wantedList = r.wanted || [];
}
document.addEventListener("click", async (event) => {
  const want = event.target.closest("[data-want]");
  const unwant = event.target.closest("[data-unwant]");
  if (!want && !unwant) return;
  event.preventDefault();
  event.stopPropagation();
  const query = (want || unwant).dataset.want ?? unwant.dataset.unwant;
  try {
    await setWanted(query, Boolean(want));
  } catch (_) {
    return toast("לא הצלחתי לשמור. נסו שוב.", "error");
  }
  if (want) {
    want.outerHTML = wantButton(query, want.classList.contains("want-small"));
    const pushOn = localStorage.getItem(pushFlag()) === "1";
    toast(pushOn ? "נחפש שוב כל שעתיים, ונשלח התראה כשזה יגיע ✓" : "נחפש שוב כל שעתיים. כשזה יגיע זה יופיע בדף הבית. להתראה לטלפון: הגדרות ← התראות ✓");
  } else {
    unwant.closest(".arrived-item, .wanted-item")?.remove();
    if (!main.querySelector(".arrived-item")) main.querySelector(".arrived")?.remove();
  }
});

/* A search that describes ("קומדיה ישראלית משנות ה-90"): what fits here, and what else there is. */
const plainSearch = new Set(); // Searches a person asked to have by name after all.
function askDescribe(query) {
  return plainSearch.has(query) ? Promise.resolve(null) : api(`/api/describe?q=${encodeURIComponent(query)}`).catch(() => null);
}
function describeBanner(r) {
  if (!r?.asked || r.asked.sure || !(r.total || r.more)) return "";
  return `<button type="button" class="saga-banner describe-banner" data-describe><span class="saga-text"><b>כל מה שמתאים: ${esc(r.asked.label)}</b><small>${r.total} בספרייה שלך${r.more ? ", ועוד הצעות לחיפוש" : ""}</small></span><span aria-hidden="true">›</span></button>`;
}
function showDescribed(query, r) {
  const page = location.hash;
  current = { query: null, titles: [...r.titles] };
  main.innerHTML = `<section class="section page describe-page">
    <h2>${esc(r.asked.label)}</h2>
    <p class="small">${r.total ? `${r.total === 1 ? "כותר אחד" : `${r.total} כותרים`} בספרייה שלך${r.total > r.titles.length ? `. מוצגים ${r.titles.length} המובילים` : ""}` : "אין עדיין בספרייה משהו שמתאים לזה בדיוק"}</p>
    ${r.titles.length ? `<div class="grid">${r.titles.map((t) => titleCard(t)).join("")}</div>` : ""}
    <div id="describeMore">${r.more ? `<p class="searching"><span class="dot"></span>בודק מה עוד מתאים…</p>` : ""}</div>
    <p class="want-line small"><button type="button" class="link-button" data-plain-search>התכוונת לשם של סרט או סדרה? לחיפוש הרגיל של "${esc(query)}"</button></p>
  </section>`;
  main.querySelector("[data-plain-search]").onclick = () => {
    plainSearch.add(query);
    current = { query: null, titles: [] };
    showSearch(query);
  };
  if (r.more) api(`/api/describe?q=${encodeURIComponent(query)}&more=1`).catch(() => null).then((m) => {
    const box = $("#describeMore");
    if (!box || location.hash !== page) return;
    box.innerHTML = m?.missing?.length ? `<h3 class="person-sub">עוד שמתאימים, לחיפוש בטלגרם</h3><div class="grid">${m.missing.map((w) => cardHtml({ poster: w.poster, title: w.name,
      sub: [w.year, w.kind === "series" ? "סדרה" : "סרט", w.rating ? `★ ${w.rating}` : ""].filter(Boolean).join(" · "), attrs: `data-search="${esc(w.name)}"` })).join("")}</div>` : "";
  });
}
document.addEventListener("click", async (event) => {
  if (!event.target.closest("[data-describe]")) return;
  if (current.described) showDescribed(current.query, current.described);
});

/* Where a search looked, and what it left out, for whoever did not find what they wanted. */
async function showWhy(query, box) {
  box.innerHTML = `<p class="small"><span class="dot"></span>בודק…</p>`;
  const r = await api(`/api/search/why?q=${encodeURIComponent(query)}`).catch(() => null);
  if (!box.isConnected) return;
  if (!r) return void (box.innerHTML = `<p class="small">אין כרגע חיבור למק. נסו שוב עוד רגע.</p>`);
  const lines = [
    `חיפשנו בשמות: ${r.asked.map((a) => `<bdi>${esc(a)}</bdi>`).join(", ")}`,
    `בכל הצ'אטים של החשבון, ובספרייה (${r.chats} ערוצים וקבוצות)${r.bots ? ", וגם בבוטי החיפוש" : ". בוטי החיפוש לא ענו או לא מחוברים"}`,
  ];
  if (r.hidden.length) lines.push(`הועלמו קודם בלחיצה על "לא סרט או סדרה": ${r.hidden.slice(0, 5).map((n) => `<bdi>${esc(n)}</bdi>`).join(", ")}. מחזירים בהגדרות ← הגדרות מתקדמות ← תכנים שהועלמו`);
  if (r.gone) lines.push(r.gone === 1 ? "קובץ אחד נמצא, אבל נמחק מטלגרם" : `${r.gone} קבצים נמצאו, אבל נמחקו מטלגרם`);
  lines.push(r.titles.length ? `${r.titles.length === 1 ? "תוצאה אחת סוננה" : `${r.titles.length} תוצאות סוננו`}, כי השם שלהן לא מתאים לחיפוש או שהן קליפים קצרים` : "שום תוצאה לא סוננה: טלגרם לא החזיר קובץ וידאו אחר");
  box.innerHTML = `<ul class="why-list">${lines.map((l) => `<li>${l}</li>`).join("")}</ul>
    ${r.titles.length ? `<button type="button" class="btn" data-show-anyway>להציג בכל זאת</button><div class="grid" hidden></div>` : ""}`;
  const show = box.querySelector("[data-show-anyway]");
  if (show) show.onclick = () => {
    for (const t of r.titles) if (!findTitle(t.key)) current.titles = current.titles.concat([t]);
    const grid = box.querySelector(".grid");
    grid.innerHTML = r.titles.map((t) => titleCard(t)).join("");
    grid.hidden = false;
    show.remove();
  };
}
const whyHtml = () => `<div class="why"><button type="button" class="link-button" data-why>למה לא מצאתי?</button><div class="why-box"></div></div>`;
document.addEventListener("click", (event) => {
  const b = event.target.closest("[data-why]");
  if (!b) return;
  b.hidden = true;
  showWhy(current.query, b.parentElement.querySelector(".why-box"));
});

async function showSearch(query, openKey) {
  document.title = `${query} · Shay's Time`;
  if (document.activeElement !== $("#searchInput")) $("#searchInput").value = ""; // The page says what was searched.
  if (current.query !== query) {
    const page = location.hash;
    paintLoading(`<p class="searching"><span class="dot"></span>מחפש בספרייה של שי…</p>${skeleton("grid")}`);
    const described = await askDescribe(query);
    if (location.hash !== page) return;
    if (described?.asked?.sure) return showDescribed(query, described);
    if (LIST_WORDS.test(query)) {
      const asked = await askSaga(query);
      if (location.hash !== page) return;
      if (asked?.marvel) return location.replace("#/c/marvel-order");
      if (asked?.how && asked.saga) return renderSaga(asked.saga, page, asked);
      // "הסרטים של טום הנקס": no such list, so only the name is searched.
      if (asked?.how === "list" && asked.name && asked.name !== query) return location.replace(`#/search/${encodeURIComponent(asked.name)}`);
    }
    const saga = askSaga(query);
    try {
      const found = await api(`/api/search?q=${encodeURIComponent(query)}`);
      // The banner comes with the results, unless it is slow.
      found.saga = await Promise.race([saga, new Promise((done) => setTimeout(done, 700))]);
      if (location.hash !== page) return; // Moved to another page meanwhile.
      current = found;
      found.described = described;
      if (!found.saga) saga.then((late) => {
        const slot = main.querySelector("#sagaSlot");
        if (!late?.saga || current.query !== query) return;
        current.saga = late;
        if (slot) slot.innerHTML = sagaBanner(late);
      });
    } catch (error) {
      if (location.hash !== page) return;
      if (error.message === "HTTP 503") {
        paint(`<div class="empty"><h2>אין חיבור לספרייה</h2><p>החיפוש יחזור כשהאינטרנט יחזור. בינתיים אפשר לצפות ב<a href="#/downloads"><u>הורדות</u></a>.</p></div>`);
      } else if (error.message !== "pin") {
        paint(`<div class="empty page-failed"><h2>החיפוש נכשל</h2><p>בדקו שהמחשב מחובר ונסו שוב.</p><button type="button" class="btn primary" data-retry-page>לנסות שוב</button></div>`);
      }
      return;
    }
  }
  const titles = current.titles;
  const person = current.person;
  if (person) for (const t of person.have) if (!current.titles.some((x) => x.key === t.key)) current.titles.push(t);
  if (!titles.length && person) {
    paint(personHtml(person, query));
    if (current.more) addBotResults(query);
    return;
  }
  if (!titles.length) {
    paint(current.more
      ? `<div class="spinner"></div><p class="empty" style="padding-top:0">עוד מחפש בספרייה של שי…</p>`
      : `<div class="empty"><svg class="empty-art" viewBox="0 0 160 110" aria-hidden="true">${ARTS.search}</svg><h2>לא נמצאו סרטונים</h2>${maybeHtml(current.maybe)}${marvelSearch(query)}<div id="sagaSlot">${sagaBanner(current.saga)}</div>${describeBanner(current.described)}<p>נסו שם אחר, באנגלית או בעברית.</p>
        <p class="small">אם זה חדש ועוד לא עלה לטלגרם, נחפש בשבילך שוב כל שעתיים ונודיע כשזה יגיע.</p>${wantButton(query)}${whyHtml()}</div>`);
    if (current.more) addBotResults(query);
    return;
  }
  const shown = person ? titles.filter((t) => !person.have.some((h) => h.key === t.key)) : titles;
  paint(`${person ? personHtml(person, query) : heroHtml(titles[0])}
    ${shown.length ? `<section class="section search-results"><h2>תוצאות עבור: <bdi>${esc(query)}</bdi> (<span id="resultCount">${shown.length}</span>)</h2>
      ${marvelSearch(query)}<div id="sagaSlot">${sagaBanner(current.saga)}</div>${describeBanner(current.described)}${filtersHtml(shown, current.tag_names || {})}
      <div class="grid" id="resultGrid">${shown.map(titleCard).join("")}</div>
      <p class="want-line small">לא מה שחיפשת? ${wantButton(query, true)}</p>${current.more ? "" : whyHtml()}
    </section>` : ""}`);
  bindFilters(shown);
  if (openKey) openTitle(openKey);
  if (current.more) addBotResults(query);
}

/* An actor or a director: what they made that is here, and what is not (a search away). */
function personHtml(p, query) {
  const missing = p.missing.map((w) => cardHtml({ poster: w.poster, title: w.name, sub: [w.year, w.kind === "series" ? "סדרה" : "סרט"].filter(Boolean).join(" · "),
    attrs: `data-search="${esc(w.original && /[A-Za-z]/.test(w.original) ? w.original : w.name)}"` })).join("");
  return `<section class="section person-block">
    <div class="person-head">${p.photo ? `<img src="${esc(p.photo)}" alt="">` : `<span class="person-dot">${esc(p.name[0] || "?")}</span>`}
      <div><h2>${esc(p.name)}</h2><p class="small">${esc(p.role || "")} · ${p.have.length ? `${p.have.length} כותרים שלו זמינים כאן` : "אין עדיין כותרים שלו בספרייה"}</p></div></div>
    ${p.have.length ? `<div class="grid">${p.have.map(titleCard).join("")}</div>` : ""}
    ${missing ? `<h3 class="person-sub">עוד שלו, לחיפוש בטלגרם</h3><div class="row">${missing}</div>` : ""}
  </section>`;
}

/* Filters over the results: series or movies, dubbed, a kind of story, a decade. */
let resultFilter = { kind: "", tag: "", decade: "" };
function decadeOf(t) {
  const y = +(t.meta?.year || t.year || 0);
  return y ? `${Math.floor(y / 10) * 10}` : "";
}
function filtersHtml(titles, names) {
  resultFilter = { kind: "", tag: "", decade: "" };
  if (titles.length < 4) return "";
  const chips = [];
  const kinds = new Set(titles.map((t) => t.kind));
  if (kinds.size > 1) chips.push(`<button type="button" class="filter-chip" data-filter-kind="series">סדרות</button>`, `<button type="button" class="filter-chip" data-filter-kind="movie">סרטים</button>`);
  const count = {};
  for (const t of titles) for (const tag of t.tags || []) if (names[tag]) count[tag] = (count[tag] || 0) + 1;
  const tags = Object.keys(count).filter((k) => count[k] < titles.length).sort((a, b) => (b === "dubbed") - (a === "dubbed") || count[b] - count[a]).slice(0, 7);
  chips.push(...tags.map((k) => `<button type="button" class="filter-chip" data-filter-tag="${esc(k)}">${esc(names[k])}</button>`));
  const decades = [...new Set(titles.map(decadeOf).filter(Boolean))].sort().reverse();
  const select = decades.length > 1 ? `<select class="filter-decade" id="filterDecade" aria-label="שנים"><option value="">כל השנים</option>${decades.map((d) => `<option value="${d}">שנות ה-${d.slice(2)}${d >= "2000" ? ` (${d})` : ""}</option>`).join("")}</select>` : "";
  if (!chips.length && !select) return "";
  return `<div class="filters" role="group" aria-label="סינון">${chips.join("")}${select}</div>`;
}
function bindFilters(titles) {
  const apply = () => {
    const list = titles.filter((t) => (!resultFilter.kind || t.kind === resultFilter.kind) &&
      (!resultFilter.tag || (t.tags || []).includes(resultFilter.tag)) && (!resultFilter.decade || decadeOf(t) === resultFilter.decade));
    $("#resultGrid").innerHTML = list.map(titleCard).join("") || `<p class="small">אין תוצאות שמתאימות לסינון.</p>`;
    $("#resultCount").textContent = list.length;
    main.querySelectorAll("[data-filter-kind]").forEach((b) => b.classList.toggle("on", b.dataset.filterKind === resultFilter.kind));
    main.querySelectorAll("[data-filter-tag]").forEach((b) => b.classList.toggle("on", b.dataset.filterTag === resultFilter.tag));
  };
  main.querySelectorAll("[data-filter-kind]").forEach((b) => (b.onclick = () => { resultFilter.kind = resultFilter.kind === b.dataset.filterKind ? "" : b.dataset.filterKind; apply(); }));
  main.querySelectorAll("[data-filter-tag]").forEach((b) => (b.onclick = () => { resultFilter.tag = resultFilter.tag === b.dataset.filterTag ? "" : b.dataset.filterTag; apply(); }));
  const decade = $("#filterDecade");
  if (decade) decade.onchange = () => { resultFilter.decade = decade.value; apply(); };
}

/* Searching by voice: the phone's own speech recognition, in Hebrew. */
const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Speech) {
  const mic = document.createElement("button");
  mic.type = "button";
  mic.className = "search-mic";
  mic.setAttribute("aria-label", "חיפוש קולי");
  mic.innerHTML = `<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path fill="currentColor" d="M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.9V22h2v-3.1a7 7 0 0 0 6-6.9z"/></svg>`;
  $("#searchForm").querySelector("button[type=submit]").after(mic);
  $("#searchForm").classList.add("has-mic");
  let listening = null;
  mic.onclick = () => {
    if (listening) return listening.stop();
    const r = new Speech();
    r.lang = "he-IL";
    r.interimResults = true;
    r.maxAlternatives = 1;
    listening = r;
    mic.classList.add("on");
    const before = $("#searchInput").placeholder;
    $("#searchInput").placeholder = "מקשיב… אמרו שם של סרט או סדרה";
    let said = "";
    r.onresult = (e) => {
      said = [...e.results].map((x) => x[0].transcript).join(" ").trim();
      $("#searchInput").value = said;
    };
    r.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") toast("צריך לאשר גישה למיקרופון בהגדרות של הדפדפן");
      else if (e.error !== "no-speech" && e.error !== "aborted") toast("לא הצלחתי לשמוע. נסו שוב");
    };
    r.onend = () => {
      listening = null;
      mic.classList.remove("on");
      $("#searchInput").placeholder = before;
      if (said) $("#searchForm").requestSubmit();
    };
    try {
      r.start();
    } catch {
      listening = null;
      mic.classList.remove("on");
    }
  };
}

function maybeHtml(name) {
  return name ? `<p class="maybe">אולי התכוונת ל<a href="#/search/${encodeURIComponent(name)}"><bdi>${esc(name)}</bdi></a>?</p>` : "";
}

// The search bots answer slowly: their results are added when they arrive.
async function addBotResults(query) {
  const note = document.createElement("div");
  note.className = "scanning";
  note.innerHTML = `<span class="dot"></span>מחפש עוד בספרייה של שי…`;
  const hero = main.querySelector(".hero");
  if (hero) hero.after(note);
  else main.prepend(note);
  let answer;
  try {
    answer = await api(`/api/search?q=${encodeURIComponent(query)}&bots=1`);
  } catch (_) {
    note.remove();
    return;
  }
  if (current.query !== query || location.hash !== `#/search/${encodeURIComponent(query)}`) return;
  const before = current.titles.length;
  const openKey = $("#titleModal").hidden ? null : $("#titleModal").dataset.key;
  const openSeason = openKey && $("#seasonSelect") ? Number($("#seasonSelect").value) : undefined;
  const openScroll = $("#titleModal").scrollTop;
  current = { ...answer, more: false, saga: current.saga, described: current.described };
  if (!$("#player").hidden) return; // Playing: the new results are there when the player closes.
  await showSearch(query);
  if (openKey) {
    // The title stays as it was: the same season, the same place on the page.
    await openTitle(openKey, openSeason);
    $("#titleModal").scrollTop = openScroll;
  }
  if (current.titles.length > before) toast(`נמצאו עוד ${current.titles.length - before} תוצאות`);
}

function factsText(t) {
  const parts = [];
  const year = t.meta?.year || t.year;
  if (year) parts.push(year);
  if (t.kind === "series") parts.push(`${t.seasons.length > 1 ? `${t.seasons.length} עונות · ` : ""}${t.count} פרקים`);
  else if (t.versions[0]?.duration) parts.push(duration(t.versions[0].duration));
  if (t.meta?.rating) parts.push(`★ ${t.meta.rating}`);
  return parts.join(" · ");
}

/* ---------- title sheet ---------- */

function findTitle(key) {
  return current.titles.find((t) => t.key === key);
}

function versionButtons(versions, always = false) {
  if (versions.length < (always ? 1 : 2)) return "";
  return `<div class="versions">${versions
    .map(
      (v, i) =>
        `<button class="version${v.low ? " is-low" : ""}" data-play="${esc(v.id)}" title="${esc(v.file_name)}">${v.lite ? "חסכוני · " : i === 0 ? "★ איכות גבוהה · " : ""}${v.low ? "⚠ " : ""}${esc(
          [qualityLabel(v.quality), size(v.size), v.chat].filter(Boolean).join(" · ")
        )}</button>`
    )
    .join("")}</div>`;
}

/* Cards on the Series and Movies pages carry only what the card shows; the whole title
   (seasons, episodes, versions) is fetched when it is opened. */
async function fullTitle(key) {
  const t = findTitle(key);
  if (t && (t.seasons || t.versions)) return t;
  // The name too: a key saved earlier may since have changed, and the name still finds it.
  const name = t?.title || myListItems.find((m) => m.key === key)?.title || "";
  const whole = await api(`/api/title?key=${encodeURIComponent(key)}&name=${encodeURIComponent(name)}`).catch(() => null);
  if (!whole) return null;
  current.titles = current.titles.filter((x) => x.key !== key).concat([whole]);
  return whole;
}

/* 👍 / 👎 on a title: this profile's own, for its recommendations. */
let rated = null, ratedFor = "";
async function loadRated() {
  if (rated && ratedFor === profileId()) return rated;
  rated = (await api("/api/rate").catch(() => ({ rated: {} }))).rated || {};
  ratedFor = profileId();
  return rated;
}
function rateActions(key) {
  const vote = rated?.[key] || 0;
  return iconAction(`data-rate="${esc(key)}" data-vote="1" aria-pressed="${vote > 0}"`, vote > 0 ? ICONS.upOn : ICONS.up, "אהבתי") +
    iconAction(`data-rate="${esc(key)}" data-vote="-1"`, vote < 0 ? ICONS.downOn : ICONS.down, "לא בשבילי");
}
document.addEventListener("click", async (event) => {
  const h = event.target.closest("[data-hide-title]");
  if (!h) return;
  event.stopPropagation();
  if (await hideTitles([h.dataset.hideTitle])) closeTitle();
}, true);
document.addEventListener("click", async (event) => {
  const b = event.target.closest("[data-rate]");
  if (!b) return;
  event.stopPropagation();
  const key = b.dataset.rate;
  await loadRated();
  const vote = rated[key] === +b.dataset.vote ? 0 : +b.dataset.vote;
  const wasNo = rated[key] < 0;
  try {
    await api("/api/rate", { method: "POST", body: JSON.stringify({ key, vote }) });
  } catch {
    return toast("לא נשמר. נסו שוב.");
  }
  if (vote) rated[key] = vote;
  else delete rated[key];
  pageStale = true;
  const box = b.parentElement;
  box.querySelectorAll(`[data-rate]`).forEach((x) => x.remove());
  const list = box.querySelector("[data-mylist]");
  list.insertAdjacentHTML("afterend", rateActions(key));
  const pressed = box.querySelector(`[data-rate][data-vote="${b.dataset.vote}"]`);
  if (vote > 0) likeFill(pressed);
  else pop(pressed);
  if (vote < 0) return titleToDust(key);
  toast(vote > 0 ? "נשמר: אהבתי. נמליץ על עוד כאלה ✓" : vote < 0 ? "לא נציג לך את זה יותר ✓ אפשר תמיד למצוא בחיפוש, או להחזיר בהגדרות" : wasNo ? "חזר למסכים שלך ✓" : "הסימון בוטל");
}, true);

async function saveRate(key, vote) {
  await loadRated();
  await api("/api/rate", { method: "POST", body: JSON.stringify({ key, vote }) });
  if (vote) rated[key] = vote;
  else delete rated[key];
}
/* "Not for me" inside the title: its picture crumbles, and the page behind it comes back without it. */
async function titleToDust(key) {
  const here = () => !$("#titleModal").hidden && $("#titleModal").dataset.key === key;
  toast("לא נציג לך את זה יותר ✓", "done", undoNo(key, () => {
    if (!here()) return route();
    hidden?.cancel();
    openTitle(key);
  }));
  let hidden = null;
  const picture = $("#titleBody .nf-backdrop");
  if (!picture) return;
  stopTrailer();
  $("#titleModal").classList.add("to-dust");
  if ($("#titleModal").scrollTop > 10 && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    $("#titleModal").scrollTo({ top: 0, behavior: "smooth" }); // The button may be far below the picture.
    for (let n = 0; n < 12 && $("#titleModal").scrollTop > 10; n++) await new Promise((done) => setTimeout(done, 50));
  }
  hidden = await crumble(picture).catch(() => null);
  $("#titleModal").classList.remove("to-dust");
  if (!here() || !stillNo(key) || !$("#player").hidden) return hidden?.cancel(); // Taken back, or went on meanwhile.
  openedFrom = null; // Nothing to shrink back into.
  closeTitle();
}
/* The way back, on the message itself. */
const takingBack = new Set(); // Counts from the press itself: the answer may come after the dust is gone.
const stillNo = (key) => rated[key] < 0 && !takingBack.has(key);
const undoNo = (key, then) => ({ label: "ביטול", run: async () => {
  takingBack.add(key);
  try {
    await saveRate(key, 0);
  } catch {
    takingBack.delete(key);
    return toast("הביטול לא נשמר. אפשר להחזיר בהגדרות.", "error");
  }
  takingBack.delete(key);
  then();
  toast("חזר למסכים שלך ✓");
} });
/* "Not for me" from the card itself: it leaves every row of the page, with a way back. */
async function notForMe(key) {
  try {
    await saveRate(key, -1);
  } catch {
    return toast("לא נשמר. נסו שוב.");
  }
  const search = location.hash.startsWith("#/search/"); // A search still shows it.
  const gone = [];
  if (!search) for (const card of main.querySelectorAll(".card[data-open]")) {
    if (card.dataset.open !== key || card.closest(".collection-row")) continue;
    const box = card.closest(".news-item") || card, place = document.createComment("");
    box.before(place);
    gone.push([box, place]);
    leaveRow(box, () => stillNo(key));
  }
  toast(search ? "לא נציג לך את זה במסכים שלך ✓" : "לא נציג לך את זה יותר ✓", "done", undoNo(key, () => {
    for (const [box, place] of gone) if (place.isConnected) place.replaceWith(box);
  }));
}
let cardMenuAt = 0;
function closeCardMenu() {
  $("#cardMenu")?.remove();
}
async function openCardMenu(card, x, y) {
  const key = card.dataset.open;
  if (!key || document.body.classList.contains("picking")) return;
  closeCardMenu();
  cardMenuAt = Date.now();
  navigator.vibrate?.(12);
  await loadRated();
  const vote = rated[key] || 0;
  const name = card.querySelector(".label span")?.textContent || card.querySelector(".fallback")?.textContent || "";
  const menu = document.createElement("div");
  menu.id = "cardMenu";
  menu.className = "card-menu";
  menu.innerHTML = `<div class="card-menu-box" role="menu" aria-label="${esc(name)}"><b dir="auto">${esc(name)}</b>
    <button type="button" role="menuitem" data-do="open">${ICONS.play}<span>פתיחה</span></button>
    <button type="button" role="menuitem" data-do="list">${myList.has(key) ? ICONS.check : ICONS.plus}<span>${myList.has(key) ? "להסיר מהרשימה שלי" : "לרשימה שלי"}</span></button>
    <button type="button" role="menuitem" data-do="up">${vote > 0 ? ICONS.upOn : ICONS.up}<span>${vote > 0 ? "ביטול אהבתי" : "אהבתי"}</span></button>
    <button type="button" role="menuitem" data-do="down">${vote < 0 ? ICONS.downOn : ICONS.down}<span>${vote < 0 ? "להחזיר למסכים שלי" : "לא בשבילי"}</span></button>
    ${main.contains(card) ? `<button type="button" role="menuitem" data-do="pick">${ICONS.check}<span>בחירת כמה כותרים</span></button>` : ""}</div>`;
  document.body.append(menu);
  const box = menu.firstElementChild, w = box.offsetWidth, h = box.offsetHeight;
  box.style.left = `${Math.max(10, Math.min(innerWidth - w - 10, x - w / 2))}px`;
  box.style.top = `${Math.max(10, Math.min(innerHeight - h - 10, y - 30))}px`;
  menu.addEventListener("click", async (event) => {
    event.stopPropagation();
    if (Date.now() - cardMenuAt < 350) return; // The finger that opened it is only now lifted.
    const what = event.target.closest("[data-do]")?.dataset.do;
    if (!what && event.target.closest(".card-menu-box")) return;
    closeCardMenu();
    if (what === "open") openTitle(key);
    else if (what === "list") toggleMyList(key, card).catch(() => toast("לא נשמר. נסו שוב."));
    else if (what === "down" && vote >= 0) notForMe(key);
    else if (what === "pick") startPicking(key);
    else if (what) {
      try {
        await saveRate(key, what === "up" && vote <= 0 ? 1 : 0);
        if (what === "up" && vote <= 0) likeOver(card);
        toast(what === "up" ? (vote > 0 ? "הסימון בוטל" : "נשמר: אהבתי. נמליץ על עוד כאלה ✓") : "חזר למסכים שלך ✓");
      } catch {
        toast("לא נשמר. נסו שוב.");
      }
    }
  });
}
{
  let hold = null, movedAt = 0;
  // A finger put down to stop a page that is still rolling is not a long press.
  document.addEventListener("scroll", () => (movedAt = Date.now()), { passive: true, capture: true });
  const drop = () => { clearTimeout(hold?.timer); hold = null; };
  const cardOf = (event) => event.target.closest?.("#main .card[data-open], #titleBody .card[data-open]");
  document.addEventListener("touchstart", (event) => {
    drop();
    const card = event.touches.length === 1 && cardOf(event);
    if (!card || Date.now() - movedAt < 150) return;
    const { clientX: x, clientY: y } = event.touches[0];
    hold = { x, y, timer: setTimeout(() => { hold = null; openCardMenu(card, x, y); }, 480) };
  }, { passive: true });
  document.addEventListener("touchmove", (event) => {
    const t = event.touches[0];
    if (hold && Math.hypot(t.clientX - hold.x, t.clientY - hold.y) > 10) drop();
  }, { passive: true });
  for (const name of ["touchend", "touchcancel"]) document.addEventListener(name, drop, { passive: true });
  // A right click on a computer; Android says the same after a long press.
  document.addEventListener("contextmenu", (event) => {
    const card = cardOf(event);
    if (!card || document.body.classList.contains("picking")) return;
    event.preventDefault();
    drop();
    if (!$("#cardMenu")) openCardMenu(card, event.clientX, event.clientY);
  });
  // The click that ends a long press does not open the title.
  document.addEventListener("click", (event) => {
    if (Date.now() - cardMenuAt < 700 && cardOf(event)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);
  window.addEventListener("hashchange", closeCardMenu);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && $("#cardMenu")) {
      event.stopImmediatePropagation();
      closeCardMenu();
    }
  }, true);
}

const ICONS = {
  tools: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9z"/></svg>',
  note: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M4 20l1-4.5L16.5 4a2 2 0 0 1 2.8 0l.7.7a2 2 0 0 1 0 2.8L8.5 19 4 20zM14.5 6l3.5 3.5"/></svg>',
  restore: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M4 4v6h6M5 15a7.5 7.5 0 1 0 1.5-8.5L4 10"/></svg>',
  picture: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" d="M4 5h16v14H4z"/><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" d="m4 16 5-5 4 4 2-2 5 5"/><circle cx="15.5" cy="9" r="1.6" fill="currentColor"/></svg>',
  hide: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M2.8 4.2 4.2 2.8l17 17-1.4 1.4-3.3-3.3A10.6 10.6 0 0 1 12 19C6.5 19 2.7 14.8 1.5 12c.6-1.4 1.8-3.2 3.6-4.7zM12 5c5.5 0 9.3 4.2 10.5 7-.5 1.2-1.5 2.7-2.9 4l-3.2-3.2A4.5 4.5 0 0 0 11.2 7.6L8.9 5.4C9.9 5.1 10.9 5 12 5zm-3.9 5.5a4 4 0 0 0 5.4 5.4z"/></svg>',
  up: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" d="M7 10v10H4V10zm0 0 4-7c1.7 0 2.6 1 2.3 2.6L12.8 9H19a2 2 0 0 1 2 2.3l-1.2 6.6A2.6 2.6 0 0 1 17.2 20H7"/></svg>',
  upOn: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M3 10h4v10H3zm5 10V9.6L11.2 3c1.9 0 3 1.3 2.6 3.1L13.2 9H19a2 2 0 0 1 2 2.3l-1.2 6.6A2.6 2.6 0 0 1 17.2 20z"/></svg>',
  down: '<svg viewBox="0 0 24 24" aria-hidden="true" style="transform:rotate(180deg)"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" d="M7 10v10H4V10zm0 0 4-7c1.7 0 2.6 1 2.3 2.6L12.8 9H19a2 2 0 0 1 2 2.3l-1.2 6.6A2.6 2.6 0 0 1 17.2 20H7"/></svg>',
  downOn: '<svg viewBox="0 0 24 24" aria-hidden="true" style="transform:rotate(180deg)"><path fill="currentColor" d="M3 10h4v10H3zm5 10V9.6L11.2 3c1.9 0 3 1.3 2.6 3.1L13.2 9H19a2 2 0 0 1 2 2.3l-1.2 6.6A2.6 2.6 0 0 1 17.2 20z"/></svg>',
  plus: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M11 4h2v7h7v2h-7v7h-2v-7H4v-2h7z"/></svg>',
  check: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="m9.5 16.6-4.6-4.6-1.4 1.4 6 6 11-11-1.4-1.4z"/></svg>',
  fix: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M4 5h7v2H6v10h5v2H4zm9 0h7v14h-7v-2h5V7h-5zm-3 6h4v2h-4z"/></svg>',
  share: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M12 3v12m0-12-4 4m4-4 4 4M5 12v7h14v-7"/></svg>',
  trailer: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" d="M3 5h18v14H3z"/><path fill="currentColor" d="M10 9v6l5-3z"/></svg>',
  send: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" d="M21 3 3 10.5l7 2.5m11-10-7.8 18L10 13m11-10L10 13"/></svg>',
  download: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M11 3h2v10.2l3.6-3.6 1.4 1.4-6 6-6-6 1.4-1.4 3.6 3.6zM4 19h16v2H4z"/></svg>',
  play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M8 5v14l11-7z"/></svg>',
  search: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" d="M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13zm4.8-1.7L20 20"/></svg>',
};

/* "4K" or "HD" for the best copy, like the badges on Netflix. */
function qualityBadge(t) {
  const v = t.kind === "movie" ? t.versions[0] : t.seasons?.[0]?.episodes?.[0]?.versions?.[0];
  const q = parseInt(v?.quality || "", 10);
  return q >= 2000 ? "איכות על" : q >= 720 ? "איכות גבוהה" : "";
}

function titleFacts(t) {
  const year = t.meta?.year || t.year;
  const parts = [];
  if (year) parts.push(`<span>${esc(String(year))}</span>`);
  if (t.meta?.rating) parts.push(`<span class="box">★ ${esc(String(t.meta.rating))}</span>`);
  if (t.kind === "series") parts.push(`<span>${t.seasons.length > 1 ? `${t.seasons.length} עונות` : `${t.count} פרקים`}</span>`);
  else if (t.versions[0]?.duration) parts.push(`<span>${esc(duration(t.versions[0].duration))}</span>`);
  const length = t.kind === "movie" ? t.versions[0]?.duration : 0, done = t.kind === "movie" ? Math.max(0, ...t.versions.map((v) => seen[v.id] || 0)) : 0;
  if (length) parts.push(`<span class="ends-now" title="אם מתחילים עכשיו">מסתיים ב־${endsAt(length * (1 - (done < 0.95 ? done : 0)))}</span>`);
  const q = qualityBadge(t);
  if (q) parts.push(`<span class="box">${q}</span>`);
  return parts.join("");
}

function iconAction(attrs, icon, label) {
  return `<button type="button" class="icon-action" ${attrs}>${icon}<span>${label}</span></button>`;
}

function listAction(key) {
  return iconAction(`data-mylist="${esc(key)}"`, myList.has(key) ? ICONS.check : ICONS.plus, "הרשימה שלי");
}

/* The title page, laid out like Netflix's: picture, name, two wide buttons, the story, a row
   of small actions, then tabs for the episodes and for similar titles. */
/* The library may not have read a show's older episodes yet: look for them when it is opened,
   and show them as soon as they are found. */
const moreAsked = new Set();
async function findMoreEpisodes(t, season) {
  if (moreAsked.has(t.key) || offlineMode) return;
  moreAsked.add(t.key);
  const count = (x) => x.seasons.reduce((n, s) => n + s.episodes.length, 0);
  const r = await api(`/api/title/more?key=${encodeURIComponent(t.key)}`).catch(() => null);
  if (!r?.title || count(r.title) <= count(t)) return;
  current.titles = current.titles.filter((x) => x.key !== t.key).concat([r.title]);
  if (!$("#titleModal").hidden && $("#titleModal").dataset.key === t.key) {
    const scroll = $("#titleModal").scrollTop;
    await openTitle(t.key, season);
    $("#titleModal").scrollTop = scroll;
    toast(`נמצאו עוד ${count(r.title) - count(t)} פרקים`);
  }
}

async function openTitle(key, season) {
  const page = location.hash;
  const mine = offlineMode ? Promise.resolve(null) : api(`/api/title/mine?key=${encodeURIComponent(key)}&name=${encodeURIComponent(findTitle(key)?.title || "")}`).catch(() => null);
  const [t] = await Promise.all([fullTitle(key), loadRated(), Promise.race([mine, new Promise((go) => setTimeout(go, 400))])]);
  if (location.hash !== page) return; // Moved to another page while it loaded.
  if (!t) return toast("לא נמצא. נסו לחפש אותו.");
  const name = t.meta?.name || t.title;
  const backdrop = t.meta?.backdrop || posterOf(t);
  const resume = resumePoint(t);
  warmUp(resume.id, true); // The page is open: the first seconds get ready while it is read.
  if (season === undefined && t.kind === "series") {
    season = t.seasons.find((s) => s.episodes.some((e) => e.versions.some((v) => v.id === resume.id)))?.season;
  }
  const chosen = t.kind === "series" ? t.seasons.find((s) => s.season === season) || t.seasons[0] : null;
  let mainDl = "";
  if (t.kind === "movie") mainDl = dlButton(t.versions[0], titleInfo(t));
  else {
    for (const s of t.seasons) {
      const e = s.episodes.find((e) => e.versions.some((v) => v.id === resume.id));
      if (e) mainDl = dlButton(e.versions[0], episodeInfo(t, s.season, e.episode));
    }
  }
  mainDl = mainDl.replace('class="dl"', 'class="btn dl nf-wide"');
  const tabs = [];
  if (t.kind === "series") tabs.push(["episodes", "פרקים"]);
  tabs.push(["like", "כותרים דומים"]);
  if (t.kind === "movie" && t.versions.length > 1) tabs.push(["versions", "גרסאות"]);
  const first = tabs[0][0];

  let body = `
    <div class="backdrop nf-backdrop" data-roll="${esc(t.meta?.trailer || "")}" style="${backdrop ? `background-image:url('${esc(backdrop)}')` : ""}">
      <button type="button" class="nf-play" data-play-title="${esc(t.key)}" aria-label="נגן">${ICONS.play}</button>
      ${t.meta?.trailer ? `<button type="button" class="nf-trailer" data-trailer="${esc(t.meta.trailer)}">${ICONS.trailer}<span>טריילר</span></button>` : ""}
    </div>
    <div class="sheet-content nf">
      <div class="nf-brand" dir="ltr">SHAY’S TIME</div>
      <h1 id="titleName">${logoHtml(t)}</h1>
      <div class="facts nf-facts">${titleFacts(t)}</div>
      ${t.kind === "movie" && t.versions[0]?.low ? `<div class="low">⚠ זמין רק באיכות ירודה (${qualityName(t.versions[0].quality)})</div>` : ""}
      <div class="row-buttons nf-buttons">
        <button class="btn primary nf-wide" data-play-title="${esc(t.key)}">${esc(resume.label)}</button>
        ${mainDl}
        ${screens.length && !IS_SCREEN ? `<button type="button" class="btn nf-wide" data-to-screen="${esc(t.key)}">📺 לנגן ב${esc(screens[0].name)}</button>` : ""}
      </div>
      ${t.meta?.overview ? `<p class="overview">${esc(t.meta.overview)}</p>` : ""}
      <div class="title-mine" id="titleMine"></div>
      ${t.sources.length ? `<div class="sources">מקורות: ${esc(t.sources.slice(0, 5).join(", "))}${t.sources.length > 5 ? "…" : ""}</div>` : ""}
      ${tagChips(t)}
      <div class="cast" id="titleCast" hidden></div>
      <div class="nf-actions">
        ${listAction(t.key)}
        ${rateActions(t.key)}
        ${iconAction(`data-note="${esc(t.key)}"`, ICONS.note, "הערה")}
        ${iconAction(`data-recommend="${esc(t.key)}"`, ICONS.send, "המלצה")}
        ${chosen ? iconAction(`data-dl-season="${chosen.season}"`, ICONS.download, `${dlSummary?.jellyfin ? "לספרייה" : "הורד"}<br>עונה ${chosen.season}`) : ""}
        ${iconAction(`data-tools="${esc(t.key)}" aria-expanded="false"`, ICONS.tools, "שיפור<br>מערכת")}
      </div>`;
  if (t.collection?.titles?.length > 1) {
    body += `<div class="season-bar"><h3>${esc(t.collection.name || "עוד מהסדרה הזאת")} · לפי הסדר</h3></div>
      <div class="row collection-row">${t.collection.titles
        .map((c) => titleCard(c).replace('class="card', c.key === t.key ? 'class="card is-current' : 'class="card'))
        .join("")}</div>`;
  }
  body += `<div class="nf-tabs" role="tablist">${tabs
    .map(([id, label]) => `<button type="button" role="tab" class="nf-tab${id === first ? " active" : ""}" data-tab="${id}"${id === "like" ? " hidden" : ""}>${label}</button>`)
    .join("")}</div>`;

  if (chosen) {
    body += `<div class="nf-panel" data-panel="episodes"><div class="season-bar">${
      t.seasons.length > 1
        ? `<select id="seasonSelect" aria-label="עונה">${t.seasons
            .map((s) => `<option value="${s.season}" ${s === chosen ? "selected" : ""}>עונה ${s.season}</option>`)
            .join("")}</select>`
        : `<span class="season-one">עונה ${chosen.season}</span>`
    }${(() => {
      const all = chosen.episodes.every((e) => e.versions.some((x) => (seen[x.id] || 0) >= 0.95));
      return `<button type="button" class="link-button season-seen" data-season-seen="${chosen.season}" data-mark="${all ? 0 : 1}">${all ? "בטל סימון עונה" : "✓ סמן עונה כנצפתה"}</button>`;
    })()}</div>
    <div class="missing-line quiet" id="missingBox"></div>
    <ul class="episodes">${chosen.episodes
      .map((e) => {
        const v = e.versions[0];
        const part = Math.max(0, ...e.versions.map((x) => seen[x.id] || 0));
        return `<li class="episode${v.id === resume.id ? " is-next" : ""}" tabindex="0" data-play="${esc(v.id)}" data-ep="${e.episode}" data-label="${e.last ? `${e.episode}–${e.last}` : e.episode}">
          <div class="ep-top">
            <div class="thumb">${v.has_thumb ? `<img src="/thumb/${encodeURIComponent(v.id)}" alt="" loading="lazy" onerror="this.remove()">` : ""}<span class="ep-play">${ICONS.play}</span>${
              part > 0 ? `<div class="progress"><span style="width:${(Math.min(1, part) * 100).toFixed(1)}%"></span></div>` : ""
            }</div>
            <div class="ep-text"><h4><span class="ep-name">${e.last ? `פרקים ${e.episode}–${e.last}` : `פרק ${e.episode}`}</span>${part >= 0.95 ? ` <span class="seen-mark" title="נצפה">✓</span>` : ""}</h4>
              <div class="small">${esc(duration(v.duration) || "")}</div></div>
            ${dlButton(v, episodeInfo(t, chosen.season, e.episode)).replace('class="dl"', 'class="dl ep-dl"')}
          </div>
          <p class="ep-about" hidden></p><button type="button" class="ep-more" hidden>עוד</button>
          <div class="small ep-info">${v.low ? `<span class="low">⚠ איכות ירודה</span> ` : ""}${esc([qualityLabel(v.quality), size(v.size), v.chat].filter(Boolean).join(" · "))}</div>
          ${versionButtons(e.versions)}
        </li>`;
      })
      .join("")}</ul>`;
    if (t.extras.length) body += `<div class="season-bar"><h3>קבצים נוספים</h3></div>${versionButtons(t.extras, true)}`;
    body += `</div>`;
  }
  body += `<div class="nf-panel" data-panel="like" id="likeThis"${first === "like" ? "" : " hidden"}></div>`;
  if (t.kind === "movie" && t.versions.length > 1) body += `<div class="nf-panel" data-panel="versions" hidden>${versionButtons(t.versions)}</div>`;
  body += `</div>`;
  $("#titleBody").innerHTML = body;
  openedTitle = t;
  mine.then((m) => m && openedTitle === t && drawMine(t, m));
  document.querySelectorAll("#titleBody .ep-dl").forEach((b) => (b.innerHTML = dlIcon(b.dataset.dl)));
  if (first === "like" && tabs.length > 1) showTab("versions"); // A movie opens on its copies until similar titles arrive.
  loadLikeThis(t.key);
  loadExtras(t, chosen?.season);
  if (t.kind === "series") {
    findMoreEpisodes(t, chosen?.season);
    if (!offlineMode) loadMissing(t).catch(() => {});
  }
  if ($("#titleModal").hidden && !titleInHistory) {
    // The phone's back gesture (and a home-screen app, which has no back button) closes the title.
    // A step left by a title or a player closed before is used again, so steps do not pile up.
    if (history.state?.spent) history.replaceState({ title: true }, "");
    else history.pushState({ title: true }, "");
    leftSpent = "";
    titleInHistory = true;
  }
  const wasHidden = $("#titleModal").hidden;
  $("#titleModal").hidden = false;
  if (wasHidden) growTitle();
  $("#titleModal").dataset.key = key;
  rollTrailer($("#titleBody .nf-backdrop"));
  document.body.style.overflow = "hidden";
  const select = $("#seasonSelect");
  if (select) select.onchange = () => changeSeason(key, chosen.season, Number(select.value));
}

/* Who plays, and the episodes by name with their story: added once the page is open. */
const extrasCache = {};
async function loadExtras(t, season) {
  if (!t.meta?.id || offlineMode) return;
  const ask = `${t.key}|${season || ""}`;
  const known = extrasCache[ask];
  const extras = known || (await api(`/api/title/extras?key=${encodeURIComponent(t.key)}${season ? `&season=${season}` : ""}`).catch(() => null));
  if (!extras) return;
  if (extras.cast.length || Object.keys(extras.episodes).length) extrasCache[ask] = extras;
  if (openedTitle !== t || $("#titleModal").dataset.key !== t.key || (season && $("#titleBody .season-seen")?.dataset.seasonSeen !== String(season))) return;
  const box = $("#titleCast");
  if (box && extras.cast.length) {
    box.innerHTML = `<h3>שחקנים</h3><div class="cast-row">${extras.cast.map((c) => `<button type="button" class="cast-one" data-cast="${esc(c.name)}">
      <span class="cast-face">${esc(initials(c.name))}${c.photo ? `<img src="${esc(c.photo)}" alt="" loading="lazy" onerror="this.remove()">` : ""}</span>
      <bdi>${esc(c.name)}</bdi>${c.role ? `<small><bdi>${esc(c.role)}</bdi></small>` : ""}</button>`).join("")}</div>`;
    box.hidden = false;
  }
  for (const li of document.querySelectorAll("#titleBody [data-ep]")) {
    const e = extras.episodes[li.dataset.ep];
    if (e?.name) li.querySelector(".ep-name").textContent = `${li.dataset.label}. ${e.name}`;
    const about = li.querySelector(".ep-about");
    if (e?.about) {
      about.textContent = e.about;
      about.hidden = false;
      li.querySelector(".ep-more").hidden = about.scrollHeight <= about.clientHeight + 2; // Only when some of it is cut.
    }
  }
}
function initials(name) {
  return name.split(/\s+/).slice(0, 2).map((w) => [...w][0] || "").join("");
}
$("#titleBody").addEventListener("click", (event) => {
  const actor = event.target.closest("[data-cast]");
  if (actor) {
    closeTitle();
    location.hash = `#/search/${encodeURIComponent(actor.dataset.cast)}`;
    return;
  }
  const more = event.target.closest(".ep-more"); // The whole story; anywhere else on the episode plays it.
  if (more) {
    event.stopPropagation();
    more.textContent = more.closest("[data-ep]").querySelector(".ep-about").classList.toggle("open") ? "פחות" : "עוד";
  }
});

/* Another season: the list slides out to one side and the new one comes in from the other. */
async function changeSeason(key, from, to) {
  const box = $("#titleModal");
  const scroll = box.scrollTop;
  const way = to > from ? 1 : -1; // Right to left: the next season waits on the left.
  const move = !matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (move) await slide($("#titleBody .episodes"), [{ opacity: 1, transform: "none" }, { opacity: 0, transform: `translateX(${way * 48}px)` }], 130, "ease-in");
  await openTitle(key, to);
  box.scrollTop = scroll;
  if (move) slide($("#titleBody .episodes"), [{ opacity: 0, transform: `translateX(${way * -60}px)` }, { opacity: 1, transform: "none" }], 300, "cubic-bezier(.2,.8,.2,1)");
}
function slide(el, frames, duration, easing) {
  return el?.animate ? el.animate(frames, { duration, easing }).finished.catch(() => {}) : Promise.resolve();
}

/* A small pop on the button just pressed, once its new state is drawn. */
function pop(el) {
  if (!el?.animate || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  (el.querySelector("svg") || el).animate(
    [{ transform: "scale(.7)" }, { transform: "scale(1.28)", offset: 0.45 }, { transform: "scale(.94)", offset: 0.75 }, { transform: "scale(1)" }],
    { duration: 380, easing: "ease-out" });
}

/* A title opens out of the card that was pressed, and goes back into it. */
let openedFrom = null;
document.addEventListener("click", (event) => {
  const card = event.target.closest(".card[data-open]");
  openedFrom = card && !event.target.closest(".card-actions, .card-play") ? { card, at: Date.now() } : null;
}, true);
function flyPicture(src, from, to, fromRadius, toRadius, fade) {
  const ghost = document.createElement("div");
  ghost.className = "card-ghost";
  ghost.style.backgroundImage = `url("${CSS.escape ? src.replace(/["\\]/g, "\\$&") : src}")`;
  document.body.append(ghost);
  const box = (r, radius, opacity) => ({ left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`, borderRadius: radius, opacity });
  slide(ghost, [box(from, fromRadius, 1), { ...box(to, toRadius, 1), offset: 0.8 }, box(to, toRadius, fade)], 420, "cubic-bezier(.3,.8,.2,1)").then(() => ghost.remove());
}
function cardPicture(card) {
  const img = card?.isConnected && card.querySelector("img");
  return img?.naturalWidth ? { src: img.currentSrc || img.src, rect: img.getBoundingClientRect() } : null;
}
function growTitle() {
  stopTrailer();
  const from = openedFrom && Date.now() - openedFrom.at < 4000 && cardPicture(openedFrom.card);
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const sheet = $("#titleModal .sheet");
  if (!from) return void slide(sheet, [{ opacity: 0, transform: "translateY(24px)" }, { opacity: 1, transform: "none" }], 260, "ease-out");
  flyPicture(from.src, from.rect, $("#titleBody .nf-backdrop").getBoundingClientRect(), "12px", "0px", 0);
  slide(sheet, [{ opacity: 0 }, { opacity: 0, offset: 0.25 }, { opacity: 1 }], 380, "ease-out");
}
function shrinkTitle() {
  const to = cardPicture(openedFrom?.card);
  openedFrom = null;
  const picture = $("#titleBody .nf-backdrop")?.getBoundingClientRect();
  if (!to || !picture || picture.bottom < 0 || to.rect.right < 0 || to.rect.left > innerWidth || to.rect.bottom < 0 || to.rect.top > innerHeight) return;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  flyPicture(to.src, picture, to.rect, "0px", "12px", 0.4);
}

function showTab(id) {
  document.querySelectorAll("#titleBody .nf-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === id));
  document.querySelectorAll("#titleBody .nf-panel").forEach((p) => (p.hidden = p.dataset.panel !== id));
}
$("#titleBody").addEventListener("click", (event) => {
  const tab = event.target.closest(".nf-tab");
  if (tab) showTab(tab.dataset.tab);
  const trailer = event.target.closest("[data-trailer]");
  if (trailer) showTrailer(trailer.dataset.trailer);
  const share = event.target.closest("[data-share-title]");
  if (share && openedTitle) shareTitle(openedTitle);
  if (event.target.closest("[data-complete]") && openedTitle) completeShow(openedTitle.key);
  const seasonSeen = event.target.closest("[data-season-seen]");
  if (seasonSeen && openedTitle) markSeason(openedTitle, Number(seasonSeen.dataset.seasonSeen), seasonSeen.dataset.mark === "1");
});

function rangeText(list) {
  const parts = [];
  for (let i = 0; i < list.length; i++) {
    let j = i;
    while (j + 1 < list.length && list[j + 1] === list[j] + 1) j++;
    parts.push(j > i + 1 ? `${list[i]}–${list[j]}` : j === i + 1 ? `${list[i]}, ${list[j]}` : `${list[i]}`);
    i = j;
  }
  return parts.join(", ");
}

/* What a show lacks by TMDB's count, and the button that looks for it. The Mac also does this
   by itself for every show; here the show goes first, and the page fills in as things are found. */
const STEPS = { queue: "ממתין בתור…", wait: "טלגרם ביקש הפסקה מהחיפושים. הבדיקה תתחיל לבד כשהיא תיגמר.", tmdb: "בודק ב-TMDB כמה עונות ופרקים יש…", chats: "מחפש בכל הערוצים…", episodes: "מחפש את הפרקים החסרים אחד אחד…", bots: "שואל את בוטי החיפוש…" };
const openSeason = () => Number($("#seasonSelect")?.value) || openedTitle?.seasons?.[0]?.season;
const showOpen = (key) => !$("#titleModal").hidden && $("#titleModal").dataset.key === key;
const missingKnown = {}; // What each show's line last said: drawn at once when its page is drawn again.
function paintMissing(st, key = openedTitle?.key) {
  const box = $("#missingBox");
  if (key) missingKnown[key] = st;
  if (!box) return;
  const seasons = Object.entries(st.missing).map(([s, e]) => [Number(s), e]);
  const have = new Set((openedTitle?.seasons || []).map((s) => s.season));
  const whole = seasons.filter(([s]) => !have.has(s)).map(([s]) => s);
  const parts = seasons.filter(([s]) => have.has(s));
  const lines = [];
  if (whole.length) lines.push(whole.length === 1 ? `חסרה עונה ${whole[0]}` : `חסרות עונות ${rangeText(whole)}`);
  for (const [s, e] of parts.slice(0, 5)) lines.push(st.run ? `חסרים ${e.length} פרקים: ${rangeText(e.slice(0, 40))}` : `עונה ${s}: ${e.length === 1 ? `חסר פרק ${e[0]}` : `חסרים פרקים ${rangeText(e.slice(0, 40))}`}`);
  if (parts.length > 5) lines.push(`ועוד ${parts.length - 5} עונות שחסרים בהן פרקים`);
  const some = lines.length > 0;
  const total = st.known ? `יש ${st.have} מתוך ${st.expected} פרקים` : "";
  box.className = `missing-line${some || st.busy ? "" : " quiet"}`;
  box.innerHTML = `${some ? `<div><b>${total}</b></div>${lines.map((l) => `<div>${l}</div>`).join("")}` : st.known && !st.busy ? `<div>✓ כל ${st.expected} הפרקים כאן</div>` : ""}
    ${st.busy
      ? `<div class="missing-busy" role="status"><span class="dot"></span>${STEPS[st.step] || STEPS.chats}</div>`
      : `<div><button type="button" class="link-button" data-complete>${some ? "🔎 השלמת הסדרה עכשיו" : "חסרות עונות או פרקים?"}</button>${some && st.at ? `<small>נבדק ${whenText(st.at)}</small>` : ""}</div>`}`;
}
function whenText(at) {
  const days = Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(at * 1000).setHours(0, 0, 0, 0)) / 86400000);
  return days <= 0 ? "היום" : days === 1 ? "אתמול" : `לפני ${days} ימים`;
}
async function loadMissing(t) {
  if (missingKnown[t.key]) paintMissing(missingKnown[t.key], t.key);
  const st = await api(`/api/title/complete?key=${encodeURIComponent(t.key)}`).catch(() => null);
  if (!st || !showOpen(t.key)) return;
  paintMissing(st);
  if (st.busy) followCompletion(t.key);
}
async function completeShow(key) {
  const st = await api("/api/title/complete", { method: "POST", body: JSON.stringify({ key }) }).catch(() => null);
  if (!st) return toast("אין כרגע חיבור לטלגרם. נסו שוב בעוד רגע.", "error");
  if (showOpen(key)) paintMissing(st);
  followCompletion(key, true);
}
let following = null;
async function followCompletion(key, asked = false) {
  if (following?.key === key) return void (following.asked ||= asked);
  const me = (following = { key, asked });
  const count = (x) => x.seasons.reduce((n, s) => n + s.episodes.length, 0);
  const first = openedTitle ? count(openedTitle) : 0;
  let shown = first;
  while (following === me && showOpen(key)) {
    await new Promise((r) => setTimeout(r, 2500));
    if (!$("#player").hidden) continue; // Watching: the page under the player is drawn again later.
    const st = await api(`/api/title/complete?key=${encodeURIComponent(key)}`).catch(() => null);
    if (following !== me || !showOpen(key)) break;
    if (!st) continue;
    if (count(st.title) > shown) {
      // Found some: they show at once, with the page where it was.
      shown = count(st.title);
      current.titles = current.titles.filter((x) => x.key !== key && x.key !== st.title.key).concat([{ ...st.title, key }]);
      const box = $("#titleModal"), scroll = box.scrollTop;
      await openTitle(key, openSeason());
      box.scrollTop = scroll;
    }
    paintMissing(st);
    if (st.busy) continue;
    if (me.asked) {
      const left = Object.values(st.missing).reduce((n, e) => n + e.length, 0);
      const news = shown > first ? `נוספו ${shown - first} פרקים ✓` : "";
      toast(st.last?.problem ? `${news ? `${news}. ` : ""}טלגרם לא ענה עד הסוף. נמשיך לנסות לבד.`
        : news ? `${news}${left ? ` עדיין חסרים ${left}.` : ""}`
        : !st.known ? "לא נמצאו פרקים נוספים. TMDB לא מכיר את הסדרה הזאת, אז אי אפשר לדעת כמה אמורים להיות."
        : left ? "החסרים לא נמצאו בערוצים ובבוטים. המק ימשיך לחפש לבד." : "לפי TMDB הסדרה מלאה, ולא נמצאו פרקים נוספים.");
    }
    break;
  }
  if (following === me) following = null;
}

/* How complete the shows are, in the settings. */
async function loadCompletion() {
  const r = await api("/api/complete").catch(() => null), card = $("#completeCard");
  if (!card) return;
  if (!r) return void (card.querySelector("p").textContent = "אין כרגע חיבור למק.");
  card.innerHTML = `<h3>📚 השלמת סדרות</h3>
    <p class="small">המק משווה כל סדרה ל-TMDB, ומחפש לבד את העונות והפרקים החסרים. סדרות שאתם רואים קודם.</p>
    <div class="mac-facts"><span class="mac-chip ok">✓ ${r.full} מלאות</span><span class="mac-chip">${r.part.length} חלקיות</span>${r.added ? `<span class="mac-chip">נוספו ${r.added} פרקים</span>` : ""}${r.unknown ? `<span class="mac-chip">${r.unknown} לא מוכרות ל-TMDB</span>` : ""}</div>
    ${r.now ? `<p class="small">עכשיו: <b>${esc(r.now.name)}</b> · ${STEPS[r.now.step] || ""}</p>` : r.unchecked ? `<p class="small">${r.unchecked} עוד מחכות לבדיקה ראשונה.</p>` : ""}
    ${r.part.length ? `<details><summary>מה עוד חסר</summary><ul class="invite-list">${r.part.map((p) => `<li class="invite-item"><div class="invite-row"><div class="invite-text"><b>${esc(p.name)}</b>
      <small>${p.have} מתוך ${p.expected} פרקים${p.at ? ` · נבדק ${whenText(p.at)}` : ""}</small></div><button type="button" class="btn" data-complete-open="${esc(p.key)}">פתיחה</button></div></li>`).join("")}</ul></details>` : ""}`;
  card.querySelectorAll("[data-complete-open]").forEach((b) => (b.onclick = () => openTitle(b.dataset.completeOpen)));
}

/* A whole season marked as watched (or back): each episode as if played to the end. */
async function markSeason(t, number, watched) {
  const list = episodeList(t);
  const season = t.seasons.find((s) => s.season === number);
  if (!season) return;
  const items = season.episodes.map((e) => {
    const i = list.findIndex((x) => x.season === number && x.episode === e.episode);
    const next = list[i + 1];
    return { id: e.versions[0].id, subtitle: `עונה ${number} · פרק ${e.episode}`,
      next: next?.video.id || null, next_subtitle: next ? `עונה ${next.season} · פרק ${next.episode}` : null };
  });
  try {
    await api("/api/watched", { method: "POST", body: JSON.stringify({ watched, items, key: t.key,
      title: t.meta?.name || t.title, poster: t.meta?.poster || null }) });
  } catch {
    return toast("הסימון לא נשמר. נסו שוב.");
  }
  for (const e of season.episodes) for (const v of e.versions) {
    if (watched) seen[v.id] = 1;
    else delete seen[v.id];
  }
  const box = $("#titleModal"), scroll = box.scrollTop;
  await openTitle(t.key, number);
  box.scrollTop = scroll;
  pop($("#titleBody .season-seen"));
  toast(watched ? `עונה ${number} סומנה כנצפתה ✓` : `הסימון של עונה ${number} בוטל`);
}

/* The trailer, from YouTube, over the title. */
function showTrailer(key) {
  stopTrailer();
  const box = document.createElement("div");
  box.className = "trailer-box";
  box.innerHTML = `<div class="trailer-frame"><iframe src="https://www.youtube-nocookie.com/embed/${encodeURIComponent(key)}?autoplay=1&playsinline=1&rel=0"
    title="טריילר" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen></iframe></div>
    <button class="p-round trailer-close" aria-label="סגירה">✕</button>`;
  const close = () => {
    box.remove();
    document.removeEventListener("keydown", onKey, true);
  };
  const onKey = (e) => {
    if (e.key === "Escape" || e.key === "Backspace") {
      e.preventDefault();
      e.stopImmediatePropagation();
      close();
    }
  };
  box.addEventListener("click", (e) => (e.target === box || e.target.closest(".trailer-close")) && close());
  document.addEventListener("keydown", onKey, true);
  document.body.appendChild(box);
  box.querySelector(".trailer-close").focus();
}

/* Sharing a title: its poster as a picture (WhatsApp shows it), the name, a line about it, and
   a link that opens it in the app (for whoever has the app). */
async function shareTitle(t) {
  const name = t.meta?.name || t.title;
  const year = t.meta?.year || t.year || "";
  const about = (t.meta?.overview || "").split(/(?<=[.!?])\s/)[0].slice(0, 180);
  const link = `${location.origin}${location.pathname}#/t/${encodeURIComponent(t.key)}`;
  const text = `🎬 ${name}${year ? ` (${year})` : ""}${t.meta?.rating ? ` · ⭐ ${t.meta.rating}` : ""}\n${about ? about + "\n" : ""}לצפייה ב-Shay's Time: ${link}`;
  let files;
  const poster = posterOf(t);
  if (poster && navigator.canShare) {
    try {
      const url = /^https?:/.test(poster) ? `/api/image?url=${encodeURIComponent(poster)}` : poster;
      const blob = await (await fetch(url)).blob();
      const file = new File([blob], "poster.jpg", { type: blob.type || "image/jpeg" });
      if (navigator.canShare({ files: [file] })) files = [file];
    } catch {}
  }
  if (navigator.share) {
    try {
      return await navigator.share(files ? { files, text } : { text });
    } catch (e) {
      if (e?.name === "AbortError") return;
      if (files) return navigator.share({ text }).catch(() => {});
    }
  }
  navigator.clipboard?.writeText(text).then(() => toast("הועתק. אפשר להדביק בוואטסאפ ✓"), () => prompt("העתיקו:", text));
}

/* An episode's download button is only an icon, as on Netflix, until it starts. */
function dlIcon(id) {
  const item = dlOf(id);
  if (!item) return ICONS.download;
  if (item.status === "done") return ICONS.check;
  if (item.status === "downloading") return loadRing(item);
  if (item.status === "queued") return `<span class="queue-dots" aria-hidden="true"><i></i><i></i><i></i></span>`;
  return esc(dlLabel(id));
}

/* "More like this" under the title, like on Netflix. */
async function loadLikeThis(key) {
  const answer = await api(`/api/like?key=${encodeURIComponent(key)}`).catch(() => null);
  const box = $("#likeThis");
  if (!box || $("#titleModal").dataset.key !== key) return;
  if (!answer?.titles.length) {
    // Nothing similar: a movie with one copy has no tabs at all.
    if (!$("#titleBody .nf-tab:not([data-tab=like])")) $("#titleBody .nf-tabs")?.remove();
    return;
  }
  const known = new Set(current.titles.map((t) => t.key));
  current.titles = current.titles.concat(answer.titles.filter((t) => !known.has(t.key)));
  box.innerHTML = `<div class="grid like-grid">${answer.titles.map(titleCard).join("")}</div>`;
  const tab = $('#titleBody .nf-tab[data-tab="like"]');
  if (tab) tab.hidden = false;
  if (!$("#titleBody .nf-tab.active:not([hidden])") || $("#titleBody .nf-tab.active")?.dataset.tab === "like") showTab("like");
}

/* Anyone can correct the library, for everyone: two titles that are one, or episodes that
   ended up in a show they are not part of. */
let openedTitle = null;
function titleVideos(t) {
  const out = [];
  if (t.kind === "series") {
    for (const s of t.seasons) for (const e of s.episodes) for (const v of e.versions) out.push({ v, label: `עונה ${s.season} · פרק ${e.episode}`, season: s.season });
  } else (t.versions || []).forEach((v, i) => out.push({ v, label: `עותק ${i + 1}` }));
  (t.extras || []).forEach((v) => out.push({ v, label: "קובץ נוסף" }));
  return out;
}

/* A title shown with the name and picture of another: which one is it really? */
async function identifyPicker(key) {
  const old = $("#identifyPicker");
  if (old) return old.remove();
  const t = openedTitle;
  if (!t || t.key !== key) return;
  const file = titleVideos(t)[0]?.v.file_name || "";
  const box = document.createElement("div");
  box.id = "identifyPicker";
  box.className = "recommend-picker identify-picker";
  box.innerHTML = `<h3>${t.kind === "series" ? "איזו סדרה זו" : "איזה סרט זה"} באמת?</h3>
    ${file ? `<p class="small">שם הקובץ: <bdi>${esc(file)}</bdi></p>` : ""}
    <form class="identify-form"><input type="search" value="${esc(t.title)}" aria-label="שם לחיפוש" enterkeyhint="search"><button class="btn">חיפוש</button></form>
    <div class="identify-list"></div>
    <button type="button" class="link-button" data-none>אף אחד מהם. להציג רק את השם מהקובץ</button>`;
  $("#titleBody .nf-actions").after(box);
  const list = box.querySelector(".identify-list"), input = box.querySelector("input");
  let asked = 0;
  const look = async () => {
    const mine = ++asked;
    list.innerHTML = `<p class="small"><span class="dot"></span>מחפש…</p>`;
    const r = await api(`/api/identify?key=${encodeURIComponent(key)}&q=${encodeURIComponent(input.value.trim())}`).catch(() => null);
    if (mine !== asked || !box.isConnected) return;
    list.innerHTML = !r ? `<p class="small">לא הצלחתי לחפש כרגע. נסו שוב.</p>` : !r.options.length ? `<p class="small">לא נמצא. נסו שם באנגלית, או בלי מילים מיותרות.</p>`
      : r.options.map((o) => `<button type="button" class="identify-one${o.id === t.meta?.id ? " now" : ""}" data-ident="${esc(o.id)}">
        ${o.poster ? `<img src="${esc(o.poster)}" alt="" loading="lazy">` : `<span class="wo-poster blank">?</span>`}
        <span><b dir="auto">${esc(o.name)}</b><small>${[o.year, o.original && o.original !== o.name ? `<bdi>${esc(o.original)}</bdi>` : "", o.id === t.meta?.id ? "מוצג עכשיו" : ""].filter(Boolean).join(" · ")}</small></span></button>`).join("");
  };
  box.querySelector("form").onsubmit = (event) => {
    event.preventDefault();
    look();
  };
  box.addEventListener("click", async (event) => {
    event.stopPropagation();
    const one = event.target.closest("[data-ident], [data-none]");
    if (!one) return;
    box.querySelectorAll("button").forEach((b) => (b.disabled = true));
    try {
      const r = await api("/api/identify", { method: "POST", body: JSON.stringify({ key, id: one.dataset.ident || "" }) });
      toast("תוקן בכל המסכים ✓");
      current.titles = current.titles.filter((x) => x.key !== key && x.key !== r.key);
      delete missingKnown[key];
      for (const k of Object.keys(extrasCache)) if (k.startsWith(`${key}|`)) delete extrasCache[k];
      pageStale = true;
      if (current.query) current.query = null; // A search page asks again, to show it as corrected.
      openTitle(r.key);
    } catch {
      box.querySelectorAll("button").forEach((b) => (b.disabled = false));
      toast("התיקון לא נשמר. נסו שוב.");
    }
  });
  look();
}

async function fixPicker(key) {
  const old = $("#fixPicker");
  if (old) return old.remove();
  const t = openedTitle;
  if (!t || t.key !== key) return;
  const box = document.createElement("div");
  box.id = "fixPicker";
  box.className = "recommend-picker fix-picker";
  const videos = titleVideos(t);
  box.innerHTML = `
    <p class="small">כפילויות מאחדים מהגלריה: לחיצה ארוכה על פוסטר ← "בחירת כמה כותרים".</p>
    ${videos.length > 1 ? `<h3>לא שייך לכאן</h3>
    <p class="small">סמנו פרקים או קבצים שהגיעו לכאן בטעות. הם יעברו לכותר משלהם.</p>
    <ul class="fix-videos">${videos
      .map(({ v, label }) => `<li><label><input type="checkbox" value="${esc(v.id)}"> <span>${esc(label)}</span>
        <span class="small" dir="auto">${esc([v.file_name || v.name || "", v.chat].filter(Boolean).join(" · "))}</span></label></li>`)
      .join("")}</ul>
    <button type="button" class="btn fix-apart" disabled>הוצא את המסומנים</button>` : ""}
    <button type="button" class="link-button fix-undo">ביטול כל התיקונים בכותר הזה</button>`;
  $("#titleBody .nf-actions").after(box);
  const send = async (body, done) => {
    try {
      const r = await api("/api/fixes", { method: "POST", body: JSON.stringify(body) });
      toast(done);
      current.titles = current.titles.filter((x) => x.key !== t.key);
      box.remove();
      pageStale = true;
      openTitle(r.key || t.key);
    } catch (error) {
      toast(error.message.includes("400") ? "אי אפשר להוציא את כל הקבצים של הכותר." : "התיקון לא נשמר. נסו שוב.");
    }
  };
  box.addEventListener("click", (event) => {
    event.stopPropagation();
    if (event.target.closest(".fix-apart")) {
      const ids = [...box.querySelectorAll(".fix-videos input:checked")].map((i) => i.value);
      if (ids.length) send({ apart: ids, key: t.key }, `הוצאו ${ids.length} קבצים ✓`);
    } else if (event.target.closest(".fix-undo") && confirm("לבטל את כל התיקונים שנעשו בכותר הזה?")) {
      send({ undo: t.key }, "התיקונים בוטלו");
    }
  });
  box.addEventListener("change", () => {
    const b = box.querySelector(".fix-apart");
    if (b) b.disabled = !box.querySelector(".fix-videos input:checked");
  });
}

/* Choosing several titles in a gallery and saying they are one movie or show, or episodes of
   one show (each episode was read as a title of its own). For everyone. */
const picked = new Set();
function pickBar() {
  let bar = $("#pickBar");
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "pickBar";
    bar.className = "pick-bar";
    bar.innerHTML = `<b id="pickCount"></b>
      <button type="button" class="btn primary" data-pick="same">אותו סרט / סדרה</button>
      <button type="button" class="btn" data-pick="episodes">פרקים של סדרה אחת</button>
      <button type="button" class="btn" data-pick="collection">סדרת סרטים</button>
      <button type="button" class="btn danger-soft" data-pick="hide">להעלים</button>
      <button type="button" class="p-round small" data-pick="cancel" aria-label="ביטול">✕</button>`;
    document.body.append(bar);
    bar.addEventListener("click", (event) => {
      const b = event.target.closest("[data-pick]");
      if (b) pickAction(b.dataset.pick);
    });
  }
  $("#pickCount").textContent = picked.size ? `נבחרו ${picked.size}` : "בחרו כותרים";
  bar.querySelectorAll('[data-pick="same"],[data-pick="episodes"],[data-pick="collection"]').forEach((b) => (b.disabled = picked.size < 2));
  bar.querySelector('[data-pick="hide"]').disabled = picked.size < 1;
  return bar;
}

function setPicking(on) {
  document.body.classList.toggle("picking", on);
  picked.clear();
  document.querySelectorAll(".card.picked").forEach((c) => c.classList.remove("picked"));
  if (on) pickBar().hidden = false;
  else if ($("#pickBar")) $("#pickBar").hidden = true;
}

async function pickAction(what) {
  if (what === "cancel") return setPicking(false);
  const keys = [...picked];
  if (what === "hide") {
    if (keys.length && (await hideTitles(keys))) {
      setPicking(false);
      route();
    }
    return;
  }
  if (keys.length < 2) return;
  let body;
  if (what === "collection") {
    const names = keys.map((k) => { const t = findTitle(k); return t?.meta?.name || t?.title || ""; });
    const suggestion = commonStart(names);
    const name = prompt(`שם לסדרת הסרטים (${keys.length} סרטים):`, suggestion);
    if (name === null) return;
    body = { collection: keys, name };
  } else {
    const question = what === "same"
      ? `לאחד את ${keys.length} הכותרים לכותר אחד?`
      : `להפוך את ${keys.length} הכותרים לפרקים של סדרה אחת?`;
    if (!confirm(question)) return;
    body = what === "same" ? { join: keys } : { episodes: keys };
  }
  // Titles found only by a search are not in the library: their videos go along.
  body.titles = Object.fromEntries(keys.map((k) => {
    const t = findTitle(k);
    if (!t) return [k, null];
    const ids = [...(t.versions || []), ...(t.seasons || []).flatMap((s) => s.episodes.flatMap((e) => e.versions))].map((v) => v.id);
    return [k, { kind: t.kind, title: t.meta?.name || t.title, year: t.year || null, videos: ids }];
  }).filter(([, v]) => v));
  try {
    const r = await api("/api/fixes", { method: "POST", body: JSON.stringify(body) });
    setPicking(false);
    toast({ same: "אוחדו לכותר אחד ✓", episodes: "הפכו לפרקים של סדרה אחת ✓", collection: "נוצרה סדרת סרטים ✓" }[what]);
    if (r.key) {
      pageStale = true;
      current.titles = current.titles.filter((x) => !keys.includes(x.key) && x.key !== r.key); // Fetched again, corrected.
      openTitle(r.key);
    } else {
      current.query = null; // A search page asks again, to show the titles as corrected.
      pageStale = true;
      route();
    }
  } catch (error) {
    const kinds = { same: "סרט וסדרה לא מתאחדים לכותר אחד. לפרקים: \"פרקים של סדרה אחת\".", collection: "סדרת סרטים היא רק של סרטים." };
    toast(error.reason === "kind" && kinds[what] ? kinds[what]
      : error.message.includes("400") ? "לא מצאתי את אחד הכותרים. רעננו את הדף ונסו שוב."
      : "התיקון לא נשמר. נסו שוב.", "error");
  }
}

function commonStart(names) {
  if (!names.length) return "";
  let n = 0;
  const first = names.reduce((a, b) => (a.length <= b.length ? a : b));
  while (n < first.length && names.every((x) => x[n] === first[n])) n++;
  const shared = first.slice(0, n).replace(/[\s\-_.:|]*\d*[\s\-_.:|]*$/, "").trim();
  return shared.length >= 2 ? shared : names[0];
}

new MutationObserver(() => {
  if (document.body.classList.contains("picking") && !main.querySelector(".grid .card[data-open], .row .card[data-open]")) setPicking(false);
}).observe(main, { childList: true, subtree: true });

/* From the menu of a card (a long press): that card is the first one picked. */
function startPicking(key) {
  setPicking(true);
  picked.add(key);
  main.querySelectorAll(".card[data-open]").forEach((c) => c.classList.toggle("picked", c.dataset.open === key));
  pickBar();
}
document.addEventListener(
  "click",
  (event) => {
    if (!document.body.classList.contains("picking")) return;
    const card = event.target.closest("#main .grid .card[data-open], #main .row .card[data-open]");
    if (!card) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const key = card.dataset.open;
    if (picked.has(key)) picked.delete(key);
    else picked.add(key);
    // The same title may be in several rows.
    document.querySelectorAll("#main .card[data-open]").forEach((c) => c.dataset.open === key && c.classList.toggle("picked", picked.has(key)));
    pickBar();
  },
  true
);
window.addEventListener("hashchange", () => document.body.classList.contains("picking") && setPicking(false));

/* On the title page: this profile's own note, and who else in the house saw it. */
function drawMine(t, m) {
  const box = $("#titleMine");
  if (!box) return;
  t.note = m.note || "";
  const people = (m.seen_by || []).map((s) => ({ ...s, who: profiles.find((p) => p.id === s.id) })).filter((s) => s.who);
  box.innerHTML = `${t.note ? `<button type="button" class="my-note" data-note="${esc(t.key)}" aria-label="ההערה שלי. לחיצה לעריכה">📝 <span dir="auto">${esc(t.note)}</span></button>` : ""}
    ${people.length ? `<div class="seen-by"><span class="small">כבר צפו:</span>${people
      .map((s) => `<span class="seen-person">${avatar(s.who, "small")}<span><b>${esc(s.who.name)}</b> <small>${s.all ? "✓ עד הסוף" : s.season ? `עד עונה ${s.season} פרק ${s.episode}` : "באמצע"}</small></span></span>`)
      .join("")}</div>` : ""}`;
  const label = $("#titleBody .icon-action[data-note]");
  if (label) label.classList.toggle("on", !!t.note);
}
function noteEditor(key) {
  const t = openedTitle;
  const old = $("#noteEditor");
  closePanels();
  if (old) return;
  if (!t || t.key !== key) return;
  const box = document.createElement("form");
  box.id = "noteEditor";
  box.className = "recommend-picker note-editor";
  box.innerHTML = `<label class="small" for="noteText">הערה שרק הפרופיל שלך רואה</label>
    <textarea id="noteText" rows="2" maxlength="300" dir="auto" placeholder="למשל: רון המליץ"></textarea>
    <div class="row-buttons"><button class="btn primary">שמירה</button>${t.note ? `<button type="button" class="btn" data-note-clear>מחיקה</button>` : ""}<button type="button" class="btn" data-note-cancel>ביטול</button></div>`;
  const text = box.querySelector("textarea");
  text.value = t.note || "";
  const save = async (words) => {
    box.querySelectorAll("button").forEach((b) => (b.disabled = true));
    try {
      const r = await api("/api/note", { method: "POST", body: JSON.stringify({ key, text: words }) });
      myListItems.forEach((m) => m.key === key && (m.note = r.note));
      pageStale ||= myList.has(key); // It is written on the card in My List.
      box.remove();
      if (openedTitle !== t) return;
      const m = await api(`/api/title/mine?key=${encodeURIComponent(key)}`).catch(() => ({ note: r.note }));
      if (openedTitle === t) drawMine(t, m);
      toast(r.note ? "ההערה נשמרה ✓" : "ההערה נמחקה ✓");
    } catch {
      box.querySelectorAll("button").forEach((b) => (b.disabled = false));
      toast("ההערה לא נשמרה. נסו שוב.");
    }
  };
  box.onsubmit = (event) => { event.preventDefault(); save(text.value); };
  box.onclick = (event) => {
    if (event.target.closest("[data-note-cancel]")) box.remove();
    else if (event.target.closest("[data-note-clear]")) save("");
  };
  $("#titleBody .nf-actions").after(box);
  text.focus({ preventScroll: true });
  box.scrollIntoView({ block: "center", behavior: "smooth" });
}
document.addEventListener("click", (event) => {
  const note = event.target.closest?.("[data-note]");
  if (note) noteEditor(note.dataset.note);
  else if (event.target.closest?.("[data-tools]")) toolsMenu(event.target.closest("[data-tools]").dataset.tools);
  else if (event.target.closest?.("[data-order-rows]")) orderRowsDialog();
});

/* What opens under the row of actions: one at a time. */
function closePanels(but = "") {
  for (const id of ["#toolsMenu", "#recommendPicker", "#noteEditor", "#identifyPicker", "#fixPicker"]) if (id !== but) $(id)?.remove();
  $("#titleBody [data-tools]")?.setAttribute("aria-expanded", but === "#toolsMenu");
}
/* Everything that corrects the library, in one menu: what most visits to a title do not need. */
function toolsMenu(key) {
  const open = $("#toolsMenu"), t = openedTitle;
  closePanels();
  if (open || !t || t.key !== key) return;
  const tool = (attrs, icon, name, about) => `<button type="button" ${attrs}>${icon}<span><b>${name}</b><small>${about}</small></span></button>`;
  const box = document.createElement("div");
  box.id = "toolsMenu";
  box.className = "recommend-picker tools-menu";
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", "שיפור מערכת");
  box.innerHTML = tool(`data-identify="${esc(key)}"`, ICONS.search, "זה כותר אחר", "השם או התמונה לא נכונים")
    + tool(`data-fix="${esc(key)}"`, ICONS.fix, "לא שייך?", "קובץ או פרק שנכנס לכאן בטעות, או כפילות")
    + tool(`data-hide-title="${esc(key)}"`, ICONS.hide, "לא סרט או סדרה", "להעלים מהאפליקציה")
    + tool(`data-poster="${esc(key)}"`, ICONS.picture, t.meta?.poster ? "החלפת תמונה" : "הוספת תמונה", "תמונה מהמכשיר שלך")
    + (t.meta?.own_poster ? tool(`data-poster="${esc(key)}" data-poster-clear`, ICONS.restore, "תמונה מקורית", "להחזיר את התמונה שהייתה") : "");
  $("#titleBody .nf-actions").after(box);
  $("#titleBody [data-tools]")?.setAttribute("aria-expanded", "true");
  box.scrollIntoView({ block: "nearest", behavior: "smooth" });
  if (tvMode) tvFocus(box.querySelector("button"));
}

// A tool was chosen: the menu goes, once the tool itself has opened. (On the window: some of the tools stop the click.)
window.addEventListener("click", (event) => event.target.closest?.("#toolsMenu button") && setTimeout(() => {
  $("#toolsMenu")?.remove();
  $("#titleBody [data-tools]")?.setAttribute("aria-expanded", "false");
}), true);

/* A title is recommended to another profile (it waits on their home page), or sent to anyone outside. */
function recommendPicker(key) {
  const others = profiles.filter((p) => p.id !== profileId());
  const old = $("#recommendPicker");
  closePanels();
  if (old) return;
  const box = document.createElement("div");
  box.id = "recommendPicker";
  box.className = "recommend-picker";
  box.innerHTML = `<div class="small">למי להמליץ?</div><div class="recommend-people">${others
    .map((p) => `<button type="button" class="recommend-person" data-to="${esc(p.id)}">${avatar(p, "small")}<span>${esc(p.name)}</span></button>`)
    .join("")}<button type="button" class="recommend-person" data-share-title="${esc(key)}"><span class="avatar small share-out">${ICONS.share}</span><span>וואטסאפ<br>ועוד</span></button></div>`;
  box.addEventListener("click", async (event) => {
    const person = event.target.closest("[data-to]");
    if (!person) return;
    event.stopPropagation();
    const to = profiles.find((p) => p.id === person.dataset.to);
    try {
      box.querySelectorAll("button").forEach((b) => (b.disabled = true));
      const t = findTitle(key) || openedTitle;
      const r = await api("/api/recommend", { method: "POST", body: JSON.stringify({ to: to.id, key, name: t?.meta?.name || t?.title || "" }) });
      await flyTo(person);
      box.remove();
      if (r.told === "phone") toast(`נשלח ל${to.name}, עם התראה לטלפון ✓`);
      else if (r.told === "bot") toast(`נשלח ל${to.name}, עם הודעה בטלגרם ✓`);
      else toast(`ההמלצה מחכה ל${to.name} באפליקציה, אבל בלי התראה: ההתראות שם כבויות.`, "info", t ? { label: "לשלוח הודעה", run: () => shareTitle(t) } : null);
    } catch (_) {
      box.querySelectorAll("button").forEach((b) => (b.disabled = false));
      toast("לא הצלחתי לשלוח. נסו שוב.");
    }
  });
  $("#titleBody .nf-actions").after(box);
}

function titleInfo(t) {
  const year = t.meta?.year || t.year || null;
  return { key: t.key, title: t.meta?.name || t.title, year, subtitle: String(year || ""), poster: t.meta?.poster || null };
}

function episodeInfo(t, season, episode) {
  return { ...titleInfo(t), subtitle: `עונה ${season} · פרק ${episode}`, season, episode };
}

let titleInHistory = false, playerInHistory = false;
let leftSpent = ""; // The address of a step whose title or player was closed with a button.
/* Closed here, never with history.back(): Safari may skip an entry the page added and go back
   one page too far (to the home page, or out of the app). The entry stays, marked as spent. */
function closeTitle() {
  if (titleInHistory && !$("#titleModal").hidden) {
    history.replaceState({ spent: true }, "");
    titleInHistory = false;
    leftSpent = location.href;
  }
  hideTitle();
}

let pageStale = false; // The library was corrected while a title was open: redraw the page behind it.
function hideTitle() {
  stopTrailer();
  titleInHistory = false;
  if (!$("#titleModal").hidden) shrinkTitle();
  $("#titleModal").hidden = true;
  document.body.style.overflow = "";
  if (pageStale) {
    pageStale = false;
    route();
  }
}

window.addEventListener("popstate", () => {
  // The phone's back gesture: closes the player or the title that took that step.
  if (playerInHistory && !$("#player").hidden) {
    playerInHistory = false;
    return closePlayer();
  }
  if (titleInHistory) return hideTitle();
  // Back from a spent step (its title or player was closed with a button): that step showed
  // nothing any more, so straight on to the page before.
  const spent = leftSpent;
  leftSpent = "";
  if (spent && spent === location.href && !history.state?.spent && !history.state?.title) history.back();
});


/* Back: in the app, not only in the browser (a home-screen app has no back button). */
let pagesVisited = 0;
$("#backButton").onclick = () => {
  if (!$("#titleModal").hidden) return closeTitle();
  const before = location.hash;
  if (pagesVisited > 0) {
    pagesVisited -= 2; // The hashchange that follows counts one again.
    history.back();
    setTimeout(() => location.hash === before && (location.hash = "#/"), 350); // Nothing to go back to.
  } else location.hash = "#/";
};

/* The highlight slides from tab to tab. */
/* On the home page of a phone the picture runs up behind the header, which turns to glass
   only once the page is scrolled (as in the Apple TV app). */
/* Where the header has no room for the search box (a narrow window, a small phone), it is a round
   button that opens the box across the header, and closes again once the search is done. */
function fitSearch() {
  const body = document.body;
  if (body.classList.contains("search-open")) return;
  body.classList.remove("search-compact");
  const room = $("#searchInput").getBoundingClientRect().width;
  if (room && room < 200) body.classList.add("search-compact");
}
function openSearch() {
  document.body.classList.add("search-open");
  $("#searchInput").focus();
}
function closeSearch() {
  if (!document.body.classList.contains("search-open")) return;
  document.body.classList.remove("search-open");
  fitSearch();
}
window.addEventListener("resize", fitSearch);
// Reached with the keyboard while it is a button: open it.
$("#searchInput").addEventListener("focus", () => {
  if (document.body.classList.contains("search-compact")) document.body.classList.add("search-open");
});
$("#searchInput").addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    $("#searchInput").value = "";
    $("#searchInput").blur();
    closeSearch();
  }
});
$("#searchInput").addEventListener("blur", () => setTimeout(() => {
  if (document.activeElement !== $("#searchInput") && !$("#searchInput").value.trim()) closeSearch();
}, 250));

function markHome() {
  requestAnimationFrame(fitSearch);
  const home = !location.hash || location.hash === "#/";
  document.body.classList.toggle("home", home);
  document.documentElement.style.setProperty("--top-h", `${$(".top").offsetHeight}px`);
}
(SHELL ? main : window).addEventListener("scroll", () => document.body.classList.toggle("scrolled", pager().scrollTop > 30), { passive: true });
if (SHELL && window.ResizeObserver) new ResizeObserver(() => document.documentElement.style.setProperty("--top-h", `${$(".top").offsetHeight}px`)).observe($(".top"));
window.addEventListener("resize", markHome);

function moveTabMarker(to) {
  const nav = $(".tabs");
  if (!nav) return;
  let marker = nav.querySelector(".tab-marker");
  if (!marker) {
    marker = document.createElement("span");
    marker.className = "tab-marker";
    nav.prepend(marker);
    // With a mouse, the lens follows the pointer from tab to tab, and goes back when it leaves.
    nav.addEventListener("pointerover", (e) => {
      const tab = e.pointerType === "mouse" && e.target.closest(".tabs a");
      if (tab && tab !== hoveredTab) {
        hoveredTab = tab;
        moveTabMarker(tab);
      }
    });
    nav.addEventListener("pointerleave", (e) => {
      if (e.pointerType !== "mouse") return;
      hoveredTab = null;
      moveTabMarker();
    });
  }
  requestAnimationFrame(() => {
    const active = to || hoveredTab || nav.querySelector("a.active");
    marker.classList.toggle("hovering", !!(to || hoveredTab) && !(to || hoveredTab).classList.contains("active"));
    if (!active) return (marker.style.opacity = "0");
    marker.style.opacity = "1";
    marker.style.width = `${active.offsetWidth}px`;
    marker.style.height = `${active.offsetHeight}px`;
    marker.style.transform = `translate(${active.offsetLeft}px, ${active.offsetTop}px)`;
  });
}
let hoveredTab = null;
window.addEventListener("resize", () => moveTabMarker());

/* ---------- playing ---------- */

function episodeList(t) {
  return t.seasons.flatMap((s) =>
    s.episodes.map((e) => ({ season: s.season, episode: e.episode, video: e.versions[0], versions: e.versions }))
  );
}

let playHint = null; // The whole title being played, to name its episodes in the player.
/* Asks the Mac to fetch the start of a video before it is played (light: only a few seconds' worth). */
const warmed = new Set();
function warmUp(id, light = false) {
  if (!id || phone[id]?.status === "done" || warmed.has(`${id}|${light}`)) return;
  warmed.add(`${id}|${light}`);
  api(`/api/warm/${encodeURIComponent(id)}${light ? "?light=1" : ""}`, { method: "POST" }).catch(() => {});
}

async function playTitle(key) {
  const t = await fullTitle(key);
  if (!t) return;
  playHint = t;
  if (t.kind === "movie") return playVideo(t.versions[0].id);
  // Pick up the show where it was left: the last episode watched, or the next one.
  playVideo(resumePoint(t).id);
}

/* Where a title picks up: the episode last watched, or the next one once it was finished. */
function resumePoint(t) {
  if (t.kind === "movie") {
    const v = t.versions.find((v) => seen[v.id] > 0 && seen[v.id] < 0.95) || t.versions[0];
    return { id: v.id, label: seen[v.id] > 0 && seen[v.id] < 0.95 ? "▶ המשך" : "▶ נגן" };
  }
  const list = episodeList(t);
  let last = -1;
  list.forEach((e, i) => {
    if (e.versions.some((v) => seen[v.id] > 0)) last = i;
  });
  if (last < 0) return { id: list[0].video.id, label: "▶ נגן" };
  const e = list[last];
  const part = Math.max(...e.versions.map((v) => seen[v.id] || 0));
  const target = part >= 0.95 && list[last + 1] ? list[last + 1] : e;
  return { id: target.video.id, label: `▶ ${part >= 0.95 && list[last + 1] ? "הפרק הבא" : "המשך"} · עונה ${target.season} פרק ${target.episode}` };
}

function describe(id) {
  // Pages list titles in short (no episodes): only whole titles can name an episode.
  for (const t of [playHint, openedTitle, ...current.titles]) {
    if (!t) continue;
    const name = t.meta?.name || t.title;
    if (t.kind === "series") {
      if (!Array.isArray(t.seasons)) continue;
      const list = episodeList(t);
      const index = list.findIndex((e) => e.versions.some((v) => v.id === id));
      if (index >= 0) {
        const e = list[index];
        const after = list[index + 1];
        return {
          title: name,
          subtitle: `עונה ${e.season} · פרק ${e.episode}`,
          poster: t.meta?.poster || null,
          key: t.key,
          next: after?.video.id || null,
          nextSubtitle: after ? `עונה ${after.season} · פרק ${after.episode}` : null,
        };
      }
      if ((t.extras || []).some((v) => v.id === id)) return { title: name, subtitle: "", poster: t.meta?.poster || null, key: t.key, next: null };
    } else if ((t.versions || []).some((v) => v.id === id)) {
      return { title: name, subtitle: t.meta?.year || t.year || "", poster: t.meta?.poster || null, key: t.key, next: null };
    }
  }
  const item = dl[id];
  if (item) return { title: item.title, subtitle: item.subtitle, poster: item.picture, next: nextDownloaded(item) };
  const mine = phone[id];
  if (mine) return { title: mine.title, subtitle: mine.subtitle, poster: mine.picture, key: mine.key, next: nextOnPhone(mine) };
  const saved = resumeIndex[id];
  if (saved) return { title: saved.title, subtitle: saved.subtitle, poster: saved.poster, key: saved.key, next: saved.next || null, nextSubtitle: saved.next_subtitle || null };
  return { title: "", subtitle: "", poster: null, next: null };
}

async function playVideo(id, startAt = null, startPlaying = true) {
  // The title's step in the history now belongs to the player: back closes the player.
  if (titleInHistory && !$("#titleModal").hidden) {
    history.replaceState({ player: true }, "");
    playerInHistory = true;
  }
  hideTitle();
  const info = describe(id);
  playing = { id, query: current.query || resumeIndex[id]?.query || "", ...info };
  const video = $("#video");
  $("#playerTitle").innerHTML = `<b>${esc(info.title || "")}</b>${info.subtitle ? `<small>${esc(info.subtitle)}</small>` : ""}`;
  $("#playerNext").hidden = !info.next;
  $("#upNext").hidden = true;
  upNextDismissed = false;
  $("#playerLoading").hidden = true;
  $("#playerError").hidden = true;
  stopTrailer();
  $("#player").hidden = false;
  startIntro(info);
  document.body.style.overflow = "hidden";
  $("#player").classList.add("paused");
  // Safari on the iPhone starts a video only straight from the tap, so play() runs now,
  // before anything is awaited, and the saved position is applied once it arrives.
  let resumeAt = 0, ready = false;
  const seekToResume = () => {
    if (resumeAt && ready && video.currentTime < resumeAt - 2) video.currentTime = resumeAt;
  };
  video.onloadedmetadata = () => {
    ready = true;
    seekToResume();
  };
  const offlineCopy = phone[id]?.status === "done";
  let converting = false;
  video.src = offlineCopy ? `/offline/${encodeURIComponent(id)}` : playUrl(id);
  video.load();
  video.play().catch(() => {
    // Blocked or not ready: show the big play button instead of an endless spinner.
    endIntro(true);
    $("#playerLoading").hidden = true;
    $("#player").classList.add("paused");
    $("#player").classList.remove("idle");
  });
  if (startAt != null) {
    resumeAt = startAt;
    seekToResume();
    if (!startPlaying) video.pause();
  }
  if (together && Date.now() - applyingRemote > 1200) tellRoom({ playing: true, position: 0 });
  if (startAt == null) api(`/api/progress/${encodeURIComponent(id)}`)
    .then((saved) => {
      if (playing?.id !== id) return;
      if (saved.position && saved.duration && saved.position < saved.duration * 0.95) resumeAt = Math.max(0, saved.position - 5);
      seekToResume();
    })
    .catch(() => {});
  video.onerror = async () => {
    if (playing?.id !== id) return;
    // Deleted from Telegram? Then another copy, at once.
    if (!offlineCopy && !converting && !playing.checked) {
      playing.checked = true;
      const gone = await api(`/api/video/${encodeURIComponent(id)}/exists`).then((r) => r.exists === false).catch(() => false);
      if (playing?.id !== id) return;
      if (gone && (await tryAnotherCopy(id, false))) return;
    }
    // Safari could not play it as it is (an unusual format inside an MP4): convert it on the Mac.
    if (!offlineCopy && HLS_OK && !converting && playing?.id === id) {
      converting = true;
      introConverting();
      video.src = playUrl(id, true);
      video.play().catch(() => {
        endIntro(true);
        $("#playerLoading").hidden = true;
        $("#player").classList.add("paused");
      });
      return;
    }
    if (!offlineCopy && !playing.triedOther && (await tryAnotherCopy(id, false))) return;
    endIntro(true);
    showExternal(true);
  };
  video.onended = () => {
    saveProgress(true);
    if (playing?.next) playVideo(playing.next);
  };
  floatingWindow(info);
  idle();
}

// Picture in picture: leaving the app (swiping up, another app) moves the playing video into a
// small window over everything. Chrome does it itself with these settings; Safari is asked to
// when the page is hidden. The lock screen and the window get the title and the controls.
function floatingWindow(info) {
  const video = $("#video");
  const on = prefs.pip !== false;
  video.autoPictureInPicture = on;
  video.toggleAttribute("autopictureinpicture", on);
  video.disablePictureInPicture = false;
  const session = navigator.mediaSession;
  if (!session) return;
  try {
    session.metadata = new MediaMetadata({
      title: info.title || "",
      artist: info.subtitle || "Shay's Time",
      artwork: info.poster ? [{ src: info.poster, sizes: "512x512" }] : [],
    });
  } catch {}
  const handlers = {
    play: () => video.play().catch(() => {}),
    pause: () => video.pause(),
    seekbackward: () => (video.currentTime = Math.max(0, video.currentTime - 10)),
    seekforward: () => (video.currentTime = Math.min(video.duration || 0, video.currentTime + 10)),
    nexttrack: playing?.next ? () => playVideo(playing.next) : null,
    enterpictureinpicture: on ? () => video.requestPictureInPicture?.().catch(() => {}) : null,
  };
  for (const [action, run] of Object.entries(handlers)) {
    try { session.setActionHandler(action, run); } catch {}
  }
}

function floatOnLeave() {
  const video = $("#video");
  if (!document.hidden || !playing || video.paused || prefs.pip === false) return;
  if (document.pictureInPictureElement || video.webkitPresentationMode === "picture-in-picture") return;
  try {
    if (video.webkitSupportsPresentationMode?.("picture-in-picture")) video.webkitSetPresentationMode("picture-in-picture");
    else video.requestPictureInPicture?.().catch(() => {});
  } catch {}
}
document.addEventListener("visibilitychange", floatOnLeave);

let lastSaved = 0;
function saveProgress(force) {
  const video = $("#video");
  if (!playing || !video.duration || !isFinite(video.duration)) return;
  seen[playing.id] = video.currentTime / video.duration;
  if (!force && Date.now() - lastSaved < 10000) return;
  lastSaved = Date.now();
  api("/api/progress", {
    method: "POST",
    body: JSON.stringify({
      id: playing.id,
      position: video.currentTime,
      duration: video.duration,
      title: playing.title,
      subtitle: playing.subtitle,
      poster: playing.poster,
      query: playing.query,
      key: playing.key,
      next: playing.next,
      next_subtitle: playing.nextSubtitle,
    }),
  }).catch(() => {});
}

/* The opening of every video: the bow tie, and a bar that fills as the video arrives from
   Telegram (how much is ready ahead of the start, and time, so it never stands still). */
let introTimer = null, introAt = 0, introShown = 0, introSlow = false;
function introNote(text) {
  const note = $("#introNote");
  if (note.textContent !== text) note.textContent = text;
}
function startIntro(info) {
  const box = $("#playerIntro");
  clearInterval(introTimer);
  clearTimeout(box.endTimer);
  box.classList.remove("run", "done");
  void box.offsetWidth; // Start the animation from the beginning.
  box.classList.add("run");
  box.hidden = false;
  $("#player").classList.add("intro");
  $("#introName").textContent = [info?.title, info?.subtitle].filter(Boolean).join(" · ");
  introAt = performance.now();
  introShown = 0;
  introSlow = false;
  $("#introFill").style.width = "0%";
  introNote("מתחבר לספרייה…");
  introTimer = setInterval(tickIntro, 120);
}
function introConverting() {
  introSlow = true;
  introNote("מכין את הקובץ שיתנגן כאן…");
}
function tickIntro() {
  const video = $("#video");
  const seconds = (performance.now() - introAt) / 1000;
  // Time alone takes the bar most of the way, slower when the Mac converts the file.
  const byTime = 85 * (1 - Math.exp(-seconds / (introSlow ? 16 : 6)));
  let ahead = 0;
  const b = video.buffered;
  for (let i = 0; i < b.length; i++) {
    if (b.start(i) <= video.currentTime + 1 && b.end(i) > video.currentTime) ahead = Math.max(ahead, b.end(i) - video.currentTime);
  }
  const byData = Math.min(95, (ahead / 6) * 100);
  introShown = Math.min(97, Math.max(introShown, byTime, byData, video.readyState >= 3 ? 94 : 0));
  $("#introFill").style.width = `${introShown.toFixed(1)}%`;
  if (!introSlow) {
    if (video.readyState >= 2) introNote("כמעט מוכן…");
    else if (seconds > 1.2) introNote("מביא את הסרטון מטלגרם…");
  }
}
function endIntro(quick = false) {
  const box = $("#playerIntro");
  if (box.hidden || box.classList.contains("done")) return;
  clearInterval(introTimer);
  const finish = () => {
    $("#introFill").style.width = "100%";
    box.classList.add("done"); // The bow tie flies at the screen and the picture comes through.
    $("#player").classList.remove("intro");
    box.endTimer = setTimeout(() => (box.hidden = true), quick ? 0 : 650);
  };
  if (quick) return finish();
  // A video that was ready at once still gets its short opening.
  const wait = Math.max(0, 900 - (performance.now() - introAt));
  $("#introFill").style.width = "100%";
  clearTimeout(box.endTimer);
  box.endTimer = setTimeout(finish, wait + 180);
}

function closePlayer() {
  endIntro(true);
  endSeekPreview();
  previewAt = -1;
  $("#seekPreview").classList.remove("has-picture");
  tvBeforeSwitch = false;
  if (playerInHistory) {
    history.replaceState({ spent: true }, "");
    leftSpent = location.href;
  }
  playerInHistory = false;
  saveProgress(true);
  leaveRoom(false);
  const video = $("#video");
  if (document.pictureInPictureElement) document.exitPictureInPicture().catch(() => {});
  video.pause();
  video.removeAttribute("src");
  video.load();
  $("#player").hidden = true;
  document.body.style.overflow = "";
  playing = null;
  setTimeout(() => autoDownloadNext(), 1500);
  if (location.hash === "#/downloads") refreshDownloads().catch(() => {});
  else if (!location.hash.startsWith("#/search/")) showHome().catch((e) => { if (e instanceof TypeError) enterOffline(); });
}

/* Another copy of what is playing (the same episode or movie, from another post or channel):
   for a video deleted from Telegram, one that will not play, or "this video does not work". */
async function tryAnotherCopy(id, bad) {
  if (!playing || playing.id !== id) return false;
  playing.triedOther = true;
  toast("הסרטון לא עובד. מחפש גרסה אחרת…");
  const at = $("#video").currentTime || 0;
  const r = await api(`/api/alternative/${encodeURIComponent(id)}${bad ? "?bad=1" : ""}`).catch(() => null);
  if (!r?.alt || playing?.id !== id) {
    if (playing?.id === id) toast(r?.exists === false ? "הקובץ נמחק מטלגרם, ולא נמצאה גרסה אחרת" : "לא נמצאה גרסה אחרת", "error");
    return false;
  }
  const info = playing;
  resumeIndex[r.alt] = { ...(resumeIndex[id] || {}), id: r.alt, title: info.title, subtitle: info.subtitle, poster: info.poster, key: info.key, next: info.next, next_subtitle: info.nextSubtitle };
  toast(`עוברים לגרסה אחרת${r.label ? ` (${r.label})` : ""}`);
  $("#playerError").hidden = true;
  await playVideo(r.alt, at > 5 ? at : null);
  if (playing) playing.triedOther = true;
  return true;
}

function showExternal(failed) {
  if (!playing) return;
  $("#errText").textContent = failed
    ? "הדפדפן הזה לא מצליח לנגן את הקובץ (בדרך כלל קובצי MKV בספארי)."
    : "אפשר לפתוח את הסרטון בנגן אחר, למשל כשחסרות כתוביות או רצועת שמע.";
  const url = streamUrl(playing.id, true);
  const iOS = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const vlc = iOS ? `vlc-x-callback://x-callback-url/stream?url=${encodeURIComponent(url)}` : `vlc://${url}`;
  $("#errVlc").href = vlc;
  $("#playerError").hidden = false;
}

let idleTimer;
function idle() {
  const player = $("#player");
  player.classList.remove("idle");
  clearTimeout(idleTimer);
  // On the TV the buttons stay: the phone is the remote.
  idleTimer = setTimeout(() => !$("#video").paused && !seeking && !onTv && player.classList.add("idle"), 3500);
}

/* ---------- player controls ---------- */

let seeking = false;
let upNextDismissed = false;

function clock(sec) {
  if (!isFinite(sec) || sec < 0) sec = 0;
  sec = Math.floor(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s2 = String(sec % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s2}` : `${m}:${s2}`;
}

/* The time on the clock when this much more will have been watched. */
const endsAt = (left) => new Date(Date.now() + left * 1000).toLocaleTimeString("he-IL", { hour: "2-digit", minute: "2-digit", hour12: false });
function paintEnd() {
  const video = $("#video"), box = $("#playerEnds"), left = video.duration - video.currentTime;
  box.hidden = !isFinite(left) || left < 1;
  const words = box.hidden ? "" : `מסתיים ב־${endsAt(left / (video.playbackRate || 1))}`;
  if (box.textContent !== words) box.textContent = words;
}
setInterval(() => !$("#player").hidden && !seeking && paintEnd(), 10000); // While paused the end moves on.

function paintPlayer() {
  const video = $("#video");
  const d = video.duration;
  const player = $("#player");
  player.classList.toggle("paused", video.paused);
  if (!isFinite(d) || !d) return;
  if (!seeking) {
    $("#playerSeek").value = Math.round((video.currentTime / d) * 1000);
    $("#playerTime").textContent = clock(video.currentTime);
  }
  $("#playerSeek").style.setProperty("--fill", `${(+$("#playerSeek").value / 10).toFixed(2)}%`);
  $("#playerLeft").textContent = "−" + clock(d - video.currentTime);
  paintEnd();
  const b = video.buffered;
  let end = 0;
  for (let i = 0; i < b.length; i++) if (b.start(i) <= video.currentTime + 1) end = Math.max(end, b.end(i));
  $("#playerBuffered").style.width = `${Math.min(100, (end / d) * 100)}%`;
  const left = d - video.currentTime;
  // A few minutes before the end, the Mac starts fetching the next episode, so it starts at once.
  if (playing?.next && !playing.warmed && d > 120 && (left < 240 || video.currentTime / d > 0.85)) {
    playing.warmed = true;
    warmUp(playing.next);
  }
  // Netflix-style "next episode" card when the credits start: it counts down 10 seconds (the
  // button fills up) and then plays the next episode by itself.
  const card = $("#upNext");
  if (playing?.next && !upNextDismissed && d > 60 && left <= creditsLength(d) && left > 0.5) {
    if (card.hidden) {
      $("#upNextName").textContent = playing.nextSubtitle || "הפרק הבא";
      const thumb = $("#upNextThumb"), id = playing.next;
      thumb.hidden = true;
      thumb.onload = () => (thumb.hidden = false);
      thumb.src = `/thumb/${encodeURIComponent(id)}`;
      $("#upNextAbout").hidden = true;
      storyOf(playing.key, playing.nextSubtitle).then((story) => {
        if (!story || playing?.next !== id) return;
        if (story.name) $("#upNextName").textContent = `${playing.nextSubtitle} · ${story.name}`;
        $("#upNextAbout").textContent = story.about;
        $("#upNextAbout").hidden = !story.about;
        if (story.still || (thumb.hidden && story.backdrop)) thumb.src = story.still || story.backdrop;
      });
      hidePauseInfo();
      card.hidden = false;
      const fill = $("#upNextFill");
      fill.classList.remove("counting");
      void fill.getBoundingClientRect(); // Restart the countdown.
      if (prefs.autoplay !== false) fill.classList.add("counting"); // Otherwise it waits for a tap.
    }
    card.classList.toggle("waiting", video.paused);
    const at = $("#upNextFill").getAnimations?.()[0]?.currentTime;
    $("#upNextCount").textContent = at == null || prefs.autoplay === false ? "הפרק הבא" : `הפרק הבא מתחיל בעוד ${Math.max(1, Math.ceil((10000 - at) / 1000))}`;
  } else if (!card.hidden) card.hidden = true;
}

/* How long before the end the credits usually start: about 3% of an episode, 30 to 90 seconds. */
function creditsLength(d) {
  return Math.max(30, Math.min(90, d * 0.03));
}

/* Skipping: a ring fills on that side of the picture; pressing again adds up (+10, +20...). */
const skipTips = {};
function showSkip(by) {
  const side = by < 0 ? "back" : "fwd";
  const other = skipTips[side === "back" ? "fwd" : "back"];
  if (other) other.end();
  let tip = skipTips[side];
  if (!tip) {
    const el = document.createElement("div");
    el.className = `skip-tip ${side}`;
    el.innerHTML = `<div class="skip-ring"><svg viewBox="0 0 80 80" aria-hidden="true"><circle cx="40" cy="40" r="35"/><circle class="skip-fill" cx="40" cy="40" r="35" pathLength="100"/></svg><b dir="ltr"></b></div><small>שניות</small>`;
    $("#player").append(el);
    tip = skipTips[side] = { el, total: 0, end() { clearTimeout(this.timer); delete skipTips[side]; el.classList.add("going"); setTimeout(() => el.remove(), 220); } };
  }
  tip.total += Math.abs(by);
  tip.el.querySelector("b").textContent = `${by < 0 ? "−" : "+"}${tip.total}`;
  const fill = tip.el.querySelector(".skip-fill");
  fill.classList.remove("on");
  void fill.getBoundingClientRect(); // Fills again from the start.
  fill.classList.add("on");
  clearTimeout(tip.timer);
  tip.timer = setTimeout(() => tip.end(), 800);
}

/* ---------- "what shall we watch tonight?" ---------- */
const TIMES = [[30, "חצי שעה"], [60, "שעה"], [120, "שעתיים"], [0, "כל הערב"]];
const MOODS = [["funny", "😂 מצחיק"], ["tense", "😱 מותח"], ["light", "🌿 קליל"], ["moving", "🥹 מרגש"]];
const tonightNow = { mood: "", minutes: Number(localStorage.getItem("tonight") ?? 120), kind: "", picks: [], at: 0 };
function tonightCard() {
  const hour = new Date().getHours();
  const when = hour >= 5 && hour < 17 ? "היום" : hour >= 17 ? "הערב" : "עכשיו";
  return `<section class="section tonight-section"><div class="tonight-card"><div><h2>לא יודעים מה לראות ${when}?</h2><p>בוחרים כמה זמן יש, ואנחנו בוחרים לפי הטעם שלכם.</p></div>
    <div class="tonight-times">${TIMES.map(([m, name]) => `<button type="button" class="pill" data-tonight="${m}">${name}</button>`).join("")}</div></div></section>`;
}
async function openTonight(minutes) {
  let box = $("#tonight");
  if (!box) {
    box = document.createElement("div");
    box.id = "tonight";
    box.className = "tonight";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-modal", "true");
    tonightNow.more = false;
    tonightNow.mood = "";
    box.setAttribute("aria-label", "מה לראות");
    document.body.append(box);
    document.body.style.overflow = "hidden";
  }
  if (minutes != null) tonightNow.minutes = minutes;
  localStorage.setItem("tonight", tonightNow.minutes);
  box.innerHTML = `<div class="tonight-bg"></div><button type="button" class="p-round tonight-close" data-tonight-close aria-label="סגירה">✕</button>
    <div class="tonight-top">
      <div class="tonight-times">${TIMES.map(([m, name]) => `<button type="button" class="pill${m === tonightNow.minutes ? " on" : ""}" data-tonight="${m}">${name}</button>`).join("")}</div>
      <div class="tonight-times">${[["", "הכול"], ["movie", "סרט"], ["series", "סדרה"]].map(([k, name]) => `<button type="button" class="pill${k === tonightNow.kind ? " on" : ""}" data-tonight-kind="${k}">${name}</button>`).join("")}</div>
      <div class="tonight-times tonight-moods" role="group" aria-label="מצב רוח">${MOODS.map(([k, name]) => `<button type="button" class="pill${k === tonightNow.mood ? " on" : ""}" aria-pressed="${k === tonightNow.mood}" data-tonight-mood="${k}">${name}</button>`).join("")}</div>
    </div><div class="tonight-pick"><div class="spinner"></div></div>`;
  const asked = (tonightNow.asked = {});
  const answer = await api(`/api/tonight?minutes=${tonightNow.minutes}&kind=${tonightNow.kind}&mood=${tonightNow.mood}&seed=${Math.floor(Math.random() * 1e6)}`).catch(() => null);
  if (tonightNow.asked !== asked || !$("#tonight")) return; // Another choice, or closed.
  if (!answer) return ($(".tonight-pick").innerHTML = emptyHtml("tv", "לא הצלחתי לבחור", "בדקו את החיבור ונסו שוב."));
  Object.assign(tonightNow, { picks: answer.picks.filter((p) => !tonightPassed.has(p.title.key)), at: 0, taste: answer.taste, passed: answer.passed });
  showPick();
}
function showPick() {
  const p = tonightNow.picks[tonightNow.at], box = $(".tonight-pick");
  if (!p) return (box.innerHTML = tonightNow.passed
    ? emptyHtml("search", "עברתם על כל מה שמתאים", "אפשר לבחור זמן אחר, או להגריל שוב גם את מה שדילגתם עליו.", `<button type="button" class="btn primary" data-tonight-again>🎲 להתחיל מחדש</button>`)
    : emptyHtml("search", tonightNow.mood ? "אין משהו שמתאים למצב הרוח הזה" : "אין משהו שמתאים לזמן הזה", tonightNow.mood ? "נסו זמן ארוך יותר, או לחצו שוב על מצב הרוח כדי לבטל אותו." : "נסו זמן ארוך יותר."));
  const t = p.title, name = t.meta?.name || t.title;
  if (!current.titles.some((x) => x.key === t.key)) current.titles.push(t);
  const fits = p.title.kind === "series" && tonightNow.minutes ? Math.floor((tonightNow.minutes + 5) / p.minutes) : 0;
  const reasons = [
    p.going ? "אתם כבר באמצע" : p.saved ? "ברשימה שלכם" : "",
    p.quiz ? `🎯 לפי השאלון: ${esc(p.quiz)}` : "",
    p.why ? `כי אהבתם את ${esc(p.why)}` : "",
    t.kind === "movie" ? duration(p.minutes * 60) : fits > 1 ? `נכנסים ${fits} פרקים` : `${duration(p.minutes * 60)} לפרק`,
    t.meta?.rating ? `★ ${esc(String(t.meta.rating))}` : "",
  ].filter(Boolean);
  const picture = t.meta?.backdrop || posterOf(t);
  $(".tonight-bg").classList.remove("going");
  $(".tonight-bg").style.backgroundImage = picture ? `url("${picture.replace(/"/g, "%22")}")` : "";
  box.innerHTML = `<div class="tonight-show"><div class="tonight-poster">${posterOf(t) ? `<img src="${esc(posterOf(t))}" alt="">` : `<span>${esc(name)}</span>`}</div>
    <div class="tonight-text"><small>${tonightNow.more ? "ואולי" : "הבחירה שלנו"}</small><h2>${esc(name)}</h2><p class="tonight-why">${reasons.map((r) => `<span>${r}</span>`).join("")}</p>
      ${t.meta?.overview ? `<p class="tonight-about">${esc(t.meta.overview)}</p>` : ""}
      <div class="row-buttons"><button type="button" class="btn primary" data-tonight-play="${esc(t.key)}">▶ נגן</button>
      <button type="button" class="btn" data-tonight-next>🎲 משהו אחר</button><button type="button" class="btn" data-tonight-open="${esc(t.key)}">עוד פרטים</button></div>
      <div class="tonight-more"><button type="button" class="tonight-no" data-tonight-no>${ICONS.down}<span>לא בשבילי</span></button>${tonightNow.taste ? "" : `<button type="button" class="tonight-no" data-tonight-quiz>🎯 <span>לכוון לטעם שלי</span></button>`}</div></div></div>`;
  if (tvMode) tvFocus(box.querySelector("[data-tonight-play]"));
}
/* "Not for me" on what was drawn: it crumbles, and the next one comes. */
async function tonightNo() {
  const p = tonightNow.picks[tonightNow.at], key = p?.title.key, show = $(".tonight-show");
  if (!p || show.inert) return;
  show.inert = true; // One press, one title.
  try {
    await saveRate(key, -1);
  } catch {
    show.inert = false;
    return toast("לא נשמר. נסו שוב.");
  }
  pageStale = true;
  if (!show.isConnected) return route(); // Closed while it was saved.
  const picks = tonightNow.picks;
  toast("לא נציג לך את זה יותר ✓", "done", undoNo(key, () => {
    if (!$("#tonight")) return route();
    if (!tonightNow.picks.includes(p)) tonightNow.picks.splice(tonightNow.at, 0, p);
    showPick();
  }));
  const text = show.querySelector(".tonight-text"), calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!calm) text.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 700, fill: "forwards" });
  $(".tonight-bg").classList.add("going");
  await crumble(show.querySelector(".tonight-poster")).catch(() => null);
  if (!show.isConnected || tonightNow.picks !== picks) return; // Closed, taken back, or another choice.
  picks.splice(picks.indexOf(p), 1);
  if (tonightNow.at >= picks.length) openTonight();
  else showPick();
}
/* "Something else" is an answer too: what was passed over is not drawn again for a month. */
const tonightPassed = new Set(); // Also when the Mac did not hear of it.
async function tonightPass() {
  const p = tonightNow.picks[tonightNow.at];
  if (!p || $(".tonight-show")?.inert) return;
  tonightPassed.add(p.title.key);
  const told = api("/api/tonight/pass", { method: "POST", body: JSON.stringify({ key: p.title.key }) }).catch(() => {});
  tonightNow.picks.splice(tonightNow.at, 1);
  tonightNow.more = true;
  if (tonightNow.picks.length > tonightNow.at) return showPick();
  await told;
  if ($("#tonight")) openTonight(); // All were shown: others.
}
async function tonightAgain() {
  tonightPassed.clear();
  await api("/api/tonight/pass", { method: "DELETE" }).catch(() => {});
  if ($("#tonight")) openTonight();
}
function closeTonight(event) {
  if (!$("#tonight")) return;
  $("#tonight").remove();
  if ($("#titleModal").hidden && $("#player").hidden) document.body.style.overflow = "";
  if (event !== "on" && event?.type !== "hashchange" && pageStale && $("#titleModal").hidden) {
    pageStale = false;
    route(); // Without what was "not for me".
  }
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest?.("[data-tonight-no], [data-tonight-mood], [data-tonight-again], [data-tonight-quiz], [data-tonight], [data-tonight-kind], [data-tonight-close], [data-tonight-next], [data-tonight-play], [data-tonight-open]");
  if (!b) return;
  const d = b.dataset;
  if ("tonight" in d) openTonight(Number(d.tonight));
  else if ("tonightKind" in d) { tonightNow.kind = d.tonightKind; openTonight(); }
  else if ("tonightMood" in d) { tonightNow.mood = tonightNow.mood === d.tonightMood ? "" : d.tonightMood; openTonight(); } // Again: any mood.
  else if ("tonightClose" in d) closeTonight();
  else if ("tonightNo" in d) tonightNo();
  else if ("tonightQuiz" in d) { closeTonight(); openTaste(); }
  else if ("tonightNext" in d) tonightPass();
  else if ("tonightAgain" in d) tonightAgain();
  else if (d.tonightPlay) {
    const t = findTitle(d.tonightPlay) || tonightNow.picks[tonightNow.at].title;
    const full = await fullTitle(t.key).catch(() => null);
    closeTonight("on");
    if (full) playVideo(resumePoint(full).id);
    else toast("לא הצלחתי לפתוח. נסו שוב.");
  } else if (d.tonightOpen) { closeTonight("on"); openTitle(d.tonightOpen); }
});
document.addEventListener("keydown", (e) => e.key === "Escape" && closeTonight());
window.addEventListener("hashchange", closeTonight);

/* What an episode is called and about, for the player: from the title page's extras. */
async function storyOf(key, subtitle) {
  if (!key || offlineMode) return null;
  const [, season, episode] = /עונה (\d+) · פרק (\d+)/.exec(subtitle || "") || [];
  const title = [playHint, openedTitle, ...current.titles].find((t) => t?.key === key);
  const meta = title?.meta || (await api(`/api/title?key=${encodeURIComponent(key)}`).catch(() => null))?.meta;
  let e = null;
  if (season) {
    const ask = `${key}|${season}`;
    const extras = extrasCache[ask] || (await api(`/api/title/extras?key=${encodeURIComponent(key)}&season=${season}`).catch(() => null));
    if (extras && Object.keys(extras.episodes).length) extrasCache[ask] = extras;
    e = extras?.episodes[episode];
  }
  return { name: e?.name || "", about: e?.about || (season ? "" : meta?.overview) || meta?.overview || "", still: e?.still || null, backdrop: meta?.backdrop || null };
}

/* Paused for a moment: what this is and what it is about, at the side of the picture. */
let pauseTimer = null;
function hidePauseInfo() {
  clearTimeout(pauseTimer);
  $("#pauseInfo").hidden = true;
  $("#player").classList.remove("story");
}
async function showPauseInfo() {
  const video = $("#video"), now = playing;
  const right = () => playing === now && now && video.paused && !video.ended && !onTv && !seeking && video.currentTime > 1 && !$("#player").hidden &&
    !$("#player").classList.contains("intro") && $("#upNext").hidden && $("#playerError").hidden;
  if (!right()) return;
  const story = await storyOf(now.key, now.subtitle);
  if (!right() || !(story?.about || story?.name)) return;
  $("#pauseInfo").innerHTML = `<div><small>עכשיו רואים</small><h2>${esc(now.title || "")}</h2>${now.subtitle ? `<h3>${esc(now.subtitle)}</h3>` : ""}${story.name ? `<h4>${esc(story.name)}</h4>` : ""}${story.about ? `<p>${esc(story.about)}</p>` : ""}</div>`;
  $("#pauseInfo").hidden = false;
  $("#player").classList.add("story");
}
$("#video").addEventListener("pause", () => {
  clearTimeout(pauseTimer);
  pauseTimer = setTimeout(showPauseInfo, 1200);
});
for (const name of ["play", "seeking", "emptied", "ended"]) $("#video").addEventListener(name, hidePauseInfo);

function skip(by) {
  const video = $("#video");
  if (!isFinite(video.duration)) return;
  video.currentTime = Math.max(0, Math.min(video.duration - 0.5, video.currentTime + by));
  showSkip(by);
  idle();
}

function togglePlay() {
  const video = $("#video");
  if (video.paused) video.play().catch(() => {});
  else video.pause();
  idle();
}

/* ---------- PIN ---------- */

function showPin() {
  $("#pinModal").hidden = false;
  $("#pinInput").focus();
}

$("#pinForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const response = await fetch("/api/pin", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pin: $("#pinInput").value }),
  });
  if (response.ok) {
    $("#pinModal").hidden = true;
    start();
  } else {
    $("#pinError").hidden = false;
  }
});

/* ---------- continue watching ---------- */

async function forgetProgress(id, watched) {
  if (watched) {
    // Watched to the end: also starts the clock for deleting the download, if there is one.
    const p = resumeIndex[id] || {};
    await api("/api/progress", {
      method: "POST",
      body: JSON.stringify({ ...p, id, position: p.duration || 1, duration: p.duration || 1, next: p.up_next ? null : p.next }),
    });
  } else {
    const key = resumeIndex[id]?.key || "";
    const card = main.querySelector(`[data-forget="${CSS.escape(id)}"]`)?.closest(".card");
    try {
      await Promise.all([leaveRow(card), api(`/api/progress/${encodeURIComponent(id)}?key=${encodeURIComponent(key)}`, { method: "DELETE" })]);
    } catch {
      toast("לא נשמר. נסו שוב.", "error");
      return showHome().catch(() => {}); // It comes back.
    }
  }
  toast(watched ? "סומן כנצפה" : "הוסר מהמשך צפייה");
  showHome().catch(() => {});
}

/* ---------- profiles ---------- */

let profiles = [];

function avatar(p, size = "") {
  if (p.picture) return `<span class="avatar ${size} has-picture" style="background:${esc(p.color)};--c:${esc(p.color)}"><img src="${esc(p.picture)}" alt=""></span>`;
  if (p.emoji) return `<span class="avatar ${size} has-emoji" style="background:${esc(p.color)};--c:${esc(p.color)}">${esc(p.emoji)}</span>`;
  return `<span class="avatar ${size}" style="background:${esc(p.color)};--c:${esc(p.color)}">${esc([...p.name][0] || "?")}</span>`;
}

const AVATAR_EMOJIS = ["😀", "😎", "🤓", "🥳", "😺", "🐶", "🦊", "🐼", "🦁", "🐵", "🐸", "🦄", "👑", "🚀", "⚽", "🎮", "🎬", "🍿", "🌟", "🔥", "🌈", "👻", "🤖"];
const AVATAR_COLORS = ["#c49a45", "#b07aa1", "#5b8fb9", "#6aa36f", "#d0785c", "#8a7fd0", "#e0c068", "#4fb3b0", "#e57a9a", "#9aa0a6"];
let editing = null;

function editProfile(id) {
  const p = profiles.find((x) => x.id === id);
  if (!p) return;
  editing = { id, name: p.name, color: p.color, emoji: p.emoji || "", picture: p.picture || "", newPicture: null };
  renderEditor();
}

function renderEditor() {
  const e = editing;
  const preview = { name: e.name || "?", color: e.color, emoji: e.emoji, picture: e.newPicture || e.picture };
  $("#profiles").classList.add("who");
  $("#profiles").classList.remove("choosing", "leaving");
  $("#profiles").innerHTML = `<div class="profiles-inner profile-editor">
    <h1>${e.id ? "עריכת פרופיל" : "פרופיל חדש"}</h1>
    <div class="editor-top">
      ${portrait(preview)}
      <div class="editor-fields">
        <label class="field-label" for="profileName">שם</label>
        <input id="profileName" class="profile-name" maxlength="20" placeholder="איך קוראים לך?" value="${esc(e.name)}" autocomplete="off">
        <div class="row-buttons">
          <label class="btn upload-btn">📷 העלאת תמונה<input type="file" accept="image/*" id="avatarFile" hidden></label>
          ${preview.picture ? `<button class="btn" data-avatar-clear>הסרת תמונה</button>` : ""}
        </div>
        <p class="editor-error" id="editorError" hidden></p>
      </div>
    </div>
    <h2 class="editor-h">אווטאר</h2>
    <div class="emoji-grid">
      <button class="emoji-choice ${!e.emoji && !preview.picture ? "on" : ""}" data-avatar-emoji="" aria-label="האות הראשונה של השם">${esc([...(e.name || "?")][0])}</button>
      ${AVATAR_EMOJIS.map((x) => `<button class="emoji-choice ${e.emoji === x ? "on" : ""}" data-avatar-emoji="${x}">${x}</button>`).join("")}
    </div>
    <h2 class="editor-h">צבע רקע</h2>
    <div class="color-grid">
      ${AVATAR_COLORS.map((c) => `<button class="color-choice ${e.color === c ? "on" : ""}" data-avatar-color="${c}" style="background:${c}" aria-label="צבע ${c}"></button>`).join("")}
    </div>
    <div class="row-buttons center editor-actions">
      <button class="btn primary" data-avatar-save>שמירה</button>
      <button class="btn" data-avatar-cancel>ביטול</button>
    </div>
  </div>`;
  $("#profileName").oninput = (ev) => {
    editing.name = ev.target.value;
    const big = $(".profile-editor .portrait i");
    const letter = [...(editing.name.trim() || "?")][0];
    if (big && !editing.emoji) big.textContent = letter;
    $('[data-avatar-emoji=""]').textContent = letter;
  };
  $("#avatarFile").onchange = async (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    try {
      editing.newPicture = await shrinkPicture(file);
      editing.emoji = "";
      renderEditor();
    } catch {
      editorError("לא הצלחתי לקרוא את התמונה. נסו תמונה אחרת (JPG או PNG).");
    }
  };
}

function editorError(text) {
  const el = $("#editorError");
  if (!el) return;
  el.textContent = text;
  el.hidden = !text;
}

// Crops the picture to a centered square and makes it small, so it uploads quickly from the phone.
function shrinkPicture(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      const side = Math.min(img.naturalWidth, img.naturalHeight);
      if (!side) return reject(new Error("empty"));
      const size = Math.min(320, side);
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = size;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, size, size);
      ctx.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, size, size);
      resolve(canvas.toDataURL("image/jpeg", 0.85));
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("bad image"));
    };
    img.src = url;
  });
}

async function saveProfileEdit() {
  const e = editing;
  const name = (e.name || "").trim();
  if (!name) return editorError("צריך לכתוב שם.");
  const body = { name, color: e.color, emoji: e.emoji };
  if (e.newPicture) body.picture = e.newPicture;
  else if (!e.picture) body.picture = null;
  try {
    if (!e.id) {
      profiles = (await api("/api/profiles", { method: "POST", body: JSON.stringify({ name }) })).profiles;
      e.id = profiles[profiles.length - 1].id; // Saved: a second try only changes it.
      e.added = true;
    }
    profiles = (await api(`/api/profiles/${encodeURIComponent(e.id)}`, { method: "POST", body: JSON.stringify(body) })).profiles;
  } catch {
    return editorError("השמירה נכשלה. נסו שוב.");
  }
  editing = null;
  renderProfileButton();
  showProfiles(!e.added);
}

function renderProfileButton() {
  const p = profiles.find((x) => x.id === profileId());
  $("#profileButton").innerHTML = p ? avatar(p, "small") : "";
  $("#profileButton").setAttribute("aria-label", p ? `פרופיל: ${p.name}. החלפת פרופיל` : "בחירת פרופיל");
}

/* The profile screen: round portraits over a dim, slow wall of posters from the library. */
function portrait(p) {
  const face = p.picture ? `<img src="${esc(p.picture)}" alt="">` : `<i>${esc(p.emoji || [...p.name][0] || "?")}</i>`;
  return `<span class="portrait${p.picture ? " has-picture" : p.emoji ? " has-emoji" : ""}" style="--c:${esc(p.color)}">
    <span class="portrait-face">${face}</span><span class="profile-edit-mark" aria-hidden="true">
    <svg viewBox="0 0 24 24"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" d="m4 20 1-4L16 5l3 3L8 19zM14 7l3 3"/></svg></span></span>`;
}

const BOW = `<svg class="who-bow" viewBox="0 0 300 140" aria-hidden="true"><g fill="currentColor" stroke="currentColor" stroke-width="12" stroke-linejoin="round"><path d="M14 14 Q8 10 8 20 V120 Q8 130 14 126 L118 76 Q124 70 118 64 Z"/><path d="M286 14 Q292 10 292 20 V120 Q292 130 286 126 L182 76 Q176 70 182 64 Z"/></g><rect x="125" y="44" width="18" height="52" rx="7" fill="#c49a45"/><rect x="157" y="44" width="18" height="52" rx="7" fill="#c49a45"/></svg>`;

/* The posters behind the profiles: kept from the last home page, since this screen comes first. */
function keepWall(titles) {
  const urls = titles.map((t) => t.meta?.poster).filter((u) => /^(https:|\/)/.test(u || "")).slice(0, 24);
  if (urls.length >= 6) localStorage.setItem("wall", JSON.stringify(urls));
}
function wallHtml() {
  let urls = [];
  try { urls = JSON.parse(localStorage.getItem("wall") || "[]"); } catch { /* No wall then. */ }
  if (!Array.isArray(urls) || urls.length < 6) return "";
  const many = Array.from({ length: 32 }, (_, i) => urls[(i * 5 + Math.floor(i / 8) * 3) % urls.length]);
  return `<div class="who-wall" aria-hidden="true">${many.map((u) => `<img src="${esc(u)}" alt="" onerror="this.style.visibility='hidden'">`).join("")}</div>`;
}

function showProfiles(managing = false) {
  const box = $("#profiles");
  editing = null;
  managing = managing === true;
  box.classList.toggle("managing", managing);
  box.classList.add("who");
  box.classList.remove("choosing", "leaving");
  box.innerHTML = `${wallHtml()}<div class="profiles-inner">
    ${BOW}
    <h1>${managing ? "ניהול פרופילים" : "מי צופה?"}</h1>
    <div class="profile-list">${profiles
      .map(
        (p, i) => `<div class="profile-item" style="--i:${i}">
          <button class="profile${p.id === profileId() ? " mine" : ""}" data-profile="${esc(p.id)}">${portrait(p)}<span class="pname">${esc(p.name)}</span></button>
          ${profiles.length > 1 ? `<button class="profile-del" data-del-profile="${esc(p.id)}" aria-label="מחיקת ${esc(p.name)}">✕</button>` : ""}
        </div>`
      )
      .join("")}
      <div class="profile-item" style="--i:${profiles.length}"><button class="profile" data-add-profile><span class="portrait vacant"><span class="portrait-face"><svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" d="M12 5v14M5 12h14"/></svg></span></span><span class="pname">הוספה</span></button></div>
    </div>
    <p class="manage-hint">לחצו על פרופיל כדי לשנות שם, תמונה או צבע</p>
    <div class="who-links"><button class="who-manage" data-manage-profiles>${managing ? "סיום" : "ניהול פרופילים"}</button>
      <div><a href="#/invite" data-close-profiles>הזמנת חבר</a><span aria-hidden="true">·</span><a href="#/settings" data-close-profiles>הגדרות</a></div></div>
  </div>`;
  box.hidden = false;
}

let choosing = false;
async function chooseProfile(id, button) {
  if (choosing) return;
  const box = $("#profiles");
  // The others step back, the chosen one comes forward, and the home page appears behind it.
  const animate = button && !matchMedia("(prefers-reduced-motion: reduce)").matches && box.classList.contains("who");
  if (animate) {
    choosing = true;
    button.classList.add("picked");
    const face = button.querySelector(".portrait").getBoundingClientRect();
    button.style.setProperty("--dx", `${innerWidth / 2 - face.left - face.width / 2}px`);
    button.style.setProperty("--dy", `${innerHeight / 2 - face.top - face.height / 2}px`);
    box.classList.add("choosing");
  }
  tonightPassed.clear(); // Another person, another draw.
  localStorage.setItem("profile", id);
  current = { query: "", titles: [] };
  myList.clear();
  if (location.hash.startsWith("#/search/")) location.hash = "#/";
  start(); // Loads behind this screen meanwhile.
  if (animate) {
    await new Promise((r) => setTimeout(r, 620));
    box.classList.add("leaving");
    await new Promise((r) => setTimeout(r, 420));
    choosing = false;
  }
  box.hidden = true;
  box.classList.remove("choosing", "leaving");
}

function addProfile() {
  const used = profiles.map((p) => p.color);
  editing = { id: null, name: "", color: AVATAR_COLORS.find((c) => !used.includes(c)) || AVATAR_COLORS[0], emoji: "", picture: "", newPicture: null };
  renderEditor();
  $("#profileName").focus();
}

async function deleteProfile(id) {
  const p = profiles.find((x) => x.id === id);
  if (!p || !(await askConfirm(`למחוק את הפרופיל של ${p.name}?`, "ההמשך צפייה והרשימה שלו יימחקו. ההורדות נשארות.", "מחיקה", true))) return;
  try {
    profiles = (await api(`/api/profiles/${encodeURIComponent(id)}`, { method: "DELETE" })).profiles;
  } catch (error) {
    return toast(error.reason === "owner" ? `את הפרופיל של ${p.name} אפשר למחוק רק ממנו עצמו.` : "המחיקה לא עברה. נסו שוב.", "error");
  }
  if (profileId() === id) localStorage.removeItem("profile");
  showProfiles(true);
}

$("#profileButton").onclick = () => showProfiles();
$("#profiles").addEventListener("click", (event) => {
  if (event.target.closest("[data-close-profiles]")) $("#profiles").hidden = true;
});

/* ---------- events ---------- */

document.addEventListener("click", (event) => {
  const el = event.target.closest(
    "[data-watched],[data-forget],[data-profile],[data-add-profile],[data-manage-profiles],[data-del-profile],[data-avatar-emoji],[data-avatar-color],[data-avatar-clear],[data-avatar-save],[data-avatar-cancel],[data-dl],[data-dl-season],[data-dl-delete],[data-dl-stop],[data-phone-retry],[data-reconnect],[data-to-phone],[data-dl-retry],[data-play],[data-play-title],[data-open],[data-search],[data-resume],[data-mylist],[data-close],[data-recommend],[data-fix],[data-identify],[data-dismiss],[data-news-ok]"
  );
  if (!el) {
    if (event.target === $("#titleModal")) closeTitle();
    return;
  }
  event.stopPropagation();
  const d = el.dataset;
  if (d.watched || d.forget) {
    if (d.watched) pop(el);
    forgetProgress(d.watched || d.forget, Boolean(d.watched));
    return;
  }
  if (d.profile) return $("#profiles").classList.contains("managing") ? editProfile(d.profile) : chooseProfile(d.profile, el);
  if (d.avatarEmoji !== undefined && editing) {
    editing.emoji = d.avatarEmoji;
    editing.picture = editing.newPicture = "";
    return renderEditor();
  }
  if (d.avatarColor && editing) {
    editing.color = d.avatarColor;
    return renderEditor();
  }
  if (d.avatarClear !== undefined && editing) {
    editing.picture = editing.newPicture = "";
    return renderEditor();
  }
  if (d.avatarSave !== undefined) return saveProfileEdit();
  if (d.avatarCancel !== undefined) return showProfiles(Boolean(editing?.id && !editing.added));
  if (d.addProfile !== undefined) return addProfile();
  if (d.manageProfiles !== undefined) {
    const on = $("#profiles").classList.toggle("managing");
    $("[data-manage-profiles]").textContent = on ? "סיום" : "ניהול פרופילים";
    $("#profiles h1").textContent = on ? "ניהול פרופילים" : "מי צופה?";
    return;
  }
  if (d.delProfile) return deleteProfile(d.delProfile);
  if (d.reconnect !== undefined) return location.reload();
  if (d.toPhone) {
    const i = dl[d.toPhone];
    if (i) startDownloads([{ id: i.id, title: i.title, subtitle: i.subtitle, key: i.key, season: i.season, episode: i.episode, size: i.size, poster: i.picture }]);
    return;
  }
  if (d.dlStop && d.onMac !== undefined) {
    if (confirm("לעצור את ההורדה למק?")) api(`/api/downloads/${encodeURIComponent(d.dlStop)}`, { method: "DELETE" }).then(refreshDownloads);
    return;
  }
  if (d.phoneRetry) {
    const item = phone[d.phoneRetry];
    if (item) phoneAdd([item]);
  } else if (d.dl && ["downloading", "queued", "waiting", "no_space", "no_disk"].includes(dlOf(d.dl)?.status)) stopDownload(d.dl);
  else if (d.dlStop) stopDownload(d.dlStop);
  else if (d.dl) startDownloads([dlInfo[d.dl]]);
  else if (d.dlSeason) {
    const t = findTitle($("#titleModal").dataset.key);
    const season = t.seasons.find((s) => s.season === Number(d.dlSeason));
    startDownloads(season.episodes.map((e) => ({ ...dlInfo[e.versions[0].id] })));
  } else if (d.dlDelete) {
    if (phone[d.dlDelete] && d.onMac === undefined) {
      if (confirm("למחוק את ההורדה מהאייפון?")) phoneRemove(d.dlDelete);
    } else if (confirm("למחוק את ההורדה מהמק?")) api(`/api/downloads/${encodeURIComponent(d.dlDelete)}`, { method: "DELETE" }).then(refreshDownloads);
  } else if (d.dlRetry !== undefined) api("/api/downloads/retry", { method: "POST" }).then(refreshDownloads);
  else if (d.play) playVideo(d.play);
  else if (d.playTitle) playTitle(d.playTitle);
  else if (d.resume) playVideo(d.resume);
  else if (d.mylist) toggleMyList(d.mylist, el);
  else if (d.recommend) recommendPicker(d.recommend);
  else if (d.identify) identifyPicker(d.identify);
  else if (d.fix) fixPicker(d.fix);
  else if (d.newsOk) {
    api("/api/news/dismiss", { method: "POST", body: JSON.stringify({ key: d.newsOk }) }).catch(() => {});
    const item = el.closest(".news-item");
    const row = item?.closest(".section");
    item?.classList.add("going");
    setTimeout(() => {
      item?.remove();
      if (row && !row.querySelector(".card")) row.remove();
    }, 250);
  }
  else if (d.dismiss) {
    api("/api/recommend/dismiss", { method: "POST", body: JSON.stringify({ key: d.dismiss }) }).catch(() => {});
    const card = el.closest(".card");
    const row = card?.closest(".section");
    card?.remove();
    if (row && !row.querySelector(".card")) row.remove();
  }
  else if (d.close !== undefined) closeTitle();
  else if (d.search) {
    const target = `#/search/${encodeURIComponent(d.search)}`;
    pendingOpen = d.open || null;
    if (location.hash === target) route();
    else location.hash = target;
  } else if (d.open) openTitle(d.open, d.seasonOpen ? Number(d.seasonOpen) : undefined);
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.matches(".episode, .wo-item")) event.target.click();
  if (event.key === "Escape") {
    if (!$("#player").hidden) closePlayer();
    else closeTitle();
  }
});

let myListItems = [];

/* ---------- small moments: saving, liking, recommending ---------- */
const still = () => document.hidden || matchMedia("(prefers-reduced-motion: reduce)").matches;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
/* Points along a bow from one place to another, for an animation. */
function bow(from, to, lift, steps = 16) {
  const mid = { x: (from.x + to.x) / 2, y: Math.min(from.y, to.y) - lift };
  return Array.from({ length: steps + 1 }, (_, n) => {
    const t = n / steps, u = 1 - t;
    const at = (a) => u * u * from[a] + 2 * u * t * mid[a] + t * t * to[a];
    const way = (a) => 2 * u * (mid[a] - from[a]) + 2 * t * (to[a] - mid[a]);
    return { x: at("x"), y: at("y"), turn: (Math.atan2(way("y"), way("x")) * 180) / Math.PI, t };
  });
}

/* Saved: a shelf comes up with what is already on the list, and the title flies to its place on it. */
async function ontoShelf(t, from) {
  if (still() || !document.body.animate) return;
  document.querySelector(".shelf-show")?.remove();
  const source = from?.closest?.(".card") || from?.closest?.(".hero, .tonight-show") || from?.closest?.("#titleBody")?.querySelector(".nf-backdrop") || from;
  const s = source?.getBoundingClientRect?.();
  const picture = (url) => (url ? ` style="background-image:url('${esc(url)}')"` : "");
  const others = myListItems.filter((m) => m.key !== t.key).slice(0, 8);
  while (others.length < 8) others.push(null);
  const spine = (m, n) => `<i class="spine" style="--n:${n};height:${[92, 84, 96, 88, 94, 82, 90, 86][n]}%"><b${picture(m && (m.poster || (m.thumb_id ? `/thumb/${encodeURIComponent(m.thumb_id)}` : "")))}></b></i>`;
  const box = document.createElement("div");
  box.className = "shelf-show";
  box.setAttribute("aria-hidden", "true");
  box.innerHTML = `<div class="shelf"><div class="shelf-books">${others.slice(0, 4).map(spine).join("")}<span class="shelf-gap"></span>${others.slice(4).map((m, n) => spine(m, n + 4)).join("")}</div><div class="shelf-board"></div></div>
    <div class="shelf-book"${picture(posterOf(t))}>${posterOf(t) ? "" : `<b dir="auto">${esc(t.meta?.name || t.title)}</b>`}</div>`;
  document.body.append(box);
  const shelf = box.querySelector(".shelf"), book = box.querySelector(".shelf-book"), gap = box.querySelector(".shelf-gap");
  const g = gap.getBoundingClientRect(); // Where the shelf will stand.
  shelf.animate([{ transform: "translateY(130%)" }, { transform: "translateY(0)" }], { duration: 420, easing: "cubic-bezier(.2, .9, .3, 1.1)" });
  const size = g.height / 1.5; // The book is drawn as it stands on the shelf; on its way it is larger.
  Object.assign(book.style, { left: `${g.left + g.width / 2 - size / 2}px`, top: `${g.top}px`, width: `${size}px`, height: `${g.height}px` });
  const center = { x: g.left + g.width / 2, y: g.top + g.height / 2 };
  const begin = s && s.width ? { x: Math.max(40, Math.min(innerWidth - 40, s.left + s.width / 2)), y: Math.max(60, Math.min(innerHeight - 60, s.top + s.height / 2)) } : { x: innerWidth / 2, y: innerHeight / 3 };
  const big = Math.max(1, Math.min(1.9, (s?.height || 0) / g.height));
  const path = bow(begin, { x: center.x, y: center.y - 26 }, 70).map((p) => ({
    transform: `translate(${p.x - center.x}px, ${p.y - center.y}px) scale(${big + (1 - big) * p.t}) rotate(${Math.sin(p.t * Math.PI) * -9}deg)`, opacity: Math.min(1, 0.2 + p.t * 5) }));
  const fly = book.animate(path, { duration: 720, delay: 160, easing: "cubic-bezier(.45, .05, .4, 1)", fill: "both" });
  await fly.finished.catch(() => {});
  if (!box.isConnected) return;
  // Into its place, with a small thump: its neighbours lean away and come back.
  book.animate([{ transform: "translateY(-26px)" }, { transform: "translateY(0)", offset: 0.5, easing: "ease-out" }, { transform: "translateY(-5px)", offset: 0.72 }, { transform: "none" }], { duration: 380, easing: "ease-in", fill: "both" });
  await wait(190);
  box.querySelectorAll(".spine").forEach((el, n) => {
    const away = n < 4 ? 1 : -1, near = n < 4 ? n + 1 : 8 - n; // The right side comes first: the app reads from there.
    el.animate([{ transform: "none" }, { transform: `rotate(${away * near * 1.5}deg) translateY(-${near * 0.6}px)` }, { transform: "none" }], { duration: 360, easing: "ease-out" });
  });
  shelf.querySelector(".shelf-board").classList.add("lit");
  navigator.vibrate?.(8);
  await wait(900);
  await box.animate([{ transform: "none", opacity: 1 }, { transform: "translateY(190px)", opacity: 0 }], { duration: 340, easing: "ease-in", fill: "forwards" }).finished.catch(() => {});
  box.remove();
}

/* Liked: the thumb fills with red from below, and sparks fly off it. */
function sparks(at, size = 1) {
  const box = document.createElement("div");
  box.className = "sparks";
  box.setAttribute("aria-hidden", "true");
  Object.assign(box.style, { left: `${at.x}px`, top: `${at.y}px` });
  box.innerHTML = "<i></i>".repeat(12);
  document.body.append(box);
  [...box.children].forEach((el, n) => {
    const way = (n / 12) * Math.PI * 2, far = (n % 2 ? 26 : 38) * size;
    const to = `translate(${Math.cos(way) * far}px, ${Math.sin(way) * far}px)`;
    el.animate([{ transform: "scale(0)", opacity: 1 }, { transform: `${to} scale(${n % 2 ? 0.8 : 1.2})`, opacity: 1, offset: 0.55 }, { transform: `${to} scale(0)`, opacity: 0 }], { duration: 620, easing: "cubic-bezier(.1, .8, .3, 1)", fill: "both" });
  });
  setTimeout(() => box.remove(), 700);
}
function likeFill(button) {
  const svg = button?.querySelector("svg");
  if (!svg || still() || !svg.animate) return;
  const empty = document.createElement("span"); // The outline stays under the red while it rises.
  empty.className = "like-empty";
  empty.innerHTML = ICONS.up;
  svg.before(empty);
  svg.animate([{ clipPath: "inset(100% 0 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { duration: 480, easing: "ease-in-out" }).finished.catch(() => {}).then(() => {
    empty.remove();
    if (!button.isConnected) return;
    pop(button);
    const r = svg.getBoundingClientRect();
    sparks({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
  });
}
/* The same over a card, when it is liked from its menu. */
function likeOver(card) {
  const r = card?.isConnected && card.getBoundingClientRect();
  if (!r || !r.width || still()) return;
  const el = document.createElement("div");
  el.className = "like-over";
  el.setAttribute("aria-hidden", "true");
  const size = Math.min(84, r.width * 0.55);
  Object.assign(el.style, { left: `${r.left + r.width / 2 - size / 2}px`, top: `${r.top + r.height / 2 - size / 2}px`, width: `${size}px`, height: `${size}px` });
  el.innerHTML = `<span class="like-empty">${ICONS.up}</span>${ICONS.upOn}`;
  document.body.append(el);
  el.lastElementChild.animate([{ clipPath: "inset(100% 0 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { duration: 480, easing: "ease-in-out" });
  el.animate([{ opacity: 0, transform: "scale(.6)" }, { opacity: 1, transform: "scale(1)", offset: 0.15 }, { transform: "scale(1)", offset: 0.48 }, { transform: "scale(1.2)", offset: 0.58 }, { opacity: 1, transform: "scale(1)", offset: 0.7 }, { opacity: 0, transform: "scale(.9) translateY(-14px)" }], { duration: 1100, easing: "ease-out", fill: "both" }).finished.catch(() => {}).then(() => el.remove());
  setTimeout(() => sparks({ x: r.left + r.width / 2, y: r.top + r.height / 2 }, 1.5), 520);
}

/* Recommended: the paper plane takes off from its button and lands on the one it was sent to. */
async function flyTo(person) {
  const face = person?.querySelector(".avatar"), icon = $("#titleBody [data-recommend] svg");
  if (!face || still()) return;
  const a = icon?.getBoundingClientRect(), b = face.getBoundingClientRect();
  const to = { x: b.left + b.width / 2, y: b.top + b.height / 2 };
  const seen = a && a.width && a.bottom > 0 && a.top < innerHeight;
  const from = seen ? { x: a.left + a.width / 2, y: a.top + a.height / 2 } : { x: innerWidth / 2, y: innerHeight - 40 };
  const box = document.createElement("div");
  box.className = "plane-show";
  box.setAttribute("aria-hidden", "true");
  box.innerHTML = `<div class="plane">${ICONS.send}</div>`;
  document.body.append(box);
  if (seen) icon.style.opacity = "0";
  // A wide loop upward first: button and face are usually close to each other.
  const side = from.x > innerWidth / 2 ? -1 : 1, top = { x: from.x + side * Math.min(150, innerWidth * 0.3), y: Math.max(70, Math.min(from.y, to.y) - 170) };
  const steps = [...bow(from, top, -20, 12).slice(0, -1), ...bow(top, to, 10, 14)];
  const plane = box.firstElementChild;
  let turn = null;
  const path = steps.map((p, n) => {
    let way = p.turn + 45; // The picture of the plane points up and to the right.
    if (turn !== null) while (way - turn > 180) way -= 360;
    if (turn !== null) while (way - turn < -180) way += 360;
    turn = way;
    return { transform: `translate(${p.x}px, ${p.y}px) rotate(${way}deg) scale(${n > steps.length - 5 ? 1 - (n - steps.length + 5) * 0.12 : 1.15})` };
  });
  const TIME = 980;
  steps.forEach((p, n) => { // What it leaves behind.
    if (n % 2 || n > steps.length - 3) return;
    const dot = document.createElement("i");
    Object.assign(dot.style, { left: `${p.x}px`, top: `${p.y}px` });
    box.append(dot);
    dot.animate([{ opacity: 0 }, { opacity: 0.8, offset: 0.1 }, { opacity: 0 }], { duration: 520, delay: (n / steps.length) * TIME + 60, fill: "both" });
  });
  await plane.animate(path, { duration: TIME, easing: "cubic-bezier(.35, .1, .45, 1)", fill: "both" }).finished.catch(() => {});
  plane.remove();
  if (seen) {
    icon.style.opacity = "";
    icon.animate?.([{ opacity: 0, transform: "scale(.5)" }, { opacity: 1, transform: "none" }], { duration: 260, easing: "ease-out" });
  }
  if (person.isConnected) {
    face.animate([{ transform: "scale(1)" }, { transform: "scale(1.25)" }, { transform: "scale(.95)" }, { transform: "none" }], { duration: 420, easing: "ease-out" });
    person.insertAdjacentHTML("beforeend", `<span class="landed">✓</span>`);
    sparks(to, 1.2);
    await wait(650);
  }
  setTimeout(() => box.remove(), 600);
}
async function toggleMyList(key, from = null) {
  const t = findTitle(key);
  if (!t && !myList.has(key)) return;
  const body = t
    ? { key, title: t.meta?.name || t.title, poster: t.meta?.poster || null, thumb_id: t.thumb_id, query: current.query || t.meta?.name || t.title }
    : { key };
  const result = await api("/api/mylist", { method: "POST", body: JSON.stringify(body) });
  if (result.added && rated?.[key] < 0) rated = null; // Adding it took back "not for me".
  if (result.added && t) ontoShelf(t, from);
  if (result.added) myList.add(key);
  else myList.delete(key);
  document.querySelectorAll(`[data-mylist="${CSS.escape(key)}"]`).forEach((button) => {
    if (button.classList.contains("icon-action")) {
      button.innerHTML = `${result.added ? ICONS.check : ICONS.plus}<span>הרשימה שלי</span>`;
    } else if (button.classList.contains("card-action") || button.classList.contains("round-btn")) {
      button.textContent = result.added ? "✓" : "＋";
      button.classList.toggle("on", result.added);
      button.title = button.ariaLabel = result.added ? "הסר מהרשימה שלי" : "הוסף לרשימה שלי";
    } else button.textContent = result.added ? "✓ ברשימה שלי" : "＋ הרשימה שלי";
    pop(button);
  });
  const series = (t?.kind || findTitle(key)?.kind) === "series";
  toast(
    result.added
      ? series && localStorage.getItem(pushFlag()) !== "1"
        ? "נוסף לרשימה שלי. רוצים התראה על פרק חדש? מפעילים בהגדרות"
        : series
          ? "נוסף לרשימה שלי. תקבלו התראה על כל פרק חדש 🔔"
          : "נוסף לרשימה שלי"
      : "הוסר מהרשימה שלי"
  );
  if (location.hash === "#/mylist" && !result.added) {
    const card = [...main.querySelectorAll(".grid > *")].find((el) => el.dataset.open === key || el.querySelector(`[data-mylist="${CSS.escape(key)}"]`));
    leaveRow(card).then(showMyList).catch(() => {});
  }
}

/* Suggestions while typing: titles already in the library, instantly. Enter searches Telegram. */
let suggestTimer = null;
async function suggest() {
  const q = $("#searchInput").value.trim();
  const box = $("#suggest");
  if (q.length < 2) return (box.hidden = true);
  const answer = await api(`/api/suggest?q=${encodeURIComponent(q)}`).catch(() => ({ titles: [] }));
  const found = answer.titles;
  if ($("#searchInput").value.trim() !== q) return;
  box.innerHTML =
    (answer.maybe ? `<button type="button" class="suggestion maybe" data-maybe="${esc(answer.maybe)}">אולי התכוונת ל<bdi>${esc(answer.maybe)}</bdi>?</button>` : "") +
    found
      .map(
        (t) => `<button type="button" class="suggestion" role="option" data-suggest="${esc(t.key)}">
          <span>${esc(t.meta?.name || t.title)}</span><small>${t.kind === "series" ? `סדרה · ${t.count} פרקים` : esc(String(t.meta?.year || t.year || "סרט"))}</small></button>`
      )
      .join("") + `<button type="button" class="suggestion more" data-suggest-search>🔎 לחפש "${esc(q)}" בכל מקום</button>`;
  box.hidden = false;
}
$("#searchInput").addEventListener("input", () => {
  clearTimeout(suggestTimer);
  suggestTimer = setTimeout(() => suggest().catch(() => {}), 150);
});
$("#searchInput").addEventListener("blur", () => setTimeout(() => ($("#suggest").hidden = true), 200));
$("#suggest").addEventListener("mousedown", (event) => event.preventDefault()); // Keep the box open for the click.
$("#suggest").addEventListener("click", (event) => {
  const item = event.target.closest(".suggestion");
  if (!item) return;
  $("#suggest").hidden = true;
  if (item.dataset.maybe) {
    $("#searchInput").value = item.dataset.maybe;
    return $("#searchForm").requestSubmit();
  }
  if (item.dataset.suggestSearch !== undefined) return $("#searchForm").requestSubmit();
  $("#searchInput").blur();
  openTitle(item.dataset.suggest);
});

$("#searchForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const body = document.body;
  if (body.classList.contains("search-compact") && !body.classList.contains("search-open") && !$("#searchInput").value.trim()) return openSearch();
  $("#suggest").hidden = true;
  const q = $("#searchInput").value.trim();
  if (!q) return closeSearch();
  setTimeout(closeSearch, 50);
  if (q) location.hash = `#/search/${encodeURIComponent(q)}`;
  $("#searchInput").value = "";
  $("#searchInput").blur();
});

$("#playerBack").onclick = closePlayer;
$("#playerNext").onclick = () => playing?.next && playVideo(playing.next);
$("#playerExternal").onclick = () => {
  $("#video").pause();
  showExternal(false);
};
$("#errOther").onclick = () => playing && tryAnotherCopy(playing.id, true);
$("#errCopy").onclick = async () => {
  if (!playing) return;
  try {
    await navigator.clipboard.writeText(streamUrl(playing.id, true));
    toast("הקישור הועתק");
  } catch (_) {
    prompt("העתיקו את הקישור:", streamUrl(playing.id, true));
  }
};
$("#video").addEventListener("timeupdate", () => saveProgress(false));
["timeupdate", "play", "pause", "progress", "loadedmetadata", "durationchange"].forEach((e) => $("#video").addEventListener(e, paintPlayer));
$("#video").addEventListener("waiting", () => ($("#playerLoading").hidden = !$("#playerIntro").hidden));
$("#video").addEventListener("playing", () => endIntro());
$("#video").addEventListener("canplay", () => $("#video").paused && endIntro()); // Starts paused (watch together).
["playing", "canplay", "error", "pause"].forEach((e) => $("#video").addEventListener(e, () => ($("#playerLoading").hidden = true)));
$("#video").addEventListener("pause", idle);
$("#playerPlay").onclick = togglePlay;
$("#playerRewind").onclick = () => skip(-10);
$("#playerForward").onclick = () => skip(10);
let previewTimer = null, previewAt = -1;
function seekPreview(at, part) {
  const box = $("#seekPreview");
  if (!playing || !isFinite(at)) return;
  box.hidden = false;
  box.style.left = `${(part * 100).toFixed(2)}%`;
  $("#seekPreviewTime").textContent = clock(at);
  const step = Math.floor(at / 10) * 10;
  if (step === previewAt) return;
  clearTimeout(previewTimer);
  previewTimer = setTimeout(() => {
    previewAt = step;
    const img = $("#seekPreviewImg");
    const id = playing.id;
    const next = new Image();
    next.onload = () => {
      if (playing?.id !== id || previewAt !== step) return;
      img.src = next.src;
      box.classList.add("has-picture");
    };
    next.src = `/frame/${encodeURIComponent(id)}?t=${step}`;
  }, 140);
}
function endSeekPreview() {
  clearTimeout(previewTimer);
  $("#seekPreview").hidden = true;
}
$("#playerSeek").addEventListener("input", () => {
  seeking = true;
  const video = $("#video");
  const at = (+$("#playerSeek").value / 1000) * (video.duration || 0);
  seekPreview(at, +$("#playerSeek").value / 1000);
  $("#playerTime").textContent = clock(at);
  $("#playerSeek").style.setProperty("--fill", `${(+$("#playerSeek").value / 10).toFixed(2)}%`);
  idle();
});
$("#playerSeek").addEventListener("change", () => {
  const video = $("#video");
  if (isFinite(video.duration)) video.currentTime = (+$("#playerSeek").value / 1000) * video.duration;
  seeking = false;
  endSeekPreview();
  idle();
});
$("#playerFull").onclick = () => {
  const video = $("#video"), player = $("#player");
  if (document.fullscreenElement) return document.exitFullscreen().catch(() => {});
  // On an iPhone or iPad only Apple's own full screen player moves to a floating window
  // when swiping up to leave, so with that setting on it is the one used.
  if (APPLE_TOUCH && prefs.pip !== false && video.webkitEnterFullscreen) return video.webkitEnterFullscreen();
  if (player.requestFullscreen) player.requestFullscreen().catch(() => video.webkitEnterFullscreen?.());
  else video.webkitEnterFullscreen?.();
};
if (document.pictureInPictureEnabled || $("#video").webkitSupportsPresentationMode?.("picture-in-picture")) {
  $("#playerPip").hidden = false;
  $("#playerPip").onclick = () => {
    const video = $("#video");
    if (document.pictureInPictureElement) return document.exitPictureInPicture().catch(() => {});
    // Safari's own way first: on the iPhone the standard one may refuse where this works.
    if (video.webkitSupportsPresentationMode?.("picture-in-picture")) {
      video.webkitSetPresentationMode(video.webkitPresentationMode === "picture-in-picture" ? "inline" : "picture-in-picture");
    } else if (video.requestPictureInPicture) {
      video.requestPictureInPicture().catch(() => toast("החלון הצף לא נפתח בדפדפן הזה.", "error"));
    }
  };
}
if (window.WebKitPlaybackTargetAvailabilityEvent) {
  $("#video").addEventListener("webkitplaybacktargetavailabilitychanged", (e) => {
    $("#playerAirplay").hidden = e.availability !== "available";
  });
  $("#playerAirplay").onclick = () => {
    if (!onTv && tvCannotReach() && !localStorage.getItem("tvTailscale")) return askAirplay();
    $("#video").webkitShowPlaybackTargetPicker();
  };
}

/* ---------- AirPlay: playing on the TV ----------
   The phone shows what is playing and stays a remote. If the TV gets nothing for a while (it cannot
   reach the Mac: another network, or the app opened through Tailscale), it says what to do. */
/* The TV fetches the video from the Mac by itself, from the address this page is open on. The Tailscale
   address works only for devices that have Tailscale, so the video moves to a small page on the
   Mac's home address. (A secure page may not play a video from there, so it must be a page of its own.) */
const tvCannotReach = () => !!homeAddress && !/^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)|\.local$/.test(location.hostname);
function homePlayer() {
  const list = [];
  let id = playing.id;
  while (id && list.length < 30 && !list.some((x) => x.id === id)) {
    const info = id === playing.id ? playing : describe(id);
    list.push({ id, sub: String(info.subtitle || (id === playing.next ? playing.nextSubtitle : "") || ""), next: info.next || undefined });
    id = info.next;
  }
  return `${homeAddress}/air.html#${encodeURIComponent(JSON.stringify({ list, at: Math.floor($("#video").currentTime || 0), title: playing.title, poster: playing.poster, key: playing.key, query: playing.query, profile: profileId(), token: token || undefined }))}`;
}
function askAirplay() {
  if (!playing) return;
  $("#video").pause();
  const box = document.createElement("div");
  box.className = "ask";
  box.innerHTML = `<div class="ask-card" role="dialog" aria-modal="true" aria-labelledby="airTitle"><h3 id="airTitle">📺 לשדר לטלוויזיה</h3>
    <p>הטלוויזיה מושכת את הסרט ישר מהמק, דרך ה-Wi-Fi של הבית. ייפתח חלון קטן, ובו לוחצים "לבחור טלוויזיה".</p>
    <div class="ask-buttons"><a class="btn primary" id="airHome" href="${esc(homePlayer())}" target="_blank" rel="noopener">פתיחה ושידור</a>
    <button type="button" class="btn" id="airDirect">באפל TV יש Tailscale</button>
    <button type="button" class="btn" id="airCancel" data-ask="0">ביטול</button></div></div>`;
  document.body.append(box);
  const close = () => box.remove();
  // The place is kept there from now on, so the player here closes and does not write over it.
  $("#airHome").onclick = () => setTimeout(() => (close(), playing && closePlayer()), 300);
  $("#airDirect").onclick = () => {
    localStorage.setItem("tvTailscale", "1");
    close();
    $("#video").webkitShowPlaybackTargetPicker?.();
  };
  $("#airCancel").onclick = close;
  box.onclick = (e) => { if (e.target === box) close(); }; // (Returning false would stop the link.)
}
let onTv = false, tvSeen = { t: 0, at: 0 }, tvWatch = null;
function paintTv() {
  if (!playing) return;
  $("#ptvName").innerHTML = `<b>${esc(playing.title || "")}</b>${playing.subtitle ? `<small>${esc(playing.subtitle)}</small>` : ""}`;
  const picture = playing.poster || `/thumb/${encodeURIComponent(playing.id)}`;
  $("#playerTvBg").style.backgroundImage = `url("${picture.replace(/"/g, "%22")}")`;
}
function tvProblem(show) {
  $("#ptvProblem").hidden = !show;
  $("#ptvHome").hidden = !tvCannotReach();
  if (show) localStorage.removeItem("tvTailscale"); // It did not reach: ask again next time.
  $("#player").classList.toggle("tv-problem", show);
}
function setOnTv(now) {
  if (now === onTv) return;
  onTv = now;
  $("#player").classList.toggle("airplay", onTv);
  $("#playerTv").hidden = $("#playerTvBg").hidden = !onTv;
  clearInterval(tvWatch);
  tvProblem(false);
  if (!onTv) return idle();
  paintTv();
  $("#player").classList.remove("idle");
  tvSeen = { t: $("#video").currentTime, at: Date.now() };
  tvWatch = setInterval(() => {
    const video = $("#video");
    if (video.paused || Math.abs(video.currentTime - tvSeen.t) > 0.5) {
      tvSeen = { t: video.currentTime, at: Date.now() };
      return tvProblem(false);
    }
    if (Date.now() - tvSeen.at > 15000) tvProblem(true);
  }, 3000);
}
const tvNow = () => !!$("#video").webkitCurrentPlaybackTargetIsWireless;
$("#video").addEventListener("webkitcurrentplaybacktargetiswirelesschanged", () => setOnTv(tvNow()));
$("#video").addEventListener("error", () => onTv && tvProblem(true));
$("#ptvHome").onclick = askAirplay;
$("#ptvBack").onclick = () => $("#video").webkitShowPlaybackTargetPicker?.();
// The next episode: if it went back to the phone, say how to send it to the TV again.
let tvBeforeSwitch = false;
$("#video").addEventListener("emptied", () => (tvBeforeSwitch = tvBeforeSwitch || onTv));
$("#video").addEventListener("playing", () => {
  if (!tvBeforeSwitch) return;
  tvBeforeSwitch = false;
  setTimeout(() => {
    if (!tvNow() && !$("#player").hidden) toast("הפרק הבא התחיל בטלפון. לחצו על כפתור AirPlay למעלה כדי להחזיר לטלוויזיה");
    else if (onTv) paintTv();
  }, 3000);
});
$("#upNextGo").onclick = () => playing?.next && playVideo(playing.next);
$("#upNextFill").addEventListener("animationend", () => {
  if (!$("#upNext").hidden && playing?.next && !$("#video").paused) {
    saveProgress(true);
    playVideo(playing.next);
  }
});
$("#upNextClose").onclick = () => {
  upNextDismissed = true;
  $("#upNext").hidden = true;
};
// Tap on the picture: show or hide the controls. Double tap on a side: skip 10 seconds.
let lastTap = 0, tapTimer, wasIdle = false, tapByMouse = false;
$("#player").addEventListener("pointerdown", (e) => {
  wasIdle = $("#player").classList.contains("idle");
  tapByMouse = e.pointerType === "mouse";
}, true);
$("#playerUi").addEventListener("click", (e) => {
  if (e.target.closest("button, input, a")) return;
  const now = Date.now();
  const rect = $("#player").getBoundingClientRect();
  const x = (e.clientX - rect.left) / rect.width;
  if (now - lastTap < 300 && (x < 0.35 || x > 0.65)) {
    clearTimeout(tapTimer);
    lastTap = 0;
    skip(x < 0.35 ? -10 : 10);  // left = back, right = forward (like the timeline, which runs left to right)
    return;
  }
  lastTap = now;
  const hide = !wasIdle && !$("#video").paused;
  tapTimer = setTimeout(() => {
    if (tapByMouse) return togglePlay();  // on a computer a click on the picture plays or pauses
    if (hide) $("#player").classList.add("idle");
    else idle();
  }, 280);
});
document.addEventListener("keydown", (e) => {
  if ($("#player").hidden || e.target.closest?.("input:not([type=range]), textarea")) return;
  if (e.key === " " || e.key === "k") { e.preventDefault(); togglePlay(); }
  else if (e.key === "ArrowLeft") { e.preventDefault(); skip(-10); }
  else if (e.key === "ArrowRight") { e.preventDefault(); skip(10); }
  else if (e.key === "f") $("#playerFull").click();
});
$("#video").addEventListener("pause", () => saveProgress(true));
$("#player").addEventListener("mousemove", idle);
$("#player").addEventListener("touchstart", idle, { passive: true });
window.addEventListener("pagehide", () => saveProgress(true));

/* ---------- watching together ----------
   One device opens a room (a four-digit code) and sends the link; whoever opens it watches the
   same thing at the same moment. Play, pause, a jump and the next episode reach everyone. */
const CLIENT = Math.random().toString(36).slice(2, 10);
let together = null; // { code, version, people }
let applyingRemote = 0;
let resync = false; // Once the video loaded: catch up with where the others are now.
$("#video").addEventListener("playing", async () => {
  if (!together || !resync) return;
  resync = false;
  try {
    const room = await api(`/api/together/${together.code}?since=0`);
    applyingRemote = Date.now();
    const video = $("#video");
    if (Math.abs(video.currentTime - room.position) > 1.5) video.currentTime = room.position;
    if (!room.playing) video.pause();
  } catch {}
});

function togetherInfo() {
  return { title: playing?.title || "", subtitle: playing?.subtitle || "", poster: playing?.poster || null, key: playing?.key || "",
    next: playing?.next || null, next_subtitle: playing?.nextSubtitle || null };
}

async function startTogether() {
  if (!playing) return;
  if (together) return shareTogether();
  const video = $("#video");
  try {
    const room = await api("/api/together", { method: "POST", body: JSON.stringify({ client: CLIENT, id: playing.id, position: video.currentTime, ...togetherInfo() }) });
    joinRoom(room);
    tellRoom();
    shareTogether();
  } catch {
    toast("לא הצלחתי לפתוח צפייה משותפת. נסו שוב.", "error");
  }
}

function shareTogether() {
  if (!together) return;
  document.querySelector(".together-share")?.remove();
  const code = together.code, url = `${location.origin}${location.pathname}#/together/${code}`;
  const text = `בואו לצפות איתי ביחד ב-Shay's Time 🍿${playing?.title ? ` ${playing.title}` : ""}\n${url}`;
  const others = profiles.filter((p) => p.id !== profileId());
  const box = document.createElement("div");
  box.className = "ask together-share";
  box.innerHTML = `<div class="ask-card" role="dialog" aria-modal="true" aria-labelledby="shareTitle"><h3 id="shareTitle">👥 את מי להזמין?</h3>
    ${others.length ? `<p>לוחצים על פרופיל, וההזמנה קופצת אצלו באפליקציה.</p><div class="recommend-people">${others
      .map((p) => `<button type="button" class="recommend-person" data-invite-to="${esc(p.id)}">${avatar(p, "small")}<span>${esc(p.name)}</span><small></small></button>`).join("")}</div>` : ""}
    <p class="small" data-share-note aria-live="polite"></p>
    <div class="ask-buttons"><a class="btn" href="https://wa.me/?text=${encodeURIComponent(text)}" target="_blank" rel="noopener">💬 שליחה בוואטסאפ</a>
      <button type="button" class="btn" data-share-more>קישור בדרך אחרת</button>
      <button type="button" class="btn primary" data-ask="0">סגירה</button></div></div>`;
  box.addEventListener("click", async (e) => {
    const person = e.target.closest("[data-invite-to]");
    if (person) {
      const to = profiles.find((p) => p.id === person.dataset.inviteTo), mark = person.querySelector("small"), note = box.querySelector("[data-share-note]");
      person.disabled = true;
      mark.textContent = "שולח…";
      try {
        const { told } = await api(`/api/together/${code}/invite`, { method: "POST", body: JSON.stringify({ to: to.id }) });
        mark.textContent = "נשלח ✓";
        note.textContent = told === "phone" ? `${to.name}: נשלחה התראה לטלפון.` : told === "bot" ? `${to.name}: נשלחה הודעה בטלגרם.`
          : `ההזמנה מחכה ל${to.name} באפליקציה, אבל ההתראות שם כבויות. כדאי לשלוח גם בוואטסאפ.`;
      } catch {
        mark.textContent = "";
        note.textContent = "ההזמנה לא נשלחה. נסו שוב.";
      }
      person.disabled = false;
    } else if (e.target.closest("[data-share-more]")) {
      if (navigator.share) navigator.share({ text }).catch(() => {});
      else if (navigator.clipboard) navigator.clipboard.writeText(text).then(() => toast("הקישור הועתק ✓"), () => prompt("העתיקו את הקישור:", url));
      else prompt("העתיקו את הקישור:", url);
    } else if (e.target === box || e.target.closest('[data-ask="0"]')) box.remove();
  });
  document.body.append(box);
}

function joinTogether(room) {
  if (together) leaveRoom(false);
  resumeIndex[room.id] = { ...room.info, id: room.id };
  joinRoom(room);
  applyingRemote = Date.now() + 8000;
  resync = true;
  playVideo(room.id, room.position, room.playing);
}

/* Another profile asked to watch along: a question over whatever is open, also when the link itself
   opened in the browser (an iPhone never opens a link in an app that was added to the home screen). */
async function checkTogetherInvite() {
  if (offlineMode || document.hidden || !profiles.some((p) => p.id === profileId()) || location.hash.startsWith("#/together/")) return;
  const who = profileId();
  const { invite } = await api("/api/together-invites");
  const shown = document.querySelector(".together-ask");
  if (shown && shown.dataset.code !== invite?.room.code) shown.remove(); // It ended, or a newer one came.
  if (!invite || together?.code === invite.room.code || who !== profileId() || location.hash.startsWith("#/together/")) return;
  if ((tvMode && !$("#player").hidden) || document.querySelector("body > .ask, #intro:not([hidden]), #profiles:not([hidden])")) return; // Asked again soon.
  const { room } = invite;
  const box = document.createElement("div");
  box.className = "ask together-ask";
  box.dataset.code = room.code;
  box.innerHTML = `<div class="ask-card" role="alertdialog" aria-modal="true" aria-labelledby="inviteTitle">
    ${room.info.poster ? `<img src="${esc(room.info.poster)}" alt="" class="together-poster small">` : ""}
    <h3 id="inviteTitle">🍿 ${esc(invite.from)} מזמין/ה אותך לצפות ביחד</h3>
    <p><b>${esc(room.info.title || "")}</b>${room.info.subtitle ? `<br>${esc(String(room.info.subtitle))}` : ""}</p>
    <div class="ask-buttons"><button type="button" class="btn primary" data-join>▶ הצטרפות</button><button type="button" class="btn" data-ask="0">לא עכשיו</button></div></div>`;
  box.addEventListener("click", (e) => {
    if (e.target.closest("[data-join]")) {
      box.remove();
      joinTogether(room);
    } else if (e.target.closest('[data-ask="0"]')) {
      box.remove();
      api(`/api/together-invites/${room.code}`, { method: "DELETE" }).catch(() => {});
    }
  });
  document.body.append(box);
  box.querySelector("[data-join]").focus();
}
setInterval(() => checkTogetherInvite().catch(() => {}), 10000);
document.addEventListener("visibilitychange", () => !document.hidden && setTimeout(() => checkTogetherInvite().catch(() => {}), 500));

function showPill(room) {
  const pill = $("#togetherPill");
  const others = room.people.length;
  pill.hidden = false;
  pill.innerHTML = `<span>👥 ביחד · ${others > 1 ? esc(room.people.join(", ")) : "מחכים שיצטרפו…"}</span><i aria-hidden="true">✕</i>`;
}

function joinRoom(room) {
  together = { code: room.code, version: room.version };
  showPill(room);
  roomLoop(room.code);
}

function leaveRoom(say = true) {
  if (!together) return;
  const code = together.code;
  together = null;
  $("#togetherPill").hidden = true;
  fetch(`/api/together/${code}?client=${CLIENT}`, { method: "DELETE", headers: { "X-Profile": profileId() } }).catch(() => {});
  if (say) toast("יצאתם מהצפייה המשותפת");
}

async function roomLoop(code) {
  while (together && together.code === code) {
    let room;
    try {
      room = await api(`/api/together/${code}?client=${CLIENT}&since=${together.version}`);
    } catch (error) {
      if (error.message === "HTTP 404") {
        if (together?.code === code) {
          together = null;
          $("#togetherPill").hidden = true;
          toast("הצפייה המשותפת הסתיימה");
        }
        return;
      }
      await new Promise((r) => setTimeout(r, 2000));
      continue;
    }
    if (!together || together.code !== code) return;
    together.version = room.version;
    showPill(room);
    if (room.by !== CLIENT) applyRoom(room);
  }
}

function applyRoom(room) {
  const video = $("#video");
  applyingRemote = Date.now();
  if (!playing || playing.id !== room.id) {
    if (!describe(room.id).title) resumeIndex[room.id] = { ...room.info, id: room.id };
    applyingRemote = Date.now() + 8000; // While it loads, its own events are not news.
    resync = true;
    playVideo(room.id, room.position, room.playing);
    return;
  }
  if (Math.abs(video.currentTime - room.position) > 1.5 && isFinite(video.duration || NaN)) video.currentTime = room.position;
  if (room.playing && video.paused) video.play().catch(() => toast("לוחצים ▶ כדי להמשיך ביחד"));
  if (!room.playing && !video.paused) video.pause();
}

function tellRoom(extra = {}) {
  if (!together || !playing) return;
  const video = $("#video");
  api(`/api/together/${together.code}`, { method: "POST", body: JSON.stringify({
    client: CLIENT, id: playing.id, playing: !video.paused, position: video.currentTime, ...togetherInfo(), ...extra }) })
    .then((room) => (together && (together.version = Math.max(together.version, room.version))), () => {});
}

// What this device does reaches the others (not what it just did because of them).
for (const name of ["play", "pause", "seeked"]) {
  $("#video").addEventListener(name, () => {
    if (!together || Date.now() - applyingRemote < 1200) return;
    tellRoom();
  });
}
$("#playerTogether").onclick = () => startTogether();
$("#togetherPill").onclick = async (event) => {
  if (event.target.closest("i")) {
    if (await askConfirm("לצאת מהצפייה המשותפת?", "הסרטון ימשיך אצלך, בלי סנכרון.", "יציאה")) leaveRoom();
    return;
  }
  shareTogether();
};

// Someone opened a link to watch together: a tap to join (a phone starts a video only from a tap).
const ON_PHONE_BROWSER = APPLE_TOUCH || /Android/.test(navigator.userAgent);
async function showTogetherJoin(code) {
  let room;
  try {
    room = await api(`/api/together/${code}?since=0`);
  } catch {
    main.innerHTML = emptyHtml("tv", "הצפייה המשותפת כבר הסתיימה", "אפשר לבקש קישור חדש.", goTo("#/", "לדף הבית"));
    return;
  }
  const inBrowser = ON_PHONE_BROWSER && !STANDALONE, me = profiles.find((p) => p.id === profileId());
  main.innerHTML = `<div class="empty together-join">
    ${room.info.poster ? `<img src="${esc(room.info.poster)}" alt="" class="together-poster">` : ""}
    <h2>${esc(room.host || "")} מזמין/ה לצפות ביחד</h2>
    <p><b>${esc(room.info.title || "")}</b>${room.info.subtitle ? ` · ${esc(room.info.subtitle)}` : ""}</p>
    ${inBrowser ? `<button class="btn primary" id="togetherInApp">📲 להמשיך באפליקציה</button>
      <p class="small" id="togetherHow" aria-live="polite">${APPLE_TOUCH ? "קישור מוואטסאפ תמיד נפתח באייפון בדפדפן. " : ""}ההזמנה כבר מחכה באפליקציה, בפרופיל של <b>${esc(me?.name || "")}</b>.</p>` : ""}
    <button class="btn${inBrowser ? "" : " primary"}" id="joinTogether">▶ ${inBrowser ? "לצפות כאן, בדפדפן" : "הצטרפות"}</button>
    ${inBrowser && profiles.length > 1 ? `<button type="button" class="link-button" data-manage-profiles-open>זה לא ${esc(me?.name || "")}? החלפת פרופיל</button>` : ""}</div>`;
  if (inBrowser) {
    const invite = (quiet) => api(`/api/together/${code}/invite`, { method: "POST", body: JSON.stringify({ quiet }) });
    invite(true).catch(() => {});
    $("#togetherInApp").onclick = async () => {
      const button = $("#togetherInApp"), how = $("#togetherHow");
      button.disabled = true;
      const r = await invite(false).catch(() => null);
      button.disabled = false;
      how.innerHTML = !r ? "לא הצלחתי להעביר. נסו שוב." : `✓ עכשיו פותחים את <b>Shay's Time</b> מהאייקון במסך הבית${r.told === "phone" ? ", או לוחצים על ההתראה שהגיעה" : ""}. ההזמנה תקפוץ שם, ולוחצים "הצטרפות".`;
    };
    const change = document.querySelector("[data-manage-profiles-open]");
    if (change) change.onclick = () => {
      api(`/api/together-invites/${code}`, { method: "DELETE" }).catch(() => {});
      showProfiles();
    };
  }
  $("#joinTogether").onclick = () => {
    history.replaceState(null, "", "#/");
    joinTogether(room);
  };
}

/* ---------- routing ---------- */

let pendingOpen = null;
let routeSeq = 0, routeHash = "";

/* A page that could not load: say so, with a way to try again, instead of a page that hangs. */
function pageFailed(seq, error) {
  if (seq !== routeSeq || error?.message === "pin") return; // Moved on meanwhile, or the PIN screen is up.
  console.warn("page failed", error);
  painted = "";
  main.innerHTML = `<div class="empty page-failed"><h2>הדף לא נטען</h2>
    <p>${error instanceof TypeError || error?.name === "AbortError" ? "המק לא ענה בזמן. בדקו שהוא דלוק ומחובר." : "משהו השתבש בדרך."}</p>
    <button type="button" class="btn primary" data-retry-page>לנסות שוב</button></div>`;
}
document.addEventListener("click", (event) => {
  if (event.target.closest("[data-retry-page]")) {
    routeHash = "";
    route();
  }
});

// The tab of the page already open: back to its top, and loaded again (also after a failure).
document.addEventListener("click", (event) => {
  const a = event.target.closest(".tabs a");
  if (!a || a.getAttribute("href") !== (location.hash || "#/")) return;
  event.preventDefault();
  pager().scrollTo({ top: 0, behavior: "smooth" });
  if (main.querySelector(".page-failed, .spinner:only-child, .skeleton:only-child") || offlineMode) {
    routeHash = "";
    route();
  } else if (a.getAttribute("href") === "#/") showHome().catch((e) => pageFailed(routeSeq, e));
});

function route(event) {
  hideTitle();
  if (offlineMode && location.hash !== "#/downloads" && location.hash !== "#/" && location.hash !== "") {
    history.replaceState(null, "", "#/");
    toast("אין חיבור. אפשר לצפות בהורדות שבמכשיר");
  }
  if (offlineMode && (location.hash === "#/" || location.hash === "")) {
    document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === "#/"));
    moveTabMarker();
    return offlineHome();
  }
  const hash = location.hash;
  const seq = ++routeSeq;
  // Another page: the one before goes at once, so it never stays under the new tab while this loads.
  if ((hash || "#/") !== routeHash) {
    stopTrailer();
    tintPage(null);
    painted = "";
    main.innerHTML = `<div class="spinner"></div>`;
    pager().scrollTop = 0;
  }
  routeHash = hash || "#/";
  const failed = (error) => pageFailed(seq, error);
  if (hash !== "#/remote") stopRemote();
  findScreens();
  if (event) pagesVisited = Math.max(0, pagesVisited + 1);
  $("#backButton").hidden = !hash || hash === "#/";
  main.classList.remove("page-in");
  if (!repainting()) {
    void main.offsetWidth; // Restarts the page's entrance.
    main.classList.add("page-in");
  }
  moveTabMarker();
  markHome();
  document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === (hash || "#/") || (a.getAttribute("href") === "#/" && hash === "")));
  if (hash === "#/settings") showSettings().catch(failed);
  else if (hash === "#/invite") showInvite().catch(failed);
  else if (hash === "#/remote") showRemote().catch(failed);
  else if (hash === "#/mylist") showMyList().catch(failed);
  else if (hash === "#/series") showKind("series").catch(failed);
  else if (hash === "#/series/all") showAllOfKind("series").catch(failed);
  else if (hash === "#/movies/all") showAllOfKind("movie").catch(failed);
  else if (hash === "#/movies") showKind("movie").catch(failed);
  else if (hash === "#/shelves") showShelves().catch(failed);
  else if (hash === "#/channels") showChannels().catch(failed);
  else if (hash.startsWith("#/together/")) showTogetherJoin(hash.slice(11)).catch(failed);
  else if (hash.startsWith("#/ch/")) showChannel(decodeURIComponent(hash.slice(5))).catch(failed);
  else if (hash.startsWith("#/saga/")) showSaga(hash.slice(7)).catch(failed);
  else if (hash === "#/c/marvel-order") showMarvel().catch(failed);
  else if (hash.startsWith("#/t/")) {
    // From a notification: the home page with the show open on it.
    const key = decodeURIComponent(hash.slice(4));
    history.replaceState(null, "", "#/");
    showHome()
      .then(() => openTitle(key))
      .catch(failed);
  } else if (hash.startsWith("#/c/")) showShelf(decodeURIComponent(hash.slice(4))).catch(failed);
  else if (hash === "#/downloads") {
    main.innerHTML = `<div class="spinner"></div>`;
    $("#searchInput").value = "";
    phoneShape = "";
    if (ON_PHONE || offlineMode) renderDownloads();
    if (!offlineMode) refreshDownloads().catch(failed);
  } else if (hash.startsWith("#/search/")) {
    const open = pendingOpen;
    pendingOpen = null;
    showSearch(decodeURIComponent(hash.slice(9)), open).catch(failed);
  } else {
    // An address the app does not know: the home page, under its own address.
    if (hash && hash !== "#/") history.replaceState(null, "", "#/");
    routeHash = "#/";
    showHome().catch(failed);
  }
}

/* ---------- the phone as a remote ----------
   A TV with the app open (or a computer) is a "screen": it keeps asking the Mac what was pressed
   for it, and tells what it shows. Any phone can then move on it, type in its search, and play. */
const IS_SCREEN = TV_BROWSER.test(navigator.userAgent) || localStorage.getItem("tvMode") === "on" || !(APPLE_TOUCH || /Android/.test(navigator.userAgent) || matchMedia("(pointer: coarse)").matches);
const SCREEN_NAME = TV_BROWSER.test(navigator.userAgent) ? "טלוויזיה" : /Mac/.test(navigator.platform) ? "מק" : /Win/.test(navigator.platform) ? "מחשב" : "מסך";
const SCREEN_ID = `s${CLIENT}`;
let screens = [];
let remoteOn = null; // The screen this phone controls: { id, state, version }

function screenState() {
  const video = $("#video"), on = !$("#player").hidden && playing;
  return on
    ? { page: "player", playing: true, paused: video.paused, title: playing.title, subtitle: playing.subtitle, poster: playing.poster, key: playing.key, id: playing.id, next: playing.next,
        position: video.currentTime || 0, duration: isFinite(video.duration) ? video.duration : 0, volume: video.volume, muted: video.muted }
    : { page: $("#titleModal").hidden ? "browse" : "title", title: $("#titleModal").hidden ? "" : $("#titleName")?.innerText || $("#titleName img")?.alt || "" };
}
let showingTimer = null;
function tellShowing() {
  if (!IS_SCREEN) return;
  clearTimeout(showingTimer);
  showingTimer = setTimeout(() => {
    if (!document.hidden) api("/api/remote/showing", { method: "POST", body: JSON.stringify({ client: SCREEN_ID, name: SCREEN_NAME, state: screenState() }) }).catch(() => {});
  }, 200);
}
async function beScreen() {
  let after = -1;
  for (;;) {
    if (document.hidden || offlineMode) {
      await new Promise((r) => setTimeout(r, 1500));
      continue;
    }
    try {
      const answer = await api(`/api/remote/next?client=${SCREEN_ID}&name=${encodeURIComponent(SCREEN_NAME)}&after=${after}`);
      if (after < 0) tellShowing();
      after = answer.last;
      for (const press of answer.presses) await pressed(press.do, press.value).catch(() => {});
    } catch {
      await new Promise((r) => setTimeout(r, 5000)); // The Mac is away, or asks for a code.
    }
  }
}
let tvByRemote = false;
async function pressed(what, value) {
  const video = $("#video"), inPlayer = !$("#player").hidden;
  const key = (name) => (document.activeElement || document.body).dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }));
  if (["up", "down", "left", "right", "ok"].includes(what) && !tvMode) {
    tvByRemote = true; // The big look with the frame, until the mouse is used again.
    setTvMode(true);
    await new Promise((r) => setTimeout(r, 60));
    if (!inPlayer) return tvFocusFirst();
  }
  const arrows = { up: "ArrowUp", down: "ArrowDown", left: "ArrowLeft", right: "ArrowRight" };
  if (arrows[what]) {
    // A press leaves a text box; inside it the arrows would only move between the letters.
    if (document.activeElement?.matches("input:not([type=range]):not([type=checkbox])")) document.activeElement.blur();
    key(arrows[what]);
  } else if (what === "ok") {
    const el = document.activeElement;
    if (inPlayer && !el?.closest?.("#player button")) togglePlay();
    else if (el && el !== document.body) el.click();
    else tvFocusFirst();
  } else if (what === "back") {
    const question = document.querySelector('.ask [data-ask="0"]');
    if (question) question.click();
    else if ($("#tonight")) closeTonight();
    else tvBack();
  } else if (what === "home") {
    if (inPlayer) closePlayer();
    if (!$("#titleModal").hidden) closeTitle();
    setTimeout(() => (location.hash = "#/"), 60);
  } else if (what === "toggle") inPlayer && togglePlay();
  else if (what === "skip") inPlayer && skip(Number(value) || 10);
  else if (what === "seek") { if (inPlayer && isFinite(video.duration)) video.currentTime = Math.max(0, Math.min(video.duration - 1, Number(value) || 0)); }
  else if (what === "volume") { video.muted = false; video.volume = Math.max(0, Math.min(1, Number(value) || 0)); }
  else if (what === "mute") video.muted = !video.muted;
  else if (what === "next") playing?.next && playVideo(playing.next);
  else if (what === "stop") inPlayer && closePlayer();
  else if (what === "search") {
    if (inPlayer) closePlayer();
    $("#searchInput").value = value;
    setTimeout(() => (location.hash = `#/search/${encodeURIComponent(value)}`), 60);
  } else if (what === "open" || what === "play") {
    $("#profiles").hidden = true;
    if (inPlayer) closePlayer();
    await new Promise((r) => setTimeout(r, 80));
    const t = await fullTitle(value.key);
    if (!t) return toast("הכותר לא נמצא במסך הזה");
    if (what === "open") await openTitle(t.key);
    else {
      playVideo(value.id || resumePoint(t).id);
      // A browser may refuse sound before anyone touched the computer: it plays, muted, and says so.
      video.play().catch((error) => {
        if (error.name !== "NotAllowedError") return;
        video.muted = true;
        video.play().catch(() => {});
        toast("הדפדפן השתיק את הסרט. לחצו על 🔇 בשלט, או פעם אחת על המסך");
      });
    }
  }
  tellShowing();
}
if (IS_SCREEN) {
  setTimeout(beScreen, 2500);
  for (const name of ["play", "pause", "seeked", "loadedmetadata", "volumechange", "emptied"]) $("#video").addEventListener(name, tellShowing);
  new MutationObserver(tellShowing).observe($("#player"), { attributes: true, attributeFilter: ["hidden"] });
  new MutationObserver(tellShowing).observe($("#titleModal"), { attributes: true, attributeFilter: ["hidden"] });
  window.addEventListener("pagehide", () => navigator.sendBeacon?.(`/api/remote/leave?client=${SCREEN_ID}`));
  document.addEventListener("mousemove", (e) => {
    if (!tvByRemote || Math.abs(e.movementX) + Math.abs(e.movementY) < 6) return;
    tvByRemote = false;
    setTvMode(false);
  });
}

/* On the phone: which screens are open now. */
let screensAt = 0;
async function findScreens(now = false) {
  if (IS_SCREEN || offlineMode || (!now && Date.now() - screensAt < 15000)) return screens;
  screensAt = Date.now();
  screens = (await api("/api/remote/screens").catch(() => ({ screens: [] }))).screens;
  $("#remoteButton").hidden = !screens.length;
  return screens;
}
document.addEventListener("visibilitychange", () => !document.hidden && findScreens());
document.addEventListener("click", async (e) => {
  const b = e.target.closest?.("[data-to-screen]");
  if (!b || !screens.length) return;
  const sent = await press("play", { key: b.dataset.toScreen }, screens[0].id);
  if (!sent) return;
  closeTitle();
  setTimeout(() => (location.hash = "#/remote"), 80);
});
async function press(what, value, screen = remoteOn?.id) {
  navigator.vibrate?.(8);
  try {
    await api("/api/remote/press", { method: "POST", body: JSON.stringify({ screen, do: what, value }) });
    return true;
  } catch {
    toast("המסך כבר לא פתוח");
    findScreens(true).then(() => location.hash === "#/remote" && showRemote());
    return false;
  }
}
function stopRemote() {
  clearInterval(remoteOn?.clock);
  remoteOn = null;
}
async function showRemote() {
  document.title = "שלט · Shay's Time";
  const wanted = remoteOn?.id;
  stopRemote();
  await findScreens(true);
  if (location.hash !== "#/remote") return;
  if (IS_SCREEN || !screens.length) {
    main.innerHTML = emptyHtml("tv", IS_SCREEN ? "המסך הזה מוכן לשלט" : "אין מסך פתוח כרגע",
      IS_SCREEN ? "פותחים את האפליקציה בטלפון, ובראש העמוד יופיע כפתור שלט." : "פותחים את Shay's Time בטלוויזיה או במחשב שמחובר אליה, והשלט יופיע כאן.<br>עם אפל TV מנגנים ב-AirPlay, ואז הטלפון הוא השלט מתוך הנגן.",
      IS_SCREEN ? "" : `<button type="button" class="btn primary" id="remoteAgain">לבדוק שוב</button>`);
    if ($("#remoteAgain")) $("#remoteAgain").onclick = () => showRemote();
    return;
  }
  const screen = screens.find((s) => s.id === wanted) || screens[0];
  const me = (remoteOn = { ...screen, at: Date.now() });
  const icon = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="${d}"/></svg>`;
  main.innerHTML = `<section class="section page remote">
    ${screens.length > 1 ? `<select id="remoteScreen" aria-label="איזה מסך">${screens.map((s, i) => `<option value="${esc(s.id)}"${s.id === me.id ? " selected" : ""}>${esc(s.name)}${screens.filter((x) => x.name === s.name).length > 1 ? ` ${i + 1}` : ""}</option>`).join("")}</select>` : `<p class="remote-name">מחובר ל${esc(me.name)}</p>`}
    <div class="remote-now" id="remoteNow"></div>
    <div class="pad-line"><button type="button" class="p-round" data-press="home" aria-label="דף הבית">${icon("M4 10.7 12 4l8 6.7V20H4z")}</button><div class="pad" dir="ltr">
      <button type="button" class="pad-up" data-press="up" aria-label="למעלה">${icon("m6 15 6-6 6 6")}</button>
      <button type="button" class="pad-left" data-press="left" aria-label="שמאלה">${icon("m15 6-6 6 6 6")}</button>
      <button type="button" class="pad-ok" data-press="ok">OK</button>
      <button type="button" class="pad-right" data-press="right" aria-label="ימינה">${icon("m9 6 6 6-6 6")}</button>
      <button type="button" class="pad-down" data-press="down" aria-label="למטה">${icon("m6 9 6 6 6-6")}</button>
    </div><button type="button" class="p-round" data-press="back" aria-label="חזרה">${icon("M9 7 4 12l5 5M4 12h11a5 5 0 0 1 0 10h-2")}</button></div>
    <form class="remote-search" id="remoteSearch"><input type="search" placeholder="לחפש במסך…" enterkeyhint="search" autocomplete="off" aria-label="חיפוש במסך"><button class="btn primary" type="submit">חיפוש</button></form>
  </section>`;
  if ($("#remoteScreen")) $("#remoteScreen").onchange = (e) => { remoteOn.id = e.target.value; showRemote(); };
  $("#remoteSearch").onsubmit = (e) => {
    e.preventDefault();
    const text = e.target.querySelector("input").value.trim();
    if (text) press("search", text);
    e.target.querySelector("input").blur();
  };
  // Holding an arrow keeps moving.
  main.querySelectorAll(".pad [data-press]").forEach((b) => {
    let hold = null;
    const stop = () => { clearInterval(hold); hold = null; };
    b.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      press(b.dataset.press);
      if (b.dataset.press === "ok") return;
      stop();
      const from = Date.now();
      hold = setInterval(() => (remoteOn === me ? Date.now() - from > 420 && press(b.dataset.press) : stop()), 190);
    });
    for (const name of ["pointerup", "pointercancel", "pointerleave"]) b.addEventListener(name, stop);
    b.addEventListener("click", (e) => e.detail === 0 && press(b.dataset.press)); // From a keyboard or VoiceOver.
  });
  paintRemote();
  me.clock = setInterval(() => remoteOn === me && paintClock(), 1000);
  while (remoteOn === me) {
    try {
      const view = await api(`/api/remote/watch?screen=${encodeURIComponent(me.id)}&since=${me.version}`);
      if (remoteOn !== me) return;
      Object.assign(me, view, { at: Date.now() });
      paintRemote();
    } catch (error) {
      if (remoteOn !== me) return;
      if (error.message === "HTTP 404") return showRemote();
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
}
const remoteAt = () => Math.min(remoteOn.state.duration || 0, (remoteOn.state.position || 0) + (remoteOn.state.paused ? 0 : (Date.now() - remoteOn.at) / 1000));
function paintClock() {
  const bar = $("#remoteSeek");
  if (!bar || bar.dataset.held) return;
  bar.value = remoteAt();
  bar.style.setProperty("--at", `${(remoteAt() / (remoteOn.state.duration || 1)) * 100}%`);
  $("#remoteTime").textContent = clock(remoteAt());
}
function paintRemote() {
  const s = remoteOn.state, box = $("#remoteNow");
  if (!box || $("#remoteSeek")?.dataset.held) return;
  if (!s.playing) return (box.innerHTML = `<p class="small">${s.title ? `פתוח עכשיו: <b>${esc(s.title)}</b>` : "החיצים זזים על המסך, OK בוחר."}</p>`);
  box.innerHTML = `<div class="remote-what">${s.poster ? `<img src="${esc(s.poster)}" alt="">` : ""}<div><b>${esc(s.title || "")}</b>${s.subtitle ? `<small>${esc(s.subtitle)}</small>` : ""}</div></div>
    <div class="remote-seek" dir="ltr"><span id="remoteTime"></span><input type="range" id="remoteSeek" min="0" max="${s.duration || 1}" step="1" aria-label="מיקום"><span>${clock(s.duration || 0)}</span></div>
    <div class="remote-keys" dir="ltr"><button type="button" class="p-round" data-press="skip" data-value="-10" aria-label="10 שניות אחורה">−10</button>
      <button type="button" class="p-round big" data-press="toggle" aria-label="${s.paused ? "נגן" : "עצור"}">${s.paused ? ICONS.play : '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M7 5h4v14H7zm6 0h4v14h-4z"/></svg>'}</button>
      <button type="button" class="p-round" data-press="skip" data-value="10" aria-label="10 שניות קדימה">+10</button></div>
    <div class="remote-row"><button type="button" class="btn" data-press="mute" aria-label="השתקה">${s.muted ? "🔇" : "🔊"}</button>
      <button type="button" class="btn" data-press="volume" data-value="${Math.max(0, (s.volume ?? 1) - 0.1).toFixed(2)}" aria-label="להחליש">−</button>
      <button type="button" class="btn" data-press="volume" data-value="${Math.min(1, (s.volume ?? 1) + 0.1).toFixed(2)}" aria-label="להגביר">＋</button>
      ${s.next ? `<button type="button" class="btn" data-press="next">הפרק הבא</button>` : ""}</div>`;
  const bar = $("#remoteSeek");
  bar.oninput = () => { bar.dataset.held = 1; $("#remoteTime").textContent = clock(Number(bar.value)); bar.style.setProperty("--at", `${(bar.value / bar.max) * 100}%`); };
  bar.onchange = () => { delete bar.dataset.held; Object.assign(remoteOn.state, { position: Number(bar.value) }); remoteOn.at = Date.now(); press("seek", Number(bar.value)); };
  paintClock();
}
document.addEventListener("click", (e) => {
  const b = e.target.closest?.(".remote [data-press]");
  if (b && !b.closest(".pad") && remoteOn) press(b.dataset.press, b.dataset.value === undefined ? undefined : Number(b.dataset.value));
});

/* ---------- the family's Telegram bot ---------- */
async function loadBot() {
  const st = await api("/api/mybot"), card = $("#botCard"), setup = $("#botSetup");
  if (!card) return;
  const problems = { token: "⚠ הטוקן בוטל. מדביקים טוקן חדש.", elsewhere: "⚠ הבוט מופעל גם במקום אחר.", network: "⚠ אין כרגע חיבור לטלגרם. מנסה שוב לבד." };
  const form = `<ol>
      <li>פותחים בטלגרם את <a href="https://t.me/BotFather" target="_blank" rel="noopener"><u>BotFather</u></a> ושולחים לו <b dir="ltr">/newbot</b>.</li>
      <li>בוחרים שם, ואז שם משתמש באנגלית שנגמר ב-<b dir="ltr">bot</b>.</li>
      <li>מעתיקים את הטוקן שהוא שולח, ומדביקים אותו כאן. רק כאן: הוא נשמר במק ולא מוצג שוב.</li></ol>
    <form id="botForm" class="tmdb-form"><input id="botToken" type="password" dir="ltr" autocomplete="off" spellcheck="false" placeholder="הטוקן מ-BotFather" aria-label="הטוקן של הבוט"><button class="btn primary" type="submit">חיבור</button></form><p class="small" id="botNote"></p>`;
  card.hidden = !st.on;
  card.innerHTML = !st.on ? "" : `<h3>🤖 הבוט בטלגרם ${st.linked ? `<span class="ok-mark">✓ מחובר</span>` : ""}</h3>
    <p class="small">שולחים לבוט בטלגרם שם של סרט או סדרה, והוא נכנס לרשימה שלכם. אם הוא עוד לא כאן, הבוט מודיע כשהוא מגיע.</p>
    <div class="row-buttons">${st.linked
      ? `<a class="btn primary" href="https://t.me/${esc(st.username)}" target="_blank" rel="noopener">לפתוח את הבוט</a><button type="button" class="btn" id="botUnlink">ניתוק הפרופיל שלי</button>`
      : `<button type="button" class="btn primary" id="botLink">חיבור הטלגרם שלי</button>`}</div><div id="botGo"></div>`;
  if (setup) setup.innerHTML = `<h3>🤖 הבוט המשפחתי ${st.on ? `<span class="ok-mark">✓ <bdi dir="ltr">@${esc(st.username)}</bdi></span>` : ""}</h3>
    ${problems[st.problem] ? `<p class="small">${problems[st.problem]}</p>` : ""}
    ${!st.may_change ? `<p class="small">את הבוט מחברים ומסירים מהמק עצמו, מהכתובת המאובטחת, או אחרי נעילה בקוד.</p>`
      : st.on ? `<p class="small">כל אחד מחבר אליו את הטלגרם שלו בהגדרות.</p><button type="button" class="btn" id="botForget">הסרת הבוט</button>` : form}`;
  const failed = () => toast("לא עבר. נסו שוב.");
  if ($("#botForm")) $("#botForm").onsubmit = async (e) => {
    e.preventDefault();
    $("#botNote").textContent = "בודק מול טלגרם…";
    const r = await fetch("/api/mybot", { method: "POST", headers: { "Content-Type": "application/json", "X-Profile": profileId() }, body: JSON.stringify({ token: $("#botToken").value }) }).catch(() => null);
    if (r?.ok) return toast("הבוט מחובר ✓"), loadBot();
    const why = (await r?.json().catch(() => null))?.error;
    $("#botNote").textContent = why === "format" ? "זה לא נראה כמו טוקן. מעתיקים את השורה הארוכה עם הנקודתיים." : why === "token" ? "טלגרם לא מכיר את הטוקן הזה." : "לא הצלחתי להגיע לטלגרם. נסו שוב.";
  };
  if ($("#botLink")) $("#botLink").onclick = async () => {
    try {
      const { url } = await api("/api/mybot/link", { method: "POST" });
      // A link to tap: the iPhone blocks a page that opens by itself after waiting.
      $("#botGo").innerHTML = `<p><a class="btn primary" href="${esc(url)}" target="_blank" rel="noopener">פתיחה בטלגרם ›</a></p><p class="small">שם לוחצים Start. הקישור טוב לרבע שעה, ורק לפרופיל הזה.</p>`;
    } catch { failed(); }
  };
  if ($("#botUnlink")) $("#botUnlink").onclick = () => api("/api/mybot/link", { method: "DELETE" }).then(loadBot, failed);
  if ($("#botForget")) $("#botForget").onclick = async () => {
    if (await askConfirm("להסיר את הבוט?", "כל מי שמחובר אליו יתנתק. הרשימות נשארות.", "הסרה", true)) api("/api/mybot", { method: "DELETE" }).then(loadBot, failed);
  };
}

/* A new version: one that waits until nobody watches is told once; one that the Mac installed while
   the app stayed open loads by itself on coming back to the app, and asks when it is in use. */
let updateLater = 0;
const updateBusy = () => !$("#player").hidden || together || Object.keys(phoneJobs).length > 0 || !!document.querySelector("body > .ask, #profiles:not([hidden]), #intro:not([hidden])")
  || !!document.activeElement?.matches("input, textarea, select");
async function checkUpdate(back = false) {
  if (document.hidden || offlineMode || !webVersion) return;
  const config = await api("/api/config").catch(() => null);
  if (!config?.version || document.hidden || updateBusy()) return;
  if (config.version !== webVersion) {
    if (back) return location.reload(); // What is new pops up after it.
    if (updateLater !== config.version) await offerUpdate(config.version);
  } else if (config.update && localStorage.getItem("updateTold") !== config.update) {
    localStorage.setItem("updateTold", config.update);
    toast("✨ יש עדכון. הוא יותקן לבד כשיסיימו לצפות, ואפשר להמשיך כרגיל", "info", { label: "הבנתי", run() {} });
  }
}
async function offerUpdate(version) {
  await new Promise((done) => {
    const script = document.createElement("script");
    script.src = `/updates.js?v=${version}`;
    script.onload = script.onerror = done;
    document.head.append(script);
  });
  if (updateBusy()) return;
  const all = window.UPDATES || [], seenId = localStorage.getItem("seenUpdate") || "";
  const fresh = all.filter((u) => u.id > seenId).slice(0, 3);
  const box = document.createElement("div");
  box.className = "ask";
  box.innerHTML = `<div class="ask-card update-card" role="dialog" aria-modal="true" aria-labelledby="newTitle">
    <div class="update-badge">✨ יש עדכון</div><h3 id="newTitle">${esc(fresh[0]?.title || "גרסה חדשה מוכנה")}</h3>
    ${fresh.length ? `<div class="update-body">${fresh.map(updateHtml).join("<hr>")}</div>` : ""}
    <div class="ask-buttons"><button type="button" class="btn primary" data-reload>לעדכן עכשיו</button><button type="button" class="btn" data-ask="0">אחר כך</button></div></div>`;
  box.addEventListener("click", (e) => {
    if (e.target.closest("[data-reload]")) {
      if (all[0]) localStorage.setItem("seenUpdate", all[0].id); // Read here already.
      location.reload();
    } else if (e.target === box || e.target.closest('[data-ask="0"]')) {
      updateLater = version;
      box.remove();
    }
  });
  document.body.append(box);
}
setInterval(() => checkUpdate().catch(() => {}), 60000);
document.addEventListener("visibilitychange", () => checkUpdate(true).catch(() => {}));

/* The opening: pyjama stripes, the bow tie flies together, the name comes out of the knot,
   then everything zooms past. Once per opening of the app; a tap skips it. */
function playIntro() {
  const intro = $("#intro");
  if (!intro) return;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduced || sessionStorage.getItem("introShown") || prefs.intro === false) return intro.remove();
  sessionStorage.setItem("introShown", "1");
  intro.hidden = false;
  const done = () => intro.isConnected && intro.remove();
  intro.addEventListener("click", done);
  intro.addEventListener("animationend", (event) => event.animationName === "intro-out" && done());
  setTimeout(done, 6000); // Whatever happens, never in the way for long.
}
playIntro();

async function start() {
  try {
    const config = await api("/api/config");
    token = config.token || "";
    homeAddress = config.home || null;
    webVersion = webVersion || config.version || 0;
    profiles = (await api("/api/profiles")).profiles;
    if (!profiles.some((p) => p.id === profileId())) {
      renderProfileButton();
      showProfiles();
      return; // Starts once a profile is chosen.
    }
    renderProfileButton();
    const home = await api("/api/home");
    setMyList(home.mylist);
    applyPrefs(home.prefs);
    seen = home.seen || {};
    wantedList = home.wanted || [];
    ownerAccess = home.owner || "";
    refreshDownloads().catch(() => {});
    phoneUpdated();
    phoneNext();
    setTimeout(() => autoDownloadNext(), 5000);
    keepPushOn().catch(() => {});
    sentChecked = 0;
    setTimeout(() => checkTogetherInvite().catch(() => {}).then(() => showSent()).catch(() => {}), 1000);
  } catch (error) {
    // No answer from the Mac at all (not an error it sent): show what is on this phone.
    if (error instanceof TypeError) enterOffline();
    return;
  }
  route();
}

window.addEventListener("hashchange", route);
start();
$("#errClose").onclick = () => ($("#playerError").hidden = true);

/* The search box winks: a new line every few seconds while it is empty and not in use. */
const WINKS = [
  "מה רואים הערב?",
  "רק עוד פרק אחד…",
  "הפופקורן מוכן 🍿",
  "לא חייבים לאיית נכון 😉",
  "עניבה? פיג׳מה? מה רואים?",
  "סדרה, סרט, משהו טוב…",
];
let winkIndex = 0;
setInterval(() => {
  const input = $("#searchInput");
  if (input.value || document.activeElement === input || document.hidden) return;
  winkIndex = (winkIndex + 1) % WINKS.length;
  input.classList.add("wink-out");
  setTimeout(() => {
    input.placeholder = WINKS[winkIndex];
    input.classList.remove("wink-out");
  }, 250);
}, 5000);

/* ---------- the big screen: TV mode and a remote control ----------
   On a smart TV (or with ?tv=1, or the switch in Settings) everything is larger, and the arrows
   move a golden frame between whatever is on screen, by where things are. OK opens, Back goes back. */
let tvMode = false;
function setTvMode(on) {
  tvMode = !!on;
  document.body.classList.toggle("tv", tvMode);
  if (tvMode && !document.activeElement?.closest?.("#main, header, .modal, .profiles")) setTimeout(() => tvFocusFirst(), 300);
}
(() => {
  const asked = new URLSearchParams(location.search).get("tv");
  if (asked === "1" || asked === "0") localStorage.setItem("tvMode", asked === "1" ? "on" : "off");
  const saved = localStorage.getItem("tvMode");
  setTvMode(saved === "on" || (saved !== "off" && TV_BROWSER.test(navigator.userAgent)));
})();

const TV_TARGETS = "a[href], button:not([disabled]), input:not([type=hidden]), select, [data-open], [data-play], [tabindex]:not([tabindex='-1'])";
function tvLayer() {
  if (!$("#player").hidden) return $("#player");
  const question = document.querySelector("body > .ask:not(.going)");
  if (question) return question;
  if ($("#tonight") && $("#titleModal").hidden) return $("#tonight");
  for (const id of ["#pinModal", "#qualityModal", "#titleModal", "#profiles"]) {
    const el = $(id);
    if (el && !el.hidden) return el;
  }
  return document.body;
}
function tvCandidates() {
  const layer = tvLayer();
  return [...layer.querySelectorAll(TV_TARGETS)].filter((el) => {
    // Section titles ("my list ›") are not stops on a TV: the frame goes from row to row.
    if (el.closest("[hidden], .card-actions, .suggest, #main .section h2") || el.matches(".skip-link")) return false;
    if (layer === document.body && el.closest(".modal, .player, .profiles")) return false;
    const r = el.getBoundingClientRect();
    return r.width > 4 && r.height > 4 && getComputedStyle(el).visibility !== "hidden";
  });
}
function tvFocus(el) {
  if (!el) return;
  if (!el.matches("a[href], button, input, select, textarea, [tabindex]")) el.tabIndex = -1;
  el.focus({ preventScroll: true });
  el.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" });
  // Rows scroll sideways on their own; the page keeps the frame away from the very edges.
  const r = el.getBoundingClientRect();
  const layer = tvLayer();
  const scroller = layer === document.body ? pager() : layer;
  if (r.top < 110) scroller.scrollBy({ top: r.top - 140, behavior: "smooth" });
  else if (r.bottom > innerHeight - 40) scroller.scrollBy({ top: r.bottom - innerHeight + 80, behavior: "smooth" });
}
function tvFocusFirst() {
  if (!$("#player").hidden) return document.activeElement?.blur(); // OK plays and pauses; up brings the buttons.
  const list = tvCandidates();
  tvFocus(list.find((el) => el.closest("#main .card, .modal [data-play-title], .profiles [data-profile]")) || list.find((el) => el.closest("#main")) || list[0]);
}
function tvMove(direction) {
  const from = document.activeElement;
  const list = tvCandidates();
  if (!from || from === document.body || !list.includes(from)) return tvFocusFirst();
  const a = from.getBoundingClientRect();
  const ax = a.left + a.width / 2, ay = a.top + a.height / 2;
  let best = null, bestScore = Infinity;
  for (const el of list) {
    if (el === from || from.contains(el) || el.contains(from)) continue;
    const b = el.getBoundingClientRect();
    const bx = b.left + b.width / 2, by = b.top + b.height / 2;
    const dx = bx - ax, dy = by - ay;
    let main, side;
    if (direction === "left") { if (b.right > a.left + 2 && dx >= -4) continue; main = -dx; side = Math.abs(dy); }
    else if (direction === "right") { if (b.left < a.right - 2 && dx <= 4) continue; main = dx; side = Math.abs(dy); }
    else if (direction === "up") { if (b.bottom > a.top + 2 && dy >= -4) continue; main = -dy; side = Math.abs(dx); }
    else { if (b.top < a.bottom - 2 && dy <= 4) continue; main = dy; side = Math.abs(dx); }
    // In a row, stay in the row; between rows, prefer what is straight above or below.
    const overlap = direction === "left" || direction === "right"
      ? Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)
      : Math.min(a.right, b.right) - Math.max(a.left, b.left);
    if ((direction === "left" || direction === "right") && overlap <= Math.min(a.height, b.height) * 0.3) continue; // Sideways stays on its line.
    const score = main + side * (overlap > 0 ? 0.3 : 3);
    if (score < bestScore) { bestScore = score; best = el; }
  }
  if (best) tvFocus(best);
}
function tvBack() {
  if ($(".order-ask")) return $(".order-ask").remove();
  if (!$("#player").hidden) return closePlayer();
  if (!$("#qualityModal").hidden) return $("#qualityModal [data-close], #qualityModal .close")?.click();
  if (!$("#titleModal").hidden) return closeTitle();
  if ($("#tonight")) return closeTonight();
  if (location.hash && location.hash !== "#/") history.back();
}
const TV_KEYS = { 37: "ArrowLeft", 38: "ArrowUp", 39: "ArrowRight", 40: "ArrowDown", 13: "Enter", 461: "Back", 10009: "Back", 8: "Back", 27: "Back",
  179: "MediaPlayPause", 415: "MediaPlay", 19: "MediaPause", 417: "MediaFastForward", 412: "MediaRewind", 413: "MediaStop" };
document.addEventListener("keydown", (e) => {
  if (!tvMode) return;
  let key = TV_KEYS[e.keyCode] || e.key;
  if (["Escape", "Backspace", "GoBack", "BrowserBack", "XF86Back"].includes(e.key)) key = "Back";
  const typing = e.target.closest?.("input:not([type=range]):not([type=checkbox]), textarea, select");
  const inPlayer = !$("#player").hidden;
  if (key.startsWith("Media")) {
    if (!inPlayer) return;
    e.preventDefault();
    if (key === "MediaFastForward") skip(10);
    else if (key === "MediaRewind") skip(-10);
    else if (key === "MediaStop") closePlayer();
    else if (key === "MediaPlay") $("#video").play();
    else if (key === "MediaPause") $("#video").pause();
    else togglePlay();
    return;
  }
  if (key === "Back") {
    if (typing && e.key === "Backspace" && e.target.value) return; // Deleting a letter.
    e.preventDefault();
    e.stopImmediatePropagation();
    if (typing) return e.target.blur();
    return tvBack();
  }
  if (inPlayer) {
    // Left and right jump (handled by the player); up and down bring the buttons; OK plays or pauses.
    const onButton = document.activeElement?.closest?.("#player button, #player input");
    if (key === "ArrowUp" || key === "ArrowDown") {
      e.preventDefault();
      idle();
      if ($("#player").classList.contains("idle") || !onButton) return tvFocus($("#playerPlay"));
      return tvMove(key === "ArrowUp" ? "up" : "down");
    }
    if (onButton && (key === "ArrowLeft" || key === "ArrowRight")) {
      e.preventDefault();
      e.stopImmediatePropagation();
      idle();
      return tvMove(key === "ArrowLeft" ? "left" : "right");
    }
    if (onButton && $("#player").classList.contains("idle") && key === "Enter") {
      e.preventDefault();
      e.stopImmediatePropagation();
      document.activeElement.blur();
      return togglePlay();
    }
    if (key === "Enter" && !onButton) {
      e.preventDefault();
      togglePlay();
    }
    return;
  }
  if (typing && (key === "ArrowLeft" || key === "ArrowRight")) return; // Moving inside the text.
  const direction = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" }[key];
  if (direction) {
    e.preventDefault();
    tvMove(direction);
  } else if (key === "Enter" && !typing && document.activeElement && !document.activeElement.matches("a, button, input, select")) {
    e.preventDefault();
    document.activeElement.click();
  }
}, true);
// A new page or an opened title: the frame lands on something at once.
new MutationObserver(() => {
  if (!tvMode) return;
  clearTimeout(tvFocusFirst.timer);
  tvFocusFirst.timer = setTimeout(() => {
    const now = document.activeElement;
    if (!$("#player").hidden && !now?.closest?.("#player")) return;
    if (!now || now === document.body || !tvCandidates().includes(now)) tvFocusFirst();
  }, 250);
}).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
