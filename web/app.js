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
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
    credentials: "same-origin",
  });
  if (response.status === 401) {
    showPin();
    throw new Error("pin");
  }
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function toast(text) {
  const el = $("#toast");
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.hidden = true), 2400);
}

function size(bytes) {
  if (!bytes) return "";
  const gb = bytes / 1024 ** 3;
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${Math.round(bytes / 1024 ** 2)} MB`;
}

function duration(seconds) {
  if (!seconds) return "";
  const m = Math.round(seconds / 60);
  return m >= 60 ? `${Math.floor(m / 60)} ש׳ ${m % 60} ד׳` : `${m} ד׳`;
}

function posterOf(title) {
  return title.meta?.poster || (title.thumb_id ? `/thumb/${encodeURIComponent(title.thumb_id)}` : null);
}

function streamUrl(id, absolute = false) {
  const path = `/stream/${encodeURIComponent(id)}${token ? `?t=${token}` : ""}`;
  return absolute ? location.origin + path : path;
}

function cardHtml({ poster, title, sub, badge, progress, wide, attrs }) {
  // Without a picture the title is drawn large in the middle, so the bottom label only adds the subtitle.
  const img = poster
    ? `<img src="${esc(poster)}" alt="" loading="lazy" onerror="this.parentNode.querySelector('.label span')?.remove();this.remove()">`
    : "";
  return `<button class="card${wide ? " wide" : ""}" ${attrs}>
    <div class="fallback">${esc(title)}</div>${img}
    ${badge ? `<span class="badge">${esc(badge)}</span>` : ""}
    <div class="label">${poster ? `<span>${esc(title)}</span>` : ""}${sub ? `<small>${esc(sub)}</small>` : ""}</div>
    ${progress ? `<div class="progress"><span style="width:${Math.min(100, progress * 100).toFixed(1)}%"></span></div>` : ""}
  </button>`;
}

/* ---------- pages ---------- */

async function showHome() {
  document.title = "טלפליקס";
  main.innerHTML = `<div class="spinner"></div>`;
  const home = await api("/api/home");
  myList.clear();
  home.mylist.forEach((m) => myList.add(m.key));
  let html = "";
  if (home.continue.length) {
    html += `<section class="section"><h2>המשך צפייה</h2><div class="row wide">${home.continue
      .map((p) =>
        cardHtml({
          wide: true,
          poster: p.poster || `/thumb/${encodeURIComponent(p.id)}`,
          title: p.title,
          sub: p.subtitle,
          progress: p.duration ? p.position / p.duration : 0,
          attrs: `data-resume="${esc(p.id)}"`,
        })
      )
      .join("")}</div></section>`;
  }
  if (home.mylist.length) {
    html += `<section class="section"><h2>הרשימה שלי</h2><div class="row">${home.mylist
      .map((m) =>
        cardHtml({
          poster: m.poster || (m.thumb_id ? `/thumb/${encodeURIComponent(m.thumb_id)}` : null),
          title: m.title,
          attrs: `data-search="${esc(m.query)}" data-open="${esc(m.key)}"`,
        })
      )
      .join("")}</div></section>`;
  }
  if (home.recent.length) {
    html += `<section class="section"><h2>חיפושים אחרונים</h2><div class="chips">${home.recent
      .map((q) => `<button class="chip" data-search="${esc(q)}">${esc(q)}</button>`)
      .join("")}</div></section>`;
  }
  if (!html) {
    html = `<div class="empty"><h2>ברוכים הבאים לטלפליקס</h2>
      <p>חפשו כמו בטלגרם. כל הסרטונים מהערוצים והקבוצות שלכם יופיעו כאן כספרייה.</p></div>`;
  }
  main.innerHTML = html;
  $("#searchInput").value = "";
  home.continue.forEach((p) => (resumeIndex[p.id] = p));
}
const resumeIndex = {};
const myList = new Set();

async function showSearch(query, openKey) {
  document.title = `${query} · טלפליקס`;
  $("#searchInput").value = query;
  if (current.query !== query) {
    main.innerHTML = `<div class="spinner"></div><p class="empty" style="padding-top:0">מחפש בטלגרם…</p>`;
    try {
      current = await api(`/api/search?q=${encodeURIComponent(query)}`);
    } catch (error) {
      if (error.message !== "pin") main.innerHTML = `<div class="empty"><h2>החיפוש נכשל</h2><p>בדקו שהמחשב מחובר ונסו שוב.</p></div>`;
      return;
    }
  }
  const titles = current.titles;
  if (!titles.length) {
    main.innerHTML = `<div class="empty"><h2>לא נמצאו סרטונים</h2><p>נסו שם אחר, באנגלית או בעברית.</p></div>`;
    return;
  }
  const top = titles[0];
  const backdrop = top.meta?.backdrop || posterOf(top);
  main.innerHTML = `
    <section class="hero" style="${backdrop ? `background-image:url('${esc(backdrop)}')` : ""}">
      <div>
        <h1>${esc(top.meta?.name || top.title)}</h1>
        <div class="meta-line">${esc(factsText(top))}</div>
        ${top.meta?.overview ? `<p>${esc(top.meta.overview)}</p>` : ""}
        <div class="row-buttons">
          <button class="btn primary" data-play-title="${esc(top.key)}">▶ נגן</button>
          <button class="btn" data-open="${esc(top.key)}">ⓘ פרטים</button>
        </div>
      </div>
    </section>
    <section class="section"><h2>תוצאות עבור: <bdi>${esc(query)}</bdi> (${titles.length})</h2>
      <div class="grid">${titles
        .map((t) =>
          cardHtml({
            poster: posterOf(t),
            title: t.meta?.name || t.title,
            sub: t.kind === "series" ? `${t.count} פרקים` : t.year || t.meta?.year || "",
            badge: t.kind === "series" ? "סדרה" : "",
            attrs: `data-open="${esc(t.key)}"`,
          })
        )
        .join("")}</div>
    </section>`;
  if (openKey) openTitle(openKey);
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
        `<button class="version" data-play="${esc(v.id)}" title="${esc(v.file_name)}">${i === 0 ? "★ " : ""}${esc(
          [v.quality, size(v.size), v.chat].filter(Boolean).join(" · ")
        )}</button>`
    )
    .join("")}</div>`;
}

