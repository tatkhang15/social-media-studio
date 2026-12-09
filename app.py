import hashlib
import html
import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import parse_qs, quote, urlparse

import requests
import segno
from requests.adapters import HTTPAdapter
import uvicorn
import yt_dlp
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from yt_dlp.utils import download_range_func

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = APP_DIR

BASE_DIR = APP_DIR
DOWNLOAD_DIR = APP_DIR / "downloads"
VIDEO_DIR = DOWNLOAD_DIR / "video"
MP3_DIR = DOWNLOAD_DIR / "mp3"
GIF_DIR = DOWNLOAD_DIR / "gif"
SUBTITLE_DIR = DOWNLOAD_DIR / "subtitles"
THUMBNAIL_DIR = DOWNLOAD_DIR / "thumbnails"
PARTIAL_DIR = DOWNLOAD_DIR / "_partial"
DATA_DIR = APP_DIR / "data"
BIN_DIR = APP_DIR / "bin"
# Prefer external static/ beside EXE if present (enables instant UI edits without rebuilding EXE!)
STATIC_DIR = (APP_DIR / "static") if (APP_DIR / "static" / "index.html").exists() else (BUNDLE_DIR / "static")

JOBS_FILE = DATA_DIR / "jobs.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_FILE = DATA_DIR / "history.json"
COOKIES_FILE = DATA_DIR / "cookies.txt"

for _d in (DOWNLOAD_DIR, VIDEO_DIR, MP3_DIR, GIF_DIR, SUBTITLE_DIR, THUMBNAIL_DIR, PARTIAL_DIR, DATA_DIR, BIN_DIR, STATIC_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# Always prioritize local bin/ and app folder for portable FFmpeg
os.environ["PATH"] = str(BIN_DIR) + os.pathsep + str(APP_DIR) + os.pathsep + os.environ.get("PATH", "")

FFMPEG_DOWNLOAD_MIRRORS = [
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
]
YTDLP_ZIPAPP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"
CLOUD_MANIFEST_URL = "https://github.com/tatkhang15/social-media-studio/releases/download/latest/manifest.json"
CLOUD_APK_URL = "https://github.com/tatkhang15/social-media-studio/releases/download/latest/SocialMediaStudio.apk"
WHISPER_DIR = BIN_DIR / "whisper"
WHISPER_MODELS_DIR = WHISPER_DIR / "models"
WHISPER_BIN_URL = "https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip"
WHISPER_MODELS: dict[str, dict[str, Any]] = {
    "tiny": {
        "file": "ggml-tiny.bin",
        "size_mb": 74,
        "label": "Tiny (~74 MB • Siêu nhanh)",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.bin",
    },
    "base": {
        "file": "ggml-base.bin",
        "size_mb": 141,
        "label": "Base (~141 MB • Nhanh & Cân bằng)",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin",
    },
    "small": {
        "file": "ggml-small.bin",
        "size_mb": 465,
        "label": "Small (~465 MB • Rất chuẩn cho tiếng Việt & bài hát)",
        "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin",
    },
}
AI_JOBS: dict[str, dict[str, Any]] = {}
AI_JOBS_LOCK = threading.Lock()
AI_CANCEL_EVENTS: dict[str, threading.Event] = {}
AI_PROCS: dict[str, subprocess.Popen[Any]] = {}

HOT_LOADED_CODE: bool = False
REQUEST_RESTART_CALLBACK: Callable[[], None] | None = None
LAN_HUB_TOKEN: str = secrets.token_urlsafe(18)
LAN_FILE_SHARES: dict[str, tuple[str, str]] = {}
LAN_SHARES_LOCK = threading.Lock()

FFMPEG_SETUP: dict[str, Any] = {
    "status": "idle",  # idle | downloading | extracting | ready | error
    "progress": 0.0,
    "message": "",
    "error": None,
}
FFMPEG_SETUP_LOCK = threading.Lock()

CATEGORY_DIRS: dict[str, Path] = {
    "video": VIDEO_DIR,
    "mp3": MP3_DIR,
    "gif": GIF_DIR,
    "subtitles": SUBTITLE_DIR,
    "thumbnails": THUMBNAIL_DIR,
}

CATEGORY_EXTENSIONS: dict[str, set[str]] = {
    "video": {".mp4", ".webm", ".mkv", ".mov"},
    "mp3": {".mp3", ".m4a", ".wav", ".ogg"},
    "gif": {".gif"},
    "subtitles": {".srt", ".vtt"},
    "thumbnails": {".jpg", ".jpeg", ".png", ".webp"},
}

PLATFORM_HOSTS: dict[str, set[str]] = {
    "youtube": {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "youtu.be",
        "music.youtube.com",
    },
    "twitter": {
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
        "x.com",
        "www.x.com",
        "mobile.x.com",
    },
    "instagram": {
        "instagram.com",
        "www.instagram.com",
        "m.instagram.com",
        "instagr.am",
        "www.instagr.am",
    },
    "tiktok": {
        "tiktok.com",
        "www.tiktok.com",
        "m.tiktok.com",
        "vm.tiktok.com",
        "vt.tiktok.com",
        "vn.tiktok.com",
    },
    "threads": {
        "threads.net",
        "www.threads.net",
        "threads.com",
        "www.threads.com",
    },
    "reddit": {
        "reddit.com",
        "www.reddit.com",
        "old.reddit.com",
        "new.reddit.com",
        "m.reddit.com",
        "np.reddit.com",
        "sh.reddit.com",
        "redd.it",
        "v.redd.it",
    },
    "facebook": {
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
        "mbasic.facebook.com",
        "web.facebook.com",
        "fb.watch",
        "www.fb.watch",
        "fb.com",
        "www.fb.com",
    },
    "gif": {
        "tenor.com",
        "www.tenor.com",
        "media.tenor.com",
        "media1.tenor.com",
        "c.tenor.com",
        "giphy.com",
        "www.giphy.com",
        "media.giphy.com",
        "i.giphy.com",
        "media0.giphy.com",
        "media1.giphy.com",
        "media2.giphy.com",
        "media3.giphy.com",
        "media4.giphy.com",
        "gph.is",
    },
}

PLATFORM_LABELS: dict[str, str] = {
    "youtube": "YouTube",
    "twitter": "X / Twitter",
    "instagram": "Instagram",
    "tiktok": "TikTok",
    "threads": "Threads",
    "reddit": "Reddit",
    "facebook": "Facebook",
    "gif": "GIF (GIPHY / Tenor)",
}

DEFAULT_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
}

ALLOWED_VIDEO_QUALITIES = {"best", "2160", "1440", "1080", "720", "480", "360"}
ALLOWED_AUDIO_QUALITIES = {"320", "192", "128"}

JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()
PERSIST_LOCK = threading.Lock()
PROBE_CACHE: dict[tuple[str, str, str], tuple[float, dict[str, Any], str]] = {}
PROBE_CACHE_LOCK = threading.Lock()
TURBO_STREAMS: dict[str, dict[str, Any]] = {}
TURBO_STREAMS_LOCK = threading.Lock()
SERVER_PORT: int = 8000
PAUSE_EVENTS: dict[str, threading.Event] = {}
ACTIVE_THREADS: dict[str, threading.Thread] = {}
ACTIVE_PROCS: dict[str, subprocess.Popen[Any]] = {}
LAST_PERSIST_AT: dict[str, float] = {}

SETTINGS: dict[str, Any] = {"auto_resume_on_start": True, "lan_ota_token": "", "ota_channel": "", "cookie_browser": ""}
SETTINGS_LOCK = threading.Lock()
HISTORY_LOCK = threading.Lock()
VALID_COOKIE_BROWSERS = {"", "firefox", "chrome", "edge", "brave", "opera", "file"}
FILE_HASH_CACHE: dict[str, tuple[int, int, str]] = {}
FILE_HASH_LOCK = threading.Lock()
CLOUDFLARED_BIN_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
TUNNEL_LOCK = threading.Lock()
TUNNEL_STOP_EVENT = threading.Event()
TUNNEL_STATE: dict[str, Any] = {
    "status": "idle",  # idle | downloading | starting | ready | error
    "public_url": "",
    "error": None,
    "proc": None,
    "started_thread": False,
}


class _JobPaused(Exception):
    """Internal signal raised when user pauses a job."""


class _RangeNotSupported(Exception):
    """Raised when remote server does not support HTTP byte-range parallel download."""


class InfoRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=2048)


class DownloadRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=2048)
    media_type: Literal["mp4", "mp3"] = "mp4"
    quality: str = "best"
    start_time: str | None = None
    end_time: str | None = None
    custom_title: str | None = None
    subfolder: str | None = None
    save_thumbnail: bool = False
    embed_thumbnail: bool = True
    subtitle_lang: str | None = None
    force: bool = False


class CookieSettingsRequest(BaseModel):
    browser: str = ""
    cookies_text: str | None = None
    clear_file: bool = False


class DuplicateCheckRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=2048)
    media_type: Literal["mp4", "mp3"] = "mp4"


class BatchDownloadRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=100)
    media_type: Literal["mp4", "mp3"] = "mp4"
    quality: str = "best"
    save_thumbnail: bool = False
    embed_thumbnail: bool = True
    subtitle_lang: str | None = None


class SubtitleRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=2048)
    lang: str = "vi,en"


class QrFileRequest(BaseModel):
    category: Literal["video", "mp3", "gif", "subtitles", "thumbnails"]
    filename: str = Field(..., min_length=1, max_length=500)


class ThumbnailRequest(BaseModel):
    url: str = Field(..., min_length=5, max_length=2048)


class TrimRequest(BaseModel):
    category: Literal["video", "mp3"]
    filename: str = Field(..., min_length=1, max_length=500)
    start_time: str = Field(..., min_length=1, max_length=32)
    end_time: str = Field(..., min_length=1, max_length=32)
    output_format: Literal["same", "mp4", "mp3", "gif"] = "same"
    accurate: bool = False
    output_name: str | None = None


class OpenFolderRequest(BaseModel):
    category: Literal["root", "video", "mp3", "gif", "subtitles", "thumbnails"] = "root"


class SettingsRequest(BaseModel):
    auto_resume_on_start: bool


class ClearJobsRequest(BaseModel):
    scope: Literal["done", "finished"] = "done"


def sanitize_filename(name: str, max_len: int = 110) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "media"
    return cleaned[:max_len].rstrip(" .")


def unique_dest_path(dest_dir: Path, filename: str) -> Path:
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    idx = 1
    while True:
        alt = dest_dir / f"{stem} ({idx}){suffix}"
        if not alt.exists():
            return alt
        idx += 1


def parse_timestamp(raw: str | None) -> float | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    parts = text.split(":")
    if len(parts) not in (2, 3):
        raise HTTPException(
            status_code=400,
            detail=f"Định dạng thời gian không hợp lệ: '{text}'. Dùng dạng MM:SS hoặc HH:MM:SS (vd: 01:30).",
        )
    try:
        nums = [float(p) for p in parts]
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Định dạng thời gian không hợp lệ: '{text}'.",
        ) from exc
    if any(n < 0 for n in nums):
        raise HTTPException(status_code=400, detail="Thời gian không thể là số âm.")
    if len(parts) == 2:
        return nums[0] * 60.0 + nums[1]
    return nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]


def format_timestamp_tag(seconds: float) -> str:
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}h{m:02d}m{s:02d}s"
    return f"{m:02d}m{s:02d}s"


def format_duration(seconds: int | float | None) -> str:
    if not seconds:
        return "00:00"
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


_TS_TOKEN_RE = re.compile(r"(?<!\d)(\d{1,2}:\d{2}(?::\d{2})?)(?!\d)")


def _ts_to_seconds_safe(token: str) -> float | None:
    parts = token.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        m, s = nums
        if s >= 60:
            return None
        return float(m * 60 + s)
    if len(nums) == 3:
        h, m, s = nums
        if m >= 60 or s >= 60:
            return None
        return float(h * 3600 + m * 60 + s)
    return None


def parse_timestamps_from_text(text: str | None, total_duration: float | None = None) -> list[dict[str, Any]]:
    """Parse timestamp lines like '00:00 - HEPIHEPI', '1:08:11 Đi Giữa Trời Rực Rỡ', or 'Title - 27:11'."""
    if not text:
        return []

    raw_items: list[tuple[float, str]] = []
    seen_starts: set[int] = set()

    for line in text.splitlines():
        clean_line = line.strip()
        if not clean_line:
            continue
        matches = list(_TS_TOKEN_RE.finditer(clean_line))
        if not matches:
            continue

        # Take the first valid timestamp token on this line
        chosen_sec: float | None = None
        chosen_match: re.Match[str] | None = None
        for m in matches:
            sec = _ts_to_seconds_safe(m.group(1))
            if sec is not None and (not total_duration or sec < total_duration):
                chosen_sec = sec
                chosen_match = m
                break
        if chosen_sec is None or chosen_match is None:
            continue

        sec_int = int(chosen_sec)
        if sec_int in seen_starts:
            continue

        # Extract label by removing the timestamp token & surrounding punctuation/numbering
        before = clean_line[: chosen_match.start()].strip()
        after = clean_line[chosen_match.end() :].strip()
        # Strip leading index like "1." or "01)" from `before`
        before_clean = re.sub(r"^\d{1,3}[\.\)\-\]]\s*", "", before).strip(" -–—|:•·[]()")
        after_clean = after.strip(" -–—|:•·[]()")
        # If there is a range like "00:00 - 04:12 Title", strip the trailing end timestamp from `after_clean`
        after_clean = re.sub(r"^\d{1,2}:\d{2}(?::\d{2})?\s*[-–—|:•·]*\s*", "", after_clean).strip()

        label = after_clean if len(after_clean) >= len(before_clean) else before_clean
        if not label:
            label = f"Đoạn {format_duration(chosen_sec)}"
        seen_starts.add(sec_int)
        raw_items.append((chosen_sec, label[:140]))

    if len(raw_items) < 2:
        return []

    raw_items.sort(key=lambda x: x[0])
    chapters: list[dict[str, Any]] = []
    for idx, (start_s, title) in enumerate(raw_items):
        if idx + 1 < len(raw_items):
            end_s = raw_items[idx + 1][0]
        elif total_duration and total_duration > start_s:
            end_s = float(total_duration)
        else:
            end_s = None
        if end_s is not None and end_s <= start_s:
            continue
        chapters.append(
            {
                "index": len(chapters) + 1,
                "title": title,
                "start_time": start_s,
                "end_time": end_s,
                "start_str": format_duration(start_s),
                "end_str": format_duration(end_s) if end_s is not None else "",
                "duration_str": format_duration(end_s - start_s) if end_s is not None else "",
            }
        )
    return chapters


