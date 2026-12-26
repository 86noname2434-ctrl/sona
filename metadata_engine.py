"""Metadata parsing, Russian transliteration, cover/artist-photo lookup, and color extraction for Sona."""
from __future__ import annotations

import asyncio
import colorsys
from difflib import SequenceMatcher
import html
import io
import re
import unicodedata
from pathlib import Path
from typing import Any

import httpx
from mutagen import File as MutagenFile
from PIL import Image


_MULTI_TRANSLIT = [
    ("shch", "щ"),
    ("sch", "щ"),
    ("csh", "щ"),
    ("aya", "ая"),
    ("oya", "оя"),
    ("eya", "ея"),
    ("iya", "ия"),
    ("uya", "уя"),
    ("ayu", "аю"),
    ("oyu", "ою"),
    ("eyu", "ею"),
    ("iyu", "ию"),
    ("uyu", "ую"),
    ("yo", "ё"),
    ("jo", "ё"),
    ("zh", "ж"),
    ("kh", "х"),
    ("ts", "ц"),
    ("ch", "ч"),
    ("sh", "ш"),
    ("yu", "ю"),
    ("ju", "ю"),
    ("ya", "я"),
    ("ja", "я"),
    ("iy", "ий"),
    ("ij", "ий"),
    ("yy", "ый"),
    ("ey", "ей"),
    ("ay", "ай"),
    ("oy", "ой"),
]

_SINGLE_TRANSLIT = {
    "a": "а",
    "b": "б",
    "v": "в",
    "w": "в",
    "g": "г",
    "d": "д",
    "e": "е",
    "z": "з",
    "i": "и",
    "j": "й",
    "y": "ы",
    "k": "к",
    "l": "л",
    "m": "м",
    "n": "н",
    "o": "о",
    "p": "п",
    "r": "р",
    "s": "с",
    "t": "т",
    "u": "у",
    "f": "ф",
    "h": "х",
    "c": "к",
    "q": "к",
    "x": "кс",
}

_NOISE_PATTERNS = [
    r"https?://\S+",
    r"(?:t\.me|telegram\.me|telegram\.dog)/\S+",
    r"(?<!\S)@[a-zA-Z0-9_]{3,}\b",
    r"\((?:official|lyric|audio|video|hd|hq|320\s*kbps|128\s*kbps|mp3|flac|remix|prod\.?[^)]*|[^)]*\.(?:com|ru|net|org|su|fm|cc|me)|[^)]*перезали\w*[^)]*)\)",
    r"\[(?:official|lyric|audio|video|hd|hq|320\s*kbps|mp3|flac|[^]]*\.(?:com|ru|net|org|su|fm|cc|me)|muzofond|drivemusic|zaycev|hitmo|[^]]*перезали\w*[^]]*)\]",
    r"\b(?:320kbps|128kbps|mp3|zaycev\.net|muzrom\.com|skysound\.cc|themp3\.info|mp3\.mn|rilds\.com|hitmo\.top|muzofond|hitmo|kissvk|drivemusic|soundcloud|full|maleckigod|inst)\b",
    r"\bперезали(?:то|т|в|тый|тая|тые|вать)?\b",
    r"\bperezali(?:to|t|v|tyy|taya|tye|vat)?\b",
    r"\bre-?upload(?:ed|songs)?\b",
    r"\bmade\s*(?:by\s*)?[\"«][^\"»]{1,45}[\"»]",
    r"\bmade\s+by\s+[a-zа-яё0-9_\- ]{2,30}",
    r"\bsnippet\b[^()]*",
]

_JUNK_ALBUM_RE = re.compile(
    r"(?:\.(?:com|ru|net|org|su|fm|cc|me)\b|новинки\s*музыки|новые\s*песни|топ\s*чарт|русские\s*хиты|"
    r"сборник\s*музыки|музыка\s*в\s*машину|unknown\s*album|неизвестный\s*альбом|t\.me/|vk\.com/|https?://|"
    r"да\s+понял\s+я|как\s+ясно\s+sunny|@\S+|"
    r"муз\s*лидер|muz\s*lider|муз\s*онлайн|bot\b|бот\b|@\S*bot|\[?\s*unknown\s*album\s*\]?|импортированн\w*|imported(?:\s+(?:music|songs|tracks))?|saved\s+(?:music|audio)|загруженн\w*|мои\s*треки|my\s*tracks|избранное|без\s*названия|кишлак\s*/\s*апфс|апфс\s*/\s*кишлак|^(?:null|none|undefined|unknown|unnamed|untitled|n/a|unreleased|telegram|downloads?|music|audio|whatsapp(?:\s+audio)?|viber|record(?:ings)?|voice|sound\s*cloud|vk|вк|<unknown>)$)",
    re.IGNORECASE,
)


def _clean_tag_text(text: str, strip_parens: bool = False) -> str:
    # Remove invisible Unicode fillers (e.g. Hangul fillers \u115f/\u1160/\u3164, Braille blank \u2800, zero-width spaces)
    s = re.sub(r"[\u115f\u1160\u200b-\u200f\u2800\u3164\ufeff]", "", (text or "")).strip()
    for pat in _NOISE_PATTERNS:
        s = re.sub(pat, "", s, flags=re.IGNORECASE)
    if strip_parens:
        def _keep_or_drop(m: re.Match[str]) -> str:
            inner = m.group(1).strip().lower()
            if re.search(r"\b(?:old|cover|кавер)\b", inner):
                return f"({m.group(1).strip()})"
            return ""
        s = re.sub(r"\(([^)]*)\)", _keep_or_drop, s)
        s = re.sub(r"\[([^\]]*)\]", "", s)
    return re.sub(r"\s{2,}", " ", s).strip(" -._")


def _clean_album_tag(album: str) -> str:
    s = _clean_tag_text(album)
    s = re.sub(r"^(?:19|20)\d{2}\s*[-–—]\s+", "", s).strip()
    if not s or _JUNK_ALBUM_RE.search(s):
        return ""
    return s


def has_cyrillic(text: str) -> bool:
    return bool(re.search(r"[а-яА-ЯёЁ]", text))


def has_latin(text: str) -> bool:
    return bool(re.search(r"[a-zA-Z]", text))


_CYR_TO_LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def transliterate_cyr_to_lat(text: str) -> str:
    """Convert Cyrillic-transliterated English words (e.g. 'Блоод' -> 'blood') back to Latin candidates."""
    s = (text or "").lower()
    # Handle doubled vowels commonly used for English spelling in Cyrillic ('оо' -> 'oo', 'ее' -> 'ee')
    s = s.replace("оо", "oo").replace("ее", "ee").replace("ии", "ee")
    out = []
    for ch in s:
        out.append(_CYR_TO_LAT.get(ch, ch))
    return "".join(out).strip()


def transliterate_lat_to_cyr(text: str) -> str:
    """Convert Latin-transliterated Russian text (e.g. 'odin doma') into Cyrillic ('один дома')."""
    s = text.lower()
    out: list[str] = []
    i = 0
    while i < len(s):
        matched = False
        for lat, cyr in _MULTI_TRANSLIT:
            if s.startswith(lat, i):
                out.append(cyr)
                i += len(lat)
                matched = True
                break
        if matched:
            continue
        ch = s[i]
        if ch in _SINGLE_TRANSLIT:
            # Word-initial 'y' before vowel or standalone 'e' stays natural; 'e' after space -> 'э' rarely, keep 'е'
            out.append(_SINGLE_TRANSLIT[ch])
        else:
            out.append(ch)
        i += 1
    result = "".join(out)
    # Fix common Russian endings missing 'ь' in Latin translit ('хочеш' -> 'хочешь', 'делат' -> 'делать')
    result = re.sub(r"\b([а-яё]+(?:е|и)ш)\b", r"\1ь", result)
    result = re.sub(r"\b(дела|писа|чита|сказа|жда|спа|зна|бра|да|ста|поня|приня)т\b", r"\1ть", result)
    result = re.sub(r"\bей\b", "эй", result)
    result = re.sub(r"\bсемсот\b", "семьсот", result)
    result = re.sub(r"\bсем\b", "семь", result)
    result = re.sub(r"\bшавал\b", "схавал", result)
    result = re.sub(r"\bпёт\b", "пьёт", result)
    result = re.sub(r"\bочен\b", "очень", result)
    result = re.sub(r"\bпяный\b", "пьяный", result)
    result = re.sub(r"\bемо\b", "эмо", result)
    result = re.sub(r"\bпрет\b", "прёт", result)
    result = re.sub(r"\bкеловалис\b", "целовались", result)
    result = re.sub(r"\bескапист\b", "эскапист", result)
    result = re.sub(r"\bтрахаця\b", "трахаться", result)
    result = re.sub(r"\bверте\b", "верьте", result)
    result = re.sub(r"\bдпп\b", "ДПП", result)
    result = re.sub(r"уу\b", "у", result)
    return result.strip()


def is_russian_phonetic(text: str) -> bool:
    """Return True if Latin text sounds like transliterated Russian (e.g. 'koshka', 'kishlak')."""
    s = (text or "").strip().lower()
    if not s or not has_latin(s) or has_cyrillic(s):
        return False
    strong_ru = bool(re.search(r"(?:shch|sch|csh|aj|oj|ej|iy|ij|zh|yu|ya)", s))
    if re.search(r"(?:ea|th|qu|w|x|ck|ght|tion|ph|\w{2,}(?:ing|ed)$)", s):
        return False
    if "ee" in s and not re.search(r"\b[a-z]+ee\b", s):
        return False
    if "oo" in s and not strong_ru:
        return False
    return bool(
        len(s.split()) >= 2
        or re.search(r"(?:shch|sch|sh|ch|zh|kh|ts|yu|ya|yo|iy|ij|yy|ey|ay|oy|aj|oj|ej|ju|ja|jo)", s)
        or re.search(r"(?:ka|ova|eva|ina|sk|yj|aya|ny|no|ov|ev|am|om)$", s)
    )


def _decode_hex_utf8(s: str) -> str:
    m = re.search(r"(?:d[01][0-9a-f]{2}|20|e2809[34]){4,}", s, re.IGNORECASE)
    if not m:
        return s
    try:
        dec = bytes.fromhex(m.group(0)).decode("utf-8", "ignore")
        if re.search(r"[а-яА-ЯёЁa-zA-Z]{3,}", dec):
            return dec
    except Exception:
        pass
    return s


