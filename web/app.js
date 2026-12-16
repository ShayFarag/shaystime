"use strict";

const $ = (sel) => document.querySelector(sel);
const main = $("#main");
let token = "";
let current = { query: "", titles: [] };
let playing = null; // { id, title, subtitle, poster, query, next }

/* ---------- helpers ---------- */

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), "X-Profile": profileId() },
    credentials: "same-origin",
  });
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

function profileId() {
  return localStorage.getItem("profile") || "";
}

// A short message floating in glass under the top bar: a red mark for what went wrong (said
// outright, or recognized by its words), a check for what was done.
const TOAST_FAILED = /^לא |לא הצלח|לא עבר|לא נשמר|נסו שוב|לא תקינ|לא מתאחד|רק של|לא נמצא|נכשל|שגיאה/;
function toast(text, kind) {
  const el = $("#toast");
  const failed = kind ? kind === "error" : TOAST_FAILED.test(text);
  const done = !failed && /✓/.test(text);
  el.className = `toast${failed ? " error" : done ? " done" : ""}`;
  el.innerHTML = `${failed ? '<span class="toast-icon">!</span>' : done ? '<span class="toast-icon">✓</span>' : ""}<span>${esc(text.replace(/\s*✓\s*$/, ""))}</span>`;
  el.hidden = false;
  el.style.animation = "none";
  void el.offsetWidth; // Start the entrance again for a message right after another.
  el.style.animation = "";
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.hidden = true), failed ? 4200 : 2600);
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

function cardHtml({ poster, title, sub, badge, progress, wide, attrs, actions }) {
  // Without a picture the title is drawn large in the middle, so the bottom label only adds the subtitle.
  const img = poster
    ? `<img src="${esc(poster)}" alt="" loading="lazy" onerror="this.parentNode.querySelector('.label span')?.remove();this.remove()">`
    : "";
  return `<button class="card${wide ? " wide" : ""}" ${attrs}>
    <div class="fallback">${esc(title)}</div>${img}
    ${badge ? `<span class="badge">${esc(badge)}</span>` : ""}
    <div class="label">${poster ? `<span>${esc(title)}</span>` : ""}${sub ? `<small>${esc(sub)}</small>` : ""}</div>
    ${progress ? `<div class="progress"><span style="width:${Math.min(100, progress * 100).toFixed(1)}%"></span></div>` : ""}
    ${actions || ""}
  </button>`;
}

/* ---------- pages ---------- */

/* The big picture at the top, laid out like the Apple TV app: a label, the name, what kind
   of title it is, and a play button with a round "add to my list" next to it. */