def extract_chapters_from_info(info: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """Return (chapters, source_label) from native chapters or video description."""
    total_dur = info.get("duration")
    native = info.get("chapters") or []
    if isinstance(native, list) and len(native) >= 1:
        chapters: list[dict[str, Any]] = []
        for ch in native:
            if not isinstance(ch, dict):
                continue
            s = ch.get("start_time")
            e = ch.get("end_time")
            if s is None:
                continue
            s_f = float(s)
            e_f = float(e) if e is not None else (float(total_dur) if total_dur and total_dur > s_f else None)
            chapters.append(
                {
                    "index": len(chapters) + 1,
                    "title": (ch.get("title") or f"Đoạn {len(chapters) + 1}").strip()[:140],
                    "start_time": s_f,
                    "end_time": e_f,
                    "start_str": format_duration(s_f),
                    "end_str": format_duration(e_f) if e_f is not None else "",
                    "duration_str": format_duration(e_f - s_f) if e_f is not None and e_f > s_f else "",
                }
            )
        if chapters:
            return chapters, "chapters"

    desc_chapters = parse_timestamps_from_text(info.get("description"), total_dur)
    if desc_chapters:
        return desc_chapters, "description"

    return [], ""


def format_bytes(size: int | float | None) -> str:
    if not size:
        return "0 B"
    units = ["B", "KB", "MB", "GB"]
    val = float(size)
    for unit in units:
        if val < 1024 or unit == units[-1]:
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024
    return f"{val:.1f} GB"


def resolve_reddit_share_url(url: str) -> str:
    """Resolve Reddit mobile share links (/s/..., redd.it/..., v.redd.it/...) to canonical post URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host in {"redd.it", "v.redd.it"} or "/s/" in parsed.path:
        try:
            resp = requests.get(
                url,
                headers=DEFAULT_HTTP_HEADERS,
                allow_redirects=True,
                stream=True,
                timeout=(10, 15),
            )
            final_url = resp.url
            ok = resp.ok
            resp.close()
            low = (final_url or "").lower()
            if ok and final_url and "reddit.com" in low and "/login" not in low and "/over18" not in low:
                return final_url
        except requests.RequestException:
            pass
    return url


def resolve_facebook_share_url(url: str) -> str:
    """Resolve Facebook / Facebook Lite share URLs (fb.watch, /share/r/, /share/v/) to canonical URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host in {"fb.watch", "www.fb.watch", "fb.com", "www.fb.com", "fb.gg"} or "/share/" in parsed.path:
        try:
            resp = requests.get(
                url,
                headers=DEFAULT_HTTP_HEADERS,
                allow_redirects=True,
                stream=True,
                timeout=(10, 15),
            )
            final_url = resp.url
            ok = resp.ok
            resp.close()
            low = (final_url or "").lower()
            if (
                ok
                and final_url
                and "facebook.com" in low
                and "/login" not in low
                and "/checkpoint" not in low
                and "/recover" not in low
            ):
                return final_url
        except requests.RequestException:
            pass
    return url


def resolve_instagram_share_url(url: str) -> str:
    """Resolve Instagram /share/ short links to canonical reel/post URL."""
    parsed = urlparse(url)
    if "/share/" in parsed.path:
        try:
            resp = requests.get(
                url,
                headers=DEFAULT_HTTP_HEADERS,
                allow_redirects=True,
                stream=True,
                timeout=(10, 15),
            )
            final_url = resp.url
            ok = resp.ok
            resp.close()
            low = (final_url or "").lower()
            if ok and final_url and "instagram.com" in low and "/accounts/login" not in low:
                return final_url
        except requests.RequestException:
            pass
    return url


def resolve_gif_post(url: str) -> dict[str, Any]:
    """Resolve GIPHY / Tenor / direct .gif URL into downloadable .gif & metadata."""
    parsed = urlparse(url)
    path_lower = parsed.path.lower()
    slug = Path(parsed.path.rstrip("/")).name or "gif_animation"

    if path_lower.endswith(".gif"):
        return {
            "id": uuid.uuid4().hex[:8],
            "title": sanitize_filename(Path(slug).stem, 80),
            "uploader": parsed.hostname or "GIF",
            "gif_url": url,
            "thumbnail": url,
        }

    resp = requests.get(url, headers=DEFAULT_HTTP_HEADERS, allow_redirects=True, timeout=15)
    resp.raise_for_status()
    page = resp.text
    final_url = resp.url

    title = (
        _extract_meta_tag(page, "og:title")
        or _extract_meta_tag(page, "twitter:title")
        or sanitize_filename(slug, 80)
    )
    gif_url = None
    og_img = _extract_meta_tag(page, "og:image")
    if og_img and ".gif" in og_img.lower():
        gif_url = og_img

    if not gif_url:
        # Look for Tenor or GIPHY direct .gif CDN URL in JSON/HTML
        patterns = [
            r'"(https?://media\d?\.tenor\.com/[^"]+\.gif[^"]*)"',
            r'"(https?://c\.tenor\.com/[^"]+\.gif[^"]*)"',
            r'"(https?://media\d?\.giphy\.com/media/[^"]+/giphy\.gif[^"]*)"',
            r'"(https?://i\.giphy\.com/[^"]+\.gif[^"]*)"',
            r'(https?://media\d?\.tenor\.com/[^\s"\'<>]+\.gif)',
            r'(https?://media\d?\.giphy\.com/media/[^\s"\'<>]+\.gif)',
        ]
        for pat in patterns:
            m = re.search(pat, page)
            if m:
                gif_url = _unescape_json_url(m.group(1))
                break

    if not gif_url and "giphy.com" in final_url:
        m = re.search(r"-([A-Za-z0-9]+)(?:/|\?|$)", urlparse(final_url).path)
        if m:
            gif_url = f"https://media.giphy.com/media/{m.group(1)}/giphy.gif"

    if not gif_url:
        raise ValueError("Không tìm thấy file .gif công khai trong đường dẫn này.")

    return {
        "id": uuid.uuid4().hex[:8],
        "title": title,
        "uploader": "Tenor" if "tenor" in final_url.lower() else "GIPHY",
        "gif_url": gif_url,
        "thumbnail": og_img or gif_url,
    }


def validate_supported_url(raw_url: str) -> tuple[str, str]:
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise HTTPException(status_code=400, detail="URL phải bắt đầu bằng http:// hoặc https://")
    host = (parsed.hostname or "").lower()
    if parsed.path.lower().endswith(".gif"):
        return url, "gif"
    for platform, hosts in PLATFORM_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            if platform == "reddit":
                url = resolve_reddit_share_url(url)
            elif platform == "facebook":
                url = resolve_facebook_share_url(url)
            elif platform == "instagram":
                url = resolve_instagram_share_url(url)
            return url, platform
    raise HTTPException(
        status_code=400,
        detail=(
            "Chỉ hỗ trợ: YouTube, Facebook, X/Twitter, Instagram, TikTok, Threads, Reddit và GIF (Tenor/GIPHY)."
        ),
    )


def safe_category_file(category: str, rel_path: str) -> Path:
    if category not in CATEGORY_DIRS:
        raise HTTPException(status_code=400, detail="Danh mục thư mục không hợp lệ.")
    if not rel_path or "\\" in rel_path or rel_path.startswith("/") or rel_path in {".", ".."}:
        raise HTTPException(status_code=400, detail="Tên file không hợp lệ.")
    parts = Path(rel_path).parts
    if not parts or any(p in {".", "..", ""} for p in parts):
        raise HTTPException(status_code=400, detail="Đường dẫn file không hợp lệ.")
    base_dir = CATEGORY_DIRS[category].resolve()
    target = (base_dir / rel_path).resolve()
    if not target.is_relative_to(base_dir) or target == base_dir:
        raise HTTPException(status_code=400, detail="Đường dẫn file không hợp lệ.")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Không tìm thấy file.")
    return target


def get_partial_dir(job_id: str) -> Path:
    return PARTIAL_DIR / job_id


def measure_partial_bytes(job_id: str) -> int:
    pdir = get_partial_dir(job_id)
    if not pdir.exists():
        return 0
    total = 0
    for f in pdir.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def atomic_write_json(path: Path, data: Any) -> None:
    tmp_path = path.with_suffix(f"{path.suffix}.{threading.get_ident()}.tmp")
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def save_settings() -> None:
    with SETTINGS_LOCK:
        snapshot = dict(SETTINGS)
    with PERSIST_LOCK:
        atomic_write_json(SETTINGS_FILE, snapshot)


def load_settings() -> None:
    if not SETTINGS_FILE.exists():
        with SETTINGS_LOCK:
            if not SETTINGS.get("lan_ota_token"):
                SETTINGS["lan_ota_token"] = secrets.token_urlsafe(18)
            if not SETTINGS.get("ota_channel"):
                SETTINGS["ota_channel"] = "sms-ota-" + secrets.token_hex(16)
        save_settings()
        return
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        changed = False
        if isinstance(data, dict):
            with SETTINGS_LOCK:
                if "auto_resume_on_start" in data:
                    SETTINGS["auto_resume_on_start"] = bool(data["auto_resume_on_start"])
                if isinstance(data.get("lan_ota_token"), str) and len(data["lan_ota_token"]) >= 12:
                    SETTINGS["lan_ota_token"] = data["lan_ota_token"]
                else:
                    SETTINGS["lan_ota_token"] = secrets.token_urlsafe(18)
                    changed = True
                if isinstance(data.get("ota_channel"), str) and len(data["ota_channel"]) >= 16:
                    SETTINGS["ota_channel"] = data["ota_channel"]
                else:
                    SETTINGS["ota_channel"] = "sms-ota-" + secrets.token_hex(16)
                    changed = True
                cb = str(data.get("cookie_browser") or "").strip().lower()
                if cb in VALID_COOKIE_BROWSERS:
                    SETTINGS["cookie_browser"] = cb
        if changed:
            save_settings()
    except Exception:  # noqa: BLE001
        pass


def apply_cookie_opts(ydl_opts: dict[str, Any]) -> None:
    """Attach user-configured browser cookies or cookies.txt to a yt-dlp options dict."""
    with SETTINGS_LOCK:
        browser = str(SETTINGS.get("cookie_browser") or "").strip().lower()
    if browser == "file":
        if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 10:
            ydl_opts["cookiefile"] = str(COOKIES_FILE)
    elif browser in {"firefox", "chrome", "edge", "brave", "opera"}:
        ydl_opts["cookiesfrombrowser"] = (browser,)


def extract_canonical_media_key(url: str, platform: str | None = None) -> str:
    """Normalize a media URL to a stable key (e.g. youtube:<id>) for duplicate detection."""
    raw = (url or "").strip()
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.").removeprefix("mobile.")
        path = (parsed.path or "").rstrip("/")
        qs = parse_qs(parsed.query)
        if host in {"youtube.com", "music.youtube.com", "youtu.be"}:
            vid = None
            if host == "youtu.be":
                segs = [s for s in path.split("/") if s]
                if segs:
                    vid = segs[0]
            else:
                if qs.get("v"):
                    vid = qs["v"][0]
                else:
                    m = re.match(r"^/(?:shorts|embed|live)/([A-Za-z0-9_-]{6,20})", path)
                    if m:
                        vid = m.group(1)
            if vid:
                return f"youtube:{vid}"
        drop_params = {
            "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
            "si", "feature", "fbclid", "igshid", "t", "s", "pp", "ref", "ref_src",
            "share_id", "is_from_webapp", "sender_device", "rdid", "share_url",
        }
        kept = sorted((k, v[0]) for k, v in qs.items() if k.lower() not in drop_params and v)
        qstr = ("?" + "&".join(f"{k}={v}" for k, v in kept)) if kept else ""
        return f"{platform or host}:{host}{path}{qstr}"
    except Exception:  # noqa: BLE001
        return raw.lower()


def load_history() -> list[dict[str, Any]]:
    with HISTORY_LOCK:
        if not HISTORY_FILE.exists():
            return []
        try:
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:  # noqa: BLE001
            return []


def record_download_history(
    url: str,
    platform: str,
    media_type: str,
    category: str,
    filename: str,
    title: str,
    file_size: str,
    video_id: str | None = None,
    is_trim: bool = False,
) -> None:
    key = extract_canonical_media_key(url, platform)
    entry = {
        "key": key,
        "url": url,
        "platform": platform,
        "media_type": media_type,
        "category": category,
        "filename": filename,
        "title": title,
        "file_size": file_size,
        "video_id": video_id,
        "is_trim": is_trim,
        "downloaded_at": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "timestamp": time.time(),
    }
    with HISTORY_LOCK:
        items: list[dict[str, Any]] = []
        if HISTORY_FILE.exists():
            try:
                loaded = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    items = loaded
            except Exception:  # noqa: BLE001
                items = []
        # Deduplicate exact same key + media_type + filename so latest wins
        items = [
            it for it in items
            if not (
                it.get("key") == key
                and it.get("media_type") == media_type
                and it.get("filename") == filename
            )
        ]
        items.append(entry)
        if len(items) > 500:
            items = items[-500:]
        try:
            atomic_write_json(HISTORY_FILE, items)
        except Exception:  # noqa: BLE001
            pass


def find_duplicate_download(url: str, media_type: str | None = None) -> dict[str, Any] | None:
    """Return latest matching history record ONLY if the downloaded file still exists on disk."""
    try:
        clean_url, plat = validate_supported_url(url)
    except Exception:  # noqa: BLE001
        clean_url, plat = url, None
    key = extract_canonical_media_key(clean_url, plat)
    items = load_history()
    for it in reversed(items):
        if it.get("is_trim"):
            continue
        if it.get("key") != key:
            continue
        if media_type and it.get("category") != "gif" and it.get("media_type") != media_type:
            continue
        cat = str(it.get("category") or "")
        fname = str(it.get("filename") or "")
        base_dir = CATEGORY_DIRS.get(cat)
        if not base_dir or not fname:
            continue
        target = (base_dir / Path(*Path(fname).parts)).resolve()
        try:
            target.relative_to(base_dir.resolve())
        except ValueError:
            continue
        if target.exists() and target.is_file():
            out = dict(it)
            out["exists"] = True
            return out
    return None


def persist_jobs_snapshot(snapshot: dict[str, Any]) -> None:
    with PERSIST_LOCK:
        try:
            atomic_write_json(JOBS_FILE, snapshot)
        except OSError:
            pass


def persist_jobs_locked() -> None:
    snapshot = {k: dict(v) for k, v in JOBS.items()}
    persist_jobs_snapshot(snapshot)


def update_job(job_id: str, persist: bool = True, **kwargs: Any) -> None:
    now = time.time()
    snapshot: dict[str, Any] | None = None
    with JOBS_LOCK:
        if job_id not in JOBS:
            return
        JOBS[job_id].update(kwargs)
        JOBS[job_id]["updated_at"] = now
        if persist or (now - LAST_PERSIST_AT.get(job_id, 0.0) >= 2.0):
            LAST_PERSIST_AT[job_id] = now
            snapshot = {k: dict(v) for k, v in JOBS.items()}
    if snapshot is not None:
        persist_jobs_snapshot(snapshot)


def migrate_legacy_downloads() -> None:
    for entry in list(DOWNLOAD_DIR.iterdir()):
        if not entry.is_file():
            continue
        ext = entry.suffix.lower()
        target_dir: Path | None = None
        if ext in CATEGORY_EXTENSIONS["mp3"]:
            target_dir = MP3_DIR
        elif ext in CATEGORY_EXTENSIONS["video"]:
            target_dir = VIDEO_DIR
        elif ext in CATEGORY_EXTENSIONS["thumbnails"]:
            target_dir = THUMBNAIL_DIR
        if target_dir is not None:
            dest = unique_dest_path(target_dir, entry.name)
            try:
                shutil.move(str(entry), str(dest))
            except OSError:
                pass


def _extract_meta_tag(page_html: str, prop: str) -> str | None:
    patterns = [
        rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']+)["\']',
        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{re.escape(prop)}["\']',
    ]
    for pat in patterns:
        m = re.search(pat, page_html, flags=re.IGNORECASE)
        if m:
            return html.unescape(m.group(1)).strip()
    return None


def _unescape_json_url(raw: str) -> str:
    return (
        raw.replace("\\/", "/")
        .replace("\\u0026", "&")
        .replace("\\u0025", "%")
        .replace("&amp;", "&")
    )


def resolve_threads_post(url: str) -> dict[str, Any]:
    """Extract public video/thumbnail metadata from a Threads post (threads.net / threads.com)."""
    parsed = urlparse(url)
    path_parts = [p for p in parsed.path.split("/") if p]
    author = next((p for p in path_parts if p.startswith("@")), "Threads")
    post_id = path_parts[-1] if path_parts else uuid.uuid4().hex[:8]

    headers = {
        **DEFAULT_HTTP_HEADERS,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Sec-Fetch-Mode": "navigate",
    }

    page_html = ""
    candidates = [url]
    if "threads.net" in parsed.netloc:
        candidates.append(url.replace("threads.net", "threads.com", 1))
    elif "threads.com" in parsed.netloc:
        candidates.append(url.replace("threads.com", "threads.net", 1))

    for candidate in candidates:
        try:
            resp = requests.get(candidate, headers=headers, timeout=15, allow_redirects=True)
            if resp.status_code == 200 and resp.text:
                page_html = resp.text
                break
        except requests.RequestException:
            continue

    if not page_html:
        raise ValueError("Không thể tải trang bài viết Threads. Hãy kiểm tra lại đường dẫn công khai.")

    title = (
        _extract_meta_tag(page_html, "og:title")
        or _extract_meta_tag(page_html, "og:description")
        or f"Threads {author} {post_id}"
    )
    thumbnail = _extract_meta_tag(page_html, "og:image")

    video_url = (
        _extract_meta_tag(page_html, "og:video:secure_url")
        or _extract_meta_tag(page_html, "og:video")
    )

    if not video_url:
        # Look for embedded video_versions JSON payloads used by Meta/Threads pages
        vv_blocks = re.findall(r'"video_versions"\s*:\s*\[(.*?)\]', page_html, flags=re.DOTALL)
        for block in vv_blocks:
            url_matches = re.findall(r'"url"\s*:\s*"(https?:\\?/\\?/[^"]+)"', block)
            if url_matches:
                video_url = _unescape_json_url(url_matches[0])
                break

    if not video_url:
        # Fallback regex for scontent/cdninstagram MP4 stream URLs embedded in page script
        mp4_matches = re.findall(
            r'"(https?:\\?/\\?/[^"]*(?:cdninstagram|fbcdn)[^"]*\.mp4[^"]*)"',
            page_html,
        )
        if mp4_matches:
            video_url = _unescape_json_url(mp4_matches[0])

    return {
        "id": post_id,
        "title": title,
        "uploader": author,
        "duration": 0,
        "thumbnail": thumbnail,
        "video_url": video_url,
        "webpage_url": url,
    }


def extract_first_entry(info: dict[str, Any]) -> dict[str, Any]:
    if info.get("_type") == "playlist" and info.get("entries"):
        entries = [e for e in info["entries"] if isinstance(e, dict)]
        if entries:
            return entries[0]
    return info


def extract_available_resolutions(info: dict[str, Any]) -> list[int]:
    formats = info.get("formats") or []
    standard_heights = [2160, 1440, 1080, 720, 480, 360]
    found: set[int] = set()
    for f in formats:
        if f.get("vcodec") in (None, "none"):
            continue
        h = f.get("height")
        w = f.get("width")
        if isinstance(h, int) and h > 0:
            # Handle vertical videos (TikTok/Reels/Shorts) by using short edge if standard
            short_edge = min(h, w) if isinstance(w, int) and w > 0 else h
            if h in standard_heights:
                found.add(h)
            elif short_edge in standard_heights:
                found.add(short_edge)
    return sorted(found, reverse=True) or [1080, 720, 480, 360]


def download_thumbnail_image(
    thumbnail_url: str | None,
    title: str,
    video_id: str | None,
    platform: str = "youtube",
) -> Path | None:
    if not thumbnail_url:
        return None

    candidate_urls = [thumbnail_url]
    if platform == "youtube" and video_id:
        candidate_urls.insert(0, f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg")

    raw_bytes: bytes | None = None
    for url in candidate_urls:
        try:
            resp = requests.get(url, headers=DEFAULT_HTTP_HEADERS, timeout=15)
            if resp.status_code == 200 and len(resp.content) > 1024:
                raw_bytes = resp.content
                break
        except requests.RequestException:
            continue

    if not raw_bytes:
        return None

    tag = f" [{video_id}]" if video_id else ""
    filename = f"{sanitize_filename(title, 95)}{tag}.jpg"
    dest = unique_dest_path(THUMBNAIL_DIR, filename)

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            rgb = img.convert("RGB")
            rgb.save(dest, format="JPEG", quality=93)
        return dest
    except Exception:  # noqa: BLE001
        dest.write_bytes(raw_bytes)
        return dest


def load_persisted_jobs_and_recover() -> list[str]:
    resumable_ids: list[str] = []
    if not JOBS_FILE.exists():
        return resumable_ids
    try:
        loaded = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            return resumable_ids
    except Exception:  # noqa: BLE001
        return resumable_ids

    with JOBS_LOCK:
        for job_id, job in loaded.items():
            if not isinstance(job, dict):
                continue
            # Ignore corrupted/incomplete entries missing required fields
            if not job.get("url") or not job.get("media_type"):
                continue
            status = job.get("status")
            partial_bytes = measure_partial_bytes(job_id)
            job["partial_bytes"] = partial_bytes
            job["partial_size"] = format_bytes(partial_bytes) if partial_bytes > 0 else ""

            if status in {"queued", "downloading", "processing"}:
                job["status"] = "interrupted"
                job["speed"] = ""
                job["eta"] = ""
                saved_note = f" (đã giữ {job['partial_size']})" if partial_bytes > 0 else ""
                job["message"] = f"Bị gián đoạn do tắt máy / mất kết nối{saved_note}. Sẵn sàng tải tiếp."
                resumable_ids.append(job_id)
            JOBS[job_id] = job
        persist_jobs_locked()
    return resumable_ids


def spawn_job_worker(job_id: str) -> None:
    pause_ev = threading.Event()
    PAUSE_EVENTS[job_id] = pause_ev
    worker = threading.Thread(
        target=run_download_job,
        args=(job_id, pause_ev),
        daemon=True,
    )
    ACTIVE_THREADS[job_id] = worker
    worker.start()


def probe_range_support(url: str, headers: dict[str, str], known_size: int | None) -> int | None:
    """Verify server supports HTTP Range requests and return exact byte length, or None."""
    req_headers = {**DEFAULT_HTTP_HEADERS, **headers, "Range": "bytes=0-0"}
    sess = requests.Session()
    if urlparse(url).hostname in {"127.0.0.1", "localhost"}:
        sess.trust_env = False
    try:
        with sess.get(url, headers=req_headers, stream=True, timeout=(10, 15)) as resp:
            if resp.status_code == 206:
                cr = resp.headers.get("Content-Range", "")
                m = re.search(r"/(\d+)$", cr)
                if m:
                    return int(m.group(1))
                if known_size and known_size > 0:
                    return int(known_size)
    except requests.RequestException:
        pass
    finally:
        sess.close()
    return None


def parallel_range_download(
    stream_url: str,
    headers: dict[str, str],
    dest_path: Path,
    total_size: int,
    pause_ev: threading.Event,
    on_progress: Callable[[int, int, float, float | None], None],
    num_workers: int = 8,
    chunk_size: int = 4 * 1024 * 1024,
) -> Path:
    """IDM-style multi-connection HTTP Range downloader with per-chunk crash-safe resume."""
    if dest_path.exists() and dest_path.stat().st_size == total_size:
        on_progress(total_size, total_size, 0.0, 0.0)
        return dest_path

    part_path = dest_path.with_suffix(dest_path.suffix + ".part")
    state_path = dest_path.with_suffix(dest_path.suffix + ".chunks.json")

    chunks: list[tuple[int, int, int]] = []
    idx = 0
    pos = 0
    while pos < total_size:
        end = min(pos + chunk_size - 1, total_size - 1)
        chunks.append((idx, pos, end))
        idx += 1
        pos = end + 1

    completed: set[int] = set()
    if part_path.exists() and state_path.exists():
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            if (
                isinstance(saved, dict)
                and saved.get("total_size") == total_size
                and saved.get("chunk_size") == chunk_size
                and part_path.stat().st_size == total_size
            ):
                completed = {int(i) for i in saved.get("completed", []) if 0 <= int(i) < len(chunks)}
        except Exception:  # noqa: BLE001
            completed = set()

    if not part_path.exists() or part_path.stat().st_size != total_size:
        completed = set()
        with part_path.open("wb") as fh:
            if total_size > 0:
                fh.seek(total_size - 1)
                fh.write(b"\x00")

    def save_chunk_state() -> None:
        try:
            atomic_write_json(
                state_path,
                {
                    "total_size": total_size,
                    "chunk_size": chunk_size,
                    "completed": sorted(completed),
                },
            )
        except OSError:
            pass

    pending_chunks = [c for c in chunks if c[0] not in completed]
    if not pending_chunks:
        os.replace(part_path, dest_path)
        state_path.unlink(missing_ok=True)
        on_progress(total_size, total_size, 0.0, 0.0)
        return dest_path

    already_bytes = sum((end - start + 1) for c_idx, start, end in chunks if c_idx in completed)
    progress_lock = threading.Lock()
    write_lock = threading.Lock()
    abort_ev = threading.Event()
    speed_samples: deque[tuple[float, int]] = deque()
    counters = {
        "downloaded": already_bytes,
        "last_ui": 0.0,
        "last_state_save": time.monotonic(),
    }

    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=num_workers + 4, pool_maxsize=num_workers + 4)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    base_headers = {**DEFAULT_HTTP_HEADERS, **headers}
    # Avoid inheriting Range header if yt-dlp set one
    base_headers.pop("Range", None)
    base_headers.pop("range", None)

    def report_bytes(delta: int, force: bool = False) -> None:
        now = time.monotonic()
        with progress_lock:
            counters["downloaded"] = min(total_size, counters["downloaded"] + delta)
            if delta > 0:
                speed_samples.append((now, delta))
            cutoff = now - 3.0
            while speed_samples and speed_samples[0][0] < cutoff:
                speed_samples.popleft()
            if not force and (now - counters["last_ui"] < 0.25):
                return
            counters["last_ui"] = now
            cur_dl = counters["downloaded"]
            window_bytes = sum(b for _, b in speed_samples)
            window_span = max(0.3, now - speed_samples[0][0]) if speed_samples else 1.0
            speed_bps = window_bytes / window_span if window_bytes > 0 else 0.0
            remaining = max(0, total_size - cur_dl)
            eta = (remaining / speed_bps) if speed_bps > 1024 else None
        on_progress(cur_dl, total_size, speed_bps, eta)

    report_bytes(0, force=True)

    with part_path.open("r+b") as fh:
        def fetch_chunk(c_idx: int, start: int, end: int) -> None:
            expected_len = end - start + 1
            for attempt in range(8):
                if pause_ev.is_set() or abort_ev.is_set():
                    return
                chunk_written = 0
                try:
                    req_headers = {**base_headers, "Range": f"bytes={start}-{end}"}
                    with session.get(
                        stream_url,
                        headers=req_headers,
                        stream=True,
                        timeout=(12, 25),
                    ) as resp:
                        if resp.status_code == 200:
                            abort_ev.set()
                            raise _RangeNotSupported("Server ignored Range header")
                        if resp.status_code != 206:
                            raise requests.HTTPError(f"HTTP {resp.status_code}")

                        write_pos = start
                        buf = bytearray()
                        for data in resp.iter_content(chunk_size=65536):
                            if pause_ev.is_set() or abort_ev.is_set():
                                return
                            if not data:
                                continue
                            buf.extend(data)
                            chunk_written += len(data)
                            if len(buf) >= 262144:
                                with write_lock:
                                    fh.seek(write_pos)
                                    fh.write(buf)
                                write_pos += len(buf)
                                report_bytes(len(buf))
                                buf.clear()

                        if buf:
                            with write_lock:
                                fh.seek(write_pos)
                                fh.write(buf)
                            report_bytes(len(buf))
                            buf.clear()

                    if chunk_written < expected_len:
                        raise IOError(f"Short read {chunk_written}/{expected_len}")

                    with progress_lock:
                        completed.add(c_idx)
                        now = time.monotonic()
                        need_save = (now - counters["last_state_save"]) >= 1.5
                        if need_save:
                            counters["last_state_save"] = now
                    if need_save:
                        save_chunk_state()
                    return
                except _RangeNotSupported:
                    raise
                except Exception:  # noqa: BLE001
                    if chunk_written > 0:
                        with progress_lock:
                            counters["downloaded"] = max(already_bytes, counters["downloaded"] - chunk_written)
                    if pause_ev.is_set() or abort_ev.is_set():
                        return
                    if attempt == 7:
                        raise
                    time.sleep(min(2**attempt, 10))

        actual_workers = min(num_workers, len(pending_chunks))
        try:
            with ThreadPoolExecutor(max_workers=actual_workers) as pool:
                futures = [pool.submit(fetch_chunk, c_idx, s, e) for c_idx, s, e in pending_chunks]
                for fut in as_completed(futures):
                    exc = fut.exception()
                    if exc is not None:
                        abort_ev.set()
                        for f in futures:
                            f.cancel()
                        raise exc
        finally:
            fh.flush()
            session.close()
            save_chunk_state()

    if pause_ev.is_set():
        raise _JobPaused()

    if len(completed) != len(chunks):
        raise RuntimeError("Chưa hoàn thành tất cả phân mảnh tải xuống.")

    os.replace(part_path, dest_path)
    state_path.unlink(missing_ok=True)
    on_progress(total_size, total_size, 0.0, 0.0)
    return dest_path


def register_turbo_stream(url: str, headers: dict[str, str], total_size: int) -> tuple[str, str]:
    token = uuid.uuid4().hex
    clean_headers = {**DEFAULT_HTTP_HEADERS, **(headers or {})}
    clean_headers.pop("Range", None)
    clean_headers.pop("range", None)
    with TURBO_STREAMS_LOCK:
        TURBO_STREAMS[token] = {
            "url": url,
            "headers": clean_headers,
            "size": total_size,
            "created_at": time.monotonic(),
        }
    return token, f"http://127.0.0.1:{SERVER_PORT}/internal/turbo/{token}"


def unregister_turbo_streams(tokens: list[str]) -> None:
    if not tokens:
        return
    with TURBO_STREAMS_LOCK:
        for tok in tokens:
            TURBO_STREAMS.pop(tok, None)


def _turbo_range_generator(
    upstream_url: str,
    base_headers: dict[str, str],
    start: int,
    end: int,
    prefetch_workers: int = 4,
    chunk_size: int = 4 * 1024 * 1024,
):
    """Stream bytes [start..end] via parallel bounded 4MB HTTP Range chunks to avoid YouTube's 2x open-ended throttle."""
    stop_ev = threading.Event()
    session = requests.Session()
    if urlparse(upstream_url).hostname in {"127.0.0.1", "localhost"}:
        session.trust_env = False
    adapter = HTTPAdapter(pool_connections=prefetch_workers + 2, pool_maxsize=prefetch_workers + 2)
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    def fetch_bounded(c_start: int, c_end: int) -> bytes:
        expected = c_end - c_start + 1
        for attempt in range(6):
            if stop_ev.is_set():
                return b""
            try:
                hdrs = {**base_headers, "Range": f"bytes={c_start}-{c_end}"}
                with session.get(upstream_url, headers=hdrs, stream=True, timeout=(10, 25)) as resp:
                    if resp.status_code not in (200, 206):
                        raise requests.HTTPError(f"HTTP {resp.status_code}")
                    buf = bytearray()
                    for part in resp.iter_content(chunk_size=65536):
                        if stop_ev.is_set():
                            return b""
                        if part:
                            buf.extend(part)
                    if len(buf) >= expected or resp.status_code == 200:
                        return bytes(buf[:expected])
                    raise IOError(f"Short chunk {len(buf)}/{expected}")
            except Exception:  # noqa: BLE001
                if stop_ev.is_set() or attempt == 5:
                    raise
                time.sleep(min(1.5**attempt, 6.0))
        return b""

    try:
        pos = start
        # Step 1: Small initial 256 KB probe chunk so FFmpeg moov/sidx seeks don't waste bandwidth
        first_end = min(pos + 262144 - 1, end)
        first_data = fetch_bounded(pos, first_end)
        if not first_data:
            return
        yield first_data
        pos = first_end + 1
        if pos > end:
            return

        # Step 2: Sliding-window 4-worker parallel 4 MB bounded prefetch!
        with ThreadPoolExecutor(max_workers=prefetch_workers) as pool:
            queue: deque[tuple[int, int, Any]] = deque()

            def fill_window() -> None:
                nonlocal pos
                while len(queue) < prefetch_workers and pos <= end and not stop_ev.is_set():
                    c_start = pos
                    c_end = min(pos + chunk_size - 1, end)
                    fut = pool.submit(fetch_bounded, c_start, c_end)
                    queue.append((c_start, c_end, fut))
                    pos = c_end + 1

            fill_window()
            while queue and not stop_ev.is_set():
                _, _, fut = queue.popleft()
                fill_window()
                chunk_bytes = fut.result()
                if not chunk_bytes:
                    break
                # Yield in 64 KB slices so client disconnects are detected quickly
                for off in range(0, len(chunk_bytes), 65536):
                    yield chunk_bytes[off : off + 65536]
    finally:
        stop_ev.set()
        session.close()


def _format_ffmpeg_headers(headers: dict[str, str]) -> str:
    merged = {**DEFAULT_HTTP_HEADERS, **(headers or {})}
    lines = []
    for k, v in merged.items():
        if k.lower() in {"range", "accept-encoding"}:
            continue
        clean_v = str(v).replace("\r", "").replace("\n", "")
        lines.append(f"{k}: {clean_v}")
    return "\r\n".join(lines) + "\r\n"


def _find_ffprobe_path() -> str | None:
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        return ffprobe_bin
    ff = find_ffmpeg_path()
    if ff:
        cand = Path(ff).with_name("ffprobe.exe")
        if cand.exists():
            return str(cand)
    return None


def _probe_keyframe_pts(
    target: str,
    start_sec: float,
    headers: dict[str, str] | None = None,
) -> float | None:
    """Return the exact PTS of the preceding video keyframe at start_sec so audio seeks to the exact same instant."""
    ffprobe_bin = _find_ffprobe_path()
    if not ffprobe_bin or start_sec <= 0.0:
        return None
    cmd = [ffprobe_bin, "-v", "error"]
    if headers:
        cmd += ["-headers", _format_ffmpeg_headers(headers)]
    cmd += [
        "-select_streams", "v:0",
        "-read_intervals", f"{start_sec:.3f}%+#1",
        "-show_entries", "packet=pts_time",
        "-of", "csv=p=0",
        target,
    ]
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            creationflags=creation_flags,
        )
        if proc.returncode == 0 and proc.stdout:
            for line in proc.stdout.strip().splitlines():
                val = line.strip().split(",")[0]
                if val and val != "N/A":
                    return float(val)
    except Exception:  # noqa: BLE001
        pass
    return None


def stream_cut_with_ffmpeg(
    job_id: str,
    streams: list[dict[str, Any]],
    media_type: str,
    bitrate: str,
    start_sec: float,
    end_sec: float | None,
    total_duration_sec: float | None,
    dest_path: Path,
    title: str,
    artist: str,
    cover_jpg: Path | None,
    pause_ev: threading.Event,
) -> None:
    """Fast direct HTTP-Range seek + single-pass FFmpeg cut with keyframe-aligned A/V sync."""
    turbo_tokens: list[str] = []
    used_turbo = False
    prepared_inputs: list[tuple[str, dict[str, str] | None]] = []
    for st in streams:
        st_url = st["url"]
        st_headers = st.get("http_headers") or {}
        known_sz = st.get("filesize") or st.get("filesize_approx")
        exact_sz = probe_range_support(st_url, st_headers, known_sz)
        if exact_sz and exact_sz >= 1024 * 1024:
            tok, local_url = register_turbo_stream(st_url, st_headers, exact_sz)
            turbo_tokens.append(tok)
            used_turbo = True
            prepared_inputs.append((local_url, None))
        else:
            prepared_inputs.append((st_url, st_headers))

    # Align seek timestamp to exact preceding video keyframe so separate video & audio streams
    # both start at 0.000s with ZERO MP4 edit-list A/V offset!
    effective_start = start_sec
    if media_type == "mp4" and len(prepared_inputs) >= 2 and start_sec > 0.0:
        kf_pts = _probe_keyframe_pts(prepared_inputs[0][0], start_sec, prepared_inputs[0][1])
        if kf_pts is not None and 0.0 <= (start_sec - kf_pts) <= 15.0:
            effective_start = kf_pts

    clip_dur: float | None = None
    if end_sec is not None:
        clip_dur = max(0.5, end_sec - effective_start)
    elif total_duration_sec and total_duration_sec > effective_start:
        clip_dur = max(0.5, total_duration_sec - effective_start)

    cmd: list[str] = [find_ffmpeg_path() or "ffmpeg", "-y"]
    for in_url, in_headers in prepared_inputs:
        if in_headers is None:
            cmd += [
                "-reconnect", "1",
                "-reconnect_streamed", "1",
                "-reconnect_delay_max", "3",
                "-ss", f"{effective_start:.3f}",
            ]
            if end_sec is not None and clip_dur is not None:
                cmd += ["-t", f"{clip_dur:.3f}"]
            cmd += ["-i", in_url]
        else:
            hdr_str = _format_ffmpeg_headers(in_headers)
            cmd += [
                "-reconnect", "1",
                "-reconnect_streamed", "1",
                "-reconnect_delay_max", "5",
                "-headers", hdr_str,
                "-ss", f"{effective_start:.3f}",
            ]
            if end_sec is not None and clip_dur is not None:
                cmd += ["-t", f"{clip_dur:.3f}"]
            cmd += ["-i", in_url]

    has_cover = (
        media_type == "mp3"
        and cover_jpg is not None
        and cover_jpg.exists()
        and cover_jpg.stat().st_size > 512
    )
    if has_cover:
        cmd += ["-i", str(cover_jpg)]

    if media_type == "mp3":
        cmd += ["-map", "0:a:0"]
        if has_cover:
            cmd += [
                "-map", f"{len(streams)}:v:0",
                "-c:v", "copy",
                "-metadata:s:v", "title=Album cover",
                "-metadata:s:v", "comment=Cover (front)",
            ]
        else:
            cmd += ["-vn"]
        cmd += [
            "-c:a", "libmp3lame",
            "-b:a", f"{bitrate}k",
            "-compression_level", "7",
            "-id3v2_version", "3",
            "-metadata", f"title={title}",
            "-metadata", f"artist={artist}",
        ]
    else:
        if len(streams) >= 2:
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        cmd += [
            "-c", "copy",
            "-avoid_negative_ts", "make_zero",
            "-movflags", "+faststart",
        ]

    cmd += ["-progress", "pipe:1", "-nostats", "-loglevel", "error", str(dest_path)]

    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creation_flags,
    )
    ACTIVE_PROCS[job_id] = proc

    cur_speed = ""
    out_time_us = 0
    total_bytes_written = 0
    prev_bytes = 0
    prev_time = time.monotonic()
    last_ui = 0.0
    turbo_tag = " (tăng tốc đa luồng)" if used_turbo else ""
    label = (
        f"⚡ Đang cắt & chuyển MP3{turbo_tag}..."
        if media_type == "mp3"
        else f"⚡ Đang cắt & tải video{turbo_tag}..."
    )

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if pause_ev.is_set():
                kill_active_proc(job_id)
                dest_path.unlink(missing_ok=True)
                raise _JobPaused()

            line = raw_line.strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            if key == "out_time_us" and val.lstrip("-").isdigit():
                out_time_us = max(0, int(val))
            elif key == "total_size" and val.isdigit():
                total_bytes_written = int(val)
            elif key == "speed":
                cur_speed = val.strip()
            elif key == "progress":
                now = time.monotonic()
                if val != "end" and (now - last_ui < 0.25):
                    continue
                dt = max(0.25, now - prev_time)
                bps = max(0.0, (total_bytes_written - prev_bytes) / dt)
                if now - prev_time >= 1.5:
                    prev_bytes = total_bytes_written
                    prev_time = now
                last_ui = now
                spd_display = ""
                if bps > 1024 and cur_speed and cur_speed != "N/A":
                    spd_display = f"{format_bytes(bps)}/s ({cur_speed})"
                elif bps > 1024:
                    spd_display = f"{format_bytes(bps)}/s"
                elif cur_speed and cur_speed != "N/A":
                    spd_display = cur_speed
                sz_note = f" ({format_bytes(total_bytes_written)})" if total_bytes_written > 0 else ""
                if clip_dur and clip_dur > 0 and out_time_us > 0:
                    pct = round(min(99.5, (out_time_us / (clip_dur * 1_000_000.0)) * 100.0), 1)
                    eta_str = ""
                    if cur_speed.endswith("x"):
                        try:
                            mult = float(cur_speed[:-1])
                            if mult > 0.05:
                                rem_media = max(0.0, clip_dur - (out_time_us / 1_000_000.0))
                                eta_str = format_duration(rem_media / mult)
                        except ValueError:
                            pass
                    update_job(
                        job_id,
                        persist=False,
                        status="downloading",
                        progress=pct,
                        partial_bytes=total_bytes_written,
                        partial_size=format_bytes(total_bytes_written) if total_bytes_written else "",
                        speed=spd_display,
                        eta=eta_str,
                        message=f"{label} {pct:.1f}%{sz_note}",
                    )
                else:
                    update_job(
                        job_id,
                        persist=False,
                        status="downloading",
                        progress=50.0,
                        partial_bytes=total_bytes_written,
                        partial_size=format_bytes(total_bytes_written) if total_bytes_written else "",
                        speed=spd_display,
                        message=f"{label}{sz_note}",
                    )

        stderr_text = proc.stderr.read() if proc.stderr else ""
        ret = proc.wait()
        if pause_ev.is_set():
            dest_path.unlink(missing_ok=True)
            raise _JobPaused()
        if ret != 0 or not dest_path.exists() or dest_path.stat().st_size < 1024:
            dest_path.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg cắt trực tiếp thất bại: {stderr_text.strip()[:300]}")
    finally:
        ACTIVE_PROCS.pop(job_id, None)
        unregister_turbo_streams(turbo_tokens)