def clean_filename(filename: str) -> tuple[str, str]:
    """Extract (artist_guess, title_guess) from an audio filename, stripping trailing IDs/hashes."""
    stem = unicodedata.normalize("NFC", Path(filename).stem)
    stem = _decode_hex_utf8(stem)
    # Remove leading track numbers (01..99) or Telegram numeric IDs like "1788521326_"
    stem = re.sub(r"^(?:\[\d+\]\s*|\(\d+\)\s*|\d{6,}[_-]+|(?:0?\d|[1-9]\d)[\s._-]+(?!\d{4}))", "", stem)
    # Strip trailing VK/Telegram numeric IDs (6+ digits) and trailing random hashes (e.g. '-456244510 фб3аф4д8')
    stem = re.sub(r"[\s_-]+\d{6,}(?:[\s_-]+[a-zа-яё0-9]{4,})*$", "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"\s+[a-zа-яё0-9]{6,}$", "", stem, flags=re.IGNORECASE) if re.search(r"\d", stem.split()[-1] if stem.split() else "") else stem
    raw_sp = stem.replace("_", " ")
    # Check 2+ spaces separator before collapsing whitespace
    m2 = re.match(r"^(.+?)\s{2,}(.+)$", re.sub(r"\([^)]*\)|\[[^\]]*\]", "", raw_sp).strip(" -._"))
    if m2:
        l, r = m2.group(1).strip(), m2.group(2).strip()
        if l and r:
            if _norm_cmp(r) in ("автостопом по фазе сна", "кишлак", "cupsize", "madk1d", "lida", "полматери", "lazarus"):
                return r, l
            return l, r
    stem = raw_sp
    for pat in _NOISE_PATTERNS:
        stem = re.sub(pat, "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"\s{2,}", " ", stem).strip(" -._")

    for sep in (" - ", " — ", " – "):
        if sep in stem:
            segs = [s.strip() for s in stem.split(sep) if s.strip()]
            known_low = {"автостопом по фазе сна", "кишлак", "kishlak", "cupsize", "madk1d", "lida", "полматери", "lazarus", "уннв", "лиззз", "семьсот семь", "зоха", "нервы"}
            if len(segs) >= 3 and (_norm_cmp(segs[1]) in known_low or _norm_cmp(segs[0]) == "neizvesten"):
                return segs[1], sep.join(segs[2:])
            a, t = segs[0], sep.join(segs[1:])
            if _norm_cmp(a) == "neizvesten":
                return "", t
            # Check if Title - Artist are swapped (e.g. 'Робот - Кишлак', 'Клуб 27 - Кишлак, семьсот семь')
            a_norm, t_norm = _norm_cmp(a), _norm_cmp(t)
            t_first = _norm_cmp(re.split(r"\s*[,&]\s*", t)[0])
            if (t_norm in known_low or t_first in known_low) and a_norm not in known_low:
                return t, a
            return a, t

    # Handle single hyphen without spaces: "Автостопом по фазе сна-Нам пизда", "Кишлак-Апноэ"
    if "-" in stem and " - " not in stem and " " in stem:
        l, r = stem.split("-", 1)
        if len(l.strip()) >= 2 and len(r.strip()) >= 2 and not r.strip().isdigit() and len(l.split()) <= 4:
            return l.strip(), r.strip()

    # Prefix / suffix known artist match (including truncated 'Автостопом по фазе')
    cn = _norm_cmp(stem)
    for ka, full_ka in [
        ("автостопом по фазе сна", "Автостопом по фазе сна"),
        ("автостопом по фазе", "Автостопом по фазе сна"),
        ("автостопом", "Автостопом по фазе сна"),
        ("bisexual from the village", "Bisexual from the village"),
        ("кишлак, семьсот семь", "Кишлак & семьсот семь"),
        ("кишлак", "Кишлак"),
    ]:
        if cn.startswith(ka + " "):
            rest = stem[len(ka):].strip(" ,-_")
            if rest:
                return full_ka, rest
        if len(ka) >= 12 and cn.startswith(ka):
            rest = re.sub(r"^prorave\b\s*", "", stem[len(ka):].strip(" ,-_"), flags=re.IGNORECASE).strip()
            if rest:
                return full_ka, rest
        if cn.endswith(" " + ka):
            rest = stem[:len(stem) - len(ka)].strip(" ,-_")
            if rest:
                return full_ka, rest

    # Handle hyphenated 'Artist-Title-Words' (e.g. 'Апфс-дискотека-90-х' or 'kishlak-apfs--ya-letayu-po-vselennoy')
    if "-" in stem and " " not in stem:
        if "--" in stem:
            l, r = stem.split("--", 1)
            return re.sub(r"-+", " ", l).strip(), re.sub(r"-+", " ", r).strip()
        if stem.count("-") >= 3 and not re.search(r"\d+-х\b", stem):
            return "", re.sub(r"-+", " ", stem).strip()
        first, rest = stem.split("-", 1)
        if len(first.strip()) >= 2 and len(rest.strip()) >= 2:
            rest_clean = re.sub(r"(?<!\d)-(?!х\b)", " ", rest)
            return first.strip(), re.sub(r"\s{2,}", " ", rest_clean).strip()

    return "", stem


def format_title_case(text: str) -> str:
    """Format song title in sentence case: first word capitalized, subsequent words lowercase unless intentional ALL-CAPS."""
    text = re.sub(r"\s{2,}", " ", (text or "").strip())
    if not text:
        return ""
    words = text.split(" ")
    out: list[str] = []
    for idx, w in enumerate(words):
        if idx == 0:
            out.append(w[0].upper() + w[1:])
        elif len(w) >= 2 and w.isupper() and any(ch.isalpha() for ch in w):
            # Preserve intentional ALL-CAPS (e.g. VIP, DJ, АПФС)
            out.append(w)
        else:
            out.append(w[0].lower() + w[1:])
    return " ".join(out)


def extract_embedded_metadata(file_path: Path) -> dict[str, Any]:
    """Read title, artist, album, duration, and embedded cover bytes using mutagen."""
    info: dict[str, Any] = {
        "title": "",
        "artist": "",
        "album": "",
        "duration": 0,
        "cover_bytes": None,
    }
    try:
        audio = MutagenFile(file_path)
        if audio is None:
            return info

        if audio.info and getattr(audio.info, "length", None):
            info["duration"] = int(round(audio.info.length))
        info["sample_rate"] = int(getattr(audio.info, "sample_rate", 0) or 0)
        info["channels"] = int(getattr(audio.info, "channels", 0) or 0)
        info["bitrate"] = int(getattr(audio.info, "bitrate", 0) or 0)

        tags = audio.tags
        if not tags:
            return info

        def _first_str(keys: list[str]) -> str:
            for k in keys:
                val = tags.get(k)
                if val:
                    if hasattr(val, "text") and val.text:
                        return str(val.text[0]).strip()
                    if isinstance(val, list) and val:
                        return str(val[0]).strip()
                    return str(val).strip()
            return ""

        info["title"] = _clean_tag_text(_first_str(["TIT2", "title", "\xa9nam", "TITLE"]), strip_parens=True)
        info["artist"] = _clean_tag_text(_first_str(["TPE1", "artist", "\xa9ART", "ARTIST"]))
        info["album"] = _clean_album_tag(_first_str(["TALB", "album", "\xa9alb", "ALBUM"]))

        # Embedded lyrics (USLT)
        info["embedded_lyrics"] = ""
        for key in list(tags.keys()):
            if str(key).startswith("USLT"):
                uslt = tags[key]
                if getattr(uslt, "text", None):
                    info["embedded_lyrics"] = str(uslt.text).strip()
                    break

        # Embedded artwork
        # ID3 APIC
        for key in list(tags.keys()):
            if str(key).startswith("APIC"):
                apic = tags[key]
                if getattr(apic, "data", None):
                    info["cover_bytes"] = apic.data
                    break
        # MP4 covr
        if not info["cover_bytes"] and "covr" in tags:
            covr = tags["covr"]
            if covr:
                info["cover_bytes"] = bytes(covr[0])
        # FLAC pictures
        if not info["cover_bytes"] and hasattr(audio, "pictures") and audio.pictures:
            info["cover_bytes"] = audio.pictures[0].data
    except Exception:
        pass
    return info


def extract_dominant_colors(image_bytes: bytes) -> tuple[str, str]:
    """Extract vibrant primary and secondary hex colors from cover art for the progress bar."""
    default_pair = ("#a855f7", "#6366f1")
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        img.thumbnail((64, 64))
        pixels = list(img.getdata())
        scored: list[tuple[float, tuple[int, int, int]]] = []
        for r, g, b in pixels:
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            # Prefer saturated, non-black, non-blown-out pixels
            if v < 0.16 or v > 0.96 or s < 0.18:
                continue
            score = (s ** 1.4) * (0.5 + v * 0.5)
            scored.append((score, (r, g, b)))

        if not scored:
            return default_pair

        # Quantize into 24-degree hue buckets to find top 2 distinct vibrant colors
        buckets: dict[int, list[tuple[float, tuple[int, int, int]]]] = {}
        for score, rgb in scored:
            h, _, _ = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
            bucket = int(h * 15) % 15
            buckets.setdefault(bucket, []).append((score, rgb))

        ranked_buckets = sorted(
            buckets.items(),
            key=lambda kv: sum(x[0] for x in kv[1]),
            reverse=True,
        )

        def _boost_rgb(rgb: tuple[int, int, int]) -> str:
            h, s, v = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
            v = max(0.58, min(0.92, v))
            s = max(0.45, min(0.95, s))
            nr, ng, nb = colorsys.hsv_to_rgb(h, s, v)
            return f"#{int(nr * 255):02x}{int(ng * 255):02x}{int(nb * 255):02x}"

        top_items = ranked_buckets[0][1]
        avg_r = sum(x[1][0] for x in top_items) // len(top_items)
        avg_g = sum(x[1][1] for x in top_items) // len(top_items)
        avg_b = sum(x[1][2] for x in top_items) // len(top_items)
        primary = _boost_rgb((avg_r, avg_g, avg_b))

        if len(ranked_buckets) > 1:
            sec_items = ranked_buckets[1][1]
            sr = sum(x[1][0] for x in sec_items) // len(sec_items)
            sg = sum(x[1][1] for x in sec_items) // len(sec_items)
            sb = sum(x[1][2] for x in sec_items) // len(sec_items)
            secondary = _boost_rgb((sr, sg, sb))
        else:
            h, s, v = colorsys.rgb_to_hsv(avg_r / 255.0, avg_g / 255.0, avg_b / 255.0)
            nr, ng, nb = colorsys.hsv_to_rgb((h + 0.08) % 1.0, max(0.45, s), max(0.55, v * 0.88))
            secondary = f"#{int(nr * 255):02x}{int(ng * 255):02x}{int(nb * 255):02x}"

        return primary, secondary
    except Exception:
        return default_pair


def _norm_cmp(text: str) -> str:
    return re.sub(r"[^a-zа-яё0-9]+", " ", (text or "").lower().replace("$", "s")).strip()


def _make_acronym(text: str) -> str:
    """Build initials acronym from multi-word name, e.g. 'Автостопом по фазе сна' -> 'апфс'."""
    words = [w for w in _norm_cmp(text).split() if w]
    if len(words) < 2:
        return ""
    return "".join(w[0] for w in words)


def _is_acronym_match(abbr: str, full_name: str) -> bool:
    a = _norm_cmp(abbr).replace(" ", "")
    if len(a) < 2 or len(a) > 8:
        return False
    # Require same script (don't match Latin 'apfs' to 'Art Projects For Schools' when searching Cyrillic, etc.)
    if has_cyrillic(a) != has_cyrillic(full_name):
        # Allow transliterating Latin abbr like 'apfs' -> 'апфс' when full_name is Cyrillic
        if has_latin(a) and has_cyrillic(full_name):
            a = _norm_cmp(transliterate_lat_to_cyr(a)).replace(" ", "")
        else:
            return False
    acr = _make_acronym(full_name)
    return bool(acr and acr == a)


def _split_trailing_number(text: str) -> tuple[str, str]:
    m = re.match(r"^(.*?)(\d+)$", text.strip())
    if m and m.group(1).strip():
        return m.group(1).strip(), m.group(2)
    return text.strip(), ""


def _is_album_acronym_match(abbr_album: str, full_album: str) -> bool:
    """Match abbreviated album names like 'СХИК2' -> 'Сборник хуйни и картинки 2' (numbers must match)."""
    ab_base, ab_num = _split_trailing_number(abbr_album)
    fl_base, fl_num = _split_trailing_number(full_album)
    if ab_num != fl_num:
        return False
    return _is_acronym_match(ab_base, fl_base)


_MB_LOCK = asyncio.Lock()
_MB_LAST_CALL = 0.0


async def _mb_get(client: httpx.AsyncClient, url: str, params: dict[str, Any]) -> httpx.Response | None:
    """Rate-limited MusicBrainz GET (1.1s spacing) so MusicBrainz never returns 503."""
    global _MB_LAST_CALL
    import time
    async with _MB_LOCK:
        wait = 1.15 - (time.monotonic() - _MB_LAST_CALL)
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            r = await client.get(url, params=params, headers={"User-Agent": "SonaPlayer/1.0 (https://sona.app)"}, timeout=8.0)
            _MB_LAST_CALL = time.monotonic()
            return r
        except Exception:
            _MB_LAST_CALL = time.monotonic()
            return None


async def _search_album_info(client: httpx.AsyncClient, artist: str, album_or_title: str) -> dict[str, str] | None:
    """Find official full album name and cover from MusicBrainz, LRCLIB, iTunes, Deezer, and SoundCloud."""
    q = f"{artist} {album_or_title}".strip()
    if not q:
        return None

    # 1. MusicBrainz first (most accurate for underground/indie albums)
    try:
        mb_q = album_or_title or q
        r = None
        if artist and artist != "Неизвестный исполнитель" and album_or_title:
            r = await _mb_get(
                client,
                "https://musicbrainz.org/ws/2/recording/",
                {"query": f'recording:"{album_or_title}" AND artist:"{artist}"', "fmt": "json", "limit": 6},
            )
        elif mb_q:
            r = await _mb_get(
                client,
                "https://musicbrainz.org/ws/2/recording/",
                {"query": mb_q, "fmt": "json", "limit": 6},
            )
        if r and r.status_code == 200:
            qa = _norm_cmp(artist)
            qt = _norm_cmp(album_or_title)
            best_alb = ""
            best_cov = ""
            for rec in r.json().get("recordings") or []:
                rels = rec.get("releases") or []
                if not rels:
                    continue
                credits = " ".join(
                    (ac.get("name") or (ac.get("artist") or {}).get("name", ""))
                    for ac in (rec.get("artist-credit") or [])
                )
                if qa and credits and qa not in _norm_cmp(credits) and _norm_cmp(credits) not in qa:
                    if SequenceMatcher(None, qa, _norm_cmp(credits)).ratio() < 0.45:
                        continue
                for rel in rels:
                    alb_title = rel.get("title", "")
                    if not alb_title:
                        continue
                    mbid = rel.get("id", "")
                    is_single = _norm_cmp(alb_title) == qt or "single" in alb_title.lower()
                    if not best_alb or (not is_single and (_norm_cmp(best_alb) == qt or "single" in best_alb.lower())):
                        best_alb = alb_title
                        best_cov = f"https://coverartarchive.org/release/{mbid}/front-500" if mbid else ""
                        if not is_single:
                            break
                if best_alb and _norm_cmp(best_alb) != qt and "single" not in best_alb.lower():
                    break
            if best_alb:
                cov = best_cov
                if cov:
                    try:
                        head_r = await client.head(cov, timeout=4.0)
                        if head_r.status_code != 200:
                            cov = ""
                    except Exception:
                        cov = ""
                if not cov:
                    cov = await _search_soundcloud_cover(f"{artist} {best_alb}".strip())
                return {"album": best_alb, "cover_url": cov, "cover_source": "album" if cov and "coverartarchive" in cov else "soundcloud"}
    except Exception:
        pass

    # Fallback: LRCLIB albumName (often has album for Russian underground tracks)
    if artist and album_or_title:
        try:
            r_lr = await client.get("https://lrclib.net/api/search", params={"q": f"{artist} {album_or_title}"}, timeout=6.0)
            if r_lr.status_code == 200 and isinstance(r_lr.json(), list):
                qa = _norm_cmp(artist)
                qt = _norm_cmp(album_or_title)
                for item in r_lr.json():
                    alb_l = (item.get("albumName") or "").strip()
                    art_l = _norm_cmp(item.get("artistName") or "")
                    if alb_l and _norm_cmp(alb_l) != qt and (not qa or qa in art_l or art_l in qa):
                        sc_cov = await _search_soundcloud_cover(f"{artist} {alb_l}".strip())
                        return {"album": alb_l, "cover_url": sc_cov, "cover_source": "soundcloud"}
        except Exception:
            pass

    # Fallback: SoundCloud artwork for (artist, album)
    def _sc_alb_art() -> str:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}) as ydl:
            info = ydl.extract_info(f"scsearch5:{q}", download=False)
            for e in info.get("entries") or []:
                if not e:
                    continue
                thumbs = e.get("thumbnails") or []
                url = thumbs[-1].get("url", "") if thumbs else (e.get("thumbnail") or "")
                if url and "avatars-" not in url and "default_avatar" not in url:
                    return url
        return ""

    try:
        sc_cov = await asyncio.to_thread(_sc_alb_art)
        if sc_cov:
            # Never return album_or_title as a fake album name; only return cover_url
            return {"album": "", "cover_url": sc_cov, "cover_source": "soundcloud"}
    except Exception:
        pass
    return None


