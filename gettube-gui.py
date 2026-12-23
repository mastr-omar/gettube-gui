#!/usr/bin/env python3
"""
gettube-gui.py (v3.0.0) - Standalone PyQt6 desktop downloader for YouTube,
YouTube Music, Channel Backups, and yt-dlp supported sites.

Major v3.0 upgrades over v2.5.5:
- Unified, deduplicated download engine with throttled UI progress updates (~10 Hz)
- Global progress dashboard: overall %, completed/total, combined speed, live ETA
- Multi-URL Batch Queue (add, reorder, import/export .txt, run sequentially)
- One-click 'Retry Failed' button + smart exponential backoff & permanent-error detection
- In-session resume tracking (Pause/Resume skips completed items even with Archive off)
- Automatic fetching of unloaded lazy channel sections when starting download
- Accurate prefix-safe disk byte accounting (separates active partial vs final media bytes)
- Preview tree shows Duration, Archived badges, live Search/Filter, Invert/Unarchived select,
  Expand/Collapse All, and right-click Context Menu
- Multi-format video (mp4/mkv/webm/auto) & audio (mp3/m4a/opus/flac/wav + bitrate)
- Subtitles (langs, auto-subs, embed/SRT), Chapters (embed/split), Metadata, SponsorBlock
- Custom filename template presets & single-video time-range clipping (e.g. 01:30-03:45)
- Network controls: Engine selector (auto/native/aria2c), Proxy, Speed Limit, cookies.txt
- Channel 'streams' & 'playlists' support + preserved original numbering when skipping archived
- Persistent JSON settings (~/.config/gettube/settings.json) and Dark/Light/System theme
- Pure-Python core importable cleanly without PyQt6 for automated testing
- Built-in --install, --version, yt-dlp updater, timestamped saveable Events log
"""

__version__ = "3.0.0"

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlparse

APP_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#FF2A2A"/>
      <stop offset="100%" stop-color="#C60000"/>
    </linearGradient>
  </defs>
  <rect x="8" y="20" width="112" height="88" rx="24" ry="24" fill="url(#g)"/>
  <path d="M55 40h18v26h15L64 90 40 66h15V40z" fill="#FFFFFF"/>
</svg>
"""

MEDIA_EXCLUDED_SUFFIXES = (
    ".aria2",
    ".txt",
    ".jpg",
    ".jpeg",
    ".webp",
    ".png",
    ".json",
    ".description",
    ".srt",
    ".vtt",
    ".ass",
    ".lrc",
    ".info.json",
    ".live_chat.json",
)
TEMP_SUFFIXES = (".part", ".ytdl", ".temp", ".aria2")
FINAL_MEDIA_SUFFIXES = (
    ".mp4",
    ".mkv",
    ".webm",
    ".mov",
    ".avi",
    ".flv",
    ".mp3",
    ".m4a",
    ".opus",
    ".ogg",
    ".flac",
    ".wav",
    ".aac",
)

PERMANENT_ERROR_PATTERNS = (
    "video unavailable",
    "private video",
    "this video has been removed",
    "this video is no longer available",
    "account associated with this video has been terminated",
    "copyright claim",
    "members-only content",
    "join this channel to get access",
    "unsupported url",
    "is not a valid url",
    "does not exist",
    "404",
    "this live event will begin",
    "premieres in",
)

AUDIO_BITRATES = ["0", "320", "256", "192", "128", "96"]
AUDIO_FORMATS = ["mp3", "m4a", "opus", "flac", "wav"]
VIDEO_CONTAINERS = ["mp4", "mkv", "webm", "auto"]
FILENAME_PRESETS = [
    "{index} - {title}",
    "{title}",
    "{date} - {title}",
    "{uploader} - {title}",
    "{index} - {uploader} - {title}",
    "{title} [{id}]",
]

DEFAULT_SETTINGS: Dict[str, Any] = {
    "dest": str(Path.home() / "Videos"),
    "mode": "video",
    "ch_type": "videos",
    "quality": "best",
    "container": "mp4",
    "audio_only": False,
    "audio_format": "mp3",
    "audio_bitrate": "0",
    "jobs": 2,
    "connections": 4,
    "engine": "auto",
    "cookies_browser": "None",
    "cookie_file": "",
    "proxy": "",
    "speed_limit_kbps": 0,
    "max_retries": 3,
    "force_infinite": False,
    "number": True,
    "subfolder": True,
    "use_archive": True,
    "embed_cover": True,
    "embed_metadata": True,
    "embed_chapters": False,
    "split_chapters": False,
    "description": False,
    "subtitles": False,
    "auto_subs": False,
    "embed_subs": True,
    "sub_langs": "en",
    "sponsorblock": "none",
    "filename_template": "{index} - {title}",
    "max_filename_len": 80,
    "date_after": "",
    "date_before": "",
    "theme": "system",
    "settings_minimized": False,
    "window_w": 1120,
    "window_h": 760,
}


# ── Dependency Checks & Desktop Installer ────────────────────────────────────

def check_missing_deps() -> List[Tuple[str, str]]:
    """Check required dependencies; return list of (name, reason)."""
    missing = []
    try:
        import PyQt6  # noqa: F401
    except ImportError:
        missing.append(("PyQt6", "Required for the GUI window"))

    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        missing.append(("yt-dlp", "Required to fetch and download videos"))

    if not shutil.which("ffmpeg"):
        missing.append(("ffmpeg", "Required to merge video/audio, convert audio, and embed metadata/subtitles"))

    return missing


def detect_install_hint(missing_names: List[str]) -> str:
    """Return the right install command for Arch, Debian/Ubuntu, or Fedora."""
    if shutil.which("pacman"):
        pkg_map = {"PyQt6": "python-pyqt6", "yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg"}
        pkgs = " ".join(pkg_map[m] for m in missing_names if m in pkg_map)
        return f"sudo pacman -S {pkgs}"
    if shutil.which("apt"):
        pkg_map = {"PyQt6": "python3-pyqt6", "yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg"}
        pkgs = " ".join(pkg_map[m] for m in missing_names if m in pkg_map)
        return f"sudo apt install {pkgs}"
    if shutil.which("dnf"):
        pkg_map = {"PyQt6": "python3-pyqt6", "yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg"}
        pkgs = " ".join(pkg_map[m] for m in missing_names if m in pkg_map)
        return f"sudo dnf install {pkgs}"
    return "pip install PyQt6 yt-dlp   (and install ffmpeg via your package manager)"


def install_desktop_app() -> None:
    """Install gettube-gui, its SVG icon, and .desktop entry into ~/.local (no sudo needed)."""
    src = Path(__file__).resolve()
    bin_dir = Path.home() / ".local" / "bin"
    icon_dir = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    app_dir = Path.home() / ".local" / "share" / "applications"

    bin_dir.mkdir(parents=True, exist_ok=True)
    icon_dir.mkdir(parents=True, exist_ok=True)
    app_dir.mkdir(parents=True, exist_ok=True)

    target_bin = bin_dir / "gettube-gui"
    target_icon = icon_dir / "gettube-gui.svg"
    target_desktop = app_dir / "gettube-gui.desktop"

    shutil.copy2(src, target_bin)
    target_bin.chmod(target_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    target_icon.write_text(APP_ICON_SVG, encoding="utf-8")

    desktop_content = f"""[Desktop Entry]
Type=Application
Name=gettube
GenericName=Media Downloader
Comment=Download videos, playlists, audio, subtitles, and channel backups (v{__version__})
Exec={target_bin}
Icon={target_icon}
Terminal=false
Categories=Network;AudioVideo;
StartupWMClass=gettube-gui
StartupNotify=true
"""
    target_desktop.write_text(desktop_content, encoding="utf-8")

    print(f"✔ Installed script : {target_bin}")
    print(f"✔ Installed icon   : {target_icon}")
    print(f"✔ Installed menu   : {target_desktop}")

    missing = check_missing_deps()
    if missing:
        names = [m[0] for m in missing]
        cmd = detect_install_hint(names)
        print("\n[!] Error: Missing required dependencies:")
        for name, reason in missing:
            print(f"    - {name}: {reason}")
        print(f"\nPlease install them by running:\n    {cmd}\n")
        sys.exit(1)

    print("✔ All required dependencies are installed.")
    print("Note: 'gettube' should now appear in your application menu.")
    sys.exit(0)


# ── Pure-Python Core Helpers (importable & testable without PyQt6) ───────────

def get_config_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "gettube" / "settings.json"


def load_settings(path: Optional[Path] = None) -> Dict[str, Any]:
    cfg = dict(DEFAULT_SETTINGS)
    p = path or get_config_path()
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in DEFAULT_SETTINGS:
                    if k in data:
                        cfg[k] = data[k]
        except (OSError, ValueError):
            pass
    return cfg


def save_settings(cfg: Dict[str, Any], path: Optional[Path] = None) -> bool:
    p = path or get_config_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {k: cfg.get(k, v) for k, v in DEFAULT_SETTINGS.items()}
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return True
    except OSError:
        return False


def normalize_url(raw: str) -> str:
    """Prepend https:// if the user pasted a bare domain/www URL."""
    url = raw.strip()
    if not url:
        return ""
    if re.match(r"^https?://", url, re.IGNORECASE):
        return url
    if re.match(
        r"^(www\.|m\.|music\.)?(youtube\.com|youtu\.be|vimeo\.com|tiktok\.com|twitter\.com|x\.com|soundcloud\.com|dailymotion\.com|twitch\.tv|facebook\.com|instagram\.com|reddit\.com|bilibili\.com)/",
        url,
        re.IGNORECASE,
    ) or url.lower().startswith("www."):
        return f"https://{url}"
    return url


def parse_batch_urls(text: str) -> List[str]:
    """Extract normalized, deduplicated URLs from multiline/freeform text (ignores # comments)."""
    seen: Set[str] = set()
    result: List[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        url = normalize_url(line)
        if url.startswith(("http://", "https://")) and url not in seen:
            seen.add(url)
            result.append(url)
    return result


def sanitize(name: str, max_len: int = 80, fallback: str = "Untitled") -> str:
    """Sanitize a filename component while preserving Arabic/Unicode characters cleanly."""
    if not name:
        return fallback
    # Strip bidi/zero-width control characters that break paths or terminals
    cleaned = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", str(name))
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".")
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip().strip(".")
    return cleaned if cleaned else fallback


def format_filename(
    template: str,
    title: str,
    index: int = 0,
    pad_width: int = 2,
    use_number: bool = True,
    max_len: int = 80,
    vid_id: str = "",
    uploader: str = "",
    upload_date: str = "",
) -> str:
    """Build a safe base filename (without extension) from a template preset."""
    tpl = (template or "{index} - {title}").strip()
    idx_str = f"{index:0{max(2, pad_width)}d}" if index > 0 else ""
    safe_title = sanitize(title, max_len=max_len)
    safe_uploader = sanitize(uploader, max_len=36, fallback="") if uploader else ""
    safe_date = re.sub(r"[^0-9-]", "", upload_date or "")[:10]
    if re.fullmatch(r"\d{8}", safe_date):
        safe_date = f"{safe_date[:4]}-{safe_date[4:6]}-{safe_date[6:8]}"
    safe_id = sanitize(vid_id, max_len=24, fallback="") if vid_id and vid_id != "N/A" else ""

    if not use_number:
        # Remove leading {index} token cleanly when numbering is disabled
        tpl = re.sub(r"^\s*\{index\}\s*[-_.]*\s*", "", tpl)
        if not tpl:
            tpl = "{title}"

    # Support safe string replacement (never raise KeyError on arbitrary braces)
    rendered = tpl
    rendered = rendered.replace("{index}", idx_str)
    rendered = rendered.replace("{title}", safe_title)
    rendered = rendered.replace("{id}", safe_id)
    rendered = rendered.replace("{uploader}", safe_uploader)
    rendered = rendered.replace("{date}", safe_date)

    # Clean dangling separators when optional tokens like {date} or {uploader} are empty
    rendered = re.sub(r"\[\s*\]", "", rendered)
    rendered = re.sub(r"\(\s*\)", "", rendered)
    rendered = re.sub(r"^\s*[-_.]+\s*", "", rendered)
    rendered = re.sub(r"\s*[-_.]+\s*$", "", rendered)
    rendered = re.sub(r"\s*-\s*-\s*", " - ", rendered)
    rendered = sanitize(rendered, max_len=max(max_len + 24, 100), fallback=safe_title)
    return rendered


def fmt_speed(bps: Optional[float]) -> str:
    if not bps or bps <= 0:
        return "0.0 B/s"
    val = float(bps)
    for unit in ("B/s", "KiB/s", "MiB/s", "GiB/s"):
        if val < 1024.0 or unit == "GiB/s":
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return "0.0 B/s"


def fmt_bytes(size: Optional[float]) -> str:
    if not size or size <= 0:
        return "—"
    val = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if val < 1024.0 or unit == "TiB":
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return "—"


def fmt_duration(seconds: Optional[float]) -> str:
    if not seconds or seconds <= 0:
        return "—"
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def fmt_eta(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0 or seconds > 99 * 3600:
        return "—"
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h{m:02d}m"
    if m > 0:
        return f"{m:02d}:{s:02d}"
    return f"{s}s"


def parse_timestamp(ts: str) -> Optional[float]:
    """Parse HH:MM:SS, MM:SS, or raw seconds string into float seconds."""
    s = ts.strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    parts = s.split(":")
    if len(parts) not in (2, 3) or not all(re.fullmatch(r"\d+(\.\d+)?", p) for p in parts):
        return None
    nums = [float(p) for p in parts]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] * 3600 + nums[1] * 60 + nums[2]


def parse_clip_range(spec: str) -> Optional[Tuple[float, float]]:
    """Parse '01:30-03:45' into (start_sec, end_sec); returns None if empty or invalid."""
    raw = (spec or "").strip()
    if not raw or "-" not in raw:
        return None
    left, right = raw.split("-", 1)
    start = parse_timestamp(left)
    end = parse_timestamp(right)
    if start is None or end is None or end <= start:
        return None
    return (start, end)


def is_yt_music(url: str) -> bool:
    return "music.youtube.com" in url.lower()


def is_youtube_url(url: str) -> bool:
    host = urlparse(normalize_url(url)).netloc.lower()
    return any(d in host for d in ("youtube.com", "youtu.be"))


def is_channel_url(url: str) -> bool:
    return bool(re.search(r"youtube\.com/(@|channel/|c/|user/)", url, re.IGNORECASE))


def is_playlist_url(url: str) -> bool:
    low = url.lower()
    return "list=" in low and "/playlist" in low


def has_embedded_playlist(url: str) -> bool:
    """True for watch?v=...&list=... URLs so UI can hint the user."""
    parsed = urlparse(normalize_url(url))
    qs = parse_qs(parsed.query)
    return "list" in qs and "/playlist" not in parsed.path.lower()


def format_index_ranges(indices: Iterable[int]) -> str:
    nums = sorted({int(i) for i in indices})
    if not nums:
        return ""
    ranges = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = n
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)


def parse_index_ranges(spec: str) -> Set[int]:
    res: Set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            if bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                a, b = int(bounds[0].strip()), int(bounds[1].strip())
                if a <= b:
                    res.update(range(a, b + 1))
        elif part.isdigit():
            res.add(int(part))
    return res


def base_channel_url(raw_url: str) -> str:
    parsed = urlparse(normalize_url(raw_url))
    path = parsed.path.rstrip("/")
    path = re.sub(
        r"/(videos|shorts|streams|playlists|featured|community|podcasts|releases|live)$",
        "",
        path,
        flags=re.IGNORECASE,
    )
    return f"{parsed.scheme or 'https'}://{parsed.netloc or 'www.youtube.com'}{path}"


def build_format(quality: str, audio_only: bool, container: str = "mp4") -> str:
    if audio_only:
        return "bestaudio/best"
    q = (quality or "best").lower().strip()
    c = (container or "mp4").lower().strip()
    if q == "worst":
        return "worstvideo+worstaudio/worst"
    if q == "best":
        if c == "mp4":
            return "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
        if c == "webm":
            return "bestvideo[ext=webm]+bestaudio[ext=webm]/bestvideo+bestaudio/best"
        return "bestvideo+bestaudio/best"
    if q.isdigit():
        if c == "mp4":
            return (
                f"bestvideo[height<={q}][ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={q}]+bestaudio/"
                f"bestvideo[width<={q}][height>{q}]+bestaudio/"
                f"best[height<={q}]/best"
            )
        if c == "webm":
            return (
                f"bestvideo[height<={q}][ext=webm]+bestaudio[ext=webm]/"
                f"bestvideo[height<={q}]+bestaudio/"
                f"bestvideo[width<={q}][height>{q}]+bestaudio/"
                f"best[height<={q}]/best"
            )
        return (
            f"bestvideo[height<={q}]+bestaudio/"
            f"bestvideo[width<={q}][height>{q}]+bestaudio/"
            f"best[height<={q}]/best"
        )
    return "bestvideo+bestaudio/best"


def estimate_bytes_by_quality(
    duration_sec: float,
    quality: str,
    audio_only: bool,
    audio_format: str = "mp3",
    audio_bitrate: str = "0",
) -> int:
    if not duration_sec or duration_sec <= 0:
        return 0
    if audio_only:
        af = (audio_format or "mp3").lower()
        if af in ("flac", "wav"):
            kbps = 900 if af == "flac" else 1411
        elif audio_bitrate and audio_bitrate.isdigit() and int(audio_bitrate) > 0:
            kbps = int(audio_bitrate)
        else:
            kbps = 192 if af == "mp3" else 160
        return int((kbps * 1000 / 8.0) * duration_sec)
    q = (quality or "best").lower().strip()
    bitrate_kbps = {
        "2160": 14000,
        "1440": 7500,
        "1080": 3200,
        "720": 1600,
        "480": 900,
        "360": 500,
        "worst": 250,
        "best": 4500,
    }.get(q, 3200)
    return int((bitrate_kbps * 1000 / 8.0) * duration_sec)