def mux_video_audio_fast(
    job_id: str,
    video_path: Path,
    audio_path: Path,
    dest_mp4: Path,
    pause_ev: threading.Event,
) -> None:
    """Lossless fast stream-copy muxing of video + audio into MP4."""
    cmd = [
        find_ffmpeg_path() or "ffmpeg", "-y",
        "-i", str(video_path),
        "-i", str(audio_path),
        "-c", "copy",
        "-movflags", "+faststart",
        "-loglevel", "error",
        str(dest_mp4),
    ]
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creation_flags,
    )
    ACTIVE_PROCS[job_id] = proc
    try:
        while proc.poll() is None:
            if pause_ev.is_set():
                kill_active_proc(job_id)
                dest_mp4.unlink(missing_ok=True)
                raise _JobPaused()
            time.sleep(0.15)
        stderr_text = proc.stderr.read() if proc.stderr else ""
        if proc.returncode != 0 or not dest_mp4.exists():
            dest_mp4.unlink(missing_ok=True)
            raise RuntimeError(f"Ghép video/âm thanh thất bại: {stderr_text.strip()[:300]}")
    finally:
        ACTIVE_PROCS.pop(job_id, None)


def kill_active_proc(job_id: str) -> None:
    proc = ACTIVE_PROCS.pop(job_id, None)
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass


def convert_audio_to_mp3_with_progress(
    job_id: str,
    src_audio: Path,
    dest_mp3: Path,
    bitrate: str,
    duration_sec: float | None,
    title: str,
    artist: str,
    cover_jpg: Path | None,
    pause_ev: threading.Event,
) -> None:
    """Single-pass fast LAME MP3 encode + metadata + optional cover art with live progress."""
    cmd: list[str] = [find_ffmpeg_path() or "ffmpeg", "-y", "-i", str(src_audio)]
    has_cover = cover_jpg is not None and cover_jpg.exists() and cover_jpg.stat().st_size > 512
    if has_cover:
        cmd += ["-i", str(cover_jpg)]

    cmd += ["-map", "0:a:0"]
    if has_cover:
        cmd += [
            "-map", "1:v:0",
            "-c:v", "copy",
            "-metadata:s:v", "title=Album cover",
            "-metadata:s:v", "comment=Cover (front)",
        ]
    else:
        cmd += ["-vn"]

    cmd += [
        "-c:a", "libmp3lame",
        "-b:a", f"{bitrate}k",
        "-compression_level", "7",
        "-id3v2_version", "3",
        "-metadata", f"title={title}",
        "-metadata", f"artist={artist}",
        "-progress", "pipe:1",
        "-nostats",
        "-loglevel", "error",
        str(dest_mp3),
    ]

    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creation_flags,
    )
    ACTIVE_PROCS[job_id] = proc

    cur_speed = ""
    out_time_us = 0
    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if pause_ev.is_set():
                kill_active_proc(job_id)
                dest_mp3.unlink(missing_ok=True)
                raise _JobPaused()

            line = raw_line.strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            if key == "out_time_us" and val.isdigit():
                out_time_us = int(val)
            elif key == "speed":
                cur_speed = val.strip()
            elif key == "progress":
                if duration_sec and duration_sec > 0 and out_time_us > 0:
                    conv_pct = min(99.5, (out_time_us / (duration_sec * 1_000_000.0)) * 100.0)
                    # Map download 0..70% and convert 70..99.5%
                    overall_pct = round(70.0 + (conv_pct * 0.295), 1)
                    spd_note = f" • {cur_speed}" if cur_speed and cur_speed != "N/A" else ""
                    update_job(
                        job_id,
                        persist=False,
                        status="processing",
                        progress=overall_pct,
                        speed=cur_speed if cur_speed != "N/A" else "",
                        eta="",
                        message=f"Bước 2/2: Đang chuyển MP3... {conv_pct:.1f}%{spd_note}",
                    )
                else:
                    spd_note = f" ({cur_speed})" if cur_speed and cur_speed != "N/A" else ""
                    update_job(
                        job_id,
                        persist=False,
                        status="processing",
                        progress=85.0,
                        message=f"Bước 2/2: Đang chuyển sang MP3...{spd_note}",
                    )

        stderr_text = proc.stderr.read() if proc.stderr else ""
        ret = proc.wait()
        if pause_ev.is_set():
            dest_mp3.unlink(missing_ok=True)
            raise _JobPaused()
        if ret != 0 or not dest_mp3.exists():
            dest_mp3.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg chuyển MP3 thất bại: {stderr_text.strip()[:300]}")
    finally:
        ACTIVE_PROCS.pop(job_id, None)


def cleanup_orphaned_partials() -> None:
    with JOBS_LOCK:
        known_ids = set(JOBS.keys())
    for entry in list(PARTIAL_DIR.iterdir()):
        if entry.is_dir() and entry.name not in known_ids:
            shutil.rmtree(entry, ignore_errors=True)


def run_download_job(job_id: str, pause_ev: threading.Event) -> None:
    with JOBS_LOCK:
        job = dict(JOBS.get(job_id) or {})
    if not job or not job.get("url") or not job.get("media_type"):
        return

    if pause_ev.is_set():
        p_bytes = measure_partial_bytes(job_id)
        update_job(
            job_id,
            persist=True,
            status="paused",
            partial_bytes=p_bytes,
            partial_size=format_bytes(p_bytes) if p_bytes > 0 else "",
            message="Đã tạm dừng.",
        )
        PAUSE_EVENTS.pop(job_id, None)
        ACTIVE_THREADS.pop(job_id, None)
        return

    _execute_download_job(job_id, job, pause_ev)


