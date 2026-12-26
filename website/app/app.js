const state = {
  tracks: [],
  filteredTracks: [],
  currentIndex: -1,
  isPlaying: false,
  shuffle: false,
  repeat: false,
  lyricsLines: [],
  lyricsSynced: false,
  activeLyricIdx: -1,
  fsLyricsOpen: false,
};

const audio = document.getElementById("audio-el");
const trackListEl = document.getElementById("track-list");
const libraryCountEl = document.getElementById("library-count");
const librarySearchEl = document.getElementById("library-search");
const fileInputEl = document.getElementById("file-input");
const dropZoneEl = document.getElementById("drop-zone");
const uploadStatusEl = document.getElementById("upload-status");

// Service Worker for PWA installability
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

// Tab Switching (Desktop + Mobile Nav)
function switchTab(tabName) {
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
  document.getElementById(`tab-${tabName}`).classList.add("active");

  document.querySelectorAll(".nav-btn, .mobile-nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });

  if (tabName === "settings") {
    loadSettings();
  }
}

document.querySelectorAll(".nav-btn, .mobile-nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

function formatTime(sec) {
  if (!sec || !Number.isFinite(sec)) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str ?? "";
  return div.innerHTML;
}

// Load Library
function librarySig(list) {
  return (list || [])
    .map((x) => `${x.id}|${x.title}|${x.artist}|${x.album}|${x.cover_filename}|${x.meta_version || 1}`)
    .join(";");
}

async function loadLibrary(forceRender = false) {
  const res = await fetch("/api/tracks");
  const data = await res.json();
  const next = data.tracks || [];
  if (!forceRender && trackListEl.children.length > 0 && librarySig(next) === librarySig(state.tracks)) {
    return;
  }
  state.tracks = next;
  applySearchFilter();
}

const librarySortEl = document.getElementById("library-sort");
if (librarySortEl) {
  librarySortEl.value = localStorage.getItem("sona_library_sort") || "default";
  librarySortEl.addEventListener("change", () => {
    localStorage.setItem("sona_library_sort", librarySortEl.value);
    applySearchFilter();
  });
}

function applySearchFilter() {
  const q = librarySearchEl.value.trim().toLowerCase();
  let list;
  if (!q) {
    list = [...state.tracks];
  } else {
    list = state.tracks.filter(
      (t) =>
        (t.title || "").toLowerCase().includes(q) ||
        (t.album || "").toLowerCase().includes(q) ||
        (t.artist || "").toLowerCase().includes(q)
    );
  }
  const sortMode = (librarySortEl && librarySortEl.value) || "default";
  if (sortMode === "artist") {
    list.sort((a, b) => (a.artist || "яяя").localeCompare(b.artist || "яяя", "ru") || (a.album || "").localeCompare(b.album || "", "ru") || (a.title || "").localeCompare(b.title || "", "ru"));
  } else if (sortMode === "album") {
    list.sort((a, b) => (a.album || "яяя").localeCompare(b.album || "яяя", "ru") || (a.artist || "").localeCompare(b.artist || "", "ru") || (a.title || "").localeCompare(b.title || "", "ru"));
  } else if (sortMode === "title") {
    list.sort((a, b) => (a.title || "").localeCompare(b.title || "", "ru"));
  }
  state.filteredTracks = list;
  renderTracks();
}

librarySearchEl.addEventListener("input", applySearchFilter);

function renderTracks() {
  const list = state.filteredTracks;
  libraryCountEl.textContent =
    state.tracks.length === 0
      ? "Загрузите файлы — Sona сама подберёт обложку, альбом и название"
      : `Треков в медиатеке: ${state.tracks.length}`;

  if (list.length === 0) {
    trackListEl.innerHTML = `<div class="subtitle" style="padding: 18px 4px;">Пока нет треков. Загрузите файл или скачайте музыку во вкладке «Скачать».</div>`;
    return;
  }

  const currentTrack = state.tracks[state.currentIndex];
  trackListEl.innerHTML = list
    .map((t) => {
      const isCurrent = currentTrack && currentTrack.id === t.id;
      const covSrc = t.cover_url
        ? t.cover_url
        : t.cover_filename
        ? `/api/cover/${encodeURIComponent(t.cover_filename)}?v=${t.meta_version || 1}`
        : "";
      const coverHtml = covSrc
        ? `<img src="${escapeHtml(covSrc)}" alt="" decoding="async" />`
        : `<div class="track-cover-fallback">♪</div>`;

      return `
        <div class="track-row ${isCurrent ? "playing" : ""}" data-id="${t.id}">
          <div class="track-cover-box">${coverHtml}</div>
          <div class="track-lines">
            <div class="track-title">${escapeHtml(t.title)}</div>
            <div class="track-album">${escapeHtml(t.album || "")}</div>
          </div>
          <div class="track-right">
            <span class="track-artist-pill" title="${escapeHtml(t.artist)}">${escapeHtml(t.artist)}</span>
            <span class="track-duration">${formatTime(t.duration)}</span>
            <button class="row-action-btn share-track-btn" data-id="${t.id}" title="Отправить / Сохранить с тегами">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/></svg>
            </button>
            <button class="row-action-btn edit-track-btn" data-id="${t.id}" title="Редактировать / Найти обложку">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>
            </button>
            <button class="row-action-btn delete-track-btn" data-id="${t.id}" title="Удалить">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
            </button>
          </div>
        </div>
      `;
    })
    .join("");
}

if (trackListEl && !trackListEl.dataset.boundClick) {
  trackListEl.dataset.boundClick = "1";
  trackListEl.addEventListener("click", (e) => {
    const shareBtn = e.target.closest(".share-track-btn");
    if (shareBtn) {
      e.preventDefault();
      e.stopPropagation();
      const tid = shareBtn.dataset.id;
      if (window.SONA_STANDALONE) {
        fetch(`/api/tracks/${encodeURIComponent(tid)}/share`, { method: "POST" });
      } else {
        fetch(`/api/tracks/${encodeURIComponent(tid)}/copy-clipboard`, { method: "POST" })
          .then((r) => r.json())
          .then((d) => {
            if (uploadStatusEl) {
              uploadStatusEl.textContent = d.ok ? `Скопировано в буфер обмена (${d.filename}) — вставьте через Ctrl+V` : (d.detail || "Не удалось скопировать");
              uploadStatusEl.classList.remove("hidden");
              clearTimeout(window._copyToastTimer);
              window._copyToastTimer = setTimeout(() => uploadStatusEl.classList.add("hidden"), 3500);
            }
          })
          .catch(() => {});
      }
      return;
    }
    const editBtn = e.target.closest(".edit-track-btn");
    if (editBtn) { openEditModal(editBtn.dataset.id); return; }
    const delBtn = e.target.closest(".delete-track-btn");
    if (delBtn) { deleteTrack(delBtn.dataset.id); return; }
    const row = e.target.closest(".track-row");
    if (row) {
      const idx = state.tracks.findIndex((t) => t.id === row.dataset.id);
      if (idx !== -1) playTrackAt(idx);
    }
  });
}

// Dynamic Cover Color Accent for Progress Bar
function applyTrackColors(track) {
  const c1 = (track && track.accent_color) || "#a855f7";
  const c2 = (track && track.accent_secondary) || "#6366f1";
  document.documentElement.style.setProperty("--track-accent", c1);
  document.documentElement.style.setProperty("--track-accent-2", c2);
}

function resetNowPlayingUI() {
  applyTrackColors(null);
  document.getElementById("np-title").textContent = "Выберите трек";
  document.getElementById("np-album").textContent = "";
  document.getElementById("fs-title").textContent = "";
  document.getElementById("fs-album").textContent = "";
  document.getElementById("fs-artist").textContent = "";

  const npCover = document.getElementById("np-cover");
  const npFallback = document.getElementById("np-cover-fallback");
  const fsCover = document.getElementById("fs-cover");
  const fsFallback = document.getElementById("fs-cover-fallback");
  npCover.removeAttribute("src");
  fsCover.removeAttribute("src");
  npCover.classList.add("hidden");
  fsCover.classList.add("hidden");
  npFallback.classList.remove("hidden");
  fsFallback.classList.remove("hidden");

  document.getElementById("progress-fill").style.width = "0%";
  document.getElementById("fs-progress-fill").style.width = "0%";
  document.getElementById("time-display").textContent = "0:00 / 0:00";
  document.getElementById("fs-time-cur").textContent = "0:00";
  document.getElementById("fs-time-tot").textContent = "0:00";
  document.getElementById("icon-play").classList.remove("hidden");
  document.getElementById("icon-pause").classList.add("hidden");
  document.getElementById("fs-icon-play").classList.remove("hidden");
  document.getElementById("fs-icon-pause").classList.add("hidden");

  state.lyricsLines = [];
  state.lyricsSynced = false;
  state.activeLyricIdx = -1;
  const ldBody = document.getElementById("ld-body");
  if (ldBody) ldBody.innerHTML = `<div class="lyrics-empty">Выберите трек для просмотра текста</div>`;
  const fsBody = document.getElementById("fs-lyrics-body");
  if (fsBody) fsBody.innerHTML = `<div class="lyrics-empty">Текст отсутствует</div>`;
  if ("mediaSession" in navigator) {
    navigator.mediaSession.metadata = null;
  }
}

function updateNowPlayingUI(track) {
  if (!track) return;
  applyTrackColors(track);

  document.getElementById("np-title").textContent = track.title;
  document.getElementById("np-album").textContent = track.album || "";
  document.getElementById("fs-title").textContent = track.title;
  document.getElementById("fs-album").textContent = track.album || "";
  document.getElementById("fs-artist").textContent = track.artist || "";
  document.getElementById("fs-source-badge").textContent =
    track.cover_source === "artist_photo" ? "Фото артиста" : "Sona";

  const npCover = document.getElementById("np-cover");
  const npFallback = document.getElementById("np-cover-fallback");
  const fsCover = document.getElementById("fs-cover");
  const fsFallback = document.getElementById("fs-cover-fallback");

  const covUrl = track.cover_url
    ? track.cover_url
    : track.cover_filename
    ? `/api/cover/${encodeURIComponent(track.cover_filename)}?v=${track.meta_version || 1}`
    : "";
  if (covUrl) {
    npCover.src = covUrl;
    fsCover.src = covUrl;
    npCover.classList.remove("hidden");
    fsCover.classList.remove("hidden");
    npFallback.classList.add("hidden");
    fsFallback.classList.add("hidden");
  } else {
    npCover.classList.add("hidden");
    fsCover.classList.add("hidden");
    npFallback.classList.remove("hidden");
    fsFallback.classList.remove("hidden");
  }

  if ("mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: track.title,
      artist: track.artist,
      album: track.album,
      artwork: track.cover_filename
        ? [{ src: `/api/cover/${encodeURIComponent(track.cover_filename)}?v=${track.meta_version || 1}`, sizes: "512x512", type: "image/jpeg" }]
        : [{ src: "/static/icons/icon-512.png", sizes: "512x512", type: "image/png" }],
    });
  }

  document.getElementById("ld-title").textContent = track.title;
  document.getElementById("ld-album").textContent = track.album || "";
  loadTrackLyrics(track.id);
}