function openTitle(key, season) {
  const t = findTitle(key);
  if (!t) return;
  const name = t.meta?.name || t.title;
  const backdrop = t.meta?.backdrop || posterOf(t);
  let body = `
    <div class="backdrop" style="${backdrop ? `background-image:url('${esc(backdrop)}')` : ""}"></div>
    <div class="sheet-content">
      <h1 id="titleName">${esc(name)}</h1>
      <div class="facts">${esc(factsText(t))}</div>
      <div class="row-buttons">
        <button class="btn primary" data-play-title="${esc(t.key)}">▶ נגן</button>
        <button class="btn" data-mylist="${esc(t.key)}">${myList.has(t.key) ? "✓ ברשימה שלי" : "＋ הרשימה שלי"}</button>
      </div>
      ${t.meta?.overview ? `<p class="overview">${esc(t.meta.overview)}</p>` : ""}
      ${t.sources.length ? `<div class="sources">מקורות: ${esc(t.sources.slice(0, 5).join(", "))}${t.sources.length > 5 ? "…" : ""}</div>` : ""}`;

  if (t.kind === "series") {
    const chosen = t.seasons.find((s) => s.season === season) || t.seasons[0];
    body += `<div class="season-bar"><h3>פרקים</h3>${
      t.seasons.length > 1
        ? `<select id="seasonSelect" aria-label="עונה">${t.seasons
            .map((s) => `<option value="${s.season}" ${s === chosen ? "selected" : ""}>עונה ${s.season}</option>`)
            .join("")}</select>`
        : `<span class="small">עונה ${chosen.season}</span>`
    }</div><ul class="episodes">${chosen.episodes
      .map((e) => {
        const v = e.versions[0];
        return `<li class="episode" tabindex="0" data-play="${esc(v.id)}">
          <div class="num">${e.episode}</div>
          <div class="thumb">${v.has_thumb ? `<img src="/thumb/${encodeURIComponent(v.id)}" alt="" loading="lazy" onerror="this.remove()">` : ""}</div>
          <div><h4>פרק ${e.episode}</h4>
            <div class="small">${esc([duration(v.duration), v.quality, size(v.size), v.chat].filter(Boolean).join(" · "))}</div>
            ${versionButtons(e.versions)}
          </div></li>`;
      })
      .join("")}</ul>`;
    if (t.extras.length) {
      body += `<div class="season-bar"><h3>קבצים נוספים</h3></div>${versionButtons(t.extras, true)}`;
    }
  } else if (t.versions.length > 1) {
    body += `<div class="season-bar"><h3>גרסאות</h3></div>${versionButtons(t.versions)}`;
  }
  body += `</div>`;
  $("#titleBody").innerHTML = body;
  $("#titleModal").hidden = false;
  $("#titleModal").dataset.key = key;
  document.body.style.overflow = "hidden";
  const select = $("#seasonSelect");
  if (select) select.onchange = () => openTitle(key, Number(select.value));
}