def _execute_download_job(job_id: str, job: dict[str, Any], pause_ev: threading.Event) -> None:
    url: str = job["url"]
    platform: str = job.get("platform") or "youtube"
    media_type: str = job["media_type"]
    quality: str = job.get("quality") or ("320" if media_type == "mp3" else "best")
    start_time_str: str | None = job.get("start_time")
    end_time_str: str | None = job.get("end_time")
    custom_title: str | None = job.get("custom_title")
    subfolder: str | None = job.get("subfolder")
    save_thumb: bool = bool(job.get("save_thumbnail", False))
    embed_thumb: bool = bool(job.get("embed_thumbnail", True))

    partial_dir = get_partial_dir(job_id)
    partial_dir.mkdir(parents=True, exist_ok=True)
    existing_partial = measure_partial_bytes(job_id)

    resume_prefix = (
        f"Đang tải tiếp (đã có sẵn {format_bytes(existing_partial)})..."
        if existing_partial > 0
        else f"Đang kết nối {PLATFORM_LABELS.get(platform, platform)}..."
    )
    update_job(
        job_id,
        persist=True,
        status="downloading",
        error=None,
        message=resume_prefix,
        partial_bytes=existing_partial,
        partial_size=format_bytes(existing_partial) if existing_partial > 0 else "",
    )

    captured_filepath: dict[str, str | None] = {"path": None}
    meta_seen: dict[str, Any] = {
        "title_set": False,
        "duration": None,
        "finished_streams": 0,
        "last_ui_update": 0.0,
    }

    def check_pause() -> None:
        if pause_ev.is_set():
            raise _JobPaused()

    def progress_hook(d: dict[str, Any]) -> None:
        check_pause()
        info_dict = d.get("info_dict") or {}
        if not meta_seen["title_set"] and info_dict.get("title"):
            meta_seen["title_set"] = True
            meta_seen["duration"] = info_dict.get("duration")
            display_title = custom_title or info_dict["title"]
            update_job(
                job_id,
                persist=True,
                title=display_title,
                video_id=info_dict.get("id"),
            )

        status = d.get("status")
        if status == "downloading":
            # Throttle UI updates to ~4 Hz to avoid lock/CPU contention across fragment threads
            now = time.monotonic()
            if now - meta_seen["last_ui_update"] < 0.25:
                return
            meta_seen["last_ui_update"] = now

            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            if total > 0:
                raw_pct = min(100.0, (downloaded / total) * 100.0)
            else:
                frag_idx = d.get("fragment_index") or 0
                frag_cnt = d.get("fragment_count") or 0
                raw_pct = min(99.0, (frag_idx / frag_cnt) * 100.0) if frag_cnt > 0 else 0.0

            if media_type == "mp3":
                display_pct = round(min(raw_pct * 0.70, 70.0), 1)
                step_label = "Bước 1/2: Đang tải âm thanh..."
            else:
                if meta_seen["finished_streams"] == 0:
                    display_pct = round(min(raw_pct * 0.85, 85.0), 1)
                    step_label = "Đang tải video..."
                else:
                    display_pct = round(min(85.0 + raw_pct * 0.12, 97.0), 1)
                    step_label = "Đang tải âm thanh kèm..."

            speed = d.get("speed")
            eta = d.get("eta")
            speed_str = f"{format_bytes(speed)}/s" if speed else "..."
            eta_str = format_duration(eta) if eta is not None else "--:--"
            p_bytes = max(downloaded, existing_partial)
            update_job(
                job_id,
                persist=False,
                status="downloading",
                progress=display_pct,
                downloaded_bytes=downloaded,
                total_bytes=total,
                partial_bytes=p_bytes,
                partial_size=format_bytes(p_bytes),
                speed=speed_str,
                eta=eta_str,
                message=f"{step_label} {raw_pct:.1f}% ({format_bytes(downloaded)}"
                + (f" / {format_bytes(total)})" if total else ")"),
            )
        elif status == "finished":
            meta_seen["finished_streams"] += 1
            if d.get("filename"):
                captured_filepath["path"] = d["filename"]
            update_job(
                job_id,
                persist=True,
                status="processing",
                progress=70.0 if media_type == "mp3" else (85.0 if meta_seen["finished_streams"] == 1 else 98.0),
                speed="",
                eta="",
                message=(
                    "Bước 2/2: Chuẩn bị chuyển đổi sang MP3..."
                    if media_type == "mp3"
                    else (
                        "Đã tải xong luồng video, đang chuẩn bị luồng âm thanh..."
                        if meta_seen["finished_streams"] == 1
                        else "Đang ghép video & âm thanh (stream copy)..."
                    )
                ),
            )

    def postprocessor_hook(d: dict[str, Any]) -> None:
        if d.get("status") == "finished":
            info = d.get("info_dict") or {}
            fp = info.get("filepath")
            if fp:
                captured_filepath["path"] = fp

    start_sec = parse_timestamp(start_time_str) if start_time_str else None
    end_sec = parse_timestamp(end_time_str) if end_time_str else None

    quality_label = (
        f"{quality}p"
        if media_type == "mp4" and quality != "best"
        else ("best" if media_type == "mp4" else f"{quality}kbps")
    )
    trim_tag = ""
    if start_sec is not None or end_sec is not None:
        s_tag = format_timestamp_tag(start_sec or 0.0)
        e_tag = format_timestamp_tag(end_sec) if end_sec is not None else "end"
        trim_tag = f" [{s_tag}-{e_tag}]"

    # Direct GIF platform download (Tenor / GIPHY / .gif) -> downloads/gif/
    if platform == "gif":
        try:
            gmeta = resolve_gif_post(url)
            gtitle = custom_title or gmeta["title"]
            update_job(job_id, persist=True, title=gtitle, category="gif", message="Đang tải ảnh động GIF...")
            resp = requests.get(gmeta["gif_url"], headers=DEFAULT_HTTP_HEADERS, stream=True, timeout=25)
            resp.raise_for_status()
            gif_dest = unique_dest_path(GIF_DIR, f"{sanitize_filename(gtitle, 90)}.gif")
            tot = int(resp.headers.get("Content-Length") or 0)
            dl = 0
            with gif_dest.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if pause_ev.is_set():
                        fh.close()
                        gif_dest.unlink(missing_ok=True)
                        raise _JobPaused()
                    if chunk:
                        fh.write(chunk)
                        dl += len(chunk)
                        if tot > 0:
                            update_job(
                                job_id,
                                persist=False,
                                status="downloading",
                                progress=round(min(99.0, dl / tot * 100.0), 1),
                                message=f"Đang tải GIF... ({format_bytes(dl)} / {format_bytes(tot)})",
                            )
            shutil.rmtree(partial_dir, ignore_errors=True)
            gif_size_str = format_bytes(gif_dest.stat().st_size)
            record_download_history(
                url=url,
                platform=platform,
                media_type="mp4",
                category="gif",
                filename=gif_dest.name,
                title=job.get("title") or gif_dest.stem,
                file_size=gif_size_str,
                video_id=job.get("video_id"),
                is_trim=False,
            )
            update_job(
                job_id,
                persist=True,
                status="done",
                progress=100.0,
                speed="",
                eta="00:00",
                category="gif",
                filename=gif_dest.name,
                file_size=gif_size_str,
                partial_bytes=0,
                partial_size="",
                message="Hoàn tất — đã lưu vào thư mục downloads/gif/",
            )
        except _JobPaused:
            update_job(job_id, persist=True, status="paused", message="Đã tạm dừng tải GIF.")
        except Exception as exc:  # noqa: BLE001
            update_job(job_id, persist=True, status="error", message="Tải GIF thất bại", error=str(exc))
        finally:
            PAUSE_EVENTS.pop(job_id, None)
            ACTIVE_THREADS.pop(job_id, None)
        return

    # Resolve Threads URL into direct stream + metadata if needed
    download_target_url = url
    threads_meta: dict[str, Any] | None = None
    if platform == "threads":
        try:
            threads_meta = resolve_threads_post(url)
            if not threads_meta.get("video_url"):
                raise ValueError(
                    "Bài viết Threads này không có video công khai (chỉ có ảnh/văn bản hoặc tài khoản riêng tư). "
                    "Bạn có thể dùng nút 'Tải Thumbnail' để lưu ảnh."
                )
            download_target_url = threads_meta["video_url"]
            update_job(job_id, persist=True, title=threads_meta["title"], video_id=threads_meta["id"])
        except Exception as exc:  # noqa: BLE001
            update_job(
                job_id,
                persist=True,
                status="error",
                message="Không lấy được video từ Threads",
                error=str(exc),
            )
            PAUSE_EVENTS.pop(job_id, None)
            ACTIVE_THREADS.pop(job_id, None)
            return

    if custom_title:
        clean_custom = sanitize_filename(custom_title, 90)
        outtmpl = str(partial_dir / f"{clean_custom} [%(id)s] ({quality_label}){trim_tag}.%(ext)s")
    elif threads_meta:
        clean_title = sanitize_filename(threads_meta["title"], 90)
        tid = sanitize_filename(str(threads_meta["id"]), 24)
        outtmpl = str(partial_dir / f"{clean_title} [{tid}] ({quality_label}){trim_tag}.%(ext)s")
    else:
        outtmpl = str(partial_dir / f"%(title).95B [%(id)s] ({quality_label}){trim_tag}.%(ext)s")

    ydl_opts: dict[str, Any] = {
        "outtmpl": outtmpl,
        "paths": {"home": str(partial_dir), "temp": str(partial_dir)},
        "ffmpeg_location": find_ffmpeg_path() or "ffmpeg",
        "noplaylist": True,
        "playlist_items": "1",
        "quiet": True,
        "no_warnings": True,
        "windowsfilenames": True,
        "http_headers": DEFAULT_HTTP_HEADERS,
        "concurrent_fragment_downloads": 6,
        "http_chunk_size": 10 * 1024 * 1024,
        # Crash & network-drop resilience settings
        "continuedl": True,
        "nopart": False,
        "overwrites": False,
        "retries": 15,
        "fragment_retries": 20,
        "file_access_retries": 5,
        "socket_timeout": 30,
        "retry_sleep_functions": {
            "http": lambda n: min(2**n, 30),
            "fragment": lambda n: min(2**n, 30),
            "file_access": lambda n: min(n, 5),
        },
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
    }
    apply_cookie_opts(ydl_opts)

    if start_sec is not None or end_sec is not None:
        rng_start = start_sec if start_sec is not None else 0.0
        rng_end = end_sec if end_sec is not None else float("inf")
        ydl_opts["download_ranges"] = download_range_func(None, [(rng_start, rng_end)])
        # Only force keyframe re-encoding for video cuts; audio cuts are much faster without it
        ydl_opts["force_keyframes_at_cuts"] = media_type == "mp4"

    bitrate = quality if quality in ALLOWED_AUDIO_QUALITIES else "320"
    if media_type == "mp3":
        # Download audio only; we run a single fast FFmpeg pass with live progress afterward
        ydl_opts["format"] = "bestaudio/best"
    else:
        if quality == "best":
            # Prefer hardware-decoded VP9/H.264 before heavy software AV1 so 2K/4K60 plays silky-smooth in sync
            ydl_opts["format"] = (
                "bestvideo[vcodec!^=av01]+bestaudio[ext=m4a]/"
                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
                "bestvideo+bestaudio/best[ext=mp4]/best"
            )
        else:
            h = int(quality)
            if h <= 1080:
                ydl_opts["format"] = (
                    f"bestvideo[height<={h}][vcodec^=avc1]+bestaudio[ext=m4a]/"
                    f"bestvideo[height<={h}][vcodec!^=av01]+bestaudio[ext=m4a]/"
                    f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
                    f"bestvideo[height<={h}]+bestaudio/"
                    f"best[height<={h}][ext=mp4]/best[height<={h}]/best[ext=mp4]/best"
                )
            else:
                ydl_opts["format"] = (
                    f"bestvideo[height<={h}][vcodec!^=av01]+bestaudio[ext=m4a]/"
                    f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
                    f"bestvideo[height<={h}]+bestaudio/"
                    f"best[height<={h}][ext=mp4]/best[height<={h}]/best[ext=mp4]/best"
                )
        ydl_opts["merge_output_format"] = "mp4"

    try:
        check_pause()
        raw_downloaded: Path | None = None
        title = job.get("title") or "Untitled"
        artist = PLATFORM_LABELS.get(platform, "")
        video_id = job.get("video_id")
        thumb_url: str | None = None
        duration_sec: float | None = None
        final_stem: str | None = None

        # Resolve metadata + stream URLs (cached 3 min so multi-chapter batch cuts start instantly!)
        def get_probed_info() -> tuple[dict[str, Any], str]:
            cache_key = (download_target_url, media_type, quality)
            now_t = time.monotonic()
            with PROBE_CACHE_LOCK:
                cached = PROBE_CACHE.get(cache_key)
                if cached and (now_t - cached[0]) < 180.0:
                    return cached[1], cached[2]
            with yt_dlp.YoutubeDL({**ydl_opts, "skip_download": True}) as probe_ydl:
                raw_probe = probe_ydl.extract_info(download_target_url, download=False)
                probed = extract_first_entry(raw_probe)
                base_stem = Path(probe_ydl.prepare_filename(probed)).stem
            with PROBE_CACHE_LOCK:
                if len(PROBE_CACHE) > 40:
                    PROBE_CACHE.clear()
                PROBE_CACHE[cache_key] = (now_t, probed, base_stem)
            return probed, base_stem

        # Fast path 1: Direct HTTP-Range seek + single-pass FFmpeg cut for chapters / timestamps!
        used_direct_cut = False
        used_parallel = False
        already_converted_mp3 = False
        saved_thumb_name: str | None = None

        if start_sec is not None or end_sec is not None:
            try:
                info, probed_stem = get_probed_info()
                title = custom_title or (threads_meta["title"] if threads_meta else None) or info.get("title") or "Untitled"
                artist = info.get("uploader") or info.get("channel") or info.get("creator") or PLATFORM_LABELS.get(platform, "")
                video_id = (threads_meta["id"] if threads_meta else None) or info.get("id")
                thumb_url = (threads_meta["thumbnail"] if threads_meta else None) or info.get("thumbnail")
                duration_sec = info.get("duration")
                update_job(job_id, persist=True, title=title, video_id=video_id)

                if custom_title:
                    vid_tag = f" [{sanitize_filename(str(video_id), 20)}]" if video_id else ""
                    final_stem = f"{sanitize_filename(custom_title, 90)}{vid_tag} ({quality_label}){trim_tag}"
                else:
                    final_stem = probed_stem

                req_fmts = info.get("requested_formats")
                streams: list[dict[str, Any]] = list(req_fmts) if req_fmts else [info]
                direct_ok = all(
                    st.get("url") and (st.get("protocol") or "").lower() in {"http", "https"}
                    for st in streams
                )
                if direct_ok and streams:
                    temp_cover_path: Path | None = None
                    if (save_thumb or (media_type == "mp3" and embed_thumb)) and thumb_url:
                        saved_thumb_file = download_thumbnail_image(thumb_url, title, video_id, platform=platform)
                        if saved_thumb_file and saved_thumb_file.exists():
                            if save_thumb:
                                saved_thumb_name = saved_thumb_file.name
                            if media_type == "mp3" and embed_thumb:
                                temp_cover_path = saved_thumb_file
                                if not save_thumb:
                                    local_cover = partial_dir / "_cover.jpg"
                                    shutil.move(str(saved_thumb_file), str(local_cover))
                                    temp_cover_path = local_cover

                    out_ext = ".mp3" if media_type == "mp3" else ".mp4"
                    cut_dest = partial_dir / f"{final_stem}{out_ext}"
                    stream_cut_with_ffmpeg(
                        job_id=job_id,
                        streams=streams,
                        media_type=media_type,
                        bitrate=bitrate,
                        start_sec=start_sec or 0.0,
                        end_sec=end_sec,
                        total_duration_sec=float(duration_sec) if duration_sec else None,
                        dest_path=cut_dest,
                        title=title,
                        artist=artist,
                        cover_jpg=temp_cover_path,
                        pause_ev=pause_ev,
                    )
                    raw_downloaded = cut_dest
                    used_direct_cut = True
                    already_converted_mp3 = media_type == "mp3"
            except (_JobPaused, yt_dlp.utils.DownloadError):
                raise
            except Exception:  # noqa: BLE001
                used_direct_cut = False

        # Fast path 2: 8-connection parallel HTTP Range accelerator for full direct streams
        if not used_direct_cut and start_sec is None and end_sec is None:
            try:
                info, probed_stem = get_probed_info()
                title = custom_title or (threads_meta["title"] if threads_meta else None) or info.get("title") or "Untitled"
                artist = info.get("uploader") or info.get("channel") or info.get("creator") or PLATFORM_LABELS.get(platform, "")
                video_id = (threads_meta["id"] if threads_meta else None) or info.get("id")
                thumb_url = (threads_meta["thumbnail"] if threads_meta else None) or info.get("thumbnail")
                duration_sec = info.get("duration")
                update_job(job_id, persist=True, title=title, video_id=video_id)
                final_stem = probed_stem

                req_fmts = info.get("requested_formats")
                streams_full: list[dict[str, Any]] = list(req_fmts) if req_fmts else [info]
                direct_streams: list[tuple[dict[str, Any], int]] = []
                can_accelerate = True
                for st in streams_full:
                    st_url = st.get("url")
                    proto = (st.get("protocol") or "").lower()
                    if not st_url or proto not in {"http", "https"}:
                        can_accelerate = False
                        break
                    st_headers = st.get("http_headers") or info.get("http_headers") or {}
                    known_sz = st.get("filesize") or st.get("filesize_approx")
                    exact_sz = probe_range_support(st_url, st_headers, known_sz)
                    if not exact_sz or exact_sz < 2 * 1024 * 1024:
                        can_accelerate = False
                        break
                    direct_streams.append((st, exact_sz))

                if can_accelerate and direct_streams:
                    stream_paths: list[Path] = []
                    n_streams = len(direct_streams)
                    for s_idx, (st, exact_sz) in enumerate(direct_streams):
                        check_pause()
                        st_ext = st.get("ext") or ("m4a" if media_type == "mp3" else "mp4")
                        st_fid = sanitize_filename(str(st.get("format_id") or s_idx), 16)
                        st_dest = partial_dir / f"stream_{s_idx}_{st_fid}.{st_ext}"
                        st_headers = st.get("http_headers") or info.get("http_headers") or {}

                        def make_cb(idx_s: int, total_s: int) -> Callable[[int, int, float, float | None], None]:
                            def _cb(dl_b: int, tot_b: int, spd: float, eta_s: float | None) -> None:
                                raw_p = (dl_b / tot_b * 100.0) if tot_b > 0 else 0.0
                                if media_type == "mp3":
                                    disp_p = round(min(raw_p * 0.70, 70.0), 1)
                                    lbl = "⚡ Bước 1/2: Đang tải âm thanh (8 luồng)..."
                                elif total_s > 1:
                                    if idx_s == 0:
                                        disp_p = round(min(raw_p * 0.85, 85.0), 1)
                                        lbl = "⚡ Đang tải video (8 luồng)..."
                                    else:
                                        disp_p = round(min(85.0 + raw_p * 0.11, 96.0), 1)
                                        lbl = "⚡ Đang tải âm thanh kèm (8 luồng)..."
                                else:
                                    disp_p = round(min(raw_p * 0.96, 96.0), 1)
                                    lbl = "⚡ Đang tải video (8 luồng)..."
                                update_job(
                                    job_id,
                                    persist=False,
                                    status="downloading",
                                    progress=disp_p,
                                    downloaded_bytes=dl_b,
                                    total_bytes=tot_b,
                                    partial_bytes=dl_b,
                                    partial_size=format_bytes(dl_b),
                                    speed=f"{format_bytes(spd)}/s" if spd > 0 else "...",
                                    eta=format_duration(eta_s) if eta_s is not None else "--:--",
                                    message=f"{lbl} {raw_p:.1f}% ({format_bytes(dl_b)} / {format_bytes(tot_b)})",
                                )
                            return _cb

                        downloaded_st = parallel_range_download(
                            stream_url=st["url"],
                            headers=st_headers,
                            dest_path=st_dest,
                            total_size=exact_sz,
                            pause_ev=pause_ev,
                            on_progress=make_cb(s_idx, n_streams),
                            num_workers=8,
                            chunk_size=4 * 1024 * 1024,
                        )
                        stream_paths.append(downloaded_st)

                    if media_type == "mp4" and len(stream_paths) == 2:
                        update_job(
                            job_id,
                            persist=True,
                            status="processing",
                            progress=97.0,
                            speed="",
                            eta="",
                            message="Đang ghép video & âm thanh bằng FFmpeg (stream copy)...",
                        )
                        muxed = partial_dir / f"{final_stem}.mp4"
                        mux_video_audio_fast(job_id, stream_paths[0], stream_paths[1], muxed, pause_ev)
                        raw_downloaded = muxed
                    else:
                        if media_type == "mp4":
                            target_single = partial_dir / f"{final_stem}.mp4"
                            if stream_paths[0] != target_single:
                                shutil.move(str(stream_paths[0]), str(target_single))
                            raw_downloaded = target_single
                        else:
                            raw_downloaded = stream_paths[0]
                    used_parallel = True
            except (_JobPaused, yt_dlp.utils.DownloadError):
                raise
            except _RangeNotSupported:
                used_parallel = False
            except Exception:  # noqa: BLE001
                used_parallel = False

        if not used_direct_cut and not used_parallel:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                raw_info = ydl.extract_info(download_target_url, download=True)
                info = extract_first_entry(raw_info)
                title = custom_title or (threads_meta["title"] if threads_meta else None) or info.get("title") or "Untitled"
                artist = info.get("uploader") or info.get("channel") or info.get("creator") or PLATFORM_LABELS.get(platform, "")
                video_id = (threads_meta["id"] if threads_meta else None) or info.get("id")
                thumb_url = (threads_meta["thumbnail"] if threads_meta else None) or info.get("thumbnail")
                duration_sec = info.get("duration") or meta_seen.get("duration")
                if start_sec is not None and end_sec is not None:
                    duration_sec = max(1.0, end_sec - start_sec)
                update_job(job_id, persist=True, title=title, video_id=video_id)

                req_downloads = info.get("requested_downloads") or []
                if req_downloads and req_downloads[0].get("filepath"):
                    candidate = Path(req_downloads[0]["filepath"])
                    if candidate.exists():
                        raw_downloaded = candidate

                if raw_downloaded is None and captured_filepath["path"]:
                    candidate = Path(captured_filepath["path"])
                    if candidate.exists():
                        raw_downloaded = candidate

                if raw_downloaded is None:
                    prepared = Path(ydl.prepare_filename(info))
                    if prepared.exists():
                        raw_downloaded = prepared
                    elif media_type == "mp4" and prepared.with_suffix(".mp4").exists():
                        raw_downloaded = prepared.with_suffix(".mp4")

                if raw_downloaded is None:
                    candidates = [
                        p
                        for p in partial_dir.iterdir()
                        if p.is_file() and not p.name.endswith(".part") and p.suffix.lower() not in {".jpg", ".webp", ".png", ".json"}
                    ]
                    if candidates:
                        candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
                        raw_downloaded = candidates[0]

                if raw_downloaded is not None:
                    final_stem = raw_downloaded.stem

        if raw_downloaded is None or not raw_downloaded.exists():
            raise RuntimeError("Không tìm thấy file đầu ra sau khi tải xong.")

        temp_cover_path = None
        if not used_direct_cut and (save_thumb or (media_type == "mp3" and embed_thumb)) and thumb_url:
            saved_thumb_file = download_thumbnail_image(thumb_url, title, video_id, platform=platform)
            if saved_thumb_file and saved_thumb_file.exists():
                if save_thumb:
                    saved_thumb_name = saved_thumb_file.name
                if media_type == "mp3" and embed_thumb:
                    temp_cover_path = saved_thumb_file
                    if not save_thumb:
                        local_cover = partial_dir / "_cover.jpg"
                        shutil.move(str(saved_thumb_file), str(local_cover))
                        temp_cover_path = local_cover

        out_stem = final_stem or raw_downloaded.stem
        if media_type == "mp3" and not already_converted_mp3:
            check_pause()
            if raw_downloaded.suffix.lower() == ".mp3" and not temp_cover_path:
                final_source = raw_downloaded
            else:
                mp3_out = partial_dir / f"{out_stem}.mp3"
                if mp3_out == raw_downloaded:
                    mp3_out = partial_dir / f"{out_stem}_converted.mp3"
                convert_audio_to_mp3_with_progress(
                    job_id=job_id,
                    src_audio=raw_downloaded,
                    dest_mp3=mp3_out,
                    bitrate=bitrate,
                    duration_sec=float(duration_sec) if duration_sec else None,
                    title=title,
                    artist=artist,
                    cover_jpg=temp_cover_path,
                    pause_ev=pause_ev,
                )
                final_source = mp3_out
        else:
            final_source = raw_downloaded

        target_category = "mp3" if media_type == "mp3" else "video"
        target_dir = CATEGORY_DIRS[target_category]
        clean_sub = sanitize_filename(subfolder, 70) if subfolder and subfolder.strip() else ""
        if clean_sub:
            target_dir = target_dir / clean_sub
            target_dir.mkdir(parents=True, exist_ok=True)
        final_name = f"{out_stem}.mp3" if media_type == "mp3" else final_source.name
        final_dest = unique_dest_path(target_dir, final_name)
        shutil.move(str(final_source), str(final_dest))

        saved_sub_names: list[str] = []
        sub_lang = job.get("subtitle_lang")
        if sub_lang and str(sub_lang).strip() and platform in {"youtube", "facebook", "twitter", "tiktok"}:
            try:
                subs = download_subtitles_for_url(url, str(sub_lang), title_override=title)
                saved_sub_names = [p.name for p in subs]
            except Exception:  # noqa: BLE001
                pass

        shutil.rmtree(partial_dir, ignore_errors=True)

        rel_saved = final_dest.relative_to(CATEGORY_DIRS[target_category]).as_posix()
        folder_label = f"downloads/{target_category}/{clean_sub}" if clean_sub else f"downloads/{target_category}"
        file_size = format_bytes(final_dest.stat().st_size)
        sub_note = f" • kèm {len(saved_sub_names)} phụ đề" if saved_sub_names else ""
        record_download_history(
            url=url,
            platform=platform,
            media_type=media_type,
            category=target_category,
            filename=rel_saved,
            title=title,
            file_size=file_size,
            video_id=str(video_id) if video_id else None,
            is_trim=bool(start_sec is not None or end_sec is not None),
        )
        update_job(
            job_id,
            persist=True,
            status="done",
            progress=100.0,
            speed="",
            eta="00:00",
            category=target_category,
            filename=rel_saved,
            file_size=file_size,
            partial_bytes=0,
            partial_size="",
            thumbnail_filename=saved_thumb_name,
            message=f"Hoàn tất — đã lưu vào {folder_label}/{sub_note}",
        )
    except _JobPaused:
        p_bytes = measure_partial_bytes(job_id)
        update_job(
            job_id,
            persist=True,
            status="paused",
            speed="",
            eta="",
            partial_bytes=p_bytes,
            partial_size=format_bytes(p_bytes) if p_bytes > 0 else "",
            message=f"Đã tạm dừng (giữ {format_bytes(p_bytes)} dữ liệu tạm). Bấm Tiếp tục để tải tiếp.",
        )
    except yt_dlp.utils.DownloadError as exc:
        clean_err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip()
        p_bytes = measure_partial_bytes(job_id)
        has_partial = p_bytes > 0
        update_job(
            job_id,
            persist=True,
            status="interrupted" if has_partial else "error",
            speed="",
            eta="",
            partial_bytes=p_bytes,
            partial_size=format_bytes(p_bytes) if has_partial else "",
            message=(
                f"Mất kết nối / bị ngắt (đã giữ {format_bytes(p_bytes)}). Bấm Tiếp tục để tải tiếp!"
                if has_partial
                else "Tải thất bại (hãy đảm bảo bài viết ở chế độ công khai)"
            ),
            error=clean_err,
        )
    except Exception as exc:  # noqa: BLE001
        p_bytes = measure_partial_bytes(job_id)
        update_job(
            job_id,
            persist=True,
            status="interrupted" if p_bytes > 0 else "error",
            speed="",
            eta="",
            partial_bytes=p_bytes,
            partial_size=format_bytes(p_bytes) if p_bytes > 0 else "",
            message="Có lỗi xảy ra — bấm Tiếp tục để thử lại",
            error=str(exc),
        )
    finally:
        PAUSE_EVENTS.pop(job_id, None)
        ACTIVE_THREADS.pop(job_id, None)