async def _expand_abbreviated_artist(
    client: httpx.AsyncClient,
    artist: str,
    title: str = "",
    known_artists: list[str] | None = None,
) -> str:
    """Expand abbreviated artist names (e.g. 'АПФС' -> 'Автостопом по фазе сна') via library, catalogs, SoundCloud, and YouTube."""
    clean_a = _norm_cmp(artist).replace(" ", "")
    if not artist or artist == "Неизвестный исполнитель" or " " in artist.strip() or len(clean_a) < 2 or len(clean_a) > 8:
        return artist

    # 0. Instant check against known artists already in the user's library
    if known_artists:
        for ka in known_artists:
            if _is_acronym_match(artist, ka):
                return ka

    candidates: list[str] = []
    # 1. Check Deezer & iTunes artists
    try:
        r_dz, r_it = await asyncio.gather(
            client.get("https://api.deezer.com/search/artist", params={"q": artist, "limit": 8}, timeout=6.0),
            client.get("https://itunes.apple.com/search", params={"term": artist, "entity": "musicArtist", "limit": 8, "country": "RU"}, timeout=6.0),
        )
        if r_dz.status_code == 200:
            candidates.extend(x.get("name", "") for x in r_dz.json().get("data", []))
        if r_it.status_code == 200:
            candidates.extend(x.get("artistName", "") for x in r_it.json().get("results", []))
    except Exception:
        pass

    for c in candidates:
        if _is_acronym_match(artist, c):
            return format_title_case(c)

    # 2. Check SoundCloud & YouTube titles/uploaders
    def _sc_yt_candidates() -> list[str]:
        import yt_dlp
        out: list[str] = []
        q = f"{artist} {title}".strip() if title else artist
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}) as ydl:
            for prefix in (f"scsearch10:{artist}", f"ytsearch10:{q}"):
                try:
                    info = ydl.extract_info(prefix, download=False)
                    for e in info.get("entries") or []:
                        if not e:
                            continue
                        if e.get("uploader"):
                            out.append(e["uploader"])
                        if e.get("channel"):
                            out.append(e["channel"])
                        t = e.get("title") or ""
                        for part in re.split(r"[-—–|()\[\]]", t):
                            if part.strip():
                                out.append(part.strip())
                except Exception:
                    pass
        return out

    try:
        sc_cands = await asyncio.to_thread(_sc_yt_candidates)
        for c in sc_cands:
            if _is_acronym_match(artist, c):
                return format_title_case(c)
    except Exception:
        pass

    return artist


async def _expand_abbreviated_album(client: httpx.AsyncClient, artist: str, album: str) -> tuple[str, str]:
    """Expand short/abbreviated album names (e.g. 'СХИК2' -> 'Сборник хуйни и картинки 2') using catalogs & SoundCloud."""
    if not album or album == "Сингл":
        return album, ""
    ab_base, ab_num = _split_trailing_number(album)
    # Only attempt expansion if album looks like an abbreviation (short uppercase/single token <= 8 chars)
    if " " in ab_base or len(ab_base) > 8:
        return album, ""

    candidates: list[tuple[str, str]] = []
    if artist and artist != "Неизвестный исполнитель":
        try:
            r = await client.get(
                "https://itunes.apple.com/search",
                params={"term": artist, "entity": "album", "limit": 25, "country": "RU"},
                timeout=7.0,
            )
            if r.status_code == 200:
                for x in r.json().get("results", []):
                    candidates.append((x.get("collectionName", ""), (x.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")))
        except Exception:
            pass
        try:
            r = await client.get(
                "https://api.deezer.com/search/album",
                params={"q": artist, "limit": 25},
                timeout=7.0,
            )
            if r.status_code == 200:
                for x in r.json().get("data", []):
                    candidates.append((x.get("title", ""), x.get("cover_xl") or x.get("cover_big") or ""))
        except Exception:
            pass

    for full_alb, cov in candidates:
        if _is_album_acronym_match(album, full_alb):
            return full_alb, cov

    # Check MusicBrainz releases for this artist
    if artist and artist != "Неизвестный исполнитель":
        try:
            r = await client.get(
                "https://musicbrainz.org/ws/2/release/",
                params={"query": f'artist:"{artist}"', "fmt": "json", "limit": 25},
                headers={"User-Agent": "SonaPlayer/1.0 (https://sona.app)"},
                timeout=7.0,
            )
            if r.status_code == 200:
                for rel in r.json().get("releases") or []:
                    full_alb = rel.get("title", "")
                    if _is_album_acronym_match(album, full_alb):
                        mbid = rel.get("id", "")
                        cov = f"https://coverartarchive.org/release/{mbid}/front-500" if mbid else ""
                        return full_alb, cov
        except Exception:
            pass

    # SoundCloud playlist/track fallback for underground albums (e.g. 'СХИК2' -> 'Сборник хуйни и картинки 2')
    def _sc_album() -> tuple[str, str]:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}) as ydl:
            info = ydl.extract_info(f"scsearch6:{artist} {album}", download=False)
            for e in info.get("entries") or []:
                t = (e.get("title") or "").strip()
                thumbs = e.get("thumbnails") or []
                cov = thumbs[-1].get("url", "") if thumbs else (e.get("thumbnail") or "")
                for part in re.split(r"[-—–|()\[\]]", t):
                    part = part.strip()
                    if _is_album_acronym_match(album, part):
                        return part, cov
        return "", ""

    try:
        sc_alb, sc_cov = await asyncio.to_thread(_sc_album)
        if sc_alb:
            return sc_alb, sc_cov
    except Exception:
        pass
    return album, ""


def _split_artist_title(text: str) -> tuple[str, str]:
    """Split 'Artist - Title' or 'Artist — Title' into (artist, title)."""
    for sep in (" - ", " — ", " – "):
        if sep in text:
            a, t = text.split(sep, 1)
            if a.strip() and t.strip():
                return a.strip(), t.strip()
    return "", text.strip()


def _pick_best_match(
    query_title: str,
    query_artist: str,
    candidates: list[dict[str, str]],
    query_album: str = "",
) -> dict[str, str] | None:
    """Pick the best official match using fuzzy similarity + artist & album match bonuses."""
    qt = _norm_cmp(query_title)
    qt_cyr = _norm_cmp(transliterate_lat_to_cyr(qt)) if has_latin(qt) and not has_cyrillic(qt) else qt
    qt_lat = _norm_cmp(transliterate_cyr_to_lat(qt)) if has_cyrillic(qt) else ""
    qa = _norm_cmp(query_artist)
    q_alb = _norm_cmp(query_album)
    best_item: dict[str, str] | None = None
    best_score = 0.0

    for item in candidates:
        ct = _norm_cmp(item.get("title", ""))
        ct_cyr = _norm_cmp(transliterate_lat_to_cyr(ct)) if has_latin(ct) and not has_cyrillic(ct) else ct
        ca = _norm_cmp(item.get("artist", ""))
        calb = _norm_cmp(item.get("album", ""))
        if not ct:
            continue

        # Compare against title alone AND against 'artist title' + phonetic translit
        score_title = max(
            SequenceMatcher(None, qt, ct).ratio(),
            SequenceMatcher(None, qt_cyr, ct_cyr).ratio(),
            SequenceMatcher(None, qt_lat, ct).ratio() if qt_lat else 0.0,
        )
        score_full = SequenceMatcher(None, qt, f"{ca} {ct}".strip()).ratio() if ca else 0.0
        title_sim = max(score_title, score_full)

        # Partial/prefix boost ONLY on word boundary or >=85% length overlap (prevents 'блики' matching 'таблики' and 'ty' matching 'typhoid')
        if qt and ct:
            shorter_len = min(len(qt), len(ct))
            longer_len = max(len(qt), len(ct))
            is_word_sub = bool(re.search(r"(?:^|\s)" + re.escape(qt) + r"(?:\s|$)", ct) or re.search(r"(?:^|\s)" + re.escape(ct) + r"(?:\s|$)", qt))
            if is_word_sub or (shorter_len >= 3 and shorter_len / max(1, longer_len) >= 0.85 and (ct.startswith(qt) or qt.startswith(ct))):
                title_sim = max(title_sim, 0.78)

        # Prevent single-word lookalikes (e.g. 'кислота' vs 'кислород', 'таблики' vs 'блики')
        if len(qt.split()) == 1 and len(ct.split()) == 1 and qt != ct and qt_cyr != ct_cyr:
            if not (ct.startswith(qt) or qt.startswith(ct)) and title_sim < 0.88:
                continue
        if (len(qt.split()) == 1 or len(ct.split()) == 1) and qt != ct and qt_cyr != ct_cyr and title_sim < 0.74:
            continue
        if title_sim < 0.62:
            continue

        artist_bonus = 0.0
        if qa and ca:
            raw_ca = item.get("artist", "")
            first_ca = _norm_cmp(re.split(r"\s*[&,]\s*", raw_ca)[0])
            qa_clean = re.sub(r"\bh\b", " ", qa).strip()
            qa_cyr = _norm_cmp(transliterate_lat_to_cyr(qa_clean)) if has_latin(qa_clean) and not has_cyrillic(qa_clean) else qa_clean
            ca_cyr = _norm_cmp(transliterate_lat_to_cyr(ca)) if has_latin(ca) and not has_cyrillic(ca) else ca
            first_ca_cyr = _norm_cmp(transliterate_lat_to_cyr(first_ca)) if has_latin(first_ca) and not has_cyrillic(first_ca) else first_ca
            qa_is_single = not re.search(r"[&,]", query_artist) and not re.search(r"\bh\b", qa)
            ca_has_other_primary = bool(re.search(r"[&,]", raw_ca)) and first_ca and (qa_cyr not in first_ca_cyr and first_ca_cyr not in qa_cyr)
            use_cyr_art = has_cyrillic(qa) or has_cyrillic(ca) or is_russian_phonetic(qa_clean) or is_russian_phonetic(ca)
            qa_parts = [_norm_cmp(p) for p in re.split(r"\s*[&,]\s*", query_artist) if _norm_cmp(p)]
            qa_part_match = any(p == ca or p in ca or ca in p for p in qa_parts) if len(qa_parts) > 1 else False
            part_sim = max((SequenceMatcher(None, p, ca).ratio() for p in qa_parts), default=0.0) if len(qa_parts) > 1 else 0.0
            a_sim = max(
                SequenceMatcher(None, qa, ca).ratio(),
                SequenceMatcher(None, qa_cyr, ca_cyr).ratio() if use_cyr_art else 0.0,
                part_sim,
            )
            # If queried artist has digits (e.g. 'madk1d', 'xe1to') and candidate lacks those digits ('MedKiddy'), require near-exact match
            qa_digits = "".join(re.findall(r"\d+", qa))
            ca_digits = "".join(re.findall(r"\d+", ca))
            if qa_digits and qa_digits != ca_digits and a_sim < 0.88:
                continue
            if qa_is_single and ca_has_other_primary:
                # Reject bootleg/reupload collabs where a random uploader put themselves as primary artist (e.g. 'm0roks0n & АПФС')
                continue
            if (
                qa in ca or ca in qa or qa_part_match or (use_cyr_art and (qa_cyr in ca_cyr or ca_cyr in qa_cyr))
                or a_sim >= 0.70 or _is_acronym_match(qa, ca) or _is_acronym_match(ca, qa)
            ):
                artist_bonus = 0.25
            elif a_sim < 0.68:
                # Reject completely different artists (e.g. 'Клавдия Шульженко' when searching 'Кишлак', or 'nexizes' for 'CUPSIZE')
                continue

        album_bonus = 0.0
        if q_alb and calb:
            if q_alb == calb or q_alb in calb or calb in q_alb or _is_album_acronym_match(query_album, item.get("album", "")):
                album_bonus = 0.28

        total = title_sim + artist_bonus + album_bonus
        if total > best_score:
            best_score = total
            best_item = item

    return best_item if best_score >= 0.62 else None


_ITUNES_COOLDOWN_UNTIL = 0.0


async def _search_itunes(
    client: httpx.AsyncClient,
    query: str,
    query_title: str = "",
    query_artist: str = "",
    query_album: str = "",
) -> dict[str, str] | None:
    import time as _time
    global _ITUNES_COOLDOWN_UNTIL
    if _time.monotonic() < _ITUNES_COOLDOWN_UNTIL:
        return None
    try:
        resp = await client.get(
            "https://itunes.apple.com/search",
            params={"term": query, "entity": "song", "limit": 10, "country": "RU"},
            timeout=6.0,
        )
        if resp.status_code in (403, 429):
            _ITUNES_COOLDOWN_UNTIL = _time.monotonic() + 30.0
            return None
        if resp.status_code != 200:
            return None
        results = resp.json().get("results", [])
        if not results:
            return None
        candidates = []
        for r in results:
            art = (r.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
            candidates.append({
                "title": r.get("trackName", ""),
                "artist": r.get("artistName", ""),
                "album": r.get("collectionName", ""),
                "cover_url": art,
            })
        return _pick_best_match(query_title or query, query_artist, candidates, query_album=query_album)
    except Exception:
        return None


async def _search_deezer(
    client: httpx.AsyncClient,
    query: str,
    query_title: str = "",
    query_artist: str = "",
    query_album: str = "",
) -> dict[str, str] | None:
    try:
        resp = await client.get(
            "https://api.deezer.com/search",
            params={"q": query, "limit": 10},
            timeout=8.0,
        )
        if resp.status_code != 200:
            return None
        data = resp.json().get("data", [])
        if not data:
            return None
        candidates = []
        for item in data:
            album_obj = item.get("album") or {}
            artist_obj = item.get("artist") or {}
            candidates.append({
                "title": item.get("title", ""),
                "artist": artist_obj.get("name", ""),
                "album": album_obj.get("title", ""),
                "cover_url": album_obj.get("cover_xl") or album_obj.get("cover_big") or album_obj.get("cover_medium") or "",
                "artist_photo_url": artist_obj.get("picture_xl") or artist_obj.get("picture_big") or artist_obj.get("picture_medium") or "",
            })
        return _pick_best_match(query_title or query, query_artist, candidates, query_album=query_album)
    except Exception:
        return None


async def _search_soundcloud_track(query: str, query_title: str = "", query_artist: str = "") -> dict[str, str] | None:
    """Search SoundCloud for niche/underground tracks and return verified artist, title, and cover."""
    if not query.strip():
        return None

    def _run() -> list[dict[str, str]]:
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
        }
        out: list[dict[str, str]] = []
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"scsearch6:{query}", download=False)
            for e in info.get("entries") or []:
                if not e:
                    continue
                thumbs = e.get("thumbnails") or []
                cover_url = thumbs[-1].get("url", "") if thumbs else (e.get("thumbnail") or "")
                if "avatars-" in cover_url or "default_avatar" in cover_url:
                    cover_url = ""
                raw_t = (e.get("title") or "").strip()
                uploader = (e.get("uploader") or e.get("channel") or "").strip()
                # Skip obvious fan remixes/speedups unless requested
                low_t = raw_t.lower()
                if any(k in low_t for k in ("speed up", "slowed", "nightcore", "cover", "remix")) and not any(
                    k in (query_title or query).lower() for k in ("speed up", "slowed", "cover", "remix")
                ):
                    continue
                sp_a, sp_t = _split_artist_title(raw_t)
                # Handle 'Artist-Title' without spaces
                if not sp_a and uploader and low_t.startswith(uploader.lower() + "-"):
                    sp_a = uploader
                    sp_t = raw_t[len(uploader) + 1 :].strip()
                cand_artist = sp_a or uploader
                cand_title = sp_t or raw_t
                # Only trust SoundCloud artwork if uploader matches the track artist (skip random fan reupload covers)
                if cover_url and cand_artist and uploader:
                    nu, na = _norm_cmp(uploader), _norm_cmp(cand_artist)
                    if not (nu in na or na in nu or SequenceMatcher(None, nu, na).ratio() >= 0.65 or _is_acronym_match(uploader, cand_artist)):
                        cover_url = ""
                # If title has trailing ' - АПФС' / ' - Artist', strip it
                if " - " in cand_title:
                    left, right = cand_title.rsplit(" - ", 1)
                    if _is_acronym_match(right, cand_artist) or _norm_cmp(right) == _norm_cmp(cand_artist):
                        cand_title = left.strip()
                out.append({
                    "title": format_title_case(cand_title),
                    "artist": format_title_case(cand_artist) if cand_artist else "",
                    "album": "",
                    "cover_url": cover_url,
                    "is_soundcloud": "1",
                })
        return out

    try:
        candidates = await asyncio.to_thread(_run)
        if not candidates:
            return None
        return _pick_best_match(query_title or query, query_artist, candidates)
    except Exception:
        return None