function parseLrc(lrcText) {
  const lines = [];
  const regex = /\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]\s*(.*)/;
  for (const raw of (lrcText || "").split(/\r?\n/)) {
    const m = raw.match(regex);
    if (!m) continue;
    const min = parseInt(m[1], 10);
    const sec = parseInt(m[2], 10);
    const msStr = (m[3] || "0").padEnd(3, "0").slice(0, 3);
    const time = min * 60 + sec + parseInt(msStr, 10) / 1000;
    const text = m[4].trim();
    if (text) lines.push({ time, text });
  }
  return lines.sort((a, b) => a.time - b.time);
}

function isFullSyncedLyrics(parsed, duration) {
  if (!parsed || parsed.length < 4) return false;
  const dur = Number(duration) || 0;
  if (dur >= 30) {
    const span = parsed[parsed.length - 1].time - parsed[0].time;
    const minSpan = Math.max(20, dur * 0.30);
    if (span < minSpan) return false;
  }
  return true;
}

async function loadTrackLyrics(trackId) {
  state.lyricsLines = [];
  state.lyricsSynced = false;
  state.activeLyricIdx = -1;
  renderLyricsContainers(`<div class="lyrics-empty">Поиск текста песни...</div>`);

  try {
    const res = await fetch(`/api/tracks/${encodeURIComponent(trackId)}/lyrics`);
    const data = await res.json();
    const cur = state.tracks[state.currentIndex];
    if (!cur || cur.id !== trackId) return;

    if (data.synced_lyrics) {
      const parsed = parseLrc(data.synced_lyrics);
      if (isFullSyncedLyrics(parsed, cur.duration || audio.duration || 0)) {
        state.lyricsLines = parsed;
        state.lyricsSynced = true;
        renderSyncedLyrics();
        return;
      }
    }
    renderLyricsContainers(`<div class="lyrics-empty">Синхронизированный текст для этой песни не найден</div>`);
  } catch {
    renderLyricsContainers(`<div class="lyrics-empty">Не удалось загрузить текст</div>`);
  }
}

function renderLyricsContainers(html) {
  document.getElementById("ld-body").innerHTML = html;
  document.getElementById("fs-lyrics-body").innerHTML = html;
}

function splitIntoSyllables(text) {
  // Split text into natural syllable/space chunks for smooth Russian & English karaoke highlighting
  const tokens = text.split(/(\s+)/);
  const chunks = [];
  const vowels = /[аеёиоуыэюяaeiouy]/i;
  for (const tok of tokens) {
    if (!tok || /^\s+$/.test(tok)) {
      if (tok) chunks.push(tok);
      continue;
    }
    let buf = "";
    for (let i = 0; i < tok.length; i++) {
      buf += tok[i];
      if (vowels.test(tok[i]) && i < tok.length - 1) {
        // Keep trailing soft/hard sign or single consonant before next vowel cleanly
        const next = tok[i + 1];
        if (!vowels.test(next) && i + 2 < tok.length && vowels.test(tok[i + 2])) {
          chunks.push(buf);
          buf = "";
        } else if (vowels.test(next)) {
          chunks.push(buf);
          buf = "";
        }
      }
    }
    if (buf) chunks.push(buf);
  }
  return chunks;
}

function renderSyncedLyrics() {
  const sylMode = settingsState.syllable_lyrics !== false;
  const html = state.lyricsLines
    .map((l, idx) => {
      if (!sylMode) {
        return `<div class="lyric-line" data-idx="${idx}" data-time="${l.time}">${escapeHtml(l.text)}</div>`;
      }
      const syls = splitIntoSyllables(l.text);
      const inner = syls.map((s, si) => `<span class="syl" data-si="${si}">${escapeHtml(s)}</span>`).join("");
      return `<div class="lyric-line syllable-mode" data-idx="${idx}" data-time="${l.time}">${inner}</div>`;
    })
    .join("");
  renderLyricsContainers(html);

  document.querySelectorAll(".lyric-line[data-time]").forEach((el) => {
    el.addEventListener("click", () => {
      audio.currentTime = parseFloat(el.dataset.time);
      if (audio.paused) audio.play().catch(() => {});
    });
  });
}