def get_lan_ip() -> str:
    """Detect the PC's primary local Wi-Fi/LAN IPv4 address for phone QR transfers."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def make_qr_data_uri(target_url: str) -> str:
    qr = segno.make(target_url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=6, border=2, dark="#0d1017", light="#ffffff")
    import base64

    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def download_subtitles_for_url(url: str, lang_csv: str, title_override: str | None = None) -> list[Path]:
    """Download uploader or auto-generated subtitles as .srt into downloads/subtitles/."""
    langs = [x.strip() for x in lang_csv.split(",") if x.strip()]
    if not langs:
        langs = ["vi", "en"]
    tmp_dir = PARTIAL_DIR / f"sub_{uuid.uuid4().hex[:8]}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    try:
        stem_tmpl = sanitize_filename(title_override, 85) if title_override else "%(title).85B [%(id)s]"
        opts: dict[str, Any] = {
            "outtmpl": str(tmp_dir / f"{stem_tmpl}.%(ext)s"),
            "noplaylist": True,
            "playlist_items": "1",
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": langs,
            "subtitlesformat": "srt/vtt/best",
            "quiet": True,
            "no_warnings": True,
            "windowsfilenames": True,
            "http_headers": DEFAULT_HTTP_HEADERS,
            "ffmpeg_location": find_ffmpeg_path() or "ffmpeg",
            "postprocessors": [{"key": "FFmpegSubtitlesConvertor", "format": "srt"}],
        }
        apply_cookie_opts(opts)
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=True)

        for f in tmp_dir.iterdir():
            if f.is_file() and f.suffix.lower() in {".srt", ".vtt"}:
                dest = unique_dest_path(SUBTITLE_DIR, f.name)
                shutil.move(str(f), str(dest))
                saved.append(dest)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return saved


def find_ffmpeg_path() -> str | None:
    for candidate in (BIN_DIR / "ffmpeg.exe", APP_DIR / "ffmpeg.exe"):
        if candidate.exists() and candidate.is_file():
            return str(candidate)
    return shutil.which("ffmpeg")


def _update_ffmpeg_setup(**kwargs: Any) -> None:
    with FFMPEG_SETUP_LOCK:
        FFMPEG_SETUP.update(kwargs)


def _run_ffmpeg_auto_install() -> None:
    if find_ffmpeg_path():
        _update_ffmpeg_setup(status="ready", progress=100.0, message="FFmpeg sẵn sàng", error=None)
        return

    zip_dest = BIN_DIR / "ffmpeg_setup.zip"
    last_error = ""
    downloaded_ok = False

    for mirror_idx, mirror_url in enumerate(FFMPEG_DOWNLOAD_MIRRORS, start=1):
        _update_ffmpeg_setup(
            status="downloading",
            progress=0.0,
            message=f"Đang kết nối máy chủ tải FFmpeg (nguồn {mirror_idx}/{len(FFMPEG_DOWNLOAD_MIRRORS)})...",
            error=None,
        )
        try:
            # Resolve final redirected URL first so Range probes hit the actual file CDN
            with requests.get(mirror_url, headers=DEFAULT_HTTP_HEADERS, stream=True, timeout=(15, 30), allow_redirects=True) as probe:
                probe.raise_for_status()
                final_url = probe.url
                cl = int(probe.headers.get("Content-Length") or 0)

            exact_sz = probe_range_support(final_url, {}, cl) if cl > 0 else None
            if exact_sz and exact_sz >= 5 * 1024 * 1024:
                def on_prog(dl_b: int, tot_b: int, spd: float, _eta: float | None) -> None:
                    pct = round(min(92.0, (dl_b / tot_b) * 92.0), 1) if tot_b > 0 else 0.0
                    spd_txt = f" • {format_bytes(spd)}/s" if spd > 0 else ""
                    _update_ffmpeg_setup(
                        status="downloading",
                        progress=pct,
                        message=f"Đang tự động tải FFmpeg ({format_bytes(dl_b)} / {format_bytes(tot_b)}){spd_txt}",
                    )

                parallel_range_download(
                    stream_url=final_url,
                    headers={},
                    dest_path=zip_dest,
                    total_size=exact_sz,
                    pause_ev=threading.Event(),
                    on_progress=on_prog,
                    num_workers=8,
                    chunk_size=4 * 1024 * 1024,
                )
            else:
                with requests.get(final_url, headers=DEFAULT_HTTP_HEADERS, stream=True, timeout=(15, 30)) as resp:
                    resp.raise_for_status()
                    tot = int(resp.headers.get("Content-Length") or 0)
                    dl = 0
                    last_t = 0.0
                    with zip_dest.open("wb") as fh:
                        for chunk in resp.iter_content(chunk_size=131072):
                            if not chunk:
                                continue
                            fh.write(chunk)
                            dl += len(chunk)
                            now = time.monotonic()
                            if now - last_t >= 0.25:
                                last_t = now
                                pct = round(min(92.0, (dl / tot) * 92.0), 1) if tot > 0 else 45.0
                                _update_ffmpeg_setup(
                                    status="downloading",
                                    progress=pct,
                                    message=f"Đang tự động tải FFmpeg ({format_bytes(dl)}"
                                    + (f" / {format_bytes(tot)})" if tot else ")"),
                                )

            if zip_dest.exists() and zip_dest.stat().st_size > 10 * 1024 * 1024:
                downloaded_ok = True
                break
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
            zip_dest.unlink(missing_ok=True)
            zip_dest.with_suffix(".zip.part").unlink(missing_ok=True)
            zip_dest.with_suffix(".zip.chunks.json").unlink(missing_ok=True)

    if not downloaded_ok:
        _update_ffmpeg_setup(
            status="error",
            progress=0.0,
            message="Không thể tự động tải FFmpeg. Vui lòng kiểm tra kết nối mạng và thử lại.",
            error=last_error,
        )
        return

    try:
        _update_ffmpeg_setup(
            status="extracting",
            progress=95.0,
            message="Đang giải nén ffmpeg.exe vào thư mục bin/...",
        )
        extracted_ffmpeg = False
        with zipfile.ZipFile(zip_dest, "r") as zf:
            for member in zf.namelist():
                base_lower = Path(member).name.lower()
                if base_lower in {"ffmpeg.exe", "ffprobe.exe"}:
                    target_exe = BIN_DIR / base_lower
                    with zf.open(member) as src_f, target_exe.open("wb") as dst_f:
                        shutil.copyfileobj(src_f, dst_f)
                    if base_lower == "ffmpeg.exe":
                        extracted_ffmpeg = True

        if not extracted_ffmpeg or not (BIN_DIR / "ffmpeg.exe").exists():
            raise RuntimeError("Không tìm thấy ffmpeg.exe bên trong gói tải về.")

        os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")
        _update_ffmpeg_setup(
            status="ready",
            progress=100.0,
            message="Đã tự động cài xong FFmpeg! Ứng dụng sẵn sàng sử dụng.",
            error=None,
        )
    except Exception as exc:  # noqa: BLE001
        _update_ffmpeg_setup(
            status="error",
            progress=0.0,
            message="Giải nén FFmpeg thất bại.",
            error=str(exc),
        )
    finally:
        zip_dest.unlink(missing_ok=True)
        zip_dest.with_suffix(".zip.part").unlink(missing_ok=True)
        zip_dest.with_suffix(".zip.chunks.json").unlink(missing_ok=True)


def ensure_ffmpeg_async(force_retry: bool = False) -> dict[str, Any]:
    if find_ffmpeg_path():
        _update_ffmpeg_setup(status="ready", progress=100.0, message="FFmpeg sẵn sàng", error=None)
        with FFMPEG_SETUP_LOCK:
            return dict(FFMPEG_SETUP)

    with FFMPEG_SETUP_LOCK:
        cur = FFMPEG_SETUP.get("status")
        if cur in {"downloading", "extracting"}:
            return dict(FFMPEG_SETUP)
        if cur == "error" and not force_retry:
            return dict(FFMPEG_SETUP)
        FFMPEG_SETUP.update(
            status="downloading",
            progress=0.0,
            message="Lần đầu chạy trên máy mới: Đang chuẩn bị tải FFmpeg tự động...",
            error=None,
        )

    threading.Thread(target=_run_ffmpeg_auto_install, daemon=True).start()
    with FFMPEG_SETUP_LOCK:
        return dict(FFMPEG_SETUP)


def require_ffmpeg_or_raise() -> None:
    if find_ffmpeg_path():
        return
    with FFMPEG_SETUP_LOCK:
        st = dict(FFMPEG_SETUP)
    if st.get("status") in {"downloading", "extracting"}:
        raise HTTPException(
            status_code=503,
            detail=f"Đang tự động cài đặt FFmpeg lần đầu ({st.get('progress', 0):.0f}%). Vui lòng đợi vài giây rồi thử lại!",
        )
    ensure_ffmpeg_async(force_retry=True)
    raise HTTPException(
        status_code=503,
        detail="Máy chưa có FFmpeg — ứng dụng vừa bắt đầu tự động tải FFmpeg, vui lòng đợi hoàn tất rồi thử lại!",
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    migrate_legacy_downloads()
    load_settings()
    ensure_ffmpeg_async(force_retry=False)
    interrupted_ids = load_persisted_jobs_and_recover()
    cleanup_orphaned_partials()
    with SETTINGS_LOCK:
        auto_resume = bool(SETTINGS.get("auto_resume_on_start", True))
    if auto_resume and interrupted_ids and find_ffmpeg_path():
        for jid in interrupted_ids:
            spawn_job_worker(jid)
    start_internet_tunnel_async(auto_download=False)
    try:
        yield
    finally:
        stop_internet_tunnel()


class NoCacheApiMiddleware:
    def __init__(self, asgi_app: Any) -> None:
        self.asgi_app = asgi_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.asgi_app(scope, receive, send)
            return

        path = scope.get("path", "")
        client = scope.get("client")
        client_host = client[0] if client else ""
        raw_hdrs = {k.lower(): v for k, v in (scope.get("headers") or [])}
        req_host = raw_hdrs.get(b"host", b"").decode("latin-1", errors="ignore").split(":")[0].lower()
        has_proxy_hdr = (
            b"cf-connecting-ip" in raw_hdrs
            or b"cf-ray" in raw_hdrs
            or b"x-forwarded-for" in raw_hdrs
        )
        is_local = (
            client_host in {"127.0.0.1", "::1", "localhost"}
            and req_host in {"127.0.0.1", "localhost", ""}
            and not has_proxy_hdr
        )

        # Lock all control APIs & main desktop UI strictly to localhost; only token-gated /lan/* is exposed!
        if not is_local and not path.startswith("/lan/"):
            resp = Response(status_code=403, content="Local access only.")
            await resp(scope, receive, send)
            return

        if not path.startswith("/api/"):
            await self.asgi_app(scope, receive, send)
            return

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.append((b"cache-control", b"no-store, no-cache, must-revalidate, max-age=0"))
                headers.append((b"pragma", b"no-cache"))
                message = {**message, "headers": headers}
            await send(message)

        await self.asgi_app(scope, receive, send_with_headers)


app = FastAPI(title="Social Media Studio", version="3.2.0", lifespan=lifespan)
app.add_middleware(NoCacheApiMiddleware)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.api_route("/internal/turbo/{token}", methods=["GET", "HEAD"])
def turbo_stream_proxy(token: str, request: Request):
    with TURBO_STREAMS_LOCK:
        entry = TURBO_STREAMS.get(token)
    if not entry:
        raise HTTPException(status_code=404, detail="Stream token expired.")

    total_size: int = entry["size"]
    range_hdr = request.headers.get("range")
    start = 0
    end = total_size - 1
    status_code = 200

    if range_hdr:
        m = re.match(r"bytes=(\d*)-(\d*)", range_hdr.strip(), flags=re.IGNORECASE)
        if m:
            s_str, e_str = m.group(1), m.group(2)
            if s_str:
                start = int(s_str)
                end = int(e_str) if e_str else total_size - 1
            elif e_str:
                suffix_len = int(e_str)
                start = max(0, total_size - suffix_len)
                end = total_size - 1
            end = min(end, total_size - 1)
            if start >= total_size or start > end:
                return Response(
                    status_code=416,
                    headers={"Content-Range": f"bytes */{total_size}"},
                )
            status_code = 206

    content_len = end - start + 1
    resp_headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_len),
        "Cache-Control": "no-store",
    }
    if status_code == 206:
        resp_headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"

    if request.method == "HEAD":
        return Response(status_code=status_code, headers=resp_headers)

    gen = _turbo_range_generator(
        upstream_url=entry["url"],
        base_headers=entry["headers"],
        start=start,
        end=end,
        prefetch_workers=4,
        chunk_size=4 * 1024 * 1024,
    )
    return StreamingResponse(
        gen,
        status_code=status_code,
        headers=resp_headers,
        media_type="application/octet-stream",
    )


@app.get("/api/health")
def health() -> dict[str, Any]:
    with SETTINGS_LOCK:
        auto_resume = bool(SETTINGS.get("auto_resume_on_start", True))
        cookie_browser = str(SETTINGS.get("cookie_browser") or "")
    cookie_file_ready = COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 10
    ffmpeg_ok = find_ffmpeg_path() is not None
    if ffmpeg_ok:
        _update_ffmpeg_setup(status="ready", progress=100.0, error=None)
    with FFMPEG_SETUP_LOCK:
        setup_info = dict(FFMPEG_SETUP)
    return {
        "status": "ok",
        "ffmpeg_available": ffmpeg_ok,
        "ffmpeg_setup": setup_info,
        "ytdlp_version": yt_dlp.version.__version__,
        "hot_loaded_code": HOT_LOADED_CODE,
        "can_restart": REQUEST_RESTART_CALLBACK is not None,
        "download_dir": str(DOWNLOAD_DIR),
        "auto_resume_on_start": auto_resume,
        "cookie_browser": cookie_browser,
        "cookie_file_ready": cookie_file_ready,
        "platforms": list(PLATFORM_LABELS.keys()),
        "folders": {k: str(v) for k, v in CATEGORY_DIRS.items()},
    }


@app.get("/api/settings/cookies")
def get_cookie_settings() -> dict[str, Any]:
    with SETTINGS_LOCK:
        browser = str(SETTINGS.get("cookie_browser") or "")
    has_file = COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 10
    file_size = COOKIES_FILE.stat().st_size if has_file else 0
    return {
        "browser": browser,
        "has_file": has_file,
        "file_size": format_bytes(file_size) if has_file else "",
        "active": bool(browser and (browser != "file" or has_file)),
    }


@app.post("/api/settings/cookies")
def save_cookie_settings(payload: CookieSettingsRequest) -> dict[str, Any]:
    browser = (payload.browser or "").strip().lower()
    if browser not in VALID_COOKIE_BROWSERS:
        raise HTTPException(status_code=400, detail="Trình duyệt cookies không hợp lệ.")
    if payload.clear_file:
        COOKIES_FILE.unlink(missing_ok=True)
        if browser == "file":
            browser = ""
    elif payload.cookies_text is not None and payload.cookies_text.strip():
        raw_text = payload.cookies_text.strip()
        if not raw_text.startswith("#"):
            raw_text = "# Netscape HTTP Cookie File\n" + raw_text
        COOKIES_FILE.write_text(raw_text + "\n", encoding="utf-8")
    with SETTINGS_LOCK:
        SETTINGS["cookie_browser"] = browser
    save_settings()
    # Clear probe cache so next download immediately picks up the new cookies
    with PROBE_CACHE_LOCK:
        PROBE_CACHE.clear()
    return get_cookie_settings()


@app.post("/api/check-duplicate")
def check_duplicate_endpoint(payload: DuplicateCheckRequest) -> dict[str, Any]:
    dup = find_duplicate_download(payload.url, payload.media_type)
    return {"duplicate": dup is not None, "existing": dup}


@app.get("/api/history")
def get_download_history() -> dict[str, Any]:
    items = load_history()
    return {"count": len(items), "items": list(reversed(items[-100:]))}


@app.delete("/api/history")
def clear_download_history() -> dict[str, str]:
    with HISTORY_LOCK:
        HISTORY_FILE.unlink(missing_ok=True)
    return {"status": "cleared"}


@app.post("/api/setup/ffmpeg")
def retry_ffmpeg_setup() -> dict[str, Any]:
    return ensure_ffmpeg_async(force_retry=True)


def get_ota_token() -> str:
    with SETTINGS_LOCK:
        tok = SETTINGS.get("lan_ota_token") or ""
        if len(tok) < 12:
            tok = secrets.token_urlsafe(18)
            SETTINGS["lan_ota_token"] = tok
            save_needed = True
        else:
            save_needed = False
    if save_needed:
        save_settings()
    return tok


def get_ota_channel() -> str:
    with SETTINGS_LOCK:
        ch = SETTINGS.get("ota_channel") or ""
        if len(ch) < 16:
            ch = "sms-ota-" + secrets.token_hex(16)
            SETTINGS["ota_channel"] = ch
            save_needed = True
        else:
            save_needed = False
    if save_needed:
        save_settings()
    return ch


def get_active_tunnel_url() -> str:
    with TUNNEL_LOCK:
        return str(TUNNEL_STATE.get("public_url") or "").strip().rstrip("/")


def _publish_tunnel_beacon(public_url: str) -> None:
    """Publish current Cloudflare HTTPS OTA URL + LAN fallback to the permanent private ntfy.sh channel."""
    token = get_ota_token()
    channel = get_ota_channel()
    ip = get_lan_ip()
    payload = {
        "ota_url": f"{public_url.rstrip('/')}/lan/ota/{token}" if public_url else "",
        "lan_url": f"http://{ip}:{SERVER_PORT}/lan/ota/{token}",
        "ts": int(time.time()),
    }
    try:
        requests.post(
            f"https://ntfy.sh/{channel}",
            data=json.dumps(payload),
            headers={"User-Agent": DEFAULT_HTTP_HEADERS["User-Agent"], "Title": "SMS-OTA"},
            timeout=10,
        )
    except Exception:  # noqa: BLE001
        pass


def _ensure_cloudflared_binary(allow_download: bool) -> Path | None:
    cf_path = BIN_DIR / "cloudflared.exe"
    if cf_path.exists() and cf_path.stat().st_size > 1_000_000:
        return cf_path
    if not allow_download:
        return None
    with TUNNEL_LOCK:
        TUNNEL_STATE["status"] = "downloading"
        TUNNEL_STATE["error"] = None
    tmp = BIN_DIR / "cloudflared.exe.tmp"
    try:
        with requests.get(CLOUDFLARED_BIN_URL, headers=DEFAULT_HTTP_HEADERS, stream=True, timeout=(15, 90)) as resp:
            resp.raise_for_status()
            with tmp.open("wb") as fh:
                for ch in resp.iter_content(262144):
                    if TUNNEL_STOP_EVENT.is_set():
                        return None
                    if ch:
                        fh.write(ch)
        os.replace(tmp, cf_path)
        return cf_path
    except Exception as exc:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        with TUNNEL_LOCK:
            TUNNEL_STATE["status"] = "error"
            TUNNEL_STATE["error"] = str(exc)
        return None


def _tunnel_worker_loop(allow_download: bool) -> None:
    cf_path = _ensure_cloudflared_binary(allow_download)
    if not cf_path:
        with TUNNEL_LOCK:
            TUNNEL_STATE["started_thread"] = False
            if TUNNEL_STATE.get("status") not in {"error"}:
                TUNNEL_STATE["status"] = "idle"
        return

    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    while not TUNNEL_STOP_EVENT.is_set():
        with TUNNEL_LOCK:
            TUNNEL_STATE["status"] = "starting"
            TUNNEL_STATE["error"] = None
        proc: subprocess.Popen[Any] | None = None
        try:
            proc = subprocess.Popen(
                [
                    str(cf_path),
                    "tunnel",
                    "--url", f"http://127.0.0.1:{SERVER_PORT}",
                    "--protocol", "http2",
                    "--no-autoupdate",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creation_flags,
            )
            with TUNNEL_LOCK:
                TUNNEL_STATE["proc"] = proc

            published_url = ""
            last_beacon = 0.0
            assert proc.stdout is not None
            for raw_ln in proc.stdout:
                if TUNNEL_STOP_EVENT.is_set():
                    break
                m = re.search(r"(https://[a-z0-9-]+\.trycloudflare\.com)", raw_ln)
                if m and not published_url:
                    published_url = m.group(1)
                    with TUNNEL_LOCK:
                        TUNNEL_STATE["status"] = "ready"
                        TUNNEL_STATE["public_url"] = published_url
                        TUNNEL_STATE["error"] = None
                    _publish_tunnel_beacon(published_url)
                    last_beacon = time.monotonic()
                elif published_url and (time.monotonic() - last_beacon) > 14400:
                    _publish_tunnel_beacon(published_url)
                    last_beacon = time.monotonic()
            proc.wait()
        except Exception as exc:  # noqa: BLE001
            with TUNNEL_LOCK:
                TUNNEL_STATE["status"] = "error"
                TUNNEL_STATE["error"] = str(exc)
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:  # noqa: BLE001
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
            with TUNNEL_LOCK:
                TUNNEL_STATE["proc"] = None
                TUNNEL_STATE["public_url"] = ""
        if TUNNEL_STOP_EVENT.is_set():
            break
        time.sleep(5.0)
    with TUNNEL_LOCK:
        TUNNEL_STATE["started_thread"] = False


def start_internet_tunnel_async(auto_download: bool = False) -> None:
    with TUNNEL_LOCK:
        if TUNNEL_STATE.get("started_thread"):
            return
        if not auto_download and not (BIN_DIR / "cloudflared.exe").exists():
            return
        TUNNEL_STOP_EVENT.clear()
        TUNNEL_STATE["started_thread"] = True
    threading.Thread(target=_tunnel_worker_loop, args=(auto_download,), daemon=True).start()


def stop_internet_tunnel() -> None:
    TUNNEL_STOP_EVENT.set()
    with TUNNEL_LOCK:
        proc = TUNNEL_STATE.get("proc")
        TUNNEL_STATE["proc"] = None
        TUNNEL_STATE["public_url"] = ""
        TUNNEL_STATE["status"] = "idle"
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass


def wait_for_tunnel_url(timeout: float = 12.0) -> str:
    start_internet_tunnel_async(auto_download=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        u = get_active_tunnel_url()
        if u:
            return u
        with TUNNEL_LOCK:
            if TUNNEL_STATE.get("status") == "error":
                return ""
        time.sleep(0.3)
    return get_active_tunnel_url()


def compute_file_sha256_cached(path: Path) -> str:
    st = path.stat()
    key = str(path.resolve())
    with FILE_HASH_LOCK:
        cached = FILE_HASH_CACHE.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    digest = h.hexdigest()
    with FILE_HASH_LOCK:
        FILE_HASH_CACHE[key] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _parse_ver_tuple(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", ver or "")
    return tuple(int(n) for n in nums) if nums else (0,)


def _read_zipapp_ytdlp_version(zip_path: Path) -> str | None:
    if not zip_path.exists() or not zip_path.is_file():
        return None
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            if "yt_dlp/version.py" not in zf.namelist():
                return None
            ver_text = zf.read("yt_dlp/version.py").decode("utf-8", errors="ignore")
            m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)['\"]", ver_text)
            return m.group(1) if m else None
    except Exception:  # noqa: BLE001
        return None


def fetch_latest_ytdlp_version() -> str | None:
    """Fast, rate-limit-free check via GitHub /releases/latest redirect Location header."""
    try:
        resp = requests.head(
            "https://github.com/yt-dlp/yt-dlp/releases/latest",
            headers=DEFAULT_HTTP_HEADERS,
            allow_redirects=False,
            timeout=8,
        )
        loc = resp.headers.get("Location") or ""
        m = re.search(r"/tag/([^/?#]+)", loc)
        if m:
            return m.group(1).strip()
    except Exception:  # noqa: BLE001
        pass
    return None


def fetch_cloud_manifest() -> dict[str, Any] | None:
    try:
        resp = requests.get(
            CLOUD_MANIFEST_URL,
            headers=DEFAULT_HTTP_HEADERS,
            allow_redirects=True,
            timeout=8,
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict):
                return data
    except Exception:  # noqa: BLE001
        pass
    return None


@app.get("/api/check-update")
def check_for_updates() -> dict[str, Any]:
    current_ver = yt_dlp.version.__version__
    latest_ver = fetch_latest_ytdlp_version()
    staged_ver = _read_zipapp_ytdlp_version(BIN_DIR / "yt-dlp.zip")
    pending_restart = staged_ver if (staged_ver and _parse_ver_tuple(staged_ver) > _parse_ver_tuple(current_ver)) else None
    effective_ver = pending_restart or current_ver
    update_available = bool(latest_ver and _parse_ver_tuple(latest_ver) > _parse_ver_tuple(effective_ver))

    app_update_available = False
    app_latest_version = ""
    app_notes = ""
    manifest = fetch_cloud_manifest()
    if manifest and isinstance(manifest.get("pc"), dict):
        pc_meta = manifest["pc"]
        remote_app_sha = str(pc_meta.get("app_py_sha256") or "")
        remote_ui_sha = str(pc_meta.get("ui_sha256") or "")
        local_app_file = APP_DIR / "app.py"
        if not local_app_file.exists():
            local_app_file = Path(__file__).resolve()
        local_ui_file = STATIC_DIR / "index.html"
        local_app_sha = compute_file_sha256_cached(local_app_file) if local_app_file.exists() else ""
        local_ui_sha = compute_file_sha256_cached(local_ui_file) if local_ui_file.exists() else ""
        if (remote_app_sha and local_app_sha and remote_app_sha != local_app_sha) or (
            remote_ui_sha and local_ui_sha and remote_ui_sha != local_ui_sha
        ):
            app_update_available = True
            app_latest_version = str(manifest.get("version") or "mới")
            app_notes = str(manifest.get("notes") or "")

    return {
        "current_version": current_ver,
        "latest_version": latest_ver,
        "pending_restart_version": pending_restart,
        "update_available": update_available,
        "app_update_available": app_update_available,
        "app_latest_version": app_latest_version,
        "app_notes": app_notes,
        "can_restart": REQUEST_RESTART_CALLBACK is not None,
    }


@app.post("/api/update-app")
def update_pc_app_from_cloud() -> dict[str, Any]:
    """Download latest app.py and static/index.html from GitHub Releases (hot-loaded without EXE rebuild!)."""
    manifest = fetch_cloud_manifest()
    if not manifest or not isinstance(manifest.get("pc"), dict):
        raise HTTPException(status_code=503, detail="Không kết nối được máy chủ cập nhật Cloud (GitHub).")
    pc_meta = manifest["pc"]
    app_url = str(pc_meta.get("app_py_url") or "")
    ui_url = str(pc_meta.get("ui_url") or "")
    if not app_url or not ui_url:
        raise HTTPException(status_code=500, detail="Manifest Cloud không hợp lệ.")
    try:
        r_app = requests.get(app_url, headers=DEFAULT_HTTP_HEADERS, timeout=(15, 45))
        r_app.raise_for_status()
        r_ui = requests.get(ui_url, headers=DEFAULT_HTTP_HEADERS, timeout=(15, 45))
        r_ui.raise_for_status()
        if "FastAPI(" not in r_app.text or "Social Media Studio" not in r_ui.text:
            raise RuntimeError("Gói cập nhật tải về bị lỗi định dạng.")

        ext_static = APP_DIR / "static"
        ext_static.mkdir(parents=True, exist_ok=True)
        tmp_app = APP_DIR / "app.py.tmp"
        tmp_ui = ext_static / "index.html.tmp"
        tmp_app.write_bytes(r_app.content)
        tmp_ui.write_bytes(r_ui.content)
        os.replace(tmp_app, APP_DIR / "app.py")
        os.replace(tmp_ui, ext_static / "index.html")
        return {
            "status": "updated",
            "version": str(manifest.get("version") or "latest"),
            "restart_required": True,
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Cập nhật ứng dụng PC thất bại: {exc}") from exc


@app.get("/api/qr/ota-pair")
def get_qr_ota_pair() -> dict[str, Any]:
    """Return direct 24/7 Cloud APK QR (GitHub Releases — no PC required to update ever again!)."""
    apk_path = APP_DIR / "SocialMediaStudio.apk"
    return {
        "pair_url": CLOUD_APK_URL,
        "ota_base_url": CLOUD_MANIFEST_URL,
        "channel_url": CLOUD_APK_URL,
        "is_internet": True,
        "is_cloud": True,
        "apk_ready": True,
        "apk_size": format_bytes(apk_path.stat().st_size) if apk_path.exists() else "",
        "qr_svg": make_qr_data_uri(CLOUD_APK_URL),
    }


@app.get("/lan/pair/{token}", response_class=HTMLResponse)
def lan_ota_pair_page(token: str) -> HTMLResponse:
    if not secrets.compare_digest(token, get_ota_token()):
        raise HTTPException(status_code=403, detail="Mã ghép đôi không hợp lệ.")
    ip = get_lan_ip()
    channel_url = f"https://ntfy.sh/{get_ota_channel()}"
    lan_ota = f"http://{ip}:{SERVER_PORT}/lan/ota/{token}"
    tunnel_url = get_active_tunnel_url()
    ota_base = f"{tunnel_url}/lan/ota/{token}" if tunnel_url else lan_ota
    deep_link = (
        f"smsstudio://pair?url={quote(ota_base, safe='')}"
        f"&channel={quote(channel_url, safe='')}"
        f"&lan={quote(lan_ota, safe='')}"
    )
    apk_path = APP_DIR / "SocialMediaStudio.apk"
    apk_btn = (
        f'<a class="btn sec" href="/lan/ota/{token}/SocialMediaStudio.apk">⬇ Tải file cài đặt APK ({format_bytes(apk_path.stat().st_size)})</a>'
        if apk_path.exists()
        else ""
    )
    mode_txt = "qua Internet (4G / 5G / Wi-Fi bất kỳ — không cần chung mạng!)" if tunnel_url else "qua Wi-Fi cục bộ"
    page = f"""<!DOCTYPE html>