def extract_stream_size(
    info: Dict[str, Any],
    quality: str = "best",
    audio_only: bool = False,
    audio_format: str = "mp3",
    audio_bitrate: str = "0",
) -> int:
    dur = float(info.get("duration") or 0)
    size = info.get("filesize") or info.get("filesize_approx") or 0
    if size and size > 0:
        return int(size)
    req = info.get("requested_formats") or []
    if req:
        total = 0
        for fmt in req:
            fs = fmt.get("filesize") or fmt.get("filesize_approx") or 0
            if not fs and dur > 0:
                tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr") or 0
                if tbr > 0:
                    fs = (tbr * 1000 / 8.0) * dur
            total += int(fs)
        if total > 0:
            return total
    tbr = info.get("tbr") or info.get("vbr") or info.get("abr") or 0
    if tbr > 0 and dur > 0:
        return int((tbr * 1000 / 8.0) * dur)
    return estimate_bytes_by_quality(dur, quality, audio_only, audio_format, audio_bitrate)


def _matches_base_name(filename: str, base_name: str) -> bool:
    """Prefix-safe match: '01 - Foo' matches '01 - Foo.mp4' or '01 - Foo.f137.mp4.part' NOT '01 - Foo 2.mp4'."""
    return filename == base_name or filename.startswith(base_name + ".")


def disk_bytes(item_dir: Path, base_name: str, include_partial: bool = True) -> int:
    """Measure bytes on disk belonging strictly to base_name."""
    total = 0
    if not item_dir.is_dir():
        return 0
    try:
        for p in item_dir.iterdir():
            if not p.is_file() or not _matches_base_name(p.name, base_name):
                continue
            low = p.name.lower()
            if low.endswith(MEDIA_EXCLUDED_SUFFIXES):
                continue
            if not include_partial:
                if low.endswith(TEMP_SUFFIXES):
                    continue
                if not low.endswith(FINAL_MEDIA_SUFFIXES):
                    continue
            total += p.stat().st_size
    except OSError:
        pass
    return total


def is_permanent_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(pat in msg for pat in PERMANENT_ERROR_PATTERNS)


def retry_backoff_seconds(attempt: int, base: float = 2.0, cap: float = 30.0) -> float:
    """Exponential backoff: 2, 4, 8, 16, 30, 30..."""
    return min(cap, base * (2 ** max(0, attempt - 1)))


def load_archive(archive_file: Path) -> Set[str]:
    ids: Set[str] = set()
    if archive_file.is_file():
        try:
            for line in archive_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.strip().split()
                if len(parts) >= 2:
                    ids.add(parts[1])
        except OSError:
            pass
    return ids


def save_to_archive(archive_file: Path, vid_id: str, extractor: str = "youtube", known: Optional[Set[str]] = None) -> None:
    """Append a verified completed video ID without duplicates."""
    if not vid_id or vid_id == "N/A":
        return
    if known is not None and vid_id in known:
        return
    ext = re.sub(r"[^a-z0-9_]", "", (extractor or "youtube").lower()) or "youtube"
    try:
        archive_file.parent.mkdir(parents=True, exist_ok=True)
        existing = known if known is not None else load_archive(archive_file)
        if vid_id in existing:
            return
        with archive_file.open("a", encoding="utf-8") as f:
            f.write(f"{ext} {vid_id}\n")
        if known is not None:
            known.add(vid_id)
    except OSError:
        pass


class ProgressTracker:
    """Thread-safe aggregate progress & throttled UI emission tracker."""

    def __init__(self, total_items: int = 0, min_emit_interval: float = 0.1):
        self._lock = threading.Lock()
        self.start_time = time.monotonic()
        self.total_items = max(0, total_items)
        self.done_items = 0
        self.failed_items = 0
        self.min_emit_interval = min_emit_interval
        self._last_emit: Dict[str, float] = {}
        self._active_bytes: Dict[str, int] = {}
        self._active_total: Dict[str, int] = {}
        self._finished_bytes = 0

    def reset(self, total_items: int) -> None:
        with self._lock:
            self.start_time = time.monotonic()
            self.total_items = max(0, total_items)
            self.done_items = 0
            self.failed_items = 0
            self._last_emit.clear()
            self._active_bytes.clear()
            self._active_total.clear()
            self._finished_bytes = 0

    def should_emit(self, key: str, force: bool = False) -> bool:
        now = time.monotonic()
        with self._lock:
            if force or (now - self._last_emit.get(key, 0.0) >= self.min_emit_interval):
                self._last_emit[key] = now
                return True
            return False

    def update_item(self, key: str, downloaded: int, total: int = 0) -> None:
        with self._lock:
            if downloaded >= 0:
                self._active_bytes[key] = downloaded
            if total > 0:
                self._active_total[key] = total

    def mark_done(self, key: str, final_bytes: int) -> None:
        with self._lock:
            self._active_bytes.pop(key, None)
            self._active_total.pop(key, None)
            self._finished_bytes += max(0, final_bytes)
            self.done_items += 1

    def mark_failed(self, key: str) -> None:
        with self._lock:
            self._active_bytes.pop(key, None)
            self._active_total.pop(key, None)
            self.failed_items += 1

    def add_total(self, delta: int) -> None:
        with self._lock:
            self.total_items += max(0, delta)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            elapsed = max(time.monotonic() - self.start_time, 0.1)
            dl_total = self._finished_bytes + sum(self._active_bytes.values())
            speed = dl_total / elapsed if dl_total > 0 else 0.0
            active_frac = 0.0
            est_remaining_bytes = 0
            for k, dl in self._active_bytes.items():
                tot = self._active_total.get(k, 0)
                if tot > 0:
                    active_frac += min(1.0, dl / tot)
                    est_remaining_bytes += max(0, tot - dl)
            if self.total_items > 0:
                pct = int(min(100.0, ((self.done_items + self.failed_items + active_frac) / self.total_items) * 100.0))
            else:
                pct = 0
            eta = -1.0
            if speed > 0:
                completed = self.done_items + self.failed_items
                remaining_items = max(0, self.total_items - completed)
                if est_remaining_bytes > 0 and remaining_items == len(self._active_bytes):
                    eta = est_remaining_bytes / speed
                elif completed > 0 and remaining_items > 0:
                    avg_per_item = elapsed / completed
                    eta = avg_per_item * remaining_items
            return {
                "done": self.done_items,
                "failed": self.failed_items,
                "total": self.total_items,
                "bytes": dl_total,
                "speed": speed,
                "pct": pct,
                "eta": eta,
            }