function syncActiveLyric(curTime) {
  if (!state.lyricsSynced || state.lyricsLines.length === 0) return;
  let active = -1;
  for (let i = 0; i < state.lyricsLines.length; i++) {
    if (curTime >= state.lyricsLines[i].time - 0.12) active = i;
    else break;
  }

  const sylMode = settingsState.syllable_lyrics !== false;
  let progressRatio = 1;
  if (sylMode && active >= 0) {
    const startT = state.lyricsLines[active].time;
    const endT = active + 1 < state.lyricsLines.length ? state.lyricsLines[active + 1].time : (audio.duration || startT + 4);
    const rawSpan = Math.max(0.35, endT - startT);
    const lineWords = (state.lyricsLines[active].text || "").trim().split(/\s+/).filter(Boolean).length || 1;
    // Clamp vocal span so long instrumental gaps don't over-stretch syllable highlights
    const vocalSpan = Math.min(rawSpan, Math.max(1.1, lineWords * 0.45));
    // Slight vocal lead-in (+0.08s) so syllable glow tracks the voice smoothly
    progressRatio = Math.max(0, Math.min(1, (curTime + 0.08 - startT) / vocalSpan));
  }

  const lineChanged = active !== state.activeLyricIdx;
  state.activeLyricIdx = active;

  ["ld-body", "fs-lyrics-body"].forEach((containerId) => {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.querySelectorAll(".lyric-line").forEach((el, idx) => {
      const isAct = idx === active;
      if (lineChanged) {
        el.classList.toggle("active", isAct);
        el.classList.toggle("near", Math.abs(idx - active) === 1);
        if (isAct && !container.closest(".hidden")) {
          const targetTop = Math.max(0, el.offsetTop - container.clientHeight * 0.42 + el.clientHeight * 0.5);
          container.scrollTo({ top: targetTop, behavior: "smooth" });
        }
      }
      if (sylMode) {
        const syls = Array.from(el.querySelectorAll(".syl"));
        if (idx < active) {
          syls.forEach((s) => s.classList.add("lit"));
        } else if (idx > active) {
          syls.forEach((s) => s.classList.remove("lit"));
        } else {
          // Weight timing by non-whitespace syllable length for natural voice pacing
          const weights = syls.map((s) => (/^\s+$/.test(s.textContent) ? 0.25 : Math.max(1, s.textContent.length)));
          const totalW = weights.reduce((a, b) => a + b, 0) || 1;
          const targetW = progressRatio * totalW;
          let acc = 0;
          syls.forEach((s, si) => {
            acc += weights[si];
            s.classList.toggle("lit", acc - weights[si] * 0.6 <= targetW);
          });
        }
      }
    });
  });
}

let rafLyricId = null;
function startLyricRaf() {
  if (rafLyricId) return;
  const tick = () => {
    if (!audio.paused) {
      syncActiveLyric(audio.currentTime || 0);
      rafLyricId = requestAnimationFrame(tick);
    } else {
      rafLyricId = null;
    }
  };
  rafLyricId = requestAnimationFrame(tick);
}

// Sidebar collapse / expand toggle
const sidebarEl = document.querySelector(".sidebar");
const sidebarToggleBtn = document.getElementById("sidebar-toggle-btn");
const arrowLeft = document.getElementById("sidebar-arrow-left");
const arrowRight = document.getElementById("sidebar-arrow-right");

function applySidebarCollapsed(collapsed) {
  sidebarEl.classList.toggle("collapsed", collapsed);
  arrowLeft.classList.toggle("hidden", collapsed);
  arrowRight.classList.toggle("hidden", !collapsed);
  sidebarToggleBtn.title = collapsed ? "Развернуть панель" : "Свернуть панель";
  localStorage.setItem("sona_sidebar_collapsed", collapsed ? "1" : "0");
}

if (localStorage.getItem("sona_sidebar_collapsed") === "1") {
  applySidebarCollapsed(true);
}
sidebarToggleBtn.addEventListener("click", () => {
  applySidebarCollapsed(!sidebarEl.classList.contains("collapsed"));
});

async function playTrackAt(index) {
  if (index < 0 || index >= state.tracks.length) return;
  state.previewTrack = null;
  state.currentIndex = index;
  const track = state.tracks[index];
  if (window.SonaStandalone) {
    audio.src = await window.SonaStandalone.resolveAudioSrc(track);
  } else {
    audio.src = track.audio_url || `/api/stream/${encodeURIComponent(track.id)}`;
  }
  audio.play().catch(() => {});
  updateNowPlayingUI(track);
  if (trackListEl) {
    trackListEl.querySelectorAll(".track-row.playing").forEach((el) => el.classList.remove("playing"));
    const activeRow = trackListEl.querySelector(`.track-row[data-id="${CSS.escape(track.id)}"]`);
    if (activeRow) activeRow.classList.add("playing");
  }
}

function togglePlay() {
  if (state.currentIndex === -1 && !state.previewTrack && state.tracks.length > 0) {
    playTrackAt(0);
    return;
  }
  if (audio.paused) {
    audio.play().catch(() => {});
  } else {
    audio.pause();
  }
}

function nextTrack() {
  if (state.tracks.length === 0) return;
  if (state.shuffle) {
    const rnd = Math.floor(Math.random() * state.tracks.length);
    playTrackAt(rnd);
  } else {
    playTrackAt((state.currentIndex + 1) % state.tracks.length);
  }
}

function prevTrack() {
  if (state.tracks.length === 0) return;
  if (audio.currentTime > 3) {
    audio.currentTime = 0;
    return;
  }
  const idx = (state.currentIndex - 1 + state.tracks.length) % state.tracks.length;
  playTrackAt(idx);
}

audio.addEventListener("play", () => {
  state.isPlaying = true;
  document.getElementById("icon-play").classList.add("hidden");
  document.getElementById("icon-pause").classList.remove("hidden");
  document.getElementById("fs-icon-play").classList.add("hidden");
  document.getElementById("fs-icon-pause").classList.remove("hidden");
  startLyricRaf();
});

audio.addEventListener("pause", () => {
  state.isPlaying = false;
  document.getElementById("icon-play").classList.remove("hidden");
  document.getElementById("icon-pause").classList.add("hidden");
  document.getElementById("fs-icon-play").classList.remove("hidden");
  document.getElementById("fs-icon-pause").classList.add("hidden");
});

audio.addEventListener("timeupdate", () => {
  const cur = audio.currentTime || 0;
  const dur = audio.duration || 0;
  const pct = dur > 0 ? (cur / dur) * 100 : 0;
  document.getElementById("progress-fill").style.width = `${pct}%`;
  document.getElementById("fs-progress-fill").style.width = `${pct}%`;
  document.getElementById("time-display").textContent = `${formatTime(cur)} / ${formatTime(dur)}`;
  document.getElementById("fs-time-cur").textContent = formatTime(cur);
  document.getElementById("fs-time-tot").textContent = formatTime(dur);
  syncActiveLyric(cur);
});

audio.addEventListener("ended", () => {
  if (state.repeat) {
    audio.currentTime = 0;
    audio.play().catch(() => {});
  } else {
    nextTrack();
  }
});

let isDraggingProgress = false;
function seekFromClientX(clientX, el, applyAudio = true) {
  if (!audio.duration) return;
  const rect = el.getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
  const pct = ratio * 100;
  document.getElementById("progress-fill").style.width = `${pct}%`;
  document.getElementById("fs-progress-fill").style.width = `${pct}%`;
  if (applyAudio) audio.currentTime = ratio * audio.duration;
}