function heroHtml(top) {
  const resume = top.seasons || top.versions ? resumePoint(top).label : "▶ נגן";
  const backdrop = top.meta?.backdrop || posterOf(top);
  const names = Object.fromEntries(shelfCache.map((x) => [x.id, x.name]));
  const kinds = [top.kind === "series" ? (kindName(top) === "תוכנית" ? "תוכנית טלוויזיה" : "סדרה") : "סרט"]
    .concat((top.tags || []).map((id) => names[id]).filter(Boolean).slice(0, 2));
  const fresh = typeof top.latest === "number" && Date.now() / 1000 - top.latest < 7 * 86400;
  const inList = myList.has(top.key);
  return `
    <section class="hero tv-hero" style="${backdrop ? `background-image:url('${esc(backdrop)}')` : ""}">
      <div class="tv-hero-text">
        <span class="tv-pill">${fresh ? "חדש" : esc(kindName(top))}</span>
        <h1><button type="button" class="tv-title" data-open="${esc(top.key)}">${esc(top.meta?.name || top.title)}</button></h1>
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

function titleCard(t) {
  const inList = myList.has(t.key);
  return cardHtml({
    actions: `<span class="card-actions"><span class="card-action${inList ? " on" : ""}" role="button" tabindex="0" data-mylist="${esc(t.key)}" title="${inList ? "הסר מהרשימה שלי" : "הוסף לרשימה שלי"}" aria-label="${inList ? "הסר מהרשימה שלי" : "הוסף לרשימה שלי"}">${inList ? "✓" : "＋"}</span></span>`,
    poster: posterOf(t),
    title: t.meta?.name || t.title,
    sub: t.kind === "series" ? `${t.count} פרקים` : t.year || t.meta?.year || "",
    badge: kindName(t),
    attrs: `data-open="${esc(t.key)}"`,
  });
}

/* A show on the list with a new episode. */
function newsCard(t, label) {
  return titleCard(t)
    .replace(/<span class="badge">[^<]*<\/span>/, `<span class="badge news">🔔 חדש</span>`)
    .replace(/<small>[^<]*<\/small>/, `<small>${esc(label)}</small>`);
}

/* A new episode on the home page, with "סבבה" to put the note away. */
function newsNoteCard(t, label) {
  return `<div class="news-item">${newsCard(t, label)}<button type="button" class="news-ok" data-news-ok="${esc(t.key)}">👍 סבבה</button></div>`;
}

/* A place in this week's top 10: the big number, then the poster. */
function topCard(t, n) {
  return `<div class="top-item"><span class="top-num" aria-hidden="true">${n}</span>${titleCard(t)}</div>`;
}

/* A title another profile recommended: who sent it, and ✕ to put it away. */
function inboxCard(t, from) {
  return titleCard(t)
    .replace(/<span class="badge">[^<]*<\/span>/, `<span class="badge from">💌 מ־${esc(from)}</span>`)
    .replace('<span class="card-actions">', `<span class="card-actions"><span class="card-action" role="button" tabindex="0" data-dismiss="${esc(t.key)}" title="הסר" aria-label="הסר את ההמלצה">✕</span>`);
}

/* The top of the home page: big pictures that take turns, with dots to pick one. */
function carouselHtml(list) {
  return `<div class="hero-carousel" data-at="0">${list
    .map((t, i) => heroHtml(t).replace('<section class="hero tv-hero"', `<section class="hero tv-hero${i === 0 ? " active" : ""}"`))
    .join("")}<div class="hero-dots">${list
    .map((_, i) => `<button type="button" class="hero-dot${i === 0 ? " active" : ""}" data-slide="${i}" aria-label="תמונה ${i + 1}"></button>`)
    .join("")}</div></div>`;
}

let carouselTimer = null;
let carouselAt = 0; // Kept when the home page is drawn again while the library is read.
function startCarousel() {
  clearInterval(carouselTimer);
  const box = main.querySelector(".hero-carousel");
  if (!box) return;
  const show = (n) => {
    const slides = box.querySelectorAll(".hero");
    const at = (n + slides.length) % slides.length;
    carouselAt = at;
    box.dataset.at = at;
    slides.forEach((s, i) => s.classList.toggle("active", i === at));
    box.querySelectorAll(".hero-dot").forEach((d, i) => d.classList.toggle("active", i === at));
  };
  if (carouselAt) show(carouselAt);
  const tick = () => box.isConnected ? !document.hidden && show(Number(box.dataset.at) + 1) : clearInterval(carouselTimer);
  carouselTimer = setInterval(tick, 7000);
  box.querySelector(".hero-dots").onclick = (event) => {
    const dot = event.target.closest("[data-slide]");
    if (!dot) return;
    show(Number(dot.dataset.slide));
    clearInterval(carouselTimer);
    carouselTimer = setInterval(tick, 9000);
  };
  // A swipe moves to the next or previous picture.
  let startX = null;
  box.addEventListener("touchstart", (e) => (startX = e.touches[0].clientX), { passive: true });
  box.addEventListener("touchend", (e) => {
    if (startX === null) return;
    const dx = e.changedTouches[0].clientX - startX;
    startX = null;
    if (Math.abs(dx) < 50) return;
    show(Number(box.dataset.at) + (dx < 0 ? -1 : 1)); // Right to left: swiping left goes back.
    clearInterval(carouselTimer);
    carouselTimer = setInterval(tick, 9000);
  });
}

let homeTimer = null;

async function showHome() {
  document.title = "Shay's Time";
  clearTimeout(homeTimer);
  if (!main.querySelector(".hero, .section")) main.innerHTML = `<div class="spinner"></div>`;
  const [home, shelf] = await Promise.all([api("/api/home"), api("/api/browse").catch(() => null)]);
  if (location.hash && location.hash !== "#/") return; // Moved to another page meanwhile.
  const browse = shelf || { titles: [], rows: [], hero: null, scanning: false };
  const byKey = Object.fromEntries(browse.titles.map((t) => [t.key, t]));
  current = { query: "", titles: browse.titles };
  setMyList(home.mylist);
  applyPrefs(home.prefs);
  seen = home.seen || {};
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
  if (heroes.length > 1) html += carouselHtml(heroes);
  else if (hero) html += heroHtml(hero);
  if (browse.scanning && browse.titles.length < 20) {
    const progress = browse.chats_total ? ` (${browse.chats_done} מתוך ${browse.chats_total} ערוצים וקבוצות)` : "";
    html += `<div class="scanning"><span class="dot"></span>מכינים את הספרייה מהערוצים שלך${progress}…</div>`;
  }
  if (home.continue.length) {
    html += `<section class="section"><h2>המשך צפייה</h2><div class="row wide">${home.continue
      .map((p) =>
        cardHtml({
          wide: true,
          poster: p.poster || `/thumb/${encodeURIComponent(p.id)}`,
          title: p.title,
          sub: p.subtitle,
          progress: p.duration ? p.position / p.duration : 0,
          badge: p.up_next ? "הפרק הבא" : "",
          attrs: `data-resume="${esc(p.id)}"`,
          actions: `<span class="card-actions">
            <span class="card-action" role="button" tabindex="0" data-watched="${esc(p.id)}" title="צפיתי" aria-label="סמן כנצפה">✓</span>
            <span class="card-action" role="button" tabindex="0" data-forget="${esc(p.id)}" title="הסר מהמשך צפייה" aria-label="הסר מהמשך צפייה">✕</span>
          </span>`,
        })
      )
      .join("")}</div></section>`;
  }
  if (ready.length) {
    html += `<section class="section"><h2><a href="#/downloads">ההורדות שלי ›</a></h2><div class="row wide">${ready
      .map((i) =>
        cardHtml({ wide: true, poster: downloadPicture(i), title: i.title, sub: i.subtitle, badge: i.where, attrs: `data-resume="${esc(i.id)}"` })
      )
      .join("")}</div></section>`;
  }
  if (home.mylist.length) {
    html += `<section class="section"><h2><a href="#/mylist">הרשימה שלי ›</a></h2><div class="row">${home.mylist
      .map((m) => listCard(m, byKey))
      .join("")}</div></section>`;
  }
  if (browse.shelves) shelfCache = browse.shelves;
  browse.rows.forEach((row, i) => {
    const titles = row.keys.map((k) => byKey[k]).filter(Boolean);
    const heading = row.more ? `<a href="${row.more}">${esc(row.name)} ›</a>` : esc(row.name);
    const cards = row.inbox
      ? titles.map((t) => inboxCard(t, row.from[t.key]))
      : row.news
        ? titles.map((t) => newsNoteCard(t, row.label[t.key]))
        : row.top
          ? titles.map((t, n) => topCard(t, n + 1))
          : titles.map(titleCard);
    if (titles.length) html += `<section class="section${row.inbox ? " inbox" : ""}${row.top ? " top10" : ""}"><h2>${heading}</h2><div class="row">${cards.join("")}</div></section>`;
  });
  if (!html.includes("<section")) {
    html += `<div class="empty welcome"><div class="brand-mark" aria-hidden="true"></div>
      <h2 class="wordmark" dir="ltr">SHAY’S TIME</h2>
      <div class="rule" aria-hidden="true"></div>
      <div class="tagline" dir="ltr">BLACK TIE · PYJAMAS WELCOME</div>
      <p>מה בא לכם לראות? כל הספרייה של שי מחכה כאן.</p></div>`;
  }
  main.innerHTML = html;
  startCarousel();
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
    poster: m.poster || (m.thumb_id ? `/thumb/${encodeURIComponent(m.thumb_id)}` : null),
    title: m.title,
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
  main.innerHTML = home.mylist.length
    ? `<section class="section page"><h2>הרשימה שלי</h2><div class="grid">${home.mylist.map((m) => listCard(m, byKey)).join("")}</div></section>`
    : `<div class="empty"><h2>הרשימה שלך ריקה</h2><p>לחצו על <b>＋</b> בפינת כל סרט או סדרה, או על <b>הרשימה שלי</b> בדף שלהם, והם יחכו לכם כאן.</p></div>`;
}

let kindObserver = null;
/* The series page and the movies page: a few big pictures, then rows (new, series of movies,
   best rated, every kind of story and studio), like a streaming service. All of them: at the end. */
async function showKind(kind) {
  const name = kind === "series" ? "סדרות" : "סרטים";
  const hash = location.hash;
  document.title = `${name} · Shay's Time`;
  if (!main.querySelector(".section")) main.innerHTML = `<div class="spinner"></div>`;
  const page = await api(`/api/kind?kind=${kind}`);
  if (location.hash !== hash) return;
  const byKey = Object.fromEntries(page.titles.map((t) => [t.key, t]));
  current = { query: "", titles: page.titles };
  const all = `#/${kind === "series" ? "series" : "movies"}/all`;
  if (!page.total) {
    main.innerHTML = `<div class="empty"><h2>אין עדיין ${name}</h2></div>`;
    return;
  }
  const heroes = page.heroes.map((k) => byKey[k]).filter(Boolean);
  let html = heroes.length > 1 ? carouselHtml(heroes) : heroes.length ? heroHtml(heroes[0]) : "";
  html += `<div class="kind-head"><h1>${name}</h1><a class="chip" href="${all}">כל ה${name} (${page.total}) ›</a></div>`;
  for (const row of page.rows) {
    const titles = row.keys.map((k) => byKey[k]).filter(Boolean);
    if (!titles.length) continue;
    const heading = row.more ? `<a href="${row.more}">${esc(row.name)} ›</a>` : esc(row.name);
    const cards = row.label
      ? titles.map((t) => newsCard(t, row.label[t.key]).replace('class="badge news"', 'class="badge"').replace("🔔 חדש", "סדרת סרטים"))
      : row.top
        ? titles.map((t, n) => topCard(t, n + 1))
        : titles.map(titleCard);
    html += `<section class="section${row.top ? " top10" : ""}"><h2>${heading}</h2><div class="row">${cards.join("")}</div></section>`;
  }
  html += `<section class="section"><a class="btn kind-all" href="${all}">לכל ה${name} (${page.total}) ›</a></section>`;
  main.innerHTML = html;
  startCarousel();
}

