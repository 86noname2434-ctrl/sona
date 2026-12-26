"""FastAPI backend for Sona music player."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import shutil
import socket
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import qrcode
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from metadata_engine import (
    _clean_tag_text,
    _expand_abbreviated_artist,
    _is_acronym_match,
    _norm_cmp,
    _split_artist_title,
    fetch_lyrics,
    format_title_case,
    has_cyrillic,
    has_latin,
    resolve_track_metadata,
    transliterate_lat_to_cyr,
)

ROOT_DIR = Path(__file__).parent
DATA_DIR = ROOT_DIR / "data"
TRACKS_DIR = DATA_DIR / "tracks"
COVERS_DIR = DATA_DIR / "covers"
STATIC_DIR = ROOT_DIR / "static"
LIBRARY_FILE = DATA_DIR / "library.json"
SETTINGS_FILE = DATA_DIR / "settings.json"

for d in (DATA_DIR, TRACKS_DIR, COVERS_DIR, STATIC_DIR):
    d.mkdir(parents=True, exist_ok=True)

ALLOWED_AUDIO_EXTS = {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus", ".webm"}


def _default_settings() -> dict[str, Any]:
    home = Path.home()
    candidates = [
        home / "Music",
        home / "Downloads",
        home / "Documents",
        home / "OneDrive" / "Music",
        home / "OneDrive" / "Documents",
        home / "OneDrive" / "Документы",
        home / "OneDrive" / "Desktop",
        home / "Desktop",
    ]
    # Also check Windows Shell Folders (in case Music/Downloads/Documents were moved to D:\ or OneDrive)
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            for val_name in ("My Music", "Personal", "{374DE290-123F-4565-9164-39C4925E467B}"):
                try:
                    raw, _ = winreg.QueryValueEx(key, val_name)
                    expanded = Path(os.path.expandvars(raw))
                    candidates.append(expanded)
                except OSError:
                    pass
    except Exception:
        pass

    folders: list[str] = []
    seen: set[str] = set()
    for p in candidates:
        s = str(p)
        if p.is_dir() and s.lower() not in seen:
            seen.add(s.lower())
            folders.append(s)

    return {
        "auto_scan_device": False,
        "scan_folders": folders,
        "theme_hue": 270,
        "auto_generate_lyrics": True,
        "syllable_lyrics": True,
        "show_upload_box": True,
        "font_family": "default",
        "genius_token": "PJYFAEX4_m_FcRU74x_p9hJPXDoYEICY9I40nmSwEoFbmsy9Hn-5sV47HDS8B-yb",
    }


def _load_settings() -> dict[str, Any]:
    if not SETTINGS_FILE.exists():
        cfg = _default_settings()
        _save_settings(cfg)
        return cfg
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        defaults = _default_settings()
        return {
            "auto_scan_device": bool(data.get("auto_scan_device", defaults["auto_scan_device"])),
            "scan_folders": list(data.get("scan_folders", defaults["scan_folders"])),
            "theme_hue": int(data.get("theme_hue", defaults["theme_hue"])),
            "auto_generate_lyrics": bool(data.get("auto_generate_lyrics", defaults["auto_generate_lyrics"])),
            "syllable_lyrics": bool(data.get("syllable_lyrics", defaults["syllable_lyrics"])),
            "show_upload_box": bool(data.get("show_upload_box", defaults["show_upload_box"])),
            "font_family": str(data.get("font_family") or defaults["font_family"]),
            "genius_token": str(data.get("genius_token") or defaults["genius_token"]),
        }
    except Exception:
        return _default_settings()


def _save_settings(cfg: dict[str, Any]) -> None:
    SETTINGS_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


_scan_state: dict[str, Any] = {
    "running": False,
    "paused": False,
    "stop_requested": False,
    "last_added": 0,
    "skipped_short": 0,
    "skipped_dup": 0,
}


def _norm_track_key(artist: str, title: str) -> str:
    import re
    a = re.sub(r"[^a-zа-яё0-9]+", " ", (artist or "").lower()).strip()
    t = re.sub(r"[^a-zа-яё0-9]+", " ", (title or "").lower()).strip()
    if a in ("", "неизвестный исполнитель", "soundcloud", "youtube"):
        return f"::{t}"
    return f"{a}::{t}"


def _is_duplicate_track(tracks: list[dict[str, Any]], artist: str, title: str, url: str = "") -> bool:
    import re
    new_key = _norm_track_key(artist, title)
    new_title_only = re.sub(r"[^a-zа-яё0-9]+", " ", (title or "").lower()).strip()
    for t in tracks:
        if url and t.get("source_url") and t["source_url"] == url:
            return True
        existing_key = _norm_track_key(t.get("artist", ""), t.get("title", ""))
        if new_key and existing_key == new_key:
            return True
        if new_key.startswith("::") or existing_key.startswith("::"):
            ex_title = re.sub(r"[^a-zа-яё0-9]+", " ", (t.get("title") or "").lower()).strip()
            if new_title_only and ex_title == new_title_only:
                return True
    return False


def _quick_audio_duration(file_path: Path) -> float:
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(file_path)
        if audio and audio.info and getattr(audio.info, "length", None) is not None:
            return float(audio.info.length)
    except Exception:
        pass
    if file_path.suffix.lower() == ".wav":
        try:
            import wave
            with wave.open(str(file_path), "rb") as w:
                return w.getnframes() / float(w.getframerate())
        except Exception:
            pass
    return -1.0


_NON_SONG_RE = None


def _is_non_song_filename(path: Path) -> bool:
    import re
    global _NON_SONG_RE
    if _NON_SONG_RE is None:
        _NON_SONG_RE = re.compile(
            r"(?:\b(?:oge|ege|sfx|sfx_|click|reload|eject|inspect|fire_select|dry_fire|footstep|"
            r"ringtone|notification|alert|voicemail|dictaphone|audiobook|podcast|lesson|urok|exam|"
            r"ptt-\d+|mashup|meme|mem|parody|earrape|gachi|shitpost|mellstroy|benny[-_\s]?hill|"
            r"tiktok|ai[-_\s]?cover|prank|speed[-_\s]?up|sped[-_\s]?up|slowed|nightcore)\b|"
            r"урок|лекция|экзамен|аудиокнига|подкаст|диктофон|голосовое|мэшап|мешап|мем|пародия|прикол|нарезка|гачи|спеед\s*уп)",
            re.IGNORECASE,
        )
    return bool(_NON_SONG_RE.search(path.stem.replace("_", " ")))


def _is_too_short(file_path: Path, known_duration: float | None = None) -> bool:
    dur = known_duration if (known_duration is not None and known_duration > 0) else _quick_audio_duration(file_path)
    if dur >= 0:
        return dur < 30.0 or dur > 900.0
    try:
        return file_path.stat().st_size < 300_000
    except Exception:
        return False


def _verify_is_song(file_path: Path, meta: dict[str, Any]) -> bool:
    """Verify that a file is genuinely a song (not an exam recording, voice note, or SFX)."""
    if _is_non_song_filename(file_path):
        return False
    dur = float(meta.get("duration") or 0)
    if dur < 30.0 or dur > 900.0:
        return False
    if meta.get("matched_online"):
        return True
    if meta.get("has_embedded_tags"):
        return True
    # Reject pure numeric / Telegram-ID / gibberish-hash filenames with no tags and no online match
    title_clean = (meta.get("title") or "").strip()
    if title_clean.isdigit() or len(title_clean) <= 2:
        return False
    if len(title_clean) > 30 and sum(c.isdigit() for c in title_clean) >= 6 and " " not in title_clean:
        return False
    # No online match and no ID3 tags: accept only if stereo music quality and not a random/exam ID
    channels = int(meta.get("channels") or 0)
    sample_rate = int(meta.get("sample_rate") or 0)
    if channels == 1 and sample_rate and sample_rate <= 24000:
        return False
    stem = file_path.stem
    if " - " in stem or "_" in stem:
        return True
    return False


def _cleanup_library() -> None:
    """Remove any tracks < 30s, non-songs/memes/mashups, or duplicate versions, and clean junk album tags."""
    if not LIBRARY_FILE.exists():
        return
    from metadata_engine import _clean_album_tag, _clean_tag_text

    tracks = _load_library()
    cleaned: list[dict[str, Any]] = []
    removed = False
    for t in tracks:
        fp = Path(t["device_path"]) if t.get("device_path") else TRACKS_DIR / t.get("audio_filename", "")
        dur = float(t.get("duration") or 0)
        too_short = (0 < dur < 30) or (fp.is_file() and _is_too_short(fp, dur if dur > 0 else None))
        non_song = _is_non_song_filename(fp)
        numeric_id = (
            (t.get("title") or "").strip().isdigit()
            or (t.get("original_filename") or "").replace("2_", "").split(".")[0].isdigit() and not t.get("has_embedded_tags", True)
            or (len(t.get("title") or "") > 30 and sum(c.isdigit() for c in (t.get("title") or "")) >= 6)
        ) and t.get("artist") == "Неизвестный исполнитель"
        if too_short or non_song or numeric_id or _is_duplicate_track(cleaned, t.get("artist", ""), t.get("title", ""), t.get("source_url", "")):
            removed = True
            if t.get("cover_filename"):
                (COVERS_DIR / t["cover_filename"]).unlink(missing_ok=True)
            continue
        clean_t = _clean_tag_text(t.get("title", ""), strip_parens=True)
        if clean_t and clean_t != t.get("title"):
            t["title"] = clean_t
            removed = True
        clean_alb = _clean_album_tag(t.get("album", ""))
        if not clean_alb and t.get("album") != "Сингл":
            t["album"] = "Сингл"
            t["meta_version"] = 1
            removed = True
        cleaned.append(t)
    if removed:
        _save_library(cleaned)


def _get_known_artists() -> list[str]:
    from collections import Counter
    counts = Counter(
        t.get("artist", "").strip()
        for t in _load_library()
        if t.get("artist") and t.get("artist") != "Неизвестный исполнитель"
    )
    return [a for a, _ in counts.most_common(20)]


async def _scan_device_music(force: bool = False) -> int:
    if _scan_state["running"]:
        return 0
    settings = _load_settings()
    if not force and not settings.get("auto_scan_device", False):
        return 0

    _scan_state["running"] = True
    _scan_state["paused"] = False
    _scan_state["stop_requested"] = False
    _scan_state["skipped_short"] = 0
    _scan_state["skipped_dup"] = 0
    added_count = 0
    try:
        async with _library_lock:
            tracks = _load_library()
            known_paths = {t.get("device_path") for t in tracks if t.get("device_path")}

        skip_dirs = {
            "windows", "program files", "program files (x86)", "programdata",
            "$recycle.bin", "system volume information", "recovery", "perflogs",
            "winsxs", "drivers", "installer", "appdata", "node_modules",
            ".venv", ".git", "steamapps", "__pycache__", "cache", "temp", "tmp", "logs",
        }

        def _collect_candidates() -> list[Path]:
            found: list[Path] = []
            for folder_str in settings.get("scan_folders", []):
                folder = Path(folder_str)
                if not folder.is_dir():
                    continue
                for dirpath, dirnames, filenames in os.walk(folder):
                    dirnames[:] = [
                        d for d in dirnames
                        if d.lower() not in skip_dirs and not d.startswith((".", "$"))
                    ]
                    for fn in filenames:
                        p = Path(dirpath) / fn
                        if p.suffix.lower() not in ALLOWED_AUDIO_EXTS or str(p) in known_paths:
                            continue
                        if _is_non_song_filename(p):
                            continue
                        try:
                            if p.stat().st_size < 40_000:
                                continue
                        except OSError:
                            continue
                        if not _is_too_short(p):
                            found.append(p)
            return found

        candidates = await asyncio.to_thread(_collect_candidates)
        sem = asyncio.Semaphore(5)
        known_artists_cache = _get_known_artists()
        allow_auto_lyr = settings.get("auto_generate_lyrics", True)
        g_token = settings.get("genius_token", "")

        async def _process_one(audio_path: Path) -> None:
            nonlocal added_count
            if _scan_state["stop_requested"]:
                _scan_state["paused"] = True
                return
            if not force and not _load_settings().get("auto_scan_device", False):
                _scan_state["paused"] = True
                return

            async with sem:
                if _scan_state["stop_requested"]:
                    _scan_state["paused"] = True
                    return
                track_id = uuid.uuid4().hex[:12]
                meta = await resolve_track_metadata(
                    file_path=audio_path,
                    original_filename=audio_path.name,
                    covers_dir=COVERS_DIR,
                    track_id=track_id,
                    known_artists=known_artists_cache,
                    allow_auto_lyrics=allow_auto_lyr,
                    genius_token=g_token,
                )
                if not _verify_is_song(audio_path, meta):
                    _scan_state["skipped_short"] += 1
                    if meta.get("cover_filename"):
                        (COVERS_DIR / meta["cover_filename"]).unlink(missing_ok=True)
                    return

                meta["audio_filename"] = audio_path.name
                meta["original_filename"] = audio_path.name
                meta["device_path"] = str(audio_path)
                meta["source"] = "device"
                meta["meta_version"] = 34

                async with _library_lock:
                    tracks = _load_library()
                    if any(t.get("device_path") == str(audio_path) for t in tracks) or _is_duplicate_track(
                        tracks, meta.get("artist", ""), meta.get("title", "")
                    ):
                        _scan_state["skipped_dup"] += 1
                        if meta.get("cover_filename"):
                            (COVERS_DIR / meta["cover_filename"]).unlink(missing_ok=True)
                        return
                    tracks.insert(0, meta)
                    _save_library(tracks)
                    added_count += 1

        # Process in chunks of 10 so Stop/Pause takes effect promptly while keeping 5x concurrency
        for i in range(0, len(candidates), 10):
            if _scan_state["stop_requested"]:
                _scan_state["paused"] = True
                break
            await asyncio.gather(*(_process_one(p) for p in candidates[i : i + 10]))

        _scan_state["last_added"] = added_count
        async with _library_lock:
            _unify_album_covers()
        return added_count
    finally:
        _scan_state["running"] = False


_COVER_PRIORITY = {"album": 4, "embedded": 3, "soundcloud": 2, "artist_photo": 1, "none": 0}


def _unify_album_covers() -> int:
    """Ensure all tracks belonging to the same (artist, album) share the same best cover art."""
    tracks = _load_library()
    if not tracks:
        return 0

    groups: dict[str, list[dict[str, Any]]] = {}
    for t in tracks:
        alb = (t.get("album") or "").strip()
        if not alb or alb.lower() in ("сингл", "unreleased"):
            continue
        key = _norm_track_key(t.get("artist", ""), alb)
        groups.setdefault(key, []).append(t)

    updated = 0
    for items in groups.values():
        if len(items) < 2:
            continue
        # Pick the best canonical cover in this album group (prefer newest meta_version on ties)
        best = max(
            items,
            key=lambda x: (
                _COVER_PRIORITY.get(x.get("cover_source", "none"), 0),
                x.get("meta_version", 0),
                1 if x.get("cover_filename") and (COVERS_DIR / x["cover_filename"]).is_file() else 0,
            ),
        )
        best_cover = best.get("cover_filename", "")
        if not best_cover or not (COVERS_DIR / best_cover).is_file():
            continue

        for t in items:
            if t["id"] == best["id"]:
                continue
            cur_cover = t.get("cover_filename", "")
            same_file = cur_cover == best_cover
            cur_prio = _COVER_PRIORITY.get(t.get("cover_source", "none"), 0)
            best_prio = _COVER_PRIORITY.get(best.get("cover_source", "none"), 0)
            # Unify if different cover file or lower-priority cover
            if not same_file or cur_prio < best_prio:
                dest_cover = f"{t['id']}.jpg"
                try:
                    shutil.copyfile(COVERS_DIR / best_cover, COVERS_DIR / dest_cover)
                    t["cover_filename"] = dest_cover
                    t["cover_source"] = best.get("cover_source", "album")
                    t["accent_color"] = best.get("accent_color", t.get("accent_color", "#a855f7"))
                    t["accent_secondary"] = best.get("accent_secondary", t.get("accent_secondary", "#6366f1"))
                    updated += 1
                except Exception:
                    pass

    if updated:
        _save_library(tracks)
    return updated


async def _refresh_existing_library_metadata() -> None:
    """Re-apply new metadata/title/album/cover rules to tracks already in library.json."""
    META_VERSION = 33
    async with _library_lock:
        tracks = _load_library()
        pending = [t for t in tracks if t.get("meta_version", 1) < META_VERSION]
    if pending:
        from metadata_engine import _clean_album_tag
        sem = asyncio.Semaphore(4)
        known_artists = _get_known_artists()
        cfg = _load_settings()
        g_token = cfg.get("genius_token", "")
        auto_lyr = cfg.get("auto_generate_lyrics", True)

        async def _refresh_one(t: dict[str, Any]) -> None:
            async with sem:
                fp = Path(t["device_path"]) if t.get("device_path") else TRACKS_DIR / t.get("audio_filename", "")
                if not fp.is_file():
                    return
                old_album = _clean_album_tag(t.get("album", ""))
                meta = await resolve_track_metadata(
                    file_path=fp,
                    original_filename=t.get("original_filename") or fp.name,
                    covers_dir=COVERS_DIR,
                    track_id=t["id"],
                    hint_album=old_album if (old_album and old_album not in ("Сингл", "Unreleased")) else "",
                    known_artists=known_artists,
                    allow_auto_lyrics=auto_lyr,
                    genius_token=g_token,
                )
                if (not meta.get("album") or meta["album"] == "Сингл") and old_album and old_album != "Сингл":
                    meta["album"] = old_album
                meta["audio_filename"] = t.get("audio_filename", fp.name)
                meta["original_filename"] = t.get("original_filename", fp.name)
                if t.get("device_path"):
                    meta["device_path"] = t["device_path"]
                if t.get("source_url"):
                    meta["source_url"] = t["source_url"]
                meta["source"] = t.get("source", "local")
                meta["meta_version"] = META_VERSION

                async with _library_lock:
                    cur_tracks = _load_library()
                    for idx, item in enumerate(cur_tracks):
                        if item["id"] == t["id"]:
                            cur_tracks[idx] = meta
                            break
                    _save_library(cur_tracks)

        await asyncio.gather(*(_refresh_one(t) for t in pending))

    async with _library_lock:
        _unify_album_covers()


@asynccontextmanager
async def lifespan(app: FastAPI):
    _cleanup_library()
    asyncio.create_task(_refresh_existing_library_metadata())
    if _load_settings().get("auto_scan_device", False):
        asyncio.create_task(_scan_device_music())
    yield


app = FastAPI(title="Sona Music Player", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def no_cache_ui(request, call_next):
    response = await call_next(request)
    p = request.url.path
    if p == "/" or p.endswith((".js", ".css", ".html")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response

_library_lock = asyncio.Lock()
_download_jobs: dict[str, dict[str, Any]] = {}


def _load_library() -> list[dict[str, Any]]:
    if not LIBRARY_FILE.exists():
        return []
    try:
        return json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save_library(tracks: list[dict[str, Any]]) -> None:
    LIBRARY_FILE.write_text(json.dumps(tracks, ensure_ascii=False, indent=2), encoding="utf-8")


def _get_lan_ip() -> str:
    try:
        ips: list[str] = []
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.append(ip)
        # Prefer real Wi-Fi/Ethernet 192.168.x.x over VPN/virtual adapters (e.g. 172.19.0.1, 26.x)
        for ip in ips:
            if ip.startswith("192.168."):
                return ip
        for ip in ips:
            if ip.startswith("10."):
                return ip
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.2)
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


@app.get("/api/preview")
async def get_preview_stream(url: str) -> dict[str, Any]:
    """Resolve direct audio stream URL for pre-download preview playback."""
    target = url.strip()
    if not target:
        raise HTTPException(status_code=400, detail="Укажите URL")

    def _resolve() -> str:
        import yt_dlp
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio/best",
            "skip_download": True,
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target, download=False)
            if "entries" in info and info["entries"]:
                info = info["entries"][0]
            return info.get("url") or ""

    try:
        stream_url = await asyncio.to_thread(_resolve)
        if not stream_url:
            raise HTTPException(status_code=404, detail="Поток предпрослушивания не найден")
        return {"stream_url": stream_url}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка предпрослушивания: {exc}")


class DownloadRequest(BaseModel):
    url: str
    title: str = ""
    artist: str = ""
    thumbnail: str = ""


class TrackUpdateRequest(BaseModel):
    title: str | None = None
    artist: str | None = None
    album: str | None = None


class RematchRequest(BaseModel):
    query: str = ""


class SettingsUpdateRequest(BaseModel):
    auto_scan_device: bool | None = None
    scan_folders: list[str] | None = None
    theme_hue: int | None = None
    auto_generate_lyrics: bool | None = None
    syllable_lyrics: bool | None = None
    show_upload_box: bool | None = None
    font_family: str | None = None
    genius_token: str | None = None


_BOOT_FILES = [ROOT_DIR / "server.py", ROOT_DIR / "metadata_engine.py", STATIC_DIR / "app.js", STATIC_DIR / "index.html", STATIC_DIR / "styles.css"]
_BOOT_MTIME = max((f.stat().st_mtime for f in _BOOT_FILES if f.exists()), default=0.0)


APP_VERSION = "1.7.2"
UPDATE_MANIFEST_URL = "https://86noname2434-ctrl.github.io/sona/version.json"


def _parse_ver(v: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", v or "")]
    return tuple(nums) if nums else (0,)


@app.get("/api/check-update")
async def check_update() -> dict[str, Any]:
    latest = APP_VERSION
    notes = ""
    apk_url = "https://86noname2434-ctrl.github.io/sona/Sona.apk"
    pc_url = "https://86noname2434-ctrl.github.io/sona/Sona-PC.zip"
    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            r = await client.get(UPDATE_MANIFEST_URL)
            if r.status_code == 200:
                data = r.json()
                latest = str(data.get("version") or APP_VERSION).strip()
                notes = str(data.get("notes") or "").strip()
                apk_url = str(data.get("apk_url") or apk_url).strip()
                pc_url = str(data.get("pc_url") or pc_url).strip()
    except Exception:
        pass
    has_update = _parse_ver(latest) > _parse_ver(APP_VERSION)
    return {
        "current_version": APP_VERSION,
        "latest_version": latest,
        "has_update": has_update,
        "notes": notes,
        "apk_url": apk_url,
        "pc_url": pc_url,
    }


@app.get("/api/version")
async def get_server_version() -> dict[str, Any]:
    return {"pid": os.getpid(), "mtime": _BOOT_MTIME}


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return {
        "settings": _load_settings(),
        "scan_running": _scan_state["running"],
        "scan_paused": _scan_state["paused"],
        "last_added": _scan_state["last_added"],
        "skipped_short": _scan_state["skipped_short"],
        "skipped_dup": _scan_state["skipped_dup"],
    }


@app.patch("/api/settings")
async def update_settings(body: SettingsUpdateRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    cfg = _load_settings()
    was_enabled = cfg.get("auto_scan_device", False)
    if body.auto_scan_device is not None:
        cfg["auto_scan_device"] = body.auto_scan_device
        if not body.auto_scan_device and _scan_state["running"]:
            _scan_state["stop_requested"] = True
            _scan_state["paused"] = True
    if body.scan_folders is not None:
        cfg["scan_folders"] = [f.strip() for f in body.scan_folders if f.strip()]
    if body.theme_hue is not None:
        cfg["theme_hue"] = max(0, min(360, int(body.theme_hue)))
    if body.auto_generate_lyrics is not None:
        cfg["auto_generate_lyrics"] = body.auto_generate_lyrics
    if body.syllable_lyrics is not None:
        cfg["syllable_lyrics"] = body.syllable_lyrics
    if body.show_upload_box is not None:
        cfg["show_upload_box"] = body.show_upload_box
    if body.font_family is not None:
        cfg["font_family"] = body.font_family.strip() or "default"
    if body.genius_token is not None:
        cfg["genius_token"] = body.genius_token.strip()
    _save_settings(cfg)

    if cfg["auto_scan_device"] and (not was_enabled or body.scan_folders is not None):
        background_tasks.add_task(_scan_device_music)

    return {"settings": cfg}


@app.post("/api/scan-device")
async def trigger_device_scan(background_tasks: BackgroundTasks, force: bool = False) -> dict[str, Any]:
    cfg = _load_settings()
    if not force and not cfg.get("auto_scan_device", False):
        raise HTTPException(status_code=400, detail="Автосканирование устройства отключено в настройках")
    background_tasks.add_task(_scan_device_music, force)
    return {"status": "started"}


@app.post("/api/scan-device/stop")
async def stop_device_scan() -> dict[str, Any]:
    if _scan_state["running"]:
        _scan_state["stop_requested"] = True
        _scan_state["paused"] = True
    return {"status": "stopping"}


@app.post("/api/pick-folder")
async def pick_folder() -> dict[str, Any]:
    """Open native folder picker dialog on the host PC and add selected folder."""
    def _ask() -> str:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(title="Выберите папку с музыкой")
        root.destroy()
        return folder or ""

    folder = await asyncio.to_thread(_ask)
    if not folder:
        return {"folder": ""}
    cfg = _load_settings()
    if folder not in cfg["scan_folders"]:
        cfg["scan_folders"].append(folder)
        _save_settings(cfg)
    return {"folder": folder, "settings": cfg}


@app.get("/api/tracks")
async def list_tracks() -> dict[str, Any]:
    async with _library_lock:
        tracks = _load_library()
    return {"tracks": tracks}


@app.post("/api/upload")
async def upload_tracks(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    added: list[dict[str, Any]] = []
    for upload in files:
        orig_name = upload.filename or "track.mp3"
        ext = Path(orig_name).suffix.lower()
        if ext not in ALLOWED_AUDIO_EXTS:
            continue

        track_id = uuid.uuid4().hex[:12]
        saved_name = f"{track_id}{ext}"
        dest_path = TRACKS_DIR / saved_name

        with dest_path.open("wb") as f:
            shutil.copyfileobj(upload.file, f)

        if _is_too_short(dest_path):
            dest_path.unlink(missing_ok=True)
            continue

        cfg = _load_settings()
        meta = await resolve_track_metadata(
            file_path=dest_path,
            original_filename=orig_name,
            covers_dir=COVERS_DIR,
            track_id=track_id,
            known_artists=_get_known_artists(),
            allow_auto_lyrics=cfg.get("auto_generate_lyrics", True),
            genius_token=cfg.get("genius_token", ""),
        )
        if _is_too_short(dest_path, float(meta.get("duration") or 0)):
            dest_path.unlink(missing_ok=True)
            if meta.get("cover_filename"):
                (COVERS_DIR / meta["cover_filename"]).unlink(missing_ok=True)
            continue

        meta["audio_filename"] = saved_name
        meta["original_filename"] = orig_name
        meta["source"] = "local"

        async with _library_lock:
            tracks = _load_library()
            if _is_duplicate_track(tracks, meta.get("artist", ""), meta.get("title", "")):
                dest_path.unlink(missing_ok=True)
                if meta.get("cover_filename"):
                    (COVERS_DIR / meta["cover_filename"]).unlink(missing_ok=True)
                continue
            tracks.insert(0, meta)
            _save_library(tracks)
            _unify_album_covers()
        added.append(meta)

    if not added:
        raise HTTPException(status_code=400, detail="Не найдено поддерживаемых аудиофайлов")
    return {"added": added}


@app.get("/api/tracks/{track_id}/lyrics")
async def get_track_lyrics(track_id: str) -> dict[str, Any]:
    async with _library_lock:
        tracks = _load_library()
        target = next((t for t in tracks if t["id"] == track_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Трек не найден")

    synced = target.get("synced_lyrics", "")
    plain = target.get("plain_lyrics", "")
    if synced or plain:
        return {"synced_lyrics": synced, "plain_lyrics": plain}

    cfg = _load_settings()
    fp = Path(target["device_path"]) if target.get("device_path") else TRACKS_DIR / target.get("audio_filename", "")
    async with httpx.AsyncClient(follow_redirects=True) as client:
        data = await fetch_lyrics(
            client=client,
            title=target.get("title", ""),
            artist=target.get("artist", ""),
            album=target.get("album", ""),
            duration=int(target.get("duration") or 0),
            allow_auto_generate=cfg.get("auto_generate_lyrics", True),
            file_path=fp if fp.is_file() else None,
        )

    if data["synced_lyrics"] or data["plain_lyrics"]:
        async with _library_lock:
            tracks = _load_library()
            for t in tracks:
                if t["id"] == track_id:
                    t["synced_lyrics"] = data["synced_lyrics"]
                    t["plain_lyrics"] = data["plain_lyrics"]
                    _save_library(tracks)
                    break

    return data


@app.patch("/api/tracks/{track_id}")
async def update_track(track_id: str, body: TrackUpdateRequest) -> dict[str, Any]:
    async with _library_lock:
        tracks = _load_library()
        for t in tracks:
            if t["id"] == track_id:
                if body.title is not None and body.title.strip():
                    t["title"] = body.title.strip()
                if body.artist is not None and body.artist.strip():
                    t["artist"] = body.artist.strip()
                if body.album is not None and body.album.strip():
                    t["album"] = body.album.strip()
                _save_library(tracks)
                return {"track": t}
    raise HTTPException(status_code=404, detail="Трек не найден")


@app.post("/api/tracks/{track_id}/rematch")
async def rematch_track(track_id: str, body: RematchRequest) -> dict[str, Any]:
    async with _library_lock:
        tracks = _load_library()
        target = next((t for t in tracks if t["id"] == track_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Трек не найден")

    audio_path = (
        Path(target["device_path"])
        if target.get("device_path")
        else TRACKS_DIR / target["audio_filename"]
    )
    if not audio_path.exists():
        raise HTTPException(status_code=404, detail="Аудиофайл не найден")

    query_name = body.query.strip() or target.get("original_filename") or target["title"]
    meta = await resolve_track_metadata(
        file_path=audio_path,
        original_filename=query_name,
        covers_dir=COVERS_DIR,
        track_id=track_id,
        hint_title=body.query.strip() if body.query.strip() else "",
    )
    meta["audio_filename"] = target["audio_filename"]
    meta["original_filename"] = target.get("original_filename", "")
    if target.get("device_path"):
        meta["device_path"] = target["device_path"]
    meta["source"] = target.get("source", "local")

    async with _library_lock:
        tracks = _load_library()
        for idx, t in enumerate(tracks):
            if t["id"] == track_id:
                tracks[idx] = meta
                break
        _save_library(tracks)
    return {"track": meta}


@app.get("/api/tracks/{track_id}/export")
async def export_track(track_id: str) -> FileResponse:
    async with _library_lock:
        tracks = _load_library()
        target = next((t for t in tracks if t["id"] == track_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Песня не найдена")
    audio_path = Path(target["device_path"]) if target.get("device_path") else (TRACKS_DIR / target.get("audio_filename", ""))
    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="Аудиофайл не найден")
    from metadata_engine import write_tags_to_audio_file
    cov_bytes = (COVERS_DIR / target["cover_filename"]).read_bytes() if target.get("cover_filename") and (COVERS_DIR / target["cover_filename"]).is_file() else None
    write_tags_to_audio_file(audio_path, target.get("title", ""), target.get("artist", ""), target.get("album", ""), cov_bytes)
    safe_name = f"{target.get('artist', 'Audio')} - {target.get('title', 'Song')}".replace("/", "_").replace("\\", "_") + audio_path.suffix
    return FileResponse(audio_path, filename=safe_name, media_type="application/octet-stream")


@app.post("/api/tracks/{track_id}/copy-clipboard")
async def copy_track_to_clipboard(track_id: str) -> dict[str, Any]:
    async with _library_lock:
        tracks = _load_library()
        target = next((t for t in tracks if t["id"] == track_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Песня не найдена")
    audio_path = Path(target["device_path"]) if target.get("device_path") else (TRACKS_DIR / target.get("audio_filename", ""))
    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="Аудиофайл не найден")
    from metadata_engine import write_tags_to_audio_file
    import shutil, subprocess
    cov_bytes = (COVERS_DIR / target["cover_filename"]).read_bytes() if target.get("cover_filename") and (COVERS_DIR / target["cover_filename"]).is_file() else None
    write_tags_to_audio_file(audio_path, target.get("title", ""), target.get("artist", ""), target.get("album", ""), cov_bytes)
    safe_name = re.sub(r'[<>:"/\\|?*]+', "_", f"{target.get('artist', 'Audio')} - {target.get('title', 'Song')}").strip() + audio_path.suffix
    clip_dir = DATA_DIR / "clipboard_share"
    clip_dir.mkdir(parents=True, exist_ok=True)
    clip_file = clip_dir / safe_name
    shutil.copy2(audio_path, clip_file)
    ps_path = str(clip_file).replace("'", "''")
    ps_cmd = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$col = New-Object System.Collections.Specialized.StringCollection; "
        f"$col.Add('{ps_path}'); "
        "[System.Windows.Forms.Clipboard]::SetFileDropList($col)"
    )
    proc = subprocess.run(["powershell", "-STA", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True)
    if proc.returncode != 0:
        raise HTTPException(status_code=500, detail=proc.stderr or "Не удалось скопировать в буфер обмена")
    return {"ok": True, "filename": safe_name}


@app.delete("/api/tracks/{track_id}")
async def delete_track(track_id: str) -> dict[str, Any]:
    async with _library_lock:
        tracks = _load_library()
        target = next((t for t in tracks if t["id"] == track_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="Песня не найдена")
        tracks = [t for t in tracks if t["id"] != track_id]
        _save_library(tracks)

    # Delete audio file from app storage AND device path when removed from app
    if target.get("device_path"):
        dev_path = Path(target["device_path"])
        if dev_path.is_file():
            dev_path.unlink(missing_ok=True)
    audio_path = TRACKS_DIR / target.get("audio_filename", "")
    if audio_path.is_file():
        audio_path.unlink(missing_ok=True)
    if target.get("cover_filename"):
        cover_path = COVERS_DIR / target["cover_filename"]
        if cover_path.is_file():
            cover_path.unlink(missing_ok=True)
    return {"deleted": track_id}


@app.get("/api/stream/{track_id}")
async def stream_track(track_id: str) -> FileResponse:
    async with _library_lock:
        tracks = _load_library()
        target = next((t for t in tracks if t["id"] == track_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Трек не найден")
    file_path = (
        Path(target["device_path"])
        if target.get("device_path")
        else TRACKS_DIR / target["audio_filename"]
    )
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Файл отсутствует")
    return FileResponse(file_path, filename=target.get("original_filename") or file_path.name)


@app.get("/api/cover/{filename}")
async def get_cover(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    cover_path = COVERS_DIR / safe_name
    if not cover_path.is_file():
        raise HTTPException(status_code=404, detail="Обложка не найдена")
    return FileResponse(cover_path, media_type="image/jpeg")


@app.get("/api/sc/search")
async def soundcloud_search(q: str) -> dict[str, Any]:
    query = q.strip()
    if not query:
        return {"results": []}

    # Strip noise like 'перезалито', 'made ...' from search query too
    query = _clean_tag_text(query) or query.strip()
    # Apply transliteration to search query (acronym expansion runs in parallel / post-match below)
    effective_query = query.replace("_", " ").strip()
    if has_latin(effective_query) and not has_cyrillic(effective_query):
        cyr_q = transliterate_lat_to_cyr(effective_query)
        if cyr_q and cyr_q != effective_query.lower():
            effective_query = cyr_q

    _search_aliases = {
        "схик": "Сборник хуйни и картинки",
        "схик2": "Сборник хуйни и картинки 2",
        "схик 2": "Сборник хуйни и картинки 2",
        "апфс": "Автостопом по фазе сна",
        "apfs": "Автостопом по фазе сна",
        "пм": "Полматери",
    }
    primary_q = _search_aliases.get(_norm_cmp(query), effective_query or query)

    def _search_ytdlp(prefix: str, source_label: str) -> list[dict[str, Any]]:
        return _search_ytdlp_custom(primary_q, prefix, source_label)

    def _search_ytdlp_custom(search_q: str, prefix: str, source_label: str) -> list[dict[str, Any]]:
        import yt_dlp

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
        }
        out: list[dict[str, Any]] = []
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(f"{prefix}:{search_q}", download=False)
                for e in info.get("entries") or []:
                    if not e:
                        continue
                    thumb = ""
                    thumbs = e.get("thumbnails") or []
                    if thumbs:
                        thumb = thumbs[-1].get("url", "")
                    elif e.get("thumbnail"):
                        thumb = e["thumbnail"]
                    url = e.get("url") or e.get("webpage_url") or ""
                    if source_label == "YouTube" and url and not url.startswith("http"):
                        url = f"https://www.youtube.com/watch?v={url}"
                    out.append(
                        {
                            "id": e.get("id", ""),
                            "title": e.get("title", "Без названия"),
                            "artist": e.get("uploader") or e.get("channel") or source_label,
                            "album": "",
                            "duration": int(e.get("duration") or 0),
                            "url": url,
                            "thumbnail": thumb,
                            "source": source_label,
                        }
                    )
        except Exception:
            pass
        return out

    async def _search_deezer_artist_and_songs() -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        artist_card: dict[str, Any] | None = None
        out: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                ar_req = client.get("https://api.deezer.com/search/artist", params={"q": primary_q, "limit": 3}, timeout=7.0)
                sg_req = client.get("https://api.deezer.com/search", params={"q": primary_q, "limit": 40}, timeout=7.0)
                ar_resp, sg_resp = await asyncio.gather(ar_req, sg_req)

                if ar_resp.status_code == 200:
                    artists = ar_resp.json().get("data", [])
                    if artists:
                        top_a = artists[0]
                        if primary_q.lower() in (top_a.get("name") or "").lower() or (top_a.get("name") or "").lower() in primary_q.lower():
                            artist_card = {
                                "name": top_a.get("name", ""),
                                "picture": top_a.get("picture_big") or top_a.get("picture_medium") or "",
                                "fans": int(top_a.get("nb_fan") or 0),
                                "source": "Deezer",
                            }
                            top_r = await client.get(
                                f"https://api.deezer.com/artist/{top_a['id']}/top",
                                params={"limit": 35},
                                timeout=7.0,
                            )
                            if top_r.status_code == 200:
                                for item in top_r.json().get("data", []):
                                    a_name = (item.get("artist") or {}).get("name", "") or top_a.get("name", "")
                                    t_name = item.get("title", "")
                                    alb = item.get("album") or {}
                                    out.append(
                                        {
                                            "id": f"dz_{item.get('id', '')}",
                                            "title": t_name,
                                            "artist": a_name,
                                            "album": alb.get("title", ""),
                                            "duration": int(item.get("duration") or 0),
                                            "url": f"ytsearch1:{a_name} - {t_name} audio",
                                            "thumbnail": alb.get("cover_big") or alb.get("cover_medium") or "",
                                            "source": "Deezer · Топ артиста",
                                        }
                                    )

                if sg_resp.status_code == 200:
                    for item in sg_resp.json().get("data", []):
                        artist_name = (item.get("artist") or {}).get("name", "")
                        title = item.get("title", "")
                        album_obj = item.get("album") or {}
                        thumb = album_obj.get("cover_big") or album_obj.get("cover_medium") or ""
                        out.append(
                            {
                                "id": f"dz_{item.get('id', '')}",
                                "title": title,
                                "artist": artist_name,
                                "album": album_obj.get("title", ""),
                                "duration": int(item.get("duration") or 0),
                                "url": f"ytsearch1:{artist_name} - {title} audio",
                                "preview_url": item.get("preview", ""),
                                "thumbnail": thumb,
                                "source": "Deezer",
                            }
                        )
        except Exception:
            pass
        return artist_card, out

    async def _search_itunes() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                r = await client.get(
                    "https://itunes.apple.com/search",
                    params={"term": primary_q, "entity": "song", "limit": 40, "country": "RU"},
                    timeout=7.0,
                )
                if r.status_code == 200:
                    for item in r.json().get("results", []):
                        artist_name = item.get("artistName", "")
                        title = item.get("trackName", "")
                        thumb = (item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
                        out.append(
                            {
                                "id": f"it_{item.get('trackId', '')}",
                                "title": title,
                                "artist": artist_name,
                                "album": item.get("collectionName", ""),
                                "duration": int((item.get("trackTimeMillis") or 0) // 1000),
                                "url": f"ytsearch1:{artist_name} - {title} audio",
                                "preview_url": item.get("previewUrl", ""),
                                "thumbnail": thumb,
                                "source": "Apple Music",
                            }
                        )
        except Exception:
            pass
        return out

    album_card_box: dict[str, Any] = {"album": None}

    async def _search_yandex() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(follow_redirects=True) as client:
                # 1. Search albums first (handles album queries like 'СХИК' -> 'Сборник хуйни и картинки')
                ar = await client.get(
                    "https://api.music.yandex.net/search",
                    params={"text": primary_q, "type": "album", "page": 0},
                    timeout=5.0,
                )
                if ar.status_code == 200:
                    albs = ((ar.json().get("result") or {}).get("albums") or {}).get("results") or []
                    pq_norm = _norm_cmp(primary_q)
                    best_alb = next(
                        (a for a in albs[:5] if pq_norm in _norm_cmp(a.get("title") or "") or _norm_cmp(a.get("title") or "") in pq_norm or _is_acronym_match(query, a.get("title") or "")),
                        None,
                    )
                    if best_alb and best_alb.get("id"):
                        atr = await client.get(
                            f"https://api.music.yandex.net/albums/{best_alb['id']}/with-tracks",
                            timeout=6.0,
                        )
                        if atr.status_code == 200:
                            res_alb = atr.json().get("result") or {}
                            alb_title = res_alb.get("title") or best_alb.get("title") or ""
                            alb_arts = ", ".join(a.get("name", "") for a in (res_alb.get("artists") or []) if a.get("name"))
                            alb_cov_uri = res_alb.get("coverUri") or best_alb.get("coverUri") or ""
                            alb_cov = f"https://{alb_cov_uri.replace('%%', '500x500')}" if alb_cov_uri else ""
                            album_card_box["album"] = {"title": alb_title, "artist": alb_arts, "cover_url": alb_cov}
                            for vol in res_alb.get("volumes") or []:
                                for item in vol or []:
                                    artists = ", ".join(a.get("name", "") for a in (item.get("artists") or []) if a.get("name")) or alb_arts
                                    title = item.get("title", "")
                                    out.append({
                                        "id": f"ym_{item.get('id', '')}",
                                        "title": title,
                                        "artist": artists or "Яндекс Музыка",
                                        "album": alb_title,
                                        "duration": int((item.get("durationMs") or 0) // 1000),
                                        "url": f"ytsearch1:{artists} - {title} audio",
                                        "thumbnail": alb_cov,
                                        "source": "Яндекс Музыка (Альбом)",
                                    })
                # 2. Search individual tracks
                r = await client.get(
                    "https://api.music.yandex.net/search",
                    params={"text": primary_q, "type": "track", "page": 0},
                    timeout=5.0,
                )
                if r.status_code == 200:
                    items = ((r.json().get("result") or {}).get("tracks") or {}).get("results") or []
                    for item in items[:15]:
                        artists = ", ".join(a.get("name", "") for a in (item.get("artists") or []) if a.get("name"))
                        title = item.get("title", "")
                        albums = item.get("albums") or []
                        album_title = albums[0].get("title", "") if albums else ""
                        cover_uri = item.get("coverUri") or (albums[0].get("coverUri", "") if albums else "")
                        thumb = f"https://{cover_uri.replace('%%', '500x500')}" if cover_uri else ""
                        out.append(
                            {
                                "id": f"ym_{item.get('id', '')}",
                                "title": title,
                                "artist": artists or "Яндекс Музыка",
                                "album": album_title,
                                "duration": int((item.get("durationMs") or 0) // 1000),
                                "url": f"ytsearch1:{artists} - {title} audio",
                                "thumbnail": thumb,
                                "source": "Яндекс Музыка",
                            }
                        )
        except Exception:
            pass
        return out

    try:
        sc_res, yt_res, (artist_card, dz_res), it_res, ym_res = await asyncio.gather(
            asyncio.to_thread(_search_ytdlp, "scsearch20", "SoundCloud"),
            asyncio.to_thread(_search_ytdlp, "ytsearch20", "YouTube"),
            _search_deezer_artist_and_songs(),
            _search_itunes(),
            _search_yandex(),
        )
        # If query is an abbreviation (e.g. 'апфс') and a SoundCloud/YouTube uploader's initials match it
        # (e.g. 'автостопом по фазе сна'), expand search with the full artist name too
        expanded_name = ""
        if len(query.split()) == 1 and 2 <= len(query) <= 8:
            for item in sc_res + yt_res:
                for cand_a in (item.get("artist", ""), item.get("title", "").split(" - ", 1)[0]):
                    if _is_acronym_match(query, cand_a):
                        expanded_name = cand_a.strip()
                        break
                if expanded_name:
                    break
            if expanded_name:
                extra_sc, extra_yt = await asyncio.gather(
                    asyncio.to_thread(lambda: _search_ytdlp_custom(expanded_name, "scsearch15", "SoundCloud")),
                    asyncio.to_thread(lambda: _search_ytdlp_custom(expanded_name, "ytsearch15", "YouTube")),
                )
                sc_res.extend(extra_sc)
                yt_res.extend(extra_yt)
                if not artist_card:
                    artist_card = {
                        "name": expanded_name,
                        "picture": next((x.get("thumbnail") for x in extra_sc if x.get("thumbnail")), ""),
                        "fans": 0,
                        "source": "SoundCloud",
                    }

        # Merge, filter non-songs/<30s clips, format titles, and deduplicate
        merged: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        user_wants_remix = any(k in primary_q.lower() for k in ("remix", "speed up", "slowed", "mashup", "cover"))
        buckets = [dz_res, it_res, ym_res, sc_res, yt_res] if artist_card else [sc_res, ym_res, dz_res, it_res, yt_res]
        max_len = max((len(b) for b in buckets), default=0)
        for i in range(max_len):
            for b in buckets:
                if i < len(b):
                    item = dict(b[i])
                    dur = int(item.get("duration") or 0)
                    if 0 < dur < 30 or dur > 900:
                        continue
                    raw_t = _clean_tag_text(item.get("title", ""), strip_parens=True)
                    if not user_wants_remix and _is_non_song_filename(Path(raw_t)):
                        continue
                    sp_a, sp_t = _split_artist_title(raw_t)
                    if sp_a and (not item.get("artist") or item["artist"] in ("SoundCloud", "YouTube")):
                        item["artist"] = _clean_tag_text(sp_a)
                        raw_t = sp_t
                    elif item.get("artist") and raw_t.lower().startswith(item["artist"].lower() + " "):
                        stripped = raw_t[len(item["artist"]):].lstrip(" -—–")
                        if stripped:
                            raw_t = stripped
                    item["artist"] = _clean_tag_text(item.get("artist", "")) or "SoundCloud"
                    item["title"] = format_title_case(raw_t)
                    key = _norm_track_key(item.get("artist", ""), item.get("title", ""))
                    if key not in seen_keys:
                        seen_keys.add(key)
                        merged.append(item)
        return {"artist": artist_card, "album": album_card_box["album"], "results": merged}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Ошибка поиска: {exc}")


@app.post("/api/search-by-cover")
async def search_by_cover(image: UploadFile = File(...)) -> dict[str, Any]:
    """Match an uploaded cover image against library/album covers by perceptual dHash + color similarity."""
    from PIL import Image
    import io

    raw = await image.read()
    def _dhash_and_rgb(data: bytes) -> tuple[int, tuple[int, int, int]]:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        small = im.resize((9, 8), Image.Resampling.LANCZOS).convert("L")
        px = list(small.getdata())
        h = 0
        for row in range(8):
            for col in range(8):
                if px[row * 9 + col] > px[row * 9 + col + 1]:
                    h |= 1 << (row * 8 + col)
        c1 = im.resize((1, 1), Image.Resampling.LANCZOS).getpixel((0, 0))
        return h, c1

    try:
        q_hash, q_rgb = _dhash_and_rgb(raw)
    except Exception:
        raise HTTPException(status_code=400, detail="Некорректное изображение")

    tracks = _load_library()
    scored = []
    for t in tracks:
        cf = t.get("cover_filename")
        if not cf or not (COVERS_DIR / cf).is_file():
            continue
        try:
            th, trgb = _dhash_and_rgb((COVERS_DIR / cf).read_bytes())
            ham = (q_hash ^ th).bit_count()
            cdist = (abs(q_rgb[0] - trgb[0]) + abs(q_rgb[1] - trgb[1]) + abs(q_rgb[2] - trgb[2])) / 3.0
            score = ham + cdist * 0.12
            scored.append((score, t))
        except Exception:
            continue
    scored.sort(key=lambda x: x[0])
    results = []
    for sc, t in scored[:15]:
        if sc > 24:
            continue
        results.append({
            "id": t["id"],
            "title": t.get("title", ""),
            "artist": t.get("artist", ""),
            "album": t.get("album", ""),
            "duration": t.get("duration", 0),
            "thumbnail": f"/api/cover/{t['cover_filename']}",
            "url": f"ytsearch1:{t.get('artist', '')} - {t.get('title', '')} audio",
            "preview_url": f"/api/stream/{t['id']}",
            "source": f"Совпадение обложки ({max(1, int(100 - sc * 3))}%)",
        })
    return {"artist": None, "album": None, "results": results}


async def _run_download_job(job_id: str, req: DownloadRequest) -> None:
    _download_jobs[job_id]["status"] = "downloading"
    track_id = uuid.uuid4().hex[:12]

    def _download_sync() -> dict[str, Any]:
        import yt_dlp

        out_tmpl = str(TRACKS_DIR / f"{track_id}.%(ext)s")
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio/best",
            "outtmpl": out_tmpl,
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            try:
                info = ydl.extract_info(req.url, download=True)
            except Exception as dl_err:
                err_s = str(dl_err).lower()
                is_yt = "youtube.com" in req.url or "youtu.be" in req.url
                if is_yt and ("not a bot" in err_s or "sign in" in err_s) and (req.title or req.artist):
                    sc_q = f"scsearch1:{req.artist} {req.title}".strip()
                    info = ydl.extract_info(sc_q, download=True)
                else:
                    raise
            if "entries" in info and info["entries"]:
                info = info["entries"][0]
            filename = ydl.prepare_filename(info)
            return {"info": info, "filepath": filename}

    try:
        res = await asyncio.to_thread(_download_sync)
        info = res["info"]
        filepath = Path(res["filepath"])
        if not filepath.exists():
            # Fallback glob in case yt-dlp chose another extension
            candidates = list(TRACKS_DIR.glob(f"{track_id}.*"))
            if not candidates:
                raise RuntimeError("Скачанный файл не найден")
            filepath = candidates[0]

        _download_jobs[job_id]["status"] = "processing"

        sc_title = _clean_tag_text(req.title or info.get("track") or info.get("title") or filepath.stem, strip_parens=True)
        sc_artist = _clean_tag_text(req.artist or info.get("artist") or info.get("uploader") or "")
        sc_album = info.get("album") or ""
        sc_thumb = req.thumbnail or info.get("thumbnail") or ""
        if not sc_thumb and info.get("thumbnails"):
            sc_thumb = info["thumbnails"][-1].get("url", "")

        cfg = _load_settings()
        meta = await resolve_track_metadata(
            file_path=filepath,
            original_filename=f"{sc_artist} - {sc_title}{filepath.suffix}" if sc_artist else f"{sc_title}{filepath.suffix}",
            covers_dir=COVERS_DIR,
            track_id=track_id,
            hint_title=sc_title,
            hint_artist=sc_artist,
            hint_album=sc_album,
            hint_cover_url=sc_thumb,
            known_artists=_get_known_artists(),
            allow_auto_lyrics=cfg.get("auto_generate_lyrics", True),
            genius_token=cfg.get("genius_token", ""),
        )
        if not meta["duration"] and info.get("duration"):
            meta["duration"] = int(round(info["duration"]))

        if _is_too_short(filepath, float(meta.get("duration") or 0)):
            filepath.unlink(missing_ok=True)
            if meta.get("cover_filename"):
                (COVERS_DIR / meta["cover_filename"]).unlink(missing_ok=True)
            _download_jobs[job_id]["status"] = "error"
            _download_jobs[job_id]["error"] = "Трек короче 10 секунд (пропущен)"
            return

        meta["audio_filename"] = filepath.name
        meta["original_filename"] = filepath.name
        meta["source_url"] = req.url
        meta["source"] = "soundcloud" if "soundcloud.com" in req.url.lower() else "web"
        meta["meta_version"] = 32

        async with _library_lock:
            tracks = _load_library()
            if _is_duplicate_track(tracks, meta.get("artist", ""), meta.get("title", ""), req.url):
                filepath.unlink(missing_ok=True)
                if meta.get("cover_filename"):
                    (COVERS_DIR / meta["cover_filename"]).unlink(missing_ok=True)
                _download_jobs[job_id]["status"] = "error"
                _download_jobs[job_id]["error"] = "Такой трек уже есть в медиатеке"
                return
            tracks.insert(0, meta)
            _save_library(tracks)
            _unify_album_covers()

        _download_jobs[job_id]["status"] = "done"
        _download_jobs[job_id]["track"] = meta
    except Exception as exc:
        _download_jobs[job_id]["status"] = "error"
        _download_jobs[job_id]["error"] = str(exc)


@app.post("/api/download")
async def start_download(req: DownloadRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    if not req.url.strip():
        raise HTTPException(status_code=400, detail="Укажите ссылку")
    async with _library_lock:
        tracks = _load_library()
        if req.title and _is_duplicate_track(tracks, req.artist, req.title, req.url):
            raise HTTPException(status_code=409, detail="Такой трек уже есть в медиатеке")
    job_id = uuid.uuid4().hex[:10]
    _download_jobs[job_id] = {"id": job_id, "status": "queued", "track": None, "error": None}
    background_tasks.add_task(_run_download_job, job_id, req)
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
async def get_job_status(job_id: str) -> dict[str, Any]:
    job = _download_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    return job


_apk_build_lock = asyncio.Lock()


async def _ensure_linked_apk(server_url: str) -> None:
    """Rebuild static/Sona.apk in background if its baked PC server_url changed."""
    marker = DATA_DIR / "apk_server_url.txt"
    apk_dest = STATIC_DIR / "Sona.apk"
    if apk_dest.is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == server_url:
        return
    gradle_bat = ROOT_DIR / "tools" / "gradle-8.7" / "bin" / "gradle.bat"
    jdk_dir = ROOT_DIR / "tools" / "jdk-17"
    sdk_dir = ROOT_DIR / "tools" / "android-sdk"
    android_dir = ROOT_DIR / "android"
    if not (gradle_bat.is_file() and jdk_dir.is_dir() and sdk_dir.is_dir() and android_dir.is_dir()):
        return
    async with _apk_build_lock:
        if apk_dest.is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == server_url:
            return
        def _build() -> bool:
            import subprocess
            www_dir = android_dir / "app" / "src" / "main" / "assets" / "www"
            www_dir.mkdir(parents=True, exist_ok=True)
            for item in STATIC_DIR.iterdir():
                if item.name == "Sona.apk":
                    continue
                dest = www_dir / item.name
                if item.is_dir():
                    shutil.copytree(item, dest, dirs_exist_ok=True)
                elif item.suffix in {".html", ".css", ".js", ".json"}:
                    txt = item.read_text(encoding="utf-8")
                    txt = txt.replace('"/static/', '"./').replace("'/static/", "'./").replace("(/static/", "(./")
                    dest.write_text(txt, encoding="utf-8")
                else:
                    shutil.copyfile(item, dest)
            env = os.environ.copy()
            env["JAVA_HOME"] = str(jdk_dir)
            env["ANDROID_HOME"] = str(sdk_dir)
            env["ANDROID_SDK_ROOT"] = str(sdk_dir)
            res = subprocess.run(
                [str(gradle_bat), "assembleDebug", "--no-daemon", f"-PSONA_SERVER_URL={server_url}"],
                cwd=str(android_dir),
                env=env,
                capture_output=True,
                text=True,
            )
            built = android_dir / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
            if res.returncode == 0 and built.is_file():
                shutil.copyfile(built, apk_dest)
                marker.write_text(server_url, encoding="utf-8")
                return True
            return False
        await asyncio.to_thread(_build)


@app.get("/api/network-info")
async def network_info(background_tasks: BackgroundTasks, port: int = 8765) -> dict[str, Any]:
    lan_ip = _get_lan_ip()
    mobile_url = f"http://{lan_ip}:{port}"
    apk_url = f"{mobile_url}/download/Sona.apk"
    background_tasks.add_task(_ensure_linked_apk, mobile_url)
    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(apk_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#f5f3ff", back_color="#0c0818")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "lan_ip": lan_ip,
        "port": port,
        "mobile_url": mobile_url,
        "apk_url": apk_url,
        "qr_data_url": f"data:image/png;base64,{qr_b64}",
    }


@app.get("/manifest.json")
async def manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/download/Sona.apk")
async def download_apk() -> FileResponse:
    apk_path = STATIC_DIR / "Sona.apk"
    if not apk_path.is_file():
        raise HTTPException(status_code=404, detail="APK ещё не собран")
    return FileResponse(
        apk_path,
        media_type="application/vnd.android.package-archive",
        filename="Sona.apk",
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