function bindDraggableSlider(el) {
  if (!el) return;
  let dragging = false;
  el.addEventListener("pointerdown", (e) => {
    dragging = true;
    isDraggingProgress = true;
    if (el.setPointerCapture) try { el.setPointerCapture(e.pointerId); } catch {}
    seekFromClientX(e.clientX, el, true);
  });
  el.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    seekFromClientX(e.clientX, el, true);
  });
  const endDrag = (e) => {
    if (!dragging) return;
    dragging = false;
    isDraggingProgress = false;
    seekFromClientX(e.clientX, el, true);
  };
  el.addEventListener("pointerup", endDrag);
  el.addEventListener("pointercancel", endDrag);
}

bindDraggableSlider(document.getElementById("progress-wrap"));
bindDraggableSlider(document.getElementById("fs-progress-wrap"));

document.getElementById("btn-play").addEventListener("click", togglePlay);
document.getElementById("fs-play").addEventListener("click", togglePlay);
document.getElementById("btn-next").addEventListener("click", nextTrack);
document.getElementById("fs-next").addEventListener("click", nextTrack);
document.getElementById("btn-prev").addEventListener("click", prevTrack);
document.getElementById("fs-prev").addEventListener("click", prevTrack);

function toggleShuffle() {
  state.shuffle = !state.shuffle;
  document.getElementById("btn-shuffle").classList.toggle("active", state.shuffle);
  document.getElementById("fs-shuffle").classList.toggle("active", state.shuffle);
}

function toggleRepeat() {
  state.repeat = !state.repeat;
  document.getElementById("btn-repeat").classList.toggle("active", state.repeat);
  document.getElementById("fs-repeat").classList.toggle("active", state.repeat);
}

document.getElementById("btn-shuffle").addEventListener("click", toggleShuffle);
document.getElementById("fs-shuffle").addEventListener("click", toggleShuffle);
document.getElementById("btn-repeat").addEventListener("click", toggleRepeat);
document.getElementById("fs-repeat").addEventListener("click", toggleRepeat);

const volSlider = document.getElementById("volume-slider");
const savedVol = localStorage.getItem("sona_volume");
if (savedVol !== null) {
  const v = Math.max(0, Math.min(1, parseFloat(savedVol)));
  audio.volume = v;
  volSlider.value = String(v);
} else {
  audio.volume = parseFloat(volSlider.value);
}

volSlider.addEventListener("input", (e) => {
  const v = parseFloat(e.target.value);
  audio.volume = v;
  localStorage.setItem("sona_volume", String(v));
});

if ("mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("play", () => audio.play());
  navigator.mediaSession.setActionHandler("pause", () => audio.pause());
  navigator.mediaSession.setActionHandler("previoustrack", prevTrack);
  navigator.mediaSession.setActionHandler("nexttrack", nextTrack);
}

// Fullscreen Player Toggle + Swipe-Down to Close on Phone
const fsPlayerEl = document.getElementById("fullscreen-player");
document.getElementById("open-fullscreen-btn").addEventListener("click", (e) => {
  if (e.target.closest("button")) return;
  if (state.currentIndex === -1 && !state.previewTrack) return;
  fsPlayerEl.style.transform = "";
  fsPlayerEl.classList.remove("hidden");
});
document.getElementById("close-fullscreen-btn").addEventListener("click", () => {
  fsPlayerEl.classList.add("hidden");
});
document.getElementById("fs-edit-btn").addEventListener("click", () => {
  const t = state.tracks[state.currentIndex];
  if (t) openEditModal(t.id);
});

(function bindSwipeDownClose(el, onClose) {
  let startY = 0, curY = 0, swiping = false;
  el.addEventListener("touchstart", (e) => {
    if (e.target.closest(".progress-track, input, button, .lyrics-scroll, .info-sheet-body")) return;
    startY = e.touches[0].clientY;
    curY = 0;
    swiping = true;
    el.style.transition = "none";
  }, { passive: true });
  el.addEventListener("touchmove", (e) => {
    if (!swiping) return;
    const dy = e.touches[0].clientY - startY;
    if (dy > 0) {
      curY = dy;
      el.style.transform = `translateY(${dy}px)`;
    }
  }, { passive: true });
  el.addEventListener("touchend", () => {
    if (!swiping) return;
    swiping = false;
    el.style.transition = "";
    if (curY > 75) {
      el.style.transform = "translateY(100%)";
      setTimeout(() => { onClose(); el.style.transform = ""; }, 180);
    } else {
      el.style.transform = "";
    }
  });
})(fsPlayerEl, () => fsPlayerEl.classList.add("hidden"));

// Lyrics Toggles (Desktop Drawer + Fullscreen Sheet)
const lyricsDrawer = document.getElementById("lyrics-drawer");
const btnLyrics = document.getElementById("btn-lyrics");
btnLyrics.addEventListener("click", () => {
  const willOpen = lyricsDrawer.classList.contains("hidden");
  lyricsDrawer.classList.toggle("hidden", !willOpen);
  btnLyrics.classList.toggle("active", willOpen);
});
document.getElementById("close-lyrics-drawer").addEventListener("click", () => {
  lyricsDrawer.classList.add("hidden");
  btnLyrics.classList.remove("active");
});

const fsLyricsToggle = document.getElementById("fs-lyrics-toggle");
fsLyricsToggle.addEventListener("click", () => {
  state.fsLyricsOpen = !state.fsLyricsOpen;
  fsLyricsToggle.classList.toggle("active", state.fsLyricsOpen);
  document.getElementById("fs-cover-stage").classList.toggle("hidden", state.fsLyricsOpen);
  document.getElementById("fs-lyrics-stage").classList.toggle("hidden", !state.fsLyricsOpen);
});

// Upload Files
async function uploadFiles(files) {
  if (!files || files.length === 0) return;
  uploadStatusEl.classList.remove("hidden");
  uploadStatusEl.textContent = `Загрузка и подбор обложек для ${files.length} файл(ов)...`;

  const formData = new FormData();
  for (const f of files) {
    formData.append("files", f);
  }

  try {
    const res = await fetch("/api/upload", { method: "POST", body: formData });
    if (!res.ok) throw new Error("Ошибка загрузки");
    const data = await res.json();
    uploadStatusEl.textContent = `Готово! Добавлено треков: ${data.added.length}`;
    await loadLibrary();
    setTimeout(() => uploadStatusEl.classList.add("hidden"), 3500);
  } catch (err) {
    uploadStatusEl.textContent = `Ошибка: ${err.message}`;
  }
}

fileInputEl.addEventListener("change", (e) => {
  uploadFiles(e.target.files);
  e.target.value = "";
});

dropZoneEl.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZoneEl.classList.add("dragover");
});
dropZoneEl.addEventListener("dragleave", () => dropZoneEl.classList.remove("dragover"));
dropZoneEl.addEventListener("drop", (e) => {
  e.preventDefault();
  dropZoneEl.classList.remove("dragover");
  uploadFiles(e.dataTransfer.files);
});

// Edit / Rematch Modal
const editModal = document.getElementById("edit-modal");
function openEditModal(trackId) {
  const t = state.tracks.find((x) => x.id === trackId);
  if (!t) return;
  document.getElementById("edit-id").value = t.id;
  document.getElementById("edit-title").value = t.title;
  document.getElementById("edit-album").value = t.album;
  document.getElementById("edit-artist").value = t.artist;
  editModal.classList.remove("hidden");
}

document.getElementById("edit-cancel").addEventListener("click", () => editModal.classList.add("hidden"));