class SmartLogger:
    """Forwards errors and deduplicated important warnings to the Events log."""

    def __init__(self, log_fn: Callable[[str], None]):
        self.log_fn = log_fn
        self._seen: Set[str] = set()
        self._lock = threading.Lock()

    def _emit_once(self, prefix: str, msg: str) -> None:
        clean = msg.strip()
        if not clean:
            return
        with self._lock:
            key = f"{prefix}:{clean[:120]}"
            if key in self._seen:
                return
            self._seen.add(key)
        self.log_fn(f"[{prefix}] {clean}")

    def debug(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        low = msg.lower()
        # Surface actionable warnings only; avoid noisy yt-dlp internals
        if any(k in low for k in ("ffmpeg", "cookie", "sign in", "age", "format", "unavailable", "retry", "throttl", "sabr", "javascript", "js runtime", "aria2")):
            clean = msg.replace("WARNING:", "").strip()
            self._emit_once("Warn", clean)

    def error(self, msg: str) -> None:
        clean = msg.replace("ERROR:", "").strip()
        self._emit_once("Error", clean)


def build_ydl_options(
    cfg: Dict[str, Any],
    use_aria2: bool = False,
    logger: Optional[Any] = None,
    download_range_factory: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Construct yt-dlp options dictionary from unified job config (pure helper)."""
    audio = bool(cfg.get("audio"))
    audio_fmt = (cfg.get("audio_format") or "mp3").lower()
    audio_br = str(cfg.get("audio_bitrate") or "0")
    container = (cfg.get("container") or "mp4").lower()
    conns = max(1, int(cfg.get("channels") or 1))

    opts: Dict[str, Any] = {
        "format": build_format(cfg.get("quality", "best"), audio, container),
        "ignoreerrors": False,
        "no_mtime": True,
        "continuedl": True,
        "concurrent_fragment_downloads": conns,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 30,
        "noprogress": True,
        "postprocessors": [],
    }
    if logger is not None:
        opts["logger"] = logger

    # Auth: cookie file takes priority over browser cookies
    cookie_file = (cfg.get("cookie_file") or "").strip()
    if cookie_file and Path(cookie_file).is_file():
        opts["cookiefile"] = cookie_file
    elif cfg.get("cookies"):
        opts["cookiesfrombrowser"] = (cfg["cookies"],)
    else:
        opts["extractor_args"] = {"youtube": {"player_client": ["android", "web"]}}

    # Network controls
    proxy = (cfg.get("proxy") or "").strip()
    if proxy:
        opts["proxy"] = proxy
    speed_kbps = int(cfg.get("speed_limit_kbps") or 0)
    if speed_kbps > 0:
        opts["ratelimit"] = speed_kbps * 1024

    # Date filters
    date_after = re.sub(r"[^0-9]", "", cfg.get("date_after") or "")
    date_before = re.sub(r"[^0-9]", "", cfg.get("date_before") or "")
    if len(date_after) == 8 or len(date_before) == 8:
        opts["_date_after"] = date_after if len(date_after) == 8 else ""
        opts["_date_before"] = date_before if len(date_before) == 8 else ""

    # Post-processors
    pps: List[Dict[str, Any]] = opts["postprocessors"]
    if audio:
        pps.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": audio_fmt,
                "preferredquality": audio_br if audio_fmt not in ("flac", "wav") else "0",
            }
        )
    elif container in ("mp4", "mkv", "webm"):
        opts["merge_output_format"] = container

    # Subtitles
    if cfg.get("subtitles"):
        langs = [s.strip() for s in (cfg.get("sub_langs") or "en").split(",") if s.strip()]
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = bool(cfg.get("auto_subs"))
        opts["subtitleslangs"] = langs or ["en"]
        opts["subtitlesformat"] = "srt/vtt/best"
        if cfg.get("embed_subs") and not audio:
            pps.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False})
        else:
            pps.append({"key": "FFmpegSubtitlesConvertor", "format": "srt"})

    # SponsorBlock
    sb = (cfg.get("sponsorblock") or "none").lower()
    if sb in ("mark", "remove"):
        cats = ["sponsor", "selfpromo", "interaction"]
        pps.append({"key": "SponsorBlock", "categories": cats, "when": "after_filter"})
        if sb == "remove":
            pps.append(
                {
                    "key": "ModifyChapters",
                    "remove_sponsor_segments": cats,
                    "force_keyframes": False,
                }
            )

    # Metadata & Chapters
    if cfg.get("embed_metadata", True) or cfg.get("embed_chapters", False) or audio:
        pps.append(
            {
                "key": "FFmpegMetadata",
                "add_metadata": bool(cfg.get("embed_metadata", True) or audio),
                "add_chapters": bool(cfg.get("embed_chapters", False) or sb == "mark"),
            }
        )

    # Split by Chapters
    if cfg.get("split_chapters", False):
        pps.append({"key": "FFmpegSplitChapters", "force_keyframes": False})

    # Thumbnail (skip for WAV/WebM which don't support embedded cover art)
    if not cfg.get("no_cover") and not (audio and audio_fmt == "wav") and not (not audio and container == "webm"):
        opts["writethumbnail"] = True
        pps.append({"key": "EmbedThumbnail"})

    # Clip trimming (single video)
    clip = parse_clip_range(cfg.get("clip_range", ""))
    if clip and download_range_factory is not None:
        opts["download_ranges"] = download_range_factory(None, [clip])
        opts["force_keyframes_at_cuts"] = True

    # aria2c external downloader
    if use_aria2 and not audio and shutil.which("aria2c") and conns > 1 and not clip:
        args = [
            "-c",
            "-x", str(min(16, conns)),
            "-s", str(min(16, conns)),
            "-k", "1M",
            "--file-allocation=none",
            "--summary-interval=0",
            "--show-console-readout=false",
            "--console-log-level=error",
        ]
        if speed_kbps > 0:
            args.append(f"--max-overall-download-limit={speed_kbps}K")
        if proxy:
            args.append(f"--all-proxy={proxy}")
        opts["external_downloader"] = "aria2c"
        opts["external_downloader_args"] = {"aria2c": args}

    return opts


def should_use_aria2(cfg: Dict[str, Any], target_path_str: str) -> bool:
    engine = (cfg.get("engine") or "auto").lower()
    if engine == "native":
        return False
    if cfg.get("audio") or not shutil.which("aria2c") or int(cfg.get("channels") or 1) <= 1:
        return False
    if parse_clip_range(cfg.get("clip_range", "")):
        return False
    if engine == "aria2c":
        return True
    # auto: skip aria2c on non-ASCII paths to avoid encoding quirks on some builds
    has_non_ascii = any(ord(ch) > 127 for ch in target_path_str)
    return not has_non_ascii


# ── Theme Stylesheets ────────────────────────────────────────────────────────

DARK_QSS = """
QMainWindow, QDialog { background-color: #181a1f; color: #e5e9f0; }
QWidget { color: #e5e9f0; font-size: 13px; }
QGroupBox {
    border: 1px solid #2e3440; border-radius: 8px; margin-top: 10px;
    padding: 8px 8px 6px 8px; font-weight: bold; color: #88c0d0;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QListWidget {
    background-color: #21252c; border: 1px solid #3b4252; border-radius: 6px;
    padding: 4px 8px; color: #eceff4; selection-background-color: #3d5a80;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus { border: 1px solid #5e9ef7; }
QPushButton {
    background-color: #2a2f3a; border: 1px solid #3e4552; border-radius: 6px;
    padding: 5px 12px; color: #eceff4;
}
QPushButton:hover { background-color: #353c4a; border-color: #5e9ef7; }
QPushButton:disabled { color: #676f7d; background-color: #1f2228; border-color: #2c313c; }
QPushButton#primaryBtn {
    background-color: #d92626; border: 1px solid #ff4747; color: #ffffff; font-weight: bold;
}
QPushButton#primaryBtn:hover { background-color: #e83838; }
QPushButton#primaryBtn:disabled { background-color: #542828; border-color: #6b3535; color: #a89595; }
QTreeWidget {
    background-color: #1d2026; alternate-background-color: #22262e;
    border: 1px solid #2e3440; border-radius: 6px;
}
QHeaderView::section {
    background-color: #262b34; color: #d8dee9; padding: 5px 6px;
    border: none; border-right: 1px solid #323844; font-weight: bold;
}
QProgressBar {
    background-color: #2c313c; border: none; border-radius: 4px;
    text-align: center; color: #ffffff; font-size: 11px;
}
QProgressBar::chunk { background-color: #3b82f6; border-radius: 4px; }
QTabWidget::pane { border: 1px solid #2e3440; border-radius: 6px; padding: 6px; background: #1c1f25; }
QTabBar::tab { background: #262b34; padding: 5px 12px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }
QTabBar::tab:selected { background: #3b4252; color: #88c0d0; font-weight: bold; }
QMenu { background-color: #22262e; border: 1px solid #3b4252; padding: 4px; }
QMenu::item:selected { background-color: #3d5a80; }
"""

LIGHT_QSS = """
QMainWindow, QDialog { background-color: #f4f6f9; color: #1e2430; }
QWidget { color: #1e2430; font-size: 13px; }
QGroupBox {
    border: 1px solid #d2d8e2; border-radius: 8px; margin-top: 10px;
    padding: 8px 8px 6px 8px; font-weight: bold; color: #1d4ed8;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QListWidget {
    background-color: #ffffff; border: 1px solid #cbd2df; border-radius: 6px;
    padding: 4px 8px; color: #1e2430;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus { border: 1px solid #2563eb; }
QPushButton {
    background-color: #ffffff; border: 1px solid #cbd2df; border-radius: 6px;
    padding: 5px 12px; color: #1e2430;
}
QPushButton:hover { background-color: #eef2ff; border-color: #2563eb; }
QPushButton:disabled { color: #9ca3af; background-color: #f3f4f6; }
QPushButton#primaryBtn {
    background-color: #dc2626; border: 1px solid #b91c1c; color: #ffffff; font-weight: bold;
}
QPushButton#primaryBtn:hover { background-color: #ef4444; }
QPushButton#primaryBtn:disabled { background-color: #fca5a5; border-color: #fca5a5; color: #fff; }
QTreeWidget {
    background-color: #ffffff; alternate-background-color: #f8fafc;
    border: 1px solid #d2d8e2; border-radius: 6px;
}
QHeaderView::section {
    background-color: #eef2f7; color: #1e2430; padding: 5px 6px;
    border: none; border-right: 1px solid #d2d8e2; font-weight: bold;
}
QProgressBar {
    background-color: #e2e8f0; border: none; border-radius: 4px;
    text-align: center; color: #0f172a; font-size: 11px;
}
QProgressBar::chunk { background-color: #2563eb; border-radius: 4px; }
QTabWidget::pane { border: 1px solid #d2d8e2; border-radius: 6px; padding: 6px; background: #ffffff; }
QTabBar::tab { background: #e8edf4; padding: 5px 12px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }
QTabBar::tab:selected { background: #ffffff; color: #1d4ed8; font-weight: bold; }
"""


# ── Optional CLI Flags (run before importing PyQt6) ──────────────────────────

def _handle_cli_flags() -> None:
    if "--version" in sys.argv:
        print(f"gettube-gui v{__version__}")
        sys.exit(0)
    if "--install" in sys.argv:
        install_desktop_app()


if __name__ == "__main__":
    _handle_cli_flags()

# ── Qt & yt-dlp Imports ──────────────────────────────────────────────────────

QT_AVAILABLE = True
try:
    from PyQt6.QtCore import QByteArray, QObject, Qt, QTimer, QUrl, pyqtSignal
    from PyQt6.QtGui import (
        QAction,
        QColor,
        QDesktopServices,
        QIcon,
        QKeySequence,
        QPixmap,
        QShortcut,
    )
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFileDialog,
        QGridLayout,
        QGroupBox,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QListWidget,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QSpinBox,
        QTabWidget,
        QTreeWidget,
        QTreeWidgetItem,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    QT_AVAILABLE = False

try:
    import yt_dlp
    from yt_dlp.utils import download_range_func as _ytdlp_download_range_func
except ImportError:
    yt_dlp = None
    _ytdlp_download_range_func = None


# ── Exceptions ───────────────────────────────────────────────────────────────

class DownloadPaused(Exception):
    pass


class DownloadCancelled(Exception):
    pass


# ── GUI Classes (defined only when PyQt6 is available) ───────────────────────

if QT_AVAILABLE:

    def make_app_icon() -> QIcon:
        pixmap = QPixmap()
        pixmap.loadFromData(QByteArray(APP_ICON_SVG.encode("utf-8")), "SVG")
        return QIcon(pixmap)


    class WorkerSignals(QObject):
        log = pyqtSignal(str)
        status = pyqtSignal(str)
        # key, title, dur_str, size_str, pct(-1=keep), speed, status_str, state
        row_update = pyqtSignal(str, str, str, str, int, str, str, str)
        global_progress = pyqtSignal(int, str)  # pct, summary text
        finished = pyqtSignal(bool, bool, int, list)  # paused, cancelled, failures, failed_items
        channel_skeleton = pyqtSignal(int, str, list)      # gen, ch_name, group_shells
        group_loaded = pyqtSignal(int, str, list)          # gen, group_tag, items
        flat_preview = pyqtSignal(int, str, str, list)     # gen, kind, name, entries
        update_done = pyqtSignal(bool, str)


    class DropPathEdit(QLineEdit):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.setAcceptDrops(True)

        def dragEnterEvent(self, event):
            if event.mimeData().hasUrls():
                event.acceptProposedAction()
            else:
                super().dragEnterEvent(event)

        def dropEvent(self, event):
            urls = event.mimeData().urls()
            if urls:
                path = Path(urls[0].toLocalFile())
                self.setText(str(path if path.is_dir() else path.parent))
                event.acceptProposedAction()
            else:
                super().dropEvent(event)


    class DropUrlEdit(QLineEdit):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.setAcceptDrops(True)

        def dragEnterEvent(self, event):
            if event.mimeData().hasUrls() or event.mimeData().hasText():
                event.acceptProposedAction()
            else:
                super().dragEnterEvent(event)

        def dropEvent(self, event):
            md = event.mimeData()
            if md.hasUrls():
                self.setText(md.urls()[0].toString().strip())
                event.acceptProposedAction()
            elif md.hasText():
                self.setText(md.text().strip())
                event.acceptProposedAction()
            else:
                super().dropEvent(event)


    class BatchQueueDialog(QDialog):
        """Manage a multi-URL batch download queue (paste lines, import/export .txt, reorder)."""

        def __init__(self, parent: QWidget, urls: List[str]):
            super().__init__(parent)
            self.setWindowTitle("Batch URL Queue")
            self.resize(620, 440)

            layout = QVBoxLayout(self)

            hint = QLabel("Paste URLs (one per line, # comments ignored) or import from a .txt file:")
            layout.addWidget(hint)

            self.list_widget = QListWidget()
            for u in urls:
                self.list_widget.addItem(u)
            layout.addWidget(self.list_widget, 1)

            add_row = QHBoxLayout()
            self.add_edit = QPlainTextEdit()
            self.add_edit.setPlaceholderText("https://www.youtube.com/watch?v=...\nhttps://www.youtube.com/playlist?list=...")
            self.add_edit.setMaximumHeight(90)
            add_row.addWidget(self.add_edit, 1)

            side_btns = QVBoxLayout()
            add_btn = QPushButton("Add Lines")
            add_btn.clicked.connect(self._add_lines)
            imp_btn = QPushButton("Import .txt")
            imp_btn.clicked.connect(self._import_txt)
            exp_btn = QPushButton("Export .txt")
            exp_btn.clicked.connect(self._export_txt)
            for b in (add_btn, imp_btn, exp_btn):
                side_btns.addWidget(b)
            add_row.addLayout(side_btns)
            layout.addLayout(add_row)

            ctrl_row = QHBoxLayout()
            up_btn = QPushButton("▲ Up")
            up_btn.clicked.connect(lambda: self._move(-1))
            dn_btn = QPushButton("▼ Down")
            dn_btn.clicked.connect(lambda: self._move(1))
            rm_btn = QPushButton("Remove Selected")
            rm_btn.clicked.connect(self._remove_selected)
            clr_btn = QPushButton("Clear Queue")
            clr_btn.clicked.connect(self.list_widget.clear)
            for b in (up_btn, dn_btn, rm_btn, clr_btn):
                ctrl_row.addWidget(b)
            ctrl_row.addStretch(1)
            layout.addLayout(ctrl_row)

            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)

        def _existing(self) -> Set[str]:
            return {self.list_widget.item(i).text() for i in range(self.list_widget.count())}

        def _add_lines(self) -> None:
            existing = self._existing()
            for u in parse_batch_urls(self.add_edit.toPlainText()):
                if u not in existing:
                    self.list_widget.addItem(u)
                    existing.add(u)
            self.add_edit.clear()

        def _import_txt(self) -> None:
            path, _ = QFileDialog.getOpenFileName(self, "Import URL List", "", "Text files (*.txt);;All files (*)")
            if not path:
                return
            try:
                content = Path(path).read_text(encoding="utf-8", errors="ignore")
                existing = self._existing()
                for u in parse_batch_urls(content):
                    if u not in existing:
                        self.list_widget.addItem(u)
                        existing.add(u)
            except OSError as exc:
                QMessageBox.warning(self, "Import Failed", str(exc))

        def _export_txt(self) -> None:
            path, _ = QFileDialog.getSaveFileName(self, "Export URL List", "gettube_queue.txt", "Text files (*.txt)")
            if not path:
                return
            try:
                urls = self.urls()
                Path(path).write_text("\n".join(urls) + ("\n" if urls else ""), encoding="utf-8")
            except OSError as exc:
                QMessageBox.warning(self, "Export Failed", str(exc))

        def _move(self, delta: int) -> None:
            row = self.list_widget.currentRow()
            if row < 0:
                return
            target = row + delta
            if 0 <= target < self.list_widget.count():
                item = self.list_widget.takeItem(row)
                self.list_widget.insertItem(target, item)
                self.list_widget.setCurrentRow(target)

        def _remove_selected(self) -> None:
            for item in self.list_widget.selectedItems():
                self.list_widget.takeItem(self.list_widget.row(item))

        def urls(self) -> List[str]:
            return [self.list_widget.item(i).text().strip() for i in range(self.list_widget.count()) if self.list_widget.item(i).text().strip()]


    class GetTubeWindow(QMainWindow):
        def __init__(self):
            super().__init__()
            self.settings = load_settings()
            self.setWindowTitle(f"gettube v{__version__}")
            self.setWindowIcon(make_app_icon())
            self.resize(int(self.settings.get("window_w", 1120)), int(self.settings.get("window_h", 760)))
            self.setMinimumSize(880, 600)

            self.signals = WorkerSignals()
            self.signals.log.connect(self._append_log)
            self.signals.status.connect(self.set_status_text)
            self.signals.row_update.connect(self._upsert_row)
            self.signals.global_progress.connect(self._on_global_progress)
            self.signals.finished.connect(self._on_worker_finished)
            self.signals.channel_skeleton.connect(self._on_channel_skeleton)
            self.signals.group_loaded.connect(self._on_group_loaded)
            self.signals.flat_preview.connect(self._on_flat_preview)
            self.signals.update_done.connect(self._on_update_done)

            self.cancel_event = threading.Event()
            self.pause_event = threading.Event()
            self.worker_thread: Optional[threading.Thread] = None
            self.active_cfg: Optional[Dict[str, Any]] = None
            self._session_completed: Set[str] = set()
            self._session_lock = threading.Lock()
            self._archive_lock = threading.Lock()
            self._lazy_lock = threading.Lock()
            self._lazy_priority_queue: List[str] = []

            self.item_map: Dict[str, QTreeWidgetItem] = {}
            self.preview_groups: Dict[str, Dict[str, Any]] = {}
            self.video_meta: Dict[str, Dict[str, Any]] = {}
            self.queue_urls: List[str] = []
            self.failed_items: List[Dict[str, Any]] = []
            self.tracker = ProgressTracker()

            self._syncing = False
            self._last_preview_key = ""
            self._preview_gen = 0
            self._cached_archive_ids: Set[str] = set()
            self._cached_archive_dest = ""

            self.preview_timer = QTimer(self)
            self.preview_timer.setSingleShot(True)
            self.preview_timer.setInterval(650)
            self.preview_timer.timeout.connect(self._trigger_preview)

            self._build_ui()
            self._apply_settings_to_ui()
            self._apply_theme(self.settings.get("theme", "system"))
            self._update_tree_headers()
            self._update_total_selected_size()
            self._setup_shortcuts()
            self._check_startup_deps()

        def _build_ui(self) -> None:
            central = QWidget()
            self.setCentralWidget(central)
            main_layout = QVBoxLayout(central)
            main_layout.setContentsMargins(12, 10, 12, 10)
            main_layout.setSpacing(8)

            # ── URL Bar ──
            url_group = QGroupBox("Target URL (Video, Playlist, YouTube Music, Channel, or yt-dlp site)")
            url_outer = QVBoxLayout(url_group)
            url_outer.setSpacing(4)

            url_layout = QHBoxLayout()
            self.url_edit = DropUrlEdit()
            self.url_edit.setPlaceholderText("Paste or drag a URL here (https:// or www.)...")
            self.url_edit.textChanged.connect(self._on_url_changed)
            self.url_edit.returnPressed.connect(self._force_preview)

            paste_btn = QPushButton("Paste")
            paste_btn.clicked.connect(self._paste_url)

            preview_btn = QPushButton("Preview")
            preview_btn.clicked.connect(self._force_preview)

            add_q_btn = QPushButton("+ Queue")
            add_q_btn.setToolTip("Add current URL to batch queue")
            add_q_btn.clicked.connect(self._add_current_to_queue)

            self.batch_btn = QPushButton("Batch...")
            self.batch_btn.clicked.connect(self._open_batch_dialog)

            url_layout.addWidget(self.url_edit, 1)
            url_layout.addWidget(paste_btn)
            url_layout.addWidget(preview_btn)
            url_layout.addWidget(add_q_btn)
            url_layout.addWidget(self.batch_btn)
            url_outer.addLayout(url_layout)

            self.info_badge = QLabel("")
            self.info_badge.setStyleSheet("color: #3b82f6; font-weight: bold; padding-left: 2px;")
            self.info_badge.setVisible(False)
            url_outer.addWidget(self.info_badge)

            main_layout.addWidget(url_group)

            # ── Download Settings (Collapsible + Tabbed) ──
            opt_group = QGroupBox("Download Settings")
            opt_outer = QVBoxLayout(opt_group)
            opt_outer.setContentsMargins(10, 8, 10, 8)
            opt_outer.setSpacing(6)

            top_row = QHBoxLayout()
            top_row.setSpacing(8)

            top_row.addWidget(QLabel("Mode:"))
            self.mode_cb = QComboBox()
            self.mode_cb.addItems(["video", "playlist", "channel", "queue"])
            self.mode_cb.currentTextChanged.connect(self._on_mode_change)
            top_row.addWidget(self.mode_cb, 1)

            top_row.addWidget(QLabel("Section:"))
            self.type_cb = QComboBox()
            self.type_cb.addItems(["videos", "shorts", "streams", "playlists", "all"])
            self.type_cb.setEnabled(False)
            self.type_cb.currentTextChanged.connect(lambda _: self._schedule_preview())
            top_row.addWidget(self.type_cb, 1)

            top_row.addWidget(QLabel("Quality:"))
            self.quality_cb = QComboBox()
            self.quality_cb.setEditable(True)
            self.quality_cb.addItems(["best", "2160", "1440", "1080", "720", "480", "360", "worst"])
            self.quality_cb.currentTextChanged.connect(lambda _: self._schedule_preview())
            top_row.addWidget(self.quality_cb, 1)

            self.theme_cb = QComboBox()
            self.theme_cb.addItems(["system", "dark", "light"])
            self.theme_cb.setToolTip("UI Theme")
            self.theme_cb.setMaximumWidth(86)
            self.theme_cb.currentTextChanged.connect(self._apply_theme)
            top_row.addWidget(self.theme_cb)


            self.settings_toggle_btn = QPushButton("▲")
            self.settings_toggle_btn.setCheckable(True)
            self.settings_toggle_btn.setFixedSize(28, 28)
            self.settings_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.settings_toggle_btn.toggled.connect(self._toggle_settings_panel)
            top_row.addWidget(self.settings_toggle_btn)

            opt_outer.addLayout(top_row)

            self.extra_opts_widget = QTabWidget()

            # Tab 1: Basic
            tab_basic = QWidget()
            g1 = QGridLayout(tab_basic)
            g1.setHorizontalSpacing(10)
            g1.setVerticalSpacing(6)

            g1.addWidget(QLabel("Save To:"), 0, 0)
            self.dest_edit = DropPathEdit(str(Path.home() / "Videos"))
            self.dest_edit.textChanged.connect(self._refresh_archive_cache_debounced)
            g1.addWidget(self.dest_edit, 0, 1, 1, 3)

            browse_btn = QPushButton("Browse...")
            browse_btn.clicked.connect(self._browse_dir)
            g1.addWidget(browse_btn, 0, 4)

            open_btn = QPushButton("Open Folder")
            open_btn.clicked.connect(self._open_dest_folder)
            g1.addWidget(open_btn, 0, 5)

            g1.addWidget(QLabel("Parallel:"), 1, 0)
            self.jobs_spin = QSpinBox()
            self.jobs_spin.setRange(1, 12)
            self.jobs_spin.setValue(2)
            g1.addWidget(self.jobs_spin, 1, 1)

            g1.addWidget(QLabel("Connections:"), 1, 2)
            self.conn_spin = QSpinBox()
            self.conn_spin.setRange(1, 16)
            self.conn_spin.setValue(4)
            g1.addWidget(self.conn_spin, 1, 3)

            g1.addWidget(QLabel("Items:"), 1, 4)
            self.items_edit = QLineEdit()
            self.items_edit.setPlaceholderText("e.g. 1-5,8")
            self.items_edit.textEdited.connect(self._on_items_text_edited)
            g1.addWidget(self.items_edit, 1, 5)

            g1.addWidget(QLabel("Engine:"), 2, 0)
            self.engine_cb = QComboBox()
            self.engine_cb.addItems(["auto", "native", "aria2c"])
            g1.addWidget(self.engine_cb, 2, 1)

            g1.addWidget(QLabel("Container:"), 2, 2)
            self.container_cb = QComboBox()
            self.container_cb.addItems(VIDEO_CONTAINERS)
            g1.addWidget(self.container_cb, 2, 3)

            af_row = QHBoxLayout()
            af_row.addWidget(QLabel("Audio:"))
            self.audio_fmt_cb = QComboBox()
            self.audio_fmt_cb.addItems(AUDIO_FORMATS)
            self.audio_fmt_cb.currentTextChanged.connect(lambda _: self._recalc_preview_sizes())
            af_row.addWidget(self.audio_fmt_cb)
            self.audio_br_cb = QComboBox()
            self.audio_br_cb.addItems(AUDIO_BITRATES)
            self.audio_br_cb.setToolTip("Audio bitrate (0 = best VBR, or kbps)")
            self.audio_br_cb.currentTextChanged.connect(lambda _: self._recalc_preview_sizes())
            af_row.addWidget(self.audio_br_cb)
            g1.addLayout(af_row, 2, 4, 1, 2)

            chk_row = QHBoxLayout()
            self.audio_chk = QCheckBox("Audio Only")
            self.audio_chk.toggled.connect(lambda _: self._on_audio_toggled())
            self.number_chk = QCheckBox("Numbering")
            self.subfolder_chk = QCheckBox("Subfolders")
            self.archive_chk = QCheckBox("Use Archive")
            self.archive_chk.toggled.connect(lambda _: self._refresh_archive_badges())
            self.cover_chk = QCheckBox("Embed Cover")
            self.desc_chk = QCheckBox("Descriptions (.txt)")
            for c in (self.audio_chk, self.number_chk, self.subfolder_chk, self.archive_chk, self.cover_chk, self.desc_chk):
                chk_row.addWidget(c)
            chk_row.addStretch(1)
            g1.addLayout(chk_row, 3, 0, 1, 6)
            g1.setColumnStretch(1, 1)
            g1.setColumnStretch(3, 1)
            self.extra_opts_widget.addTab(tab_basic, 'Basic')

            # Tab 2: Media & Subtitles
            tab_media = QWidget()
            g2 = QGridLayout(tab_media)
            g2.setHorizontalSpacing(10)
            g2.setVerticalSpacing(6)

            self.subs_chk = QCheckBox("Subtitles")
            self.auto_subs_chk = QCheckBox("Auto-Subs")
            self.embed_subs_chk = QCheckBox("Embed Subs")
            sub_chk_row = QHBoxLayout()
            sub_chk_row.addWidget(self.subs_chk)
            sub_chk_row.addWidget(self.auto_subs_chk)
            sub_chk_row.addWidget(self.embed_subs_chk)
            g2.addLayout(sub_chk_row, 0, 0, 1, 3)

            g2.addWidget(QLabel("Langs:"), 0, 3)
            self.sub_langs_edit = QLineEdit("en")
            self.sub_langs_edit.setPlaceholderText("e.g. en,ar,fr or all")
            g2.addWidget(self.sub_langs_edit, 0, 4, 1, 2)

            meta_row = QHBoxLayout()
            self.meta_chk = QCheckBox("Embed Metadata")
            self.chapters_chk = QCheckBox("Embed Chapters")
            self.split_chapters_chk = QCheckBox("Split Chapters")
            meta_row.addWidget(self.meta_chk)
            meta_row.addWidget(self.chapters_chk)
            meta_row.addWidget(self.split_chapters_chk)
            g2.addLayout(meta_row, 1, 0, 1, 3)

            g2.addWidget(QLabel("SponsorBlock:"), 1, 3)
            self.sb_cb = QComboBox()
            self.sb_cb.addItems(["none", "mark", "remove"])
            g2.addWidget(self.sb_cb, 1, 4, 1, 2)

            g2.addWidget(QLabel("Filename:"), 2, 0)
            self.template_cb = QComboBox()
            self.template_cb.setEditable(True)
            self.template_cb.addItems(FILENAME_PRESETS)
            self.template_cb.setToolTip("Placeholders: {index}, {title}, {id}, {uploader}, {date}")
            g2.addWidget(self.template_cb, 2, 1, 1, 3)

            g2.addWidget(QLabel("Max Len:"), 2, 4)
            self.maxlen_spin = QSpinBox()
            self.maxlen_spin.setRange(20, 180)
            self.maxlen_spin.setValue(80)
            g2.addWidget(self.maxlen_spin, 2, 5)

            g2.addWidget(QLabel("Clip Range:"), 3, 0)
            self.clip_edit = QLineEdit()
            self.clip_edit.setPlaceholderText("e.g. 00:30-02:15 (single video)")
            g2.addWidget(self.clip_edit, 3, 1, 1, 3)

            clip_hint = QLabel("Tokens: {index} {title} {date} {uploader} {id}")
            clip_hint.setStyleSheet("color: gray; font-size: 11px;")
            g2.addWidget(clip_hint, 3, 4, 1, 2)
            g2.setColumnStretch(1, 1)
            g2.setColumnStretch(2, 1)
            self.extra_opts_widget.addTab(tab_media, 'Media & Subs')

            # Tab 3: Network & Retry
            tab_net = QWidget()
            g3 = QGridLayout(tab_net)
            g3.setHorizontalSpacing(10)
            g3.setVerticalSpacing(6)

            g3.addWidget(QLabel("Browser Cookies:"), 0, 0)
            self.cookies_cb = QComboBox()
            self.cookies_cb.addItems(["None", "firefox", "chrome", "brave", "edge", "chromium", "opera", "vivaldi"])
            g3.addWidget(self.cookies_cb, 0, 1)

            g3.addWidget(QLabel("cookies.txt:"), 0, 2)
            self.cookie_file_edit = QLineEdit()
            self.cookie_file_edit.setPlaceholderText("Optional Netscape cookies.txt")
            g3.addWidget(self.cookie_file_edit, 0, 3, 1, 2)
            cf_btn = QPushButton("Browse...")
            cf_btn.clicked.connect(self._browse_cookie_file)
            g3.addWidget(cf_btn, 0, 5)

            g3.addWidget(QLabel("Proxy:"), 1, 0)
            self.proxy_edit = QLineEdit()
            self.proxy_edit.setPlaceholderText("e.g. socks5://127.0.0.1:1080 or http://...")
            g3.addWidget(self.proxy_edit, 1, 1, 1, 3)

            g3.addWidget(QLabel("Speed Limit (KiB/s):"), 1, 4)
            self.speed_spin = QSpinBox()
            self.speed_spin.setRange(0, 500000)
            self.speed_spin.setSingleStep(100)
            self.speed_spin.setSpecialValueText("Unlimited")
            g3.addWidget(self.speed_spin, 1, 5)

            g3.addWidget(QLabel("Max Retries:"), 2, 0)
            self.retries_spin = QSpinBox()
            self.retries_spin.setRange(0, 20)
            self.retries_spin.setValue(3)
            g3.addWidget(self.retries_spin, 2, 1)

            self.force_chk = QCheckBox("Force (∞ Retry)")
            self.force_chk.setToolTip("Keep retrying transient errors with exponential backoff (smart-skips private/deleted videos)")
            g3.addWidget(self.force_chk, 2, 2, 1, 2)

            date_row = QHBoxLayout()
            date_row.addWidget(QLabel("After:"))
            self.date_after_edit = QLineEdit()
            self.date_after_edit.setPlaceholderText("YYYYMMDD")
            self.date_after_edit.setMaximumWidth(90)
            date_row.addWidget(self.date_after_edit)
            date_row.addWidget(QLabel("Before:"))
            self.date_before_edit = QLineEdit()
            self.date_before_edit.setPlaceholderText("YYYYMMDD")
            self.date_before_edit.setMaximumWidth(90)
            date_row.addWidget(self.date_before_edit)
            g3.addLayout(date_row, 2, 4, 1, 2)

            tools_row = QHBoxLayout()
            self.update_btn = QPushButton("Update yt-dlp")
            self.update_btn.clicked.connect(self._update_ytdlp)
            open_arch_btn = QPushButton("Open Archive")
            open_arch_btn.clicked.connect(self._open_archive_file)
            reset_btn = QPushButton("Reset Settings")
            reset_btn.clicked.connect(self._reset_settings)
            tools_row.addWidget(self.update_btn)
            tools_row.addWidget(open_arch_btn)
            tools_row.addWidget(reset_btn)
            tools_row.addStretch(1)
            g3.addLayout(tools_row, 3, 0, 1, 6)
            g3.setColumnStretch(3, 1)
            self.extra_opts_widget.addTab(tab_net, 'Network & Retry')

            opt_outer.addWidget(self.extra_opts_widget)
            main_layout.addWidget(opt_group)

            # ── Action Bar ──
            btn_layout = QHBoxLayout()
            self.start_btn = QPushButton("Start Download")
            self.start_btn.setObjectName("primaryBtn")
            self.start_btn.setDefault(True)
            self.start_btn.setMinimumHeight(34)
            self.start_btn.clicked.connect(self._start_download)

            self.pause_btn = QPushButton("Pause")
            self.pause_btn.setEnabled(False)
            self.pause_btn.setMinimumHeight(34)
            self.pause_btn.clicked.connect(self._toggle_pause)

            self.cancel_btn = QPushButton("Cancel")
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setMinimumHeight(34)
            self.cancel_btn.clicked.connect(self._cancel_download)

            self.retry_failed_btn = QPushButton(f"Retry Failed (0)")
            self.retry_failed_btn.setEnabled(False)
            self.retry_failed_btn.setMinimumHeight(34)
            self.retry_failed_btn.clicked.connect(self._retry_failed_items)

            clear_btn = QPushButton("Clear List")
            clear_btn.setMinimumHeight(34)
            clear_btn.clicked.connect(self._clear_all_list)

            self.status_lbl = QLabel("Ready")
            font = self.status_lbl.font()
            font.setBold(True)
            self.status_lbl.setFont(font)

            self.log_toggle_btn = QPushButton(f"Events ▼")
            self.log_toggle_btn.setCheckable(True)
            self.log_toggle_btn.setChecked(False)
            self.log_toggle_btn.setMinimumHeight(34)
            self.log_toggle_btn.toggled.connect(self._toggle_log_panel)

            btn_layout.addWidget(self.start_btn)
            btn_layout.addWidget(self.pause_btn)
            btn_layout.addWidget(self.cancel_btn)
            btn_layout.addWidget(self.retry_failed_btn)
            btn_layout.addWidget(clear_btn)
            btn_layout.addStretch(1)
            btn_layout.addWidget(self.status_lbl)
            btn_layout.addWidget(self.log_toggle_btn)
            main_layout.addLayout(btn_layout)

            # ── Global Progress Dashboard ──
            prog_row = QHBoxLayout()
            self.global_bar = QProgressBar()
            self.global_bar.setRange(0, 100)
            self.global_bar.setValue(0)
            self.global_bar.setMinimumHeight(20)
            self.global_bar.setFormat("%p%")
            self.global_summary_lbl = QLabel(f"Overall: —")
            self.global_summary_lbl.setStyleSheet("font-size: 12px; color: gray;")
            prog_row.addWidget(self.global_bar, 1)
            prog_row.addWidget(self.global_summary_lbl)
            main_layout.addLayout(prog_row)

            # ── Downloads Tree + Filter Toolbar ──
            self.tree_group = QGroupBox(f"Downloads — Selected: —")
            tree_layout = QVBoxLayout(self.tree_group)
            tree_layout.setSpacing(6)

            filter_row = QHBoxLayout()
            self.filter_edit = QLineEdit()
            self.filter_edit.setPlaceholderText("Filter list by title or status...")
            self.filter_edit.setClearButtonEnabled(True)
            self.filter_edit.textChanged.connect(self._apply_tree_filter)

            sel_new_btn = QPushButton("New Only")
            sel_new_btn.clicked.connect(self._select_unarchived)

            inv_btn = QPushButton("Invert")
            inv_btn.clicked.connect(self._invert_selection)

            exp_btn = QPushButton("Expand All")
            exp_btn.clicked.connect(lambda: self.tree.expandAll())

            col_btn = QPushButton("Collapse All")
            col_btn.clicked.connect(lambda: self.tree.collapseAll())

            self.queue_badge_btn = QPushButton(f"Queue (0)")
            self.queue_badge_btn.clicked.connect(self._open_batch_dialog)

            filter_row.addWidget(self.filter_edit, 1)
            filter_row.addWidget(sel_new_btn)
            filter_row.addWidget(inv_btn)
            filter_row.addWidget(exp_btn)
            filter_row.addWidget(col_btn)
            filter_row.addWidget(self.queue_badge_btn)
            tree_layout.addLayout(filter_row)

            self.tree = QTreeWidget()
            self.tree.setColumnCount(6)
            self.tree.setAlternatingRowColors(True)
            self.tree.setUniformRowHeights(True)
            self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.tree.customContextMenuRequested.connect(self._show_tree_context_menu)
            self.tree.itemChanged.connect(self._on_tree_item_changed)
            self.tree.itemExpanded.connect(self._on_tree_item_expanded)

            header = self.tree.header()
            header.setSectionsClickable(True)
            header.sectionClicked.connect(self._on_header_clicked)
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            for col_idx, width in ((1, 74), (2, 92), (3, 124), (4, 98), (5, 148)):
                header.setSectionResizeMode(col_idx, QHeaderView.ResizeMode.Fixed)
                self.tree.setColumnWidth(col_idx, width)

            tree_layout.addWidget(self.tree)
            main_layout.addWidget(self.tree_group, 1)

            # ── Collapsible Events Drawer ──
            self.log_group = QGroupBox("Events")
            log_layout = QVBoxLayout(self.log_group)
            log_layout.setContentsMargins(8, 6, 8, 6)
            self.log_edit = QPlainTextEdit()
            self.log_edit.setReadOnly(True)
            self.log_edit.setMaximumHeight(150)
            log_layout.addWidget(self.log_edit)

            log_btns = QHBoxLayout()
            log_btns.addStretch(1)
            save_log_btn = QPushButton("Save Log...")
            save_log_btn.clicked.connect(self._save_log)
            clr_log_btn = QPushButton("Clear Log")
            clr_log_btn.clicked.connect(self.log_edit.clear)
            log_btns.addWidget(save_log_btn)
            log_btns.addWidget(clr_log_btn)
            log_layout.addLayout(log_btns)

            self.log_group.setVisible(False)
            main_layout.addWidget(self.log_group)

        def _setup_shortcuts(self) -> None:
            QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._start_download)
            QShortcut(QKeySequence("Ctrl+F"), self, activated=self.filter_edit.setFocus)
            QShortcut(QKeySequence("F5"), self, activated=self._force_preview)
            QShortcut(QKeySequence("Ctrl+L"), self, activated=lambda: self.log_toggle_btn.toggle())

        # ── Settings, Theme, Language ──

        def _apply_settings_to_ui(self) -> None:
            s = self.settings
            self._syncing = True
            try:
                self.dest_edit.setText(str(s.get("dest", str(Path.home() / "Videos"))))
                self.mode_cb.setCurrentText(str(s.get("mode", "video")))
                self.type_cb.setCurrentText(str(s.get("ch_type", "videos")))
                self.type_cb.setEnabled(self.mode_cb.currentText() == "channel")
                self.quality_cb.setCurrentText(str(s.get("quality", "best")))
                self.container_cb.setCurrentText(str(s.get("container", "mp4")))
                self.audio_chk.setChecked(bool(s.get("audio_only", False)))
                self.audio_fmt_cb.setCurrentText(str(s.get("audio_format", "mp3")))
                self.audio_br_cb.setCurrentText(str(s.get("audio_bitrate", "0")))
                self.jobs_spin.setValue(int(s.get("jobs", 2)))
                self.conn_spin.setValue(int(s.get("connections", 4)))
                self.engine_cb.setCurrentText(str(s.get("engine", "auto")))
                self.cookies_cb.setCurrentText(str(s.get("cookies_browser", "None")))
                self.cookie_file_edit.setText(str(s.get("cookie_file", "")))
                self.proxy_edit.setText(str(s.get("proxy", "")))
                self.speed_spin.setValue(int(s.get("speed_limit_kbps", 0)))
                self.retries_spin.setValue(int(s.get("max_retries", 3)))
                self.force_chk.setChecked(bool(s.get("force_infinite", False)))
                self.number_chk.setChecked(bool(s.get("number", True)))
                self.subfolder_chk.setChecked(bool(s.get("subfolder", True)))
                self.archive_chk.setChecked(bool(s.get("use_archive", True)))
                self.cover_chk.setChecked(bool(s.get("embed_cover", True)))
                self.meta_chk.setChecked(bool(s.get("embed_metadata", True)))
                self.chapters_chk.setChecked(bool(s.get("embed_chapters", False)))
                self.split_chapters_chk.setChecked(bool(s.get("split_chapters", False)))
                self.desc_chk.setChecked(bool(s.get("description", False)))
                self.subs_chk.setChecked(bool(s.get("subtitles", False)))
                self.auto_subs_chk.setChecked(bool(s.get("auto_subs", False)))
                self.embed_subs_chk.setChecked(bool(s.get("embed_subs", True)))
                self.sub_langs_edit.setText(str(s.get("sub_langs", "en")))
                self.sb_cb.setCurrentText(str(s.get("sponsorblock", "none")))
                self.template_cb.setCurrentText(str(s.get("filename_template", "{index} - {title}")))
                self.maxlen_spin.setValue(int(s.get("max_filename_len", 80)))
                self.date_after_edit.setText(str(s.get("date_after", "")))
                self.date_before_edit.setText(str(s.get("date_before", "")))
                self.theme_cb.setCurrentText(str(s.get("theme", "system")))
                minimized = bool(s.get("settings_minimized", False))
                self.settings_toggle_btn.setChecked(minimized)
                self.extra_opts_widget.setVisible(not minimized)
                self.settings_toggle_btn.setText("▼" if minimized else "▲")
            finally:
                self._syncing = False
            self._update_audio_controls_state()
            self._refresh_archive_cache()

        def _collect_settings(self) -> Dict[str, Any]:
            return {
                "dest": self.dest_edit.text().strip() or str(Path.home() / "Videos"),
                "mode": self.mode_cb.currentText(),
                "ch_type": self.type_cb.currentText(),
                "quality": self.quality_cb.currentText().strip() or "best",
                "container": self.container_cb.currentText(),
                "audio_only": self.audio_chk.isChecked(),
                "audio_format": self.audio_fmt_cb.currentText(),
                "audio_bitrate": self.audio_br_cb.currentText(),
                "jobs": self.jobs_spin.value(),
                "connections": self.conn_spin.value(),
                "engine": self.engine_cb.currentText(),
                "cookies_browser": self.cookies_cb.currentText(),
                "cookie_file": self.cookie_file_edit.text().strip(),
                "proxy": self.proxy_edit.text().strip(),
                "speed_limit_kbps": self.speed_spin.value(),
                "max_retries": self.retries_spin.value(),
                "force_infinite": self.force_chk.isChecked(),
                "number": self.number_chk.isChecked(),
                "subfolder": self.subfolder_chk.isChecked(),
                "use_archive": self.archive_chk.isChecked(),
                "embed_cover": self.cover_chk.isChecked(),
                "embed_metadata": self.meta_chk.isChecked(),
                "embed_chapters": self.chapters_chk.isChecked(),
                "split_chapters": self.split_chapters_chk.isChecked(),
                "description": self.desc_chk.isChecked(),
                "subtitles": self.subs_chk.isChecked(),
                "auto_subs": self.auto_subs_chk.isChecked(),
                "embed_subs": self.embed_subs_chk.isChecked(),
                "sub_langs": self.sub_langs_edit.text().strip() or "en",
                "sponsorblock": self.sb_cb.currentText(),
                "filename_template": self.template_cb.currentText().strip() or "{index} - {title}",
                "max_filename_len": self.maxlen_spin.value(),
                "date_after": self.date_after_edit.text().strip(),
                "date_before": self.date_before_edit.text().strip(),
                "theme": self.theme_cb.currentText(),
                "settings_minimized": self.settings_toggle_btn.isChecked(),
                "window_w": self.width(),
                "window_h": self.height(),
            }

        def _reset_settings(self) -> None:
            reply = QMessageBox.question(
                self,
                "Reset Settings",
                "Reset all settings to defaults?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.settings = dict(DEFAULT_SETTINGS)
                self._apply_settings_to_ui()
                self._apply_theme("system")
                save_settings(self.settings)
                self.signals.log.emit("Settings reset to defaults.")

        def _apply_theme(self, theme: str) -> None:
            app = QApplication.instance()
            if not app:
                return
            t = (theme or "system").lower()
            if t == "dark":
                app.setStyleSheet(DARK_QSS)
            elif t == "light":
                app.setStyleSheet(LIGHT_QSS)
            else:
                app.setStyleSheet("")


        def _update_tree_headers(self) -> None:
            symbol = "✓" if self._is_all_checked() else "☐"
            self.tree.setHeaderLabels([
                f"{symbol}  Title / Playlist",
                'Duration',
                'Est. Size',
                'Progress',
                'Speed',
                'Status',
            ])

        def _on_audio_toggled(self) -> None:
            self._update_audio_controls_state()
            self._recalc_preview_sizes()

        def _update_audio_controls_state(self) -> None:
            audio = self.audio_chk.isChecked()
            self.audio_fmt_cb.setEnabled(audio)
            self.audio_br_cb.setEnabled(audio and self.audio_fmt_cb.currentText() not in ("flac", "wav"))
            self.container_cb.setEnabled(not audio)
            self.quality_cb.setEnabled(not audio)

        def _toggle_log_panel(self, visible: bool) -> None:
            self.log_group.setVisible(visible)
            self.log_toggle_btn.setText(f"Events {'▲' if visible else '▼'}")

        def _toggle_settings_panel(self, minimized: bool) -> None:
            self.extra_opts_widget.setVisible(not minimized)
            self.settings_toggle_btn.setText("▼" if minimized else "▲")

        # ── Archive Helpers ──

        def _refresh_archive_cache_debounced(self) -> None:
            self._refresh_archive_cache(force=True)
            self._refresh_archive_badges()

        def _refresh_archive_cache(self, force: bool = False) -> None:
            dest_str = self.dest_edit.text().strip() or str(Path.home() / "Videos")
            if not force and dest_str == self._cached_archive_dest:
                return
            self._cached_archive_dest = dest_str
            archive_file = Path(dest_str).expanduser() / ".gettube_archive.txt"
            self._cached_archive_ids = load_archive(archive_file)

        def _refresh_archive_badges(self) -> None:
            use_arch = self.archive_chk.isChecked()
            self._refresh_archive_cache(force=True)
            prev = self._syncing
            self._syncing = True
            try:
                for key, meta in self.video_meta.items():
                    item = self.item_map.get(key)
                    if not item:
                        continue
                    vid = meta.get("id") or ""
                    if use_arch and vid and vid in self._cached_archive_ids:
                        if item.text(5) in ("Ready", "Archived"):
                            item.setText(5, "Archived")
                            item.setForeground(5, self._status_color("archived"))
                    elif item.text(5) == "Archived":
                        item.setText(5, "Ready")
                        item.setForeground(5, self.palette().text().color())
            finally:
                self._syncing = prev

        def _status_color(self, state: str) -> QColor:
            is_dark = self.theme_cb.currentText() == "dark" or (
                self.theme_cb.currentText() == "system" and self.palette().window().color().lightness() < 128
            )
            if state == "done":
                return QColor("#4ade80" if is_dark else "#15803d")
            if state == "fail":
                return QColor("#f87171" if is_dark else "#dc2626")
            if state == "paused":
                return QColor("#facc15" if is_dark else "#b45309")
            if state == "archived":
                return QColor("#94a3b8" if is_dark else "#64748b")
            return self.palette().text().color()

        # ── Selection & Filtering ──

        def _is_all_checked(self) -> bool:
            if self.tree.topLevelItemCount() == 0:
                return True
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                if (top.flags() & Qt.ItemFlag.ItemIsUserCheckable) and top.checkState(0) != Qt.CheckState.Checked:
                    return False
            return True

        def _on_header_clicked(self, logical_index: int) -> None:
            if logical_index != 0 or self.tree.topLevelItemCount() == 0:
                return
            target_check = not self._is_all_checked()
            state = Qt.CheckState.Checked if target_check else Qt.CheckState.Unchecked
            self._syncing = True
            try:
                for i in range(self.tree.topLevelItemCount()):
                    top = self.tree.topLevelItem(i)
                    if not top.isHidden():
                        if top.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                            top.setCheckState(0, state)
                        for c in range(top.childCount()):
                            child = top.child(c)
                            if not child.isHidden() and (child.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                                child.setCheckState(0, state)
            finally:
                self._syncing = False
            self._update_tree_headers()
            self._update_total_selected_size()
            if self.mode_cb.currentText() not in ("channel", "queue"):
                self._sync_items_box_from_tree()

        def _select_unarchived(self) -> None:
            self._refresh_archive_cache()
            self._syncing = True
            try:
                for key, meta in self.video_meta.items():
                    item = self.item_map.get(key)
                    if item and (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                        vid = meta.get("id") or ""
                        checked = not (vid and vid in self._cached_archive_ids)
                        item.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            finally:
                self._syncing = False
            self._update_tree_headers()
            self._update_total_selected_size()
            if self.mode_cb.currentText() not in ("channel", "queue"):
                self._sync_items_box_from_tree()

        def _invert_selection(self) -> None:
            self._syncing = True
            try:
                for key, item in self.item_map.items():
                    if key in self.preview_groups or key == "PL_ROOT":
                        continue
                    if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                        new_state = (
                            Qt.CheckState.Unchecked
                            if item.checkState(0) == Qt.CheckState.Checked
                            else Qt.CheckState.Checked
                        )
                        item.setCheckState(0, new_state)
            finally:
                self._syncing = False
            self._update_tree_headers()
            self._update_total_selected_size()
            if self.mode_cb.currentText() not in ("channel", "queue"):
                self._sync_items_box_from_tree()

        def _apply_tree_filter(self, text: str) -> None:
            needle = text.strip().lower()
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                if top.childCount() == 0:
                    match = (not needle) or needle in top.text(0).lower() or needle in top.text(5).lower()
                    top.setHidden(not match)
                else:
                    any_child = False
                    parent_match = bool(needle and needle in top.text(0).lower())
                    for c in range(top.childCount()):
                        child = top.child(c)
                        cmatch = (
                            (not needle)
                            or parent_match
                            or needle in child.text(0).lower()
                            or needle in child.text(5).lower()
                        )
                        child.setHidden(not cmatch)
                        if cmatch:
                            any_child = True
                    top.setHidden(bool(needle) and not any_child and not parent_match)
                    if needle and any_child:
                        top.setExpanded(True)

        def _sync_items_box_from_tree(self) -> None:
            checked_indices = []
            for key, node in self.item_map.items():
                if key.startswith("#") and node.checkState(0) == Qt.CheckState.Checked:
                    raw = key.lstrip("#").strip()
                    if raw.isdigit():
                        checked_indices.append(int(raw))
            self._syncing = True
            try:
                self.items_edit.setText(format_index_ranges(checked_indices))
            finally:
                self._syncing = False

        # ── Context Menu ──

        def _show_tree_context_menu(self, pos) -> None:
            item = self.tree.itemAt(pos)
            if not item:
                return
            key = item.data(0, Qt.ItemDataRole.UserRole) or ""
            meta = self.video_meta.get(key)
            url = (meta or {}).get("url") or ""
            if not url and key in self.preview_groups:
                url = self.preview_groups[key].get("url", "")
            elif not url and key.startswith("Q:"):
                url = key[2:]

            menu = QMenu(self)
            if url:
                act_open = QAction('Open in Browser', self)
                act_open.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
                menu.addAction(act_open)

                act_copy_url = QAction('Copy URL', self)
                act_copy_url.triggered.connect(lambda: QApplication.clipboard().setText(url))
                menu.addAction(act_copy_url)

            act_copy_title = QAction('Copy Title', self)
            act_copy_title.triggered.connect(lambda: QApplication.clipboard().setText(item.text(0)))
            menu.addAction(act_copy_title)

            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                act_toggle = QAction('Toggle Check', self)
                act_toggle.triggered.connect(
                    lambda: item.setCheckState(
                        0,
                        Qt.CheckState.Unchecked
                        if item.checkState(0) == Qt.CheckState.Checked
                        else Qt.CheckState.Checked,
                    )
                )
                menu.addAction(act_toggle)

            # Retry single failed item
            failed_match = next((f for f in self.failed_items if f.get("vkey") == key or f.get("tag") == key), None)
            if failed_match and not (self.worker_thread and self.worker_thread.is_alive()):
                act_retry = QAction('Retry This Item', self)
                act_retry.triggered.connect(lambda: self._start_retry_subset([failed_match]))
                menu.addAction(act_retry)

            menu.addSeparator()
            act_folder = QAction('Open Download Folder', self)
            act_folder.triggered.connect(self._open_dest_folder)
            menu.addAction(act_folder)

            menu.exec(self.tree.viewport().mapToGlobal(pos))

        # ── Batch Queue Management ──

        def _add_current_to_queue(self) -> None:
            url = normalize_url(self.url_edit.text())
            if not url or not url.startswith(("http://", "https://")):
                QMessageBox.warning(self, "Invalid URL", "Please enter a valid URL first.")
                return
            if url not in self.queue_urls:
                self.queue_urls.append(url)
                self._sync_queue_ui()
                self.signals.log.emit(f"[Queue] Added: {url}")
            else:
                self.signals.log.emit(f"[Queue] Already in queue: {url}")

        def _open_batch_dialog(self) -> None:
            dlg = BatchQueueDialog(self, self.queue_urls)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.queue_urls = dlg.urls()
                self._sync_queue_ui()
                if self.queue_urls:
                    self.mode_cb.setCurrentText("queue")
                    self._render_queue_in_tree()

        def _sync_queue_ui(self) -> None:
            self.queue_badge_btn.setText(f"Queue ({len(self.queue_urls)})")

        def _render_queue_in_tree(self) -> None:
            self._clear_tree(keep_items=True)
            self._syncing = True
            try:
                for i, u in enumerate(self.queue_urls, start=1):
                    key = f"Q:{u}"
                    node = QTreeWidgetItem(self.tree)
                    node.setText(0, f"{i:02d} - {u}")
                    node.setText(1, "—")
                    node.setText(2, "—")
                    node.setText(4, "-")
                    node.setText(5, "Queued")
                    node.setData(0, Qt.ItemDataRole.UserRole, key)
                    node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    node.setCheckState(0, Qt.CheckState.Checked)
                    self.tree.setItemWidget(node, 3, self._make_progress_bar(0))
                    self.item_map[key] = node
                    self.video_meta[key] = {"url": u, "title": u, "duration": 0, "est_bytes": 0}
            finally:
                self._syncing = False
            self.info_badge.setText(f"Batch Queue: {len(self.queue_urls)} URL(s)")
            self.info_badge.setVisible(bool(self.queue_urls))
            self._update_tree_headers()
            self._update_total_selected_size()

        # ── URL / Preview Logic ──

        def _on_mode_change(self, mode: str) -> None:
            self.type_cb.setEnabled(mode == "channel")
            self.clip_edit.setEnabled(mode == "video")
            if mode == "queue":
                self._render_queue_in_tree()
            else:
                self._schedule_preview()

        def _paste_url(self) -> None:
            cb = QApplication.clipboard()
            if cb:
                self.url_edit.setText(normalize_url(cb.text()))

        def _force_preview(self) -> None:
            if self.mode_cb.currentText() == "queue":
                self._render_queue_in_tree()
                return
            url = normalize_url(self.url_edit.text())
            if not url:
                QMessageBox.warning(self, "Missing URL", "Please enter a valid URL.")
                return
            if url != self.url_edit.text().strip():
                self.url_edit.blockSignals(True)
                self.url_edit.setText(url)
                self.url_edit.blockSignals(False)
            self._last_preview_key = ""
            self.preview_timer.stop()
            self._trigger_preview()

        def _on_url_changed(self, text: str) -> None:
            raw_stripped = text.strip()
            url = normalize_url(text)
            if not url or not url.startswith(("http://", "https://")):
                self.info_badge.setVisible(False)
                self.preview_timer.stop()
                return
            if url != raw_stripped:
                cursor = self.url_edit.cursorPosition()
                delta = len(url) - len(text)
                self.url_edit.blockSignals(True)
                self.url_edit.setText(url)
                self.url_edit.setCursorPosition(max(0, min(len(url), cursor + delta)))
                self.url_edit.blockSignals(False)

            if is_channel_url(url) and self.mode_cb.currentText() != "channel":
                self.mode_cb.setCurrentText("channel")
            elif is_playlist_url(url) and self.mode_cb.currentText() in ("video", "queue"):
                self.mode_cb.setCurrentText("playlist")
            elif has_embedded_playlist(url) and self.mode_cb.currentText() == "video":
                self.info_badge.setText("Hint: URL contains a playlist (list=) — switch Mode to 'playlist' to download all items.")
                self.info_badge.setVisible(True)
            elif not is_youtube_url(url) and self.mode_cb.currentText() == "channel":
                self.mode_cb.setCurrentText("video")

            self._schedule_preview()

        def _schedule_preview(self) -> None:
            if self.mode_cb.currentText() == "queue":
                return
            url = normalize_url(self.url_edit.text())
            if url and url.startswith(("http://", "https://")):
                self.preview_timer.start()

        def _update_total_selected_size(self) -> None:
            total_bytes = 0
            total_dur = 0.0
            selected_count = 0

            if self.preview_groups:
                for i in range(self.tree.topLevelItemCount()):
                    top = self.tree.topLevelItem(i)
                    tag = top.data(0, Qt.ItemDataRole.UserRole)
                    if tag not in self.preview_groups or top.checkState(0) == Qt.CheckState.Unchecked:
                        continue
                    if not self.preview_groups[tag].get("loaded"):
                        continue
                    for c in range(top.childCount()):
                        child = top.child(c)
                        vkey = child.data(0, Qt.ItemDataRole.UserRole)
                        if vkey in self.video_meta and child.checkState(0) == Qt.CheckState.Checked:
                            m = self.video_meta[vkey]
                            total_bytes += int(m.get("est_bytes") or 0)
                            total_dur += float(m.get("duration") or 0)
                            selected_count += 1
            else:
                for key, meta in self.video_meta.items():
                    item = self.item_map.get(key)
                    if item and item.checkState(0) == Qt.CheckState.Checked:
                        total_bytes += int(meta.get("est_bytes") or 0)
                        total_dur += float(meta.get("duration") or 0)
                        selected_count += 1

            parts = ['Downloads']
            if selected_count > 0:
                parts.append(f"Selected: {selected_count}")
                if total_dur > 0:
                    parts.append(fmt_duration(total_dur))
                parts.append(f"~{fmt_bytes(total_bytes)}" if total_bytes > 0 else "—")
            else:
                parts.append(f"Selected: —")
            self.tree_group.setTitle("  |  ".join(parts))

        def _recalc_preview_sizes(self) -> None:
            quality = self.quality_cb.currentText().strip() or "best"
            audio = self.audio_chk.isChecked()
            afmt = self.audio_fmt_cb.currentText()
            abr = self.audio_br_cb.currentText()
            self._syncing = True
            try:
                for tag, g in self.preview_groups.items():
                    if not g.get("loaded"):
                        continue
                    total_est = 0
                    for idx, it in enumerate(g.get("items", []), start=1):
                        est = estimate_bytes_by_quality(it.get("duration", 0), quality, audio, afmt, abr)
                        it["est_bytes"] = est
                        total_est += est
                        vkey = f"{tag}:{idx}"
                        if vkey in self.item_map:
                            self.item_map[vkey].setText(2, f"~{fmt_bytes(est)}" if est > 0 else "—")
                    g["est_bytes"] = total_est
                    if tag in self.item_map:
                        self.item_map[tag].setText(2, f"~{fmt_bytes(total_est)}" if total_est > 0 else "—")

                pl_total = 0
                for vkey, meta in self.video_meta.items():
                    if ":" in vkey:
                        continue
                    est = estimate_bytes_by_quality(meta.get("duration", 0), quality, audio, afmt, abr)
                    meta["est_bytes"] = est
                    pl_total += est
                    if vkey in self.item_map:
                        self.item_map[vkey].setText(2, f"~{fmt_bytes(est)}" if est > 0 else "—")
                if "PL_ROOT" in self.item_map:
                    self.item_map["PL_ROOT"].setText(2, f"~{fmt_bytes(pl_total)}" if pl_total > 0 else "—")
            finally:
                self._syncing = False
            self._update_total_selected_size()

        def _preview_opts(self, cookies: Optional[str], cookie_file: str, proxy: str) -> Dict[str, Any]:
            opts: Dict[str, Any] = {
                "extract_flat": "in_playlist",
                "skip_download": True,
                "ignoreerrors": True,
                "quiet": True,
                "socket_timeout": 25,
                "extractor_args": {"youtube": {"skip": ["dash", "hls"]}},
                "logger": SmartLogger(self.signals.log.emit),
            }
            if cookie_file and Path(cookie_file).is_file():
                opts["cookiefile"] = cookie_file
            elif cookies:
                opts["cookiesfrombrowser"] = (cookies,)
            if proxy:
                opts["proxy"] = proxy
            return opts

        def _trigger_preview(self) -> None:
            if yt_dlp is None or self.mode_cb.currentText() == "queue":
                return
            if self.worker_thread and self.worker_thread.is_alive():
                return
            url = normalize_url(self.url_edit.text())
            if not url:
                return
            ch_type = self.type_cb.currentText()
            key = f"{url}|{ch_type}"
            if key == self._last_preview_key:
                self._recalc_preview_sizes()
                return
            self._last_preview_key = key

            self._preview_gen += 1
            gen = self._preview_gen
            with self._lazy_lock:
                self._lazy_priority_queue.clear()

            self._refresh_archive_cache()
            self.status_lbl.setText("Fetching list...")
            cookie_choice = self.cookies_cb.currentText()
            cookies = None if cookie_choice == "None" else cookie_choice
            threading.Thread(
                target=self._fetch_preview_worker,
                args=(
                    gen,
                    url,
                    ch_type,
                    self.quality_cb.currentText().strip() or "best",
                    self.audio_chk.isChecked(),
                    self.audio_fmt_cb.currentText(),
                    self.audio_br_cb.currentText(),
                    cookies,
                    self.cookie_file_edit.text().strip(),
                    self.proxy_edit.text().strip(),
                ),
                daemon=True,
            ).start()

        def _build_channel_shells(self, url: str, ch_type: str, opts: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
            base = base_channel_url(url)
            ch_name = "Channel"
            shells: List[Dict[str, Any]] = []
            idx_counter = 1

            def add_shell(kind: str, title: str, folder: str, target_url: str) -> None:
                nonlocal idx_counter
                shells.append({
                    "tag": f"G{idx_counter:02d}",
                    "kind": kind,
                    "title": title,
                    "folder": folder,
                    "url": target_url,
                    "loaded": False,
                    "items": [],
                    "est_bytes": 0,
                })
                idx_counter += 1

            if ch_type in ("videos", "playlists", "all"):
                with yt_dlp.YoutubeDL(opts) as ydl:
                    pl_index_info = ydl.extract_info(f"{base}/playlists", download=False)
                if pl_index_info:
                    raw_ch = pl_index_info.get("channel") or pl_index_info.get("uploader") or ch_name
                    ch_name = re.sub(
                        r"\s*-\s*(Videos|Shorts|Streams|Playlists)$", "", raw_ch, flags=re.IGNORECASE
                    ).strip()
                    for pl in pl_index_info.get("entries") or []:
                        if not pl:
                            continue
                        pl_url = pl.get("url") or pl.get("webpage_url")
                        if not pl_url:
                            continue
                        if not pl_url.startswith("http"):
                            pl_url = f"https://www.youtube.com/playlist?list={pl_url}"
                        pl_title = pl.get("title") or "Playlist"
                        add_shell("playlist", pl_title, sanitize(pl_title, max_len=80), pl_url)

            if ch_type in ("videos", "all"):
                add_shell("general", "General Videos", "General Videos", f"{base}/videos")
            if ch_type in ("shorts", "all"):
                add_shell("shorts", "Shorts", "Shorts", f"{base}/shorts")
            if ch_type in ("streams", "all"):
                add_shell("streams", "Live / Streams", "Streams", f"{base}/streams")

            return ch_name, shells

        def _fetch_channel_group_items(
            self,
            shell: Dict[str, Any],
            opts: Dict[str, Any],
            quality: str,
            audio: bool,
            afmt: str,
            abr: str,
            playlist_video_ids: Optional[Set[str]] = None,
        ) -> List[Dict[str, Any]]:
            kind = shell["kind"]
            with yt_dlp.YoutubeDL(opts) as ydl:
                pdata = ydl.extract_info(shell["url"], download=False)
            items: List[Dict[str, Any]] = []
            if not pdata:
                return items
            for i, e in enumerate(pdata.get("entries") or [], start=1):
                if not e:
                    continue
                vid = e.get("id") or ""
                if kind == "playlist" and vid and playlist_video_ids is not None:
                    playlist_video_ids.add(vid)
                if kind == "general" and vid and playlist_video_ids is not None and vid in playlist_video_ids:
                    continue
                dur = float(e.get("duration") or (45 if kind == "shorts" else 0))
                est = estimate_bytes_by_quality(dur, quality, audio, afmt, abr)
                iurl = e.get("url") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
                if not iurl.startswith("http"):
                    iurl = f"https://www.youtube.com/watch?v={iurl}"
                items.append({
                    "index": i,
                    "id": vid,
                    "title": e.get("title") or f"Video_{i}",
                    "url": iurl,
                    "duration": dur,
                    "est_bytes": est,
                    "uploader": e.get("uploader") or e.get("channel") or "",
                    "upload_date": e.get("upload_date") or "",
                    "is_short": kind == "shorts",
                })
            return items

        def _fetch_preview_worker(
            self,
            gen: int,
            url: str,
            ch_type: str,
            quality: str,
            audio: bool,
            afmt: str,
            abr: str,
            cookies: Optional[str],
            cookie_file: str,
            proxy: str,
        ) -> None:
            opts = self._preview_opts(cookies, cookie_file, proxy)
            try:
                if is_channel_url(url):
                    ch_name, shells = self._build_channel_shells(url, ch_type, opts)
                    if gen != self._preview_gen:
                        return
                    self.signals.channel_skeleton.emit(gen, ch_name, shells)
                    pending = list(shells)
                    playlist_video_ids: Set[str] = set()
                    while pending and gen == self._preview_gen:
                        next_shell = None
                        with self._lazy_lock:
                            while self._lazy_priority_queue:
                                prio = self._lazy_priority_queue.pop(0)
                                match = next((s for s in pending if s["tag"] == prio), None)
                                if match:
                                    next_shell = match
                                    break
                        if next_shell is None:
                            next_shell = pending[0]
                        pending.remove(next_shell)

                        self.signals.status.emit(f"Loading: {next_shell['title']}...")
                        items = self._fetch_channel_group_items(
                            next_shell, opts, quality, audio, afmt, abr, playlist_video_ids
                        )
                        if gen != self._preview_gen:
                            return
                        self.signals.group_loaded.emit(gen, next_shell["tag"], items)

                    if gen == self._preview_gen:
                        self.signals.status.emit(f"Channel ready ({len(shells)} section(s))")
                    return

                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                if gen != self._preview_gen:
                    return
                if not info:
                    self.signals.flat_preview.emit(gen, "error", "", [])
                    return

                if "entries" in info and info["entries"] is not None:
                    host = "https://music.youtube.com" if is_yt_music(url) else "https://www.youtube.com"
                    entries = []
                    for idx, e in enumerate(info["entries"], start=1):
                        if not e:
                            continue
                        dur = float(e.get("duration") or 0)
                        iurl = e.get("url") or e.get("webpage_url") or ""
                        if iurl and not iurl.startswith("http"):
                            iurl = f"{host}/watch?v={iurl}" if is_youtube_url(url) else iurl
                        entries.append({
                            "index": e.get("playlist_index") or idx,
                            "id": e.get("id") or "",
                            "title": e.get("title") or f"Video_{idx}",
                            "url": iurl,
                            "duration": dur,
                            "uploader": e.get("uploader") or e.get("channel") or "",
                            "upload_date": e.get("upload_date") or "",
                            "est_bytes": estimate_bytes_by_quality(dur, quality, audio, afmt, abr),
                        })
                    self.signals.flat_preview.emit(gen, "playlist", info.get("title") or "Playlist", entries)
                else:
                    dur = float(info.get("duration") or 0)
                    est = extract_stream_size(info, quality, audio, afmt, abr) if dur >= 0 else 0
                    self.signals.flat_preview.emit(
                        gen,
                        "video",
                        info.get("title") or "Video",
                        [{
                            "index": 1,
                            "id": info.get("id") or "",
                            "title": info.get("title") or "Video",
                            "url": info.get("webpage_url") or url,
                            "duration": dur,
                            "uploader": info.get("uploader") or info.get("channel") or "",
                            "upload_date": info.get("upload_date") or "",
                            "est_bytes": est,
                        }],
                    )
            except Exception as exc:
                self.signals.log.emit(f"[Preview Error] {exc}")
                if gen == self._preview_gen:
                    self.signals.flat_preview.emit(gen, "error", "", [])

        def _make_progress_bar(self, value: int = 0) -> QProgressBar:
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(max(0, min(100, value)))
            bar.setTextVisible(True)
            return bar

        def _on_channel_skeleton(self, gen: int, ch_name: str, shells: list) -> None:
            if gen != self._preview_gen:
                return
            self._clear_tree(keep_items=False)
            self.info_badge.setText(f"Channel: {ch_name}")
            self.info_badge.setVisible(True)
            self.items_edit.clear()

            self._syncing = True
            try:
                for g in shells:
                    tag = g["tag"]
                    self.preview_groups[tag] = g
                    node = QTreeWidgetItem(self.tree)
                    node.setText(0, g["title"])
                    node.setText(1, "—")
                    node.setText(2, "—")
                    node.setText(4, "-")
                    node.setText(5, "Loading list...")
                    node.setData(0, Qt.ItemDataRole.UserRole, tag)
                    node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
                    node.setCheckState(0, Qt.CheckState.Checked)
                    node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)

                    placeholder = QTreeWidgetItem(node)
                    placeholder.setText(0, "Loading videos...")
                    placeholder.setDisabled(True)

                    self.tree.setItemWidget(node, 3, self._make_progress_bar(0))
                    self.item_map[tag] = node
            finally:
                self._syncing = False
            self._update_tree_headers()
            self._update_total_selected_size()

        def _on_group_loaded(self, gen: int, tag: str, items: list) -> None:
            if gen != self._preview_gen or tag not in self.preview_groups or tag not in self.item_map:
                return
            g = self.preview_groups[tag]
            g["loaded"] = True
            g["items"] = items
            quality = self.quality_cb.currentText().strip() or "best"
            audio = self.audio_chk.isChecked()
            afmt = self.audio_fmt_cb.currentText()
            abr = self.audio_br_cb.currentText()
            use_arch = self.archive_chk.isChecked()

            total_est = 0
            total_dur = 0.0
            archived_cnt = 0
            node = self.item_map[tag]
            default_state = (
                Qt.CheckState.Unchecked if node.checkState(0) == Qt.CheckState.Unchecked else Qt.CheckState.Checked
            )
            pad = max(3, len(str(len(items))))

            self._syncing = True
            try:
                node.takeChildren()
                for idx, it in enumerate(items, start=1):
                    it["index"] = idx
                    dur = float(it.get("duration") or 0)
                    est = estimate_bytes_by_quality(dur, quality, audio, afmt, abr)
                    it["est_bytes"] = est
                    total_est += est
                    total_dur += dur

                    is_arch = use_arch and bool(it.get("id")) and it["id"] in self._cached_archive_ids
                    if is_arch:
                        archived_cnt += 1

                    vkey = f"{tag}:{idx}"
                    child = QTreeWidgetItem(node)
                    child.setText(0, f"{idx:0{pad}d} - {sanitize(it['title'], max_len=70)}")
                    child.setText(1, fmt_duration(dur))
                    child.setText(2, f"~{fmt_bytes(est)}" if est > 0 else "—")
                    child.setText(4, "-")
                    child.setText(5, "Archived" if is_arch else "Ready")
                    if is_arch:
                        child.setForeground(5, self._status_color("archived"))
                    child.setData(0, Qt.ItemDataRole.UserRole, vkey)
                    child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    child.setCheckState(0, default_state)

                    self.tree.setItemWidget(child, 3, self._make_progress_bar(100 if is_arch else 0))
                    self.item_map[vkey] = child
                    self.video_meta[vkey] = it

                g["est_bytes"] = total_est
                label = f"{g['title']} ({len(items)}" + (f", {archived_cnt} archived" if archived_cnt else "") + ")"
                node.setText(0, label)
                node.setText(1, fmt_duration(total_dur))
                node.setText(2, f"~{fmt_bytes(total_est)}" if total_est > 0 else "—")
                node.setText(5, "Ready" if items else "Empty")
                if not items:
                    node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicator)
            finally:
                self._syncing = False
            self._update_total_selected_size()

        def _on_tree_item_expanded(self, item: QTreeWidgetItem) -> None:
            key = item.data(0, Qt.ItemDataRole.UserRole)
            if key in self.preview_groups and not self.preview_groups[key].get("loaded"):
                with self._lazy_lock:
                    if key not in self._lazy_priority_queue:
                        self._lazy_priority_queue.insert(0, key)

        def _on_flat_preview(self, gen: int, kind: str, name: str, entries: list) -> None:
            if gen != self._preview_gen:
                return
            if kind == "error":
                self.info_badge.setVisible(False)
                self.status_lbl.setText("Preview failed")
                self._update_total_selected_size()
                return

            self._clear_tree(keep_items=False)
            self.info_badge.setVisible(False)
            use_arch = self.archive_chk.isChecked()
            pad = max(2, len(str(max((e.get("index", 1) for e in entries), default=1))))

            self._syncing = True
            try:
                if kind == "playlist":
                    parent = QTreeWidgetItem(self.tree)
                    parent_key = "PL_ROOT"
                    total_est = sum(int(e.get("est_bytes") or 0) for e in entries)
                    total_dur = sum(float(e.get("duration") or 0) for e in entries)
                    archived_cnt = sum(1 for e in entries if use_arch and e.get("id") in self._cached_archive_ids)
                    pl_lbl = f"{name} ({len(entries)}" + (f", {archived_cnt} archived" if archived_cnt else "") + ")"
                    parent.setText(0, pl_lbl)
                    parent.setText(1, fmt_duration(total_dur))
                    parent.setText(2, f"~{fmt_bytes(total_est)}" if total_est > 0 else "—")
                    parent.setText(4, "-")
                    parent.setText(5, "Ready")
                    parent.setData(0, Qt.ItemDataRole.UserRole, parent_key)
                    parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
                    parent.setCheckState(0, Qt.CheckState.Checked)
                    parent.setExpanded(True)
                    self.tree.setItemWidget(parent, 3, self._make_progress_bar(0))
                    self.item_map[parent_key] = parent

                    for e in entries:
                        idx = e["index"]
                        key = f"#{idx}"
                        is_arch = use_arch and bool(e.get("id")) and e["id"] in self._cached_archive_ids
                        child = QTreeWidgetItem(parent)
                        child.setText(0, f"{idx:0{pad}d} - {sanitize(e['title'], max_len=70)}")
                        child.setText(1, fmt_duration(e.get("duration")))
                        est = e.get("est_bytes") or 0
                        child.setText(2, f"~{fmt_bytes(est)}" if est > 0 else "—")
                        child.setText(4, "-")
                        child.setText(5, "Archived" if is_arch else "Ready")
                        if is_arch:
                            child.setForeground(5, self._status_color("archived"))
                        child.setData(0, Qt.ItemDataRole.UserRole, key)
                        child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        child.setCheckState(0, Qt.CheckState.Checked)
                        self.tree.setItemWidget(child, 3, self._make_progress_bar(100 if is_arch else 0))
                        self.item_map[key] = child
                        self.video_meta[key] = e

                    self.items_edit.setText(format_index_ranges([e["index"] for e in entries]))
                    self.status_lbl.setText(f"Preview: {len(entries)} item(s)")
                else:
                    for e in entries:
                        idx = e["index"]
                        key = f"#{idx}"
                        is_arch = use_arch and bool(e.get("id")) and e["id"] in self._cached_archive_ids
                        node = QTreeWidgetItem(self.tree)
                        node.setText(0, f"{idx:02d} - {sanitize(e['title'], max_len=70)}")
                        node.setText(1, fmt_duration(e.get("duration")))
                        est = e.get("est_bytes") or 0
                        node.setText(2, f"~{fmt_bytes(est)}" if est > 0 else "—")
                        node.setText(4, "-")
                        node.setText(5, "Archived" if is_arch else "Ready")
                        if is_arch:
                            node.setForeground(5, self._status_color("archived"))
                        node.setData(0, Qt.ItemDataRole.UserRole, key)
                        node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        node.setCheckState(0, Qt.CheckState.Checked)
                        self.tree.setItemWidget(node, 3, self._make_progress_bar(100 if is_arch else 0))
                        self.item_map[key] = node
                        self.video_meta[key] = e
                    self.items_edit.clear()
                    self.status_lbl.setText("Video ready")
            finally:
                self._syncing = False
            self._update_tree_headers()
            self._update_total_selected_size()

        def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
            if self._syncing or column != 0:
                return
            if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                return
            self._update_total_selected_size()
            self._update_tree_headers()
            if self.mode_cb.currentText() in ("channel", "queue"):
                return
            self._sync_items_box_from_tree()

        def _on_items_text_edited(self, text: str) -> None:
            if self._syncing or not self.item_map or self.mode_cb.currentText() in ("channel", "queue"):
                return
            selected = parse_index_ranges(text)
            self._syncing = True
            try:
                for key, node in self.item_map.items():
                    if key.startswith("#"):
                        raw = key.lstrip("#").strip()
                        if raw.isdigit():
                            idx = int(raw)
                            node.setCheckState(
                                0,
                                Qt.CheckState.Checked if (not text.strip() or idx in selected) else Qt.CheckState.Unchecked,
                            )
            finally:
                self._syncing = False
            self._update_total_selected_size()

        # ── File / Folder Helpers ──

        def _browse_dir(self) -> None:
            current = self.dest_edit.text().strip()
            init_dir = str(Path(current).expanduser()) if current and Path(current).expanduser().is_dir() else str(Path.home())
            chosen = QFileDialog.getExistingDirectory(self, "Select Download Folder", init_dir)
            if chosen:
                self.dest_edit.setText(chosen)

        def _browse_cookie_file(self) -> None:
            path, _ = QFileDialog.getOpenFileName(self, "Select cookies.txt", "", "Text files (*.txt);;All files (*)")
            if path:
                self.cookie_file_edit.setText(path)

        def _open_dest_folder(self) -> None:
            path = Path(self.dest_edit.text().strip() or ".").expanduser().resolve()
            path.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

        def _open_archive_file(self) -> None:
            path = Path(self.dest_edit.text().strip() or ".").expanduser().resolve() / ".gettube_archive.txt"
            if not path.exists():
                QMessageBox.information(self, "Archive", f"No archive file yet at:\n{path}")
                return
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

        def _save_log(self) -> None:
            path, _ = QFileDialog.getSaveFileName(self, "Save Events Log", "gettube_log.txt", "Text files (*.txt)")
            if path:
                try:
                    Path(path).write_text(self.log_edit.toPlainText(), encoding="utf-8")
                except OSError as exc:
                    QMessageBox.warning(self, "Save Failed", str(exc))

        def _clear_all_list(self) -> None:
            if self.worker_thread and self.worker_thread.is_alive():
                return
            self._clear_tree(keep_items=False)
            self.failed_items.clear()
            self.retry_failed_btn.setText(f"Retry Failed (0)")
            self.retry_failed_btn.setEnabled(False)
            self.global_bar.setValue(0)
            self.global_summary_lbl.setText(f"Overall: —")
            self._last_preview_key = ""

        def _clear_tree(self, keep_items: bool = False) -> None:
            self._syncing = True
            try:
                self.tree.clear()
                self.item_map.clear()
                self.preview_groups.clear()
                self.video_meta.clear()
                if not keep_items:
                    self.items_edit.clear()
            finally:
                self._syncing = False
            self._update_tree_headers()
            self._update_total_selected_size()

        def _append_log(self, msg: str) -> None:
            stamp = time.strftime("%H:%M:%S")
            self.log_edit.appendPlainText(f"[{stamp}] {msg}")

        def set_status_text(self, text: str) -> None:
            self.status_lbl.setText(text)

        def _on_global_progress(self, pct: int, summary: str) -> None:
            self.global_bar.setValue(max(0, min(100, pct)))
            self.global_summary_lbl.setText(summary)

        def _upsert_row(
            self,
            key: str,
            title: str,
            dur_str: str,
            size_str: str,
            pct: int,
            speed: str,
            status: str,
            state: str,
        ) -> None:
            prev_sync = self._syncing
            self._syncing = True
            try:
                item = self.item_map.get(key)
                if item is None:
                    if "::" in key:
                        parent_key = key.split("::", 1)[0]
                        parent_item = self.item_map.get(parent_key)
                        item = QTreeWidgetItem(parent_item) if parent_item is not None else QTreeWidgetItem(self.tree)
                    else:
                        item = QTreeWidgetItem(self.tree)
                    item.setData(0, Qt.ItemDataRole.UserRole, key)
                    self.tree.setItemWidget(item, 3, self._make_progress_bar(max(0, pct)))
                    self.item_map[key] = item

                if title:
                    item.setText(0, title)
                if dur_str:
                    item.setText(1, dur_str)
                if size_str:
                    item.setText(2, size_str)
                bar = self.tree.itemWidget(item, 3)
                if isinstance(bar, QProgressBar) and pct >= 0:
                    bar.setValue(min(100, pct))
                if speed:
                    item.setText(4, speed)
                if status:
                    item.setText(5, status)
                item.setForeground(5, self._status_color(state))
            finally:
                self._syncing = prev_sync

        def _emit_global_snapshot(self) -> None:
            snap = self.tracker.snapshot()
            parts = [f"{snap['done']}/{snap['total']}"]
            if snap["failed"] > 0:
                parts.append(f"✘ {snap['failed']}")
            if snap["bytes"] > 0:
                parts.append(fmt_bytes(snap["bytes"]))
            if snap["speed"] > 0:
                parts.append(fmt_speed(snap["speed"]))
            if snap["eta"] >= 0:
                parts.append(f"ETA {fmt_eta(snap['eta'])}")
            self.signals.global_progress.emit(snap["pct"], " | ".join(parts))

        # ── Startup Checks & yt-dlp Updater ──

        def _check_startup_deps(self) -> None:
            yt_ver = getattr(yt_dlp, "version", None)
            yt_ver_str = getattr(yt_ver, "__version__", "unknown") if yt_ver else "MISSING"
            ffmpeg_ok = bool(shutil.which("ffmpeg"))
            aria_ok = bool(shutil.which("aria2c"))
            self.signals.log.emit(
                f"gettube v{__version__} ready | yt-dlp: {yt_ver_str} | "
                f"ffmpeg: {'OK' if ffmpeg_ok else 'MISSING'} | aria2c: {'OK' if aria_ok else 'no'}"
            )
            if not ffmpeg_ok:
                self.signals.log.emit("[Warn] ffmpeg not found — merging HD video, MP3 conversion, and metadata/subs embedding will fail.")

        def _update_ytdlp(self) -> None:
            self.update_btn.setEnabled(False)
            self.signals.log.emit("Updating yt-dlp via pip...")

            def run() -> None:
                try:
                    proc = subprocess.run(
                        [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
                        capture_output=True,
                        text=True,
                        timeout=180,
                    )
                    out = (proc.stdout or "") + (proc.stderr or "")
                    self.signals.update_done.emit(proc.returncode == 0, out.strip()[-500:])
                except Exception as exc:
                    self.signals.update_done.emit(False, str(exc))

            threading.Thread(target=run, daemon=True).start()

        def _on_update_done(self, ok: bool, detail: str) -> None:
            self.update_btn.setEnabled(True)
            if ok:
                self.signals.log.emit(f"yt-dlp updated successfully. Restart gettube to use the new version.\n{detail}")
                QMessageBox.information(self, "yt-dlp Updated", "yt-dlp update completed.\nRestart gettube to apply it.")
            else:
                self.signals.log.emit(f"[Error] yt-dlp update failed:\n{detail}")
                QMessageBox.warning(self, "Update Failed", f"Could not update yt-dlp:\n{detail}")

        # ── Pause / Resume / Cancel / Close ──

        def _toggle_pause(self) -> None:
            if self.worker_thread and self.worker_thread.is_alive():
                if not self.pause_event.is_set():
                    self.pause_event.set()
                    self.pause_btn.setText('Resume')
                    self.status_lbl.setText("Paused")
                    self.signals.log.emit("Paused — click Resume to continue (completed items are skipped).")
            elif self.active_cfg:
                self.pause_event.clear()
                self.cancel_event.clear()
                self.pause_btn.setText('Pause')
                self.pause_btn.setEnabled(True)
                self.start_btn.setEnabled(False)
                self.cancel_btn.setEnabled(True)
                self.retry_failed_btn.setEnabled(False)
                self.status_lbl.setText("Resuming...")
                self.signals.log.emit("Resuming download session...")
                self.worker_thread = threading.Thread(target=self._run_worker, args=(self.active_cfg,), daemon=True)
                self.worker_thread.start()

        def _cancel_download(self) -> None:
            self.cancel_event.set()
            self.pause_event.clear()
            self.status_lbl.setText("Cancelling...")
            self.signals.log.emit("Cancel requested — stopping active workers.")

        def closeEvent(self, event) -> None:
            if self.worker_thread and self.worker_thread.is_alive():
                reply = QMessageBox.question(
                    self,
                    "Downloads Running",
                    "Downloads are still in progress. Stop them and exit?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
                self.cancel_event.set()
                self.pause_event.clear()
            save_settings(self._collect_settings())
            event.accept()

        # ── Job Preparation ──

        def _build_runtime_cfg(self) -> Dict[str, Any]:
            s = self._collect_settings()
            dest = Path(s["dest"]).expanduser().resolve()
            dest.mkdir(parents=True, exist_ok=True)
            cookies = None if s["cookies_browser"] == "None" else s["cookies_browser"]
            return {
                "url": normalize_url(self.url_edit.text()),
                "mode": s["mode"],
                "ch_type": s["ch_type"],
                "quality": s["quality"],
                "container": s["container"],
                "dest": dest,
                "jobs": s["jobs"],
                "channels": s["connections"],
                "engine": s["engine"],
                "items": self.items_edit.text().strip(),
                "cookies": cookies,
                "cookie_file": s["cookie_file"],
                "proxy": s["proxy"],
                "speed_limit_kbps": s["speed_limit_kbps"],
                "max_retries": s["max_retries"],
                "force": s["force_infinite"],
                "audio": s["audio_only"],
                "audio_format": s["audio_format"],
                "audio_bitrate": s["audio_bitrate"],
                "number": s["number"],
                "description": s["description"],
                "no_cover": not s["embed_cover"],
                "embed_metadata": s["embed_metadata"],
                "embed_chapters": s["embed_chapters"],
                "split_chapters": s["split_chapters"],
                "subtitles": s["subtitles"],
                "auto_subs": s["auto_subs"],
                "embed_subs": s["embed_subs"],
                "sub_langs": s["sub_langs"],
                "sponsorblock": s["sponsorblock"],
                "no_archive": not s["use_archive"],
                "no_subfolder": not s["subfolder"],
                "template": s["filename_template"],
                "length": s["max_filename_len"],
                "clip_range": self.clip_edit.text().strip() if s["mode"] == "video" else "",
                "date_after": s["date_after"],
                "date_before": s["date_before"],
                "channel_name": self.info_badge.text().replace("Channel:", "").strip() or "Channel",
                "selected_groups": self._selected_channel_groups() if s["mode"] == "channel" else [],
                "queue_urls": self._selected_queue_urls() if s["mode"] == "queue" else [],
                "retry_items": None,
            }

        def _selected_channel_groups(self) -> List[Dict[str, Any]]:
            selected = []
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                tag = top.data(0, Qt.ItemDataRole.UserRole)
                if tag not in self.preview_groups or top.checkState(0) == Qt.CheckState.Unchecked:
                    continue
                g = dict(self.preview_groups[tag])
                if g.get("loaded"):
                    checked_items = []
                    for c in range(top.childCount()):
                        child = top.child(c)
                        vkey = child.data(0, Qt.ItemDataRole.UserRole)
                        if vkey in self.video_meta and child.checkState(0) == Qt.CheckState.Checked:
                            item_copy = dict(self.video_meta[vkey])
                            item_copy["_vkey"] = vkey
                            checked_items.append(item_copy)
                    g["items"] = checked_items
                    if not checked_items:
                        continue
                selected.append(g)
            order = {"playlist": 0, "general": 1, "shorts": 2, "streams": 3}
            selected.sort(key=lambda grp: order.get(grp["kind"], 1))
            return selected

        def _selected_queue_urls(self) -> List[str]:
            urls = []
            for u in self.queue_urls:
                item = self.item_map.get(f"Q:{u}")
                if item is None or item.checkState(0) == Qt.CheckState.Checked:
                    urls.append(u)
            return urls

        def _start_download(self) -> None:
            if yt_dlp is None:
                QMessageBox.critical(self, "Missing Dependency", "Python module 'yt_dlp' is not installed.")
                return
            if self.worker_thread and self.worker_thread.is_alive():
                return

            cfg = self._build_runtime_cfg()
            if cfg["mode"] == "queue":
                if not cfg["queue_urls"]:
                    QMessageBox.warning(self, "Empty Queue", "Add at least one URL to the Batch Queue first.")
                    return
            elif not cfg["url"]:
                QMessageBox.warning(self, "Missing URL", "Please enter a valid URL.")
                return

            if cfg["url"] and cfg["url"] != self.url_edit.text().strip():
                self.url_edit.blockSignals(True)
                self.url_edit.setText(cfg["url"])
                self.url_edit.blockSignals(False)

            save_settings(self._collect_settings())
            with self._session_lock:
                self._session_completed.clear()
            self.failed_items.clear()
            self._launch_worker(cfg)

        def _retry_failed_items(self) -> None:
            if self.failed_items:
                self._start_retry_subset(list(self.failed_items))

        def _start_retry_subset(self, items: List[Dict[str, Any]]) -> None:
            if yt_dlp is None or not items or (self.worker_thread and self.worker_thread.is_alive()):
                return
            cfg = self._build_runtime_cfg()
            cfg["retry_items"] = items
            self.failed_items.clear()
            self.signals.log.emit(f"Retrying {len(items)} failed item(s)...")
            self._launch_worker(cfg)

        def _launch_worker(self, cfg: Dict[str, Any]) -> None:
            self.active_cfg = cfg
            self.cancel_event.clear()
            self.pause_event.clear()
            self.start_btn.setEnabled(False)
            self.pause_btn.setText('Pause')
            self.pause_btn.setEnabled(True)
            self.cancel_btn.setEnabled(True)
            self.retry_failed_btn.setEnabled(False)
            self.global_bar.setValue(0)
            self.status_lbl.setText("Preparing...")
            self.worker_thread = threading.Thread(target=self._run_worker, args=(cfg,), daemon=True)
            self.worker_thread.start()

        def _on_worker_finished(self, paused: bool, cancelled: bool, failures: int, failed_list: list) -> None:
            self._cached_archive_dest = ""
            self.failed_items = list(failed_list)
            self.retry_failed_btn.setText(f"Retry Failed ({len(self.failed_items)})")
            self.retry_failed_btn.setEnabled(bool(self.failed_items) and not paused)

            self.start_btn.setEnabled(True)
            if paused:
                self.pause_btn.setText('Resume')
                self.pause_btn.setEnabled(True)
                self.cancel_btn.setEnabled(False)
                self.status_lbl.setText("Paused")
            else:
                self.pause_btn.setText('Pause')
                self.pause_btn.setEnabled(False)
                self.cancel_btn.setEnabled(False)
                if cancelled:
                    self.status_lbl.setText("Cancelled")
                elif failures == 0:
                    self.status_lbl.setText("Completed ✔")
                    QApplication.alert(self)
                else:
                    self.status_lbl.setText(f"Done ({failures} failed)")
                    QApplication.alert(self)

        # ── Unified Download Engine ──

        def _make_item_id_key(self, item: Dict[str, Any]) -> str:
            vid = item.get("id") or ""
            return vid if (vid and vid != "N/A") else (item.get("url") or item.get("title") or "")

        def _execute_single_download(
            self,
            item: Dict[str, Any],
            cfg: Dict[str, Any],
            target_dir: Path,
            archive_file: Path,
            archived_ids: Set[str],
            pad_width: int = 2,
            parent_tag: Optional[str] = None,
            is_batch: bool = False,
            log_prefix: str = "",
        ) -> Tuple[bool, int, bool]:
            """
            Download one media item with smart retry + backoff + throttled UI updates.
            Returns (succeeded, final_bytes, skipped_permanent).
            """
            idx = int(item.get("index") or 1)
            raw_title = item.get("title") or f"Item_{idx}"
            url = item.get("url") or ""
            row_key = item.get("_vkey") or f"#{idx}"
            dur_str = fmt_duration(item.get("duration") or item.get("duration_sec") or 0)
            short = sanitize(raw_title, max_len=60)
            prefix_label = f"[{log_prefix}] " if log_prefix else ""

            base_name = format_filename(
                template=cfg.get("template", "{index} - {title}"),
                title=raw_title,
                index=idx,
                pad_width=pad_width,
                use_number=bool(cfg.get("number", True)),
                max_len=int(cfg.get("length", 80)),
                vid_id=item.get("id") or "",
                uploader=item.get("uploader") or "",
                upload_date=item.get("upload_date") or "",
            )

            max_retries = int(cfg.get("max_retries", 3))
            force_inf = bool(cfg.get("force", False))
            attempt = 0

            while not (self.cancel_event.is_set() or self.pause_event.is_set()):
                use_aria2 = should_use_aria2(cfg, str(target_dir / base_name))
                logger = SmartLogger(self.signals.log.emit)
                opts = build_ydl_options(
                    cfg,
                    use_aria2=use_aria2,
                    logger=logger,
                    download_range_factory=_ytdlp_download_range_func,
                )
                opts["outtmpl"] = str(target_dir / f"{base_name}.%(ext)s")
                opts["noplaylist"] = True

                # Match date filters if set
                date_after = opts.pop("_date_after", "")
                date_before = opts.pop("_date_before", "")
                if date_after or date_before:
                    def _date_match(info_dict: Dict[str, Any], *, incomplete: bool = False) -> Optional[str]:
                        ud = info_dict.get("upload_date") or ""
                        if not ud or incomplete:
                            return None
                        if date_after and ud < date_after:
                            return f"Uploaded {ud} before {date_after}"
                        if date_before and ud > date_before:
                            return f"Uploaded {ud} after {date_before}"
                        return None
                    opts["match_filter"] = _date_match

                start_t = time.monotonic()
                est_total = int(item.get("est_bytes") or 0)
                stop_mon = threading.Event()
                done_flag = False
                dl_lock = threading.Lock()

                status_txt = "Downloading" if attempt == 0 else f"Retry #{attempt}..."
                vkey_raw = item.get("_vkey") or ""
                title_disp = f"{idx:0{pad_width}d} - {short}" if (not vkey_raw or "::" in vkey_raw) else ""
                self.signals.row_update.emit(row_key, title_disp, dur_str, "", 0 if attempt == 0 else -1, "0.0 B/s", status_txt, "active")

                def aria2_watcher() -> None:
                    while not stop_mon.wait(0.4):
                        if self.cancel_event.is_set() or self.pause_event.is_set():
                            continue
                        cur = disk_bytes(target_dir, base_name, include_partial=True)
                        if cur > 0:
                            elapsed = max(time.monotonic() - start_t, 0.1)
                            spd = fmt_speed(cur / elapsed)
                            self.tracker.update_item(row_key, cur, est_total)
                            if self.tracker.should_emit(row_key):
                                pct = int(max(0.0, min(99.0, (cur / est_total) * 100.0))) if est_total > 0 else -1
                                self.signals.row_update.emit(row_key, "", "", "", pct, spd, "Downloading", "active")
                                self._emit_global_snapshot()

                def hook(d: Dict[str, Any]) -> None:
                    nonlocal done_flag
                    if self.cancel_event.is_set():
                        raise DownloadCancelled()
                    if self.pause_event.is_set():
                        raise DownloadPaused()
                    st = d.get("status")
                    if st == "downloading":
                        tot = int(d.get("total_bytes") or d.get("total_bytes_estimate") or est_total or 0)
                        dl = int(d.get("downloaded_bytes") or 0)
                        self.tracker.update_item(row_key, dl, tot)
                        if self.tracker.should_emit(row_key):
                            spd_raw = d.get("speed") or (dl / max(time.monotonic() - start_t, 0.1))
                            pct = int(max(0.0, min(99.0, (dl / tot) * 100.0))) if tot > 0 else -1
                            self.signals.row_update.emit(row_key, "", "", "", pct, fmt_speed(spd_raw), "Downloading", "active")
                            self._emit_global_snapshot()
                    elif st == "finished":
                        with dl_lock:
                            if done_flag:
                                return
                            done_flag = True
                        stop_mon.set()
                        self.signals.row_update.emit(row_key, "", "", "", 99, "-", "Processing...", "active")

                opts["progress_hooks"] = [hook]
                mon_thread: Optional[threading.Thread] = None

                try:
                    # Only pre-fetch estimate for aria2c if we don't already have one from preview
                    if use_aria2 and est_total <= 0:
                        try:
                            p_opts = dict(opts)
                            p_opts["progress_hooks"] = []
                            p_opts["skip_download"] = True
                            p_opts.pop("external_downloader", None)
                            with yt_dlp.YoutubeDL(p_opts) as py:
                                pinfo = py.extract_info(url, download=False)
                            if isinstance(pinfo, dict):
                                est_total = extract_stream_size(
                                    pinfo, cfg["quality"], cfg["audio"], cfg["audio_format"], cfg["audio_bitrate"]
                                )
                        except Exception:
                            est_total = 0

                    if use_aria2:
                        if est_total > 0:
                            self.signals.row_update.emit(row_key, "", "", f"~{fmt_bytes(est_total)}", -1, "-", "Downloading", "active")
                        mon_thread = threading.Thread(target=aria2_watcher, daemon=True)
                        mon_thread.start()

                    with yt_dlp.YoutubeDL(opts) as ydl:
                        info = ydl.extract_info(url, download=True)
                        if cfg.get("description") and isinstance(info, dict):
                            desc = (info.get("description") or "").strip() or "(No description available)"
                            desc_dir = (target_dir / "Descriptions") if is_batch else target_dir
                            desc_dir.mkdir(parents=True, exist_ok=True)
                            (desc_dir / f"{base_name}.txt").write_text(desc, encoding="utf-8")

                    stop_mon.set()
                    if mon_thread:
                        mon_thread.join(timeout=1.0)

                    fbytes = disk_bytes(target_dir, base_name, include_partial=False)
                    if fbytes == 0:
                        fbytes = disk_bytes(target_dir, base_name, include_partial=True)

                    vid = (info.get("id") if isinstance(info, dict) else None) or item.get("id") or ""
                    extractor = (info.get("extractor_key") if isinstance(info, dict) else None) or "youtube"
                    if not cfg.get("no_archive") and fbytes > 0 and vid:
                        with self._archive_lock:
                            save_to_archive(archive_file, vid, extractor=extractor, known=archived_ids)

                    with self._session_lock:
                        self._session_completed.add(self._make_item_id_key(item))
                        if vid:
                            self._session_completed.add(vid)

                    elapsed = max(time.monotonic() - start_t, 0.01)
                    self.tracker.mark_done(row_key, fbytes)
                    self.signals.row_update.emit(
                        row_key, "", "", fmt_bytes(fbytes), 100, fmt_speed(fbytes / elapsed if fbytes > 0 else 0), "Done", "done"
                    )
                    self._emit_global_snapshot()
                    self.signals.log.emit(f"{prefix_label}✔ {raw_title} ({fmt_bytes(fbytes)})")
                    return True, fbytes, False

                except DownloadPaused:
                    stop_mon.set()
                    if mon_thread:
                        mon_thread.join(timeout=1.0)
                    self.signals.row_update.emit(row_key, "", "", "", -1, "-", "Paused", "paused")
                    return False, 0, False
                except DownloadCancelled:
                    stop_mon.set()
                    if mon_thread:
                        mon_thread.join(timeout=1.0)
                    self.signals.row_update.emit(row_key, "", "", "", -1, "-", "Cancelled", "fail")
                    return False, 0, False
                except Exception as exc:
                    stop_mon.set()
                    if mon_thread:
                        mon_thread.join(timeout=1.0)
                    permanent = is_permanent_error(exc)
                    can_retry = (not permanent) and (force_inf or attempt < max_retries)
                    if not can_retry:
                        reason = "Unavailable" if permanent else "Failed"
                        self.tracker.mark_failed(row_key)
                        self.signals.row_update.emit(row_key, "", "", "", -1, "-", reason, "fail")
                        self._emit_global_snapshot()
                        self.signals.log.emit(f"{prefix_label}✘ {raw_title}: {exc}")
                        return False, 0, permanent

                    attempt += 1
                    wait_s = retry_backoff_seconds(attempt)
                    self.signals.row_update.emit(row_key, "", "", "", -1, "-", f"Retry #{attempt} ({int(wait_s)}s)", "paused")
                    self.signals.log.emit(f"{prefix_label}[Retry #{attempt}] in {int(wait_s)}s → {raw_title} ({exc})")
                    if self.cancel_event.wait(wait_s) or self.pause_event.is_set():
                        return False, 0, False

            return False, 0, False

        def _is_already_done_or_archived(self, item: Dict[str, Any], archived_ids: Set[str], use_archive: bool) -> bool:
            vid = item.get("id") or ""
            key = self._make_item_id_key(item)
            with self._session_lock:
                if key in self._session_completed or (vid and vid in self._session_completed):
                    return True
            if use_archive and vid and vid in archived_ids:
                return True
            return False

        def _run_items_pool(
            self,
            items: List[Dict[str, Any]],
            cfg: Dict[str, Any],
            target_dir: Path,
            archive_file: Path,
            archived_ids: Set[str],
            pad_width: int,
            is_batch: bool,
            failed_out: List[Dict[str, Any]],
            parent_tag: Optional[str] = None,
            log_prefix: str = "",
        ) -> Tuple[int, int, int]:
            """Run a list of item dicts sequentially or via ThreadPoolExecutor. Returns (done, failed, total_bytes)."""
            total = len(items)
            done = 0
            failed = 0
            bytes_sum = 0
            stat_lock = threading.Lock()
            t0 = time.monotonic()

            def run_one(it: Dict[str, Any]) -> None:
                nonlocal done, failed, bytes_sum
                if self.cancel_event.is_set() or self.pause_event.is_set():
                    return
                ok, fb, _ = self._execute_single_download(
                    it,
                    cfg,
                    target_dir,
                    archive_file,
                    archived_ids,
                    pad_width=pad_width,
                    parent_tag=parent_tag,
                    is_batch=is_batch,
                    log_prefix=log_prefix,
                )
                with stat_lock:
                    if ok:
                        done += 1
                        bytes_sum += fb
                    elif not self.pause_event.is_set() and not self.cancel_event.is_set():
                        failed += 1
                        rec = dict(it)
                        rec["_target_dir"] = target_dir
                        rec["_pad_width"] = pad_width
                        rec["_is_batch"] = is_batch
                        rec["_parent_tag"] = parent_tag
                        rec["_log_prefix"] = log_prefix
                        failed_out.append(rec)
                    if parent_tag:
                        pct = int(((done + failed) / max(1, total)) * 100)
                        spd = fmt_speed(bytes_sum / max(time.monotonic() - t0, 0.1) if bytes_sum > 0 else 0)
                        self.signals.row_update.emit(
                            parent_tag, "", "", "", pct, spd, f"{done}/{total}" + (f" ({failed}✘)" if failed else ""), "active"
                        )

            jobs = int(cfg["jobs"]) if total > 1 else 1
            if jobs > 1:
                with ThreadPoolExecutor(max_workers=jobs) as ex:
                    futs = [ex.submit(run_one, it) for it in items]
                    for fut in as_completed(futs):
                        fut.result()
            else:
                for it in items:
                    if self.cancel_event.is_set() or self.pause_event.is_set():
                        break
                    run_one(it)
            return done, failed, bytes_sum

        def _run_channel_groups(
            self,
            cfg: Dict[str, Any],
            archive_file: Path,
            archived_ids: Set[str],
            failed_out: List[Dict[str, Any]],
        ) -> int:
            groups = cfg["selected_groups"]
            if not groups:
                self.signals.log.emit("[Warning] No channel sections or videos selected.")
                return 0

            base_dest: Path = cfg["dest"]
            ch_folder = sanitize(cfg["channel_name"], max_len=cfg["length"], fallback="Channel")
            ch_root = base_dest if cfg["no_subfolder"] else (base_dest / ch_folder)
            ch_root.mkdir(parents=True, exist_ok=True)
            use_archive = not cfg["no_archive"]

            preview_opts = self._preview_opts(cfg.get("cookies"), cfg.get("cookie_file", ""), cfg.get("proxy", ""))
            playlist_vids: Set[str] = set()

            # Pre-count loaded items; unloaded sections will add dynamically
            initial_total = sum(
                len([it for it in g.get("items", []) if not self._is_already_done_or_archived(it, archived_ids, use_archive)])
                for g in groups
                if g.get("loaded")
            )
            self.tracker.reset(initial_total)
            failures = 0

            for g in groups:
                if self.cancel_event.is_set() or self.pause_event.is_set():
                    break
                tag = g["tag"]
                kind = g["kind"]
                g_title = g["title"]

                raw_items = g.get("items", [])
                if not g.get("loaded"):
                    # Fetch unloaded section on the fly instead of silently skipping!
                    self.signals.status.emit(f"Fetching section: {g_title}...")
                    self.signals.row_update.emit(tag, "", "", "", 0, "-", "Loading list...", "active")
                    raw_items = self._fetch_channel_group_items(
                        g,
                        preview_opts,
                        cfg["quality"],
                        cfg["audio"],
                        cfg["audio_format"],
                        cfg["audio_bitrate"],
                        playlist_vids,
                    )
                    items_to_dl = [
                        it for it in raw_items if not self._is_already_done_or_archived(it, archived_ids, use_archive)
                    ]
                    self.tracker.add_total(len(items_to_dl))
                else:
                    if kind == "playlist":
                        for it in raw_items:
                            if it.get("id"):
                                playlist_vids.add(it["id"])
                    items_to_dl = [
                        it for it in raw_items if not self._is_already_done_or_archived(it, archived_ids, use_archive)
                    ]

                if not items_to_dl:
                    self.signals.row_update.emit(tag, "", "", "", 100, "-", "Up to date", "done")
                    self.signals.log.emit(f"[{g_title}] All selected items already downloaded.")
                    continue

                if cfg["no_subfolder"]:
                    target_dir = ch_root
                elif kind == "shorts":
                    target_dir = ch_root / "Shorts"
                elif kind == "streams":
                    target_dir = ch_root / "Streams"
                else:
                    target_dir = ch_root / "Videos" / g["folder"]
                target_dir.mkdir(parents=True, exist_ok=True)

                max_idx = max((int(it.get("index") or 1) for it in raw_items), default=len(items_to_dl))
                pad = max(3, len(str(max_idx)))
                t0 = time.monotonic()
                self.signals.status.emit(f"Downloading {g_title} ({len(items_to_dl)})...")
                done, failed, gbytes = self._run_items_pool(
                    items_to_dl,
                    cfg,
                    target_dir,
                    archive_file,
                    archived_ids,
                    pad_width=pad,
                    is_batch=True,
                    failed_out=failed_out,
                    parent_tag=tag,
                    log_prefix=g_title,
                )
                failures += failed

                if self.pause_event.is_set():
                    self.signals.row_update.emit(tag, "", "", "", -1, "-", f"Paused ({done}/{len(items_to_dl)})", "paused")
                elif self.cancel_event.is_set():
                    self.signals.row_update.emit(tag, "", "", "", -1, "-", f"Cancelled ({done}/{len(items_to_dl)})", "fail")
                else:
                    spd = fmt_speed(gbytes / max(time.monotonic() - t0, 0.1) if gbytes > 0 else 0)
                    state = "done" if failed == 0 else ("fail" if done == 0 else "paused")
                    lbl = f"Done ({done}/{len(items_to_dl)})" if failed == 0 else f"{done}/{len(items_to_dl)} ({failed}✘)"
                    self.signals.row_update.emit(
                        tag, "", "", fmt_bytes(gbytes) if gbytes > 0 else "", 100, spd, lbl, state
                    )
            return failures

        def _resolve_entries(self, url: str, mode: str, cfg: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
            music = is_yt_music(url)
            host = "https://music.youtube.com" if music else "https://www.youtube.com"
            opts = self._preview_opts(cfg.get("cookies"), cfg.get("cookie_file", ""), cfg.get("proxy", ""))
            opts["noplaylist"] = mode != "playlist"
            if mode == "playlist" and cfg.get("items"):
                opts["playlist_items"] = cfg["items"]

            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            if not info:
                return "Playlist", []

            if "entries" in info and info["entries"] is not None:
                pl_title = info.get("title") or ("Album" if music else "Playlist")
                res = []
                for idx, e in enumerate(info["entries"], start=1):
                    if not e:
                        continue
                    iurl = e.get("url") or e.get("webpage_url") or ""
                    if iurl and not iurl.startswith("http"):
                        iurl = f"{host}/watch?v={iurl}" if is_youtube_url(url) else iurl
                    res.append({
                        "index": e.get("playlist_index") or idx,
                        "id": e.get("id") or "",
                        "title": e.get("title") or f"Track_{idx}",
                        "duration": e.get("duration") or 0,
                        "uploader": e.get("uploader") or e.get("channel") or "",
                        "upload_date": e.get("upload_date") or "",
                        "url": iurl,
                    })
                return pl_title, res

            return "Single", [{
                "index": 1,
                "id": info.get("id") or "",
                "title": info.get("title") or "Media",
                "duration": info.get("duration") or 0,
                "uploader": info.get("uploader") or info.get("channel") or "",
                "upload_date": info.get("upload_date") or "",
                "url": info.get("webpage_url") or url,
            }]

        def _run_queue(
            self,
            cfg: Dict[str, Any],
            archive_file: Path,
            archived_ids: Set[str],
            failed_out: List[Dict[str, Any]],
            reset_tracker: bool = True,
        ) -> int:
            urls = cfg["queue_urls"]
            base_dest: Path = cfg["dest"]
            use_archive = not cfg["no_archive"]
            if reset_tracker:
                self.tracker.reset(len(urls))
            failures = 0

            for qi, qurl in enumerate(urls, start=1):
                if self.cancel_event.is_set() or self.pause_event.is_set():
                    break
                qkey = f"Q:{qurl}"
                qmode = "playlist" if is_playlist_url(qurl) else "video"
                self.signals.status.emit(f"Queue {qi}/{len(urls)}: resolving...")
                self.signals.row_update.emit(qkey, "", "", "", 0, "-", "Resolving...", "active")
                try:
                    title, entries = self._resolve_entries(qurl, qmode, cfg)
                except Exception as exc:
                    failures += 1
                    self.tracker.mark_failed(qkey)
                    self.signals.row_update.emit(qkey, "", "", "", -1, "-", "Failed", "fail")
                    self.signals.log.emit(f"[Queue] ✘ {qurl}: {exc}")
                    failed_out.append({"url": qurl, "title": qurl, "_vkey": qkey, "index": qi, "_is_queue_resolve": True})
                    continue

                if not entries:
                    failures += 1
                    self.tracker.mark_failed(qkey)
                    self.signals.row_update.emit(qkey, "", "", "", -1, "-", "No items", "fail")
                    continue

                if qmode == "playlist" and not cfg["no_subfolder"]:
                    target_dir = base_dest / sanitize(title, max_len=cfg["length"], fallback="Playlist")
                    target_dir.mkdir(parents=True, exist_ok=True)
                else:
                    target_dir = base_dest

                pending = [e for e in entries if not self._is_already_done_or_archived(e, archived_ids, use_archive)]
                if not pending:
                    self.tracker.mark_done(qkey, 0)
                    self.signals.row_update.emit(qkey, "", "", "", 100, "-", "Up to date", "done")
                    continue

                pad = max(2, len(str(max((e["index"] for e in entries), default=1))))
                if qmode == "video":
                    entry = pending[0]
                    entry["_vkey"] = qkey
                    ok, fb, _ = self._execute_single_download(
                        entry, cfg, target_dir, archive_file, archived_ids, pad_width=pad, is_batch=False, log_prefix=f"Q{qi}"
                    )
                    if not ok and not self.pause_event.is_set() and not self.cancel_event.is_set():
                        failures += 1
                        rec = dict(entry)
                        rec["_target_dir"] = target_dir
                        rec["_pad_width"] = pad
                        failed_out.append(rec)
                else:
                    for e in pending:
                        e["_vkey"] = f"{qkey}::#{e['index']}"
                    self.signals.row_update.emit(qkey, f"{qi:02d} - {sanitize(title, 60)} ({len(pending)})", "", "", 0, "-", f"0/{len(pending)}", "active")
                    self.tracker.add_total(max(0, len(pending) - 1))
                    done, failed, gbytes = self._run_items_pool(
                        pending,
                        cfg,
                        target_dir,
                        archive_file,
                        archived_ids,
                        pad_width=pad,
                        is_batch=True,
                        failed_out=failed_out,
                        parent_tag=qkey,
                        log_prefix=title,
                    )
                    failures += failed
                    if not self.pause_event.is_set() and not self.cancel_event.is_set():
                        state = "done" if failed == 0 else ("fail" if done == 0 else "paused")
                        lbl = f"Done ({done}/{len(pending)})" if failed == 0 else f"{done}/{len(pending)} ({failed}✘)"
                        self.signals.row_update.emit(qkey, f"{qi:02d} - {sanitize(title, 60)}", "", fmt_bytes(gbytes), 100, "-", lbl, state)
                self._emit_global_snapshot()
            return failures

        def _run_worker(self, cfg: Dict[str, Any]) -> None:
            failures = 0
            failed_out: List[Dict[str, Any]] = []
            try:
                base_dest: Path = cfg["dest"]
                archive_file = base_dest / ".gettube_archive.txt"
                use_archive = not cfg["no_archive"]
                archived_ids = set() if not use_archive else load_archive(archive_file)

                # Explicit retry-failed run
                if cfg.get("retry_items"):
                    retry_list = cfg["retry_items"]
                    queue_retries = [it for it in retry_list if it.get("_is_queue_resolve")]
                    direct_retries = [it for it in retry_list if not it.get("_is_queue_resolve")]
                    self.tracker.reset(len(retry_list))
                    if queue_retries:
                        q_cfg = dict(cfg)
                        q_cfg["queue_urls"] = [it["url"] for it in queue_retries]
                        failures += self._run_queue(q_cfg, archive_file, archived_ids, failed_out, reset_tracker=False)
                    for it in direct_retries:
                        if self.cancel_event.is_set() or self.pause_event.is_set():
                            break
                        tdir = Path(it.get("_target_dir") or base_dest)
                        tdir.mkdir(parents=True, exist_ok=True)
                        ok, _, _ = self._execute_single_download(
                            it,
                            cfg,
                            tdir,
                            archive_file,
                            archived_ids,
                            pad_width=int(it.get("_pad_width") or 2),
                            parent_tag=it.get("_parent_tag"),
                            is_batch=bool(it.get("_is_batch", False)),
                            log_prefix=it.get("_log_prefix", "Retry"),
                        )
                        if not ok and not self.pause_event.is_set() and not self.cancel_event.is_set():
                            failures += 1
                            failed_out.append(it)
                    return

                if cfg["mode"] == "queue":
                    failures = self._run_queue(cfg, archive_file, archived_ids, failed_out)
                    return

                if cfg["mode"] == "channel" and cfg.get("selected_groups"):
                    failures = self._run_channel_groups(cfg, archive_file, archived_ids, failed_out)
                    return

                title, entries = self._resolve_entries(cfg["url"], cfg["mode"], cfg)
                if not entries:
                    self.signals.log.emit("[Error] No downloadable items found. If age-restricted, set Cookies.")
                    self.signals.status.emit("No items found")
                    return

                pending = [e for e in entries if not self._is_already_done_or_archived(e, archived_ids, use_archive)]
                if not pending:
                    self.signals.log.emit("All selected items are already downloaded / in archive.")
                    self.signals.status.emit("Up to date")
                    self.signals.global_progress.emit(100, "Up to date")
                    return

                is_batch = cfg["mode"] == "playlist"
                if is_batch and not cfg["no_subfolder"]:
                    target_dir = base_dest / sanitize(title, max_len=cfg["length"], fallback="Download")
                    target_dir.mkdir(parents=True, exist_ok=True)
                else:
                    target_dir = base_dest

                pad = max(2, len(str(max((e["index"] for e in entries), default=1))))
                self.tracker.reset(len(pending))
                self.signals.log.emit(f"Downloading {len(pending)} item(s) → {target_dir}")
                self.signals.status.emit(f"Downloading ({len(pending)} item(s))...")

                done, failures, gbytes = self._run_items_pool(
                    pending,
                    cfg,
                    target_dir,
                    archive_file,
                    archived_ids,
                    pad_width=pad,
                    is_batch=is_batch,
                    failed_out=failed_out,
                    parent_tag="PL_ROOT" if is_batch else None,
                )

                if not self.pause_event.is_set() and not self.cancel_event.is_set():
                    if is_batch:
                        state = "done" if failures == 0 else ("fail" if done == 0 else "paused")
                        lbl = f"Done ({done}/{len(pending)})" if failures == 0 else f"{done}/{len(pending)} ({failures}✘)"
                        self.signals.row_update.emit("PL_ROOT", "", "", fmt_bytes(gbytes), 100, "-", lbl, state)
                    if failures == 0:
                        self.signals.log.emit("All downloads completed successfully.")
                    else:
                        self.signals.log.emit(f"Finished with {failures} failed item(s). Click 'Retry Failed' to re-run.")
            except Exception as exc:
                self.signals.log.emit(f"[Error] {exc}")
                self.signals.status.emit("Error")
                failures += 1
            finally:
                self.signals.finished.emit(
                    self.pause_event.is_set(), self.cancel_event.is_set(), failures, failed_out
                )


def main() -> None:
    if not QT_AVAILABLE:
        print("Error: PyQt6 is not installed.")
        print("  Arch Linux   : sudo pacman -S python-pyqt6")
        print("  Debian/Ubuntu: sudo apt install python3-pyqt6")
        print("  Fedora       : sudo dnf install python3-pyqt6")
        sys.exit(1)

    app = QApplication(sys.argv)
    app.setApplicationName("gettube")
    app.setDesktopFileName("gettube-gui")
    app.setWindowIcon(make_app_icon())
    win = GetTubeWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
