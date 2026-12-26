/* Sona Standalone Engine for Android APK & iOS PWA/WebKit (full metadata, search, IndexedDB, native Share) */
(function () {
  const isLocalBackend = (window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost") && window.location.protocol.startsWith("http");
  if (isLocalBackend) return;
  const isAndroid = typeof window.SonaAndroid !== "undefined";
  const isFile = window.location.protocol === "file:";
  const isCap = window.location.protocol === "capacitor:" || window.location.protocol === "ionic:";
  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent || "") || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isWebApp = window.location.pathname.includes("/app") || window.location.search.includes("standalone=1");
  if (!isAndroid && !isFile && !isCap && !isIOS && !isWebApp) return;

  window.SONA_STANDALONE = true;
  const GENIUS_TOKEN = "PJYFAEX4_m_FcRU74x_p9hJPXDoYEICY9I40nmSwEoFbmsy9Hn-5sV47HDS8B-yb";
  const DB_NAME = "sona_standalone_v1";
  const blobUrlCache = new Map();

  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = (e) => {
        const db = e.target.result;
        if (!db.objectStoreNames.contains("tracks")) db.createObjectStore("tracks", { keyPath: "id" });
        if (!db.objectStoreNames.contains("blobs")) db.createObjectStore("blobs", { keyPath: "id" });
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  async function dbGetAll(storeName) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, "readonly");
      const req = tx.objectStore(storeName).getAll();
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => reject(req.error);
    });
  }

  async function dbPut(storeName, obj) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, "readwrite");
      tx.objectStore(storeName).put(obj);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }

  async function dbDelete(storeName, key) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, "readwrite");
      tx.objectStore(storeName).delete(key);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }

  const httpCache = new Map();
  async function nativeGet(url, headers = {}) {
    const cacheKey = url + "|" + JSON.stringify(headers);
    if (httpCache.has(cacheKey)) return httpCache.get(cacheKey);
    let res;
    if (isAndroid && window.SonaAndroid.httpGet) {
      const raw = window.SonaAndroid.httpGet(url, JSON.stringify(headers));
      const parsed = JSON.parse(raw || "{}");
      res = { ok: parsed.status >= 200 && parsed.status < 300, status: parsed.status || 0, text: parsed.body || "" };
    } else {
      const r = await origFetch(url, { headers });
      res = { ok: r.ok, status: r.status, text: await r.text() };
    }
    if (res.ok && httpCache.size < 400) httpCache.set(cacheKey, res);
    return res;
  }

  const hasCyr = (s) => /[а-яё]/i.test(s || "");
  const hasLat = (s) => /[a-z]/i.test(s || "");
  const normCmp = (s) => (s || "").normalize("NFC").toLowerCase().replace(/\$/g, "s").replace(/ё/g, "е").replace(/[^a-zа-я0-9\s]/g, " ").replace(/\s+/g, " ").trim();

  const ARTIST_ALIASES = {
    "апфс": "Автостопом по фазе сна",
    "apfs": "Автостопом по фазе сна",
    "пм": "Полматери",
    "автостопом": "Автостопом по фазе сна",
    "автостопом по фазе": "Автостопом по фазе сна",
    "уннв": "УННВ",
    "unnv": "УННВ",
  };
  const ALBUM_ALIASES = {
    "схик": "Сборник хуйни и картинки",
    "схик2": "Сборник хуйни и картинки 2",
    "схик 2": "Сборник хуйни и картинки 2",
  };

  function expandArtistAlias(a) {
    const k = normCmp(a);
    return ARTIST_ALIASES[k] || a;
  }

  function expandAlbumAlias(alb) {
    const k = normCmp(alb);
    return ALBUM_ALIASES[k] || alb;
  }

  function translitLatToCyr(text) {
    let s = (text || "").toLowerCase();
    const multi = [
      ["shch", "щ"], ["sch", "щ"], ["csh", "щ"],
      ["aya", "ая"], ["oya", "оя"], ["eya", "ея"], ["iya", "ия"], ["uya", "уя"],
      ["ayu", "аю"], ["oyu", "ою"], ["eyu", "ею"], ["iyu", "ию"], ["uyu", "ую"],
      ["yo", "ё"], ["jo", "ё"], ["zh", "ж"], ["kh", "х"],
      ["ts", "ц"], ["ch", "ч"], ["sh", "ш"], ["yu", "ю"], ["ju", "ю"], ["ya", "я"], ["ja", "я"], ["ye", "е"],
      ["iy", "ий"], ["ij", "ий"], ["yy", "ый"], ["ey", "ей"], ["ay", "ай"], ["oy", "ой"],
      ["aj", "ай"], ["oj", "ой"], ["ej", "ей"],
    ];
    for (const [a, b] of multi) s = s.split(a).join(b);
    const single = {
      a: "а", b: "б", v: "в", w: "в", g: "г", d: "д", e: "е", z: "з", i: "и", j: "й", y: "ы", k: "к",
      l: "л", m: "м", n: "н", o: "о", p: "п", r: "р", s: "с", t: "т", u: "у", f: "ф",
      h: "х", c: "к", x: "кс", q: "к",
    };
    let out = s.replace(/[a-z]/g, (ch) => single[ch] || ch);
    out = out
      .replace(/\b([а-яё]+(?:е|и)ш)\b/g, "$1ь")
      .replace(/\bей\b/g, "эй")
      .replace(/\bсемсот\b/g, "семьсот")
      .replace(/\bсем\b/g, "семь")
      .replace(/\bшавал\b/g, "схавал")
      .replace(/\bпёт\b/g, "пьёт")
      .replace(/\bочен\b/g, "очень")
      .replace(/\bпяный\b/g, "пьяный")
      .replace(/\bемо\b/g, "эмо")
      .replace(/\bпрет\b/g, "прёт")
      .replace(/уу\b/g, "у");
    return out;
  }

  function isRussianPhonetic(text) {
    const s = (text || "").trim().toLowerCase();
    if (!s || !hasLat(s) || hasCyr(s)) return false;
    const strongRu = /(?:shch|sch|csh|aj|oj|ej|iy|ij|zh|yu|ya)/.test(s);
    if (/(?:ea|th|qu|w|x|ck|ght|tion|ph|\w{2,}(?:ing|ed)$)/.test(s)) return false;
    if (s.includes("ee") && !/\b[a-z]+ee\b/.test(s)) return false;
    if (s.includes("oo") && !strongRu) return false;
    return (
      s.split(/\s+/).length >= 2 ||
      /(?:shch|sch|sh|ch|zh|kh|ts|yu|ya|yo|iy|ij|yy|ey|ay|oy|aj|oj|ej|ju|ja|jo)/.test(s) ||
      /(?:ka|ova|eva|ina|sk|yj|aya|ny|no|ov|ev|am|om)$/.test(s)
    );
  }

  function translitCyrToLat(text) {
    const map = {
      а: "a", б: "b", в: "v", г: "g", д: "d", е: "e", ё: "yo", ж: "zh", з: "z", и: "i", й: "y",
      к: "k", л: "l", м: "m", н: "n", о: "o", п: "p", р: "r", с: "s", т: "t", у: "u", ф: "f",
      х: "kh", ц: "ts", ч: "ch", ш: "sh", щ: "shch", ъ: "", ы: "y", ь: "", э: "e", ю: "yu", я: "ya",
    };
    return (text || "").toLowerCase().replace(/[а-яё]/g, (ch) => (ch in map ? map[ch] : ch));
  }

  function simRatio(a, b) {
    if (!a || !b) return 0;
    if (a === b) return 1;
    const m = a.length, n = b.length;
    const dp = Array.from({ length: m + 1 }, () => new Array(n + 1).fill(0));
    let best = 0;
    for (let i = 1; i <= m; i++) {
      for (let j = 1; j <= n; j++) {
        dp[i][j] = a[i - 1] === b[j - 1] ? dp[i - 1][j - 1] + 1 : Math.max(dp[i - 1][j], dp[i][j - 1]);
        if (dp[i][j] > best) best = dp[i][j];
      }
    }
    return (2 * best) / (m + n);
  }

  function isAcronymMatch(abbr, full) {
    const a = normCmp(abbr).replace(/\s+/g, "");
    const words = normCmp(full).split(" ").filter(Boolean);
    if (a.length < 2 || words.length < 2) return false;
    const initials = words.map((w) => w[0]).join("");
    return a === initials || translitLatToCyr(a) === initials;
  }

  function cleanTagText(text, stripParens = false) {
    let s = (text || "").normalize("NFC").replace(/[\u115f\u1160\u200b-\u200f\u2800\u3164\ufeff]/g, "").trim();
    if (/^<unknown>$/i.test(s)) return "";
    const pats = [
      /https?:\/\/\S+/gi,
      /(?:t\.me|telegram\.me|telegram\.dog)\/\S+/gi,
      /(?<!\S)@[a-zA-Z0-9_]{3,}\b/gi,
      /\b(?:320kbps|128kbps|mp3|zaycev\.net|muzrom\.com|muzofond|hitmo\.top|hitmo|kissvk|drivemusic|mp3\.mn|skysound\.cc|themp3\.info|rilds\.com|soundcloud)\b/gi,
      /\bперезали(?:то|т|в|тый|тая|тые|вать)?\b/gi,
      /\bperezali(?:to|t|v|tyy|taya|tye|vat)?\b/gi,
      /\bre-?upload(?:ed)?\b/gi,
      /\bmade\s*(?:by\s*)?["«][^"»]{1,45}["»]/gi,
      /\bsnippet\b[^()]*/gi,
    ];
    for (const p of pats) s = s.replace(p, "");
    if (stripParens) {
      s = s.replace(/\((?!(?:old|cover)\b)[^)]*\)/gi, "").replace(/\[(?!(?:old|cover)\b)[^\]]*\]/gi, "");
    }
    return s.replace(/\s*\*+$/, "").replace(/\s{2,}/g, " ").replace(/^[\s\-._]+|[\s\-._]+$/g, "");
  }

  function cleanAlbumTag(alb) {
    let s = cleanTagText(alb, true).replace(/^(?:19|20)\d{2}\s*[-–—]\s+/, "").trim();
    if (!s || /(?:\.(?:com|ru|net|org|su|fm|cc|me)\b|новинки\s*музыки|unknown\s*album|неизвестный\s*альбом|t\.me\/|vk\.com\/|да\s+понял\s+я|как\s+ясно\s+sunny|@\S+|bot\b|бот\b|импортированн\w*|imported(?:\s+(?:music|songs|tracks))?|saved\s+(?:music|audio)|загруженн\w*|мои\s*треки|my\s*tracks|избранное|без\s*названия|кишлак\s*\/\s*апфс|апфс\s*\/\s*кишлак|^(?:null|none|undefined|unknown|unnamed|untitled|n\/a|unreleased|сингл|telegram|downloads?|music|audio|whatsapp(?:\s+audio)?|viber|record(?:ings)?|voice|sound\s*cloud|vk|вк|<unknown>)$)/i.test(s)) {
      return "";
    }
    s = expandAlbumAlias(s.replace(/\s*-\s*Single$/i, "").trim());
    return s ? s[0].toUpperCase() + s.slice(1) : "";
  }

  function formatTitleCase(text) {
    const words = (text || "").trim().split(/\s+/).filter(Boolean);
    return words.map((w, i) => (i === 0 ? w[0].toUpperCase() + w.slice(1) : (w.length >= 2 && w === w.toUpperCase() && /[A-ZА-ЯЁ]/.test(w) ? w : w[0].toLowerCase() + w.slice(1)))).join(" ");
  }

  function decodeHexUtf8(s) {
    const m = (s || "").match(/(?:d[01][0-9a-f]{2}|20|e2809[34]){4,}/i);
    if (!m) return s;
    try {
      const hex = m[0];
      const bytes = new Uint8Array(hex.length / 2);
      for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
      const decoded = new TextDecoder("utf-8", { fatal: false }).decode(bytes);
      if (/[а-яёa-z]{3,}/i.test(decoded)) return decoded;
    } catch {}
    return s;
  }

  function splitArtistTitle(text, knownArtists = []) {
    const s = (text || "").trim();
    for (const sep of [" — ", " – ", " - "]) {
      if (s.includes(sep)) {
        const segs = s.split(sep).map((x) => x.trim()).filter(Boolean);
        const knownLow = new Set(["автостопом по фазе сна", "кишлак", "kishlak", "cupsize", "madk1d", "lida", "полматери", "lazarus", "уннв", "лиззз", "семьсот семь", "зоха", "нервы", ...knownArtists.map((k) => normCmp(k))]);
        if (segs.length >= 3 && (knownLow.has(normCmp(segs[1])) || normCmp(segs[0]) === "neizvesten")) {
          return { artist: expandArtistAlias(segs[1]), title: segs.slice(2).join(sep) };
        }
        const a = segs[0], t = segs.slice(1).join(sep);
        if (normCmp(a) === "neizvesten") return { artist: "", title: t };
        const aNorm = normCmp(a), tNorm = normCmp(t);
        const tFirst = normCmp(t.split(/\s*[,&]\s*/)[0] || "");
        if ((knownLow.has(tNorm) || knownLow.has(tFirst)) && !knownLow.has(aNorm)) {
          return { artist: expandArtistAlias(t), title: a };
        }
        return { artist: expandArtistAlias(a), title: t };
      }
    }
    const m2 = s.match(/^(.+?)\s{2,}(.+)$/);
    if (m2) {
      const l = m2[1].trim(), r = m2[2].trim();
      const rn = normCmp(r);
      if (rn in ARTIST_ALIASES || knownArtists.some((ka) => normCmp(ka) === rn)) {
        return { artist: expandArtistAlias(r), title: l };
      }
      return { artist: expandArtistAlias(l), title: r };
    }
    return null;
  }

  function isGenericTitle(t) {
    const s = (t || "").trim();
    return !s || /^(?:track\s*\d*|audio\s*\d*|song\s*\d*|unknown|без\s+названия|\d{5,})$/i.test(s);
  }

  function cleanFilename(name, knownArtists = []) {
    let stem = (name || "track").normalize("NFC").replace(/\.[^.]+$/, "");
    stem = decodeHexUtf8(stem);
    stem = stem.replace(/^(?:\[\d+\]\s*|\(\d+\)\s*|\d{6,}[_-]+|(?:0?\d|[1-9]\d)[\s._-]+(?!\d{4}))/, "");
    stem = stem.replace(/[\s_-]+\d{6,}(?:[\s_-]+[a-zа-яё0-9]{4,})*$/i, "");
    const rawSp = stem.replace(/_/g, " ");
    const sp2 = splitArtistTitle(rawSp.replace(/\([^)]*\)|\[[^\]]*\]/g, "").replace(/^[\s\-._]+|[\s\-._]+$/g, ""), knownArtists);
    if (sp2 && sp2.artist && sp2.title) return sp2;
    stem = cleanTagText(rawSp, true);
    const sp = splitArtistTitle(stem, knownArtists);
    if (sp && sp.artist && sp.title) return sp;
    // Handle single hyphen without spaces: "Автостопом по фазе сна-Нам пизда", "Кишлак-Апноэ"
    if (stem.includes("-") && !stem.includes(" - ")) {
      const idx = stem.indexOf("-");
      const l = stem.slice(0, idx).trim(), r = stem.slice(idx + 1).trim();
      const ln = normCmp(l);
      if (l && r && !/^\d+$/.test(r) && (ln in ARTIST_ALIASES || knownArtists.some((ka) => normCmp(ka) === ln) || (!/^[a-z0-9-]+$/i.test(stem) && l.split(/\s+/).length <= 4))) {
        return { artist: expandArtistAlias(l), title: r };
      }
    }
    // Prefix or suffix known-artist match ("105 оттенков автобуса Автостопом по фазе сна", "Автостопом по фазе сна Героиновый шейк")
    const cn = normCmp(stem);
    const allKa = Array.from(new Set([...Object.keys(ARTIST_ALIASES), ...Object.values(ARTIST_ALIASES), ...knownArtists])).sort((a, b) => b.length - a.length);
    for (const ka of allKa) {
      const kn = normCmp(ka);
      if (kn.length < 3) continue;
      if (cn.startsWith(kn + " ")) {
        const rest = stem.slice(ka.length).replace(/^[\s,\-_]+/, "").trim();
        if (rest) return { artist: expandArtistAlias(ka), title: rest };
      }
      if (kn.length >= 12 && cn.startsWith(kn)) {
        const rest = stem.slice(ka.length).replace(/^[\s,\-_]*prorave\b\s*/i, "").replace(/^[\s,\-_]+/, "").trim();
        if (rest) return { artist: expandArtistAlias(ka), title: rest };
      }
      if (cn.endsWith(" " + kn)) {
        const rest = stem.slice(0, stem.length - ka.length).replace(/[\s,\-_]+$/, "").trim();
        if (rest) return { artist: expandArtistAlias(ka), title: rest };
      }
    }
    return { artist: "", title: stem };
  }

  function pickBestMatch(qTitle, qArtist, candidates, targetDur = 0) {
    const qt = normCmp(qTitle);
    const qa = normCmp(expandArtistAlias(qArtist));
    const qtLat = hasCyr(qt) ? translitCyrToLat(qt) : "";
    const qtCyr = !hasCyr(qt) && hasLat(qt) ? translitLatToCyr(qt) : "";
    let best = null, bestScore = 0;
    for (const c of candidates) {
      const ct = normCmp(c.title);
      const ca = normCmp(c.artist);
      if (!ct) continue;
      let titleSim = Math.max(
        simRatio(qt, ct),
        qtLat ? simRatio(qtLat, ct) : 0,
        qtCyr ? simRatio(qtCyr, ct) : 0,
        ca ? simRatio(qt, `${ca} ${ct}`) : 0
      );
      if (qt && ct) {
        const shorterLen = Math.min(qt.length, ct.length);
        const longerLen = Math.max(qt.length, ct.length);
        const isWordSub = ct.split(" ").includes(qt) || qt.split(" ").includes(ct);
        if (isWordSub || (shorterLen / Math.max(1, longerLen) >= 0.85 && (ct.startsWith(qt) || qt.startsWith(ct)))) {
          titleSim = Math.max(titleSim, 0.78);
        }
      }
      if (qt.split(" ").length === 1 && ct.split(" ").length === 1 && qt !== ct && !(ct.startsWith(qt) || qt.startsWith(ct)) && titleSim < 0.88) continue;
      if ((qt.split(" ").length === 1 || ct.split(" ").length === 1) && qt !== ct && titleSim < 0.74) continue;
      if (titleSim < 0.48) continue;

      let artistBonus = 0;
      if (qa && ca) {
        const rawCa = c.artist || "";
        const firstCa = normCmp(rawCa.split(/\s*[&,]\s*/)[0] || "");
        const qaIsSingle = !/[&,]/.test(qArtist || "");
        const caHasOtherPrimary = /[&,]/.test(rawCa) && firstCa && !firstCa.includes(qa) && !qa.includes(firstCa);
        const qaCyr = !hasCyr(qa) && hasLat(qa) ? translitLatToCyr(qa) : qa;
        const caCyr = !hasCyr(ca) && hasLat(ca) ? translitLatToCyr(ca) : ca;
        const useCyrArt = hasCyr(qa) || hasCyr(ca) || isRussianPhonetic(qa) || isRussianPhonetic(ca);
        const asim = Math.max(simRatio(qa, ca), useCyrArt ? simRatio(qaCyr, caCyr) : 0);
        const qaDigits = qa.replace(/\D+/g, "");
        const caDigits = ca.replace(/\D+/g, "");
        if (qaDigits && qaDigits !== caDigits && asim < 0.88) continue;
        if (qaIsSingle && caHasOtherPrimary) continue;
        const qaParts = (qArtist || "").split(/\s*[&,]\s*/).map((p) => normCmp(p)).filter(Boolean);
        const qaPartMatch = qaParts.length > 1 && qaParts.some((p) => p === ca || p.includes(ca) || ca.includes(p));
        if (qa.includes(ca) || ca.includes(qa) || qaPartMatch || (useCyrArt && (qaCyr.includes(caCyr) || caCyr.includes(qaCyr))) || asim >= 0.70 || isAcronymMatch(qa, ca) || isAcronymMatch(ca, qa)) {
          artistBonus = 0.25;
        } else if (asim < 0.68) {
          continue;
        }
      }

      let durBonus = 0;
      if (targetDur > 0 && c.duration > 0) {
        const diff = Math.abs(c.duration - targetDur);
        if (diff <= 3) durBonus = 0.22;
        else if (diff <= 7) durBonus = 0.10;
        else if (diff > 25) durBonus = -0.25;
      }

      const albBonus = (c.album && normCmp(c.album) !== normCmp(c.title)) ? 0.12 : (c.album ? 0.04 : 0);
      const total = titleSim + artistBonus + durBonus + albBonus;
      if (total > bestScore) { bestScore = total; best = c; }
    }
    return bestScore >= 0.62 ? best : null;
  }

  function geniusArtists(obj) {
    const prims = (obj.primary_artists || []).map((p) => cleanTagText(p.name || "", true)).filter(Boolean);
    if (!prims.length && obj.primary_artist && obj.primary_artist.name) {
      prims.push(cleanTagText(obj.primary_artist.name, true));
    }
    const feats = (obj.featured_artists || []).map((f) => cleanTagText(f.name || "", true)).filter(Boolean);
    const seen = new Set();
    const out = [];
    for (const a of [...prims, ...feats]) {
      const low = a.toLowerCase();
      if (a && !seen.has(low)) { seen.add(low); out.push(a); }
    }
    return out.join(" & ");
  }

  async function searchGenius(query, qTitle, qArtist) {
    try {
      const r = await nativeGet(`https://api.genius.com/search?q=${encodeURIComponent(query)}`, { Authorization: `Bearer ${GENIUS_TOKEN}` });
      if (!r.ok) return null;
      const hits = ((JSON.parse(r.text).response || {}).hits || []).filter((h) => h.type === "song" && h.result && h.result.id);
      const cands = hits.slice(0, 8).map((h) => {
        const res = h.result;
        const rawT = res.title || "";
        const img = (res.song_art_image_url || "").includes("default_cover") ? "" : (res.song_art_image_url || "");
        return {
          id: String(res.id),
          title: cleanTagText(rawT, true),
          artist: geniusArtists(res),
          cover_url: img,
          _var: /\((?:full|snippet|demo|live|acoustic|remix|cover|соvеr)\b/i.test(rawT) ? 1 : 0,
        };
      });
      const matching = cands.sort((a, b) => a._var - b._var).filter((c) => pickBestMatch(qTitle || query, qArtist, [c]));
      if (!matching.length) return null;
      let fallback = null;
      for (const cand of matching.slice(0, 3)) {
        const sr = await nativeGet(`https://api.genius.com/songs/${cand.id}`, { Authorization: `Bearer ${GENIUS_TOKEN}` });
        if (!sr.ok) continue;
        const song = (JSON.parse(sr.text).response || {}).song || {};
        const alb = song.album || {};
        const cleanAlb = cleanAlbumTag(alb.name || "");
        const albCov = (alb.cover_art_url || "").includes("default_cover") ? "" : (alb.cover_art_url || "");
        const sCov = (song.song_art_image_url || "").includes("default_cover") ? "" : (song.song_art_image_url || "");
        const entry = {
          title: cleanTagText(song.title || cand.title, true),
          artist: geniusArtists(song) || cand.artist,
          album: cleanAlb,
          cover_url: albCov || sCov || cand.cover_url,
        };
        if (cleanAlb) return entry;
        if (!fallback) fallback = entry;
      }
      return fallback;
    } catch { return null; }
  }

  function alignPlainLyrics(plain, envObj, dur) {
    const lines = (plain || "").split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !/^\[.*\]$/.test(l));
    if (lines.length < 4) return "";
    const d = (envObj && envObj.duration) || dur || lines.length * 3.5;
    const start = (envObj && envObj.start_sec) || 4.0;
    const end = (envObj && envObj.end_sec) || Math.max(25.0, d - 4.0);
    const span = Math.max(20.0, end - start);
    const weights = lines.map((l) => Math.max(4, l.length));
    const totalW = weights.reduce((a, b) => a + b, 0) || 1;
    let acc = 0;
    return lines.map((ln, i) => {
      const t = start + (acc / totalW) * span;
      acc += weights[i];
      const mm = String(Math.floor(t / 60)).padStart(2, "0");
      const ss = String(Math.floor(t % 60)).padStart(2, "0");
      const cs = String(Math.floor((t % 1) * 100)).padStart(2, "0");
      return `[${mm}:${ss}.${cs}] ${ln}`;
    }).join("\n");
  }

  const ymCatalogCache = new Map();
  const ymAlbumCache = new Map();

  function parseYmTrack(t) {
    const albs = t.albums || [];
    const cov = t.coverUri || (albs[0] && albs[0].coverUri) || "";
    const arts = (t.artists || []).map((a) => cleanTagText(a.name || "", true)).filter(Boolean);
    return {
      title: cleanTagText(t.title || "", true),
      artist: arts.join(" & "),
      album: cleanAlbumTag((albs[0] && albs[0].title) || ""),
      album_id: (albs[0] && albs[0].id) || 0,
      duration: Math.round((t.durationMs || 0) / 1000),
      cover_url: cov ? `https://${cov.replace("%%", "600x600")}` : "",
    };
  }

  async function getYandexAlbumTracks(albumId) {
    if (!albumId) return [];
    if (ymAlbumCache.has(albumId)) return ymAlbumCache.get(albumId);
    let tracks = [];
    try {
      const r = await nativeGet(`https://api.music.yandex.net/albums/${albumId}/with-tracks`);
      if (r.ok) {
        const vols = (JSON.parse(r.text).result || {}).volumes || [];
        let num = 1;
        for (const vol of vols) {
          for (const t of vol || []) {
            const parsed = parseYmTrack(t);
            parsed.track_num = num++;
            tracks.push(parsed);
          }
        }
      }
    } catch {}
    ymAlbumCache.set(albumId, tracks);
    return tracks;
  }

  async function matchByArtistDuration(artist, dur) {
    if (!artist || dur <= 10) return null;
    const ymCat = await getYandexArtistCatalog(artist);
    const itCat = ymCat.length ? [] : await getArtistItunesCatalog(artist);
    const pool = ymCat.length ? ymCat : itCat;
    const exact = pool.filter((t) => t.duration && Math.abs(t.duration - dur) <= 2);
    if (exact.length === 1) return exact[0];
    if (exact.length > 1) return exact.sort((a, b) => Math.abs(a.duration - dur) - Math.abs(b.duration - dur))[0];
    return null;
  }

  async function matchByAlbumTracklist(fileName, dur, folderAlbumIds) {
    if (!folderAlbumIds || !folderAlbumIds.length || dur <= 10) return null;
    const numMatch = (fileName || "").match(/^(?:\[?(\d{1,2})\]?(?:[\s._-]|$))/);
    const trackNum = numMatch ? parseInt(numMatch[1], 10) : 0;
    for (const aid of folderAlbumIds.slice(0, 5)) {
      const list = await getYandexAlbumTracks(aid);
      if (!list.length) continue;
      if (trackNum > 0) {
        const byNum = list.find((t) => t.track_num === trackNum && (!t.duration || Math.abs(t.duration - dur) <= 4));
        if (byNum) return byNum;
      }
      const byDur = list.filter((t) => t.duration && Math.abs(t.duration - dur) <= 2);
      if (byDur.length === 1) return byDur[0];
    }
    return null;
  }

  async function getYandexArtistCatalog(artist) {
    const exp = expandArtistAlias(artist);
    const key = normCmp(exp);
    if (!key) return [];
    if (ymCatalogCache.has(key)) return ymCatalogCache.get(key);
    let tracks = [];
    try {
      const sr = await nativeGet(`https://api.music.yandex.net/search?text=${encodeURIComponent(exp)}&type=artist&page=0`);
      if (sr.ok) {
        const arts = ((JSON.parse(sr.text).result || {}).artists || {}).results || [];
        // Prefer exact normalized name match with tracks (avoids "Lazarus A.D." when searching "Lazarus")
        const chosen = arts.find((a) => normCmp(a.name) === key && ((a.counts && a.counts.tracks) || 0) > 0)
          || arts.find((a) => ((a.counts && a.counts.tracks) || 0) > 0)
          || arts[0];
        if (chosen && chosen.id) {
          const tr = await nativeGet(`https://api.music.yandex.net/artists/${chosen.id}/tracks?page=0&page-size=200`);
          if (tr.ok) {
            tracks = ((JSON.parse(tr.text).result || {}).tracks || []).map(parseYmTrack);
          }
        }
      }
    } catch {}
    ymCatalogCache.set(key, tracks);
    return tracks;
  }

  async function searchYandexMusic(q, qTitle, qArtist, dur) {
    if (qArtist) {
      const cat = await getYandexArtistCatalog(qArtist);
      if (cat.length) {
        const cm = pickBestMatch(qTitle, qArtist, cat, dur);
        if (cm) return cm;
      }
    }
    try {
      const sr = await nativeGet(`https://api.music.yandex.net/search?text=${encodeURIComponent(q)}&type=track&page=0`);
      if (sr.ok) {
        const list = ((JSON.parse(sr.text).result || {}).tracks || {}).results || [];
        const cands = list.slice(0, 10).map(parseYmTrack);
        const m = pickBestMatch(qTitle, qArtist, cands, dur);
        if (m) return m;
      }
    } catch {}
    return null;
  }

  let itunesLastCall = 0;
  let itunesCooldownUntil = 0;
  const artistCatalogCache = new Map();

  async function itunesGet(url) {
    if (Date.now() < itunesCooldownUntil) return { ok: false, status: 429, text: "" };
    const wait = 320 - (Date.now() - itunesLastCall);
    if (wait > 0) await new Promise((r) => setTimeout(r, wait));
    itunesLastCall = Date.now();
    const res = await nativeGet(url);
    if (res.status === 429 || res.status === 403) {
      itunesCooldownUntil = Date.now() + 30000;
    }
    return res;
  }

  async function getArtistItunesCatalog(artist) {
    const key = normCmp(expandArtistAlias(artist));
    if (!key) return [];
    if (artistCatalogCache.has(key)) return artistCatalogCache.get(key);
    let tracks = [];
    try {
      const ar = await itunesGet(`https://itunes.apple.com/search?term=${encodeURIComponent(expandArtistAlias(artist))}&entity=musicArtist&country=RU&limit=2`);
      if (ar.ok) {
        const artists = JSON.parse(ar.text).results || [];
        const aid = artists[0] && artists[0].artistId;
        if (aid) {
          const lu = await itunesGet(`https://itunes.apple.com/lookup?id=${aid}&entity=song&country=RU&limit=200`);
          if (lu.ok) {
            tracks = (JSON.parse(lu.text).results || [])
              .filter((x) => x.wrapperType === "track")
              .map((x) => ({
                title: cleanTagText(x.trackName || "", true),
                artist: cleanTagText(x.artistName || "", true),
                album: cleanAlbumTag(x.collectionName || ""),
                duration: Math.round((x.trackTimeMillis || 0) / 1000),
                cover_url: (x.artworkUrl100 || "").replace("100x100bb", "600x600bb"),
              }));
          }
        }
      }
    } catch {}
    artistCatalogCache.set(key, tracks);
    return tracks;
  }

  async function searchItunes(q, qTitle, qArtist, dur) {
    if (qArtist) {
      const cat = await getArtistItunesCatalog(qArtist);
      if (cat.length) {
        const cm = pickBestMatch(qTitle, qArtist, cat, dur);
        if (cm) return cm;
      }
    }
    for (const country of ["RU", ""]) {
      try {
        const cParam = country ? `&country=${country}` : "";
        const it = await itunesGet(`https://itunes.apple.com/search?term=${encodeURIComponent(q)}&media=music${cParam}&limit=6`);
        if (it.ok) {
          const cands = (JSON.parse(it.text).results || []).map((x) => ({
            title: cleanTagText(x.trackName || "", true),
            artist: cleanTagText(x.artistName || "", true),
            album: cleanAlbumTag(x.collectionName || ""),
            duration: Math.round((x.trackTimeMillis || 0) / 1000),
            cover_url: (x.artworkUrl100 || "").replace("100x100bb", "600x600bb"),
          }));
          const m = pickBestMatch(qTitle, qArtist, cands, dur);
          if (m) return m;
        }
      } catch {}
    }
    return null;
  }

  async function searchDeezer(q, qTitle, qArtist, dur) {
    try {
      const dz = await nativeGet(`https://api.deezer.com/search?q=${encodeURIComponent(q)}&limit=6`);
      if (dz.ok) {
        const cands = (JSON.parse(dz.text).data || []).map((x) => ({
          title: cleanTagText(x.title || "", true),
          artist: cleanTagText((x.artist && x.artist.name) || "", true),
          album: cleanAlbumTag((x.album && x.album.title) || ""),
          duration: x.duration || 0,
          cover_url: (x.album && (x.album.cover_xl || x.album.cover_big)) || "",
        }));
        const m = pickBestMatch(qTitle, qArtist, cands, dur);
        if (m) return m;
      }
    } catch {}
    return null;
  }

  async function searchLrclib(q, qTitle, qArtist, dur) {
    try {
      const lr = await nativeGet(`https://lrclib.net/api/search?q=${encodeURIComponent(q)}`);
      if (!lr.ok) return null;
      const items = JSON.parse(lr.text);
      if (!Array.isArray(items) || !items.length) return null;
      const cands = [];
      for (const x of items.slice(0, 10)) {
        let t = cleanTagText(x.trackName || "", true);
        let a = cleanTagText(x.artistName || "", true);
        const sp = splitArtistTitle(t);
        if (sp) { a = sp.artist; t = sp.title; }
        // LRCLIB user submissions sometimes swap trackName and artistName
        if (qArtist && normCmp(t) === normCmp(expandArtistAlias(qArtist)) && normCmp(a) !== normCmp(expandArtistAlias(qArtist))) {
          const tmp = t; t = a; a = tmp;
        }
        cands.push({
          title: t,
          artist: expandArtistAlias(a),
          album: cleanAlbumTag(x.albumName || ""),
          duration: Math.round(x.duration || 0),
          cover_url: "",
          syncedLyrics: (x.syncedLyrics || "").trim(),
          plainLyrics: (x.plainLyrics || "").trim(),
        });
      }
      const m = pickBestMatch(qTitle, qArtist, cands, dur);
      return m || { title: "", artist: "", album: "", cover_url: "", syncedLyrics: (items.find((x) => x.syncedLyrics) || items[0]).syncedLyrics || "", plainLyrics: (items.find((x) => x.plainLyrics) || items[0]).plainLyrics || "" };
    } catch {}
    return null;
  }

  async function searchYandexAlbumCover(artist, album) {
    if (!artist || !album) return "";
    try {
      const r = await nativeGet(`https://api.music.yandex.net/search?text=${encodeURIComponent(`${artist} ${album}`)}&type=album&page=0`);
      if (r.ok) {
        const albs = ((JSON.parse(r.text).result || {}).albums || {}).results || [];
        const qa = normCmp(artist), qalb = normCmp(album);
        for (const a of albs.slice(0, 5)) {
          const at = normCmp(a.title || "");
          const aarts = normCmp((a.artists || []).map((x) => x.name || "").join(" "));
          if ((qalb.includes(at) || at.includes(qalb)) && (!qa || aarts.includes(qa) || qa.includes(aarts))) {
            if (a.coverUri) return `https://${a.coverUri.replace("%%", "600x600")}`;
          }
        }
      }
    } catch {}
    return "";
  }

  async function searchCoverArtArchive(artist, album) {
    if (!artist || !album) return "";
    try {
      const q = `artist:"${artist}" AND release:"${album}"`;
      const mb = await nativeGet(`https://musicbrainz.org/ws/2/release-group/?query=${encodeURIComponent(q)}&fmt=json&limit=2`, { "User-Agent": "SonaPlayer/1.5 (sona@example.com)" });
      if (mb.ok) {
        const rg = (JSON.parse(mb.text)["release-groups"] || [])[0];
        if (rg && rg.id) return `https://coverartarchive.org/release-group/${rg.id}/front-500`;
      }
    } catch {}
    return "";
  }

  async function resolveMeta(rawTitle, rawArtist, rawAlbum = "", dur = 0, audioUri = "", embeddedCover = "", opts = {}) {
    let title = cleanTagText(rawTitle, true) || "";
    let artist = expandArtistAlias(cleanTagText(rawArtist, true) || "");
    if (title) {
      const sp = splitArtistTitle(title, opts.knownArtists || []);
      if (sp && sp.artist && sp.title) { artist = sp.artist; title = sp.title; }
    }
    if (!title) title = "Без названия";
    let album = cleanAlbumTag(rawAlbum);
    let cover_url = embeddedCover || "";
    let synced_lyrics = "";
    let plain_lyrics = "";
    let cover_source = embeddedCover ? "embedded" : "none";

    const suffixMatch = title.match(/\s*(\((?:old|cover)\b[^)]*\)|\[(?:old|cover)\b[^\]]*\])/i);
    const bareSuffix = !suffixMatch ? title.match(/\s+(old|cover)$/i) : null;
    let preservedSuffix = suffixMatch ? suffixMatch[1].trim() : (bareSuffix ? `(${bareSuffix[1].toLowerCase()})` : "");
    if (preservedSuffix && /\bold\b/i.test(preservedSuffix)) preservedSuffix = "(old)";
    const searchTitle = suffixMatch ? title.replace(suffixMatch[0], "").trim() : (bareSuffix ? title.slice(0, bareSuffix.index).trim() : title);

    const looksEn = /(?:oo|ee|ea|th|qu|w|x)/i.test(searchTitle);
    const expandedArtist = expandArtistAlias(artist);
    const baseQ = `${expandedArtist} ${searchTitle}`.trim();
    const queries = baseQ ? [baseQ] : [];
    if (hasLat(baseQ) && !hasCyr(baseQ)) {
      const cyr = translitLatToCyr(baseQ);
      if (cyr && cyr !== baseQ.toLowerCase()) queries.unshift(cyr);
    } else if (hasCyr(searchTitle) && searchTitle.split(/\s+/).length <= 3) {
      const lat = translitCyrToLat(baseQ);
      if (lat && lat !== baseQ.toLowerCase()) queries.push(lat);
    }

    let matched = null;
    if (baseQ && !isGenericTitle(searchTitle)) {
      for (const q of queries.slice(0, 3)) {
        matched = await searchYandexMusic(q, searchTitle, expandedArtist, dur);
        if (matched && matched.album && matched.cover_url) break;
        const itM = await searchItunes(q, searchTitle, expandedArtist, dur);
        if (itM) {
          if (!matched) matched = itM;
          else {
            if (!matched.album && itM.album) matched.album = itM.album;
            if (!matched.cover_url && itM.cover_url) matched.cover_url = itM.cover_url;
          }
          if (matched.album && matched.cover_url) break;
        }
        const dzM = await searchDeezer(q, searchTitle, expandedArtist, dur);
        if (dzM) {
          if (!matched) matched = dzM;
          else {
            if (!matched.album && dzM.album) matched.album = dzM.album;
            if (!matched.cover_url && dzM.cover_url) matched.cover_url = dzM.cover_url;
          }
          if (matched.album && matched.cover_url) break;
        }
      }

      // Method 4: Artist + exact duration (±2s) ONLY when title was missing/numeric/generic
      if (!matched && expandedArtist && dur > 10 && (isGenericTitle(searchTitle) || searchTitle.trim().length <= 2)) {
        matched = await matchByArtistDuration(expandedArtist, dur);
      }

      // Method 3: Neighboring album tracklist + track number / duration (e.g. "13.mp3", "14.mp3")
      if (!matched && Array.isArray(opts.folderAlbumIds) && opts.folderAlbumIds.length) {
        matched = await matchByAlbumTracklist(opts.fileName || "", dur, opts.folderAlbumIds);
      }

      // Known-artist fallback when artist was missing and initial search failed
      if (!matched && !expandedArtist && Array.isArray(opts.knownArtists) && opts.knownArtists.length) {
        for (const ka of opts.knownArtists.slice(0, 6)) {
          const kq = `${ka} ${searchTitle}`.trim();
          const m = (await searchYandexMusic(kq, searchTitle, ka, dur)) || (await searchItunes(kq, searchTitle, ka, dur)) || (await searchDeezer(kq, searchTitle, ka, dur));
          if (m && (!dur || !m.duration || Math.abs(m.duration - dur) <= 4)) {
            matched = m;
            break;
          }
        }
      }

      // Genius fallback only if no match yet OR missing album OR missing cover
      if (!matched || !matched.album || !matched.cover_url) {
        const gTitle = (matched && matched.title) || (hasLat(searchTitle) && !hasCyr(searchTitle) && !looksEn ? translitLatToCyr(searchTitle) : searchTitle);
        const gArtist = (matched && matched.artist) || (hasLat(expandedArtist) && !hasCyr(expandedArtist) ? translitLatToCyr(expandedArtist) : expandedArtist);
        const gRes = await searchGenius(`${gArtist} ${gTitle}`.trim(), gTitle, gArtist);
        if (gRes) {
          if (!matched) matched = gRes;
          else {
            if (gRes.album && (!matched.album || normCmp(matched.album) === normCmp(matched.artist) || normCmp(matched.album) === normCmp(matched.title))) matched.album = gRes.album;
            if (!matched.cover_url && gRes.cover_url) matched.cover_url = gRes.cover_url;
            if (gRes.artist && /[&,]/.test(gRes.artist) && !/[&,]/.test(matched.artist)) matched.artist = gRes.artist;
          }
        }
      }
    }

    if (matched) {
      title = matched.title || searchTitle;
      artist = matched.artist || artist;
      album = matched.album || album;
      if (matched.cover_url) { cover_url = matched.cover_url; cover_source = "album"; }
    } else {
      if (artist && isRussianPhonetic(artist)) {
        artist = expandArtistAlias(formatTitleCase(translitLatToCyr(artist)));
      }
      if (!looksEn && hasLat(searchTitle) && !hasCyr(searchTitle) && (isRussianPhonetic(searchTitle) || searchTitle.split(/\s+/).length >= 2 || hasCyr(artist))) {
        title = formatTitleCase(translitLatToCyr(searchTitle));
      } else {
        title = formatTitleCase(searchTitle);
      }
    }

    // LRCLIB lookup (both fills missing album/title/artist AND fetches synced/plain lyrics; chains into Yandex/Deezer if new info found)
    if (title && !isGenericTitle(title)) {
      const firstArt = artist ? artist.split(/\s*[&,]\s*/)[0].trim() : "";
      for (const candArt of [artist, ...(firstArt && firstArt !== artist ? [firstArt] : [])]) {
        if (synced_lyrics) break;
        const lrRes = await searchLrclib(`${candArt} ${searchTitle}`.trim(), searchTitle, candArt, dur);
        if (lrRes) {
          const gainedInfo = (lrRes.title && !matched) || (lrRes.artist && !artist);
          if (lrRes.title && !matched) title = lrRes.title;
          if (lrRes.artist && !artist) artist = lrRes.artist;
          if (lrRes.album && !album) album = lrRes.album;
          if (lrRes.syncedLyrics) synced_lyrics = lrRes.syncedLyrics;
          if (lrRes.plainLyrics && !plain_lyrics) plain_lyrics = lrRes.plainLyrics;
          if (gainedInfo && (!cover_url || !album)) {
            const chainM = await searchYandexMusic(`${artist} ${title}`.trim(), title, artist, dur)
              || await searchDeezer(`${artist} ${title}`.trim(), title, artist, dur);
            if (chainM) {
              if (chainM.album && !album) album = chainM.album;
              if (chainM.cover_url && !cover_url) { cover_url = chainM.cover_url; cover_source = "album"; }
            }
          }
        }
      }
      if (!synced_lyrics && plain_lyrics) {
        if (!opts.fastScan && audioUri && isAndroid && window.SonaAndroid.computeAudioEnvelope) {
          try {
            const env = JSON.parse(window.SonaAndroid.computeAudioEnvelope(audioUri) || "{}");
            synced_lyrics = alignPlainLyrics(plain_lyrics, env, dur);
          } catch {}
        }
        if (!synced_lyrics) synced_lyrics = alignPlainLyrics(plain_lyrics, null, dur);
      }
    }

    if (album && normCmp(album) === normCmp(title) && !matched) album = "";

    // Yandex album & MusicBrainz / CoverArtArchive fallback if album is known but cover is missing
    if (!cover_url && artist && album) {
      const ymCov = await searchYandexAlbumCover(artist, album);
      if (ymCov) { cover_url = ymCov; cover_source = "album"; }
    }
    if (!cover_url && artist && album) {
      const mbCov = await searchCoverArtArchive(artist, album);
      if (mbCov) { cover_url = mbCov; cover_source = "album"; }
    }

    // SoundCloud fallback for unreleased/underground tracks missing cover
    if (!cover_url && isAndroid && window.SonaAndroid.searchSoundCloud && title && !isGenericTitle(title)) {
      try {
        const scList = JSON.parse(window.SonaAndroid.searchSoundCloud(`${artist} ${title}`.trim()) || "[]");
        const scCands = scList.slice(0, 6).map((x) => ({
          title: cleanTagText(x.title || "", true),
          artist: cleanTagText(x.artist || "", true),
          album: "",
          duration: x.duration || 0,
          cover_url: x.thumbnail || "",
        }));
        const scM = pickBestMatch(title, artist, scCands, dur);
        if (scM && scM.cover_url) { cover_url = scM.cover_url; cover_source = "soundcloud"; }
      } catch {}
    }

    // Artist photo fallback from Deezer if no cover was found
    if (!cover_url && artist) {
      try {
        const ar = await nativeGet(`https://api.deezer.com/search/artist?q=${encodeURIComponent(artist)}&limit=1`);
        if (ar.ok) {
          const item = (JSON.parse(ar.text).data || [])[0];
          if (item && (item.picture_xl || item.picture_big)) {
            cover_url = item.picture_xl || item.picture_big;
            cover_source = "artist_photo";
          }
        }
      } catch {}
    }

    if (preservedSuffix && !title.toLowerCase().includes(preservedSuffix.toLowerCase())) {
      title = `${title} ${preservedSuffix}`.trim();
    }

    return {
      title,
      artist: artist || "Неизвестный исполнитель",
      album,
      album_id: (matched && matched.album_id) || 0,
      cover_url,
      cover_source,
      synced_lyrics,
      plain_lyrics,
      accent_color: "#a855f7",
      accent_secondary: "#6366f1",
      meta_version: 34,
    };
  }

  function getSettings() {
    try { return JSON.parse(localStorage.getItem("sona_standalone_settings") || "{}") || {}; } catch { return {}; }
  }
  function saveSettingsObj(obj) { localStorage.setItem("sona_standalone_settings", JSON.stringify(obj)); }
  function jsonResp(data, status = 200) {
    return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
  }

  window.SonaStandalone = {
    async resolveAudioSrc(track) {
      if (track.audio_url) return track.audio_url;
      if (blobUrlCache.has(track.id)) return blobUrlCache.get(track.id);
      const blobs = await dbGetAll("blobs");
      const rec = blobs.find((b) => b.id === track.id);
      if (rec && rec.blob) {
        const u = URL.createObjectURL(rec.blob);
        blobUrlCache.set(track.id, u);
        return u;
      }
      return "";
    },
  };

  let scanAborted = false;
  async function propagateAlbumCovers() {
    const all = await dbGetAll("tracks");
    const bestCov = new Map();
    for (const t of all) {
      const alb = normCmp(t.album);
      const art = normCmp(t.artist);
      if (!alb || !art || !t.cover_url || t.cover_source === "artist_photo") continue;
      const key = `${art}|${alb}`;
      if (!bestCov.has(key) || t.cover_source === "album") {
        bestCov.set(key, { url: t.cover_url, source: t.cover_source || "album" });
      }
    }
    for (const t of all) {
      const alb = normCmp(t.album);
      const art = normCmp(t.artist);
      if (!alb || !art) continue;
      const best = bestCov.get(`${art}|${alb}`);
      if (best && (!t.cover_url || t.cover_source === "artist_photo")) {
        t.cover_url = best.url;
        t.cover_source = best.source;
        await dbPut("tracks", t);
      }
    }
  }

  const origFetch = window.fetch.bind(window);
  window.fetch = async function (input, init = {}) {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    if (!url.startsWith("/api/")) return origFetch(input, init);
    const method = (init.method || "GET").toUpperCase();

    if (url === "/api/tracks" && method === "GET") {
      const tracks = await dbGetAll("tracks");
      tracks.sort((a, b) => (b.added_at || 0) - (a.added_at || 0));
      return jsonResp({ tracks });
    }

    if (url === "/api/upload" && method === "POST") {
      const fd = init.body;
      const files = fd && fd.getAll ? fd.getAll("files") : [];
      const added = [];
      for (const file of files) {
        const id = "loc_" + Math.random().toString(36).slice(2, 12);
        const parsed = cleanFilename(file.name);
        const meta = await resolveMeta(parsed.title, parsed.artist);
        const track = { id, ...meta, duration: 0, added_at: Date.now(), source: "upload" };
        await dbPut("blobs", { id, blob: file });
        await dbPut("tracks", track);
        added.push(track);
      }
      return jsonResp({ added });
    }

    if (url.startsWith("/api/scan-device") && method === "POST") {
      if (url.includes("/stop")) { scanAborted = true; return jsonResp({ status: "stopped" }); }
      scanAborted = false;
      const isForce = url.includes("force=true");
      if (isAndroid && window.SonaAndroid.scanDeviceAudio) {
        const res = JSON.parse(window.SonaAndroid.scanDeviceAudio());
        if (res.permission_needed) {
          return jsonResp({ status: "permission_needed", detail: "Разрешите доступ к аудио на устройстве" }, 400);
        }
        const existing = await dbGetAll("tracks");
        const excludedSet = new Set(res.excluded_ids || []);
        for (const t of existing) {
          if (t.source === "device" && excludedSet.has(t.id)) {
            await dbDelete("tracks", t.id);
          }
        }
        const existingMap = new Map(existing.filter((t) => !excludedSet.has(t.id)).map((t) => [t.id, t]));
        const knownArtists = Array.from(new Set(
          existing.map((t) => t.artist).filter((a) => a && a !== "Неизвестный исполнитель")
        ));
        const folderAlbums = new Map();
        for (const t of existing) {
          if (t.folder && t.album_id) {
            if (!folderAlbums.has(t.folder)) folderAlbums.set(t.folder, new Set());
            folderAlbums.get(t.folder).add(t.album_id);
          }
        }
        let count = 0;
        for (const item of res.items || []) {
          if (scanAborted) break;
          const prev = existingMap.get(item.id);
          const needsRepair = prev && (
            !prev.album || !prev.cover_url || prev.cover_source === "artist_photo" ||
            prev.artist === "Неизвестный исполнитель" || isGenericTitle(prev.title) ||
            /t\.me\/|muzrom|skysound|mp3\.mn|themp3|rilds|\.(?:mp3|flac|m4a)/i.test(prev.title || "") ||
            (prev.title || "").includes(" - ") || (prev.title || "").includes(" — ")
          );
          if (prev && !isForce && !needsRepair) continue;

          let tags = {};
          if (window.SonaAndroid.extractAudioTags) {
            try { tags = JSON.parse(window.SonaAndroid.extractAudioTags(item.uri) || "{}"); } catch {}
          }
          const parsed = cleanFilename(item.name, knownArtists);
          const rawTitle = (!isGenericTitle(tags.title) && tags.title)
            || (!isGenericTitle(item.title) && item.title)
            || parsed.title
            || tags.title
            || item.title;
          const rawArtist = tags.artist || item.artist || parsed.artist;
          const folderKey = item.folder || "";
          const folderAlbumIds = folderKey && folderAlbums.has(folderKey) ? Array.from(folderAlbums.get(folderKey)) : [];
          const meta = await resolveMeta(
            rawTitle,
            rawArtist,
            tags.album || item.album || "",
            tags.duration || item.duration || 0,
            item.uri,
            tags.cover_b64 || "",
            { fastScan: true, knownArtists, folderAlbumIds, fileName: item.name }
          );
          if (meta.artist && meta.artist !== "Неизвестный исполнитель" && !knownArtists.includes(meta.artist)) {
            knownArtists.push(meta.artist);
          }
          if (folderKey && meta.album_id) {
            if (!folderAlbums.has(folderKey)) folderAlbums.set(folderKey, new Set());
            folderAlbums.get(folderKey).add(meta.album_id);
          }
          await dbPut("tracks", {
            id: item.id,
            ...meta,
            folder: folderKey,
            duration: tags.duration || item.duration || (prev && prev.duration) || 0,
            audio_url: item.uri,
            added_at: (prev && prev.added_at) || Date.now(),
            source: "device",
          });
          count++;
          // Yield to WebView UI thread so scrolling and taps stay smooth
          await new Promise((r) => setTimeout(r, 15));
        }
        await propagateAlbumCovers();
        return jsonResp({ status: scanAborted ? "stopped" : "done", added: count });
      }
      return jsonResp({ status: "done", added: 0 });
    }

    const lyrMatch = url.match(/^\/api\/tracks\/([^/]+)\/lyrics/);
    if (lyrMatch && method === "GET") {
      const tid = decodeURIComponent(lyrMatch[1]);
      const tracks = await dbGetAll("tracks");
      const t = tracks.find((x) => x.id === tid);
      return jsonResp({ synced_lyrics: (t && t.synced_lyrics) || "", plain_lyrics: (t && t.plain_lyrics) || "" });
    }

    const shareMatch = url.match(/^\/api\/tracks\/([^/]+)\/share/);
    if (shareMatch && method === "POST") {
      const tid = decodeURIComponent(shareMatch[1]);
      const tracks = await dbGetAll("tracks");
      const t = tracks.find((x) => x.id === tid);
      if (t && t.audio_url && isAndroid && window.SonaAndroid.shareAudioWithMetadata) {
        const ok = window.SonaAndroid.shareAudioWithMetadata(t.audio_url, t.title || "", t.artist || "", t.album || "", t.cover_url || "");
        return jsonResp({ ok });
      }
      if (t) {
        try {
          const db = await openDb();
          const blob = await new Promise((res) => {
            const tx = db.transaction("blobs", "readonly");
            const req = tx.objectStore("blobs").get(tid);
            req.onsuccess = () => res(req.result ? req.result.blob : null);
            req.onerror = () => res(null);
          });
          const audioBlob = blob || (t.audio_url ? await (await origFetch(t.audio_url)).blob() : null);
          if (audioBlob) {
            const ext = (t.original_filename || "").split(".").pop() || "mp3";
            const safeName = `${t.artist || "Audio"} - ${t.title || "Song"}.${ext}`.replace(/[<>:"/\\|?*]+/g, "_");
            const file = new File([audioBlob], safeName, { type: audioBlob.type || "audio/mpeg" });
            if (navigator.share && (!navigator.canShare || navigator.canShare({ files: [file] }))) {
              await navigator.share({ files: [file], title: t.title || "Sona", text: `${t.artist || ""} — ${t.title || ""}` });
              return jsonResp({ ok: true });
            }
            const dlUrl = URL.createObjectURL(audioBlob);
            const a = document.createElement("a");
            a.href = dlUrl;
            a.download = safeName;
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(() => URL.revokeObjectURL(dlUrl), 3000);
            return jsonResp({ ok: true });
          }
        } catch {}
      }
      return jsonResp({ ok: false }, 400);
    }

    const trMatch = url.match(/^\/api\/tracks\/([^/]+)$/);
    if (trMatch) {
      const tid = decodeURIComponent(trMatch[1]);
      if (method === "DELETE") {
        const tracks = await dbGetAll("tracks");
        const t = tracks.find((x) => x.id === tid);
        if (t && t.audio_url && isAndroid && window.SonaAndroid.deleteDeviceAudio) {
          try { window.SonaAndroid.deleteDeviceAudio(t.audio_url); } catch {}
        }
        await dbDelete("tracks", tid);
        await dbDelete("blobs", tid);
        return jsonResp({ ok: true });
      }
      if (method === "PATCH") {
        const body = JSON.parse(init.body || "{}");
        const tracks = await dbGetAll("tracks");
        const t = tracks.find((x) => x.id === tid);
        if (t) { Object.assign(t, body); await dbPut("tracks", t); return jsonResp({ track: t }); }
      }
    }

    if (url.startsWith("/api/sc/search")) {
      const qRaw = (new URL(url, "https://local").searchParams.get("q") || "").trim();
      const qExp = typeof expandAlbumAlias === "function" ? expandAlbumAlias(qRaw) : qRaw;
      const qArt = typeof expandArtistAlias === "function" ? expandArtistAlias(qExp) : qExp;
      const qNorm = normCmp(qRaw);
      const qExpNorm = normCmp(qExp);
      let results = [];
      let albumCard = null;
      const seen = new Set();

      const addResult = (item) => {
        if (!item || !item.title) return;
        const key = `${normCmp(item.artist)}::${normCmp(item.title)}`;
        if (seen.has(key)) return;
        seen.add(key);
        results.push(item);
      };

      // 1. Search Yandex Music albums (for album queries & acronyms like СХИК)
      try {
        const ymAlbResp = await nativeGet(`https://api.music.yandex.net/search?text=${encodeURIComponent(qExp)}&type=album&page=0`, {
          "Accept-Language": "ru",
        });
        if (ymAlbResp.ok) {
          const albs = JSON.parse(ymAlbResp.text)?.result?.albums?.results || [];
          let bestAlb = null;
          let bestScore = 0;
          for (const alb of albs.slice(0, 6)) {
            const albTitle = cleanAlbumTag(alb.title || "");
            const albNorm = normCmp(albTitle);
            let score = 0;
            if (albNorm === qExpNorm || albNorm === qNorm) score = 100;
            else if (typeof isAcronymMatch === "function" && isAcronymMatch(qRaw, albTitle)) score = 90;
            else if (albNorm.includes(qExpNorm) || (qExpNorm.length >= 4 && qExpNorm.includes(albNorm))) score = 70;
            else if (albs[0] === alb && qRaw.length >= 3) score = 40;
            if (score > bestScore) {
              bestScore = score;
              bestAlb = alb;
            }
          }
          if (bestAlb && bestScore >= 40) {
            const albTitle = cleanAlbumTag(bestAlb.title || "");
            const albArtists = (bestAlb.artists || []).map((a) => a.name).filter(Boolean).join(", ");
            const albCover = bestAlb.coverUri ? `https://${bestAlb.coverUri.replace("%%", "400x400")}` : "";
            const albTracks = typeof getYandexAlbumTracks === "function" ? await getYandexAlbumTracks(bestAlb.id) : [];
            const mapped = albTracks.map((t) => ({
              title: t.title || "",
              artist: t.artist || albArtists,
              album: albTitle || t.album || "",
              duration: t.duration || 0,
              thumbnail: t.thumbnail || albCover,
              url: `scsearch:${t.artist || albArtists} - ${t.title || ""}`,
              source: "Yandex Music",
            }));
            if (mapped.length > 0) {
              albumCard = {
                title: albTitle,
                artist: albArtists,
                cover: albCover,
                count: mapped.length,
              };
              for (const m of mapped) addResult(m);
            }
          }
        }
      } catch {}

      // 2. Search SoundCloud (full-length tracks)
      if (isAndroid && window.SonaAndroid.searchSoundCloud) {
        try {
          const scHits = JSON.parse(window.SonaAndroid.searchSoundCloud(qArt) || "[]");
          for (const h of scHits) addResult(h);
        } catch {}
      }

      // 3. Search Yandex Music tracks (resolved to full-length SoundCloud stream on play/download)
      try {
        const ymTrkResp = await nativeGet(`https://api.music.yandex.net/search?text=${encodeURIComponent(qArt)}&type=track&page=0`, {
          "Accept-Language": "ru",
        });
        if (ymTrkResp.ok) {
          const trks = JSON.parse(ymTrkResp.text)?.result?.tracks?.results || [];
          for (const raw of trks.slice(0, 12)) {
            const t = typeof parseYmTrack === "function" ? parseYmTrack(raw) : null;
            if (!t || !t.title) continue;
            addResult({
              title: t.title,
              artist: t.artist,
              album: cleanAlbumTag(t.album || ""),
              duration: t.duration || 0,
              thumbnail: t.thumbnail || "",
              url: `scsearch:${t.artist} - ${t.title}`,
              source: "Yandex Music",
            });
          }
        }
      } catch {}

      // 4. Deezer fallback
      if (results.length < 8) {
        try {
          const dz = await nativeGet(`https://api.deezer.com/search?q=${encodeURIComponent(qArt)}&limit=10`);
          if (dz.ok) {
            for (const r of JSON.parse(dz.text).data || []) {
              const title = r.title || "";
              const artist = r.artist?.name || "";
              addResult({
                title,
                artist,
                album: cleanAlbumTag(r.album?.title || ""),
                duration: r.duration || 0,
                thumbnail: r.album?.cover_big || r.album?.cover_medium || "",
                url: `scsearch:${artist} - ${title}`,
                source: "Deezer",
              });
            }
          }
        } catch {}
      }

      return jsonResp({ artist: null, album: albumCard, results });
    }

    if (url === "/api/search-by-cover" && method === "POST") {
      try {
        const fd = init.body;
        const file = fd && typeof fd.get === "function" ? fd.get("file") : null;
        if (!file) return jsonResp({ detail: "Изображение не передано" }, 400);

        const computeSig = (src) => new Promise((resolve, reject) => {
          const img = new Image();
          img.crossOrigin = "anonymous";
          img.onload = () => {
            try {
              const c = document.createElement("canvas");
              c.width = 9;
              c.height = 8;
              const ctx = c.getContext("2d");
              ctx.drawImage(img, 0, 0, 9, 8);
              const px = ctx.getImageData(0, 0, 9, 8).data;
              let bits = 0n;
              let rSum = 0, gSum = 0, bSum = 0;
              for (let y = 0; y < 8; y++) {
                for (let x = 0; x < 8; x++) {
                  const i1 = (y * 9 + x) * 4;
                  const i2 = (y * 9 + x + 1) * 4;
                  const l1 = px[i1] * 0.299 + px[i1 + 1] * 0.587 + px[i1 + 2] * 0.114;
                  const l2 = px[i2] * 0.299 + px[i2 + 1] * 0.587 + px[i2 + 2] * 0.114;
                  bits = (bits << 1n) | (l1 > l2 ? 1n : 0n);
                  rSum += px[i1];
                  gSum += px[i1 + 1];
                  bSum += px[i1 + 2];
                }
              }
              resolve({ hash: bits, rgb: [rSum / 64, gSum / 64, bSum / 64] });
            } catch (e) { reject(e); }
          };
          img.onerror = reject;
          img.src = src;
        });

        const objUrl = URL.createObjectURL(file);
        let qSig;
        try {
          qSig = await computeSig(objUrl);
        } finally {
          URL.revokeObjectURL(objUrl);
        }

        const hamming = (a, b) => {
          let x = a ^ b;
          let c = 0;
          while (x > 0n) {
            c += Number(x & 1n);
            x >>= 1n;
          }
          return c;
        };

        const tracks = await dbGetAll("tracks");
        const candidates = [];
        for (const t of tracks) {
          const cov = t.cover_url || t.cover_data || "";
          if (!cov) continue;
          try {
            const sig = await computeSig(cov);
            const hd = hamming(qSig.hash, sig.hash);
            const cd = Math.sqrt(
              (qSig.rgb[0] - sig.rgb[0]) ** 2 +
              (qSig.rgb[1] - sig.rgb[1]) ** 2 +
              (qSig.rgb[2] - sig.rgb[2]) ** 2
            );
            const score = hd * 2.0 + cd / 25.0;
            candidates.push({
              score,
              item: {
                title: t.title || "",
                artist: t.artist || "",
                album: t.album || "",
                duration: t.duration || 0,
                thumbnail: cov,
                url: `scsearch:${t.artist || ""} - ${t.title || ""}`,
                source: "Медиатека (по обложке)",
              },
            });
          } catch {}
        }
        candidates.sort((a, b) => a.score - b.score);
        const seenCov = new Set();
        const out = [];
        for (const c of candidates) {
          const k = `${normCmp(c.item.artist)}::${normCmp(c.item.title)}`;
          if (seenCov.has(k)) continue;
          seenCov.add(k);
          out.push(c.item);
          if (out.length >= 15) break;
        }
        return jsonResp({ artist: null, album: null, results: out });
      } catch (e) {
        return jsonResp({ detail: String(e) }, 400);
      }
    }

    if (url.startsWith("/api/preview")) {
      const target = new URL(url, "https://local").searchParams.get("url") || "";
      if (target.startsWith("scsearch:") && isAndroid && window.SonaAndroid.searchSoundCloud && window.SonaAndroid.resolveSoundCloudStream) {
        try {
          const q = target.slice("scsearch:".length).trim();
          const hits = JSON.parse(window.SonaAndroid.searchSoundCloud(q) || "[]");
          const best = hits.find((h) => (h.duration || 0) >= 45) || hits[0];
          if (best && best.url) {
            const s = window.SonaAndroid.resolveSoundCloudStream(best.url);
            if (s) return jsonResp({ stream_url: s });
          }
        } catch {}
      }
      if (target.includes("soundcloud.com") && isAndroid && window.SonaAndroid.resolveSoundCloudStream) {
        const s = window.SonaAndroid.resolveSoundCloudStream(target);
        if (s) return jsonResp({ stream_url: s });
      }
      return jsonResp({ stream_url: target });
    }

    if (url === "/api/download" && method === "POST") {
      const body = JSON.parse(init.body || "{}");
      const id = "dl_" + Math.random().toString(36).slice(2, 12);
      let streamUrl = body.url || "";
      if (streamUrl.startsWith("scsearch:") && isAndroid && window.SonaAndroid.searchSoundCloud && window.SonaAndroid.resolveSoundCloudStream) {
        try {
          const q = streamUrl.slice("scsearch:".length).trim();
          const hits = JSON.parse(window.SonaAndroid.searchSoundCloud(q) || "[]");
          const best = hits.find((h) => (h.duration || 0) >= 45) || hits[0];
          if (best && best.url) {
            streamUrl = window.SonaAndroid.resolveSoundCloudStream(best.url) || "";
          }
        } catch { streamUrl = ""; }
      } else if (streamUrl.includes("soundcloud.com") && isAndroid && window.SonaAndroid.resolveSoundCloudStream) {
        streamUrl = window.SonaAndroid.resolveSoundCloudStream(streamUrl) || "";
      }
      if (!streamUrl) return jsonResp({ detail: "Не удалось получить аудиопоток" }, 400);
      let localUri = streamUrl;
      if (isAndroid && window.SonaAndroid.downloadAudioToLocal) {
        const dl = window.SonaAndroid.downloadAudioToLocal(streamUrl, id);
        if (dl) localUri = dl;
      }
      const meta = await resolveMeta(body.title || "Песня", body.artist || "", "", 0, localUri, "");
      await dbPut("tracks", {
        id,
        ...meta,
        cover_url: meta.cover_url || body.thumbnail || "",
        audio_url: localUri,
        duration: 0,
        added_at: Date.now(),
        source: body.url && body.url.includes("soundcloud.com") ? "soundcloud" : "web",
      });
      return jsonResp({ job_id: id });
    }

    if (url.startsWith("/api/jobs/")) return jsonResp({ status: "done" });

    if (url === "/api/settings") {
      const defaults = { auto_scan_device: false, scan_folders: [], theme_hue: 270, auto_generate_lyrics: true, syllable_lyrics: true, show_upload_box: true, font_family: "default" };
      if (method === "GET") return jsonResp({ settings: { ...defaults, ...getSettings() }, scan_running: false, scan_paused: false, last_added: 0 });
      if (method === "PATCH") {
        const next = { ...defaults, ...getSettings(), ...JSON.parse(init.body || "{}") };
        saveSettingsObj(next);
        return jsonResp({ settings: next });
      }
    }

    if (url === "/api/check-update") {
      const cur = (isAndroid && window.SonaAndroid.getAppVersion && window.SonaAndroid.getAppVersion()) || "1.6.5";
      const parseVer = (v) => String(v || "0").split(".").map((n) => parseInt(n, 10) || 0);
      const isNewer = (a, b) => {
        const pa = parseVer(a), pb = parseVer(b);
        for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
          if ((pa[i] || 0) !== (pb[i] || 0)) return (pa[i] || 0) > (pb[i] || 0);
        }
        return false;
      };
      for (const mUrl of ["https://86noname2434-ctrl.github.io/sona/version.json", "https://sona-music-player.netlify.app/version.json"]) {
        try {
          const r = await nativeGet(mUrl);
          if (r.ok) {
            const data = JSON.parse(r.text);
            const latest = data.version || cur;
            return jsonResp({
              current_version: cur,
              latest_version: latest,
              has_update: isNewer(latest, cur),
              notes: data.notes || "",
              apk_url: data.apk_url || "https://86noname2434-ctrl.github.io/sona/Sona.apk",
              pc_url: data.pc_url || "https://86noname2434-ctrl.github.io/sona/Sona-PC.zip",
            });
          }
        } catch {}
      }
      return jsonResp({ current_version: cur, latest_version: cur, has_update: false });
    }

    return jsonResp({});
  };
})();