document.getElementById("edit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = document.getElementById("edit-id").value;
  const res = await fetch(`/api/tracks/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: document.getElementById("edit-title").value,
      album: document.getElementById("edit-album").value,
      artist: document.getElementById("edit-artist").value,
    }),
  });
  if (res.ok) {
    editModal.classList.add("hidden");
    await loadLibrary();
    const cur = state.tracks[state.currentIndex];
    if (cur && cur.id === id) updateNowPlayingUI(cur);
  }
});

document.getElementById("rematch-btn").addEventListener("click", async () => {
  const id = document.getElementById("edit-id").value;
  const q = `${document.getElementById("edit-artist").value} ${document.getElementById("edit-title").value}`.trim();
  const btn = document.getElementById("rematch-btn");
  btn.textContent = "Поиск...";
  btn.disabled = true;
  try {
    const res = await fetch(`/api/tracks/${id}/rematch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: q }),
    });
    if (res.ok) {
      editModal.classList.add("hidden");
      await loadLibrary();
      const cur = state.tracks[state.currentIndex];
      if (cur && cur.id === id) updateNowPlayingUI(cur);
    }
  } finally {
    btn.textContent = "Найти обложку заново";
    btn.disabled = false;
  }
});

async function deleteTrack(trackId) {
  await fetch(`/api/tracks/${trackId}`, { method: "DELETE" });
  const cur = state.tracks[state.currentIndex];
  if (cur && cur.id === trackId) {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    state.currentIndex = -1;
    state.isPlaying = false;
    resetNowPlayingUI();
  }
  await loadLibrary();
}

// Web Search & Download
const scResultsEl = document.getElementById("sc-results");
const downloadJobsEl = document.getElementById("download-jobs");
let lastSearchData = { artist: null, results: [] };
let showCoversInSearch = false;

function isCoverItem(item) {
  const s = `${item.title || ""} ${item.artist || ""}`.toLowerCase();
  return /\b(?:cover|кавер)\b/i.test(s);
}

function renderSearchResults() {
  const allItems = lastSearchData.results || [];
  const items = showCoversInSearch ? allItems : allItems.filter((x) => !isCoverItem(x));
  const artistCard = lastSearchData.artist || null;

  if (items.length === 0 && !artistCard) {
    scResultsEl.innerHTML = `<div class="subtitle">Ничего не найдено</div>`;
    return;
  }

  let html = "";
  if (lastSearchData.album) {
    const alb = lastSearchData.album;
    html += `
      <div class="artist-banner">
        <img src="${escapeHtml(alb.cover_url || "/static/icons/icon-192.png")}" alt="" />
        <div>
          <div class="artist-banner-title">${escapeHtml(alb.title)}</div>
          <div class="artist-banner-sub">${escapeHtml(alb.artist || "Альбом")} · песен в альбоме: ${items.length}</div>
        </div>
      </div>
    `;
  } else if (artistCard) {
    html += `
      <div class="artist-banner">
        <img src="${escapeHtml(artistCard.picture || "/static/icons/icon-192.png")}" alt="" />
        <div>
          <div class="artist-banner-title">${escapeHtml(artistCard.name)}</div>
          <div class="artist-banner-sub">Исполнитель · найдено песен: ${items.length}</div>
        </div>
      </div>
    `;
  }

  html += items
    .map(
      (item, i) => `
    <div class="sc-card">
      <img src="${escapeHtml(item.thumbnail || "/static/icons/icon-192.png")}" alt="" />
      <div class="sc-meta">
        <div class="sc-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</div>
        <div class="sc-artist">${escapeHtml(item.source || "SoundCloud")} · ${escapeHtml(item.artist)} · ${formatTime(item.duration)}</div>
      </div>
      <div style="display:flex;gap:6px;flex-shrink:0;">
        <button class="btn-secondary sc-preview-btn" data-idx="${i}" title="Прослушать">▶</button>
        <button class="btn-primary sc-dl-btn" data-idx="${i}">Скачать</button>
      </div>
    </div>
  `
    )
    .join("");
  scResultsEl.innerHTML = html;

  scResultsEl.querySelectorAll(".sc-preview-btn").forEach((btn) => {
    btn.addEventListener("click", () => toggleSearchPreview(btn, items[parseInt(btn.dataset.idx, 10)]));
  });

  scResultsEl.querySelectorAll(".sc-dl-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = items[parseInt(btn.dataset.idx, 10)];
      startDownloadJob({
        url: item.url,
        title: item.title,
        artist: item.artist,
        thumbnail: item.thumbnail,
      });
    });
  });
}

let previewBtnActive = null;

async function toggleSearchPreview(btn, item) {
  if (previewBtnActive === btn && !audio.paused) {
    audio.pause();
    btn.textContent = "▶";
    previewBtnActive = null;
    return;
  }
  if (previewBtnActive) previewBtnActive.textContent = "▶";
  previewBtnActive = btn;
  btn.textContent = "⏳";

  try {
    let streamUrl = item.preview_url || "";
    if (!streamUrl) {
      const r = await fetch(`/api/preview?url=${encodeURIComponent(item.url)}`);
      if (!r.ok) throw new Error("Не удалось загрузить превью");
      const d = await r.json();
      streamUrl = d.stream_url;
    }
    state.currentIndex = -1;
    state.previewTrack = {
      id: "_preview",
      title: item.title || "Без названия",
      artist: item.artist || "Неизвестный исполнитель",
      album: item.album || "",
      cover_url: item.thumbnail || "",
      source: item.source || "Онлайн",
      synced_lyrics: "",
      plain_lyrics: "",
    };
    audio.src = streamUrl;
    await audio.play();
    btn.textContent = "⏸";
    updateNowPlayingUI(state.previewTrack);
  } catch {
    btn.textContent = "▶";
    previewBtnActive = null;
  }
}

// Cover Image Search in Download Tab
const coverSearchBtn = document.getElementById("cover-search-btn");
const coverSearchInput = document.getElementById("cover-search-input");
if (coverSearchBtn && coverSearchInput) {
  coverSearchBtn.addEventListener("click", () => coverSearchInput.click());
  coverSearchInput.addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    scResultsEl.innerHTML = `<div class="subtitle">Поиск по обложке...</div>`;
    try {
      const fd = new FormData();
      fd.append("image", file);
      const res = await fetch("/api/search-by-cover", { method: "POST", body: fd });
      lastSearchData = await res.json();
      renderSearchResults();
    } catch (err) {
      scResultsEl.innerHTML = `<div class="subtitle">Ошибка поиска по обложке: ${escapeHtml(err.message)}</div>`;
    }
    coverSearchInput.value = "";
  });
}

document.querySelectorAll(".filter-chip[data-cover-mode]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".filter-chip[data-cover-mode]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    showCoversInSearch = btn.dataset.coverMode === "with-covers";
    if ((lastSearchData.results || []).length > 0 || lastSearchData.artist) {
      renderSearchResults();
    }
  });
});

document.getElementById("sc-search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = document.getElementById("sc-query").value.trim();
  if (!q) return;
  scResultsEl.innerHTML = `<div class="subtitle">Поиск по всем площадкам...</div>`;
  try {
    const res = await fetch(`/api/sc/search?q=${encodeURIComponent(q)}`);
    lastSearchData = await res.json();
    renderSearchResults();
  } catch (err) {
    scResultsEl.innerHTML = `<div class="subtitle">Ошибка поиска: ${escapeHtml(err.message)}</div>`;
  }
});

document.getElementById("url-download-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const urlInput = document.getElementById("direct-url");
  const url = urlInput.value.trim();
  if (!url) return;
  startDownloadJob({ url });
  urlInput.value = "";
});