<html lang="vi"><head><meta charset="UTF-8" /><meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Ghép đôi tự cập nhật — Social Media Studio</title>
<style>
body{{font-family:system-ui,sans-serif;background:#0d1017;color:#eef2f8;margin:0;padding:20px;display:flex;justify-content:center;}}
.card{{max-width:460px;width:100%;background:#161b26;border:1px solid #2c354a;border-radius:16px;padding:20px;}}
h1{{font-size:19px;margin:0 0 8px;}} p{{font-size:13.5px;color:#98a4bc;line-height:1.5;margin:0 0 14px;}}
.btn{{display:block;text-align:center;background:#ff3b5c;color:#fff;text-decoration:none;padding:13px 16px;border-radius:11px;font-weight:700;font-size:14.5px;margin-bottom:10px;}}
.btn.sec{{background:#222a3d;border:1px solid #384461;color:#dbeafe;}}
.code{{background:#0c0f16;border:1px solid #2c354a;border-radius:9px;padding:10px;font-family:monospace;font-size:12px;color:#93c5fd;word-break:break-all;}}
</style></head><body><div class="card">
<h1>🌐 Kết nối tự động cập nhật từ PC</h1>
<p>Đang kết nối <strong>{mode_txt}</strong>. Chỉ cần ghép đôi 1 lần duy nhất — kể cả khi máy tính khởi động lại hay điện thoại dùng 4G/5G, app sẽ <strong>tự động tìm thấy PC và báo bản cập nhật mới</strong>!</p>
<a class="btn" href="{html.escape(deep_link)}">⚡ Mở app &amp; Ghép đôi tự động</a>
{apk_btn}
<p style="font-size:12px;margin-top:12px;">Hoặc chép mã kênh vĩnh viễn này dán vào app điện thoại:</p>
<div class="code">{html.escape(channel_url)}</div>
</div></body></html>"""
    return HTMLResponse(content=page)


@app.get("/lan/ota/{token}/manifest.json")
def lan_ota_manifest(token: str) -> dict[str, Any]:
    if not secrets.compare_digest(token, get_ota_token()):
        raise HTTPException(status_code=403, detail="Mã OTA không hợp lệ.")
    apk_path = APP_DIR / "SocialMediaStudio.apk"
    ui_path = APP_DIR / "android_app" / "app" / "src" / "main" / "assets" / "index.html"
    apk_exists = apk_path.exists() and apk_path.is_file()
    ui_exists = ui_path.exists() and ui_path.is_file()
    return {
        "apk_available": apk_exists,
        "apk_sha256": compute_file_sha256_cached(apk_path) if apk_exists else "",
        "apk_size": apk_path.stat().st_size if apk_exists else 0,
        "apk_size_label": format_bytes(apk_path.stat().st_size) if apk_exists else "",
        "apk_mtime": int(apk_path.stat().st_mtime) if apk_exists else 0,
        "apk_url": f"/lan/ota/{token}/SocialMediaStudio.apk",
        "ui_available": ui_exists,
        "ui_sha256": compute_file_sha256_cached(ui_path) if ui_exists else "",
        "ui_mtime": int(ui_path.stat().st_mtime) if ui_exists else 0,
        "ui_url": f"/lan/ota/{token}/index.html",
    }


@app.get("/lan/ota/{token}/SocialMediaStudio.apk")
def lan_ota_download_apk(token: str) -> FileResponse:
    if not secrets.compare_digest(token, get_ota_token()):
        raise HTTPException(status_code=403, detail="Mã OTA không hợp lệ.")
    apk_path = APP_DIR / "SocialMediaStudio.apk"
    if not apk_path.exists():
        raise HTTPException(status_code=404, detail="Chưa có file SocialMediaStudio.apk trên máy tính.")
    return FileResponse(
        path=apk_path,
        filename="SocialMediaStudio.apk",
        media_type="application/vnd.android.package-archive",
    )


@app.get("/lan/ota/{token}/index.html")
def lan_ota_download_ui(token: str) -> FileResponse:
    if not secrets.compare_digest(token, get_ota_token()):
        raise HTTPException(status_code=403, detail="Mã OTA không hợp lệ.")
    ui_path = APP_DIR / "android_app" / "app" / "src" / "main" / "assets" / "index.html"
    if not ui_path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy giao diện Android trên máy tính.")
    return FileResponse(path=ui_path, media_type="text/html; charset=utf-8")


@app.post("/api/update-ytdlp")
def update_ytdlp_runtime() -> dict[str, Any]:
    """Download latest official yt-dlp Python zipapp (~3MB) into bin/yt-dlp.zip — no EXE rebuild needed!"""
    target_zip = BIN_DIR / "yt-dlp.zip"
    tmp_zip = BIN_DIR / "yt-dlp.zip.tmp"
    try:
        with requests.get(YTDLP_ZIPAPP_URL, headers=DEFAULT_HTTP_HEADERS, stream=True, timeout=(15, 45)) as resp:
            resp.raise_for_status()
            with tmp_zip.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)
        # Validate zipapp contains yt_dlp/version.py and parse new version string
        new_ver = "latest"
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            names = set(zf.namelist())
            if "yt_dlp/version.py" not in names:
                raise RuntimeError("Gói tải về không hợp lệ.")
            ver_text = zf.read("yt_dlp/version.py").decode("utf-8", errors="ignore")
            m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)['\"]", ver_text)
            if m:
                new_ver = m.group(1)
        os.replace(tmp_zip, target_zip)
        return {
            "status": "updated",
            "old_version": yt_dlp.version.__version__,
            "new_version": new_ver,
            "restart_required": new_ver != yt_dlp.version.__version__,
        }
    except Exception as exc:  # noqa: BLE001
        tmp_zip.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Cập nhật yt-dlp thất bại: {exc}") from exc


@app.post("/api/restart")
def restart_app() -> dict[str, str]:
    """Cleanly exit current process (releasing Edge WebView2 profile lock) and relaunch after 1.5s."""
    if os.name == "nt":
        clean_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("_MEI")}
        if getattr(sys, "frozen", False):
            target_cmd = f'ping -n 3 127.0.0.1 >nul & start "" /D "{APP_DIR}" "{sys.executable}"'
        else:
            entry = APP_DIR / "desktop_app.py"
            target_cmd = f'ping -n 3 127.0.0.1 >nul & start "" /D "{APP_DIR}" "{sys.executable}" "{entry}"'
        creation = subprocess.CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)

        def _do_clean_restart() -> None:
            try:
                stop_internet_tunnel()
            except Exception:  # noqa: BLE001
                pass
            try:
                subprocess.Popen(
                    ["cmd.exe", "/c", target_cmd],
                    cwd=str(APP_DIR),
                    env=clean_env,
                    creationflags=creation,
                    close_fds=True,
                )
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.15)
            os._exit(0)

        threading.Timer(0.2, _do_clean_restart).start()
        return {"status": "restarting"}

    cb = REQUEST_RESTART_CALLBACK
    if cb is None:
        raise HTTPException(status_code=400, detail="Hãy đóng và mở lại cửa sổ để áp dụng bản mới.")
    threading.Timer(0.25, cb).start()
    return {"status": "restarting"}


@app.post("/api/subtitles")
def download_subtitles_only(payload: SubtitleRequest) -> dict[str, Any]:
    url, _ = validate_supported_url(payload.url)
    saved = download_subtitles_for_url(url, payload.lang)
    if not saved:
        raise HTTPException(
            status_code=404,
            detail=f"Video này không có phụ đề ({payload.lang}) hoặc không hỗ trợ phụ đề.",
        )
    return {
        "count": len(saved),
        "files": [p.name for p in saved],
        "folder": "downloads/subtitles",
    }


@app.post("/api/download/batch")
def start_batch_download(payload: BatchDownloadRequest) -> dict[str, Any]:
    queued: list[dict[str, Any]] = []
    errors: list[str] = []
    for raw in payload.urls:
        line = raw.strip()
        if not line:
            continue
        try:
            req = DownloadRequest(
                url=line,
                media_type=payload.media_type,
                quality=payload.quality,
                save_thumbnail=payload.save_thumbnail,
                embed_thumbnail=payload.embed_thumbnail,
                subtitle_lang=payload.subtitle_lang,
            )
            queued.append(start_download(req))
        except HTTPException as exc:
            errors.append(f"{line[:60]}: {exc.detail}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{line[:60]}: {exc}")
    if not queued and errors:
        raise HTTPException(status_code=400, detail=errors[0])
    return {"queued_count": len(queued), "error_count": len(errors), "errors": errors[:5]}


@app.get("/api/qr/hub")
def get_qr_hub() -> dict[str, Any]:
    ip = get_lan_ip()
    tunnel_url = get_active_tunnel_url()
    if tunnel_url:
        hub_url = f"{tunnel_url}/lan/hub/{LAN_HUB_TOKEN}"
        is_internet = True
    else:
        hub_url = f"http://{ip}:{SERVER_PORT}/lan/hub/{LAN_HUB_TOKEN}"
        is_internet = False
    return {
        "url": hub_url,
        "ip": ip,
        "port": SERVER_PORT,
        "is_internet": is_internet,
        "qr_svg": make_qr_data_uri(hub_url),
    }


@app.post("/api/qr/file")
def get_qr_for_file(payload: QrFileRequest) -> dict[str, Any]:
    target = safe_category_file(payload.category, payload.filename)
    token = secrets.token_urlsafe(16)
    with LAN_SHARES_LOCK:
        if len(LAN_FILE_SHARES) > 200:
            LAN_FILE_SHARES.clear()
        LAN_FILE_SHARES[token] = (payload.category, payload.filename)
    ip = get_lan_ip()
    tunnel_url = get_active_tunnel_url()
    if tunnel_url:
        file_url = f"{tunnel_url}/lan/file/{token}"
        is_internet = True
    else:
        file_url = f"http://{ip}:{SERVER_PORT}/lan/file/{token}"
        is_internet = False
    return {
        "url": file_url,
        "filename": target.name,
        "size": format_bytes(target.stat().st_size),
        "is_internet": is_internet,
        "qr_svg": make_qr_data_uri(file_url),
    }


@app.get("/lan/file/{token}")
def lan_download_file(token: str) -> FileResponse:
    with LAN_SHARES_LOCK:
        item = LAN_FILE_SHARES.get(token)
    if not item:
        raise HTTPException(status_code=404, detail="Mã chia sẻ không tồn tại hoặc đã hết hạn.")
    target = safe_category_file(item[0], item[1])
    return FileResponse(path=target, filename=target.name, media_type="application/octet-stream")


@app.get("/lan/hub/{token}", response_class=HTMLResponse)
def lan_mobile_hub(token: str) -> HTMLResponse:
    if not secrets.compare_digest(token, LAN_HUB_TOKEN):
        raise HTTPException(status_code=403, detail="Mã truy cập không hợp lệ.")
    data = list_files(category="all", q="")
    rows = []
    for f in data["files"]:
        ftok = secrets.token_urlsafe(14)
        with LAN_SHARES_LOCK:
            LAN_FILE_SHARES[ftok] = (f["category"], f["name"])
        badge = html.escape(f["ext"].upper())
        name = html.escape(f["display_name"])
        meta = html.escape(f"{f['size']} • {f['folder']}")
        rows.append(
            f'<div class="item"><div class="info"><div class="name">{name}</div>'
            f'<div class="sub"><span class="badge">{badge}</span> {meta}</div></div>'
            f'<a class="btn" href="/lan/file/{ftok}">⬇ Tải về</a></div>'
        )
    body_html = "".join(rows) if rows else '<div class="empty">Chưa có file nào trên máy tính.</div>'
    page = f"""<!DOCTYPE html>
<html lang="vi"><head><meta charset="UTF-8" /><meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Kho file PC — Social Media Studio</title>
<style>
body{{font-family:system-ui,sans-serif;background:#0d1017;color:#eef2f8;margin:0;padding:16px;}}
h1{{font-size:18px;margin:0 0 4px;}} p{{font-size:12.5px;color:#98a4bc;margin:0 0 14px;}}
.item{{background:#161b26;border:1px solid #2c354a;border-radius:12px;padding:12px;margin-bottom:10px;display:flex;align-items:center;gap:10px;justify-content:space-between;}}
.info{{flex:1;min-width:0;}} .name{{font-size:13.5px;font-weight:600;word-break:break-word;}}
.sub{{font-size:11.5px;color:#98a4bc;margin-top:4px;}}
.badge{{background:rgba(255,59,92,0.18);color:#fda4af;padding:2px 6px;border-radius:999px;font-weight:700;font-size:10.5px;}}
.btn{{background:#ff3b5c;color:#fff;text-decoration:none;padding:9px 13px;border-radius:9px;font-weight:600;font-size:13px;white-space:nowrap;}}
.empty{{text-align:center;color:#98a4bc;padding:30px 10px;}}
</style></head><body>
<h1>📱 Kho file từ máy tính</h1>
<p>Chạm "Tải về" để lưu trực tiếp sang điện thoại qua Wi-Fi cục bộ ({len(rows)} file)</p>
{body_html}
</body></html>"""
    return HTMLResponse(content=page)


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    with SETTINGS_LOCK:
        return dict(SETTINGS)


@app.post("/api/settings")
def update_settings(payload: SettingsRequest) -> dict[str, Any]:
    with SETTINGS_LOCK:
        SETTINGS["auto_resume_on_start"] = payload.auto_resume_on_start
    save_settings()
    return dict(SETTINGS)


def extract_youtube_playlist_id(url: str) -> tuple[str | None, bool]:
    """Return (list_id, is_direct_playlist_page) for YouTube URLs."""
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    list_id = (qs.get("list") or [None])[0]
    is_direct = parsed.path.rstrip("/").endswith("/playlist")
    return list_id, is_direct


def fetch_playlist_entries(url: str, max_items: int = 200) -> dict[str, Any]:
    """Quickly fetch all video entries in a YouTube playlist using yt-dlp flat extraction."""
    list_id, _ = extract_youtube_playlist_id(url)
    target_url = f"https://www.youtube.com/playlist?list={list_id}" if list_id else url

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "noplaylist": False,
        "playlistend": max_items,
        "skip_download": True,
        "ignoreerrors": True,
        "http_headers": DEFAULT_HTTP_HEADERS,
    }
    apply_cookie_opts(ydl_opts)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target_url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        clean_err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip()
        raise HTTPException(status_code=400, detail=f"Không thể đọc playlist: {clean_err}") from exc

    if not isinstance(info, dict):
        raise HTTPException(status_code=400, detail="Không lấy được danh sách video từ playlist này.")

    raw_entries = info.get("entries") or []
    entries: list[dict[str, Any]] = []
    for raw in raw_entries:
        if not isinstance(raw, dict):
            continue
        vid_id = raw.get("id")
        title = (raw.get("title") or "").strip()
        if not vid_id or title in {"[Deleted video]", "[Private video]"}:
            continue
        vid_url = raw.get("url") or f"https://www.youtube.com/watch?v={vid_id}"
        if not vid_url.startswith("http"):
            vid_url = f"https://www.youtube.com/watch?v={vid_id}"
        thumbs = raw.get("thumbnails") or []
        thumb = raw.get("thumbnail") or (thumbs[-1].get("url") if thumbs and isinstance(thumbs[-1], dict) else f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg")
        dur = raw.get("duration")
        entries.append(
            {
                "index": len(entries) + 1,
                "id": vid_id,
                "title": title or f"Video {len(entries) + 1}",
                "uploader": raw.get("uploader") or raw.get("channel") or info.get("uploader") or "",
                "duration": dur or 0,
                "duration_string": format_duration(dur) if dur else "",
                "url": vid_url,
                "thumbnail": thumb,
            }
        )

    pl_thumbs = info.get("thumbnails") or []
    pl_thumb = (
        info.get("thumbnail")
        or (pl_thumbs[-1].get("url") if pl_thumbs and isinstance(pl_thumbs[-1], dict) else None)
        or (entries[0]["thumbnail"] if entries else None)
    )
    return {
        "is_playlist": True,
        "platform": "youtube",
        "platform_label": "YouTube Playlist",
        "id": info.get("id") or list_id,
        "title": info.get("title") or "YouTube Playlist",
        "uploader": info.get("uploader") or info.get("channel") or "YouTube",
        "thumbnail": pl_thumb,
        "count": len(entries),
        "webpage_url": target_url,
        "entries": entries,
    }


@app.post("/api/info")
def get_video_info(payload: InfoRequest) -> dict[str, Any]:
    url, platform = validate_supported_url(payload.url)

    if platform == "youtube":
        list_id, is_direct_playlist = extract_youtube_playlist_id(url)
        if is_direct_playlist and list_id:
            return fetch_playlist_entries(url)

    if platform == "gif":
        try:
            gmeta = resolve_gif_post(url)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "is_playlist": False,
            "id": gmeta["id"],
            "platform": "gif",
            "platform_label": PLATFORM_LABELS["gif"],
            "title": gmeta["title"],
            "uploader": gmeta["uploader"],
            "duration": 0,
            "duration_string": "Ảnh động GIF",
            "thumbnail": gmeta["thumbnail"],
            "view_count": None,
            "has_video": True,
            "webpage_url": url,
            "resolutions": [1080, 720, 480],
            "chapters": [],
            "chapters_source": "",
        }

    if platform == "threads":
        try:
            meta = resolve_threads_post(url)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "id": meta["id"],
            "platform": platform,
            "platform_label": PLATFORM_LABELS[platform],
            "title": meta["title"],
            "uploader": meta["uploader"],
            "duration": meta["duration"],
            "duration_string": format_duration(meta["duration"]) if meta["duration"] else "Tự động",
            "thumbnail": meta["thumbnail"],
            "view_count": None,
            "has_video": bool(meta.get("video_url")),
            "webpage_url": url,
            "resolutions": [1080, 720, 480, 360],
        }

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "playlist_items": "1",
        "skip_download": True,
        "http_headers": DEFAULT_HTTP_HEADERS,
    }
    apply_cookie_opts(ydl_opts)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            raw_info = ydl.extract_info(url, download=False)
            info = extract_first_entry(raw_info)
    except yt_dlp.utils.DownloadError as exc:
        clean_err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip()
        raise HTTPException(
            status_code=400,
            detail=f"Không thể lấy thông tin từ {PLATFORM_LABELS[platform]}: {clean_err}",
        ) from exc

    chapters, chapters_source = extract_chapters_from_info(info)
    list_id, _ = extract_youtube_playlist_id(url) if platform == "youtube" else (None, False)

    return {
        "is_playlist": False,
        "id": info.get("id"),
        "platform": platform,
        "platform_label": PLATFORM_LABELS[platform],
        "title": info.get("title") or info.get("description") or "Không có tiêu đề",
        "uploader": info.get("uploader") or info.get("channel") or info.get("creator") or "Không rõ tác giả",
        "duration": info.get("duration") or 0,
        "duration_string": format_duration(info.get("duration")),
        "thumbnail": info.get("thumbnail"),
        "view_count": info.get("view_count"),
        "has_video": True,
        "webpage_url": info.get("webpage_url") or url,
        "resolutions": extract_available_resolutions(info),
        "chapters": chapters,
        "chapters_source": chapters_source,
        "playlist_id": list_id,
        "duplicate_mp4": find_duplicate_download(url, "mp4"),
        "duplicate_mp3": find_duplicate_download(url, "mp3"),
    }


@app.post("/api/playlist")
def inspect_playlist(payload: InfoRequest) -> dict[str, Any]:
    url, platform = validate_supported_url(payload.url)
    if platform != "youtube":
        raise HTTPException(status_code=400, detail="Tính năng quét Playlist hiện hỗ trợ đường dẫn YouTube.")
    list_id, _ = extract_youtube_playlist_id(url)
    if not list_id:
        raise HTTPException(status_code=400, detail="Đường dẫn này không chứa mã danh sách phát (?list=...).")
    return fetch_playlist_entries(url)


@app.post("/api/chapters/comments")
def scan_comment_chapters(payload: InfoRequest) -> dict[str, Any]:
    """Scan pinned & top YouTube comments for user-posted timestamp tracklists."""
    url, platform = validate_supported_url(payload.url)
    if platform != "youtube":
        return {"chapters": [], "chapters_source": "", "scanned_comments": 0}

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "getcomments": True,
        "extractor_args": {
            "youtube": {
                "max_comments": ["15", "15", "0", "0"],
                "comment_sort": ["top"],
            }
        },
        "http_headers": DEFAULT_HTTP_HEADERS,
    }
    apply_cookie_opts(ydl_opts)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            raw_info = ydl.extract_info(url, download=False)
            info = extract_first_entry(raw_info)
    except yt_dlp.utils.DownloadError as exc:
        clean_err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip()
        raise HTTPException(status_code=400, detail=f"Không thể quét bình luận: {clean_err}") from exc

    total_dur = info.get("duration")
    comments = info.get("comments") or []
    # Prioritize pinned comments first, then most liked comments containing timestamps
    comments_sorted = sorted(
        [c for c in comments if isinstance(c, dict) and c.get("text")],
        key=lambda c: (1 if c.get("is_pinned") else 0, int(c.get("like_count") or 0)),
        reverse=True,
    )

    best_chapters: list[dict[str, Any]] = []
    best_author = ""
    for c in comments_sorted:
        parsed = parse_timestamps_from_text(c.get("text"), total_dur)
        if len(parsed) > len(best_chapters):
            best_chapters = parsed
            best_author = c.get("author") or ""
            if c.get("is_pinned") and len(parsed) >= 2:
                break

    return {
        "chapters": best_chapters,
        "chapters_source": "comment" if best_chapters else "",
        "comment_author": best_author,
        "scanned_comments": len(comments_sorted),
    }


@app.post("/api/thumbnail")
def download_thumbnail(payload: ThumbnailRequest) -> dict[str, Any]:
    url, platform = validate_supported_url(payload.url)

    if platform == "gif":
        try:
            gmeta = resolve_gif_post(url)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        thumb_url = gmeta.get("thumbnail")
        title = gmeta.get("title") or "gif_thumbnail"
        video_id = gmeta.get("id")
    elif platform == "threads":
        try:
            meta = resolve_threads_post(url)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        thumb_url = meta.get("thumbnail")
        title = meta.get("title") or "threads_thumbnail"
        video_id = meta.get("id")
    else:
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "playlist_items": "1",
            "skip_download": True,
            "http_headers": DEFAULT_HTTP_HEADERS,
        }
        apply_cookie_opts(ydl_opts)
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                raw_info = ydl.extract_info(url, download=False)
                info = extract_first_entry(raw_info)
        except yt_dlp.utils.DownloadError as exc:
            clean_err = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip()
            raise HTTPException(status_code=400, detail=f"Không thể lấy thumbnail: {clean_err}") from exc
        thumb_url = info.get("thumbnail")
        title = info.get("title") or f"{platform}_thumbnail"
        video_id = info.get("id")

    saved = download_thumbnail_image(thumb_url, title, video_id, platform=platform)
    if not saved or not saved.exists():
        raise HTTPException(
            status_code=500,
            detail=f"Không tải được ảnh thumbnail từ {PLATFORM_LABELS[platform]}.",
        )

    stat = saved.stat()
    return {
        "category": "thumbnails",
        "platform": platform,
        "name": saved.name,
        "ext": saved.suffix.lower().lstrip("."),
        "size_bytes": stat.st_size,
        "size": format_bytes(stat.st_size),
        "modified_at": datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m/%Y %H:%M"),
        "folder": "downloads/thumbnails",
    }


@app.post("/api/download")
def start_download(payload: DownloadRequest) -> dict[str, Any]:
    url, platform = validate_supported_url(payload.url)
    if payload.media_type == "mp4" and payload.quality not in ALLOWED_VIDEO_QUALITIES:
        raise HTTPException(status_code=400, detail="Chất lượng video không hợp lệ.")
    if payload.media_type == "mp3" and payload.quality not in ALLOWED_AUDIO_QUALITIES:
        raise HTTPException(status_code=400, detail="Chất lượng âm thanh không hợp lệ.")

    start_sec = parse_timestamp(payload.start_time)
    end_sec = parse_timestamp(payload.end_time)
    if start_sec is not None and end_sec is not None and end_sec <= start_sec:
        raise HTTPException(status_code=400, detail="Thời gian kết thúc phải lớn hơn thời gian bắt đầu.")

    require_ffmpeg_or_raise()

    clean_start = payload.start_time.strip() if payload.start_time and payload.start_time.strip() else None
    clean_end = payload.end_time.strip() if payload.end_time and payload.end_time.strip() else None
    clean_custom = payload.custom_title.strip() if payload.custom_title and payload.custom_title.strip() else None
    clean_subfolder = sanitize_filename(payload.subfolder.strip(), 70) if payload.subfolder and payload.subfolder.strip() else None

    # Smart resume: if an interrupted/paused job already exists for the exact same task, resume it!
    existing_job_id: str | None = None
    with JOBS_LOCK:
        for jid, existing in JOBS.items():
            if (
                existing.get("status") in {"interrupted", "paused", "error"}
                and existing.get("url") == url
                and existing.get("media_type") == payload.media_type
                and existing.get("quality") == payload.quality
                and existing.get("start_time") == clean_start
                and existing.get("end_time") == clean_end
            ):
                existing_job_id = jid
                existing["save_thumbnail"] = payload.save_thumbnail
                existing["embed_thumbnail"] = payload.embed_thumbnail
                existing["status"] = "queued"
                existing["error"] = None
                existing["message"] = "Phát hiện tiến trình cũ — đang tiếp tục tải từ phần đã lưu..."
                persist_jobs_locked()
                break

    if existing_job_id is not None:
        spawn_job_worker(existing_job_id)
        with JOBS_LOCK:
            result = dict(JOBS[existing_job_id])
        result["resumed_existing"] = True
        return result

    # Duplicate download guard (skip when force=True or when trimming chapters/timestamps)
    if not payload.force and clean_start is None and clean_end is None:
        dup = find_duplicate_download(url, payload.media_type)
        if dup is not None:
            return {
                "duplicate": True,
                "existing": dup,
                "message": f"Video/nhạc này đã có sẵn trong thư viện ({dup['filename']}).",
            }

    job_id = uuid.uuid4().hex[:10]
    now = time.time()
    job: dict[str, Any] = {
        "id": job_id,
        "url": url,
        "platform": platform,
        "platform_label": PLATFORM_LABELS[platform],
        "media_type": payload.media_type,
        "quality": payload.quality,
        "start_time": clean_start,
        "end_time": clean_end,
        "custom_title": clean_custom,
        "subfolder": clean_subfolder,
        "save_thumbnail": payload.save_thumbnail,
        "embed_thumbnail": payload.embed_thumbnail,
        "subtitle_lang": (payload.subtitle_lang or "").strip() or None,
        "title": clean_custom or f"Đang tải từ {PLATFORM_LABELS[platform]}...",
        "video_id": None,
        "status": "queued",
        "progress": 0.0,
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "partial_bytes": 0,
        "partial_size": "",
        "speed": "",
        "eta": "",
        "message": "Đã thêm vào hàng đợi...",
        "category": "mp3" if payload.media_type == "mp3" else "video",
        "filename": None,
        "file_size": "",
        "thumbnail_filename": None,
        "error": None,
        "created_at": now,
        "updated_at": now,
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
        persist_jobs_locked()

    spawn_job_worker(job_id)
    return job


@app.get("/api/jobs")
def list_jobs() -> list[dict[str, Any]]:
    with JOBS_LOCK:
        items = [dict(j) for j in JOBS.values()]
    items.sort(key=lambda x: x.get("created_at", 0), reverse=True)
    return items[:40]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ.")
        return dict(job)


@app.post("/api/jobs/{job_id}/pause")
def pause_job(job_id: str) -> dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ.")
        if job.get("status") not in {"queued", "downloading", "processing"}:
            return dict(job)
    ev = PAUSE_EVENTS.get(job_id)
    if ev:
        ev.set()
    kill_active_proc(job_id)
    update_job(job_id, persist=True, message="Đang tạm dừng và lưu dữ liệu tạm...")
    with JOBS_LOCK:
        return dict(JOBS[job_id])


@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: str) -> dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ.")
        if job.get("status") in {"queued", "downloading", "processing"}:
            return dict(job)
        job["status"] = "queued"
        job["error"] = None
        job["message"] = "Đang tiếp tục tải từ phần đã lưu..."
        persist_jobs_locked()
    spawn_job_worker(job_id)
    with JOBS_LOCK:
        return dict(JOBS[job_id])


@app.post("/api/jobs/resume-all")
def resume_all_jobs() -> dict[str, Any]:
    resumed: list[str] = []
    with JOBS_LOCK:
        for jid, job in JOBS.items():
            if job.get("status") in {"interrupted", "paused", "error"}:
                job["status"] = "queued"
                job["error"] = None
                job["message"] = "Đang tiếp tục tải từ phần đã lưu..."
                resumed.append(jid)
        if resumed:
            persist_jobs_locked()
    for jid in resumed:
        spawn_job_worker(jid)
    return {"resumed_count": len(resumed), "job_ids": resumed}


@app.post("/api/jobs/clear")
def clear_jobs(payload: ClearJobsRequest | None = None) -> dict[str, Any]:
    scope = payload.scope if payload else "done"
    target_statuses = {"done"} if scope == "done" else {"done", "error"}
    removed_ids: list[str] = []
    with JOBS_LOCK:
        for jid in list(JOBS.keys()):
            if JOBS[jid].get("status") in target_statuses:
                JOBS.pop(jid, None)
                removed_ids.append(jid)
        if removed_ids:
            persist_jobs_locked()
    for jid in removed_ids:
        shutil.rmtree(get_partial_dir(jid), ignore_errors=True)
    return {"cleared_count": len(removed_ids), "job_ids": removed_ids}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str) -> dict[str, str]:
    ev = PAUSE_EVENTS.get(job_id)
    if ev:
        ev.set()
    kill_active_proc(job_id)
    with JOBS_LOCK:
        if job_id not in JOBS:
            raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ.")
        JOBS.pop(job_id, None)
        persist_jobs_locked()
    shutil.rmtree(get_partial_dir(job_id), ignore_errors=True)
    return {"deleted": job_id}


@app.post("/api/trim")
def trim_media(payload: TrimRequest) -> dict[str, Any]:
    require_ffmpeg_or_raise()

    src = safe_category_file(payload.category, payload.filename)
    start_sec = parse_timestamp(payload.start_time)
    end_sec = parse_timestamp(payload.end_time)
    if start_sec is None or end_sec is None:
        raise HTTPException(status_code=400, detail="Vui lòng nhập đầy đủ thời gian bắt đầu và kết thúc.")
    if end_sec <= start_sec:
        raise HTTPException(status_code=400, detail="Thời gian kết thúc phải lớn hơn thời gian bắt đầu.")

    duration = end_sec - start_sec

    if payload.output_format == "same":
        out_ext = ".mp3" if payload.category == "mp3" else ".mp4"
    elif payload.output_format == "mp3":
        out_ext = ".mp3"
    elif payload.output_format == "gif":
        if payload.category == "mp3":
            raise HTTPException(status_code=400, detail="Không thể xuất file âm thanh MP3 thành ảnh động GIF.")
        if duration > 30.0:
            raise HTTPException(status_code=400, detail="Đoạn cắt GIF tối đa 30 giây để file nhẹ và gửi bình luận mượt.")
        out_ext = ".gif"
    else:
        if payload.category == "mp3":
            raise HTTPException(status_code=400, detail="Không thể xuất file MP3 thành video MP4.")
        out_ext = ".mp4"

    dest_category = "mp3" if out_ext == ".mp3" else ("gif" if out_ext == ".gif" else "video")
    dest_dir = CATEGORY_DIRS[dest_category]

    if payload.output_name and payload.output_name.strip():
        base_name = sanitize_filename(payload.output_name.strip(), 100)
    else:
        s_tag = format_timestamp_tag(start_sec)
        e_tag = format_timestamp_tag(end_sec)
        base_name = f"{sanitize_filename(src.stem, 85)} [cut {s_tag}-{e_tag}]"

    dest = unique_dest_path(dest_dir, f"{base_name}{out_ext}")

    ffmpeg_bin = find_ffmpeg_path() or "ffmpeg"
    if out_ext == ".gif":
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", f"{start_sec:.3f}",
            "-t", f"{duration:.3f}",
            "-i", str(src),
            "-vf", "fps=15,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer",
            "-loop", "0",
            str(dest),
        ]
    elif out_ext == ".mp3":
        if payload.category == "mp3" and not payload.accurate:
            cmd = [
                ffmpeg_bin, "-y",
                "-ss", f"{start_sec:.3f}",
                "-t", f"{duration:.3f}",
                "-i", str(src),
                "-c", "copy",
                str(dest),
            ]
        else:
            cmd = [
                ffmpeg_bin, "-y",
                "-ss", f"{start_sec:.3f}",
                "-t", f"{duration:.3f}",
                "-i", str(src),
                "-vn",
                "-c:a", "libmp3lame",
                "-q:a", "2",
                str(dest),
            ]
    else:
        if payload.accurate:
            cmd = [
                ffmpeg_bin, "-y",
                "-ss", f"{start_sec:.3f}",
                "-i", str(src),
                "-t", f"{duration:.3f}",
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "20",
                "-c:a", "aac",
                "-b:a", "192k",
                "-movflags", "+faststart",
                str(dest),
            ]
        else:
            kf_pts = _probe_keyframe_pts(str(src), start_sec) if start_sec > 0.0 else None
            eff_start = kf_pts if (kf_pts is not None and 0.0 <= (start_sec - kf_pts) <= 15.0) else start_sec
            eff_dur = max(0.5, end_sec - eff_start)
            cmd = [
                ffmpeg_bin, "-y",
                "-ss", f"{eff_start:.3f}",
                "-t", f"{eff_dur:.3f}",
                "-i", str(src),
                "-c", "copy",
                "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart",
                str(dest),
            ]

    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        creationflags=creation_flags,
    )
    if proc.returncode != 0 or not dest.exists():
        if dest.exists():
            dest.unlink(missing_ok=True)
        err_tail = (proc.stderr or "").strip().splitlines()[-3:]
        raise HTTPException(
            status_code=500,
            detail="Cắt file thất bại: " + (" | ".join(err_tail) if err_tail else "FFmpeg error"),
        )

    stat = dest.stat()
    return {
        "category": dest_category,
        "name": dest.name,
        "ext": dest.suffix.lower().lstrip("."),
        "size_bytes": stat.st_size,
        "size": format_bytes(stat.st_size),
        "modified_at": datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m/%Y %H:%M"),
        "folder": f"downloads/{dest_category}",
    }


@app.get("/api/files")
def list_files(
    category: Literal["all", "video", "mp3", "gif", "subtitles", "thumbnails"] = Query(default="all"),
    q: str = Query(default=""),
) -> dict[str, Any]:
    search = q.strip().lower()
    counts = {"all": 0, "video": 0, "mp3": 0, "gif": 0, "subtitles": 0, "thumbnails": 0}
    files: list[dict[str, Any]] = []

    for cat, folder in CATEGORY_DIRS.items():
        allowed_exts = CATEGORY_EXTENSIONS[cat]
        for entry in folder.rglob("*"):
            if not entry.is_file() or entry.suffix.lower() not in allowed_exts:
                continue
            counts[cat] += 1
            counts["all"] += 1
            rel_name = entry.relative_to(folder).as_posix()
            if category != "all" and cat != category:
                continue
            if search and search not in rel_name.lower():
                continue
            stat = entry.stat()
            parent_rel = entry.parent.relative_to(folder).as_posix()
            folder_display = f"downloads/{cat}" if parent_rel == "." else f"downloads/{cat}/{parent_rel}"
            files.append(
                {
                    "category": cat,
                    "folder": folder_display,
                    "name": rel_name,
                    "display_name": entry.name,
                    "ext": entry.suffix.lower().lstrip("."),
                    "size_bytes": stat.st_size,
                    "size": format_bytes(stat.st_size),
                    "modified_at": datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m/%Y %H:%M"),
                    "mtime": stat.st_mtime,
                }
            )

    files.sort(key=lambda x: x["mtime"], reverse=True)
    return {"counts": counts, "files": files}


@app.get("/api/files/{category}/{filename:path}")
def serve_file(
    category: str,
    filename: str,
    download: bool = Query(default=False),
) -> FileResponse:
    target = safe_category_file(category, filename)
    ext = target.suffix.lower()
    if ext == ".mp3":
        media_type = "audio/mpeg"
    elif ext in {".jpg", ".jpeg"}:
        media_type = "image/jpeg"
    elif ext == ".png":
        media_type = "image/png"
    elif ext == ".gif":
        media_type = "image/gif"
    elif ext in {".srt", ".vtt"}:
        media_type = "text/plain; charset=utf-8"
    elif ext == ".webp":
        media_type = "image/webp"
    else:
        media_type = "video/mp4"

    if download:
        return FileResponse(path=target, filename=target.name, media_type="application/octet-stream")
    return FileResponse(path=target, media_type=media_type)


@app.delete("/api/files/{category}/{filename:path}")
def delete_file(category: str, filename: str) -> dict[str, str]:
    target = safe_category_file(category, filename)
    parent = target.parent
    target.unlink()
    # Clean up empty playlist subfolder if it's now empty
    base_dir = CATEGORY_DIRS[category].resolve()
    if parent.resolve() != base_dir:
        try:
            if not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass
    return {"deleted": filename, "category": category}


@app.post("/api/open-folder")
def open_download_folder(payload: OpenFolderRequest | None = None) -> dict[str, str]:
    cat = payload.category if payload else "root"
    target = DOWNLOAD_DIR if cat == "root" else CATEGORY_DIRS[cat]
    if os.name == "nt":
        os.startfile(str(target))
        return {"status": "opened", "path": str(target)}
    raise HTTPException(status_code=400, detail="Chỉ hỗ trợ mở thư mục trực tiếp trên Windows.")


# ==============================================================================
# AI AUTO-SUBTITLE (.SRT) & KARAOKE WORD-BY-WORD COLOR SWEEP STUDIO
# ==============================================================================


class KaraokeWord(BaseModel):
    w: str
    s: int
    e: int


class KaraokeLine(BaseModel):
    start_ms: int
    end_ms: int
    text: str
    words: list[KaraokeWord] = Field(default_factory=list)


class KaraokeTranscribeRequest(BaseModel):
    category: Literal["video", "mp3"] = "video"
    filename: str = Field(..., min_length=1, max_length=500)
    language: str = "auto"
    model: Literal["tiny", "base", "small"] = "base"
    music_mode: bool = False
    save_srt: bool = True


class KaraokeRenderRequest(BaseModel):
    category: Literal["video"] = "video"
    filename: str = Field(..., min_length=1, max_length=500)
    lines: list[KaraokeLine] | None = None
    language: str = "auto"
    model: Literal["tiny", "base", "small"] = "base"
    music_mode: bool = False
    effect: Literal["karaoke_sweep", "karaoke_pop", "subtitle", "beat_only"] = "karaoke_sweep"
    audio_mode: Literal["keep", "vocal_remove"] = "keep"
    highlight_color: str = "#FFE600"
    base_color: str = "#FFFFFF"
    outline_color: str = "#000000"
    position: Literal["bottom", "center", "top"] = "bottom"
    font_size: Literal["sm", "md", "lg", "xl"] = "md"
    save_srt: bool = True
    output_name: str | None = None


class KaraokeLoadSrtRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=500)


VOCAL_REMOVER_FILTER = (
    "[0:a]asplit=3[low][mid][high];"
    "[low]lowpass=f=180[bass];"
    "[mid]bandpass=f=1200:width_type=h:w=2200,stereotools=mlev=0.04:slev=1.15[mid_beat];"
    "[high]highpass=f=4000[air];"
    "[bass][mid_beat][air]amix=inputs=3:normalize=0,alimiter=limit=0.95[beat]"
)


def _update_ai_job(job_id: str, **kwargs: Any) -> None:
    with AI_JOBS_LOCK:
        if job_id in AI_JOBS:
            AI_JOBS[job_id].update(kwargs)
            AI_JOBS[job_id]["updated_at"] = time.time()


def _kill_ai_proc(job_id: str) -> None:
    proc = AI_PROCS.pop(job_id, None)
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass


def _probe_video_meta(media_path: Path) -> tuple[int, int, float]:
    """Return (width, height, duration_sec) using ffprobe (with safe fallbacks)."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        ff = find_ffmpeg_path()
        if ff:
            cand = Path(ff).with_name("ffprobe.exe")
            if cand.exists():
                ffprobe_bin = str(cand)
    w, h, dur = 1280, 720, 0.0
    if not ffprobe_bin:
        return w, h, dur
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v", "error",
                "-show_entries", "stream=width,height:format=duration",
                "-of", "json",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            check=False,
            creationflags=creation_flags,
        )
        if proc.returncode == 0 and proc.stdout:
            info = json.loads(proc.stdout)
            for st in info.get("streams") or []:
                if st.get("width") and st.get("height"):
                    w = int(st["width"])
                    h = int(st["height"])
                    break
            d_raw = (info.get("format") or {}).get("duration")
            if d_raw:
                dur = float(d_raw)
    except Exception:  # noqa: BLE001
        pass
    return w, h, dur


def _ensure_whisper_runtime(job_id: str, model_key: str, cancel_ev: threading.Event) -> tuple[Path, Path]:
    WHISPER_DIR.mkdir(parents=True, exist_ok=True)
    WHISPER_MODELS_DIR.mkdir(parents=True, exist_ok=True)

    exe_path = WHISPER_DIR / "whisper-cli.exe"
    if not exe_path.exists():
        _update_ai_job(job_id, status="running", stage="setup", progress=2.0, message="Lần đầu dùng AI: Đang tải lõi Whisper (~8.7 MB)...")
        zip_tmp = WHISPER_DIR / "whisper-bin-x64.zip.tmp"
        try:
            with requests.get(WHISPER_BIN_URL, headers=DEFAULT_HTTP_HEADERS, stream=True, timeout=(15, 60)) as resp:
                resp.raise_for_status()
                tot = int(resp.headers.get("Content-Length") or 0)
                dl = 0
                with zip_tmp.open("wb") as fh:
                    for ch in resp.iter_content(65536):
                        if cancel_ev.is_set():
                            raise _JobPaused()
                        if ch:
                            fh.write(ch)
                            dl += len(ch)
                            if tot > 0:
                                pct = round(2.0 + (dl / tot) * 8.0, 1)
                                _update_ai_job(job_id, progress=pct, message=f"Đang tải lõi Whisper ({format_bytes(dl)} / {format_bytes(tot)})...")
            with zipfile.ZipFile(zip_tmp, "r") as zf:
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    fname = Path(member.filename).name
                    if fname.lower().endswith((".exe", ".dll")):
                        (WHISPER_DIR / fname).write_bytes(zf.read(member))
        finally:
            zip_tmp.unlink(missing_ok=True)
        if not exe_path.exists():
            raise RuntimeError("Không tìm thấy whisper-cli.exe sau khi giải nén.")

    meta = WHISPER_MODELS[model_key]
    model_path = WHISPER_MODELS_DIR / meta["file"]
    if not model_path.exists() or model_path.stat().st_size < 10 * 1024 * 1024:
        _update_ai_job(
            job_id,
            status="running",
            stage="setup",
            progress=10.0,
            message=f"Lần đầu dùng mô hình {model_key}: Đang tải AI {meta['label']}...",
        )
        m_url = meta["url"]
        with requests.get(m_url, headers=DEFAULT_HTTP_HEADERS, stream=True, timeout=(15, 30), allow_redirects=True) as probe:
            probe.raise_for_status()
            final_url = probe.url
            cl = int(probe.headers.get("Content-Length") or 0)

        exact_sz = probe_range_support(final_url, {}, cl) if cl > 0 else None
        if exact_sz and exact_sz >= 5 * 1024 * 1024:
            def _on_m_prog(dl_b: int, tot_b: int, spd: float, _eta: float | None) -> None:
                pct = round(10.0 + (dl_b / tot_b) * 20.0, 1) if tot_b > 0 else 10.0
                spd_txt = f" • {format_bytes(spd)}/s" if spd > 0 else ""
                _update_ai_job(
                    job_id,
                    progress=pct,
                    message=f"Đang tải mô hình AI {model_key} ({format_bytes(dl_b)} / {format_bytes(tot_b)}){spd_txt}",
                )

            parallel_range_download(
                stream_url=final_url,
                headers={},
                dest_path=model_path,
                total_size=exact_sz,
                pause_ev=cancel_ev,
                on_progress=_on_m_prog,
                num_workers=8,
                chunk_size=4 * 1024 * 1024,
            )
        else:
            tmp_m = model_path.with_suffix(".bin.tmp")
            try:
                with requests.get(final_url, headers=DEFAULT_HTTP_HEADERS, stream=True, timeout=(15, 60)) as resp:
                    resp.raise_for_status()
                    tot = int(resp.headers.get("Content-Length") or 0)
                    dl = 0
                    with tmp_m.open("wb") as fh:
                        for ch in resp.iter_content(262144):
                            if cancel_ev.is_set():
                                raise _JobPaused()
                            if ch:
                                fh.write(ch)
                                dl += len(ch)
                                if tot > 0:
                                    pct = round(10.0 + (dl / tot) * 20.0, 1)
                                    _update_ai_job(job_id, progress=pct, message=f"Đang tải mô hình AI {model_key} ({format_bytes(dl)} / {format_bytes(tot)})...")
                os.replace(tmp_m, model_path)
            finally:
                tmp_m.unlink(missing_ok=True)

    return exe_path, model_path


def _extract_whisper_wav(job_id: str, src_path: Path, wav_path: Path, music_mode: bool, cancel_ev: threading.Event) -> None:
    ffmpeg_bin = find_ffmpeg_path() or "ffmpeg"
    cmd = [ffmpeg_bin, "-y", "-i", str(src_path), "-vn", "-ac", "1", "-ar", "16000"]
    if music_mode:
        # Vocal-band emphasis only on temp WAV fed to Whisper; original video audio stays untouched!
        cmd += ["-af", "highpass=f=140,lowpass=f=4200,dynaudnorm=f=150:g=15"]
    cmd += ["-c:a", "pcm_s16le", str(wav_path)]
    creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=creation_flags)
    AI_PROCS[job_id] = proc
    try:
        _, stderr = proc.communicate()
        if cancel_ev.is_set():
            raise _JobPaused()
        if proc.returncode != 0 or not wav_path.exists():
            raise RuntimeError(f"Không tách được âm thanh từ file: {(stderr or '')[-250:]}")
    finally:
        AI_PROCS.pop(job_id, None)


def _parse_whisper_json_to_lines(json_path: Path, max_words: int = 7, max_chars: int = 40) -> tuple[list[dict[str, Any]], str]:
    """Convert whisper-cli -ojf JSON into clean word-timed karaoke lines (merging UTF-8 BPE tokens)."""
    data = json.loads(json_path.read_text(encoding="utf-8"))
    detected_lang = (data.get("result") or {}).get("language") or ""
    raw_words: list[dict[str, Any]] = []

    for seg in data.get("transcription") or []:
        seg_text = (seg.get("text") or "").strip()
        if not seg_text:
            continue
        # Ignore pure non-speech hallucination markers
        if re.fullmatch(r"[\[\(].*[\]\)]", seg_text) and any(
            k in seg_text.lower() for k in ("blank_audio", "music", "âm nhạc", "applause", "silence", "vỗ tay", "nhạc")
        ):
            continue

        tokens = seg.get("tokens") or []
        seg_words: list[dict[str, Any]] = []
        cur_w = ""
        cur_s: int | None = None
        cur_e: int = 0

        for tok in tokens:
            t_txt = tok.get("text") or ""
            if not t_txt or (t_txt.startswith("[_") and t_txt.endswith("]")):
                continue
            # Ignore inline special brackets like [BLANK_AUDIO]
            if re.fullmatch(r"\s*\[[A-Z_ ]+\]\s*", t_txt):
                continue
            off = tok.get("offsets") or {}
            t_from = int(off.get("from", 0))
            t_to = int(off.get("to", t_from))

            starts_new = t_txt[0].isspace()
            cleaned = t_txt.strip()
            if not cleaned:
                continue

            if starts_new or not cur_w:
                if cur_w:
                    seg_words.append({"w": cur_w, "s": cur_s or 0, "e": max(cur_e, (cur_s or 0) + 60)})
                cur_w = cleaned
                cur_s = t_from
                cur_e = max(t_to, t_from + 60)
            else:
                # Continuation of multi-token Vietnamese word or attached punctuation
                cur_w += cleaned
                if cur_s is None:
                    cur_s = t_from
                cur_e = max(cur_e, t_to)

        if cur_w:
            seg_words.append({"w": cur_w, "s": cur_s or 0, "e": max(cur_e, (cur_s or 0) + 60)})

        # Fallback if tokens were missing: distribute evenly over segment offsets
        if not seg_words:
            seg_off = seg.get("offsets") or {}
            s_ms = int(seg_off.get("from", 0))
            e_ms = max(s_ms + 300, int(seg_off.get("to", s_ms + 1000)))
            parts = [p for p in seg_text.split() if p]
            if parts:
                total_ch = sum(max(1, len(p)) for p in parts)
                cur = s_ms
                for idx_p, p in enumerate(parts):
                    dur_p = int((e_ms - s_ms) * (max(1, len(p)) / total_ch))
                    end_p = e_ms if idx_p == len(parts) - 1 else max(cur + 60, cur + dur_p)
                    seg_words.append({"w": p, "s": cur, "e": end_p})
                    cur = end_p

        raw_words.extend(seg_words)

    # Group words into balanced 1-line karaoke phrases
    lines: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []

    def flush_buf() -> None:
        nonlocal buf
        if not buf:
            return
        line_start = buf[0]["s"]
        line_end = max(buf[-1]["e"], line_start + 250)
        # Ensure clean monotonic word timings inside [line_start, line_end]
        fixed_words: list[dict[str, Any]] = []
        cursor = line_start
        for i_w, wd in enumerate(buf):
            ws = max(cursor, wd["s"])
            if i_w + 1 < len(buf):
                next_s = buf[i_w + 1]["s"]
                we = max(ws + 60, min(wd["e"], max(next_s, ws + 60)))
            else:
                we = max(ws + 80, line_end)
            fixed_words.append({"w": wd["w"], "s": ws, "e": we})
            cursor = we
        line_end = max(line_end, fixed_words[-1]["e"])
        lines.append(
            {
                "start_ms": line_start,
                "end_ms": line_end,
                "text": " ".join(x["w"] for x in fixed_words),
                "words": fixed_words,
            }
        )
        buf = []

    for wd in raw_words:
        if buf:
            gap_ms = wd["s"] - buf[-1]["e"]
            cur_chars = sum(len(x["w"]) for x in buf) + len(buf)
            prev_ends_sent = buf[-1]["w"][-1] in ".!?…"
            if (
                gap_ms > 550
                or len(buf) >= max_words
                or (cur_chars + len(wd["w"]) > max_chars and len(buf) >= 2)
                or (prev_ends_sent and len(buf) >= 3)
            ):
                flush_buf()
        buf.append(wd)
    flush_buf()
    return lines, detected_lang


def _ms_to_srt_time(ms: int) -> str:
    ms = max(0, int(ms))
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    rem = ms % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{rem:03d}"


def _ms_to_ass_time(ms: int) -> str:
    ms = max(0, int(ms))
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    cs = (ms % 1000) // 10
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _hex_to_ass_color(hex_str: str, fallback: str = "&H00FFFFFF") -> str:
    h = (hex_str or "").strip().lstrip("#")
    if len(h) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", h):
        r, g, b = h[0:2], h[2:4], h[4:6]
        return f"&H00{b.upper()}{g.upper()}{r.upper()}"
    return fallback


def _build_srt_text(lines: list[dict[str, Any]]) -> str:
    blocks = []
    for idx, ln in enumerate(lines, start=1):
        txt = (ln.get("text") or "").strip()
        if not txt:
            continue
        blocks.append(f"{idx}\n{_ms_to_srt_time(ln['start_ms'])} --> {_ms_to_srt_time(ln['end_ms'])}\n{txt}\n")
    return "\n".join(blocks)


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def _build_ass_karaoke(
    lines: list[dict[str, Any]],
    video_w: int,
    video_h: int,
    effect: str,
    highlight_color: str,
    base_color: str,
    outline_color: str,
    position: str,
    font_size_key: str,
) -> str:
    play_w = max(360, video_w)
    play_h = max(360, video_h)
    base_dim = min(play_w, play_h)
    scale_map = {"sm": 0.056, "md": 0.072, "lg": 0.088, "xl": 0.105}
    font_px = max(24, int(base_dim * scale_map.get(font_size_key, 0.072)))
    outline_px = max(2.2, round(font_px * 0.068, 1))
    shadow_px = max(1.5, round(font_px * 0.042, 1))
    margin_v = max(28, int(play_h * 0.065))
    margin_h = max(24, int(play_w * 0.05))
    align_map = {"bottom": 2, "center": 5, "top": 8}
    alignment = align_map.get(position, 2)

    # In ASS Karaoke: PrimaryColour = filled/sung highlight color; SecondaryColour = unsung base color
    primary_c = _hex_to_ass_color(highlight_color, "&H0000E6FF")
    secondary_c = _hex_to_ass_color(base_color, "&H00FFFFFF")
    outline_c = _hex_to_ass_color(outline_color, "&H00000000")
    if effect == "subtitle":
        # Plain subtitle uses base_color as PrimaryColour
        primary_c = secondary_c

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_w}
PlayResY: {play_h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,Segoe UI,{font_px},{primary_c},{secondary_c},{outline_c},&H88000000,-1,0,0,0,100,100,0,0,1,{outline_px},{shadow_px},{alignment},{margin_h},{margin_h},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    tag = "\\kf" if effect == "karaoke_sweep" else ("\\k" if effect == "karaoke_pop" else "")
    dialogues: list[str] = []

    for ln in lines:
        text = (ln.get("text") or "").strip()
        if not text:
            continue
        s_ms = max(0, int(ln.get("start_ms", 0)))
        e_ms = max(s_ms + 150, int(ln.get("end_ms", s_ms + 1000)))

        if effect == "subtitle":
            body = _escape_ass_text(text)
        else:
            words = ln.get("words") or []
            # If user edited line text so it no longer matches cached words, redistribute timing proportionally!
            joined_words = " ".join(str(w.get("w", "")).strip() for w in words).strip()
            if not words or joined_words != text:
                parts = [p for p in text.split() if p]
                total_ch = sum(max(1, len(p)) for p in parts) or 1
                total_dur = max(150, e_ms - s_ms)
                words = []
                cur = s_ms
                for idx_p, p in enumerate(parts):
                    d_p = max(50, int(total_dur * (max(1, len(p)) / total_ch)))
                    end_p = e_ms if idx_p == len(parts) - 1 else min(e_ms, cur + d_p)
                    words.append({"w": p, "s": cur, "e": max(cur + 50, end_p)})
                    cur = end_p

            chunks: list[str] = []
            prev_end = s_ms
            for i_w, wd in enumerate(words):
                w_str = _escape_ass_text(str(wd.get("w", "")).strip())
                if not w_str:
                    continue
                ws = max(prev_end, int(wd.get("s", prev_end)))
                we = max(ws + 50, int(wd.get("e", ws + 120)))
                gap_cs = max(0, (ws - prev_end) // 10)
                if gap_cs >= 2:
                    chunks.append(f"{{{tag}{gap_cs}}}")
                dur_cs = max(5, (we - ws) // 10)
                sep = " " if i_w < len(words) - 1 else ""
                chunks.append(f"{{{tag}{dur_cs}}}{w_str}{sep}")
                prev_end = we
            body = "".join(chunks) or _escape_ass_text(text)

        dialogues.append(
            f"Dialogue: 0,{_ms_to_ass_time(s_ms)},{_ms_to_ass_time(e_ms)},Karaoke,,0,0,0,,{body}"
        )

    return header + "\n".join(dialogues) + "\n"


def _run_whisper_transcribe(
    job_id: str,
    src_path: Path,
    language: str,
    model_key: str,
    music_mode: bool,
    cancel_ev: threading.Event,
    prog_start: float = 30.0,
    prog_span: float = 65.0,
) -> tuple[list[dict[str, Any]], str]:
    exe_path, model_path = _ensure_whisper_runtime(job_id, model_key, cancel_ev)
    tmp_dir = Path(tempfile.mkdtemp(prefix="sms_whisp_"))
    try:
        _update_ai_job(job_id, stage="extract", progress=prog_start, message="Đang tách âm thanh để AI phân tích lời...")
        wav_path = tmp_dir / "audio.wav"
        _extract_whisper_wav(job_id, src_path, wav_path, music_mode, cancel_ev)

        out_prefix = tmp_dir / "transcript"
        threads = str(max(2, min(8, (os.cpu_count() or 4) - 1)))
        cmd = [
            str(exe_path),
            "-m", f"models/{model_path.name}",
            "-f", str(wav_path),
            "-l", language or "auto",
            "-ojf",
            "-pp",
            "-t", threads,
            "-of", str(out_prefix),
        ]
        _update_ai_job(job_id, stage="transcribe", progress=prog_start + 3.0, message=f"AI Whisper ({model_key}) đang nghe & căn từng chữ...")
        creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen(
            cmd,
            cwd=str(WHISPER_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creation_flags,
        )
        AI_PROCS[job_id] = proc
        stderr_tail: deque[str] = deque(maxlen=25)
        try:
            assert proc.stderr is not None
            for raw_ln in proc.stderr:
                if cancel_ev.is_set():
                    _kill_ai_proc(job_id)
                    raise _JobPaused()
                ln = raw_ln.strip()
                if ln:
                    stderr_tail.append(ln)
                m_pct = re.search(r"progress\s*=\s*(\d+)%", ln, flags=re.IGNORECASE)
                if m_pct:
                    w_pct = min(100, int(m_pct.group(1)))
                    disp = round(prog_start + 3.0 + (w_pct / 100.0) * (prog_span - 3.0), 1)
                    _update_ai_job(
                        job_id,
                        progress=disp,
                        message=f"AI Whisper ({model_key}) đang nhận diện lời & mốc từng chữ... {w_pct}%",
                    )
            proc.wait()
        finally:
            AI_PROCS.pop(job_id, None)

        if cancel_ev.is_set():
            raise _JobPaused()
        json_out = Path(f"{out_prefix}.json")
        if proc.returncode != 0 or not json_out.exists():
            raise RuntimeError("AI nhận diện thất bại: " + " | ".join(list(stderr_tail)[-3:]))

        lines, detected_lang = _parse_whisper_json_to_lines(json_out)
        if not lines:
            raise RuntimeError("AI không nghe thấy lời nói / giọng hát rõ ràng trong file này (thử bật 'Chế độ bài hát' hoặc chọn mô hình Small).")
        return lines, detected_lang
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _parse_sub_timestamp_ms(ts: str) -> int:
    """Parse SRT/VTT timestamp like 00:01:23,456 or 01:23.456 into milliseconds."""
    clean = ts.strip().replace(",", ".")
    parts = clean.split(":")
    try:
        if len(parts) == 3:
            h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
            return int(round((h * 3600 + m * 60 + s) * 1000))
        if len(parts) == 2:
            m, s = int(parts[0]), float(parts[1])
            return int(round((m * 60 + s) * 1000))
    except ValueError:
        pass
    return 0


def _parse_srt_or_vtt_to_lines(sub_path: Path) -> list[dict[str, Any]]:
    """Parse an existing .srt or .vtt subtitle file into editable Karaoke lines with proportional word timing."""
    raw = sub_path.read_text(encoding="utf-8-sig", errors="replace")
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n{2,}", raw.strip())
    lines: list[dict[str, Any]] = []
    time_re = re.compile(
        r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3})"
    )
    for blk in blocks:
        rows = [r.strip() for r in blk.split("\n") if r.strip()]
        if not rows:
            continue
        ts_idx = -1
        m = None
        for idx, r in enumerate(rows[:3]):
            m = time_re.search(r)
            if m:
                ts_idx = idx
                break
        if ts_idx < 0 or m is None:
            continue
        start_ms = _parse_sub_timestamp_ms(m.group(1))
        end_ms = _parse_sub_timestamp_ms(m.group(2))
        if end_ms <= start_ms:
            end_ms = start_ms + 1000
        text_rows = rows[ts_idx + 1 :]
        text = " ".join(text_rows)
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\{\\[^}]+\}", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        # Deduplicate consecutive identical cues common in YouTube auto-captions
        if lines and lines[-1]["text"] == text and abs(start_ms - lines[-1]["end_ms"]) < 400:
            lines[-1]["end_ms"] = max(lines[-1]["end_ms"], end_ms)
            continue
        tokens = [w for w in text.split(" ") if w]
        total_weight = sum(max(1, len(w)) for w in tokens) or 1
        span = max(100, end_ms - start_ms)
        cur = start_ms
        words: list[dict[str, Any]] = []
        for i, tok in enumerate(tokens):
            if i == len(tokens) - 1:
                w_end = end_ms
            else:
                dur = max(40, int(round(span * (max(1, len(tok)) / total_weight))))
                w_end = min(end_ms, cur + dur)
            words.append({"text": tok, "start_ms": cur, "end_ms": max(cur + 30, w_end)})
            cur = w_end
        lines.append({"start_ms": start_ms, "end_ms": end_ms, "text": text, "words": words})
    return lines


def _burn_karaoke_video(
    job_id: str,
    src_video: Path,
    ass_text: str | None,
    dest_video: Path,
    duration_sec: float,
    cancel_ev: threading.Event,
    prog_start: float = 55.0,
    prog_span: float = 44.0,
    audio_mode: str = "keep",
    beat_only: bool = False,
) -> None:
    ffmpeg_bin = find_ffmpeg_path() or "ffmpeg"
    work_dir = Path(tempfile.mkdtemp(prefix="sms_kara_"))
    try:
        if beat_only:
            cmd = [
                ffmpeg_bin, "-y",
                "-i", str(src_video.resolve()),
                "-filter_complex", VOCAL_REMOVER_FILTER,
                "-map", "0:v:0",
                "-map", "[beat]",
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "192k",
                "-movflags", "+faststart",
                "-progress", "pipe:1",
                "-nostats",
                str(dest_video.resolve()),
            ]
            stage_msg = "🎵 FFmpeg đang tách giọng ca sĩ thành Beat Karaoke (giữ nguyên video gốc)..."
        else:
            (work_dir / "karaoke.ass").write_text(ass_text or "", encoding="utf-8-sig")
            if audio_mode == "vocal_remove":
                cmd = [
                    ffmpeg_bin, "-y",
                    "-i", str(src_video.resolve()),
                    "-filter_complex", f"[0:v]ass=karaoke.ass[vout];{VOCAL_REMOVER_FILTER}",
                    "-map", "[vout]",
                    "-map", "[beat]",
                    "-c:v", "libx264",
                    "-preset", "veryfast",
                    "-crf", "19",
                    "-pix_fmt", "yuv420p",
                    "-c:a", "aac",
                    "-b:a", "192k",
                    "-movflags", "+faststart",
                    "-progress", "pipe:1",
                    "-nostats",
                    str(dest_video.resolve()),
                ]
                stage_msg = "🎤 FFmpeg đang tách giọng thành Beat & chạy chữ Karaoke lên video..."
            else:
                cmd = [
                    ffmpeg_bin, "-y",
                    "-i", str(src_video.resolve()),
                    "-vf", "ass=karaoke.ass",
                    "-c:v", "libx264",
                    "-preset", "veryfast",
                    "-crf", "19",
                    "-pix_fmt", "yuv420p",
                    "-c:a", "copy",
                    "-movflags", "+faststart",
                    "-progress", "pipe:1",
                    "-nostats",
                    str(dest_video.resolve()),
                ]
                stage_msg = "FFmpeg đang chạy màu chữ Karaoke đè lên video..."
        _update_ai_job(job_id, stage="render", progress=prog_start, message=stage_msg)
        creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen(
            cmd,
            cwd=str(work_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creation_flags,
        )
        AI_PROCS[job_id] = proc
        stderr_buf: deque[str] = deque(maxlen=20)

        def _drain_err() -> None:
            if proc.stderr:
                for line in proc.stderr:
                    if line.strip():
                        stderr_buf.append(line.strip())

        t_err = threading.Thread(target=_drain_err, daemon=True)
        t_err.start()
        try:
            assert proc.stdout is not None
            last_upd = 0.0
            for raw_ln in proc.stdout:
                if cancel_ev.is_set():
                    _kill_ai_proc(job_id)
                    raise _JobPaused()
                ln = raw_ln.strip()
                if ln.startswith("out_time_us=") or ln.startswith("out_time_ms="):
                    try:
                        us = int(ln.split("=", 1)[1])
                        sec = us / 1_000_000.0
                        now_t = time.monotonic()
                        if duration_sec > 0 and (now_t - last_upd >= 0.35):
                            last_upd = now_t
                            pct = min(99.5, (sec / duration_sec) * 100.0)
                            disp = round(prog_start + (pct / 100.0) * prog_span, 1)
                            lbl = "🎵 Đang tách giọng Beat..." if beat_only else "🎤 Đang xuất video Karaoke..."
                            _update_ai_job(
                                job_id,
                                progress=disp,
                                message=f"{lbl} {pct:.1f}% ({format_duration(sec)} / {format_duration(duration_sec)})",
                            )
                    except ValueError:
                        pass
            proc.wait()
            t_err.join(timeout=2)
        finally:
            AI_PROCS.pop(job_id, None)

        if cancel_ev.is_set():
            dest_video.unlink(missing_ok=True)
            raise _JobPaused()
        if proc.returncode != 0 or not dest_video.exists() or dest_video.stat().st_size < 1024:
            dest_video.unlink(missing_ok=True)
            raise RuntimeError("Xuất video Karaoke/Beat thất bại: " + " | ".join(list(stderr_buf)[-3:]))
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


@app.get("/api/karaoke/models")
def karaoke_models_status() -> dict[str, Any]:
    exe_ready = (WHISPER_DIR / "whisper-cli.exe").exists()
    models = []
    for key, meta in WHISPER_MODELS.items():
        mpath = WHISPER_MODELS_DIR / meta["file"]
        models.append(
            {
                "key": key,
                "label": meta["label"],
                "size_mb": meta["size_mb"],
                "installed": mpath.exists() and mpath.stat().st_size > 10 * 1024 * 1024,
            }
        )
    return {"whisper_ready": exe_ready, "models": models}


@app.get("/api/karaoke/existing-subs")
def karaoke_existing_subs(filename: str = "") -> dict[str, Any]:
    """List existing .srt/.vtt subtitles in downloads/subtitles/ with smart relevance matching for a video."""
    base_stem = Path(filename).stem.lower() if filename else ""
    vid_id_match = re.search(r"\[([A-Za-z0-9_-]{6,20})\]", filename or "")
    vid_id = vid_id_match.group(1).lower() if vid_id_match else ""
    stem_tokens = {tok for tok in re.split(r"[^a-z0-9à-ỹ]+", base_stem) if len(tok) >= 3}

    items: list[dict[str, Any]] = []
    if SUBTITLE_DIR.exists():
        for p in SUBTITLE_DIR.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in {".srt", ".vtt"}:
                continue
            rel = p.relative_to(SUBTITLE_DIR).as_posix()
            low = rel.lower()
            score = 0
            if vid_id and vid_id in low:
                score += 100
            if base_stem and base_stem[:25] in low:
                score += 60
            if stem_tokens:
                sub_tokens = {tok for tok in re.split(r"[^a-z0-9à-ỹ]+", low) if len(tok) >= 3}
                score += len(stem_tokens & sub_tokens) * 10
            st = p.stat()
            items.append(
                {
                    "filename": rel,
                    "size": format_bytes(st.st_size),
                    "mtime": st.st_mtime,
                    "score": score,
                    "recommended": score >= 20,
                }
            )
    items.sort(key=lambda x: (x["score"], x["mtime"]), reverse=True)
    return {"items": items[:40], "recommended_count": sum(1 for x in items if x["recommended"])}


@app.post("/api/karaoke/load-srt")
def karaoke_load_srt(payload: KaraokeLoadSrtRequest) -> dict[str, Any]:
    sub_path = safe_category_file("subtitles", payload.filename)
    if sub_path.suffix.lower() not in {".srt", ".vtt"}:
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ file phụ đề .srt hoặc .vtt.")
    lines = _parse_srt_or_vtt_to_lines(sub_path)
    if not lines:
        raise HTTPException(status_code=400, detail="File phụ đề không có dòng lời hợp lệ.")
    return {"filename": payload.filename, "lines": lines, "count": len(lines)}


@app.post("/api/karaoke/transcribe")
def start_karaoke_transcribe(payload: KaraokeTranscribeRequest) -> dict[str, Any]:
    require_ffmpeg_or_raise()
    src = safe_category_file(payload.category, payload.filename)
    job_id = uuid.uuid4().hex[:10]
    cancel_ev = threading.Event()
    AI_CANCEL_EVENTS[job_id] = cancel_ev
    job = {
        "id": job_id,
        "mode": "transcribe",
        "status": "running",
        "stage": "init",
        "progress": 1.0,
        "message": "Đang khởi tạo AI nhận diện giọng nói...",
        "lines": [],
        "detected_language": "",
        "srt_filename": None,
        "output_video_filename": None,
        "error": None,
        "updated_at": time.time(),
    }
    with AI_JOBS_LOCK:
        if len(AI_JOBS) > 40:
            AI_JOBS.clear()
        AI_JOBS[job_id] = job

    def _worker() -> None:
        try:
            lines, det_lang = _run_whisper_transcribe(
                job_id=job_id,
                src_path=src,
                language=payload.language,
                model_key=payload.model,
                music_mode=payload.music_mode,
                cancel_ev=cancel_ev,
                prog_start=25.0,
                prog_span=72.0,
            )
            srt_name = None
            if payload.save_srt:
                srt_text = _build_srt_text(lines)
                dest_srt = unique_dest_path(SUBTITLE_DIR, f"{sanitize_filename(src.stem, 90)} [AI].srt")
                dest_srt.write_text(srt_text, encoding="utf-8")
                srt_name = dest_srt.name
            _update_ai_job(
                job_id,
                status="done",
                stage="done",
                progress=100.0,
                lines=lines,
                detected_language=det_lang,
                srt_filename=srt_name,
                message=(
                    f"✅ Đã nhận diện {len(lines)} câu lời ({det_lang or payload.language})!"
                    + (f" Đã lưu phụ đề {srt_name}" if srt_name else "")
                ),
            )
        except _JobPaused:
            _update_ai_job(job_id, status="cancelled", message="Đã hủy tác vụ AI.")
        except Exception as exc:  # noqa: BLE001
            _update_ai_job(job_id, status="error", message="Nhận diện AI thất bại.", error=str(exc))
        finally:
            AI_CANCEL_EVENTS.pop(job_id, None)

    threading.Thread(target=_worker, daemon=True).start()
    return dict(job)


@app.post("/api/karaoke/render")
def start_karaoke_render(payload: KaraokeRenderRequest) -> dict[str, Any]:
    require_ffmpeg_or_raise()
    src = safe_category_file(payload.category, payload.filename)
    job_id = uuid.uuid4().hex[:10]
    cancel_ev = threading.Event()
    AI_CANCEL_EVENTS[job_id] = cancel_ev
    job = {
        "id": job_id,
        "mode": "render",
        "status": "running",
        "stage": "init",
        "progress": 1.0,
        "message": "Đang chuẩn bị tạo video Karaoke...",
        "lines": [],
        "detected_language": "",
        "srt_filename": None,
        "output_video_filename": None,
        "error": None,
        "updated_at": time.time(),
    }
    with AI_JOBS_LOCK:
        if len(AI_JOBS) > 40:
            AI_JOBS.clear()
        AI_JOBS[job_id] = job

    def _worker() -> None:
        try:
            vid_w, vid_h, dur_sec = _probe_video_meta(src)
            det_lang = payload.language
            is_beat_only = payload.effect == "beat_only"
            lines: list[dict[str, Any]] = []
            srt_name = None
            ass_text: str | None = None

            if is_beat_only:
                render_start = 5.0
                render_span = 93.0
                tag = "[Beat]"
            else:
                if payload.lines and len(payload.lines) > 0:
                    lines = [ln.model_dump() for ln in payload.lines]
                    render_start = 10.0
                    render_span = 88.0
                else:
                    lines, det_lang = _run_whisper_transcribe(
                        job_id=job_id,
                        src_path=src,
                        language=payload.language,
                        model_key=payload.model,
                        music_mode=payload.music_mode,
                        cancel_ev=cancel_ev,
                        prog_start=20.0,
                        prog_span=35.0,
                    )
                    render_start = 56.0
                    render_span = 42.0

                if payload.save_srt:
                    srt_text = _build_srt_text(lines)
                    dest_srt = unique_dest_path(SUBTITLE_DIR, f"{sanitize_filename(src.stem, 90)} [Karaoke].srt")
                    dest_srt.write_text(srt_text, encoding="utf-8")
                    srt_name = dest_srt.name

                ass_text = _build_ass_karaoke(
                    lines=lines,
                    video_w=vid_w,
                    video_h=vid_h,
                    effect=payload.effect,
                    highlight_color=payload.highlight_color,
                    base_color=payload.base_color,
                    outline_color=payload.outline_color,
                    position=payload.position,
                    font_size_key=payload.font_size,
                )
                if payload.audio_mode == "vocal_remove":
                    tag = "[Karaoke Beat]" if payload.effect != "subtitle" else "[Beat Sub]"
                else:
                    tag = "[Karaoke]" if payload.effect != "subtitle" else "[Vietsub]"

            if payload.output_name and payload.output_name.strip():
                out_base = sanitize_filename(payload.output_name.strip(), 100)
            else:
                out_base = f"{sanitize_filename(src.stem, 85)} {tag}"
            dest_vid = unique_dest_path(VIDEO_DIR, f"{out_base}.mp4")

            _burn_karaoke_video(
                job_id=job_id,
                src_video=src,
                ass_text=ass_text,
                dest_video=dest_vid,
                duration_sec=dur_sec,
                cancel_ev=cancel_ev,
                prog_start=render_start,
                prog_span=render_span,
                audio_mode="vocal_remove" if is_beat_only else payload.audio_mode,
                beat_only=is_beat_only,
            )

            done_kind = "video Beat Karaoke" if (is_beat_only or payload.audio_mode == "vocal_remove") else "video Karaoke"
            _update_ai_job(
                job_id,
                status="done",
                stage="done",
                progress=100.0,
                lines=lines,
                detected_language=det_lang,
                srt_filename=srt_name,
                output_video_filename=dest_vid.name,
                output_video_size=format_bytes(dest_vid.stat().st_size),
                message=f"✅ Xong! Đã lưu {done_kind} \"{dest_vid.name}\" ({format_bytes(dest_vid.stat().st_size)}) vào downloads/video/"
                + (f" • phụ đề {srt_name}" if srt_name else ""),
            )
        except _JobPaused:
            _update_ai_job(job_id, status="cancelled", message="Đã hủy tạo video Karaoke.")
        except Exception as exc:  # noqa: BLE001
            _update_ai_job(job_id, status="error", message="Tạo video Karaoke thất bại.", error=str(exc))
        finally:
            AI_CANCEL_EVENTS.pop(job_id, None)

    threading.Thread(target=_worker, daemon=True).start()
    return dict(job)


@app.get("/api/karaoke/jobs/{job_id}")
def get_karaoke_job(job_id: str) -> dict[str, Any]:
    with AI_JOBS_LOCK:
        job = AI_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ AI.")
        return dict(job)


@app.post("/api/karaoke/jobs/{job_id}/cancel")
def cancel_karaoke_job(job_id: str) -> dict[str, str]:
    ev = AI_CANCEL_EVENTS.get(job_id)
    if ev:
        ev.set()
    _kill_ai_proc(job_id)
    _update_ai_job(job_id, status="cancelled", message="Đã hủy tác vụ AI.")
    return {"status": "cancelled"}


if __name__ == "__main__":
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