function closeTitle() {
  $("#titleModal").hidden = true;
  document.body.style.overflow = "";
}

/* ---------- playing ---------- */

function episodeList(t) {
  return t.seasons.flatMap((s) =>
    s.episodes.map((e) => ({ season: s.season, episode: e.episode, video: e.versions[0], versions: e.versions }))
  );
}

async function playTitle(key) {
  const t = findTitle(key);
  if (!t) return;
  if (t.kind === "movie") return playVideo(t.versions[0].id);
  // Pick up the show where it was left: the last episode watched, or the next one.
  const list = episodeList(t);
  const home = await api("/api/home");
  const watched = home.continue.find((p) => list.some((e) => e.video.id === p.id));
  playVideo((watched && watched.id) || list[0].video.id);
}

function describe(id) {
  for (const t of current.titles) {
    const name = t.meta?.name || t.title;
    if (t.kind === "series") {
      const list = episodeList(t);
      const index = list.findIndex((e) => e.versions.some((v) => v.id === id));
      if (index >= 0) {
        const e = list[index];
        return { title: name, subtitle: `עונה ${e.season} · פרק ${e.episode}`, poster: t.meta?.poster || null, next: list[index + 1]?.video.id || null };
      }
      if (t.extras.some((v) => v.id === id)) return { title: name, subtitle: "", poster: t.meta?.poster || null, next: null };
    } else if (t.versions.some((v) => v.id === id)) {
      return { title: name, subtitle: t.meta?.year || t.year || "", poster: t.meta?.poster || null, next: null };
    }
  }
  const saved = resumeIndex[id];
  if (saved) return { title: saved.title, subtitle: saved.subtitle, poster: saved.poster, next: null };
  return { title: "", subtitle: "", poster: null, next: null };
}

async function playVideo(id) {
  closeTitle();
  const info = describe(id);
  playing = { id, query: current.query || resumeIndex[id]?.query || "", ...info };
  const video = $("#video");
  $("#playerTitle").textContent = [info.title, info.subtitle].filter(Boolean).join(" · ");
  $("#playerNext").hidden = !info.next;
  $("#playerError").hidden = true;
  $("#player").hidden = false;
  document.body.style.overflow = "hidden";
  let resumeAt = 0;
  try {
    const saved = await api(`/api/progress/${encodeURIComponent(id)}`);
    if (saved.position && saved.duration && saved.position < saved.duration * 0.95) resumeAt = Math.max(0, saved.position - 5);
  } catch (_) {}
  video.src = streamUrl(id);
  video.onloadedmetadata = () => {
    if (resumeAt) video.currentTime = resumeAt;
    video.play().catch(() => {});
  };
  video.onerror = () => showExternal(true);
  video.onended = () => {
    saveProgress(true);
    if (playing?.next) playVideo(playing.next);
  };
  idle();
}