async function showAllOfKind(kind) {
  const name = kind === "series" ? "סדרות" : "סרטים";
  return showList({ name: `כל ה${name}`, hash: `#/${kind === "series" ? "series" : "movies"}/all`, params: `kind=${kind}`, empty: `אין עדיין ${name}` });
}

/* The channels tab: every channel and group the library reads, with its picture. */
async function showChannels() {
  document.title = "ערוצים · Shay's Time";
  $("#searchInput").value = "";
  if (!main.querySelector(".channels-page")) main.innerHTML = `<div class="spinner"></div>`;
  const { chats } = await api("/api/channels");
  if (location.hash !== "#/channels") return;
  const withTitles = chats.filter((c) => c.titles > 0).sort((a, b) => (b.latest || "").localeCompare(a.latest || "") || b.titles - a.titles);
  if (!withTitles.length) {
    main.innerHTML = `<div class="empty"><h2>עוד אין ערוצים</h2><p>הספרייה עדיין קוראת את הערוצים שלך בטלגרם.</p></div>`;
    return;
  }
  const tile = (c) => {
    const letter = esc([...(c.name || "?").replace(/^[^\p{L}\p{N}]+/u, "")][0] || "?");
    return `<a class="channel-tile" href="#/ch/${encodeURIComponent(c.peer)}" data-name="${esc((c.name || "").toLowerCase())}">
      <span class="channel-pic" style="--h:${[...c.peer].reduce((a, x) => (a * 31 + x.charCodeAt(0)) % 9973, 7) * 47 % 360}"><b>${letter}</b>
        <img src="/chatpic/${encodeURIComponent(c.peer)}" alt="" loading="lazy" onerror="this.remove()"></span>
      <span class="channel-name">${esc(c.name || c.peer)}</span>
      <span class="small">${c.titles} כותרים</span></a>`;
  };
  main.innerHTML = `<section class="section page channels-page"><h2>הערוצים שלי</h2>
    <input class="channel-filter" id="channelsFilter" placeholder="חיפוש ערוץ…" aria-label="חיפוש ערוץ">
    <div class="channel-grid">${withTitles.map(tile).join("")}</div></section>`;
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
  main.innerHTML = `<div class="spinner"></div>`;
  kindObserver?.disconnect();
  let kind = "";
  const query = () => `${params}${kind ? `&kind=${kind}` : ""}`;
  const first = await api(`/api/library?${query()}&limit=60`);
  if (location.hash !== hash) return;
  current = { query: "", titles: first.titles };
  if (!first.titles.length) {
    main.innerHTML = `<div class="empty"><h2>${esc(empty)}</h2><p>${first.busy ? "הספרייה עוד נקראת מהערוצים שלך, נסו שוב בעוד כמה דקות." : "חפשו למעלה כדי למצוא עוד."}</p></div>`;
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
  main.innerHTML = `${reading}<section class="section page"><h2>${esc(name)} (<span id="listTotal">${first.total}</span>)</h2>${filterButtons}
    <div class="grid" id="kindGrid">${first.titles.map(titleCard).join("")}</div><div id="kindMore" class="more-marker"></div></section>`;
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
  }, { rootMargin: "800px" });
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
  main.innerHTML = `<div class="spinner"></div>`;
  const { shelves } = await api("/api/shelves");
  shelfCache = shelves;
  if (location.hash !== "#/shelves") return;
  main.innerHTML = shelves.length
    ? `<div class="page shelves-page">${shelvesHtml(shelves, false).replaceAll('class="row shelves"', 'class="grid shelves"')}</div>`
    : `<div class="empty"><h2>אין עדיין קטגוריות</h2><p>הקטגוריות נבנות מהפוסטרים והמידע של TMDB. זה לוקח כמה דקות אחרי שהספרייה נקראת.</p></div>`;
}