async def _search_soundcloud_cover(query: str) -> str:
    res = await _search_soundcloud_track(query)
    return (res or {}).get("cover_url", "")


async def _fetch_artist_photo(client: httpx.AsyncClient, artist: str) -> str:
    """Fallback: get artist profile card photo from Deezer or TheAudioDB."""
    if not artist:
        return ""
    try:
        resp = await client.get(
            "https://api.deezer.com/search/artist",
            params={"q": artist, "limit": 3},
            timeout=8.0,
        )
        if resp.status_code == 200:
            data = resp.json().get("data", [])
            for item in data:
                pic = item.get("picture_xl") or item.get("picture_big") or item.get("picture_medium")
                if pic and "default" not in pic.lower():
                    return pic
    except Exception:
        pass

    try:
        resp = await client.get(
            "https://www.theaudiodb.com/api/v1/json/2/search.php",
            params={"s": artist},
            timeout=8.0,
        )
        if resp.status_code == 200:
            artists = resp.json().get("artists") or []
            if artists:
                thumb = artists[0].get("strArtistThumb") or artists[0].get("strArtistFanart")
                if thumb:
                    return thumb
    except Exception:
        pass

    return ""


async def _fetch_genius_lyrics(client: httpx.AsyncClient, query: str) -> str:
    """Search Genius public API and extract lyrics text from the song page."""
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        r = await client.get(
            "https://genius.com/api/search/multi",
            params={"q": query},
            headers=headers,
            timeout=7.0,
        )
        if r.status_code != 200:
            return ""
        sections = (r.json().get("response") or {}).get("sections") or []
        song_url = ""
        for sec in sections:
            if sec.get("type") in ("song", "top_hit"):
                for hit in sec.get("hits") or []:
                    res = hit.get("result") or {}
                    if hit.get("type") == "song" and res.get("url"):
                        song_url = res["url"]
                        break
            if song_url:
                break
        if not song_url:
            return ""

        page = await client.get(song_url, headers=headers, timeout=8.0)
        if page.status_code != 200:
            return ""

        blocks = re.findall(
            r'<div[^>]*data-lyrics-container="true"[^>]*>(.*?)</div>',
            page.text,
            flags=re.DOTALL | re.IGNORECASE,
        )
        if not blocks:
            return ""
        raw_html = "\n".join(blocks)
        raw_html = re.sub(r"<br\s*/?>", "\n", raw_html, flags=re.IGNORECASE)
        raw_html = re.sub(r"<[^>]+>", "", raw_html)
        text = html.unescape(raw_html).strip()
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text
    except Exception:
        return ""


async def _fetch_lyrics_ovh(client: httpx.AsyncClient, artist: str, title: str) -> str:
    if not artist or not title:
        return ""
    try:
        r = await client.get(
            f"https://api.lyrics.ovh/v1/{artist}/{title}",
            timeout=6.0,
        )
        if r.status_code == 200:
            return (r.json().get("lyrics") or "").strip()
    except Exception:
        pass
    return ""