let lastSaved = 0;
function saveProgress(force) {
  const video = $("#video");
  if (!playing || !video.duration || !isFinite(video.duration)) return;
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
    }),
  }).catch(() => {});
}

function closePlayer() {
  saveProgress(true);
  const video = $("#video");
  video.pause();
  video.removeAttribute("src");
  video.load();
  $("#player").hidden = true;
  document.body.style.overflow = "";
  playing = null;
  if (!location.hash.startsWith("#/search/")) showHome();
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
  idleTimer = setTimeout(() => !$("#video").paused && player.classList.add("idle"), 3000);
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

/* ---------- events ---------- */

document.addEventListener("click", (event) => {
  const el = event.target.closest("[data-play],[data-play-title],[data-open],[data-search],[data-resume],[data-mylist],[data-close]");
  if (!el) {
    if (event.target === $("#titleModal")) closeTitle();
    return;
  }
  event.stopPropagation();
  const d = el.dataset;
  if (d.play) playVideo(d.play);
  else if (d.playTitle) playTitle(d.playTitle);
  else if (d.resume) playVideo(d.resume);
  else if (d.mylist) toggleMyList(d.mylist);
  else if (d.close !== undefined) closeTitle();
  else if (d.search) {
    const target = `#/search/${encodeURIComponent(d.search)}`;
    pendingOpen = d.open || null;
    if (location.hash === target) route();
    else location.hash = target;
  } else if (d.open) openTitle(d.open);
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.matches(".episode")) event.target.click();
  if (event.key === "Escape") {
    if (!$("#player").hidden) closePlayer();
    else closeTitle();
  }
});

async function toggleMyList(key) {
  const t = findTitle(key);
  if (!t) return;
  const result = await api("/api/mylist", {
    method: "POST",
    body: JSON.stringify({ key, title: t.meta?.name || t.title, poster: t.meta?.poster || null, thumb_id: t.thumb_id, query: current.query }),
  });
  if (result.added) myList.add(key);
  else myList.delete(key);
  const button = document.querySelector(`[data-mylist="${CSS.escape(key)}"]`);
  if (button) button.textContent = result.added ? "✓ ברשימה שלי" : "＋ הרשימה שלי";
  toast(result.added ? "נוסף לרשימה שלי" : "הוסר מהרשימה שלי");
}

$("#searchForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const q = $("#searchInput").value.trim();
  if (q) location.hash = `#/search/${encodeURIComponent(q)}`;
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
$("#video").addEventListener("pause", () => saveProgress(true));
$("#player").addEventListener("mousemove", idle);
$("#player").addEventListener("touchstart", idle, { passive: true });
window.addEventListener("pagehide", () => saveProgress(true));

/* ---------- routing ---------- */

let pendingOpen = null;
function route() {
  closeTitle();
  const hash = location.hash;
  if (hash.startsWith("#/search/")) {
    const open = pendingOpen;
    pendingOpen = null;
    showSearch(decodeURIComponent(hash.slice(9)), open).catch(() => {});
  } else {
    showHome().catch(() => {});
  }
}

async function start() {
  try {
    token = (await api("/api/config")).token || "";
    (await api("/api/home")).mylist.forEach((m) => myList.add(m.key));
  } catch (_) {
    return;
  }
  route();
}

window.addEventListener("hashchange", route);
start();
$("#errClose").onclick = () => ($("#playerError").hidden = true);