// The Marvel movies and shows in the order to watch them, the missing ones a search away.
async function showMarvel() {
  const hash = "#/c/marvel-order";
  document.title = "מארוול: סדר הצפייה · Shay's Time";
  $("#searchInput").value = "";
  main.innerHTML = `<div class="spinner"></div>`;
  let order = localStorage.getItem("marvelOrder") || "story";
  const render = async () => {
    const data = await api(`/api/marvel?order=${order}`);
    if (location.hash !== hash) return;
    const byKey = Object.fromEntries(data.titles.map((t) => [t.key, t]));
    current = { query: "", titles: data.titles };
    const have = data.entries.filter((e) => e.key).length;
    main.innerHTML = `<section class="section page marvel-page">
      <h2>מארוול: סדר הצפייה</h2>
      <p class="small">${have} מתוך ${data.entries.length} נמצאים בספרייה שלך. מה שחסר אפשר לחפש בלחיצה.</p>
      <div class="chips list-filter">
        <button class="chip${order === "story" ? " on" : ""}" data-marvel-order="story">לפי הסיפור (כרונולוגי)</button>
        <button class="chip${order === "release" ? " on" : ""}" data-marvel-order="release">לפי סדר היציאה</button>
      </div>
      <ol class="watch-order">${data.entries
        .map((e, i) => {
          const t = e.key && byKey[e.key];
          const kind = e.kind === "series" ? "סדרה" : "סרט";
          if (t)
            return `<li class="wo-item has" data-open="${esc(t.key)}" tabindex="0">
              <span class="wo-num">${i + 1}</span>
              <img class="wo-poster" src="${esc(posterOf(t))}" alt="" loading="lazy">
              <span class="wo-text"><b>${esc(t.meta?.name || t.title)}</b><span class="small">${kind} · ${e.year}${(t.meta?.name || t.title) === e.name ? "" : ` · <span dir="ltr">${esc(e.name)}</span>`}</span></span>
              <span class="wo-state">▶</span></li>`;
          return `<li class="wo-item missing" data-search="${esc(e.name)}" tabindex="0">
            <span class="wo-num">${i + 1}</span><span class="wo-poster blank">?</span>
            <span class="wo-text"><b dir="ltr">${esc(e.name)}</b><span class="small">${kind} · ${e.year} · לא בספרייה</span></span>
            <span class="wo-state">חיפוש ›</span></li>`;
        })
        .join("")}</ol></section>`;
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
/* Settings: the TMDB key, pasted here instead of in a file. */
/* ---------- each profile's own settings ---------- */

let prefs = { player_skin: "cinema", accent: "gold", autoplay: true, intro: true, pip: true, kids_only: false, show_top10: true, show_foryou: true, show_new: true, hide_tags: [] };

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
    <div class="setting-card"><h3>מראה הנגן</h3>
      <div class="skins">${SKINS.map(([id, name, note]) => `<button type="button" class="skin${prefs.player_skin === id ? " on" : ""}" data-skin="${id}">
        <span class="skin-pic ${id}" aria-hidden="true"><i class="t"></i><i class="p"></i><i class="b"></i></span><b>${name}</b><small>${note}</small></button>`).join("")}</div>
    </div>
    <div class="setting-card"><h3>צפייה</h3>
      ${prefSwitch("autoplay", "הפרק הבא מתחיל לבד", "בסוף פרק הכפתור מתמלא, ואחרי 10 שניות הפרק הבא מתחיל")}
      ${prefSwitch("pip", "חלון צף כשיוצאים מהאפליקציה", APPLE_TOUCH ? "באייפון ובאייפד: בנגן לוחצים \"חלון צף\", או \"מסך מלא\" ואז מחליקים למעלה. כך אפל מאפשרת" : "מחליקים למעלה לצאת, והסרטון ממשיך להתנגן בחלון קטן מעל כל האפליקציות")}
      ${prefSwitch("intro", "פתיח באנימציה", "הפפיון והשם כשפותחים את האפליקציה")}
    </div>
    <div class="setting-card"><h3>דף הבית</h3>
      ${prefSwitch("show_top10", "טופ 10 השבוע", "מה שכולם רואים עכשיו, מתוך הספרייה")}
      ${prefSwitch("show_foryou", "מומלץ בשבילך", "לפי מה שצפית ושמרת")}
      ${prefSwitch("show_new", "חדש בערוצים שלך", "מה שעלה לאחרונה בטלגרם")}
    </div>
    <div class="setting-card"><h3>מה להציג לי</h3>
      ${prefSwitch("kids_only", "פרופיל ילדים", "רק סרטים וסדרות לילדים ולכל המשפחה")}
      <p class="small">סוגים שלא מעניינים אותך. לחיצה מסתירה אותם מכל האפליקציה בפרופיל שלך:</p>
      <div class="tag-chips">${HIDEABLE.map((id) => `<button type="button" class="chip${prefs.hide_tags.includes(id) ? " on" : ""}" data-hide-tag="${id}">${prefs.hide_tags.includes(id) ? "🚫 " : ""}${esc(TAG_NAMES[id] || id)}</button>`).join("")}</div>
    </div>
    <div class="setting-card" id="pushCard"></div>
    <div class="setting-card"><h3>פרופילים</h3>
      <p class="small">שם, תמונה, ומי עוד צופה כאן.</p>
      <div class="row-buttons"><button type="button" class="btn" id="settingsProfiles">ניהול פרופילים</button><a class="btn" href="#/invite">✉️ הזמנת חבר</a></div>
    </div>`;
}

function bindPersonalSettings() {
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
  main.querySelectorAll("[data-hide-tag]").forEach((b) => (b.onclick = () => {
    const id = b.dataset.hideTag;
    const hide = prefs.hide_tags.includes(id) ? prefs.hide_tags.filter((x) => x !== id) : [...prefs.hide_tags, id];
    b.classList.toggle("on", hide.includes(id));
    b.textContent = `${hide.includes(id) ? "🚫 " : ""}${TAG_NAMES[id] || id}`;
    savePrefs({ hide_tags: hide });
  }));
}

async function showSettings() {
  document.title = "הגדרות · Shay's Time";
  const [st, mine] = await Promise.all([api("/api/settings"), api("/api/prefs").catch(() => null)]);
  if (mine) applyPrefs(mine);
  main.innerHTML = `<section class="section page settings-page"><h2>הגדרות</h2>
    ${personalSettings()}
    <details class="advanced"><summary><span>הגדרות מתקדמות <small>· המק, טלגרם והחיבורים</small></span></summary>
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
    <div class="setting-card" id="channelsCard">
      <h3>ערוצים</h3>
      <p class="small">כמה סרטונים נקראו מכל ערוץ. לוחצים על ערוץ כדי לראות את הפוסטים האחרונים שלו, ולמה כל אחד מופיע או לא מופיע באפליקציה.</p>
      <input id="channelFilter" class="channel-filter" placeholder="חיפוש ערוץ…" aria-label="חיפוש ערוץ">
      <ul class="channel-list" id="channelList"><li class="small">טוען…</li></ul>
    </div></details></section>`;
  $("#tmdbForm").onsubmit = async (event) => {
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
  bindPersonalSettings();
  bindTvCard();
  bindChannels().catch(() => {});
  bindPush().catch(() => {});
}

/* ---------- notifications: a new episode of a show on my list ---------- */

// Each profile turns notifications on for itself, on each of its devices.
const pushFlag = () => `pushOn:${profileId()}`;
const STANDALONE = window.matchMedia?.("(display-mode: standalone)").matches || navigator.standalone === true;

function keyBytes(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function bindPush() {
  const card = $("#pushCard");
  if (!card) return;
  const pushOn = localStorage.getItem(pushFlag()) === "1";
  const title = `<h3>התראות על פרקים חדשים והמלצות ${pushOn ? `<span class="ok-mark">✓ פעיל במכשיר הזה</span>` : ""}</h3>`;
  const intro = `<p class="small">כשמתווסף פרק חדש לסדרה שברשימה שלכם, או כשמישהו ממליץ לכם על משהו, תקבלו התראה למכשיר. ההתראות של כל פרופיל נפרדות.</p>`;
  const supported = window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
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
        : "המכשיר או הכתובת הזאת לא תומכים בהתראות. באייפון: פותחים מהאייקון במסך הבית, בכתובת המאובטחת (https://…ts.net)."
    }</p>`;
    return;
  }
  card.innerHTML = title + intro + `<div class="row-buttons"><button class="btn primary" id="pushOn">${pushOn ? "שליחת התראת בדיקה" : "🔔 הפעלת התראות"}</button>${pushOn ? `<button class="btn" id="pushOff">כיבוי במכשיר הזה</button>` : ""}</div><p class="small" id="pushNote"></p>`;
  $("#pushOn").onclick = async () => {
    try {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        $("#pushNote").textContent = "ההתראות חסומות. אפשר לאשר אותן בהגדרות של האייפון ← התראות ← Shay's Time.";
        return;
      }
      const reg = await navigator.serviceWorker.ready;
      let sub = await reg.pushManager.getSubscription();
      if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(st.key) });
      await api("/api/push", { method: "POST", body: JSON.stringify({ subscription: sub.toJSON(), test: true }) });
      localStorage.setItem(pushFlag(), "1");
      toast("התראות הופעלו. שלחנו התראת בדיקה");
      bindPush();
    } catch (error) {
      $("#pushNote").textContent = "לא הצלחתי להפעיל התראות במכשיר הזה. נסו שוב.";
    }
  };
  if ($("#pushOff"))
    $("#pushOff").onclick = async () => {
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.getSubscription();
      if (sub) {
        await api("/api/push", { method: "DELETE", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => {});
        await sub.unsubscribe().catch(() => {});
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
  const st = await api("/api/invites");
  if (location.hash !== "#/invite") return;
  // Checked again in the background: the page is drawn again only if something changed,
  // so it does not jump while it is read.
  const shown = JSON.stringify(st);
  if (quiet && shown === inviteShown && $(".invite-page")) return pollInvite(st);
  inviteShown = shown;
  const scroll = window.scrollY;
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
  if (!st.ready) {
    keyCard = st.key_pending
      ? `<div class="setting-card"><h3>חיבור Tailscale</h3><p>⏳ המפתח מחכה לאישור של שי: בטלגרם, ב"הודעות שמורות", משיבים להודעה במילה <b>כן</b>.</p></div>`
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
    ${st.owner && st.ready ? `<div class="setting-card" id="sharesCard">${sharesShown || `<h3>מי מחובר למק</h3><p class="small">טוען…</p>`}</div>` : ""}
  </section>`;
  if (quiet) window.scrollTo(0, scroll);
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
    return `<div class="empty" style="padding:6vh 0"><h2>אין הורדות באייפון עדיין</h2>
      <p>בדף של סדרה או סרט לוחצים ⬇ הורדה. הקובץ נשמר באייפון ומתנגן גם בלי אינטרנט ובלי המק.</p></div>`;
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
  if (location.hash !== "#/downloads") history.replaceState(null, "", "#/downloads");
  document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === "#/downloads"));
  moveTabMarker();
  renderDownloads();
}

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
  const shape = JSON.stringify([items.map((i) => [i.id, i.status, i.watched_at, i.delete_at, i.available, i.error]), dlSummary?.settings]);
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
    ${items.length ? "" : `<div class="empty" style="padding:8vh 0"><h2>אין הורדות עדיין</h2>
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

async function showSearch(query, openKey) {
  document.title = `${query} · Shay's Time`;
  if (document.activeElement !== $("#searchInput")) $("#searchInput").value = ""; // The page says what was searched.
  if (current.query !== query) {
    main.innerHTML = `<div class="spinner"></div><p class="empty" style="padding-top:0">מחפש בספרייה של שי…</p>`;
    try {
      current = await api(`/api/search?q=${encodeURIComponent(query)}`);
    } catch (error) {
      if (error.message === "HTTP 503") {
        main.innerHTML = `<div class="empty"><h2>אין חיבור לספרייה</h2><p>החיפוש יחזור כשהאינטרנט יחזור. בינתיים אפשר לצפות ב<a href="#/downloads"><u>הורדות</u></a>.</p></div>`;
      } else if (error.message !== "pin") {
        main.innerHTML = `<div class="empty"><h2>החיפוש נכשל</h2><p>בדקו שהמחשב מחובר ונסו שוב.</p></div>`;
      }
      return;
    }
  }
  const titles = current.titles;
  if (!titles.length) {
    main.innerHTML = current.more
      ? `<div class="spinner"></div><p class="empty" style="padding-top:0">עוד מחפש בספרייה של שי…</p>`
      : `<div class="empty"><h2>לא נמצאו סרטונים</h2>${maybeHtml(current.maybe)}<p>נסו שם אחר, באנגלית או בעברית.</p></div>`;
    if (current.more) addBotResults(query);
    return;
  }
  main.innerHTML = `${heroHtml(titles[0])}
    <section class="section"><h2>תוצאות עבור: <bdi>${esc(query)}</bdi> (${titles.length})</h2>
      <div class="grid">${titles.map(titleCard).join("")}</div>
    </section>`;
  if (openKey) openTitle(openKey);
  if (current.more) addBotResults(query);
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
  current = { ...answer, more: false };
  if (!$("#player").hidden) return; // Playing: the new results are there when the player closes.
  await showSearch(query);
  if (openKey) openTitle(openKey);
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

const ICONS = {
  plus: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M11 4h2v7h7v2h-7v7h-2v-7H4v-2h7z"/></svg>',
  check: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="m9.5 16.6-4.6-4.6-1.4 1.4 6 6 11-11-1.4-1.4z"/></svg>',
  fix: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M4 5h7v2H6v10h5v2H4zm9 0h7v14h-7v-2h5V7h-5zm-3 6h4v2h-4z"/></svg>',
  send: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" d="M21 3 3 10.5l7 2.5m11-10-7.8 18L10 13m11-10L10 13"/></svg>',
  download: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M11 3h2v10.2l3.6-3.6 1.4 1.4-6 6-6-6 1.4-1.4 3.6 3.6zM4 19h16v2H4z"/></svg>',
  play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M8 5v14l11-7z"/></svg>',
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
  const t = await fullTitle(key);
  if (location.hash !== page) return; // Moved to another page while it loaded.
  if (!t) return toast("לא נמצא. נסו לחפש אותו.");
  const name = t.meta?.name || t.title;
  const backdrop = t.meta?.backdrop || posterOf(t);
  const resume = resumePoint(t);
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
    <div class="backdrop nf-backdrop" style="${backdrop ? `background-image:url('${esc(backdrop)}')` : ""}">
      <button type="button" class="nf-play" data-play-title="${esc(t.key)}" aria-label="נגן">${ICONS.play}</button>
    </div>
    <div class="sheet-content nf">
      <div class="nf-brand" dir="ltr">SHAY’S TIME</div>
      <h1 id="titleName">${esc(name)}</h1>
      <div class="facts nf-facts">${titleFacts(t)}</div>
      ${t.kind === "movie" && t.versions[0]?.low ? `<div class="low">⚠ זמין רק באיכות ירודה (${qualityName(t.versions[0].quality)})</div>` : ""}
      <div class="row-buttons nf-buttons">
        <button class="btn primary nf-wide" data-play-title="${esc(t.key)}">${esc(resume.label)}</button>
        ${mainDl}
      </div>
      ${t.meta?.overview ? `<p class="overview">${esc(t.meta.overview)}</p>` : ""}
      ${t.sources.length ? `<div class="sources">מקורות: ${esc(t.sources.slice(0, 5).join(", "))}${t.sources.length > 5 ? "…" : ""}</div>` : ""}
      ${tagChips(t)}
      <div class="nf-actions">
        ${listAction(t.key)}
        ${profiles.length > 1 ? iconAction(`data-recommend="${esc(t.key)}"`, ICONS.send, "המלצה") : ""}
        ${iconAction(`data-fix="${esc(t.key)}"`, ICONS.fix, "לא שייך?")}
        ${chosen ? iconAction(`data-dl-season="${chosen.season}"`, ICONS.download, `${dlSummary?.jellyfin ? "לספרייה" : "הורד"}<br>עונה ${chosen.season}`) : ""}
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
    }</div>
    <ul class="episodes">${chosen.episodes
      .map((e) => {
        const v = e.versions[0];
        const part = Math.max(0, ...e.versions.map((x) => seen[x.id] || 0));
        return `<li class="episode${v.id === resume.id ? " is-next" : ""}" tabindex="0" data-play="${esc(v.id)}">
          <div class="ep-top">
            <div class="thumb">${v.has_thumb ? `<img src="/thumb/${encodeURIComponent(v.id)}" alt="" loading="lazy" onerror="this.remove()">` : ""}<span class="ep-play">${ICONS.play}</span>${
              part > 0 ? `<div class="progress"><span style="width:${(Math.min(1, part) * 100).toFixed(1)}%"></span></div>` : ""
            }</div>
            <div class="ep-text"><h4>${e.episode}. פרק ${e.episode}${part >= 0.95 ? ` <span class="seen-mark" title="נצפה">✓</span>` : ""}</h4>
              <div class="small">${esc(duration(v.duration) || "")}</div></div>
            ${dlButton(v, episodeInfo(t, chosen.season, e.episode)).replace('class="dl"', 'class="dl ep-dl"')}
          </div>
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
  document.querySelectorAll("#titleBody .ep-dl").forEach((b) => (b.innerHTML = dlIcon(b.dataset.dl)));
  if (first === "like" && tabs.length > 1) showTab("versions"); // A movie opens on its copies until similar titles arrive.
  loadLikeThis(t.key);
  if (t.kind === "series") findMoreEpisodes(t, chosen?.season);
  if ($("#titleModal").hidden && !titleInHistory) {
    // The phone's back gesture (and a home-screen app, which has no back button) closes the title.
    history.pushState({ title: true }, "");
    titleInHistory = true;
  }
  $("#titleModal").hidden = false;
  $("#titleModal").dataset.key = key;
  document.body.style.overflow = "hidden";
  const select = $("#seasonSelect");
  if (select) select.onchange = () => openTitle(key, Number(select.value));
}

function showTab(id) {
  document.querySelectorAll("#titleBody .nf-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === id));
  document.querySelectorAll("#titleBody .nf-panel").forEach((p) => (p.hidden = p.dataset.panel !== id));
}
$("#titleBody").addEventListener("click", (event) => {
  const tab = event.target.closest(".nf-tab");
  if (tab) showTab(tab.dataset.tab);
});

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
    <p class="small">כפילויות מאחדים מהגלריה: לוחצים על החץ בצד המסך ← "בחירה", ובוחרים כמה כותרים.</p>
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
      <button type="button" class="p-round small" data-pick="cancel" aria-label="ביטול">✕</button>`;
    document.body.append(bar);
    bar.addEventListener("click", (event) => {
      const b = event.target.closest("[data-pick]");
      if (b) pickAction(b.dataset.pick);
    });
  }
  $("#pickCount").textContent = picked.size ? `נבחרו ${picked.size}` : "בחרו כותרים";
  bar.querySelectorAll('[data-pick="same"],[data-pick="episodes"],[data-pick="collection"]').forEach((b) => (b.disabled = picked.size < 2));
  return bar;
}

function setPicking(on) {
  document.body.classList.toggle("picking", on);
  picked.clear();
  document.querySelectorAll(".card.picked").forEach((c) => c.classList.remove("picked"));
  document.querySelectorAll(".pick-toggle").forEach((b) => (b.textContent = on ? "סיום" : "בחירה"));
  if (on) pickBar().hidden = false;
  else if ($("#pickBar")) $("#pickBar").hidden = true;
  const tab = $("#pickTab");
  if (tab && !on) {
    tab.classList.remove("open");
    tab.querySelector(".pick-tab-arrow").textContent = "‹";
  }
}

async function pickAction(what) {
  if (what === "cancel") return setPicking(false);
  const keys = [...picked];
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

// A tab on the side of the screen, there whenever the page has titles to pick (no scrolling back
// up for it): folded it is a small arrow; open, it holds the "בחירה" button.
function pickTab() {
  let tab = $("#pickTab");
  if (!tab) {
    tab = document.createElement("div");
    tab.id = "pickTab";
    tab.className = "pick-tab";
    tab.innerHTML = `<button type="button" class="pick-tab-arrow" aria-label="פתיחת כפתור הבחירה" aria-expanded="false">‹</button>
      <button type="button" class="pick-toggle">בחירה</button>`;
    tab.querySelector(".pick-tab-arrow").onclick = (event) => {
      event.stopPropagation();
      const open = !tab.classList.contains("open");
      tab.classList.toggle("open", open);
      event.currentTarget.setAttribute("aria-expanded", open);
      event.currentTarget.textContent = open ? "›" : "‹";
    };
    tab.querySelector(".pick-toggle").onclick = (event) => {
      event.stopPropagation();
      setPicking(!document.body.classList.contains("picking"));
    };
    document.body.append(tab);
  }
  return tab;
}

window.addEventListener("hashchange", () => {
  const tab = $("#pickTab");
  if (tab && !document.body.classList.contains("picking")) {
    tab.classList.remove("open");
    tab.querySelector(".pick-tab-arrow").textContent = "‹";
  }
});

new MutationObserver(() => {
  const has = !!main.querySelector(".grid .card[data-open], .row .card[data-open]");
  const tab = pickTab();
  if (tab.hidden === !has) return;
  tab.hidden = !has;
  if (!has && document.body.classList.contains("picking")) setPicking(false);
}).observe(main, { childList: true, subtree: true });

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

/* One profile recommends a title to another: it waits on their home page. */
function recommendPicker(key) {
  const others = profiles.filter((p) => p.id !== profileId());
  const old = $("#recommendPicker");
  if (old) return old.remove();
  const box = document.createElement("div");
  box.id = "recommendPicker";
  box.className = "recommend-picker";
  box.innerHTML = `<div class="small">למי להמליץ?</div><div class="recommend-people">${others
    .map((p) => `<button type="button" class="recommend-person" data-to="${esc(p.id)}">${avatar(p, "small")}<span>${esc(p.name)}</span></button>`)
    .join("")}</div>`;
  box.addEventListener("click", async (event) => {
    const person = event.target.closest("[data-to]");
    if (!person) return;
    event.stopPropagation();
    const to = profiles.find((p) => p.id === person.dataset.to);
    try {
      await api("/api/recommend", { method: "POST", body: JSON.stringify({ to: to.id, key, name: findTitle(key)?.meta?.name || findTitle(key)?.title || "" }) });
      toast(`ההמלצה נשלחה ל${to.name} ✓`);
      box.remove();
    } catch (_) {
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

let titleInHistory = false;
function closeTitle() {
  if (titleInHistory && !$("#titleModal").hidden) return history.back(); // popstate hides it.
  hideTitle();
}

let pageStale = false; // The library was corrected while a title was open: redraw the page behind it.
function hideTitle() {
  titleInHistory = false;
  $("#titleModal").hidden = true;
  document.body.style.overflow = "";
  if (pageStale) {
    pageStale = false;
    route();
  }
}

window.addEventListener("popstate", () => {
  if (titleInHistory) hideTitle();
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
function markHome() {
  const home = !location.hash || location.hash === "#/";
  document.body.classList.toggle("home", home);
  document.documentElement.style.setProperty("--top-h", `${$(".top").offsetHeight}px`);
}
window.addEventListener("scroll", () => document.body.classList.toggle("scrolled", scrollY > 30), { passive: true });
window.addEventListener("resize", markHome);

function moveTabMarker() {
  const nav = $(".tabs");
  if (!nav) return;
  let marker = nav.querySelector(".tab-marker");
  if (!marker) {
    marker = document.createElement("span");
    marker.className = "tab-marker";
    nav.prepend(marker);
  }
  requestAnimationFrame(() => {
    const active = nav.querySelector("a.active");
    if (!active) return (marker.style.opacity = "0");
    marker.style.opacity = "1";
    marker.style.width = `${active.offsetWidth}px`;
    marker.style.height = `${active.offsetHeight}px`;
    marker.style.transform = `translate(${active.offsetLeft}px, ${active.offsetTop}px)`;
  });
}
window.addEventListener("resize", () => moveTabMarker());

/* ---------- playing ---------- */

function episodeList(t) {
  return t.seasons.flatMap((s) =>
    s.episodes.map((e) => ({ season: s.season, episode: e.episode, video: e.versions[0], versions: e.versions }))
  );
}

async function playTitle(key) {
  const t = await fullTitle(key);
  if (!t) return;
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
  for (const t of current.titles) {
    const name = t.meta?.name || t.title;
    if (t.kind === "series") {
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
      if (t.extras.some((v) => v.id === id)) return { title: name, subtitle: "", poster: t.meta?.poster || null, key: t.key, next: null };
    } else if (t.versions.some((v) => v.id === id)) {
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

async function playVideo(id) {
  closeTitle();
  const info = describe(id);
  playing = { id, query: current.query || resumeIndex[id]?.query || "", ...info };
  const video = $("#video");
  $("#playerTitle").innerHTML = `<b>${esc(info.title || "")}</b>${info.subtitle ? `<small>${esc(info.subtitle)}</small>` : ""}`;
  $("#playerNext").hidden = !info.next;
  $("#upNext").hidden = true;
  upNextDismissed = false;
  $("#playerLoading").hidden = false;
  $("#playerError").hidden = true;
  $("#player").hidden = false;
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
    $("#playerLoading").hidden = true;
    $("#player").classList.add("paused");
    $("#player").classList.remove("idle");
  });
  api(`/api/progress/${encodeURIComponent(id)}`)
    .then((saved) => {
      if (playing?.id !== id) return;
      if (saved.position && saved.duration && saved.position < saved.duration * 0.95) resumeAt = Math.max(0, saved.position - 5);
      seekToResume();
    })
    .catch(() => {});
  video.onerror = () => {
    // Safari could not play it as it is (an unusual format inside an MP4): convert it on the Mac.
    if (!offlineCopy && HLS_OK && !converting && playing?.id === id) {
      converting = true;
      $("#playerLoading").hidden = false;
      video.src = playUrl(id, true);
      video.play().catch(() => {
        $("#playerLoading").hidden = true;
        $("#player").classList.add("paused");
      });
      return;
    }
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

function closePlayer() {
  saveProgress(true);
  const video = $("#video");
  if (document.pictureInPictureElement) document.exitPictureInPicture().catch(() => {});
  video.pause();
  video.removeAttribute("src");
  video.load();
  $("#player").hidden = true;
  document.body.style.overflow = "";
  playing = null;
  if (location.hash === "#/downloads") refreshDownloads().catch(() => {});
  else if (!location.hash.startsWith("#/search/")) showHome();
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
  idleTimer = setTimeout(() => !$("#video").paused && !seeking && player.classList.add("idle"), 3500);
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
  const b = video.buffered;
  let end = 0;
  for (let i = 0; i < b.length; i++) if (b.start(i) <= video.currentTime + 1) end = Math.max(end, b.end(i));
  $("#playerBuffered").style.width = `${Math.min(100, (end / d) * 100)}%`;
  // Netflix-style "next episode" card when the credits start: it counts down 10 seconds (the
  // button fills up) and then plays the next episode by itself.
  const left = d - video.currentTime;
  const card = $("#upNext");
  if (playing?.next && !upNextDismissed && d > 60 && left <= creditsLength(d) && left > 0.5) {
    if (card.hidden) {
      $("#upNextName").textContent = playing.nextSubtitle || "הפרק הבא";
      const thumb = $("#upNextThumb");
      thumb.hidden = true;
      thumb.onload = () => (thumb.hidden = false);
      thumb.src = `/thumb/${encodeURIComponent(playing.next)}`;
      card.hidden = false;
      const fill = $("#upNextFill");
      fill.classList.remove("counting");
      void fill.offsetWidth; // Restart the countdown.
      if (prefs.autoplay !== false) fill.classList.add("counting"); // Otherwise it waits for a tap.
    }
    card.classList.toggle("waiting", video.paused);
  } else if (!card.hidden) card.hidden = true;
}

/* How long before the end the credits usually start: about 3% of an episode, 30 to 90 seconds. */
function creditsLength(d) {
  return Math.max(30, Math.min(90, d * 0.03));
}

function skip(by) {
  const video = $("#video");
  if (!isFinite(video.duration)) return;
  video.currentTime = Math.max(0, Math.min(video.duration - 0.5, video.currentTime + by));
  const tip = document.createElement("div");
  tip.className = `skip-tip ${by < 0 ? "back" : "fwd"}`;
  tip.textContent = `${by < 0 ? "−" : "+"}${Math.abs(by)} שנ׳`;
  $("#player").append(tip);
  setTimeout(() => tip.remove(), 700);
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
    await api(`/api/progress/${encodeURIComponent(id)}?key=${encodeURIComponent(key)}`, { method: "DELETE" });
  }
  toast(watched ? "סומן כנצפה" : "הוסר מהמשך צפייה");
  showHome().catch(() => {});
}

/* ---------- profiles ---------- */

let profiles = [];

function avatar(p, size = "") {
  if (p.picture) return `<span class="avatar ${size} has-picture" style="background:${esc(p.color)}"><img src="${esc(p.picture)}" alt=""></span>`;
  if (p.emoji) return `<span class="avatar ${size} has-emoji" style="background:${esc(p.color)}">${esc(p.emoji)}</span>`;
  return `<span class="avatar ${size}" style="background:${esc(p.color)}">${esc([...p.name][0] || "?")}</span>`;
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
  $("#profiles").innerHTML = `<div class="profiles-inner profile-editor">
    <h1>עריכת פרופיל</h1>
    <div class="editor-top">
      ${avatar(preview, "large")}
      <div class="editor-fields">
        <label class="field-label" for="profileName">שם</label>
        <input id="profileName" class="profile-name" maxlength="20" value="${esc(e.name)}" autocomplete="off">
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
    const big = $(".profile-editor .avatar.large");
    if (!editing.emoji && !(editing.newPicture || editing.picture)) big.textContent = [...(editing.name.trim() || "?")][0];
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
    profiles = (await api(`/api/profiles/${encodeURIComponent(e.id)}`, { method: "POST", body: JSON.stringify(body) })).profiles;
  } catch {
    return editorError("השמירה נכשלה. נסו שוב.");
  }
  editing = null;
  renderProfileButton();
  showProfiles(true);
}

function renderProfileButton() {
  const p = profiles.find((x) => x.id === profileId());
  $("#profileButton").innerHTML = p ? avatar(p, "small") : "";
  $("#profileButton").setAttribute("aria-label", p ? `פרופיל: ${p.name}. החלפת פרופיל` : "בחירת פרופיל");
}

function showProfiles(managing = false) {
  const box = $("#profiles");
  editing = null;
  box.classList.toggle("managing", managing === true);
  box.innerHTML = `<div class="profiles-inner">
    <h1>מי צופה?</h1>
    <div class="profile-list">${profiles
      .map(
        (p) => `<div class="profile-item">
          <button class="profile" data-profile="${esc(p.id)}"><span class="armchair"><span class="cube">${avatar(p, "large")}<span class="profile-edit-mark" aria-hidden="true">✎</span></span></span><span class="pname">${esc(p.name)}</span></button>
          ${profiles.length > 1 ? `<button class="profile-del" data-del-profile="${esc(p.id)}" aria-label="מחיקת ${esc(p.name)}">✕</button>` : ""}
        </div>`
      )
      .join("")}
      <div class="profile-item"><button class="profile" data-add-profile><span class="armchair vacant"><span class="cube"><span class="avatar large add">＋</span></span></span><span class="pname">פרופיל חדש</span></button></div>
    </div>
    <p class="manage-hint">לחצו על פרופיל כדי לשנות שם, אווטאר, תמונה או צבע</p>
    <div class="row-buttons center"><button class="btn" data-manage-profiles>${managing === true ? "סיום" : "ניהול פרופילים"}</button>
    <a class="btn" href="#/invite" data-close-profiles>✉️ הזמנת חבר</a>
    <a class="btn" href="#/settings" data-close-profiles>⚙ הגדרות</a></div>
  </div>`;
  box.hidden = false;
}

function chooseProfile(id) {
  localStorage.setItem("profile", id);
  $("#profiles").hidden = true;
  current = { query: "", titles: [] };
  myList.clear();
  if (location.hash.startsWith("#/search/")) location.hash = "#/";
  start();
}

async function addProfile() {
  const name = (prompt("שם הפרופיל החדש:") || "").trim();
  if (!name) return;
  profiles = (await api("/api/profiles", { method: "POST", body: JSON.stringify({ name }) })).profiles;
  showProfiles();
}

async function deleteProfile(id) {
  const p = profiles.find((x) => x.id === id);
  if (!p || !confirm(`למחוק את הפרופיל של ${p.name}? ההמשך צפייה והרשימה שלו יימחקו. ההורדות נשארות.`)) return;
  profiles = (await api(`/api/profiles/${encodeURIComponent(id)}`, { method: "DELETE" })).profiles;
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
    "[data-watched],[data-forget],[data-profile],[data-add-profile],[data-manage-profiles],[data-del-profile],[data-avatar-emoji],[data-avatar-color],[data-avatar-clear],[data-avatar-save],[data-avatar-cancel],[data-dl],[data-dl-season],[data-dl-delete],[data-dl-stop],[data-phone-retry],[data-reconnect],[data-to-phone],[data-dl-retry],[data-play],[data-play-title],[data-open],[data-search],[data-resume],[data-mylist],[data-close],[data-recommend],[data-fix],[data-dismiss],[data-news-ok]"
  );
  if (!el) {
    if (event.target === $("#titleModal")) closeTitle();
    return;
  }
  event.stopPropagation();
  const d = el.dataset;
  if (d.watched || d.forget) {
    forgetProgress(d.watched || d.forget, Boolean(d.watched));
    return;
  }
  if (d.profile) return $("#profiles").classList.contains("managing") ? editProfile(d.profile) : chooseProfile(d.profile);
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
  if (d.avatarCancel !== undefined) return showProfiles(true);
  if (d.addProfile !== undefined) return addProfile();
  if (d.manageProfiles !== undefined) {
    const on = $("#profiles").classList.toggle("managing");
    $("[data-manage-profiles]").textContent = on ? "סיום" : "ניהול פרופילים";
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
  else if (d.mylist) toggleMyList(d.mylist);
  else if (d.recommend) recommendPicker(d.recommend);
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
  } else if (d.open) openTitle(d.open);
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.matches(".episode, .wo-item")) event.target.click();
  if (event.key === "Escape") {
    if (!$("#player").hidden) closePlayer();
    else closeTitle();
  }
});

let myListItems = [];
async function toggleMyList(key) {
  const t = findTitle(key);
  if (!t && !myList.has(key)) return;
  const body = t
    ? { key, title: t.meta?.name || t.title, poster: t.meta?.poster || null, thumb_id: t.thumb_id, query: current.query || t.meta?.name || t.title }
    : { key };
  const result = await api("/api/mylist", { method: "POST", body: JSON.stringify(body) });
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
  if (location.hash === "#/mylist" && !result.added) showMyList();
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
  $("#suggest").hidden = true;
  const q = $("#searchInput").value.trim();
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
$("#video").addEventListener("waiting", () => ($("#playerLoading").hidden = false));
["playing", "canplay", "error", "pause"].forEach((e) => $("#video").addEventListener(e, () => ($("#playerLoading").hidden = true)));
$("#video").addEventListener("pause", idle);
$("#playerPlay").onclick = togglePlay;
$("#playerRewind").onclick = () => skip(-10);
$("#playerForward").onclick = () => skip(10);
$("#playerSeek").addEventListener("input", () => {
  seeking = true;
  const video = $("#video");
  const at = (+$("#playerSeek").value / 1000) * (video.duration || 0);
  $("#playerTime").textContent = clock(at);
  $("#playerSeek").style.setProperty("--fill", `${(+$("#playerSeek").value / 10).toFixed(2)}%`);
  idle();
});
$("#playerSeek").addEventListener("change", () => {
  const video = $("#video");
  if (isFinite(video.duration)) video.currentTime = (+$("#playerSeek").value / 1000) * video.duration;
  seeking = false;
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
  $("#playerAirplay").onclick = () => $("#video").webkitShowPlaybackTargetPicker();
}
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

/* ---------- routing ---------- */

let pendingOpen = null;
function route(event) {
  hideTitle();
  if (offlineMode && location.hash !== "#/downloads") {
    history.replaceState(null, "", "#/downloads");
    toast("אין חיבור למק. אפשר לצפות בהורדות שבאייפון");
  }
  const hash = location.hash;
  if (event) pagesVisited = Math.max(0, pagesVisited + 1);
  $("#backButton").hidden = !hash || hash === "#/";
  main.classList.remove("page-in");
  void main.offsetWidth; // Restarts the page's entrance.
  main.classList.add("page-in");
  moveTabMarker();
  markHome();
  document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === (hash || "#/") || (a.getAttribute("href") === "#/" && hash === "")));
  if (hash === "#/settings") showSettings().catch(() => {});
  else if (hash === "#/invite") showInvite().catch(() => {});
  else if (hash === "#/mylist") showMyList().catch(() => {});
  else if (hash === "#/series") showKind("series").catch(() => {});
  else if (hash === "#/series/all") showAllOfKind("series").catch(() => {});
  else if (hash === "#/movies/all") showAllOfKind("movie").catch(() => {});
  else if (hash === "#/movies") showKind("movie").catch(() => {});
  else if (hash === "#/shelves") showShelves().catch(() => {});
  else if (hash === "#/channels") showChannels().catch(() => {});
  else if (hash.startsWith("#/ch/")) showChannel(decodeURIComponent(hash.slice(5))).catch(() => {});
  else if (hash === "#/c/marvel-order") showMarvel().catch(() => {});
  else if (hash.startsWith("#/t/")) {
    // From a notification: the home page with the show open on it.
    const key = decodeURIComponent(hash.slice(4));
    history.replaceState(null, "", "#/");
    showHome()
      .then(() => openTitle(key))
      .catch(() => {});
  } else if (hash.startsWith("#/c/")) showShelf(decodeURIComponent(hash.slice(4))).catch(() => {});
  else if (hash === "#/downloads") {
    main.innerHTML = `<div class="spinner"></div>`;
    $("#searchInput").value = "";
    phoneShape = "";
    if (ON_PHONE || offlineMode) renderDownloads();
    if (!offlineMode) refreshDownloads().catch(() => {});
  } else if (hash.startsWith("#/search/")) {
    const open = pendingOpen;
    pendingOpen = null;
    showSearch(decodeURIComponent(hash.slice(9)), open).catch(() => {});
  } else {
    showHome().catch(() => {});
  }
}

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
    token = (await api("/api/config")).token || "";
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
    refreshDownloads().catch(() => {});
    phoneUpdated();
    phoneNext();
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