async def _transcribe_audio_chunks(file_path: Path, max_chunks: int = 4) -> tuple[str, str]:
    """
    Transcribe vocal segments directly from an audio file using PyAV + SpeechRecognition.
    Returns (synced_lrc_lyrics, plain_snippet_for_search).
    """
    def _run() -> tuple[str, str]:
        try:
            import av
            import speech_recognition as sr
            import wave
        except Exception:
            return "", ""

        recognizer = sr.Recognizer()
        lrc_lines: list[str] = []
        plain_parts: list[str] = []

        try:
            container = av.open(str(file_path))
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if not stream:
                container.close()
                return "", ""
            dur = float(container.duration / av.time_base) if container.duration else 0.0
            resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)

            if max_chunks <= 4:
                starts = [4, 16, 28, 42][:max_chunks]
                win_len = 12
            else:
                # Scan densely across the full track so generated lyrics span the whole song
                total_d = int(dur) if dur > 15 else 120
                step = max(8, (total_d - 6) // max_chunks) if total_d > max_chunks * 8 else 9
                starts = list(range(3, max(4, total_d - 4), step))[:max_chunks]
                win_len = 9

            for start_sec in starts:
                if dur and start_sec >= dur - 3:
                    break
                container.seek(int(start_sec * av.time_base))
                pcm_buf = bytearray()
                end_sec = start_sec + win_len
                for frame in container.decode(stream):
                    t_sec = float(frame.pts * frame.time_base) if frame.pts is not None else start_sec
                    if t_sec < start_sec:
                        continue
                    if t_sec > end_sec:
                        break
                    for res_frame in resampler.resample(frame):
                        pcm_buf.extend(bytes(res_frame.planes[0]))

                if len(pcm_buf) < 16000 * 2:
                    continue

                # Peak-normalize 16-bit PCM to improve speech recognition on quiet/compressed tracks
                import array
                samples = array.array("h")
                samples.frombytes(pcm_buf)
                peak = max((abs(x) for x in samples), default=0)
                if 200 < peak < 26000:
                    gain = min(6.0, 28000.0 / peak)
                    samples = array.array("h", (max(-32767, min(32767, int(x * gain))) for x in samples))
                    pcm_bytes = samples.tobytes()
                else:
                    pcm_bytes = bytes(pcm_buf)

                wav_io = io.BytesIO()
                with wave.open(wav_io, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(pcm_bytes)
                wav_io.seek(0)

                with sr.AudioFile(wav_io) as src:
                    audio_data = recognizer.record(src)
                text = ""
                for lang in ("ru-RU", "en-US"):
                    try:
                        text = recognizer.recognize_google(audio_data, language=lang).strip()
                        if text:
                            break
                    except Exception:
                        continue
                if text:
                    mm, ss = divmod(int(start_sec), 60)
                    lrc_lines.append(f"[{mm:02d}:{ss:02d}.00] {text}")
                    plain_parts.append(text)
            container.close()
        except Exception:
            return "", ""

        return "\n".join(lrc_lines), " ".join(plain_parts[:2])

    return await asyncio.to_thread(_run)


def _align_plain_lyrics_to_audio(plain_text: str, file_path: Path | None, duration: int = 0) -> str:
    """Distribute plain lyrics lines across the active vocal span of the audio file as LRC timestamps."""
    lines = [ln.strip() for ln in (plain_text or "").splitlines() if ln.strip() and not re.match(r"^\[.*\]$", ln.strip())]
    if len(lines) < 4:
        return ""
    dur_sec = float(duration or 0)
    start_sec = 4.0
    end_sec = max(25.0, dur_sec - 4.0) if dur_sec > 15 else float(len(lines) * 3.5)

    if file_path and file_path.is_file():
        try:
            import av
            import array
            with av.open(str(file_path)) as c:
                s = next((x for x in c.streams if x.type == "audio"), None)
                if s:
                    if c.duration:
                        dur_sec = float(c.duration / av.time_base)
                    resampler = av.AudioResampler(format="s16", layout="mono", rate=8000)
                    sec_rms: list[float] = []
                    cur_sum = 0.0
                    cur_cnt = 0
                    for frame in c.decode(s):
                        for rf in resampler.resample(frame):
                            arr = array.array("h")
                            arr.frombytes(bytes(rf.planes[0]))
                            cur_sum += sum(x * x for x in arr)
                            cur_cnt += len(arr)
                            while cur_cnt >= 8000:
                                sec_rms.append((cur_sum / cur_cnt) ** 0.5)
                                cur_sum = 0.0
                                cur_cnt = 0
                    if len(sec_rms) >= 15:
                        nonzero = sorted(r for r in sec_rms if r > 50)
                        med = nonzero[len(nonzero) // 2] if nonzero else 500.0
                        thresh = med * 0.28
                        active_idxs = [i for i, r in enumerate(sec_rms) if r >= thresh]
                        if active_idxs:
                            start_sec = max(2.0, float(active_idxs[0]) + 1.0)
                            end_sec = max(start_sec + 20.0, float(active_idxs[-1]))
        except Exception:
            pass

    span = max(20.0, end_sec - start_sec)
    weights = [max(4, len(ln)) for ln in lines]
    total_w = sum(weights) or 1
    out: list[str] = []
    acc = 0.0
    for idx, ln in enumerate(lines):
        t = start_sec + (acc / total_w) * span
        mm, ss = divmod(int(t), 60)
        frac = int((t - int(t)) * 100)
        out.append(f"[{mm:02d}:{ss:02d}.{frac:02d}] {ln}")
        acc += weights[idx]
    return "\n".join(out)


async def _fetch_auto_generated_lyrics(
    client: httpx.AsyncClient,
    artist: str,
    title: str,
    file_path: Path | None = None,
) -> str:
    """Generate time-synced LRC lyrics directly from the audio file across its full duration."""
    if file_path and file_path.is_file():
        lrc, _ = await _transcribe_audio_chunks(file_path, max_chunks=14)
        if lrc:
            times = [int(m.group(1)) * 60 + float(m.group(2)) for m in re.finditer(r"\[(\d+):(\d+(?:\.\d+)?)\]", lrc)]
            if len(times) >= 4 and (max(times) - min(times)) >= 20:
                return lrc
    return ""


async def _fetch_web_lyrics(client: httpx.AsyncClient, artist: str, title: str) -> str:
    """Search web for Russian/English lyrics pages when LRCLIB & Genius API scrape miss."""
    q = f"{artist} {title} текст песни".strip()
    if not q:
        return ""
    try:
        r = await client.get(
            "https://html.duckduckgo.com/html/",
            params={"q": q},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=6.0,
        )
        if r.status_code != 200:
            return ""
        hrefs = re.findall(r'class="result__a"[^>]*href="([^"]+)"', r.text)
        from urllib.parse import unquote, parse_qs, urlparse
        for raw_u in hrefs[:5]:
            u = unquote(raw_u)
            if "uddg=" in u:
                u = parse_qs(urlparse(u).query).get("uddg", [u])[0]
            if not u.startswith("http") or "genius.com" in u or "youtube.com" in u:
                continue
            try:
                pr = await client.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=6.0)
                if pr.status_code != 200:
                    continue
                soup = BeautifulSoup(pr.text, "html.parser")
                # Look for the largest text block containing line breaks typical of lyrics
                best_txt = ""
                for tag in soup.find_all(["div", "p", "article", "section"]):
                    if tag.find(["script", "style", "nav", "header", "footer"]):
                        continue
                    txt = tag.get_text("\n", strip=True)
                    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                    if 8 <= len(lines) <= 140 and 150 <= len(txt) <= 5000:
                        avg_len = sum(len(ln) for ln in lines) / len(lines)
                        if 12 <= avg_len <= 55 and len(txt) > len(best_txt):
                            best_txt = "\n".join(lines)
                if best_txt and (not title or title.lower()[:4] in best_txt.lower() or len(best_txt) >= 220):
                    return best_txt
            except Exception:
                continue
    except Exception:
        pass
    return ""


async def fetch_lyrics(
    client: httpx.AsyncClient,
    title: str,
    artist: str,
    album: str = "",
    duration: int = 0,
    embedded_lyrics: str = "",
    allow_auto_generate: bool = True,
    file_path: Path | None = None,
) -> dict[str, str]:
    """Fetch time-synced (LRC) from LRCLIB, then fall back to Genius, Lyrics.ovh, auto-captions, or embedded lyrics."""
    if not title:
        return {"synced_lyrics": "", "plain_lyrics": embedded_lyrics}

    clean_artist = "" if artist == "Неизвестный исполнитель" else artist
    first_artist = re.split(r"\s*[&,]\s*", clean_artist)[0].strip() if clean_artist else ""
    try:
        for art_cand in ([clean_artist] + ([first_artist] if first_artist and first_artist != clean_artist else [])):
            if not art_cand:
                continue
            params: dict[str, Any] = {"track_name": title, "artist_name": art_cand}
            if album and album != "Сингл":
                params["album_name"] = album
            if duration > 0:
                params["duration"] = duration
            resp = await client.get("https://lrclib.net/api/get", params=params, timeout=7.0)
            if resp.status_code != 200 and "album_name" in params:
                params.pop("album_name", None)
                resp = await client.get("https://lrclib.net/api/get", params=params, timeout=7.0)
            if resp.status_code == 200:
                data = resp.json()
                synced = (data.get("syncedLyrics") or "").strip()
                plain = (data.get("plainLyrics") or "").strip()
                if synced:
                    return {"synced_lyrics": synced, "plain_lyrics": plain or embedded_lyrics}
                if plain:
                    aligned = _align_plain_lyrics_to_audio(plain, file_path, duration)
                    return {"synced_lyrics": aligned, "plain_lyrics": plain or embedded_lyrics}

        for q in ([f"{clean_artist} {title}".strip()] + ([f"{first_artist} {title}".strip()] if first_artist and first_artist != clean_artist else [])):
            resp = await client.get("https://lrclib.net/api/search", params={"q": q}, timeout=7.0)
            if resp.status_code == 200:
                items = resp.json()
                if isinstance(items, list) and items:
                    best = next((x for x in items if x.get("syncedLyrics")), items[0])
                    synced = (best.get("syncedLyrics") or "").strip()
                    plain = (best.get("plainLyrics") or "").strip()
                    if synced:
                        return {"synced_lyrics": synced, "plain_lyrics": plain or embedded_lyrics}
                    if plain:
                        aligned = _align_plain_lyrics_to_audio(plain, file_path, duration)
                        return {"synced_lyrics": aligned, "plain_lyrics": plain or embedded_lyrics}

        # Fallback 1: Genius
        q = f"{clean_artist} {title}".strip()
        genius_text = await _fetch_genius_lyrics(client, q)
        if genius_text:
            return {"synced_lyrics": _align_plain_lyrics_to_audio(genius_text, file_path, duration), "plain_lyrics": genius_text}

        # Fallback 2: Lyrics.ovh
        ovh_text = await _fetch_lyrics_ovh(client, clean_artist, title)
        if ovh_text:
            return {"synced_lyrics": _align_plain_lyrics_to_audio(ovh_text, file_path, duration), "plain_lyrics": ovh_text}

        # Fallback 2.5: Web lyrics search
        web_text = await _fetch_web_lyrics(client, clean_artist, title)
        if web_text:
            return {"synced_lyrics": _align_plain_lyrics_to_audio(web_text, file_path, duration), "plain_lyrics": web_text}

        # Fallback 3: Auto-generate synced lyrics directly from the audio file if enabled (only when not found online)
        if allow_auto_generate and not embedded_lyrics:
            gen_lrc = await _fetch_auto_generated_lyrics(client, clean_artist, title, file_path=file_path)
            if gen_lrc:
                return {"synced_lyrics": gen_lrc, "plain_lyrics": ""}
    except Exception:
        pass

    return {"synced_lyrics": "", "plain_lyrics": embedded_lyrics}


async def _web_search_track_hint(client: httpx.AsyncClient, query: str) -> tuple[str, str]:
    """Use web search (DuckDuckGo HTML) to identify official 'Artist - Title' for hard-to-recognize files."""
    if not query.strip():
        return "", ""
    try:
        r = await client.get(
            "https://html.duckduckgo.com/html/",
            params={"q": f"{query} песня трек альбом"},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=6.0,
        )
        if r.status_code != 200:
            return "", ""
        titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', r.text, flags=re.DOTALL)
        for raw in titles[:5]:
            clean = html.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
            clean = re.sub(r"\s*[-|—–]\s*(?:Яндекс Музыка|Spotify|SoundCloud|Genius|Apple Music|YouTube|Текст песни|скачать.*|слушать.*)$", "", clean, flags=re.IGNORECASE)
            a, t = _split_artist_title(_clean_tag_text(clean, strip_parens=True))
            if a and t:
                return a, t
    except Exception:
        pass
    return "", ""


async def _search_by_known_artists(
    client: httpx.AsyncClient,
    raw_title: str,
    file_duration: int,
    known_artists: list[str],
) -> dict[str, str] | None:
    """
    For hard-to-identify files (e.g. 'Йсскуство'), query each artist already in the library
    ('Йсскуство Кишлак', etc.) and confirm by matching track duration (±5s).
    """
    if not raw_title or not known_artists or raw_title.strip().isdigit() or len(raw_title.strip()) < 3:
        return None

    for artist in known_artists[:15]:
        if not artist or artist == "Неизвестный исполнитель":
            continue
        q = f"{raw_title} {artist}".strip()
        try:
            r_it, r_dz = await asyncio.gather(
                client.get("https://itunes.apple.com/search", params={"term": q, "entity": "song", "limit": 5, "country": "RU"}, timeout=6.0),
                client.get("https://api.deezer.com/search", params={"q": q, "limit": 5}, timeout=6.0),
            )
            cands: list[dict[str, Any]] = []
            if r_it.status_code == 200:
                for x in r_it.json().get("results", []):
                    cands.append({
                        "title": x.get("trackName", ""),
                        "artist": x.get("artistName", ""),
                        "album": x.get("collectionName", ""),
                        "cover_url": (x.get("artworkUrl100") or "").replace("100x100bb", "600x600bb"),
                        "duration": int((x.get("trackTimeMillis") or 0) // 1000),
                    })
            if r_dz.status_code == 200:
                for x in r_dz.json().get("data", []):
                    alb = x.get("album") or {}
                    art = x.get("artist") or {}
                    cands.append({
                        "title": x.get("title", ""),
                        "artist": art.get("name", ""),
                        "album": alb.get("title", ""),
                        "cover_url": alb.get("cover_xl") or alb.get("cover_big") or alb.get("cover_medium") or "",
                        "duration": int(x.get("duration") or 0),
                    })
            for c in cands:
                cdur = int(c.get("duration") or 0)
                if file_duration > 0 and cdur > 0 and abs(cdur - file_duration) <= 5:
                    if SequenceMatcher(None, _norm_cmp(raw_title), _norm_cmp(c["title"])).ratio() >= 0.45:
                        return {k: str(v) for k, v in c.items() if k != "duration"}

            # Also check SoundCloud if iTunes/Deezer didn't match duration
            def _sc_dur() -> dict[str, str] | None:
                import yt_dlp
                with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}) as ydl:
                    info = ydl.extract_info(f"scsearch3:{q}", download=False)
                    for e in info.get("entries") or []:
                        if not e:
                            continue
                        cdur = int(round(e.get("duration") or 0))
                        if file_duration > 0 and cdur > 0 and abs(cdur - file_duration) <= 5:
                            thumbs = e.get("thumbnails") or []
                            cov = thumbs[-1].get("url", "") if thumbs else (e.get("thumbnail") or "")
                            if "avatars-" in cov or "default_avatar" in cov:
                                cov = ""
                            sp_a, sp_t = _split_artist_title((e.get("title") or "").strip())
                            return {
                                "title": format_title_case(sp_t or e.get("title", "")),
                                "artist": format_title_case(sp_a or artist),
                                "album": "",
                                "cover_url": cov,
                                "is_soundcloud": "1",
                            }
                return None

            sc_hit = await asyncio.to_thread(_sc_dur)
            if sc_hit:
                return sc_hit
        except Exception:
            pass
    return None


async def _identify_by_embedded_lyrics(client: httpx.AsyncClient, embedded_lyrics: str) -> dict[str, str] | None:
    """If the file already contains lyrics, use the first clean lyric line to identify the song via LRCLIB."""
    if not embedded_lyrics:
        return None
    for line in embedded_lyrics.splitlines():
        clean = re.sub(r"\[[^\]]*\]", "", line).strip()
        if len(clean) >= 12 and not clean.lower().startswith(("куплет", "припев", "intro", "verse", "chorus")):
            try:
                r = await client.get("https://lrclib.net/api/search", params={"q": clean}, timeout=6.0)
                if r.status_code == 200:
                    items = r.json()
                    if isinstance(items, list) and items:
                        top = items[0]
                        return {
                            "title": top.get("trackName", ""),
                            "artist": top.get("artistName", ""),
                            "album": top.get("albumName", ""),
                        }
            except Exception:
                pass
            break
    return None


def _genius_artists(obj: dict[str, Any]) -> str:
    prims = [
        _clean_tag_text(p.get("name", ""), strip_parens=True)
        for p in (obj.get("primary_artists") or [])
        if p.get("name")
    ]
    if not prims:
        pa = _clean_tag_text((obj.get("primary_artist") or {}).get("name", ""), strip_parens=True)
        if pa:
            prims = [pa]
    feats = [
        _clean_tag_text(f.get("name", ""), strip_parens=True)
        for f in (obj.get("featured_artists") or [])
        if f.get("name")
    ]
    seen: list[str] = []
    for a in prims + feats:
        if a and a.lower() not in {x.lower() for x in seen}:
            seen.append(a)
    return " & ".join(seen)


def _valid_genius_img(u: str) -> str:
    if not u or "default_cover_image" in u or "default_avatar" in u:
        return ""
    return u


async def _search_genius_api(
    client: httpx.AsyncClient,
    query: str,
    token: str,
    query_title: str = "",
    query_artist: str = "",
) -> dict[str, str] | None:
    """Use official Genius API (api.genius.com) with strict title/artist verification."""
    if not token or not query.strip():
        return None
    headers = {"Authorization": f"Bearer {token.strip()}"}
    try:
        r = await client.get(
            "https://api.genius.com/search",
            params={"q": query},
            headers=headers,
            timeout=7.0,
        )
        if r.status_code != 200:
            return None
        hits = ((r.json().get("response") or {}).get("hits")) or []
        candidates: list[dict[str, str]] = []
        for h in hits[:8]:
            res = h.get("result") or {}
            if h.get("type") == "song" and res.get("id"):
                raw_g_title = res.get("title", "")
                clean_g_title = re.sub(r"\s*\*+$", "", _clean_tag_text(raw_g_title, strip_parens=True)).strip()
                all_art = _genius_artists(res)
                is_variant = bool(re.search(r"\((?:full|snippet|demo|live|acoustic|remix|cover|соvеr)\b", raw_g_title, re.I))
                candidates.append({
                    "id": str(res["id"]),
                    "title": clean_g_title,
                    "artist": all_art,
                    "album": "",
                    "cover_url": _valid_genius_img(res.get("song_art_image_url") or res.get("header_image_url") or ""),
                    "_variant": "1" if is_variant else "0",
                })
        # Prefer non-variant hits first while keeping only hits that pass _pick_best_match
        matching: list[dict[str, str]] = []
        for c in sorted(candidates, key=lambda x: x["_variant"]):
            if _pick_best_match(query_title or query, query_artist, [c]):
                matching.append(c)
        if not matching:
            return None

        fallback_res: dict[str, str] | None = None
        for cand in matching[:3]:
            sr = await client.get(f"https://api.genius.com/songs/{cand['id']}", headers=headers, timeout=7.0)
            if sr.status_code != 200:
                continue
            song_obj = (sr.json().get("response") or {}).get("song") or {}
            alb_obj = song_obj.get("album") or {}
            full_art = _genius_artists(song_obj) or cand["artist"]
            raw_alb = _clean_tag_text(alb_obj.get("name") or "", strip_parens=True)
            clean_alb = _clean_album_tag(raw_alb)
            if clean_alb.lower() in ("null", "none", "unknown", "unreleased"):
                clean_alb = ""
            cov_url = (
                _valid_genius_img(alb_obj.get("cover_art_url") or "")
                or _valid_genius_img(song_obj.get("song_art_image_url") or "")
                or cand["cover_url"]
            )
            entry = {
                "title": re.sub(r"\s*\*+$", "", _clean_tag_text(song_obj.get("title") or cand["title"], strip_parens=True)).strip(),
                "artist": full_art,
                "album": clean_alb,
                "cover_url": cov_url,
            }
            if clean_alb:
                return entry
            if fallback_res is None:
                fallback_res = entry
        return fallback_res or {k: v for k, v in matching[0].items() if not k.startswith("_")}
    except Exception:
        pass
    return None


_YM_ARTIST_CACHE: dict[str, list[dict]] = {}


def _parse_ym_track(t: dict) -> dict:
    albs = t.get("albums") or []
    cov = t.get("coverUri") or (albs[0].get("coverUri") if albs else "") or ""
    arts = [_clean_tag_text(a.get("name") or "", strip_parens=True) for a in (t.get("artists") or []) if a.get("name")]
    return {
        "title": _clean_tag_text(t.get("title") or "", strip_parens=True),
        "artist": " & ".join(arts),
        "album": _clean_album_tag((albs[0].get("title") if albs else "") or ""),
        "album_id": (albs[0].get("id") if albs else None),
        "duration": round((t.get("durationMs") or 0) / 1000),
        "cover_url": f"https://{cov.replace('%%', '600x600')}" if cov else "",
    }


async def _get_yandex_artist_catalog(client: httpx.AsyncClient, artist: str) -> list[dict]:
    key = _norm_cmp(artist)
    if not key:
        return []
    if key in _YM_ARTIST_CACHE:
        return _YM_ARTIST_CACHE[key]
    tracks: list[dict] = []
    search_names = [artist]
    if has_latin(artist) and not has_cyrillic(artist):
        cyr_a = transliterate_lat_to_cyr(artist)
        if cyr_a and cyr_a != artist.lower():
            search_names.append(cyr_a)
    for s_name in search_names:
        if tracks:
            break
        s_key = _norm_cmp(s_name)
        try:
            r = await client.get(
                "https://api.music.yandex.net/search",
                params={"text": s_name, "type": "artist", "page": 0},
                timeout=6.0,
            )
            if r.status_code == 200:
                arts = (r.json().get("result") or {}).get("artists", {}).get("results") or []
                chosen = (
                    next((a for a in arts if _norm_cmp(a.get("name") or "") == s_key and ((a.get("counts") or {}).get("tracks") or 0) > 0), None)
                    or next((a for a in arts if ((a.get("counts") or {}).get("tracks") or 0) > 0), None)
                    or (arts[0] if arts else None)
                )
                if chosen and chosen.get("id"):
                    tr = await client.get(
                        f"https://api.music.yandex.net/artists/{chosen['id']}/tracks",
                        params={"page": 0, "page-size": 200},
                        timeout=7.0,
                    )
                    if tr.status_code == 200:
                        tracks = [_parse_ym_track(t) for t in ((tr.json().get("result") or {}).get("tracks") or [])]
        except Exception:
            pass
    _YM_ARTIST_CACHE[key] = tracks
    return tracks


async def _search_yandex_music(
    client: httpx.AsyncClient, query: str, q_title: str, q_artist: str, duration: int = 0
) -> dict | None:
    if q_artist:
        cat = await _get_yandex_artist_catalog(client, q_artist)
        if cat:
            pool = [c for c in cat if not duration or not c.get("duration") or abs(c["duration"] - duration) <= 15] or cat
            m = _pick_best_match(q_title, q_artist, pool)
            if m:
                return m
    try:
        r = await client.get(
            "https://api.music.yandex.net/search",
            params={"text": query, "type": "track", "page": 0},
            timeout=6.0,
        )
        if r.status_code == 200:
            list_res = ((r.json().get("result") or {}).get("tracks") or {}).get("results") or []
            cands = [_parse_ym_track(t) for t in list_res[:10]]
            pool = [c for c in cands if not duration or not c.get("duration") or abs(c["duration"] - duration) <= 15] or cands
            return _pick_best_match(q_title, q_artist, pool)
    except Exception:
        pass
    return None


async def _search_yandex_album_cover(client: httpx.AsyncClient, artist: str, album: str) -> str:
    """Search Yandex Music for an album cover by (artist, album)."""
    if not artist or not album:
        return ""
    try:
        r = await client.get(
            "https://api.music.yandex.net/search",
            params={"text": f"{artist} {album}".strip(), "type": "album", "page": 0},
            timeout=5.0,
        )
        if r.status_code == 200:
            albs = ((r.json().get("result") or {}).get("albums") or {}).get("results") or []
            q_alb = _norm_cmp(album)
            q_art = _norm_cmp(artist)
            for a in albs[:5]:
                a_tit = _norm_cmp(a.get("title") or "")
                a_arts = _norm_cmp(" ".join(x.get("name") or "" for x in (a.get("artists") or [])))
                if (q_alb in a_tit or a_tit in q_alb) and (not q_art or q_art in a_arts or a_arts in q_art):
                    cov = a.get("coverUri") or ""
                    if cov:
                        return f"https://{cov.replace('%%', '600x600')}"
    except Exception:
        pass
    return ""


async def _search_lrclib_album(client: httpx.AsyncClient, artist: str, title: str, duration: int = 0) -> str:
    """Find canonical album name from LRCLIB when streaming search missed it (preferring real albums over singles)."""
    if not title:
        return ""
    try:
        r = await client.get(
            "https://lrclib.net/api/search",
            params={"q": f"{artist} {title}".strip()},
            timeout=5.0,
        )
        if r.status_code != 200:
            return ""
        items = r.json()
        if not isinstance(items, list):
            return ""
        qt = _norm_cmp(title)
        qa = _norm_cmp(artist)
        best_alb = ""
        best_score = 0.0
        for x in items[:12]:
            xt = _norm_cmp(x.get("trackName") or "")
            xa = _norm_cmp((x.get("artistName") or "").replace("- Topic", ""))
            xalb = _clean_album_tag(x.get("albumName") or "")
            if not xalb or not xt:
                continue
            if qa and xa and qa not in xa and xa not in qa:
                continue
            ts = SequenceMatcher(None, qt, xt).ratio()
            if ts < 0.72 and qt not in xt:
                continue
            dur = round(x.get("duration") or 0)
            if duration > 10 and dur > 10 and abs(dur - duration) > 6:
                continue
            # Prefer real album names over single/self-titled/topic
            score = ts + (0.35 if _norm_cmp(xalb) != qt and _norm_cmp(xalb) != qa else 0.0)
            if score > best_score:
                best_score = score
                best_alb = xalb
        return best_alb
    except Exception:
        return ""


async def _match_by_artist_duration(client: httpx.AsyncClient, artist: str, duration: int) -> dict | None:
    """Method 4: Match a track solely by artist discography and exact duration (±2s)."""
    if not artist or duration <= 10:
        return None
    cat = await _get_yandex_artist_catalog(client, artist)
    if not cat:
        return None
    exact = [t for t in cat if t.get("duration") and abs(t["duration"] - duration) <= 2]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return min(exact, key=lambda t: abs(t["duration"] - duration))
    return None


async def _transcribe_chorus_snippet(file_path: Path, duration: int) -> str:
    """Method 2: Extract a 20s chorus window (35%-65%) and transcribe with Whisper for lyrics search."""
    if not file_path.is_file() or duration < 25:
        return ""
    try:
        import av, tempfile
        start_sec = max(10, int(duration * 0.35))
        with av.open(str(file_path)) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if not stream:
                return ""
            container.seek(int(start_sec * av.time_base), any_frame=False, backward=True)
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            try:
                out_c = av.open(str(tmp_path), "w")
                out_s = out_c.add_stream("pcm_s16le", rate=16000)
                out_s.layout = "mono"
                resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
                collected = 0.0
                for frame in container.decode(stream):
                    t_s = float(frame.pts * stream.time_base) if frame.pts is not None else 0.0
                    if t_s < start_sec:
                        continue
                    for rf in resampler.resample(frame):
                        for pkt in out_s.encode(rf):
                            out_c.mux(pkt)
                        collected += rf.samples / 16000.0
                    if collected >= 22.0:
                        break
                for pkt in out_s.encode(None):
                    out_c.mux(pkt)
                out_c.close()
                _, snippet = await _transcribe_audio_chunks(tmp_path, max_chunks=2)
                return snippet
            finally:
                tmp_path.unlink(missing_ok=True)
    except Exception:
        return ""


async def _recognize_audio_shazam(file_path: Path, duration: int = 0) -> dict[str, str] | None:
    """Identify an audio file by acoustic fingerprint via Shazam (using PyAV WAV chunks)."""
    if not file_path.is_file():
        return None
    try:
        import io
        import wave
        import av
        from shazamio import Shazam
    except Exception:
        return None

    def _extract_wav(offset_sec: int, dur_sec: int = 15) -> bytes:
        with av.open(str(file_path)) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if not stream:
                return b""
            if offset_sec > 0:
                container.seek(int(offset_sec * av.time_base))
            resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
            pcm = bytearray()
            target_bytes = dur_sec * 16000 * 2
            for frame in container.decode(stream):
                for rframe in resampler.resample(frame):
                    pcm.extend(bytes(rframe.planes[0]))
                if len(pcm) >= target_bytes:
                    break
        if len(pcm) < 16000 * 2 * 3:
            return b""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(bytes(pcm[:target_bytes]))
        return buf.getvalue()

    offsets = [25, 65, 95]
    if duration > 40:
        offsets = [max(5, int(duration * 0.2)), max(15, int(duration * 0.55)), max(25, int(duration * 0.78))]

    shazam = Shazam()
    for off in offsets:
        try:
            wav_bytes = await asyncio.to_thread(_extract_wav, off)
            if not wav_bytes:
                continue
            out = await shazam.recognize(wav_bytes)
            tr = out.get("track") or {}
            title = (tr.get("title") or "").strip()
            artist = (tr.get("subtitle") or "").strip()
            if title and artist:
                images = tr.get("images") or {}
                cov = images.get("coverarthq") or images.get("coverart") or ""
                alb = ""
                for sec in tr.get("sections") or []:
                    if sec.get("type") == "SONG":
                        for md in sec.get("metadata") or []:
                            if (md.get("title") or "").lower() == "album":
                                alb = (md.get("text") or "").strip()
                                break
                return {"title": title, "artist": artist, "album": alb, "cover_url": cov}
        except Exception:
            continue
    return None


async def resolve_track_metadata(
    file_path: Path,
    original_filename: str,
    covers_dir: Path,
    track_id: str,
    hint_title: str = "",
    hint_artist: str = "",
    hint_album: str = "",
    hint_cover_url: str = "",
    known_artists: list[str] | None = None,
    allow_auto_lyrics: bool = True,
    genius_token: str = "",
) -> dict[str, Any]:
    """
    Resolve track title, artist, album, cover art (or artist photo fallback), and dominant colors.
    Handles transliterated filenames like 'odin_doma' -> 'Один дома'.
    """
    embedded = extract_embedded_metadata(file_path)
    fn_artist, fn_title = clean_filename(original_filename)

    raw_title = _clean_tag_text(hint_title or embedded["title"] or fn_title or Path(original_filename).stem, strip_parens=True)
    raw_artist = _clean_tag_text(hint_artist or embedded["artist"] or fn_artist, strip_parens=True)
    raw_title = re.sub(r"\s+(?:pri\s+uch\.?|при\s+уч\.?)\s+.*$", "", raw_title, flags=re.IGNORECASE).strip()
    raw_album = _clean_album_tag(hint_album or embedded["album"])

    # If artist has '/' or standalone ' h '/' х ' (e.g. 'Кишлак/мяучело', 'semsot sem h kishlak'), normalize separator
    if "/" in raw_artist:
        raw_artist = " & ".join(p.strip() for p in raw_artist.split("/") if p.strip())
    raw_artist = re.sub(r"\s+[hхx×]\s+", " & ", raw_artist, flags=re.IGNORECASE)

    raw_artist_unstripped = _clean_tag_text(hint_artist or embedded["artist"] or fn_artist, strip_parens=False)
    # If artist was embedded inside the title string (e.g. 'Кишлак - Угу'), separate them
    split_a, split_t = _split_artist_title(raw_title)
    if split_a:
        known_split_low = {_norm_cmp(a) for a in (known_artists or []) if a} | {
            "автостопом по фазе сна", "кишлак", "cupsize", "madk1d", "lida", "полматери", "семьсот семь", "нервы", "лиззз", "рейчи"
        }
        if (
            not raw_artist
            or _is_acronym_match(raw_artist, split_a)
            or any(_is_acronym_match(p.strip("() "), split_a) for p in re.split(r"[\s()]+", raw_artist_unstripped) if p.strip("() "))
            or _norm_cmp(raw_artist) in _norm_cmp(split_a)
            or (_norm_cmp(split_a) in known_split_low and _norm_cmp(raw_artist) not in known_split_low)
        ):
            raw_artist, raw_title = split_a, split_t

    _early_aliases = {
        "апфс": "Автостопом по фазе сна",
        "apfs": "Автостопом по фазе сна",
        "кишлак апфс": "Автостопом по фазе сна",
        "kishlak apfs": "Автостопом по фазе сна",
        "пм": "Полматери",
        "kapsajz": "CUPSIZE",
        "капсайз": "CUPSIZE",
        "kapsajz rejchi": "CUPSIZE, Рейчи",
        "капсайз рейчи": "CUPSIZE, Рейчи",
    }
    raw_artist = _early_aliases.get(_norm_cmp(raw_artist), raw_artist)
    if re.match(r"^(?:avtostopom\s+po\s+faze\s+sna|автостопом\s+по\s+фазе\s+сна)\s+\S+", raw_artist, re.IGNORECASE):
        raw_artist = "Автостопом по фазе сна"

    # Preserve (old) / (cover) tag (including bare trailing 'old'/'cover') while searching canonical same-named song
    _suf_m = re.search(r"\s*(\((?:old|cover)\b[^)]*\)|\[(?:old|cover)\b[^\]]*\])", raw_title, re.IGNORECASE)
    preserved_suffix = _suf_m.group(1).strip() if _suf_m else ""
    if preserved_suffix and _suf_m:
        raw_title = (raw_title[:_suf_m.start()] + raw_title[_suf_m.end():]).strip()
        if re.search(r"\bold\b", preserved_suffix, re.IGNORECASE):
            preserved_suffix = "(old)"
    else:
        _bare_suf = re.search(r"\s+(old|cover)$", raw_title, re.IGNORECASE)
        if _bare_suf:
            preserved_suffix = f"({_bare_suf.group(1).lower()})"
            raw_title = raw_title[:_bare_suf.start()].strip()

    # Build search candidates (original + transliterated Cyrillic if Latin)
    queries: list[str] = []
    base_q = f"{raw_artist} {raw_title}".strip() if raw_artist else raw_title
    if base_q:
        if "salt snuff" in base_q.lower():
            queries.append(re.sub(r"salt\s+snuff", "$alt $nuff", base_q, flags=re.IGNORECASE))
        queries.append(base_q)
    if has_latin(base_q) and not has_cyrillic(base_q):
        cyr_q = transliterate_lat_to_cyr(base_q)
        if cyr_q and cyr_q != base_q.lower():
            queries.insert(0, cyr_q)  # Try Russian match first for transliterated filenames
    elif has_cyrillic(raw_title):
        lat_title = transliterate_cyr_to_lat(raw_title)
        if lat_title and lat_title != raw_title.lower():
            lat_q = f"{raw_artist} {lat_title}".strip() if raw_artist else lat_title
            queries.append(lat_q)

    matched: dict[str, str] | None = None
    artist_photo_url = ""

    async with httpx.AsyncClient(follow_redirects=True) as client:
        # If file already has embedded lyrics, use them to help identify unknown title/artist/album
        if embedded.get("embedded_lyrics") and (not raw_artist or not raw_album):
            lyr_id = await _identify_by_embedded_lyrics(client, embedded["embedded_lyrics"])
            if lyr_id:
                if not raw_artist and lyr_id.get("artist"):
                    raw_artist = lyr_id["artist"]
                if not raw_album and lyr_id.get("album"):
                    raw_album = lyr_id["album"]
                if lyr_id.get("title"):
                    raw_title = lyr_id["title"]
                queries.insert(0, f"{raw_artist} {raw_title}".strip())
        numeric_only_title = bool(not embedded["title"] and not hint_title and raw_title.strip().isdigit())
        for q in ([] if numeric_only_title else queries[:3]):
            ym_res = await _search_yandex_music(client, q, raw_title, raw_artist, embedded["duration"])
            if ym_res:
                matched = ym_res
                if matched.get("album") and matched.get("cover_url"):
                    break
            deezer_res = await _search_deezer(client, q, raw_title, raw_artist, raw_album)
            itunes_res = await _search_itunes(client, q, raw_title, raw_artist, raw_album)

            # Prefer whichever matched best
            if itunes_res:
                if not matched:
                    matched = itunes_res
                else:
                    if not matched.get("album") and itunes_res.get("album"):
                        matched["album"] = itunes_res["album"]
                    if not matched.get("cover_url") and itunes_res.get("cover_url"):
                        matched["cover_url"] = itunes_res["cover_url"]
            if deezer_res:
                if deezer_res.get("artist_photo_url"):
                    artist_photo_url = deezer_res["artist_photo_url"]
                if not matched:
                    matched = deezer_res
                else:
                    if not matched.get("album") and deezer_res.get("album"):
                        matched["album"] = deezer_res["album"]
                    if not matched.get("cover_url") and deezer_res.get("cover_url"):
                        matched["cover_url"] = deezer_res["cover_url"]
            if matched and matched.get("album") and matched.get("cover_url"):
                break

        # Method 4: Artist + exact duration (±2s) ONLY when title was missing/numeric/generic
        if not matched and raw_artist and embedded["duration"] > 10 and (numeric_only_title or not raw_title or len(raw_title.strip()) <= 2):
            matched = await _match_by_artist_duration(client, raw_artist, embedded["duration"])

        # If iTunes & Deezer missed and artist was unknown, try matching with every known artist from library + duration
        if not matched and not raw_artist and known_artists and not numeric_only_title:
            matched = await _search_by_known_artists(client, raw_title, embedded["duration"], known_artists)

        # Web browser search fallback if still unmatched
        if not matched and not numeric_only_title:
            web_a, web_t = await _web_search_track_hint(client, base_q)
            if web_a and web_t:
                dz_web = await _search_deezer(client, f"{web_a} {web_t}", web_t, web_a, raw_album)
                it_web = await _search_itunes(client, f"{web_a} {web_t}", web_t, web_a, raw_album)
                matched = it_web or dz_web or {"artist": web_a, "title": web_t, "album": "", "cover_url": ""}

        # Official Genius API lookup (provides album + high-res cover even for underground/unreleased tracks)
        genius_cover_url = ""
        genius_found_album = False
        if genius_token and not numeric_only_title:
            _looks_en = bool(re.search(r"(?:oo|ee|ea|th|qu|w|x)", raw_title.lower()))
            g_title = (matched or {}).get("title") or (
                transliterate_lat_to_cyr(raw_title) if (has_latin(raw_title) and not has_cyrillic(raw_title) and not _looks_en) else raw_title
            )
            g_artist = (matched or {}).get("artist") or (
                transliterate_lat_to_cyr(raw_artist) if (has_latin(raw_artist) and not has_cyrillic(raw_artist)) else raw_artist
            )
            g_q = f"{g_artist} {g_title}".strip() or (queries[0] if queries else base_q)
            g_res = await _search_genius_api(client, g_q, genius_token, g_title, g_artist)
            if g_res:
                genius_cover_url = g_res.get("cover_url") or ""
                if g_res.get("album"):
                    genius_found_album = True
                if not matched:
                    matched = g_res
                else:
                    cur_alb = matched.get("album") or ""
                    cur_art = matched.get("artist") or ""
                    g_alb = g_res.get("album") or ""
                    cur_alb_weak = (
                        not cur_alb
                        or cur_alb.lower() in ("null", "сингл", "unreleased")
                        or "single" in cur_alb.lower()
                        or _norm_cmp(cur_alb) == _norm_cmp(matched.get("title") or "")
                        or (cur_art and (_norm_cmp(cur_alb) == _norm_cmp(cur_art) or _norm_cmp(cur_alb) in _norm_cmp(cur_art)))
                    )
                    if g_alb and cur_alb_weak:
                        matched["album"] = g_alb
                        if genius_cover_url:
                            matched["cover_url"] = genius_cover_url
                            matched.pop("is_soundcloud", None)
                    elif genius_cover_url and (not matched.get("cover_url") or matched.get("is_soundcloud")):
                        matched["cover_url"] = genius_cover_url
                        matched.pop("is_soundcloud", None)
                    if g_res.get("title") and matched.get("is_soundcloud"):
                        matched["title"] = g_res["title"]
                    if g_res.get("artist") and any(sep in g_res["artist"] for sep in ("&", ",")) and not any(sep in cur_art for sep in ("&", ",")):
                        matched["artist"] = g_res["artist"]

        # If raw_artist is empty and raw_title has 4+ words (e.g. 'lida polmateri vse budet tak'),
        # try splitting leading 1-2 words as artist and searching MusicBrainz / iTunes
        if not matched and not raw_artist and len(raw_title.split()) >= 4:
            words = raw_title.split()
            for k in (2, 1):
                cand_a = " ".join(words[:k])
                cand_t = " ".join(words[k:])
                cand_t_cyr = transliterate_lat_to_cyr(cand_t) if (has_latin(cand_t) and not has_cyrillic(cand_t)) else cand_t
                cand_a_cyr = transliterate_lat_to_cyr(cand_a) if (has_latin(cand_a) and not has_cyrillic(cand_a)) else cand_a
                mb_hit = await _search_album_info(client, cand_a.split()[0], cand_t_cyr) or await _search_album_info(client, cand_a_cyr.split()[0], cand_t_cyr)
                if mb_hit and mb_hit.get("album"):
                    matched = {
                        "artist": format_title_case(cand_a) if k == 1 else f"{words[0].capitalize()} & {cand_a_cyr.split()[1].capitalize()}",
                        "title": format_title_case(cand_t_cyr),
                        "album": mb_hit["album"],
                        "cover_url": mb_hit.get("cover_url", ""),
                    }
                    break

        # Method 2: Chorus STT (35%-65% window) -> lyrics search (if still unmatched after Shazam)
        transcribed_lrc = ""
        if not matched and allow_auto_lyrics and file_path.is_file():
            lyr_snippet = await _transcribe_chorus_snippet(file_path, embedded["duration"])
            if not lyr_snippet:
                transcribed_lrc, lyr_snippet = await _transcribe_audio_chunks(file_path, max_chunks=2)
            if lyr_snippet:
                lyr_id = await _identify_by_embedded_lyrics(client, lyr_snippet)
                if lyr_id and lyr_id.get("title"):
                    lt = _clean_tag_text(lyr_id["title"], strip_parens=True)
                    la = _clean_tag_text(lyr_id.get("artist", ""), strip_parens=True)
                    sp_a, sp_t = _split_artist_title(lt)
                    if sp_a:
                        la, lt = sp_a, sp_t
                    sq_lyr = f"{la} {lt}".strip()
                    ym_lyr = await _search_yandex_music(client, sq_lyr, lt, la, embedded["duration"])
                    dz_lyr = None if (ym_lyr and ym_lyr.get("album") and ym_lyr.get("cover_url")) else await _search_deezer(client, sq_lyr, lt, la, lyr_id.get("album", ""))
                    it_lyr = None if (ym_lyr and ym_lyr.get("album") and ym_lyr.get("cover_url")) else await _search_itunes(client, sq_lyr, lt, la, lyr_id.get("album", ""))
                    g_lyr = (await _search_genius_api(client, sq_lyr, genius_token, lt, la)) if (genius_token and not (ym_lyr and ym_lyr.get("album") and ym_lyr.get("cover_url"))) else None
                    matched = ym_lyr or it_lyr or dz_lyr or g_lyr or {
                        "title": lt,
                        "artist": la,
                        "album": lyr_id.get("album", ""),
                        "cover_url": "",
                    }
                    if g_lyr:
                        if g_lyr.get("album") and not matched.get("album"):
                            matched["album"] = g_lyr["album"]
                        if g_lyr.get("cover_url") and not matched.get("cover_url"):
                            matched["cover_url"] = g_lyr["cover_url"]

        # If still unmatched (or numeric-only filename like '32295.mp3'), try Shazam audio fingerprinting
        if not matched and file_path.is_file():
            shaz_res = await _recognize_audio_shazam(file_path, embedded["duration"])
            if shaz_res:
                sa, st = _split_artist_title(shaz_res.get("title", ""))
                if sa and st:
                    shaz_res["artist"] = sa
                    shaz_res["title"] = st
                # Verify Shazam artist/title against Genius (catches reuploaders like 'nowsflp' when canonical artist is in library/Genius)
                if genius_token:
                    g_shaz = await _search_genius_api(
                        client,
                        f"{shaz_res['artist']} {shaz_res['title']}".strip(),
                        genius_token,
                        shaz_res["title"],
                        shaz_res["artist"],
                    )
                    if not g_shaz and known_artists:
                        known_low = {_norm_cmp(a) for a in known_artists if a and _norm_cmp(a) != _norm_cmp(shaz_res["artist"])}
                        if known_low:
                            try:
                                gr = await client.get(
                                    "https://api.genius.com/search",
                                    params={"q": shaz_res["title"]},
                                    headers={"Authorization": f"Bearer {genius_token.strip()}"},
                                    timeout=7.0,
                                )
                                if gr.status_code == 200:
                                    for h in (gr.json().get("response") or {}).get("hits") or []:
                                        res = h.get("result") or {}
                                        g_art = _genius_artists(res)
                                        g_tit = _clean_tag_text(res.get("title") or "", strip_parens=True)
                                        if (
                                            g_art
                                            and any(ka in _norm_cmp(g_art) for ka in known_low)
                                            and SequenceMatcher(None, _norm_cmp(shaz_res["title"]), _norm_cmp(g_tit)).ratio() >= 0.72
                                        ):
                                            g_shaz = await _search_genius_api(
                                                client,
                                                f"{g_art} {g_tit}".strip(),
                                                genius_token,
                                                g_tit,
                                                g_art,
                                            )
                                            if g_shaz:
                                                break
                            except Exception:
                                pass
                    if g_shaz:
                        shaz_res = g_shaz
                        genius_cover_url = g_shaz.get("cover_url") or genius_cover_url
                raw_a_norm = _norm_cmp(raw_artist)
                shaz_a_norm = _norm_cmp(shaz_res.get("artist") or "")
                known_low_set = {_norm_cmp(a) for a in (known_artists or []) if a} | {
                    "автостопом по фазе сна", "кишлак", "cupsize", "madk1d", "lida", "полматери", "семьсот семь", "нервы"
                }
                raw_a_parts = [_norm_cmp(p) for p in re.split(r"\s*[&,]\s*", raw_artist) if _norm_cmp(p)]
                if raw_a_norm and (raw_a_norm in known_low_set or any(p in known_low_set for p in raw_a_parts)) and shaz_a_norm and raw_a_norm not in shaz_a_norm and shaz_a_norm not in raw_a_norm:
                    # Shazam matched an unrelated reuploader (e.g. nexizes) for a known artist's unreleased track — keep known artist & original title
                    shaz_res = None
                else:
                    sq = f"{shaz_res['artist']} {shaz_res['title']}".strip()
                    ym_s = await _search_yandex_music(client, sq, shaz_res["title"], shaz_res["artist"], embedded["duration"])
                    dz_s = None if (ym_s and ym_s.get("album") and ym_s.get("cover_url")) else await _search_deezer(client, sq, shaz_res["title"], shaz_res["artist"], shaz_res.get("album", ""))
                    it_s = None if (ym_s and ym_s.get("album") and ym_s.get("cover_url")) else await _search_itunes(client, sq, shaz_res["title"], shaz_res["artist"], shaz_res.get("album", ""))
                    matched = ym_s or it_s or dz_s or shaz_res
                    if shaz_res.get("album") and (not matched.get("album") or matched.get("album", "").lower() in ("null", "сингл")):
                        matched["album"] = shaz_res["album"]
                    if not matched.get("cover_url") and shaz_res.get("cover_url"):
                        matched["cover_url"] = shaz_res["cover_url"]
                    raw_title = matched.get("title") or shaz_res["title"]
                    raw_artist = matched.get("artist") or shaz_res["artist"]
                    if matched.get("album"):
                        raw_album = matched["album"]

        # If iTunes & Deezer missed (niche/underground artist like 'Автостопом по фазе сна' / 'АПФС'),
        # verify against SoundCloud (skip for meaningless numeric-only filenames)
        if not matched and not numeric_only_title:
            for q in queries[:2]:
                sc_res = await _search_soundcloud_track(q, raw_title, raw_artist)
                if sc_res:
                    ra_n = _norm_cmp(raw_artist)
                    sa_n = _norm_cmp(sc_res.get("artist") or "")
                    if ra_n and (not sa_n or (ra_n not in sa_n and sa_n not in ra_n and not _is_acronym_match(raw_artist, sc_res.get("artist") or ""))):
                        # Keep known artist & transliterated title instead of a random SoundCloud reuploader (e.g. '>^^<')
                        sc_res["artist"] = raw_artist
                        sc_res["title"] = raw_title
                    matched = sc_res
                    break

        # If raw_artist was an abbreviation (e.g. 'АПФС') and matched artist is the full name ('Автостопом по фазе сна'),
        # or vice versa, prefer the full official artist name
        matched_artist = (matched or {}).get("artist", "")
        if raw_artist and matched_artist and _is_acronym_match(raw_artist, matched_artist):
            final_artist = matched_artist
        elif raw_artist and matched_artist and _is_acronym_match(matched_artist, raw_artist):
            final_artist = format_title_case(raw_artist)
        else:
            final_artist = matched_artist or format_title_case(raw_artist) or "Неизвестный исполнитель"

        # Expand abbreviated or phonetically transliterated artist names (e.g. 'АПФС' / 'kishlak' -> 'Кишлак')
        if final_artist != "Неизвестный исполнитель":
            if raw_artist.lower() == "xe1to" and _norm_cmp(final_artist) == "ксейто":
                final_artist = "xe1to"
            if has_latin(final_artist) and not has_cyrillic(final_artist) and not matched:
                if is_russian_phonetic(final_artist):
                    cyr_a = format_title_case(transliterate_lat_to_cyr(final_artist))
                    if cyr_a:
                        final_artist = cyr_a
                elif not embedded["artist"] and not re.search(r"[\dx]", final_artist, re.I):
                    lat_photo = await _fetch_artist_photo(client, final_artist)
                    if lat_photo:
                        artist_photo_url = lat_photo
            final_artist = await _expand_abbreviated_artist(client, final_artist, raw_title, known_artists)

        # Transliterate Latin-transliterated Russian titles (e.g. 'koshka' -> 'Кошка', preserving 'Blood', 'Screech')
        raw_title_base = (matched or {}).get("title") or raw_title or fn_title
        is_sc_only = bool(matched and matched.get("is_soundcloud"))
        looks_english = bool(re.search(r"(?:oo|ee|ea|th|qu|w|x|ck|ght|tion|ph)", raw_title_base.lower())) and not is_russian_phonetic(raw_title_base)
        use_translit = (
            not looks_english
            and (not matched or is_sc_only)
            and has_latin(raw_title_base)
            and not has_cyrillic(raw_title_base)
            and (
                is_russian_phonetic(raw_title_base)
                or _norm_cmp(final_artist) in {"cupsize", "cupik", "кишлак", "автостопом по фазе сна", "lida", "полматери", "madk1d", "рейчи", "bisexual from the village"}
                or (not embedded["title"] and (len(raw_title_base.split()) >= 2 or has_cyrillic(final_artist)))
            )
        )
        raw_final_title = _clean_tag_text(
            transliterate_lat_to_cyr(raw_title_base) if use_translit else raw_title_base,
            strip_parens=True,
        )
        final_title = format_title_case(raw_final_title)
        if preserved_suffix and preserved_suffix.lower() not in final_title.lower():
            final_title = f"{final_title} {preserved_suffix}".strip()
        raw_alb_src = "" if is_sc_only else ((matched or {}).get("album") or "")
        final_album = _clean_album_tag(raw_alb_src or raw_album or "")
        if not final_album or _norm_cmp(final_album) == _norm_cmp(final_title):
            lrc_alb = await _search_lrclib_album(client, final_artist if final_artist != "Неизвестный исполнитель" else "", final_title, embedded["duration"])
            if lrc_alb:
                final_album = lrc_alb

        # Ensure artist is separated from title even if not matched online
        if final_artist != "Неизвестный исполнитель":
            if final_title.lower().startswith(final_artist.lower() + " "):
                stripped = final_title[len(final_artist):].lstrip(" -—–")
                if stripped:
                    final_title = format_title_case(stripped)

        # Expand abbreviated album names (e.g. 'СХИК2' -> 'Сборник хуйни и картинки 2')
        expanded_alb_cover = ""
        if final_album and final_album != "Сингл":
            final_album, expanded_alb_cover = await _expand_abbreviated_album(client, final_artist, final_album)

        # Post-resolution Genius pass (catches cases where raw_artist was abbreviated/transliterated/missing earlier)
        if genius_token and not genius_cover_url and final_artist != "Неизвестный исполнитель":
            g_res2 = await _search_genius_api(client, f"{final_artist} {final_title}".strip(), genius_token, final_title, final_artist)
            if g_res2:
                genius_cover_url = g_res2.get("cover_url") or ""
                g_alb2 = g_res2.get("album") or ""
                final_alb_weak = (
                    not final_album
                    or final_album.lower() in ("null", "сингл", "unreleased")
                    or "single" in final_album.lower()
                    or _norm_cmp(final_album) == _norm_cmp(final_title)
                    or _norm_cmp(final_album) == _norm_cmp(final_artist)
                    or _norm_cmp(final_album) in _norm_cmp(final_artist)
                )
                if g_alb2 and final_alb_weak:
                    final_album = g_alb2
                    genius_found_album = True
                if g_res2.get("artist") and any(sep in g_res2["artist"] for sep in ("&", ",")) and not any(sep in final_artist for sep in ("&", ",")):
                    final_artist = g_res2["artist"]

        # Bidirectional lookup: if album is missing or is a Single, try finding full album by (artist, title)
        found_in_official = bool(matched and not matched.get("is_soundcloud"))
        if not genius_found_album and (not final_album or final_album == "Сингл" or "single" in final_album.lower() or _norm_cmp(final_album) == _norm_cmp(final_title)) and final_artist != "Неизвестный исполнитель":
            alb_info = await _search_album_info(client, final_artist, final_title)
            if alb_info and alb_info.get("album"):
                na, nf = _norm_cmp(alb_info["album"]), _norm_cmp(final_artist)
                if na != nf and na not in nf:
                    final_album = alb_info["album"]
                    found_in_official = True
                    if not (matched or {}).get("cover_url") and alb_info.get("cover_url"):
                        expanded_alb_cover = alb_info["cover_url"]

        # If album is unknown or only a placeholder/unverified single, leave it empty ("")
        if final_album:
            final_album = _clean_album_tag(final_album)
        if not final_album or final_album.lower() in ("сингл", "unreleased", "unknown album", "[unknown album]", "null"):
            final_album = ""
        elif ("- single" in final_album.lower() or _norm_cmp(final_album) == _norm_cmp(final_title)) and not found_in_official:
            final_album = ""

        if final_album:
            final_album = final_album[0].upper() + final_album[1:]

        # Cover resolution:
        # 1. Official online album cover (iTunes / Deezer / CoverArtArchive / hint)
        # 2. High-res embedded cover in file (>= 20 KB, avoids tiny 10 KB site-watermark thumbnails)
        # 3. SoundCloud track/album artwork
        # 4. Any embedded cover in file
        # 5. Artist card photo (Deezer / TheAudioDB)
        cover_bytes: bytes | None = None
        cover_source = "none"

        official_candidates: list[tuple[str, str]] = []
        sc_candidates: list[tuple[str, str]] = []

        if genius_cover_url:
            official_candidates.append(("album", genius_cover_url))
        if matched and matched.get("cover_url"):
            if matched.get("is_soundcloud"):
                sc_candidates.append(("soundcloud", matched["cover_url"]))
            elif matched["cover_url"] != genius_cover_url:
                official_candidates.append(("album", matched["cover_url"]))
        if expanded_alb_cover:
            official_candidates.append(("album", expanded_alb_cover))
        if hint_cover_url:
            official_candidates.append(("album", hint_cover_url))

        if final_album and final_album not in ("Сингл", "Unreleased") and final_artist != "Неизвестный исполнитель":
            ym_alb_cov = await _search_yandex_album_cover(client, final_artist, final_album)
            if ym_alb_cov:
                official_candidates.insert(0, ("album", ym_alb_cov))
            alb_info = await _search_album_info(client, final_artist, final_album)
            if alb_info and alb_info.get("cover_url"):
                src_tag = alb_info.get("cover_source") or "album"
                if src_tag == "soundcloud":
                    sc_candidates.insert(0, ("soundcloud", alb_info["cover_url"]))
                elif genius_cover_url:
                    official_candidates.append(("album", alb_info["cover_url"]))
                else:
                    official_candidates.insert(0, ("album", alb_info["cover_url"]))

        # If we have no official album cover yet and genius_token is set, query Genius directly with final_artist + final_title
        if not official_candidates and genius_token and final_artist != "Неизвестный исполнитель":
            g_cov_res = await _search_genius_api(client, f"{final_artist} {final_title}", genius_token, final_title, final_artist)
            if g_cov_res and g_cov_res.get("cover_url"):
                official_candidates.append(("album", g_cov_res["cover_url"]))

        for src_kind, url in official_candidates:
            try:
                r = await client.get(url, timeout=10.0)
                if r.status_code == 200 and len(r.content) > 1000:
                    cover_bytes = r.content
                    cover_source = src_kind
                    break
            except Exception:
                pass

        if not cover_bytes and embedded["cover_bytes"] and len(embedded["cover_bytes"]) >= 20_000:
            cover_bytes = embedded["cover_bytes"]
            cover_source = "embedded"

        if not cover_bytes:
            if final_album and final_album != "Unreleased":
                sc_query = f"{final_artist if final_artist != 'Неизвестный исполнитель' else ''} {final_title}".strip()
                sc_cover_url = await _search_soundcloud_cover(sc_query)
                if sc_cover_url:
                    sc_candidates.append(("soundcloud", sc_cover_url))
            for src_kind, url in sc_candidates:
                try:
                    r = await client.get(url, timeout=10.0)
                    if r.status_code == 200 and len(r.content) > 1000:
                        cover_bytes = r.content
                        cover_source = src_kind
                        break
                except Exception:
                    pass

        if not cover_bytes and embedded["cover_bytes"]:
            cover_bytes = embedded["cover_bytes"]
            cover_source = "embedded"

        if not cover_bytes:
            if not artist_photo_url and final_artist != "Неизвестный исполнитель":
                artist_photo_url = await _fetch_artist_photo(client, final_artist)
            if artist_photo_url:
                try:
                    r = await client.get(artist_photo_url, timeout=10.0)
                    if r.status_code == 200 and len(r.content) > 1000:
                        cover_bytes = r.content
                        cover_source = "artist_photo"
                except Exception:
                    pass

        lyrics_data = await fetch_lyrics(
            client=client,
            title=final_title,
            artist=final_artist,
            album=final_album,
            duration=embedded["duration"],
            embedded_lyrics=embedded.get("embedded_lyrics", ""),
            allow_auto_generate=allow_auto_lyrics,
            file_path=file_path,
        )
        if not lyrics_data["synced_lyrics"] and not lyrics_data["plain_lyrics"] and transcribed_lrc:
            lyrics_data["synced_lyrics"] = transcribed_lrc

    cover_filename = ""
    primary_color = "#a855f7"
    secondary_color = "#6366f1"

    if cover_bytes:
        try:
            img = Image.open(io.BytesIO(cover_bytes)).convert("RGB")
            img.thumbnail((800, 800))
            cover_filename = f"{track_id}.jpg"
            img.save(covers_dir / cover_filename, format="JPEG", quality=90)
            primary_color, secondary_color = extract_dominant_colors(cover_bytes)
        except Exception:
            cover_filename = ""

    # Write verified metadata & cover back into the audio file itself
    try:
        saved_cov = (covers_dir / cover_filename).read_bytes() if cover_filename and (covers_dir / cover_filename).is_file() else cover_bytes
        write_tags_to_audio_file(file_path, final_title, final_artist, final_album, saved_cov)
    except Exception:
        pass

    return {
        "id": track_id,
        "title": final_title,
        "artist": final_artist,
        "album": final_album,
        "duration": embedded["duration"],
        "cover_filename": cover_filename,
        "cover_source": cover_source,
        "accent_color": primary_color,
        "accent_secondary": secondary_color,
        "synced_lyrics": lyrics_data["synced_lyrics"],
        "plain_lyrics": lyrics_data["plain_lyrics"],
        "matched_online": bool(matched),
        "has_embedded_tags": bool(embedded["title"] or embedded["artist"] or embedded["album"] or embedded["cover_bytes"]),
        "sample_rate": embedded.get("sample_rate", 0),
        "channels": embedded.get("channels", 0),
        "bitrate": embedded.get("bitrate", 0),
    }


def write_tags_to_audio_file(
    file_path: Path,
    title: str = "",
    artist: str = "",
    album: str = "",
    cover_bytes: bytes | None = None,
) -> bool:
    """Write verified title, artist, album, and cover art directly into the audio file's tags."""
    if not file_path.is_file():
        return False
    ext = file_path.suffix.lower()
    try:
        if ext == ".mp3":
            from mutagen.id3 import ID3, TIT2, TPE1, TALB, APIC, ID3NoHeaderError
            try:
                tags = ID3(str(file_path))
            except ID3NoHeaderError:
                tags = ID3()
            if title:
                tags.delall("TIT2")
                tags.add(TIT2(encoding=3, text=title))
            if artist and artist != "Неизвестный исполнитель":
                tags.delall("TPE1")
                tags.add(TPE1(encoding=3, text=artist))
            if album is not None:
                tags.delall("TALB")
                if album:
                    tags.add(TALB(encoding=3, text=album))
            if cover_bytes:
                tags.delall("APIC")
                tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_bytes))
            tags.save(str(file_path), v2_version=3)
            return True
        if ext in (".m4a", ".mp4", ".aac"):
            from mutagen.mp4 import MP4, MP4Cover
            mp4 = MP4(str(file_path))
            if mp4.tags is None:
                mp4.add_tags()
            if title:
                mp4.tags["\xa9nam"] = [title]
            if artist and artist != "Неизвестный исполнитель":
                mp4.tags["\xa9ART"] = [artist]
            if album:
                mp4.tags["\xa9alb"] = [album]
            elif "\xa9alb" in mp4.tags:
                del mp4.tags["\xa9alb"]
            if cover_bytes:
                mp4.tags["covr"] = [MP4Cover(cover_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
            mp4.save()
            return True
        if ext == ".flac":
            from mutagen.flac import FLAC, Picture
            fl = FLAC(str(file_path))
            if title:
                fl["title"] = [title]
            if artist and artist != "Неизвестный исполнитель":
                fl["artist"] = [artist]
            if album:
                fl["album"] = [album]
            elif "album" in fl:
                del fl["album"]
            if cover_bytes:
                pic = Picture()
                pic.type = 3
                pic.mime = "image/jpeg"
                pic.data = cover_bytes
                fl.clear_pictures()
                fl.add_picture(pic)
            fl.save()
            return True
        mf = MutagenFile(str(file_path), easy=True)
        if mf is not None:
            if title:
                mf["title"] = [title]
            if artist and artist != "Неизвестный исполнитель":
                mf["artist"] = [artist]
            if album:
                mf["album"] = [album]
            mf.save()
            return True
    except Exception:
        return False
    return False