async function startDownloadJob(payload) {
  const res = await fetch("/api/download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const jobEl = document.createElement("div");
    jobEl.className = "job-item";
    jobEl.innerHTML = `<span>${escapeHtml(payload.title || payload.url)}</span><span>${escapeHtml(err.detail || "Ошибка")}</span>`;
    downloadJobsEl.prepend(jobEl);
    return;
  }
  const { job_id } = await res.json();

  const jobEl = document.createElement("div");
  jobEl.className = "job-item";
  jobEl.innerHTML = `<span>${escapeHtml(payload.title || payload.url)}</span><span>В очереди...</span>`;
  downloadJobsEl.prepend(jobEl);

  const timer = setInterval(async () => {
    const jr = await fetch(`/api/jobs/${job_id}`);
    const job = await jr.json();
    const statusSpan = jobEl.lastElementChild;
    if (job.status === "downloading") {
      statusSpan.textContent = "Скачивание...";
    } else if (job.status === "processing") {
      statusSpan.textContent = "Подбор обложки и альбома...";
    } else if (job.status === "done") {
      clearInterval(timer);
      statusSpan.textContent = "Готово ✓";
      await loadLibrary();
    } else if (job.status === "error") {
      clearInterval(timer);
      statusSpan.textContent = `Ошибка: ${job.error || "не удалось скачать"}`;
    }
  }, 1000);
}

// Settings & Device Scan
const settingsState = {
  auto_scan_device: false,
  scan_folders: [],
  theme_hue: 270,
  auto_generate_lyrics: true,
  syllable_lyrics: true,
  font_family: "default",
};

const FONT_OPTIONS = [
  { id: "default", name: "Обычный", css: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif' },
  { id: "comfortaa", name: "Comfortaa (мягкий)", css: '"Comfortaa", sans-serif' },
  { id: "montserrat", name: "Montserrat (геометрия)", css: '"Montserrat", sans-serif' },
  { id: "manrope", name: "Manrope (современный)", css: '"Manrope", sans-serif' },
  { id: "rubik", name: "Rubik (округлый)", css: '"Rubik", sans-serif' },
  { id: "jura", name: "Jura (техно)", css: '"Jura", sans-serif' },
  { id: "oswald", name: "Oswald (высокий)", css: '"Oswald", sans-serif' },
  { id: "russo", name: "Russo One (мощный)", css: '"Russo One", sans-serif' },
  { id: "playfair", name: "Playfair Display (журнальный)", css: '"Playfair Display", serif' },
  { id: "cormorant", name: "Cormorant (элегантный)", css: '"Cormorant Garamond", serif' },
  { id: "poiret", name: "Poiret One (арт-деко)", css: '"Poiret One", cursive' },
  { id: "neucha", name: "Neucha (рукописный)", css: '"Neucha", cursive' },
  { id: "caveat", name: "Caveat (живой почерк)", css: '"Caveat", cursive' },
  { id: "badscript", name: "Bad Script (перо)", css: '"Bad Script", cursive' },
  { id: "marck", name: "Marck Script (каллиграфия)", css: '"Marck Script", cursive' },
  { id: "pacifico", name: "Pacifico (ретро-кисть)", css: '"Pacifico", cursive' },
  { id: "lobster", name: "Lobster (винтажный)", css: '"Lobster", cursive' },
];

function applyAppFont(fontId) {
  const opt = FONT_OPTIONS.find((f) => f.id === fontId) || FONT_OPTIONS[0];
  document.documentElement.style.setProperty("--app-font", opt.css);
  localStorage.setItem("sona_font", opt.id);
  const lbl = document.getElementById("font-current-label");
  if (lbl) lbl.textContent = opt.name;
  document.querySelectorAll(".font-option").forEach((el) => {
    el.classList.toggle("active", el.dataset.fontId === opt.id);
  });
}

function initFontDropdown() {
  const wrap = document.getElementById("font-dropdown");
  const btn = document.getElementById("font-dropdown-btn");
  const menu = document.getElementById("font-dropdown-menu");
  if (!wrap || !btn || !menu) return;

  menu.innerHTML = FONT_OPTIONS.map(
    (f) => `<button type="button" class="font-option" data-font-id="${f.id}" style="font-family:${escapeHtml(f.css)}">${escapeHtml(f.name)}</button>`
  ).join("");

  menu.querySelectorAll(".font-option").forEach((optBtn) => {
    optBtn.addEventListener("click", async () => {
      const fid = optBtn.dataset.fontId;
      applyAppFont(fid);
      menu.classList.add("hidden");
      wrap.classList.remove("open");
      await saveSettings({ font_family: fid });
    });
  });

  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const isHidden = menu.classList.toggle("hidden");
    wrap.classList.toggle("open", !isHidden);
  });

  document.addEventListener("click", (e) => {
    if (!wrap.contains(e.target)) {
      menu.classList.add("hidden");
      wrap.classList.remove("open");
    }
  });
}

initFontDropdown();
const savedFont = localStorage.getItem("sona_font");
if (savedFont) applyAppFont(savedFont);

let hueRaf = null;
function applyThemeHue(hue, persist = true) {
  if (hueRaf) cancelAnimationFrame(hueRaf);
  hueRaf = requestAnimationFrame(() => {
    document.documentElement.style.setProperty("--theme-hue", String(hue));
    if (persist) localStorage.setItem("sona_theme_hue", String(hue));
    hueRaf = null;
  });
}

const savedHue = localStorage.getItem("sona_theme_hue");
if (savedHue !== null) applyThemeHue(parseInt(savedHue, 10));

function applyShowUploadBox(show) {
  const dz = document.getElementById("drop-zone");
  if (dz) dz.classList.toggle("hidden", show === false);
  localStorage.setItem("sona_show_upload_box", show === false ? "0" : "1");
}

const savedShowUpload = localStorage.getItem("sona_show_upload_box");
if (savedShowUpload === "0") applyShowUploadBox(false);

async function loadSettings() {
  const res = await fetch("/api/settings");
  const data = await res.json();
  Object.assign(settingsState, data.settings || {});
  document.getElementById("setting-auto-scan").checked = !!settingsState.auto_scan_device;
  document.getElementById("setting-auto-lyrics").checked = settingsState.auto_generate_lyrics !== false;
  document.getElementById("setting-syllable-lyrics").checked = settingsState.syllable_lyrics !== false;
  const showUpload = settingsState.show_upload_box !== false;
  const showUploadEl = document.getElementById("setting-show-upload-box");
  if (showUploadEl) showUploadEl.checked = showUpload;
  applyShowUploadBox(showUpload);
  const hue = settingsState.theme_hue ?? 270;
  document.getElementById("setting-theme-hue").value = String(hue);
  applyThemeHue(hue);
  applyAppFont(settingsState.font_family || localStorage.getItem("sona_font") || "default");
  renderScanFolders();
  document.getElementById("scan-status-text").textContent = data.scan_running
    ? "Идёт сканирование устройства..."
    : "";
}

function renderScanFolders() {
  const listEl = document.getElementById("scan-folders-list");
  if (!settingsState.scan_folders || settingsState.scan_folders.length === 0) {
    listEl.innerHTML = `<span class="subtitle">Папки не выбраны</span>`;
    return;
  }
  listEl.innerHTML = settingsState.scan_folders
    .map(
      (f, i) => `
      <span class="folder-chip">
        <span>${escapeHtml(f)}</span>
        <button type="button" data-idx="${i}" title="Убрать">&times;</button>
      </span>
    `
    )
    .join("");
  listEl.querySelectorAll("button[data-idx]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      settingsState.scan_folders.splice(parseInt(btn.dataset.idx, 10), 1);
      await saveSettings({ scan_folders: settingsState.scan_folders });
      renderScanFolders();
    });
  });
}

async function saveSettings(patch) {
  const res = await fetch("/api/settings", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  const data = await res.json();
  Object.assign(settingsState, data.settings || {});
}

document.getElementById("setting-auto-scan").addEventListener("change", async (e) => {
  await saveSettings({ auto_scan_device: e.target.checked });
  document.getElementById("scan-status-text").textContent = e.target.checked
    ? "Автоподбор с устройства включён"
    : "Автоподбор с устройства отключён";
  if (e.target.checked) {
    setTimeout(loadLibrary, 1500);
  }
});

document.getElementById("setting-auto-lyrics").addEventListener("change", async (e) => {
  await saveSettings({ auto_generate_lyrics: e.target.checked });
});

document.getElementById("setting-syllable-lyrics").addEventListener("change", async (e) => {
  await saveSettings({ syllable_lyrics: e.target.checked });
  if (state.lyricsSynced) renderSyncedLyrics();
});

document.getElementById("setting-show-upload-box")?.addEventListener("change", async (e) => {
  applyShowUploadBox(e.target.checked);
  await saveSettings({ show_upload_box: e.target.checked });
});

document.getElementById("setting-theme-hue").addEventListener("input", (e) => {
  applyThemeHue(parseInt(e.target.value, 10), false);
});

document.getElementById("setting-theme-hue").addEventListener("change", async (e) => {
  const h = parseInt(e.target.value, 10);
  localStorage.setItem("sona_theme_hue", String(h));
  await saveSettings({ theme_hue: h });
});

document.getElementById("reset-theme-hue").addEventListener("click", async () => {
  document.getElementById("setting-theme-hue").value = "270";
  applyThemeHue(270);
  await saveSettings({ theme_hue: 270 });
});

document.getElementById("add-folder-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const inp = document.getElementById("new-folder-input");
  const folder = inp.value.trim();
  if (!folder) return;
  if (!settingsState.scan_folders.includes(folder)) {
    settingsState.scan_folders.push(folder);
    await saveSettings({ scan_folders: settingsState.scan_folders });
    renderScanFolders();
  }
  inp.value = "";
});

document.getElementById("pick-folder-btn").addEventListener("click", async () => {
  const res = await fetch("/api/pick-folder", { method: "POST" });
  const data = await res.json();
  if (data.settings) {
    Object.assign(settingsState, data.settings);
    renderScanFolders();
  }
});

document.getElementById("scan-now-btn").addEventListener("click", async () => {
  const statusEl = document.getElementById("scan-status-text");
  const res = await fetch("/api/scan-device", { method: "POST" });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    statusEl.textContent = err.detail || "Включите переключатель выше для сканирования";
    return;
  }
  statusEl.textContent = "Сканирование запущено...";
  setTimeout(async () => {
    await loadLibrary();
    statusEl.textContent = "Медиатека обновлена ✓";
  }, 2500);
});

let scanPollTimer = null;

function setScanBtnMode(mode) {
  const btn = document.getElementById("btn-scan-device-inline");
  btn.dataset.mode = mode;
  if (mode === "scanning") {
    btn.textContent = "Стоп";
  } else if (mode === "paused") {
    btn.textContent = "Продолжить";
  } else {
    btn.textContent = "Найти в устройстве";
  }
}

document.getElementById("btn-scan-device-inline").addEventListener("click", async () => {
  const btn = document.getElementById("btn-scan-device-inline");
  const mode = btn.dataset.mode || "idle";

  if (mode === "scanning") {
    await fetch("/api/scan-device/stop", { method: "POST" });
    setScanBtnMode("paused");
    uploadStatusEl.textContent = "Поиск приостановлен. Нажмите «Продолжить», чтобы возобновить.";
    return;
  }

  setScanBtnMode("scanning");
  uploadStatusEl.classList.remove("hidden");
  uploadStatusEl.textContent = "Поиск песен на устройстве и подбор обложек, названий и артистов...";

  try {
    await fetch("/api/scan-device?force=true", { method: "POST" });
    if (scanPollTimer) clearInterval(scanPollTimer);
    scanPollTimer = setInterval(async () => {
      try {
        const res = await fetch("/api/settings");
        const data = await res.json();
        await loadLibrary();
        if (!data.scan_running) {
          clearInterval(scanPollTimer);
          scanPollTimer = null;
          if (data.scan_paused) {
            setScanBtnMode("paused");
            uploadStatusEl.textContent = "Поиск приостановлен. Нажмите «Продолжить», чтобы возобновить.";
          } else {
            setScanBtnMode("idle");
            uploadStatusEl.textContent =
              data.last_added > 0
                ? `Готово! Добавлено треков: ${data.last_added}`
                : "Все подходящие песни с устройства уже в медиатеке ✓";
            setTimeout(() => uploadStatusEl.classList.add("hidden"), 4000);
          }
        }
      } catch {
        clearInterval(scanPollTimer);
        scanPollTimer = null;
        setScanBtnMode("idle");
      }
    }, 1000);
  } catch (err) {
    setScanBtnMode("idle");
    uploadStatusEl.textContent = `Ошибка сканирования: ${err.message}`;
  }
});

loadLibrary();

// Auto-check for app updates every 5 hours
const UPDATE_INTERVAL_MS = 5 * 60 * 60 * 1000;

function renderUpdateStatus(info) {
  const desc = document.getElementById("update-status-desc");
  const applyBtn = document.getElementById("apply-update-btn");
  if (!desc || !applyBtn || !info) return;
  if (info.has_update) {
    desc.textContent = `Доступна новая версия ${info.latest_version}${info.notes ? ` — ${info.notes}` : ""}`;
    desc.style.color = "#c4b5fd";
    const isAndroid = /Android/i.test(navigator.userAgent);
    applyBtn.href = isAndroid ? (info.apk_url || "https://86noname2434-ctrl.github.io/sona/Sona.apk") : (info.pc_url || "https://86noname2434-ctrl.github.io/sona/Sona-PC.zip");
    applyBtn.textContent = `Обновить до ${info.latest_version}`;
    applyBtn.classList.remove("hidden");
    if (!applyBtn.dataset.boundInstall) {
      applyBtn.dataset.boundInstall = "1";
      applyBtn.addEventListener("click", (e) => {
        if (window.SonaAndroid && window.SonaAndroid.downloadAndInstallApk) {
          e.preventDefault();
          desc.textContent = "Скачивание обновления...";
          window.SonaAndroid.downloadAndInstallApk(applyBtn.href);
        }
      });
    }
  } else {
    desc.textContent = `Установлена последняя версия (${info.current_version || "1.5.0"}) • Проверка каждые 5 часов`;
    desc.style.color = "";
    applyBtn.classList.add("hidden");
  }
}

async function checkForUpdates(force = false) {
  const lastAt = parseInt(localStorage.getItem("sona_last_update_check") || "0", 10);
  const cachedRaw = localStorage.getItem("sona_cached_update");
  if (!force && Date.now() - lastAt < UPDATE_INTERVAL_MS && cachedRaw) {
    try {
      const cached = JSON.parse(cachedRaw);
      if (!cached.has_update) {
        renderUpdateStatus(cached);
        return;
      }
    } catch {}
  }
  const desc = document.getElementById("update-status-desc");
  if (force && desc) desc.textContent = "Проверка обновлений...";
  try {
    const res = await fetch("/api/check-update");
    if (!res.ok) return;
    const info = await res.json();
    localStorage.setItem("sona_last_update_check", String(Date.now()));
    localStorage.setItem("sona_cached_update", JSON.stringify(info));
    renderUpdateStatus(info);
  } catch {
    if (force && desc) desc.textContent = "Не удалось проверить обновления";
  }
}

document.getElementById("check-update-btn")?.addEventListener("click", () => checkForUpdates(true));
checkForUpdates(false);
setInterval(() => checkForUpdates(false), UPDATE_INTERVAL_MS);

// Clickable Artist & Album Card Sheet in Fullscreen Player (with swipe-down close)
const infoSheetModal = document.getElementById("info-sheet-modal");
const infoSheetCard = document.getElementById("info-sheet-card");
function closeInfoSheet() {
  if (infoSheetModal) infoSheetModal.classList.add("hidden");
}
document.getElementById("info-sheet-close")?.addEventListener("click", closeInfoSheet);
infoSheetModal?.addEventListener("click", (e) => {
  if (e.target === infoSheetModal) closeInfoSheet();
});
if (infoSheetCard) {
  let sY = 0, cY = 0, dragging = false;
  infoSheetCard.addEventListener("touchstart", (e) => {
    if (e.target.closest(".info-sheet-body") && e.target.closest(".info-sheet-body").scrollTop > 0) return;
    sY = e.touches[0].clientY;
    cY = 0;
    dragging = true;
    infoSheetCard.style.transition = "none";
  }, { passive: true });
  infoSheetCard.addEventListener("touchmove", (e) => {
    if (!dragging) return;
    const dy = e.touches[0].clientY - sY;
    if (dy > 0) { cY = dy; infoSheetCard.style.transform = `translateY(${dy}px)`; }
  }, { passive: true });
  infoSheetCard.addEventListener("touchend", () => {
    if (!dragging) return;
    dragging = false;
    infoSheetCard.style.transition = "";
    if (cY > 70) {
      infoSheetCard.style.transform = "translateY(100%)";
      setTimeout(() => { closeInfoSheet(); infoSheetCard.style.transform = ""; }, 180);
    } else {
      infoSheetCard.style.transform = "";
    }
  });
}

async function openInfoSheet(kind, name, artistHint = "") {
  if (!name || !infoSheetModal) return;
  const titleEl = document.getElementById("info-sheet-title");
  const kindEl = document.getElementById("info-sheet-kind");
  const subEl = document.getElementById("info-sheet-sub");
  const imgEl = document.getElementById("info-sheet-img");
  const bodyEl = document.getElementById("info-sheet-body");

  kindEl.textContent = kind === "album" ? "Альбом" : "Исполнитель";
  titleEl.textContent = name;
  subEl.textContent = kind === "album" && artistHint ? artistHint : "Загрузка...";
  imgEl.classList.add("hidden");
  bodyEl.innerHTML = `<div class="subtitle">Загрузка песен...</div>`;
  infoSheetModal.classList.remove("hidden");

  const norm = (s) => (s || "").toLowerCase().replace(/ё/g, "е").trim();
  const targetNorm = norm(name);
  const libMatches = state.tracks.filter((t) => {
    if (kind === "album") return norm(t.album) === targetNorm;
    return norm(t.artist).includes(targetNorm) || targetNorm.includes(norm(t.artist));
  });

  const rowsHtml = [];
  for (const t of libMatches) {
    const cov = t.cover_url || (t.cover_filename ? `/api/cover/${encodeURIComponent(t.cover_filename)}` : "/static/icons/icon-192.png");
    if (imgEl.classList.contains("hidden") && cov && !cov.includes("icon-192")) {
      imgEl.src = cov;
      imgEl.classList.remove("hidden");
    }
    rowsHtml.push(`
      <div class="info-sheet-row" data-lib-id="${escapeHtml(t.id)}">
        <img src="${escapeHtml(cov)}" alt="" />
        <div style="min-width:0;flex:1;">
          <div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(t.title)}</div>
          <div class="subtitle" style="font-size:12px;">${escapeHtml(t.album || t.artist)} · В медиатеке</div>
        </div>
        <span class="subtitle">${formatTime(t.duration)}</span>
      </div>
    `);
  }

  let onlineItems = [];
  try {
    const q = kind === "album" ? `${artistHint} ${name}`.trim() : name;
    const res = await fetch(`/api/sc/search?q=${encodeURIComponent(q)}`);
    if (res.ok) {
      const data = await res.json();
      if (kind === "album" && data.album && data.album.cover_url) {
        imgEl.src = data.album.cover_url;
        imgEl.classList.remove("hidden");
      } else if (kind === "artist" && data.artist && data.artist.picture) {
        imgEl.src = data.artist.picture;
        imgEl.classList.remove("hidden");
      }
      onlineItems = (data.results || []).slice(0, 20);
    }
  } catch {}

  const libTitles = new Set(libMatches.map((t) => norm(t.title)));
  for (let i = 0; i < onlineItems.length; i++) {
    const it = onlineItems[i];
    if (libTitles.has(norm(it.title))) continue;
    rowsHtml.push(`
      <div class="info-sheet-row" data-online-idx="${i}">
        <img src="${escapeHtml(it.thumbnail || "/static/icons/icon-192.png")}" alt="" />
        <div style="min-width:0;flex:1;">
          <div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(it.title)}</div>
          <div class="subtitle" style="font-size:12px;">${escapeHtml(it.artist || "")} · ${escapeHtml(it.source || "Онлайн")}</div>
        </div>
        <button type="button" class="btn-primary sheet-dl-btn" data-online-idx="${i}" style="padding:5px 10px;font-size:12px;">Скачать</button>
      </div>
    `);
  }

  subEl.textContent = `${kind === "album" && artistHint ? artistHint + " · " : ""}В медиатеке: ${libMatches.length} · Онлайн: ${onlineItems.length}`;
  bodyEl.innerHTML = rowsHtml.length ? rowsHtml.join("") : `<div class="subtitle">Ничего не найдено</div>`;

  bodyEl.querySelectorAll("[data-lib-id]").forEach((row) => {
    row.addEventListener("click", () => {
      const idx = state.tracks.findIndex((t) => t.id === row.dataset.libId);
      if (idx !== -1) { playTrackAt(idx); closeInfoSheet(); }
    });
  });
  bodyEl.querySelectorAll(".sheet-dl-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const it = onlineItems[parseInt(btn.dataset.onlineIdx, 10)];
      if (it) startDownloadJob({ url: it.url, title: it.title, artist: it.artist, thumbnail: it.thumbnail });
      btn.textContent = "⏳";
    });
  });
  bodyEl.querySelectorAll("[data-online-idx]").forEach((row) => {
    if (row.classList.contains("sheet-dl-btn")) return;
    row.addEventListener("click", () => {
      const it = onlineItems[parseInt(row.dataset.onlineIdx, 10)];
      if (it) toggleSearchPreview(row, it);
    });
  });
}

document.getElementById("fs-artist")?.addEventListener("click", () => {
  const cur = state.currentIndex !== -1 ? state.tracks[state.currentIndex] : state.previewTrack;
  if (cur && cur.artist && cur.artist !== "Неизвестный исполнитель") {
    openInfoSheet("artist", cur.artist.split(/\s*[&,]\s*/)[0].trim());
  }
});
document.getElementById("fs-album")?.addEventListener("click", () => {
  const cur = state.currentIndex !== -1 ? state.tracks[state.currentIndex] : state.previewTrack;
  if (cur && cur.album && cur.album !== "Sona") {
    openInfoSheet("album", cur.album, cur.artist || "");
  }
});
